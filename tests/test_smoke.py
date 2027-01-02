# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import asyncio
import json
import logging
import shutil
import socket
import sqlite3
import subprocess
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import httpx2
import pytest
from hypercorn.asyncio import serve
from hypercorn.config import Config
from hypercorn.typing import Framework
from mcp.server.mcpserver.exceptions import ToolError

from dar_backup_mcp import __about__ as about
from dar_backup_mcp.archives import MAX_BACKUP_DEFINITION_LENGTH
from dar_backup_mcp.server import (
    MAX_LOG_FIELD_CHARS,
    MAX_REQUEST_BODY_BYTES,
    _truncate_log_field,
    create_app,
    get_backup_run,
    get_metrics_summary,
    get_metrics_timeline,
    get_verification_run,
    list_archives,
    list_backup_definitions,
    list_backup_runs,
    list_cleanup_runs,
    list_restore_test_fail_reasons,
    list_restore_test_samples,
    list_verification_runs,
    mcp,
    ping,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
LIVE_MCP_SMOKE_SCRIPT = REPO_ROOT / "scripts" / "live-mcp-smoke.sh"


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _parse_sse_data(body: str) -> dict[str, Any]:
    """Extract JSON payload from the first SSE `data:` line."""
    for line in body.splitlines():
        if line.startswith("data: "):
            return json.loads(line.removeprefix("data: "))
    raise AssertionError(f"No SSE data line found in response:\n{body}")


def _initialize_payload(client_name: str) -> dict[str, Any]:
    """Build a valid MCP initialize JSON-RPC payload."""
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {
                "name": client_name,
                "version": "0.1.0",
            },
        },
    }


async def _initialize_mcp_session(
    client: httpx2.AsyncClient,
    url: str,
    *,
    client_name: str = "pytest-tool",
) -> tuple[dict[str, str], dict[str, Any]]:
    """Initialize an MCP HTTP/2 session and acknowledge initialization."""
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    init_resp = await client.post(
        url,
        headers=headers,
        json=_initialize_payload(client_name),
    )
    assert init_resp.status_code == 200
    assert init_resp.http_version == "HTTP/2"

    notif_resp = await client.post(
        url,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        },
    )
    assert notif_resp.status_code in (200, 202, 204)
    return headers, _parse_sse_data(init_resp.text)


