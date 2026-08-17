from stoa.providers.errors import (
    ProviderAuthError, ProviderConfigError, ProviderError,
    ProviderModelNotFoundError, ProviderUnavailableError, map_litellm_exception,
)


class _FakeLiteLLMError(Exception):
    """Stand-in shaped like litellm's exceptions (which subclass openai error types).
    map_litellm_exception matches on class name + status_code, not import identity, so we
    don't couple the mapper to litellm internals."""
    def __init__(self, name, message="boom", status_code=None):
        super().__init__(message)
        self.__class__.__name__ = name
        self.status_code = status_code


def test_maps_auth_error_to_provider_auth_error():
    err = map_litellm_exception(_FakeLiteLLMError("AuthenticationError", status_code=401),
                                provider="openai")
    assert isinstance(err, ProviderAuthError)
    assert "openai" in str(err).lower()
    assert "key" in str(err).lower()


def test_maps_not_found_to_model_not_found():
    err = map_litellm_exception(_FakeLiteLLMError("NotFoundError", status_code=404),
                                provider="openai", model="openai/gpt-9")
    assert isinstance(err, ProviderModelNotFoundError)
    assert "gpt-9" in str(err)


def test_maps_rate_limit_to_unavailable():
    err = map_litellm_exception(_FakeLiteLLMError("RateLimitError", status_code=429),
                                provider="bedrock")
    assert isinstance(err, ProviderUnavailableError)


def test_maps_connection_error_to_unavailable_with_actionable_message():
    err = map_litellm_exception(_FakeLiteLLMError("APIConnectionError"),
                                provider="ollama", base_url="http://localhost:11434")
    assert isinstance(err, ProviderUnavailableError)
    assert "ollama" in str(err).lower()
    assert "11434" in str(err)


def test_bedrock_accessdenied_disguised_as_500_maps_to_auth_not_unavailable():
    # Real-world: when the IAM role lacks Bedrock model access, litellm surfaces the
    # authorization failure as an APIConnectionError with status_code=500 whose message carries
    # the AWS authz signature. It must map to the NON-retryable ProviderAuthError, not the
    # transient ProviderUnavailableError, and the message must be the actionable model-access one.
    msg = ('litellm.APIConnectionError: BedrockException - {"Message":"User: '
           'arn:aws:sts::123:federated-user/x is not authorized to perform: bedrock:InvokeModel '
           'on resource: arn:aws:bedrock:us-west-2:123:inference-profile/'
           'us.anthropic.claude-haiku-4-5-20251001-v1:0 because no session ..."}')
    err = map_litellm_exception(
        _FakeLiteLLMError("APIConnectionError", message=msg, status_code=500),
        provider="bedrock", model="bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0")
    assert isinstance(err, ProviderAuthError)
    assert not isinstance(err, ProviderUnavailableError)
    assert "haiku" in str(err)
    assert "denied access" in str(err).lower()


def test_bedrock_accessdenied_exception_shape_maps_to_auth():
    # Same denial can arrive as an AccessDeniedException-worded message too.
    msg = 'BedrockException - AccessDeniedException: not authorized to perform bedrock:InvokeModel'
    err = map_litellm_exception(
        _FakeLiteLLMError("APIConnectionError", message=msg, status_code=500),
        provider="bedrock", model="bedrock/some-model")
    assert isinstance(err, ProviderAuthError)
    assert not isinstance(err, ProviderUnavailableError)


def test_rate_limit_wins_over_authz_substring():
    # Defensive ordering: a genuine throttle (RateLimitError / 429) whose message
    # HAPPENS to contain an authz phrase must still classify as the retryable
    # ProviderUnavailableError — the 429/throttle check runs BEFORE the authz-signature check.
    err = map_litellm_exception(
        _FakeLiteLLMError("RateLimitError",
                          message="rate limit exceeded (not authorized to burst)",
                          status_code=429),
        provider="bedrock", model="bedrock/some-model")
    assert isinstance(err, ProviderUnavailableError)
    assert not isinstance(err, ProviderAuthError)


def test_genuine_connection_error_still_maps_to_unavailable():
    # A REAL connectivity failure (APIConnectionError, 500, no authorization text) must still be
    # the transient/retryable ProviderUnavailableError — the authz check must not over-broaden.
    err = map_litellm_exception(
        _FakeLiteLLMError("APIConnectionError",
                          message="Connect timeout on endpoint URL: https://bedrock...",
                          status_code=500),
        provider="bedrock", model="bedrock/some-model")
    assert isinstance(err, ProviderUnavailableError)
    assert not isinstance(err, ProviderAuthError)


def test_unknown_error_falls_back_to_provider_error():
    err = map_litellm_exception(_FakeLiteLLMError("WeirdError"), provider="openai")
    assert isinstance(err, ProviderError)
    assert not isinstance(err, (ProviderAuthError, ProviderModelNotFoundError))


def test_all_provider_errors_carry_a_message():
    for exc in (ProviderAuthError("a"), ProviderModelNotFoundError("b"),
                ProviderUnavailableError("c"), ProviderConfigError("d")):
        assert str(exc)
