"""Collect bounded Even-compatible quality transcripts on an isolated instance.

Usage: python -B scripts/even_g2_quality/run_harness.py --label after --dry-run
JSON artifacts stay under var/even3-quality; exits: 0 complete, 1 stopped, 2 input error.
"""

from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
TOKEN_PATTERN = re.compile(r"awxe_[A-Za-z0-9_-]{43}\Z")
EVENT_FIELDS = ("ts", "sessionHash", "backend", "event", "kind", "exitCode", "elapsedMs")
CREDENTIAL_ID_PATTERN = r"g2c_[A-Za-z0-9_-]{1,200}"
MIN_GAP_SECONDS = 6.5  # admission window is 10 requests/min per credential
MAX_SENDS = 40
CANNED_DELAY_PHRASE = "답변이 지연되고 있어요"
CANNED_DELAY_MARKERS = {"delay"}
SESSION_PREFIX = "g2-conversation:"
CREDENTIALS_FILE = ROOT / "var/g2-owner-test/credentials.json"
FALLBACK_SCENARIOS = [
    {"id": "continuity", "type": "followup", "turns": [
        {"user": "서울에서 비 오는 날 실내 데이트 장소 두 곳을 추천해 줘."},
        {"user": "그중 조용한 곳은 어디야?"}]},
    {"id": "naturalness", "type": "conversation", "turns": [
        {"user": "오늘 면접이 있어서 좀 긴장돼."},
        {"user": "가기 전에 할 수 있는 걸 하나만 알려줘."}]},
    {"id": "substance", "type": "explanation", "turns": [
        {"user": "하늘이 파란 이유를 쉽게 설명해 줘."},
        {"user": "그럼 노을은 왜 붉어?"}]},
]


def write_json(path: Path, value: object) -> None:
    """Write UTF-8 JSON without a Windows BOM."""
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def credential_session_hash(credential_id: str | None) -> str | None:
    """Mirror the JVM chain: sessionKey(credentialId) in the manager, hashed again by the failover log."""
    if not credential_id:
        return None
    inner = hashlib.sha256((SESSION_PREFIX + credential_id).encode("utf-8")).hexdigest()
    return hashlib.sha256((SESSION_PREFIX + inner).encode("utf-8")).hexdigest()


def read_credential_id(path: Path) -> str | None:
    """Read only the credentialId field of the hashed test credential file; it never holds a raw token."""
    try:
        entries = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(entries, list) and entries and isinstance(entries[0], dict):
        value = entries[0].get("credentialId")
        if isinstance(value, str) and re.fullmatch(CREDENTIAL_ID_PATTERN, value):
            return value
    return None


def is_canned_delay(answer: str, fallback: str | None) -> bool:
    """The fixed Korean delay line or a 'delay' fallback marker marks a canned, non-useful reply."""
    return CANNED_DELAY_PHRASE in (answer or "") or (fallback or "").lower() in CANNED_DELAY_MARKERS


