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
API_VERSION="${SLURM_API_VERSION:-0.0.40}"

log() { printf '\033[36m›\033[0m %s\n' "$*"; }

if [ ! -x "$VENV/bin/python" ]; then
  log "creating $VENV"
  /usr/bin/python3 -m venv "$VENV"
fi
log "installing catena from $REPO"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet -e "${REPO}[lux]"
chmod -R a+rX "$VENV"
ln -sf "$VENV/bin/catena" /usr/local/bin/catena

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
