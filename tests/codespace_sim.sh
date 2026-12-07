#!/usr/bin/env bash
# Run the test suites the way a Codespace runs them, on any Linux host with Docker:
#   - inside a container (/.dockerenv present), so OpenClaw takes its "Gateway in a
#     container" path for sandbox mounts;
#   - Docker reached through the host's socket, as the devcontainer's
#     docker-outside-of-docker feature does (CS_SIM_DOCKER=dood, the default), or a
#     separate Docker daemon inside the container, as docker-in-docker does
#     (CS_SIM_DOCKER=dind: the sandbox must turn itself off, and everything else work);
#   - the checkout owned by uid 1000, world-writable, with umask 000, as Codespaces
#     creates it;
#   - a fresh `cli/install-openclaw.sh`.
# The container borrows the host's /usr and /opt (Node 24, Python, git, Chrome), so it
# needs no image downloads.
#
# CS_SIM_CPUS limits the container's CPUs (default 2, a basic Codespace), which makes
# startup slow enough to show races between the gateway's listener and its agents.
#
# Usage: tests/codespace_sim.sh [suite ...]     (default: e2e scenarios_m3 scenarios_m4 scenarios_m5)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SUITES=("${@:-e2e scenarios_m3 scenarios_m4 scenarios_m5}")
SUITES=(${SUITES[*]})
WS="${CS_SIM_DIR:-/srv/cs-sim}"
NODE_DIR="$(dirname "$(dirname "$(command -v node)")")"
DOCKER_GID="$(stat -c %g /var/run/docker.sock)"
NAME=anamnesis-cs-sim
MODE="${CS_SIM_DOCKER:-dood}"

docker rm -f "$NAME" >/dev/null 2>&1 || true
rm -rf "$WS"; mkdir -p "$WS/workspaces/anamnesis"
git -C "$ROOT" ls-files -z | (cd "$ROOT" && xargs -0 tar -c) | tar -x -C "$WS/workspaces/anamnesis"
chown -R 1000:1000 "$WS"; chmod -R a+rwX "$WS"

bash "$ROOT/services/sandbox/ensure-image.sh"   # the sim's own base; the sandbox uses it too
CA=()
[ -f "$HOME/.ccr/ca-bundle.crt" ] && CA=(-v "$HOME/.ccr:/ccr:ro" -e NODE_EXTRA_CA_CERTS=/ccr/ca-bundle.crt -e SSL_CERT_FILE=/ccr/ca-bundle.crt -e npm_config_cafile=/ccr/ca-bundle.crt)
if [ "$MODE" = dind ]; then
  DOCKER_ARGS=(--privileged --tmpfs /var/lib/docker -e DOCKER_HOST=unix:///tmp/inner-docker.sock)
else
  DOCKER_ARGS=(-v /var/run/docker.sock:/var/run/docker.sock --group-add "$DOCKER_GID")
fi
docker run -d --name "$NAME" --hostname codespaces-sim --network host --cpus "${CS_SIM_CPUS:-2}" --tmpfs /tmp:mode=1777,exec \
  -v /usr:/usr:ro -v /opt:/opt:ro -v /etc/ssl:/etc/ssl:ro -v /etc/alternatives:/etc/alternatives:ro -v /etc/ld.so.cache:/etc/ld.so.cache:ro \
  -v "$WS/workspaces:/workspaces" "${DOCKER_ARGS[@]}" "${CA[@]}" \
  -e HTTPS_PROXY="${HTTPS_PROXY:-}" -e HTTP_PROXY="${HTTP_PROXY:-}" -e NO_PROXY="${NO_PROXY:-}" \
  -e HOME=/tmp/home -e PATH="$NODE_DIR/bin:/workspaces/anamnesis/cli:/usr/local/bin:/usr/bin:/bin" -w /workspaces/anamnesis \
  openclaw-sandbox:trixie-slim sleep infinity >/dev/null
if [ "$MODE" = dind ]; then
  # A daemon of its own, as docker-in-docker runs one (no iptables in this minimal image).
  docker exec -d "$NAME" sh -c 'dockerd --storage-driver vfs --iptables=false --bridge=none --host unix:///tmp/inner-docker.sock --exec-root /tmp/inner-exec --pidfile /tmp/inner.pid > /tmp/inner-dockerd.log 2>&1'
  for _ in $(seq 1 30); do docker exec "$NAME" test -S /tmp/inner-docker.sock && break; sleep 1; done
  docker exec "$NAME" chmod 666 /tmp/inner-docker.sock
fi
trap 'docker exec --user 1000:1000 "$NAME" sh -c "anamnesis down" >/dev/null 2>&1 || true; docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT

in_sim() { docker exec --user 1000:1000 "$NAME" sh -c "mkdir -p /tmp/home; umask 000; cd /workspaces/anamnesis; $1"; }
echo "== install (as postCreateCommand runs it)"
in_sim "bash cli/install-openclaw.sh 2>&1 | tail -1"

fail=0
for s in "${SUITES[@]}"; do
  echo "== $s"
  if in_sim "E2E_DIR=/workspaces/run-$s timeout 1800 bash tests/$s.sh" > "$WS/$s.out" 2>&1; then
    grep -E "^(ok|FAIL|skip)|PASS" "$WS/$s.out" | sed 's/^/  /'
  else
    fail=1; tail -25 "$WS/$s.out" | sed 's/^/  /'
  fi
  docker ps -aq --filter name=openclaw-sbx- | xargs -r docker rm -f >/dev/null
done
[ $fail = 0 ] && echo "ALL PASS (Codespace simulation, $MODE)" || { echo "FAILED (logs in $WS)"; exit 1; }
