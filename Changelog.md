<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen

SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com/per2jensen/dar-backup-mcp

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE

or see the included `LICENSE` file.
-->

# Changelog

## [Unreleased]

### Added

- `scripts/deploy-user.sh` foreground deployment script that builds the wheel,
  installs it as a uv tool for the current user, and starts the MCP server.
- `src/dar_backup_mcp/__about__.py` module holding the version, author, and
  license string.
- `--verbose` CLI flag that logs a startup settings block and enables `DEBUG`
  logging.
- `--allow-default-config` CLI flag and
  `DAR_BACKUP_MCP_ALLOW_DEFAULT_CONFIG` environment variable for explicitly
  opting in to the default config path.
- `scripts/tools-smoke.sh` script for exercising the read tools against a
  running server.
- ASGI request logging with stable `MCP_REQUEST`, `MCP_RESULT`, and
  `MCP_RESPONSE` search tokens carrying client address, client name, MCP
  method, tool name, result summaries, HTTP status, and a server-generated
  `request_id` UUID aligned to a fixed column for correlation.
- `list_archives` MCP tool that lists DAR archives from the configured
  `BACKUP_DIR` with backup definition and backup type filters plus offset and
  limit pagination.
- Read-only `list_backup_definitions` MCP tool that lists configured backup
  definitions from `BACKUP.D_DIR` with offset and limit pagination.
- `--config-file`, `--host`, and `--port` CLI flags for the server entrypoint.
- Server-level `instructions` for agent discovery.
- `dar://backup-definitions` read-only resource listing configured backup
  definitions from `BACKUP.D_DIR`.
- Centralised environment-variable handling through
  `dar_backup_mcp.environment.AppEnvironment`.
- `build_child_environment` child-process environment builder with a strict
  allowlist for the upcoming `dar-backup` execution tool.
- Read-only `read_backup_definition` MCP tool that serves the contents of one
  backup definition from `BACKUP.D_DIR`.
- `DAR_BACKUP_MCP_MAX_DEFINITION_CONTENT_BYTES` environment variable
  (default 2048) capping the bytes served by `read_backup_definition`.
- Read-only `list_archive_contents` MCP tool that runs `dar -l` on one
  archive with a literal substring filter and a truncated, bounded response.
- `DAR_BACKUP_MCP_MAX_ARCHIVE_LISTING_CHARS` environment variable
  (default 32768) capping the characters served by `list_archive_contents`.

### Security

- Cap the request body buffered for request logging at 1 MiB and reject larger
  bodies with HTTP 413.
- Require explicit opt-in before falling back to the default
  `dar-backup.conf` path.
- Reject backup definition filters longer than 30 characters.
- Cap per-call directory scanning with `DAR_BACKUP_MCP_MAX_DIR_ENTRIES`
  (default 100000).
- Stop following symlinks when scanning `BACKUP_DIR`.
- Remove the absolute `backup_dir` path from `list_archives` results.
- Document HAProxy request body-size and per-source rate-limit guidance.
- Validate the config file at server startup and build the ASGI app through a
  factory.
- Gate the `stream_test` debug tool behind
  `DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS` and bound its steps and delay.
- Parse `DAR_BACKUP_MCP_PORT` inside `main()` with clean errors.
- Add HAProxy `mcp-session-id` stickiness guidance.
- Detect duplicate normalized slice numbers in `list_archives`.
- Exclude symlinks, hidden files, and editor backup or swap files from
  `BACKUP.D_DIR` listings.
- Use `RawConfigParser` to avoid `%` interpolation in configured paths.
- Switch `create_app()` to `stateless_http=True`.
- Reuse the module-level ASGI app in `main()` instead of instantiating it
  twice.
- Annotate `ping` as read-only.
- Route all production environment-variable reads through `AppEnvironment`.
- Hold the `--config-file` CLI value in process state instead of writing it
  back into `os.environ`.
- Block dynamic loader, Python startup, and shell startup variables from child
  process environments.
- Restrict `read_backup_definition` to names returned by
  `list_backup_definitions` and resolve them strictly inside `BACKUP.D_DIR`.
- Reject symlinks and non-regular files in `read_backup_definition`, open with
  `O_NOFOLLOW`, and deny oversized definitions.
- Restrict `list_archive_contents` to archives discoverable by `list_archives`,
  reject symlinked slices, and accept zero-padded slice numbering.
- Stream `dar -l` output with a literal filter and terminate once the byte cap
  is reached instead of buffering an unbounded listing.

### Changed

- Quote remote arguments safely in `scripts/build-deploy.sh` for POSIX remote
  shells.
- Make the CA certificate optional in `scripts/smoke-test-mcp.sh` and fall back
  to the system trust store.
- Refuse silent fallback to `~/.config/dar-backup/dar-backup.conf` without an
  explicit opt-in.
- Switch the build backend from `uv_build` to `hatchling` and source the
  package version from `__about__.py`.
- Always log the resolved `dar-backup.conf` path and MCP endpoint at startup.
- Add `--verbose` forwarding to `scripts/deploy-user.sh`.
- Change `scripts/deploy-user.sh` to resolve its config file from
  `DAR_BACKUP_CONFIG_FILE` instead of `DAR_BACKUP_MCP_CONFIG_FILE`.
- Clarify the MCP `instructions` string and `ping` tool description for agent
  discovery.
- Rename the `list_archives` input parameter and result field from `definition`
  to `backup_definition`.
- Fix mypy errors in archive type propagation, HTTP/2 smoke-test ASGI typing,
  and resource result narrowing.
- Run backup-definition configuration and directory reads in a worker thread so
  they do not block the MCP event loop.
- Run `list_archives` configuration loading inside its worker thread and
  validate inputs before filesystem access.
- Share pagination and directory-entry validation constants across archive and
  backup-definition listings.
- Give read-only tools complete MCP annotations for idempotency and closed-world
  scope.
- Expand tests for DNS-rebinding host allowlists, impossible archive names,
  MCP handshake reuse, and clean CLI stderr output.

### Documentation

- Add local foreground deployment and Codex MCP client configuration sections
  to `doc/DEV.md`.
- Add `doc/config.md` describing config discovery, settings, and an example
  `dar-backup.conf`.
- Add `doc/environment-and-security.md` describing the environment trust model
  and child-process allowlist.
