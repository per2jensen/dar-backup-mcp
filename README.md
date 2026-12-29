<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen
SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com

License terms and warranty disclaimer:
https://github.com
-->

# `dar-backup-mcp`

A Model Context Protocol (MCP) server for inspecting, verifying, and managing [`dar-backup`](https://github.com) archives over **Streamable HTTP** and **HTTP/2**.

It is very early days - this repo is mostly just an empty shell.

I do have a private demo set up with mcp server running behind an haproxy on a remote vps  and have seen streamable HTTP over HTTP/2  :-)

## Architecture & Documentation

*   **[Design Document (`doc/DESIGN.md`)](doc/DESIGN.md):** Streamable HTTP over HTTP/2 (`h2`/`h2c`), HAProxy reverse-proxy configuration, DNS rebinding protection, and OpenShift `Route` portability.
*   **[Development Setup (`doc/DEV.md`)](doc/DEV.md):** Local Python 3.12+ setup with `uv`, running Hypercorn, `curl` HTTP/2 streaming tests, and `pytest`.

## Quick Start

```bash
# Pin Python 3.12+ and install dependencies
uv python pin 3.12
uv sync

# Run the test suite
uv run pytest -v

# Start the MCP server on 127.0.0.1:8000 (HTTP/2 h2c)
uv run dar-backup-mcp
```

## License

Licensed under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**. See [LICENSE](LICENSE) for details.

