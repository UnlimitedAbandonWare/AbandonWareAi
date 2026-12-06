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


def test_6_to_8_acceptance_preserved_without_duplicate_block():
    acc8 = [f"verify-{i}: python -B scripts/check_{i}.py -> exit 0" for i in range(1, 9)]
    payload = {
        "reason": "context_pollution",
        "previousRunId": "run-8acc",
        "planRef": "data/agent-handoff/devin-fleet/eight.plan.json",
        "goal": "Preserve all 8 valid acceptance items cleanly",
        "remaining": acc8,
        "acceptance": acc8,
    }
    out = plan.decide(payload)
    ctx = out["compressedContext"]
    check("8acc <=1200", len(ctx) <= plan.COMPRESSED_CONTEXT_LIMIT, str(len(ctx)))
    for item in acc8:
        check(f"has {item}", item in ctx, ctx)
    check("no duplicate ACCEPTANCE block", "ACCEPTANCE:\n" not in ctx, ctx)
    check("has planRef", "planRef=data/agent-handoff/devin-fleet/eight.plan.json" in ctx, ctx)

    acc10 = [*acc8, "verify-9 -> exit 0", "verify-10 -> exit 0"]
    out10 = plan.decide({**payload, "remaining": acc10, "acceptance": []})
    check("overflow marker", "omittedAcceptance=2" in out10["compressedContext"], out10["compressedContext"])

    # SOL-5 counterexample 1: partial explicit remaining subset must not repeat in ACCEPTANCE
    subset_rem = [acc8[6], acc8[7]]
    out_sub = plan.decide({**payload, "remaining": subset_rem, "acceptance": acc8})
    ctx_sub = out_sub["compressedContext"]
    for item in subset_rem:
        check(f"subset item once {item}", ctx_sub.count(item) == 1, ctx_sub)
    for item in acc8[:6]:
        check(f"prior item once {item}", ctx_sub.count(item) == 1, ctx_sub)

    # SOL-5 Round 2 counterexamples: structured dict remaining + 10 fullAcceptance with 4 unrelated remaining
    out_dict = plan.decide({
        **payload,
        "remaining": [{"check": "verify current B", "result": "PENDING"}, {"check": "done A", "result": "PASS"}],
        "acceptance": ["done A", "verify current B", "verify C"],
    })
    check("dict remaining rendered", "verify current B" in out_dict["compressedContext"], out_dict["compressedContext"])
    check("dict no dup", out_dict["compressedContext"].count("verify current B") == 1, out_dict["compressedContext"])

    out_unrel = plan.decide({
        **payload,
        "remaining": ["u-1", "u-2", "u-3", "u-4"],
        "acceptance": acc10[:8],
        "fullAcceptance": acc10,
    })
    check("unrelated + 10 fullAcceptance keeps omittedAcceptance=2", "omittedAcceptance=2" in out_unrel["compressedContext"], out_unrel["compressedContext"])

    # SOL-5 Round 3 counterexamples: (1) 1 PASS dict + 8 PENDING dicts renders all 8 PENDING and 0 PASS, (2) multiline newline check deduplicates
    pass1_pend8 = [{"check": "hist-pass", "result": "PASS"}, *[{"check": f"pend-{i}", "result": "PENDING"} for i in range(1, 9)]]
    out_p1 = plan.decide({**payload, "remaining": pass1_pend8, "acceptance": []})
    ctx_p1 = out_p1["compressedContext"]
    check("hist-pass excluded", "hist-pass" not in ctx_p1, ctx_p1)
    for i in range(1, 9):
        check(f"pend-{i} rendered", f"pend-{i}" in ctx_p1, ctx_p1)
    check("no false omittedAcceptance", "omittedAcceptance=" not in ctx_p1, ctx_p1)

    out_ml = plan.decide({**payload, "remaining": ["same detailed\nverification"], "acceptance": ["same detailed verification", "other check"]})
    ctx_ml = out_ml["compressedContext"]
    check("multiline deduped once", ctx_ml.count("same detailed verification") == 1, ctx_ml)

    # SOL-5 Round 4 counterexamples: (1) all PASS checks excluded, (2) completedAcceptance excluded, (3) intra-ACCEPTANCE multiline duplicate deduped
    out_all_pass = plan.decide({
        **payload,
        "remaining": [],
        "acceptance": [{"check": "done-alpha", "result": "PASS"}, {"check": "done-beta", "result": "PASS"}],
    })
    check("all-pass excludes done-alpha", "done-alpha" not in out_all_pass["compressedContext"], out_all_pass["compressedContext"])
    check("all-pass excludes done-beta", "done-beta" not in out_all_pass["compressedContext"], out_all_pass["compressedContext"])

    out_comp = plan.decide({
        **payload,
        "completedAcceptance": ["check-done-1"],
        "remaining": [],
        "acceptance": ["check-done-1", "check-open-2"],
    })
    check("completedAcceptance excluded", "check-done-1" not in out_comp["compressedContext"], out_comp["compressedContext"])
    check("open check kept", "check-open-2" in out_comp["compressedContext"], out_comp["compressedContext"])

    out_intra = plan.decide({
        **payload,
        "remaining": [],
        "acceptance": ["third\ncheck", "third check", "fourth check"],
    })
    check("intra-ACCEPTANCE multiline deduped", out_intra["compressedContext"].count("third check") == 1, out_intra["compressedContext"])
    check("fourth check kept", "fourth check" in out_intra["compressedContext"], out_intra["compressedContext"])

    # SOL-5 Round 5 counterexamples: completed nextCheck excluded + >160-char prefix checks remain distinguishable in context
    out_next = plan.decide({
        **payload,
        "acceptance": [{"check": "already complete A", "result": "PASS"}, {"check": "open B", "result": "PENDING"}],
        "nextCheck": "already complete A",
    })
    check("completed nextCheck excluded", "already complete A" not in out_next["compressedContext"], out_next["compressedContext"])
    check("open B rendered", "open B" in out_next["compressedContext"], out_next["compressedContext"])

    long_prefix = "verify-" + ("x" * 160)
    long_a = f"{long_prefix}-alpha -> exit 0"
    long_b = f"{long_prefix}-beta -> exit 0"
    out_long = plan.decide({**payload, "remaining": [long_a, long_b], "acceptance": []})
    ctx_long = out_long["compressedContext"]
    check("long alpha suffix visible", "-alpha -> exit 0" in ctx_long, ctx_long)
    check("long beta suffix visible", "-beta -> exit 0" in ctx_long, ctx_long)

    # SOL-5 Round 6 counterexample: 102-char planRef must remain exact/unclipped even with 10 >180-char checks
    live_like_plan_ref = r"C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\devin-fleet\agy-004d3e3e04917948a1c4aaee.plan.json"
    long10 = [f"{long_prefix}-case-{i} -> exit 0" for i in range(1, 11)]
    out_long10 = plan.decide({
        **payload,
        "planRef": live_like_plan_ref,
        "remaining": long10[:8],
        "fullAcceptance": long10,
    })
    ctx_long10 = out_long10["compressedContext"]
    check("10long <=1200", len(ctx_long10) <= plan.COMPRESSED_CONTEXT_LIMIT, str(len(ctx_long10)))
    check("planRef unclipped exact", f"planRef={live_like_plan_ref}" in ctx_long10, ctx_long10)
    check("omittedAcceptance=2 present", "omittedAcceptance=2" in ctx_long10, ctx_long10)
    check("overflow case-9 visible", "-case-9 -> exit 0" in ctx_long10, ctx_long10)
    check("overflow case-10 visible", "-case-10 -> exit 0" in ctx_long10, ctx_long10)

    # SOL-5 Round 8 counterexamples: PASS inside omittedAcceptance excluded + open nextCheck already in REMAINING not duplicated
    out_omit_pass = plan.decide({
        **payload,
        "remaining": [f"check {i:02d} -> exit 0" for i in range(1, 9)],
        "omittedAcceptance": [
            {"check": "check 09 -> exit 0", "result": "PASS"},
            {"check": "check 10 -> exit 0", "result": "PENDING"},
        ],
    })
    ctx_op = out_omit_pass["compressedContext"]
    check("omitted PASS excluded", "check 09 -> exit 0" not in ctx_op, ctx_op)
    check("omitted PENDING kept", "check 10 -> exit 0" in ctx_op, ctx_op)
    check("omittedAcceptance=1", "omittedAcceptance=1" in ctx_op, ctx_op)

    out_next_dup = plan.decide({
        **payload,
        "remaining": ["open A", "open B", "open C"],
        "nextCheck": "open C",
    })
    check("open C rendered strictly once", out_next_dup["compressedContext"].count("open C") == 1, out_next_dup["compressedContext"])

    # SOL-5 Round 9 counterexample: 17 open checks (9 overflow) all render inline within 1,200 chars, and nextCheck=check-17 renders once even under overflow
    chk17 = [f"check-{i:02d} -> exit 0" for i in range(1, 18)]
    out_17 = plan.decide({
        **payload,
        "remaining": chk17[:8],
        "fullAcceptance": chk17,
        "nextCheck": chk17[-1],
    })
    ctx_17 = out_17["compressedContext"]
    check("17checks <=1200", len(ctx_17) <= plan.COMPRESSED_CONTEXT_LIMIT, str(len(ctx_17)))
    for item in chk17:
        check(f"17checks has {item}", item in ctx_17, ctx_17)
    check("check-17 rendered once", ctx_17.count(chk17[-1]) == 1, ctx_17)

    # SOL-5 Round 28 counterexample: prior completedAcceptance reopened by explicit PENDING or FAIL check
    for reopen_res in ("PENDING", "FAIL"):
        out_reopen = plan.decide({
            **payload,
            "completedAcceptance": ["reopened-check-01", "still-done-02"],
            "acceptance": [{"check": "reopened-check-01", "result": reopen_res}, "still-done-02", "open-03"],
        })
        ctx_ro = out_reopen["compressedContext"]
        check(f"reopened {reopen_res} rendered", "reopened-check-01" in ctx_ro, ctx_ro)
        check(f"still-done-02 stayed excluded ({reopen_res})", "still-done-02" not in ctx_ro, ctx_ro)

    # SOL-5 Round 29 counterexample: check present ONLY as {"check": ..., "passed": false} in completedAcceptance
    out_comp_only = plan.decide({
        **payload,
        "remaining": [],
        "acceptance": [],
        "completedAcceptance": [{"check": "python -B scripts/reopened_only_in_completed.py -> exit 0", "passed": False}],
    })
    check(
        "completedAcceptance passed=false restored to REMAINING",
        "python -B scripts/reopened_only_in_completed.py -> exit 0" in out_comp_only["compressedContext"],
        out_comp_only["compressedContext"],
    )

    # SOL-5 Round 30 counterexample: structured PASS inside reopenedAcceptance / reopened_acceptance clears reopen and excludes check
    for rk, rv in (
        ("reopenedAcceptance", [{"check": "reopened-now-pass", "passed": True}]),
        ("reopenedAcceptance", [{"check": "reopened-now-pass", "result": "PASS"}]),
        ("reopened_acceptance", [{"check": "reopened-now-pass", "status": "PASS"}]),
    ):
        out_rk_pass = plan.decide({
            **payload,
            "acceptance": ["reopened-now-pass", "still-open-check"],
            rk: rv,
        })
        check(f"{rk} PASS excluded", "reopened-now-pass" not in out_rk_pass["compressedContext"], out_rk_pass["compressedContext"])
        check(f"{rk} keeps still-open-check", "still-open-check" in out_rk_pass["compressedContext"], out_rk_pass["compressedContext"])

    # SOL-5 Round 31 counterexample: structured check carrying diagnostic `reason` alongside `check` attributes verdict to `check`
    cmd_r31 = "python -B scripts/test_verdict_attr.py -> exit 0"
    out_r31_fail = plan.decide({
        **payload,
        "completedAcceptance": [cmd_r31],
        "acceptance": [{"check": cmd_r31, "result": "FAIL", "reason": "fixture timed out"}],
    })
    check("R31 FAIL reopens check command", cmd_r31 in out_r31_fail["compressedContext"], out_r31_fail["compressedContext"])
    check("R31 FAIL never dispatches reason text", "fixture timed out" not in out_r31_fail["compressedContext"], out_r31_fail["compressedContext"])

    out_r31_pass = plan.decide({
        **payload,
        "acceptance": [{"check": cmd_r31, "result": "PASS", "reason": "fixture confirmed"}, "other-open-cmd -> exit 0"],
    })
    check("R31 PASS completes check command", cmd_r31 not in out_r31_pass["compressedContext"], out_r31_pass["compressedContext"])
    check("R31 PASS keeps other open cmd", "other-open-cmd -> exit 0" in out_r31_pass["compressedContext"], out_r31_pass["compressedContext"])

    # SOL-5 Round 32 counterexample: completedAcceptance with {"check": cmd, "passed": true, "result": null} or {"status": ""} completes reopened check
    for ph_extra in ({"result": None}, {"status": ""}):
        out_r32 = plan.decide({
            **payload,
            "acceptance": [cmd_r31, "other-open-cmd -> exit 0"],
            "completedAcceptance": [{"check": cmd_r31, "passed": True, **ph_extra}],
        })
        check(f"R32 placeholder {ph_extra} completes cmd", cmd_r31 not in out_r32["compressedContext"], out_r32["compressedContext"])
        check(f"R32 placeholder {ph_extra} keeps other", "other-open-cmd -> exit 0" in out_r32["compressedContext"], out_r32["compressedContext"])

    # SOL-5 Round 33 counterexample: indented multiline wrap (`\n    --mode`) matches single-space PASS receipt and deduplicates
    wrapped_ind = "python -B scripts/test_wrap.py\n    --mode strict -> exit 0"
    flat_ind = "python -B scripts/test_wrap.py --mode strict -> exit 0"
    out_r33_pass = plan.decide({
        **payload,
        "acceptance": [wrapped_ind, "keep-open-wrap -> exit 0"],
        "completedAcceptance": [flat_ind],
    })
    check("R33 indented wrap excluded by flat PASS", "test_wrap.py" not in out_r33_pass["compressedContext"], out_r33_pass["compressedContext"])
    out_r33_dup = plan.decide({
        **payload,
        "remaining": [wrapped_ind, flat_ind],
    })
    check("R33 indented + flat deduplicated once", out_r33_dup["compressedContext"].count("test_wrap.py") == 1, out_r33_dup["compressedContext"])

    # SOL-5 Round 34 counterexample: internal spaces inside quoted command literals are preserved verbatim
    two_sp_cmd = 'python -B -c "assert \'A  B\'.count(chr(32)) == 2"'
    one_sp_cmd = 'python -B -c "assert \'A B\'.count(chr(32)) == 2"'
    out_r34 = plan.decide({
        **payload,
        "acceptance": [two_sp_cmd],
        "completedAcceptance": [one_sp_cmd],
    })
    check("R34 quoted two-space literal preserved & not suppressed by single-space PASS", two_sp_cmd in out_r34["compressedContext"], out_r34["compressedContext"])

    # SOL-5 Round 35 counterexample: literal newline inside quoted Python argument (`'''A\nB'''`) is preserved verbatim
    nl_q_cmd = "python -B -c \"assert chr(10) in '''A\nB'''\""
    sp_q_cmd = "python -B -c \"assert chr(10) in '''A B'''\""
    out_r35 = plan.decide({
        **payload,
        "acceptance": [nl_q_cmd],
        "completedAcceptance": [sp_q_cmd],
    })
    check("R35 quoted newline literal preserved & not suppressed by space PASS", nl_q_cmd in out_r35["compressedContext"], out_r35["compressedContext"])

    # SOL-5 Round 36 counterexample: native PowerShell backtick-escaped double quote (`"`) + literal newline preserved
    ps_nl_cmd = '$s = "`"A\nB`""; if ($s.Contains([char]10)) { exit 0 } else { exit 1 }'
    ps_sp_cmd = '$s = "`"A B`""; if ($s.Contains([char]10)) { exit 0 } else { exit 1 }'
    out_r36 = plan.decide({
        **payload,
        "acceptance": [ps_nl_cmd],
        "completedAcceptance": [ps_sp_cmd],
    })
    check("R36 PowerShell backtick-escaped quote + newline preserved & not suppressed by space PASS", ps_nl_cmd in out_r36["compressedContext"], out_r36["compressedContext"])

    # SOL-5 Round 37 counterexamples: here-string followed by `if` on next line & assignment followed by `if` on next line
    ps_hs_if = '$h = @"\nA\nB\n"@\nif ($h.Contains([char]10)) { exit 0 } else { exit 1 }'
    ps_as_if = '$x = 1\nif ($x -eq 1) { exit 0 } else { exit 1 }'
    out_r37 = plan.decide({
        **payload,
        "acceptance": [ps_hs_if, ps_as_if],
        "completedAcceptance": [
            '$h = @"\nA\nB\n"@ if ($h.Contains([char]10)) { exit 0 } else { exit 1 }',
            '$x = 1 if ($x -eq 1) { exit 0 } else { exit 1 }',
        ],
    })
    check("R37 here-string + newline + if preserved", ps_hs_if in out_r37["compressedContext"], out_r37["compressedContext"])
    check("R37 assignment + newline + if preserved", ps_as_if in out_r37["compressedContext"], out_r37["compressedContext"])

    # SOL-5 Round 38 counterexamples:
    # (38a) PowerShell backtick continuation followed by blank line preserves statement boundary before `if`
    # (38b) Python indented standalone `-x` is never merged into `x = 2 -x`
    ps_bt_blank = '$x = 1 `\n\nif ($x -eq 1) { exit 0 } else { exit 1 }'
    py_neg_x = "if True:\n    x = 2\n    -x"
    out_r38 = plan.decide({
        **payload,
        "acceptance": [ps_bt_blank, py_neg_x],
        "completedAcceptance": [
            "$x = 1 if ($x -eq 1) { exit 0 } else { exit 1 }",
            "if True:\n    x = 2 -x",
        ],
    })
    check("R38 PS backtick + blank line preserved", ps_bt_blank in out_r38["compressedContext"], out_r38["compressedContext"])
    check("R38 Python indented -x preserved", py_neg_x in out_r38["compressedContext"], out_r38["compressedContext"])

    # SOL-5 Round 39 counterexample: POSIX mid-word `A\\\nB` joins to `AB` (no space), distinct from `A B`
    sh_mid_ab = "printf '<%s>' A\\\nB"
    sh_spc_ab = "printf '<%s>' A B"
    out_r39 = plan.decide({
        **payload,
        "acceptance": [sh_mid_ab],
        "completedAcceptance": [sh_spc_ab],
    })
    check("R39 POSIX mid-word A\\nB not suppressed by A B PASS", sh_mid_ab in out_r39["compressedContext"], out_r39["compressedContext"])
    check("R39 key joins mid-word to AB", plan._flatten_check_line("test A\\\nB = AB") != plan._flatten_check_line("test A B = AB"), plan._flatten_check_line("test A\\\nB = AB"))

    # SOL-5 Round 40 counterexamples:
    # (40a) Bash escaped space before continuation + indentation (`<A ><B>`) is distinct from `A\ B` (`<A B>`)
    # (40b) PowerShell `Write-Output A`\nB` (two lines) is distinct from `Write-Output AB` (one line)
    sh_esc_sp_cont = "printf '<%s>' A\\ \\\n    B"
    sh_esc_sp_flat = "printf '<%s>' A\\ B"
    ps_wo_cont = "Write-Output A`\nB"
    ps_wo_flat = "Write-Output AB"
    out_r40 = plan.decide({
        **payload,
        "acceptance": [sh_esc_sp_cont, ps_wo_cont],
        "completedAcceptance": [sh_esc_sp_flat, ps_wo_flat],
    })
    check("R40 Bash escaped-space continuation preserved", sh_esc_sp_cont in out_r40["compressedContext"], out_r40["compressedContext"])
    check("R40 PowerShell Write-Output backtick-newline preserved", ps_wo_cont in out_r40["compressedContext"], out_r40["compressedContext"])

    # SOL-5 Round 41 counterexamples:
    # (41a) Two Bash statements in `command` (`type -t type\ntype -t pwd`) never rewritten to single line
    # (41b) `pwd -P\npwd -L` (two lines) never suppressed by `pwd -P pwd -L` (one line) PASS receipt
    cmd_type_2 = "type -t type\ntype -t pwd"
    cmd_pwd_2 = "pwd -P\npwd -L"
    out_r41 = plan.decide({
        **payload,
        "acceptance": [{"command": cmd_type_2, "result": "PENDING"}, cmd_pwd_2],
        "completedAcceptance": ["type -t type type -t pwd", "pwd -P pwd -L"],
    })
    check("R41 command type -t preserved verbatim", cmd_type_2 in out_r41["compressedContext"], out_r41["compressedContext"])
    check("R41 pwd -P / pwd -L preserved & not suppressed", cmd_pwd_2 in out_r41["compressedContext"], out_r41["compressedContext"])

    # SOL-5 Round 42 counterexample: shell-local fixture in explicit `command` field preserves identity across
    # extraction, deduplication, PASS filtering, and context rendering (even for unknown command names)
    local_2ln = "myfixture alpha\notherfixture beta"
    local_1ln = "myfixture alpha otherfixture beta"
    out_r42_only = plan.decide({**payload, "acceptance": [{"command": local_2ln, "result": "PENDING"}]})
    check("R42 two-line command rendered verbatim in context", local_2ln in out_r42_only["compressedContext"], out_r42_only["compressedContext"])
    out_r42_pass = plan.decide({
        **payload,
        "acceptance": [{"command": local_2ln, "result": "PENDING"}],
        "completedAcceptance": [local_1ln],
    })
    check("R42 two-line command kept in context when joined form is PASS", local_2ln in out_r42_pass["compressedContext"], out_r42_pass["compressedContext"])

    # SOL-5 Round 43 counterexample: JSON round-trip with `commandChecks` intact preserves two-line PASS completion
    # when the distinct joined command arrives as PENDING
    roundtrip_payload = json.loads(json.dumps({
        **payload,
        "completedAcceptance": [local_2ln],
        "commandChecks": [local_2ln],
        "acceptance": [{"check": local_1ln, "result": "PENDING"}],
    }))
    out_r43 = plan.decide(roundtrip_payload)
    check("R43 JSON round-trip keeps two-line completion excluded", local_2ln not in out_r43["compressedContext"], out_r43["compressedContext"])
    check("R43 JSON round-trip renders PENDING joined command", local_1ln in out_r43["compressedContext"], out_r43["compressedContext"])

    # SOL-5 Round 46 counterexample: apostrophes in prose (`Verify user's fixture`) never merge lines across sections/bullets
    split_r46 = plan._split_unquoted_lines("GOAL: Verify user's fixture\nBASE:\n- planRef=x.json\nREMAINING:\n- printf '%s\\n' fixture")
    check("R46 goal apostrophe keeps BASE separate", split_r46[1] == "BASE:" and split_r46[2] == "- planRef=x.json", repr(split_r46))
    out_r46_prose = plan.decide({
        **payload,
        "goal": "Verify user's fixture",
        "acceptance": ["Verify user's\nfixture", "printf '%s\\n' fixture"],
        "completedAcceptance": ["Verify user's fixture"],
    })
    check("R46 wrapped prose with apostrophe matches flat PASS", "Verify user's" not in out_r46_prose["compressedContext"] or out_r46_prose["compressedContext"].startswith("replaces=run-8acc\nGOAL: Verify user's fixture\n"), out_r46_prose["compressedContext"])
    check("R46 printf check preserved", "printf '%s\\n' fixture" in out_r46_prose["compressedContext"], out_r46_prose["compressedContext"])

    # SOL-5 Round 47 counterexample: multiple POSIX here-documents (`<<'FIRST' <<'SECOND'`) stay one logical line
    multi_hd = (
        "- { cat <<'FIRST'; cat <<'SECOND'; } >/dev/null\n"
        "first body\n"
        "FIRST\n"
        "ACCEPTANCE:\n"
        "- nextCheck=compare archived tooltip -> exit 0\n"
        "SECOND\n"
        "- trailing-check -> exit 0"
    )
    split_r47 = plan._split_unquoted_lines(multi_hd)
    check("R47 multi-heredoc stays 2 logical bullets", len(split_r47) == 2 and split_r47[1] == "- trailing-check -> exit 0", repr(split_r47))

    # SOL-5 Round 48 counterexample: mixed-quoted and backslash-escaped POSIX heredoc delimiters (`<<'EN'D`, `<<"EN"D`, `<<\E\N\D`)
    for hd_op in ("<<'EN'D", '<<"EN"D', r"<<\E\N\D", "<<-'EN'D"):
        mixed_hd = f"- cat {hd_op} >/dev/null\n- nextCheck=check fixture 02 -> exit 0\nEND\n- check fixture 02 -> exit 0"
        sp_48 = plan._split_unquoted_lines(mixed_hd)
        check(f"R48 mixed delimiter {hd_op} stays 2 bullets", len(sp_48) == 2 and sp_48[1] == "- check fixture 02 -> exit 0", repr(sp_48))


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
        test_6_to_8_acceptance_preserved_without_duplicate_block,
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

    def test_6_to_8_acceptance_preserved_without_duplicate_block(self):
        test_6_to_8_acceptance_preserved_without_duplicate_block()


if __name__ == "__main__":
    sys.exit(main())
