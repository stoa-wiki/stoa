#!/usr/bin/env bash
# =============================================================================
# stoa MCP smoke test — the mounted /mcp server over REAL Streamable HTTP + a real PAT
# =============================================================================
#
# WHAT IT PROVES (end-to-end, against a REAL running stack over REAL HTTP — the unit tests use the
# `fake` provider + in-process calls and can be green while the real transport / HTTP-auth path is
# broken; this drives the wire):
#
#   1. /mcp is REACHABLE over real Streamable HTTP  — an MCP `initialize` handshake completes.
#   2. AUTH IS ENFORCED at the transport (auth mode) — NO bearer and a BAD bearer are both rejected
#      (401), a VALID scoped PAT is accepted. Proves StoaTokenVerifier is wired into the mount.
#   3. The LEAN-5 TOOL SURFACE lists — tools/list returns exactly the 5 stoa tools by name:
#      stoa_ask, stoa_list_brains, stoa_lookup_entity, stoa_ingest_document, stoa_ingest_status.
#   4. stoa_list_brains returns the caller's VISIBLE set — the seeded throwaway brain shows.
#   5. stoa_ask returns a well-formed answer object over the transport (answer string + citations
#      list, no tool error). Under a REAL LLM the answer is non-empty AND cited; under the `fake`
#      provider against an empty brain the answer may be empty + 0 citations — that half is a SOFT
#      (real-LLM) check, since the real cited answer is the step-5 real-loop check, not this test.
#   6. THE AUTO-WRITE TOGGLE INVARIANT (the load-bearing MCP write contract):
#        (a) auto_write OFF → stoa_ingest_document returns review_required=TRUE (HARD: the staging
#            POSTURE), and — under a REAL LLM — the job reaches awaiting_review==true (STAGED, not
#            committed). The awaiting_review reach is SOFT under `fake` (the fake LLM cannot extract
#            a graph, so the analyze job terminates in `error` before staging — a documented masking
#            limitation; the graph-level proof is the step-5 real-loop check).
#        (b) flip auto_write ON via the owner path → the NEXT ingest returns review_required=FALSE
#            (HARD) and NEVER enters awaiting_review (HARD — an auto job awaiting review is a real bug
#            in any mode); reaching a committed/succeeded terminal state is the SOFT real-LLM half.
#      Proves the server reads the write posture SERVER-SIDE from the brain (there is no tool
#      parameter for it) and honors it over the real transport.
#
# HARD vs SOFT (why some checks are soft here): this script runs itself with the `fake` LLM when it
# boots its own server (no AWS in the smoke env), which passes the transport/auth/routing/posture
# proof but CANNOT build a knowledge graph. Assertions that need a real extraction (a cited answer,
# a staged plan, a committed graph) are SOFT under `fake` (reported as NOTE, don't fail the run) and
# HARD under a real LLM. Point STOA_MCP_URL at a Bedrock-backed server (or export
# STOA_LLM_PROVIDER=bedrock) to run every check as HARD — that is the operator's step-5 real-loop use.
#
# CAVEAT — THIS SMOKE TEST RUNS AGAINST localhost, so it does NOT exercise the PROXIED-Host path:
#   The MCP SDK's transport-security (DNS-rebinding) Host check defaults to a LOCALHOST-ONLY
#   allowlist. Behind CloudFront->ALB the forwarded Host is NOT localhost, so that default 421s real
#   clients (the 2026-07-09 hotfix: configure STOA_MCP_ALLOWED_HOSTS). Because this script only ever
#   hits http://localhost:<port>/mcp, the localhost-only default stayed GREEN here while the deploy
#   was 421-broken — which is exactly why the bug slipped through. The real regression guard for the
#   proxied Host lives in the pytest behavioral tests (tests/test_mcp_transport_security.py: an
#   authenticated POST with a non-localhost Host must NOT 421). Section 2b below adds a cheap
#   opportunistic check when STOA_MCP_ALLOWED_HOSTS is set, but the pytest test is the authoritative
#   guard. If you point STOA_MCP_URL at the deployed CloudFront URL, this whole script DOES exercise
#   the proxied path end-to-end.
#
# HOW THE PAT IS OBTAINED (an intentional, documented shortcut — read this):
#   Minting a PAT via `POST /api/auth/tokens` requires an AUTHENTICATED SESSION (a login cookie) +
#   CSRF — i.e. the full OIDC browser flow, which a shell script cannot reproduce. This test is not
#   here to re-prove the OIDC login (that's deploy_auth_smoke.sh's job); it proves the /mcp
#   TRANSPORT + PAT AUTH + the 5 tools + the toggle invariant. So it SEEDS the PAT out-of-band:
#   a tiny in-repo python one-liner calls stoa.auth.tokens.mint_token(...) directly against the
#   same Postgres the server uses, creating a throwaway identity, a write-scoped PAT, and a
#   throwaway brain OWNED by that identity (so it lands in the identity's visible+writable set).
#   The raw PAT is then presented as the Bearer against the LIVE HTTP /mcp endpoint — exactly as a
#   real MCP client would. Nothing about the auth ENFORCEMENT is faked: the server validates the
#   PAT through StoaTokenVerifier on every call; we merely skip the browser login to create it.
#
# WHEN TO RE-RUN (touch what it tests):
#   RE-RUN on any change to: the MCP tool surface (stoa/mcp/*), the auth adapter
#   (stoa/mcp/auth.py, StoaTokenVerifier), the /mcp mount or app lifespan (stoa/api/app.py), the
#   auto-write endpoint/column, or the ingest write path (stoa/mcp/tools.py, ingest runner).
#   SKIP for changes that can't affect the MCP transport/auth/tool/write path (docs, unrelated
#   frontend, retrieval-engine internals that don't change a tool's contract) — say so explicitly.
#
#   SEE ALSO: tests/test_mcp_e2e.py (RUN_MCP_E2E) — the real-CLIENT connectivity gate. It drives the
#   Python `mcp` client over stdio + the deployed Streamable-HTTP endpoint and asserts tools/list ==
#   the lean-5 + a well-formed stoa_ask. This shell script proves the HTTP transport/auth/toggle
#   posture; test_mcp_e2e.py proves a conformant client can reach + use BOTH transports end-to-end.
#
# USAGE:
#   RUN_SMOKE=1 ./scripts/smoke/mcp_smoke.sh
#
#   Requires a Postgres reachable at STOA_DATABASE_URL (defaults to the local docker `db`:
#   postgresql+psycopg://stoa:stoa@localhost:5432/stoa) with migrations applied, and the backend
#   `uv` environment. The script BOOTS ITS OWN uvicorn (stoa.asgi:app) in AUTH_MODE=oidc with the
#   `fake` LLM — you do NOT need Docker for the app itself, only a running Postgres. It seeds a
#   throwaway identity/PAT/brain, drives /mcp, then tears ALL of it down (trap EXIT) so a re-run is
#   clean. To point at an already-running server instead of booting one, set STOA_MCP_URL and the
#   script will skip the boot (it still needs DB access to seed the PAT + brain).
#
#   Env overrides:
#     STOA_DATABASE_URL   Postgres DSN (default local docker `db`).
#     STOA_MCP_PORT       port for the script-booted uvicorn (default 8077, to avoid clashing :8000).
#     STOA_MCP_URL        full /mcp URL of an EXISTING server; set to skip booting uvicorn.
#
# EXIT: 0 = all assertions passed; non-zero = at least one failed (details printed).
# =============================================================================
set -euo pipefail

