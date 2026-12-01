"""Run one verification command, preserving its exit code and fresh, scoped JUnit evidence.

Use only non-secret commands. Logs are command output, not a redaction boundary.
No shell pipeline is used. Existing XML is never deleted or counted as a new result.
Only the launched process is awaited. command.log is a finalized snapshot;
command.live.log may still receive inherited output from descendants.
Use --retry-of <previous-output> for a retry: observed exit or a finalized,
confirmed Popen no-start receipt and one locked successor claim are required.
Unlinked launches and descendant or
external effects are outside this gate; no automatic retry is performed.

Actions:
  run (default)   execute and record runId/cwd/argv/times/exit/log/source identity
  status          inspect a run directory: distinguishes still_running /
                  orphaned_unconfirmed (recorder died, child may be gone) from
                  finalized results -- never treats an unconfirmed run as passed
  stop            terminate only the recorded run's own process tree
"""
import argparse
import hashlib
import importlib.util
from itertools import islice
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# [WHY 2026-10-25] run.json gained a second writer (run_stop); sharing this
# [WHY 2026-10-25] bounded lock lets stop observe a finalized record instead
# [WHY 2026-10-25] of racing it — no new lock primitive was introduced.
# Reuse the existing bounded, cross-process file lock for both record writers.
_record_lock_spec = importlib.util.spec_from_file_location(
    "verified_record_lock", Path(__file__).with_name("status_doc.py"))
_record_lock_module = importlib.util.module_from_spec(_record_lock_spec)
_record_lock_spec.loader.exec_module(_record_lock_module)
record_lock = _record_lock_module._document_lock

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def node_test_counts(command, log):
    """Observed Node test totals, kept separate from scoped JUnit XML evidence."""
    result = {"status": "not_requested", "counts": None}
    if Path(command[0]).name.lower() not in ("node", "node.exe") or not any(
            arg == "--test" or arg.startswith("--test=") for arg in command[1:]):
        return result
    fields = {"tests": "tests", "pass": "passed", "fail": "failures",
              "cancelled": "cancelled", "skipped": "skipped", "todo": "todo"}
    counts = {}
    for line in re.sub(r"\x1b\[[0-9;]*m", "", log).splitlines():
        match = re.fullmatch(r"(?:ℹ|#) (tests|pass|fail|cancelled|skipped|todo) (\d+)", line.strip())
        if match:
            key = fields[match[1]]
            if key in counts:
                return {"status": "invalid", "counts": None}
            counts[key] = int(match[2])
        elif re.match(r"(?:ℹ|#) (?:tests|pass|fail|cancelled|skipped|todo)\b", line.strip()):
            return {"status": "invalid", "counts": None}
    if not counts:
        return {"status": "missing", "counts": None}
    if len(counts) != len(fields) or counts["tests"] != sum(v for k, v in counts.items() if k != "tests"):
        return {"status": "invalid", "counts": None}
    return {"status": "observed", "counts": counts}




def python_test_counts(command, log):
    """Parse complete unittest/pytest summaries without deriving passed tests.

    Unittest failures/errors/skips can be subtest events and exceed tests.
    Missing or partial output is unknown, never an observed zero-test pass.
    """
    executable = Path(command[0]).name.lower()
    if not re.fullmatch(r"(?:python(?:\d+(?:\.\d+)*)?|py|pytest)(?:\.exe)?", executable):
        return {"status": "not_requested", "counts": None}
    log = re.sub(r"\x1b\[[0-9;]*m", "", log)
    summaries = list(re.finditer(
        r"(?m)^Ran (\d+) tests? in [\d.]+s\r?\n(?:[ \t]*\r?\n)*"
        r"(OK|FAILED)(?: \(([^)\r\n]*)\))?[ \t]*\r?$", log))
    pytest_summaries = re.findall(
        r"(?m)^[= \t]*((?:\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?)"
        r"(?:, )?)+) in [\d.]+s(?: \([^\r\n]*\))?[= \t]*\r?$", log)
    # Incomplete/zero-test evidence must be checked before either runner's
    # successful summary can return early and hide that unconfirmed execution.
    if len(summaries) != len(re.findall(r"(?m)^Ran \d+ tests? in ", log)):
        return {"status": "unknown", "counts": None, "reason": "partial_summary"}
    if re.search(r"(?m)^[= \t]*no tests ran in [\d.]+s[= \t]*\r?$", log):
        return {"status": "unknown", "counts": None, "reason": "unconfirmed_test_summary"}
    # A wrapper can exit zero after a failed second runner. These summaries
    # use different count units; accepting only the first runner hides errors.
    if summaries and pytest_summaries:
        return {"status": "invalid", "counts": None, "reason": "mixed_runner_summaries"}
    totals = dict(tests=0, failures=0, errors=0, skipped=0)
    expected_failures = unexpected_successes = 0
    if summaries:
        fields = {"failures": "failures", "errors": "errors", "skipped": "skipped",
                  "expected failures": "expectedFailures", "unexpected successes": "unexpectedSuccesses"}
        for summary in summaries:
            counts = dict(tests=int(summary[1]), failures=0, errors=0, skipped=0,
                          expectedFailures=0, unexpectedSuccesses=0)
            seen = set()
            for part in summary[3].split(", ") if summary[3] else []:
                match = re.fullmatch(r"([a-z ]+)=(\d+)", part)
                if not match or match[1] not in fields or match[1] in seen:
                    return {"status": "invalid", "counts": None, "reason": "invalid_summary_fields"}
                seen.add(match[1])
                counts[fields[match[1]]] = int(match[2])
            failed = counts["failures"] or counts["errors"] or counts["unexpectedSuccesses"]
            if (summary[2] == "FAILED") != bool(failed):
                return {"status": "invalid", "counts": None, "reason": "inconsistent_summary_outcome"}
            for key in totals:
                totals[key] += counts[key]
            expected_failures += counts["expectedFailures"]
            unexpected_successes += counts["unexpectedSuccesses"]
        return {"status": "observed", "runner": "unittest", "counts": totals,
                "summaryCount": len(summaries), "expectedFailures": expected_failures,
                "unexpectedSuccesses": unexpected_successes}
    # Pytest reports outcome counts, not unittest method/subtest semantics.
    if pytest_summaries:
        extras = dict(xfailed=0, xpassed=0, deselected=0, warnings=0)
        for summary in pytest_summaries:
            seen = set()
            for part in summary.split(", "):
                field = re.fullmatch(r"(\d+) ([a-z]+)", part)
                if not field:
                    return {"status": "invalid", "counts": None, "reason": "invalid_summary_fields"}
                number, name = field[1], field[2]
                name = {"error": "errors", "warning": "warnings"}.get(name, name)
                if name in seen:
                    return {"status": "invalid", "counts": None, "reason": "duplicate_summary_fields"}
                seen.add(name)
                count = int(number)
                if name in ("passed", "failed", "skipped", "xfailed", "xpassed"):
                    totals["tests"] += count
                key = {"failed": "failures", "errors": "errors", "skipped": "skipped"}.get(name)
                if key:
                    totals[key] += count
                elif name in extras:
                    extras[name] += count
        return {"status": "observed", "runner": "pytest", "counts": totals,
                "summaryCount": len(pytest_summaries), **extras}
    return {"status": "unknown", "counts": None, "reason": "missing_complete_summary"}


def compiler_outcome(log, report):
    """Classify explicit compile output independently of the raw child exit.

    Ordinary tests can legitimately log expected exceptions; callers must opt in.
    Missing requested test evidence cannot prove a compiler ran cleanly.
    """
    if report['status'] not in ('passed', 'failed') or report['exitCode'] is None:
        return 'unconfirmed'
    if report['totals']['failures'] or report['totals']['errors']:
        return 'failed'
    log = re.sub(r'\x1b\[[0-9;]*m', '', log)
    if re.search(r'(?im)^\s*(?:>\s*)?(?:Could not initialize native services\.|'
                 r'Failed to (?:load|initialize) native (?:library|services)\b)', log):
        return 'environment_blocked'
    if re.search(r'(?im)^\s*(?:An exception has occurred in the compiler\b|'
                 r'(?:java:\s*)?(?:compilation failed:\s*)?internal (?:java )?compiler error\b|'
                 r'at (?:jdk\.compiler/)?com\.sun\.tools\.javac\.)', log):
        return 'compiler_crash'
    if report['expectedSuites'] and report['totals']['tests'] <= report['totals']['skipped']:
        return 'environment_blocked'
    if report['exitCode'] != 0:
        return 'failed'
    # Qualified Gradle selectors name exact owners; an empty dependency is
    # not evidence that these requested compiler tasks skipped their work.
    argv = report['commandArgv']
    launcher = next((i for i, arg in enumerate(argv) if Path(arg).name.lower() in
                     ('gradle', 'gradle.exe', 'gradle.bat', 'gradlew', 'gradlew.bat')), None)
    args = argv[launcher + 1:] if launcher is not None else []
    targets = {arg for arg in args if re.fullmatch(r'(?::[\w.-]+)*:compile\w+', arg)}
    if any(re.fullmatch(r'compile\w+', arg) or arg in ('-x', '--exclude-task', '--task') for arg in args):
        targets = set()  # Ambiguous selectors retain the conservative global check.
    if targets:
        observed = {task: [] for task in targets}
        for task, state in re.findall(r'(?m)^[ \t]*> Task (:[\w:.-]+)(?:[ \t]+([^\r\n]*))?\r?$', log):
            if task in observed:
                observed[task].append(state.strip())
        if any(states != [''] for states in observed.values()):
            return 'unconfirmed'
    elif re.search(r'(?im)^\s*> Task [^\r\n]*:compile\w* (?:NO-SOURCE|UP-TO-DATE|FROM-CACHE)\s*$', log):
        return 'unconfirmed'
    return 'clean'


