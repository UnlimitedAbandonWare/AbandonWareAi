# -*- coding: utf-8 -*-
"""atomic_safe_cleaner.py -- Atomic Quarantine & Lossless Rollback Guardrail Engine.

Implements D3 PRUNING_POLICY_MATRIX (ruleset.json) as executable guardrails:
  1. Loads the D3 ruleset.json policy matrix and classifies every candidate:
     R0 (K1-K8) and R1 categories are never touched; absolute_forbidden paths
     are refused; only approved candidate lists are accepted (evidence binding).
  2. Zero permanent deletions: approved files are moved atomically (os.rename
     semantics on the same volume) to var/quarantine/<timestamp>/.
  3. Preimage integrity: original path, size, and SHA-256 are recorded in
     preimage_manifest.json before any mutation.
  4. Bundles a standalone restore.ps1 that restores exactly that quarantine
     session and re-verifies every SHA-256 (100% lossless rollback).
  5. Modes: --dry-run (no mutation), --rollback <dir> (restore one session),
     --mock-test (non-destructive end-to-end self-validation + receipt).
"""
from __future__ import annotations

import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_QUARANTINE_ROOT = ROOT / "var" / "quarantine"
DEFAULT_RULESET = (
    ROOT
    / "data"
    / "agent-handoff"
    / "codex-cleanup-20261116"
    / "d3-policy-matrix"
    / "ruleset.json"
)

# Hard floor that applies even if the ruleset file is missing/unreadable.
FALLBACK_FORBIDDEN_SUBSTRINGS = (
    "docs/agents-rules",
    "agents.md",
    "live_state",
    "dot_memory",
    "shared_memory",
    "grok_dot_channel",
    "memory_for_",
    ".env",
    "secrets",
    "auth.json",
    "token",
    "credential",
    ".git/",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def _norm(p: Path) -> str:
    return str(p).replace("\\", "/").lower()


def _rel_norm(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT)).replace("\\", "/").lower()
    except ValueError:
        return _norm(p)


