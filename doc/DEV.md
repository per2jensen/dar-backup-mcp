<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen
SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com

License terms and warranty disclaimer:
https://github.com
-->

# Development Setup (`dar-backup-mcp`)

This project is managed with [`uv`](https://astral.sh) and targets compatibility with **Python 3.12+** (matching the default system Python on Ubuntu 24.04 LTS).

> **Note:** For environment-specific hostnames, certificates, and private deployment steps, create a gitignored `doc/DEV_LOCAL.md` file locally (matched by `doc/*LOCAL*` in `.gitignore`).

## Prerequisites

*   **`uv`** installed ([installation guide](https://astral.sh))

## Environment Setup

1.  **Clone the repository:**
    ```bash
    git clone https://github.com
    cd dar-backup-mcp
    ```

2.  **Pin Python 3.12 (Recommended):**
    Pin Python 3.12 locally so development and testing match Ubuntu 24.04 LTS environments without restricting `requires-python` in `pyproject.toml`:
    ```bash
    uv python pin 3.12
    ```
    *Note: If Python 3.12 is not installed on your system, `uv` will download and manage a standalone copy automatically.*

3.  **Create the virtual environment and install dependencies:**
    ```bash
    uv sync
    ```

4.  **Verify the active Python version:**
    ```bash
    uv run python --version
    # Expected: Python 3.12.x
    ```

## Project Layout

```text
dar-backup-mcp/
├── pyproject.toml
├── doc/
│   ├── DESIGN.md          # Architecture, HTTP/2 & reverse-proxy design
│   └── DEV.md             # Development setup & workflow documentation
├── src/
│   └── dar_backup_mcp/
│       ├── __init__.py    # Package & CLI entry point (`main`)
│       └── server.py      # MCPServer definition, ASGI app & tool handlers
└── tests/
    └── test_smoke.py      # HTTP/2 handshake and incremental streaming smoke tests
```

## Common Development Commands

*   **Run the MCP server (HTTP/2 `h2c` on `127.0.0.1:8000`):**
    ```bash
    uv run dar-backup-mcp
    ```
    The optional `stream_test` tool is only registered when
    `DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS=1`.

    To allow requests proxied from an external hostname (avoiding `HTTP 421 Invalid Host header` from DNS rebinding protection), set `MCP_ALLOWED_HOSTS`:
    ```bash
    MCP_ALLOWED_HOSTS="example.com" uv run dar-backup-mcp
    ```

*   **Run with auto-reload during development:**
    ```bash
    DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS=1 \
      uv run hypercorn dar_backup_mcp.server:app --bind 127.0.0.1:8000 --reload
    ```

*   **Test HTTP/2 streaming manually with `curl`:**
    Start the server with `DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS=1` before running
    this example, otherwise the `stream_test` tool is not registered.
    ```bash
    # 1. Initialize & grab SESSION_ID
    SESSION_ID=\$(curl -sS -D - -o /dev/null --http2-prior-knowledge \
      -H "Accept: application/json, text/event-stream" \
      -H "Content-Type: application/json" \
      -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl-stream","version":"0.1.0"}}}' \
      http://localhost:8000/mcp | awk -F': ' 'tolower(\$1)=="mcp-session-id" {gsub\((/\r/,\)"",\$2); print \$2}')

    echo "SESSION_ID=\$SESSION_ID"

    # 2. Acknowledge initialization
    curl -sS -o /dev/null --http2-prior-knowledge \
      -H "Accept: application/json, text/event-stream" \
      -H "Content-Type: application/json" \
      -H "mcp-session-id: \$SESSION_ID" \
      -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
      http://localhost:8000/mcp

    # 3. Call `stream_test` with -N (no buffering) and a 1s delay per step
    curl -N -i --http2-prior-knowledge \
      -H "Accept: application/json, text/event-stream" \
      -H "Content-Type: application/json" \
      -H "mcp-session-id: \$SESSION_ID" \
      -d '{
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
          "name": "stream_test",
          "arguments": {"steps": 3, "delay": 1.0},
          "_meta": {"progressToken": "tok-1"}
        }
      }' \
      http://localhost:8000/mcp
    ```

*   **Run tests with pytest:**
    ```bash
    uv run pytest -v
    ```

*   **Lint and format with Ruff:**
    ```bash
    uv run ruff check .
    uv run ruff format .
    ```

*   **Reset the `.venv` Python version:**
    If `.venv` was previously built with a different Python version and needs a clean rebuild:
    ```bash
    uv venv --python 3.12 --clear
    uv sync
    ```

## Building & Installing as a CLI Tool

Because `[project.scripts]` defines the `dar-backup-mcp` entry point, you can build a wheel and install it as an isolated tool via `uv`:

```bash
# Build distribution wheel
uv build

# Install globally as an isolated uv tool
uv tool install dist/dar_backup_mcp-*.whl --force

# Or run directly without a persistent install
uvx --from . dar-backup-mcp
```

## Running Locally as the Current User

For local development against a specific `dar-backup.conf`, build and install
the wheel as a user tool and run the server in the foreground:

```bash
./scripts/deploy-user.sh --config-file ~/path/to/dar-backup.conf
```

The script refuses to run as root, builds the wheel, installs it with
`uv tool install --force` for the current user, and then starts
`dar-backup-mcp` in the foreground with `exec`. Ctrl+C stops the server
directly, and no systemd unit or background process is left behind.

With no `--config-file` argument, the script uses `DAR_BACKUP_CONFIG_FILE`
when set, and otherwise fails unless `--allow-default-config` or
`DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG=1` opts in to the default
`~/.config/dar-backup/dar-backup.conf`. The bind host and port default to
`127.0.0.1` and `8000`, and honour `DAR_BACKUP_MCP_HOST` and
`DAR_BACKUP_MCP_PORT` when set. `MCP_ALLOWED_HOSTS` is passed through to the
server when set. Pass `--verbose` to forward the flag to the server and log
its startup settings. Run `./scripts/deploy-user.sh --help` for the full
option list.

## Smoke testing the running server

With the foreground server running, exercise the read tools and print concise
summaries with:

```bash
./scripts/tools-smoke.sh
```

The script defaults to `http://127.0.0.1:8000/mcp` and fails fast when the
server is unreachable or a tool returns an error. Pass an endpoint as the
first argument, or set `DAR_BACKUP_MCP_URL`, to target another server. Each
incoming request is logged on the server side with the client address,
client name (when the client sends `initialize`), MCP method, and tool name.

For the full adaptive live-server check, including MCP tool contracts,
metrics status, conditional run-detail checks, pagination, validation, and
path-disclosure checks, run:

```bash
./scripts/live-mcp-smoke.sh http://127.0.0.1:8000/mcp
```

The script first runs `tools-smoke.sh`, then initializes an MCP session and
validates `tools/list`. If the optional metrics database is
`NOT_CONFIGURED` or `NOT_CREATED`, the data-dependent checks are reported as
`SKIP`; `UNAVAILABLE` or `INCOMPATIBLE` fail the run. When metrics are
available, the script chooses a recorded run (preferring a failed run),
follows its `run_id` into the detail and restore-sample tools, and exercises
verification detail and cleanup filters when those tables exist. It exercises
date, archive-name, hostname, archive-type, failed-phase, deletion-state, and
cleanup `run_id` filters where usable rows are available, then validates the
failure-reason lookup, summary, and day-bucketed timeline. Older databases are
checked for the expected `INCOMPATIBLE` phase 2 and reporting states while
keeping `metrics_status` available. Every response is checked for forbidden
filesystem path fields and absolute path values. The script prints stable
`PASS`, `SKIP`, and `FAIL` lines and exits nonzero on failure.

Three stable, searchable log tokens are emitted for every request:

- `MCP_REQUEST` - one line per inbound request with client, user, method,
  tool, and arguments.
- `MCP_RESULT` - one line per completed tool call with its result summary.
- `MCP_RESPONSE` - one line per completed response with the HTTP status.

Every line carries a server-generated `request_id` UUID at a fixed column, so
the three lines for one request can be paired by eye or with `grep`.

## Connecting Codex to the Local MCP Server

While the foreground server is running, point Codex at the Streamable HTTP
endpoint by adding this to `~/.codex/config.toml`:

```toml
[mcp_servers.dar-backup-mcp]
url = "http://127.0.0.1:8000/mcp"
```

Restart Codex after saving the file. The server's DNS rebinding protection
allows `127.0.0.1` by default, so no `MCP_ALLOWED_HOSTS` value is needed for a
localhost connection. If the server is bound to another interface or reached
through a reverse proxy, start it with a matching `MCP_ALLOWED_HOSTS` value.
