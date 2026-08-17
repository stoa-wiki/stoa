#!/usr/bin/env bash
# =============================================================================
# stoa OAuth-DCR smoke test — the OAuth 2.1 authorization server over REAL HTTP
# =============================================================================
#
# WHAT IT PROVES (end-to-end, against a REAL running stack over REAL HTTP — the unit tests use the
# `fake` provider + in-process TestClient calls and can be green while the real transport / HTTP path
# is broken; this drives the WIRE, exactly as a real DCR client / MCP-over-OAuth client would):
#
#   1. DISCOVERY is correct — the two well-known docs a client fetches to bootstrap:
#      a. GET /.well-known/oauth-protected-resource/mcp  → advertises `authorization_servers`.
#      b. GET /.well-known/oauth-authorization-server     → issuer is BYTE-EXACT the public origin
#         with NO trailing slash (RFC 8414 §3.3 — a strict client like ChatGPT completes OAuth then
#         SILENTLY DISCONNECTS after /token on a slash mismatch), the RS `authorization_servers[0]`
#         CROSS-MATCHES that issuer exactly (both no-slash), token_endpoint_auth_methods_supported
#         advertises "none" (public-client auth at /token without a secret), and
#         registration/authorization/token endpoints + S256-only PKCE are advertised.
#   2. DCR REGISTER returns a PUBLIC client — POST /register mints a client with
#      token_endpoint_auth_method="none" and NO client_secret (the PINNED public-only invariant:
#      stoa stores only a secret HASH, so a confidential client's secret could never be verified —
#      DCR therefore registers public clients + PKCE only).
#   3. THE /authorize BROKER redirects to consent — GET /authorize (WITH a valid client + PKCE, but
#      NO logged-in session) 302s to the in-app consent URL (/oauth/consent/{rid}). This proves the
#      SDK /authorize handler reaches stoa's provider.authorize broker (it stashes the request and
#      hands back the consent URL) rather than minting a code itself.
#   4. THE LOGGED-OUT GUARDS hold (assume-breach): the consent + resource surfaces refuse an
#      unauthenticated caller:
#      a. GET /api/oauth/consent/{rid} with NO session → 401 (login required; the SPA would bounce
#         to login before showing the approve screen).
#      b. POST /token with a bad/absent authorization code → 400 invalid_grant (the token endpoint
#         does not hand out tokens for a code it never issued).
#      c. POST /mcp with NO bearer → 401 (the resource server is auth-gated at the transport).
#   5. REAL-HTTP PKCE S256 generation is demonstrated with openssl (the exact recipe a shell client
#      uses), and the challenge is carried through /authorize — the SDK recomputes + compares it at
#      /token, so a malformed pair would break the (pytest-covered) exchange.
#
# WHAT THIS SCRIPT DELIBERATELY DOES NOT DO — and where that leg IS proven:
#   The full consent-APPROVE → authorization-code → /token → authenticated /mcp HAPPY PATH needs a
#   LOGGED-IN browser session (a real OIDC login), which a headless shell cannot reproduce without
#   adding a production login-bypass backdoor (we refuse to). That leg — register → seed session →
#   consent approve → code → /token (access_token + refresh_token) → /mcp tools/list == lean-5 — is
#   proven IN-PROCESS, deterministically, by the AUTHORITATIVE full-loop pytest:
#
#       backend/tests/test_oauth_dcr_e2e.py
#
#   which mints the session TEST-SIDE via app.state.session_store (mirroring
#   tests/test_oauth_consent_flow.py::_login) — no prod code path bypasses login. This bash script is
#   the real-WIRE/transport proof (discovery + DCR + the broker redirect + the logged-out guards);
#   the pytest is the full state-machine proof. Together they cover both halves.
#
# HARD vs SOFT: every check in this script is HARD (transport/protocol facts that hold under the
# `fake` LLM — none of them need a real knowledge graph). There are no soft checks here; the script
# exits non-zero if ANY assertion fails. (Answer QUALITY is out of scope — it lives in the RUN_EVAL
# MCP eval and the step-5 real-loop check.)
#
# CAVEAT — THIS SMOKE TEST RUNS AGAINST localhost, so it does NOT exercise the PROXIED-Host path
#   (CloudFront->ALB forwards a non-localhost Host). That path is guarded by
#   tests/test_mcp_transport_security.py + scripts/smoke/mcp_smoke.sh's 2b check. Point
#   STOA_OAUTH_URL at the deployed CloudFront origin and this whole script exercises the proxied path.
#
# WHEN TO RE-RUN (touch what it tests):
#   RE-RUN on any change to: the OAuth AS provider/store/tokens (stoa/oauth/*), the AS mount +
#   route-lifting/strip (stoa/mcp/server.py authorization_server_routes/strip_baked_as_routes,
#   stoa/api/app.py), the DCR public-only coercion, the in-app consent routes
#   (stoa/api/routes/oauth.py), the /mcp auth adapter, or the discovery docs.
#   SKIP for changes that can't affect the OAuth AS wire (docs, unrelated frontend, retrieval-engine
#   internals, a different subsystem) — say so explicitly.
#
# USAGE:
#   RUN_SMOKE=1 ./scripts/smoke/oauth_dcr_smoke.sh
#
#   Requires a Postgres reachable at STOA_DATABASE_URL (defaults to the local docker `db`:
#   postgresql+psycopg://stoa:stoa@localhost:5432/stoa) WITH MIGRATIONS APPLIED, and the backend `uv`
#   environment. The script BOOTS ITS OWN uvicorn (stoa.asgi:app) on :8078 with the OAuth AS ACTIVE
#   (auth_mode=oidc + oauth_as_enabled=true), then tears it down (trap EXIT) so a re-run is clean. No
#   throwaway DB rows are seeded here — the headless HARD set needs none (the DCR client the script
#   registers is cleaned by dropping nothing; it's a public client row that a re-run simply re-adds
#   under a fresh random client_id). To point at an already-running AS instead of booting one, set
#   STOA_OAUTH_URL to its ORIGIN (e.g. https://<demo>) and the script skips the boot.
#
#   Apply migrations first if needed:
#     cd backend && STOA_DATABASE_URL=postgresql+psycopg://stoa:stoa@localhost:5432/stoa \
#       uv run alembic upgrade head
#
#   Env overrides:
#     STOA_DATABASE_URL   Postgres DSN (default local docker `db`).
#     STOA_OAUTH_PORT     port for the script-booted uvicorn (default 8078, to avoid clashing with
#                         :8000 dev + :8077 mcp_smoke.sh).
#     STOA_OAUTH_URL      ORIGIN (scheme://host[:port]) of an EXISTING AS; set to skip booting uvicorn.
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
OAUTH_PORT="${STOA_OAUTH_PORT:-8078}"
# The AS ORIGIN (scheme://host[:port]) — everything hangs off this. When we boot our own server it's
# localhost:PORT; an operator can point STOA_OAUTH_URL at the deployed origin to exercise the wire there.
ORIGIN="${STOA_OAUTH_URL:-http://localhost:${OAUTH_PORT}}"
ORIGIN="${ORIGIN%/}"  # normalize for BUILDING URLs (no trailing slash). NOTE: the issuer check (2b)
                      # does NOT re-normalize the SERVED value — it byte-asserts issuer==this ORIGIN
                      # with no trailing slash (RFC 8414 §3.3), so a served 'https://host/' FAILS.
