"""Open-redirect fence for post-login return-to (`next`) paths.

An attacker who controls `next` must never be able to bounce a freshly-authenticated user to an
external origin (OWASP "Unvalidated Redirects and Forwards"). `safe_next` accepts ONLY a root-
relative same-origin path and falls back to "/" for anything else. It is pure + idempotent, so it
can be applied both at entry (when stashing) and at use (before redirecting) — defense in depth.
The OAuth consent flow reuses this same fence for its resume-after-login redirect.
"""
from __future__ import annotations


def safe_next(raw: str | None) -> str:
    """Return `raw` iff it is a SAFE same-origin ROOT-RELATIVE path, else "/".

    Accept: a single leading "/" followed by a char that is NOT another "/" or "\\" (both make the
    value protocol-relative -> external once the browser/proxy normalizes it), and thereafter only
    PRINTABLE ASCII (0x20-0x7e). Reject: absolute URLs (any scheme), scheme-relative "//host",
    backslash variants, and anything containing a control char or ANY non-printable-ASCII char.
    "/" itself is accepted.

    Why printable-ASCII-only (not just CR/LF/NUL): a browser applies the WHATWG URL "remove ASCII
    tab/newline" step to a LITERAL tab/CR/LF, so a raw "/\\t/evil.com" would normalize to
    "//evil.com" -> external. The two current sinks route this through Starlette's Location encoder
    (which percent-encodes it, defeating the trick), but this fence is REUSED (the OAuth consent
    resume) and must be self-sufficient -- never depend on a downstream encoder. A printable-ASCII
    rule is the simplest self-contained form that closes the entire control/whitespace/format-char
    class (tab, VT/FF, NEL, LS/PS, NBSP, BOM, ideographic space, ...) at once, and it costs nothing
    real: a legitimate return-to originates from the frontend as encodeURIComponent(location.pathname
    + search), and browsers percent-encode any non-ASCII in a path, so a genuine `next` is always
    printable ASCII after the framework's single decode. Decisions are made on that DECODED string
    (no re-decoding), so %2F only ever appears already-decoded as "/"."""
    if not raw:
        return "/"
    s = raw.strip()
    if not s.startswith("/"):
        return "/"                       # relative/scheme/bare-host — never same-origin-guaranteed
    if s.startswith("//") or s.startswith("/\\"):
        return "/"                       # protocol-relative -> external
    if "\\" in s:
        return "/"                       # any backslash: browsers/proxies fold "\" -> "/"
    # Printable-ASCII-only: rejects the whole control range (CR/LF/NUL split headers; TAB/CR/LF are
    # browser-stripped mid-URL -> "//evil") AND every non-ASCII whitespace/format char (NBSP, BOM,
    # LS/PS, ...) in one rule — self-contained, no reliance on a downstream encoder (see docstring).
    if not all(0x20 <= ord(c) <= 0x7e for c in s):
        return "/"
    return s
