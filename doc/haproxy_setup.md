<!--
SPDX-FileCopyrightText: 2027-2027 Per Jensen
SPDX-License-Identifier: GPL-3.0-or-later

This file is part of dar-backup-mcp:
https://github.com/per2jensen/dar-backup-mpc

License terms and warranty disclaimer:
https://github.com/per2jensen/dar-backup-mpc/blob/main/LICENSE

or see the included `LICENSE` file.
--->

# HAProxy Reverse Proxy Setup (TLS + HTTP/2)

This guide configures **HAProxy 3.x** as a TLS-terminating reverse proxy in front of `dar-backup-mcp`.

I have installed haproxy on ubuntu 26.04:

```bash
sudo apt update
sudo apt install haproxy
```

A self-signed certificate is used, use a Let's Encrypt one for real usage.

## Features

- **Interface binding:** Binds to port `8443` on a chosen `<network-interface>` (such as a private VLAN interface, WireGuard `wg0`, or Tailscale `tailscale0`) so you control network exposure.
- **End-to-end HTTP/2:** Negotiates HTTP/2 (`alpn h2,http/1.1`) with MCP clients and forwards traffic over HTTP/2 cleartext (`proto h2`) to Hypercorn on `127.0.0.1:8000`.
- **Edge protection:** Enforces a 64 KB max JSON-RPC request body size, per-IP rate limiting, and 1-hour stream timeouts for long-running Server-Sent Events (SSE).

> **Security note:**
>
>Because `dar-backup-mcp` currently relies on network-layer access control rather >than built-in application authentication, restrict HAProxy to a trusted private >network, VPN tunnel (e.g., WireGuard or Tailscale), or firewall allowlist rather >than exposing it directly to the public internet.

## 1. Identify Your Server Hostname, IP, and Interface

On the target server, note the values you will use in the steps below:

- `<server-hostname>`: The DNS name clients will connect to (e.g., `backup-mcp.internal.example`)
- `<server-ip>`: The IPv4 address bound to your target interface (e.g., `10.0.0.10`)
- `<network-interface>`: The interface name HAProxy should listen on (check with `ip -br addr`, e.g., `eth0`, `wg0`, or `tailscale0`)

## 2. Generate a TLS Certificate

