<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen

SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com/per2jensen/dar-backup-mcp

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE

or see the included `LICENSE` file.
-->

# Environment handling and security

This document describes how `dar-backup-mcp` reads environment variables and
how it prepares the environment for external programs.

## Trust model

Environment variables are input. They can influence file paths, locale
handling, executable lookup, shell startup, and dynamic loader behaviour.
`dar-backup-mcp` therefore treats them as untrusted by default for child
processes.

Production code reads process environment variables only through
`dar_backup_mcp.environment.AppEnvironment`. It never uses `os.environ`,
`os.getenv()`, or direct dictionary access. Child process environments are
built with `dar_backup_mcp.environment.build_child_environment`, which returns
a fresh dictionary and never mutates the shared `os.environ`.

## Variables read directly

| Variable | Purpose |
| --- | --- |
| `DAR_BACKUP_MCP_CONFIG_FILE` | Alternative config file path |
| `DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG` | Allow the default config path |
| `DAR_BACKUP_MCP_HOST` | Host interface the Hypercorn server binds to |
| `DAR_BACKUP_MCP_PORT` | Port the Hypercorn server binds to |
| `DAR_BACKUP_MCP_MAX_DIR_ENTRIES` | Per-call filesystem entry scan cap |
| `DAR_BACKUP_MCP_MAX_DEFINITION_CONTENT_BYTES` | Per-call cap on a backup definition's served size |
| `DAR_BACKUP_MCP_MAX_ARCHIVE_LISTING_CHARS` | Per-call character cap on an archive listing |
| `DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS` | Register the `stream_test` debug tool |
| `MCP_ALLOWED_HOSTS` | Extra hosts allowed by DNS rebinding protection |

The `--config-file` CLI option is recorded in process state for the lifetime
of the server and takes precedence over `DAR_BACKUP_MCP_CONFIG_FILE`. It is
not written back into the process environment.

## Child environment allowlist

`build_child_environment` builds a fresh environment for every child process.
Only these variables are copied by default:

| Group | Variables |
| --- | --- |
| Identity and home | `HOME`, `USER`, `LOGNAME` |
| Executable lookup | `PATH` |
| Temporary files | `TMPDIR`, `TMP`, `TEMP` |
| Timezone | `TZ` |
| Locale | `LANG`, `LC_CTYPE`, `LC_NUMERIC`, `LC_TIME`, `LC_COLLATE`, `LC_MONETARY`, `LC_MESSAGES`, `LC_PAPER`, `LC_NAME`, `LC_ADDRESS`, `LC_TELEPHONE`, `LC_MEASUREMENT`, `LC_IDENTIFICATION` |
| User systemd access | `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS` |
| Virtual environment marker | `VIRTUAL_ENV` |
| TLS trust roots | `SSL_CERT_FILE`, `SSL_CERT_DIR`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE` |
| Proxy configuration | `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`, and their lowercase forms |

Variables outside the allowlist are omitted, including dynamic loader
controls, Python startup controls, and shell startup controls such as
`LD_PRELOAD`, `LD_LIBRARY_PATH`, `PYTHONPATH`, `PYTHONHOME`, `OUTPUT_CHARSET`,
and `BASH_ENV`.

The server currently starts no external processes, so
`build_child_environment` has no production caller yet. It is the sanctioned
builder for the upcoming `dar-backup` execution tool and is unit tested now.

## What is not sanitized

Config file paths still support tilde and environment variable expansion, as
described in `doc/config.md`. A config file that references `$SOME_VARIABLE`
is trusted to make that reference.
