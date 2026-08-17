import json
import os
from unittest import mock

import pytest

from stoa.providers.llm import FakeLLM, LiteLLMProvider
from stoa.providers.models import ModelConfig, Task


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"entities": {"type": "array"}, "claims": {"type": "array"}},
    "required": ["entities", "claims"],
}


def _cfg(chat_model: str, **over) -> ModelConfig:
    models = {t: chat_model for t in Task}
    return ModelConfig(models=models, aws_region="us-west-2", **over)


def _msg(*, content=None, tool_args=None):
    """A non-streaming litellm response: one choice whose .message carries content and/or a tool_call
    whose function.arguments is `tool_args`."""
    message = mock.Mock()
    message.content = content
    if tool_args is not None:
        tc = mock.Mock()
        tc.function = mock.Mock(arguments=tool_args)
        message.tool_calls = [tc]
    else:
        message.tool_calls = None
    return mock.Mock(choices=[mock.Mock(message=message)], usage=None)


# --- json_schema PRIMARY path for OpenAI (fix 1) --------------------------------------------

def test_openai_uses_json_schema_not_forced_tools():
    """For OpenAI, complete_structured must send response_format=json_schema (strict) and NO
    tools/tool_choice, and parse the JSON from message.content."""
    llm = LiteLLMProvider(_cfg("openai/gpt-5.6-sol", openai_api_key="sk-x")).for_task(Task.EXTRACT)
    payload = {"entities": [{"name": "Orion"}], "claims": []}
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=_msg(content=json.dumps(payload))) as comp:
        out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == payload
    _, kwargs = comp.call_args
    rf = kwargs["response_format"]
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["schema"] == SCHEMA
    assert rf["json_schema"]["name"] == "emit"
    assert "tools" not in kwargs and "tool_choice" not in kwargs


def test_json_schema_strips_code_fence_from_content():
    llm = LiteLLMProvider(_cfg("openai/gpt-5.5", openai_api_key="sk-x")).for_task(Task.EXTRACT)
    fenced = "```json\n{\"entities\": [], \"claims\": []}\n```"
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=_msg(content=fenced)):
        out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == {"entities": [], "claims": []}


# --- BUG A: None / refusal content must NOT crash with AttributeError (fix 2) ---------------------

def test_none_content_falls_back_to_tool_call_arguments():
    """A strict-mode response can return content=None but still carry tool_calls (a provider/version
    that json_mode-converts to a tool). Read .content → fall back to tool_calls arguments."""
    llm = LiteLLMProvider(_cfg("openai/gpt-5.5", openai_api_key="sk-x")).for_task(Task.EXTRACT)
    args = json.dumps({"entities": [], "claims": []})
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=_msg(content=None, tool_args=args)):
        out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == {"entities": [], "claims": []}


def test_none_content_and_no_tool_call_raises_ValueError_not_AttributeError():
    """The BUG-A crash: content=None with no tool_calls must raise ValueError (so extract.py's
    repair-retry engages), NEVER an uncaught AttributeError from _strip_code_fence(None)."""
    llm = LiteLLMProvider(_cfg("openai/gpt-5.5", openai_api_key="sk-x")).for_task(Task.EXTRACT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=_msg(content=None, tool_args=None)):
        with pytest.raises(ValueError):
            llm.complete_structured("p", schema=SCHEMA, tool_name="emit")


def test_json_schema_invalid_json_raises_ValueError():
    llm = LiteLLMProvider(_cfg("openai/gpt-5.5", openai_api_key="sk-x")).for_task(Task.EXTRACT)
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=_msg(content="not json {{")):
        with pytest.raises(ValueError):
            llm.complete_structured("p", schema=SCHEMA, tool_name="emit")


# --- function path preserved for non-response-schema providers (byte-compatible) ------------------

def test_ollama_still_uses_forced_tool_path():
    """A model litellm reports as no-response-schema (Ollama/weak local) keeps TODAY's forced-tool
    call + tool_calls parse — byte-preserved behavior."""
    llm = LiteLLMProvider(_cfg("ollama_chat/qwen3:32b", ollama_base_url="http://localhost:11434")
                          ).for_task(Task.EXTRACT)
    args = json.dumps({"entities": [], "claims": []})
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=False):
        with mock.patch("stoa.providers.llm.litellm.completion",
                        return_value=_msg(tool_args=args)) as comp:
            out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == {"entities": [], "claims": []}
    _, kwargs = comp.call_args
    assert kwargs["tool_choice"] == {"type": "function", "function": {"name": "emit"}}
    assert "response_format" not in kwargs


# --- BUG B: runtime shape-rejection fallback (fix 2) ----------------------------------------------

