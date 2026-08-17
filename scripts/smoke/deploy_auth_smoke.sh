#!/usr/bin/env bash
# =============================================================================
# stoa deploy smoke test — auth-gated AWS instance (HTTPS + Cognito login)
# =============================================================================
#
# WHAT IT PROVES (end-to-end, against the REAL deployed instance — the `fake`
# provider and unit tests can be green while these real paths are broken):
#
#   1. HTTPS is live behind CloudFront          GET https://<cf>/api/health        → 200
#   2. Auth is actually ON in oidc mode         GET https://<cf>/api/auth/config   → {"auth_enabled":true,"mode":"oidc"}
#   3. Login redirects to the Cognito hosted UI GET https://<cf>/api/auth/login    → 302 → *.auth.<region>.amazoncognito.com
#   4. The OIDC issuer is reachable/valid        GET <issuer>/.well-known/openid-configuration → 200
#   5. The CloudFront→ALB origin bypass is CLOSED (defense in depth, two layers):
#        (a) Layer 1 — SG: a DIRECT hit to the ALB's public DNS from this host does NOT
#            return a usable 200. The ALB SG admits ONLY CloudFront's origin-facing prefix
#            list, so an off-CloudFront client is dropped (connect timeout / refused), never
#            served. We assert via the AWS API that the ingress rule is the prefix list, not
#            0.0.0.0/0 or a single IP.
#        (b) Layer 2 — header: the ALB listener's DEFAULT action is a fixed 403, and a
#            higher-priority rule forwards to the app ONLY when the X-Origin-Verify header
#            matches the secret OUR CloudFront injects. We assert this via `elbv2
#            describe-rules`. NOTE: the *positive* proof that this layer works correctly is
#            check #1 — health returns 200 THROUGH CloudFront, which only happens if
#            CloudFront's injected header passes the rule (a broken rule → CloudFront hits
#            the 403 default → health fails). You cannot reproduce the raw-403 from a laptop
#            (you're not on a CloudFront edge; the SG drops you first) — that's by design.
#   6. Security response headers are present (auth-mode hardening, from the live red-team):
#      HSTS, X-Content-Type-Options, X-Frame-Options: DENY, a CSP with frame-ancestors 'none',
#      Referrer-Policy, and Cache-Control: no-store on /api/*. The CSP is asserted SPA-safe
#      (style-src allows 'unsafe-inline' for framer-motion; script-src does NOT) — a wrong CSP
#      would silently break the React app in a browser, so this guards against that.
#   7. Interactive API docs / OpenAPI schema are NOT exposed in auth mode: /docs and
#      /openapi.json serve neither Swagger/ReDoc nor the schema JSON (on the deployed image the
#      SPA catch-all serves index.html there; a raw API-only deploy 404s — both are fine).
#
# WHEN TO RE-RUN (touch what it tests):
#   RE-RUN on any change to: infra/ (the CDK stack), backend/Dockerfile or the container
#   boot path (entrypoint/create_app), the auth mode/flow, or the origin-bypass wiring.
#   SKIP for changes that can't affect the deployed boot/auth/origin path (docs, unrelated
#   frontend, retrieval/ingest logic) — say so explicitly in the handoff.
#
# USAGE:
#   scripts/smoke/deploy_auth_smoke.sh [path/to/cdk-outputs.json]
#     - With no argument it reads the CDK outputs from /tmp/stoa_outputs.json (the file
#       `cdk deploy --outputs-file` writes). You can also point it at any outputs JSON.
#     - Requires: awscli (AWS_PROFILE/region env as usual), curl, python3.
#     - Region defaults to us-west-2 (override with AWS_REGION / CDK_DEFAULT_REGION).
#
# EXIT: 0 = all assertions passed; non-zero = at least one failed (details printed).
# =============================================================================
set -uo pipefail

OUTPUTS="${1:-/tmp/stoa_outputs.json}"
REGION="${AWS_REGION:-${CDK_DEFAULT_REGION:-us-west-2}}"
PROFILE_ARG=""
[ -n "${AWS_PROFILE:-}" ] && PROFILE_ARG="--profile ${AWS_PROFILE}"

