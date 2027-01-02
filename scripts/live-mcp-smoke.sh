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
Usage: live-mcp-smoke.sh [-h|--help] [MCP_URL]

Run adaptive live-server checks against a running dar-backup-mcp server.
The checks cover the existing read tools, MCP tool contracts, optional
SQLite metrics, pagination, validation, and path-disclosure protections.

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
if [[ -z "$MCP_URL" ]]; then
  >&2 echo "ERROR: MCP_URL must not be empty."
  exit 2
fi

for required_command in curl jq awk; do
  if ! command -v "$required_command" >/dev/null 2>&1; then
    >&2 echo "ERROR: required command not found: ${required_command}"
    exit 2
  fi
done

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TOOLS_SMOKE_SCRIPT="${SCRIPT_DIR}/tools-smoke.sh"
if [[ ! -f "$TOOLS_SMOKE_SCRIPT" ]]; then
  >&2 echo "ERROR: baseline smoke script not found: ${TOOLS_SMOKE_SCRIPT}"
  exit 2
fi

TEMP_DIR="$(mktemp -d)"

cleanup() {
  rm -rf -- "${TEMP_DIR}"
}
trap cleanup EXIT

REQUEST_SEQ=1
SESSION_HEADERS=()

fail() {
  >&2 echo "FAIL: $1"
  exit 1
}

extract_rpc_json() {
  local source_file="$1"

  if grep -q '^data: ' "${source_file}"; then
    awk 'index($0, "data: ")==1 {print substr($0, 7); exit}' "${source_file}"
  else
    cat "${source_file}"
  fi
}

assert_jq() {
  local json_file="$1"
  local filter="$2"
  local message="$3"

  if ! jq -e "${filter}" "${json_file}" >/dev/null 2>&1; then
    >&2 echo "FAIL: ${message}"
    jq . "${json_file}" >&2 2>/dev/null || cat "${json_file}" >&2
    exit 1
  fi
  printf 'PASS %s\n' "${message}"
}

request_rpc() {
  local method="$1"
  local params_json="$2"
  local output_prefix="$3"
  local payload
  local raw_file="${output_prefix}.raw"
  local json_file="${output_prefix}.json"

  REQUEST_SEQ=$((REQUEST_SEQ + 1))
  payload=$(jq -nc \
    --argjson id "${REQUEST_SEQ}" \
    --arg method "${method}" \
    --argjson params "${params_json}" \
    '{jsonrpc:"2.0",id:$id,method:$method,params:$params}')

  if ! curl --fail-with-body -sS -N \
    -H 'Accept: application/json, text/event-stream' \
    -H 'Content-Type: application/json' \
    "${SESSION_HEADERS[@]}" \
    -d "${payload}" \
    "${MCP_URL}" > "${raw_file}"; then
    >&2 echo "ERROR: HTTP request failed for ${method}"
    cat "${raw_file}" >&2
    exit 1
  fi

  extract_rpc_json "${raw_file}" > "${json_file}"
  if ! jq -e '.result' "${json_file}" >/dev/null 2>&1; then
    >&2 echo "FAIL: ${method} did not return an MCP result"
    cat "${json_file}" >&2
    exit 1
  fi
}

call_tool() {
  local tool_name="$1"
  local arguments_json="$2"
  local output_prefix="$3"
  local params_json

  params_json=$(jq -nc \
    --arg name "${tool_name}" \
    --argjson arguments "${arguments_json}" \
    '{name:$name,arguments:$arguments}')
  request_rpc "tools/call" "${params_json}" "${output_prefix}"
}

assert_tool_ok() {
  assert_jq \
    "$1" \
    '.result.isError == false and (.result.structuredContent | type == "object")' \
    "$2"
}

assert_tool_error() {
  assert_jq "$1" '.result.isError == true' "$2"
}

