#!/usr/bin/env python3
"""
local_key_proxy.key_proxy — 127.0.0.1-only key-injecting reverse proxy.

Agents call http://127.0.0.1:<port>/<route>/... The proxy reads API keys
from ITS OWN process environment (the config file names env vars, never
values), injects the configured auth header, and forwards to the upstream
API. Key values are never printed, logged, echoed, or returned.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

LOOPBACK_BINDS = {"127.0.0.1", "::1", "localhost"}
LOOPBACK_PEERS = {"127.0.0.1", "::1"}
MAX_BODY = 8 * 1024 * 1024
HOP_HEADERS = {
    "connection", "keep-alive", "transfer-encoding", "te", "trailer",
    "upgrade", "proxy-authorization", "proxy-authenticate",
}
# client-supplied credential headers are dropped; only the proxy injects auth
DROP_REQ = HOP_HEADERS | {
    "host", "content-length", "authorization", "proxy-authorization",
    "x-goog-api-key", "api-key", "x-api-key",
}


class Route:
    def __init__(self, name, cfg):
        self.name = name
        self.prefix = "/" + cfg["prefix"].strip("/")
        up = urlsplit(cfg["upstream"])
        self.scheme = up.scheme or "https"
        self.host = up.hostname
        if not self.host:
            raise ValueError("route %s: upstream missing host" % name)
        self.port = up.port or (443 if self.scheme == "https" else 80)
        self.base_path = up.path.rstrip("/")
        self.key_env = cfg["key_env"]
        self.key_header = cfg.get("key_header", "Authorization")
        self.key_prefix = cfg.get("key_prefix", "Bearer ")
        self.timeout = float(cfg.get("timeout_sec", 60))


def load_routes(config_path):
    with open(config_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    routes = []
    for name, cfg in raw.get("routes", {}).items():
        route = Route(name, cfg)
        host = route.host.lower().rstrip(".")
        if (host == "groq.com" or host.endswith(".groq.com")
                or name.lower() == "groq" or route.key_env == "GROQ_API_KEY"):
            continue
        routes.append(route)
    return routes


class Handler(BaseHTTPRequestHandler):
    server_version = "local-key-proxy/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass  # default access log could leak query strings; stay silent

    def _send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self):
        if self.client_address[0] not in LOOPBACK_PEERS:
            return self._send_json(403, {"error": "loopback-clients-only"})
        parts = urlsplit(self.path)
        path = parts.path
        if path == "/__health":
            routes = [{
                "name": r.name, "prefix": r.prefix, "upstreamHost": r.host,
                "keyEnv": r.key_env, "hasKey": bool(os.environ.get(r.key_env)),
            } for r in self.server.routes]
            return self._send_json(200, {"ok": True, "bind": "loopback", "routes": routes})
        route = self.server.match(path)
        if route is None:
            return self._send_json(404, {"error": "no-route"})
        key = os.environ.get(route.key_env)
        if not key:
            return self._send_json(503, {
                "error": "disabled", "disabledReason": "missing-env",
                "keyEnv": route.key_env,
            })
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            return self._send_json(413, {"error": "body-too-large"})
        body = self.rfile.read(n) if n else None
        rest = path[len(route.prefix):] or "/"
        upstream_path = route.base_path + rest
        if parts.query:
            upstream_path += "?" + parts.query
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in DROP_REQ}
        headers["Host"] = route.host
        headers[route.key_header] = route.key_prefix + key
        t0 = time.time()
        try:
            cls = http.client.HTTPSConnection if route.scheme == "https" else http.client.HTTPConnection
            conn = cls(route.host, route.port, timeout=route.timeout)
            conn.request(self.command, upstream_path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read(MAX_BODY + 1)
            status = resp.status
            out_headers = [(k, v) for k, v in resp.getheaders()
                           if k.lower() not in HOP_HEADERS and k.lower() != "content-length"]
            conn.close()
        except Exception as e:  # never include exception text: could echo request data
            self.server.log_line("route=%s upstream-error type=%s" % (route.name, type(e).__name__))
            return self._send_json(502, {"error": "upstream-failure", "type": type(e).__name__})
        ms = int((time.time() - t0) * 1000)
        self.server.log_line("route=%s %s %s -> %d %dms" % (route.name, self.command, path, status, ms))
        self.send_response(status)
        for k, v in out_headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _handle


class ProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, bind, port, routes, log=None):
        if bind not in LOOPBACK_BINDS:
            raise ValueError("refusing non-loopback bind: %s" % bind)
        self.routes = list(routes)
        self._log = log or (lambda m: print("%s %s" % (time.strftime("%H:%M:%S"), m), file=sys.stderr))
        super().__init__((bind, port), Handler)

    def log_line(self, msg):
        self._log(msg)

    def match(self, path):
        best = None
        for r in self.routes:
            if path == r.prefix or path.startswith(r.prefix + "/"):
                if best is None or len(r.prefix) > len(best.prefix):
                    best = r
        return best


def main(argv=None):
    ap = argparse.ArgumentParser(description="localhost-only key-injecting proxy")
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--config", default=os.path.join(here, "proxy_config.json"))
    ap.add_argument("--port", type=int, default=18199)
    ap.add_argument("--bind", default="127.0.0.1")
    a = ap.parse_args(argv)
    cfg = a.config
    if not os.path.exists(cfg):
        alt = os.path.join(here, "proxy_config.example.json")
        if os.path.exists(alt):
            cfg = alt
    try:
        routes = load_routes(cfg)
    except Exception as e:
        print("config load failed: %s" % type(e).__name__, file=sys.stderr)
        return 2
    if not routes:
        print("no routes in config %s" % cfg, file=sys.stderr)
        return 2
    try:
        srv = ProxyServer(a.bind, a.port, routes)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    print("key-proxy listening http://%s:%d routes=%d (keys from process env only)"
          % (a.bind, a.port, len(routes)), file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