def stamp():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(path):
    stat = path.stat()
    return (stat.st_mtime_ns, stat.st_size, hashlib.sha256(path.read_bytes()).hexdigest())


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def check_request_contract(doc, root=None):
    """Reuse the existing doctor; interpretation of natural language stays with the agent."""
    spec = importlib.util.spec_from_file_location("request_contract_doctor",
        Path(__file__).with_name("checkpoint_doctor.py"))
    doctor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(doctor)
    return doctor.check_request_contract(doc, root=root)


def exact_file(root, name):
    """Bound receipts may read only declared canonical, non-credential regular files."""
    if (not isinstance(name, str) or not name or "\\" in name or ":" in name or
            name.startswith("/") or any(p in ("", ".", "..") for p in name.split("/"))):
        raise ValueError("noncanonical-evidence-path")
    parts = list(root.parts) + name.split("/")
    if (any(p.casefold() in {".secrets", ".git", ".codex", ".aws"} or
            p.casefold().startswith(".env") for p in parts) or
            Path(name).suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".jks"}):
        raise ValueError("sensitive-evidence-path")
    path = root / name
    if (not path.is_file() or path.is_symlink() or
            any(p.is_symlink() for p in path.parents if p != root and root in p.parents) or
            path.resolve().relative_to(root).as_posix() != name):
        raise ValueError("nonregular-evidence-file")
    return path


