#!/usr/bin/env python3
"""primitive_raw_flow.py - demo-1 원시성 기반 플랫파일/메모장 큐 & 초경량 워크플로우 러너 (Kestra 대체).

철학: 고전 게임(MUD, 로그라이크)의 플랫파일 DB 원리(순차 Append-Only O(1) 쓰기, 의존성 0,
메모장 notepad.exe 즉시 확인)를 워크플로우에 적용하여 Kestra/Airflow 등 무거운 서비스 없이
디렉토리 큐와 텍스트 저널만으로 초고속 상태 파이프라인을 운영한다.

기본 디렉토리: var/primitive-flow/
  - queue/   : 대기 중인 작업 (TXT / JSON)
  - running/ : 작업 중인 작업 (원자적 이동 os.replace로 선점)
  - done/    : 완료된 작업
  - failed/  : 실패한 작업 (사유 기록)
  - journal.jsonl : Append-Only 전체 이벤트 타임라인
  - archive/ : 컴팩션 시 보관 폴더
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def get_base_dir(custom_path: Optional[str] = None) -> Path:
    if custom_path:
        base = Path(custom_path)
    else:
        repo_root = Path(__file__).resolve().parent.parent
        base = repo_root / "var" / "primitive-flow"
    base.mkdir(parents=True, exist_ok=True)
    for sub in ("queue", "running", "done", "failed", "archive"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base


def now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def now_slug() -> str:
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]


def append_journal(base_dir: Path, event: str, task_id: str, meta: Optional[Dict[str, Any]] = None) -> None:
    journal_path = base_dir / "journal.jsonl"
    entry = {
        "timestamp": now_iso(),
        "event": event,
        "task_id": task_id,
        "meta": meta or {},
    }
    with open(journal_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def cmd_push(args: argparse.Namespace) -> int:
    base = get_base_dir(args.base_dir)
    slug = args.name.strip().replace(" ", "_").replace("/", "_").replace("\\", "_")
    task_id = f"TASK_{now_slug()}_{slug}"
    ext = ".json" if args.json_payload else ".txt"
    dest = base / "queue" / f"{task_id}{ext}"

    content = ""
    if args.file:
        src = Path(args.file)
        if not src.exists():
            print(f"[ERROR] Source file not found: {src}", file=sys.stderr)
            return 1
        content = src.read_text(encoding="utf-8")
    elif args.content:
        content = args.content
    elif args.json_payload:
        try:
            parsed = json.loads(args.json_payload)
            content = json.dumps(parsed, ensure_ascii=False, indent=2)
        except json.JSONDecodeError as e:
            print(f"[ERROR] Invalid JSON payload: {e}", file=sys.stderr)
            return 1
    else:
        content = f"# {task_id}\nCreated: {now_iso()}\nName: {args.name}\n"

    # 원자적 생성 (temp -> replace)
    tmp_path = base / "queue" / f".{task_id}.tmp"
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, dest)

    append_journal(base, "PUSHED", task_id, {"file": dest.name, "name": args.name})
    print(f"[OK] Task pushed: {dest.name}")
    return 0


def cmd_claim(args: argparse.Namespace) -> int:
    base = get_base_dir(args.base_dir)
    queue_dir = base / "queue"
    items = sorted([f for f in queue_dir.iterdir() if f.is_file() and not f.name.startswith(".")])
    if not items:
        if not args.quiet:
            print("[INFO] Queue is empty.")
        return 0

    target = items[0]
    task_id = target.stem
    running_path = base / "running" / target.name

    try:
        os.replace(target, running_path)
    except OSError as e:
        print(f"[WARN] Failed to claim {target.name} (race condition?): {e}", file=sys.stderr)
        return 2

    worker_id = args.worker or f"worker_{os.getpid()}"
    append_journal(base, "CLAIMED", task_id, {"worker": worker_id, "file": running_path.name})
    print(f"[CLAIMED] {task_id} -> {running_path.name} (worker={worker_id})")
    return 0


def cmd_complete(args: argparse.Namespace) -> int:
    base = get_base_dir(args.base_dir)
    running_dir = base / "running"
    candidates = list(running_dir.glob(f"*{args.task_id}*"))
    if not candidates:
        print(f"[ERROR] Running task not found matching: {args.task_id}", file=sys.stderr)
        return 1

    target = candidates[0]
    done_path = base / "done" / target.name
    os.replace(target, done_path)

    append_journal(base, "COMPLETED", target.stem, {"notes": args.notes or ""})
    print(f"[OK] Completed task: {target.name}")
    return 0


def cmd_fail(args: argparse.Namespace) -> int:
    base = get_base_dir(args.base_dir)
    running_dir = base / "running"
    candidates = list(running_dir.glob(f"*{args.task_id}*"))
    if not candidates:
        print(f"[ERROR] Running task not found matching: {args.task_id}", file=sys.stderr)
        return 1

    target = candidates[0]
    failed_path = base / "failed" / target.name
    os.replace(target, failed_path)

    err_file = base / "failed" / f"{target.stem}.err.txt"
    err_text = f"Timestamp: {now_iso()}\nReason: {args.reason or 'Unspecified failure'}\n"
    err_file.write_text(err_text, encoding="utf-8")

    append_journal(base, "FAILED", target.stem, {"reason": args.reason or "unknown"})
    print(f"[FAIL] Task moved to failed: {target.name} (err: {err_file.name})")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    base = get_base_dir(args.base_dir)
    counts = {}
    for stage in ("queue", "running", "done", "failed"):
        stage_dir = base / stage
        items = [f for f in stage_dir.iterdir() if f.is_file() and not f.name.startswith(".")]
        counts[stage] = len(items)

    print("=== Demo-1 Primitive Raw Flow Status ===")
    print(f"Base Directory: {base}")
    print(f"Queue (Pending): {counts['queue']}")
    print(f"Running (Leased): {counts['running']}")
    print(f"Done (Finished): {counts['done']}")
    print(f"Failed (Errors): {counts['failed']}")

    journal_path = base / "journal.jsonl"
    if journal_path.exists():
        size_kb = journal_path.stat().st_size / 1024.0
        lines = journal_path.read_text(encoding="utf-8").splitlines()
        print(f"\nJournal: {len(lines)} events ({size_kb:.2f} KB)")
        print("--- Recent Events (Last 5) ---")
        for line in lines[-5:]:
            print(f"  {line}")
    else:
        print("\nJournal: (Empty)")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    base = get_base_dir(args.base_dir)
    target_path: Optional[Path] = None

    if args.target.lower() in ("journal", "log"):
        target_path = base / "journal.jsonl"
    else:
        for stage in ("queue", "running", "done", "failed"):
            matches = list((base / stage).glob(f"*{args.target}*"))
            if matches:
                target_path = matches[0]
                break

    if not target_path or not target_path.exists():
        print(f"[ERROR] Inspect target not found: {args.target}", file=sys.stderr)
        return 1

    print(f"[INSPECT] Target file: {target_path}")
    if args.notepad:
        try:
            # 윈도우 메모장(notepad.exe) 즉시 호출
            subprocess.Popen(["notepad.exe", str(target_path)])
            print(f"[LAUNCHED] Opened in Notepad: {target_path.name}")
            return 0
        except Exception as e:
            print(f"[WARN] Failed to launch notepad.exe: {e}. Printing to console instead.")

    # 기본 콘솔 출력
    content = target_path.read_text(encoding="utf-8")
    print("--------------------------------------------------------------------------------")
    print(content[: args.max_bytes] if args.max_bytes else content)
    print("--------------------------------------------------------------------------------")
    return 0


def cmd_compact(args: argparse.Namespace) -> int:
    base = get_base_dir(args.base_dir)
    journal_path = base / "journal.jsonl"
    if not journal_path.exists():
        print("[INFO] No journal to compact.")
        return 0

    size_bytes = journal_path.stat().st_size
    archive_name = f"journal_snapshot_{now_slug()}.jsonl"
    archive_path = base / "archive" / archive_name

    # 원자적 스냅샷 생성
    shutil.copy2(journal_path, archive_path)
    # 현재 활성 저널을 초기화하고 요약 엔트리 하나 기록
    journal_path.write_text(
        json.dumps(
            {
                "timestamp": now_iso(),
                "event": "SNAPSHOT_COMPACTED",
                "task_id": "SYSTEM",
                "meta": {"archive": archive_name, "archived_bytes": size_bytes},
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"[OK] Compacted journal: archived {size_bytes} bytes -> {archive_path.name}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Demo-1 Primitive Raw Flow Orchestrator")
    parser.add_argument("--base-dir", help="Custom base directory (default: var/primitive-flow)")
    subparsers = parser.add_subparsers(dest="command")

    # push
    p_push = subparsers.add_parser("push", help="Push a new task to queue")
    p_push.add_argument("name", help="Task name or slug")
    p_push.add_argument("--content", help="Raw string content")
    p_push.add_argument("--file", help="File to read content from")
    p_push.add_argument("--json-payload", help="JSON string payload")

    # claim
    p_claim = subparsers.add_parser("claim", help="Claim next task from queue to running")
    p_claim.add_argument("--worker", help="Worker name or ID")
    p_claim.add_argument("--quiet", action="store_true", help="Suppress empty queue message")

    # complete
    p_comp = subparsers.add_parser("complete", help="Complete a running task")
    p_comp.add_argument("task_id", help="Task ID or substring")
    p_comp.add_argument("--notes", help="Completion notes")

    # fail
    p_fail = subparsers.add_parser("fail", help="Mark a running task as failed")
    p_fail.add_argument("task_id", help="Task ID or substring")
    p_fail.add_argument("--reason", help="Failure reason")

    # status
    subparsers.add_parser("status", help="Show current queue counts and journal tail")

    # inspect
    p_insp = subparsers.add_parser("inspect", help="Inspect a task or journal in console or Notepad")
    p_insp.add_argument("target", help="Task ID, filename, or 'journal'")
    p_insp.add_argument("--notepad", action="store_true", help="Open with Windows notepad.exe")
    p_insp.add_argument("--max-bytes", type=int, default=4000, help="Max bytes to print")

    # compact
    subparsers.add_parser("compact", help="Rotate and compact journal (Atomic WAL snapshot)")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return 0

    cmds = {
        "push": cmd_push,
        "claim": cmd_claim,
        "complete": cmd_complete,
        "fail": cmd_fail,
        "status": cmd_status,
        "inspect": cmd_inspect,
        "compact": cmd_compact,
    }
    return cmds[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