def nearest_rank(values: list[int], percent: float) -> int | None:
    """Nearest-rank percentile over a small sample; None when the sample is empty."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, int(len(ordered) * percent / 100 + 0.999) - 1))]


def latency_stats(rows: list[dict]) -> dict:
    """Split canned-delay replies out; p50/p95 cover only useful (non-canned, HTTP 200) answers."""
    useful = [row["latency_ms"] for row in rows
              if row.get("http_status") == 200 and not row.get("error") and not row.get("canned_delay")]
    canned = [row["latency_ms"] for row in rows if row.get("canned_delay")]
    return {"useful_count": len(useful), "p50_ms": nearest_rank(useful, 50),
            "p95_ms": nearest_rank(useful, 95), "canned_delay_count": len(canned),
            "canned_delay_p50_ms": nearest_rank(canned, 50)}


def protect_owner_private(path: Path) -> None:
    """Lock a seeded snapshot to the current owner like the Java store's write path.

    Windows replaces the DACL with one ALLOW for the file's actual owner;
    POSIX hosts get owner-only 0600. Failure raises the fixed 'credential protection
    failed' reason so a permissive snapshot is never installed.
    """
    if os.name != "nt":
        os.chmod(path, 0o600)
        return
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
               str(Path(__file__).with_name("protect_seed.ps1")), "-Path", str(path)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("credential protection failed") from None
    if result.returncode != 0:
        raise ValueError("credential protection failed")


def seed_token(path: Path, token: str, credential_id: str = "g2c_even3_quality") -> dict:
    """Atomically seed the exact singleton Java snapshot, containing only a token hash.

    The caller owns this test-only path. Linked ancestors/files are refused and an
    existing snapshot is backed up once before replacement; no raw token is returned.
    """
    if not TOKEN_PATTERN.fullmatch(token) or not re.fullmatch(CREDENTIAL_ID_PATTERN, credential_id):
        raise ValueError("invalid synthetic credential shape")
    path = path.absolute()
    for parent in (path, *path.parents):
        if parent.is_symlink() or (parent.exists() and getattr(parent.stat(), "st_file_attributes", 0) & 1024):
            raise ValueError("credential path link refused")
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = base64.urlsafe_b64encode(hashlib.sha256(token.encode("utf-8")).digest()).decode().rstrip("=")
    entry = {"tokenHash": digest, "credentialId": credential_id,
             "expiresAt": 253402300799000, "scope": "POST /api/chat/sync"}
    if path.exists():
        backup = path.with_name(path.name + ".bak-even3-0645")
        if not backup.exists():
            with backup.open("xb") as output:
                output.write(path.read_bytes())
    temporary = path.with_name(path.name + ".tmp")
    created = False
    try:
        with temporary.open("x", encoding="utf-8") as output:
            created = True
            json.dump([entry], output, separators=(",", ":"))
        protect_owner_private(temporary)
        os.replace(temporary, path)
    finally:
        if created:
            temporary.unlink(missing_ok=True)
    return {"schemaVersion": "awx.even3.seed.v1", "seeded": True, "entryCount": 1}


def load_scenarios(path: Path) -> tuple[list[dict], str]:
    """Validate D16's schema, keeping fallback use visible."""
    scenarios = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else FALLBACK_SCENARIOS
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError("scenarios must be a nonempty array")
    seen = set()
    for scenario in scenarios:
        if not isinstance(scenario, dict) or not isinstance(scenario.get("id"), str):
            raise ValueError("invalid scenario")
        if scenario["id"] in seen or not isinstance(scenario.get("type"), str):
            raise ValueError("duplicate scenario id or missing type")
        seen.add(scenario["id"])
        if not isinstance(scenario.get("turns"), list) or not scenario["turns"]:
            raise ValueError("scenario turns required")
        for turn in scenario["turns"]:
            if not isinstance(turn, dict) or not isinstance(turn.get("user"), str) or not turn["user"].strip():
                raise ValueError("nonempty user turn required")
    if sum(len(s["turns"]) for s in scenarios) > 40:
        raise ValueError("scenario set exceeds the hard 40-request cap")
    return scenarios, "file" if path.exists() else "built-in"


def request_headers(token: str) -> dict[str, str]:
    """Reproduce the fixed Caddy HTTPS provenance on an IPv4 loopback peer."""
    return {"Authorization": "Bearer " + token, "Content-Type": "application/json",
            "Host": "abandonwareai.kro.kr", "X-Forwarded-Host": "abandonwareai.kro.kr",
            "X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.10"}