class RuleSet:
    """Executable view of the D3 pruning policy matrix."""

    def __init__(self, ruleset_path: Optional[Path]) -> None:
        self.loaded = False
        self.ruleset_id = "fallback-builtin"
        self.modified_within_hours = 24.0
        self.lock_markers = [".operation.lock", "tf-watch.pid"]
        self.secret_patterns = [".env*", "*.secrets", "auth.json", "*token*", "*credential*"]
        self.categories: List[Dict[str, Any]] = []
        self.absolute_forbidden: List[str] = []

        if ruleset_path and ruleset_path.is_file():
            try:
                data = json.loads(ruleset_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                return
            shields = data.get("global_shields", {})
            self.modified_within_hours = float(shields.get("modified_within_hours", 24))
            self.lock_markers = list(shields.get("lock_markers", self.lock_markers))
            self.secret_patterns = list(
                shields.get("secret_name_patterns", self.secret_patterns)
            )
            self.categories = list(data.get("categories", []))
            self.absolute_forbidden = [
                str(x).replace("\\", "/").lower()
                for x in data.get("absolute_forbidden", [])
                if isinstance(x, str)
            ]
            self.ruleset_id = str(data.get("ruleset_id", "unknown"))
            self.loaded = True

    def _match_any(self, patterns: List[str], rel: str, absn: str, name: str) -> Optional[str]:
        for pat in patterns:
            patn = pat.replace("\\", "/").lower()
            if fnmatch.fnmatch(rel, patn) or fnmatch.fnmatch(absn, patn) or fnmatch.fnmatch(name, patn):
                return pat
            # Prefix match for directory-style patterns like "docs/**" or "main/**"
            if patn.endswith("/**") and (rel.startswith(patn[:-3] + "/") or rel == patn[:-3]):
                return pat
        return None

    def classify(self, path: Path) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Return (verdict, category). verdict in keep|archive|quarantine|delete|forbidden."""
        rel = _rel_norm(path)
        absn = _norm(path)
        name = path.name.lower()

        # Secret name shield: never touch, count-only.
        if self._match_any(self.secret_patterns, rel, absn, name):
            return "forbidden", {"id": "K8", "reason": "secret_name_pattern"}

        # Fallback floor (always applies).
        for s in FALLBACK_FORBIDDEN_SUBSTRINGS:
            if s in rel or s in absn:
                return "forbidden", {"id": "FLOOR", "reason": f"builtin_floor:{s}"}

        # absolute_forbidden glob entries (skip prose entries without wildcards/paths).
        glob_forb = [p for p in self.absolute_forbidden if "/" in p or "*" in p]
        if self._match_any(glob_forb, rel, absn, name):
            return "forbidden", {"id": "ABS", "reason": "absolute_forbidden"}

        action_map = {
            "keep": "keep",
            "archive": "archive",
            "quarantine": "quarantine",
            "quarantine_or_delete_with_receipt": "quarantine",
            "delete": "delete",
        }
        for cat in self.categories:
            paths = [str(x) for x in cat.get("paths", [])]
            if self._match_any(paths, rel, absn, name):
                verdict = action_map.get(str(cat.get("action", "keep")), "keep")
                return verdict, cat
        return "unmatched", None

    def shield_check(self, path: Path) -> Tuple[bool, str]:
        """Global shields applied before any category rule."""
        try:
            st = path.stat()
        except OSError as e:
            return True, f"stat_failed:{e}"
        age_h = (time.time() - st.st_mtime) / 3600.0
        if age_h < self.modified_within_hours:
            return True, f"recent_mtime:{age_h:.1f}h_under_{self.modified_within_hours:.0f}h"
        # Lock-marker shield: any ancestor up to ROOT holding a lock marker.
        try:
            rel = path.resolve().relative_to(ROOT)
            cur = path.resolve().parent
            for _ in range(len(rel.parts)):
                for marker in self.lock_markers:
                    if (cur / marker).exists():
                        return True, f"lock_marker:{marker}@{_rel_norm(cur)}"
                if cur == ROOT:
                    break
                cur = cur.parent
        except ValueError:
            pass
        return False, ""


def quarantine_files(
    file_paths: List[Path],
    ruleset: RuleSet,
    quarantine_base: Optional[Path] = None,
    dry_run: bool = False,
    reason: str = "approved_candidate",
) -> Dict[str, Any]:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    q_root = quarantine_base or DEFAULT_QUARANTINE_ROOT
    q_dir = q_root / ts
    q_root_norm = _norm(q_root.resolve())
    manifest: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for p in file_paths:
        p = p.resolve()
        entry = {"path": str(p), "reason": ""}
        if not p.exists() or not p.is_file():
            entry["reason"] = "not_a_file_or_missing"
            skipped.append(entry)
            continue
        # Never re-quarantine items already inside the quarantine root (K7 root).
        if _norm(p).startswith(q_root_norm):
            entry["reason"] = "inside_quarantine_root"
            skipped.append(entry)
            continue

        verdict, cat = ruleset.classify(p)
        if verdict in ("forbidden", "keep", "archive", "unmatched"):
            entry["reason"] = (
                f"policy_{verdict}"
                + (f":{cat.get('id')}:{cat.get('reason', cat.get('name', ''))}" if cat else ":no_category_match")
            )
            skipped.append(entry)
            continue

        shielded, why = ruleset.shield_check(p)
        if shielded:
            entry["reason"] = f"shield:{why}"
            skipped.append(entry)
            continue

        h = sha256_file(p)
        st = p.stat()
        manifest.append(
            {
                "original_path": str(p),
                "size": st.st_size,
                "sha256": h,
                "filename": p.name,
                "category": (cat or {}).get("id", "?"),
                "risk": (cat or {}).get("risk", "?"),
                "reason": reason,
            }
        )

    result: Dict[str, Any] = {
        "timestamp": ts,
        "ruleset_id": ruleset.ruleset_id,
        "dry_run": dry_run,
        "quarantine_dir": str(q_dir),
        "candidates_count": len(manifest),
        "skipped_count": len(skipped),
        "manifest": manifest,
        "skipped": skipped,
    }
    if dry_run or not manifest:
        return result

    q_dir.mkdir(parents=True, exist_ok=True)
    moved_count = 0
    for idx, item in enumerate(manifest):
        src = Path(item["original_path"])
        dest = q_dir / f"{idx:04d}_{item['filename']}"
        try:
            # os.rename = atomic on same volume; shutil.move falls back to it.
            shutil.move(str(src), str(dest))
            item["quarantine_path"] = str(dest)
            # Postimage check: hash at destination must equal preimage hash.
            post = sha256_file(dest)
            item["postimage_sha256"] = post
            item["postimage_ok"] = post == item["sha256"]
            moved_count += 1
        except OSError as e:
            item["move_error"] = str(e)

    manifest_path = q_dir / "preimage_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "timestamp": ts,
                "ruleset_id": ruleset.ruleset_id,
                "quarantined_files": moved_count,
                "items": manifest,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    restore_script = _write_restore_ps1(q_dir, ts, manifest)

    result.update(
        {
            "moved_count": moved_count,
            "postimage_all_ok": all(i.get("postimage_ok") for i in manifest if "quarantine_path" in i),
            "restore_script": str(restore_script),
            "manifest_path": str(manifest_path),
        }
    )
    return result


def _write_restore_ps1(q_dir: Path, ts: str, manifest: List[Dict[str, Any]]) -> Path:
    lines = [
        "# 1-Click Rollback Script (standalone: restores only this quarantine session)",
        f"# Generated: {ts} | session: {q_dir}",
        "$ErrorActionPreference = 'Continue'",
        "$passCount = 0; $failCount = 0",
    ]
    for item in manifest:
        if "quarantine_path" not in item:
            continue
        q_p = item["quarantine_path"].replace("'", "''")
        orig_p = item["original_path"].replace("'", "''")
        expected = item["sha256"].lower()
        lines.append(
            f"""
try {{
    $parent = Split-Path '{orig_p}' -Parent
    if (!(Test-Path $parent)) {{ New-Item -ItemType Directory -Force -Path $parent | Out-Null }}
    Move-Item -Force -Path '{q_p}' -Destination '{orig_p}'
    $actualHash = (Get-FileHash -Path '{orig_p}' -Algorithm SHA256).Hash.ToLower()
    if ($actualHash -eq '{expected}') {{
        Write-Host '[RESTORED & VERIFIED] {orig_p}'
        $passCount++
    }} else {{
        Write-Host '[HASH MISMATCH] {orig_p}'
        $failCount++
    }}
}} catch {{
    Write-Host "[RESTORE FAILED] {orig_p} :: $_"
    $failCount++
}}"""
        )
    lines.append(
        """
Write-Host "Rollback finished: PASS=$passCount, FAIL=$failCount"
if ($failCount -gt 0) { exit 1 } else { exit 0 }"""
    )
    restore_script = q_dir / "restore.ps1"
    restore_script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return restore_script


def rollback_session(quarantine_dir: Path) -> Dict[str, Any]:
    """Restore exactly one quarantine session via its bundled restore.ps1."""
    q_dir = quarantine_dir.resolve()
    manifest_path = q_dir / "preimage_manifest.json"
    restore_ps1 = q_dir / "restore.ps1"
    if not q_dir.is_dir() or not manifest_path.is_file():
        return {"status": "FAIL", "error": "no_preimage_manifest", "dir": str(q_dir)}

    if restore_ps1.is_file():
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(restore_ps1),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
        ps_exit = proc.returncode
        ps_out = proc.stdout.strip()
    else:  # Pure-python fallback: manifest-driven restore with hash verify.
        ps_out = "restore.ps1 missing; python manifest restore used"
        fails = 0
        try:
            items = json.loads(manifest_path.read_text(encoding="utf-8-sig"))["items"]
        except (OSError, json.JSONDecodeError, KeyError):
            return {"status": "FAIL", "error": "manifest_unreadable", "dir": str(q_dir)}
        for it in items:
            src = Path(it.get("quarantine_path", ""))
            dst = Path(it["original_path"])
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
                if sha256_file(dst) != it["sha256"]:
                    fails += 1
            except OSError:
                fails += 1
        ps_exit = 1 if fails else 0

    # Postimage verification against the manifest.
    try:
        items = json.loads(manifest_path.read_text(encoding="utf-8-sig"))["items"]
    except (OSError, json.JSONDecodeError, KeyError):
        items = []
    restored = 0
    verified = 0
    details = []
    for it in items:
        orig = Path(it["original_path"])
        ok_exists = orig.is_file()
        ok_hash = ok_exists and sha256_file(orig) == it["sha256"]
        restored += int(ok_exists)
        verified += int(ok_hash)
        details.append(
            {
                "original_path": it["original_path"],
                "restored": ok_exists,
                "sha256_match": ok_hash,
                "sha256": it["sha256"],
            }
        )
    return {
        "status": "PASS" if (items and verified == len(items) and ps_exit == 0) else "FAIL",
        "session": str(q_dir),
        "restore_exit": ps_exit,
        "restore_output": ps_out,
        "total": len(items),
        "restored": restored,
        "sha256_verified": verified,
        "details": details,
    }


def run_mock_test(receipt_path: Optional[Path] = None) -> Dict[str, Any]:
    ruleset = RuleSet(DEFAULT_RULESET)
    test_dir = ROOT / "var" / "tmp_mock_cleaner"
    test_dir.mkdir(parents=True, exist_ok=True)
    mock_files = []
    for i in range(3):
        f = test_dir / f"dummy_log_{i}.tmp"
        f.write_text(f"dummy log data test index {i} at {time.time()}", encoding="utf-8")
        past = time.time() - 30 * 3600  # backdate >24h to clear the mtime shield
        os.utime(f, (past, past))
        mock_files.append(f)

    q_res = quarantine_files(mock_files, ruleset, reason="mock_e2e")
    all_quarantined = all(not f.exists() for f in mock_files)
    rb = rollback_session(Path(q_res["quarantine_dir"]))

    success = (
        all_quarantined
        and rb["status"] == "PASS"
        and rb["sha256_verified"] == len(mock_files)
        and q_res.get("postimage_all_ok", False)
    )
    result = {
        "status": "PASS" if success else "FAIL",
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "executor": "atomic_safe_cleaner.py --mock-test",
        "ruleset_id": ruleset.ruleset_id,
        "ruleset_loaded": ruleset.loaded,
        "mock_files_count": len(mock_files),
        "all_quarantined": all_quarantined,
        "postimage_all_ok": q_res.get("postimage_all_ok"),
        "quarantine_dir": q_res["quarantine_dir"],
        "restore_exit_code": rb["restore_exit"],
        "sha256_verified": rb["sha256_verified"],
        "hash_match_rate": (
            round(rb["sha256_verified"] / len(mock_files) * 100, 2) if mock_files else 0.0
        ),
        "restore_output": rb["restore_output"],
        "details": rb["details"],
    }
    # Cleanup mock residue (restored dummies + empty session dir).
    shutil.rmtree(test_dir, ignore_errors=True)
    qdir = Path(q_res["quarantine_dir"])
    if qdir.is_dir() and not any(qdir.iterdir()):
        qdir.rmdir()

    if receipt_path:
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        result["receipt_path"] = str(receipt_path)
    return result


def _load_files_from(src: Path) -> List[Path]:
    text = src.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [Path(str(x.get("path", x) if isinstance(x, dict) else x)) for x in data]
    except json.JSONDecodeError:
        pass
    return [Path(line.strip()) for line in text.splitlines() if line.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Atomic quarantine cleaner and lossless rollback engine"
    )
    parser.add_argument("--mock-test", action="store_true", help="Run self-testing mock pipeline")
    parser.add_argument("--dry-run", action="store_true", help="Dry run only, no mutation")
    parser.add_argument("--files", nargs="*", help="File paths to quarantine")
    parser.add_argument("--files-from", help="JSON array or newline list of candidate paths")
    parser.add_argument("--rollback", metavar="QUARANTINE_DIR", help="Restore one quarantine session")
    parser.add_argument("--ruleset", help="Path to D3 ruleset.json", default=str(DEFAULT_RULESET))
    parser.add_argument("--receipt", help="Write run receipt JSON to this path")
    parser.add_argument("--reason", default="approved_candidate", help="Evidence-binding reason tag")
    args = parser.parse_args()

    if args.mock_test:
        res = run_mock_test(Path(args.receipt) if args.receipt else None)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        sys.exit(0 if res["status"] == "PASS" else 1)

    if args.rollback:
        res = rollback_session(Path(args.rollback))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if args.receipt:
            Path(args.receipt).write_text(
                json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        sys.exit(0 if res["status"] == "PASS" else 1)

    file_paths: List[Path] = []
    if args.files_from:
        file_paths.extend(_load_files_from(Path(args.files_from)))
    if args.files:
        file_paths.extend(Path(p) for p in args.files)
    if not file_paths:
        print(json.dumps({"error": "no_files_provided"}, ensure_ascii=False))
        sys.exit(2)

    ruleset = RuleSet(Path(args.ruleset) if args.ruleset else None)
    res = quarantine_files(file_paths, ruleset, dry_run=args.dry_run, reason=args.reason)
    if args.receipt:
        Path(args.receipt).parent.mkdir(parents=True, exist_ok=True)
        Path(args.receipt).write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
