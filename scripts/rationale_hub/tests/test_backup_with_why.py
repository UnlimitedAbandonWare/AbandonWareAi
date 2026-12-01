#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backup-WithWhy.ps1 wrapper tests.

Every run points RAT_STORE at a per-test temp dir, so the live var/rationale-hub
and real repo files are never touched. powershell.exe = PS 5.1.
"""
import json
import os
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "rationale_hub" / "Backup-WithWhy.ps1"
PS = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT)]
BACKUP_LINE = re.compile(r"^BACKUP (.+?) ([0-9a-f]{12}) (RAT-\S+)\s*$", re.M)


def run_ps(store: Path, *args) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["RAT_STORE"] = str(store)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        PS + [str(a) for a in args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=120,
    )


def recs(store: Path) -> list:
    d = store / "records"
    if not d.exists():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("RAT-*.json"))]


def baks(f: Path) -> list:
    return sorted(f.parent.glob(f.name + ".bak-*"))


def test_backup_creates_bak_and_record(tmp_path):
    store = tmp_path / "store"
    f = tmp_path / "target.txt"
    f.write_text("hello-why", encoding="utf-8")
    r = run_ps(store, "-Path", f, "-Why", "pre-edit backup")
    assert r.returncode == 0, r.stdout + r.stderr
    m = BACKUP_LINE.search(r.stdout)
    assert m, "no BACKUP summary line in stdout: " + r.stdout
    bak = Path(m.group(1))
    assert bak.is_file() and bak.read_bytes() == b"hello-why"
    rs = recs(store)
    assert len(rs) == 1 and rs[0]["id"] == m.group(3)
    assert rs[0]["why"] == "pre-edit backup" and rs[0]["sha_backup"] == m.group(2)


def test_korean_why_not_mangled(tmp_path):
    store = tmp_path / "store"
    f = tmp_path / "t.txt"
    f.write_text("x")
    why = "수정 전 백업: 한글 이유 보존"
    r = run_ps(store, "-Path", f, "-Why", why)
    assert r.returncode == 0, r.stdout + r.stderr
    rs = recs(store)
    assert rs and rs[0]["why"] == why


def test_path_with_spaces(tmp_path):
    store = tmp_path / "store"
    d = tmp_path / "space dir"
    d.mkdir()
    f = d / "my file.txt"
    f.write_text("s")
    r = run_ps(store, "-Path", f, "-Why", "space path")
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(baks(f)) == 1


def test_duplicate_backup_never_overwrites(tmp_path):
    store = tmp_path / "store"
    f = tmp_path / "dup.txt"
    f.write_text("v1")
    r1 = run_ps(store, "-Path", f, "-Why", "first")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    first = baks(f)
    assert len(first) == 1
    f.write_text("v2")
    r2 = run_ps(store, "-Path", f, "-Why", "second")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    allb = baks(f)
    assert len(allb) == 2
    assert first[0].read_bytes() == b"v1"
    assert len(recs(store)) == 2


def test_empty_why_exit2(tmp_path):
    store = tmp_path / "store"
    f = tmp_path / "e.txt"
    f.write_text("x")
    r = run_ps(store, "-Path", f, "-Why", "   ")
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert baks(f) == [] and recs(store) == []


def test_missing_why_exit2(tmp_path):
    store = tmp_path / "store"
    f = tmp_path / "m.txt"
    f.write_text("x")
    r = run_ps(store, "-Path", f)
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert baks(f) == []


def test_multiple_paths(tmp_path):
    store = tmp_path / "store"
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("a")
    b.write_text("b")
    r = run_ps(store, "-Path", f"{a},{b}", "-Why", "batch edit")
    assert r.returncode == 0, r.stdout + r.stderr
    lines = BACKUP_LINE.findall(r.stdout)
    assert len(lines) == 2, r.stdout
    assert len(baks(a)) == 1 and len(baks(b)) == 1
    assert len(recs(store)) == 2


def test_missing_file_nonzero(tmp_path):
    r = run_ps(tmp_path / "store", "-Path", tmp_path / "nope.txt", "-Why", "x")
    assert r.returncode != 0
    assert "error" in (r.stdout + r.stderr).lower()


def test_tag_and_brief_recorded(tmp_path):
    store = tmp_path / "store"
    f = tmp_path / "tg.txt"
    f.write_text("x")
    r = run_ps(store, "-Path", f, "-Why", "tagged", "-Tag", "rat", "-Brief", "b-1")
    assert r.returncode == 0, r.stdout + r.stderr
    names = [p.name for p in baks(f)]
    assert len(names) == 1 and names[0].startswith(f.name + ".bak-rat-")
    rs = recs(store)
    assert rs[0]["brief"] == "b-1"


def test_identical_content_reuses_aged_backup(tmp_path):
    # 동일 sha12를 가진 "오래된" bak이 있으면 새 파일 대신 재사용(extra.reused=True).
    store = tmp_path / "store"
    f = tmp_path / "same.txt"
    f.write_text("same-bytes")
    r1 = run_ps(store, "-Path", f, "-Why", "first")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    first = baks(f)
    assert len(first) == 1
    aged = time.time() - 3600
    os.utime(first[0], (aged, aged))
    r2 = run_ps(store, "-Path", f, "-Why", "second")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert baks(f) == first, "dedup must not create a second backup file"
    m = BACKUP_LINE.search(r2.stdout)
    assert m and m.group(1) == str(first[0]), "reused record must point at the existing bak"
    r2rec = [r for r in recs(store) if r["id"] == m.group(3)]
    assert r2rec and r2rec[0].get("extra", {}).get("reused") is True
    assert r2rec[0]["sha_backup"] == m.group(2)


def test_fresh_identical_backup_still_created(tmp_path):
    # 버스트(수 초 이내) 동일 내용 백업은 never-overwrite 계약대로 실물 bak을 새로 만든다.
    store = tmp_path / "store"
    f = tmp_path / "fresh.txt"
    f.write_text("v")
    r1 = run_ps(store, "-Path", f, "-Why", "one")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    r2 = run_ps(store, "-Path", f, "-Why", "two")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert len(baks(f)) == 2


def test_rolling_cap_prunes_oldest_backup(tmp_path):
    # 파일당 MAX_BAK_PER_FILE=2 초과 시 가장 오래된 bak이 자동 정리된다.
    store = tmp_path / "store"
    f = tmp_path / "roll.txt"
    last_id = None
    for i in (1, 2, 3):
        f.write_text(f"v{i}")
        r = run_ps(store, "-Path", f, "-Why", f"b{i}")
        assert r.returncode == 0, r.stdout + r.stderr
        m = BACKUP_LINE.search(r.stdout)
        assert m, r.stdout
        last_id = m.group(3)
    kept = {p.read_bytes() for p in baks(f)}
    assert kept == {b"v2", b"v3"}, "oldest backup must be pruned, newest two kept"
    last_rec = [r for r in recs(store) if r["id"] == last_id]
    assert last_rec and last_rec[0].get("extra", {}).get("pruned_baks") == 1