# ---- gate: no-op cleanly unless explicitly asked to run --------------------
[ "${RUN_SMOKE:-}" = "1" ] || { echo "set RUN_SMOKE=1 to run"; exit 0; }

# ---- locate the repo + backend ---------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
BACKEND_DIR="$REPO_ROOT/backend"

# ---- config ----------------------------------------------------------------
DB_URL="${STOA_DATABASE_URL:-postgresql+psycopg://stoa:stoa@localhost:5432/stoa}"
MCP_PORT="${STOA_MCP_PORT:-8077}"
MCP_URL="${STOA_MCP_URL:-http://localhost:${MCP_PORT}/mcp}"
# A fixed >=32-char secret + a dummy issuer so create_app's oidc fail-closed validation passes.
# NOT a real credential — this is a throwaway local boot; oidc mode is only chosen so the HTTP
# transport requires a PAT (auth ENFORCED). The issuer is never contacted by this test.
SESSION_SECRET="mcp-smoke-local-session-secret-abcdefghijklmnop"
OIDC_ISSUER="https://mcp-smoke.invalid/issuer"

# ---- helpers ---------------------------------------------------------------
PASS=0 FAIL=0
green() { printf '\033[32m%s\033[0m\n' "$1"; }
red()   { printf '\033[31m%s\033[0m\n' "$1"; }
ok()    { green "  PASS: $1"; PASS=$((PASS+1)); }
bad()   { red   "  FAIL: $1"; FAIL=$((FAIL+1)); }
hdr()   { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }

# ---- teardown (always runs) -------------------------------------------------
# Populated as we go so the trap tears down exactly what we created, in reverse.
UVICORN_PID=""
BRAIN_ID=""
TOKEN_ID=""
IDENTITY_ID=""
BOOTED_SERVER="no"

cleanup() {
  local rc=$?
  hdr "TEARDOWN (always runs — leaves no residue)"
  # Stop the uvicorn WE started (never touch a pre-existing :8000 dev server).
  if [ -n "$UVICORN_PID" ] && kill -0 "$UVICORN_PID" 2>/dev/null; then
    kill "$UVICORN_PID" 2>/dev/null || true
    wait "$UVICORN_PID" 2>/dev/null || true
    echo "  stopped script-booted uvicorn (pid $UVICORN_PID)"
  fi
  # Delete the throwaway brain + identity — direct DB, since we seeded them directly. Every
  # brain-scoped table (sources, jobs, nodes/claims/edges/pages, embeddings, grants) is
  # ondelete=CASCADE on brain_id, and ApiToken is CASCADE on identity_id, so deleting the brain +
  # identity cascade-cleans ALL derived rows at the DB level — including a full graph an auto-write
  # run may have committed under a real LLM. Best-effort: teardown must not itself fail the run.
  if [ -n "$IDENTITY_ID" ] || [ -n "$BRAIN_ID" ]; then
    ( cd "$BACKEND_DIR" && STOA_DATABASE_URL="$DB_URL" uv run python - <<PY 2>/dev/null || true
import os, uuid
from sqlalchemy import delete
from stoa.config import Settings
from stoa.db import make_session_factory, session_scope
from stoa.models import Brain, Identity as IdentityRow

bid = os.environ.get("SMOKE_BRAIN_ID") or ""
iid = os.environ.get("SMOKE_IDENTITY_ID") or ""
factory = make_session_factory(Settings(database_url=os.environ["STOA_DATABASE_URL"]))
with session_scope(factory) as s:
    if bid:  # cascades sources/jobs/nodes/claims/edges/pages/embeddings/grants
        s.execute(delete(Brain).where(Brain.id == uuid.UUID(bid)))
    if iid:  # cascades this identity's ApiToken(s), i.e. the seeded PAT
        s.execute(delete(IdentityRow).where(IdentityRow.id == uuid.UUID(iid)))
print("  torn down throwaway identity/PAT/brain (+ cascaded derived rows)")
PY
    )
  fi
  hdr "RESULT"
  echo "  passed: $PASS   failed: $FAIL"
  if [ "$rc" -ne 0 ] && [ "$FAIL" -eq 0 ]; then
    red "SMOKE ABORTED (setup/error before assertions completed) — exit $rc"
    exit "$rc"
  fi
  [ "$FAIL" -eq 0 ] && { green "ALL MCP SMOKE CHECKS PASSED"; exit 0; } || { red "MCP SMOKE CHECKS FAILED"; exit 1; }
}
export SMOKE_BRAIN_ID="" SMOKE_TOKEN_ID="" SMOKE_IDENTITY_ID=""
trap cleanup EXIT

echo "Repo root   : $REPO_ROOT"
echo "Backend     : $BACKEND_DIR"
echo "DB URL      : ${DB_URL%%://*}://…  (creds redacted)"
echo "MCP URL     : $MCP_URL"