REDIRECT_URI="http://localhost:${OAUTH_PORT}/callback"   # loopback http = an allowed DCR redirect (RFC 8252)
RESOURCE="${ORIGIN}/mcp"
# A fixed >=32-char session secret + dummy OIDC config so create_app's fail-closed boot guard passes
# (Guard B requires a buildable OIDC provider: an issuer + a client id). NOT real credentials — this
# is a throwaway local boot; the smoke NEVER completes a real OIDC login (the consent-approve leg is
# the pytest's job). The issuer is never contacted by this script.
SESSION_SECRET="oauth-dcr-smoke-local-session-secret-abcdefghijklmnop"
OIDC_ISSUER="https://example.com"
OIDC_CLIENT_ID="smoke"
OIDC_REDIRECT="http://localhost:${OAUTH_PORT}/api/auth/callback"

# ---- helpers ---------------------------------------------------------------
PASS=0 FAIL=0
green() { printf '\033[32m%s\033[0m\n' "$1"; }
red()   { printf '\033[31m%s\033[0m\n' "$1"; }
ok()    { green "  PASS: $1"; PASS=$((PASS+1)); }
bad()   { red   "  FAIL: $1"; FAIL=$((FAIL+1)); }
hdr()   { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }
note()  { printf '\033[33m  NOTE: %s\033[0m\n' "$1"; }

