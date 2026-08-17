import pytest
from stoa.auth.redirect import safe_next


@pytest.mark.parametrize("raw,expected", [
    # Accepted — safe same-origin relative paths (returned unchanged).
    ("/", "/"),
    ("/ingest", "/ingest"),
    ("/brains/abc-123?upload=1", "/brains/abc-123?upload=1"),
    ("/brains/x?a=1&b=2#frag", "/brains/x?a=1&b=2#frag"),
    ("/@handle", "/@handle"),                 # a path segment starting with @ is NOT a host → safe
    # Empty / missing → safe default.
    ("", "/"),
    (None, "/"),
    ("   ", "/"),
])
def test_safe_next_accepts_relative_paths_and_defaults(raw, expected):
    assert safe_next(raw) == expected


@pytest.mark.parametrize("raw", [
    "//evil.com",                 # protocol-relative → external
    "//user@evil.com",            # protocol-relative with userinfo
    "https://evil.com",           # absolute URL
    "http://evil.com/x",
    "HTTPS://evil.com",           # scheme case-insensitivity
    "javascript:alert(1)",        # scheme, no leading slash
    "data:text/html,x",
    "/\\evil.com",                # backslash → browsers fold to //
    "\\\\evil.com",               # double backslash
    "/\\/evil.com",
    "\\evil.com",
    "evil.com",                   # no leading slash (relative → could resolve off-base)
    "://evil.com",
    "/x\r\nLocation: http://evil.com",   # CRLF header injection
    "/x\nSet-Cookie: y",
    "/x\x00y",                    # NUL
    " //evil.com",                # leading-space evasion (stripped, then //)
    # Browser-stripped / control-char class (red-team hardening): a browser applies the WHATWG
    # "remove ASCII tab/newline" step to a LITERAL tab/CR/LF during URL parsing, so a raw "/\t/evil"
    # in an un-encoded sink normalizes to "//evil" → external. The fence must reject these itself
    # (not rely on a downstream percent-encoder), since safe_next is reused by the OAuth flow in sinks that may
    # not encode. The fence is printable-ASCII-only, so it rejects the whole C0/DEL control range,
    # the unicode line/para separators, AND any non-ASCII whitespace/format char.
    "/\t/evil.com",               # TAB — browser strips → //evil.com
    "/\x0b/evil.com",             # vertical tab
    "/\x0c/evil.com",             # form feed
    "/\x01/evil.com",             # arbitrary C0 control
    "/\x1f/evil.com",             # C0 control (unit separator)
    "/\x7f/evil.com",             # DEL
    "/\u2028/evil.com",           # unicode line separator
    "/\u2029/evil.com",           # unicode paragraph separator
    "/\x85/evil.com",             # NEL (C1 next-line)
    # Non-ASCII whitespace/format chars: not browser-stripped (so not a live open redirect), but a
    # self-sufficient printable-ASCII fence rejects them — no legitimate frontend-originated path
    # carries raw non-ASCII (the browser percent-encodes it), so these are always crafted.
    "/\xa0/evil.com",             # non-breaking space
    "/\u3000/evil.com",           # ideographic space
    "/\ufeff/evil.com",           # BOM / zero-width no-break space
    "/\u200b/evil.com",           # zero-width space
])
def test_safe_next_rejects_open_redirect_vectors(raw):
    assert safe_next(raw) == "/"


def test_safe_next_rejects_decoded_double_slash():
    # The framework hands us the DECODED query value, so a client sending %2F%2Fevil.com arrives as
    # "//evil.com" — which must be rejected. (This documents the trust boundary: we validate the
    # decoded string, and %2F only ever decodes to '/', never bypasses the leading-// check.)
    assert safe_next("//evil.com") == "/"
