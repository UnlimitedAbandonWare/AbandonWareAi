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

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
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

VALID_AGENTS = {"agy", "devin", "grokbot", "dot", "codex", "astra", "all", "user"}
VALID_KINDS = {
    "CLAIM", "DONE", "BLOCKED", "PARTIAL", "HOLD", "FAILED", "PLAN", "INFO",
    "ASK", "ACK", "DECISION", "RELEASE", "REVIEWED", "VERIFIED",
    "DEFAULT_APPLIED", "RETIRED", "CHANNEL_DONE", "EXITED_UNVERIFIED",
}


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
) -> Tuple[bool, str]:
    """memsync.py note 로 공유 메모리 평면에 기록 (dot/grok 연동)."""
    if not MEMSYNC_SCRIPT.exists():
        return False, "memsync.py not found"

    # memsync CLI agent 매핑: agy/codex/astra -> dot, grokbot -> grok
    memsync_agent = "grok" if agent.lower() == "grokbot" else "dot"
    m_kind = "INFO"
    if kind.upper() in {"PLAN", "DONE", "DECISION", "CLAIM", "NOTE", "ASK", "ACK"}:
        m_kind = kind.upper()

    clean_text = _clean_str(text)
    cmd = [
        sys.executable, "-B", str(MEMSYNC_SCRIPT), "note",
        "--agent", memsync_agent,
        "--kind", m_kind,
        "--text", clean_text,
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
            return True, "memsync note OK"
        return False, f"memsync err: {res.stderr.strip()}"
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
) -> Tuple[bool, str]:
    """orchestra_signal.py 로 구조화된 JSON 작업 신호 등록."""
    if not ORCHESTRA_SCRIPT.exists():
        return False, "orchestra_signal.py not found"

    # 유효한 from 매핑
    valid_from = {"user", "grokbot", "agy", "gptpro", "devin", "codex", "clean", "grokcli"}
    o_from = from_agent.lower()
    if o_from not in valid_from:
        o_from = "agy"

    # 유효한 kind 매핑
    valid_kinds = {
        "idea", "amplified", "research-question", "web-evidence",
        "gptpro-brief", "codex-brief", "devin-signal", "patch-report",
        "verify-finding", "question"
    }
    o_kind = "devin-signal"
    if kind.lower() in valid_kinds:
        o_kind = kind.lower()
    elif "brief" in kind.lower():
        o_kind = "codex-brief" if to_agent == "codex" else "devin-signal"
    elif "verify" in kind.lower():
        o_kind = "verify-finding"

    cmd = [
        sys.executable, "-B", str(ORCHESTRA_SCRIPT), "new",
        "--from", o_from,
        "--to", to_agent.lower(),
        "--kind", o_kind,
        "--lane", lane,
        "--priority", priority,
        "--summary", _clean_str(summary)[:250],
    ]
    if files:
        cmd.extend(["--files"] + [f.strip() for f in files if f.strip()])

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
            # ID 추출 시도
            try:
                j = json.loads(res.stdout)
                return True, f"orchestra_signal ID: {j.get('id', 'OK')}"
            except Exception:
                return True, "orchestra_signal new OK"
        return False, f"orchestra_signal err: {res.stderr.strip()}"
    except Exception as e:
        return False, f"orchestra_signal exec error: {e}"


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
) -> Dict[str, Any]:
    """3대 신호 평면(채널, 메모리, 오케스트라)에 동시 브로드캐스트."""
    result: Dict[str, Any] = {
        "timestamp": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S KST"),
        "from": from_agent,
        "to": to_agent,
        "kind": kind,
        "item": item,
        "files": files,
        "planes": {},
    }

    # 1. 채널 평면 (GROK_DOT_CHANNEL.md)
    ch_ok, ch_msg = emit_channel_line(from_agent, to_agent, kind, item, files, evidence)
    result["planes"]["channel"] = {"ok": ch_ok, "msg": ch_msg}

    # 2. 공유 메모리 평면 (memsync.py)
    mem_text = f"{from_agent} -> {to_agent} | {kind} | {item}"
    if files and files != "-":
        mem_text += f" | {files}"
    if detail:
        mem_text += f" ({detail})"
    mem_ok, mem_msg = emit_memsync_note(from_agent, kind, mem_text[:280])
    result["planes"]["memsync"] = {"ok": mem_ok, "msg": mem_msg}

    # 3. 오케스트라 신호 평면 (orchestra_signal.py)
    file_list = [f.strip() for f in files.split(",") if f.strip() and f.strip() != "-"]
    orch_summary = f"[{kind}] {item}"
    orch_ok, orch_msg = emit_orchestra_signal(
        from_agent=from_agent,
        to_agent=to_agent,
        kind="devin-signal" if to_agent == "devin" else "codex-brief",
        summary=orch_summary,
        lane=lane,
        priority=priority,
        files=file_list if file_list else None,
    )
    result["planes"]["orchestra"] = {"ok": orch_ok, "msg": orch_msg}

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
        )
        print(f"[+] 신호 3대 평면 브로드캐스트 완료:")
        print(f"    - Channel:  {res['planes']['channel']['msg']}")
        print(f"    - Memsync:  {res['planes']['memsync']['msg']}")
        print(f"    - Orchestra: {res['planes']['orchestra']['msg']}")
        return 0

    if args.cmd == "bridge":
        res = bridge_devin_finding_to_codex(Path(args.file), topic=args.topic)
        return 0 if res else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