# ---- teardown (always runs) -------------------------------------------------
# Populated as we go so the trap tears down exactly what we created.
UVICORN_PID=""
CID=""            # the DCR client_id /register issues (deleted below so a re-run leaves no residue)
cleanup() {
  local rc=$?
  hdr "TEARDOWN (always runs — leaves no residue)"
  # Stop the uvicorn WE started (never touch a pre-existing :8000/:8077 server).
  if [ -n "$UVICORN_PID" ] && kill -0 "$UVICORN_PID" 2>/dev/null; then
    kill "$UVICORN_PID" 2>/dev/null || true
    wait "$UVICORN_PID" 2>/dev/null || true
    echo "  stopped script-booted uvicorn (pid $UVICORN_PID)"
  fi
  # Delete the throwaway DCR client row WE registered (direct DB, since /register persisted it) so a
  # re-run doesn't accumulate orphan public-client rows. Only ever deletes the exact client_id this
  # run created (a fresh random UUID) — never another client. Best-effort: teardown must not itself
  # fail the run. Skipped when pointing at an EXTERNAL AS (STOA_OAUTH_URL) — we don't touch its DB.
  if [ -n "$CID" ] && [ -z "${STOA_OAUTH_URL:-}" ]; then
    ( cd "$BACKEND_DIR" && STOA_DATABASE_URL="$DB_URL" SMOKE_CID="$CID" uv run python - <<'PY' 2>/dev/null || true
import os
from sqlalchemy import delete
from stoa.config import Settings
from stoa.db import make_session_factory, session_scope
from stoa.models import OAuthClient

cid = os.environ.get("SMOKE_CID") or ""
if cid:
    factory = make_session_factory(Settings(database_url=os.environ["STOA_DATABASE_URL"]))
    with session_scope(factory) as s:
        s.execute(delete(OAuthClient).where(OAuthClient.client_id == cid))
    print(f"  torn down throwaway DCR client {cid}")
PY
    )
  fi
  hdr "RESULT"
  echo "  passed: $PASS   failed: $FAIL"
  if [ "$rc" -ne 0 ] && [ "$FAIL" -eq 0 ]; then
    red "SMOKE ABORTED (setup/error before assertions completed) — exit $rc"
    exit "$rc"
  fi
  [ "$FAIL" -eq 0 ] && { green "ALL OAUTH-DCR SMOKE CHECKS PASSED"; exit 0; } \
                    || { red "OAUTH-DCR SMOKE CHECKS FAILED"; exit 1; }
}
trap cleanup EXIT

echo "Repo root   : $REPO_ROOT"
echo "Backend     : $BACKEND_DIR"
echo "DB URL      : ${DB_URL%%://*}://…  (creds redacted)"
echo "AS origin   : $ORIGIN"
echo "Resource    : $RESOURCE"

# This script parses the discovery/register JSON with `jq`. Fail fast with a clear message if it's
# absent rather than silently mis-asserting (all jq calls below default to empty on parse failure).
command -v jq >/dev/null 2>&1 || { red "jq is required (brew install jq / apt-get install jq)"; exit 2; }

