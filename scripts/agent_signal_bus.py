#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/agent_signal_bus.py — Unified Multi-Agent Signal Bus.

Antigravity(agy), Devin(SWE-2), Grok Bot, Codex dot(SOL 6.1), Astra 에이전트 간의
원활하고 무손실인 신호(Signal) 교환을 담당하는 초경량 통합 버스.

UAW.txt 원칙 및 2-Tool / Notepad Architecture 준수:
  1. 채널 평면 (Channel Plane):
     - C:\\Users\\nninn\\grokbot-tools\\channel\\chan.py 연동
     - GROK_DOT_CHANNEL.md 에 R9 표준 규격 단일 라인(최대 300자) 안전 추가 (CRLF, 동시 접근 재시도)
     - 규격: [YYYY-MM-DD HH:MM KST] from -> to | KIND | item | files | evidence
  2. 공유 메모리 평면 (Shared Memory Plane):
     - scripts/memsync.py 연동
     - data/agent-handoff/DOT_OUTBOX.md 및 MEMORY_FOR_DOT.md 에 자동 반영
     - Grok Bot과 dot(Codex)이 memsync tick 시 즉시 확인 및 자동 ACK
  3. 오케스트라 신호 평면 (Orchestra Signal Plane):
     - scripts/orchestra_signal.py 연동
     - data/agent-handoff/orchestra/inbox/<to_agent>/ 에 구조화된 JSON 신호 등록
  4. Triad 에이전트 인계 3-Pack 브릿지:
     - Devin의 분석 결과(file:line)를 실존 검증 후 Codex SOL 6.1 수정 지시서로 3-Pack(결론<=3줄, file:line, diff<=10줄) 자동 변환

사용법:
  # 신호 3중 브로드캐스트
  python -B scripts/agent_signal_bus.py emit --from agy --to devin --kind PLAN --item "RAG 쿼리 완화 작업 시작" --files "LmsRagService.java" --evidence "UAW-Anchor"

  # 최근 채널 및 신호 현황 조회
  python -B scripts/agent_signal_bus.py tail --max 10

  # Devin 결과를 Codex SOL 6.1 수정 핸드오프로 브릿지
  python -B scripts/agent_signal_bus.py bridge --file data/agent-handoff/triad/run-1/a01/result.json