async def _call_mcp_tool(
    client: httpx2.AsyncClient,
    url: str,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Initialize an MCP session and call one non-streaming tool."""
    session_headers, _ = await _initialize_mcp_session(client, url)
    tool_resp = await client.post(
        url,
        headers=session_headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments,
            },
        },
    )
    assert tool_resp.status_code == 200
    assert tool_resp.http_version == "HTTP/2"

    tool_data = _parse_sse_data(tool_resp.text)
    assert tool_data["id"] == 2
    assert tool_data["result"]["isError"] is False
    return tool_data["result"]


@asynccontextmanager
async def _serve_http2_app(app: Any) -> AsyncIterator[str]:
    """Run an MCP ASGI app over HTTP/2 (h2c) on a free loopback port."""
    port = _get_free_port()
    config = Config()
    config.bind = [f"127.0.0.1:{port}"]
    config.loglevel = "WARNING"

    shutdown_event = asyncio.Event()
    # Starlette is a valid runtime ASGI app, but Hypercorn's Framework alias
    # uses incompatible TypedDict scope annotations for structural checking.
    server_task = asyncio.create_task(
        serve(cast(Framework, app), config, shutdown_trigger=shutdown_event.wait)
    )

    await asyncio.sleep(0.05)

    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        shutdown_event.set()
        await server_task


def test_create_app_exposes_mcp_route() -> None:
    """The built ASGI app must expose the Streamable HTTP /mcp route."""
    app = create_app()

    assert any(getattr(route, "path", None) == "/mcp" for route in app.routes)


@pytest.mark.parametrize(
    "tool_name",
    [
        "ping",
        "stream_test",
        "list_backup_definitions",
        "list_archives",
        "read_backup_definition",
        "list_archive_contents",
        "metrics_status",
        "list_backup_runs",
        "get_backup_run",
        "list_restore_test_samples",
        "list_verification_runs",
        "get_verification_run",
        "list_cleanup_runs",
        "list_restore_test_fail_reasons",
        "get_metrics_summary",
        "get_metrics_timeline",
    ],
)
@pytest.mark.anyio
async def test_read_only_tools_advertise_complete_annotations(
    tool_name: str,
) -> None:
    """Read-only tools must advertise complete safety and scope hints."""
    tools = await mcp.list_tools()
    tool = next(item for item in tools if item.name == tool_name)

    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.idempotent_hint is True
    assert tool.annotations.open_world_hint is False


@pytest.mark.anyio
async def test_ping_tool_describes_server_health_check() -> None:
    """The ping tool must describe a server health check."""
    tools = await mcp.list_tools()
    ping_tool = next(item for item in tools if item.name == "ping")

    assert ping_tool.description is not None
    assert "health" in ping_tool.description.lower()


@pytest.mark.anyio
async def test_ping_tool_does_not_claim_transport_connectivity() -> None:
    """The ping tool must not claim HTTP/2 transport connectivity."""
    tools = await mcp.list_tools()
    ping_tool = next(item for item in tools if item.name == "ping")

    assert ping_tool.description is not None
    assert "HTTP/2 connectivity" not in ping_tool.description


@pytest.mark.anyio
async def test_list_archives_schema_uses_shared_definition_length() -> None:
    """The tool schema must use the same definition-length constant as validation."""
    tools = await mcp.list_tools()
    tool = next(item for item in tools if item.name == "list_archives")
    definition_schema = tool.input_schema["properties"]["backup_definition"]

    assert definition_schema["anyOf"][0]["maxLength"] == MAX_BACKUP_DEFINITION_LENGTH


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"backup_definition": "../media"}, "backup_definition"),
        ({"backup_type": "HOURLY"}, "backup_type"),
    ],
)
@pytest.mark.anyio
async def test_list_archives_tool_validates_inputs_before_config(
    kwargs: dict[str, Any],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid direct tool inputs must fail before loading configuration."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match=expected_message):
        await list_archives(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"status": "BROKEN"}, "status"),
        ({"backup_definition": "../media"}, "backup_definition"),
        ({"backup_type": "HOURLY"}, "backup_type"),
        ({"archive_name": "../media"}, "archive_name"),
        ({"hostname": ""}, "hostname"),
        ({"failed_phase": "UNKNOWN"}, "failed_phase"),
        ({"started_from": "2026-02-30"}, "started_from"),
        (
            {"started_from": "2026-02-01", "started_to": "2026-01-01"},
            "must be <=",
        ),
    ],
)
@pytest.mark.anyio
async def test_list_backup_runs_tool_validates_inputs_before_config(
    kwargs: dict[str, Any],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid metrics filters must fail before loading configuration."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match=expected_message):
        await list_backup_runs(**kwargs)


@pytest.mark.parametrize("run_id", ["", "   ", "x" * 129])
@pytest.mark.anyio
async def test_get_backup_run_tool_validates_run_id_before_config(
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid run identifiers must fail before loading configuration."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match="run_id"):
        await get_backup_run(run_id)


@pytest.mark.parametrize("row_id", [0, -1, True, 1.5])
@pytest.mark.anyio
async def test_get_backup_run_tool_rejects_invalid_row_id_before_config(
    row_id: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid row selectors must fail before loading configuration."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match="row_id"):
        await get_backup_run("valid-run", row_id=row_id)


@pytest.mark.anyio
async def test_get_backup_run_schema_exposes_optional_row_id() -> None:
    """The tool schema must expose an optional positive row selector."""
    tools = await mcp.list_tools()
    tool = next(item for item in tools if item.name == "get_backup_run")
    schema = tool.input_schema

    assert schema["required"] == ["run_id"]
    assert schema["properties"]["row_id"]["anyOf"][0]["minimum"] == 1
    assert schema["properties"]["row_id"]["default"] is None


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"run_id": ""}, "run_id"),
        ({"run_id": "run-1", "result": "UNKNOWN"}, "result"),
        ({"run_id": "run-1", "archive_type": "HOURLY"}, "backup_type"),
        ({"run_id": "run-1", "archive_name": "../media"}, "archive_name"),
        (
            {"run_id": "run-1", "tested_from": "2026-02-30"},
            "tested_from",
        ),
        ({"run_id": "run-1", "limit": 0}, "limit"),
        ({"run_id": "run-1", "offset": -1}, "offset"),
    ],
)
@pytest.mark.anyio
async def test_list_restore_test_samples_tool_validates_inputs_before_config(
    kwargs: dict[str, Any],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid restore-sample arguments must fail before loading configuration."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match=expected_message):
        await list_restore_test_samples(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"status": "BROKEN"}, "status"),
        ({"archive_type": "HOURLY"}, "backup_type"),
        ({"backup_definition": "../media"}, "backup_definition"),
        ({"archive_name": "../media"}, "archive_name"),
        ({"hostname": ""}, "hostname"),
        ({"started_from": "2026-02-30"}, "started_from"),
    ],
)
@pytest.mark.anyio
async def test_list_verification_runs_tool_validates_inputs_before_config(
    kwargs: dict[str, Any],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid verification filters must fail before configuration loading."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match=expected_message):
        await list_verification_runs(**kwargs)


@pytest.mark.parametrize("run_id", ["", "   ", "x" * 129])
@pytest.mark.anyio
async def test_get_verification_run_tool_validates_run_id_before_config(
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid verification run IDs must fail before configuration loading."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match="run_id"):
        await get_verification_run(run_id)


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"mode": "UNKNOWN"}, "mode"),
        ({"status": "BROKEN"}, "status"),
        ({"backup_definition": "../media"}, "backup_definition"),
        ({"run_id": ""}, "run_id"),
        ({"archive_type": "HOURLY"}, "backup_type"),
        ({"archive_name": "../media"}, "archive_name"),
        ({"hostname": ""}, "hostname"),
        ({"started_to": "2026-02-30"}, "started_to"),
    ],
)
@pytest.mark.anyio
async def test_list_cleanup_runs_tool_validates_inputs_before_config(
    kwargs: dict[str, Any],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid cleanup filters must fail before configuration loading."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match=expected_message):
        await list_cleanup_runs(**kwargs)


@pytest.mark.anyio
async def test_list_cleanup_runs_tool_rejects_non_boolean_dry_run_before_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A non-boolean direct dry_run argument must fail before configuration."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )
    invalid_dry_run: Any = 1

    with pytest.raises(ToolError, match="dry_run"):
        await list_cleanup_runs(dry_run=invalid_dry_run)


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
    ],
)
@pytest.mark.anyio
async def test_list_restore_test_fail_reasons_tool_validates_before_config(
    kwargs: dict[str, Any],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid failure-reason pagination must fail before loading config."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match=expected_message):
        await list_restore_test_fail_reasons(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"archive_type": "HOURLY"}, "backup_type"),
        ({"started_from": "2026-02-30"}, "started_from"),
        (
            {"started_from": "2026-02-01", "started_to": "2026-01-01"},
            "must be <=",
        ),
    ],
)
@pytest.mark.anyio
async def test_get_metrics_summary_tool_validates_before_config(
    kwargs: dict[str, Any],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid summary filters must fail before loading configuration."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match=expected_message):
        await get_metrics_summary(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
        ({"archive_type": "HOURLY"}, "backup_type"),
        ({"started_to": "2026-02-30"}, "started_to"),
        ({"bucket": "YEAR"}, "bucket"),
    ],
)
@pytest.mark.anyio
async def test_get_metrics_timeline_tool_validates_before_config(
    kwargs: dict[str, Any],
    expected_message: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Invalid timeline filters must fail before loading configuration."""
    monkeypatch.setenv(
        "DAR_BACKUP_MCP_CONFIG_FILE",
        str(tmp_path / "missing-dar-backup.conf"),
    )

    with pytest.raises(ToolError, match=expected_message):
        await get_metrics_timeline(**kwargs)


@pytest.fixture
async def http2_server_url() -> AsyncIterator[str]:
    """Run a fresh dar-backup-mcp ASGI app over HTTP/2 (h2c) per test."""
    async with _serve_http2_app(create_app()) as url:
        yield url


@pytest.mark.anyio
async def test_mcp_allowed_hosts_enforces_dns_rebinding_protection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Configured external Host headers must pass while unknown hosts return 421."""
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "allowed.example")
    base_headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    async with (
        _serve_http2_app(create_app()) as url,
        httpx2.AsyncClient(http1=False, http2=True) as client,
    ):
        allowed_resp = await client.post(
            url,
            headers={**base_headers, "Host": "allowed.example"},
            json=_initialize_payload("pytest-allowed-host"),
        )
        denied_resp = await client.post(
            url,
            headers={**base_headers, "Host": "evil.example"},
            json=_initialize_payload("pytest-denied-host"),
        )

    assert allowed_resp.status_code == 200
    assert allowed_resp.http_version == "HTTP/2"
    assert denied_resp.status_code == 421
    assert denied_resp.text == "Invalid Host header"


@pytest.mark.anyio
async def test_http2_initialize_and_ping(http2_server_url: str) -> None:
    """Replicate the 3-step HTTP/2 MCP handshake and call the `ping` tool."""
    # http1=False + http2=True forces HTTP/2 prior knowledge (h2c) over plain HTTP
    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        session_headers, init_data = await _initialize_mcp_session(
            client,
            http2_server_url,
            client_name="pytest-http2",
        )
        assert init_data["result"]["serverInfo"] == {
            "name": "dar-backup",
            "version": about.__version__,
        }
        assert "backup definition" in init_data["result"]["instructions"]
        assert "list_archive_contents" in init_data["result"]["instructions"]
        assert "list_verification_runs" in init_data["result"]["instructions"]
        assert "list_cleanup_runs" in init_data["result"]["instructions"]
        assert "list_restore_test_fail_reasons" in init_data["result"]["instructions"]
        assert "get_metrics_summary" in init_data["result"]["instructions"]
        assert "get_metrics_timeline" in init_data["result"]["instructions"]
        assert "ping" in init_data["result"]["instructions"]
        assert "dar://backup-definitions" in init_data["result"]["instructions"]

        # Call the `ping` tool after completing the handshake.
        ping_payload = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "ping",
                "arguments": {},
            },
        }
        ping_resp = await client.post(
            http2_server_url, headers=session_headers, json=ping_payload
        )
        assert ping_resp.status_code == 200
        assert ping_resp.http_version == "HTTP/2"

        ping_data = _parse_sse_data(ping_resp.text)
        assert ping_data["id"] == 2
        assert ping_data["result"]["isError"] is False
        assert ping_data["result"]["structuredContent"] == {"result": "pong"}
        assert ping_data["result"]["content"] == [{"type": "text", "text": "pong"}]


@pytest.mark.anyio
async def test_server_http2_incremental_streaming(http2_server_url: str) -> None:
    """Prove multiple HTTP/2 DATA frames stream incrementally before completion."""
    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        session_headers, _ = await _initialize_mcp_session(
            client,
            http2_server_url,
            client_name="pytest-stream",
        )

        # Stream `stream_test` (3 steps * 0.15s = ~0.45s total)
        events: list[tuple[float, dict]] = []
        start = time.monotonic()

        async with client.stream(
            "POST",
            http2_server_url,
            headers=session_headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "stream_test",
                    "arguments": {"steps": 3, "delay": 0.15},
                    "_meta": {"progressToken": "stream-check"},
                },
            },
        ) as stream_resp:
            assert stream_resp.status_code == 200
            assert stream_resp.http_version == "HTTP/2"
            assert stream_resp.headers["content-type"].startswith("text/event-stream")

            async for line in stream_resp.aiter_lines():
                if line.startswith("data: "):
                    elapsed = time.monotonic() - start
                    payload = json.loads(line.removeprefix("data: "))
                    events.append((elapsed, payload))

        # Expect 3 progress notifications + 1 final tool result = 4 streamed events
        assert len(events) == 4

        progress_events = [
            (t, p) for t, p in events if p.get("method") == "notifications/progress"
        ]
        assert len(progress_events) == 3
        assert [p["params"]["message"] for _, p in progress_events] == [
            "Step 1 of 3",
            "Step 2 of 3",
            "Step 3 of 3",
        ]

        # First chunk must arrive well before the final chunk (not buffered)
        first_chunk_time = progress_events[0][0]
        final_chunk_time = events[-1][0]
        assert final_chunk_time - first_chunk_time >= 0.25

        # Final event is the completed tool result
        final_payload = events[-1][1]
        assert final_payload["id"] == 2
        assert final_payload["result"]["structuredContent"] == {
            "result": "Streaming complete"
        }


@pytest.mark.anyio
async def test_list_archives_tool_end_to_end(
    http2_server_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Call the registered list_archives tool over HTTP/2 and assert structured output."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    (backup_dir / "media_FULL_2026-01-01.1.dar").write_bytes(b"x" * 100)
    (backup_dir / "media_FULL_2026-01-01.2.dar").write_bytes(b"x" * 50)

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {backup_dir}\n"
        f"BACKUP.D_DIR = {tmp_path / 'backup.d'}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        list_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_archives",
            {"limit": 10},
        )

    content = list_result["structuredContent"]
    assert content["total_count"] == 1
    assert content["returned_count"] == 1
    assert content["truncated"] is False
    assert "backup_dir" not in content
    assert content["archives"][0]["name"] == "media_FULL_2026-01-01"
    assert content["archives"][0]["backup_definition"] == "media"
    assert content["archives"][0]["slice_count"] == 2
    assert content["archives"][0]["complete"] is True
    assert content["archives"][0]["total_size_bytes"] == 150


@pytest.mark.anyio
async def test_list_backup_definitions_tool_end_to_end(
    http2_server_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Call the bounded definitions tool over HTTP/2 and assert truncation metadata."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "documents").write_text("")
    (backup_d_dir / "media-files").write_text("")
    (backup_d_dir / "system").write_text("")
    (backup_d_dir / ".gitkeep").write_text("")
    (backup_d_dir / "documents~").write_text("")

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        f"[DIRECTORIES]\nBACKUP_DIR = {backup_dir}\nBACKUP.D_DIR = {backup_d_dir}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        definitions_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_backup_definitions",
            {"limit": 2},
        )

    content = definitions_result["structuredContent"]
    assert content == {
        "backup_definitions": ["documents", "media-files"],
        "total_count": 3,
        "returned_count": 2,
        "limit": 2,
        "offset": 0,
        "next_offset": 2,
        "truncated": True,
    }


@pytest.mark.anyio
async def test_read_backup_definition_tool_end_to_end(
    http2_server_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Call the read tool over HTTP/2 and assert the returned definition contents."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    (backup_d_dir / "media-files").write_text("[definition]\nkey = value\n")

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        f"[DIRECTORIES]\nBACKUP_DIR = {backup_dir}\nBACKUP.D_DIR = {backup_d_dir}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        read_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "read_backup_definition",
            {"backup_definition": "media-files"},
        )

    content = read_result["structuredContent"]
    assert content["name"] == "media-files"
    assert content["content"] == "[definition]\nkey = value\n"
    assert content["size_bytes"] == len("[definition]\nkey = value\n")
    assert content["truncated"] is False


@pytest.mark.anyio
async def test_metrics_tools_end_to_end_without_exposing_paths(
    http2_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Metrics tools must return data without disclosing configured paths."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    metrics_db_path = tmp_path / "private-metrics" / "metrics.db"
    metrics_db_path.parent.mkdir()
    metrics_db_factory(metrics_db_path)
    secret_file_path = tmp_path / "private-source" / "document.txt"
    with sqlite3.connect(metrics_db_path) as connection:
        connection.execute(
            """
            INSERT INTO backup_runs (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                run_started_at,
                status,
                duration_secs,
                error_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "e2e-run",
                "media",
                "FULL",
                "media_FULL_2026-01-01",
                "2026-01-01T10:00:00+00:00",
                "WARNING",
                12.5,
                f"verification failed for {secret_file_path}",
            ),
        )
        connection.execute(
            """
            INSERT INTO restore_test_samples (
                run_id,
                backup_definition,
                archive_name,
                file_path,
                file_size_bytes,
                result,
                fail_reason_id,
                fail_detail,
                tested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "e2e-run",
                "media",
                "media_FULL_2026-01-01",
                str(secret_file_path),
                42,
                "FAIL",
                1,
                f"file not found: {secret_file_path}",
                "2026-01-01T11:00:00+00:00",
            ),
        )

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {backup_dir}\n"
        f"BACKUP.D_DIR = {backup_d_dir}\n"
        "[MISC]\n"
        f"METRICS_DB_PATH = {metrics_db_path}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        status_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "metrics_status",
            {},
        )
        listing_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_backup_runs",
            {"backup_definition": "media", "limit": 10},
        )
        run_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "get_backup_run",
            {"run_id": "e2e-run"},
        )
        samples_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_restore_test_samples",
            {"run_id": "e2e-run"},
        )

    status_content = status_result["structuredContent"]
    assert status_content["database_status"] == "AVAILABLE"
    assert status_content["backup_runs_count"] == 1
    assert status_content["restore_test_samples_count"] == 1

    listing_content = listing_result["structuredContent"]
    assert listing_content["database_status"] == "AVAILABLE"
    assert listing_content["total_count"] == 1
    assert listing_content["runs"][0]["run_id"] == "e2e-run"

    run_content = run_result["structuredContent"]
    assert run_content["database_status"] == "AVAILABLE"
    assert run_content["found"] is True
    assert run_content["run"]["duration_secs"] == 12.5
    assert "archive_path" not in run_content["run"]
    assert "error_summary" not in run_content["run"]
    assert "file_path" not in run_content["run"]

    samples_content = samples_result["structuredContent"]
    assert samples_content["database_status"] == "AVAILABLE"
    assert samples_content["total_count"] == 1
    assert samples_content["samples"][0]["fail_reason_code"] == "CONTENT_MISMATCH"
    assert "file_path" not in samples_content["samples"][0]
    assert "fail_detail" not in samples_content["samples"][0]

    combined = json.dumps(
        [
            status_content,
            listing_content,
            run_content,
            samples_content,
        ]
    )
    assert str(metrics_db_path) not in combined
    assert str(backup_dir) not in combined
    assert str(backup_d_dir) not in combined
    assert str(secret_file_path) not in combined


@pytest.mark.anyio
async def test_metrics_tools_end_to_end_when_database_not_configured(
    http2_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Optional metrics tools must return structured disabled states."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {backup_dir}\n")
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        status_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "metrics_status",
            {},
        )
        listing_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_backup_runs",
            {},
        )

    assert status_result["structuredContent"]["database_status"] == "NOT_CONFIGURED"
    listing_content = listing_result["structuredContent"]
    assert listing_content["database_status"] == "NOT_CONFIGURED"
    assert listing_content["runs"] == []
    assert listing_content["truncated"] is False


@pytest.mark.anyio
async def test_phase2_metrics_tools_end_to_end_without_exposing_paths(
    http2_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Phase 2 tools must return audit metrics without stored path values."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    metrics_db_path = tmp_path / "metrics.db"
    metrics_db_factory(metrics_db_path)
    secret_path = str(tmp_path / "private" / "archive.1.dar")
    with sqlite3.connect(metrics_db_path) as connection:
        connection.execute(
            """
            INSERT INTO verification_runs (
                run_id,
                backup_definition,
                archive_name,
                archive_type,
                archive_path,
                started_at,
                finished_at,
                duration_secs,
                status,
                prereq_status,
                postreq_status,
                integrity_passed,
                restore_test_passed,
                restore_test_unavailable_slice_numbers,
                restore_test_reason_code,
                error_summary,
                hostname,
                dar_backup_version,
                dar_version
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                "verify-e2e",
                "media",
                "media_FULL_2026-01-01",
                "FULL",
                secret_path,
                "2026-01-02T10:00:00+00:00",
                "2026-01-02T10:00:30+00:00",
                30.5,
                "FAILURE",
                "SUCCESS",
                "SUCCESS",
                1,
                0,
                "[1,2]",
                "CONTENT_MISMATCH",
                f"verification failed for {secret_path}",
                "backup-host",
                "1.1.14",
                "2.7.21",
            ),
        )
        connection.execute(
            """
            INSERT INTO cleanup_runs (
                run_id,
                started_at,
                mode,
                dry_run,
                backup_definition,
                archive_name,
                archive_type,
                status,
                error_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "cleanup-shared",
                "2026-01-03T10:00:00+00:00",
                "AGE_DIFF",
                1,
                "media",
                "media_DIFF_2026-01-01",
                "DIFF",
                "PARTIAL",
                f"cleanup failed for {secret_path}",
            ),
        )
        connection.execute(
            """
            INSERT INTO cleanup_runs (
                run_id,
                started_at,
                mode,
                dry_run,
                backup_definition,
                archive_name,
                archive_type,
                status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "cleanup-shared",
                "2026-01-01T10:00:00+00:00",
                "SPECIFIC",
                0,
                "home",
                "home_FULL_2026-01-01",
                "FULL",
                "SUCCESS",
            ),
        )

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {backup_dir}\n"
        f"BACKUP.D_DIR = {backup_d_dir}\n"
        "[MISC]\n"
        f"METRICS_DB_PATH = {metrics_db_path}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        status_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "metrics_status",
            {},
        )
        verification_listing_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_verification_runs",
            {"status": "FAILURE", "archive_type": "FULL", "limit": 1},
        )
        verification_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "get_verification_run",
            {"run_id": "verify-e2e"},
        )
        cleanup_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_cleanup_runs",
            {"dry_run": True, "mode": "AGE_DIFF", "limit": 1},
        )
        cleanup_all_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_cleanup_runs",
            {"limit": 1},
        )

    status_content = status_result["structuredContent"]
    assert status_content["verification_runs_count"] == 1
    assert status_content["cleanup_runs_count"] == 2
    assert status_content["latest_verification_started_at"] == (
        "2026-01-02T10:00:00+00:00"
    )
    assert status_content["latest_cleanup_started_at"] == ("2026-01-03T10:00:00+00:00")

    verification_listing = verification_listing_result["structuredContent"]
    assert verification_listing["total_count"] == 1
    assert verification_listing["runs"][0]["run_id"] == "verify-e2e"
    assert "archive_path" not in verification_listing["runs"][0]
    assert "error_summary" not in verification_listing["runs"][0]

    verification_detail = verification_result["structuredContent"]
    assert verification_detail["found"] is True
    assert verification_detail["run"]["restore_test_unavailable_slice_numbers"] == (
        "[1,2]"
    )
    assert "archive_path" not in verification_detail["run"]
    assert "error_summary" not in verification_detail["run"]

    cleanup_content = cleanup_result["structuredContent"]
    assert cleanup_content["total_count"] == 1
    assert cleanup_content["runs"][0]["dry_run"] is True
    assert cleanup_content["runs"][0]["mode"] == "AGE_DIFF"
    assert "error_summary" not in cleanup_content["runs"][0]

    cleanup_all = cleanup_all_result["structuredContent"]
    assert cleanup_all["total_count"] == 2
    assert cleanup_all["returned_count"] == 1
    assert cleanup_all["truncated"] is True
    assert cleanup_all["next_offset"] == 1

    combined = json.dumps(
        [
            status_content,
            verification_listing,
            verification_detail,
            cleanup_content,
            cleanup_all,
        ]
    )
    assert secret_path not in combined