# =============================================================================
hdr "1. Boot the OAuth AS (uvicorn stoa.asgi:app, auth_mode=oidc, oauth_as_enabled=true, fake LLM)"
if [ -n "${STOA_OAUTH_URL:-}" ]; then
  echo "  STOA_OAUTH_URL set → using an existing AS at $ORIGIN (not booting one)"
else
  ( cd "$BACKEND_DIR" && \
    STOA_DATABASE_URL="$DB_URL" \
    STOA_LLM_PROVIDER=fake \
    STOA_AUTH_MODE=oidc \
    STOA_OAUTH_AS_ENABLED=true \
    STOA_AUTH_SESSION_SECRET="$SESSION_SECRET" \
    STOA_AUTH_PUBLIC_ORIGIN="$ORIGIN" \
    STOA_AUTH_OIDC_ISSUER="$OIDC_ISSUER" \
    STOA_AUTH_OIDC_CLIENT_ID="$OIDC_CLIENT_ID" \
    STOA_AUTH_OIDC_REDIRECT_URL="$OIDC_REDIRECT" \
    STOA_MCP_ALLOWED_HOSTS="${STOA_MCP_ALLOWED_HOSTS:-}" \
    exec uv run uvicorn stoa.asgi:app --host 127.0.0.1 --port "$OAUTH_PORT" \
      > /tmp/stoa_oauth_dcr_smoke_uvicorn.log 2>&1 ) &
  UVICORN_PID=$!
  # Poll readiness via /api/health (up to ~40s). uvicorn + lifespan (MCP session manager) must be up.
  READY="no"
  for _ in $(seq 1 80); do
    if ! kill -0 "$UVICORN_PID" 2>/dev/null; then break; fi  # process died — surface the log below
    if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:${OAUTH_PORT}/api/health"; then
      READY="yes"; break
    fi
    sleep 0.5
  done
  if [ "$READY" = "yes" ]; then
    ok "AS up on :$OAUTH_PORT (uvicorn pid $UVICORN_PID)"
  else
    bad "AS did not become ready on :$OAUTH_PORT (last 25 log lines below)"
    tail -n 25 /tmp/stoa_oauth_dcr_smoke_uvicorn.log 2>/dev/null | sed 's/^/    /' || true
    exit 2
  fi
fi

# =============================================================================
hdr "2. Discovery docs are correct (RFC 9728 RS metadata + RFC 8414 AS metadata)"
# 2a. RS protected-resource metadata → advertises the authorization server(s).
RS_JSON="$(curl -s --max-time 15 "$ORIGIN/.well-known/oauth-protected-resource/mcp" || echo '')"
RS_AS="$(printf '%s' "$RS_JSON" | jq -r '.authorization_servers[0] // empty' 2>/dev/null || echo '')"
RS_RES="$(printf '%s' "$RS_JSON" | jq -r '.resource // empty' 2>/dev/null || echo '')"
if [ -n "$RS_AS" ] && [ -n "$RS_RES" ]; then
  ok "RS metadata advertises authorization_servers=$RS_AS (resource=$RS_RES)"
else
  bad "RS metadata missing authorization_servers/resource (got: ${RS_JSON:-<empty>})"
fi