def parse_evidence(text: str, session_hash: str | None = None) -> dict:
    """Extract allowlisted diagnostics; when the run's sessionHash is known, only its decisions count."""
    fallbacks, events = [], []
    for line in text.splitlines():
        if "[AWX][g2-agent]" in line:
            match = re.search(r"\bfallback=([A-Za-z0-9_-]+)", line)
            if match:
                fallbacks.append(match.group(1))
        start = line.find("{")
        if start >= 0 and ("awx.g2.failover" in line or line.lstrip().startswith("{")):
            try:
                value = json.loads(line[start:])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and value.get("event") in {
                "PROBE", "ATTEMPT", "OK", "SKIP_OPEN", "FAIL", "BREAKER_OPEN", "HALF_OPEN", "FALLBACK"
            }:
                events.append({key: value[key] for key in EVENT_FIELDS if key in value})
    selected = [event for event in events if event.get("sessionHash") == session_hash] if session_hash else events
    reason = None
    for event in reversed(selected):
        if event.get("event") in ("FAIL", "FALLBACK") and event.get("kind"):
            reason = event["kind"]
            break
    if reason is None and fallbacks:
        reason = fallbacks[-1]
    return {"fallback": fallbacks[-1] if fallbacks else None,
            "fallback_values": fallbacks, "failover_events": selected,
            "final_backend": selected[-1].get("backend") if selected else None,
            "fallback_reason": reason,
            "correlation": ("sessionHash+time-window" if session_hash
                            else "time-window-only; shared-file events may belong to another JVM")}


def read_delta(path: Path, offset: int) -> tuple[str, int]:
    """Read appended bytes only; a truncated or rotated log starts a new window."""
    if not path.exists():
        return "", 0
    with path.open("rb") as source:
        source.seek(offset if path.stat().st_size >= offset else 0)
        data = source.read()
        return data.decode("utf-8", errors="replace"), source.tell()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the test Bearer token through a redirect.
        return None


@dataclass(frozen=True)
class RunConfig:
    """One bounded serial run; stub URLs are explicitly distinct from live 18190."""
    endpoint: str
    output: Path
    label: str
    log_paths: tuple[Path, ...] = ()
    max_sends: int = MAX_SENDS
    gap_seconds: float = MIN_GAP_SECONDS
    is_stub: bool = False
    session_hash: str | None = None