def bound_identity(root, names):
    rows = []
    for name in names:
        path = exact_file(root, name)
        data = path.read_bytes()
        rows.append({"path": name, "kind": "file", "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    return rows


def bound_stability(root, names):
    """Observed stat snapshots also reject ordinary modify-and-restore races.

    This is a bounded snapshot check, not a filesystem lock or continuous monitor.
    """
    return [{"path": name, "mtimeNs": stat.st_mtime_ns, "ctimeNs": stat.st_ctime_ns,
        "device": stat.st_dev, "inode": stat.st_ino, "bytes": stat.st_size}
        for name in names for stat in [exact_file(root, name).stat()]]


def bind_contract(root, contract, stage, phase, sources, command, command_id=None, suites=()):
    if phase not in ("RED", "GREEN") or not stage:
        raise ValueError("contract-stage-phase-required")
    path = exact_file(root, contract)
    if path.stat().st_size > 128 * 1024:
        raise ValueError("request-contract-too-large")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("invalid-request-contract")
    checked = check_request_contract(doc, root=root)
    checked_stages = [s for s in checked.get("stages", []) if s.get("id") == stage]
    stages = [s for s in doc.get("stages", []) if s.get("id") == stage]
    if (checked.get("status") not in ("READY", "HOLD") or len(checked_stages) != 1 or
            checked_stages[0].get("status") != "READY" or len(stages) != 1):
        raise ValueError("request-contract-stage-not-ready")
    selected = stages[0]
    names = selected["sourceFiles"] + selected["testFiles"]
    if (not all(isinstance(n, str) for n in names + sources) or
            not selected["sourceFiles"] or not selected["testFiles"] or
            len(set(n.casefold() for n in names)) != len(names) or
            len(set(n.casefold() for n in sources)) != len(sources) or sorted(sources) != sorted(names)):
        raise ValueError("contract-source-test-coverage-mismatch")
    identities = bound_identity(root, names)
    planned = [t for t in selected["successTests"] if t.get("commandId") == command_id]
    if not isinstance(command_id, str) or not command_id or len(planned) != 1:
        raise ValueError("contract-command-identity-mismatch")
    argv_hash = hashlib.sha256(json.dumps(command).encode()).hexdigest()
    if planned[0].get("argvSha256") != argv_hash:
        raise ValueError("contract-planned-argv-mismatch")
    if (not suites or len(set(suites)) != len(suites) or
            sorted(planned[0].get("expectedSuites", [])) != sorted(suites)):
        raise ValueError("contract-planned-suites-mismatch")
    binding = {"taskId": doc["taskId"], "revision": doc["revision"],
        "instructionRef": doc["instructionRef"], "contractHash": canonical_hash(doc),
        "stageId": stage, "phase": phase, "commandId": command_id, "sourceFiles": selected["sourceFiles"],
        "testFiles": selected["testFiles"], "argvSha256": argv_hash, "expectedSuites": sorted(suites)}
    return binding, identities


def junit_counts(root, suite, *, strict=False):
    if root.tag != "testsuite" or root.attrib.get("name") != suite:
        raise ValueError("suite identity mismatch")
    counts = {key: int(root.attrib.get(key, "0")) for key in ("tests", "failures", "errors", "skipped")}
    cases = root.findall("testcase")
    if counts["tests"] <= 0 or any(n < 0 for n in counts.values()) or len(cases) != counts["tests"]:
        raise ValueError("invalid counts")
    if strict:
        observed = {"failures": sum(c.find("failure") is not None for c in cases),
            "errors": sum(c.find("error") is not None for c in cases),
            "skipped": sum(c.find("skipped") is not None for c in cases)}
        if any(counts[k] != observed[k] for k in observed):
            raise ValueError("testcase outcome count mismatch")
    return counts


def validate_bound_receipt(output, binding=None, expected_phase=None, expected_root=None):
    """Read-only local evidence check. Hashes detect drift, not a forged record's authorship.

    GREEN needs current source and test identities. RED may precede a source patch,
    but its tests must still match; both phases must have been stable during execution.
    """
    diagnostics, report = [], None
    try:
        output = Path(output).resolve()
        report = load_run(output)
        # Reject a foreign cwd before resolving it or reading any contract/source/test.
        if expected_root is not None and report.get("cwd") != str(Path(expected_root).resolve()):
            raise ValueError("receipt-root-mismatch")
        bound = report["contractBinding"]
        phase = bound["phase"]
        if phase not in ("RED", "GREEN") or (expected_phase and phase != expected_phase):
            raise ValueError("receipt-phase-mismatch")
        if binding is not None and any(bound.get(k) != v for k, v in binding.items()):
            raise ValueError("receipt-binding-mismatch")
        if report.get("verificationPhaseOutcome") != phase or report.get("status") != ("passed" if phase == "GREEN" else "failed"):
            raise ValueError("receipt-not-confirmed")
        start, end = (datetime.fromisoformat(report[k]) for k in ("startedAt", "endedAt"))
        if (not start.tzinfo or not end.tzinfo or end < start or end > datetime.now(timezone.utc) or
                type(report.get("pid")) is not int or report["pid"] <= 0):
            raise ValueError("receipt-run-not-finalized")
        uuid.UUID(report["runId"])
        root = Path(report["cwd"]).resolve()
        command = report["commandArgv"]
        argv_hash = hashlib.sha256(json.dumps(command).encode()).hexdigest()
        if (not command or not all(isinstance(a, str) and a for a in command) or
                report.get("argvSha256") != argv_hash or report.get("commandSha256") != argv_hash):
            raise ValueError("receipt-command-hash-mismatch")
        # Owner-run manifest must agree with the record's own binding fields.
        manifest = report.get("ownerRun")
        declared = manifest.get("declared") if isinstance(manifest, dict) else None
        bound_names = bound["sourceFiles"] + bound["testFiles"]
        if (not isinstance(manifest, dict) or not isinstance(declared, dict) or
                manifest.get("runId") != report["runId"] or
                manifest.get("tool") != "run_verified_command" or
                type(manifest.get("recorderPid")) is not int or manifest["recorderPid"] <= 0 or
                type(manifest.get("parentPid")) is not int or manifest["parentPid"] <= 0 or
                (manifest.get("agentHost") is not None and
                    not isinstance(manifest.get("agentHost"), str)) or
                manifest.get("cwd") != report["cwd"] or
                manifest.get("commandId") != bound["commandId"] or
                manifest.get("contractPath") != report.get("contractPath") or
                manifest.get("stageId") != bound["stageId"] or
                manifest.get("phase") != phase or
                manifest.get("startedAt") != report["startedAt"] or
                sorted(declared.get("sources") or []) != sorted(bound_names) or
                declared.get("suites") != report["expectedSuites"] or
                sorted(declared.get("expectedArtifacts") or []) !=
                    sorted(["run.json", "command.log"] +
                           ["TEST-%s.xml" % s for s in report["expectedSuites"]])):
            raise ValueError("receipt-owner-run-mismatch")
        current_binding, _ = bind_contract(root, report["contractPath"], bound["stageId"], phase,
            bound["sourceFiles"] + bound["testFiles"], command, bound["commandId"], report["expectedSuites"])
        if current_binding != bound:
            raise ValueError("receipt-contract-stale")
        names = bound["sourceFiles"] + bound["testFiles"]
        identities = report["sourceIdentity"]
        if ([r["path"] for r in identities] != names or report.get("sourceIdentityEnd") != identities or
                any(r.get("kind") != "file" or len(r.get("sha256", "")) != 64 for r in identities)):
            raise ValueError("receipt-source-identity-drift")
        stability = report["sourceStability"]
        stat_keys = {"path", "mtimeNs", "ctimeNs", "device", "inode", "bytes"}
        if (not isinstance(stability, list) or len(stability) != len(names) or
                any(not isinstance(row, dict) or set(row) != stat_keys or
                    any(type(row[key]) is not int or row[key] < 0 for key in stat_keys - {"path"})
                    for row in stability) or [row["path"] for row in stability] != names or
                stability != report["sourceStabilityEnd"]):
            raise ValueError("receipt-source-stat-drift")
        current_names = names if phase == "GREEN" else bound["testFiles"]
        current = bound_identity(root, current_names)
        recorded = [r for r in identities if r["path"] in current_names]
        if current != recorded:
            diagnostics.append("receipt-current-identity-mismatch")  # Still rejects reuse; finish checking artifact integrity.
        log = exact_file(output, report["log"])
        if hashlib.sha256(log.read_bytes()).hexdigest() != report.get("logSha256"):
            raise ValueError("receipt-log-hash-mismatch")
        suites = report["expectedSuites"]
        records = report["resultFiles"]
        if not suites or sorted(r["suite"] for r in records) != suites or len(set(suites)) != len(suites):
            raise ValueError("receipt-junit-coverage-mismatch")
        totals = dict(tests=0, failures=0, errors=0, skipped=0)
        started_ns, ended_ns = report["commandStartedNs"], report["commandEndedNs"]
        # ISO datetimes retain microseconds; float epoch conversion can lose ns.
        offsets = [point - datetime(1970, 1, 1, tzinfo=timezone.utc) for point in (start, end)]
        start_stamp_ns, end_stamp_ns = [(delta.days * 86400 + delta.seconds) * 1_000_000_000 +
            delta.microseconds * 1000 for delta in offsets]
        if (type(started_ns) is not int or type(ended_ns) is not int or ended_ns < started_ns or
                started_ns < start_stamp_ns or ended_ns > end_stamp_ns + 999):
            raise ValueError("receipt-command-times-invalid")
        before_rows = report["initialResultFiles"]
        if sorted(row["suite"] for row in before_rows) != suites:
            raise ValueError("receipt-initial-junit-coverage-mismatch")
        # Served receipt must re-bind this run's finalized artifact set to runId.
        served = report.get("servedReceipt")
        envelope_keys = ("servedFromRunId", "servedAt", "statusAtServe",
                         "phaseOutcomeAtServe", "artifactSha256")
        envelope = ({k: served.get(k) for k in envelope_keys}
                    if isinstance(served, dict) else {})
        artifact_map = {report.get("log", "command.log"): report.get("logSha256")}
        for row in records:
            artifact_map[row["path"]] = row["sha256"]
        if (not isinstance(served, dict) or
                set(served) != set(envelope_keys) | {"servedSha256"} or
                envelope["servedFromRunId"] != report["runId"] or
                envelope["artifactSha256"] != artifact_map or
                envelope["statusAtServe"] != report["status"] or
                envelope["phaseOutcomeAtServe"] != report.get("verificationPhaseOutcome") or
                served.get("servedSha256") != canonical_hash(envelope)):
            raise ValueError("receipt-served-binding-mismatch")
        before = {row["suite"]: row["fingerprint"] for row in before_rows}
        for row in records:
            modified = row["sourceModifiedNs"]
            if (type(modified) is not int or not started_ns <= modified <= ended_ns or
                    before[row["suite"]] == [modified, row["bytes"], row["sha256"]]):
                raise ValueError("receipt-junit-not-fresh-during-command")
            xml = exact_file(output, row["path"]).read_bytes()
            if hashlib.sha256(xml).hexdigest() != row["sha256"]:
                raise ValueError("receipt-xml-hash-mismatch")
            counts = junit_counts(ET.fromstring(xml), row["suite"], strict=True)
            if counts != row["counts"]:
                raise ValueError("receipt-xml-count-mismatch")
            for key in totals:
                totals[key] += counts[key]
        if totals != report["totals"] or totals["tests"] <= totals["skipped"]:
            raise ValueError("receipt-no-executed-tests")
        if phase == "GREEN":
            if report["exitCode"] != 0 or report["verificationExitCode"] != 0 or report["failures"] or totals["failures"] or totals["errors"]:
                raise ValueError("receipt-green-outcome-mismatch")
        elif (type(report["exitCode"]) is not int or report["exitCode"] <= 0 or
                not totals["failures"] + totals["errors"] or report["failures"] != ["junit_failure"]):
            raise ValueError("receipt-red-outcome-mismatch")
    except (ValueError, OSError, KeyError, TypeError, AttributeError, ET.ParseError) as failure:
        diagnostics.append(str(failure) if isinstance(failure, ValueError) else "receipt-invalid:" + type(failure).__name__)
    return {"ok": not diagnostics, "diagnostics": diagnostics, "report": report}


def pid_alive(pid):
    """True=observed alive, False=exited/absent, None=query unavailable."""
    # [WHY 2026-10-25] Tri-state keeps a failed PID query "unknown" instead of
    # [WHY 2026-10-25] "dead": access-denied/transient errors must never fabricate
    # [WHY 2026-10-25] an orphan or stopped verdict for status/stop callers.
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000 | 0x100000, False, pid)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        if not handle:
            # Invalid PID is absent; access denial and other query errors are unknown.
            return False if ctypes.windll.kernel32.GetLastError() == 87 else None
        try:
            # A finished process can also return 259; only an unsignaled handle is alive.
            state = ctypes.windll.kernel32.WaitForSingleObject(handle, 0)
            return True if state == 0x102 else False if state == 0 else None
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return None


def source_identity(paths, limit=200):
    """Hash evidence of the sources under test so a pass cannot be paired with a
    different tree. Files: sha256+size. Directories: manifest hash of member
    (relpath, sha256) pairs, bounded."""
    if type(limit) is not int or limit <= 0:
        raise ValueError("source-identity-limit-must-be-positive")
    out = []
    for text in paths or []:
        path = Path(text).resolve()
        entry = {"path": str(path)}
        try:
            if path.is_file():
                entry.update(kind="file", sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                             bytes=path.stat().st_size)
            elif path.is_dir():
                # Bound traversal itself; directories consume the entry budget.
                # One extra entry proves omission without counting the whole tree.
                entries = list(islice(path.rglob("*"), limit + 1))
                truncated = len(entries) > limit
                members = []
                for member in sorted(entries[:limit]):
                    if member.is_file():
                        members.append((str(member.relative_to(path)),
                                        hashlib.sha256(member.read_bytes()).hexdigest()))
                entry.update(kind="dir", fileCount=len(members), bounded=truncated,
                              entryLimit=limit, entriesScanned=len(entries), truncated=truncated,
                              complete=not truncated, omittedEntryCount=None if truncated else 0,
                              omittedEntryCountLowerBound=1 if truncated else 0,
                              manifestSha256=hashlib.sha256(
                                 json.dumps(members).encode()).hexdigest())
            else:
                entry["kind"] = "absent"
        except OSError as failure:
            entry.update(kind="unreadable", error=type(failure).__name__)
        out.append(entry)
    return out


def load_run(output):
    report = json.loads((Path(output) / "run.json").read_text(encoding="utf-8"))
    if not isinstance(report, dict) or not report.get("runId"):
        raise ValueError("invalid-run-record")
    return report


def run_status(output):
    report = load_run(output)
    observed = {"runId": report["runId"], "status": report["status"],
                "exitCode": report.get("exitCode"), "startedAt": report.get("startedAt"),
                "endedAt": report.get("endedAt"), "log": report.get("log")}
    # Keep saved evidence and the last command result together for journal users.
    for key in ("verificationExitCode", "commandSha256", "sourceIdentity", "sourceIdentityEnd",
                "expectedSuites", "testCountsBySource", "executionPhase", "compilerOutcome",
                "verificationPhaseOutcome", "servedReceipt", "retryOf", "retryClaim"):
        if key in report:
            observed[key] = report[key]
    if "stopAttempt" in report:
        observed["stopAttempt"] = report["stopAttempt"]
    if "processExit" in report:
        observed["processExit"] = report["processExit"]
    if report["status"] != "running":
        observed["observation"] = "finalized"
        return observed
    # [WHY 2026-10-25] A "running" record is only the recorder's claim; re-observing
    # [WHY 2026-10-25] the pid splits still_running / process_state_unknown /
    # [WHY 2026-10-25] orphaned_unconfirmed so stale records aren't read as alive.
    pid = report.get("pid")
    alive = pid_alive(pid) if isinstance(pid, int) else False
    if alive is True:
        observed.update(observation="still_running", pid=pid)
    elif alive is None:
        observed.update(observation="process_state_unknown", pid=pid)
    else:
        # The recorder never finalized the record; the exit code is unknown.
        observed.update(observation="orphaned_unconfirmed", pid=pid)
    return observed


def run_stop(output):
    report = load_run(output)
    if report["status"] != "running":
        return {"runId": report["runId"], "observation": "finalized",
                "status": report["status"]}
    pid = report.get("pid")
    alive = pid_alive(pid) if isinstance(pid, int) else False
    if alive is not True:
        return {"runId": report["runId"], "observation": (
            "process_state_unknown" if alive is None else "orphaned_unconfirmed"),
            "pid": pid, "aliveAfterStop": alive}
    # [WHY 2026-10-25] Every kill path leaves a stopAttempt receipt (reason,
    # [WHY 2026-10-25] commandExitCode, aliveAfterStop, nextAction): an unconfirmed
    # [WHY 2026-10-25] kill reports stop_unconfirmed — NOT_RUN honesty, never stopped.
    attempt = {"attemptedAt": stamp(), "commandExitCode": None, "reason": "process_still_alive"}
    try:
        if os.name == "nt":
            result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=5)
            attempt["commandExitCode"] = result.returncode
            if result.returncode:
                attempt["reason"] = "stop_command_failed"
        else:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
    except subprocess.TimeoutExpired:
        attempt["reason"] = "stop_command_timeout"
    except OSError as failure:
        attempt["reason"] = "stop_command_error:" + type(failure).__name__
    time.sleep(0.5)
    alive = pid_alive(pid)
    attempt.update(aliveAfterStop=alive, nextAction=(
        "inspect_stop_diagnostics_then_independent_verify" if alive is not False else "collect_independent_verify"))
    if alive is None:
        attempt["reason"] = "process_query_unavailable"
    elif alive is False and attempt["reason"] == "process_still_alive":
        attempt["reason"] = "process_exit_observed"
    # [WHY 2026-10-25] Locked re-read before write: if the recorder finalized the
    # [WHY 2026-10-25] run between the pid check and here, its real exit/status wins —
    # [WHY 2026-10-25] stop may only annotate a still-"running" record.
    record = Path(output) / "run.json"
    with record_lock(record):
        # Recorder finalization uses this same lock. Never replace its real exit,
        # final timestamps, failures or served receipt with a stale running copy.
        current = load_run(output)
        if current["runId"] != report["runId"] or current.get("pid") != pid:
            return {"runId": report["runId"], "observation": "run_record_changed",
                    "aliveAfterStop": alive, "stopAttempt": attempt}
        if current["status"] != "running":
            return {"runId": current["runId"], "observation": "finalized",
                    "status": current["status"], "exitCode": current.get("exitCode"),
                    "stopAttempt": attempt}
        current["stopAttempt"] = attempt
        if alive is not False:
            current.setdefault("failures", []).append("stop_unconfirmed")
        else:
            current["stoppedAt"] = stamp()
            current["status"] = "stopped"
            current["processExit"] = {"confirmed": True, "observedAt": stamp(),
                                      "scope": "launched_process", "pid": pid}
            current.setdefault("failures", []).append("stopped_by_request")
        temporary = record.with_name("run.json.tmp")
        temporary.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        temporary.replace(record)
    return {"runId": report["runId"], "observation": "stop_unconfirmed" if alive is not False else "stopped",
            "pid": pid, "aliveAfterStop": alive, "stopAttempt": attempt}


