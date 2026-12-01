#!/usr/bin/env python3
"""Latency harness for POST /api/chat/sync (stdlib only).

Modes:
  --mock                 Start a loopback http.server on a free port that
                         simulates fast / slow / hang responses, then measure
                         client-side latency and timeout behaviour against it.
  --target URL           Send N single POST attempts to URL. Never retries.
                         On 401/403/429 the run stops immediately and records
                         the status. Credentials are never read or printed;
                         pass --bearer-env VAR to attach $VAR as a Bearer token.

Output JSON: {"target", "n", "p50", "p95", "max", "statusCounts", "timeouts"}
(latencies in ms, computed over completed responses only).

Before/after usage (against the live service, run only when authorized):
  python -B scripts/g2_sync_latency_harness.py --target http://127.0.0.1:18180/api/chat/sync --n 20 --timeout 30 --bearer-env AWX_G2_TOKEN --out before.json
  python -B scripts/g2_sync_latency_harness.py --target http://127.0.0.1:18180/api/chat/sync --n 20 --timeout 30 --bearer-env AWX_G2_TOKEN --out after.json

Mock usage (no external service touched):
  python -B scripts/g2_sync_latency_harness.py --mock --out mock-results.json
"""
import argparse
import json
import os
import socket
import sys
import threading
import time
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

BODY = json.dumps({"message": "latency-harness ping", "stream": False}).encode("utf-8")
STOP_STATUSES = {401, 403, 429}

MOCK_SCENARIOS = {  # name -> (default n, default timeout s, server delay s, http status)
    "fast": (20, 5.0, 0.02, 200),
    "slow": (5, 6.0, 2.0, 200),
    "hang": (3, 1.5, 30.0, 200),
}


def _percentile(sorted_vals, p):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = k - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 2)


def measure_once(url, timeout, headers):
    """One POST attempt. Returns (elapsed_ms, status|None, error_kind|None)."""
    parts = urlsplit(url)
    is_https = parts.scheme == "https"
    port = parts.port or (443 if is_https else 80)
    conn = (HTTPSConnection if is_https else HTTPConnection)(
        parts.hostname, port, timeout=timeout
    )
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    t0 = time.perf_counter()
    try:
        conn.request("POST", path, body=BODY, headers=headers)
        resp = conn.getresponse()
        resp.read()
        return round((time.perf_counter() - t0) * 1000, 2), resp.status, None
    except (TimeoutError, socket.timeout):
        return round((time.perf_counter() - t0) * 1000, 2), None, "timeout"
    except OSError as e:
        return round((time.perf_counter() - t0) * 1000, 2), None, type(e).__name__
    finally:
        conn.close()


def measure(url, n, timeout, headers):
    """Up to n single attempts; stops early on 401/403/429. Never retries."""
    samples, latencies, status_counts = [], [], {}
    timeouts = 0
    stopped = None
    for _ in range(n):
        ms, status, err = measure_once(url, timeout, headers)
        samples.append(ms)
        if status is not None:
            latencies.append(ms)
            status_counts[str(status)] = status_counts.get(str(status), 0) + 1
            if status in STOP_STATUSES:
                stopped = f"stop_status_{status}"
                break
        elif err == "timeout":
            timeouts += 1
        else:
            key = f"error:{err}"
            status_counts[key] = status_counts.get(key, 0) + 1
    lat = sorted(latencies)
    result = {
        "target": url,
        "n": len(samples),
        "p50": _percentile(lat, 0.50),
        "p95": _percentile(lat, 0.95),
        "max": lat[-1] if lat else None,
        "statusCounts": status_counts,
        "timeouts": timeouts,
        "timeoutS": timeout,
        "samplesMs": samples,
    }
    if stopped:
        result["stopped"] = stopped
    return result


class MockHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        for name, (_, _, delay, code) in MOCK_SCENARIOS.items():
            if self.path == f"/mock/{name}":
                time.sleep(delay)
                self._reply(code, {"scenario": name, "answer": "ok"})
                return
        self._reply(404, {"error": "unknown_mock_path"})

    def _reply(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # client already gave up (hang scenario)

    def log_message(self, *args):
        pass


def run_mock(n_override, timeout_override):
    server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    server.daemon_threads = True
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    headers = {"Content-Type": "application/json"}
    results = {}
    try:
        for name, (dn, dto, _, _) in MOCK_SCENARIOS.items():
            n = n_override if n_override else dn
            to = timeout_override if timeout_override else dto
            results[name] = measure(f"{base}/mock/{name}", n, to, headers)
    finally:
        server.shutdown()
        server.server_close()
    return {"mode": "mock", "scenarios": results}


def main():
    ap = argparse.ArgumentParser(
        description="Latency harness for POST /api/chat/sync (stdlib only).",
        epilog="Example: --target http://127.0.0.1:18180/api/chat/sync --n 20 --timeout 30 --bearer-env AWX_G2_TOKEN",
    )
    ap.add_argument("--mock", action="store_true", help="run against local loopback mock (3 scenarios)")
    ap.add_argument("--target", help="full URL to POST, e.g. http://127.0.0.1:18180/api/chat/sync")
    ap.add_argument("--n", type=int, help="number of attempts (mock: overrides per-scenario defaults)")
    ap.add_argument("--timeout", type=float, help="per-attempt timeout seconds (default 30 target / per-scenario mock)")
    ap.add_argument("--bearer-env", dest="bearer_env", help="env var NAME holding a Bearer token (value is read from env, never printed)")
    ap.add_argument("--out", help="write result JSON to this path as well as stdout")
    args = ap.parse_args()

    if args.mock == (args.target is not None):
        ap.error("choose exactly one of --mock or --target URL")

    if args.mock:
        out = run_mock(args.n, args.timeout)
    else:
        headers = {"Content-Type": "application/json"}
        if args.bearer_env:
            token = os.environ.get(args.bearer_env)
            if token:
                headers["Authorization"] = f"Bearer {token}"
        out = measure(args.target, args.n or 10, args.timeout or 30.0, headers)

    text = json.dumps(out, indent=2)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    sys.exit(main())
