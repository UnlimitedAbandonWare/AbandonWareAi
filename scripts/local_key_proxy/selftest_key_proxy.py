#!/usr/bin/env python3
"""
Loopback-only self-test for key_proxy.py. Spawns a mock upstream on
127.0.0.1, injects a DUMMY env key, and asserts injection + non-leakage.
No external network, no real keys, no cost. Exit 0 = GREEN.
"""
import http.client
import json
import os
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import key_proxy

DUMMY_ENV = "KEYPROXY_SELFTEST_KEY"
DUMMY_VAL = "dummy-selftest-" + secrets.token_hex(8)  # not a real key

captured = {}


class MockUpstream(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _echo(self):
        n = int(self.headers.get("Content-Length") or 0)
        captured["authorization"] = self.headers.get("Authorization")
        captured["path"] = self.path
        body = json.dumps({"echo": True, "path": self.path}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _echo


def req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def main():
    fails = []
    logs = []
    os.environ[DUMMY_ENV] = DUMMY_VAL

    up = ThreadingHTTPServer(("127.0.0.1", 0), MockUpstream)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    up_port = up.server_address[1]

    missing_env_route = key_proxy.Route("missing", {
        "prefix": "/missing", "upstream": "http://127.0.0.1:%d" % up_port,
        "key_env": "KEYPROXY_ENV_THAT_DOES_NOT_EXIST",
    })
    route = key_proxy.Route("test", {
        "prefix": "/test", "upstream": "http://127.0.0.1:%d/base" % up_port,
        "key_env": DUMMY_ENV,
    })
    srv = key_proxy.ProxyServer("127.0.0.1", 0, [route, missing_env_route],
                                log=logs.append)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    # 1) key injected upstream
    st, data = req(port, "POST", "/test/v1/chat?q=1", body=b'{"x":1}',
                   headers={"Content-Type": "application/json"})
    if st != 200:
        fails.append("inject status %s" % st)
    if captured.get("authorization") != "Bearer " + DUMMY_VAL:
        fails.append("upstream auth header mismatch")
    if captured.get("path") != "/base/v1/chat?q=1":
        fails.append("path rewrite wrong: %s" % captured.get("path"))

    # 2) client-supplied Authorization is overridden, not passed through
    req(port, "GET", "/test/a", headers={"Authorization": "Bearer client-supplied"})
    if captured.get("authorization") != "Bearer " + DUMMY_VAL:
        fails.append("client auth header leaked through")

    # 3) health: hasKey true, no value material
    st, data = req(port, "GET", "/__health")
    h = json.loads(data)
    if st != 200 or not h.get("ok"):
        fails.append("health bad")
    if DUMMY_VAL.encode() in data:
        fails.append("health leaks key value")
    if not any(r["keyEnv"] == DUMMY_ENV and r["hasKey"] for r in h["routes"]):
        fails.append("health missing hasKey")

    # 4) missing-env route -> 503 disabledReason, no key material
    st, data = req(port, "GET", "/missing/x")
    j = json.loads(data)
    if st != 503 or j.get("disabledReason") != "missing-env":
        fails.append("missing-env not soft-failed: %s %s" % (st, data))

    # 5) unmatched route -> 404
    st, _ = req(port, "GET", "/nope")
    if st != 404:
        fails.append("no-route status %s" % st)

    # 6) no log line contains the dummy value
    joined = "\n".join(logs)
    if DUMMY_VAL in joined:
        fails.append("log leaks key value")

    # 7) non-loopback bind refused
    try:
        key_proxy.ProxyServer("0.0.0.0", 0, [route], log=logs.append)
        fails.append("non-loopback bind accepted")
    except ValueError:
        pass

    srv.shutdown()
    up.shutdown()
    for line in logs:
        print("log:", line)
    if fails:
        for f in fails:
            print("FAIL:", f)
        print("SELFTEST RED (%d failures)" % len(fails))
        return 1
    print("SELFTEST GREEN (7 checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