# =============================================================================
hdr "0. Seed a throwaway identity + write-scoped PAT + brain (out-of-band, documented above)"
# One python call mints everything and prints three space-separated ids + the raw PAT on stdout.
# The raw PAT is high-entropy and shown once (never persisted in plaintext) — it is the Bearer.
SEED_OUT="$(cd "$BACKEND_DIR" && STOA_DATABASE_URL="$DB_URL" uv run python - <<'PY'
import os, sys, uuid
from stoa.config import Settings
from stoa.db import make_session_factory, session_scope
from stoa.repository import create_brain
from stoa.auth.tokens import mint_token
from stoa.models import Identity as IdentityRow

factory = make_session_factory(Settings(database_url=os.environ["STOA_DATABASE_URL"]))
tag = uuid.uuid4().hex[:8]
with session_scope(factory) as s:
    # A throwaway, NON-owner identity (is_owner defaults False so we never collide with the real
    # single-owner unique index). Its own brain + a write-scoped PAT give it write access.
    ident = IdentityRow(subject=f"mcp-smoke|{tag}", email=f"mcp-smoke-{tag}@invalid",
                        display_name="mcp smoke", is_owner=False)
    s.add(ident); s.flush()
    brain = create_brain(s, name=f"mcp-smoke-{tag}", description="throwaway smoke brain",
                         owner_id=ident.id); s.flush()
    raw, tok = mint_token(s, ident.id, name="mcp-smoke", scope="write"); s.flush()
    # ident_id brain_id token_id raw_pat
    sys.stdout.write(f"{ident.id} {brain.id} {tok.id} {raw}\n")
PY
)"
read -r IDENTITY_ID BRAIN_ID TOKEN_ID PAT <<<"$SEED_OUT"
export SMOKE_IDENTITY_ID="$IDENTITY_ID" SMOKE_BRAIN_ID="$BRAIN_ID" SMOKE_TOKEN_ID="$TOKEN_ID"
if [ -n "$IDENTITY_ID" ] && [ -n "$BRAIN_ID" ] && [ -n "${PAT:-}" ] && [[ "$PAT" == stoa_pat_* ]]; then
  ok "seeded identity=$IDENTITY_ID brain=$BRAIN_ID (PAT: stoa_pat_… write-scoped)"
else
  bad "seeding failed — check STOA_DATABASE_URL / migrations (out: ${SEED_OUT:-<empty>})"
  exit 2
fi

# =============================================================================
hdr "1. Boot the MCP server (uvicorn stoa.asgi:app, AUTH_MODE=oidc, fake LLM)"
if [ -n "${STOA_MCP_URL:-}" ]; then
  echo "  STOA_MCP_URL set → using an existing server at $MCP_URL (not booting one)"
else
  BOOTED_SERVER="yes"
  ( cd "$BACKEND_DIR" && \
    STOA_DATABASE_URL="$DB_URL" \
    STOA_LLM_PROVIDER=fake \
    STOA_AUTH_MODE=oidc \
    STOA_AUTH_SESSION_SECRET="$SESSION_SECRET" \
    STOA_AUTH_OIDC_ISSUER="$OIDC_ISSUER" \
    STOA_AUTH_OIDC_CLIENT_ID="${STOA_AUTH_OIDC_CLIENT_ID:-mcp-smoke-client}" \
    STOA_MCP_ALLOWED_HOSTS="${STOA_MCP_ALLOWED_HOSTS:-}" \
    exec uv run uvicorn stoa.asgi:app --host 127.0.0.1 --port "$MCP_PORT" \
      > /tmp/stoa_mcp_smoke_uvicorn.log 2>&1 ) &
  UVICORN_PID=$!
  # Poll readiness via /api/health (up to ~30s). uvicorn + lifespan (MCP session manager) must be up.
  READY="no"
  for _ in $(seq 1 60); do
    if ! kill -0 "$UVICORN_PID" 2>/dev/null; then
      break  # process died — surface the log below
    fi
    if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:${MCP_PORT}/api/health"; then
      READY="yes"; break
    fi
    sleep 0.5
  done
  if [ "$READY" = "yes" ]; then
    ok "server up on :$MCP_PORT (uvicorn pid $UVICORN_PID)"
  else
    bad "server did not become ready on :$MCP_PORT (last 20 log lines below)"
    tail -n 20 /tmp/stoa_mcp_smoke_uvicorn.log 2>/dev/null | sed 's/^/    /' || true
    exit 2
  fi
fi

