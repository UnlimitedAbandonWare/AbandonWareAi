# -*- coding: utf-8 -*-
"""pc_audit 정리기(janitor) — 삭제가 아니라 압축 보관(이동).

- configs/pc_audit/janitor_policy.json 의 클래스별 보존 기간 경과분을
  C:\\AbandonWare\\archive\\YYYYMM\\<class>-<ts>.zip 으로 이동 + manifest + restore.ps1.
- 절대 금지 목록은 코드 하드코딩 — config로 해제 불가.
- 설치 후 3일 DRY-RUN 강제 + 실제 모드는 var/pc-audit/JANITOR_REAL_MODE_APPROVED 필요.
- 아카이브 삭제는 30일 경과 + delete_archives_for_classes 클래스만.
- 시간 예산 초과 시 checkpoint를 남기고 다음 실행에서 이어감.
"""
import argparse
import fnmatch
import json
import os
import sys
import time
import zipfile
from datetime import datetime

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pca_common as pc  # noqa: E402

REAL_FLAG = "JANITOR_REAL_MODE_APPROVED"
DRY_RUN_DAYS = 3
ARCHIVE_RETENTION_DAYS = 30

# 절대 금지 — 코드 하드코딩. policy의 neverExtra로 "추가"만 가능, 해제 불가.
NEVER_NAME_PATTERNS = [
    ".env", ".env.*", "*.mv.db", "*.trace.db", "*.pem", "*.key", "*.pfx",
    "*.p12", "*.jks", "*secret*", "*.keystore", "active.json",
]
NEVER_PREFIXES = [  # root 기준 정규화 소문자 경로 접두사
    "main/", "src/", "scripts/", "configs/", "docs/", ".agents/", ".secrets/",
    "__patch_drop__/source-edit-locks/", "var/meta-display-db/", ".git/",
    "var/pc-audit/", "data/agent-handoff/codex-autonomy/",  # journal/체크포인트는 별도 클래스 규칙
]
NEVER_DOWNLOADS_PATTERNS = ["paste_*"]
RECENT_LEDGER_DAYS = 7  # 7일 이내 ledger는 절대 대상 아님


def _norm(path):
    return path.replace("\\", "/").lower()


def _load_open_lease_targets(root):
    """열린 source-edit lease 대상 경로 집합(정규화)."""
    out = set()
    lock_dir = os.path.join(root, "__patch_drop__", "source-edit-locks")
    if not os.path.isdir(lock_dir):
        return out
    for name in os.listdir(lock_dir):
        lj = os.path.join(lock_dir, name, "lease.json")
        j = pc.read_json(lj)
        if not isinstance(j, dict) or j.get("status") not in ("active", "bound"):
            continue
        for t in j.get("targetPaths") or []:
            out.add(_norm(str(t)).lstrip("./"))
    return out


def _active_json_refs(root):
    """var/live-test/active.json이 참조하는 경로."""
    refs = set()
    j = pc.read_json(os.path.join(root, "var", "live-test", "active.json"))
    if isinstance(j, dict):
        for v in j.values():
            if isinstance(v, str) and ("/" in v or "\\" in v):
                refs.add(_norm(v))
    return refs


def is_never(path_abs, root, lease_targets=None, active_refs=None, extra=None):
    """절대 금지 판정. config가 아니라 코드가 결정한다. True=절대 대상 아님."""
    rel = _norm(os.path.relpath(path_abs, root)) if os.path.isabs(path_abs) else _norm(path_abs)
    base = _norm(os.path.basename(path_abs))
    for pat in NEVER_NAME_PATTERNS:
        if fnmatch.fnmatch(base, pat):
            return True
    for pref in NEVER_PREFIXES:
        if rel == pref.rstrip("/") or rel.startswith(pref):
            return True
    dl = _norm(os.path.expandvars(r"%USERPROFILE%/Downloads"))
    na = _norm(path_abs)
    if na.startswith(dl):
        for pat in NEVER_DOWNLOADS_PATTERNS:
            if fnmatch.fnmatch(base, pat):
                return True
    for t in (lease_targets or ()):
        if rel == t or rel.startswith(t.rstrip("/") + "/"):
            return True
    for r in (active_refs or ()):
        if r and (rel == r or r.endswith(rel) or rel.endswith(r)):
            return True
    for pat in (extra or []):
        if fnmatch.fnmatch(rel, _norm(pat)) or fnmatch.fnmatch(base, _norm(pat)):
            return True
    return False