def test_json_schema_shape_rejection_falls_back_once_to_forced_tool(caplog):
    """If the primary json_schema call is rejected as a shape/param 400 (mentioning
    tools/response_format/reasoning), fall back ONCE to forced-tools, log a WARNING, and succeed —
    never a silent swap, never a hard fail."""
    llm = LiteLLMProvider(_cfg("openai/gpt-5.5", openai_api_key="sk-x")).for_task(Task.EXTRACT)
    boom = type("BadRequestError", (Exception,), {})()
    boom.status_code = 400
    boom.args = ("response_format json_schema is not supported for this model",)
    good = _msg(tool_args=json.dumps({"entities": [], "claims": []}))
    with mock.patch("stoa.providers.llm.litellm.completion", side_effect=[boom, good]) as comp:
        import logging
        with caplog.at_level(logging.WARNING):
            out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == {"entities": [], "claims": []}
    assert comp.call_count == 2                      # retried once on the other mode
    # first call = json_schema, second = forced tool
    assert "response_format" in comp.call_args_list[0].kwargs
    assert "tool_choice" in comp.call_args_list[1].kwargs
    assert any("fall" in r.message.lower() or "fallback" in r.message.lower() for r in caplog.records)


def test_bedrock_output_config_extra_inputs_is_classified_as_shape_rejection():
    """BUG-1 unit: the Bedrock Converse structured-output rejection — litellm sends `output_config`
    and Bedrock raises 'output_config.format: Extra inputs are not permitted' — must classify as a
    shape/param 400 (so the json_schema→function auto-fallback engages), not a content/other 400."""
    from stoa.providers.llm import _is_shape_rejection
    e = type("BedrockException", (Exception,), {})()
    e.status_code = 400
    e.args = ("litellm.BadRequestError: BedrockException - output_config.format: "
              "Extra inputs are not permitted",)
    assert _is_shape_rejection(e) is True


def test_bedrock_json_schema_output_config_rejection_falls_back_once_to_forced_tool(caplog):
    """BUG-1 (the C json_schema cell): when json_schema is forced on Bedrock Claude (the A/B lever /
    override), the primary call is rejected with the Bedrock `output_config … Extra inputs are not
    permitted` 400. That must trigger the existing fallback ONCE to forced-tools and SUCCEED, instead
    of hard-failing ingest. First call = json_schema (rejected), fallback = forced tool (parses)."""
    llm = LiteLLMProvider(
        _cfg("bedrock/us.anthropic.claude-opus-4-8", structured_mode_override="json_schema")
    ).for_task(Task.EXTRACT)
    boom = type("BedrockException", (Exception,), {})()
    boom.status_code = 400
    boom.args = ("litellm.BadRequestError: BedrockException - output_config.format: "
                 "Extra inputs are not permitted",)
    good = _msg(content=json.dumps({"entities": [], "claims": []}))
    with mock.patch("stoa.providers.llm.litellm.completion", side_effect=[boom, good]) as comp:
        import logging
        with caplog.at_level(logging.WARNING):
            out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == {"entities": [], "claims": []}
    assert comp.call_count == 2                                    # retried once on the other mode
    assert "response_format" in comp.call_args_list[0].kwargs      # first = json_schema (rejected)
    assert "tool_choice" in comp.call_args_list[1].kwargs          # fallback = forced tool (parsed)
    assert any("fall" in r.message.lower() for r in caplog.records)


def test_function_path_shape_rejection_falls_back_once_to_json_schema():
    """Symmetric: a forced-tool 400 (the current gpt-5.6 break, if the gate ever routed there) falls
    back once to json_schema and succeeds."""
    # An id the gate would route to 'function' (patched no-response-schema, non-openai).
    llm = LiteLLMProvider(_cfg("cohere/command-r")).for_task(Task.EXTRACT)
    boom = type("BadRequestError", (Exception,), {})()
    boom.status_code = 400
    boom.args = ("Function tools with reasoning_effort are not supported",)
    good = _msg(content=json.dumps({"entities": [], "claims": []}))
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=False):
        with mock.patch("stoa.providers.llm.litellm.completion", side_effect=[boom, good]) as comp:
            out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == {"entities": [], "claims": []}
    assert comp.call_count == 2
    assert "tool_choice" in comp.call_args_list[0].kwargs        # first = forced tool
    assert "response_format" in comp.call_args_list[1].kwargs    # fallback = json_schema


