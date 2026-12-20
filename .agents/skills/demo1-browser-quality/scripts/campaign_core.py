"""Runner execution, live entrypoints, and campaign loop helpers for demo1-browser-quality."""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def run_node(root: Path, arguments: list, timeout: int = 100) -> tuple[int, str, int]:
    started = time.monotonic()
    try:
        result = subprocess.run(["node", *map(str, arguments)], cwd=root,
                                capture_output=True, encoding="utf-8", errors="replace",
                                timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return 124, "", round((time.monotonic() - started) * 1000)
    except OSError:
        return 127, "", round((time.monotonic() - started) * 1000)
    return result.returncode, result.stdout, round((time.monotonic() - started) * 1000)


class StopRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def live_entrypoints(surfaces: dict[str, str]) -> dict:
    """Read four anonymous entrypoints once without following redirects."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), StopRedirects())
    observations = {}
    for name, route in surfaces.items():
        start = time.monotonic()
        try:
            request = urllib.request.Request(f"http://127.0.0.1:18180{route}", method="GET")
            with opener.open(request, timeout=6) as response:
                status = response.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        except (OSError, urllib.error.URLError):
            status = None
        observations[name] = {"path": route, "httpStatus": status,
                              "ms": round((time.monotonic() - start) * 1000),
                              "status": "REACHABLE" if status == 200 else "NOT_OBSERVED"}
    return {"at": utc(), "layer": "anonymous_http", "observations": observations}


def monitor(run: Path, samples: list, next_offset: int, start: float) -> None:
    elapsed = time.monotonic() - start
    while elapsed < next_offset:
        write_json(run / "heartbeat.json", {"at": utc(), "elapsedSec": round(elapsed),
                   "samplesComplete": len(samples), "nextOffsetSec": next_offset})
        time.sleep(min(60, next_offset - elapsed))
        elapsed = time.monotonic() - start


def execute_sample(root: Path, scripts: Path, run: Path, config: Path, seq: int, planned: int,
                   expected_checks: dict, report_fn) -> dict:
    out = run / f"sample-{seq:02d}"
    out.mkdir()
    chat_run = f"{run.name}-{seq}"
    chat_ledger = out / "chat"
    checks = {
        "chat": (2, ["scripts/codex_browser_agent.js", "--offline-synthetic",
                     "--run", chat_run, "--ledger", chat_ledger, "--suites", config]),
        "search": (len(expected_checks["search"]), [scripts / "observe.cjs", "search"]),
        "meta": (18, ["scripts/mrbd_focus_browser.cjs", "--root", root, "--out", out / "meta"]),
        "g2": (len(expected_checks["g2"]), [scripts / "observe.cjs", "g2"]),
        "dabark": (14, ["--test", "--test-reporter=tap", "scripts/dabark_voice_browser_tests.cjs"]),
    }

    def execute(item: tuple) -> tuple:
        group, (required, args) = item
        code, output, elapsed = run_node(root, args)
        if group == "chat":
            receipts = list((chat_ledger / "evidence").glob("browser-agent-*.json"))
            evidence = receipts[0] if len(receipts) == 1 else None
            row = report_fn(group, required, code, output, chat_run=chat_run, chat_evidence=evidence)
        else:
            row = report_fn(group, required, code, output)
        return group, {**row, "runnerMs": elapsed}

    began_at = utc()
    with ThreadPoolExecutor(max_workers=2) as workers:
        rows = dict(workers.map(execute, checks.items()))
    record = {"plannedOffsetSec": planned, "beganAt": began_at, "endedAt": utc(), "results": rows}
    write_json(out / "sample.json", record)
    return record
