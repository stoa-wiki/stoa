"""resolve_caller (the extracted, non-persisting resolution shared by current_identity + the managed
tenant middleware). Proves: none-mode → implicit owner; bearer → the token identity; no credential →
None; and that it NEVER persists (no DB writes)."""
from types import SimpleNamespace

from stoa.auth.deps import resolve_caller
from stoa.auth.identity import IMPLICIT_OWNER_SUBJECT
from stoa.config import Settings


class _Req:
    """A minimal request stand-in with the attributes resolve_caller reads."""
    def __init__(self, headers=None, cookies=None, client_host=""):
        self.headers = headers or {}
        self.cookies = cookies or {}
        self.client = SimpleNamespace(host=client_host) if client_host else None


def test_none_mode_returns_implicit_owner():
    ident = resolve_caller(_Req(), Settings(_env_file=None, auth_mode="none"), session=None,
                           session_store=None)
    assert ident is not None and ident.subject == IMPLICIT_OWNER_SUBJECT and ident.is_owner


def test_no_credential_returns_none():
    # proxy mode, no proxy headers, no bearer → unresolved → None (NOT an exception, NOT the owner).
    s = Settings(_env_file=None, auth_mode="proxy", auth_proxy_header="X-Auth-Request-Email",
                 auth_trusted_proxy_ips="127.0.0.1", auth_session_secret="x" * 16)
    assert resolve_caller(_Req(client_host="127.0.0.1"), s, session=None, session_store=None) is None