# =============================================================================
hdr "2. Auth is enforced at the transport: no/bad bearer → 401, valid PAT accepted"
# A raw POST to /mcp with NO Authorization header must be rejected (401) in oidc mode. We assert on
# the HTTP status only (the JSON-RPC body is irrelevant when auth fails at the transport).
# NOTE: the transport lives at /mcp/ (streamable_http_path="/" under the /mcp mount), so a POST to
# the slashless /mcp first gets a 307 → /mcp/ (Starlette's redirect_slashes). A real MCP client
# follows it; we pass -L so the same slashless URL the operator hands us works, then assert the
# post-redirect status is 401. (401 comes from StoaTokenVerifier via the SDK's auth middleware.)
NO_AUTH_CODE="$(curl -s -L -o /dev/null -w '%{http_code}' --max-time 15 \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -X POST "$MCP_URL" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' || echo 000)"
[ "$NO_AUTH_CODE" = "401" ] && ok "no-bearer POST /mcp → 401 (auth enforced)" \
  || bad "no-bearer POST /mcp → $NO_AUTH_CODE (expected 401)"

BAD_AUTH_CODE="$(curl -s -L -o /dev/null -w '%{http_code}' --max-time 15 \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -H 'Authorization: Bearer stoa_pat_not_a_real_token' \
  -X POST "$MCP_URL" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' || echo 000)"
[ "$BAD_AUTH_CODE" = "401" ] && ok "bad-bearer POST /mcp → 401 (invalid PAT rejected)" \
  || bad "bad-bearer POST /mcp → $BAD_AUTH_CODE (expected 401)"

# --- 2b. Proxied-Host guard (opportunistic; only when STOA_MCP_ALLOWED_HOSTS is set) -----------
# The 2026-07-09 hotfix: the MCP SDK's DNS-rebinding Host check defaults to localhost-only and 421s
# a non-localhost Host (what CloudFront->ALB forwards). This script normally hits localhost, so it
# does NOT exercise that path (see the CAVEAT in the header). When the operator sets
# STOA_MCP_ALLOWED_HOSTS (the deploy sets "*"), the booted server was configured with it, so we can
# cheaply prove a spoofed non-localhost Host is NOT rejected 421 at the transport. We send NO bearer,
# so the expected result is 401 (auth runs first) — the load-bearing assertion is simply "!= 421".
# The authoritative regression guard is tests/test_mcp_transport_security.py (an AUTHENTICATED
# non-localhost-Host request that reaches the Host check); this is a fast wire-level sanity echo.
if [ -n "${STOA_MCP_ALLOWED_HOSTS:-}" ]; then
  HOST_CODE="$(curl -s -L -o /dev/null -w '%{http_code}' --max-time 15 \
    -H 'Host: something.cloudfront.net' \
    -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
    -X POST "$MCP_URL" \
    -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' || echo 000)"
  [ "$HOST_CODE" != "421" ] \
    && ok "non-localhost Host (STOA_MCP_ALLOWED_HOSTS set) → $HOST_CODE, not 421 (proxied-Host path OK)" \
    || bad "non-localhost Host → 421 despite STOA_MCP_ALLOWED_HOSTS='$STOA_MCP_ALLOWED_HOSTS' (the deployed bug)"
else
  echo "  NOTE: STOA_MCP_ALLOWED_HOSTS unset → skipping proxied-Host check (localhost-only; see header CAVEAT)."
fi

# =============================================================================
hdr "3-6. Drive /mcp with a real MCP client (initialize, tools/list, tools/call) using the PAT"
# The whole authenticated flow runs in ONE python MCP client session (streamable-http transport),
# so the assertions share one initialized connection. The script's exit code reflects the client's:
# it prints ASSERT lines the shell turns into PASS/FAIL, and exits non-zero on any hard failure.
# SMOKE_LLM tells the client which provider the server booted with. When the script boots its own
# server it uses the `fake` LLM (no AWS here), which CANNOT extract a knowledge graph — so the deep
# graph-state assertions (awaiting_review==true / never-awaited) are treated as a documented masking
# limitation under `fake` and become soft notes; the review_required POSTURE flag stays strict in
# both modes (that's the transport-level contract this test owns). Under a real LLM (operator points
# STOA_MCP_URL at a Bedrock-backed server, or exports SMOKE_LLM=bedrock) they are HARD assertions.
SMOKE_LLM="${STOA_LLM_PROVIDER:-fake}"
[ -n "${STOA_MCP_URL:-}" ] && SMOKE_LLM="${STOA_LLM_PROVIDER:-real}"  # existing server: trust env or assume real
CLIENT_OUT="$(cd "$BACKEND_DIR" && \
  SMOKE_MCP_URL="$MCP_URL" SMOKE_PAT="$PAT" SMOKE_BRAIN_ID="$BRAIN_ID" SMOKE_LLM="$SMOKE_LLM" \
  STOA_DATABASE_URL="$DB_URL" MCP_APP_PORT="$MCP_PORT" \
  uv run python - <<'PY'
