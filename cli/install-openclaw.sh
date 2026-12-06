#!/usr/bin/env bash
# Install the pinned OpenClaw into .openclaw/ and link it for the plugins.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${OPENCLAW_VERSION:-2026.12.3}"
node -e 'const [a,b]=process.versions.node.split(".").map(Number); if (a<24||(a===24&&b<16)) { console.error("Node "+process.version+": OpenClaw needs 24.16+"); process.exit(1) }'
if [ ! -f "$ROOT/.openclaw/node_modules/openclaw/package.json" ] || \
   [ "$(node -p "require('$ROOT/.openclaw/node_modules/openclaw/package.json').version")" != "$VERSION" ]; then
  npm install "openclaw@$VERSION" --prefix "$ROOT/.openclaw" --ignore-scripts --no-audit --no-fund
fi
for p in "$ROOT"/plugins/*/; do ln -sfn "$ROOT/.openclaw/node_modules" "$p/node_modules"; done
echo "OpenClaw $(node -p "require('$ROOT/.openclaw/node_modules/openclaw/package.json').version") ready"
