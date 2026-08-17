"""Red-team remediation — ASGI-level unit tests for `_coerce_register_public_only`.

These drive the DCR /register coercion wrapper DIRECTLY at the ASGI protocol level (fake inner_asgi
+ scope + receive + send), because the two failure modes under test can only be triggered there —
TestClient (tests/test_oauth_dcr_e2e.py, the real-route happy-path proof) cannot emit a mid-body
`http.disconnect` and won't surface a raw RecursionError as anything but a 500.

Covered (both confirmed MEDIUM findings):
  * M3 — the http.disconnect branch must apply the SAME public-only coercion as the normal
    end-of-stream path (a client that streams a confidential-method body then hangs up must NOT
    reach the SDK with token_endpoint_auth_method="client_secret_post").
  * M4 — a deeply-nested JSON body (RecursionError, NOT a ValueError subclass) must become a clean
    RFC 7591 400, not a raw 500; and an oversized body must be rejected before json.loads so an
    unauthenticated client can't stream gigabytes at /register.

Async-test mechanism mirrors the suite convention (test_oauth_provider.py / test_mcp_e2e.py): a SYNC
test function driving the async ASGI app via asyncio.run(...). No async framework is wired.
"""

from __future__ import annotations

import asyncio
import json

from stoa.mcp.server import _MAX_REGISTER_BODY, _coerce_register_public_only


# --- tiny ASGI harness (queued receive + capturing send + a recording inner app) --------------

def _queue_receive(messages):
    """An async ASGI `receive` yielding the queued messages in order, then http.disconnect forever."""
    q = list(messages)

    async def _receive():
        return q.pop(0) if q else {"type": "http.disconnect"}

    return _receive


def _capture_send():
    """A `send` collecting the ASGI response events; returns (send, events)."""
    events: list[dict] = []

    async def _send(message):
        events.append(message)

    return _send, events


def _recording_inner_asgi():
    """A fake SDK handler: drains its receive channel, records the exact body + scope it was handed,
    then emits a minimal 201 (so the wrapper's happy-path send is exercised end-to-end)."""
    record: dict = {"called": False, "body": b"", "scope": None}

    async def _app(scope, receive, send):
        record["called"] = True
        record["scope"] = scope
        body = b""
        while True:
            msg = await receive()
            if msg["type"] == "http.request":
                body += msg.get("body", b"")
                if not msg.get("more_body", False):
                    break
            else:  # http.disconnect
                break
        record["body"] = body
        await send({"type": "http.response.start", "status": 201, "headers": []})
        await send({"type": "http.response.body", "body": b'{"ok":true}'})

    return _app, record


def _post_scope(headers=None):
    return {
        "type": "http",
        "method": "POST",
        "path": "/register",
        "headers": headers if headers is not None else [(b"content-type", b"application/json")],
    }


def _status_and_json(events):
    start = next(e for e in events if e["type"] == "http.response.start")
    body = b"".join(e.get("body", b"") for e in events if e["type"] == "http.response.body")
    return start["status"], (json.loads(body) if body else None)


# --- M3: the disconnect path must coerce identically to the normal end-of-stream path ----------

def test_m3_disconnect_body_is_coerced_public_only():
    """A confidential-method body streamed then TRUNCATED BY A DISCONNECT must still reach the SDK
    coerced to token_endpoint_auth_method="none". FAIL-FIRST against the pre-fix code: the disconnect
    branch forwarded the accumulated body UNCOERCED, so the inner app would see "client_secret_post"."""
    inner, record = _recording_inner_asgi()
    app = _coerce_register_public_only(inner)
    body = json.dumps({
        "redirect_uris": ["http://localhost:8080/cb"],
        "token_endpoint_auth_method": "client_secret_post",  # confidential — must be coerced away
    }).encode()
    receive = _queue_receive([
        {"type": "http.request", "body": body, "more_body": True},  # more coming...
        {"type": "http.disconnect"},                                # ...but the client hangs up
    ])
    send, _events = _capture_send()

    asyncio.run(app(_post_scope(), receive, send))

    assert record["called"], "the SDK handler should still run on a mid-body disconnect with a body"
    assert json.loads(record["body"])["token_endpoint_auth_method"] == "none", record["body"]


def test_m3_empty_disconnect_returns_clean_400_not_crash():
    """An immediate disconnect with NO body → clean RFC 7591 400 (empty body → json path is None →
    the clean-400 branch), the SDK handler is never invoked, and nothing raises."""
    inner, record = _recording_inner_asgi()
    app = _coerce_register_public_only(inner)
    receive = _queue_receive([{"type": "http.disconnect"}])
    send, events = _capture_send()

    asyncio.run(app(_post_scope(), receive, send))

    status, payload = _status_and_json(events)
    assert status == 400, events
    assert payload["error"] == "invalid_client_metadata", payload
    assert not record["called"], "no body → the SDK handler must not be reached"


