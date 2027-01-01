#!/usr/bin/env bash

# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This file is part of dar-backup-mcp:
# https://github.com/per2jensen/dar-backup-mcp
#
# License terms and warranty disclaimer:
# https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE
#
# or see the included `LICENSE` file.

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: deploy-user.sh [-h|--help] [--config-file PATH] [--host HOST] [--port PORT] [--verbose]

Build the dar-backup-mcp wheel, install it as a uv tool for the current user,
and run the MCP server in the foreground.

Options:
  --config-file PATH  dar-backup.conf to load
                      (default: $DAR_BACKUP_CONFIG_FILE or
                      ~/.config/dar-backup/dar-backup.conf)
  --host HOST         Bind host (default: $DAR_BACKUP_MCP_HOST or 127.0.0.1)
  --port PORT         Bind port, 1-65535
                      (default: $DAR_BACKUP_MCP_PORT or 8000)
  --verbose           Log server startup settings (forwarded to the server)
  -h, --help          Show this help and exit

MCP_ALLOWED_HOSTS is passed through to the server when set.
EOF
}

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

CONFIG_FILE=""
HOST="${DAR_BACKUP_MCP_HOST:-127.0.0.1}"
PORT="${DAR_BACKUP_MCP_PORT:-8000}"
VERBOSE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --config-file)
      if [[ $# -lt 2 ]]; then
        >&2 echo "ERROR: --config-file requires a path."
        exit 2
      fi
      CONFIG_FILE="$2"
      shift 2
      ;;
    --host)
      if [[ $# -lt 2 ]]; then
        >&2 echo "ERROR: --host requires a value."
        exit 2
      fi
      HOST="$2"
      shift 2
      ;;
    --port)
      if [[ $# -lt 2 ]]; then
        >&2 echo "ERROR: --port requires a value."
        exit 2
      fi
      PORT="$2"
      shift 2
      ;;
    --verbose)
      VERBOSE="1"
      shift
      ;;
    *)
      >&2 echo "ERROR: unknown argument '$1'."
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "$(id -u)" -eq 0 ]]; then
  >&2 echo "ERROR: deploy-user.sh must be run as a regular user, not root."
  exit 2
fi

if [[ -z "$HOST" ]]; then
  >&2 echo "ERROR: host must not be empty."
  exit 2
fi

if [[ ! "$PORT" =~ ^[0-9]+$ ]]; then
  >&2 echo "ERROR: port must be an integer between 1 and 65535."
  exit 2
fi

if (( PORT < 1 || PORT > 65535 )); then
  >&2 echo "ERROR: port must be between 1 and 65535."
  exit 2
fi

if [[ -z "$CONFIG_FILE" ]]; then
  CONFIG_FILE="${DAR_BACKUP_CONFIG_FILE:-}"
fi

if [[ -z "$CONFIG_FILE" ]]; then
  CONFIG_FILE="${HOME}/.config/dar-backup/dar-backup.conf"
fi

CONFIG_FILE="${CONFIG_FILE/#\~/${HOME}}"
if [[ ! -f "$CONFIG_FILE" || ! -r "$CONFIG_FILE" ]]; then
  >&2 echo "ERROR: configuration file does not exist or is not readable: $CONFIG_FILE"
  exit 2
fi

CONFIG_DIR="$(cd "$(dirname "$CONFIG_FILE")" && pwd)"
CONFIG_FILE="${CONFIG_DIR}/$(basename "$CONFIG_FILE")"

printf '1. Building wheel in %s...\n' "$REPO_ROOT"
rm -rf "${REPO_ROOT}/dist"
(
  cd "$REPO_ROOT"
  uv build
)

shopt -s nullglob
WHEEL_FILES=("${REPO_ROOT}"/dist/dar_backup_mcp-*.whl)
shopt -u nullglob

if [[ "${#WHEEL_FILES[@]}" -ne 1 ]]; then
  >&2 echo "ERROR: expected exactly one built wheel in dist/, found ${#WHEEL_FILES[@]}."
  exit 1
fi

WHEEL_FILE="${WHEEL_FILES[0]}"

printf '2. Installing %s as a uv tool for %s...\n' \
  "$(basename "$WHEEL_FILE")" \
  "$USER"
uv tool install "$WHEEL_FILE" --force

BIN_DIR="${UV_TOOL_BIN_DIR:-${HOME}/.local/bin}"
EXECUTABLE="${BIN_DIR}/dar-backup-mcp"
if [[ ! -x "$EXECUTABLE" ]]; then
  >&2 echo "ERROR: installed executable not found at $EXECUTABLE."
  exit 1
fi

printf '3. Starting dar-backup-mcp in the foreground (Ctrl+C to stop).\n'
printf 'MCP endpoint: http://%s:%s/mcp\n' "$HOST" "$PORT"
SERVER_ARGS=(--config-file "$CONFIG_FILE" --host "$HOST" --port "$PORT")
if [[ "$VERBOSE" == "1" ]]; then
  SERVER_ARGS+=(--verbose)
fi
exec "$EXECUTABLE" "${SERVER_ARGS[@]}"
