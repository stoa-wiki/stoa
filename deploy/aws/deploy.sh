#!/usr/bin/env bash
# Deploy the stoa instance to us-west-2.
#   Default:     single-user, IP-locked HTTP ALB (auto-detects your public IP;
#                override with ALLOWED_IP=1.2.3.4/32).
#   AUTH=true:   multi-user (auth) mode — HTTPS via CloudFront + Cognito login, ALB
#                reachable only via CloudFront. No IP needed (auth is the access control).
#   Domain seam: STOA_DOMAIN=stoa.example.com STOA_CERT_ARN=arn:aws:acm:us-east-1:...:cert/...
set -euo pipefail
cd "$(dirname "$0")"

export CDK_DEFAULT_REGION="${CDK_DEFAULT_REGION:-us-west-2}"
ARCH="${ARCH:-$( [ "$(uname -m)" = "arm64" ] || [ "$(uname -m)" = "aarch64" ] && echo arm64 || echo amd64 )}"
AUTH="${AUTH:-false}"

CTX=(-c arch="${ARCH}")
if [ "${AUTH}" = "true" ]; then
  CTX+=(-c auth=true)
  # Origin-verify secret: the ALB trusts ONLY our CloudFront via this header (closes the shared
  # CloudFront-prefix-list origin bypass). Generate one if unset — BUT for a STABLE instance PIN it
  # via env (ORIGIN_SECRET=…) so re-deploys reuse the same value; otherwise every
  # deploy rotates the header and forces a CloudFront + listener-rule update.
  ORIGIN_SECRET="${ORIGIN_SECRET:-$(openssl rand -hex 24)}"
  CTX+=(-c originSecret="${ORIGIN_SECRET}")
  # Optional bring-your-own-domain (both required together; cert must be in us-east-1).
  if [ -n "${STOA_DOMAIN:-}" ] && [ -n "${STOA_CERT_ARN:-}" ]; then
    CTX+=(-c domain="${STOA_DOMAIN}" -c certArn="${STOA_CERT_ARN}")
    echo "Domain:  ${STOA_DOMAIN} (custom ACM cert)"
  fi
  echo "Mode:    auth-gated (HTTPS via CloudFront + Cognito login)"
  echo "Origin:  X-Origin-Verify header set (pin ORIGIN_SECRET to avoid re-deploy rotation)"
else
  # Single-user mode still needs the IP lock. Context flags go on EVERY cdk command:
  # bootstrap also synthesizes the app to discover environments, so it trips the stack's
  # fail-loud allowedIp guard without them.
  if [ -z "${ALLOWED_IP:-}" ]; then
    IP="$(curl -fsS https://checkip.amazonaws.com)"
    ALLOWED_IP="${IP}/32"
  fi
  CTX+=(-c allowedIp="${ALLOWED_IP}")
  echo "Mode:    single-user (IP-locked HTTP)"
  echo "Allowed: ${ALLOWED_IP}"
fi
echo "Region:  ${CDK_DEFAULT_REGION}"
echo "Arch:    ${ARCH}"

uv sync
# Bootstrap is idempotent; safe to run every deploy.
uv run cdk bootstrap "${CTX[@]}" "aws://$(aws sts get-caller-identity --query Account --output text)/${CDK_DEFAULT_REGION}"
uv run cdk deploy --require-approval never "${CTX[@]}"
if [ "${AUTH}" = "true" ]; then
  echo "Done. The AppUrl output above is the HTTPS URL to share with your users."
else
  echo "Done. The AlbUrl output above is your instance URL."
fi