# 2b. AS metadata → issuer BYTE-EXACT the public origin with NO trailing slash (RFC 8414 §3.3),
# endpoints present, S256-only PKCE, and token_endpoint_auth_methods_supported advertises "none".
AS_JSON="$(curl -s --max-time 15 "$ORIGIN/.well-known/oauth-authorization-server" || echo '')"
ISSUER="$(printf '%s' "$AS_JSON" | jq -r '.issuer // empty' 2>/dev/null || echo '')"
REG_EP="$(printf '%s' "$AS_JSON" | jq -r '.registration_endpoint // empty' 2>/dev/null || echo '')"
AUTH_EP="$(printf '%s' "$AS_JSON" | jq -r '.authorization_endpoint // empty' 2>/dev/null || echo '')"
TOK_EP="$(printf '%s' "$AS_JSON" | jq -r '.token_endpoint // empty' 2>/dev/null || echo '')"
PKCE="$(printf '%s' "$AS_JSON" | jq -rc '.code_challenge_methods_supported // empty' 2>/dev/null || echo '')"
AUTH_METHODS="$(printf '%s' "$AS_JSON" | jq -rc '.token_endpoint_auth_methods_supported // empty' 2>/dev/null || echo '')"
# `index("none") != null` is true iff the array actually contains the string "none" (jq returns the
# index or null); defaults to "false" on any parse failure so a missing/broken doc FAILS the check.
AUTH_METHODS_HAS_NONE="$(printf '%s' "$AS_JSON" | jq -r '(.token_endpoint_auth_methods_supported // []) | index("none") != null' 2>/dev/null || echo 'false')"
# RFC 8414 §3.3 — the SERVED `issuer` MUST be code-point identical to the origin the well-known doc
# was fetched from, which for a host-only origin is scheme://host[:port] with NO trailing slash
# (§3.1: "any terminating '/' MUST be removed"). DO NOT normalize the served value here: `ORIGIN`
# above is ALREADY slash-stripped (${ORIGIN%/}) for URL-building, so we (a) byte-check that the
# served issuer has no trailing slash AND (b) assert it equals the slash-stripped origin — the two
# together prove the served bytes ARE the exact no-slash origin. A normalized-only compare (the old
# check that rstripped the served value too) would let 'https://host/' pass — exactly the live bug
# that made ChatGPT complete OAuth then SILENTLY DISCONNECT after /token (RFC 8414 §3.3 enforcement).
if [[ "$ISSUER" != */ ]] && [[ "$ISSUER" == "$ORIGIN" ]]; then
  ok "AS issuer is byte-exact the no-slash origin ($ISSUER) — RFC 8414 §3.3"
else
  bad "AS issuer '$ISSUER' != no-slash origin '$ORIGIN' (trailing slash or mismatch → strict clients like ChatGPT silently disconnect after /token)"
fi
if [ -n "$REG_EP" ] && [ -n "$AUTH_EP" ] && [ -n "$TOK_EP" ]; then
  ok "AS advertises registration/authorization/token endpoints"
else
  bad "AS metadata missing an endpoint (reg=$REG_EP auth=$AUTH_EP tok=$TOK_EP)"
fi
if [ "$PKCE" = '["S256"]' ]; then
  ok "AS advertises S256-only PKCE (code_challenge_methods_supported=$PKCE)"
else
  bad "AS PKCE methods != [\"S256\"] (got: ${PKCE:-<empty>})"
fi
# token_endpoint_auth_methods_supported MUST advertise "none": stoa's DCR mints PUBLIC clients only
# (token_endpoint_auth_method=none + PKCE — see check 3), so a strict public client (ChatGPT) reads
# this array to confirm it can authenticate at /token WITHOUT a secret. If "none" is absent the
# client assumes a secret is required and never attempts the exchange (a live ChatGPT-connect blocker
# before the fix, where the SDK hardcoded ["client_secret_post"]). PKCE S256 is the actual /token
# protection and is advertised separately via code_challenge_methods_supported (checked above).
if [ "$AUTH_METHODS_HAS_NONE" = "true" ]; then
  ok "AS token_endpoint_auth_methods_supported includes \"none\" (public-client /token auth; got $AUTH_METHODS)"
else
  bad "AS token_endpoint_auth_methods_supported missing \"none\" (got: ${AUTH_METHODS:-<empty>}) — a public client can't confirm secret-less /token auth"
fi

# 2c. AS/RS issuer CROSS-MATCH (RFC 8414 §3.3 + RFC 9728): the RS doc's authorization_servers[0]
# (RS_AS, from 2a) MUST EXACTLY equal the AS doc's issuer (ISSUER, from 2b) — both no-slash. A strict
# client fetches BOTH discovery docs and cross-checks them; if one carries a trailing slash and the
# other does not, it rejects the pair. Both derive server-side from the SAME slashed pydantic
# AnyHttpUrl, so this guards that BOTH served copies had the host-only slash stripped in lockstep.
if [ -n "$RS_AS" ] && [ "$RS_AS" = "$ISSUER" ]; then
  ok "RS authorization_servers[0] cross-matches AS issuer exactly ($RS_AS) — no slash mismatch"
