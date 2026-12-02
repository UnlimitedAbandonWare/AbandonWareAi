"""Focused tests for scripts/devin_context_reset_plan.py. Exit 0 = all pass."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
MODULE_PATH = SCRIPT_DIR / "devin_context_reset_plan.py"

spec = importlib.util.spec_from_file_location("devin_context_reset_plan", MODULE_PATH)
plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan)


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"{name}: {detail}")
    return name


def test_stop_no_retry():
    for payload, label in [
        ({"reason": "usage_limit"}, "reason=usage_limit"),
        ({"reason": "usage_limit exceeded"}, "reason contains usage_limit"),
        ({"reason": "429"}, "reason='429'"),
        ({"code": 429}, "code=429 int"),
        ({"statusCode": 401}, "statusCode=401"),
        ({"error": {"code": 403}}, "nested error.code=403"),
        ({"stopReason": "http 429 from api"}, "stopReason contains 429"),
        ({"httpStatus": "401"}, "httpStatus='401'"),
    ]:
        out = plan.decide(payload)
        check(f"STOP {label}", out.get("action") == "STOP_NO_RETRY", repr(out))


def test_fresh_spec():
    payload = {
        "reason": "context_pollution",
        "previousRunId": "run-abc-123",
        "goal": "Ship the CT06 planner",
        "evidence": ["line one", "line two"],
        "unrelated": "MUST_NOT_LEAK",
    }
    out = plan.decide(payload)
    check("FRESH_SPEC action", out.get("action") == "FRESH_SPEC", repr(out))
    check("replaces", out.get("replaces") == "run-abc-123", repr(out))
    ctx = out.get("compressedContext")
    check("ctx is str", isinstance(ctx, str), repr(out))
    check("ctx <=1200", len(ctx) <= plan.COMPRESSED_CONTEXT_LIMIT, str(len(ctx)))
    check("ctx has goal", "Ship the CT06 planner" in ctx, ctx[:120])
    check("ctx has evidence", "line one" in ctx and "line two" in ctx, ctx[:200])
    check("ctx excludes other fields", "MUST_NOT_LEAK" not in ctx, ctx[:200])


def test_fresh_spec_long_context():
    payload = {
        "reason": "context_pollution",
        "previousRunId": "r2",
        "goal": "g" * 100,
        "evidence": ["e" * 500 for _ in range(10)],
    }
    out = plan.decide(payload)
    ctx = out["compressedContext"]
    check("long ctx <=1200", len(ctx) <= plan.COMPRESSED_CONTEXT_LIMIT, str(len(ctx)))


def test_fresh_spec_missing_fields():
    out = plan.decide({"reason": "context_pollution"})
    check("no previousRunId", out.get("action") == "FRESH_SPEC", repr(out))
    check("replaces None", out.get("replaces") is None, repr(out))
    check("ctx empty ok", out.get("compressedContext") == "", repr(out))
    out2 = plan.decide({"reason": "context_pollution", "evidence": "single string"})
    check("evidence str", "single string" in out2["compressedContext"], repr(out2))


def test_keep():
    for payload, label in [
        ({"reason": "completed"}, "completed"),
        ({"reason": "needs_more_work"}, "needs_more_work"),
        ({"reason": "timeout"}, "timeout"),
        ({"code": 200}, "code 200"),
        ({"code": 500}, "code 500"),
        ({}, "empty"),
        ({"reason": "context"}, "partial token"),
    ]:
        out = plan.decide(payload)
        check(f"KEEP {label}", out.get("action") == "KEEP", repr(out))


def test_stop_beats_pollution():
    payload = {"reason": "context_pollution", "code": 429, "previousRunId": "x"}
    out = plan.decide(payload)
    check("stop precedence", out.get("action") == "STOP_NO_RETRY", repr(out))


def test_atif_pollution_hot_loop_and_live_stalled():
    for payload, label in [
        ({"hot_loop_detected": True}, "hot_loop_detected top-level"),
        ({"telemetry": {"hot_loop_detected": True}}, "hot_loop nested telemetry"),
        ({"atif": {"hotLoop": True}}, "hotLoop nested atif"),
        ({"live_stalled": True}, "live_stalled flag"),
        ({"liveStalled": "true"}, "liveStalled string true"),
        ({"stalled": True, "state": "RUNNING"}, "stalled while live"),
        ({"idle_seconds": 450.0, "state": "RUNNING"}, "idle>300 while RUNNING"),
        ({"idle_seconds": "450", "status": "PENDING"}, "idle str while PENDING"),
        ({"live": True, "idle_seconds": 301}, "idle>300 with live flag"),
        ({"idle_seconds": 500.0, "run_state": "dispatching"}, "idle while DISPATCHING"),
    ]:
        out = plan.decide(payload)
        check(f"ATIF FRESH_SPEC {label}", out.get("action") == "FRESH_SPEC", repr(out))
        ctx = out.get("compressedContext")
        check(f"ATIF ctx str {label}", isinstance(ctx, str), repr(out))
        check(f"ATIF ctx cap {label}", len(ctx) <= plan.COMPRESSED_CONTEXT_LIMIT, str(len(ctx)))


def test_atif_pollution_step_bloat():
    for payload, label in [
        ({"total_steps": 120}, "total_steps bloat"),
        ({"total_steps": 95}, "total_steps boundary 95"),
        ({"telemetry": {"totalSteps": 200, "state": "DONE"}}, "nested totalSteps even terminal"),
        ({"steps": 150}, "steps alias"),
        ({"total_steps": "140"}, "total_steps numeric string"),
    ]:
        out = plan.decide(payload)
        check(f"STEP FRESH_SPEC {label}", out.get("action") == "FRESH_SPEC", repr(out))
        signals = out.get("signals") or []
        check(
            f"STEP signal {label}",
            any(str(s).startswith("step_bloat") for s in signals),
            repr(out),
        )


def test_atif_pollution_replaces_and_context():
    payload = {
        "hot_loop_detected": True,
        "previousRunId": "run-atif-1",
        "goal": "Finish ATIF wiring",
        "evidence": ["step 40 stalled", "cache 12%"],
        "unrelated": "NO_LEAK",
    }
    out = plan.decide(payload)
    check("ATIF replaces", out.get("replaces") == "run-atif-1", repr(out))
    ctx = out["compressedContext"]
    check("ATIF ctx goal", "Finish ATIF wiring" in ctx, ctx[:120])
    check("ATIF ctx evidence", "step 40 stalled" in ctx, ctx[:160])
    check("ATIF ctx excludes telemetry", "NO_LEAK" not in ctx, ctx[:200])
    check("ATIF ctx excludes field names", "hot_loop_detected" not in ctx, ctx[:200])
    check("ATIF signals listed", out.get("signals") == ["hot_loop_detected"], repr(out))


def test_atif_pollution_keep_and_stop_precedence():
    keep_cases = [
        ({"idle_seconds": 450.0, "state": "DONE"}, "idle but terminal state"),
        ({"idle_seconds": 450.0}, "idle without live evidence"),
        ({"idle_seconds": 9999, "live_stalled": False, "state": "RUNNING"},
         "explicit live_stalled=false suppresses idle"),
        ({"stalled": True, "state": "DONE"}, "stalled flag but terminal"),
        ({"stalled": True}, "stalled flag without live"),
        ({"stalled": True, "terminal": True, "state": "RUNNING"}, "terminal flag wins"),
        ({"total_steps": 94, "state": "RUNNING"}, "steps under limit"),
        ({"total_steps": 50, "idle_seconds": 100, "hot_loop_detected": False},
         "clean telemetry"),
        ({"live_stalled": False, "hot_loop_detected": False}, "explicit negatives"),
        ({"idle_seconds": 299.9, "state": "RUNNING"}, "idle under threshold"),
    ]
    for payload, label in keep_cases:
        out = plan.decide(payload)
        check(f"ATIF KEEP {label}", out.get("action") == "KEEP", repr(out))

    stop_cases = [
        ({"hot_loop_detected": True, "code": 429}, "429 beats hot_loop"),
        ({"total_steps": 500, "reason": "usage_limit"}, "usage_limit beats step bloat"),
        ({"live_stalled": True, "statusCode": 401}, "401 beats live_stalled"),
        ({"idle_seconds": 9999, "state": "RUNNING", "error": {"code": 403}},
         "403 beats live stall"),
    ]
    for payload, label in stop_cases:
        out = plan.decide(payload)
        check(f"ATIF STOP {label}", out.get("action") == "STOP_NO_RETRY", repr(out))


def _run_cli(args, stdin_text):
    return subprocess.run(
        [sys.executable, "-B", str(MODULE_PATH), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_cli_stdin_and_file():
    proc = _run_cli([], json.dumps({"reason": "usage_limit"}))
    check("cli stdin rc", proc.returncode == 0, proc.stderr)
    check("cli stdin out", json.loads(proc.stdout)["action"] == "STOP_NO_RETRY", proc.stdout)

    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    ) as f:
        json.dump(
            {"reason": "context_pollution", "previousRunId": "p1", "goal": "G", "evidence": ["e1"]},
            f,
        )
        tmp = f.name
    try:
        proc = _run_cli([tmp], "")
        check("cli file rc", proc.returncode == 0, proc.stderr)
        out = json.loads(proc.stdout)
        check("cli file action", out["action"] == "FRESH_SPEC", proc.stdout)
        check("cli file replaces", out["replaces"] == "p1", proc.stdout)
    finally:
        Path(tmp).unlink(missing_ok=True)

    proc = _run_cli([], "not json")
    check("cli bad json rc", proc.returncode == 2, str(proc.returncode))
    proc = _run_cli([], json.dumps({"reason": "keep going"}))
    check("cli keep", json.loads(proc.stdout)["action"] == "KEEP", proc.stdout)


def main():
    tests = [
        test_stop_no_retry,
        test_fresh_spec,
        test_fresh_spec_long_context,
        test_fresh_spec_missing_fields,
        test_keep,
        test_stop_beats_pollution,
        test_atif_pollution_hot_loop_and_live_stalled,
        test_atif_pollution_step_bloat,
        test_atif_pollution_replaces_and_context,
        test_atif_pollution_keep_and_stop_precedence,
        test_cli_stdin_and_file,
    ]
    passed = []
    failed = []
    for t in tests:
        try:
            t()
            passed.append(t.__name__)
            print(f"PASS {t.__name__}")
        except Exception as exc:  # noqa: BLE001 - report and continue
            failed.append((t.__name__, exc))
            print(f"FAIL {t.__name__}: {exc}")
    print(f"{len(passed)} passed, {len(failed)} failed")
    return 0 if not failed else 1


class DevinContextResetPlanTests(unittest.TestCase):
    """unittest wrapper so `python -B -m unittest` runs the same checks."""

    def test_stop_no_retry(self):
        test_stop_no_retry()

    def test_fresh_spec(self):
        test_fresh_spec()

    def test_fresh_spec_long_context(self):
        test_fresh_spec_long_context()

    def test_fresh_spec_missing_fields(self):
        test_fresh_spec_missing_fields()

    def test_keep(self):
        test_keep()

    def test_stop_beats_pollution(self):
        test_stop_beats_pollution()

    def test_atif_pollution_hot_loop_and_live_stalled(self):
        test_atif_pollution_hot_loop_and_live_stalled()

    def test_atif_pollution_step_bloat(self):
        test_atif_pollution_step_bloat()

    def test_atif_pollution_replaces_and_context(self):
        test_atif_pollution_replaces_and_context()

    def test_atif_pollution_keep_and_stop_precedence(self):
        test_atif_pollution_keep_and_stop_precedence()

    def test_cli_stdin_and_file(self):
        test_cli_stdin_and_file()


if __name__ == "__main__":
    sys.exit(main())
