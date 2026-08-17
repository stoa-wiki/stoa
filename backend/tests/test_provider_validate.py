"""validate_provider does a tiny real call (mocked here at the litellm boundary) to confirm a key +
model work, returning (ok, friendly_message). It reuses the existing LiteLLMProvider + Phase-1 error
mapping; no async ahealth_check."""
from unittest import mock

import httpx

from stoa.providers.validate import validate_provider


def test_validate_chat_ok():
    # complete() is now a direct (non-streaming) call, so the mock returns a single response with
    # .choices[0].message.content (not a stream of deltas).
    resp = mock.Mock(choices=[mock.Mock(message=mock.Mock(content="ok"))])
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=resp):
        ok, msg, models = validate_provider(provider="openai", model="openai/gpt-5.5", mode="chat",
                                            creds={"openai_api_key": "sk-x"})
    assert ok is True
    # The success message is generic (does NOT name the model) — aligns with the frontend,
    # which asserts exactly "Connected — reachable.".
    assert msg == "Connected — reachable."
    assert "gpt-5.5" not in msg
    assert models is None


def test_validate_chat_bad_key_friendly_message():
    boom = type("AuthenticationError", (Exception,), {})(); boom.status_code = 401
    with mock.patch("stoa.providers.llm.litellm.completion", side_effect=boom):
        ok, msg, _ = validate_provider(provider="openai", model="openai/gpt-5.5", mode="chat",
                                       creds={"openai_api_key": "bad"})
    assert ok is False
    assert "key" in msg.lower()
    assert "Traceback" not in msg and "401" not in msg


def test_validate_embed_uses_embedding_call():
    with mock.patch("stoa.providers.llm.litellm.embedding",
                    return_value={"data": [{"embedding": [0.1, 0.2]}]}) as emb:
        ok, msg, _ = validate_provider(provider="bedrock",
                                       model="bedrock/amazon.titan-embed-text-v2:0", mode="embedding",
                                       creds={"aws_region": "us-west-2"})
    assert ok is True
    emb.assert_called_once()


def _resp(status: int, json_body: dict) -> httpx.Response:
    return httpx.Response(status_code=status, json=json_body, request=httpx.Request("GET", "http://x/api/tags"))


def test_validate_ollama_reachable_returns_models():
    body = {"models": [{"name": "qwen3:32b"}, {"name": "llama4"}]}
    with mock.patch("stoa.providers.validate.httpx.get", return_value=_resp(200, body)) as g:
        ok, msg, models = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                            mode="chat", creds={"ollama_base_url": "http://gpu-box:11434"})
    assert ok is True
    assert models == ["qwen3:32b", "llama4"]
    assert "2 models" in msg
    args, kwargs = g.call_args
    assert args[0] == "http://gpu-box:11434/api/tags"
    assert kwargs.get("follow_redirects") is False


def test_validate_ollama_reachable_but_no_models_is_still_ok():
    with mock.patch("stoa.providers.validate.httpx.get", return_value=_resp(200, {"models": []})):
        ok, msg, models = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                            mode="chat", creds={"ollama_base_url": "http://gpu-box:11434"})
    assert ok is True
    assert models == []
    assert "0 models" in msg or "no models" in msg.lower()


def test_validate_ollama_empty_url_asks_for_url_without_calling():
    with mock.patch("stoa.providers.validate.httpx.get") as g:
        ok, msg, models = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                            mode="chat", creds={})
    assert ok is False
    assert "url" in msg.lower()
    g.assert_not_called()


def test_validate_ollama_localhost_failure_includes_docker_hint():
    boom = httpx.ConnectError("connection refused", request=httpx.Request("GET", "http://localhost:11434/api/tags"))
    with mock.patch("stoa.providers.validate.httpx.get", side_effect=boom):
        ok, msg, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                       mode="chat", creds={"ollama_base_url": "http://localhost:11434"})
    assert ok is False
    assert "host.docker.internal" in msg
    assert "11434" in msg


def test_validate_ollama_remote_failure_omits_docker_hint():
    boom = httpx.ConnectError("timeout", request=httpx.Request("GET", "http://gpu-box:11434/api/tags"))
    with mock.patch("stoa.providers.validate.httpx.get", side_effect=boom):
        ok, msg, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                       mode="chat", creds={"ollama_base_url": "http://gpu-box:11434"})
    assert ok is False
    assert "host.docker.internal" not in msg
    assert "gpu-box" in msg or "reach" in msg.lower()