else
  bad "RS authorization_servers[0] '$RS_AS' != AS issuer '$ISSUER' (a slash mismatch between the two docs breaks strict clients)"
fi

# =============================================================================
hdr "3. DCR /register mints a PUBLIC client (public-only invariant: no secret, method=none)"
REG_JSON="$(curl -s --max-time 15 -X POST "$ORIGIN/register" \
  -H 'Content-Type: application/json' \
  -d "{\"redirect_uris\":[\"$REDIRECT_URI\"],\"grant_types\":[\"authorization_code\",\"refresh_token\"],\"response_types\":[\"code\"],\"token_endpoint_auth_method\":\"none\",\"client_name\":\"smoke-dcr\",\"scope\":\"read write\"}" \
  || echo '')"
CID="$(printf '%s' "$REG_JSON" | jq -r '.client_id // empty' 2>/dev/null || echo '')"
REG_METHOD="$(printf '%s' "$REG_JSON" | jq -r '.token_endpoint_auth_method // empty' 2>/dev/null || echo '')"
HAS_SECRET="$(printf '%s' "$REG_JSON" | jq 'has("client_secret")' 2>/dev/null || echo 'null')"
if [ -n "$CID" ]; then
  ok "DCR register issued a client_id ($CID)"
else
  bad "DCR register did not return a client_id (got: ${REG_JSON:-<empty>})"
fi
if [ "$REG_METHOD" = "none" ] && [ "$HAS_SECRET" = "false" ]; then
  ok "DCR client is PUBLIC — token_endpoint_auth_method=none, no client_secret (public-only invariant)"
else
  bad "DCR client is not public-only (method='$REG_METHOD' has_client_secret='$HAS_SECRET')"
fi

# =============================================================================
hdr "4. Real-HTTP PKCE S256 generation (openssl) — the exact recipe a shell client uses"
# 43-char base64url code_verifier from 32 random bytes (>= the RFC 7636 minimum of 43), then its
# S256 challenge = base64url(SHA-256(verifier)). Using `openssl rand 32 | base64` (NOT `cut -c1-43`)
# so the verifier is deterministically 43 chars, never one short of the PKCE minimum.
CODE_VERIFIER="$(openssl rand 32 | openssl base64 | tr '+/' '-_' | tr -d '=' | tr -d '\n')"
CODE_CHALLENGE="$(printf %s "$CODE_VERIFIER" | openssl dgst -binary -sha256 | openssl base64 | tr '+/' '-_' | tr -d '=' | tr -d '\n')"
if [ "${#CODE_VERIFIER}" -ge 43 ] && [ "${#CODE_CHALLENGE}" -ge 43 ]; then
  ok "generated a valid S256 PKCE pair (verifier ${#CODE_VERIFIER} chars, challenge ${#CODE_CHALLENGE} chars)"
else
  bad "PKCE generation produced too-short values (verifier=${#CODE_VERIFIER} challenge=${#CODE_CHALLENGE})"
fi

# =============================================================================
hdr "5. /authorize broker → 302 to the in-app consent URL (NO logged-in session)"
# GET /authorize with a valid client + PKCE but NO session cookie. The SDK handler validates the
# request, calls provider.authorize (the broker), which stashes the pending request and returns the
# consent URL → the handler 302s there. We do NOT follow the redirect; we assert the Location.
AUTHZ_URL="$ORIGIN/authorize?response_type=code&client_id=$CID&redirect_uri=http%3A%2F%2Flocalhost%3A${OAUTH_PORT}%2Fcallback&code_challenge=$CODE_CHALLENGE&code_challenge_method=S256&state=xyz&resource=${ORIGIN}%2Fmcp&scope=read+write"
AZ_OUT="$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' --max-time 15 "$AUTHZ_URL" || echo '000 ')"
AZ_CODE="$(echo "$AZ_OUT" | awk '{print $1}')"
AZ_LOC="$(echo "$AZ_OUT" | awk '{print $2}')"
if [ "$AZ_CODE" = "302" ] && printf '%s' "$AZ_LOC" | grep -q '/oauth/consent/'; then
  ok "/authorize (no session) → 302 to consent URL ($AZ_LOC)"
