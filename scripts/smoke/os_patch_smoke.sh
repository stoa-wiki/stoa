#!/usr/bin/env bash
# =============================================================================
# stoa OS-patch smoke test — the container ships no pending OS security updates
# =============================================================================
#
# WHY THIS EXISTS
#   stoa's runtime image installs NO apt packages of its own — every OS-layer package
#   (liblzma5, zlib, openssl, …) is inherited transitively from the `python:3.13-slim`
#   base. Those inherited packages are the source of the recurring "OS container updates
#   required" security findings (the first was CVE-2026-34743 in liblzma5, Medium/DoS).
#   backend/Dockerfile adds an explicit `apt-get update && apt-get -y upgrade` layer to the
#   runtime stage so every build pulls the latest Debian-stable security patches instead of
#   waiting for the floating base tag to refresh. This smoke test PROVES that layer works.
#
# WHAT IT PROVES (by building the real runtime image on our deploy arch and inspecting it):
#   1. The built image has ZERO packages with a pending upgrade (`apt-get -s upgrade` lists
#      none). This is the CVE-AGNOSTIC assertion — it proves the entire "OS updates required"
#      finding class is clear at build time, not just one hardcoded CVE.
#   2. liblzma5 is at/above the CVE-2026-34743 advisory version (5.8.1-1+deb13u1) — a concrete
#      regression check anchored to the finding that motivated the layer.
#   3. `apt-get upgrade` added/removed NO packages vs the base image (the package COUNT is
#      unchanged) — proving the hardening layer patches in place and doesn't widen the blast
#      radius by pulling in new packages.
#   4. The app still imports inside the built image (boot sanity).
#
# WHEN TO RE-RUN (touch what it tests):
#   RE-RUN on any change to: backend/Dockerfile (esp. the base image tag or the apt layer),
#   or when a new "OS container updates required" finding arrives (to confirm a rebuild clears
#   it). SKIP for changes that can't affect the image's OS layer (app code, docs, frontend,
#   infra/CDK that doesn't touch the Dockerfile) — say so in the handoff.
#
# USAGE:
#   scripts/smoke/os_patch_smoke.sh
#   Env overrides:
#     STOA_SMOKE_ARCH   deploy arch to build/inspect (default: amd64 — the live Fargate task
#                       is X86_64; use arm64 to mirror a -c arch=arm64 deploy).
#     STOA_MIN_LIBLZMA  minimum acceptable liblzma5 version (default: 5.8.1-1+deb13u1).
#   Requires: docker (with the requested --platform available), run from the repo root or any
#   subdir (the script resolves the repo root itself).
#
# EXIT: 0 = all assertions passed; non-zero = at least one failed (details printed).
# =============================================================================
set -uo pipefail

ARCH="${STOA_SMOKE_ARCH:-amd64}"
PLATFORM="linux/${ARCH}"
MIN_LIBLZMA="${STOA_MIN_LIBLZMA:-5.8.1-1+deb13u1}"
TAG="stoa-os-patch-smoke:${ARCH}"

# Resolve repo root (this script lives in scripts/smoke/).
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BASE_IMAGE="$(awk 'BEGIN{f=""} /^FROM /{f=$2} END{print f}' "${ROOT}/backend/Dockerfile")"

PASS=0 FAIL=0
green() { printf '\033[32m%s\033[0m\n' "$1"; }
red()   { printf '\033[31m%s\033[0m\n' "$1"; }
ok()    { green "PASS: $1"; PASS=$((PASS+1)); }
bad()   { red   "FAIL: $1"; FAIL=$((FAIL+1)); }

command -v docker >/dev/null 2>&1 || { red "docker not found — cannot build the image"; exit 2; }

echo "=== stoa OS-patch smoke test (arch=${ARCH}, base=${BASE_IMAGE}) ==="

echo "--- building runtime image (${PLATFORM}) from backend/Dockerfile ---"
if ! docker build --platform "${PLATFORM}" -f "${ROOT}/backend/Dockerfile" -t "${TAG}" "${ROOT}" >/tmp/stoa_os_patch_build.log 2>&1; then
  red "image build FAILED — see /tmp/stoa_os_patch_build.log"; tail -20 /tmp/stoa_os_patch_build.log; exit 1
fi
green "image built: ${TAG}"

# 1. Zero pending upgrades in the built image (the CVE-agnostic, whole-finding-class check).
#    `apt-get -s upgrade` is a dry run; the "N upgraded" line reports how many packages still
#    have a newer version available. On a freshly-patched image this MUST be 0.
PENDING=$(docker run --rm --platform "${PLATFORM}" "${TAG}" bash -c \
  "apt-get update >/dev/null 2>&1 && apt-get -s upgrade 2>/dev/null | awk '/upgraded,/{print \$1}'")
if [ "${PENDING:-x}" = "0" ]; then
  ok "no pending OS security upgrades in the built image (0 upgradable)"
else
  bad "built image has ${PENDING:-?} package(s) still upgradable — the apt layer isn't patching fully"
  docker run --rm --platform "${PLATFORM}" "${TAG}" bash -c "apt-get update >/dev/null 2>&1 && apt-get -s upgrade 2>/dev/null | grep -E '^Inst' | head" || true
fi

# 2. liblzma5 at/above the CVE-2026-34743 advisory version (concrete regression anchor).
#    The version compare runs INSIDE the container (dpkg lives there, not on a macOS/host runner).
LZMA=$(docker run --rm --platform "${PLATFORM}" "${TAG}" dpkg-query -W -f='${Version}' liblzma5 2>/dev/null)
if [ -n "${LZMA}" ] && docker run --rm --platform "${PLATFORM}" "${TAG}" \
     dpkg --compare-versions "${LZMA}" ge "${MIN_LIBLZMA}"; then
  ok "liblzma5 ${LZMA} >= ${MIN_LIBLZMA} (CVE-2026-34743 patched)"
else
  bad "liblzma5 is '${LZMA:-<absent>}', need >= ${MIN_LIBLZMA} (CVE-2026-34743)"
fi

# 3. Package COUNT unchanged vs base — plain `upgrade` patches in place, adds/removes nothing.
BASE_COUNT=$(docker run --rm --platform "${PLATFORM}" "${BASE_IMAGE}" bash -c "dpkg-query -W 2>/dev/null | wc -l" | tr -d ' ')
IMG_COUNT=$(docker run --rm --platform "${PLATFORM}" "${TAG}" bash -c "dpkg-query -W 2>/dev/null | wc -l" | tr -d ' ')
if [ -n "${BASE_COUNT}" ] && [ "${BASE_COUNT}" = "${IMG_COUNT}" ]; then
  ok "package set unchanged vs base (${IMG_COUNT} packages — no new packages, blast radius contained)"
else
  bad "package count changed: base=${BASE_COUNT:-?} image=${IMG_COUNT:-?} (the upgrade added/removed packages)"
fi

# 4. App still imports inside the built image (boot sanity — no DB needed).
if docker run --rm --platform "${PLATFORM}" -e PYTHONPATH=/app "${TAG}" \
     python -c "import stoa.entrypoint, stoa.config" >/dev/null 2>&1; then
  ok "stoa imports inside the built image"
else
  bad "stoa failed to import inside the built image — the apt layer broke the runtime"
fi

echo "=== OS-patch smoke: ${PASS} passed, ${FAIL} failed ==="
[ "${FAIL}" -eq 0 ]