import asyncio, json, os, sys, time
import urllib.request

MCP_URL = os.environ["SMOKE_MCP_URL"]
PAT = os.environ["SMOKE_PAT"]
BRAIN_ID = os.environ["SMOKE_BRAIN_ID"]
PORT = os.environ["MCP_APP_PORT"]
FAKE_LLM = os.environ.get("SMOKE_LLM", "fake") == "fake"

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

EXPECTED_TOOLS = {
    "stoa_ask", "stoa_list_brains", "stoa_lookup_entity",
    "stoa_ingest_document", "stoa_ingest_status",
}

results = []  # (kind, ok: bool, message: str)  kind in {"hard","soft"}
def check(cond, msg):
    results.append(("hard", bool(cond), msg))
def soft(cond, msg):
    # A soft check under the `fake` LLM (documented masking limitation) — a HARD check under a real
    # LLM. Never fails the run when FAKE_LLM; always reported so the operator sees what happened.
    results.append(("soft" if FAKE_LLM else "hard", bool(cond), msg))

def _content_json(res):
    """Structured tool output as a dict: prefer structuredContent, else parse the text block."""
    sc = getattr(res, "structuredContent", None)
    if isinstance(sc, dict):
        return sc
    for block in getattr(res, "content", []) or []:
        txt = getattr(block, "text", None)
        if txt:
            try:
                return json.loads(txt)
            except Exception:
                pass
    return {}

async def call(session, name, args=None):
    res = await session.call_tool(name, args or {})
    if getattr(res, "isError", False):
        # Surface the tool error text for diagnosis; return it so callers can assert.
        txt = ""
        for block in getattr(res, "content", []) or []:
            txt += getattr(block, "text", "") or ""
        return {"__error__": txt or "tool error"}
    return _content_json(res)

