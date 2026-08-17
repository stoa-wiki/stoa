from stoa.ingest.runner import _user_message_for
from stoa.providers.errors import ProviderAuthError, ProviderUnavailableError


def test_runner_surfaces_provider_error_message():
    msg = _user_message_for(ProviderAuthError("OpenAI rejected the credentials — check the key."))
    assert "OpenAI" in msg and "key" in msg


def test_runner_surfaces_unavailable_message():
    msg = _user_message_for(ProviderUnavailableError("Couldn't reach ollama at http://localhost:11434."))
    assert "ollama" in msg.lower()
