# -*- coding: utf-8 -*-
"""agy_tool_evolution_gate.py -- Antigravity Tool Evolution & Collision Quarantine Engine.

Detects, audits, and safely prunes unused and conflicting tools/skills across Antigravity
and demo-1 workspaces. Ensures lossless rollbacks, preimage logging, and evolutionary improvements.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
AGY_SKILLS_DIR = Path.home() / ".gemini" / "antigravity" / "skills"
AGY_QUARANTINE_DIR = ROOT_DIR / "data" / "agent-handoff" / "agy-quarantine"
HANDOFF_DIR = ROOT_DIR / "data" / "agent-handoff" / "agy-tool-evolution"

# Hard boundary: isolation to Antigravity / quarantine directories only.
# Codex, Sol 6.2, Grok, and demo-1/scripts remain protected against unintended quarantines.
FORBIDDEN_PROTECTED_ROOTS = [
    Path(r"C:\Users\nninn\.codex"),
    Path(r"C:\AbandonWare\demo-1\demo-1\src\scripts"),
    Path(r"C:\AbandonWare\demo-1\demo-1\src\.agents"),
    Path(r"C:\Users\nninn\grokbot-tools\agent-pool"),
    Path(r"C:\Users\nninn\grokbot-tools\codex-dispatch"),
    Path(r"C:\Users\nninn\grokbot-tools\auto-route"),
    Path(r"C:\Users\nninn\grokbot-tools\live-state"),
    Path(r"C:\Users\nninn\grokbot-tools\perfect-cube"),
]

def assert_boundary_safe(target_path: Path):
    resolved = target_path.resolve()
    for forbidden in FORBIDDEN_PROTECTED_ROOTS:
        try:
            f_resolved = forbidden.resolve()
        except OSError:
            continue
        if resolved == f_resolved or f_resolved in resolved.parents:
            raise PermissionError(f"[BOUNDARY VIOLATION] Refusing to touch protected agent path: {resolved}")


def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return "unreadable"

def hash_dir(path: Path) -> dict[str, str]:
    hashes = {}
    for root, _, files in os.walk(path):
        for f in files:
            fp = Path(root) / f
            rel = fp.relative_to(path).as_posix()
            hashes[rel] = hash_file(fp)
    return hashes

def scan_collisions(skills_dir: Path | None = None) -> list[dict]:
    skills_root = skills_dir or AGY_SKILLS_DIR
    if not skills_root.exists():
        return []
    items = sorted(os.listdir(skills_root))
    grokbots = [x for x in items if x.startswith("grokbot-")]
    canonical = [x for x in items if not x.startswith("grokbot-")]
    
    collisions = []
    for g in grokbots:
        target_name = g.replace("grokbot-", "")
        for c in canonical:
            if c == target_name or c.replace("demo-1", "demo1") == target_name or c.replace("demo1", "demo-1") == target_name:
                gp = skills_root / g
                cp = skills_root / c
                collisions.append({
                    "legacy_name": g,
                    "legacy_path": str(gp),
                    "canonical_name": c,
                    "canonical_path": str(cp),
                    "reason": "Redundant grokbot prefix duplicate shadowing modern demo1 skill"
                })
                break
    return collisions

def execute_quarantine(
    dry_run: bool = False,
    skills_dir: Path | None = None,
    quarantine_dir: Path | None = None,
) -> dict:
    collisions = scan_collisions(skills_dir=skills_dir)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    target_qdir = (quarantine_dir or AGY_QUARANTINE_DIR) / f"quarantine_{timestamp}"
    
    receipt = {
        "timestamp": timestamp,
        "dry_run": dry_run,
        "total_candidates": len(collisions),
        "quarantined": [],
        "quarantine_dir": str(target_qdir),
        "restore_script": str(target_qdir / "restore.ps1")
    }
    
    if not collisions:
        print("[Evolution Gate] No conflicting skills detected. Clean baseline.")
        return receipt

    if not dry_run:
        target_qdir.mkdir(parents=True, exist_ok=True)
        manifest = {}

    for c in collisions:
        src = Path(c["legacy_path"])
        assert_boundary_safe(src)
        dest = target_qdir / c["legacy_name"]
        item_hashes = hash_dir(src)
        
        entry = {
            "name": c["legacy_name"],
            "original_path": str(src),
            "quarantine_path": str(dest),
            "canonical_active": c["canonical_name"],
            "files_count": len(item_hashes),
            "hashes": item_hashes
        }
        
        if not dry_run:
            manifest[c["legacy_name"]] = entry
            shutil.move(str(src), str(dest))
            print(f"[Quarantined] {c['legacy_name']} -> {dest}")
        else:
            print(f"[Dry-Run] Would quarantine: {c['legacy_name']} (shadows {c['canonical_name']})")
            
        receipt["quarantined"].append(entry)

    if not dry_run:
        manifest_file = target_qdir / "preimage_manifest.json"
        with open(manifest_file, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
            
        # Write standalone restore script
        restore_ps1 = target_qdir / "restore.ps1"
        with open(restore_ps1, "w", encoding="utf-8") as f:
            f.write("# Standalone Lossless Rollback Script\n")
            f.write("$manifest = Get-Content (Join-Path $PSScriptRoot 'preimage_manifest.json') | ConvertFrom-Json\n")
            f.write("foreach ($item in $manifest.PSObject.Properties) {\n")
            f.write("    $val = $item.Value\n")
            f.write("    Write-Host ('Restoring: ' + $val.name + ' -> ' + $val.original_path)\n")
            f.write("    Move-Item -Path $val.quarantine_path -Destination $val.original_path -Force\n")
            f.write("}\n")
            f.write("Write-Host 'Rollback complete.'\n")

    return receipt

def main():
    parser = argparse.ArgumentParser(description="Antigravity Tool Evolution Gate")
    parser.add_argument("--dry-run", action="store_true", help="Audit without moving files")
    parser.add_argument("--quarantine", action="store_true", help="Execute safe quarantine")
    args = parser.parse_args()
    
    receipt = execute_quarantine(dry_run=args.dry_run or not args.quarantine)
    
    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    receipt_path = HANDOFF_DIR / "EVOLUTION_RECEIPT.json"
    with open(receipt_path, "w", encoding="utf-8") as f:
        json.dump(receipt, f, indent=2, ensure_ascii=False)
        
    print(f"Receipt written to {receipt_path}")

if __name__ == "__main__":
    main()