def test_validate_ollama_reached_but_non_dict_json_is_not_ollama():
    # A 200 with a JSON body that isn't an object (e.g. a proxy returning a JSON array) means the
    # server WAS reached — it just isn't Ollama. Must NOT send the operator down the Docker path.
    with mock.patch("stoa.providers.validate.httpx.get", return_value=_resp(200, ["not", "a", "dict"])):
        ok, msg, models = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                            mode="chat", creds={"ollama_base_url": "http://localhost:11434"})
    assert ok is False
    assert "unexpected response" in msg.lower() or "ollama server" in msg.lower()
    assert "host.docker.internal" not in msg
    assert models is None


def test_validate_ollama_reached_but_non_json_body_is_not_ollama():
    # A reverse proxy returning HTML on a 200 → reached, but not Ollama's JSON model list.
    resp = httpx.Response(status_code=200, text="<html>proxy</html>",
                          request=httpx.Request("GET", "http://x/api/tags"))
    with mock.patch("stoa.providers.validate.httpx.get", return_value=resp):
        ok, msg, models = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                            mode="chat", creds={"ollama_base_url": "http://localhost:11434"})
    assert ok is False
    assert "didn't return Ollama's model list" in msg
    assert "host.docker.internal" not in msg
    assert models is None


def test_validate_ollama_partially_malformed_models_degrades_gracefully():
    # One junk entry (a bare string) + one entry missing "name" must not discard the whole list:
    # keep the valid model, drop the junk, still report reachable.
    body = {"models": ["oops", {"name": "qwen3:8b"}, {"no_name": 1}]}
    with mock.patch("stoa.providers.validate.httpx.get", return_value=_resp(200, body)):
        ok, msg, models = validate_provider(provider="ollama", model="ollama_chat/qwen3:8b",
                                            mode="chat", creds={"ollama_base_url": "http://gpu-box:11434"})
    assert ok is True
    assert models == ["qwen3:8b"]


def test_validate_ollama_localhost_lookalike_host_omits_docker_hint():
    # Substring gating would false-positive on "localhost.example.com"; host-parsing must not.
    boom = httpx.ConnectError("nope", request=httpx.Request("GET", "http://localhost.example.com:11434/api/tags"))
    with mock.patch("stoa.providers.validate.httpx.get", side_effect=boom):
        ok, msg, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                       mode="chat", creds={"ollama_base_url": "http://localhost.example.com:11434"})
    assert ok is False
    assert "host.docker.internal" not in msg


def test_validate_ollama_ipv6_loopback_gets_docker_hint():
    # IPv6 loopback [::1] is local → the Docker hint must appear (substring gating would miss it).
    boom = httpx.ConnectError("nope", request=httpx.Request("GET", "http://[::1]:11434/api/tags"))
    with mock.patch("stoa.providers.validate.httpx.get", side_effect=boom):
        ok, msg, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                       mode="chat", creds={"ollama_base_url": "http://[::1]:11434"})
    assert ok is False
    assert "host.docker.internal" in msg


def test_validate_result_carries_optional_models_field():
    from stoa.api.schemas import ValidateProviderResult
    r = ValidateProviderResult(ok=True, message="Connected — 2 models available.",
                               models=["qwen3:32b", "llama4"])
    assert r.models == ["qwen3:32b", "llama4"]
    assert ValidateProviderResult(ok=True, message="Connected — reachable.").models is None


# --- SSRF egress hardening (red-team) --------------------------------------------------------------
# The probe fetches an owner-supplied URL server-side. We block the cloud metadata / link-local range
# (the crown-jewel SSRF target — IMDS 169.254.169.254 / ECS creds 169.254.170.2) and non-http(s)
# schemes, WITHOUT blocking loopback or RFC1918 — a self-hosted cloud instance legitimately points
# Ollama at localhost, a private-IP remote GPU box, or a tunnel (the self-host-any-provider goal).

def test_validate_ollama_blocks_link_local_metadata_ip_without_calling():
    # The AWS metadata endpoint (and ECS container-creds 169.254.170.2) must be refused BEFORE any
    # network call — this is the SSRF crown jewel.
    for meta in ("http://169.254.169.254/latest/meta-data/",
                 "http://169.254.170.2/creds"):
        with mock.patch("stoa.providers.validate.httpx.get") as g:
            ok, msg, models = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                                mode="chat", creds={"ollama_base_url": meta})
        assert ok is False
        assert models is None
        g.assert_not_called()                       # never even attempted
        assert "not allowed" in msg.lower() or "blocked" in msg.lower()


