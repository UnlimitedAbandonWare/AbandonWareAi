#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ledger_verify - read-only consistency check of the rationale ledger (awx.rationale.v1).

Cross-checks three sources, never writing to any of them:
  * refs/heads/rationale/ledger  - records/<yyyy-mm>/<id>.json + md/<yyyy-mm>/<id>.md
  * refs/notes/rationale         - one-line JSON notes attached to commits
  * var/rationale-hub/records    - local store records carrying the `synced` flag

Checks (brief rat-d07):
  a) every ledger JSON has a sibling MD (and no orphan MDs)
  b) every ledger JSON parses, schema == awx.rationale.v1, id == filename
  c) rat_core.scan_clean passes on ledger JSON/MD and store JSON text
  d) every note id resolves to a record on the annotated commit (both directions)
  e) store `synced` flag == actual ledger inclusion (both directions)
  f) no duplicate record ids

Read-only: only rev-parse / ls-tree / cat-file --batch / notes list are run.
Violations carry check + id + path only - never record content.

CLI: python -B scripts/rationale_hub/ledger_verify.py [--repo .] [--store DIR] [--json]
Exit 0 = clean, 1 = violations (or the repo could not be read).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import rat_core
except Exception:  # pragma: no cover - 스크립트 단독 실행 방어
    rat_core = None

SCHEMA = getattr(rat_core, "SCHEMA", "awx.rationale.v1")
NOTES_REF = getattr(rat_core, "NOTES_REF", "refs/notes/rationale")
LEDGER_REF = "refs/heads/" + getattr(rat_core, "LEDGER_BRANCH", "rationale/ledger")


def _gitbin() -> str:
    if rat_core:
        return rat_core.find_git()
    return os.environ.get("RAT_GIT") or "git"


