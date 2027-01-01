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
  cat << 'EOF'
Usage: smoke-test-mcp.sh [-h|--help] [MCP_URL] [CA_CERT]

Run an HTTP/2 MCP initialize handshake and call list_archives against a running
dar-backup-mcp server.

Arguments:
  MCP_URL   Endpoint URL (default: $DAR_BACKUP_MCP_URL or https://<dns-name>:8443/mcp)
  CA_CERT   Path to CA certificate (optional; default: $DAR_BACKUP_MCP_CA_CERT,
            else $HOME/dar-backup-mcp.crt if present, else system trust store)
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

MCP_URL="${1:-${DAR_BACKUP_MCP_URL:-https://<dns-name>:8443/mcp}}"
CA_CERT="${2:-${DAR_BACKUP_MCP_CA_CERT:-}}"

CURL_CA_ARGS=()
if [[ -n "$CA_CERT" ]]; then
  if [[ ! -f "$CA_CERT" ]]; then
    >&2 echo "ERROR: CA certificate not found: $CA_CERT"
    exit 2
  fi
  CURL_CA_ARGS=(--cacert "$CA_CERT")
elif [[ -f "$HOME/dar-backup-mcp.crt" ]]; then
  CURL_CA_ARGS=(--cacert "$HOME/dar-backup-mcp.crt")
fi

printf "1. Initialize & grab SESSION_ID (if stateful)\n"
SESSION_ID=$(curl "${CURL_CA_ARGS[@]}" --fail-with-body -sS -D - -o /dev/null --http2 \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl-haproxy","version":"0.1.0"}}}' \
  "$MCP_URL" | awk -F': ' 'tolower($1)=="mcp-session-id" {gsub(/\r/,"",$2); print $2}')

printf "SESSION_ID: '%s'\n\n" "$SESSION_ID"

SESSION_HEADER=()
if [[ -n "$SESSION_ID" ]]; then
  SESSION_HEADER=(-H "mcp-session-id: $SESSION_ID")
fi

printf "2. Acknowledge initialization\n"
curl "${CURL_CA_ARGS[@]}" --fail-with-body -sS -o /dev/null --http2 \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  "${SESSION_HEADER[@]}" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  "$MCP_URL"

printf "3. Call list_archives through HAProxy\n"
curl "${CURL_CA_ARGS[@]}" --fail-with-body -sS -N --http2 \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  "${SESSION_HEADER[@]}" \
  -d '{
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {
      "name": "list_archives",
      "arguments": {"limit": 5}
    }
  }' \
  "$MCP_URL" \
  | sed -n 's/^data: //p' \
  | jq '.result.structuredContent.archives[] | {name, backup_definition, backup_type, date, slice_count, complete, total_size_bytes}'

