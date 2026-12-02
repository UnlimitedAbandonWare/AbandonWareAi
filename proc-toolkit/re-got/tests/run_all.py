"""Discover isolated lane suites, then verify the five dry-run CONTRACT cases."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


LANE = Path(__file__).resolve().parent
ROOT = LANE.parent
CASES = ("crash", "zombie", "timeout", "permission", "schema")
RUN_KEYS = {"run_id", "verdict", "exit", "probes", "rag_hits", "breadcrumb", "next_spec"}
PROBES = {"portscan", "deadpid", "restartloop", "reportstate", "logfail", "load"}
SUPPORT = LANE / "_support"


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n",
                          encoding="utf-8")


def discover_folders(root):
    """Use exactly the two CONTRACT discovery depths; isolate duplicate names."""
    root = Path(root).resolve()
    folders = set()
    for pattern in ("*/tests/test_*.py", "*/*/tests/test_*.py"):
        for path in root.glob(pattern):
            path.resolve().relative_to(root)
            folders.add(path.parent)
    return sorted(folders, key=lambda path: path.relative_to(root).as_posix())


def expectations(contract):
    text = Path(contract).read_text(encoding="utf-8-sig")
    section = text.split("## Expected end-to-end verdicts", 1)
    if len(section) != 2:
        raise ValueError("CONTRACT expected-verdict table is missing")
    matches = re.findall(r"\b(crash|zombie|timeout|permission|schema)\s*(?:->|→)\s*"
                         r"(PASS|RETRY|PROMOTE|ABANDON)\s*\((\d+)\)", section[1])
    if len(matches) != 5 or {item[0] for item in matches} != set(CASES):
        raise ValueError("CONTRACT must define each of the five cases exactly once")
    return {case: {"verdict": verdict, "exit": int(code)} for case, verdict, code in matches}


def guarded_environment(scratch):
    environment = os.environ.copy()
    prior = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = str(SUPPORT) + (os.pathsep + prior if prior else "")
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["RE_GOT_INTEGRATION_GUARD"] = "1"
    environment["RE_GOT_TEST_WRITE_ROOT"] = str(scratch)
    environment["TMP"] = environment["TEMP"] = str(scratch)
    return environment


def run_command(command, cwd, output, timeout_s):
    """Capture bulk output; a deadline never authorizes terminating a child."""
    output.mkdir(parents=True, exist_ok=True)
    scratch = output / "scratch"
    scratch.mkdir()
    start = time.monotonic()
    with (output / "stdout.log").open("w", encoding="utf-8") as stdout, \
            (output / "stderr.log").open("w", encoding="utf-8") as stderr:
        try:
            child = subprocess.Popen(command, cwd=cwd, stdout=stdout, stderr=stderr,
                                     env=guarded_environment(scratch))
            try:
                code = child.wait(timeout=timeout_s)
                timed_out = False
            except subprocess.TimeoutExpired:
                code, timed_out = None, True
        except OSError as exc:
            return {"exit": None, "timed_out": False, "error": type(exc).__name__,
                    "elapsed_ms": int((time.monotonic() - start) * 1000)}
    return {"exit": code, "timed_out": timed_out,
            "elapsed_ms": int((time.monotonic() - start) * 1000)}


def validate_case(payload, expected, actual_exit, run_id, report_exists):
    errors = []
    if actual_exit != expected["exit"]:
        errors.append(f"process exit: expected {expected['exit']}, observed {actual_exit}")
    if not isinstance(payload, dict):
        return errors + ["run.json must be a JSON object"]
    missing, extra = RUN_KEYS - payload.keys(), payload.keys() - RUN_KEYS
    if missing:
        errors.append("missing run.json keys: " + ", ".join(sorted(missing)))
    if extra:
        errors.append("extra run.json keys: " + ", ".join(sorted(extra)))
    for key in ("verdict", "exit"):
        if payload.get(key) != expected[key] or (key == "exit" and type(payload.get(key)) is not int):
            errors.append(f"run.json {key}: expected {expected[key]}, observed {payload.get(key)!r}")
    if payload.get("run_id") != run_id:
        errors.append("run.json run_id does not match --run")
    if not isinstance(payload.get("probes"), dict) or set(payload["probes"]) != PROBES:
        errors.append("run.json probes must contain exactly the six contract probes")
    if not report_exists:
        errors.append("report.md is missing")
    return errors


def failure_note(folder, failure):
    trace = failure["traceback"]
    locations = re.findall(r'File "([^"]+)", line (\d+)', trace)
    location = next(((file, line) for file, line in reversed(locations)
                     if "re-got" in file and "_support" not in file), None)
    location = f"{location[0]}:{location[1]}" if location else folder
    reason = next((line.strip() for line in reversed(trace.splitlines()) if line.strip()), "unknown")
    if "integration_guard:" in trace:
        proposal = ("Replace the indicated test's direct external operation with a temporary fixture "
                    "or mock; pass a temporary destination and keep process signalling mocked.")
    else:
        proposal = ("Repair the indicated owner's implementation to satisfy this assertion and its "
                    "CONTRACT clause; retain the failing assertion as the regression check.")
    return {"file_line": location, "test": failure["test"], "cause": reason,
            "proposed_patch": proposal}


def render_reports(result, destination):
    totals = result["totals"]
    lines = ["# re-got integration results", "", f"Result: **{result['status']}**",
             f"UTC: {result['started_utc']}", f"Contract SHA-256: `{result['contract_sha256']}`",
             f"Artifacts: `{result['artifacts']}`", "",
             f"Unit tests: {totals['passed']} passed, {totals['failed']} failed, "
             f"{totals['skipped']} skipped, {totals['expected_failures']} expected failures; "
             f"{totals['tests_run']} run in {len(result['suites'])} folders.",
             "Suite status follows unittest.wasSuccessful(); skipped checks are NOT_RUN, not passed.",
             f"Cases: {totals['cases_passed']}/5 passed.", "",
             "Each folder runs in a separate Python process. Temporary writes are redirected into",
             "the integration lane; external writes, networking, model executables and process",
             "signalling are blocked. Mocked and synthetic unit checks are not live model proof.", "",
             "| Folder | Run | Passed | Failed | Skipped | Status |",
             "|---|---:|---:|---:|---:|---|"]
    for suite in result["suites"]:
        lines.append(f"| {suite['folder']} | {suite['tests_run']} | {suite['passed']} | "
                     f"{suite['failed']} | {suite['skipped']} | {suite['status']} |")
    lines += ["", "| Case | Expected verdict / exit | Observed verdict / JSON exit / process exit | Status |",
              "|---|---|---|---|"]
    for case in result["cases"]:
        expected = case["expected"]
        lines.append(f"| {case['case']} | {expected.get('verdict')} / {expected.get('exit')} | "
                     f"{case.get('verdict')} / {case.get('json_exit')} / {case.get('exit')} | {case['status']} |")
    for suite in result["suites"]:
        for skipped in suite.get("skipped_details", []):
            lines += ["", f"NOT_RUN: `{suite['folder']}` / `{skipped['test']}`: {skipped['reason']}"]
    lines += ["", "Goal tracking: NOT_RUN (goal tools require a persistent thread).",
              "Live/provider/process recovery: NOT_RUN; all five cases omit --execute.",
              "See FIXES.md and results.json for each failure and the captured log locations."]
    (destination / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    fixes = ["# Integration fix notes", "", "Ownership: notes only; other lanes were not edited."]
    if not result["fixes"]:
        fixes += ["", "None. All runnable discovered unit tests and all five contract cases passed.",
                  "Optional skipped checks remain NOT_RUN in RESULTS.md and results.json."]
    for index, fix in enumerate(result["fixes"], 1):
        fixes += ["", f"## {index}. {fix['test']}", "", f"File/line: `{fix['file_line']}`",
                  f"Cause: {fix['cause']}", f"Proposed patch: {fix['proposed_patch']}"]
    (destination / "FIXES.md").write_text("\n".join(fixes) + "\n", encoding="utf-8")
    write_json(destination / "results.json", result)


def run_all(root=ROOT, destination=LANE, timeout_s=180):
    root, destination = Path(root).resolve(), Path(destination).resolve()
    destination.relative_to(LANE)
    destination.mkdir(parents=True, exist_ok=True)
    artifact_parent = destination / "artifacts"
    artifact_parent.mkdir(exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="run-", dir=artifact_parent))
    result = {"status": "FAIL", "started_utc": datetime.now(timezone.utc).isoformat(),
              "artifacts": str(artifacts), "contract_sha256": None,
              "suites": [], "cases": [], "fixes": [], "contract_errors": []}
    contract = root / "_contract" / "CONTRACT.md"
    try:
        result["contract_sha256"] = hashlib.sha256(contract.read_bytes()).hexdigest()
        expected = expectations(contract)
    except (OSError, ValueError) as exc:
        expected = {}
        result["contract_errors"].append(str(exc))
        result["fixes"].append({"file_line": str(contract), "test": "contract table",
                                "cause": str(exc), "proposed_patch": "Restore the owner's five-case verdict table."})
    for index, folder in enumerate(discover_folders(root)):
        output = artifacts / f"suite-{index:02d}"
        payload_path = output / "suite.json"
        command = [sys.executable, "-B", str(SUPPORT / "suite_worker.py"), str(folder), str(payload_path)]
        outcome = run_command(command, root.parent.parent, output, timeout_s)
        try:
            payload = json.loads(payload_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {"tests_run": 0, "passed": 0, "failed": 1, "skipped": 0,
                       "expected_failures": 0, "all_passed": False,
                       "failures": [{"test": "suite worker", "traceback":
                                     f"No suite.json; process exit={outcome['exit']}; timeout={outcome['timed_out']}"}]}
        payload.update({"folder": folder.relative_to(root).as_posix(), "process": outcome,
                        "logs": str(output), "status": "PASS" if payload["all_passed"]
                        and outcome["exit"] == 0 and not outcome["timed_out"] else "FAIL"})
        result["suites"].append(payload)
        result["fixes"].extend(failure_note(payload["folder"], failure) for failure in payload["failures"])
        if payload["status"] != "PASS" and not payload["failures"]:
            result["fixes"].append({"file_line": str(folder), "test": "suite completion",
                                    "cause": "Skipped/expected-failure tests or unsuccessful worker exit",
                                    "proposed_patch": "Resolve skipped or expected failures and worker completion before claiming all pass."})
    for case in CASES:
        output = artifacts / ("case-" + case)
        run_id = "integration-" + case
        out_dir = output / "out"
        command = [sys.executable, "-B", str(root / "loop" / "re_got.py"),
                   "--case", case, "--run", run_id, "--out", str(out_dir), "--attempt", "0"]
        outcome = run_command(command, root.parent.parent, output, timeout_s)
        try:
            payload = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        errors = validate_case(payload, expected[case], outcome["exit"], run_id,
                               (out_dir / "report.md").is_file()) if case in expected else ["Contract expectations unavailable"]
        if outcome["timed_out"]:
            errors.append("deadline reached; child was not terminated")
        entry = {"case": case, "expected": expected.get(case, {}), "exit": outcome["exit"],
                 "verdict": payload.get("verdict") if isinstance(payload, dict) else None,
                 "json_exit": payload.get("exit") if isinstance(payload, dict) else None,
                 "status": "FAIL" if errors else "PASS", "errors": errors,
                 "command": command, "logs": str(output), "elapsed_ms": outcome["elapsed_ms"]}
        result["cases"].append(entry)
        if errors:
            result["fixes"].append({"file_line": str(root / "loop" / "re_got.py"),
                                    "test": "CLI case " + case, "cause": "; ".join(errors),
                                    "proposed_patch": "Trace this case's probe.json, graph.json and verdict.json; repair the first differing CONTRACT boundary and propagate its verdict/exit unchanged."})
    result["totals"] = {key: sum(suite[key] for suite in result["suites"])
                        for key in ("tests_run", "passed", "failed", "skipped", "expected_failures")}
    result["totals"]["cases_passed"] = sum(case["status"] == "PASS" for case in result["cases"])
    all_passed = (bool(result["suites"]) and not result["contract_errors"]
                  and all(suite["status"] == "PASS" for suite in result["suites"])
                  and result["totals"]["cases_passed"] == 5)
    result["status"] = "PASS" if all_passed else "FAIL"
    render_reports(result, destination)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout-seconds", type=int, default=180)
    args = parser.parse_args(argv)
    if args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be positive")
    result = run_all(timeout_s=args.timeout_seconds)
    totals = result["totals"]
    print(f"RESULT: {result['status']} | unit {totals['passed']}/{totals['tests_run']} "
          f"passed, {totals['failed']} failed | cases {totals['cases_passed']}/5")
    print(f"Reports: {LANE / 'RESULTS.md'}; {LANE / 'results.json'}; {LANE / 'FIXES.md'}")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