def test_config_structured_mode_override_forces_function_on_openai():
    """The eval A/B lever end-to-end: a ModelConfig.structured_mode_override forces the forced-tool
    path even for OpenAI (which the gate would route to json_schema), so an A/B holds the model fixed
    and varies ONLY the shape."""
    llm = LiteLLMProvider(
        _cfg("openai/gpt-5.5", openai_api_key="sk-x", structured_mode_override="function")
    ).for_task(Task.EXTRACT)
    args = json.dumps({"entities": [], "claims": []})
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=_msg(tool_args=args)) as comp:
        out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == {"entities": [], "claims": []}
    _, kwargs = comp.call_args
    assert "tool_choice" in kwargs and "response_format" not in kwargs   # forced by the override


def test_config_structured_mode_override_forces_json_schema_on_ollama():
    llm = LiteLLMProvider(
        _cfg("ollama_chat/qwen3:32b", ollama_base_url="http://localhost:11434",
             structured_mode_override="json_schema")
    ).for_task(Task.EXTRACT)
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=False):
        with mock.patch("stoa.providers.llm.litellm.completion",
                        return_value=_msg(content=json.dumps({"entities": [], "claims": []}))) as comp:
            out = llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert out == {"entities": [], "claims": []}
    _, kwargs = comp.call_args
    assert "response_format" in kwargs and "tool_choice" not in kwargs   # forced by the override


def test_non_shape_400_does_not_trigger_fallback():
    """A 400 that is NOT a shape/param rejection (e.g. a content-policy or context-length error) must
    map to a ProviderError and NOT silently retry the other mode (avoid masking real errors)."""
    from stoa.providers.errors import ProviderError
    llm = LiteLLMProvider(_cfg("openai/gpt-5.5", openai_api_key="sk-x")).for_task(Task.EXTRACT)
    boom = type("BadRequestError", (Exception,), {})()
    boom.status_code = 400
    boom.args = ("context_length_exceeded: too many tokens",)
    with mock.patch("stoa.providers.llm.litellm.completion", side_effect=boom) as comp:
        with pytest.raises(ProviderError):
            llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert comp.call_count == 1                       # no fallback retry on a non-shape error


def test_fallback_only_fires_once_then_raises():
    """If BOTH modes are rejected as shape errors, we raise (never loop) after exactly one fallback."""
    from stoa.providers.errors import ProviderError
    llm = LiteLLMProvider(_cfg("openai/gpt-5.5", openai_api_key="sk-x")).for_task(Task.EXTRACT)
    boom = type("BadRequestError", (Exception,), {})()
    boom.status_code = 400
    boom.args = ("response_format not supported and tools not supported",)
    with mock.patch("stoa.providers.llm.litellm.completion", side_effect=[boom, boom]) as comp:
        with pytest.raises(ProviderError):
            llm.complete_structured("p", schema=SCHEMA, tool_name="emit")
    assert comp.call_count == 2                        # primary + one fallback, then give up


def test_fake_complete_structured_returns_scripted_json():
    """FakeLLM.complete_structured parses its scripted response as JSON (test-only stand-in for
    a real provider's tool-call output)."""
    payload = {"entities": [{"name": "Orion"}], "claims": []}
    llm = FakeLLM(responses=[json.dumps(payload)])
    out = llm.complete_structured("prompt", schema=SCHEMA, tool_name="emit")
    assert out == payload


def test_fake_complete_structured_raises_on_bad_json():
    """A non-JSON scripted response raises ValueError (so callers can repair-retry)."""
    llm = FakeLLM(responses=["not json {{"])
    with pytest.raises(ValueError):
        llm.complete_structured("prompt", schema=SCHEMA, tool_name="emit")


@pytest.mark.integration
def test_litellm_complete_structured_bedrock_live():
    """RUN_INTEGRATION live check: a real Bedrock call returns schema-valid JSON via tool-calling."""
    if os.environ.get("RUN_INTEGRATION") != "1":
        pytest.skip("live Bedrock; set RUN_INTEGRATION=1")
    from stoa.config import Settings
    from stoa.providers.llm import get_llm
    settings = Settings()
    llm = get_llm(settings)
    out = llm.complete_structured(
        "Extract a knowledge graph from: Orion uses error code ORI-429. Dana owns Orion.",
        schema={
            "type": "object",
            "properties": {
                "entities": {"type": "array", "items": {"type": "object",
                    "properties": {"name": {"type": "string"}, "type": {"type": "string"},
                                   "summary": {"type": "string"}}, "required": ["name", "type", "summary"]}},
                "relationships": {"type": "array", "items": {"type": "object",
                    "properties": {"source": {"type": "string"}, "target": {"type": "string"},
                                   "relation": {"type": "string"}}, "required": ["source", "target", "relation"]}},
                "claims": {"type": "array", "items": {"type": "object",
                    "properties": {"entity": {"type": "string"}, "text": {"type": "string"}},
                    "required": ["entity", "text"]}},
            },
            "required": ["entities", "relationships", "claims"],
        },
        tool_name="emit_knowledge_graph")
    assert isinstance(out, dict) and "entities" in out