# --- M4: deeply-nested JSON (RecursionError) and oversized bodies → clean 400, no raw 500 -------

def test_m4_deeply_nested_json_becomes_clean_400():
    """A deeply-nested body raises RecursionError inside json.loads (NOT a ValueError subclass).
    FAIL-FIRST against the pre-fix `except (ValueError, TypeError)`: the RecursionError escaped the
    wrapper → asyncio.run raises (a raw 500 in production). After the fix it's a clean 400. The body
    (40 KiB) is under _MAX_REGISTER_BODY, so this exercises the broadened except, not the size cap."""
    inner, record = _recording_inner_asgi()
    app = _coerce_register_public_only(inner)
    body = b"[" * 40000
    assert len(body) < _MAX_REGISTER_BODY  # under the cap → we must reach (and survive) json.loads
    receive = _queue_receive([{"type": "http.request", "body": body, "more_body": False}])
    send, events = _capture_send()

    asyncio.run(app(_post_scope(), receive, send))  # must NOT raise

    status, payload = _status_and_json(events)
    assert status == 400, events
    assert payload["error"] == "invalid_client_metadata", payload
    assert not record["called"], "an unparseable body must never reach the SDK handler"


def test_m4_oversized_body_rejected_before_parse():
    """A single body over _MAX_REGISTER_BODY → clean 400, and the SDK handler is never invoked (we
    short-circuit BEFORE json.loads). FAIL-FIRST against the pre-fix code: no cap → the (valid) JSON
    parsed, was coerced, and was forwarded to the inner app (201)."""
    inner, record = _recording_inner_asgi()
    app = _coerce_register_public_only(inner)
    body = b'{"x":"' + b"a" * 70000 + b'"}'  # valid JSON, ~70 KiB > 64 KiB cap
    assert len(body) > _MAX_REGISTER_BODY
    receive = _queue_receive([{"type": "http.request", "body": body, "more_body": False}])
    send, events = _capture_send()

    asyncio.run(app(_post_scope(), receive, send))

    status, payload = _status_and_json(events)
    assert status == 400, events
    assert payload["error"] == "invalid_client_metadata", payload
    assert not record["called"], "an oversized body must be rejected before the SDK handler"


def test_m4_oversized_streamed_body_short_circuits_during_accumulation():
    """Two chunks each under the cap but jointly over it → rejected during accumulation (proving the
    cap is enforced as bytes arrive, not only after a full buffer), a clean 400, SDK never invoked."""
    inner, record = _recording_inner_asgi()
    app = _coerce_register_public_only(inner)
    chunk = b"a" * 40000  # 40 KiB each; 80 KiB total > 64 KiB cap
    receive = _queue_receive([
        {"type": "http.request", "body": b'{"x":"' + chunk, "more_body": True},
        {"type": "http.request", "body": chunk + b'"}', "more_body": False},
    ])
    send, events = _capture_send()

    asyncio.run(app(_post_scope(), receive, send))

    status, payload = _status_and_json(events)
    assert status == 400, events
    assert not record["called"], "an oversized streamed body must be rejected before the SDK handler"


# --- Regression: the normal happy path + the OPTIONS/non-POST passthrough must be untouched ------

def test_regression_normal_post_is_coerced_and_content_length_fixed():
    """A normal small valid POST (more_body=False) → SDK handler receives it coerced to "none" with
    a Content-Length matching the mutated body. Guards the unchanged happy path."""
    inner, record = _recording_inner_asgi()
    app = _coerce_register_public_only(inner)
    body = json.dumps({
        "redirect_uris": ["http://localhost:8080/cb"],
        "token_endpoint_auth_method": "client_secret_post",
    }).encode()
    receive = _queue_receive([{"type": "http.request", "body": body, "more_body": False}])
    send, _events = _capture_send()

    asyncio.run(app(_post_scope(), receive, send))

    assert record["called"]
    assert json.loads(record["body"])["token_endpoint_auth_method"] == "none", record["body"]
    hdrs = dict(record["scope"]["headers"])
    assert hdrs[b"content-length"] == str(len(record["body"])).encode(), hdrs


def test_regression_options_passes_straight_through_untouched():
    """A non-POST (CORS OPTIONS preflight) is handed to the inner app with the ORIGINAL scope +
    receive + send, unmodified — the wrapper only intercepts POST."""
    inner, record = _recording_inner_asgi()
    app = _coerce_register_public_only(inner)
    scope = {"type": "http", "method": "OPTIONS", "path": "/register",
             "headers": [(b"origin", b"https://client.example.com")]}
    receive = _queue_receive([{"type": "http.request", "body": b"", "more_body": False}])
    send, _events = _capture_send()

    asyncio.run(app(scope, receive, send))

    assert record["called"]
    assert record["scope"] is scope, "OPTIONS must pass the exact scope object through untouched"