def _git(repo: Path, *args, inp: bytes | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return subprocess.run([_gitbin(), *args], cwd=str(repo), capture_output=True, env=env,
                          input=inp, timeout=timeout)


def _git_out(repo: Path, *args) -> str | None:
    try:
        r = _git(repo, *args)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def _ref_sha(repo: Path, ref: str) -> str:
    return (_git_out(repo, "rev-parse", "--verify", "-q", ref) or "").strip()


def _tree(repo: Path, ref: str) -> dict[str, str]:
    """ref 아래 모든 파일의 path -> blob sha. ref 없으면 빈 dict."""
    if not _ref_sha(repo, ref):
        return {}
    out = _git_out(repo, "ls-tree", "-r", ref) or ""
    res = {}
    for line in out.splitlines():
        meta, _, path = line.partition("\t")
        parts = meta.split()
        if len(parts) >= 3 and parts[1] == "blob":
            res[path] = parts[2]
    return res


def _cat(repo: Path, shas: list[str]) -> dict[str, bytes | None]:
    """sha -> blob 내용 (없으면 None). cat-file --batch 한 번으로 전부 읽는다."""
    shas = [s for s in dict.fromkeys(shas) if s]
    if not shas:
        return {}
    try:
        r = _git(repo, "cat-file", "--batch", inp=("\n".join(shas) + "\n").encode("utf-8"))
    except (OSError, subprocess.TimeoutExpired):
        return {s: None for s in shas}
    buf = r.stdout
    out: dict[str, bytes | None] = {}
    i = 0
    while i < len(buf):
        j = buf.find(b"\n", i)
        if j < 0:
            break
        header = buf[i:j].decode("utf-8", "replace").split()
        i = j + 1
        if len(header) >= 3 and header[1] == "blob":
            size = int(header[2])
            out[header[0]] = buf[i:i + size]
            i += size + 1  # 본문 뒤 개행 1바이트
        elif header:
            out[header[0]] = None  # "<sha> missing" 등
    return out


def _notes(repo: Path) -> dict[str, str]:
    """commit sha -> note 원문."""
    out = _git_out(repo, "notes", "--ref", NOTES_REF, "list") or ""
    pairs = [ln.split() for ln in out.splitlines() if len(ln.split()) == 2]
    blobs = _cat(repo, [p[0] for p in pairs])
    return {c: (blobs.get(b) or b"").decode("utf-8", "replace").strip() for b, c in pairs}


def _scan(text: str) -> bool:
    return rat_core.scan_clean(text) if rat_core else True


def verify(repo: Path | str, store: Path | str | None = None) -> dict:
    repo = Path(repo)
    store = Path(store) if store else Path(os.environ.get("RAT_STORE") or repo / "var" / "rationale-hub")
    V: list[dict] = []

    def bad(check: str, rid: str, path: str = "") -> None:
        v = {"check": check, "id": rid}
        if path:
            v["path"] = path
        V.append(v)

    ledger = _tree(repo, LEDGER_REF)
    blobs = _cat(repo, list(ledger.values()))
    notes = _notes(repo)

    jpaths = {p: s for p, s in ledger.items() if p.startswith("records/") and p.endswith(".json")}
    mpaths = {p: s for p, s in ledger.items() if p.startswith("md/") and p.endswith(".md")}

    # --- a/b/c/f: 원장 JSON 본체 검사 ---
    ledger_ids: dict[str, list[str]] = {}
    ledger_recs: dict[str, dict] = {}
    for p, sha in sorted(jpaths.items()):
        rid = p.rsplit("/", 1)[-1][:-5]
        ledger_ids.setdefault(rid, []).append(p)
        raw = blobs.get(sha)
        if raw is None:
            bad("a-json-missing-object", rid, p)
            continue
        text = raw.decode("utf-8", "replace")
        if not _scan(text):
            bad("c-secret-ledger-json", rid, p)
        try:
            rec = json.loads(text)
        except ValueError:
            bad("a-json-invalid", rid, p)
            continue
        if rec.get("schema") != SCHEMA:
            bad("b-schema", str(rec.get("id") or rid), p)
        if rec.get("id") and rec["id"] != rid:
            bad("b-id-mismatch", str(rec["id"]), p)
        ledger_recs.setdefault(rid, rec)
        parts = p.split("/")
        if len(parts) == 3 and f"md/{parts[1]}/{rid}.md" not in mpaths:
            bad("a-md-missing", rid, p)

    for p, sha in sorted(mpaths.items()):
        rid = p.rsplit("/", 1)[-1][:-3]
        parts = p.split("/")
        if len(parts) != 3 or f"records/{parts[1]}/{rid}.json" not in jpaths:
            bad("a-md-orphan", rid, p)
        raw = blobs.get(sha)
        if raw is not None and not _scan(raw.decode("utf-8", "replace")):
            bad("c-secret-ledger-md", rid, p)

    for rid, paths in ledger_ids.items():
        if len(paths) > 1:
            bad("f-duplicate-id", rid, ";".join(sorted(paths)))

    # --- 스토어 레코드: c + e + f ---
    store_by_id: dict[str, dict] = {}
    store_content_ids: dict[str, list[str]] = {}
    rec_dir = store / "records"
    if rec_dir.is_dir():
        for f in sorted(rec_dir.glob("*.json")):
            fname = f.stem
            spath = f"records/{f.name}"
            try:
                raw = f.read_text(encoding="utf-8")
            except OSError:
                bad("store-json-unreadable", fname, spath)
                continue
            if not _scan(raw):
                bad("c-secret-store", fname, spath)
            try:
                rec = json.loads(raw)
            except ValueError:
                bad("store-json-invalid", fname, spath)
                continue
            cid = str(rec.get("id") or fname)
            if cid != fname:
                bad("b-id-mismatch", cid, spath)
            store_content_ids.setdefault(cid, []).append(fname)
            store_by_id.setdefault(cid, rec)
            in_ledger = cid in ledger_ids
            if rec.get("synced") and not in_ledger:
                bad("e-synced-not-in-ledger", cid, spath)
            if not rec.get("synced") and in_ledger:
                bad("e-unsynced-in-ledger", cid, spath)
    for cid, names in store_content_ids.items():
        if len(names) > 1:
            bad("f-duplicate-id", cid, ";".join(sorted(names)))
    for rid, paths in ledger_ids.items():
        if rid not in store_content_ids:
            bad("e-ledger-not-in-store", rid, ";".join(sorted(paths)))

    # --- d: notes <-> 레코드 양방향 ---
    rec_by_id = dict(store_by_id)
    rec_by_id.update(ledger_recs)
    note_ids: dict[str, str] = {}  # commit sha -> note id
    for sha, text in sorted(notes.items()):
        try:
            n = json.loads(text)
        except ValueError:
            bad("d-note-bad-json", sha[:12])
            continue
        nid = str(n.get("id") or "")
        note_ids[sha] = nid
        if n.get("schema") != SCHEMA:
            bad("b-schema", nid or sha[:12])
        rec = rec_by_id.get(nid)
        if rec is None:
            bad("d-note-orphan", nid or sha[:12])
            continue
        c = (rec.get("commit") or "").strip()
        if c and not sha.startswith(c[:12]):
            bad("d-note-commit-mismatch", nid)
    noted = {sha[:12]: nid for sha, nid in note_ids.items()}
    for rid, rec in sorted({**store_by_id, **ledger_recs}.items()):
        c = (rec.get("commit") or "").strip()
        if not c:
            continue
        hit = noted.get(c[:12])
        if hit is None:
            bad("d-note-missing", rid)
        elif hit != rid:
            bad("d-note-id-mismatch", rid)

    V.sort(key=lambda v: (v["check"], v["id"]))
    return {
        "ok": not V,
        "repo": str(repo),
        "store": str(store),
        "refs": {"ledger": bool(_ref_sha(repo, LEDGER_REF)), "notes": bool(_ref_sha(repo, NOTES_REF))},
        "counts": {"ledger_json": len(jpaths), "ledger_md": len(mpaths),
                   "store_records": len(store_by_id), "notes": len(notes), "violations": len(V)},
        "violations": V,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="read-only rationale ledger/notes consistency check")
    ap.add_argument("--repo", default=None, help="repo root (default RAT_ROOT or rat_core.repo_root())")
    ap.add_argument("--store", default=None, help="hub store dir (default RAT_STORE or <repo>/var/rationale-hub)")
    ap.add_argument("--json", action="store_true", help="emit full JSON result")
    a = ap.parse_args(argv)
    repo = Path(a.repo or os.environ.get("RAT_ROOT") or (rat_core.repo_root() if rat_core else ".")).resolve()
    store = Path(a.store).resolve() if a.store else None
    res = verify(repo, store)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        c = res["counts"]
        print(f"ledger_verify: {'OK' if res['ok'] else 'VIOLATIONS'} "
              f"ledger={c['ledger_json']}json/{c['ledger_md']}md store={c['store_records']} "
              f"notes={c['notes']} violations={c['violations']}")
        for v in res["violations"]:
            print(f"  {v['check']}\t{v['id']}\t{v.get('path', '')}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
