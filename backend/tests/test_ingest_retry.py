from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError

from stoa.ingest.extract import ExtractionError
from stoa.ingest.retry import backoff_delay, is_recoverable
from stoa.providers.errors import ProviderAuthError, ProviderUnavailableError


def _client_error(code: str, status: int = 400) -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": "x"}, "ResponseMetadata": {"HTTPStatusCode": status}},
        "Converse",
    )


def test_recoverable_for_throttling_and_transient_aws_errors():
    assert is_recoverable(_client_error("ThrottlingException"))
    assert is_recoverable(_client_error("TooManyRequestsException"))
    assert is_recoverable(_client_error("ServiceUnavailableException", 503))
    assert is_recoverable(_client_error("ModelTimeoutException"))
    assert is_recoverable(_client_error("InternalServerError", 500))


def test_recoverable_for_network_errors():
    assert is_recoverable(ConnectTimeoutError(endpoint_url="https://x"))
    assert is_recoverable(EndpointConnectionError(endpoint_url="https://x"))
    assert is_recoverable(ConnectionError("reset"))
    assert is_recoverable(TimeoutError("slow"))


def test_fatal_for_extraction_and_validation_and_unknown():
    assert not is_recoverable(ExtractionError("no graph"))
    assert not is_recoverable(ValueError("bad input"))
    assert not is_recoverable(_client_error("ValidationException"))
    assert not is_recoverable(_client_error("AccessDeniedException", 403))
    assert not is_recoverable(RuntimeError("???"))


def test_5xx_fallback_recoverable_for_unknown_code():
    # An unknown error code with a 5xx status is still recoverable via the HTTP-status fallback
    # (exercises that branch in isolation — not via the code allowlist).
    assert is_recoverable(_client_error("SomeNovelTransientError", 503))
    # ...but an unknown code with a 4xx status is fatal.
    assert not is_recoverable(_client_error("SomeNovelError", 400))


def test_fatal_for_non_transient_botocore_errors():
    # A BotoCoreError that is NOT a connection/timeout/endpoint type must be fatal.
    from botocore.exceptions import NoCredentialsError, ParamValidationError
    assert not is_recoverable(NoCredentialsError())
    assert not is_recoverable(ParamValidationError(report="bad param"))


def test_provider_auth_error_is_not_retryable_but_unavailable_is():
    # a Bedrock access-denial mapped to ProviderAuthError must NOT auto-retry (it won't
    # heal), while ProviderUnavailableError (transient) still does.
    assert not is_recoverable(ProviderAuthError("bedrock denied access to model X"))
    assert is_recoverable(ProviderUnavailableError("couldn't reach bedrock"))


def test_backoff_full_jitter_formula_and_cap():
    d0 = backoff_delay(0, base=1.0, cap=20.0, rand=lambda: 1.0)  # 1 * min(20, 1) = 1
    d1 = backoff_delay(1, base=1.0, cap=20.0, rand=lambda: 1.0)  # 1 * min(20, 2) = 2
    d5 = backoff_delay(5, base=1.0, cap=20.0, rand=lambda: 1.0)  # 1 * min(20, 32) = 20 (capped)
    assert d0 == 1.0 and d1 == 2.0 and d5 == 20.0
    assert backoff_delay(3, base=1.0, cap=20.0, rand=lambda: 0.0) == 0.0
    assert backoff_delay(3, base=1.0, cap=20.0, rand=lambda: 0.5) == 4.0  # 0.5 * 8