def stop_owned(process):
    """One bounded stop request; a failed request never licenses another kill."""
    started = time.monotonic()
    attempt = {"attemptedAt": stamp(), "commandExitCode": None,
               "reason": "process_exit_observed"}
    alive = None
    try:
        if process.poll() is None:
            attempt["reason"] = "process_still_alive"
            try:
                if os.name == "nt":
                    result = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=5)
                    attempt["commandExitCode"] = result.returncode
                    if result.returncode:
                        attempt["reason"] = "stop_command_failed"
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            except subprocess.TimeoutExpired:
                attempt["reason"] = "stop_command_timeout"
            except OSError as failure:
                attempt["reason"] = "stop_command_error:" + type(failure).__name__
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                pass
        alive = process.poll() is None
    except OSError as failure:
        attempt["reason"] = "process_query_error:" + type(failure).__name__
    if alive is False and attempt["reason"] == "process_still_alive":
        attempt["reason"] = "process_exit_observed"
    attempt.update(aliveAfterStop=alive, exitConfirmed=alive is False,
                   elapsedMs=round((time.monotonic() - started) * 1000))
    return attempt


def claim_retry(previous, command, cwd, output, run_id):
    """Serialize linked retries using the existing run-record lock, not a new registry.

    Claims are never silently cleared. A finalized, confirmed Popen not-started
    receipt may be the next predecessor; unknown launch/execution stays fenced.
    A dead PID is a current observation, not proof of tree exit or exactly-once effects.
    """
    previous = Path(previous).resolve()
    record = previous / "run.json"
    with record_lock(record):
        prior = load_run(previous)
        if (prior.get("cwd") != str(cwd) or prior.get("commandSha256") !=
                hashlib.sha256(json.dumps(command).encode()).hexdigest()):
            raise ValueError("retry-command-identity-mismatch")
        if prior.get("retryClaim"):
            raise ValueError("retry-already-claimed")
        if prior.get("status") == "execution_unconfirmed":
            raise ValueError("retry-execution-outcome-unconfirmed")
        pid = prior.get("pid")
        launch = prior.get("launchObservation") or {}
        if launch.get("state") == "not_started":
            if (launch.get("confirmed") is not True or launch.get("reason") != "popen_file_not_found"
                    or prior.get("status") != "launch_failed"
                    or not prior.get("endedAt") or pid is not None or prior.get("exitCode") is not None):
                raise ValueError("retry-no-launch-unconfirmed")
            observation = "process_not_started_confirmed"
        else:
            if type(pid) is not int or pid <= 0 or pid == os.getpid():
                raise ValueError("retry-process-identity-missing")
            if pid_alive(pid) is not False:
                raise ValueError("retry-process-exit-unconfirmed")
            observation = "process_exit_observed"
            # A stop writer can mark stopped before the recorder finishes. Require
            # recorder death for any record lacking its final timestamp as well.
            if prior.get("status") == "running" or not prior.get("endedAt"):
                recorder = prior.get("ownerRun", {}).get("recorderPid")
                if (type(recorder) is not int or recorder <= 0 or recorder == os.getpid()
                        or pid_alive(recorder) is not False):
                    raise ValueError("retry-recorder-exit-unconfirmed")
                observation = "orphaned_process_exit_observed"
        prior["retryClaim"] = {"runId": run_id, "output": str(output), "claimedAt": stamp(),
                               "exitObservation": observation, "pid": pid,
                               "scope": "launched_process"}
        temporary = record.with_name("run.json.tmp")
        temporary.write_text(json.dumps(prior, indent=2) + "\n", encoding="utf-8")
        temporary.replace(record)
        return {"runId": prior["runId"], "output": str(previous),
                "commandSha256": prior["commandSha256"], "cwd": prior["cwd"],
                "previousStatus": prior.get("status"), "previousExitCode": prior.get("exitCode"),
                "exitObservation": observation, "scope": "launched_process"}