def run_scenarios(config: RunConfig, scenarios: list[dict], token: str) -> dict:
    """POST one user message per turn, stop on auth/rate/transport errors, and flush evidence."""
    url = urllib.parse.urlsplit(config.endpoint)
    if (url.scheme != "http" or url.hostname != "127.0.0.1" or url.username or url.password
            or url.query or url.fragment or url.path != "/api/chat/sync"
            or (url.port != 18190 if not config.is_stub else url.port in {18180, 18181, 18182, 18190, 18191, 18192})):
        raise ValueError("isolated loopback endpoint required")
    total = sum(len(s["turns"]) for s in scenarios)
    if not 1 <= config.max_sends <= MAX_SENDS or not 1 <= total <= config.max_sends \
            or config.gap_seconds < MIN_GAP_SECONDS:
        raise ValueError("request cap or minimum gap violated")
    if not TOKEN_PATTERN.fullmatch(token):
        raise ValueError("G2_TEST_TOKEN must have the synthetic Even token shape")
    config.output.mkdir(parents=True, exist_ok=False)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    offsets = {path: path.stat().st_size if path.exists() else 0 for path in config.log_paths}
    rows, reason, previous_start, sends = [], None, None, 0
    with (config.output / "transcripts.jsonl").open("x", encoding="utf-8") as output:
        for scenario in scenarios:
            for number, turn in enumerate(scenario["turns"], 1):
                if previous_start is not None:
                    time.sleep(max(0, config.gap_seconds - (time.monotonic() - previous_start)))
                body = {"messages": [{"role": "user", "content": turn["user"]}], "stream": False}
                previous_start = time.monotonic()
                status, answer, model, response_error = None, "", None, None
                request = urllib.request.Request(config.endpoint, json.dumps(body).encode("utf-8"),
                                                 request_headers(token), method="POST")
                sends += 1
                try:
                    with opener.open(request, timeout=60) as response:
                        status, model = response.status, response.headers.get("X-Model-Used")
                        value = json.loads(response.read(1024 * 1024).decode("utf-8"))
                        answer = value["choices"][0]["message"]["content"]
                        if not isinstance(answer, str) or not answer.strip():
                            raise ValueError("empty answer")
                except urllib.error.HTTPError as failure:
                    status, response_error = failure.code, "HTTP_ERROR"
                    model = failure.headers.get("X-Model-Used") if failure.headers else None
                    failure.close()
                except (OSError, ValueError, KeyError, IndexError, TypeError):
                    response_error = "TRANSPORT_OR_RESPONSE_INVALID"
                elapsed_ms = round((time.monotonic() - previous_start) * 1000)
                diagnostics = []
                for path in config.log_paths:
                    delta, offsets[path] = read_delta(path, offsets[path])
                    diagnostics.append(delta)
                evidence = parse_evidence("\n".join(diagnostics), config.session_hash)
                row = {"scenario_id": scenario["id"], "type": scenario["type"], "turn": number,
                       "label": config.label, "user": turn["user"], "answer": answer,
                       "expect_keywords": turn.get("expect_keywords", []), "http_status": status,
                       "latency_ms": elapsed_ms, "model_used": model, "error": response_error,
                        "retried": False,
                       "canned_delay": is_canned_delay(answer, evidence["fallback"]),
                       **evidence}
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
                output.flush()
                rows.append(row)
                if response_error or status != 200:
                    reason = f"HTTP_{status}" if status is not None else response_error
                    break
            if reason:
                break
    stats = latency_stats(rows)
    summary = {"schemaVersion": "awx.even3.quality.v1", "label": config.label,
               "surface": "stub-http" if config.is_stub else "isolated-18190",
               "status": "STOPPED" if reason else "COMPLETE", "stop_reason": reason,
               "sent": len(rows), "http_sends": sends, "planned": total,
               "request_cap": config.max_sends, "minimum_gap_seconds": config.gap_seconds,
               "session_hash": config.session_hash,
               "http_ok": sum(r["http_status"] == 200 and not r["error"] for r in rows),
               "useful_answers": stats["useful_count"],
               "latency_p50_ms": stats["p50_ms"], "latency_p95_ms": stats["p95_ms"],
               "canned_delay": stats["canned_delay_count"],
               "canned_delay_p50_ms": stats["canned_delay_p50_ms"],
               "fallback_observed": sum(r["fallback"] not in (None, "none") for r in rows),
               "fallback_unknown": sum(r["fallback"] is None for r in rows),
               "conversation_scope": "one credential across scenarios; memory is not reset",
               "jev": "NOT_RUN: ledger period ended 2026-10-07"}
    write_json(config.output / "summary.json", summary)
    return summary


def instance_command(action: str, label: str, no_reseed: bool = False) -> list[str]:
    """Build the existing launcher invocation without shell interpolation or token arguments."""
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(Path(__file__).with_name("start_test_instance.ps1")), "-Action", action, "-Label", label]
    if action == "start":
        command.append("-LiveAuthorized")
        if no_reseed:
            command.append("-NoReseed")
        if label == "before":
            command.extend(["-Props", "awx.g2.agent.cli.enabled=false;awx.g2.agent.memory.enabled=false;awx.g2.agent.model="])
    return command


def _instance_action(action: str, label: str, no_reseed: bool = False) -> dict:
    process = subprocess.run(instance_command(action, label, no_reseed), capture_output=True, text=True,
                             encoding="utf-8", errors="replace", cwd=ROOT, timeout=300)
    if process.returncode != 0:
        raise ValueError("isolated instance action failed; inspect launcher status")
    for line in reversed(process.stdout.splitlines()):
        try:
            value = json.loads(line.lstrip("\ufeff"))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("isolated instance action receipt missing")


