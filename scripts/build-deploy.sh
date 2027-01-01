#!/usr/bin/env bash

# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This file is part of dar-backup-mcp:
# https://github.com/perjensen/dar-backup-mcp
#
# License terms and warranty disclaimer:
# https://github.com/perjensen/dar-backup-mcp/blob/main/LICENSE
#
# or see the included `LICENSE` file.

set -euo pipefail

quote_remote() {
  local value="$1"
  value=${value//\'/\'\\\'\'}
  printf "'%s'" "$value"
}

usage() {
  cat << 'EOF'
Usage: build-deploy.sh [-h|--help] [REMOTE_HOST] [ALLOWED_HOSTS]

Build the local dar-backup-mcp wheel, install it on a remote VPS via uv,
and run the MCP server in the foreground over SSH.

Arguments:
  REMOTE_HOST    SSH target IP or hostname (default: $DAR_BACKUP_MCP_REMOTE_HOST)
  ALLOWED_HOSTS  Comma-separated Host headers for MCP DNS rebinding protection
                 (default: $DAR_BACKUP_MCP_ALLOWED_HOSTS, e.g. <dns-name>:8443)

Optional environment variables:
  DAR_BACKUP_MCP_REMOTE_USER   SSH user (default: root)
  DAR_BACKUP_MCP_REMOTE_CONF   Remote dar-backup.conf path
                               (default: /srv/dar-backup/dar-backup.conf)
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

REMOTE_HOST="${1:-${DAR_BACKUP_MCP_REMOTE_HOST:-}}"
ALLOWED_HOSTS="${2:-${DAR_BACKUP_MCP_ALLOWED_HOSTS:-}}"
REMOTE_USER="${DAR_BACKUP_MCP_REMOTE_USER:-root}"
REMOTE_CONF="${DAR_BACKUP_MCP_REMOTE_CONF:-/srv/dar-backup/dar-backup.conf}"

if [[ -z "$REMOTE_HOST" ]]; then
  >&2 echo "ERROR: REMOTE_HOST is required (pass as arg 1 or set DAR_BACKUP_MCP_REMOTE_HOST)."
  exit 2
fi

if [[ -z "$ALLOWED_HOSTS" ]]; then
  >&2 echo "ERROR: ALLOWED_HOSTS is required (pass as arg 2 or set DAR_BACKUP_MCP_ALLOWED_HOSTS)."
  exit 2
fi

printf "1. Building wheel...\n"
rm -rf dist/
uv build

WHEEL_FILE=(dist/dar_backup_mcp-*.whl)
if [[ ${#WHEEL_FILE[@]} -ne 1 || ! -f "${WHEEL_FILE[0]}" ]]; then
  >&2 echo "ERROR: Expected exactly one built wheel in dist/."
  exit 1
fi

REMOTE_WHEEL="/tmp/$(basename "${WHEEL_FILE[0]}")"
REMOTE_WHEEL_Q="$(quote_remote "$REMOTE_WHEEL")"

printf "2. Uploading and installing %s on %s@%s...\n" "${WHEEL_FILE[0]}" "$REMOTE_USER" "$REMOTE_HOST"
scp "${WHEEL_FILE[0]}" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_WHEEL}"
ssh "${REMOTE_USER}@${REMOTE_HOST}" \
  "\$HOME/.local/bin/uv tool install ${REMOTE_WHEEL_Q} --force && rm -f ${REMOTE_WHEEL_Q}"

printf "3. Starting dar-backup-mcp on %s (Ctrl+C to stop)...\n" "$REMOTE_HOST"
ALLOWED_HOSTS_Q="$(quote_remote "$ALLOWED_HOSTS")"
REMOTE_CONF_Q="$(quote_remote "$REMOTE_CONF")"
ssh -t "${REMOTE_USER}@${REMOTE_HOST}" \
  "pkill -f 'python[0-9.]+ .*dar-backup-mcp' || true; MCP_ALLOWED_HOSTS=${ALLOWED_HOSTS_Q} \$HOME/.local/bin/dar-backup-mcp --config-file ${REMOTE_CONF_Q}"


