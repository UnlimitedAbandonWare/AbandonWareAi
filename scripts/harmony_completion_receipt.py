"""Bind Harmony admission to independently recorded, current GREEN evidence.

Used by uaw_devin_harmony_orchestrator.py; this module never launches an agent.
Local hashes detect drift and do not authenticate an arbitrary artifact writer.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import stat
from typing import Any
import uuid

import run_verified_command as verified


@dataclass(frozen=True)
class HarmonyPaths:
    """Caller-owned roots; receipt paths cannot select another dispatch tree."""

    repo_root: Path
    harmony_dir: Path
    dispatch_dir: Path
    downloads_dir: Path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def _directory(root: Path, name: str) -> Path:
    _require(isinstance(name, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,199}", name))
             and not name.endswith("."), "harmony-nonexact-target")
    path = root / name
    for part in [root, path]:
        if part.exists():
            _require(not part.is_symlink() and not (
                part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                if hasattr(part.lstat(), "st_file_attributes") else False), "harmony-reparse-path")
    _require(path.resolve().parent == root.resolve(), "harmony-directory-outside-root")
    return path


def _file(root: Path, name: str) -> Path:
    _require(all(p.casefold() != "auth.json" for p in Path(name).parts), "harmony-sensitive-path")
    path = verified.exact_file(root.resolve(), name)
    for part in [path, *path.parents]:
        if part == root.parent:
            break
        attrs = getattr(part.lstat(), "st_file_attributes", 0)
        _require(not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT, "harmony-reparse-path")
    return path


def _unique_json_fields(pairs):
    value = {}
    for key, item in pairs:
        _require(key not in value, "harmony-json-duplicate-field")
        value[key] = item
    return value


def _json(root: Path, name: str, *, max_bytes: int = 1024 * 1024) -> dict[str, Any]:
    path = _file(root, name)
    with path.open("rb") as stream:
        payload = stream.read(max_bytes + 1)
    _require(len(payload) <= max_bytes, "harmony-evidence-too-large")
    value = json.loads(payload, object_pairs_hook=_unique_json_fields)
    _require(isinstance(value, dict), "harmony-invalid-document")
    return value


def _time(value: str) -> datetime:
    point = datetime.fromisoformat(value.replace("Z", "+00:00"))
    _require(point.tzinfo is not None and point <= datetime.now(timezone.utc), "harmony-invalid-time")
    return point


def _brief(paths: HarmonyPaths, run_id: str) -> Path:
    _directory(paths.harmony_dir, run_id)
    return _file(paths.downloads_dir, f"PASTE_DEVIN_{run_id}.txt")


def brief_sha256(paths: HarmonyPaths, run_id: str) -> str:
    return _sha(_brief(paths, run_id))


def evidence_failure(error: Exception) -> dict[str, Any]:
    reason = str(error)
    return {"ok": False, "reason": reason if isinstance(error, ValueError)
            and re.fullmatch(r"harmony-[a-z0-9-]+(?::[a-z0-9,:_-]+)?", reason)
            else "harmony-evidence-invalid:" + type(error).__name__}


def write_json_atomic(path: Path, document: dict[str, Any]) -> None:
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(document, indent=2) + "\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def submission_record(paths: HarmonyPaths, run_id: str):
    """Serialize mutations of the local intent for one exact draft."""
    brief = _brief(paths, run_id)
    submissions = _directory(paths.harmony_dir, "submissions")
    submissions.mkdir(parents=True, exist_ok=True)
    name = f"{run_id}.json"
    path = submissions / name
    with verified.record_lock(path):
        digest = _sha(brief)
        intent = _json(submissions, name) if path.exists() else None
        if intent is not None:
            sub_id = intent.get("subRunId")
            _require(intent.get("harmonyRunId") == run_id and intent.get("sourceBriefSha256") == digest
                     and (sub_id is None or bool(re.fullmatch(r"brief-[a-f0-9]{24}", sub_id))),
                     "harmony-submission-drift")
        yield brief, digest, path, intent


def prepare_contract(paths: HarmonyPaths, contract: str, *, stage: str | None = None,
                     command_id: str | None = None) -> dict[str, Any]:
    """Pin one ready stage and command before launch without inventing its argv."""
    doc = _json(paths.repo_root, contract)
    checked = verified.check_request_contract(doc, root=paths.repo_root)
    stages = [s for s in doc.get("stages", []) if stage is None or s.get("id") == stage]
    _require(len(stages) == 1, "harmony-contract-stage-ambiguous")
    selected = stages[0]
    _require(checked.get("status") in ("READY", "HOLD") and
             any(s.get("id") == selected["id"] and s.get("status") == "READY"
                 for s in checked.get("stages", [])), "harmony-contract-stage-not-ready")
    commands = [c for c in selected.get("successTests", [])
                if command_id is None or c.get("commandId") == command_id]
    _require(len(commands) == 1, "harmony-contract-command-ambiguous")
    command = commands[0]
    sources, tests = selected["sourceFiles"], selected["testFiles"]
    _require(sources and tests and len(set(s.casefold() for s in sources + tests)) == len(sources + tests),
             "harmony-contract-file-coverage")
    for name in sources + tests:
        _file(paths.repo_root, name)
    suites = command.get("expectedSuites")
    _require(isinstance(suites, list) and suites and all(isinstance(s, str) and s for s in suites)
             and len(set(suites)) == len(suites), "harmony-contract-suites-required")
    _require(bool(re.fullmatch(r"[a-f0-9]{64}", command.get("argvSha256", ""))),
             "harmony-contract-command-hash-required")
    binding = {key: doc[key] for key in ("taskId", "revision", "instructionRef")}
    binding.update(contractHash=verified.canonical_hash(doc), stageId=selected["id"], phase="GREEN",
                   commandId=command["commandId"], sourceFiles=sources, testFiles=tests,
                   argvSha256=command["argvSha256"], expectedSuites=sorted(suites))
    return {"path": contract, "binding": binding}


def _admission(paths: HarmonyPaths, brief: Path, brief_sha: str, run_dir: Path) -> dict[str, Any]:
    # The native registry contains historical runs. Individual receipts keep
    # their own smaller bound.
    state = _json(paths.dispatch_dir, "state.json", max_bytes=256 * 1024 * 1024)
    runs = state.get("runs")
    _require(isinstance(runs, dict), "harmony-dispatch-registry-invalid")
    entry = runs.get(brief_sha)
    _require(isinstance(entry, dict), "harmony-admission-not-in-registry")
    _require(Path(entry["brief"]).resolve() == brief.resolve() and
             Path(entry["runDir"]).resolve() == run_dir.resolve(), "harmony-admission-mismatch")
    _require(run_dir.parent.resolve() == (paths.dispatch_dir / "runs").resolve(),
             "harmony-foreign-dispatch-directory")
    _directory(paths.dispatch_dir, "runs")
    _directory(paths.dispatch_dir / "runs", run_dir.name)
    uuid.UUID(entry["generation"])
    _time(entry["startedAt"])
    return {key: entry[key] for key in ("runDir", "generation", "startedAt")}


def admit_harmony_run(paths: HarmonyPaths, brief: Path, run_id: str, run_dir: Path, *,
                      plan: dict[str, Any] | None = None, allow_existing: bool = False) -> dict[str, Any]:
    """Write one immutable admission; a missing contract remains unverified."""
    output = _directory(paths.harmony_dir, run_id)
    _require(brief.resolve() == (paths.downloads_dir / f"PASTE_DEVIN_{run_id}.txt").resolve(),
             "harmony-brief-target-mismatch")
    brief = _file(paths.downloads_dir, brief.name)
    brief_sha = _sha(brief)
    admission = _admission(paths, brief, brief_sha, run_dir)
    if plan is not None:
        current = prepare_contract(paths, plan["path"], stage=plan["binding"]["stageId"],
                                   command_id=plan["binding"]["commandId"])
        _require(current == plan, "harmony-contract-changed-before-admission")
        _require(plan["binding"]["instructionRef"] == f"harmony:{run_id}:{brief_sha}",
                 "harmony-instruction-run-brief-mismatch")
    manifest = {"schemaVersion": "awx.harmony-receipt.v1", "harmonyRunId": run_id,
                "brief": {"path": str(brief.resolve()), "sha256": brief_sha}, "admission": admission,
                "contractPath": plan["path"] if plan else None,
                "contractBinding": plan["binding"] if plan else None,
                "verification": None, "integrity": "local-hash-binding-not-authentication"}
    output.mkdir(parents=True, exist_ok=True)
    path = output / "run.json"
    with verified.record_lock(path):
        if path.exists():
            existing = _json(output, "run.json")
            _require(allow_existing and dict(existing, verification=None) == manifest,
                     "harmony-already-admitted")
            return existing
        write_json_atomic(path, manifest)
    return manifest


def _manifest(paths: HarmonyPaths, target: str) -> tuple[Path, dict[str, Any]]:
    name = Path(target).name
    if name.startswith("PASTE_DEVIN_") and name.endswith(".txt"):
        run_id = name[len("PASTE_DEVIN_"):-4]
        _require(target == name or Path(target).resolve() == (paths.downloads_dir / name).resolve(),
                 "harmony-nonexact-brief-target")
    else:
        run_id = target
    output = _directory(paths.harmony_dir, run_id)
    _require((output / "run.json").is_file(), "harmony-admission-not-recorded")
    manifest = _json(output, "run.json")
    _require(manifest.get("schemaVersion") == "awx.harmony-receipt.v1" and
             manifest["harmonyRunId"] == run_id, "harmony-manifest-run-mismatch")
    brief = _file(paths.downloads_dir, f"PASTE_DEVIN_{run_id}.txt")
    _require(str(brief.resolve()) == manifest["brief"]["path"] and
             _sha(brief) == manifest["brief"]["sha256"], "harmony-brief-drift")
    admission = manifest["admission"]
    _require(_admission(paths, brief, manifest["brief"]["sha256"], Path(admission["runDir"])) == admission,
             "harmony-admission-generation-drift")
    binding = manifest["contractBinding"]
    _require(isinstance(binding, dict), "harmony-contract-binding-missing")
    current = prepare_contract(paths, manifest["contractPath"], stage=binding["stageId"],
                               command_id=binding["commandId"])
    _require(current["binding"] == binding, "harmony-contract-drift")
    _require(binding["instructionRef"] == f"harmony:{run_id}:{manifest['brief']['sha256']}",
             "harmony-instruction-run-brief-mismatch")
    return output, manifest


def native_finalization_published(run_dir: Path) -> bool:
    try:
        verdict = run_dir / "verdict.txt"
        return verdict.is_file() and verdict.stat().st_size > 0
    except OSError:
        return False


def _dispatch_evidence(paths: HarmonyPaths, manifest: dict[str, Any]) -> tuple[dict, dict]:
    run_dir = Path(manifest["admission"]["runDir"])
    # The native wrapper publishes its verdict marker after the final stop
    # receipt is written. The earlier stop snapshot can still be provisional.
    _require(native_finalization_published(run_dir), "harmony-dispatch-finalization-pending")
    verdict = _file(run_dir, "verdict.txt")
    with verdict.open("rb") as stream:
        verdict_bytes = stream.read(257)
    _require(bool(verdict_bytes.strip()), "harmony-dispatch-finalization-pending")
    _require(len(verdict_bytes) <= 256 and
             verdict_bytes.strip() in (b"DONE", b"CHANNEL_DONE", b"EXITED_UNVERIFIED"),
             "harmony-dispatch-negative-terminal-verdict")
    record = _json(run_dir, "runner-output/run.json")
    summary = _json(run_dir, "runner-summary.json")
    stop = _json(run_dir, "dispatch-stop.json")
    meta = _json(run_dir, "meta.json")
    _require(all(meta.get(k) == v for k, v in manifest["admission"].items()), "harmony-dispatch-meta-drift")
    _require(record.get("cwd") == str(paths.repo_root.resolve()) and
             record.get("scope") == "devin-dispatch" and record.get("status") == "passed" and
             type(record.get("exitCode")) is int and record["exitCode"] == 0 and
             type(record.get("verificationExitCode")) is int and record["verificationExitCode"] == 0 and
             record.get("failures") == [] and not record.get("stopAttempt") and
             not record.get("interruptionReason"), "harmony-dispatch-not-successful")
    uuid.UUID(record["runId"])
    owner, launch, exited = record["ownerRun"], record["launchObservation"], record["processExit"]
    _require(type(record.get("pid")) is int and record["pid"] > 0 and
             owner.get("tool") == "run_verified_command" and owner.get("runId") == record["runId"] and
             owner.get("cwd") == record["cwd"] and owner.get("startedAt") == record["startedAt"] and
             launch.get("state") == "started" and launch.get("confirmed") is True and
             launch.get("pid") == record["pid"] and exited.get("confirmed") is True and
             exited.get("pid") == record["pid"] and exited.get("scope") == "launched_process" and
             record.get("waitScope") == "launched_process", "harmony-process-exit-unconfirmed")
    expected = {key: record[key] for key in
                ("runId", "status", "exitCode", "verificationExitCode", "startedAt", "processExit", "launchObservation")}
    expected.update(launchedPid=record["pid"], recorderPid=owner["recorderPid"])
    _require(all(summary.get(k) == v for k, v in expected.items()), "harmony-runner-summary-mismatch")
    _require(all(stop.get(k) is True for k in ("releaseRunLock", "processExitConfirmed", "commandSucceeded")) and
             all(stop.get(k) is False for k in ("stopRequested", "outcomePending")) and
             stop.get("reason") == "bound_normal_exit_confirmed" and stop.get("scope") == "launched_process",
             "harmony-dispatch-stop-unconfirmed")
    start, end = _time(record["startedAt"]), _time(record["endedAt"])
    _require(_time(manifest["admission"]["startedAt"]) <= start <= _time(launch["observedAt"])
             <= _time(exited["observedAt"]) <= end, "harmony-dispatch-time-order")
    argv = record["commandArgv"]
    _require(argv and all(isinstance(a, str) and a for a in argv) and
             record.get("commandSha256") == hashlib.sha256(json.dumps(argv).encode()).hexdigest(),
             "harmony-dispatch-command-drift")
    log_sha = _sha(_file(run_dir / "runner-output", record["log"]))
    # Unbound dispatch runs omit logSha256; the parent pins their final log below.
    if record.get("logSha256") is not None:
        _require(log_sha == record["logSha256"], "harmony-dispatch-log-drift")
    pins = {name: _sha(_file(run_dir, name)) for name in
            ("runner-output/run.json", "runner-summary.json", "dispatch-stop.json", "meta.json")}
    pins["verdict.txt"] = hashlib.sha256(verdict_bytes).hexdigest()
    pins["runner-output/" + record["log"]] = log_sha
    return record, pins


def _checked_evidence(paths: HarmonyPaths, output: Path, manifest: dict) -> dict[str, Any]:
    dispatch, pins = _dispatch_evidence(paths, manifest)
    # No paths supplied by a channel report or agent response reach this reader.
    receipt = _json(output, "verification/run.json")
    _require(receipt.get("contractPath") == manifest["contractPath"], "harmony-receipt-contract-path-mismatch")
    for name in [receipt.get("log", ""), *[r["path"] for r in receipt.get("resultFiles", [])]]:
        _file(output / "verification", name)
    checked = verified.validate_bound_receipt(output / "verification", binding=manifest["contractBinding"],
                                              expected_phase="GREEN", expected_root=paths.repo_root)
    _require(checked["ok"], "harmony-green-invalid:" + ",".join(checked["diagnostics"]))
    _require(_time(receipt["startedAt"]) >= _time(dispatch["endedAt"]),
             "harmony-verification-before-dispatch-exit")
    return {"runId": receipt["runId"], "sha256": _sha(_file(output, "verification/run.json")),
            "dispatchRunId": dispatch["runId"], "dispatchFiles": pins}


def record_harmony_verification(paths: HarmonyPaths, target: str) -> dict[str, Any]:
    """Parent-side writer pins a completed independent test run; verify stays read-only."""
    try:
        output, manifest = _manifest(paths, target)
        with verified.record_lock(output / "run.json"):
            output, manifest = _manifest(paths, target)
            evidence = _checked_evidence(paths, output, manifest)
            if manifest.get("verification") is not None:
                _require(manifest["verification"] == evidence, "harmony-verification-already-pinned")
            else:
                manifest["verification"] = evidence
                write_json_atomic(output / "run.json", manifest)
        return {"ok": True, "harmonyRunId": manifest["harmonyRunId"], "verification": evidence}
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as failure:
        return evidence_failure(failure)


def complete_harmony_run(paths: HarmonyPaths, run_id: str, command: list[str],
                         xml_dir: str) -> dict[str, Any]:
    """Run the parent-supplied, contract-pinned test and publish its proof once."""
    try:
        output, manifest = _manifest(paths, run_id)
        binding = manifest["contractBinding"]
        _require(bool(command) and hashlib.sha256(json.dumps(command).encode()).hexdigest()
                 == binding["argvSha256"], "harmony-command-not-pinned")
        root = paths.repo_root.resolve()
        xml_path = root / xml_dir
        _require(not Path(xml_dir).is_absolute() and ".." not in Path(xml_dir).parts
                 and xml_path.resolve().is_relative_to(root), "harmony-xml-directory-outside-root")
        verification = _directory(output, "verification")
        with verified.record_lock(output / "complete"):
            _dispatch_evidence(paths, manifest)
            if not (verification / "run.json").exists():
                report = verified.run(
                    command, root, verification, suites=binding["expectedSuites"], xml_dir=xml_path,
                    sources=binding["sourceFiles"] + binding["testFiles"], contract=manifest["contractPath"],
                    stage=binding["stageId"], phase="GREEN", command_id=binding["commandId"])
                if report.get("verificationPhaseOutcome") != "GREEN":
                    return {"ok": False, "reason": "harmony-green-not-passed",
                            "verificationRunId": report.get("runId")}
            pinned = record_harmony_verification(paths, run_id)
            return verify_harmony_receipt(paths, run_id) if pinned["ok"] else pinned
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as failure:
        return evidence_failure(failure)


def verify_harmony_receipt(paths: HarmonyPaths, target: str) -> dict[str, Any]:
    """Recheck pinned evidence and current files without writing or broadcasting."""
    try:
        output, manifest = _manifest(paths, target)
        _require(isinstance(manifest.get("verification"), dict), "harmony-verification-not-recorded")
        evidence = _checked_evidence(paths, output, manifest)
        _require(evidence == manifest["verification"], "harmony-recorded-evidence-drift")
        return {"ok": True, "harmonyRunId": manifest["harmonyRunId"], "verification": evidence,
                "processScope": "launched_process", "descendantExit": "not_observed"}
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as failure:
        return evidence_failure(failure)
