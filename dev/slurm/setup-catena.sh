#!/bin/bash
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
# Install catena from the mounted repository into a shared virtualenv that
# both you and the jobs use, and write a cluster profile for this test cluster.
#
#   setup-catena.sh [REPO_DIR]     (default: /data)
set -euo pipefail

REPO="${1:-/data}"
USER_NAME="${CATENA_USER:-catena}"
VENV=/opt/catena
PORT="${SLURM_REST_PORT:-6820}"
API_VERSION="${SLURM_API_VERSION:-}"

log() { printf '\033[36m›\033[0m %s\n' "$*"; }

# the venv lives in a volume shared by image versions: rebuild it when the
# image's Python changed (e.g. switching between Ubuntu 24.04 and 26.04)
PY_VERSION="$(/usr/bin/python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
if [ -x "$VENV/bin/python" ] && [ "$(cat "$VENV/.python-version" 2>/dev/null)" != "$PY_VERSION" ]; then
  log "Python changed to $PY_VERSION: recreating $VENV"
  find "$VENV" -mindepth 1 -delete
fi
if [ ! -x "$VENV/bin/python" ]; then
  log "creating $VENV"
  /usr/bin/python3 -m venv "$VENV"
  echo "$PY_VERSION" > "$VENV/.python-version"
fi
log "installing catena from $REPO"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet -e "${REPO}[all]"
chmod -R a+rX "$VENV"
ln -sf "$VENV/bin/catena" /usr/local/bin/catena

# newest REST API version this slurmrestd serves, unless SLURM_API_VERSION is set
if [ -z "$API_VERSION" ]; then
  token="$(scontrol token username="$USER_NAME" lifespan=120 | cut -d= -f2)"
  for _ in $(seq 1 20); do
    curl -sf -o /dev/null -H "X-SLURM-USER-NAME: $USER_NAME" -H "X-SLURM-USER-TOKEN: $token" \
      "http://localhost:${PORT}/openapi/v3" && break
    sleep 1
  done
  API_VERSION="$(curl -sf -H "X-SLURM-USER-NAME: $USER_NAME" -H "X-SLURM-USER-TOKEN: $token" \
      "http://localhost:${PORT}/openapi/v3" | "$VENV/bin/python" -c '
import json, sys
from catena.lib.slurmrest import served_versions
print(served_versions(json.load(sys.stdin))[0])' || echo 0.0.40)"
  log "slurmrestd serves API v${API_VERSION}"
fi

HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
mkdir -p "$HOME_DIR/.catena" "$HOME_DIR/lux"
cat > "$HOME_DIR/.catena/conf.yml" <<EOF
version: 1.0
clusters:
  dev:
    backend: slurm
    api_host: localhost
    api_port: '${PORT}'
    api_version: '${API_VERSION}'
EOF
chown -R "$USER_NAME:$USER_NAME" "$HOME_DIR/.catena" "$HOME_DIR/lux"
log "catena $("$VENV/bin/catena" version 2>/dev/null | awk '{print $2}') ready for '$USER_NAME' with cluster profile 'dev'"