def main(argv: list[str] | None = None) -> int:
    """Prepare a dry-run by default; real sends require the operator's explicit go flag."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", choices=("before", "after"), default="after")
    parser.add_argument("--scenarios", type=Path, default=Path(__file__).with_name("scenarios.json"))
    parser.add_argument("--seed-file", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--live-authorized", action="store_true")
    parser.add_argument("--max-sends", type=int, default=MAX_SENDS)
    parser.add_argument("--gap-seconds", type=float, default=MIN_GAP_SECONDS,
                        help="gap between sends; floor is the 10-requests/min admission window")
    parser.add_argument("--no-reseed", action="store_true",
                        help="start reuses var/g2-owner-test/credentials.json without rewriting it")
    parser.add_argument("--instance-receipt", type=Path)
    parser.add_argument("--start-instance", action="store_true", help="start and finally stop the task-owned instance")
    args = parser.parse_args(argv)
    started_here = False
    try:
        if args.seed_file:
            expected = CREDENTIALS_FILE
            if args.seed_file.absolute() != expected:
                raise ValueError("only the fixed test credential path may be seeded")
            print(json.dumps(seed_token(expected, os.environ.get("G2_TEST_TOKEN", ""))))
            return 0
        scenarios, source = load_scenarios(args.scenarios)
        if not 1 <= args.max_sends <= MAX_SENDS or sum(len(s["turns"]) for s in scenarios) > args.max_sends:
            raise ValueError("planned sends exceed the request cap")
        if args.gap_seconds < MIN_GAP_SECONDS:
            raise ValueError("gap below the admission-window minimum")
        if args.no_reseed and not CREDENTIALS_FILE.exists():
            raise ValueError("test-credentials-missing")
        if args.dry_run or not args.live_authorized:
            print(json.dumps({"schemaVersion": "awx.even3.plan.v1", "status": "NOT_RUN", "label": args.label,
                              "scenarios_source": source, "scenarios": len(scenarios),
                              "planned_sends": sum(len(s["turns"]) for s in scenarios),
                              "reason": "dry-run; no model or HTTP calls"}))
            return 0
        if args.start_instance:
            _instance_action("start", args.label, args.no_reseed)
            started_here = True
        receipt_path = args.instance_receipt or ROOT / "var/even3-quality/instance/18190.runtime.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
        if receipt.get("label") != args.label or receipt.get("port") != 18190 or not receipt.get("healthy"):
            raise ValueError("healthy matching isolated instance receipt required")
        if receipt.get("credentialsFile") != "var/g2-owner-test/credentials.json":
            raise ValueError("test credential receipt required")
        identity = _instance_action("status", args.label)
        if not identity.get("identityMatch") or identity.get("runId") != receipt.get("runId"):
            raise ValueError("current isolated process identity required")
        output = ROOT / "var/even3-quality" / (args.label + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
        logs = tuple(Path(p) for p in receipt.get("logs", []))
        session_hash = credential_session_hash(read_credential_id(CREDENTIALS_FILE))
        summary = run_scenarios(RunConfig("http://127.0.0.1:18190/api/chat/sync", output, args.label,
                                          logs, args.max_sends, args.gap_seconds,
                                          session_hash=session_hash),
                                scenarios, os.environ.get("G2_TEST_TOKEN", ""))
        if session_hash is None:
            summary["correlation_note"] = "credential file unreadable; failover correlated by time window only"
        summary["scenarios_source"] = source
        write_json(output / "summary.json", summary)
        print(json.dumps({"status": summary["status"], "sent": summary["sent"], "output": str(output)}))
        return int(summary["status"] != "COMPLETE")
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        print(json.dumps({"status": "ERROR", "reason": "invalid test input or unavailable artifact"}))
        return 2
    finally:
        if started_here:
            try:
                _instance_action("stop", args.label)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                print(json.dumps({"status": "PARTIAL", "reason": "owned instance cleanup unconfirmed; use -Action stop"}))
                return 1


if __name__ == "__main__":
    raise SystemExit(main())
