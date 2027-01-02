<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen
SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com/per2jensen/dar-backup-mcp

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE
--->

# Philosophy

- **Defensive coding**: assume inputs are wrong until validated
- **Explicit over clever**: readable and maintainable beats compact and smart
- **Fail fast**: if the program cannot recover from an error, stop immediately with a clear message
- **Modular**: small, focused functions with single responsibilities
- **No over-engineering**: the above still counts, but no over-engineering and more complexity for small gains. Report tradeoffs instead.

# Working Process

- **No coding before a plan is agreed** — think through the problem and agree a plan before writing any code
- The plan can be brief ("fix that test case") or extended architecture discussion — size doesn't matter, only agreement
- Every plan written to `.agents/plans/` must pass the structural and self-consistency gate in `.agents/skills/dar-backup-mcp-changes/SKILL.md` (Step 3) before asking for approval.
- If a task arrives without a clear plan, stop and discuss rather than diving into implementation
- Write the plan to disk before implementation
- You MUST receive approval to start implementing an agreed upon plan

# Repository Layout & Dev Commands

- **Target runtime**: Python >= 3.12
- **Expected layout**:
  - `src/dar_backup_mcp/` — MCP server entrypoint, tool modules, SQLite query layer, and config validation
  - `tests/` — unit tests and end-to-end MCP tool/session tests
  - `deploy/` — reference HAProxy config, systemd unit files, and `.env.example`
  - `.agents/plans/` — approved implementation plans (`YYYY-MM-DD-<short-slug>.md`)
- **Configuration**: Runtime settings (DB path, backup definition dir, bind host/port, auth token) must be configurable via CLI flags and/or environment variables (`DAR_BACKUP_MCP_*`) with safe defaults—never hardcoded.
- **Dev commands**:
  - Run tests: `pytest`
  - Lint & format check (if configured): `ruff check .`
  - Format check: `uv run ruff format --check .`
  - Type check: `uv run mypy .`
  - Full pre-commit gate: `pre-commit run --all-files`

# License, author, project and LICENSE note

A note containing copyright, author, project link and LICENSE reference must be
present in all scripts, config files and documentation as near the top of file as possible.

The note is placed in a comment block.

## Note contents

```text
SPDX-FileCopyrightText: 2027-2027 Per Jensen

SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com/per2jensen/dar-backup-mcp

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mcp/blob/main/LICENSE

or see the included `LICENSE` file.
```

# Required repository workflow

At the start of every task in this repository, read and follow
`.agents/skills/dar-backup-mcp-changes/SKILL.md` before making changes.
Do not skip its plan-approval requirements.

## Git & Version Control
- **Never commit anything to a repository** (`git commit`, `git commit --amend`, etc.) unless the user explicitly asks you to commit in the current turn.
- **Never push, tag, reset, or rewrite history** (`git push`, `git reset --hard`, `git rebase`, `git checkout -- .`) without explicit user instruction.
- Leave all changes in the working tree for the user to review and commit manually; read-only commands (`git status`, `git diff`, `git log`) are allowed.

## Rules for all scripts

### -h and --help must work in the usual terse unix style

Always give a user the option to use -h or --help to learn what a script's purpose is.

## Secrets & Credential Hygiene

- **Never hardcode secrets or infrastructure identifiers**: API keys, Bearer tokens, private hostnames, or VPS IP addresses must never appear in code, tests, docs, or sample configs (use `.env.example` or obvious placeholders like `<YOUR_TOKEN>`).
- **Never log credentials**: `Authorization` headers, tokens, or secrets must never be written to logs—even at `DEBUG` level.

## MCP Server & Tool Rules

### Tool Contracts, Discovery & Docstrings
- Treat `@mcp.tool()` function names, parameter names, types, and descriptions as public API contracts for MCP Hosts and LLMs.
- Every `@mcp.tool()` function must declare explicit `ToolAnnotations` using snake_case Python fields (`ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)` for read-only queries; `ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False)` for backup-definition CRUD or remote `dar-backup` execution).
- Parameter descriptions must use `Annotated[..., Field(description=...)]` whenever constraints, formats (e.g., ISO-8601 dates), or valid ranges are non-obvious.

- **Docstring separation**: Keep standard Google-style docstrings (`Args`, `Returns`, `Raises`) on internal helper functions/classes, while giving `@mcp.tool()` functions an explicit `description=...` argument (or concise LLM-facing docstring) so internal Python exception details do not bloat the LLM prompt.

### Bounded Output & Pagination
- All list/query tools must enforce a sensible default `limit` (e.g., `limit: int = 20`) and a strict upper bound (e.g., `1 <= limit <= 100`), raising `ValueError` outside that range to protect MCP client context windows.
- Byte/character cap + truncation metadata: Enforce a hard maximum response payload size (e.g., max 32 KB–64 KB or max lines/entries) on every tool—including archive file listings (dar -l) and log readers. When output exceeds the cap, truncate cleanly and include explicit metadata (truncated: true, total_count or next_offset/cursor, and a hint to filter by path/glob).
- Stream/filter before buffering: Never load an entire multi-GB log file or full dar -l stdout into a single giant string in memory when only a slice, tail, or path-filtered subset is requested; stream line-by-line (or pass dar path/glob filters directly) and stop reading once the page limit is reached.

