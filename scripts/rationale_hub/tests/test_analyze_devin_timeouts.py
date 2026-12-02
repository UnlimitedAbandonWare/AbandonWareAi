# -*- coding: utf-8 -*-
"""pytest -q scripts/rationale_hub/tests/test_analyze_devin_timeouts.py

fixture runs 폴더만 사용 — 실제 devin-dispatch runs 나 store 는 절대 건드리지 않는다.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HUB))

import analyze_devin_timeouts as adt  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 10, 12, 0, 0, tzinfo=KST)


def mk_run(runs: Path, name: str, *, exit_code=None, verdict=None, prompt=None,
           meta=None, minutes=10.0, started=None) -> Path:
    """최소 run 폴더 fixture. exit_code 있으면 finished, mtime=started+minutes."""
    d = runs / name
    d.mkdir(parents=True)
    st = started or adt.started_from_name(name)
    if meta is not None:
        (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    if prompt is not None:
        (d / "PROMPT.txt").write_text(prompt, encoding="utf-8")
    if verdict is not None:
        (d / "verdict.txt").write_text(verdict, encoding="utf-8")
    if exit_code is not None:
        ec = d / "exit_code.txt"
        ec.write_text(str(exit_code), encoding="utf-8")
        mtime = (st + timedelta(minutes=minutes)).timestamp()
        os.utime(ec, (mtime, mtime))
    return d


@pytest.fixture()
def runs(tmp_path):
    d = tmp_path / "runs"
    d.mkdir()
    return d


# ------------------------------------------------------------- 개별 파서
def test_owner_from_dirname():
    assert adt.parse_owner("20261110-114313_PASTE_DEVIN_rat-d02-x_20261110_76328e1e") == "rat"
    assert adt.parse_owner("dispatch-20261101-031753_PASTE_DEVIN_sa-19_20261101-0315_9b156a79") == "sa"
    assert adt.parse_owner("20261110-000000_plain-folder") == "other"


def test_started_from_name_both_prefixes():
    a = adt.started_from_name("20261110-114313_PASTE_DEVIN_x_1")
    b = adt.started_from_name("dispatch-20261101-031753_PASTE_DEVIN_x_1")
    assert a == datetime(2026, 11, 10, 11, 43, 13, tzinfo=KST)
    assert b == datetime(2026, 11, 1, 3, 17, 53, tzinfo=KST)
    assert adt.started_from_name("no-timestamp-here") is None


def test_started_prefers_meta_startedat(runs):
    meta = {"startedAt": "2026-11-10T01:00:00+00:00"}  # 10:00 KST (dirname 은 11:00)
    d = mk_run(runs, "20261110-110000_PASTE_DEVIN_rat-a_1", meta=meta)
    row = adt.scan_run(d)
    assert row["started"] == datetime(2026, 11, 10, 10, 0, 0, tzinfo=KST)


def test_files_count_from_meta(runs):
    meta = {"admission": {"files": ["a.py", "b.py", "c.py"]}}
    d = mk_run(runs, "20261110-110000_PASTE_DEVIN_rat-a_1", meta=meta)
    assert adt.scan_run(d)["files"] == 3
    d2 = mk_run(runs, "20261110-110100_PASTE_DEVIN_rat-b_1")  # meta 없음
    assert adt.scan_run(d2)["files"] is None


# ------------------------------------------------------------- run 스캔
def test_timeout_flag_and_finished(runs):
    mk_run(runs, "20261110-110000_PASTE_DEVIN_rat-a_1", exit_code=124, verdict="TIMEOUT")
    mk_run(runs, "20261110-110100_PASTE_DEVIN_rat-b_1", exit_code=0, verdict="DONE")
    mk_run(runs, "20261110-110200_PASTE_DEVIN_rat-c_1")  # 미종료
    rows = adt.scan_runs(runs, NOW, hours=48)
    assert len(rows) == 3
    by = {r["owner"] + str(i): r for i, r in enumerate(rows)}
    to = [r for r in rows if r["timeout"]]
    un = [r for r in rows if not r["finished"]]
    ok = [r for r in rows if r["finished"] and not r["timeout"]]
    assert len(to) == 1 and to[0]["owner"] == "rat" and to[0]["exit_code"] == "124"
    assert len(un) == 1 and un[0]["verdict"] == ""
    assert len(ok) == 1 and ok[0]["verdict"] == "DONE"


def test_window_hours_filter(runs):
    mk_run(runs, "20261110-110000_PASTE_DEVIN_rat-a_1", exit_code=0)
    mk_run(runs, "20261108-110000_PASTE_DEVIN_rat-old_1", exit_code=0)  # 49h 전
    rows = adt.scan_runs(runs, NOW, hours=48)
    assert len(rows) == 1
    assert len(adt.scan_runs(runs, NOW, hours=96)) == 2


def test_duration_minutes(runs):
    mk_run(runs, "20261110-110000_PASTE_DEVIN_rat-a_1", exit_code=124, minutes=25.0)
    row = adt.scan_runs(runs, NOW, hours=48)[0]
    assert row["minutes"] == pytest.approx(25.0, abs=0.05)


def test_step_count_patterns():
    assert adt.count_steps("D1: aa\nD2: bb\nD4: cc") == 3
    assert adt.count_steps("1. aa\n2. bb\n서론\n3) cc") == 3
    assert adt.count_steps("단계 없는 지시서") == 0


def test_char_bucket_boundaries():
    assert adt.bucket_of(0, adt.CHAR_BUCKETS) == "<4k"
    assert adt.bucket_of(3999, adt.CHAR_BUCKETS) == "<4k"
    assert adt.bucket_of(4000, adt.CHAR_BUCKETS) == "4-8k"
    assert adt.bucket_of(32000, adt.CHAR_BUCKETS) == ">=32k"
    assert adt.bucket_of(None, adt.CHAR_BUCKETS) == "unknown"


# ------------------------------------------------------------- 상관·추천·출력
def _seed(runs):
    """소형=성공, 대형=timeout 편중 fixture."""
    small = "x" * 2000
    big = "x" * 20000
    for i in range(4):
        mk_run(runs, f"20261110-0{i}0000_PASTE_DEVIN_rat-s{i}_1", exit_code=0,
               verdict="DONE", prompt=small, meta={"admission": {"files": ["a"]}})
    for i in range(4):
        mk_run(runs, f"20261110-1{i}0000_PASTE_DEVIN_grok-b{i}_1", exit_code=124,
               verdict="TIMEOUT", prompt=big, meta={"admission": {"files": ["a"] * 8}})
    mk_run(runs, "20261110-113000_PASTE_DEVIN_grok-b9_1", exit_code=0,
           verdict="DONE", prompt=big, meta={"admission": {"files": ["a"] * 8}})


def test_correlate_buckets(runs):
    _seed(runs)
    rep = adt.build_report(adt.scan_runs(runs, NOW, hours=48), hours=48)
    cb = {b["bucket"]: b for b in rep["prompt_size"]}
    assert cb["<4k"]["finished"] == 4 and cb["<4k"]["timeouts"] == 0
    assert cb["16-32k"]["finished"] == 5 and cb["16-32k"]["timeouts"] == 4
    assert cb["16-32k"]["timeout_pct"] == 80.0
    assert rep["overall"]["finished"] == 9 and rep["overall"]["timeouts"] == 4


def test_top_owners_limit_and_evidence(runs):
    _seed(runs)
    rep = adt.build_report(adt.scan_runs(runs, NOW, hours=48), hours=48)
    top = rep["top_owners"]
    assert top[0]["owner"] == "grok" and top[0]["timeouts"] == 4
    assert len(top[0]["evidence_runs"]) == 4
    assert all(len(t["evidence_runs"]) <= 8 for t in top)
    assert len(top) <= 5


def test_recommend_split_size(runs):
    _seed(runs)
    rep = adt.build_report(adt.scan_runs(runs, NOW, hours=48), hours=48)
    rec = rep["recommendation"]
    # <4k 와 4-8k(빈 버킷=safe 취급 금지, 표본 없으면 건너뜀) → 4-8k 는 표본 0 이라 마지막 안전 버킷은 <4k
    assert rec["max_prompt_chars"] == 4000
    assert rec["max_files"] == 3
    assert rec["rule"]


def test_main_writes_outputs_and_never_touches_runs(runs, tmp_path):
    _seed(runs)
    secret = "SECRET_CANARY_9f8e7d"
    (runs / "20261110-113000_PASTE_DEVIN_grok-b9_1" / "PROMPT.txt").write_text(secret, encoding="utf-8")
    before = sorted(p.name for p in runs.rglob("*"))
    out = tmp_path / "analysis"
    rc = adt.main(["--runs", str(runs), "--hours", "48", "--out", str(out),
                   "--now", NOW.isoformat()])
    after = sorted(p.name for p in runs.rglob("*"))
    assert rc == 0 and before == after  # runs 폴더 쓰기 0
    js = json.loads((out / "devin_timeouts.json").read_text(encoding="utf-8"))
    md = (out / "devin_timeouts.md").read_text(encoding="utf-8")
    assert js["overall"]["timeouts"] == 4
    assert "grok" in md and secret not in md
    assert secret not in json.dumps(js, ensure_ascii=False)  # 프롬프트 원문 유출 금지
