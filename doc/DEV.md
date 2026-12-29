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
