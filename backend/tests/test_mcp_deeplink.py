"""Unit + LIGHTWEIGHT red-team tests for the stoa_url deep-link boundary (D9/D13).

The three D13 core checks map to test groups here:
  1. Content-in-URL — no document/LLM byte can reach ANY URL component (structural: ids-only).
  2. Scheme injection — javascript:/data:/file:/vbscript: (and non-loopback http) rejected.
  3. Cross-tenant leak — covered at the tool/response level (test_mcp_tools_read / trace tests); the
     boundary here proves the URL itself can't smuggle attacker bytes or a foreign scheme/host.
"""
from __future__ import annotations

import uuid

import pytest

from stoa.mcp.deeplink import (
    UnsafeSourceUrl,
    assert_internal_https_url,
    build_source_url,
    public_origin_for,
)

ORIGIN = "https://stoa.example.com"
BID = uuid.uuid4()
SID = uuid.uuid4()


# --- build_source_url: the happy path is a fixed, well-formed internal https URL ------------------

def test_build_source_url_well_formed():
    url = build_source_url(public_origin=ORIGIN, brain_id=BID, source_id=SID, passage=3)
    assert url == f"{ORIGIN}/brains/{BID}/sources/{SID}#passage-3"


def test_build_source_url_without_passage_has_no_fragment():
    url = build_source_url(public_origin=ORIGIN, brain_id=BID, source_id=SID)
    assert url == f"{ORIGIN}/brains/{BID}/sources/{SID}"
    assert "#" not in url


def test_build_source_url_accepts_canonical_uuid_strings():
    url = build_source_url(public_origin=ORIGIN, brain_id=str(BID), source_id=str(SID))
    assert str(BID) in url and str(SID) in url


def test_build_source_url_strips_trailing_slash_on_origin():
    url = build_source_url(public_origin=ORIGIN + "/", brain_id=BID, source_id=SID)
    assert url == f"{ORIGIN}/brains/{BID}/sources/{SID}"


# --- RED-TEAM CHECK 1: content-in-URL is structurally impossible ----------------------------------
# A poisoned document's title / claim text / crafted path can NEVER become a URL component, because
# build_source_url coerces every id to a real UUID and refuses anything else.

@pytest.mark.parametrize("evil", [
    "Q3 report",                                   # a plausible source title
    "../../etc/passwd",                            # path traversal
    "abc' onmouseover='alert(1)",                  # attribute-break attempt
    "https://attacker.example/leak?x=",            # a whole injected URL
    "javascript:alert(1)",                         # a scheme as the "id"
    "3f0e1c2b-not-a-uuid",                         # uuid-ish but invalid
    "",                                            # empty
    "  ",                                          # whitespace
    "%2e%2e%2f",                                    # encoded traversal
    "1e9f0000-0000-0000-0000-00000000000",         # too short by one
])
def test_build_source_url_rejects_non_uuid_brain(evil):
    with pytest.raises(UnsafeSourceUrl):
        build_source_url(public_origin=ORIGIN, brain_id=evil, source_id=SID)


@pytest.mark.parametrize("evil", [
    "Some Source Title.pdf",
    "<img src=x onerror=fetch('//evil')>",
    "‮evil",                                   # bidi override
    "sid#passage-1',(select",                        # sql/anchor smuggle
])
def test_build_source_url_rejects_non_uuid_source(evil):
    with pytest.raises(UnsafeSourceUrl):
        build_source_url(public_origin=ORIGIN, brain_id=BID, source_id=evil)


@pytest.mark.parametrize("evil_passage", [
    "1; DROP TABLE",   # not an int
    "0#frag",          # not an int
    -1,                # negative
    True,              # bool is not an acceptable int here
    1.5,               # float
])
def test_build_source_url_rejects_bad_passage(evil_passage):
    with pytest.raises(UnsafeSourceUrl):
        build_source_url(public_origin=ORIGIN, brain_id=BID, source_id=SID, passage=evil_passage)


def test_build_source_url_requires_origin():
    with pytest.raises(UnsafeSourceUrl):
        build_source_url(public_origin="", brain_id=BID, source_id=SID)


# --- RED-TEAM CHECK 2: scheme injection is rejected by the boundary -------------------------------

@pytest.mark.parametrize("bad", [
    "javascript:alert(1)",
    "JavaScript:alert(1)",
    "data:text/html;base64,PHNjcmlwdD4=",
    "file:///etc/passwd",
    "vbscript:msgbox(1)",
    "ftp://stoa.example.com/x",
    "  javascript:alert(1)",                         # leading-space obfuscation
])
def test_assert_rejects_dangerous_schemes(bad):
    with pytest.raises(UnsafeSourceUrl):
        assert_internal_https_url(bad, allowed_origin=ORIGIN)


def test_assert_rejects_non_loopback_http():
    with pytest.raises(UnsafeSourceUrl):
        assert_internal_https_url("http://stoa.example.com/brains/x", allowed_origin=ORIGIN)


def test_assert_allows_loopback_http_for_dev():
    dev = "http://localhost:8000"
    url = f"{dev}/brains/{BID}/sources/{SID}"
    assert assert_internal_https_url(url, allowed_origin=dev) == url


def test_assert_rejects_wrong_host():
    # exact-match host: a look-alike / different host is rejected even over https.
    with pytest.raises(UnsafeSourceUrl):
        assert_internal_https_url("https://attacker.example.com/brains/x", allowed_origin=ORIGIN)


def test_assert_rejects_subdomain_of_allowed_host():
    with pytest.raises(UnsafeSourceUrl):
        assert_internal_https_url("https://evil.stoa.example.com/x", allowed_origin=ORIGIN)


def test_assert_rejects_userinfo_confusion():
    # https://stoa.example.com@attacker/ — the real host is attacker; must reject.
    with pytest.raises(UnsafeSourceUrl):
        assert_internal_https_url(
            "https://stoa.example.com@attacker.example.com/brains/x", allowed_origin=ORIGIN)


def test_assert_rejects_port_mismatch():
    with pytest.raises(UnsafeSourceUrl):
        assert_internal_https_url("https://stoa.example.com:8443/x", allowed_origin=ORIGIN)


@pytest.mark.parametrize("ctrl", ["\n", "\r", "\t", "\x00", " ", "\x1b"])
def test_assert_rejects_control_and_whitespace(ctrl):
    url = f"{ORIGIN}/brains/{BID}{ctrl}/sources/{SID}"
    with pytest.raises(UnsafeSourceUrl):
        assert_internal_https_url(url, allowed_origin=ORIGIN)


def test_assert_rejects_when_no_origin_configured():
    with pytest.raises(UnsafeSourceUrl):
        assert_internal_https_url(f"{ORIGIN}/x", allowed_origin="")


# --- public_origin_for resolution -----------------------------------------------------------------

def test_public_origin_prefers_configured():
    from stoa.config import Settings
    s = Settings(auth_public_origin="https://demo.example.com")
    assert public_origin_for(s) == "https://demo.example.com"


def test_public_origin_falls_back_to_oidc_redirect():
    from stoa.config import Settings
    s = Settings(auth_public_origin="",
                 auth_oidc_redirect_url="https://demo2.example.com/api/auth/callback")
    assert public_origin_for(s) == "https://demo2.example.com"


def test_public_origin_empty_when_nothing_resolves():
    from stoa.config import Settings
    s = Settings(auth_public_origin="", auth_oidc_redirect_url="")
    assert public_origin_for(s) == ""
