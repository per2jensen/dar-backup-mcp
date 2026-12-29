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

- `list_archives` MCP tool that lists DAR archives from the configured
  `BACKUP_DIR` with definition and backup type filters plus offset and limit
  pagination.
- `--config-file`, `--host`, and `--port` CLI flags for the server entrypoint.

### Documentation

- Add `doc/config.md` describing config discovery, settings, and an example
  `dar-backup.conf`.