# --- live: the structured request-shaping path on a REAL Bedrock model (red-team fix 5) ------
# BUG-1: Bedrock Claude does NOT accept litellm's json_schema shape — the `output_config`
# field is rejected ("Extra inputs are not permitted") — so the gate routes Bedrock Claude to the
# forced-tool path, and this live check proves that path returns schema-valid JSON. Uses a haiku-class
# model (fast/cheap for a live invoke).

_LIVE_EXTRACT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "entities": {"type": "array", "items": {"type": "object", "additionalProperties": False,
            "properties": {"name": {"type": "string"}, "type": {"type": "string"},
                           "summary": {"type": "string"}}, "required": ["name", "type", "summary"]}},
        "relationships": {"type": "array", "items": {"type": "object", "additionalProperties": False,
            "properties": {"source": {"type": "string"}, "target": {"type": "string"},
                           "relation": {"type": "string"}}, "required": ["source", "target", "relation"]}},
        "claims": {"type": "array", "items": {"type": "object", "additionalProperties": False,
            "properties": {"entity": {"type": "string"}, "text": {"type": "string"}},
            "required": ["entity", "text"]}},
    },
    "required": ["entities", "relationships", "claims"],
}
_LIVE_PROMPT = "Extract a knowledge graph from: Orion uses error code ORI-429. Dana owns Orion."


@pytest.mark.integration
def test_structured_extract_works_on_bedrock_haiku_live():
    """A REAL Bedrock haiku-class call must return schema-valid JSON via the gate's chosen shape.
    BUG-1: the gate routes Bedrock Claude to the forced-tool path (its json_schema `output_config`
    shape is rejected by Bedrock), so this proves that path parses. set RUN_INTEGRATION=1; AWS profile
    'default'."""
    if os.environ.get("RUN_INTEGRATION") != "1":
        pytest.skip("live Bedrock; set RUN_INTEGRATION=1")
    llm = LiteLLMProvider(
        _cfg("bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0")).for_task(Task.EXTRACT)
    from stoa.providers.capabilities import structured_output_mode
    assert structured_output_mode(llm._config.model_for(Task.EXTRACT)) == "function"
    out = llm.complete_structured(_LIVE_PROMPT, schema=_LIVE_EXTRACT_SCHEMA,
                                  tool_name="emit_knowledge_graph")
    assert isinstance(out, dict)
    assert {"entities", "relationships", "claims"} <= set(out)
    names = {e.get("name", "").lower() for e in out["entities"]}
    assert any("orion" in n for n in names)


@pytest.mark.integration
def test_json_schema_lands_in_content_on_anthropic_direct_live():
    """A REAL Anthropic-direct call in json_schema mode returns JSON in .content (litellm converts the
    json_mode tool-call arg → content). set RUN_INTEGRATION=1 AND STOA_ANTHROPIC_API_KEY."""
    if os.environ.get("RUN_INTEGRATION") != "1":
        pytest.skip("live Anthropic; set RUN_INTEGRATION=1")
    key = os.environ.get("STOA_ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        pytest.skip("no Anthropic key in env")
    llm = LiteLLMProvider(
        _cfg("anthropic/claude-haiku-4-5", anthropic_api_key=key)).for_task(Task.EXTRACT)
    out = llm.complete_structured(_LIVE_PROMPT, schema=_LIVE_EXTRACT_SCHEMA,
                                  tool_name="emit_knowledge_graph")
    assert isinstance(out, dict) and "entities" in out


@pytest.mark.integration
def test_json_schema_on_openai_gpt56_live():
    """The headline unlock: a REAL gpt-5.6 call (which forced-tools 400s) succeeds via json_schema.
    set RUN_INTEGRATION=1 AND STOA_OPENAI_API_KEY."""
    if os.environ.get("RUN_INTEGRATION") != "1":
        pytest.skip("live OpenAI; set RUN_INTEGRATION=1")
    key = os.environ.get("STOA_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not key:
        pytest.skip("no OpenAI key in env")
    llm = LiteLLMProvider(_cfg("openai/gpt-5.6-sol", openai_api_key=key)).for_task(Task.EXTRACT)
    out = llm.complete_structured(_LIVE_PROMPT, schema=_LIVE_EXTRACT_SCHEMA,
                                  tool_name="emit_knowledge_graph")
    assert isinstance(out, dict) and "entities" in out