def evidence_context(root, name, command=None):
    """Observe an explicit local verification context; never infer authority.

    Environment values are caller-declared, hash-only metadata, supplemented by
    the actual recorder/interpreter identity. No environment dump is read.
    Legacy receipts without this opt-in context remain non-reusable.
    """
    root = Path(root).resolve()
    path = exact_file(root, name)
    if path.stat().st_size > 128 * 1024:
        raise ValueError("evidence-context-too-large")
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    keys = {"revision", "stage", "command", "environment", "expectedTests", "files"}
    if not isinstance(doc, dict) or set(doc) != keys:
        raise ValueError("invalid-evidence-context")
    if (not isinstance(doc["revision"], str) or
            doc["revision"].strip().casefold() in ("", "unknown", "not_run", "not_proven", "null") or
            doc["stage"] not in ("candidate", "installed-source") or
            type(doc["expectedTests"]) is not int or doc["expectedTests"] <= 0):
        raise ValueError("invalid-evidence-context")
    argv, env, files = doc["command"], doc["environment"], doc["files"]
    if (not isinstance(argv, list) or not argv or
            any(not isinstance(a, str) or not a for a in argv) or
            (command is not None and argv != list(command))):
        raise ValueError("evidence-command-mismatch")
    if (not isinstance(env, dict) or not env or
            any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) or
                v.strip().casefold() in ("", "unknown", "not_run", "not_proven", "null")
                for k, v in env.items())):
        raise ValueError("evidence-environment-unknown")
    if not isinstance(files, dict) or set(files) != {"sources", "tests", "inputs", "backups"}:
        raise ValueError("evidence-files-incomplete")
    observed, seen = [], set()
    for role, names in files.items():
        if not isinstance(names, list) or not names or len(names) > 64:
            raise ValueError("evidence-files-incomplete")
        for name in names:
            file = exact_file(root, name)
            if name.casefold() in seen or file.stat().st_size > 8 * 1024 * 1024:
                raise ValueError("evidence-file-duplicate-or-too-large")
            seen.add(name.casefold())
            row = bound_identity(root, [name])[0]
            observed.append(dict(row, role=role))
    executable = Path(argv[0])
    if not executable.is_absolute() or not executable.is_file() or executable.suffix.lower() not in ("", ".exe"):
        raise ValueError("evidence-executable-identity-required")
    return {"revision": doc["revision"], "stage": doc["stage"],
            "cwd": str(root), "expectedTests": doc["expectedTests"],
            "contextSha256": canonical_hash(doc), "files": observed,
            "fileStability": bound_stability(root, [row["path"] for row in observed]),
            "commandSha256": hashlib.sha256(json.dumps(argv).encode()).hexdigest(),
            "environmentSha256": canonical_hash(env),
            "runtime": {"platform": sys.platform, "python": sys.version,
                        "recorderSha256": fingerprint(Path(__file__))[2],
                        "executableSha256": fingerprint(executable)[2]}}


def preparation_file_identity(path):
    """Observe physical file identity; unavailable metadata is never independence evidence."""
    try:
        observed = path.stat()
        identity = (getattr(observed, "st_dev", None), getattr(observed, "st_ino", None))
        if any(type(value) is not int for value in identity) or identity[0] < 0 or identity[1] <= 0:
            raise ValueError("preparation-file-identity-unknown")
        return identity
    except (OSError, AttributeError):
        raise ValueError("preparation-file-identity-unknown") from None


def preparation_report(root, manifest):
    """Read-only preparation snapshot; existing owner/preimage procedure still applies."""
    result = {"status": "NOT_PREPARED", "readyForExistingApplyProcedure": False,
              "requiresCurrentOwnerAndPreimageCheck": True,
              "requiresExistingIndependentReview": True,
              "sourceWrites": 0, "newExecutions": 0, "newPasses": 0,
              "diagnostics": [], "checks": [], "postApplyChecks": [],
              "fileIdentityStatus": "UNKNOWN"}
    try:
        root = Path(root).resolve()
        path = exact_file(root, manifest)
        if path.stat().st_size > 128 * 1024:
            raise ValueError("preparation-manifest-too-large")
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        if (not isinstance(doc, dict) or not isinstance(doc.get("revision"), str) or
                not doc["revision"].strip() or not isinstance(doc.get("files"), list) or
                not 0 < len(doc["files"]) <= 64):
            raise ValueError("invalid-preparation-manifest")
        result["revision"] = doc["revision"]
        result["manifestSha256"] = canonical_hash(doc)
        originals, candidates, backups, file_identities = set(), set(), set(), set()
        for row in doc["files"]:
            names = [row["path"], row["candidatePath"], row["backupPath"]]
            if len(set(n.casefold() for n in names)) != 3:
                raise ValueError("preparation-file-identity-overlap")
            for name in names:
                identity = preparation_file_identity(exact_file(root, name))
                if identity in file_identities:
                    result["fileIdentityStatus"] = "OVERLAP"
                    raise ValueError("preparation-file-identity-overlap")
                file_identities.add(identity)
            for nameset, name in zip((originals, candidates, backups), names):
                if name in nameset:
                    raise ValueError("preparation-file-duplicate")
                nameset.add(name)
            actual = [bound_identity(root, [name])[0]["sha256"] for name in names]
            for condition, code in ((actual[0] == row["preimageSha256"], "preimage-mismatch"),
                                    (actual[2] == row["preimageSha256"], "backup-mismatch"),
                                    (actual[1] == row["candidateSha256"] == row["expectedPostimageSha256"],
                                     "candidate-mismatch")):
                if not condition:
                    result["diagnostics"].append(code)
        if originals & candidates or originals & backups or candidates & backups:
            raise ValueError("preparation-file-identity-overlap")
        result["fileIdentityStatus"] = "DISTINCT"
        for field, stage, expected_sources in (("checks", "candidate", candidates),
                                                ("postApplyChecks", "installed-source", originals)):
            checks = doc.get(field)
            if not isinstance(checks, list) or not 0 < len(checks) <= 64:
                raise ValueError("installed-checks-required" if field == "postApplyChecks" else "candidate-checks-required")
            covered, covered_backups = set(), set()
            for check in checks:
                observed = evidence_context(root, check["context"])
                if observed["revision"] != doc["revision"] or observed["stage"] != stage:
                    raise ValueError("installed-context-mismatch" if field == "postApplyChecks" else "candidate-context-mismatch")
                covered.update(r["path"] for r in observed["files"] if r["role"] == "sources")
                covered_backups.update(r["path"] for r in observed["files"] if r["role"] == "backups")
                if field == "checks" and (type(check.get("collectedTests")) is not int or
                                           check["collectedTests"] != observed["expectedTests"]):
                    result["diagnostics"].append("test-collection-mismatch")
                result[field].append({"stage": stage, "status": "NOT_RUN",
                                      "expectedTests": observed["expectedTests"],
                                      "contextSha256": canonical_hash(observed)})
            if covered != expected_sources or covered_backups != backups:
                raise ValueError("installed-context-coverage-mismatch" if field == "postApplyChecks"
                                 else "candidate-context-coverage-mismatch")
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as failure:
        result["diagnostics"].append(str(failure) if isinstance(failure, ValueError) else
                                     "preparation-input-invalid:" + type(failure).__name__)
    if not result["diagnostics"]:
        result.update(status="PREPARED", readyForExistingApplyProcedure=True)
    return result


def evidence_executed_tests(report):
    """Count one observed runner only; never synthesize a PASS or add totals across sources."""
    if report["expectedSuites"]:
        counts = report["totals"]
        return counts["tests"] - counts["skipped"] if not counts["failures"] + counts["errors"] else 0
    sources = report["testCountsBySource"]
    for key in ("python_test", "node_test"):
        source = sources[key]
        if source["status"] != "observed":
            continue
        counts = source["counts"]
        if counts["failures"] or counts.get("errors", 0) or counts.get("cancelled", 0) or source.get("unexpectedSuccesses", 0):
            return 0
        return counts["tests"] - counts["skipped"] - counts.get("todo", 0)
    return 0


