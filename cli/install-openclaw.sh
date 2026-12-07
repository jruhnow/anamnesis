#!/usr/bin/env bash
# Install the pinned OpenClaw (plus the DuckDuckGo search plugin) into .openclaw/, link it for
# our plugins, and make sure a Chromium-family browser exists for the browser tool.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${OPENCLAW_VERSION:-2026.12.3}"
node -e 'const [a,b]=process.versions.node.split(".").map(Number); if (a<24||(a===24&&b<16)) { console.error("Node "+process.version+": OpenClaw needs 24.16+"); process.exit(1) }'
have() { [ -f "$ROOT/.openclaw/node_modules/$1/package.json" ] && [ "$(node -p "require('$ROOT/.openclaw/node_modules/$1/package.json').version")" = "$VERSION" ]; }
if ! have openclaw || ! have @openclaw/duckduckgo-plugin; then
  npm install "openclaw@$VERSION" "@openclaw/duckduckgo-plugin@$VERSION" --prefix "$ROOT/.openclaw" --ignore-scripts --no-audit --no-fund
fi
for p in "$ROOT"/plugins/*/; do ln -sfn "$ROOT/.openclaw/node_modules" "$p/node_modules"; done
# OpenClaw won't load plugins from group- or world-writable paths; Codespaces checks out files that way.
chmod -R go-w "$ROOT/plugins" "$ROOT/.openclaw"
if ! command -v google-chrome >/dev/null && ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null \
   && ! ls "$HOME"/.cache/ms-playwright/chromium-* "$HOME"/Library/Caches/ms-playwright/chromium-* >/dev/null 2>&1 \
   && ! ls -d "/Applications/Google Chrome.app" "/Applications/Chromium.app" "/Applications/Brave Browser.app" >/dev/null 2>&1; then
  echo "Installing Chromium for the browser tool..."
  if [ "$(uname)" = Linux ]; then deps=--with-deps; else deps=; fi
  npx -y playwright@1 install $deps chromium || echo "warning: Chromium install failed; the browser tool won't work until one is installed"
fi
echo "OpenClaw $(node -p "require('$ROOT/.openclaw/node_modules/openclaw/package.json').version") ready"