@pytest.mark.anyio
async def test_phase3_metrics_query_and_reporting_tools_end_to_end(
    http2_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Phase 3 filters and reports must work end to end without path leaks."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    metrics_db_path = tmp_path / "metrics.db"
    metrics_db_factory(metrics_db_path)
    secret_path = str(tmp_path / "private" / "secret.txt")
    with sqlite3.connect(metrics_db_path) as connection:
        connection.execute(
            """
            INSERT INTO backup_runs (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                run_started_at,
                duration_secs,
                status,
                failed_phase,
                archive_size_bytes,
                error_summary,
                hostname
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "backup-full",
                "media",
                "FULL",
                "media_FULL_2026-01-01",
                "2026-01-01T10:00:00+00:00",
                10.0,
                "SUCCESS",
                None,
                1000,
                f"backup summary for {secret_path}",
                "host-a",
            ),
        )
        connection.execute(
            """
            INSERT INTO backup_runs (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                archive_deleted_at,
                run_started_at,
                duration_secs,
                status,
                failed_phase,
                archive_size_bytes,
                hostname
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "backup-incr",
                "home",
                "INCR",
                "home_INCR_2026-02-02",
                "2026-02-03T10:00:00+00:00",
                "2026-02-02T10:00:00+00:00",
                20.0,
                "FAILURE",
                "CATALOG",
                500,
                "host-b",
            ),
        )
        connection.execute(
            """
            INSERT INTO restore_test_samples (
                run_id,
                backup_definition,
                archive_name,
                file_path,
                file_size_bytes,
                result,
                fail_detail,
                tested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "backup-full",
                "media",
                "media_FULL_2026-01-01",
                secret_path,
                10,
                "PASS",
                f"sample detail for {secret_path}",
                "2026-01-01T11:00:00+00:00",
            ),
        )
        connection.execute(
            """
            INSERT INTO restore_test_samples (
                run_id,
                backup_definition,
                archive_name,
                file_path,
                file_size_bytes,
                result,
                tested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "backup-incr",
                "home",
                "home_INCR_2026-02-02",
                secret_path,
                20,
                "SKIP",
                "2026-02-02T11:00:00+00:00",
            ),
        )
        connection.execute(
            """
            INSERT INTO verification_runs (
                run_id,
                backup_definition,
                archive_name,
                archive_type,
                archive_path,
                started_at,
                duration_secs,
                status,
                error_summary,
                hostname
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "verify-full",
                "media",
                "media_FULL_2026-01-01",
                "FULL",
                secret_path,
                "2026-01-01T12:00:00+00:00",
                5.0,
                "FAILURE",
                f"verify detail for {secret_path}",
                "host-a",
            ),
        )
        connection.execute(
            """
            INSERT INTO verification_runs (
                run_id,
                backup_definition,
                archive_name,
                archive_type,
                started_at,
                duration_secs,
                status,
                hostname
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "verify-incr",
                "home",
                "home_INCR_2026-02-02",
                "INCR",
                "2026-02-02T12:00:00+00:00",
                15.0,
                "SUCCESS",
                "host-b",
            ),
        )
        connection.execute(
            """
            INSERT INTO cleanup_runs (
                run_id,
                started_at,
                duration_secs,
                mode,
                dry_run,
                backup_definition,
                archive_name,
                archive_type,
                status,
                error_summary,
                hostname
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "shared-cleanup",
                "2026-01-01T13:00:00+00:00",
                2.0,
                "SPECIFIC",
                0,
                "media",
                "media_DIFF_2026-01-01",
                "DIFF",
                "SUCCESS",
                f"cleanup detail for {secret_path}",
                "host-a",
            ),
        )
        connection.execute(
            """
            INSERT INTO cleanup_runs (
                run_id,
                started_at,
                duration_secs,
                mode,
                dry_run,
                backup_definition,
                archive_name,
                archive_type,
                status,
                hostname
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "shared-cleanup",
                "2026-02-02T13:00:00+00:00",
                4.0,
                "AGE_INCR",
                0,
                "home",
                "home_INCR_2026-02-02",
                "INCR",
                "PARTIAL",
                "host-b",
            ),
        )

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {backup_dir}\n"
        f"BACKUP.D_DIR = {backup_d_dir}\n"
        "[MISC]\n"
        f"METRICS_DB_PATH = {metrics_db_path}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        backup_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_backup_runs",
            {
                "archive_deleted": True,
                "failed_phase": "CATALOG",
                "hostname": "host-b",
                "started_from": "2026-02-01",
                "started_to": "2026-02-28",
            },
        )
        verification_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_verification_runs",
            {
                "archive_name": "home_INCR_2026-02-02",
                "archive_type": "INCR",
                "hostname": "host-b",
                "started_from": "2026-02-01",
                "started_to": "2026-02-28",
            },
        )
        cleanup_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_cleanup_runs",
            {
                "run_id": "shared-cleanup",
                "archive_type": "INCR",
                "hostname": "host-b",
                "started_from": "2026-02-01",
                "started_to": "2026-02-28",
            },
        )
        samples_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_restore_test_samples",
            {
                "run_id": "backup-full",
                "archive_type": "FULL",
                "archive_name": "media_FULL_2026-01-01",
                "tested_from": "2026-01-01",
                "tested_to": "2026-01-01",
            },
        )
        fail_reasons_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_restore_test_fail_reasons",
            {"limit": 20},
        )
        summary_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "get_metrics_summary",
            {"archive_type": "INCR"},
        )
        timeline_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "get_metrics_timeline",
            {"bucket": "DAY", "limit": 10},
        )

    backup_content = backup_result["structuredContent"]
    assert backup_content["total_count"] == 1
    assert backup_content["runs"][0]["run_id"] == "backup-incr"

    verification_content = verification_result["structuredContent"]
    assert verification_content["total_count"] == 1
    assert verification_content["runs"][0]["run_id"] == "verify-incr"

    cleanup_content = cleanup_result["structuredContent"]
    assert cleanup_content["total_count"] == 1
    assert cleanup_content["runs"][0]["archive_type"] == "INCR"

    samples_content = samples_result["structuredContent"]
    assert samples_content["total_count"] == 1
    assert samples_content["samples"][0]["run_id"] == "backup-full"

    fail_reasons_content = fail_reasons_result["structuredContent"]
    assert fail_reasons_content["total_count"] == 6
    assert fail_reasons_content["reasons"][0]["code"] == "CONTENT_MISMATCH"

    summary_content = summary_result["structuredContent"]
    assert summary_content["database_status"] == "AVAILABLE"
    assert summary_content["summary"]["backup_runs_count"] == 1
    assert summary_content["summary"]["verification_runs_count"] == 1
    assert summary_content["summary"]["restore_samples_count"] == 1
    assert summary_content["summary"]["cleanup_runs_count"] == 1
    assert summary_content["summary"]["by_definition"][0]["backup_definition"] == (
        "home"
    )

    timeline_content = timeline_result["structuredContent"]
    assert timeline_content["total_count"] == 2
    assert [bucket["period_start"] for bucket in timeline_content["buckets"]] == [
        "2026-02-02",
        "2026-01-01",
    ]

    combined = json.dumps(
        [
            backup_content,
            verification_content,
            cleanup_content,
            samples_content,
            fail_reasons_content,
            summary_content,
            timeline_content,
        ]
    )
    assert secret_path not in combined