assert_no_paths() {
  local json_file="$1"
  local label="$2"
  local strings_file="${json_file}.strings"
  local forbidden_count

  forbidden_count=$(jq -r '
    [.result.structuredContent
     | .. | objects | keys[]?
     | select(
         . == "file_path"
         or . == "fail_detail"
         or . == "archive_path"
         or . == "error_summary"
         or . == "backup_dir"
         or . == "config_file"
         or . == "database_path"
         or . == "db_path"
         or . == "metrics_db_path"
       )] | length
  ' "${json_file}")
  if [[ "${forbidden_count}" != "0" ]]; then
    fail "${label} exposed a forbidden path field"
  fi

  jq -r '.result.structuredContent | .. | strings' "${json_file}" \
    > "${strings_file}"
  if grep -Eq \
    '(/home/|/tmp/|/srv/|/var/|/etc/|/Users/|/opt/|/mnt/|[A-Za-z]:\\)' \
    "${strings_file}"; then
    fail "${label} exposed an absolute filesystem path"
  fi
  printf 'PASS %s exposed no filesystem paths\n' "${label}"
}

printf 'Live MCP smoke testing at %s\n' "${MCP_URL}"

printf '\nBaseline read-tool smoke\n'
if ! bash "${TOOLS_SMOKE_SCRIPT}" "${MCP_URL}" \
  > "${TEMP_DIR}/tools-smoke.out" \
  2> "${TEMP_DIR}/tools-smoke.err"; then
  cat "${TEMP_DIR}/tools-smoke.out" >&2
  cat "${TEMP_DIR}/tools-smoke.err" >&2
  fail "baseline read-tool smoke check"
fi
printf 'PASS baseline read-tool smoke\n'

initialize_payload=$(jq -nc '{
  jsonrpc:"2.0",
  id:1,
  method:"initialize",
  params:{
    protocolVersion:"2025-11-25",
    capabilities:{},
    clientInfo:{name:"dar-backup-mcp-live-smoke",version:"0.1.0"}
  }
}')
if ! curl --fail-with-body -sS \
  -D "${TEMP_DIR}/initialize.headers" \
  -o "${TEMP_DIR}/initialize.raw" \
  -H 'Accept: application/json, text/event-stream' \
  -H 'Content-Type: application/json' \
  -d "${initialize_payload}" \
  "${MCP_URL}"; then
  >&2 echo "ERROR: MCP initialize request failed"
  cat "${TEMP_DIR}/initialize.raw" >&2
  exit 1
fi
extract_rpc_json "${TEMP_DIR}/initialize.raw" > "${TEMP_DIR}/initialize.json"
assert_jq \
  "${TEMP_DIR}/initialize.json" \
  '.result.serverInfo.name == "dar-backup"' \
  "initialize handshake"

SESSION_ID=$(awk -F': ' \
  'tolower($1)=="mcp-session-id" {gsub(/\r/,"",$2); print $2; exit}' \
  "${TEMP_DIR}/initialize.headers")
if [[ -n "${SESSION_ID}" ]]; then
  SESSION_HEADERS=(-H "mcp-session-id: ${SESSION_ID}")
fi

if ! curl --fail-with-body -sS -o "${TEMP_DIR}/initialized.raw" \
  -H 'Accept: application/json, text/event-stream' \
  -H 'Content-Type: application/json' \
  "${SESSION_HEADERS[@]}" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  "${MCP_URL}"; then
  >&2 echo "ERROR: MCP initialized notification failed"
  cat "${TEMP_DIR}/initialized.raw" >&2
  exit 1
fi
printf 'PASS MCP initialized\n'

request_rpc "tools/list" '{}' "${TEMP_DIR}/tools-list"
TOOLS_LIST_FILE="${TEMP_DIR}/tools-list.json"
assert_jq \
  "${TOOLS_LIST_FILE}" \
  '.result.tools | type == "array" and length > 0' \
  "tools/list returned tools"

EXPECTED_TOOLS=(
  ping
  list_backup_definitions
  list_archives
  read_backup_definition
  list_archive_contents
  metrics_status
  list_backup_runs
  get_backup_run
  list_restore_test_samples
  list_verification_runs
  get_verification_run
  list_cleanup_runs
  list_restore_test_fail_reasons
  get_metrics_summary
  get_metrics_timeline
)
for tool_name in "${EXPECTED_TOOLS[@]}"; do
  if ! jq -e --arg name "${tool_name}" \
    '.result.tools | any(.name == $name)' \
    "${TOOLS_LIST_FILE}" >/dev/null; then
    fail "tools/list is missing ${tool_name}"
  fi
  if ! jq -e --arg name "${tool_name}" \
    '.result.tools[]
     | select(.name == $name)
     | .annotations.readOnlyHint == true
       and .annotations.idempotentHint == true
       and .annotations.openWorldHint == false' \
    "${TOOLS_LIST_FILE}" >/dev/null; then
    fail "tool ${tool_name} has incomplete read-only annotations"
  fi
done

if ! jq -e '
  (.result.tools[] | select(.name == "list_backup_runs") | .inputSchema) as $schema
  | $schema.properties.limit.minimum == 1
    and $schema.properties.limit.maximum == 100
    and $schema.properties.limit.default == 20
    and $schema.properties.offset.minimum == 0
    and ($schema.properties | has("archive_name"))
    and ($schema.properties | has("hostname"))
    and ($schema.properties | has("archive_deleted"))
    and ($schema.properties | has("started_from"))
    and ($schema.properties | has("started_to"))
    and ($schema.properties.failed_phase.anyOf[0].enum
         | contains(["PREFLIGHT", "PREREQ", "DAR", "CATALOG", "VERIFY", "PAR2"]))
    and ($schema.properties.status.anyOf[0].enum
         | contains(["SUCCESS", "WARNING", "SKIPPED", "FAILURE"]))
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "list_backup_runs schema contract mismatch"
fi

if ! jq -e '
  (.result.tools[] | select(.name == "get_backup_run") | .inputSchema) as $schema
  | ($schema.required | index("run_id") != null)
    and ($schema.required | index("row_id") == null)
    and ($schema.properties | has("row_id"))
    and $schema.properties.row_id.anyOf[0].minimum == 1
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "get_backup_run schema contract mismatch"
fi

if ! jq -e '
  (.result.tools[] | select(.name == "list_restore_test_samples") | .inputSchema) as $schema
  | ($schema.required | index("run_id") != null)
    and $schema.properties.limit.minimum == 1
    and $schema.properties.limit.maximum == 100
    and $schema.properties.limit.default == 20
    and $schema.properties.offset.minimum == 0
    and ($schema.properties.result.anyOf[0].enum
         | contains(["PASS", "FAIL", "SKIP"]))
    and ($schema.properties | has("archive_name"))
    and ($schema.properties | has("tested_from"))
    and ($schema.properties | has("tested_to"))
    and ($schema.properties.archive_type.anyOf[0].enum
         | contains(["FULL", "DIFF", "INCR"]))
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "list_restore_test_samples schema contract mismatch"
fi

if ! jq -e '
  (.result.tools[] | select(.name == "list_verification_runs") | .inputSchema) as $schema
  | $schema.properties.limit.minimum == 1
    and $schema.properties.limit.maximum == 100
    and $schema.properties.limit.default == 20
    and $schema.properties.offset.minimum == 0
    and ($schema.properties.archive_type.anyOf[0].enum
         | contains(["FULL", "DIFF", "INCR"]))
    and ($schema.properties.status.anyOf[0].enum
         | contains(["SUCCESS", "WARNING", "FAILURE"]))
    and ($schema.properties | has("archive_name"))
    and ($schema.properties | has("hostname"))
    and ($schema.properties | has("started_from"))
    and ($schema.properties | has("started_to"))
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "list_verification_runs schema contract mismatch"
fi

if ! jq -e '
  (.result.tools[] | select(.name == "get_verification_run") | .inputSchema) as $schema
  | ($schema.required | index("run_id") != null)
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "get_verification_run schema contract mismatch"
fi

if ! jq -e '
  (.result.tools[] | select(.name == "list_cleanup_runs") | .inputSchema) as $schema
  | $schema.properties.limit.minimum == 1
    and $schema.properties.limit.maximum == 100
    and $schema.properties.limit.default == 20
    and $schema.properties.offset.minimum == 0
    and ($schema.properties | has("dry_run"))
    and ($schema.properties.mode.anyOf[0].enum
         | contains(["AGE_DIFF", "AGE_INCR", "SPECIFIC"]))
    and ($schema.properties.status.anyOf[0].enum
         | contains(["SUCCESS", "PARTIAL", "FAILURE", "DRY_RUN", "SKIPPED"]))
    and ($schema.properties | has("run_id"))
    and ($schema.properties | has("archive_name"))
    and ($schema.properties | has("hostname"))
    and ($schema.properties | has("started_from"))
    and ($schema.properties | has("started_to"))
    and ($schema.properties.archive_type.anyOf[0].enum
         | contains(["FULL", "DIFF", "INCR"]))
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "list_cleanup_runs schema contract mismatch"
fi

if ! jq -e '
  (.result.tools[]
   | select(.name == "list_restore_test_fail_reasons")
   | .inputSchema) as $schema
  | $schema.properties.limit.minimum == 1
    and $schema.properties.limit.maximum == 100
    and $schema.properties.limit.default == 20
    and $schema.properties.offset.minimum == 0
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "list_restore_test_fail_reasons schema contract mismatch"
fi

if ! jq -e '
  (.result.tools[]
   | select(.name == "get_metrics_summary")
   | .inputSchema) as $schema
  | $schema.properties.limit.minimum == 1
    and $schema.properties.limit.maximum == 100
    and $schema.properties.limit.default == 20
    and $schema.properties.offset.minimum == 0
    and ($schema.properties | has("backup_definition"))
    and ($schema.properties | has("started_from"))
    and ($schema.properties | has("started_to"))
    and ($schema.properties.archive_type.anyOf[0].enum
         | contains(["FULL", "DIFF", "INCR"]))
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "get_metrics_summary schema contract mismatch"
fi

if ! jq -e '
  (.result.tools[]
   | select(.name == "get_metrics_timeline")
   | .inputSchema) as $schema
  | $schema.properties.limit.minimum == 1
    and $schema.properties.limit.maximum == 100
    and $schema.properties.limit.default == 20
    and $schema.properties.offset.minimum == 0
    and ($schema.properties | has("backup_definition"))
    and ($schema.properties | has("started_from"))
    and ($schema.properties | has("started_to"))
    and ($schema.properties.archive_type.anyOf[0].enum
         | contains(["FULL", "DIFF", "INCR"]))
    and ($schema.properties.bucket.enum
         | contains(["DAY", "WEEK", "MONTH"]))
' "${TOOLS_LIST_FILE}" >/dev/null; then
  fail "get_metrics_timeline schema contract mismatch"
fi
printf 'PASS tools/list contract\n'

call_tool "metrics_status" '{}' "${TEMP_DIR}/metrics-status"
METRICS_STATUS_FILE="${TEMP_DIR}/metrics-status.json"
assert_tool_ok "${METRICS_STATUS_FILE}" "metrics_status returned a result"
assert_no_paths "${METRICS_STATUS_FILE}" "metrics_status"
assert_jq \
  "${METRICS_STATUS_FILE}" \
  '.result.structuredContent
   | has("verification_runs_count")
     and has("cleanup_runs_count")
     and has("latest_verification_started_at")
     and has("latest_cleanup_started_at")' \
  "metrics_status includes verification and cleanup status fields"
DATABASE_STATUS=$(jq -r \
  '.result.structuredContent.database_status' \
  "${METRICS_STATUS_FILE}")

call_tool \
  "list_restore_test_fail_reasons" \
  '{"limit":2}' \
  "${TEMP_DIR}/restore-fail-reasons"
RESTORE_FAIL_REASONS_FILE="${TEMP_DIR}/restore-fail-reasons.json"
assert_tool_ok \
  "${RESTORE_FAIL_REASONS_FILE}" \
  "list_restore_test_fail_reasons returned a result"
assert_no_paths \
  "${RESTORE_FAIL_REASONS_FILE}" \
  "list_restore_test_fail_reasons"
assert_jq \
  "${RESTORE_FAIL_REASONS_FILE}" \
  '.result.structuredContent
   | (.reasons | type == "array")
     and .limit == 2
     and .returned_count <= 2
     and .total_count >= .returned_count' \
  "list_restore_test_fail_reasons pagination metadata"

case "${DATABASE_STATUS}" in
  NOT_CONFIGURED|NOT_CREATED)
    printf 'SKIP data-dependent metrics checks (database status %s)\n' \
      "${DATABASE_STATUS}"
    call_tool \
      "get_metrics_summary" \
      '{"limit":5}' \
      "${TEMP_DIR}/summary-disabled"
    SUMMARY_DISABLED_FILE="${TEMP_DIR}/summary-disabled.json"
    assert_tool_ok \
      "${SUMMARY_DISABLED_FILE}" \
      "get_metrics_summary returned a result for disabled metrics"
    assert_no_paths "${SUMMARY_DISABLED_FILE}" "get_metrics_summary disabled"
    assert_jq \
      "${SUMMARY_DISABLED_FILE}" \
      '(.result.structuredContent.database_status
        == "NOT_CONFIGURED"
        or .result.structuredContent.database_status == "NOT_CREATED")
       and .result.structuredContent.summary == null' \
      "get_metrics_summary reports disabled metrics"

    call_tool \
      "get_metrics_timeline" \
      '{"bucket":"DAY","limit":5}' \
      "${TEMP_DIR}/timeline-disabled"
    TIMELINE_DISABLED_FILE="${TEMP_DIR}/timeline-disabled.json"
    assert_tool_ok \
      "${TIMELINE_DISABLED_FILE}" \
      "get_metrics_timeline returned a result for disabled metrics"
    assert_no_paths "${TIMELINE_DISABLED_FILE}" "get_metrics_timeline disabled"
    assert_jq \
      "${TIMELINE_DISABLED_FILE}" \
      '(.result.structuredContent.database_status
        == "NOT_CONFIGURED"
        or .result.structuredContent.database_status == "NOT_CREATED")
       and .result.structuredContent.buckets == []' \
      "get_metrics_timeline reports disabled metrics"
    ;;
  AVAILABLE)
    printf 'PASS metrics database is AVAILABLE\n'
    SELECTED_BACKUP_TYPE=""

    call_tool "list_backup_runs" '{"limit":5}' "${TEMP_DIR}/backup-runs"
    BACKUP_RUNS_FILE="${TEMP_DIR}/backup-runs.json"
    assert_tool_ok "${BACKUP_RUNS_FILE}" "list_backup_runs returned a result"
    assert_no_paths "${BACKUP_RUNS_FILE}" "list_backup_runs"
    assert_jq \
      "${BACKUP_RUNS_FILE}" \
      '.result.structuredContent.database_status == "AVAILABLE"' \
      "list_backup_runs reports AVAILABLE"

    call_tool "list_backup_runs" '{"limit":1}' "${TEMP_DIR}/backup-runs-page"
    BACKUP_RUNS_PAGE_FILE="${TEMP_DIR}/backup-runs-page.json"
    assert_tool_ok \
      "${BACKUP_RUNS_PAGE_FILE}" \
      "list_backup_runs pagination returned a result"
    assert_no_paths "${BACKUP_RUNS_PAGE_FILE}" "list_backup_runs pagination"
    assert_jq \
      "${BACKUP_RUNS_PAGE_FILE}" \
      '(.result.structuredContent as $page
       | $page.limit == 1
         and $page.returned_count <= 1
         and (
           if $page.total_count > 1
           then $page.returned_count == 1
                and $page.truncated == true
                and $page.next_offset == 1
           else $page.truncated == false
                and $page.next_offset == null
           end
         ))' \
      "list_backup_runs pagination metadata"

    RUN_SELECTION=$(jq -c '
      [.result.structuredContent.runs[]
       | select(.run_id != null)]
      | sort_by(.status != "FAILURE")
      | .[0] // {}
    ' "${BACKUP_RUNS_FILE}")
    RUN_ID=$(jq -r '.run_id // empty' <<<"${RUN_SELECTION}")
    RUN_ROW_ID=$(jq -r '.id // empty' <<<"${RUN_SELECTION}")
    if [[ -n "${RUN_ID}" ]]; then
      RUN_ARGS=$(jq -nc \
        --arg run_id "${RUN_ID}" \
        --argjson row_id "${RUN_ROW_ID}" \
        '{run_id:$run_id,row_id:$row_id}')
      call_tool "get_backup_run" "${RUN_ARGS}" "${TEMP_DIR}/backup-run-detail"
      BACKUP_RUN_DETAIL_FILE="${TEMP_DIR}/backup-run-detail.json"
      assert_tool_ok \
        "${BACKUP_RUN_DETAIL_FILE}" \
        "get_backup_run returned a result"
      assert_no_paths "${BACKUP_RUN_DETAIL_FILE}" "get_backup_run"
      assert_jq \
        "${BACKUP_RUN_DETAIL_FILE}" \
        '.result.structuredContent.found == true
         and .result.structuredContent.ambiguous == false
         and .result.structuredContent.matching_rows == 1' \
        "get_backup_run found the selected run"

      BACKUP_ARCHIVE_NAME=$(jq -r '.archive_name // empty' <<<"${RUN_SELECTION}")
      BACKUP_STARTED_DATE=$(jq -r \
        '.run_started_at[0:10] // empty' <<<"${RUN_SELECTION}")
      BACKUP_FAILED_PHASE=$(jq -r \
        '.failed_phase // empty' <<<"${RUN_SELECTION}")
      BACKUP_DELETED_AT=$(jq -r \
        '.archive_deleted_at // empty' <<<"${RUN_SELECTION}")
      BACKUP_HOSTNAME=$(jq -r \
        '.result.structuredContent.run.hostname // empty' \
        "${BACKUP_RUN_DETAIL_FILE}")
      SELECTED_BACKUP_TYPE=$(jq -r \
        '.backup_type // empty' <<<"${RUN_SELECTION}")
      if [[ -n "${BACKUP_DELETED_AT}" ]]; then
        BACKUP_ARCHIVE_DELETED="true"
      else
        BACKUP_ARCHIVE_DELETED="false"
      fi
      BACKUP_FILTER_ARGS=$(jq -nc \
        --arg archive_name "${BACKUP_ARCHIVE_NAME}" \
        --arg started_date "${BACKUP_STARTED_DATE}" \
        --arg hostname "${BACKUP_HOSTNAME}" \
        --arg failed_phase "${BACKUP_FAILED_PHASE}" \
        --argjson archive_deleted "${BACKUP_ARCHIVE_DELETED}" \
        '{limit:5,archive_deleted:$archive_deleted}
         + (if $archive_name != "" then {archive_name:$archive_name} else {} end)
         + (if $started_date != ""
            then {started_from:$started_date,started_to:$started_date}
            else {} end)
         + (if $hostname != "" then {hostname:$hostname} else {} end)
         + (if $failed_phase != ""
            then {failed_phase:$failed_phase}
            else {} end)')
      call_tool \
        "list_backup_runs" \
        "${BACKUP_FILTER_ARGS}" \
        "${TEMP_DIR}/backup-runs-expanded-filter"
      BACKUP_RUNS_EXPANDED_FILE="${TEMP_DIR}/backup-runs-expanded-filter.json"
      assert_tool_ok \
        "${BACKUP_RUNS_EXPANDED_FILE}" \
        "list_backup_runs expanded filters returned a result"
      assert_no_paths \
        "${BACKUP_RUNS_EXPANDED_FILE}" \
        "list_backup_runs expanded filters"
      if ! jq -e --arg run_id "${RUN_ID}" \
        '.result.structuredContent.runs
         | any(.run_id == $run_id)' \
        "${BACKUP_RUNS_EXPANDED_FILE}" >/dev/null; then
        fail "list_backup_runs expanded filters omitted the selected run"
      fi
      printf 'PASS list_backup_runs archive, host, phase, deletion, and date filters\n'

      SAMPLE_ARGS=$(jq -nc \
        --arg run_id "${RUN_ID}" \
        '{run_id:$run_id,limit:2}')
      call_tool \
        "list_restore_test_samples" \
        "${SAMPLE_ARGS}" \
        "${TEMP_DIR}/restore-samples"
      RESTORE_SAMPLES_FILE="${TEMP_DIR}/restore-samples.json"
      assert_tool_ok \
        "${RESTORE_SAMPLES_FILE}" \
        "list_restore_test_samples returned a result"
      assert_no_paths \
        "${RESTORE_SAMPLES_FILE}" \
        "list_restore_test_samples"
      assert_jq \
        "${RESTORE_SAMPLES_FILE}" \
        '(.result.structuredContent as $samples
         | $samples.limit == 2
           and $samples.returned_count <= 2
           and (
             if $samples.total_count > 2
             then $samples.returned_count == 2
                  and $samples.truncated == true
                  and $samples.next_offset == 2
             else $samples.truncated == false
                  and $samples.next_offset == null
             end
           ))' \
        "list_restore_test_samples pagination metadata"

      SAMPLE_ROW_COUNT=$(jq -r \
        '.result.structuredContent.samples | length' \
        "${RESTORE_SAMPLES_FILE}")
      if [[ "${SAMPLE_ROW_COUNT}" != "0" ]]; then
        SAMPLE_ARCHIVE_NAME=$(jq -r \
          '.result.structuredContent.samples[0].archive_name' \
          "${RESTORE_SAMPLES_FILE}")
        SAMPLE_TESTED_DATE=$(jq -r \
          '.result.structuredContent.samples[0].tested_at[0:10]' \
          "${RESTORE_SAMPLES_FILE}")
        SAMPLE_FILTER_ARGS=$(jq -nc \
          --arg run_id "${RUN_ID}" \
          --arg archive_name "${SAMPLE_ARCHIVE_NAME}" \
          --arg tested_date "${SAMPLE_TESTED_DATE}" \
          --arg archive_type "${SELECTED_BACKUP_TYPE}" \
          '{run_id:$run_id,archive_name:$archive_name,
            tested_from:$tested_date,tested_to:$tested_date,limit:2}
           + (if $archive_type != ""
              then {archive_type:$archive_type}
              else {} end)')
        call_tool \
          "list_restore_test_samples" \
          "${SAMPLE_FILTER_ARGS}" \
          "${TEMP_DIR}/restore-samples-filtered"
        RESTORE_SAMPLES_FILTERED_FILE="${TEMP_DIR}/restore-samples-filtered.json"
        assert_tool_ok \
          "${RESTORE_SAMPLES_FILTERED_FILE}" \
          "list_restore_test_samples expanded filters returned a result"
        assert_no_paths \
          "${RESTORE_SAMPLES_FILTERED_FILE}" \
          "list_restore_test_samples expanded filters"
        if ! jq -e \
          --arg archive_name "${SAMPLE_ARCHIVE_NAME}" \
          --arg tested_date "${SAMPLE_TESTED_DATE}" \
          '.result.structuredContent.samples
           | length > 0
             and all(
               .archive_name == $archive_name
               and .tested_at[0:10] == $tested_date
             )' \
          "${RESTORE_SAMPLES_FILTERED_FILE}" >/dev/null; then
          fail "list_restore_test_samples expanded filters returned a mismatch"
        fi
        printf 'PASS list_restore_test_samples archive-type, archive-name, and date filters\n'
      fi

      SELECTED_STATUS=$(jq -r \
        '.status // empty' <<<"${RUN_SELECTION}")
      if [[ -n "${SELECTED_STATUS}" ]]; then
        STATUS_ARGS=$(jq -nc \
          --arg status "${SELECTED_STATUS}" \
          '{status:$status,limit:5}')
        call_tool \
          "list_backup_runs" \
          "${STATUS_ARGS}" \
          "${TEMP_DIR}/backup-runs-filtered"
        BACKUP_RUNS_FILTERED_FILE="${TEMP_DIR}/backup-runs-filtered.json"
        assert_tool_ok \
          "${BACKUP_RUNS_FILTERED_FILE}" \
          "list_backup_runs status filter returned a result"
        assert_no_paths \
          "${BACKUP_RUNS_FILTERED_FILE}" \
          "list_backup_runs status filter"
        if ! jq -e --arg status "${SELECTED_STATUS}" \
          '.result.structuredContent.runs
           | all(.status == $status)' \
          "${BACKUP_RUNS_FILTERED_FILE}" >/dev/null; then
          fail "list_backup_runs status filter returned a mismatched status"
        fi
        printf 'PASS list_backup_runs status filter\n'
      fi
    else
      printf 'SKIP run detail and restore-sample checks (no run_id available)\n'
    fi

    INJECTION_ARGS=$(jq -nc \
      --arg definition "x' OR 1=1 --" \
      '{backup_definition:$definition,limit:5}')
    call_tool \
      "list_backup_runs" \
      "${INJECTION_ARGS}" \
      "${TEMP_DIR}/backup-runs-injection"
    INJECTION_FILE="${TEMP_DIR}/backup-runs-injection.json"
    assert_tool_ok \
      "${INJECTION_FILE}" \
      "list_backup_runs accepted a SQL-like filter as data"
    assert_no_paths "${INJECTION_FILE}" "list_backup_runs SQL-like filter"
    assert_jq \
      "${INJECTION_FILE}" \
      '.result.structuredContent.database_status == "AVAILABLE"' \
      "SQL-like filter left metrics available"

    call_tool \
      "get_backup_run" \
      '{"run_id":"00000000-0000-0000-0000-000000000000"}' \
      "${TEMP_DIR}/backup-run-missing"
    MISSING_FILE="${TEMP_DIR}/backup-run-missing.json"
    assert_tool_ok \
      "${MISSING_FILE}" \
      "get_backup_run missing-run lookup returned a result"
    assert_no_paths "${MISSING_FILE}" "get_backup_run missing run"
    assert_jq \
      "${MISSING_FILE}" \
      '.result.structuredContent.found == false
       and .result.structuredContent.ambiguous == false
       and .result.structuredContent.matching_rows == 0' \
      "get_backup_run reports a missing run"

    DUPLICATE_RUN_ID=$(jq -r '
      [.result.structuredContent.runs[]
       | select(.run_id != null)]
      | group_by(.run_id)
      | map(select(length > 1))
      | .[0][0].run_id // empty
    ' "${BACKUP_RUNS_FILE}")
    if [[ -n "${DUPLICATE_RUN_ID}" ]]; then
      DUPLICATE_ARGS=$(jq -nc \
        --arg run_id "${DUPLICATE_RUN_ID}" \
        '{run_id:$run_id}')
      call_tool \
        "get_backup_run" \
        "${DUPLICATE_ARGS}" \
        "${TEMP_DIR}/backup-run-ambiguous"
      AMBIGUOUS_FILE="${TEMP_DIR}/backup-run-ambiguous.json"
      assert_tool_ok \
        "${AMBIGUOUS_FILE}" \
        "get_backup_run shared-run lookup returned a result"
      assert_no_paths "${AMBIGUOUS_FILE}" "get_backup_run shared run"
      assert_jq \
        "${AMBIGUOUS_FILE}" \
        '.result.structuredContent.found == false
         and .result.structuredContent.ambiguous == true
         and .result.structuredContent.matching_rows > 1
         and .result.structuredContent.run == null' \
        "get_backup_run reports shared-run ambiguity"
    else
      printf 'SKIP get_backup_run ambiguity check (no shared run_id in page)\n'
    fi

    VERIFICATION_RUNS_COUNT=$(jq -r \
      '.result.structuredContent.verification_runs_count' \
      "${METRICS_STATUS_FILE}")
    CLEANUP_RUNS_COUNT=$(jq -r \
      '.result.structuredContent.cleanup_runs_count' \
      "${METRICS_STATUS_FILE}")

    if [[ "${VERIFICATION_RUNS_COUNT}" == "null" ]]; then
      call_tool \
        "list_verification_runs" \
        '{"limit":5}' \
        "${TEMP_DIR}/verification-incompatible"
      VERIFICATION_INCOMPATIBLE_FILE="${TEMP_DIR}/verification-incompatible.json"
      assert_tool_ok \
        "${VERIFICATION_INCOMPATIBLE_FILE}" \
        "list_verification_runs returned a result"
      assert_no_paths \
        "${VERIFICATION_INCOMPATIBLE_FILE}" \
        "list_verification_runs incompatible database"
      assert_jq \
        "${VERIFICATION_INCOMPATIBLE_FILE}" \
        '.result.structuredContent.database_status == "INCOMPATIBLE"' \
        "list_verification_runs reports INCOMPATIBLE"

      call_tool \
        "get_verification_run" \
        '{"run_id":"validation-only"}' \
        "${TEMP_DIR}/verification-detail-incompatible"
      VERIFICATION_DETAIL_INCOMPATIBLE_FILE="${TEMP_DIR}/verification-detail-incompatible.json"
      assert_tool_ok \
        "${VERIFICATION_DETAIL_INCOMPATIBLE_FILE}" \
        "get_verification_run returned a result"
      assert_no_paths \
        "${VERIFICATION_DETAIL_INCOMPATIBLE_FILE}" \
        "get_verification_run incompatible database"
      assert_jq \
        "${VERIFICATION_DETAIL_INCOMPATIBLE_FILE}" \
        '.result.structuredContent.database_status == "INCOMPATIBLE"
         and .result.structuredContent.found == false' \
        "get_verification_run reports INCOMPATIBLE"
    else
      call_tool \
        "list_verification_runs" \
        '{"limit":5}' \
        "${TEMP_DIR}/verification-runs"
      VERIFICATION_RUNS_FILE="${TEMP_DIR}/verification-runs.json"
      assert_tool_ok \
        "${VERIFICATION_RUNS_FILE}" \
        "list_verification_runs returned a result"
      assert_no_paths \
        "${VERIFICATION_RUNS_FILE}" \
        "list_verification_runs"
      assert_jq \
        "${VERIFICATION_RUNS_FILE}" \
        '.result.structuredContent.database_status == "AVAILABLE"' \
        "list_verification_runs reports AVAILABLE"

      call_tool \
        "list_verification_runs" \
        '{"limit":1}' \
        "${TEMP_DIR}/verification-runs-page"
      VERIFICATION_RUNS_PAGE_FILE="${TEMP_DIR}/verification-runs-page.json"
      assert_tool_ok \
        "${VERIFICATION_RUNS_PAGE_FILE}" \
        "list_verification_runs pagination returned a result"
      assert_no_paths \
        "${VERIFICATION_RUNS_PAGE_FILE}" \
        "list_verification_runs pagination"
      assert_jq \
        "${VERIFICATION_RUNS_PAGE_FILE}" \
        '(.result.structuredContent as $page
         | $page.limit == 1
           and $page.returned_count <= 1
           and (
             if $page.total_count > 1
             then $page.returned_count == 1
                  and $page.truncated == true
                  and $page.next_offset == 1
             else $page.truncated == false
                  and $page.next_offset == null
             end
           ))' \
        "list_verification_runs pagination metadata"

      VERIFICATION_RUN_ID=$(jq -r '
        [.result.structuredContent.runs[]
         | select(.run_id != null)]
        | sort_by(.status != "FAILURE")
        | .[0].run_id // empty
      ' "${VERIFICATION_RUNS_FILE}")
      if [[ -n "${VERIFICATION_RUN_ID}" ]]; then
        VERIFICATION_ARGS=$(jq -nc \
          --arg run_id "${VERIFICATION_RUN_ID}" \
          '{run_id:$run_id}')
        call_tool \
          "get_verification_run" \
          "${VERIFICATION_ARGS}" \
          "${TEMP_DIR}/verification-detail"
        VERIFICATION_DETAIL_FILE="${TEMP_DIR}/verification-detail.json"
        assert_tool_ok \
          "${VERIFICATION_DETAIL_FILE}" \
          "get_verification_run returned a result"
        assert_no_paths \
          "${VERIFICATION_DETAIL_FILE}" \
          "get_verification_run"
        assert_jq \
          "${VERIFICATION_DETAIL_FILE}" \
          '.result.structuredContent.found == true' \
          "get_verification_run found the selected run"

        VERIFICATION_STATUS=$(jq -r --arg run_id "${VERIFICATION_RUN_ID}" '
          first(
            .result.structuredContent.runs[]
            | select(.run_id == $run_id)
            | .status
          ) // empty
        ' "${VERIFICATION_RUNS_FILE}")
        if [[ -n "${VERIFICATION_STATUS}" ]]; then
          VERIFICATION_STATUS_ARGS=$(jq -nc \
            --arg status "${VERIFICATION_STATUS}" \
            '{status:$status,limit:5}')
          call_tool \
            "list_verification_runs" \
            "${VERIFICATION_STATUS_ARGS}" \
            "${TEMP_DIR}/verification-runs-filtered"
          VERIFICATION_RUNS_FILTERED_FILE="${TEMP_DIR}/verification-runs-filtered.json"
          assert_tool_ok \
            "${VERIFICATION_RUNS_FILTERED_FILE}" \
            "list_verification_runs status filter returned a result"
          assert_no_paths \
            "${VERIFICATION_RUNS_FILTERED_FILE}" \
            "list_verification_runs status filter"
          if ! jq -e --arg status "${VERIFICATION_STATUS}" \
            '.result.structuredContent.runs | all(.status == $status)' \
            "${VERIFICATION_RUNS_FILTERED_FILE}" >/dev/null; then
            fail "list_verification_runs status filter returned a mismatched status"
          fi
          printf 'PASS list_verification_runs status filter\n'
        fi

        VERIFICATION_ARCHIVE_TYPE=$(jq -r --arg run_id "${VERIFICATION_RUN_ID}" '
          first(
            .result.structuredContent.runs[]
            | select(.run_id == $run_id)
            | .archive_type
          ) // empty
        ' "${VERIFICATION_RUNS_FILE}")
        if [[ -n "${VERIFICATION_ARCHIVE_TYPE}" ]]; then
          VERIFICATION_TYPE_ARGS=$(jq -nc \
            --arg archive_type "${VERIFICATION_ARCHIVE_TYPE}" \
            '{archive_type:$archive_type,limit:5}')
          call_tool \
            "list_verification_runs" \
            "${VERIFICATION_TYPE_ARGS}" \
            "${TEMP_DIR}/verification-runs-type-filter"
          VERIFICATION_RUNS_TYPE_FILE="${TEMP_DIR}/verification-runs-type-filter.json"
          assert_tool_ok \
            "${VERIFICATION_RUNS_TYPE_FILE}" \
            "list_verification_runs archive-type filter returned a result"
          assert_no_paths \
            "${VERIFICATION_RUNS_TYPE_FILE}" \
            "list_verification_runs archive-type filter"
          if ! jq -e --arg archive_type "${VERIFICATION_ARCHIVE_TYPE}" \
            '.result.structuredContent.runs
             | all(.archive_type == $archive_type)' \
            "${VERIFICATION_RUNS_TYPE_FILE}" >/dev/null; then
            fail "list_verification_runs archive-type filter returned a mismatched type"
          fi
          printf 'PASS list_verification_runs archive-type filter\n'
        fi

        VERIFICATION_ARCHIVE_NAME=$(jq -r \
          --arg run_id "${VERIFICATION_RUN_ID}" '
          first(
            .result.structuredContent.runs[]
            | select(.run_id == $run_id)
            | .archive_name
          ) // empty
        ' "${VERIFICATION_RUNS_FILE}")
        VERIFICATION_STARTED_DATE=$(jq -r \
          --arg run_id "${VERIFICATION_RUN_ID}" '
          first(
            .result.structuredContent.runs[]
            | select(.run_id == $run_id)
            | .started_at
          ) // empty
          | .[0:10]
        ' "${VERIFICATION_RUNS_FILE}")
        VERIFICATION_HOSTNAME=$(jq -r \
          '.result.structuredContent.run.hostname // empty' \
          "${VERIFICATION_DETAIL_FILE}")
        VERIFICATION_FILTER_ARGS=$(jq -nc \
          --arg archive_name "${VERIFICATION_ARCHIVE_NAME}" \
          --arg started_date "${VERIFICATION_STARTED_DATE}" \
          --arg archive_type "${VERIFICATION_ARCHIVE_TYPE}" \
          --arg hostname "${VERIFICATION_HOSTNAME}" \
          '{limit:5}
           + (if $archive_name != "" then {archive_name:$archive_name} else {} end)
           + (if $started_date != ""
              then {started_from:$started_date,started_to:$started_date}
              else {} end)
           + (if $archive_type != ""
              then {archive_type:$archive_type}
              else {} end)
           + (if $hostname != "" then {hostname:$hostname} else {} end)')
        call_tool \
          "list_verification_runs" \
          "${VERIFICATION_FILTER_ARGS}" \
          "${TEMP_DIR}/verification-runs-expanded-filter"
        VERIFICATION_RUNS_EXPANDED_FILE="${TEMP_DIR}/verification-runs-expanded-filter.json"
        assert_tool_ok \
          "${VERIFICATION_RUNS_EXPANDED_FILE}" \
          "list_verification_runs expanded filters returned a result"
        assert_no_paths \
          "${VERIFICATION_RUNS_EXPANDED_FILE}" \
          "list_verification_runs expanded filters"
        if ! jq -e --arg run_id "${VERIFICATION_RUN_ID}" \
          '.result.structuredContent.runs
           | any(.run_id == $run_id)' \
          "${VERIFICATION_RUNS_EXPANDED_FILE}" >/dev/null; then
          fail "list_verification_runs expanded filters omitted the selected run"
        fi
        printf 'PASS list_verification_runs archive, host, type, and date filters\n'
      else
        printf 'SKIP verification run detail check (no verification runs)\n'
      fi
    fi

    if [[ "${CLEANUP_RUNS_COUNT}" == "null" ]]; then
      call_tool \
        "list_cleanup_runs" \
        '{"limit":5}' \
        "${TEMP_DIR}/cleanup-incompatible"
      CLEANUP_INCOMPATIBLE_FILE="${TEMP_DIR}/cleanup-incompatible.json"
      assert_tool_ok \
        "${CLEANUP_INCOMPATIBLE_FILE}" \
        "list_cleanup_runs returned a result"
      assert_no_paths \
        "${CLEANUP_INCOMPATIBLE_FILE}" \
        "list_cleanup_runs incompatible database"
      assert_jq \
        "${CLEANUP_INCOMPATIBLE_FILE}" \
        '.result.structuredContent.database_status == "INCOMPATIBLE"' \
        "list_cleanup_runs reports INCOMPATIBLE"
    else
      call_tool \
        "list_cleanup_runs" \
        '{"limit":5}' \
        "${TEMP_DIR}/cleanup-runs"
      CLEANUP_RUNS_FILE="${TEMP_DIR}/cleanup-runs.json"
      assert_tool_ok \
        "${CLEANUP_RUNS_FILE}" \
        "list_cleanup_runs returned a result"
      assert_no_paths "${CLEANUP_RUNS_FILE}" "list_cleanup_runs"
      assert_jq \
        "${CLEANUP_RUNS_FILE}" \
        '.result.structuredContent.database_status == "AVAILABLE"' \
        "list_cleanup_runs reports AVAILABLE"

      call_tool \
        "list_cleanup_runs" \
        '{"limit":1}' \
        "${TEMP_DIR}/cleanup-runs-page"
      CLEANUP_RUNS_PAGE_FILE="${TEMP_DIR}/cleanup-runs-page.json"
      assert_tool_ok \
        "${CLEANUP_RUNS_PAGE_FILE}" \
        "list_cleanup_runs pagination returned a result"
      assert_no_paths \
        "${CLEANUP_RUNS_PAGE_FILE}" \
        "list_cleanup_runs pagination"
      assert_jq \
        "${CLEANUP_RUNS_PAGE_FILE}" \
        '(.result.structuredContent as $page
         | $page.limit == 1
           and $page.returned_count <= 1
           and (
             if $page.total_count > 1
             then $page.returned_count == 1
                  and $page.truncated == true
                  and $page.next_offset == 1
             else $page.truncated == false
                  and $page.next_offset == null
             end
           ))' \
        "list_cleanup_runs pagination metadata"

      CLEANUP_ROW_COUNT=$(jq -r \
        '.result.structuredContent.runs | length' \
        "${CLEANUP_RUNS_FILE}")
      if [[ "${CLEANUP_ROW_COUNT}" != "0" ]]; then
        CLEANUP_MODE=$(jq -r \
          '.result.structuredContent.runs[0].mode' \
          "${CLEANUP_RUNS_FILE}")
        CLEANUP_STATUS=$(jq -r \
          '.result.structuredContent.runs[0].status' \
          "${CLEANUP_RUNS_FILE}")
        CLEANUP_DRY_RUN=$(jq -r \
          '.result.structuredContent.runs[0].dry_run' \
          "${CLEANUP_RUNS_FILE}")
        CLEANUP_RUN_ID=$(jq -r \
          '.result.structuredContent.runs[0].run_id' \
          "${CLEANUP_RUNS_FILE}")
        CLEANUP_ARCHIVE_NAME=$(jq -r \
          '.result.structuredContent.runs[0].archive_name // empty' \
          "${CLEANUP_RUNS_FILE}")
        CLEANUP_ARCHIVE_TYPE=$(jq -r \
          '.result.structuredContent.runs[0].archive_type // empty' \
          "${CLEANUP_RUNS_FILE}")
        CLEANUP_HOSTNAME=$(jq -r \
          '.result.structuredContent.runs[0].hostname // empty' \
          "${CLEANUP_RUNS_FILE}")
        CLEANUP_STARTED_DATE=$(jq -r \
          '.result.structuredContent.runs[0].started_at[0:10]' \
          "${CLEANUP_RUNS_FILE}")
        CLEANUP_FILTER_ARGS=$(jq -nc \
          --arg mode "${CLEANUP_MODE}" \
          --arg status "${CLEANUP_STATUS}" \
          --argjson dry_run "${CLEANUP_DRY_RUN}" \
          --arg run_id "${CLEANUP_RUN_ID}" \
          --arg archive_name "${CLEANUP_ARCHIVE_NAME}" \
          --arg archive_type "${CLEANUP_ARCHIVE_TYPE}" \
          --arg hostname "${CLEANUP_HOSTNAME}" \
          --arg started_date "${CLEANUP_STARTED_DATE}" \
          '{mode:$mode,status:$status,dry_run:$dry_run,
            run_id:$run_id,started_from:$started_date,
            started_to:$started_date,limit:5}
           + (if $archive_name != "" then {archive_name:$archive_name} else {} end)
           + (if $archive_type != ""
              then {archive_type:$archive_type}
              else {} end)
           + (if $hostname != "" then {hostname:$hostname} else {} end)')
        call_tool \
          "list_cleanup_runs" \
          "${CLEANUP_FILTER_ARGS}" \
          "${TEMP_DIR}/cleanup-runs-filtered"
        CLEANUP_RUNS_FILTERED_FILE="${TEMP_DIR}/cleanup-runs-filtered.json"
        assert_tool_ok \
          "${CLEANUP_RUNS_FILTERED_FILE}" \
          "list_cleanup_runs filters returned a result"
        assert_no_paths \
          "${CLEANUP_RUNS_FILTERED_FILE}" \
          "list_cleanup_runs filters"
        if ! jq -e \
          --arg mode "${CLEANUP_MODE}" \
          --arg status "${CLEANUP_STATUS}" \
          --argjson dry_run "${CLEANUP_DRY_RUN}" \
          --arg run_id "${CLEANUP_RUN_ID}" \
          --arg archive_name "${CLEANUP_ARCHIVE_NAME}" \
          --arg archive_type "${CLEANUP_ARCHIVE_TYPE}" \
          --arg hostname "${CLEANUP_HOSTNAME}" \
          --arg started_date "${CLEANUP_STARTED_DATE}" \
          '.result.structuredContent.runs
           | length > 0
             and all(
               .mode == $mode
               and .status == $status
               and .dry_run == $dry_run
               and .run_id == $run_id
               and .started_at[0:10] == $started_date
               and ($archive_name == "" or .archive_name == $archive_name)
               and ($archive_type == "" or .archive_type == $archive_type)
               and ($hostname == "" or .hostname == $hostname)
             )' \
          "${CLEANUP_RUNS_FILTERED_FILE}" >/dev/null; then
          fail "list_cleanup_runs combined filters returned a mismatch"
        fi
        printf 'PASS list_cleanup_runs mode, status, dry_run, run_id, archive, host, and date filters\n'
      else
        printf 'SKIP cleanup filter check (no cleanup runs)\n'
      fi
    fi

    if [[ "${VERIFICATION_RUNS_COUNT}" == "null"
          || "${CLEANUP_RUNS_COUNT}" == "null" ]]; then
      call_tool \
        "get_metrics_summary" \
        '{"limit":5}' \
        "${TEMP_DIR}/summary-incompatible"
      SUMMARY_INCOMPATIBLE_FILE="${TEMP_DIR}/summary-incompatible.json"
      assert_tool_ok \
        "${SUMMARY_INCOMPATIBLE_FILE}" \
        "get_metrics_summary returned a result"
      assert_no_paths \
        "${SUMMARY_INCOMPATIBLE_FILE}" \
        "get_metrics_summary incompatible database"
      assert_jq \
        "${SUMMARY_INCOMPATIBLE_FILE}" \
        '.result.structuredContent.database_status == "INCOMPATIBLE"
         and .result.structuredContent.summary == null' \
        "get_metrics_summary reports INCOMPATIBLE"

      call_tool \
        "get_metrics_timeline" \
        '{"bucket":"DAY","limit":5}' \
        "${TEMP_DIR}/timeline-incompatible"
      TIMELINE_INCOMPATIBLE_FILE="${TEMP_DIR}/timeline-incompatible.json"
      assert_tool_ok \
        "${TIMELINE_INCOMPATIBLE_FILE}" \
        "get_metrics_timeline returned a result"
      assert_no_paths \
        "${TIMELINE_INCOMPATIBLE_FILE}" \
        "get_metrics_timeline incompatible database"
      assert_jq \
        "${TIMELINE_INCOMPATIBLE_FILE}" \
        '.result.structuredContent.database_status == "INCOMPATIBLE"
         and .result.structuredContent.buckets == []' \
        "get_metrics_timeline reports INCOMPATIBLE"
    else
      SUMMARY_ARGS=$(jq -nc \
        --arg archive_type "${SELECTED_BACKUP_TYPE}" \
        '{limit:5}
         + (if $archive_type != ""
            then {archive_type:$archive_type}
            else {} end)')
      call_tool \
        "get_metrics_summary" \
        "${SUMMARY_ARGS}" \
        "${TEMP_DIR}/metrics-summary"
      METRICS_SUMMARY_FILE="${TEMP_DIR}/metrics-summary.json"
      assert_tool_ok \
        "${METRICS_SUMMARY_FILE}" \
        "get_metrics_summary returned a result"
      assert_no_paths "${METRICS_SUMMARY_FILE}" "get_metrics_summary"
      assert_jq \
        "${METRICS_SUMMARY_FILE}" \
        '(.result.structuredContent as $result
         | $result.database_status == "AVAILABLE"
           and ($result.summary | type == "object")
           and $result.summary.backup_runs_count >= 0
           and $result.summary.verification_runs_count >= 0
           and $result.summary.restore_samples_count >= 0
           and $result.summary.cleanup_runs_count >= 0
           and (
             $result.summary.verification_failure_rate == null
             or (
               $result.summary.verification_failure_rate >= 0
               and $result.summary.verification_failure_rate <= 1
             )
           )
           and (
             $result.summary.restore_failure_rate == null
             or (
               $result.summary.restore_failure_rate >= 0
               and $result.summary.restore_failure_rate <= 1
             )
           )
           and ($result.summary.by_definition | type == "array"))' \
        "get_metrics_summary aggregate metadata"

      TIMELINE_ARGS=$(jq -nc \
        --arg archive_type "${SELECTED_BACKUP_TYPE}" \
        '{bucket:"DAY",limit:5}
         + (if $archive_type != ""
            then {archive_type:$archive_type}
            else {} end)')
      call_tool \
        "get_metrics_timeline" \
        "${TIMELINE_ARGS}" \
        "${TEMP_DIR}/metrics-timeline"
      METRICS_TIMELINE_FILE="${TEMP_DIR}/metrics-timeline.json"
      assert_tool_ok \
        "${METRICS_TIMELINE_FILE}" \
        "get_metrics_timeline returned a result"
      assert_no_paths "${METRICS_TIMELINE_FILE}" "get_metrics_timeline"
      assert_jq \
        "${METRICS_TIMELINE_FILE}" \
        '(.result.structuredContent as $timeline
         | $timeline.database_status == "AVAILABLE"
           and $timeline.bucket == "DAY"
           and ($timeline.buckets | type == "array")
           and (
             $timeline.buckets
             | all(
                 (.period_start
                  | test("^[0-9]{4}-[0-9]{2}-[0-9]{2}$"))
                 and .backup_runs_count >= 0
                 and .verification_runs_count >= 0
                 and .cleanup_runs_count >= 0
               )
           ))' \
        "get_metrics_timeline bucket metadata"
    fi
    ;;
  UNAVAILABLE|INCOMPATIBLE)
    fail "metrics database is ${DATABASE_STATUS}"
    ;;
  *)
    fail "unexpected metrics database status: ${DATABASE_STATUS}"
    ;;
esac

call_tool \
  "list_backup_runs" \
  '{"limit":0}' \
  "${TEMP_DIR}/invalid-limit"
assert_tool_error \
  "${TEMP_DIR}/invalid-limit.json" \
  "list_backup_runs rejects limit 0"

call_tool \
  "list_backup_runs" \
  '{"status":"BROKEN"}' \
  "${TEMP_DIR}/invalid-status"
assert_tool_error \
  "${TEMP_DIR}/invalid-status.json" \
  "list_backup_runs rejects an invalid status"

call_tool \
  "get_backup_run" \
  '{"run_id":""}' \
  "${TEMP_DIR}/invalid-run-id"
assert_tool_error \
  "${TEMP_DIR}/invalid-run-id.json" \
  "get_backup_run rejects an empty run_id"

call_tool \
  "list_restore_test_samples" \
  '{"run_id":"validation-only","result":"UNKNOWN"}' \
  "${TEMP_DIR}/invalid-result"
assert_tool_error \
  "${TEMP_DIR}/invalid-result.json" \
  "list_restore_test_samples rejects an invalid result"

call_tool \
  "list_verification_runs" \
  '{"limit":0}' \
  "${TEMP_DIR}/verification-invalid-limit"
assert_tool_error \
  "${TEMP_DIR}/verification-invalid-limit.json" \
  "list_verification_runs rejects limit 0"

call_tool \
  "list_verification_runs" \
  '{"status":"BROKEN"}' \
  "${TEMP_DIR}/verification-invalid-status"
assert_tool_error \
  "${TEMP_DIR}/verification-invalid-status.json" \
  "list_verification_runs rejects an invalid status"

call_tool \
  "list_verification_runs" \
  '{"archive_type":"HOURLY"}' \
  "${TEMP_DIR}/verification-invalid-type"
assert_tool_error \
  "${TEMP_DIR}/verification-invalid-type.json" \
  "list_verification_runs rejects an invalid archive type"

call_tool \
  "get_verification_run" \
  '{"run_id":""}' \
  "${TEMP_DIR}/verification-invalid-run-id"
assert_tool_error \
  "${TEMP_DIR}/verification-invalid-run-id.json" \
  "get_verification_run rejects an empty run_id"

call_tool \
  "list_cleanup_runs" \
  '{"mode":"UNKNOWN"}' \
  "${TEMP_DIR}/cleanup-invalid-mode"
assert_tool_error \
  "${TEMP_DIR}/cleanup-invalid-mode.json" \
  "list_cleanup_runs rejects an invalid mode"

call_tool \
  "list_cleanup_runs" \
  '{"status":"BROKEN"}' \
  "${TEMP_DIR}/cleanup-invalid-status"
assert_tool_error \
  "${TEMP_DIR}/cleanup-invalid-status.json" \
  "list_cleanup_runs rejects an invalid status"

call_tool \
  "list_cleanup_runs" \
  '{"dry_run":[]}' \
  "${TEMP_DIR}/cleanup-invalid-dry-run"
assert_tool_error \
  "${TEMP_DIR}/cleanup-invalid-dry-run.json" \
  "list_cleanup_runs rejects a non-boolean dry_run"

call_tool \
  "list_cleanup_runs" \
  '{"offset":-1}' \
  "${TEMP_DIR}/cleanup-negative-offset"
assert_tool_error \
  "${TEMP_DIR}/cleanup-negative-offset.json" \
  "list_cleanup_runs rejects a negative offset"

call_tool \
  "list_backup_runs" \
  '{"failed_phase":"UNKNOWN"}' \
  "${TEMP_DIR}/backup-invalid-failed-phase"
assert_tool_error \
  "${TEMP_DIR}/backup-invalid-failed-phase.json" \
  "list_backup_runs rejects an invalid failed_phase"

call_tool \
  "list_backup_runs" \
  '{"started_from":"2026-02-30"}' \
  "${TEMP_DIR}/backup-invalid-date"
assert_tool_error \
  "${TEMP_DIR}/backup-invalid-date.json" \
  "list_backup_runs rejects an invalid date"

call_tool \
  "list_backup_runs" \
  '{"started_from":"2026-02-01","started_to":"2026-01-01"}' \
  "${TEMP_DIR}/backup-reversed-date-range"
assert_tool_error \
  "${TEMP_DIR}/backup-reversed-date-range.json" \
  "list_backup_runs rejects a reversed date range"

call_tool \
  "list_cleanup_runs" \
  '{"run_id":""}' \
  "${TEMP_DIR}/cleanup-empty-run-id"
assert_tool_error \
  "${TEMP_DIR}/cleanup-empty-run-id.json" \
  "list_cleanup_runs rejects an empty run_id"

call_tool \
  "list_restore_test_samples" \
  '{"run_id":"validation-only","archive_type":"HOURLY"}' \
  "${TEMP_DIR}/sample-invalid-archive-type"
assert_tool_error \
  "${TEMP_DIR}/sample-invalid-archive-type.json" \
  "list_restore_test_samples rejects an invalid archive type"

call_tool \
  "list_restore_test_fail_reasons" \
  '{"limit":0}' \
  "${TEMP_DIR}/reasons-invalid-limit"
assert_tool_error \
  "${TEMP_DIR}/reasons-invalid-limit.json" \
  "list_restore_test_fail_reasons rejects limit 0"

call_tool \
  "get_metrics_summary" \
  '{"archive_type":"HOURLY"}' \
  "${TEMP_DIR}/summary-invalid-archive-type"
assert_tool_error \
  "${TEMP_DIR}/summary-invalid-archive-type.json" \
  "get_metrics_summary rejects an invalid archive type"

call_tool \
  "get_metrics_summary" \
  '{"started_from":"2026-02-01","started_to":"2026-01-01"}' \
  "${TEMP_DIR}/summary-reversed-date-range"
assert_tool_error \
  "${TEMP_DIR}/summary-reversed-date-range.json" \
  "get_metrics_summary rejects a reversed date range"

call_tool \
  "get_metrics_timeline" \
  '{"bucket":"YEAR"}' \
  "${TEMP_DIR}/timeline-invalid-bucket"
assert_tool_error \
  "${TEMP_DIR}/timeline-invalid-bucket.json" \
  "get_metrics_timeline rejects an invalid bucket"

call_tool \
  "get_metrics_timeline" \
  '{"offset":-1}' \
  "${TEMP_DIR}/timeline-negative-offset"
assert_tool_error \
  "${TEMP_DIR}/timeline-negative-offset.json" \
  "get_metrics_timeline rejects a negative offset"

printf '\nAll live MCP smoke checks passed.\n'
