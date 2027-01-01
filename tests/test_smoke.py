# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import asyncio
import json
import logging
import shutil
import socket
import subprocess
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import httpx2
import pytest
from hypercorn.asyncio import serve
from hypercorn.config import Config
from hypercorn.typing import Framework

from dar_backup_mcp.archives import MAX_BACKUP_DEFINITION_LENGTH
from dar_backup_mcp.server import (
    MAX_LOG_FIELD_CHARS,
    MAX_REQUEST_BODY_BYTES,
    _truncate_log_field,
    create_app,
    list_archives,
    list_backup_definitions,
    mcp,
    ping,
)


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

    with pytest.raises(ValueError, match=expected_message):
        await list_archives(**kwargs)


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
            "version": "0.1.0",
        }
        assert "backup definition" in init_data["result"]["instructions"]
        assert "list_archive_contents" in init_data["result"]["instructions"]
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
    with caplog.at_level(logging.INFO), pytest.raises(ValueError):
        await list_backup_definitions(limit=0)

    assert "MCP_RESULT" not in caplog.text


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
