"""Audit, deduplicate, archive, and restore Antigravity Desktop Devin queue briefs.

The tool is deliberately metadata-only in its output: request text is hashed for
fingerprinting but never echoed into reports or manifests.  Archiving is a
copy-verify-remove operation and restore uses the manifest hashes in reverse.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import locale
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

SCHEMA = "post-boot-agy-queue/v1"
RETIREMENT_SCHEMA = "agy-retirement-readiness/v1"
MANIFEST_SCHEMA = "post-boot-agy-queue-archive/v1"
KST = timezone(timedelta(hours=9))

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INBOX = Path.home() / "Downloads"
DEFAULT_INTAKE = (
    Path.home()
    / "grokbot-tools"
    / "toolkit-targeter"
    / "state"
    / "agy-desktop-intake.json"
)
DEFAULT_RUNS_DIR = Path.home() / "grokbot-tools" / "devin-dispatch" / "runs"
DEFAULT_ARCHIVE_DIR = DEFAULT_INBOX / "archive" / "agydesk-queue"
DEFAULT_CUTOVER_DIR = PROJECT_ROOT / "var" / "devin-orchestrator-cutover-20261116"
MANIFEST_NAME = "agy-queue-archive-manifest.json"

BRIEF_NAME_RE = re.compile(
    r"^PASTE_DEVIN_agydesk-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}-\d+-\d{2}\.txt$"
)
RUN_DIR_NAME_RE = re.compile(r"^(?:dispatch-)?\d{8}-\d{6}_(.+)_[0-9a-f]{8}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
DOC_TASK = "AWX-DevinDocumentationRefresh"
WEEKLY_TASK = "AWX-DevinWeeklyUsage"
RETIRED_TASK = "AgyAutoTriggerTick"
REPLACEMENT_TASKS = (DOC_TASK, WEEKLY_TASK)

TERMINAL_LEDGER_FINALS = {"ran"}
EXPIRED_LEDGER_FINALS = {"expired-never-started"}
UNSAFE_VERDICT_MARKERS = ("STOP_UNCONFIRMED",)


def now_kst() -> datetime:
    return datetime.now(KST)


def iso_now() -> str:
    return now_kst().isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None, "missing"
    except (OSError, UnicodeError, ValueError) as exc:
        return None, f"invalid:{type(exc).__name__}"
    if not isinstance(value, dict):
        return None, "invalid:not-object"
    return value, None


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+", " ", text).strip()


def extract_request_identity(text: str) -> str:
    """Return the stable request-bearing portion of a brief.

    Agy intake briefs carry the user text under the Korean request heading.
    Desktop exploration briefs carry the durable instruction in Scope/Task/
    Exploration-angle metadata.  Queue numbers, turn ids, batch provenance, and
    output ledger paths are intentionally excluded because regenerated copies
    change those fields even when the underlying request is identical.
    """
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^##\s*사용자 요청 원문", line.strip()):
            body: list[str] = []
            for row in lines[index + 1 :]:
                if row.startswith("(자동 범위 판정") or re.match(
                    r"^##\s*(?:대화 맥락|공통 맥락|작업 단계|수용 조건|절대 금지)\b", row
                ):
                    break
                body.append(row)
            section = "\n".join(body).strip()
            if section:
                role = "independent-check" if re.search(r"(?im)^D1:\s*독립 검증 담당", text) else "primary"
                return "user-request\n" + role + "\n" + section

    keyed: list[str] = []
    for row in lines:
        match = re.match(r"^\s*(Scope|Task|Exploration angle)\s*:\s*(.+?)\s*$", row)
        if match:
            keyed.append(f"{match.group(1)}: {match.group(2)}")
    if keyed:
        return "exploration\n" + "\n".join(keyed)

    unstable = re.compile(
        r"^\s*(?:"
        r"#\s*PASTE_DEVIN_|"
        r"-?\s*상태\s*:\s*QUEUED\b|"
        r"owner\s*:|"
        r"출처\s*:|"
        r"Turn reference\s*:|"
        r"-\s*Project Root\s*:|"
        r"Set-Location\b|"
        r"외부 API\s*:|"
        r"EFFORT\s*:|"
        r"ledger\s*:"
        r")",
        re.IGNORECASE,
    )
    retained = [row for row in lines if not unstable.match(row)]
    return "full-brief\n" + "\n".join(retained).strip()


def request_fingerprint(text: str) -> str:
    identity = normalize_text(extract_request_identity(text))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def parse_iso_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KST)
    return parsed


def as_kst(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=KST)
    return value.astimezone(KST)


def load_intake(path: Path) -> dict[str, Any]:
    ledger, error = read_json(path)
    if error == "missing":
        return {
            "path": str(path),
            "present": False,
            "valid": False,
            "error": "missing",
            "briefs": {},
            "decisions": {},
            "pending": {},
        }
    if error:
        return {
            "path": str(path),
            "present": True,
            "valid": False,
            "error": error,
            "briefs": {},
            "decisions": {},
            "pending": {},
        }
    assert ledger is not None
    briefs = ledger.get("briefs") if isinstance(ledger.get("briefs"), dict) else {}
    decisions = ledger.get("decisions") if isinstance(ledger.get("decisions"), dict) else {}
    pending = ledger.get("pending") if isinstance(ledger.get("pending"), dict) else {}
    return {
        "path": str(path),
        "present": True,
        "valid": True,
        "schemaVersion": ledger.get("v"),
        "bootstrappedAt": ledger.get("bootstrapped_at"),
        "briefs": briefs,
        "decisions": decisions,
        "pending": pending,
    }


def run_scan_roots(runs_dir: Path) -> list[Path]:
    roots = [runs_dir]
    archive = runs_dir / "_archive"
    try:
        if archive.is_dir():
            roots.extend(sorted((row for row in archive.iterdir() if row.is_dir()), key=lambda row: row.name))
    except OSError:
        pass
    return roots


def scan_run_names(runs_dir: Path) -> list[Path]:
    rows: list[Path] = []
    for root in run_scan_roots(runs_dir):
        try:
            children = sorted((row for row in root.iterdir() if row.is_dir() and row.name != "_archive"), key=lambda row: row.name)
        except OSError:
            continue
        rows.extend(children)
    return rows


def read_small_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, UnicodeError):
        return ""


def run_dir_evidence(directory: Path) -> dict[str, Any]:
    verdict = read_small_text(directory / "verdict.txt")
    exit_code = read_small_text(directory / "exit_code.txt")
    return {
        "runDir": str(directory),
        "runDirName": directory.name,
        "verdict": verdict or None,
        "exitCode": exit_code or None,
    }


def scan_run_index(run_dirs: Iterable[Path]) -> dict[str, list[Path]]:
    index: dict[str, list[Path]] = {}
    for directory in run_dirs:
        match = RUN_DIR_NAME_RE.fullmatch(directory.name)
        if match:
            index.setdefault(match.group(1).casefold(), []).append(directory)
    return index


def match_run_dirs(run_dirs: Iterable[Path], stem: str) -> list[dict[str, Any]]:
    needle = "_" + stem.casefold() + "_"
    return [run_dir_evidence(directory) for directory in run_dirs if needle in directory.name.casefold()]


def summarize_run_state(matches: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None]:
    if not matches:
        return "not-run", None
    active = [row for row in matches if not row.get("verdict") and not row.get("exitCode")]
    if active:
        return "running", active[-1]
    unsafe = [
        row
        for row in matches
        if row.get("verdict") and any(marker in str(row["verdict"]) for marker in UNSAFE_VERDICT_MARKERS)
    ]
    if unsafe:
        return "review", unsafe[-1]
    terminal = [row for row in matches if row.get("verdict") or row.get("exitCode")]
    if terminal:
        return "terminal", terminal[-1]
    return "review", matches[-1]


def brief_files(inbox: Path) -> list[Path]:
    try:
        return sorted(
            (row for row in inbox.glob("PASTE_DEVIN_agydesk-*.txt") if row.is_file() and BRIEF_NAME_RE.fullmatch(row.name)),
            key=lambda row: row.name,
        )
    except OSError:
        return []


def choose_unexecuted_keeper(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def key(row: dict[str, Any]) -> tuple[int, int, int, float, str]:
        expired_score = 1 if row.get("ledgerFinal") in EXPIRED_LEDGER_FINALS else 0
        tracked_score = 0 if row.get("tracked") else 1
        write_score = 0 if int(row.get("ledgerWriteCount") or 0) > 0 else 1
        return (expired_score, tracked_score, write_score, float(row.get("mtimeEpoch") or 0.0), str(row.get("name")))

    return sorted(rows, key=key)[0]


def contains_row(rows: Iterable[dict[str, Any]], needle: dict[str, Any]) -> bool:
    return any(row is needle for row in rows)


def classify_rows(rows: list[dict[str, Any]]) -> None:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        row["duplicateOf"] = None
        row["archiveCandidate"] = False
        row["action"] = None
        row["reason"] = "unclassified"
        if row.get("fingerprint"):
            groups.setdefault(str(row["fingerprint"]), []).append(row)

    for group in groups.values():
        active = [row for row in group if row.get("runState") == "running"]
        terminal = [
            row
            for row in group
            if row.get("runState") == "terminal" or row.get("ledgerFinal") in TERMINAL_LEDGER_FINALS
        ]
        expired = [row for row in group if row.get("ledgerFinal") in EXPIRED_LEDGER_FINALS]
        review = [row for row in group if row.get("readError") or row.get("reparsePoint") or row.get("runState") == "review"]

        for row in review:
            row["action"] = "review"
            row["reason"] = "manual-review-required"

        if active:
            active_names = {row["name"] for row in active}
            for row in active:
                if row["action"] == "review":
                    continue
                row["action"] = "keep"
                row["reason"] = "execution-in-progress"
            for row in group:
                if row["name"] in active_names or row["action"] == "review":
                    continue
                row["action"] = "archive"
                row["archiveCandidate"] = True
                row["duplicateOf"] = active[0]["name"]
                row["reason"] = "duplicate-of-in-progress" if not contains_row(terminal, row) else "executed-terminal"
            continue

        if terminal:
            terminal_name = terminal[0]["name"]
            for row in group:
                if row["action"] == "review":
                    continue
                row["action"] = "archive"
                row["archiveCandidate"] = True
                if contains_row(terminal, row) or row.get("ledgerFinal") in TERMINAL_LEDGER_FINALS:
                    row["reason"] = "executed-terminal"
                elif contains_row(expired, row):
                    row["reason"] = "expired-after-executed-duplicate"
                    row["duplicateOf"] = terminal_name
                else:
                    row["reason"] = "duplicate-of-executed"
                    row["duplicateOf"] = terminal_name
            continue

        unexecuted = [row for row in group if row["action"] != "review"]
        if not unexecuted:
            continue
        if len(unexecuted) == 1:
            keeper = unexecuted[0]
            keeper["action"] = "keep"
            if contains_row(expired, keeper):
                keeper["reason"] = "unique-unexecuted-expired-preserved"
            else:
                keeper["reason"] = "unique-unexecuted" if keeper.get("tracked") else "unique-unexecuted-untracked"
            continue
        keeper = choose_unexecuted_keeper(unexecuted)
        for row in unexecuted:
            if row is keeper:
                row["action"] = "keep"
                row["reason"] = "duplicate-group-keeper"
            else:
                row["action"] = "archive"
                row["archiveCandidate"] = True
                row["duplicateOf"] = keeper["name"]
                row["reason"] = "duplicate-unexecuted"

    for row in rows:
        if row["action"] is None:
            row["action"] = "review"
            row["reason"] = "unclassified"


def audit_queue(inbox: Path, intake_path: Path, runs_dir: Path) -> dict[str, Any]:
    inbox = Path(inbox)
    intake = load_intake(Path(intake_path))
    run_dirs = scan_run_names(Path(runs_dir))
    run_index = scan_run_index(run_dirs)
    rows: list[dict[str, Any]] = []
    errors: list[str] = []

    if not inbox.is_dir():
        errors.append("inbox-missing")

    for path in brief_files(inbox):
        row: dict[str, Any] = {
            "name": path.name,
            "path": str(path),
            "bytes": None,
            "mtimeEpoch": None,
            "sha256": None,
            "fingerprint": None,
            "tracked": path.name in intake["briefs"],
            "ledgerFinal": None,
            "ledgerPublished": None,
            "ledgerWriteCount": 0,
            "ledgerKey": None,
            "runState": "not-run",
            "runEvidence": None,
        }
        ledger_row = intake["briefs"].get(path.name) or {}
        if isinstance(ledger_row, dict):
            row["ledgerFinal"] = ledger_row.get("final")
            row["ledgerPublished"] = ledger_row.get("published")
            ledger_writes = ledger_row.get("write")
            row["ledgerWriteCount"] = len(ledger_writes) if isinstance(ledger_writes, list) else 0
            row["ledgerKey"] = ledger_row.get("key")
        try:
            row["reparsePoint"] = path.is_symlink()
            stat = path.lstat() if row["reparsePoint"] else path.stat()
            row["bytes"] = stat.st_size
            row["mtimeEpoch"] = stat.st_mtime
            if not row["reparsePoint"]:
                data = path.read_bytes()
                row["sha256"] = sha256_bytes(data)
                text = data.decode("utf-8-sig", "replace")
                row["fingerprint"] = request_fingerprint(text)
        except OSError as exc:
            row["readError"] = type(exc).__name__
        matches = [run_dir_evidence(directory) for directory in run_index.get(path.stem.casefold(), [])]
        state, evidence = summarize_run_state(matches)
        row["runState"] = state
        row["runEvidence"] = evidence
        rows.append(row)

    classify_rows(rows)

    counts = {
        "total": len(rows),
        "tracked": sum(1 for row in rows if row.get("tracked")),
        "untracked": sum(1 for row in rows if not row.get("tracked")),
        "terminal": sum(1 for row in rows if row.get("runState") == "terminal" or row.get("ledgerFinal") in TERMINAL_LEDGER_FINALS),
        "running": sum(1 for row in rows if row.get("runState") == "running"),
        "expiredNeverStarted": sum(1 for row in rows if row.get("ledgerFinal") in EXPIRED_LEDGER_FINALS),
        "uniqueUnexecutedKept": sum(1 for row in rows if row.get("action") == "keep" and not row.get("duplicateOf")),
        "duplicates": sum(1 for row in rows if row.get("duplicateOf")),
        "archiveCandidates": sum(1 for row in rows if row.get("archiveCandidate")),
        "review": sum(1 for row in rows if row.get("action") == "review"),
    }

    inbox_names = {row["name"] for row in rows}
    published_missing = sorted(
        name
        for name, ledger_row in intake["briefs"].items()
        if isinstance(ledger_row, dict) and ledger_row.get("published") and name not in inbox_names
    )
    archive_rows = [row for row in rows if row.get("archiveCandidate")]
    affected_decisions = sorted({str(row.get("ledgerKey")) for row in archive_rows if row.get("ledgerKey")})
    intake_summary = {
        "path": intake["path"],
        "present": intake["present"],
        "valid": intake["valid"],
        "error": intake.get("error"),
        "schemaVersion": intake.get("schemaVersion"),
        "bootstrappedAt": intake.get("bootstrappedAt"),
        "briefRows": len(intake["briefs"]),
        "decisionRows": len(intake["decisions"]),
        "pendingRows": len(intake["pending"]),
        "publishedRows": sum(1 for row in intake["briefs"].values() if isinstance(row, dict) and row.get("published")),
        "finalRows": sum(1 for row in intake["briefs"].values() if isinstance(row, dict) and row.get("final")),
        "trackedInbox": counts["tracked"],
        "untrackedInbox": counts["untracked"],
        "trackedArchiveCandidates": sum(1 for row in archive_rows if row.get("tracked")),
        "untrackedArchiveCandidates": sum(1 for row in archive_rows if not row.get("tracked")),
        "affectedDecisionCount": len(affected_decisions),
        "publishedMissingFromInbox": len(published_missing),
    }

    return {
        "inbox": {
            "path": str(inbox),
            "present": inbox.is_dir(),
            "fileCount": len(rows),
            "totalBytes": sum(int(row.get("bytes") or 0) for row in rows),
        },
        "intake": intake_summary,
        "runsDir": {"path": str(runs_dir), "scannedRunDirs": len(run_dirs)},
        "counts": counts,
        "files": rows,
        "errors": errors,
    }


def parse_task_listing(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    aliases = {
        "taskName": ("TaskName", "작업 이름"),
        "status": ("Status", "상태"),
        "lastResult": ("Last Result", "마지막 결과"),
        "scheduledTaskState": ("Scheduled Task State", "예약된 작업 상태"),
        "lastRunTime": ("Last Run Time", "마지막 실행 시간"),
        "nextRunTime": ("Next Run Time", "다음 실행 시간"),
    }
    for key, labels in aliases.items():
        for label in labels:
            match = re.search(rf"(?im)^\s*{re.escape(label)}:\s*(.+?)\s*$", text)
            if match:
                fields[key] = match.group(1)
                break
    return fields


def decode_console_output(data: bytes | str) -> str:
    if isinstance(data, str):
        return data
    encodings: list[str] = []
    for encoding in (locale.getpreferredencoding(False), "cp949", "utf-8"):
        if encoding and encoding.casefold() not in [row.casefold() for row in encodings]:
            encodings.append(encoding)
    best = ""
    best_score = -10**9
    markers = ("TaskName", "작업 이름", "Status", "상태", "Scheduled Task State", "예약된 작업 상태")
    for encoding in encodings:
        try:
            decoded = data.decode(encoding, "replace")
        except LookupError:
            continue
        score = sum(4 for marker in markers if marker in decoded) - decoded.count("\ufffd")
        if score > best_score:
            best = decoded
            best_score = score
    return best


def default_task_runner(argv: list[str]) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        argv,
        capture_output=True,
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return subprocess.CompletedProcess(
        argv,
        completed.returncode,
        decode_console_output(completed.stdout),
        decode_console_output(completed.stderr),
    )


def query_scheduled_task(name: str, runner: Callable[[list[str]], Any] | None = None) -> dict[str, Any]:
    runner = runner or default_task_runner
    argv = ["schtasks", "/Query", "/TN", name, "/V", "/FO", "LIST"]
    try:
        completed = runner(argv)
    except (OSError, subprocess.SubprocessError, TypeError) as exc:
        return {"name": name, "queried": False, "present": False, "error": type(exc).__name__}
    stdout = str(getattr(completed, "stdout", "") or "")
    stderr = str(getattr(completed, "stderr", "") or "")
    code = int(getattr(completed, "returncode", 1) or 0)
    if code != 0:
        missing = "cannot find" in (stdout + stderr).casefold() or "찾을 수 없" in stdout + stderr
        return {
            "name": name,
            "queried": True,
            "present": not missing,
            "exitCode": code,
            "error": "not-found" if missing else "query-failed",
        }
    fields = parse_task_listing(stdout)
    state = fields.get("scheduledTaskState", "")
    state_compact = re.sub(r"\s+", "", state).casefold()
    last_result = fields.get("lastResult", "")
    enabled = state_compact in {"enabled", "사용", "사용함"}
    try:
        last_result_ok = int(last_result) == 0
    except (TypeError, ValueError):
        last_result_ok = False
    return {
        "name": name,
        "queried": True,
        "present": True,
        "exitCode": code,
        **fields,
        "enabled": enabled,
        "lastResultOk": last_result_ok,
    }


def validate_documentation_receipt(path: Path, now: datetime) -> dict[str, Any]:
    now = as_kst(now)
    receipt, error = read_json(path)
    reasons: list[str] = []
    details: dict[str, Any] = {"path": str(path), "present": error != "missing", "valid": False}
    if error:
        details["error"] = error
        details["reasons"] = ["receipt-" + error]
        return details
    assert receipt is not None
    started = parse_iso_datetime(receipt.get("startedAtKst"))
    if receipt.get("schemaVersion") != 1:
        reasons.append("schemaVersion")
    if receipt.get("source") != "windows-task":
        reasons.append("source")
    if receipt.get("mode") != "--windows":
        reasons.append("mode")
    if started is None:
        reasons.append("startedAtKst-parse")
    else:
        age = (now - started.astimezone(KST)).total_seconds()
        details["ageMinutes"] = round(age / 60, 3)
        if age < -300 or age > 90 * 60:
            reasons.append("stale-or-future")
        slot = parse_iso_datetime(receipt.get("slot"))
        if slot is None:
            reasons.append("slot-parse")
        elif abs((started.astimezone(KST) - slot.astimezone(KST)).total_seconds()) > 60:
            reasons.append("slot-mismatch")
    for key in ("workerSha256", "resultSha256", "guideSha256"):
        if not HEX64_RE.fullmatch(str(receipt.get(key) or "")):
            reasons.append(key)
    if not isinstance(receipt.get("candidateCount"), int) or receipt.get("candidateCount", 0) < 1:
        reasons.append("candidateCount")
    for key in ("agentChecks", "displayChecks", "g2SourceChecks"):
        value = receipt.get(key)
        if not isinstance(value, list) or not value or not all(item is True for item in value):
            reasons.append(key)
    details.update(
        {
            "valid": not reasons,
            "reasons": reasons,
            "startedAtKst": receipt.get("startedAtKst"),
            "slot": receipt.get("slot"),
            "candidateCount": receipt.get("candidateCount"),
            "source": receipt.get("source"),
        }
    )
    return details


def validate_weekly_receipt(cutover_dir: Path, now: datetime) -> dict[str, Any]:
    now = as_kst(now)
    try:
        found = list(cutover_dir.glob("weekly-usage-*.json"))
    except OSError:
        found = []
    dated: list[tuple[tuple[int, int, int], str, Path]] = []
    for path in found:
        match = re.fullmatch(r"weekly-usage-(\d{4})-(\d{2})-(\d{2})\.json", path.name)
        if match:
            dated.append(((int(match.group(1)), int(match.group(2)), int(match.group(3))), path.name, path))
    if dated:
        candidates = [row[2] for row in sorted(dated, reverse=True)]
    else:
        candidates = sorted(found, key=lambda row: (row.stat().st_mtime, row.name), reverse=True)
    details: dict[str, Any] = {"path": str(candidates[0]) if candidates else None, "present": bool(candidates), "valid": False}
    if not candidates:
        details["reasons"] = ["receipt-missing"]
        return details
    path = candidates[0]
    receipt, error = read_json(path)
    if error:
        details["error"] = error
        details["reasons"] = ["receipt-" + error]
        return details
    assert receipt is not None
    reasons: list[str] = []
    ended = parse_iso_datetime(receipt.get("windowEndKst"))
    if receipt.get("schemaVersion") != 1:
        reasons.append("schemaVersion")
    if receipt.get("scope") != "retained local auto-route entries by original route time":
        reasons.append("scope")
    if ended is None:
        reasons.append("windowEndKst-parse")
    else:
        age = (now - ended.astimezone(KST)).total_seconds()
        details["ageDays"] = round(age / 86400, 3)
        if age < -3600 or age > 8 * 86400:
            reasons.append("stale-or-future")
    routes = receipt.get("routes")
    if not isinstance(routes, dict) or not {"codexRoute", "devinRoute"}.issubset(routes):
        reasons.append("routes")
    else:
        for lane in ("codexRoute", "devinRoute"):
            row = routes.get(lane)
            if not isinstance(row, dict) or any(
                not isinstance(row.get(key), int) or row.get(key, -1) < 0
                for key in ("records", "passWithReceipt", "nonterminalLedgerStatus", "otherStatus")
            ):
                reasons.append(lane)
            elif row["records"] != row["passWithReceipt"] + row["nonterminalLedgerStatus"] + row["otherStatus"]:
                reasons.append(lane + "-count-mismatch")
    documentation = receipt.get("documentation")
    if not isinstance(documentation, dict) or documentation.get("source") != "windows-task":
        reasons.append("documentation")
    details.update(
        {
            "valid": not reasons,
            "reasons": reasons,
            "windowEndKst": receipt.get("windowEndKst"),
            "routeRecords": {
                lane: routes.get(lane, {}).get("records") if isinstance(routes, dict) and isinstance(routes.get(lane), dict) else None
                for lane in ("codexRoute", "devinRoute")
            },
        }
    )
    return details


def verify_retirement_readiness(
    cutover_dir: Path,
    *,
    now: datetime | None = None,
    task_runner: Callable[[list[str]], Any] | None = None,
    query_tasks: bool = True,
) -> dict[str, Any]:
    now = as_kst(now or now_kst())
    cutover_dir = Path(cutover_dir)
    docs = validate_documentation_receipt(cutover_dir / "scheduled-receipt.json", now)
    weekly = validate_weekly_receipt(cutover_dir, now)
    tasks: dict[str, Any] = {}
    reasons: list[str] = []

    if query_tasks:
        for name in REPLACEMENT_TASKS + (RETIRED_TASK,):
            tasks[name] = query_scheduled_task(name, runner=task_runner)
    else:
        for name in REPLACEMENT_TASKS + (RETIRED_TASK,):
            tasks[name] = {"name": name, "queried": False, "present": None, "error": "query-skipped"}

    if not docs.get("valid"):
        reasons.append("documentation-receipt-unverified")
    if not weekly.get("valid"):
        reasons.append("weekly-usage-receipt-unverified")
    replacement_tasks_ok = True
    for name in REPLACEMENT_TASKS:
        row = tasks[name]
        if not row.get("queried") or not row.get("present") or not row.get("enabled") or not row.get("lastResultOk"):
            replacement_tasks_ok = False
            reasons.append(name + "-unverified")
    retired_row = tasks[RETIRED_TASK]
    retired_state = re.sub(r"\s+", "", str(retired_row.get("scheduledTaskState") or "")).casefold()
    already_retired = retired_state in {"disabled", "사용안함"} or (
        retired_row.get("queried") and not retired_row.get("present")
    )

    ready = bool(docs.get("valid") and weekly.get("valid") and replacement_tasks_ok)
    return {
        "schemaVersion": RETIREMENT_SCHEMA,
        "checkedAtKst": now.astimezone(KST).isoformat(timespec="seconds"),
        "ready": ready,
        "alreadyRetired": bool(already_retired),
        "retiredTaskState": retired_row.get("scheduledTaskState") or retired_row.get("error") or "unknown",
        "receipts": {"documentation": docs, "weeklyUsage": weekly},
        "scheduledTasks": tasks,
        "reasons": reasons,
    }


def load_manifest(path: Path) -> dict[str, Any]:
    manifest, error = read_json(path)
    if manifest is None or manifest.get("schemaVersion") != MANIFEST_SCHEMA or not isinstance(manifest.get("entries"), list):
        return {"schemaVersion": MANIFEST_SCHEMA, "entries": [], "loadError": error}
    return manifest


def save_manifest(path: Path, manifest: dict[str, Any]) -> None:
    clean = {key: value for key, value in manifest.items() if key != "loadError"}
    atomic_write_json(path, clean)


def unique_archive_destination(archive_dir: Path, name: str) -> Path:
    first = archive_dir / name
    if not first.exists():
        return first
    stem = first.stem
    suffix = first.suffix
    for index in range(2, 1000):
        candidate = archive_dir / f"{stem}.archived-{index:03d}{suffix}"
        if not candidate.exists():
            return candidate
    raise ValueError("archive-destination-exhausted")


def copy_verified(source: Path, destination: Path, expected_sha256: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, destination.open("xb") as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
    if sha256_file(destination).casefold() != expected_sha256.casefold():
        try:
            destination.unlink()
        finally:
            raise ValueError("copy-hash-mismatch")


def archive_queue_files(
    audit: dict[str, Any],
    *,
    archive_dir: Path,
    manifest_path: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    archive_dir = Path(archive_dir)
    manifest_path = Path(manifest_path) if manifest_path else archive_dir / MANIFEST_NAME
    candidates = [row for row in audit.get("files", []) if row.get("archiveCandidate")]
    planned = [
        {
            "name": row["name"],
            "bytes": row.get("bytes"),
            "sha256": row.get("sha256"),
            "reason": row.get("reason"),
            "duplicateOf": row.get("duplicateOf"),
        }
        for row in candidates
    ]
    result: dict[str, Any] = {
        "mode": "archive",
        "dryRun": bool(dry_run),
        "mutated": False,
        "archiveDir": str(archive_dir),
        "manifestPath": str(manifest_path),
        "plannedCount": len(planned),
        "plannedBytes": sum(int(row.get("bytes") or 0) for row in planned),
        "planned": planned,
        "archived": [],
        "skipped": [],
        "archivedCount": 0,
        "skippedCount": 0,
    }
    if dry_run or not candidates:
        return result

    manifest = load_manifest(manifest_path)
    manifest.setdefault("inboxPath", str((audit.get("inbox") or {}).get("path") or ""))
    entries = manifest.setdefault("entries", [])
    for row in candidates:
        source = Path(str(row["path"]))
        entry: dict[str, Any] = {
            "id": uuid.uuid4().hex,
            "originalName": row["name"],
            "originalPath": str(source),
            "sha256": row.get("sha256"),
            "bytes": row.get("bytes"),
            "fingerprint": row.get("fingerprint"),
            "reason": row.get("reason"),
            "duplicateOf": row.get("duplicateOf"),
        }
        try:
            if not source.is_file() or source.is_symlink():
                raise ValueError("source-missing-or-reparse")
            if sha256_file(source).casefold() != str(row.get("sha256")).casefold():
                raise ValueError("preimage-changed")
            destination = unique_archive_destination(archive_dir, source.name)
            copy_verified(source, destination, str(row.get("sha256")))
            source.unlink()
            entry.update(
                {
                    "archivePath": str(destination),
                    "archiveName": destination.name,
                    "archivedAtKst": iso_now(),
                    "restored": False,
                }
            )
            entries.append(entry)
            result["archived"].append({key: entry[key] for key in ("originalName", "archiveName", "sha256", "reason")})
        except (OSError, ValueError) as exc:
            result["skipped"].append({"name": row["name"], "reason": str(exc)})
    if result["archived"]:
        save_manifest(manifest_path, manifest)
        result["mutated"] = True
    result["archivedCount"] = len(result["archived"])
    result["skippedCount"] = len(result["skipped"])
    return result


def restore_archived_files(
    *,
    manifest_path: Path,
    dry_run: bool = False,
    names: Iterable[str] | None = None,
    inbox: Path | None = None,
) -> dict[str, Any]:
    manifest_path = Path(manifest_path)
    selected = set(names or [])
    manifest, error = read_json(manifest_path)
    result: dict[str, Any] = {
        "mode": "restore",
        "dryRun": bool(dry_run),
        "mutated": False,
        "manifestPath": str(manifest_path),
        "restored": [],
        "skipped": [],
        "planned": [],
    }
    if error or not manifest or manifest.get("schemaVersion") != MANIFEST_SCHEMA or not isinstance(manifest.get("entries"), list):
        result["error"] = "manifest-missing-or-invalid"
        return result

    inbox_root_value = inbox or manifest.get("inboxPath")
    inbox_root = None
    if inbox_root_value:
        try:
            inbox_root = Path(str(inbox_root_value)).resolve()
        except OSError:
            inbox_root = None

    for entry in manifest["entries"]:
        if not isinstance(entry, dict) or entry.get("restored"):
            continue
        if selected and entry.get("originalName") not in selected and entry.get("archiveName") not in selected:
            continue
        archive_path = Path(str(entry.get("archivePath") or ""))
        destination = Path(str(entry.get("originalPath") or ""))
        plan = {
            "originalName": entry.get("originalName"),
            "archiveName": entry.get("archiveName"),
            "destination": str(destination),
            "sha256": entry.get("sha256"),
        }
        result["planned"].append(plan)
        if dry_run:
            continue
        try:
            if not archive_path.is_file():
                raise ValueError("archive-copy-missing")
            expected = str(entry.get("sha256") or "")
            if not HEX64_RE.fullmatch(expected):
                raise ValueError("manifest-hash-invalid")
            if sha256_file(archive_path).casefold() != expected.casefold():
                raise ValueError("archive-hash-mismatch")
            original_name = str(entry.get("originalName") or "")
            if not original_name or destination.name != original_name:
                raise ValueError("destination-name-mismatch")
            if inbox_root is not None:
                try:
                    destination.resolve().relative_to(inbox_root)
                except (OSError, ValueError) as exc:
                    raise ValueError("destination-outside-inbox") from exc
            if destination.exists():
                raise ValueError("destination-exists")
            copy_verified(archive_path, destination, expected)
            archive_path.unlink()
            entry["restored"] = True
            entry["restoredAtKst"] = iso_now()
            result["restored"].append(plan)
        except (OSError, ValueError) as exc:
            result["skipped"].append({"name": entry.get("originalName"), "reason": str(exc)})
    if result["restored"] and not dry_run:
        atomic_write_json(manifest_path, manifest)
        result["mutated"] = True
    result["plannedCount"] = len(result["planned"])
    result["restoredCount"] = len(result["restored"])
    result["skippedCount"] = len(result["skipped"])
    return result


def base_report(mode: str) -> dict[str, Any]:
    return {"schemaVersion": SCHEMA, "mode": mode, "generatedAtKst": iso_now()}


def emit(payload: dict[str, Any], compact: bool = False) -> None:
    print(json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":") if compact else None, indent=None if compact else 2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--audit", action="store_true", help="audit inbox, intake ledger, run evidence, and retirement readiness")
    mode.add_argument("--archive", action="store_true", help="archive rows classified as safe clutter")
    mode.add_argument("--restore", action="store_true", help="restore archived briefs from the manifest")
    parser.add_argument("--dry-run", action="store_true", help="plan only; never mutate inbox/archive/manifest")
    parser.add_argument("--inbox", default=str(DEFAULT_INBOX), help="Downloads-style dispatcher inbox")
    parser.add_argument("--intake", default=str(DEFAULT_INTAKE), help="agy-desktop-intake.json path")
    parser.add_argument("--runs-dir", default=str(DEFAULT_RUNS_DIR), help="devin-dispatch runs directory")
    parser.add_argument("--archive-dir", default=str(DEFAULT_ARCHIVE_DIR), help="archive output directory")
    parser.add_argument("--manifest", default=None, help="archive manifest path (default: <archive-dir>/agy-queue-archive-manifest.json)")
    parser.add_argument("--cutover-dir", default=str(DEFAULT_CUTOVER_DIR), help="orchestrator cutover receipt directory")
    parser.add_argument("--name", action="append", default=[], help="restore only this original/archive filename; repeatable")
    parser.add_argument("--no-task-query", action="store_true", help="skip schtasks queries (readiness is then unverified)")
    parser.add_argument("--compact", action="store_true", help="print one-line JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    retirement = verify_retirement_readiness(
        Path(args.cutover_dir),
        task_runner=None,
        query_tasks=not args.no_task_query,
    )

    if args.restore:
        manifest = Path(args.manifest) if args.manifest else Path(args.archive_dir) / MANIFEST_NAME
        restore = restore_archived_files(manifest_path=manifest, dry_run=args.dry_run, names=args.name, inbox=Path(args.inbox))
        report = base_report("restore")
        report.update({"retirement": retirement, "restore": restore})
        emit(report, compact=args.compact)
        return 2 if restore.get("error") else 0

    audit = audit_queue(Path(args.inbox), Path(args.intake), Path(args.runs_dir))
    mode = "archive" if args.archive else "audit"
    report = base_report(mode)
    report.update({"retirement": retirement, "queue": audit})
    if args.archive:
        report["archive"] = archive_queue_files(
            audit,
            archive_dir=Path(args.archive_dir),
            manifest_path=Path(args.manifest) if args.manifest else None,
            dry_run=args.dry_run,
        )
    emit(report, compact=args.compact)
    return 2 if "inbox-missing" in audit.get("errors", []) else 0


if __name__ == "__main__":
    sys.exit(main())