def reference_report(root, output, context, receipt_sha256):
    """Reference an unchanged, same-stage finalized receipt; do not execute or write anything."""
    result = {"status": "NOT_REUSABLE", "reusableReference": False, "newExecutions": 0,
              "newPasses": 0, "additionalTests": 0, "otherStages": "NOT_RUN", "diagnostics": []}
    try:
        root, output = Path(root).resolve(), Path(output).resolve()
        if (not isinstance(receipt_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", receipt_sha256) or
                fingerprint(exact_file(output, "run.json"))[2] != receipt_sha256):
            raise ValueError("receipt-record-mismatch")
        observed = evidence_context(root, context)
        report = load_run(output)
        if (report.get("cwd") != str(root) or report.get("status") != "passed" or
                type(report.get("exitCode")) is not int or report["exitCode"] != 0 or
                type(report.get("verificationExitCode")) is not int or report["verificationExitCode"] != 0 or
                report.get("failures") != [] or report.get("processExit", {}).get("confirmed") is not True):
            raise ValueError("receipt-not-finalized-pass")
        start, end = (datetime.fromisoformat(report[k]) for k in ("startedAt", "endedAt"))
        if not start.tzinfo or not end.tzinfo or not start <= end <= datetime.now(timezone.utc):
            raise ValueError("receipt-not-finalized-pass")
        uuid.UUID(report["runId"])
        if (observed != report.get("evidenceContext") or observed != report.get("evidenceContextEnd") or
                observed["commandSha256"] != report.get("commandSha256") or
                hashlib.sha256(json.dumps(report["commandArgv"]).encode()).hexdigest() != observed["commandSha256"]):
            raise ValueError("evidence-context-mismatch")
        served = report["servedReceipt"]
        envelope = {k: v for k, v in served.items() if k != "servedSha256"}
        if (served["servedSha256"] != canonical_hash(envelope) or
                served["servedFromRunId"] != report["runId"] or served["statusAtServe"] != "passed"):
            raise ValueError("receipt-artifact-mismatch")
        expected_artifacts = {report["log"]} | {r["path"] for r in report["resultFiles"]}
        if set(served["artifactSha256"]) != expected_artifacts:
            raise ValueError("receipt-artifact-mismatch")
        for name, expected_hash in served["artifactSha256"].items():
            if bound_identity(output, [name])[0]["sha256"] != expected_hash:
                raise ValueError("receipt-artifact-mismatch")
        log = exact_file(output, report["log"]).read_text(encoding="utf-8", errors="replace")
        recalculated = dict(report["testCountsBySource"],
                            python_test=python_test_counts(report["commandArgv"], log),
                            node_test=node_test_counts(report["commandArgv"], log))
        if recalculated != report["testCountsBySource"]:
            raise ValueError("receipt-test-evidence-mismatch")
        totals = dict(tests=0, failures=0, errors=0, skipped=0)
        records = report["resultFiles"]
        if sorted(r["suite"] for r in records) != report["expectedSuites"]:
            raise ValueError("receipt-test-evidence-mismatch")
        for row in records:
            counts = junit_counts(ET.fromstring(exact_file(output, row["path"]).read_bytes()), row["suite"], strict=True)
            if counts != row["counts"] or served["artifactSha256"][row["path"]] != row["sha256"]:
                raise ValueError("receipt-test-evidence-mismatch")
            for key in totals:
                totals[key] += counts[key]
        if totals != report["totals"] or evidence_executed_tests(report) != observed["expectedTests"]:
            raise ValueError("receipt-test-evidence-mismatch")
        if fingerprint(exact_file(output, "run.json"))[2] != receipt_sha256:
            raise ValueError("receipt-record-mismatch")
        result.update(status="REFERENCED", reusableReference=True,
                      runId=report["runId"], verifiedAt=report["endedAt"],
                      stage=observed["stage"], receiptSha256=receipt_sha256)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, ET.ParseError) as failure:
        result["diagnostics"].append(str(failure) if isinstance(failure, ValueError) else
                                     "receipt-input-invalid:" + type(failure).__name__)
    return result


def receipt_report_cli(argv):
    parser = argparse.ArgumentParser(description="Read-only preparation or same-stage receipt reference; no execution")
    parser.add_argument("action", choices=("prepare", "reference"))
    parser.add_argument("--cwd", default=".")
    parser.add_argument("--manifest")
    parser.add_argument("--output")
    parser.add_argument("--evidence-context")
    parser.add_argument("--receipt-sha256")
    args = parser.parse_args(argv)
    if args.action == "prepare":
        if not args.manifest or args.output or args.evidence_context or args.receipt_sha256:
            parser.error("prepare requires only --manifest and --cwd")
        result = preparation_report(args.cwd, args.manifest)
        ok = result["readyForExistingApplyProcedure"]
    else:
        if not args.output or not args.evidence_context or not args.receipt_sha256 or args.manifest:
            parser.error("reference requires --output, --evidence-context and the original --receipt-sha256")
        result = reference_report(args.cwd, args.output, args.evidence_context, args.receipt_sha256)
        ok = result["reusableReference"]
    print(json.dumps(result))
    return 0 if ok else 2