### Subprocess timeouts & concurrency locks (dar-backup execution)
- Every subprocess call (dar / dar-backup) must set an explicit timeout, and long-running backup/verify operations should either run asynchronously (returning a job ID to poll) or reject overlapping runs cleanly rather than blocking an HTTP worker indefinitely.

### Structured error returns vs. raw tracebacks to the LLM
- Log full stack traces and internal paths/SQL to stderr/journald, and return clean, actionable error messages to the MCP client without leaking internal paths, queries, or tracebacks.

### Dependency discipline (pyproject.toml)
- Prefer the Python standard library (sqlite3, pathlib, subprocess, argparse, logging) and mcp / pydantic—never add new external dependencies without discussing and getting approval in the plan.


### SQLite & Filesystem Safety
- Read-only metric tools must open SQLite using read-only URI mode (`sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)`).
- Always use parameterized SQL queries (`?`); never format or concatenate tool arguments into SQL strings.
- For backup-definition CRUD and `dar-backup` execution, resolve paths with `Path.resolve()` and verify they stay strictly inside configured base directories before reading or writing.
- Directory scans (`os.scandir`) must pass `follow_symlinks=False` to both `is_file()` and `stat()`, enforce a configurable entry scan cap (`DAR_BACKUP_MCP_MAX_DIR_ENTRIES`), and skip hidden (`.`) and editor backup/swap (`~`, `.swp`) entries when listing user-facing names.
- Never invoke shell interpolation (`shell=True`) when running `dar-backup` or `dar` subprocesses; pass explicit argument lists (`list[str]`).

### Transport & Stdout Hygiene
- Never print or log to `stdout`; all `logging` handlers must write to `stderr` or `journald` so `stdout` remains clean if `stdio` transport is used alongside `streamable-http`.
- Keep MCP tool handlers stateless across requests; open and close database connections per call.
- Offload all blocking filesystem, config-loading (`load_config()`), and SQLite I/O inside `async` tools and resources to worker threads via `await asyncio.to_thread(...)` so the event loop is never blocked.

## Python Code Style

### Type Hints

- All function signatures must have type hints on parameters and return values
- Use `Optional[X]` (or `X | None` in Python 3.10+) explicitly — never leave nullable types implicit
- Use `list[X]`, `dict[K, V]`, `tuple[X, Y]` — avoid bare `list`, `dict`

### Docstrings

- Every internal function and class must have a Google-style docstring: one-line summary, Args, Returns, Raises (see *Tool Contracts, Discovery & Docstrings* above for `@mcp.tool()` functions)

### Control Flow

- Use early returns and guard clauses to reduce nesting
- Validate inputs at the top of functions before doing any work
- Avoid deeply nested if/else — prefer flat structure

### Exception Handling

- **Never silently swallow exceptions** — every `except` block must log with context and re-raise or recover explicitly
- Catch specific exceptions — avoid bare `except:` or `except Exception:` unless re-raising
- If continued execution is safe: log, correct and recover; otherwise log and raise or exit.

### State Isolation

- **No shared mutable state between calls** — all per-operation data must live in local variables
- Temporary resources must be created fresh on every call — never reused
- Clean up temporary resources unconditionally in a `finally` block
- Use a tempfile API — never construct temp paths manually
- Prefer returning new objects over mutating shared ones; document ownership if mutation is necessary

### Input Validation

- Validate all inputs against the declared type, nullability, range, and emptiness contract.
  - option values, envvar values, configfile option values - any input to the program
- Raise `ValueError` for bad inputs with a descriptive message
- Define validation bounds and length constants once in the domain module and import them into `server.py` `Field(...)` annotations rather than duplicating magic numbers.

### Testing

- No monkeypatching unless necessary to simulate OS errors. Clearly explain when monkeypatching is used.
- Positive and negative test cases to prove added/modified/deleted functionality.
- In each test's docstring, explain in easy-to-understand prose what the goal of the test is.
- For MCP tools, test both direct function validation (`ValueError` on bad inputs, out-of-range limits, path traversal) and end-to-end tool invocation through the MCP server/client session.
- Verify `ToolAnnotations` via `mcp.list_tools()`, assert internal directories (`BACKUP_DIR`, `BACKUP.D_DIR`) never appear in tool responses, and test `MCP_ALLOWED_HOSTS` / DNS rebinding protection whenever transport or server startup code changes.

### Logging

- Use the standard `logging` module — never `print()` for diagnostic output
- Levels: `DEBUG` internals, `INFO` progress, `WARNING` recoverable, `ERROR`/`CRITICAL` failures
- Log messages must include enough context to diagnose without a debugger
- Where appropriate, configure handlers for systemd journal (`journald`) or stderr
- Truncate logged tool arguments and summaries to a strict character cap, and never log full archive listings, or unbounded error strings at `INFO` level.

## Bash Code Style

- Always include `set -euo pipefail` at the top of standalone executable scripts
- Check input before use
- Function params mapped to local variables with descriptive names
- Quote all variables: `"${VAR}"` not `$VAR`
- Check exit codes explicitly for critical commands
- Use functions for reusable logic
- Add comments explaining non-obvious steps
- Validate required arguments and environment variables at the top of the script
- Use `trap` for cleanup where it makes sense
- Use `>&2 echo "ERROR: ..."` for error output to stderr