@pytest.mark.anyio
async def test_shared_run_id_linkage_and_detail_disambiguation_end_to_end(
    http2_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """Shared run IDs must filter samples correctly and disambiguate detail."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    metrics_db_path = tmp_path / "metrics.db"
    metrics_db_factory(metrics_db_path)
    secret_path = str(tmp_path / "private" / "sample.txt")
    with sqlite3.connect(metrics_db_path) as connection:
        connection.execute(
            """
            INSERT INTO backup_runs (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                run_started_at,
                status
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "shared-run",
                "def-a",
                "FULL",
                "def-a_FULL_2026-01-01",
                "2026-01-01T10:00:00+00:00",
                "SUCCESS",
            ),
        )
        connection.execute(
            """
            INSERT INTO backup_runs (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                run_started_at,
                status
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "shared-run",
                "def-b",
                "INCR",
                "def-b_INCR_2026-01-01",
                "2026-01-01T10:00:00+00:00",
                "SUCCESS",
            ),
        )
        connection.execute(
            """
            INSERT INTO restore_test_samples (
                run_id,
                backup_definition,
                archive_name,
                file_path,
                file_size_bytes,
                result,
                tested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "shared-run",
                "def-a",
                "def-a_FULL_2026-01-01",
                secret_path,
                10,
                "PASS",
                "2026-01-01T11:00:00+00:00",
            ),
        )
        selected_row = connection.execute(
            """
            SELECT id
            FROM backup_runs
            WHERE run_id = ? AND backup_definition = ?
            """,
            ("shared-run", "def-b"),
        ).fetchone()
        assert selected_row is not None
        selected_row_id = int(selected_row[0])
        connection.execute(
            """
            INSERT INTO restore_test_samples (
                run_id,
                backup_definition,
                archive_name,
                file_path,
                file_size_bytes,
                result,
                tested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "shared-run",
                "def-b",
                "def-b_INCR_2026-01-01",
                secret_path,
                20,
                "PASS",
                "2026-01-01T11:00:00+00:00",
            ),
        )

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {backup_dir}\n"
        f"BACKUP.D_DIR = {backup_d_dir}\n"
        "[MISC]\n"
        f"METRICS_DB_PATH = {metrics_db_path}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        samples_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_restore_test_samples",
            {"run_id": "shared-run", "archive_type": "FULL", "limit": 20},
        )
        summary_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "get_metrics_summary",
            {"archive_type": "FULL"},
        )
        timeline_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "get_metrics_timeline",
            {"archive_type": "FULL", "bucket": "DAY", "limit": 20},
        )
        ambiguous_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "get_backup_run",
            {"run_id": "shared-run"},
        )
        selected_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "get_backup_run",
            {"run_id": "shared-run", "row_id": selected_row_id},
        )

    samples_content = samples_result["structuredContent"]
    assert samples_content["total_count"] == 1
    assert samples_content["samples"][0]["backup_definition"] == "def-a"

    summary_content = summary_result["structuredContent"]
    assert summary_content["summary"]["backup_runs_count"] == 1
    assert summary_content["summary"]["restore_samples_count"] == 1
    assert summary_content["summary"]["restore_samples_passed"] == 1

    timeline_content = timeline_result["structuredContent"]
    assert timeline_content["total_count"] == 1
    assert timeline_content["buckets"][0]["backup_runs_count"] == 1
    assert timeline_content["buckets"][0]["restore_samples_passed"] == 1

    ambiguous_content = ambiguous_result["structuredContent"]
    assert ambiguous_content["found"] is False
    assert ambiguous_content["ambiguous"] is True
    assert ambiguous_content["matching_rows"] == 2
    assert ambiguous_content["run"] is None

    selected_content = selected_result["structuredContent"]
    assert selected_content["found"] is True
    assert selected_content["ambiguous"] is False
    assert selected_content["matching_rows"] == 1
    assert selected_content["run"]["backup_definition"] == "def-b"

    combined = json.dumps(
        [
            samples_content,
            summary_content,
            timeline_content,
            ambiguous_content,
            selected_content,
        ]
    )
    assert secret_path not in combined


@pytest.mark.anyio
async def test_live_mcp_smoke_script_passes_with_available_metrics(
    http2_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """The adaptive live script must pass against a real server with metrics."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    metrics_db_path = tmp_path / "metrics.db"
    metrics_db_factory(metrics_db_path)
    secret_path = str(tmp_path / "private" / "archive.1.dar")
    with sqlite3.connect(metrics_db_path) as connection:
        connection.execute(
            """
            INSERT INTO backup_runs (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                run_started_at,
                status,
                failed_phase,
                error_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "live-smoke-run",
                "media",
                "FULL",
                "media_FULL_2026-01-01",
                "2026-01-01T10:00:00+00:00",
                "FAILURE",
                "CATALOG",
                f"catalog failed for {secret_path}",
            ),
        )
        connection.execute(
            """
            INSERT INTO backup_runs (
                run_id,
                backup_definition,
                backup_type,
                archive_name,
                run_started_at,
                status
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "live-smoke-run",
                "media-two",
                "INCR",
                "media-two_INCR_2026-01-01",
                "2026-01-01T10:00:01+00:00",
                "SUCCESS",
            ),
        )
        connection.execute(
            """
            INSERT INTO restore_test_samples (
                run_id,
                backup_definition,
                archive_name,
                file_path,
                file_size_bytes,
                result,
                fail_detail,
                tested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "live-smoke-run",
                "media",
                "media_FULL_2026-01-01",
                secret_path,
                42,
                "PASS",
                f"detail for {secret_path}",
                "2026-01-01T11:00:00+00:00",
            ),
        )
        connection.execute(
            """
            INSERT INTO verification_runs (
                run_id,
                backup_definition,
                archive_name,
                archive_type,
                archive_path,
                started_at,
                status,
                integrity_passed,
                restore_test_passed,
                error_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "live-verification-run",
                "media",
                "media_FULL_2026-01-01",
                "FULL",
                secret_path,
                "2026-01-01T12:00:00+00:00",
                "FAILURE",
                1,
                0,
                f"verification failed for {secret_path}",
            ),
        )
        connection.execute(
            """
            INSERT INTO cleanup_runs (
                run_id,
                started_at,
                mode,
                dry_run,
                backup_definition,
                archive_name,
                archive_type,
                status,
                error_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "live-cleanup-run",
                "2026-01-01T13:00:00+00:00",
                "AGE_DIFF",
                1,
                "media",
                "media_DIFF_2026-01-01",
                "DIFF",
                "PARTIAL",
                f"cleanup failed for {secret_path}",
            ),
        )

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {backup_dir}\n"
        f"BACKUP.D_DIR = {backup_d_dir}\n"
        "[MISC]\n"
        f"METRICS_DB_PATH = {metrics_db_path}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    result = await asyncio.to_thread(
        subprocess.run,
        [str(LIVE_MCP_SMOKE_SCRIPT), http2_server_url],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "PASS baseline read-tool smoke" in result.stdout
    assert "PASS tools/list contract" in result.stdout
    assert "PASS get_backup_run exposed no filesystem paths" in result.stdout
    assert "PASS get_backup_run reports shared-run ambiguity" in result.stdout
    assert "PASS list_verification_runs exposed no filesystem paths" in result.stdout
    assert "PASS get_verification_run exposed no filesystem paths" in result.stdout
    assert "PASS list_cleanup_runs exposed no filesystem paths" in result.stdout
    assert "PASS list_restore_test_fail_reasons pagination metadata" in result.stdout
    assert (
        "PASS list_backup_runs archive, host, phase, deletion, and date filters"
        in result.stdout
    )
    assert (
        "PASS list_restore_test_samples archive-type, archive-name, and date filters"
        in result.stdout
    )
    assert (
        "PASS list_verification_runs archive, host, type, and date filters"
        in result.stdout
    )
    assert (
        "PASS list_cleanup_runs mode, status, dry_run, run_id, archive, host, "
        "and date filters" in result.stdout
    )
    assert "PASS get_metrics_summary aggregate metadata" in result.stdout
    assert "PASS get_metrics_timeline bucket metadata" in result.stdout
    assert "All live MCP smoke checks passed." in result.stdout
    assert secret_path not in combined


@pytest.mark.anyio
async def test_live_mcp_smoke_script_passes_with_phase2_tables_absent(
    http2_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    metrics_db_factory: Callable[[Path], None],
) -> None:
    """The live script must verify older databases without phase 2 tables."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    metrics_db_path = tmp_path / "metrics.db"
    metrics_db_factory(metrics_db_path)
    with sqlite3.connect(metrics_db_path) as connection:
        connection.execute("DROP TABLE verification_runs")
        connection.execute("DROP TABLE cleanup_runs")

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        "[DIRECTORIES]\n"
        f"BACKUP_DIR = {backup_dir}\n"
        f"BACKUP.D_DIR = {backup_d_dir}\n"
        "[MISC]\n"
        f"METRICS_DB_PATH = {metrics_db_path}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    result = await asyncio.to_thread(
        subprocess.run,
        [str(LIVE_MCP_SMOKE_SCRIPT), http2_server_url],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "PASS list_verification_runs reports INCOMPATIBLE" in result.stdout
    assert "PASS get_verification_run reports INCOMPATIBLE" in result.stdout
    assert "PASS list_cleanup_runs reports INCOMPATIBLE" in result.stdout
    assert "PASS get_metrics_summary reports INCOMPATIBLE" in result.stdout
    assert "PASS get_metrics_timeline reports INCOMPATIBLE" in result.stdout
    assert "All live MCP smoke checks passed." in result.stdout


@pytest.mark.anyio
async def test_live_mcp_smoke_script_passes_when_metrics_not_configured(
    http2_server_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The adaptive live script must skip metrics checks when disabled."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup_d_dir = tmp_path / "backup.d"
    backup_d_dir.mkdir()
    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(
        f"[DIRECTORIES]\nBACKUP_DIR = {backup_dir}\nBACKUP.D_DIR = {backup_d_dir}\n"
    )
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    result = await asyncio.to_thread(
        subprocess.run,
        [str(LIVE_MCP_SMOKE_SCRIPT), http2_server_url],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "SKIP data-dependent metrics checks (database status NOT_CONFIGURED)" in (
        result.stdout
    )
    assert "PASS get_metrics_summary reports disabled metrics" in result.stdout
    assert "PASS get_metrics_timeline reports disabled metrics" in result.stdout
    assert "All live MCP smoke checks passed." in result.stdout


@pytest.mark.skipif(
    shutil.which("dar") is None,
    reason="dar is not installed",
)
@pytest.mark.anyio
async def test_list_archive_contents_tool_end_to_end(
    http2_server_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Call the archive listing tool over HTTP/2 and assert dar -l output."""
    dar = shutil.which("dar")
    assert dar is not None

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "file1.txt").write_text("hello\n")
    name = "media_FULL_2026-01-01"
    await asyncio.to_thread(
        subprocess.run,
        [
            dar,
            "-c",
            str(backup_dir / name),
            "-R",
            str(src_dir),
            "-g",
            "file1.txt",
            "-q",
            "-Q",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )

    config_file = tmp_path / "dar-backup.conf"
    config_file.write_text(f"[DIRECTORIES]\nBACKUP_DIR = {backup_dir}\n")
    monkeypatch.setenv("DAR_BACKUP_MCP_CONFIG_FILE", str(config_file))

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        list_result = await _call_mcp_tool(
            client,
            http2_server_url,
            "list_archive_contents",
            {"name": name},
        )

    content = list_result["structuredContent"]
    assert content["name"] == name
    assert "file1.txt" in content["content"]
    assert content["truncated"] is False


def test_ping_logs_result_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A valid ping call must emit a concise result log line."""
    with caplog.at_level(logging.INFO):
        ping()

    assert "request_id=- tool=ping result=pong duration_ms=" in caplog.text


@pytest.mark.anyio
async def test_invalid_tool_call_does_not_log_result(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Invalid tool inputs must fail validation before any result is logged."""
    with caplog.at_level(logging.INFO), pytest.raises(ToolError):
        await list_backup_definitions(limit=0)

    assert "MCP_RESULT" not in caplog.text


@pytest.mark.parametrize(
    ("arguments", "expected_message"),
    [
        ({"started_from": "2026-02-30"}, "valid calendar date"),
        (
            {"started_from": "2026-02-01", "started_to": "2026-01-01"},
            "must be <=",
        ),
    ],
)
@pytest.mark.anyio
async def test_expected_tool_validation_error_logs_without_traceback(
    arguments: dict[str, str],
    expected_message: str,
    http2_server_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Expected client errors must log at INFO without an ERROR traceback."""
    caplog.set_level(logging.INFO)

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        session_headers, _ = await _initialize_mcp_session(
            client,
            http2_server_url,
            client_name="pytest-tool-validation",
        )
        response = await client.post(
            http2_server_url,
            headers=session_headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "list_backup_runs",
                    "arguments": arguments,
                },
            },
        )

    assert response.status_code == 200
    payload = _parse_sse_data(response.text)
    assert payload["result"]["isError"] is True
    assert expected_message in payload["result"]["content"][0]["text"]
    assert "Tool 'list_backup_runs' failed" in caplog.text
    assert "UnexpectedToolError" not in caplog.text
    assert "Traceback" not in caplog.text
    assert "ERROR" not in caplog.text


@pytest.mark.anyio
async def test_request_logging_records_client_method_and_tool(
    http2_server_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Each MCP request must be logged with client, method, and tool."""
    caplog.set_level(logging.INFO)
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        init_resp = await client.post(
            http2_server_url,
            headers=headers,
            json=_initialize_payload("pytest-log"),
        )
        assert init_resp.status_code == 200

        ping_resp = await client.post(
            http2_server_url,
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "ping", "arguments": {}},
            },
        )
        assert ping_resp.status_code == 200

    # The request line is emitted after the response finishes, which can race
    # with the client returning. Poll briefly so the server task can flush it.
    for _ in range(100):
        if "method='tools/call'" in caplog.text:
            break
        await asyncio.sleep(0.02)

    assert "MCP_REQUEST" in caplog.text
    assert "method='initialize'" in caplog.text
    assert "user='pytest-log'" in caplog.text
    assert "method='tools/call'" in caplog.text
    assert "tool='ping'" in caplog.text
    assert "MCP_RESPONSE" in caplog.text
    assert "status=200" in caplog.text
    assert "request_id=" in caplog.text


def test_truncate_log_field_escapes_newlines() -> None:
    """User-controlled log fields must not inject raw new lines."""
    rendered = _truncate_log_field("a\nb")

    assert rendered == repr("a\nb")
    assert "\\n" in rendered
    assert "\n" not in rendered


def test_truncate_log_field_caps_long_values() -> None:
    """Oversized log fields must be truncated to a safe length."""
    rendered = _truncate_log_field("x" * 1000)

    assert len(rendered) <= MAX_LOG_FIELD_CHARS
    assert rendered.endswith("...")


@pytest.mark.anyio
async def test_oversized_request_body_is_rejected(
    http2_server_url: str,
) -> None:
    """A request body over the cap must be rejected with HTTP 413."""
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    oversized = b"x" * (MAX_REQUEST_BODY_BYTES + 1)

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        response = await client.post(
            http2_server_url,
            headers=headers,
            content=oversized,
        )

    assert response.status_code == 413
