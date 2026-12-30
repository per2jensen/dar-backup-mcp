# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import asyncio
import json
import socket
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import cast

import httpx2
import pytest
from hypercorn.asyncio import serve
from hypercorn.config import Config
from hypercorn.typing import Framework

from dar_backup_mcp.server import create_app, mcp


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _parse_sse_data(body: str) -> dict:
    """Extract JSON payload from the first SSE `data:` line."""
    for line in body.splitlines():
        if line.startswith("data: "):
            return json.loads(line.removeprefix("data: "))
    raise AssertionError(f"No SSE data line found in response:\n{body}")


def test_create_app_exposes_mcp_route() -> None:
    """The built ASGI app must expose the Streamable HTTP /mcp route."""
    app = create_app()

    assert any(getattr(route, "path", None) == "/mcp" for route in app.routes)


@pytest.mark.anyio
async def test_ping_is_annotated_read_only() -> None:
    """The ping tool must advertise read_only_hint to MCP clients."""
    tools = await mcp.list_tools()
    ping = next(tool for tool in tools if tool.name == "ping")

    assert ping.annotations is not None
    assert ping.annotations.read_only_hint is True


@pytest.fixture
async def http2_server_url() -> AsyncIterator[str]:
    """Run a fresh dar-backup-mcp ASGI app over HTTP/2 (h2c) per test."""
    port = _get_free_port()
    config = Config()
    config.bind = [f"127.0.0.1:{port}"]
    config.loglevel = "WARNING"

    # Build a fresh Starlette/StreamableHTTP app so its lifespan starts cleanly per test
    test_app = mcp.streamable_http_app(stateless_http=True)

    shutdown_event = asyncio.Event()
    # Starlette is a valid runtime ASGI app, but Hypercorn's Framework alias
    # uses incompatible TypedDict scope annotations for structural checking.
    server_task = asyncio.create_task(
        serve(cast(Framework, test_app), config, shutdown_trigger=shutdown_event.wait)
    )

    await asyncio.sleep(0.05)

    try:
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        shutdown_event.set()
        await server_task


@pytest.mark.anyio
async def test_http2_initialize_and_ping(http2_server_url: str) -> None:
    """Replicate the 3-step HTTP/2 MCP handshake and call the `ping` tool."""
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    # http1=False + http2=True forces HTTP/2 prior knowledge (h2c) over plain HTTP
    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        # 1. Initialize and extract mcp-session-id
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {
                    "name": "pytest-http2",
                    "version": "0.1.0",
                },
            },
        }
        init_resp = await client.post(
            http2_server_url, headers=headers, json=init_payload
        )
        assert init_resp.status_code == 200
        assert init_resp.http_version == "HTTP/2"

        init_data = _parse_sse_data(init_resp.text)
        assert init_data["result"]["serverInfo"] == {
            "name": "dar-backup",
            "version": "0.1.0",
        }
        assert "backup definition" in init_data["result"]["instructions"]

        session_headers = headers

        # 2. Send notifications/initialized
        notif_payload = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        }
        notif_resp = await client.post(
            http2_server_url, headers=session_headers, json=notif_payload
        )
        assert notif_resp.status_code in (200, 202, 204)

        # 3. Call the `ping` tool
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
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        # 1. Initialize session
        await client.post(
            http2_server_url,
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-stream", "version": "0.1.0"},
                },
            },
        )
        session_headers = headers

        # 2. Acknowledge initialization
        await client.post(
            http2_server_url,
            headers=session_headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )

        # 3. Stream `stream_test` (3 steps * 0.15s = ~0.45s total)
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

    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    async with httpx2.AsyncClient(http1=False, http2=True) as client:
        await client.post(
            http2_server_url,
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-list", "version": "0.1.0"},
                },
            },
        )
        session_headers = headers

        await client.post(
            http2_server_url,
            headers=session_headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )

        list_resp = await client.post(
            http2_server_url,
            headers=session_headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "list_archives",
                    "arguments": {"limit": 10},
                },
            },
        )

    assert list_resp.status_code == 200
    list_data = _parse_sse_data(list_resp.text)
    assert list_data["id"] == 2
    assert list_data["result"]["isError"] is False

    content = list_data["result"]["structuredContent"]
    assert content["total_count"] == 1
    assert content["returned_count"] == 1
    assert content["truncated"] is False
    assert "backup_dir" not in content
    assert content["archives"][0]["name"] == "media_FULL_2026-01-01"
    assert content["archives"][0]["backup_definition"] == "media"
    assert content["archives"][0]["slice_count"] == 2
    assert content["archives"][0]["complete"] is True
    assert content["archives"][0]["total_size_bytes"] == 150
