#!/usr/bin/env bash
# =============================================================================
# stoa deploy smoke test — LITE tier (EC2 + RDS + Caddy single-box shape)
# =============================================================================
#
# The lite tier ships as TWO faces of one artifact, and this gate proves BOTH the local recipe and
# (optionally) a real deploy — because the `fake` provider + unit tests can be green while the real
# compose/Caddy/boot path is broken (the "test the wire" lesson: infra bugs live in the transport/
# boot layer that in-process tests never touch).
#
# WHAT IT PROVES:
#
#   MODE A — LOCAL RECIPE (default, no AWS needed):
#     Brings up the provider-agnostic `deploy/lite/` stack ON THIS HOST with the `fake` provider and
#     a self-signed cert (Caddy `internal` CA), then asserts the REAL wire:
#       1. `docker compose config` for deploy/lite/ is valid + its required-var guards fire.
#       2. The app container boots, runs migrations, and answers /api/health through Caddy's
#          reverse-proxy (i.e. the compose topology app<-caddy actually works end-to-end).
#       3. Caddy terminates TLS on :443 and proxies to the app (proves the HTTPS front is wired;
#          a self-signed cert stands in for Let's-Encrypt, which needs a public domain).
#     Then it tears the stack down. This runs in CI-like conditions (Docker only).
#
#   MODE B — REAL DEPLOYED LITE (when STOA_LITE_URL is set, e.g. the AWS `-c tier=lite` AppUrl):
#     Asserts the deployed box is actually serving over REAL HTTPS with a REAL cert:
#       4. GET $STOA_LITE_URL/api/health → 200 over HTTPS with a valid (non-self-signed) chain.
#       5. The TLS cert's CN/SAN matches the host (Caddy got a real Let's-Encrypt/sslip.io cert).
#
# WHEN TO RE-RUN (touch what it tests):
#   RE-RUN on any change to: deploy/lite/ (compose/Caddyfile/.env.example), deploy/aws/stoa_infra/
#   lite_stack.py (the AWS-lite CDK), backend/Dockerfile or the container boot path (entrypoint),
#   or the image the box runs. SKIP for changes that can't affect the lite boot/HTTPS path (docs,
#   unrelated frontend, retrieval/ingest logic, the production Fargate stack) — say so in the handoff.
#
# USAGE:
#   scripts/smoke/deploy_lite_smoke.sh                 # MODE A (local recipe, fake provider)
#   STOA_LITE_URL=https://<host> scripts/smoke/deploy_lite_smoke.sh   # + MODE B (real deploy)
#
#   Requires: docker (with the compose plugin), curl, python3. MODE A builds the image from the
#   checkout via the compose `build:` directive (stoa ships no published image), so it needs the
#   repo + a Docker daemon.
#
# EXIT: 0 = all assertions passed; non-zero = at least one failed (details printed).
# =============================================================================
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LITE_DIR="$REPO_ROOT/deploy/lite"

PASS=0 FAIL=0
green() { printf '\033[32m%s\033[0m\n' "$1"; }
red()   { printf '\033[31m%s\033[0m\n' "$1"; }
ok()    { green "  PASS: $1"; PASS=$((PASS+1)); }
bad()   { red   "  FAIL: $1"; FAIL=$((FAIL+1)); }
hdr()   { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }

command -v docker >/dev/null 2>&1 || { red "docker not found"; exit 2; }

# A dedicated project name + a temp override so this never collides with a dev `docker compose`.
PROJECT="stoalite_smoke_$$"
OVERRIDE="$(mktemp -t stoalite-override-XXXX.yml)"
ENVFILE="$(mktemp -t stoalite-env-XXXX)"
cleanup() {
  hdr "cleanup"
  docker compose -p "$PROJECT" -f "$LITE_DIR/docker-compose.yml" -f "$OVERRIDE" \
    --env-file "$ENVFILE" down -v >/dev/null 2>&1 || true
  rm -f "$OVERRIDE" "$ENVFILE"
  green "  torn down (project $PROJECT, volumes removed)"
}
trap cleanup EXIT

# =============================================================================
hdr "0. Config validity + required-var guards (deploy/lite/)"
# Guards must fire when DOMAIN / POSTGRES_PASSWORD are missing.
if DOMAIN= POSTGRES_PASSWORD= docker compose -f "$LITE_DIR/docker-compose.yml" config >/dev/null 2>/tmp/lite_guard.txt; then
  bad "compose config should FAIL with DOMAIN/POSTGRES_PASSWORD unset (guard missing)"
else
  grep -qiE "POSTGRES_PASSWORD|DOMAIN" /tmp/lite_guard.txt && ok "required-var guards fire (DOMAIN/POSTGRES_PASSWORD)" \
    || bad "guard fired but message didn't mention the missing var"
fi
# And valid when they're set.
DOMAIN=localhost POSTGRES_PASSWORD=smoke docker compose -f "$LITE_DIR/docker-compose.yml" config >/dev/null 2>&1 \
  && ok "compose config valid with required vars set" || bad "compose config invalid with vars set"

# =============================================================================
hdr "MODE A — local recipe boot (fake provider, self-signed Caddy cert)"

