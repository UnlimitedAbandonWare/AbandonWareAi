#!/usr/bin/env python3
"""agent_clean_bak_residue.py — .bak 찌꺼기 파일 자동 격리 정리 도구.

과거 에이전트 수정 과정에서 누적된 비효율적인 .bak* 잔여 파일(기본 scope: scripts/ 최상위,
확장 scope tree: main/java, main/resources, scripts, docs 재귀)과 0바이트 고아 파일을
안전하게 탐지하여 var/quarantine/<scope>_bak_<timestamp>/ 아래 리포 상대경로 구조로 이동하고
복원 스크립트(restore.ps1)를 생성합니다.

Usage:
  python -B scripts/agent_clean_bak_residue.py --dry-run            # 정리 대상 목록 및 크기 확인 (기본)
  python -B scripts/agent_clean_bak_residue.py --apply              # scripts/ 안전 격리 실행 + 복원 스크립트
  python -B scripts/agent_clean_bak_residue.py --scope tree --apply # 트리 전역 .bak 잔여물 안전 격리
  python -B scripts/agent_clean_bak_residue.py --status             # 현재 잔여물 상태 점검(JSON)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
QUARANTINE_BASE = REPO_ROOT / "var" / "quarantine"
# [WHY 2026-11-11] tree scope: 지시된 4개 디렉터리만 재귀 스캔 — var/data/build 등
# 비대상 구역의 .bak(격리본·증거 산출물)은 건드리지 않는다.
TREE_SCOPE_DIRS = ("main/java", "main/resources", "scripts", "docs")


def iter_targets(scope: str):
    if scope == "tree":
        for rel in TREE_SCOPE_DIRS:
            base = REPO_ROOT / rel
            if not base.is_dir():
                continue
            for p in base.rglob("*"):
                if p.is_file():
                    yield p
    else:
        for p in SCRIPTS_DIR.iterdir():
            if p.is_file():
                yield p


def scan_residue(scope: str = "scripts") -> list[dict]:
    items = []
    for p in iter_targets(scope):
        name = p.name
        is_bak = ".bak" in name.lower()
        # [WHY 2026-11-10] 대문자 확장/접두(FOO.TMP, TEST_x.py)도 is_bak 와 같은
        # 소문자 정규화로 잡는다 — 대소문자 차이로 0바이트 고아가 누락됐다.
        # tree scope에서는 .bak 잔여물만 다룬다(지시 범위: 고아 파일은 scripts scope 전용).
        is_zero_byte_orphan = (scope == "scripts" and p.stat().st_size == 0
                               and ("test_" in name.lower() or "tmp" in name.lower() or ".bak" in name.lower()))
        if is_bak or is_zero_byte_orphan:
            stat = p.stat()
            items.append({
                "name": name,
                "path": str(p),
                "relPath": str(p.relative_to(REPO_ROOT)).replace("\\", "/"),
                "sizeBytes": stat.st_size,
                "reason": "bak_residue" if is_bak else "zero_byte_orphan",
                "modified": dt.datetime.fromtimestamp(stat.st_mtime).isoformat(),
            })
    items.sort(key=lambda x: x["relPath"])
    return items


def apply_quarantine(items: list[dict], scope: str = "scripts") -> dict:
    if not items:
        # [WHY 2026-11-10] 빈 잔여물에서도 main()의 apply 출력이 참조하는 키를
        # 전부 반환 — 누락 시 KeyError('restoreScript')로 exit 1 크래시했다.
        return {"action": "apply", "quarantinedCount": 0, "quarantineDir": None,
                "restoreScript": None, "manifest": None}

    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    target_qdir = QUARANTINE_BASE / f"{'tree' if scope == 'tree' else 'scripts'}_bak_{timestamp}"
    target_qdir.mkdir(parents=True, exist_ok=True)

    moved = []
    restore_lines = [
        "# Auto-generated restore script for quarantined bak residue",
        f"# Created at: {dt.datetime.now().isoformat()}",
        f"$SourceRoot = '{REPO_ROOT}'",
        f"$QDir = $PSScriptRoot",
        "",
    ]

    for item in items:
        src = Path(item["path"])
        # [WHY 2026-11-11] tree scope에서는 서로 다른 디렉터리의 동명 .bak이 충돌하므로
        # 리포 상대경로를 격리본에 그대로 미러링한다 — restore.ps1 도 같은 상대경로로 복원.
        rel_win = item["relPath"].replace("/", "\\")
        dst = target_qdir / item["relPath"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        moved.append(item["relPath"])
        restore_lines.append(f"Copy-Item -Path \"$QDir\\{rel_win}\" -Destination \"$SourceRoot\\{rel_win}\" -Force")

    manifest_path = target_qdir / "manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump({
            "timestamp": timestamp,
            "scope": scope,
            "count": len(moved),
            "files": items,
        }, f, indent=2, ensure_ascii=False)

    restore_ps1 = target_qdir / "restore.ps1"
    with open(restore_ps1, "w", encoding="utf-8") as f:
        f.write("\n".join(restore_lines) + "\n")

    return {
        "action": "apply",
        "quarantinedCount": len(moved),
        "quarantineDir": str(target_qdir),
        "restoreScript": str(restore_ps1),
        "manifest": str(manifest_path),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Clean up .bak and orphan files (scripts/ or repo tree scope)")
    parser.add_argument("--dry-run", action="store_true", default=True, help="Scan without moving files (default)")
    parser.add_argument("--apply", action="store_true", help="Apply quarantine move")
    parser.add_argument("--status", action="store_true", help="Output JSON status only")
    parser.add_argument("--scope", choices=["scripts", "tree"], default="scripts",
                        help="scripts=scripts/ top-level only (default); tree=main/java,main/resources,scripts,docs recursive")
    args = parser.parse_args(argv)

    items = scan_residue(args.scope)
    total_bytes = sum(i["sizeBytes"] for i in items)

    if args.status:
        print(json.dumps({
            "schemaVersion": "awx.clean-bak-residue.v1",
            "scope": args.scope,
            "foundCount": len(items),
            "totalSizeBytes": total_bytes,
            "items": items,
        }, indent=2, ensure_ascii=False))
        return 0

    if args.apply:
        result = apply_quarantine(items, args.scope)
        print(json.dumps({
            "schemaVersion": "awx.clean-bak-residue.v1",
            "status": "APPLIED",
            "scope": args.scope,
            "quarantinedCount": result["quarantinedCount"],
            "quarantineDir": result["quarantineDir"],
            "restoreScript": result["restoreScript"],
            "totalFreedBytes": total_bytes,
        }, indent=2, ensure_ascii=False))
        return 0

    # Dry-run default
    print(json.dumps({
        "schemaVersion": "awx.clean-bak-residue.v1",
        "status": "DRY_RUN",
        "scope": args.scope,
        "foundCount": len(items),
        "totalSizeBytes": total_bytes,
        "sample": [i["relPath"] for i in items[:10]],
        "advice": "Run with --apply to move these files to var/quarantine/ with a restore script.",
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
