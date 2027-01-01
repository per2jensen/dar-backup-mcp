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
Usage: tools-smoke.sh [-h|--help] [MCP_URL]

Run the dar-backup-mcp read tools against a running server and print concise
results.

Arguments:
  MCP_URL   Endpoint URL
            (default: $DAR_BACKUP_MCP_URL or http://127.0.0.1:8000/mcp)
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

if [[ $# -gt 1 ]]; then
  >&2 echo "ERROR: too many arguments."
  usage >&2
  exit 2
fi

MCP_URL="${1:-${DAR_BACKUP_MCP_URL:-http://127.0.0.1:8000/mcp}}"

call_tool() {
  local id="$1"
  local name="$2"
  local args_json="$3"
  local payload

  payload=$(jq -nc \
    --argjson id "$id" \
    --arg name "$name" \
    --argjson args "$args_json" \
    '{jsonrpc:"2.0",id:$id,method:"tools/call",params:{name:$name,arguments:$args}}')

  curl --fail-with-body -sS -N \
    -H 'Accept: application/json, text/event-stream' \
    -H 'Content-Type: application/json' \
    -d "$payload" \
    "$MCP_URL" \
    | sed -n 's/^data: //p'
}

assert_ok() {
  local result="$1"
  local label="$2"
  local is_error

  is_error=$(printf '%s\n' "$result" | jq -r '.result.isError | tostring' 2>/dev/null || echo true)
  if [[ "$is_error" != "false" ]]; then
    >&2 echo "ERROR: ${label} returned an error or no result."
    >&2 printf '%s\n' "$result"
    exit 1
  fi
}

printf 'Smoke testing MCP tools at %s\n' "$MCP_URL"

printf '\n1. ping\n'
ping_result=$(call_tool 1 ping '{}')
assert_ok "$ping_result" ping
printf 'ping: %s\n' "$(printf '%s\n' "$ping_result" | jq -r '.result.structuredContent.result')"

printf '\n2. list_backup_definitions\n'
defs_result=$(call_tool 2 list_backup_definitions '{"limit":5}')
assert_ok "$defs_result" list_backup_definitions
printf '%s\n' "$defs_result" \
  | jq -r '"definitions: " + (.result.structuredContent.backup_definitions | join(", "))'
first_def=$(printf '%s\n' "$defs_result" \
  | jq -r '.result.structuredContent.backup_definitions[0] // empty')

printf '\n3. list_archives\n'
archives_result=$(call_tool 3 list_archives '{"limit":5}')
assert_ok "$archives_result" list_archives
printf '%s\n' "$archives_result" \
  | jq -r '.result.structuredContent.archives[]? | "  " + .name + " " + .backup_type + " " + .date + " " + (.slice_count|tostring) + " slices"'
first_archive=$(printf '%s\n' "$archives_result" \
  | jq -r '.result.structuredContent.archives[0].name // empty')

if [[ -n "$first_def" ]]; then
  printf '\n4. read_backup_definition %s\n' "$first_def"
  read_args=$(jq -nc --arg definition "$first_def" '{backup_definition:$definition}')
  def_result=$(call_tool 4 read_backup_definition "$read_args")
  assert_ok "$def_result" read_backup_definition
  printf '%s\n' "$def_result" \
    | jq -r '"  " + .result.structuredContent.name + " (" + (.result.structuredContent.size_bytes|tostring) + " bytes)"'
else
  printf '\n4. read_backup_definition: no definitions found, skipping\n'
fi

if [[ -n "$first_archive" ]]; then
  printf '\n5. list_archive_contents %s\n' "$first_archive"
  contents_args=$(jq -nc --arg name "$first_archive" '{name:$name}')
  contents_result=$(call_tool 5 list_archive_contents "$contents_args")
  assert_ok "$contents_result" list_archive_contents
  printf '%s\n' "$contents_result" \
    | jq -r '"  " + .result.structuredContent.name + " lines=" + (.result.structuredContent.line_count|tostring) + " chars=" + (.result.structuredContent.returned_chars|tostring) + " truncated=" + (.result.structuredContent.truncated|tostring)'
else
  printf '\n5. list_archive_contents: no archives found, skipping\n'
fi

printf '\nAll tool smoke checks passed.\n'