def test_validate_ollama_fragment_suffix_trick_still_blocked():
    # A '#'/'?' in the base neutralizes the appended /api/tags, letting the caller control the path.
    # We validate the HOST, not the path, so the trick doesn't bypass the metadata block.
    with mock.patch("stoa.providers.validate.httpx.get") as g:
        ok, msg, _ = validate_provider(
            provider="ollama", model="ollama_chat/qwen3:32b", mode="chat",
            creds={"ollama_base_url": "http://169.254.169.254/latest/meta-data/#"})
    assert ok is False
    g.assert_not_called()


def test_validate_ollama_blocks_hostname_resolving_to_metadata_ip():
    # DNS-based bypass: a hostname that resolves to a link-local/metadata IP must also be blocked —
    # so we resolve the host and check the IP, not just string-match the literal.
    def _fake_getaddrinfo(host, *a, **k):
        return [(2, 1, 6, "", ("169.254.169.254", 0))]
    with mock.patch("stoa.providers.validate.socket.getaddrinfo", side_effect=_fake_getaddrinfo), \
         mock.patch("stoa.providers.validate.httpx.get") as g:
        ok, msg, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b", mode="chat",
                                       creds={"ollama_base_url": "http://metadata.evil.example:80"})
    assert ok is False
    g.assert_not_called()


def test_validate_ollama_blocks_integer_encoded_metadata_ip():
    # Classic SSRF evasion: 2852039166 == 169.254.169.254. It resolves via getaddrinfo to the
    # metadata IP, and we check the RESOLVED ip, so the decimal/hex form is blocked too.
    with mock.patch("stoa.providers.validate.httpx.get") as g:
        ok, msg, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b", mode="chat",
                                       creds={"ollama_base_url": "http://2852039166/"})
    assert ok is False
    g.assert_not_called()


def test_validate_ollama_blocks_ipv6_mapped_and_ipv6_metadata():
    # IPv4-mapped IPv6 (::ffff:169.254.169.254) and AWS's IPv6 IMDS (fd00:ec2::254) must both be
    # blocked — the former is link-local, the latter is an explicit metadata address.
    for meta in ("http://[::ffff:169.254.169.254]/", "http://[fd00:ec2::254]/latest/meta-data/"):
        with mock.patch("stoa.providers.validate.httpx.get") as g:
            ok, msg, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                           mode="chat", creds={"ollama_base_url": meta})
        assert ok is False, meta
        g.assert_not_called()


def test_validate_ollama_allows_private_ipv6_remote_box():
    # A private-network IPv6 (unique-local, e.g. an on-prem GPU box) that ISN'T the metadata address
    # must still be allowed — we block only the specific metadata IPs, not all ULA (flexibility).
    with mock.patch("stoa.providers.validate.httpx.get", return_value=_resp(200, {"models": []})) as g:
        ok, _, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b", mode="chat",
                                     creds={"ollama_base_url": "http://[fd12:3456:789a::1]:11434"})
    assert ok is True
    g.assert_called_once()


def test_validate_ollama_blocks_non_http_scheme():
    for bad in ("file:///etc/passwd", "gopher://127.0.0.1:11434/_x"):
        with mock.patch("stoa.providers.validate.httpx.get") as g:
            ok, msg, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                           mode="chat", creds={"ollama_base_url": bad})
        assert ok is False
        g.assert_not_called()
        assert "http" in msg.lower()


def test_validate_ollama_allows_private_rfc1918_remote_box():
    # A cloud instance pointing Ollama at a private-IP GPU box is a FIRST-CLASS supported path — it
    # must NOT be blocked by the SSRF guard (only link-local/metadata is). The call proceeds.
    body = {"models": [{"name": "qwen3:32b"}]}
    with mock.patch("stoa.providers.validate.httpx.get", return_value=_resp(200, body)) as g:
        ok, msg, models = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                            mode="chat", creds={"ollama_base_url": "http://10.0.0.5:11434"})
    assert ok is True
    assert models == ["qwen3:32b"]
    g.assert_called_once()


def test_validate_ollama_allows_localhost():
    # Loopback is the canonical local-dev Ollama target — never blocked.
    with mock.patch("stoa.providers.validate.httpx.get", return_value=_resp(200, {"models": []})) as g:
        ok, _, _ = validate_provider(provider="ollama", model="ollama_chat/qwen3:32b",
                                     mode="chat", creds={"ollama_base_url": "http://localhost:11434"})
    assert ok is True
    g.assert_called_once()