*(If you already have a valid TLS certificate from an internal CA, Let's Encrypt, or your VPN provider, combine the fullchain certificate and private key into `/etc/haproxy/certs/mcp.pem` and skip to Step 3.)*

To generate a self-signed certificate with Subject Alternative Names (SANs) matching both `<server-hostname>` and `<server-ip>`:

```bash
SERVER_DOMAIN="<server-hostname>"
SERVER_IP="<server-ip>"

sudo mkdir -p /etc/haproxy/certs

sudo openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
  -keyout "/tmp/\${SERVER_DOMAIN}.key" \
  -out "/tmp/\${SERVER_DOMAIN}.crt" \
  -subj "/CN=\${SERVER_DOMAIN}" \
  -addext "subjectAltName=DNS:\({SERVER_DOMAIN},IP:\){SERVER_IP}"

sudo sh -c "cat /tmp/\({SERVER_DOMAIN}.crt /tmp/\){SERVER_DOMAIN}.key > /etc/haproxy/certs/mcp.pem"
sudo chmod 600 /etc/haproxy/certs/mcp.pem
sudo chown root:haproxy /etc/haproxy/certs/mcp.pem
sudo rm -f "/tmp/\${SERVER_DOMAIN}.key"
```

From your **client workstation**, copy the public certificate so `curl` and MCP clients can verify TLS:

```bash
scp root@<server-ip>:/tmp/<server-hostname>.crt "\$HOME/dar-backup-mcp.crt"
```

## 3. Configure HAProxy

Back up the default configuration once, then write `/etc/haproxy/haproxy.cfg` (replacing `<network-interface>` with your interface name, or removing `interface <network-interface>` if you manage access via firewall rules):

```bash
sudo cp -n /etc/haproxy/haproxy.cfg /etc/haproxy/haproxy.cfg.orig

sudo tee /etc/haproxy/haproxy.cfg > /dev/null << 'EOF'
global
    log /dev/log local0
    log /dev/log local1 notice
    chroot /var/lib/haproxy
    stats socket /run/haproxy/admin.sock mode 660 level admin
    stats timeout 30s
    user haproxy
    group haproxy
    daemon

    # Modern TLS defaults (HAProxy 3.x)
    ssl-default-bind-ciphersuites TLS_AES_128_GCM_SHA256:TLS_AES_256_GCM_SHA384:TLS_CHACHA20_POLY1305_SHA256
    ssl-default-bind-options prefer-client-ciphers no-sslv3 no-tlsv10 no-tlsv11

defaults
    log     global
    mode    http
    option  httplog
    option  dontlognull
    timeout connect 5s
    # Long timeouts so MCP Streamable HTTP / SSE streams stay open
    timeout client  1h
    timeout server  1h
    timeout tunnel  1h
    errorfile 400 /etc/haproxy/errors/400.http
    errorfile 403 /etc/haproxy/errors/403.http
    errorfile 408 /etc/haproxy/errors/408.http
    errorfile 500 /etc/haproxy/errors/500.http
    errorfile 502 /etc/haproxy/errors/502.http
    errorfile 503 /etc/haproxy/errors/503.http
    errorfile 504 /etc/haproxy/errors/504.http

frontend mcp_https
    # Bind to port 8443 on the chosen interface with TLS + HTTP/2 ALPN
    bind :8443 interface <network-interface> ssl crt /etc/haproxy/certs/mcp.pem alpn h2,http/1.1
    # Buffer request bodies so the body-size rule can inspect them
    option http-buffer-request
    # Reject oversized JSON-RPC requests before they reach Hypercorn
    http-request deny if { req.body_len gt 65536 }
    # Per-source-IP rate limit: 30 requests per 10 seconds
    stick-table type ip size 100k expire 60s store http_req_rate(10s)
    http-request track-sc0 src
    http-request deny if { sc_http_req_rate(0) gt 30 }
    default_backend mcp_hypercorn

backend mcp_hypercorn
    # Forward over HTTP/2 cleartext (h2c) to Hypercorn on loopback
    # (Remove `proto h2` if you want to test HTTP/1.1 backend traffic)
    server dar_backup_mcp 127.0.0.1:8000 proto h2 check
EOF
```

Validate the configuration and restart HAProxy:

```bash
sudo haproxy -c -f /etc/haproxy/haproxy.cfg
sudo systemctl restart haproxy
sudo systemctl status haproxy
```

## 4. Deploy and Smoke-Test `dar-backup-mcp`

On your **local workstation**, configure your local environment variables (see `scripts/build-deploy-smoke.env`):

```bash
export DAR_BACKUP_MCP_REMOTE_HOST="<server-ip>"
export DAR_BACKUP_MCP_ALLOWED_HOSTS="<server-hostname>:8443"
export DAR_BACKUP_MCP_REMOTE_USER="root"
export DAR_BACKUP_MCP_REMOTE_CONF="/srv/dar-backup/dar-backup.conf"
export DAR_BACKUP_MCP_URL="https://<server-hostname>:8443/mcp"
export DAR_BACKUP_MCP_CA_CERT="\$HOME/dar-backup-mcp.crt"
```

1. **Terminal 1 — Build, upload, and start the server:**
   ```bash
   source scripts/build-deploy-smoke.env
   scripts/build-deploy.sh
   ```

2. **Terminal 2 — Run the HTTP/2 MCP smoke test:**
   ```bash
   source scripts/build-deploy-smoke.env
   scripts/smoke-test-mcp.sh
   ```

### Optional: Verify Incremental HTTP/2 Streaming (`stream_test`)

When `DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS=1` is set on the server, you can verify that HAProxy forwards progress notifications without buffering:

```bash
curl --cacert "\$DAR_BACKUP_MCP_CA_CERT" --fail-with-body -N -i --http2 \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/call",
    "params": {
      "name": "stream_test",
      "arguments": {"steps": 3, "delay": 1.0},
      "_meta": {"progressToken": "tok-haproxy"}
    }
  }' \
  "\$DAR_BACKUP_MCP_URL"
```