else
  bad "/authorize did not 302 to the consent broker (code=$AZ_CODE loc='$AZ_LOC')"
fi
RID="$(printf '%s' "$AZ_LOC" | sed 's#/*$##; s#.*/oauth/consent/##')"

# =============================================================================
hdr "6. Logged-out guards hold (assume-breach): consent 401, bad-code token 400, /mcp no-bearer 401"
# 6a. GET consent details with NO session → 401 (login-gated; SPA would bounce to login).
if [ -n "$RID" ]; then
  CONSENT_CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$ORIGIN/api/oauth/consent/$RID" || echo 000)"
  [ "$CONSENT_CODE" = "401" ] \
    && ok "GET /api/oauth/consent/{rid} (no session) → 401 (login required)" \
    || bad "consent details (no session) → $CONSENT_CODE (expected 401)"
else
  bad "no rid extracted from the /authorize redirect — cannot check the consent guard"
fi

# 6b. POST /token with a bad authorization code → 400 invalid_grant (never issue a token for a code
# we did not mint). token_endpoint_auth_method=none → no client secret to send; PKCE verifier is
# present but the code is bogus, so the code lookup fails first. ONE request: append the status code
# on its own trailing line (\n%{http_code}) so we parse both the JSON body and the HTTP status.
TOKEN_RAW="$(curl -s -w '\n%{http_code}' --max-time 15 -X POST "$ORIGIN/token" \
  -d grant_type=authorization_code -d code=bogus-code-that-was-never-issued \
  -d "redirect_uri=$REDIRECT_URI" -d "client_id=$CID" -d "code_verifier=$CODE_VERIFIER" || printf '\n000')"
TOKEN_CODE="$(printf '%s' "$TOKEN_RAW" | tail -n1)"
TOKEN_BODY="$(printf '%s' "$TOKEN_RAW" | sed '$d')"
TOKEN_ERR="$(printf '%s' "$TOKEN_BODY" | jq -r '.error // empty' 2>/dev/null || echo '')"
if [ "$TOKEN_CODE" = "400" ] && [ "$TOKEN_ERR" = "invalid_grant" ]; then
  ok "POST /token (bad code) → 400 invalid_grant (no token for an un-issued code)"
else
  bad "POST /token (bad code) → $TOKEN_CODE error='$TOKEN_ERR' (expected 400 invalid_grant)"
fi

# 6c. POST /mcp/ with NO bearer → 401 (the resource server is auth-gated at the transport). POST the
# TRAILING-SLASH endpoint directly: the transport lives at /mcp/, and behind CloudFront a slashless
# POST /mcp is a 405 (method-not-allowed on the redirect route, evaluated BEFORE auth) — NOT the 307
# that a bare local uvicorn emits — so -L has nothing to follow and we'd wrongly see 405. Hitting
# /mcp/ directly asserts the real auth gate (verified live 2026-07-11: /mcp/ no-bearer → 401).
MCP_CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -X POST "$ORIGIN/mcp/" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' || echo 000)"
[ "$MCP_CODE" = "401" ] \
  && ok "POST /mcp/ (no bearer) → 401 (resource server auth-gated)" \
  || bad "POST /mcp/ (no bearer) → $MCP_CODE (expected 401)"

note "full approve→code→/token→/mcp happy path is proven in-process by backend/tests/test_oauth_dcr_e2e.py"
note "(that leg needs a logged-in session a headless shell can't mint without a prod login backdoor)"

# The trap (cleanup) prints RESULT + tears everything down and sets the final exit code.
