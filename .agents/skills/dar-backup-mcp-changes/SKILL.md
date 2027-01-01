<!--
SPDX-FileCopyrightText: 2021-2027 Per Jensen
SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com/per2jensen/dar-backup-mcp

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE
-->

---

name: dar-backup-mcp-changes
description: Use for every task in any checkout or worktree of the dar-backup-mcp repository, including MCP tools, resources, transport/server config, deployment templates, tests, documentation, and changelog updates. Skip it for unrelated repositories.

---

1. **Receive Request**: Get a request from the user owning the local repo.
2. **Clarify Requirements**: Discuss the request to understand scope and phase (read-only SQLite metrics, backup-definition CRUD, remote `dar-backup` execution, or VPS/HAProxy deployment config).
3. **Propose Plan**: Draft a concise implementation plan before touching code. Explicitly call out:
   - Any new or modified `@mcp.tool()` schemas, parameters, `ToolAnnotations`, and output `limit` caps.
   - Security boundaries: SQLite access mode (`?mode=ro` vs. write), filesystem allowlists, auth/secret handling, and subprocess arguments.
   - Plan gate: Require the plan to specify pagination/filtering (offset/cursor, limit, glob/path filter) and max byte/entry caps for any tool that reads logs or lists archive contents.
   - Negative test: Require a test verifying that oversized log or archive listings are safely capped and return truncated: true rather than dumping unbounded output.
4. **Get Approval & Save Plan**: Obtain explicit user approval before making changes. Write non-trivial plans to `.agents/plans/YYYY-MM-DD-<plan description, max 20 chars>.md` prior to implementation.
5. **Implement & Test**: Follow all standards in `AGENTS.md` and write both positive and negative tests proving:
   - Valid tool execution and end-to-end MCP session invocation.
   - Rejection (`ValueError`) of bad inputs, out-of-range `limit` values, SQL injection attempts, and out-of-bounds paths.
   - Verification that no secrets or `stdout` writes leak during execution.
   - Clean passes for `uv run pytest -v`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy .`, and `pre-commit run --all-files`.
6. **Update Documentation**: Update `README.md`, deployment examples, and tool descriptions/docstrings so behavior and CLI/env options are unambiguous. Ensure the SPDX license block is present at the top of all new files.
7. **Sanitize envvars**: Ensure all environment variables are validated before use. See section later in this document.
8. **Update Changelog**: Add entries to `<repo>/Changelog.md`.

# MCP-Specific Guardrails

- **Plan & Review before changing tool contracts:** Adding, renaming, or changing parameters/return shapes of `@mcp.tool()` functions breaks LLM/Host expectations—call out schema changes explicitly in the plan.
- **Strict Input Validation at Tool Boundaries:** Validate all MCP tool arguments at the top of the function (type, nullability, allowed ranges, path traversal, and SQLite identifier/parameter safety) and raise `ValueError` with a clear message before touching SQLite, files, or subprocesses.
- **SQLite Isolation & Safety:**
  - Read-only metric tools MUST open SQLite in read-only URI mode (`file:<path>?mode=ro`, `uri=True`).
  - Always use parameterized queries (`?`)—never interpolate user or LLM inputs into SQL strings.
  - Open and close connections per call (no shared global connections across requests).
- **Tool Annotations & Blast Radius:**
  - Tag read-only tools with `ToolAnnotations(readOnlyHint=True)`.
  - Tag definition-modifying or backup-executing tools with `ToolAnnotations(destructiveHint=True)` and enforce path allowlists / non-root execution constraints.
  - Tag read-only tools with `ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)`.
  - Tag definition-modifying or backup-executing tools with `ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False)` and enforce path allowlists / non-root execution constraints.

- **Transport & Logging Discipline:**
  - Never write logs or diagnostics to `stdout` (keep `stdout` clean for MCP protocol framing if `stdio` is ever used alongside `streamable-http`); configure `logging` to `stderr` or `journald`.
  - Include `-h` / `--help` on the server CLI entrypoint to display host, port, transport, and DB/config path flags.
- **License Header:** Ensure every new script, config, and doc file carries the `dar-backup-mcp` SPDX header block at the top.

# Environment variables are untrusted input

Every task must handle environment variable CRUD explicitly, even when the
visible change is small. Before implementing, identify every environment
variable the changed code, scripts, tests, documentation, config templates, or
systemd units will read, create, update, or delete.

- Read production environment variables through `dar_backup_mcp.environment.AppEnvironment`.
  Do not use `os.environ`, `os.getenv()`, or direct dictionary access in production code.
- Create child process environments with `dar_backup_mcp.environment.build_child_environment`.
  Do not pass `os.environ.copy()` or rely on implicit full inheritance.
- Update child environments by modifying the fresh dictionary returned by
  `build_child_environment` for the required variable only, for example
  `LC_ALL=C` in `CommandRunner`.
- Delete or block variables by relying on the strict allowlist. Never mutate
  the shared `os.environ` dictionary in production code.
- Restore any test-only environment mutations and prove both positive and
  negative behaviour for each environment variable CRUD operation.
- Update `doc/environment-and-security.md`, the config reference, and the
  sample and template config files whenever the environment contract changes.