def run(command, cwd, output, *, suites=(), xml_dir=None, timeout=1800, scope="verification",
        sources=(), contract=None, stage=None, phase=None, command_id=None, expected_node_tests=None,
        execution_phase=None, xml_names=None, retry_of=None, evidence_context_path=None):
    cwd, output = Path(cwd).resolve(), Path(output).resolve()
    if not command or not all(isinstance(arg, str) and arg for arg in command):
        raise ValueError("command must be a nonempty argument list")
    command = list(command)
    if execution_phase not in (None, "compile"):
        raise ValueError("execution-phase-must-be-compile")
    # [WHY 2026-10-25] --expect-node-tests is meaningful only for `node --test` argv;
    # [WHY 2026-10-25] rejecting other commands up front stops a count parsed from
    # [WHY 2026-10-25] the wrong runner's log from passing as an executed-test match.
    if expected_node_tests is not None:
        if type(expected_node_tests) is not int or expected_node_tests <= 0:
            raise ValueError("expected-node-tests-must-be-positive")
        if Path(command[0]).name.lower() not in ("node", "node.exe") or not any(
                arg == "--test" or arg.startswith("--test=") for arg in command[1:]):
            raise ValueError("expected-node-tests-requires-node-test")
    if (cwd / command[0]).is_file():
        command[0] = str((cwd / command[0]).resolve())
    if suites and xml_dir is None:
        raise ValueError("expected suites require xml_dir")
    binding, identities = None, None
    if contract is not None:
        if not suites or xml_dir is None or len(set(suites)) != len(suites):
            raise ValueError("bound-receipt-requires-junit-suites")
        binding, identities = bind_contract(cwd, contract, stage, phase, list(sources), command, command_id, suites)
    elif stage is not None or phase is not None or command_id is not None:
        raise ValueError("stage-phase-require-contract")
    if xml_names is not None:
        if (contract is not None or not isinstance(xml_names, dict) or set(xml_names) != set(suites)
                or any(not isinstance(name, str) or not re.fullmatch(r"TEST-[A-Za-z0-9_.-]+\.xml", name)
                       for name in xml_names.values()) or len(set(xml_names.values())) != len(xml_names)):
            raise ValueError("invalid exact suite XML filename mapping")
    observed_context = evidence_context(cwd, evidence_context_path, command) if evidence_context_path is not None else None
    output.mkdir(parents=True, exist_ok=False)
    xml_dir = Path(xml_dir).resolve() if xml_dir else None
    expected = {suite: xml_dir / (xml_names[suite] if xml_names is not None else "TEST-" + suite + ".xml") for suite in suites}
    if any(path.parent != xml_dir for path in expected.values()):
        raise ValueError("invalid suite path")
    before = {name: fingerprint(path) if path.is_file() else None for name, path in expected.items()}
    report = dict(runId=str(uuid.uuid4()), scope=scope, startedAt=stamp(), status="running",
                  executable=Path(command[0]).name, argumentCount=len(command)-1,
                  cwd=str(cwd), commandArgv=command,
                  commandSha256=hashlib.sha256(json.dumps(command).encode()).hexdigest(),
                  sourceIdentity=source_identity(sources),
                  expectedSuites=sorted(expected), exitCode=None, verificationExitCode=None,
                  # [WHY 2026-10-25] Only the launched PID is awaited; command.log is a
                  # [WHY 2026-10-25] post-exit snapshot, so descendant-held stdout cannot
                  # [WHY 2026-10-25] hang the run or mutate evidence after it is served.
                  resultFiles=[], failures=[], log="command.live.log", waitScope="launched_process")
    report["processExit"] = {"confirmed": False, "scope": "launched_process"}
    report["launchObservation"] = {"state": "unconfirmed", "confirmed": False}
    if observed_context is not None:
        report["evidenceContext"] = observed_context
    if retry_of is not None:
        report["retryOf"] = claim_retry(retry_of, command, cwd, output, report["runId"])
    if expected_node_tests is not None:
        report["nodeTestExpectation"] = {"expectedExecutedTests": expected_node_tests,
                                         "observedExecutedTests": None, "status": "pending"}
    if binding:
        report.update(contractBinding=binding, contractPath=contract, sourceIdentity=identities,
            sourceStability=bound_stability(cwd, binding["sourceFiles"] + binding["testFiles"]),
            argvSha256=report["commandSha256"], verificationPhaseOutcome="UNCONFIRMED",
            initialResultFiles=[{"suite": s, "fingerprint": before[s]} for s in sorted(before)],
            receiptIntegrity="local-hash-bound-evidence-not-authentication")
    # Owner-run manifest: which process/session launched this run, from where,
    # and which sources/tests/artifacts it declared before execution.
    report["ownerRun"] = {"runId": report["runId"], "tool": "run_verified_command",
        "recorderPid": os.getpid(), "parentPid": os.getppid(),
        "agentHost": os.environ.get("AWX_AGENT_HOST") or None,
        "cwd": str(cwd), "commandId": command_id, "contractPath": contract,
        "stageId": stage, "phase": phase, "startedAt": report["startedAt"],
        "declared": {"sources": [str(s) for s in sources],
                     "suites": sorted(expected),
                     "expectedArtifacts": ["run.json", "command.log"] +
                         sorted(path.name for path in expected.values())}}

    def persist():
        with record_lock(output / "run.json"):
            temporary = output / "run.json.tmp"
            temporary.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
            temporary.replace(output / "run.json")

    persist()
    started_ns = time.time_ns()
    if binding:
        report["commandStartedNs"] = started_ns
    process = None
    try:
        with (output / report["log"]).open("wb") as log:
            try:
                process = subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
                    start_new_session=os.name != "nt")
            except FileNotFoundError:
                # Only this bounded Popen exception proves the command never
                # started. Later record/wait errors must not reuse this proof.
                report["launchObservation"] = {"state": "not_started", "confirmed": True,
                    "reason": "popen_file_not_found", "observedAt": stamp()}
                raise
            report["launchObservation"] = {"state": "started", "confirmed": True,
                                           "pid": process.pid, "observedAt": stamp()}
            report["pid"] = process.pid
            persist()
            report["exitCode"] = process.wait(timeout=timeout)
            report["processExit"] = {"confirmed": True, "observedAt": stamp(),
                                      "scope": "launched_process", "pid": process.pid}
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as failure:
        report["status"] = "interrupted"
        report["failures"].append("command_interrupted")
        report["interruptionReason"] = "timeout" if isinstance(failure, subprocess.TimeoutExpired) else "cancel"
        if process is not None:
            report["stopAttempt"] = stop_owned(process)
            confirmed = report["stopAttempt"]["exitConfirmed"]
            report["processExit"] = {"confirmed": confirmed, "observedAt": stamp(),
                                      "scope": "launched_process", "pid": process.pid}
            report["exitCode"] = process.returncode if confirmed else None
            if not confirmed:
                report["failures"].append("stop_unconfirmed")
    except OSError as failure:
        report["status"] = "launch_failed" if process is None else "execution_unconfirmed"
        report["failures"].append(type(failure).__name__)
    finally:
        ended_ns = time.time_ns()
        report["endedAt"] = stamp()
        # A descendant may retain stdout after the launched process exits.
        # Freeze bounded bytes before parsing/hashing: never wait for tree EOF,
        # and never serve a log that inherited handles can subsequently mutate.
        live_log = output / report["log"]
        with live_log.open("rb") as captured:
            snapshot = captured.read(live_log.stat().st_size)
        (output / "command.log").write_bytes(snapshot)
        report.update(log="command.log", liveLog=live_log.name, logSnapshotAt=stamp())
        if binding:
            report["commandEndedNs"] = ended_ns
        report["elapsedMs"] = round((time.time_ns()-started_ns)/1_000_000)
        if report["status"] == "running":
            report["status"] = "passed" if report["exitCode"] == 0 else "failed"
        totals = dict(tests=0, failures=0, errors=0, skipped=0)
        for suite, path in expected.items():
            if not path.is_file():
                report["failures"].append("missing_xml:"+suite)
                continue
            current = fingerprint(path)
            if current == before[suite] or current[0] < started_ns:
                report["failures"].append("stale_xml:"+suite)
                continue
            if binding and current[0] > time.time_ns():
                report["failures"].append("future_xml:"+suite)
                continue
            if binding and current[0] > ended_ns:
                report["failures"].append("late_xml:"+suite)
                continue
            try:
                xml_data = path.read_bytes()
                if binding and (hashlib.sha256(xml_data).hexdigest() != current[2] or fingerprint(path) != current):
                    raise ValueError("xml changed while collecting")
                root = ET.fromstring(xml_data)
                counts = junit_counts(root, suite, strict=bool(binding))
                target = output / path.name
                target.write_bytes(xml_data)
                record = dict(suite=suite, path=target.name, sha256=current[2], counts=counts)
                if binding:
                    record.update(sourceModifiedNs=current[0], bytes=current[1])
                report["resultFiles"].append(record)
                for key in totals:
                    totals[key] += counts[key]
            except (ValueError, ET.ParseError):
                report["failures"].append("invalid_xml:"+suite)
        report["totals"] = totals
        # Summary collection must not erase the already observed child exit.
        try:
            python_counts = python_test_counts(command, snapshot.decode("utf-8", errors="replace"))
        except Exception as failure:
            python_counts = {"status": "invalid", "counts": None,
                             "reason": "summary_parse_error", "error": type(failure).__name__}
        report["testCountsBySource"] = {"junit_xml": {"status": "observed" if expected else "not_requested", "counts": totals},
            "node_test": node_test_counts(command, snapshot.decode("utf-8", errors="replace")),
            "python_test": python_counts}
        if python_counts["status"] == "invalid":
            report["failures"].append("python_test_counts_invalid")
        elif python_counts["status"] == "unknown" and python_counts.get("reason") in (
                "partial_summary", "unconfirmed_test_summary"):
            report["failures"].append("python_test_counts_unknown")
        if python_counts["status"] == "observed" and (python_counts["counts"]["failures"] or
                python_counts["counts"]["errors"] or python_counts.get("unexpectedSuccesses")):
            report["failures"].append("python_test_failure")
        # [WHY 2026-10-25] executed = tests - skipped - todo: a filtered or skip-heavy
        # [WHY 2026-10-25] node run must read "mismatch", and an unparseable summary
        # [WHY 2026-10-25] counts as failure — never an implicit pass.
        if expected_node_tests is not None:
            observed = report["testCountsBySource"]["node_test"]
            expectation = report["nodeTestExpectation"]
            if observed["status"] != "observed":
                expectation["status"] = observed["status"]
                report["failures"].append("node_test_counts_" + observed["status"])
            else:
                executed = observed["counts"]["tests"] - observed["counts"]["skipped"] - observed["counts"]["todo"]
                expectation["observedExecutedTests"] = executed
                expectation["status"] = "matched" if executed == expected_node_tests else "mismatch"
                if executed != expected_node_tests:
                    report["failures"].append("node_test_count_mismatch")
        if totals["failures"] or totals["errors"]:
            report["failures"].append("junit_failure")
        if execution_phase == "compile":
            report["executionPhase"] = execution_phase
            report["compilerOutcome"] = compiler_outcome(snapshot.decode("utf-8", errors="replace"), report)
            diagnostic = {"compiler_crash": "compiler_crash",
                          "environment_blocked": "compiler_environment_blocked",
                          "unconfirmed": "compiler_unconfirmed"}.get(report["compilerOutcome"])
            if diagnostic:
                report["failures"].append(diagnostic)
        if binding:
            report["logSha256"] = hashlib.sha256((output / report["log"]).read_bytes()).hexdigest()
            try:
                report["sourceIdentityEnd"] = bound_identity(cwd, binding["sourceFiles"] + binding["testFiles"])
                report["sourceStabilityEnd"] = bound_stability(cwd, binding["sourceFiles"] + binding["testFiles"])
            except (ValueError, OSError):
                report["sourceIdentityEnd"] = []
                report["sourceStabilityEnd"] = []
            if report["sourceIdentityEnd"] != report["sourceIdentity"]:
                report["failures"].append("source_identity_drift")
            if report["sourceStabilityEnd"] != report["sourceStability"]:
                report["failures"].append("source_stat_drift")
            if totals["tests"] <= totals["skipped"]:
                report["failures"].append("no_executed_tests")
            try:
                current, _ = bind_contract(cwd, contract, stage, phase, list(sources), command, command_id, suites)
                if current != binding:
                    report["failures"].append("contract_identity_drift")
            except (ValueError, OSError, KeyError):
                report["failures"].append("contract_identity_drift")
            if phase == "GREEN" and report["status"] == "passed" and not report["failures"]:
                report["verificationPhaseOutcome"] = "GREEN"
            elif (phase == "RED" and report["status"] == "failed" and report["exitCode"] > 0 and
                    report["failures"] == ["junit_failure"]):
                report["verificationPhaseOutcome"] = "RED"
        if observed_context is not None:
            try:
                report["evidenceContextEnd"] = evidence_context(cwd, evidence_context_path, command)
            except (ValueError, OSError, KeyError, TypeError):
                report["evidenceContextEnd"] = None
            if report["evidenceContextEnd"] != observed_context:
                report["failures"].append("evidence-context-drift")
            if evidence_executed_tests(report) != observed_context["expectedTests"]:
                report["failures"].append("evidence-test-count-mismatch")
        if report["status"] == "passed" and report["failures"]:
            report["status"] = "evidence_incomplete"
        report["verificationExitCode"] = (0 if report["status"] == "passed" else
            report["exitCode"] if report["exitCode"] and report["exitCode"] > 0 else 3)
        # Served receipt: the finalized artifact set this owner-run produced,
        # hash-bound back to the same runId (self-hash excluded by design).
        artifacts = {}
        try:
            artifacts[report["log"]] = hashlib.sha256(
                (output / report["log"]).read_bytes()).hexdigest()
        except (OSError, KeyError):
            pass
        for row in report["resultFiles"]:
            artifacts[row["path"]] = row["sha256"]
        envelope = {"servedFromRunId": report["runId"], "servedAt": stamp(),
                    "statusAtServe": report["status"],
                    "phaseOutcomeAtServe": report.get("verificationPhaseOutcome"),
                    "artifactSha256": artifacts}
        report["servedReceipt"] = dict(envelope, servedSha256=canonical_hash(envelope))
        persist()
    return report


