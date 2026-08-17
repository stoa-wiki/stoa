from stoa.ingest.retry import is_recoverable
from stoa.providers.errors import (
    ProviderAuthError, ProviderModelNotFoundError, ProviderUnavailableError,
)


def test_provider_unavailable_is_recoverable():
    assert is_recoverable(ProviderUnavailableError("rate limited")) is True


def test_provider_auth_error_is_not_recoverable():
    # a bad key won't fix itself on retry — surface it, don't loop
    assert is_recoverable(ProviderAuthError("bad key")) is False


def test_provider_model_not_found_is_not_recoverable():
    assert is_recoverable(ProviderModelNotFoundError("no such model")) is False