async def main():
    headers = {"Authorization": f"Bearer {PAT}"}
    async with streamablehttp_client(MCP_URL, headers=headers) as (read, write, _get_sid):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            check(init is not None and getattr(init, "serverInfo", None) is not None,
                  "MCP initialize handshake completed (real Streamable HTTP)")

            # --- tools/list: exactly the lean-5 surface ---
            listed = await session.list_tools()
            names = {t.name for t in listed.tools}
            check(names == EXPECTED_TOOLS,
                  f"tools/list = the lean-5 surface (got {sorted(names)})")

            # --- stoa_list_brains: the seeded brain is visible ---
            lb = await call(session, "stoa_list_brains")
            ids = {b.get("id") for b in lb.get("brains", [])}
            check(BRAIN_ID in ids,
                  f"stoa_list_brains shows the seeded brain {BRAIN_ID} (got {sorted(ids)})")

            # --- stoa_ask: the tool answers over the real transport (no tool error) ---
            # HARD: the call succeeds and returns a well-formed answer object with an `answer`
            # string + a `citations` list. The answer text may be EMPTY and citations 0 under the
            # `fake` LLM against an empty brain — that's the documented masking limitation; the
            # real non-empty CITED answer is the step-5 real-loop check, not this transport proof.
            ask = await call(session, "stoa_ask",
                             {"question": "What is in this brain?", "brain": BRAIN_ID})
            ans = ask.get("answer")
            cites = ask.get("citations")
            check("__error__" not in ask and isinstance(ans, str) and isinstance(cites, list),
                  "stoa_ask returned a well-formed answer object over the transport "
                  f"(answer_len={len(ans) if isinstance(ans, str) else 'n/a'}, "
                  f"citations={len(cites) if isinstance(cites, list) else 'n/a'}"
                  + ("; fake LLM/empty brain → empty answer OK" if FAKE_LLM else "") + ")")
            # Under a real LLM the answer must be non-empty AND cited (soft→hard by FAKE_LLM).
            soft(isinstance(ans, str) and len(ans) > 0 and isinstance(cites, list) and len(cites) > 0,
                 "stoa_ask answer is non-empty AND cited (real-LLM contract)")

            # --- structured sources[] + stoa_url deep-links over the wire ---
            # HARD: the sources[] block is present + a list (may be empty on the fake/empty brain).
            # Every stoa_url present MUST be a well-formed INTERNAL https URL, never a dangerous
            # scheme, never woven into the answer prose (structured-only). Under a real LLM the
            # answer cites, so sources[] must be non-empty AND every entry carry a valid deep-link.
            from urllib.parse import urlsplit as _urlsplit
            srcs = ask.get("sources")
            check(isinstance(srcs, list),
                  f"stoa_ask returned a structured sources[] block (n={len(srcs) if isinstance(srcs, list) else 'n/a'})")
            def _valid_url(u):
                p = _urlsplit(u)
                if p.scheme not in ("https", "http"):
                    return False
                if p.scheme == "http" and (p.hostname or "") not in ("localhost", "127.0.0.1", "::1"):
                    return False
                if any(b in u.lower() for b in ("javascript:", "data:", "file:", "vbscript:")):
                    return False
                return "/brains/" in p.path and "/sources/" in p.path
            urls = [s.get("stoa_url", "") for s in (srcs or []) if s.get("stoa_url")]
            check(all(_valid_url(u) for u in urls) and all(u not in (ans or "") for u in urls),
                  f"every stoa_url is a well-formed internal https deep-link, none leaked into prose "
                  f"(urls={len(urls)})")
            soft(isinstance(srcs, list) and len(srcs) > 0 and all(_valid_url(s.get("stoa_url","")) for s in srcs),
                 "stoa_ask sources[] non-empty AND each carries a valid stoa_url (real-LLM contract)")

            # --- WRITE INVARIANT (a): auto_write OFF → staged (awaiting_review) ---
            ing = await call(session, "stoa_ingest_document",
                             {"content": "Ada Lovelace wrote the first algorithm.",
                              "title": "smoke-note-staged", "brain": BRAIN_ID})
            job_id = ing.get("job_id", "")
            check(bool(job_id) and ing.get("review_required") is True,
                  f"stoa_ingest_document (auto_write OFF) → review_required=True, job {job_id[:8] if job_id else '??'}…")

            # Poll stoa_ingest_status until it reaches awaiting_review (staged), or a terminal state.
            # HARD proof of the STAGING CONTRACT the transport owns is review_required=True above.
            # Reaching awaiting_review==true depends on a REAL extraction (the `fake` LLM cannot build
            # a graph → the analyze job terminates in `error`), so this is soft under fake / hard
            # under a real LLM. `error` terminal state under fake is tolerated + reported, not staged.
            staged = False
            last = {}
            for _ in range(120):  # ~60s: real extraction is slower than the fake pipeline
                last = await call(session, "stoa_ingest_status",
                                  {"job_id": job_id, "brain": BRAIN_ID})
                if last.get("awaiting_review") is True:
                    staged = True; break
                if last.get("status") in ("failed", "error"):
                    break
                await asyncio.sleep(0.5)
            soft(staged,
                 f"staged ingest reached awaiting_review==True (STAGED, not committed) "
                 f"[last status={last.get('status')} stage={last.get('stage')} "
                 f"err={last.get('error','')[:80]}]"
                 + ("  (fake LLM cannot extract → terminal 'error'; real-loop check owns this)"
                    if FAKE_LLM and not staged else ""))

    # --- flip auto_write ON out-of-band, then a SECOND client session for invariant (b) ---
    # The toggle endpoint is OWNER-ONLY over the HTTP API and needs a session cookie; since this is
    # the same server + DB, flip it directly in the DB (equivalent to the owner calling the route),
    # then prove the NEXT MCP ingest auto-commits (does NOT await review).
    import uuid
    from sqlalchemy import update
    from stoa.config import Settings
    from stoa.db import make_session_factory, session_scope
    from stoa.models import Brain
    factory = make_session_factory(Settings(database_url=os.environ["STOA_DATABASE_URL"]))
    with session_scope(factory) as s:
        s.execute(update(Brain).where(Brain.id == uuid.UUID(BRAIN_ID)).values(auto_write=True))
    check(True, "flipped auto_write ON for the brain (equiv. owner POST /api/brains/{id}/auto-write)")

    async with streamablehttp_client(MCP_URL, headers={"Authorization": f"Bearer {PAT}"}) as (read, write, _g):
        async with ClientSession(read, write) as session:
            await session.initialize()
            ing2 = await call(session, "stoa_ingest_document",
                              {"content": "Grace Hopper coined the term 'debugging'.",
                               "title": "smoke-note-auto", "brain": BRAIN_ID})
            job2 = ing2.get("job_id", "")
            check(ing2.get("review_required") is False,
                  f"stoa_ingest_document (auto_write ON) → review_required=False, job {job2[:8] if job2 else '??'}…")
            # Poll: an auto-write job must NOT enter awaiting_review; it should progress toward done.
            # never_awaited is HARD in both modes — an auto-write job entering review would be a real
            # bug regardless of provider. Reaching a SUCCEEDED terminal state needs a real extraction,
            # so that's the soft/real-LLM half.
            TERMINAL_OK = ("succeeded", "completed", "done")
            never_awaited = True
            reached_success = False
            last2 = {}
            for _ in range(120):
                last2 = await call(session, "stoa_ingest_status",
                                   {"job_id": job2, "brain": BRAIN_ID})
                if last2.get("awaiting_review") is True:
                    never_awaited = False; break
                st = last2.get("status")
                if st in TERMINAL_OK:
                    reached_success = True; break
                if st in ("failed", "error"):
                    break
                await asyncio.sleep(0.5)
            check(never_awaited,
                  f"auto-write ingest NEVER awaited review (auto-commit posture honored) "
                  f"[last status={last2.get('status')} awaiting={last2.get('awaiting_review')} "
                  f"err={last2.get('error','')[:80]}]")
            soft(reached_success,
                 f"auto-write ingest reached a committed/succeeded terminal state "
                 f"[last status={last2.get('status')}]"
                 + ("  (fake LLM cannot extract → 'error'; real-loop check owns this)"
                    if FAKE_LLM and not reached_success else ""))

    # Emit machine-readable lines the shell turns into PASS/FAIL/NOTE.
    #   hard + ok    → OK      hard + !ok → FAIL (fails the run)
    #   soft + ok    → OK      soft + !ok → NOTE (reported, does NOT fail the run)
    hard_fail = False
    for kind, good, msg in results:
        if good:
            print(f"ASSERT OK :: {msg}")
        elif kind == "hard":
            print(f"ASSERT FAIL :: {msg}")
            hard_fail = True
        else:
            print(f"ASSERT NOTE :: (soft, fake LLM) {msg}")
    sys.exit(1 if hard_fail else 0)

asyncio.run(main())
PY
)" && CLIENT_RC=0 || CLIENT_RC=$?

# Fan the client's ASSERT lines out into the shell's PASS/FAIL tally.
if [ -n "${CLIENT_OUT:-}" ]; then
  while IFS= read -r line; do
    case "$line" in
      "ASSERT OK :: "*)   ok   "${line#ASSERT OK :: }" ;;
      "ASSERT FAIL :: "*) bad  "${line#ASSERT FAIL :: }" ;;
      "ASSERT NOTE :: "*) printf '\033[33m  NOTE: %s\033[0m\n' "${line#ASSERT NOTE :: }" ;;
      *) [ -n "$line" ] && echo "    $line" ;;
    esac
  done <<<"$CLIENT_OUT"
fi
if [ "${CLIENT_RC:-1}" -ne 0 ] && [ -z "${CLIENT_OUT:-}" ]; then
  bad "MCP client run produced no output (rc=$CLIENT_RC) — see /tmp/stoa_mcp_smoke_uvicorn.log"
fi

# The trap (cleanup) prints RESULT + tears everything down and sets the final exit code.