# .env: fake provider (no real credentials needed), DOMAIN=localhost. The stoa service builds FROM
# SOURCE via the compose file's `build:` directive (backend/Dockerfile) — stoa ships no published
# image — so we build the compose project directly below rather than injecting a pre-built tag.
cat > "$ENVFILE" <<EOF
DOMAIN=localhost
POSTGRES_PASSWORD=smoke
STOA_LLM_PROVIDER=fake
STOA_STORAGE_PROVIDER=filesystem
EOF

# Build the app image FROM THE CHECKOUT (via the compose build: directive) so we test THIS code.
# No override needed for the build (the override only tweaks caddy's runtime ports/command).
echo "  building the lite stack from source (backend/Dockerfile — this can take a few minutes)…"
if docker compose -p "$PROJECT" -f "$LITE_DIR/docker-compose.yml" --env-file "$ENVFILE" \
     build stoa >/tmp/lite_build.log 2>&1; then
  ok "app image built from source"
else
  bad "app image build failed — see /tmp/lite_build.log"; tail -20 /tmp/lite_build.log; exit 1
fi

# Override: use Caddy's INTERNAL (self-signed) CA so we don't need a public domain / Let's-Encrypt,
# and publish 443 on a high host port to avoid needing root / colliding with anything on :443.
cat > "$OVERRIDE" <<'EOF'
services:
  caddy:
    ports: !override
      - "8443:443"
    command: ["caddy", "reverse-proxy", "--from", "https://localhost", "--to", "stoa:8000", "--internal-certs"]
EOF

echo "  starting the lite stack…"
docker compose -p "$PROJECT" -f "$LITE_DIR/docker-compose.yml" -f "$OVERRIDE" --env-file "$ENVFILE" \
  up -d >/tmp/lite_up.log 2>&1 || { bad "compose up failed"; tail -30 /tmp/lite_up.log; }

# Wait for the app to answer through Caddy's TLS front (self-signed → -k). Up to ~90s for
# migrations + boot + Caddy internal cert.
FRONT="https://localhost:8443/api/health"
CODE=000
for i in $(seq 1 45); do
  CODE="$(curl -sk -o /dev/null -w '%{http_code}' --max-time 5 "$FRONT" 2>/dev/null || echo 000)"
  [ "$CODE" = "200" ] && break
  sleep 2
done
if [ "$CODE" = "200" ]; then
  ok "app answers /api/health THROUGH Caddy TLS front (https://localhost:8443 → stoa:8000)"
else
  bad "app not reachable through Caddy after ~90s (last code $CODE)"
  echo "  --- stoa logs (tail) ---"; docker compose -p "$PROJECT" -f "$LITE_DIR/docker-compose.yml" -f "$OVERRIDE" --env-file "$ENVFILE" logs --tail 25 stoa 2>/dev/null
  echo "  --- caddy logs (tail) ---"; docker compose -p "$PROJECT" -f "$LITE_DIR/docker-compose.yml" -f "$OVERRIDE" --env-file "$ENVFILE" logs --tail 15 caddy 2>/dev/null
fi

# Prove it's really TLS on :443 (not plain HTTP) — a plain-HTTP GET to the TLS port must NOT 200.
PLAINCODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://localhost:8443/api/health" 2>/dev/null || echo 000)"
[ "$PLAINCODE" != "200" ] && ok "Caddy front is TLS-only on :443 (plain HTTP does not serve 200; got $PLAINCODE)" \
  || bad "plain HTTP served 200 on the TLS port — Caddy isn't terminating TLS as expected"

# =============================================================================
if [ -n "${STOA_LITE_URL:-}" ]; then
  hdr "MODE B — real deployed lite ($STOA_LITE_URL)"
  # Real HTTPS with a valid (non-self-signed) chain — NO -k, so a bad/self-signed cert fails here.
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 25 "$STOA_LITE_URL/api/health" 2>/dev/null || echo 000)"
  [ "$CODE" = "200" ] && ok "GET $STOA_LITE_URL/api/health → 200 over REAL HTTPS (valid cert chain)" \
    || bad "GET $STOA_LITE_URL/api/health → $CODE (expected 200 over a valid HTTPS chain)"
  # The served cert must actually cover the host (Caddy got a real Let's-Encrypt / sslip.io cert).
  HOST="$(echo "$STOA_LITE_URL" | sed -E 's#^https?://##; s#/.*$##')"
  if echo | openssl s_client -connect "${HOST}:443" -servername "$HOST" 2>/dev/null | openssl x509 -noout -subject -issuer 2>/dev/null | grep -qiE "$HOST|let|sslip"; then
    ok "TLS cert covers $HOST (real issuer, not self-signed)"
  else
    bad "could not confirm a real cert for $HOST (check DNS → box + Caddy logs)"
  fi
else
  hdr "MODE B — skipped (set STOA_LITE_URL=https://<host> to test a real deploy)"
fi

# =============================================================================
hdr "RESULT"
echo "  passed: $PASS   failed: $FAIL"
[ "$FAIL" -eq 0 ] && { green "ALL LITE SMOKE CHECKS PASSED"; exit 0; } || { red "LITE SMOKE FAILURES: $FAIL"; exit 1; }
