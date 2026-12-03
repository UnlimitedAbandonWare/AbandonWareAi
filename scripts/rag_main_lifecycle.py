#!/usr/bin/env python3
"""Unified main RAG lifecycle engine for the managed 18180 runtime.

The command line intentionally composes the existing owners instead of
reimplementing them: run/g2-runtime/manage.py owns runtime state transitions,
chat_patch_verify_cycle.py owns source-to-verified-release deployment,
safe_service_port_ctl.py owns listener identity, and rag_lifecycle_concurrency
owns caller classification, lifecycle exclusion, conflict fencing, and the
manual-stop SSOT.

Exit codes: 0 success/status collected | 1 unexpected error | 2 deferred or
verification failed | 3 explicit refusal (manual stop, foreign port, auth
boundary, or authority denial) | 4 lifecycle lock busy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import chat_patch_verify_cycle as cycle
import rag_lifecycle_concurrency as concurrency

SCHEMA = "awx.rag-main-lifecycle.v1"
MAIN_PORTS = (18180, 18181, 18182)
MANAGE_PY = Path("run") / "g2-runtime" / "manage.py"
RUNTIME_DIR = Path("run") / "g2-runtime"
LAUNCHER_DIR = Path("var") / "rag-launcher"
SAFE_PORT_CTL = Path("scripts") / "safe_service_port_ctl.py"
PATCH_CYCLE = Path("scripts") / "chat_patch_verify_cycle.py"
KEYS_PS1 = Path("scripts") / "use_project_keys.ps1"
H2_DB = Path("var") / "meta-display-db" / "lmsdb.mv.db"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
SECRET_KEY_WORDS = ("secret", "token", "password", "passwd", "apikey", "api_key", "api-key", "authorization")
FATAL_RETRY_RE = re.compile(
    r"(?:^|[^0-9])(401|403|429)(?:[^0-9]|$)|foreign|compile|build-failed|focused-tests|"
    r"authority-denied|access-boundary|manual-stop|source-changed|active-writer|port-auth|"
    r"script-missing|invalid-test-selector|permission",
    re.I,
)
TRANSIENT_RE = re.compile(
    r"runtime-start-timeout|application-start-failed|runtime-surface-failed|candidate|"
    r"health-not-up|connection|timed?out|reset|refused|unavailable|URLError|TimeoutExpired",
    re.I,
)

Runner = Callable[[list[Any], int, Path], dict[str, Any]]
Http = Callable[..., tuple[int | None, str, str, str | None]]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_body(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text or "")
        return value if isinstance(value, dict) else {}
    except ValueError:
        pass
    for line in reversed((text or "").splitlines()):
        stripped = line.strip()
        if stripped.startswith("{"):
            try:
                value = json.loads(stripped)
                return value if isinstance(value, dict) else {}
            except ValueError:
                continue
    return {}


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def redact_text(value: Any, limit: int = 500) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+", "Bearer <redacted>", text)
    text = re.sub(
        r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password|passwd|client[_-]?secret)"
        r"(\s*[:=]\s*)[^\s,;]+",
        r"\1\2<redacted>",
        text,
    )
    text = re.sub(
        r"(?i)\b((?:sk|xai|gsk|pcsk)[-_][A-Za-z0-9][A-Za-z0-9_-]{6,}|AIza[0-9A-Za-z_-]{20,}|"
        r"(?:xox[baprs]-|ghp_|github_pat_)[A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,})\b",
        "<redacted>",
        text,
    )
    text = text.replace("\x00", "\\x00")
    return text[:limit] + "...<truncated>" if len(text) > limit else text


def sanitize(value: Any, depth: int = 0) -> Any:
    if depth > 7:
        return "<truncated>"
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            key_text = redact_text(key, 120)
            lowered = key_text.lower()
            if lowered == "commandline" or any(word in lowered for word in SECRET_KEY_WORDS):
                out[key_text] = "<redacted>" if item not in (None, "") else item
            else:
                out[key_text] = sanitize(item, depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [sanitize(item, depth + 1) for item in list(value)[:80]]
    if isinstance(value, Path):
        return redact_text(str(value), 240)
    if isinstance(value, str):
        return redact_text(value, 500)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(value, 240)


def run_proc(argv: list[Any], timeout: int, cwd: Path) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [str(part) for part in argv],
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return {"exit": proc.returncode, "stdout": proc.stdout or "", "stderr": proc.stderr or ""}
    except subprocess.TimeoutExpired as exc:
        return {"exit": -1, "stdout": exc.stdout or "", "stderr": "TimeoutExpired"}
    except OSError as exc:
        return {"exit": -1, "stdout": "", "stderr": type(exc).__name__}


def child_result(root: Path, argv: list[Any], timeout: int, runner: Runner | None, label: str) -> dict[str, Any]:
    run = runner or run_proc
    result = run([str(part) for part in argv], timeout, root)
    stdout = result.get("stdout") or ""
    stderr = result.get("stderr") or ""
    return {
        "label": label,
        "exit": result.get("exit"),
        "json": json_body(stdout),
        "stdoutExcerpt": redact_text(stdout[-1200:], 500),
        "stderrExcerpt": redact_text(stderr[-1200:], 500),
    }


def manage_json(root: Path, *args: str, timeout: int = 90, runner: Runner | None = None) -> dict[str, Any]:
    return child_result(root, [sys.executable, "-B", root / MANAGE_PY, *args], timeout, runner, "manage.py " + " ".join(args))


def safe_port_inspect(root: Path, port: int, runner: Runner | None = None) -> dict[str, Any]:
    result = child_result(
        root,
        [sys.executable, "-B", root / SAFE_PORT_CTL, "inspect", "--port", str(port), "--json"],
        30,
        runner,
        "safe_service_port_ctl inspect %d" % port,
    )
    return result


def ps_json_command(root: Path, command: str, timeout: int, runner: Runner | None, label: str) -> dict[str, Any]:
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return child_result(root, [shell, "-NoProfile", "-NonInteractive", "-Command", command], timeout, runner, label)


def single_quote_ps(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def json_rows(result: dict[str, Any], identity_keys: tuple[str, ...]) -> list[dict[str, Any]]:
    body = result.get("json") or {}
    if isinstance(body, dict) and any(key in body for key in identity_keys):
        return [body]
    text = result.get("stdoutExcerpt") or ""
    try:
        parsed = json.loads(text) if text.strip().startswith(("[", "{")) else []
    except ValueError:
        parsed = []
    if isinstance(parsed, dict):
        return [parsed]
    return [row for row in parsed if isinstance(row, dict)] if isinstance(parsed, list) else []


def listener_summary(root: Path, port: int, runner: Runner | None = None) -> dict[str, Any]:
    command = (
        "$ErrorActionPreference='SilentlyContinue'; "
        f"$pids=@(Get-NetTCPConnection -State Listen -LocalPort {int(port)} | Select-Object -ExpandProperty OwningProcess -Unique); "
        "$rows=@(); foreach($ownerPid in $pids){ "
        "$p=Get-CimInstance Win32_Process -Filter ('ProcessId=' + [int]$ownerPid); "
        "$rows += [pscustomobject]@{pid=[int]$ownerPid;name=[string]$p.Name;present=[bool]$p} }; "
        "if($rows.Count -eq 0){'[]'}else{ConvertTo-Json -Compress -InputObject $rows}"
    )
    result = ps_json_command(root, command, 15, runner, "listener-summary %d" % port)
    return {"port": port, "rows": json_rows(result, ("pid",)), "exit": result["exit"]}


def established_counts(root: Path, runner: Runner | None = None) -> dict[str, Any]:
    ports = ",".join(str(port) for port in MAIN_PORTS)
    command = (
        "$ErrorActionPreference='SilentlyContinue'; "
        f"$rows=@(Get-NetTCPConnection -State Established | Where-Object {{ $_.LocalPort -in @({ports}) }} | "
        "Group-Object LocalPort | ForEach-Object { [pscustomobject]@{port=[int]$_.Name;count=$_.Count} }); "
        "if($rows.Count -eq 0){'[]'}else{ConvertTo-Json -Compress -InputObject $rows}"
    )
    result = ps_json_command(root, command, 15, runner, "established-counts")
    rows = json_rows(result, ("port",))
    by_port = {str(port): 0 for port in MAIN_PORTS}
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and str(row.get("port")) in by_port:
                by_port[str(row.get("port"))] = int(row.get("count") or 0)
    return {"available": result.get("exit") == 0, "byPort": by_port, "total": sum(by_port.values())}


class EventLog:
    def __init__(self, root: Path, log_dir: Path | None, command: str, caller: dict[str, Any]):
        self.root = root
        self.log_dir = Path(log_dir).resolve() if log_dir else (root / LAUNCHER_DIR).resolve()
        self.command = command
        self.run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        self.path = self.log_dir / "rag-main-lifecycle.jsonl"
        self.caller = concurrency._public_caller(caller)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.event("begin")

    def event(self, name: str, **fields: Any) -> None:
        row = {
            "schema": SCHEMA,
            "timeUtc": utc_now(),
            "runId": self.run_id,
            "command": self.command,
            "event": name,
            "caller": self.caller,
            **sanitize(fields),
        }
        try:
            with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(row, ensure_ascii=True, sort_keys=True) + "\n")
        except OSError:
            pass


def check_row(name: str, ok: bool, status: str, required: bool = True, **evidence: Any) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "status": status, "required": bool(required), "evidence": sanitize(evidence)}


def java17_check(root: Path, runner: Runner | None = None) -> dict[str, Any]:
    result = child_result(root, ["java", "-version"], 12, runner, "java -version")
    text = (result.get("stdoutExcerpt") or "") + "\n" + (result.get("stderrExcerpt") or "")
    match = re.search(r'(?:java|openjdk) version "([^"]+)"', text, re.I)
    major = None
    if match:
        parts = match.group(1).split(".")
        major = int(parts[1]) if parts[0] == "1" and len(parts) > 1 and parts[1].isdigit() else int(parts[0]) if parts[0].isdigit() else None
    ok = result.get("exit") == 0 and major == 17
    return check_row("java17", ok, "PASS" if ok else "FAIL", True, exit=result.get("exit"), version=match.group(1) if match else None, major=major)


def boot_artifact_check(root: Path) -> dict[str, Any]:
    runtime = root / RUNTIME_DIR
    manage = runtime / "manage.py"
    current_path = runtime / "current.json"
    evidence: dict[str, Any] = {"managePy": manage.is_file(), "currentJson": current_path.is_file()}
    ok = manage.is_file() and current_path.is_file()
    reason = "PASS"
    current: dict[str, Any] = {}
    if ok:
        current = read_json(current_path)
        release_text = str(current.get("release") or "")
        release = Path(release_text)
        try:
            resolved = release.resolve()
            inside = resolved.is_relative_to((runtime / "releases").resolve())
        except (OSError, ValueError):
            resolved, inside = release, False
        manifest_path = resolved / "manifest.json"
        jar_path = resolved / "app.jar"
        manifest = read_json(manifest_path)
        jar_sha = str(manifest.get("jarSha256") or "")
        actual_sha = ""
        try:
            actual_sha = sha256_file(jar_path) if jar_path.is_file() else ""
        except OSError:
            actual_sha = ""
        evidence.update(
            release=release.name,
            inputKind=current.get("inputKind"),
            manifestKind=manifest.get("kind"),
            manifestId=manifest.get("id"),
            jarSha256=jar_sha,
            actualJarSha256=actual_sha,
        )
        ok = bool(
            inside
            and current.get("inputKind") == "verified-boot-jar"
            and manifest.get("kind") == "verified-boot-jar"
            and HEX64.fullmatch(jar_sha)
            and actual_sha.lower() == jar_sha.lower()
            and manifest.get("id") == release.name == "boot-" + jar_sha[:20]
        )
        if not ok:
            reason = "BOOT_ARTIFACT_MISMATCH"
    else:
        reason = "RUNTIME_ARTIFACT_MISSING"
    evidence["currentPid"] = current.get("pid")
    return check_row("bootArtifact", ok, reason, True, **evidence)


def catalog_key_names(root: Path) -> tuple[list[str], str | None]:
    path = root / "config" / "project-resources.json"
    catalog = read_json(path)
    if catalog.get("schemaVersion") != "awx.project-resources.v1":
        return [], "catalog-missing-or-invalid"
    names: list[str] = []
    providers = catalog.get("providers")
    if isinstance(providers, dict):
        for values in providers.values():
            if isinstance(values, list):
                names.extend(str(item) for item in values)
            elif isinstance(values, str):
                names.append(values)
    if isinstance(catalog.get("runtimeEnvironmentNames"), list):
        names.extend(str(item) for item in catalog["runtimeEnvironmentNames"])
    clean = sorted({
        name for name in names
        if re.fullmatch(r"[A-Z][A-Z0-9_]{1,80}", name)
        and "openssl" not in name.lower() and "opnessl" not in name.lower()
        and not name.startswith("GROQ_") and name != "CONVERSATE_GROQ_DAILY_USD"
    })
    return clean, None if clean else "catalog-has-no-valid-names"


def env_key_check(root: Path, runner: Runner | None = None) -> dict[str, Any]:
    script = root / KEYS_PS1
    names, error = catalog_key_names(root)
    if not script.is_file():
        return check_row("envKeyNames", False, "FAIL", True, reason="use_project_keys-missing")
    command = (
        "& " + single_quote_ps(str(script)) + " -Root " + single_quote_ps(str(root)) +
        " -Runtime | ConvertTo-Json -Compress"
    )
    result = ps_json_command(root, command, 30, runner, "use_project_keys summary")
    summary = result["json"]
    ok = bool(
        names and error is None and result.get("exit") == 0
        and summary.get("status") == "loaded" and summary.get("rawValuesPrinted") == 0
    )
    evidence = {
        "catalogNameCount": len(names),
        "catalogNames": names,
        "summary": {
            "status": summary.get("status"),
            "loadedCount": summary.get("loadedCount"),
            "scope": summary.get("scope"),
            "runtime": summary.get("runtime"),
            "sourceCounts": summary.get("sourceCounts"),
            "ignoredRetiredStoreCount": summary.get("ignoredRetiredStoreCount"),
            "rawValuesPrinted": summary.get("rawValuesPrinted"),
        },
        "catalogError": error,
        "exit": result.get("exit"),
    }
    return check_row("envKeyNames", ok, "PASS" if ok else "FAIL", True, **evidence)


def h2_check(root: Path) -> dict[str, Any]:
    path = root / H2_DB
    try:
        size = path.stat().st_size if path.is_file() else 0
    except OSError:
        size = 0
    ok = size > 0
    return check_row("h2Db", ok, "PASS" if ok else "WARN", False, path=str(H2_DB), sizeBytes=size)


def dependency_port_check(root: Path, port: int, process_regex: str, name: str, runner: Runner | None = None,
                          http_path: str | None = None) -> dict[str, Any]:
    listeners = listener_summary(root, port, runner)
    rows = listeners.get("rows") or []
    names = [str(row.get("name") or "") for row in rows if isinstance(row, dict)]
    owner_ok = any(re.search(process_regex, item, re.I) for item in names)
    evidence: dict[str, Any] = {"port": port, "listeners": rows, "ownerMatched": owner_ok}
    http_ok = None
    if owner_ok and http_path:
        status, body, content_type, error = http_request(f"http://127.0.0.1:{port}{http_path}", timeout=4)
        try:
            json.loads(body)
            json_ok = True
        except ValueError:
            json_ok = False
        http_ok = status == 200 and json_ok
        evidence.update(http=status, json=json_ok, contentType=content_type, error=error)
    ok = owner_ok and (http_ok is not False)
    return check_row(name, ok, "PASS" if ok else "WARN", False, **evidence)


def port_ownership_check(root: Path, runner: Runner | None = None) -> dict[str, Any]:
    manage = manage_json(root, "main-preflight", timeout=45, runner=runner)
    manage_doc = manage["json"]
    ports = {}
    foreign = []
    errors = []
    for port in MAIN_PORTS:
        inspected = safe_port_inspect(root, port, runner)
        doc = inspected["json"]
        ports[str(port)] = {
            "exit": inspected.get("exit"),
            "verdict": doc.get("verdict"),
            "listeners": doc.get("listeners"),
            "owned": doc.get("owned"),
        }
        if doc.get("verdict") == "foreign":
            foreign.append(port)
        if inspected.get("exit") not in (0, 3):
            errors.append({"port": port, "exit": inspected.get("exit")})
    verdict = manage_doc.get("verdict")
    if verdict == "foreign":
        foreign.append("manage")
    ok = verdict in ("free", "owned") and not foreign and not errors and manage.get("exit") == 0
    if verdict == "owned":
        pid = manage_doc.get("recordedPid")
        expected = [pid]
        for port in MAIN_PORTS:
            if ports.get(str(port), {}).get("listeners") != expected:
                ok = False
    return check_row(
        "mainPortOwnership",
        ok,
        "PASS" if ok else "FAIL",
        True,
        manageExit=manage.get("exit"),
        manageVerdict=verdict,
        selectionMatches=manage_doc.get("selectionMatches"),
        recoveryPending=manage_doc.get("recoveryPending"),
        owners=manage_doc.get("owners"),
        safePorts=ports,
        foreign=foreign,
        errors=errors,
    )


def preflight(root: Path, runner: Runner | None = None) -> dict[str, Any]:
    root = Path(root).resolve()
    checks = [
        java17_check(root, runner),
        boot_artifact_check(root),
        env_key_check(root, runner),
        h2_check(root),
        dependency_port_check(root, 443, r"^caddy(?:\.exe)?$", "caddy443", runner),
        dependency_port_check(root, 11435, r"^ollama(?:\.exe)?$", "ollama11435", runner, "/api/version"),
        port_ownership_check(root, runner),
    ]
    required_failed = [row["name"] for row in checks if row["required"] and not row["ok"]]
    warnings = [row["name"] for row in checks if not row["required"] and not row["ok"]]
    return {
        "schema": SCHEMA,
        "kind": "preflight",
        "root": str(root),
        "ok": not required_failed,
        "requiredFailed": required_failed,
        "warnings": warnings,
        "checks": checks,
    }


def packaged_snapshot_hash(mapping: dict[str, Any]) -> str | None:
    if not isinstance(mapping, dict) or not mapping:
        return None
    clean = {}
    for key, value in mapping.items():
        if isinstance(key, str) and isinstance(value, str) and HEX64.fullmatch(value):
            clean[key] = value.lower()
    if not clean:
        return None
    return hashlib.sha256(json.dumps(clean, sort_keys=True).encode("utf-8")).hexdigest()


def selected_jar_sha(root: Path, current: dict[str, Any]) -> str | None:
    proof = current.get("promotionProof") if isinstance(current.get("promotionProof"), dict) else {}
    browser = proof.get("browserVerify") if isinstance(proof.get("browserVerify"), dict) else {}
    for value in (browser.get("jarSha256"), current.get("jarSha256")):
        if isinstance(value, str) and HEX64.fullmatch(value):
            return value.lower()
    release = Path(str(current.get("release") or ""))
    manifest = read_json(release / "manifest.json") if release.is_absolute() else read_json(root / RUNTIME_DIR / "releases" / release.name / "manifest.json")
    value = manifest.get("jarSha256")
    return value.lower() if isinstance(value, str) and HEX64.fullmatch(value) else None


def source_freshness(root: Path) -> dict[str, Any]:
    root = Path(root).resolve()
    src_sha, pkg_sha = cycle.source_fingerprints(root)
    current = read_json(root / RUNTIME_DIR / "current.json")
    selected_sha = selected_jar_sha(root, current)
    cycles_dir = root / "var" / "chat-vibe-refresh" / "cycles"
    matching = None
    newest = None
    cycle_rows = []
    if cycles_dir.is_dir():
        paths = []
        try:
            paths = sorted(cycles_dir.glob("*/build.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            paths = []
        for path in paths[:40]:
            doc = read_json(path)
            if not doc:
                continue
            row = {
                "path": path.relative_to(root).as_posix(),
                "cycle": path.parent.name,
                "target": doc.get("target"),
                "sha256": doc.get("sha256"),
                "sourceSha256": doc.get("sourceSha256"),
                "packagedDigestsSha256": doc.get("packagedDigestsSha256"),
                "verifiedAt": doc.get("verifiedAt"),
            }
            cycle_rows.append(row)
            if newest is None:
                newest = row
            if (doc.get("target") == "main" and doc.get("sourceSha256") == src_sha
                    and doc.get("packagedDigestsSha256") == pkg_sha and HEX64.fullmatch(str(doc.get("sha256") or ""))):
                matching = row
                break
    auto_path = root / "var" / "chat-vibe-refresh" / "automatic" / "state.json"
    auto = read_json(auto_path)
    baseline = auto.get("baseline") if isinstance(auto.get("baseline"), dict) else {}
    baseline_sha = packaged_snapshot_hash(baseline)
    baseline_matches = bool(baseline_sha and baseline_sha == pkg_sha)
    current_matches = bool(matching and selected_sha and matching.get("sha256", "").lower() == selected_sha)
    fresh = bool(src_sha and pkg_sha and matching and current_matches)
    if fresh and not baseline_matches:
        status = "fresh-cycle-autorefresh-pending"
    elif fresh:
        status = "fresh"
    elif matching:
        status = "stale-current-release-not-selected"
    else:
        status = "stale-no-matching-verified-build"
    return {
        "schema": SCHEMA,
        "kind": "sourceFreshness",
        "fresh": fresh,
        "status": status,
        "sourceSha256": src_sha,
        "packagedDigestsSha256": pkg_sha,
        "selectedJarSha256": selected_sha,
        "selectedRelease": Path(str(current.get("release") or "")).name,
        "matchingCycle": matching,
        "newestCycle": newest,
        "cyclesExamined": len(cycle_rows),
        "autorefresh": {
            "path": auto_path.relative_to(root).as_posix() if auto_path.is_file() else None,
            "baselineSha256": baseline_sha,
            "baselineMatchesPackagedSources": baseline_matches,
            "baselineEntries": len(baseline),
        },
    }


def http_request(url: str, method: str = "GET", payload: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None, timeout: int = 8) -> tuple[int | None, str, str, str | None]:
    data = None
    request_headers = {"Cache-Control": "no-cache"}
    if headers:
        request_headers.update(headers)
    if payload is not None:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace"), response.headers.get("content-type", ""), None
    except urllib.error.HTTPError as error:
        try:
            body = error.read().decode("utf-8", "replace")
        except OSError:
            body = ""
        return error.code, body, error.headers.get("content-type", "") if error.headers else "", None
    except (OSError, urllib.error.URLError) as error:
        return None, "", "", type(error).__name__


def parse_json_document(body: str) -> dict[str, Any]:
    try:
        value = json.loads(body or "")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def deep_readiness(root: Path, runner: Runner | None = None, http: Http | None = None,
                   expected_pid: int | None = None) -> dict[str, Any]:
    http = http or http_request
    status_result = manage_json(root, "status", timeout=45, runner=runner)
    status_doc = status_result["json"]
    main = status_doc.get("main") if isinstance(status_doc.get("main"), dict) else {}
    pid = expected_pid if type(expected_pid) is int and expected_pid > 0 else main.get("pid")
    checks: dict[str, Any] = {}
    manager_ok = bool(
        status_result.get("exit") == 0 and type(pid) is int and pid > 0
        and main.get("alive") is True and main.get("ready") is True and main.get("port") == 18180
    )
    checks["managerStatus"] = check_row("managerStatus", manager_ok, "PASS" if manager_ok else "FAIL", True,
                                        exit=status_result.get("exit"), pid=pid, main=main)
    ports_ok = type(pid) is int and pid > 0
    port_rows = {}
    for port in MAIN_PORTS:
        inspected = safe_port_inspect(root, port, runner)
        doc = inspected["json"]
        exact = doc.get("listeners") == [pid] and doc.get("owned") is True
        port_rows[str(port)] = {"exactPid": exact, "verdict": doc.get("verdict"), "listeners": doc.get("listeners"), "owned": doc.get("owned")}
        ports_ok = ports_ok and exact
    checks["exactPidPorts"] = check_row("exactPidPorts", ports_ok, "PASS" if ports_ok else "FAIL", True, pid=pid, ports=port_rows)

    web = "http://127.0.0.1:18180"
    mgmt = "http://127.0.0.1:18181"
    health_code, health_body, _, health_error = http(mgmt + "/actuator/health", timeout=6)
    health = parse_json_document(health_body)
    health_ok = health_code == 200 and health.get("status") == "UP"
    checks["actuatorHealth"] = check_row("actuatorHealth", health_ok, "PASS" if health_ok else "FAIL", True,
                                         http=health_code, healthStatus=health.get("status"), error=health_error)

    info_code, info_body, _, info_error = http(mgmt + "/actuator/info", timeout=6)
    info = parse_json_document(info_body)
    build_id = (info.get("awx") or {}).get("buildId") or (((info.get("build") or {}).get("awx") or {}).get("build") or {}).get("id")
    info_ok = info_code == 200 and isinstance(build_id, str) and bool(build_id)
    checks["actuatorInfo"] = check_row("actuatorInfo", info_ok, "PASS" if info_ok else "FAIL", True,
                                       http=info_code, buildId=build_id, error=info_error)

    chat_code, chat_body, _, chat_error = http(web + "/chat", timeout=8)
    chat_ok = chat_code == 200 and "js/chat.js" in chat_body and "chatForm" in chat_body
    checks["chatShell"] = check_row("chatShell", chat_ok, "PASS" if chat_ok else "FAIL", True,
                                    http=chat_code, hasChatJs="js/chat.js" in chat_body,
                                    hasChatForm="chatForm" in chat_body, error=chat_error)

    hb_code, hb_body, hb_type, hb_error = http(web + "/api/chat/ui-heartbeat", timeout=6)
    heartbeat = parse_json_document(hb_body)
    hb_ok = hb_code == 200 and "json" in (hb_type or "").lower() and bool(heartbeat)
    checks["uiHeartbeat"] = check_row("uiHeartbeat", hb_ok, "PASS" if hb_ok else "FAIL", True,
                                      http=hb_code, contentType=hb_type, keys=sorted(heartbeat)[:12], error=hb_error)

    sync_code, sync_body, sync_type, sync_error = http(
        web + "/api/chat/sync", method="POST", payload={"message": ""}, timeout=6
    )
    sync_doc = parse_json_document(sync_body)
    sync_ok = sync_code == 400 and "json" in (sync_type or "").lower() and bool(sync_doc)
    checks["syncEmptyValidation"] = check_row("syncEmptyValidation", sync_ok, "PASS" if sync_ok else "FAIL", True,
                                              http=sync_code, contentType=sync_type, keys=sorted(sync_doc)[:12], error=sync_error)

    display_code, display_body, _, display_error = http(web + "/assets/display/index.html", timeout=8)
    display_ok = display_code == 200 and "display-core.js" in display_body and ("lens.js" in display_body or "app.js" in display_body)
    checks["displayPage"] = check_row("displayPage", display_ok, "PASS" if display_ok else "FAIL", True,
                                      http=display_code, hasCore="display-core.js" in display_body, error=display_error)

    boot_code, boot_body, boot_type, boot_error = http(
        web + "/api/assist/display/bootstrap", method="POST", payload={"clientId": ""},
        headers={"Origin": web, "X-Display-Client": "1"}, timeout=6,
    )
    boot_doc = parse_json_document(boot_body)
    boot_ok = boot_code == 400 and "json" in (boot_type or "").lower() and bool(boot_doc)
    checks["displayBootstrapValidation"] = check_row(
        "displayBootstrapValidation", boot_ok, "PASS" if boot_ok else "FAIL", True,
        http=boot_code, contentType=boot_type, keys=sorted(boot_doc)[:12], error=boot_error,
    )

    failed = [name for name, row in checks.items() if not row["ok"]]
    return {
        "schema": SCHEMA,
        "kind": "deepReadiness",
        "ready": not failed,
        "pid": pid,
        "buildId": build_id,
        "failed": failed,
        "checks": checks,
    }


def failure_text(*parts: Any) -> str:
    values = []

    def collect(value: Any, depth: int = 0) -> None:
        if depth > 6 or len(values) > 40:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                lowered = str(key).lower()
                if lowered in ("reason", "classification", "verdict", "status", "stderrexcerpt", "stdoutexcerpt", "error", "decision"):
                    if item not in (None, "", [], {}):
                        values.append(str(item))
                elif lowered in ("http", "httpstatus", "statuscode", "exit", "exitcode") and type(item) is int:
                    values.append(str(item))
                elif isinstance(item, (dict, list)):
                    collect(item, depth + 1)
        elif isinstance(value, list):
            for item in value[:20]:
                collect(item, depth + 1)
        elif value:
            values.append(str(value))

    for part in parts:
        collect(part)
    return redact_text(" ".join(values), 1000).lower()


def retry_class(*parts: Any) -> str:
    text = failure_text(*parts)
    if FATAL_RETRY_RE.search(text):
        return "never-retry"
    if TRANSIENT_RE.search(text):
        return "transient"
    return "not-transient"


def defer_or_refuse_exit(conflict: dict[str, Any]) -> tuple[int, str]:
    reasons = set(conflict.get("blockingReasons") or [])
    if "MANUAL_STOP_ACTIVE" in reasons or "SOURCE_EDIT_LEASE_UNREADABLE" in reasons:
        return 3, "refused"
    if "RUNTIME_TRANSACTION_ACTIVE" in reasons or "LIFECYCLE_LOCK_BUSY" in reasons or "LIFECYCLE_OPERATION_ACTIVE" in reasons:
        return 2, "deferred-runtime-active"
    return 2, "deferred-active-writer"


def reset_desktop_startup_cap(root: Path) -> dict[str, Any]:
    path = root / "var" / "desktop-vibe-startup" / "main.json"
    if not path.is_file():
        return {"attempted": True, "reset": False, "reason": "state-absent", "path": str(path)}
    doc = read_json(path)
    if not doc or type(doc.get("bootMarker")) is not int or type(doc.get("attempts")) is not int:
        return {"attempted": True, "reset": False, "reason": "state-unproven", "path": str(path)}
    updated = dict(doc)
    updated.update({"attempts": 0, "status": "WAIT", "reason": "manual-stop-cleared", "recordedAtUtc": utc_now()})
    try:
        atomic_write_json(path, updated)
    except OSError as exc:
        return {"attempted": True, "reset": False, "reason": type(exc).__name__, "path": str(path)}
    return {"attempted": True, "reset": True, "beforeAttempts": doc.get("attempts"), "path": str(path)}


def caller_with_lock(caller: dict[str, Any], lock: Any) -> dict[str, Any]:
    merged = dict(caller)
    merged["lockId"] = getattr(lock, "lock_id", None)
    return merged


def finish_receipt(command: str, root: Path, log: EventLog, caller: dict[str, Any], ok: bool,
                   status: str, decision: str, exit_code: int, **fields: Any) -> dict[str, Any]:
    receipt = {
        "schema": SCHEMA,
        "command": command,
        "ok": bool(ok),
        "status": status,
        "decision": decision,
        "exitCode": int(exit_code),
        "root": str(root),
        "runId": log.run_id,
        "caller": concurrency._public_caller(caller),
        "logDirectory": str(log.log_dir),
        "logFile": str(log.path),
        "completedAtUtc": utc_now(),
        **sanitize(fields),
    }
    log.event("finish", ok=ok, status=status, decision=decision, exitCode=exit_code)
    if command in ("start", "stop", "manual-stop"):
        name = "LATEST.json" if command == "start" else "LATEST-STOP.json"
        latest = log.log_dir / name
        try:
            atomic_write_json(latest, receipt)
            receipt["latestPath"] = str(latest)
        except OSError as exc:
            receipt["latestWriteError"] = type(exc).__name__
    return receipt


def ensure_manual_start_allowed(root: Path, caller: dict[str, Any], log: EventLog) -> tuple[bool, dict[str, Any]]:
    active = concurrency.is_manual_stop_active(root)
    if not active:
        return True, {"manualStopActive": False}
    if caller.get("kind") != "user" and caller.get("caller") not in concurrency.USER_CALLERS:
        return False, {
            "manualStopActive": True,
            "reason": "manual-stop-active",
            "marker": concurrency.read_manual_stop(root),
        }
    cleared = concurrency.clear_manual_stop(root, caller, reason="rag-main-lifecycle-start")
    reset = reset_desktop_startup_cap(root) if cleared.get("ok") else {"attempted": False, "reset": False}
    log.event("manual-stop-cleared", cleared=cleared, desktopStartupCap=reset)
    return bool(cleared.get("ok")), {
        "manualStopActive": True,
        "cleared": cleared,
        "desktopStartupCapReset": reset,
        "reason": None if cleared.get("ok") else "manual-stop-clear-failed",
    }


def run_deploy_cycle(root: Path, runner: Runner | None = None) -> dict[str, Any]:
    argv = [
        sys.executable, "-B", root / PATCH_CYCLE,
        "--root", str(root), "--target", "main", "--skip-build-if-unchanged",
    ]
    result = child_result(root, argv, 3900, runner, "chat_patch_verify_cycle --target main")
    doc = result["json"]
    receipt_path = doc.get("receipt")
    receipt = {}
    if receipt_path:
        candidate = Path(str(receipt_path))
        if not candidate.is_absolute():
            candidate = root / candidate
        receipt = read_json(candidate)
    return {**result, "summary": doc, "receipt": receipt, "receiptPath": str(receipt_path) if receipt_path else None}


def run_ensure(root: Path, runner: Runner | None = None) -> dict[str, Any]:
    return manage_json(root, "ensure", "--ignore-manual-stop", timeout=720, runner=runner)


def ensure_succeeded(result: dict[str, Any]) -> bool:
    doc = result.get("json") or {}
    return result.get("exit") == 0 and (doc.get("running") is True or doc.get("recovered") is True) and type(doc.get("pid")) is int


def command_start(args: argparse.Namespace, runner: Runner | None = None, http: Http | None = None) -> tuple[int, dict[str, Any]]:
    root = Path(args.root).resolve()
    caller = concurrency.classify_caller(explicit_caller=args.caller, interactive_hint=False)
    log = EventLog(root, args.log_dir, "start", caller)
    lock_holder = None
    try:
        with concurrency.LifecycleLock(root, operation="start", caller_info=caller, timeout_s=30) as lock:
            lock_holder = lock
            log.event("lifecycle-lock", lock=lock.as_dict())
            manual_ok, manual = ensure_manual_start_allowed(root, caller, log)
            if not manual_ok:
                receipt = finish_receipt("start", root, log, caller, False, "refused", "manual-stop-active", 3, manual=manual)
                return 3, receipt

            pre = preflight(root, runner)
            fresh = source_freshness(root)
            manage_pre = manage_json(root, "main-preflight", timeout=45, runner=runner)
            manage_doc = manage_pre["json"]
            log.event("preflight", preflight=pre, freshness=fresh, managePreflight={"exit": manage_pre.get("exit"), "json": manage_doc})

            port_rows = next((row for row in pre["checks"] if row["name"] == "mainPortOwnership"), {})
            if manage_doc.get("verdict") == "foreign" or not port_rows.get("ok"):
                receipt = finish_receipt("start", root, log, caller, False, "refused", "foreign-port-or-ownership-unproven", 3,
                                         preflight=pre, freshness=fresh, manual=manual)
                return 3, receipt

            initial_deep = deep_readiness(root, runner=runner, http=http)
            log.event("deep-readiness-initial", readiness=initial_deep)
            if initial_deep.get("ready") and not args.force_restart:
                decision = "reused-healthy-fresh-server"
                if not fresh.get("fresh"):
                    decision = "reused-healthy-running-server"
                    fresh = {**fresh, "warning": "running-release-freshness-unverified"}
                receipt = finish_receipt("start", root, log, caller, True, "ready", decision, 0,
                                         preflight=pre, freshness=fresh, manual=manual, readiness=initial_deep)
                return 0, receipt

            required_failed = pre.get("requiredFailed") or []
            if required_failed:
                receipt = finish_receipt("start", root, log, caller, False, "failed", "preflight-failed", 2,
                                         preflight=pre, freshness=fresh, manual=manual, readiness=initial_deep)
                return 2, receipt

            fenced = concurrency.check_agent_conflicts(root, "start", caller_with_lock(caller, lock))
            log.event("conflict-check", action="start", conflicts=fenced)
            if fenced.get("blocked"):
                code, decision = defer_or_refuse_exit(fenced)
                receipt = finish_receipt("start", root, log, caller, False, "deferred" if code == 2 else "refused", decision, code,
                                         preflight=pre, freshness=fresh, manual=manual, readiness=initial_deep, conflicts=fenced)
                return code, receipt

            use_existing = bool(fresh.get("fresh"))
            action = "ensure" if use_existing else "deploy-cycle"
            if not use_existing or args.force_restart:
                build_fence = concurrency.check_agent_conflicts(root, "deploy", caller_with_lock(caller, lock))
                log.event("conflict-check", action="deploy", conflicts=build_fence)
                if build_fence.get("blocked"):
                    code, decision = defer_or_refuse_exit(build_fence)
                    receipt = finish_receipt("start", root, log, caller, False, "deferred" if code == 2 else "refused", decision, code,
                                             preflight=pre, freshness=fresh, manual=manual, readiness=initial_deep, conflicts=build_fence)
                    return code, receipt

            if args.force_restart:
                stop = manage_json(root, "stop-main", timeout=75, runner=runner)
                log.event("force-restart-stop", result=stop)
                stop_doc = stop["json"]
                if stop.get("exit") != 0 or not stop_doc.get("portsVacant"):
                    receipt = finish_receipt("start", root, log, caller, False, "failed", "force-restart-stop-failed", 2,
                                             preflight=pre, freshness=fresh, manual=manual, readiness=initial_deep, stop=stop)
                    return 2, receipt

            if use_existing:
                first = run_ensure(root, runner)
                first_ok = ensure_succeeded(first)
            else:
                first = run_deploy_cycle(root, runner)
                first_ok = first.get("exit") == 0 and (first.get("summary") or {}).get("verdict") == "PASS"
            log.event("start-attempt", action=action, result=first, ok=first_ok)

            recovery = {"attempted": False, "count": 0, "max": 1}
            final_ok = first_ok
            final_result = first
            if first_ok:
                deep = deep_readiness(root, runner=runner, http=http)
                final_ok = bool(deep.get("ready"))
            else:
                deep = initial_deep
            if not final_ok:
                klass = retry_class(final_result, deep)
                if klass == "transient" and recovery["count"] < 1:
                    recovery.update({"attempted": True, "count": 1, "class": klass, "action": "manage ensure --ignore-manual-stop"})
                    log.event("bounded-recovery-begin", recovery=recovery)
                    time.sleep(1.0)
                    second = run_ensure(root, runner)
                    recovery["result"] = second
                    final_result = second
                    if ensure_succeeded(second):
                        deep = deep_readiness(root, runner=runner, http=http)
                        final_ok = bool(deep.get("ready"))
                    else:
                        deep = deep_readiness(root, runner=runner, http=http)
                        final_ok = False
                    log.event("bounded-recovery-end", recovery=recovery, ok=final_ok)
                else:
                    recovery["class"] = klass

            final_status = manage_json(root, "status", timeout=45, runner=runner)
            if final_ok:
                decision = "verified-deploy-cycle"
                if action == "ensure":
                    decision = "restarted-existing-fresh-release" if args.force_restart else "ensured-existing-fresh-release"
                receipt = finish_receipt("start", root, log, caller, True, "ready", decision, 0,
                                         preflight=pre, freshness=fresh, manual=manual, readiness=deep, action=action,
                                         attempt=first, recovery=recovery, manageStatus=final_status["json"])
                return 0, receipt
            reason = failure_text(final_result, deep) or "start-verification-failed"
            fatal = retry_class(final_result, deep) == "never-retry"
            receipt = finish_receipt("start", root, log, caller, False, "failed", redact_text(reason, 160) or "start-failed",
                                     3 if fatal and "foreign" in reason else 2,
                                     preflight=pre, freshness=fresh, manual=manual, readiness=deep, action=action,
                                     attempt=first, recovery=recovery, manageStatus=final_status["json"])
            return (3 if fatal and "foreign" in reason else 2), receipt
    except concurrency.LifecycleLockBusy as exc:
        receipt = finish_receipt("start", root, log, caller, False, "deferred", "lifecycle-lock-busy", 4, lock=getattr(exc, "result", {}))
        return 4, receipt
    except concurrency.LifecycleLockError as exc:
        receipt = finish_receipt("start", root, log, caller, False, "refused", getattr(exc, "result", {}).get("decision", "lifecycle-lock-error"), 3,
                                 lock=getattr(exc, "result", {}))
        return 3, receipt


def command_stop(args: argparse.Namespace, runner: Runner | None = None) -> tuple[int, dict[str, Any]]:
    root = Path(args.root).resolve()
    caller = concurrency.classify_caller(explicit_caller=args.caller, interactive_hint=False)
    # The stop subcommand itself is the explicit manual flag carried by this CLI.
    caller["manualRequested"] = True
    log = EventLog(root, args.log_dir, "stop", caller)
    try:
        with concurrency.LifecycleLock(root, operation="stop", caller_info=caller, timeout_s=30) as lock:
            log.event("lifecycle-lock", lock=lock.as_dict())
            fenced = concurrency.check_agent_conflicts(root, "stop", caller_with_lock(caller, lock))
            log.event("conflict-check", action="stop", conflicts=fenced)
            if fenced.get("blocked"):
                code, decision = defer_or_refuse_exit(fenced)
                receipt = finish_receipt("stop", root, log, caller, False, "deferred" if code == 2 else "refused", decision, code, conflicts=fenced)
                return code, receipt

            before = established_counts(root, runner)
            status_before = manage_json(root, "status", timeout=45, runner=runner)
            main_before = (status_before["json"].get("main") or {}) if isinstance(status_before.get("json"), dict) else {}
            pid = main_before.get("pid") if type(main_before.get("pid")) is int else None
            release = main_before.get("release")
            log.event("stop-observed-before-stop", established=before, manageStatus=status_before["json"])

            # Ordering invariant: the manual-stop SSOT is durable before manage.py
            # receives any stop signal.  If the latch fails, no signal is sent.
            latched = concurrency.set_manual_stop(root, caller, reason="rag-main-lifecycle-stop", pid_stopped=pid, release=release)
            latch_verified = concurrency.is_manual_stop_active(root)
            log.event("manual-stop-latched", latch=latched, verified=latch_verified)
            if not latched.get("ok") or not latch_verified:
                receipt = finish_receipt("stop", root, log, caller, False, "refused", "manual-stop-latch-failed", 3,
                                         latch=latched, verified=latch_verified, establishedBefore=before)
                return 3, receipt

            stop = manage_json(
                root, "stop-main", "--grace-seconds", str(args.grace_seconds),
                "--timeout-seconds", str(args.timeout_seconds), timeout=max(60, args.timeout_seconds + 30), runner=runner,
            )
            log.event("manage-stop-main", result=stop)
            stop_doc = stop["json"]
            reason = stop_doc.get("reason") or ""
            foreign = "foreign" in str(reason).lower()
            ports = {}
            ports_free = True
            for port in MAIN_PORTS:
                inspected = safe_port_inspect(root, port, runner)
                doc = inspected["json"]
                free = not doc.get("listeners")
                ports[str(port)] = {"free": free, "verdict": doc.get("verdict"), "listeners": doc.get("listeners"), "exit": inspected.get("exit")}
                ports_free = ports_free and free
            after = established_counts(root, runner)
            already = stop_doc.get("alreadyStopped") is True
            stopped_ok = stop.get("exit") == 0 and (stop_doc.get("stopped") is True or already) and ports_free
            decision = "already-stopped-idempotent" if already and stopped_ok else "stopped" if stopped_ok else (
                "foreign-port-refused" if foreign else "stop-verification-failed"
            )
            code = 0 if stopped_ok else 3 if foreign else 2
            receipt = finish_receipt("stop", root, log, caller, stopped_ok, "stopped" if stopped_ok else "failed", decision, code,
                                     manualStop=latched, stopMain=stop_doc, manageExit=stop.get("exit"), ports=ports,
                                     establishedBefore=before, establishedAfter=after, alreadyStopped=already)
            return code, receipt
    except concurrency.LifecycleLockBusy as exc:
        receipt = finish_receipt("stop", root, log, caller, False, "deferred", "lifecycle-lock-busy", 4, lock=getattr(exc, "result", {}))
        return 4, receipt
    except concurrency.LifecycleLockError as exc:
        receipt = finish_receipt("stop", root, log, caller, False, "refused", getattr(exc, "result", {}).get("decision", "lifecycle-lock-error"), 3,
                                 lock=getattr(exc, "result", {}))
        return 3, receipt


def command_status(args: argparse.Namespace, runner: Runner | None = None, http: Http | None = None) -> tuple[int, dict[str, Any]]:
    root = Path(args.root).resolve()
    caller = concurrency.classify_caller(explicit_caller=args.caller, interactive_hint=False)
    log = EventLog(root, args.log_dir, "status", caller)
    manage_status = manage_json(root, "status", timeout=45, runner=runner)
    manage_pre = manage_json(root, "main-preflight", timeout=45, runner=runner)
    fresh = source_freshness(root)
    manual = {"active": concurrency.is_manual_stop_active(root), "marker": concurrency.read_manual_stop(root)}
    deep = deep_readiness(root, runner=runner, http=http) if (manage_status["json"].get("main") or {}).get("alive") else {
        "ready": False, "reason": "main-not-alive", "checks": {}
    }
    receipt = {
        "schema": SCHEMA,
        "command": "status",
        "ok": True,
        "exitCode": 0,
        "ready": bool(deep.get("ready")),
        "fresh": bool(fresh.get("fresh")),
        "runId": log.run_id,
        "caller": concurrency._public_caller(caller),
        "manageStatus": sanitize(manage_status["json"]),
        "managePreflight": sanitize(manage_pre["json"]),
        "manualStop": sanitize(manual),
        "freshness": fresh,
        "readiness": deep,
        "logFile": str(log.path),
        "completedAtUtc": utc_now(),
    }
    log.event("finish", ok=True, status="status", decision="status-collected", exitCode=0)
    return 0, receipt


def command_preflight(args: argparse.Namespace, runner: Runner | None = None) -> tuple[int, dict[str, Any]]:
    root = Path(args.root).resolve()
    caller = concurrency.classify_caller(explicit_caller=args.caller, interactive_hint=False)
    log = EventLog(root, args.log_dir, "preflight", caller)
    result = preflight(root, runner)
    result.update({
        "command": "preflight", "exitCode": 0 if result["ok"] else 3,
        "runId": log.run_id, "caller": concurrency._public_caller(caller),
        "logFile": str(log.path), "completedAtUtc": utc_now(),
    })
    log.event("finish", ok=result["ok"], status="preflight", decision="preflight-pass" if result["ok"] else "preflight-failed",
              exitCode=0 if result["ok"] else 3)
    return (0 if result["ok"] else 3), result


def command_manual_stop(args: argparse.Namespace, runner: Runner | None = None) -> tuple[int, dict[str, Any]]:
    root = Path(args.root).resolve()
    caller = concurrency.classify_caller(explicit_caller=args.caller, interactive_hint=False)
    caller["manualRequested"] = True
    log = EventLog(root, args.log_dir, "manual-stop", caller)
    try:
        with concurrency.LifecycleLock(root, operation="manual-stop", caller_info=caller, timeout_s=30) as lock:
            result = concurrency.set_manual_stop(root, caller, reason=args.reason or "manual-stop-command")
            verified = concurrency.is_manual_stop_active(root)
            ok = bool(result.get("ok") and verified)
            receipt = finish_receipt("manual-stop", root, log, caller, ok, "latched" if ok else "refused",
                                     "manual-stop-latched" if ok else "manual-stop-latch-failed", 0 if ok else 3,
                                     manualStop=result, verified=verified, lock=lock.as_dict())
            return (0 if ok else 3), receipt
    except concurrency.LifecycleLockBusy as exc:
        receipt = finish_receipt("manual-stop", root, log, caller, False, "deferred", "lifecycle-lock-busy", 4,
                                 lock=getattr(exc, "result", {}))
        return 4, receipt
    except concurrency.LifecycleLockError as exc:
        receipt = finish_receipt("manual-stop", root, log, caller, False, "refused",
                                 getattr(exc, "result", {}).get("decision", "lifecycle-lock-error"), 3,
                                 lock=getattr(exc, "result", {}))
        return 3, receipt


def command_clear_manual_stop(args: argparse.Namespace, runner: Runner | None = None) -> tuple[int, dict[str, Any]]:
    root = Path(args.root).resolve()
    caller = concurrency.classify_caller(explicit_caller=args.caller, interactive_hint=False)
    log = EventLog(root, args.log_dir, "clear-manual-stop", caller)
    if caller.get("kind") != "user" and caller.get("caller") not in concurrency.USER_CALLERS:
        receipt = finish_receipt("clear-manual-stop", root, log, caller, False, "refused", "manual-authority-required", 3,
                                 caller=concurrency._public_caller(caller))
        return 3, receipt
    try:
        with concurrency.LifecycleLock(root, operation="clear-manual-stop", caller_info=caller, timeout_s=30) as lock:
            result = concurrency.clear_manual_stop(root, caller, reason=args.reason or "manual-start")
            reset = reset_desktop_startup_cap(root) if result.get("ok") else {"attempted": False, "reset": False}
            active = concurrency.is_manual_stop_active(root)
            ok = bool(result.get("ok") and not active)
            receipt = finish_receipt("clear-manual-stop", root, log, caller, ok, "cleared" if ok else "failed",
                                     "manual-stop-cleared" if ok else "manual-stop-clear-failed", 0 if ok else 2,
                                     manualStop=result, manualStopActive=active, desktopStartupCapReset=reset, lock=lock.as_dict())
            return (0 if ok else 2), receipt
    except concurrency.LifecycleLockBusy as exc:
        receipt = finish_receipt("clear-manual-stop", root, log, caller, False, "deferred", "lifecycle-lock-busy", 4,
                                 lock=getattr(exc, "result", {}))
        return 4, receipt
    except concurrency.LifecycleLockError as exc:
        receipt = finish_receipt("clear-manual-stop", root, log, caller, False, "refused",
                                 getattr(exc, "result", {}).get("decision", "lifecycle-lock-error"), 3,
                                 lock=getattr(exc, "result", {}))
        return 3, receipt


def add_common(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--root", default=str(ROOT), help="project root (default: script parent root)")
    sub.add_argument("--json", action="store_true", help="print the full structured receipt")
    sub.add_argument("--caller", help="explicit caller label; user/operator/manual is required to clear manual stop")
    sub.add_argument("--log-dir", type=Path, help="structured log/receipt directory (default: <root>/var/rag-launcher)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "stop", "status", "preflight", "manual-stop", "clear-manual-stop"):
        item = sub.add_parser(name)
        add_common(item)
        if name == "start":
            item.add_argument("--no-gpu", action="store_true", help="accept the launcher-managed GPU option")
            item.add_argument("--meta-display", action="store_true", help="accept the launcher-managed Meta Display option")
            item.add_argument("--force-restart", action="store_true", help="restart the owned server after conflict checks")
        if name in ("manual-stop", "clear-manual-stop"):
            item.add_argument("--reason", default="")
        if name == "stop":
            item.add_argument("--grace-seconds", type=int, default=20)
            item.add_argument("--timeout-seconds", type=int, default=45)
    return parser


def print_receipt(receipt: dict[str, Any], as_json: bool) -> None:
    clean = sanitize(receipt)
    if as_json:
        print(json.dumps(clean, ensure_ascii=True, indent=2, sort_keys=True))
        return
    print("schema=%s command=%s ok=%s status=%s decision=%s exit=%s" % (
        SCHEMA, clean.get("command"), clean.get("ok"), clean.get("status"), clean.get("decision"), clean.get("exitCode", 0)
    ))
    if clean.get("readiness"):
        ready = clean["readiness"].get("ready") if isinstance(clean["readiness"], dict) else None
        print("ready=%s fresh=%s" % (ready, clean.get("freshness", {}).get("fresh") if isinstance(clean.get("freshness"), dict) else clean.get("fresh")))
    if clean.get("latestPath"):
        print("latest=%s" % clean["latestPath"])
    print("log=%s" % clean.get("logFile"))


def main(argv: list[str] | None = None, runner: Runner | None = None, http: Http | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    args = build_parser().parse_args(argv)
    try:
        if args.command == "start":
            code, receipt = command_start(args, runner=runner, http=http)
        elif args.command == "stop":
            code, receipt = command_stop(args, runner=runner)
        elif args.command == "status":
            code, receipt = command_status(args, runner=runner, http=http)
        elif args.command == "preflight":
            code, receipt = command_preflight(args, runner=runner)
        elif args.command == "manual-stop":
            code, receipt = command_manual_stop(args, runner=runner)
        else:
            code, receipt = command_clear_manual_stop(args, runner=runner)
    except Exception as exc:  # receipts must remain redacted even on unexpected failures
        root = Path(getattr(args, "root", ROOT)).resolve()
        caller = concurrency.classify_caller(explicit_caller=getattr(args, "caller", None), interactive_hint=False)
        log = EventLog(root, getattr(args, "log_dir", None), getattr(args, "command", "unknown"), caller)
        receipt = finish_receipt(getattr(args, "command", "unknown"), root, log, caller, False, "error", type(exc).__name__, 1)
        code = 1
    print_receipt(receipt, bool(getattr(args, "json", False)))
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
