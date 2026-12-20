"""Report parsing and config pinning helpers for demo1-browser-quality."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path


FAULT_SCENARIOS = ("error-late", "cancel-late")


def metrics(required: int, observed: int, passed: int, exit_code: int) -> dict:
    valid = 0 <= passed <= observed <= required and required > 0
    complete = valid and observed == required
    measured_failure = observed > passed or not valid
    if measured_failure:
        status = "FAIL"
    elif not complete:
        status = "NOT_RUN"
    else:
        status = "PASS" if exit_code == 0 else "FAIL"
    return {
        "status": status,
        "required": required,
        "observed": observed,
        "passed": passed,
        "coverage": observed / required if valid else None,
        "score": 100.0 * passed / required if complete else None,
        "exitCode": exit_code,
    }


def offsets(duration: int, interval: int) -> list[int]:
    final_sample = max(0, duration - 120)
    return sorted(set(range(0, final_sample, interval)) | {0, final_sample})


def config_for_run(root: Path, cfg_rel: str, run: Path, write_json_fn, input_hashes_fn) -> Path:
    source = root / cfg_rel
    if source.is_file():
        data = source.read_bytes()
        origin = "working-tree"
    else:
        data = subprocess.check_output(["git", "show", "HEAD:" + cfg_rel], cwd=root, timeout=10)
        origin = "HEAD-blob"
    config = run / "chat-suites.json"
    config.write_bytes(data)
    pin = json.loads(data)
    faults = next(row for row in pin["suites"] if row["id"] == "fault")
    if faults["scenarios"] != list(FAULT_SCENARIOS) or faults["estGenerations"] != 0:
        raise ValueError("chat_fixture_contract_changed")
    write_json_fn(run / "inputs.json", {
        "scope": "configuration_and_measurement_code",
        "chatConfigOrigin": origin,
        "chatConfigSha256": hashlib.sha256(data).hexdigest(),
        "measurementShas": input_hashes_fn(config),
    })
    return config


def json_tail(output: str) -> dict:
    for line in reversed(output.splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except (ValueError, RecursionError):
                break
    return {}


def read_chat_receipt(result: dict, root: Path, run: str | None, evidence: Path | None) -> dict:
    if not run or evidence is None:
        raise ValueError("chat_receipt_missing")
    if result.get("run") != run:
        raise ValueError("chat_run_mismatch")
    claim = result.get("evidence")
    if (not isinstance(claim, dict) or not isinstance(claim.get("json"), str)
            or Path(claim["json"]) != evidence or not evidence.is_relative_to(root)
            or not evidence.is_absolute()):
        raise ValueError("chat_evidence_path_mismatch")
    try:
        resolved = evidence.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise ValueError("chat_evidence_unreadable") from None
    if resolved != evidence:
        raise ValueError("chat_evidence_path_mismatch")
    try:
        detail = json.loads(evidence.read_text(encoding="utf-8"))
    except (OSError, RuntimeError, ValueError):
        raise ValueError("chat_evidence_unreadable") from None
    if (not isinstance(detail, dict) or detail.get("schema") != "awx.codex-browser-agent.v1"
            or detail.get("mode") != "offline-synthetic" or detail.get("dryRun") is not False):
        raise ValueError("chat_receipt_invalid")
    if detail.get("run") != run:
        raise ValueError("chat_run_mismatch")
    stored_claim = detail.get("evidence")
    if (not isinstance(stored_claim, dict) or not isinstance(stored_claim.get("json"), str)
            or Path(stored_claim["json"]) != evidence):
        raise ValueError("chat_evidence_path_mismatch")
    return detail


def fault_suite(receipt: dict) -> dict:
    suites = receipt.get("suites")
    if (not isinstance(suites, list) or len(suites) != 1 or not isinstance(suites[0], dict)
            or suites[0].get("id") != "fault"):
        raise ValueError("chat_suite_set_invalid")
    return suites[0]


def chat_metrics(expected: int, code: int, output: str, root: Path,
                 run: str | None, evidence: Path | None) -> dict:
    empty = metrics(expected, 0, 0, code)
    if evidence is None and not output.strip() and code in (124, 127):
        reason = "chat_runner_not_run" if code == 127 else "chat_evidence_unknown"
        return {**empty, "reason": reason}
    try:
        result = json_tail(output)
        if not isinstance(result, dict) or not result:
            raise ValueError("chat_summary_invalid")
        if result.get("verdict") == "ERROR" and code == 1 and evidence is None:
            return {**empty, "status": "FAIL", "reason": "chat_runner_failure"}
        detail = read_chat_receipt(result, root, run, evidence)
        suite = fault_suite(detail)
        cells = suite.get("cells")
        if not isinstance(cells, list) or expected != len(FAULT_SCENARIOS):
            raise ValueError("chat_cell_set_invalid")
        scenarios = set()
        for cell in cells:
            if (not isinstance(cell, dict) or cell.get("scenario") not in FAULT_SCENARIOS
                    or cell["scenario"] in scenarios or type(cell.get("observed")) is not bool
                    or cell.get("verdict") not in ("PASS", "FAIL")
                    or (cell["verdict"] == "PASS" and not cell["observed"])):
                raise ValueError("chat_cell_set_invalid")
            scenarios.add(cell["scenario"])
        failed = any(cell["verdict"] == "FAIL" for cell in cells)
        if failed:
            suite_verdict, top_verdict, expected_exit = "FAIL", "FAIL", 1
        elif len(scenarios) == expected:
            suite_verdict, top_verdict, expected_exit = "PASS", "PASS", 0
        else:
            suite_verdict = "PARTIAL" if cells else "NOT_RUN"
            top_verdict, expected_exit = "PARTIAL", 4
        if (code != expected_exit or detail.get("verdict") != top_verdict
                or result.get("verdict") != top_verdict or suite.get("verdict") != suite_verdict
                or fault_suite(result).get("verdict") != suite_verdict):
            raise ValueError("chat_verdict_mismatch")
    except ValueError as error:
        return {**empty, "status": "FAIL", "reason": str(error)}

    observed = [cell for cell in cells if cell["observed"]]
    passed = sum(cell["verdict"] == "PASS" for cell in observed)
    row = metrics(expected, len(observed), passed, code)
    if failed:
        row.update(status="FAIL", reason="chat_scenario_failure")
    elif row["status"] == "NOT_RUN":
        row["reason"] = "chat_scenarios_incomplete" if cells else "chat_scenarios_not_run"
    browser_version = suite.get("browserVersion")
    return {**row, "evidence": str(evidence.relative_to(root)),
            "browserVersion": browser_version if isinstance(browser_version, str) else None}


def report_for(group: str, expected: int, code: int, output: str, root: Path, layers: dict, expected_checks: dict,
               *, chat_run: str | None = None, chat_evidence: Path | None = None) -> dict:
    if group == "chat":
        return {**chat_metrics(expected, code, output, root, chat_run, chat_evidence), "layer": layers[group]}
    result = json_tail(output)
    details: dict = {}
    passed = 0
    if group == "dabark":
        total = re.findall(r"^# tests (\d+)\s*$", output, re.MULTILINE)
        successes = re.findall(r"^# pass (\d+)\s*$", output, re.MULTILINE)
        observed, passed = (int(total[-1]), int(successes[-1])) if total and successes else (0, 0)
    elif group == "meta":
        counts = result.get("counts", {})
        observed = sum(counts.get(key, 0) for key in ("PASS", "WARN", "FAIL"))
        passed = counts.get("PASS", 0)
    else:
        checks = result.get("checks", [])
        ids = [row.get("id") for row in checks]
        expected_ids = expected_checks[group]
        if (ids and (len(ids) != len(set(ids)) or set(ids) != expected_ids or
                     any(type(row.get("passed")) is not bool for row in checks))):
            row = metrics(expected, 0, 0, code)
            return {**row, "status": "FAIL", "reason": "unexpected_check_set", "layer": layers[group]}
        observed = len(ids)
        passed = sum(row["passed"] for row in checks)
        details = {key: result.get(key) for key in ("checks", "interactionMs", "browserVersion")}
    return {**metrics(expected, observed, passed, code), **details, "layer": layers[group]}