def _iter_class_items(cls, root, now):
    """클래스 정의에 따라 후보 파일/디렉터리를 (abs, size, mtime)로 내보낸다."""
    base = cls["path"].replace("/", os.sep)
    base_abs = base if os.path.isabs(base) else os.path.join(root, base)
    if not os.path.isdir(base_abs):
        return
    cutoff = now - cls["retentionDays"] * 86400
    mode = cls.get("mode", "files")
    match = cls.get("match")
    exclude = cls.get("exclude") or []
    if mode == "dirs":
        for entry in os.scandir(base_abs):
            if not entry.is_dir(follow_symlinks=False):
                continue
            if match and not fnmatch.fnmatch(entry.name.lower(), _norm(match)):
                continue
            if any(fnmatch.fnmatch(entry.name.lower(), _norm(e)) for e in exclude):
                continue
            try:
                mt = entry.stat(follow_symlinks=False).st_mtime
            except OSError:
                continue
            if mt < cutoff:
                yield entry.path, _dir_size(entry.path), mt
    elif mode == "files-top":
        for entry in os.scandir(base_abs):
            if not entry.is_file(follow_symlinks=False):
                continue
            if any(fnmatch.fnmatch(entry.name.lower(), _norm(e)) for e in exclude):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if st.st_mtime < cutoff:
                yield entry.path, st.st_size, st.st_mtime
    else:
        for dirpath, dirnames, filenames in os.walk(base_abs):
            dirnames.sort()
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if any(fnmatch.fnmatch(fn.lower(), _norm(e)) for e in exclude):
                    continue
                if st.st_mtime < cutoff:
                    yield p, st.st_size, st.st_mtime


def _dir_size(path):
    total = 0
    for dirpath, _, filenames in os.walk(path):
        for fn in filenames:
            try:
                total += os.stat(os.path.join(dirpath, fn)).st_size
            except OSError:
                pass
    return total


def _handoff_guard(item_abs, now):
    """data/agent-handoff 하위 ledger 디렉터리 보호: 7일 이내 또는 활성 journal."""
    st = os.stat(item_abs)
    if now - st.st_mtime < RECENT_LEDGER_DAYS * 86400:
        return False
    j = pc.read_json(os.path.join(item_abs, "journal.json"))
    if isinstance(j, dict) and j.get("status") == "in_progress":
        return False
    return True


def collect_candidates(root, policy, now, lease_targets, active_refs, time_budget, state):
    """클래스별 후보 수집. 시간 예산 초과 시 state에 진행 위치를 남긴다."""
    extra = policy.get("neverExtra") or []
    results = {}
    for cls in policy.get("classes", []):
        cid = cls["id"]
        if state.get("doneClasses", {}).get(cid):
            continue
        items = []
        for abs_path, size, mt in _iter_class_items(cls, root, now):
            if time.monotonic() - state["t0"] > time_budget:
                state["stopClass"] = cid
                results[cid] = items
                return results, False
            if is_never(abs_path, root, lease_targets, active_refs, extra):
                continue
            if cls.get("guard") == "handoff-ledger" and not _handoff_guard(abs_path, now):
                continue
            items.append({"path": abs_path, "size": size, "mtime": mt})
        results[cid] = items
        state.setdefault("doneClasses", {})[cid] = True
    return results, True


def _arcname(root, path):
    try:
        rel = os.path.relpath(path, root)
        if not rel.startswith(".."):
            return rel
    except ValueError:
        pass
    # 루트 밖(다른 드라이브 포함) — ':'를 '_'로 치환한 보관용 이름
    ap = os.path.abspath(path).replace(":", "_")
    return "_ext/" + ap.lstrip("\\/")


def archive_items(root, cls_id, items, archive_root, ts):
    """항목들을 zip으로 이동 + manifest + restore.ps1. 반환 (zip, manifest)."""
    month_dir = os.path.join(archive_root, pc.now_kst().strftime("%Y%m"))
    os.makedirs(month_dir, exist_ok=True)
    zip_path = os.path.join(month_dir, "%s-%s.zip" % (cls_id, ts))
    manifest = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for it in items:
            p = it["path"]
            if os.path.isdir(p):
                for dirpath, _, filenames in os.walk(p):
                    for fn in filenames:
                        fp = os.path.join(dirpath, fn)
                        _add_one(z, root, p, fp, manifest)
            elif os.path.isfile(p):
                _add_one(z, root, p, p, manifest)
    man_path = zip_path[:-4] + ".manifest.json"
    pc.write_json(man_path, {"schema": "awx.pc-janitor.manifest.v1", "class": cls_id,
                             "ts": ts, "zip": zip_path, "entries": manifest})
    rst_path = zip_path[:-4] + ".restore.ps1"
    pc.write_text(rst_path, _restore_ps1(zip_path, man_path))
    return zip_path, man_path, rst_path