FAILURE_HINTS = {
    "command-failed": "기록된 command.log(--output 디렉터리)의 실패 출력을 확인한다",
    "verification-failed": "run.json의 failures 항목이 원인 목록이다",
    "missing-path": "cwd·output·command 경로가 실제 존재하는지 확인한다",
    "contract-error": "--contract/--stage/--phase 계약 파일과 필드를 다시 확인한다",
    "xml-error": "JUnit XML 산출(--xml-dir/--suite) 경로와 생성 시각을 확인한다",
    "timeout": "--timeout 상한을 늘리거나 멈춘 하위 명령을 확인한다",
    "permission": "파일·디렉터리 쓰기 권한과 점유 프로세스를 확인한다",
    "tool-error": "--output 보고서와 입력 인자를 확인한다",
}
# 래퍼 오류 원인별 종료 코드: 기존 2는 분류 불가 기본값으로 유지(하위 호환).
EXIT_REASON_CODES = {"missing-path": 4, "contract-error": 5, "timeout": 6,
                     "xml-error": 8, "permission": 9}


def classify_failure_reason(text):
    """래퍼 예외 텍스트를 원인 코드로 분류한다 (힌트는 추측이 아니라 분류 라벨)."""
    t = str(text).lower()
    if "timeout" in t or "timed out" in t:
        return "timeout"
    if ("permission" in t or "access" in t and "denied" in t
            or "winerror 5" in t):
        return "permission"
    if "nonregular-evidence-file" in t:
        return "missing-path"
    if ("contract" in t or "binding" in t or "stage" in t or "phase" in t
            or "evidence" in t):
        return "contract-error"
    if "xml" in t or "junit" in t:
        return "xml-error"
    if ("no such file" in t or "not found" in t or "does not exist" in t
            or "winerror 2" in t or "cannot find the" in t
            or "filenotfound" in t):
        return "missing-path"
    return "tool-error"


def emit_failure(reason, detail=""):
    """실패 이유를 stderr 한 줄 JSON으로 남긴다 — stdout 계약은 바꾸지 않는다."""
    line = {"tool": "run_verified_command", "reason": reason,
            "hint": FAILURE_HINTS.get(reason, FAILURE_HINTS["tool-error"])}
    if detail:
        line["detail"] = str(detail)[:200]
    print(json.dumps(line, ensure_ascii=True), file=sys.stderr)


if __name__ == "__main__":
    # `command` is a greedy REMAINDER positional, so the action cannot be a
    # argparse positional — peel a leading run/status/stop token off argv first.
    argv = sys.argv[1:]
    if argv and argv[0] in ("prepare", "reference"):
        raise SystemExit(receipt_report_cli(argv))
    action = "run"
    if argv and argv[0] in ("run", "status", "stop"):
        action = argv.pop(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", default=".")
    parser.add_argument("--output", required=True)
    parser.add_argument("--xml-dir")
    parser.add_argument("--suite", action="append", default=[])
    parser.add_argument("--source", action="append", default=[],
                        help="File/dir whose identity is recorded as the tested source")
    parser.add_argument("--contract", help="Canonical repo-relative request-contract JSON")
    parser.add_argument("--stage", help="READY stage ID from the request contract")
    parser.add_argument("--phase", choices=("RED", "GREEN"))
    parser.add_argument("--command-id", help="Success-test commandId label bound separately from actual argv hash")
    parser.add_argument("--expect-node-tests", type=int,
                        help="Required executed Node test count; mismatch/missing summary is not success")
    parser.add_argument("--execution-phase", choices=("compile",),
                        help="Opt in to compiler diagnostics; raw child exit is preserved")
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--retry-of", help="Previous output; retry requires observed exit or confirmed no-start, and one successor claim")
    parser.add_argument("--scope", default="verification")
    parser.add_argument("--evidence-context", help="Explicit local same-stage verification context; never an approval")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        if action == "status":
            print(json.dumps(run_status(args.output)))
            raise SystemExit(0)
        if action == "stop":
            result = run_stop(args.output)
            print(json.dumps(result))
            # [WHY 2026-10-25] "stopped" must mean verified dead; any other observation
            # [WHY 2026-10-25] (unknown/orphaned/unconfirmed) exits 2 so callers never
            # [WHY 2026-10-25] treat an unproven kill as success.
            unconfirmed = result.get("observation") not in ("finalized", "stopped")
            if unconfirmed:
                emit_failure("tool-error", "aliveAfterStop")
            raise SystemExit(2 if unconfirmed else 0)
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        result = run(command, args.cwd, args.output, suites=args.suite, xml_dir=args.xml_dir,
                     timeout=args.timeout, scope=args.scope, sources=args.source,
                     contract=args.contract, stage=args.stage, phase=args.phase, command_id=args.command_id,
                     expected_node_tests=args.expect_node_tests, execution_phase=args.execution_phase,
                     retry_of=args.retry_of, evidence_context_path=args.evidence_context)
        summary = {key: result[key] for key in
                   ("runId", "status", "exitCode", "verificationExitCode", "totals", "failures")}
        if (result["testCountsBySource"]["python_test"]["status"] in ("observed", "invalid") or
                "python_test_counts_unknown" in result["failures"] or args.retry_of is not None):
            summary["testCountsBySource"] = result["testCountsBySource"]
        if "retryOf" in result:
            summary["retryOf"] = result["retryOf"]
        if args.execution_phase is not None:
            summary["compilerOutcome"] = result["compilerOutcome"]
        if args.expect_node_tests is not None:
            summary["nodeTestExpectation"] = result["nodeTestExpectation"]
            summary["testCountsBySource"] = result["testCountsBySource"]
        if args.evidence_context is not None:
            summary["receiptSha256"] = fingerprint(Path(args.output) / "run.json")[2]
        print(json.dumps(summary))
        if result["verificationExitCode"] != 0:
            reason = ("command-failed" if result["status"] == "failed"
                      else "verification-failed")
            detail = ";".join(str(f) for f in (result.get("failures") or [])) \
                     or "exit=%s" % result.get("exitCode")
            emit_failure(reason, detail)
        raise SystemExit(result["verificationExitCode"])
    except (ValueError, OSError, KeyError) as failure:
        reason = classify_failure_reason(failure)
        emit_failure(reason, str(failure))
        print(json.dumps({"status": "error", "reason": str(failure)}))
        raise SystemExit(EXIT_REASON_CODES.get(reason, 2))