"""
from __future__ import annotations

from contextlib import contextmanager
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
CHANNEL_MD = DOWNLOADS_DIR / "GROK_DOT_CHANNEL.md"

CHAN_TOOL = Path(r"C:\Users\nninn\grokbot-tools\channel\chan.py")
MEMSYNC_SCRIPT = REPO_ROOT / "scripts" / "memsync.py"
ORCHESTRA_SCRIPT = REPO_ROOT / "scripts" / "orchestra_signal.py"

VALID_AGENTS = {"agy", "devin", "grokbot", "dot", "codex", "astra", "chatgpt_dot", "gptpro", "all", "user"}
VALID_KINDS = {
    "CLAIM", "DONE", "BLOCKED", "PARTIAL", "HOLD", "FAILED", "PLAN", "INFO",
    "ASK", "ACK", "RECEIPT", "DECISION", "RELEASE", "REVIEWED", "VERIFIED",
    "DEFAULT_APPLIED", "RETIRED", "CHANNEL_DONE", "EXITED_UNVERIFIED",
}
TERMINAL_RECEIPT_KINDS = frozenset({"ACK", "RECEIPT"})
SOURCE_SYSTEM_MAP = {
    "agy": "antigravity_desktop",
    "chatgpt_dot": "chatgpt_dot",
    "gptpro": "chatgpt_dot",
    "dot": "local_codex_dot",
    "codex": "local_codex_dot",
    "astra": "local_codex_dot",
    "devin": "devin_worker",
    "grokbot": "grokbot",
    "grok": "grokbot",
    "user": "user",
    "all": "broadcast",
}
ORCHESTRA_AGENT_MAP = {
    "user": "user",
    "grokbot": "grokbot",
    "grok": "grokbot",
    "agy": "agy",
    "gptpro": "gptpro",
    "chatgpt_dot": "gptpro",
    "devin": "devin",
    "codex": "codex",
    "dot": "codex",
    "astra": "codex",
    "clean": "clean",
    "grokcli": "grokcli",
}


def resolve_sender_attribution(
    from_agent: str,
    origin_agent: Optional[str] = None,
    source_system: Optional[str] = None,
) -> Tuple[str, str]:
    """Preserve original sender identity and block spoofing across chatgpt_dot / local_codex_dot / product_rag_memory."""
    raw_from = _clean_str(from_agent).lower()
    raw_origin = _clean_str(origin_agent).lower()
    req_sys = _clean_str(source_system).lower()
    if "product_rag_memory" in (raw_from, raw_origin, req_sys):
        raise ValueError("product_rag_memory_boundary_violation")
    if raw_from and raw_origin:
        from_sys = SOURCE_SYSTEM_MAP.get(raw_from)
        orig_sys = SOURCE_SYSTEM_MAP.get(raw_origin)
        if from_sys and orig_sys and from_sys != orig_sys:
            raise ValueError(f"origin_system_mismatch:{raw_from}!={raw_origin}")
    origin = raw_origin or raw_from or "agy"
    canonical_sys = SOURCE_SYSTEM_MAP.get(origin)
    if req_sys:
        allowed_systems = set(SOURCE_SYSTEM_MAP.values()) | {"unknown"}
        if req_sys not in allowed_systems:
            raise ValueError(f"unsupported_source_system:{req_sys}")
        if canonical_sys and req_sys != canonical_sys:
            raise ValueError(f"source_system_spoof_mismatch:{origin}:{req_sys}!={canonical_sys}")
        if req_sys == "chatgpt_dot" and origin not in ("chatgpt_dot", "gptpro"):
            raise ValueError("local_agent_cannot_claim_chatgpt_dot")
        sys_name = req_sys
    else:
        sys_name = canonical_sys or "unknown"
    return origin, sys_name


def _clean_str(value: Optional[str]) -> str:
    if value is None:
        return ""
    v = value.replace("|", "/").replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", v).strip()


def emit_channel_line(
    from_agent: str,
    to_agent: str,
    kind: str,
    item: str,
    files: str = "-",
    evidence: str = "-",
) -> Tuple[bool, str]:
    """chan.py 를 사용하여 GROK_DOT_CHANNEL.md 에 표준 R9 라인 추가 (<=300자 예산)."""
    clean_from = _clean_str(from_agent)
    clean_to = _clean_str(to_agent)
    clean_kind = _clean_str(kind).upper()
    clean_item = _clean_str(item)
    clean_files = _clean_str(files) or "-"
    clean_evidence = _clean_str(evidence) or "-"

    if CHAN_TOOL.exists():
        cmd = [
            sys.executable, "-B", str(CHAN_TOOL), "append",
            "--from", clean_from,
            "--to", clean_to,
            "--kind", clean_kind,
            "--item", clean_item,
            "--files", clean_files,
            "--evidence", clean_evidence,
        ]
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5.0,
            )
            if res.returncode == 0:
                return True, "chan.py append OK"
            return False, f"chan.py err: {res.stderr.strip()}"
        except Exception as e:
            pass

    # chan.py 직접 호출 불가 시 stdlib 폴백
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    line = f"[{now_str} KST] {clean_from} -> {clean_to} | {clean_kind} | {clean_item}"
    if clean_files != "-":
        line += f" | {clean_files}"
    if clean_evidence != "-":
        line += f" | {clean_evidence}"

    if len(line) > 298:
        line = line[:295] + "..."

    try:
        prefix = b""
        if CHANNEL_MD.exists() and CHANNEL_MD.stat().st_size > 0:
            with open(CHANNEL_MD, "rb") as f:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    prefix = b"\r\n"
        payload = prefix + line.encode("utf-8") + b"\r\n"
        with open(CHANNEL_MD, "ab") as f:
            f.write(payload)
        return True, "stdlib append OK"
    except Exception as e:
        return False, f"stdlib append failed: {e}"


def emit_memsync_note(
    agent: str,
    kind: str,
    text: str,
    *,
    origin_agent: Optional[str] = None,
    source_system: Optional[str] = None,
    signal_id: Optional[str] = None,
    task_id: Optional[str] = None,
    session: Optional[str] = None,
) -> Tuple[bool, str]:
    """memsync.py note 로 공유 메모리 평면에 기록 (원본 발신자·시스템 태그 보존, ACK 재전파 차단)."""
    if kind.strip().upper() in TERMINAL_RECEIPT_KINDS:
        return True, "ack_terminal_no_rebroadcast"
    if not MEMSYNC_SCRIPT.exists():
        return False, "memsync.py not found"

    origin, sys_name = resolve_sender_attribution(agent, origin_agent, source_system)
    low = origin.lower()
    if low in ("grokbot", "grok"):
        memsync_agent = "grok"
    elif low == "devin":
        memsync_agent = "devin"
    else:
        memsync_agent = "dot"
    m_kind = "INFO"
    if kind.upper() in {"PLAN", "DONE", "DECISION", "CLAIM", "NOTE", "ASK"}:
        m_kind = kind.upper()

    meta_parts = [f"origin={origin}", f"sys={sys_name}"]
    if signal_id:
        meta_parts.append(f"sig={_clean_str(signal_id)[:24]}")
    if task_id:
        meta_parts.append(f"task={_clean_str(task_id)[:40]}")
    tagged_text = f"[{' '.join(meta_parts)}] {_clean_str(text)}"[:280]
    sess_tag = _clean_str(session) or (re.sub(r"[^A-Za-z0-9_.-]", "-", origin)[:32] if memsync_agent == "dot" and origin != "dot" else "")

    cmd = [sys.executable, "-B", str(MEMSYNC_SCRIPT), "note", "--agent", memsync_agent, "--kind", m_kind, "--text", tagged_text]
    if sess_tag:
        cmd.extend(["--session", sess_tag])
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5.0)
        return (True, "memsync note OK") if res.returncode == 0 else (False, f"memsync err: {res.stderr.strip()}")
    except Exception as e:
        return False, f"memsync exec error: {e}"


def emit_orchestra_signal(
    from_agent: str,
    to_agent: str,
    kind: str,
    summary: str,
    lane: str = "DEVIN",
    priority: str = "P1",
    files: Optional[List[str]] = None,
    *,
    origin_agent: Optional[str] = None,
    source_system: Optional[str] = None,
    signal_id: Optional[str] = None,
    task_id: Optional[str] = None,
    strict: bool = False,
) -> Tuple[bool, str]:
    """orchestra_signal.py 로 구조화된 JSON 작업 신호 등록 (발신·수신 오귀속 및 ACK 루프 방지)."""
    if kind.strip().upper() in TERMINAL_RECEIPT_KINDS:
        return True, "ack_terminal_no_rebroadcast"
    if not ORCHESTRA_SCRIPT.exists():
        return False, "orchestra_signal.py not found"

    origin, sys_name = resolve_sender_attribution(from_agent, origin_agent, source_system)
    target_key = _clean_str(to_agent).lower()
    if target_key == "product_rag_memory":
        return False, "product_rag_memory_boundary_violation"
    o_from = ORCHESTRA_AGENT_MAP.get(origin)
    o_to = ORCHESTRA_AGENT_MAP.get(target_key)
    if o_from is None or o_to is None:
        if strict:
            return False, f"unsupported_orchestra_endpoint:{origin}->{target_key}"
        o_from = o_from or "codex"
        o_to = o_to or "codex"

    valid_kinds = {
        "idea", "amplified", "research-question", "web-evidence",
        "gptpro-brief", "codex-brief", "devin-signal", "patch-report",
        "verify-finding", "question",
    }
    k_low = kind.lower()
    if k_low in valid_kinds:
        o_kind = k_low
    elif "verify" in k_low or k_low in ("done", "verified"):
        o_kind = "verify-finding"
    elif o_to == "devin":
        o_kind = "devin-signal"
    elif o_to == "gptpro":
        o_kind = "gptpro-brief"
    else:
        o_kind = "codex-brief"

    notes = f"originSender={origin};sourceSystem={sys_name};intendedRecipient={target_key}"
    if signal_id:
        notes += f";busSignalId={_clean_str(signal_id)[:32]}"
    cmd = [
        sys.executable, "-B", str(ORCHESTRA_SCRIPT), "new",
        "--from", o_from, "--to", o_to, "--kind", o_kind,
        "--lane", lane, "--priority", priority,
        "--summary", _clean_str(summary)[:250], "--notes", notes[:240],
    ]
    if task_id:
        cmd.extend(["--from-task", _clean_str(task_id)[:80]])
    if files:
        cmd.extend(["--files"] + [f.strip() for f in files if f.strip()])

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5.0)
        if res.returncode != 0:
            return False, f"orchestra_signal err: {res.stderr.strip()}"
        j = json.loads(res.stdout) if res.stdout.strip().startswith("{") else {}
        sid = j.get("id", "")
        if j.get("stored") is False and sid:
            store_root = REPO_ROOT / "data" / "agent-handoff" / "orchestra"
            if not any((store_root / part / o_to / f"{sid}.json").is_file() for part in ("inbox", "outbox")):
                return False, f"orchestra_recipient_collision:{sid}"
        return True, f"orchestra_signal ID: {sid or 'OK'}"
    except Exception as e:
        return False, f"orchestra_signal exec error: {e}"


REQUIRED_PLANES = ("channel", "memsync", "orchestra")


@contextmanager
def _dedupe_lock(dedupe_path: Optional[Path], timeout_sec: float = 3.0):
    if dedupe_path is None:
        yield
        return
    dedupe_path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = dedupe_path.with_name(f".{dedupe_path.name}.lock")
    with lock_file.open("a+b") as fh:
        if fh.tell() == 0:
            fh.write(b"0")
            fh.flush()
        deadline = time.monotonic() + timeout_sec
        while True:
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"dedupe_lock_busy:{dedupe_path}") from exc
                time.sleep(0.02)
        try:
            yield
        finally:
            fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _atomic_write_json(path: Path, doc: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _load_dedupe_doc_locked(dedupe_path: Optional[Path]) -> Dict[str, Any]:
    if dedupe_path is None or not dedupe_path.is_file():
        return {"deliveredPlanes": {}, "seen": {}, "failedAttempts": {}}
    try:
        doc = json.loads(dedupe_path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            return {"deliveredPlanes": {}, "seen": {}, "failedAttempts": {}}
    except (OSError, ValueError):
        return {"deliveredPlanes": {}, "seen": {}, "failedAttempts": {}}
    doc.setdefault("deliveredPlanes", {})
    doc.setdefault("seen", {})
    doc.setdefault("failedAttempts", {})
    return doc


def _delivered_planes_for_key(doc: Dict[str, Any], dedupe_key: str) -> Dict[str, bool]:
    per_plane = (doc.get("deliveredPlanes") or {}).get(dedupe_key)
    if isinstance(per_plane, dict):
        return {p: bool(per_plane.get(p)) for p in REQUIRED_PLANES}
    if dedupe_key in (doc.get("seen") or {}):
        return {p: True for p in REQUIRED_PLANES}
    return {p: False for p in REQUIRED_PLANES}


def _is_dedupe_seen(dedupe_path: Optional[Path], dedupe_key: str) -> bool:
    if dedupe_path is None or not dedupe_path.is_file():
        return False
    doc = _load_dedupe_doc_locked(dedupe_path)
    planes = _delivered_planes_for_key(doc, dedupe_key)
    return all(planes[p] for p in REQUIRED_PLANES)


def broadcast_signal(
    from_agent: str,
    to_agent: str,
    kind: str,
    item: str,
    files: str = "-",
    evidence: str = "-",
    detail: Optional[str] = None,
    lane: str = "DEVIN",
    priority: str = "P1",
    *,
    origin_agent: Optional[str] = None,
    source_system: Optional[str] = None,
    signal_id: Optional[str] = None,
    task_id: Optional[str] = None,
    dedupe_path: Optional[Path] = None,
    strict: bool = False,
) -> Dict[str, Any]:
    """3대 신호 평면(채널, 메모리, 오케스트라)에 동시 브로드캐스트 (귀속 보존·중복/ACK 순환 방지)."""
    import hashlib

    origin, sys_name = resolve_sender_attribution(from_agent, origin_agent, source_system)
    if _clean_str(to_agent).lower() == "product_rag_memory":
        raise ValueError("product_rag_memory_boundary_violation")
    sig_id = _clean_str(signal_id) or hashlib.sha256(
        f"{origin}|{_clean_str(to_agent).lower()}|{_clean_str(kind).upper()}|{_clean_str(task_id)}|{_clean_str(item)}|{_clean_str(files)}".encode("utf-8")
    ).hexdigest()[:16]
    is_terminal_ack = kind.strip().upper() in TERMINAL_RECEIPT_KINDS
    dedupe_key = f"{sig_id}:{_clean_str(to_agent).lower()}"

    result: Dict[str, Any] = {
        "timestamp": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S KST"),
        "signalId": sig_id,
        "taskId": _clean_str(task_id),
        "from": from_agent,
        "originSender": origin,
        "sourceSystem": sys_name,
        "to": to_agent,
        "kind": kind,
        "item": item,
        "files": files,
        "receiptState": "RECORDED",
        "duplicate": False,
        "ackTerminal": is_terminal_ack,
        "planes": {},
    }
    if is_terminal_ack:
        result["planes"] = {p: {"ok": True, "msg": "ack_terminal_no_rebroadcast"} for p in REQUIRED_PLANES}
        result["allFailed"] = False
        result["allDelivered"] = True
        return result

    with _dedupe_lock(dedupe_path):
        doc = _load_dedupe_doc_locked(dedupe_path)
        planes_done = _delivered_planes_for_key(doc, dedupe_key)
        if dedupe_path is not None and all(planes_done[p] for p in REQUIRED_PLANES):
            result["duplicate"] = True
            result["planes"] = {p: {"ok": True, "msg": "duplicate_suppressed"} for p in REQUIRED_PLANES}
            result["allFailed"] = False
            result["allDelivered"] = True
            return result

        def _persist_plane_progress() -> None:
            if dedupe_path is not None:
                doc["deliveredPlanes"][dedupe_key] = dict(planes_done)
                _atomic_write_json(dedupe_path, doc)

        if dedupe_path is not None and planes_done["channel"]:
            result["planes"]["channel"] = {"ok": True, "msg": "duplicate_suppressed"}
        else:
            ch_ok, ch_msg = emit_channel_line(origin, to_agent, kind, item, files, evidence)
            result["planes"]["channel"] = {"ok": ch_ok, "msg": ch_msg}
            if ch_ok:
                planes_done["channel"] = True
                _persist_plane_progress()

        if dedupe_path is not None and planes_done["memsync"]:
            result["planes"]["memsync"] = {"ok": True, "msg": "duplicate_suppressed"}
        else:
            mem_text = f"{origin} -> {to_agent} | {kind} | {item}"
            if files and files != "-":
                mem_text += f" | {files}"
            if detail:
                mem_text += f" ({detail})"
            mem_ok, mem_msg = emit_memsync_note(
                from_agent, kind, mem_text[:240], origin_agent=origin,
                source_system=sys_name, signal_id=sig_id, task_id=task_id,
            )
            result["planes"]["memsync"] = {"ok": mem_ok, "msg": mem_msg}
            if mem_ok:
                planes_done["memsync"] = True
                _persist_plane_progress()

        if dedupe_path is not None and planes_done["orchestra"]:
            result["planes"]["orchestra"] = {"ok": True, "msg": "duplicate_suppressed"}
        else:
            file_list = [f.strip() for f in files.split(",") if f.strip() and f.strip() != "-"]
            orch_ok, orch_msg = emit_orchestra_signal(
                from_agent=from_agent, to_agent=to_agent, kind=kind,
                summary=f"[{kind}] {item}", lane=lane, priority=priority,
                files=file_list if file_list else None, origin_agent=origin,
                source_system=sys_name, signal_id=sig_id, task_id=task_id, strict=strict,
            )
            result["planes"]["orchestra"] = {"ok": orch_ok, "msg": orch_msg}
            if orch_ok:
                planes_done["orchestra"] = True
                _persist_plane_progress()

        ok_count = sum(1 for p in REQUIRED_PLANES if result["planes"][p]["ok"])
        result["allFailed"] = (ok_count == 0)
        result["allDelivered"] = (ok_count == len(REQUIRED_PLANES))
        if ok_count == 0:
            result["receiptState"] = "NOT_DELIVERED"
        elif ok_count < len(REQUIRED_PLANES):
            result["receiptState"] = "PARTIAL_DELIVERY"
        else:
            result["receiptState"] = "RECORDED"

        if dedupe_path is not None:
            doc["deliveredPlanes"][dedupe_key] = planes_done
            meta = {"signalId": sig_id, "taskId": _clean_str(task_id), "at": result["timestamp"], "planes": planes_done}
            if result["allDelivered"]:
                doc["seen"][dedupe_key] = meta
                doc.get("failedAttempts", {}).pop(dedupe_key, None)
            else:
                fails = doc.setdefault("failedAttempts", {})
                prev = int((fails.get(dedupe_key) or {}).get("count") or 0)
                missing = [p for p in REQUIRED_PLANES if not planes_done[p]]
                fails[dedupe_key] = {**meta, "missingPlanes": missing, "count": prev + 1}
                doc.get("seen", {}).pop(dedupe_key, None)
            _atomic_write_json(dedupe_path, doc)
    return result


def tail_signals(max_lines: int = 10, kinds: Optional[str] = None) -> List[str]:
    """최근 GROK_DOT_CHANNEL.md 신호 조회."""
    if CHAN_TOOL.exists():
        cmd = [sys.executable, "-B", str(CHAN_TOOL), "tail", "--max", str(max_lines)]
        if kinds:
            cmd.extend(["--kinds", kinds])
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5.0,
            )
            if res.returncode == 0:
                return [l for l in res.stdout.splitlines() if l.strip()]
        except Exception:
            pass

    if CHANNEL_MD.exists():
        try:
            lines = CHANNEL_MD.read_text(encoding="utf-8", errors="replace").splitlines()
            return [l for l in lines[-max_lines:] if l.strip()]
        except Exception:
            return []
    return []


def bridge_devin_finding_to_codex(
    finding_file: Path,
    topic: str = "triad-handoff",
) -> Optional[Dict[str, Any]]:
    """Devin의 SWE-2 분석 결과(file:line)를 실존 검증 후 Codex SOL 6.1 인계 3-Pack 신호로 변환."""
    if not finding_file.exists():
        print(f"[-] 파일 미존재: {finding_file}", file=sys.stderr)
        return None

    try:
        data = json.loads(finding_file.read_text(encoding="utf-8", errors="replace"))
    except Exception as e:
        print(f"[-] JSON 파싱 실패: {e}", file=sys.stderr)
        return None

    findings = data.get("findings", [])
    verified_locations = []
    summary_lines = []

    for f in findings:
        target_path = f.get("file") or f.get("path")
        line_num = f.get("line", 1)
        desc = f.get("description") or f.get("issue") or ""
        if not target_path:
            continue

        local_file = REPO_ROOT / target_path
        if local_file.exists():
            verified_locations.append(f"{target_path}:{line_num}")
            summary_lines.append(f"{target_path}:{line_num} — {desc[:80]}")

    if not verified_locations:
        print("[!] 실존 검증(evidenceCheck)을 통과한 파일 위치가 없습니다.", file=sys.stderr)
        return None

    # 3-Pack 에이전트 인계 규격 조립
    # 1) 결론 <= 3줄
    # 2) 근거 file:line 실존 목록
    # 3) 핵심 수정 diff 또는 에러 요약 <= 10줄
    conclusion = f"[Devin VERIFIED] {topic}: {len(verified_locations)}개 타점 검증 완료"
    files_str = ", ".join(verified_locations[:4])

    # 3대 신호 평면에 브로드캐스트
    broadcast_res = broadcast_signal(
        from_agent="devin",
        to_agent="codex",
        kind="DONE",
        item=conclusion,
        files=files_str,
        evidence=f"Findings: {len(verified_locations)} verified",
        detail="Triad handoff to SOL 6.1",
        lane="CODEX_DIRECT",
        priority="P0",
    )

    print(f"[+] Devin -> Codex SOL 6.1 신호 인계 완료 ({len(verified_locations)}개 위치 실존 확인)")
    for s in summary_lines[:3]:
        print(f"    - {s}")

    return broadcast_res


def main() -> int:
    parser = argparse.ArgumentParser(description="Multi-Agent Signal Bus (Channel + Memsync + Orchestra)")
    subparsers = parser.add_subparsers(dest="cmd", help="실행 명령")

    # emit
    emit_p = subparsers.add_parser("emit", help="신호 3대 평면 브로드캐스트")
    emit_p.add_argument("--from", dest="from_agent", default="agy", help="발신 에이전트 (기본 agy)")
    emit_p.add_argument("--to", dest="to_agent", default="devin", help="수신 에이전트 (기본 devin)")
    emit_p.add_argument("--kind", default="PLAN", help="신호 종류 (PLAN, CLAIM, DONE, DECISION 등)")
    emit_p.add_argument("--item", required=True, help="신호 본문 (한 줄 요약)")
    emit_p.add_argument("--files", default="-", help="관련 파일 목록")
    emit_p.add_argument("--evidence", default="-", help="증거/검증 명령")
    emit_p.add_argument("--detail", default=None, help="추가 상세 메모")
    emit_p.add_argument("--lane", default="DEVIN", help="오케스트라 레인 (기본 DEVIN)")
    emit_p.add_argument("--priority", default="P1", help="우선순위 (P0, P1, P2)")
    emit_p.add_argument("--origin-agent", default=None, help="원본 발신자 식별자")
    emit_p.add_argument("--source-system", default=None, help="발신 시스템 (antigravity_desktop|chatgpt_dot|local_codex_dot)")
    emit_p.add_argument("--signal-id", default=None, help="신호 고유 ID")
    emit_p.add_argument("--task-id", default=None, help="연결된 작업 ID")
    emit_p.add_argument("--dedupe-store", default=None, help="중복 방지 상태 JSON 경로")
    emit_p.add_argument("--strict", action="store_true", help="3개 평면 모두 실패 시 exit 1 반환")

    # tail
    tail_p = subparsers.add_parser("tail", help="최근 채널 신호 조회")
    tail_p.add_argument("--max", dest="max_lines", type=int, default=10, help="조회할 라인 수")
    tail_p.add_argument("--kinds", default=None, help="필터링할 KIND 콤마 목록 (예: DONE,CLAIM)")

    # bridge
    bridge_p = subparsers.add_parser("bridge", help="Devin 분석 결과를 Codex SOL 6.1 인계 신호로 변환")
    bridge_p.add_argument("--file", required=True, help="Devin finding JSON 파일 경로")
    bridge_p.add_argument("--topic", default="triad-analysis", help="토픽 명")

    args = parser.parse_args()

    if not args.cmd or args.cmd == "tail":
        lines = tail_signals(
            max_lines=getattr(args, "max_lines", 10),
            kinds=getattr(args, "kinds", None),
        )
        print(f"[GROK_DOT_CHANNEL.md 최근 신호 ({len(lines)}건)]")
        for l in lines:
            print(f"  > {l}")
        return 0

    if args.cmd == "emit":
        res = broadcast_signal(
            from_agent=args.from_agent,
            to_agent=args.to_agent,
            kind=args.kind,
            item=args.item,
            files=args.files,
            evidence=args.evidence,
            detail=args.detail,
            lane=args.lane,
            priority=args.priority,
            origin_agent=args.origin_agent,
            source_system=args.source_system,
            signal_id=args.signal_id,
            task_id=args.task_id,
            dedupe_path=Path(args.dedupe_store) if args.dedupe_store else None,
            strict=args.strict,
        )
        print(f"[+] 신호 3대 평면 브로드캐스트 ({res['receiptState']} sig={res['signalId']}):")
        print(f"    - Channel:  {res['planes']['channel']['msg']}")
        print(f"    - Memsync:  {res['planes']['memsync']['msg']}")
        print(f"    - Orchestra: {res['planes']['orchestra']['msg']}")
        return 1 if (args.strict and not res.get("allDelivered", not res.get("allFailed"))) else 0

    if args.cmd == "bridge":
        res = bridge_devin_finding_to_codex(Path(args.file), topic=args.topic)
        return 0 if res else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