def _add_one(z, root, item_root, fp, manifest):
    try:
        sha = pc.sha256_file(fp)
        st = os.stat(fp)
        arc = _arcname(root, fp)
        z.write(fp, arc)
        manifest.append({"path": arc, "orig": fp, "sha256": sha, "size": st.st_size,
                         "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    except OSError:
        pass


def _remove_items(items):
    removed, failed = 0, []
    for it in sorted(items, key=lambda x: len(x["path"]), reverse=True):
        p = it["path"]
        try:
            if os.path.isdir(p):
                _rmtree(p)
            else:
                os.remove(p)
            removed += 1
        except OSError as e:
            failed.append({"path": p, "err": str(e)[:120]})
    return removed, failed


def _rmtree(path):
    for dirpath, dirnames, filenames in os.walk(path, topdown=False):
        for fn in filenames:
            os.remove(os.path.join(dirpath, fn))
        for dn in dirnames:
            os.rmdir(os.path.join(dirpath, dn))
    os.rmdir(path)


def _restore_ps1(zip_path, man_path):
    zl = zip_path.replace("'", "''")
    ml = man_path.replace("'", "''")
    return ("#requires -Version 5.1\n"
            "# pc_janitor restore - stage-extract then copy to orig paths, verify sha256\n"
            "param([string]$DestRoot = 'C:\\AbandonWare\\demo-1\\demo-1\\src')\n"
            "$ErrorActionPreference='Stop'\n"
            "$zip='%s'; $man='%s'\n" % (zl, ml) +
            "$m = Get-Content $man -Raw | ConvertFrom-Json\n"
            "$stage = Join-Path $env:TEMP ('pcj-restore-' + [guid]::NewGuid().ToString('n'))\n"
            "Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force\n"
            "$bad=@(); $done=0\n"
            "foreach($e in $m.entries){\n"
            "  $src = Join-Path $stage ($e.path -replace '/','\\')\n"
            "  $dst = $e.orig\n"
            "  if($e.path -notlike '_ext/*'){ $dst = Join-Path $DestRoot $e.path }\n"
            "  if(-not(Test-Path $src)){ $bad+=\"missing $($e.path)\"; continue }\n"
            "  $dd = Split-Path -Parent $dst; if($dd -and -not(Test-Path $dd)){ New-Item -ItemType Directory -Force -Path $dd | Out-Null }\n"
            "  Copy-Item -LiteralPath $src -Destination $dst -Force\n"
            "  $h=(Get-FileHash -Algorithm SHA256 $dst).Hash.ToLower()\n"
            "  if($h -ne $e.sha256){ $bad+=\"sha-mismatch $($e.path)\" } else { $done++ }\n"
            "}\n"
            "Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue\n"
            "if($bad){ Write-Error (\"RESTORE_VERIFY_FAIL \" + ($bad -join '; ')); exit 1 }\n"
            "Write-Output (\"RESTORE_OK entries=\" + $done)\n")


def gate_real_mode(root, out_dir):
    """실제 모드 게이트: 설치 3일 경과 + 승인 플래그 파일 둘 다 필요."""
    meta = pc.read_json(os.path.join(out_dir, "install-meta.json"), {}) or {}
    installed = pc.parse_kst_loose(str(meta.get("installedAt", "")))
    age_ok = bool(installed and (pc.now_kst() - installed).days >= DRY_RUN_DAYS)
    flag = os.path.exists(os.path.join(out_dir, REAL_FLAG))
    return age_ok and flag, {"installedAt": meta.get("installedAt"), "ageOk": age_ok, "flagFile": flag}


def purge_old_archives(archive_root, policy, now):
    """30일 경과 + delete_archives_for_classes 클래스만 삭제."""
    allowed = set(policy.get("delete_archives_for_classes") or [])
    if not allowed or not os.path.isdir(archive_root):
        return []
    deleted = []
    cutoff = now - ARCHIVE_RETENTION_DAYS * 86400
    for dirpath, _, filenames in os.walk(archive_root):
        for fn in filenames:
            if not (fn.endswith(".zip") or fn.endswith(".manifest.json") or fn.endswith(".restore.ps1")):
                continue
            cls = fn.split("-")[0]
            p = os.path.join(dirpath, fn)
            if cls in allowed and os.stat(p).st_mtime < cutoff:
                try:
                    os.remove(p)
                    deleted.append(p)
                except OSError:
                    pass
    return deleted


def run_janitor(root, force_dry=False, time_budget=55):
    out_dir = os.path.join(root, "var", "pc-audit")
    os.makedirs(out_dir, exist_ok=True)
    policy = pc.read_json(os.path.join(root, "configs", "pc_audit", "janitor_policy.json"), {}) or {}
    archive_root = policy.get("archiveRoot", r"C:\AbandonWare\archive")
    now = time.time()
    lease_targets = _load_open_lease_targets(root)
    active_refs = _active_json_refs(root)
    state_path = os.path.join(out_dir, "janitor-state.json")
    state = pc.read_json(state_path, {}) or {}
    state["t0"] = time.monotonic()

    real_ok, gate = gate_real_mode(root, out_dir)
    dry = force_dry or not real_ok
    cands, complete = collect_candidates(root, policy, now, lease_targets, active_refs,
                                       time_budget, state)
    ts = pc.now_kst().strftime("%Y%m%d%H%M%S")
    mode = "DRY-RUN" if dry else "REAL"
    lines = ["# janitor %s %s KST" % (mode, pc.now_kst().strftime("%Y-%m-%d %H:%M")), "",
             "- gate: %s" % json.dumps(gate, ensure_ascii=False),
             "- scanComplete: %s" % complete, "",
             "| class | 후보 수 | 예상 회수 MB |", "|---|---|---|"]
    total_mb = 0.0
    unsure = []
    moved = 0
    for cls in policy.get("classes", []):
        items = cands.get(cls["id"], [])
        mb = sum(i["size"] for i in items) / 1048576.0
        total_mb += mb
        lines.append("| %s | %d | %.1f |" % (cls["id"], len(items), mb))
        if cls.get("guard") == "handoff-ledger":
            unsure.append(cls["id"])
        if not dry and items:
            zip_path, man_path, _ = archive_items(root, cls["id"], items, archive_root, ts)
            removed, failed = _remove_items(items)
            moved += removed
            lines.append("  - archived: %s (removed=%d failed=%d)" % (zip_path, removed, len(failed)))
    lines.append("| 합계 | | %.1f |" % total_mb)
    if unsure:
        lines += ["", "## UNSURE (보존 여부 애매 — guard 클래스)", ""]
        lines += ["- %s" % u for u in unsure]
    report = os.path.join(out_dir, "janitor-%s-%s.md" % ("dryrun" if dry else "run", ts))
    pc.write_text(report, "\n".join(lines) + "\n")

    if not dry:
        purged = purge_old_archives(archive_root, policy, now)
        if purged:
            pc.append_text(report, "\n## purged archives\n" + "\n".join("- " + p for p in purged) + "\n")
    if complete:
        state = {"t0": state["t0"], "doneClasses": {}}
    else:
        state.pop("t0", None)
    pc.write_json(state_path, {k: v for k, v in state.items() if k != "t0"})
    return {"mode": mode, "report": report, "candidateMB": round(total_mb, 1),
            "moved": moved, "scanComplete": complete, "dry": dry}


def main(argv=None):
    ap = argparse.ArgumentParser(description="pc_audit janitor — 압축 보관 정리기")
    ap.add_argument("--root", default=".")
    ap.add_argument("--dry-run", action="store_true", help="강제 DRY-RUN")
    ap.add_argument("--no-mutex", action="store_true")
    ap.add_argument("--time-budget", type=float, default=55.0)
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    mtx = pc.Mutex(pc.MUTEX_JANITOR)
    if not args.no_mutex:
        if not mtx.acquire():
            print("MUTEX_SKIP another DEMO1PcJanitor instance is running")
            return pc.MUTEX_EXIT
    try:
        print(json.dumps(run_janitor(root, force_dry=args.dry_run,
                                     time_budget=args.time_budget), ensure_ascii=False))
        return 0
    finally:
        mtx.release()


if __name__ == "__main__":
    sys.exit(main())
