"""Report parsing and config pinning helpers for demo1-browser-quality."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path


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
    if faults["scenarios"] != ["error-late", "cancel-late"] or faults["estGenerations"] != 0:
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
            except json.JSONDecodeError:
                break
    return {}


def report_for(group: str, expected: int, code: int, output: str, root: Path, layers: dict, expected_checks: dict) -> dict:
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
    elif group == "chat":
        evidence = result.get("evidence", {}).get("json")
        if evidence:
            detail = json.loads(Path(evidence).read_text(encoding="utf-8"))
            suite = next((row for row in detail["suites"] if row["id"] == "fault"), {})
            cells = [cell for cell in suite.get("cells", []) if cell.get("observed") is True]
            observed = len(cells)
            passed = sum(cell.get("verdict") == "PASS" for cell in cells)
            details = {"evidence": str(Path(evidence).relative_to(root)),
                       "browserVersion": suite.get("browserVersion")}
        else:
            observed = 0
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
