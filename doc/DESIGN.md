<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen
SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com

License terms and warranty disclaimer:
https://github.com
-->

# Design Document: `dar-backup-mcp`

## 1. Overview

`dar-backup-mcp` is a Model Context Protocol (MCP) server exposing operational inspection, verification, and management capabilities for `dar-backup` archives.

The server is designed around **Streamable HTTP** (`MCP` specification `2025-11-25+`) over **HTTP/2**, fronted by **HAProxy** for TLS termination, ALPN negotiation, and long-lived stream management. This architecture cleanly separates transport/ingress concerns from application logic and translates directly to enterprise reverse-proxy and Kubernetes/OpenShift ingress environments.

### Goals
*   Provide a single, modular MCP server (`dar-backup-mcp`) compatible with **Python 3.12+** (supporting Ubuntu 24.04 LTS and newer environments).
*   Support **Streamable HTTP** (`/mcp`) with end-to-end **HTTP/2** (`h2` / `h2c`) and Server-Sent Events (SSE) streaming.
*   Establish clear reverse-proxy requirements (timeouts, buffering, ALPN, DNS rebinding protection, and session affinity) suitable for standalone HAProxy deployments as well as OpenShift Routes.

### Non-Goals
*   Implementing custom authentication inside the MCP application layer (delegated to the reverse proxy, network perimeter, or platform ingress).
*   Running multiple MCP server processes for a single domain (all tools and resources are consolidated under one server instance).

## 2. System Architecture

```text
┌──────────────────────┐
│      MCP Client      │
└──────────┬───────────┘
           │  HTTPS + HTTP/2 (ALPN: h2)
           │  POST / GET / DELETE /mcp
           ▼
┌──────────────────────┐
│       HAProxy        │  • TLS Termination & ALPN (h2, http/1.1)
│   (Reverse Proxy /   │  • Long-lived stream & tunnel timeouts
│   Ingress Router)    │  • Unbuffered SSE chunk forwarding
└──────────┬───────────┘
           │  HTTP/2 Cleartext (h2c) or HTTP/1.1
           │  127.0.0.1:8000
           ▼
┌──────────────────────┐
│      Hypercorn       │  • ASGI server supporting HTTP/2 (h2c)
│    (ASGI Runtime)    │    and HTTP/1.1
└──────────┬───────────┘
           │  ASGI Interface
           ▼
┌──────────────────────┐
│    dar-backup-mcp    │  • MCPServer Streamable HTTP application
│   (Python >= 3.12)   │  • Domain wrappers for `dar-backup`
└──────────────────────┘
```

### Component Breakdown

1.  **Reverse Proxy (HAProxy):**
    *   Terminates TLS and negotiates HTTP/2 via ALPN (`alpn h2,http/1.1`).
    *   Forwards traffic to the backend ASGI server over HTTP/2 cleartext (`h2c`) or HTTP/1.1.
    *   Enforces extended timeouts so idle or long-running SSE streams are not prematurely terminated.
2.  **ASGI Server (Hypercorn):**
    *   Hosts the Starlette/`MCPServer` ASGI application.
    *   Provides native `h2c` support so HTTP/2 can be preserved end-to-end from client to application, while remaining compatible with HTTP/1.1 backends.
3.  **MCP Application (`dar-backup-mcp`):**
    *   Built with the official Python `mcp` SDK v2 (`MCPServer`).
    *   Exposes a single `/mcp` endpoint supporting bidirectional JSON-RPC over HTTP POST and SSE streams.

## 3. Repository & Module Structure

The codebase maintains a strict boundary between MCP protocol handling and `dar-backup` execution logic:

```text
dar-backup-mcp/
├── pyproject.toml              # Package metadata, Python >=3.12 constraint, entry points
├── doc/
│   ├── DESIGN.md               # Architecture and ingress design (this document)
│   └── DEV.md                  # Local development and testing workflow
├── src/
│   └── dar_backup_mcp/
│       ├── __init__.py         # Package exports and CLI entry point (`main`)
│       └── server.py           # MCPServer instance, ASGI app export, and tool definitions
└── tests/
    └── test_smoke.py           # HTTP/2 handshake and incremental streaming smoke tests
```

*   **Single Server Principle:** All `dar-backup` capabilities are registered as `@mcp.tool()` or `@mcp.resource()` handlers on a single `MCPServer` instance in `server.py`. As complexity grows, CLI execution and log-parsing helpers are extracted into dedicated internal modules rather than spawning additional MCP servers.

## 4. Transport & Reverse-Proxy Design

### 4.1 Streamable HTTP & HTTP/2 Mechanics
MCP's Streamable HTTP transport uses a single `/mcp` route:
*   **Client-to-Server Requests:** Sent via HTTP `POST` with `Accept: application/json, text/event-stream`. Responses may be a single JSON payload or a chunked `text/event-stream`.
*   **Server-to-Client Notifications / Streams:** Established via HTTP `GET` (SSE) or streamed during long-running tool invocations.
*   **HTTP/2 Multiplexing:** Using HTTP/2 allows concurrent tool calls, progress notifications, and SSE streams over a single TCP/TLS connection without head-of-line blocking or connection exhaustion.

### 4.2 HAProxy Configuration Requirements
To reliably proxy Streamable HTTP over HTTP/2, HAProxy requires three specific settings:

1.  **ALPN Negotiation:**
    The frontend `bind` directive must advertise `h2`:
    ```haproxy
    bind *:443 ssl crt /etc/haproxy/certs/server.pem alpn h2,http/1.1
    ```
2.  **Extended Stream & Tunnel Timeouts:**
    Standard web defaults (typically 30s–60s) will sever active MCP sessions between tool calls. Client, server, and tunnel timeouts must accommodate long-lived sessions:
    ```haproxy
    timeout connect 5s
    timeout client  1h
    timeout server  1h
    timeout tunnel  1h
    ```
3.  **Backend Protocol (`h2c` vs. `http/1.1`):**
    *   For end-to-end HTTP/2 to Hypercorn:
        ```haproxy
        server dar_mcp 127.0.0.1:8000 proto h2 check
        ```
    *   For standard HTTP/1.1 backend compatibility (e.g., default ingress routers):
        ```haproxy
        server dar_mcp 127.0.0.1:8000 check
        ```

### 4.3 DNS Rebinding Protection (`Host` Header Validation)
When `MCPServer.streamable_http_app()` binds to loopback (`127.0.0.1`), MCP SDK v2 enables DNS rebinding protection by default, allowing only `127.0.0.1:*`, `localhost:*`, and `[::1]:*`. Because reverse proxies forward the external `Host` header, unconfigured external hostnames will be rejected with **`HTTP 421 Misdirected Request` (`Invalid Host header`)**.

`dar-backup-mcp` resolves this via `TransportSecuritySettings` and the `MCP_ALLOWED_HOSTS` environment variable (a comma-separated list of `host[:port]` entries appended to the loopback allowlist).

### 4.4 Session State & Horizontal Scaling
Streamable HTTP tracks stateful sessions via the `mcp-session-id` HTTP header (configured via `mcp.streamable_http_app(stateless_http=...)`):
`dar-backup-mcp` defaults to `stateless_http=True`, so each request is
independent and no session affinity is required.

*   **Stateful Mode (`stateless_http=False`):** Session context is stored in process memory. If scaled behind a load balancer with multiple replicas, **session stickiness** (e.g., cookie-based affinity or routing on `mcp-session-id`) is required.
*   **Stateless Mode (`stateless_http=True`):** Each request is independent. Suitable for horizontal scaling without sticky sessions, provided tools do not rely on multi-step server-side session state.

## 5. Platform Portability (Kubernetes / OpenShift)

Because OpenShift's default ingress controller is built on HAProxy, the reverse-proxy configuration above maps directly to OpenShift `Route` resources:

| Concern | Standalone HAProxy | OpenShift `Route` Equivalent |
| :--- | :--- | :--- |
| **TLS & HTTP/2 Frontend** | `bind *:443 ssl ... alpn h2,http/1.1` | `tls.termination: edge` (or `reencrypt`); HTTP/2 enabled at ingress |
| **Long-Lived SSE Streams** | `timeout server 1h` / `timeout tunnel 1h` | Annotation: `haproxy.router.openshift.io/timeout: 1h` |
| **End-to-End HTTP/2 (`h2c`)** | `server ... proto h2` | Annotation: `haproxy.router.openshift.io/h2c: "true"` (or HTTP/2 service port) |
| **Host Header Allowlist** | `MCP_ALLOWED_HOSTS="host[:port]"` | Set `MCP_ALLOWED_HOSTS` env var on Deployment to match the OpenShift `Route` host |
| **Session Stickiness** | Not required with `stateless_http=True` | Default router cookie affinity is not required |

## 6. Security Considerations

*   **Network Isolation:** The ASGI server (`Hypercorn`) binds strictly to loopback (`127.0.0.1:8000`) or an internal pod interface so unauthenticated cleartext traffic is never directly reachable.
*   **TLS Enforcement:** All external client traffic terminates at HAProxy over TLS 1.2/1.3.
*   **DNS Rebinding Protection:** `TransportSecuritySettings` remains active in production, explicitly restricting accepted `Host` headers to loopback and `MCP_ALLOWED_HOSTS`.
*   **Least-Privilege Execution:** `dar-backup-mcp` runs as a dedicated non-root service account with read/execute permissions scoped strictly to `dar-backup` configuration, catalogs, and archive directories.
*   **Input Validation:** All tool arguments passed to underlying `dar-backup` commands are strictly validated and invoked via argument lists (never shell interpolation) to prevent command injection.

### Reverse-proxy request limits

Authentication and rate limiting are enforced at HAProxy, not inside the MCP
application. The frontend should buffer and cap request bodies and apply a
per-source request rate limit:

```haproxy
option http-buffer-request
http-request deny if { req.body_len gt 65536 }
stick-table type ip size 100k expire 60s store http_req_rate(10s)
http-request track-sc0 src
http-request deny if { sc_http_req_rate(0) gt 30 }
```

### Session stickiness

The current default is `stateless_http=True`, so no `mcp-session-id`
stickiness is required. If a future release switches back to stateful sessions,
HAProxy must route every request for a session to the same backend using the
`mcp-session-id` header:

```haproxy
backend mcp_hypercorn
    stick-table type string len 128 size 100k expire 1h
    stick on hdr(mcp-session-id)
    server dar_backup_mcp 127.0.0.1:8000 proto h2 check
```
