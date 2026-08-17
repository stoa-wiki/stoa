#!/usr/bin/env bash
# Tear down the stoa instance. Aurora (SNAPSHOT) and S3 (RETAIN) survive by design —
# delete those manually if you truly want the data gone.
# Use AUTH=true if you deployed the auth-gated instance (so synth matches the deployed stack).
set -euo pipefail
cd "$(dirname "$0")"
export CDK_DEFAULT_REGION="${CDK_DEFAULT_REGION:-us-west-2}"
CTX=(-c arch="${ARCH:-arm64}")
if [ "${AUTH:-false}" = "true" ]; then
  CTX+=(-c auth=true)
else
  CTX+=(-c allowedIp="0.0.0.0/32")  # harmless placeholder; single-user synth needs it
fi
uv run cdk destroy --force "${CTX[@]}"
echo "Stack destroyed. Aurora snapshot + S3 bucket retained (delete manually if desired)."
