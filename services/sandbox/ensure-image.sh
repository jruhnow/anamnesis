#!/usr/bin/env bash
# Make sure the sandbox image exists: OpenClaw's own build first (needs Docker Hub), then a
# minimal stand-in from host binaries (build-image.sh) where Docker Hub is unreachable.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
IMAGE=openclaw-sandbox:trixie-slim
docker image inspect "$IMAGE" >/dev/null 2>&1 && exit 0
OC="$HERE/../../.openclaw/node_modules/openclaw/scripts/sandbox-image-build.sh"
if [ -x "$OC" ] && timeout 600 bash "$OC" >/dev/null 2>&1 && docker image inspect "$IMAGE" >/dev/null 2>&1; then exit 0; fi
echo "Building a minimal stand-in sandbox image (Docker Hub unreachable)..." >&2
bash "$HERE/build-image.sh" >/dev/null