# ---- helpers ----------------------------------------------------------------
PASS=0 FAIL=0
green() { printf '\033[32m%s\033[0m\n' "$1"; }
red()   { printf '\033[31m%s\033[0m\n' "$1"; }
ok()    { green "  PASS: $1"; PASS=$((PASS+1)); }
bad()   { red   "  FAIL: $1"; FAIL=$((FAIL+1)); }
hdr()   { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }

if [ ! -f "$OUTPUTS" ]; then
  red "Outputs file not found: $OUTPUTS"
  echo "Pass the path as \$1, or run 'cdk deploy ... --outputs-file /tmp/stoa_outputs.json' first." >&2
  exit 2
fi

# Read an output value by CfnOutput logical id (outputs are keyed under the stack name).
out() { python3 -c "
import json,sys
d=json.load(open('$OUTPUTS'))
st=d.get('StoaStack', d.get(next(iter(d),''), {}))
print(st.get('$1',''))
"; }

APP_URL="$(out AppUrl)"                 # https://<cf-domain>  (coworker-facing)
CF_DOMAIN="$(out CloudFrontDomain)"     # <id>.cloudfront.net
USER_POOL_ID="$(out UserPoolId)"        # us-west-2_xxxxx
ALB_URL="$(out AlbUrl)"                 # http://<alb-dns>   (internal; must NOT be usable directly)

echo "Outputs file : $OUTPUTS"
echo "Region       : $REGION"
echo "AppUrl       : ${APP_URL:-<missing>}"
echo "CloudFront   : ${CF_DOMAIN:-<missing>}"
echo "UserPoolId   : ${USER_POOL_ID:-<missing>}"
echo "AlbUrl       : ${ALB_URL:-<missing>}"

if [ -z "$APP_URL" ] || [ -z "$USER_POOL_ID" ] || [ -z "$ALB_URL" ]; then
  red "Missing required outputs — is this an auth-mode (\`-c auth=true\`) deploy?"
  exit 2
fi

# =============================================================================
hdr "1. HTTPS health behind CloudFront"
CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$APP_URL/api/health" || echo 000)"
[ "$CODE" = "200" ] && ok "GET $APP_URL/api/health → 200" || bad "GET $APP_URL/api/health → $CODE (expected 200)"

# =============================================================================
hdr "2. Auth config reports oidc"
CFG="$(curl -s --max-time 20 "$APP_URL/api/auth/config" || echo '')"
echo "  body: $CFG"
echo "$CFG" | python3 -c "
import json,sys
try: d=json.load(sys.stdin)
except Exception as e:
  print('  (unparseable)'); sys.exit(1)
sys.exit(0 if d.get('auth_enabled') is True and d.get('mode')=='oidc' else 1)
" && ok 'auth/config = {auth_enabled:true, mode:oidc}' || bad 'auth/config not {auth_enabled:true, mode:oidc}'

# =============================================================================
hdr "3. Login redirects to the Cognito hosted UI"
# -I would send HEAD; use -sI on GET semantics via -s -o with -D to capture headers, no-follow.
LOC="$(curl -s -o /dev/null -D - --max-time 20 "$APP_URL/api/auth/login" | tr -d '\r' | awk 'tolower($1)=="location:"{print $2}')"
RCODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$APP_URL/api/auth/login")"
echo "  status: $RCODE   location: ${LOC:-<none>}"
if echo "$RCODE" | grep -q '^30[0-9]$' && echo "$LOC" | grep -q "amazoncognito.com"; then
  ok "login → $RCODE redirect to Cognito hosted UI"
else
  bad "login did not 3xx-redirect to *.amazoncognito.com (status=$RCODE loc=${LOC:-none})"
fi

# =============================================================================
hdr "4. OIDC issuer discovery document resolves"
ISSUER="https://cognito-idp.${REGION}.amazonaws.com/${USER_POOL_ID}"
DCODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$ISSUER/.well-known/openid-configuration" || echo 000)"
[ "$DCODE" = "200" ] && ok "OIDC discovery ($ISSUER) → 200" || bad "OIDC discovery → $DCODE (expected 200)"

# =============================================================================
hdr "5a. Origin bypass — Layer 1 (SG): direct ALB hit is NOT usable from here"
# From off-CloudFront, the SG should drop us: connect timeout or refused, never a 200.
DIRECT="$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "$ALB_URL/api/health" 2>/dev/null || echo 000)"
echo "  direct GET $ALB_URL/api/health → ${DIRECT} (000 = dropped/timeout, as expected)"
if [ "$DIRECT" = "200" ]; then
  bad "direct ALB hit returned 200 — the SG lock / origin defense is OPEN"
else
  ok "direct ALB hit not served (code=$DIRECT: SG-dropped or 403) — bypass blocked at the edge"
fi

# Resolve OUR ALB (by DNS) → its security group(s) → assert THAT SG's port-80 ingress is the
# CloudFront prefix list (not 0.0.0.0/0, not a single IP). Scoping to our ALB's own SG avoids the
# false "0.0.0.0/0" that an account-wide filter picks up from unrelated security groups.
ALB_DNS="${ALB_URL#http://}"
ALB_ARN="$(aws elbv2 describe-load-balancers $PROFILE_ARG --region "$REGION" \
  --query "LoadBalancers[?DNSName=='${ALB_DNS}'].LoadBalancerArn | [0]" --output text 2>/dev/null || echo None)"

hdr "5b. Origin bypass — Layer 1 (SG) rule shape via AWS API"
if [ "$ALB_ARN" = "None" ] || [ -z "$ALB_ARN" ]; then
  bad "could not resolve ALB ARN for DNS ${ALB_DNS} — cannot inspect its security group"
else
  ALB_SGS="$(aws elbv2 describe-load-balancers $PROFILE_ARG --region "$REGION" \
    --load-balancer-arns "$ALB_ARN" --query "LoadBalancers[0].SecurityGroups" --output text 2>/dev/null)"
  SG_JSON="$(aws ec2 describe-security-groups $PROFILE_ARG --region "$REGION" \
    --group-ids $ALB_SGS \
    --query "SecurityGroups[].IpPermissions[?FromPort==\`80\`].[PrefixListIds[].PrefixListId, IpRanges[].CidrIp]" \
    --output json 2>/dev/null || echo '[]')"
  echo "  our ALB SG(s): $ALB_SGS"
  echo "  port-80 ingress (prefixLists, cidrs): $(echo "$SG_JSON" | tr -d '\n ')"
  if echo "$SG_JSON" | grep -q 'pl-' && ! echo "$SG_JSON" | grep -q '0.0.0.0/0'; then
    ok "our ALB port-80 ingress is a CloudFront prefix list, not 0.0.0.0/0"
  else
    bad "our ALB port-80 ingress is NOT prefix-list-only (found 0.0.0.0/0 or no prefix list)"
  fi
fi

# =============================================================================
hdr "5c. Origin bypass — Layer 2 (header): ALB listener rules"
# Reuse the ALB ARN resolved above → its HTTP:80 listener → its rules. Default action must be a 403;
# a priority rule must forward conditioned on the X-Origin-Verify header.
if [ "$ALB_ARN" = "None" ] || [ -z "$ALB_ARN" ]; then
  bad "could not resolve ALB ARN for DNS ${ALB_DNS} — cannot inspect listener rules"
else
  LISTENER_ARN="$(aws elbv2 describe-listeners $PROFILE_ARG --region "$REGION" \
    --load-balancer-arn "$ALB_ARN" --query "Listeners[?Port==\`80\`].ListenerArn | [0]" --output text 2>/dev/null)"
  RULES="$(aws elbv2 describe-rules $PROFILE_ARG --region "$REGION" --listener-arn "$LISTENER_ARN" --output json 2>/dev/null || echo '{}')"
  # Default rule → fixed-response 403 ?
  echo "$RULES" | python3 -c "
import json,sys
r=json.load(sys.stdin).get('Rules',[])
default=[x for x in r if x.get('IsDefault')]
has403=any(
  a.get('Type')=='fixed-response' and a.get('FixedResponseConfig',{}).get('StatusCode')=='403'
  for d in default for a in d.get('Actions',[]))
hdr_rule=any(
  c.get('Field')=='http-header' and c.get('HttpHeaderConfig',{}).get('HttpHeaderName')=='X-Origin-Verify'
  for x in r for c in x.get('Conditions',[]))
print('  default-403:', has403, ' x-origin-verify-forward-rule:', hdr_rule)
sys.exit(0 if (has403 and hdr_rule) else 1)
" && ok "listener default = fixed 403 AND an X-Origin-Verify forward rule exists" \
   || bad "listener rules do not match the origin-bypass design (default-403 + X-Origin-Verify rule)"
fi

# =============================================================================
hdr "6. Security response headers present (auth-mode hardening)"
HDRS="$(curl -s -o /dev/null -D - --max-time 20 "$APP_URL/api/health" | tr -d '\r')"
check_hdr() {  # name, substring-that-must-appear-in-the-header-line
  local name="$1" want="$2"
  local line; line="$(echo "$HDRS" | awk -v n="$(echo "$name" | tr 'A-Z' 'a-z')" 'BEGIN{IGNORECASE=1} tolower($0) ~ "^"n":"{print}')"
  if [ -n "$line" ] && echo "$line" | grep -qi -- "$want"; then ok "$name present ($want)"; else bad "$name missing or wrong (want: $want)"; fi
}
check_hdr "Strict-Transport-Security" "max-age=63072000"
check_hdr "X-Content-Type-Options" "nosniff"
check_hdr "X-Frame-Options" "DENY"
check_hdr "Content-Security-Policy" "frame-ancestors 'none'"
check_hdr "Referrer-Policy" "strict-origin"
check_hdr "Cache-Control" "no-store"
# CSP must keep the SPA working: style-src allows inline (framer-motion), script-src does NOT.
CSP_LINE="$(echo "$HDRS" | awk 'BEGIN{IGNORECASE=1} tolower($0) ~ /^content-security-policy:/{print}')"
if echo "$CSP_LINE" | grep -q "style-src[^;]*'unsafe-inline'" && ! echo "$CSP_LINE" | grep -q "script-src[^;]*'unsafe-inline'"; then
  ok "CSP is SPA-safe (style-src allows inline for framer-motion; script-src does NOT)"
else
  bad "CSP shape wrong (need style-src 'unsafe-inline' AND script-src without 'unsafe-inline')"
fi

# =============================================================================
hdr "7. Interactive API docs / OpenAPI schema are NOT exposed in auth mode"
# When docs_url/openapi_url are None (auth mode), FastAPI has no such route. On the DEPLOYED image
# the SPA catch-all then serves index.html at these paths (HTTP 200, text/html) — which is fine: the
# point is that the API SCHEMA and Swagger UI are NOT served. So assert on CONTENT, not status code
# (a raw API-only deploy would 404 instead; both are acceptable — neither exposes the schema).
OPENAPI_BODY="$(curl -s --max-time 20 "$APP_URL/openapi.json")"
DOCS_BODY="$(curl -s --max-time 20 "$APP_URL/docs")"
if echo "$OPENAPI_BODY" | grep -q '"openapi"' || echo "$OPENAPI_BODY" | grep -q '"paths"'; then
  bad "/openapi.json exposes the real OpenAPI schema (should be disabled in auth mode)"
else
  ok "/openapi.json does NOT expose the schema (serves SPA shell or 404)"
fi
if echo "$DOCS_BODY" | grep -qi 'swagger\|redoc\|swagger-ui'; then
  bad "/docs serves the interactive Swagger/ReDoc UI (should be disabled in auth mode)"
else
  ok "/docs does NOT serve Swagger/ReDoc UI (serves SPA shell or 404)"
fi

# =============================================================================
hdr "RESULT"
echo "  passed: $PASS   failed: $FAIL"
[ "$FAIL" -eq 0 ] && { green "ALL SMOKE CHECKS PASSED"; exit 0; } || { red "SMOKE CHECKS FAILED"; exit 1; }
