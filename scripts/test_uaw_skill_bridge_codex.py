#!/usr/bin/env python3
"""test_uaw_skill_bridge_codex.py — codex-mode MoE/JB-CB/오프로드 포커스 테스트.

검증 항목:
  - JB(점프백)/CB(서킷브레이크) 실패 패턴 signature -> 스킬별 EWMA 귀인
  - codex-mode 에서 jb/cb 패널티가 x 점수를 낮춘다
  - 오프로드 가중: Devin 위임 힌트 스킬이 codex-mode 에서 승격된다
  - MoE Strategy Selector: 4전문가 게이팅 합계 1.0 + strategy 일치
  - --top N 절단 + --codex-mode CLI JSON 출력
  - fail-soft: 세션 없음/빈 후보에서도 균등 확률 유지

실행: python -B -m unittest discover -s scripts -p test_uaw_skill_bridge_codex.py
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import uaw_dynamic_skill_bridge as uaw          # noqa: E402
from test_uaw_dynamic_skill_bridge import _tool_pair  # noqa: E402


_ROLLOUT_SEQ = iter(range(30_000, 99_999))


def _write_rollout(dirpath: Path, mtime: float, lines: list) -> Path:
    d = date.today()
    name = ("rollout-%04d-%02d-%02dT09-00-00-cccc%04d-dddd-eeee-ffff.jsonl"
            % (d.year, d.month, d.day, next(_ROLLOUT_SEQ)))
    p = dirpath / name
    p.write_bytes("\n".join(lines).encode("utf-8") + b"\n")
    os.utime(p, (mtime, mtime))
    return p


class _TmpSessions(unittest.TestCase):
    """env 로 세션/캐시 경로를 tmp로 격리하는 공통 베이스."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.sessions = tmp / "sessions"
        self.sessions.mkdir()
        self.cache = tmp / "uaw_skill_cache.json"
        self._old = {k: os.environ.get(k)
                     for k in ("UAW_SESSIONS_DIR", "UAW_SKILL_CACHE")}
        os.environ["UAW_SESSIONS_DIR"] = str(self.sessions)
        os.environ["UAW_SKILL_CACHE"] = str(self.cache)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()


class TestJbCbPenalty(_TmpSessions):
    def _seed(self):
        now = time.time()
        for off in (300, 200):  # jb 스킬: 재시도 루프 signature 2세션
            _write_rollout(self.sessions, now - off, _tool_pair(
                "demo1-jb-skill", "retry invalid hunk try again reattempt "
                "Failed to find expected lines", status="failed"))
        # cb 스킬: 하드 중단성 signature 1세션
        _write_rollout(self.sessions, now - 100, _tool_pair(
            "demo1-cb-skill", "timed out rate limit CIRCUIT_OPEN circuit open",
            status="failed"))
        _write_rollout(self.sessions, now - 10,
                       ["demo1-clean-skill clean run"])

    def test_jb_cb_ewma_attributed(self):
        self._seed()
        r = uaw.rank_skills(["demo1-jb-skill", "demo1-cb-skill",
                             "demo1-clean-skill"], root=ROOT, refresh=True,
                            codex_mode=True)
        s = r["scores"]
        self.assertGreater(s["demo1-jb-skill"]["jb"], 0.0)
        self.assertGreater(s["demo1-cb-skill"]["cb"], 0.0)
        self.assertEqual(s["demo1-clean-skill"]["jb"], 0.0)
        self.assertEqual(s["demo1-clean-skill"]["cb"], 0.0)

    def test_jb_cb_lowers_x_in_codex_mode(self):
        self._seed()
        names = ["demo1-jb-skill", "demo1-cb-skill", "demo1-clean-skill"]
        off = uaw.rank_skills(names, root=ROOT, refresh=True, codex_mode=False)
        on = uaw.rank_skills(names, root=ROOT, refresh=True, codex_mode=True)
        for n in ("demo1-jb-skill", "demo1-cb-skill"):
            self.assertLess(on["scores"][n]["x"], off["scores"][n]["x"])

    def test_jb_cb_fields_always_present(self):
        self._seed()
        r = uaw.rank_skills(["demo1-jb-skill"], root=ROOT, refresh=True)
        for k in ("jb", "cb", "offload"):
            self.assertIn(k, r["scores"]["demo1-jb-skill"])


class TestOffloadWeighting(_TmpSessions):
    def test_devin_hint_skill_boosted(self):
        _write_rollout(self.sessions, time.time() - 20, [
            "devin-dispatch-cli delegated run",
            "plain-local-cli local run"])
        names = ["plain-local-cli", "devin-dispatch-cli"]
        on = uaw.rank_skills(names, root=ROOT, refresh=True, codex_mode=True)
        s = on["scores"]
        self.assertGreater(s["devin-dispatch-cli"]["offload"],
                           s["plain-local-cli"]["offload"])
        self.assertGreater(s["devin-dispatch-cli"]["x"],
                           s["plain-local-cli"]["x"])
        self.assertEqual(on["rankedSkills"][0], "devin-dispatch-cli")

    def test_offload_score_bounds(self):
        self.assertAlmostEqual(
            uaw._offload_score("devin-dispatch",
                               {"uses": 0, "tokens": 0}), 0.8)
        plain = uaw._offload_score("zz-plain", {"uses": 0, "tokens": 0})
        self.assertEqual(plain, 0.2)
        heavy = uaw._offload_score("zz-plain",
                                   {"uses": 2, "tokens": 900_000})
        self.assertLess(heavy, plain)
        for v in (plain, heavy):
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, 1.0)


class TestMoeSelector(_TmpSessions):
    def test_moe_gate_fields_and_strategy(self):
        _write_rollout(self.sessions, time.time() - 10,
                       ["devin-dispatch-cli clean"])
        r = uaw.rank_skills(["devin-dispatch-cli"], root=ROOT,
                            refresh=True, codex_mode=True)
        e = r["scores"]["devin-dispatch-cli"]
        self.assertIn("moe", e)
        self.assertIn("strategy", e)
        gate = e["moe"]
        self.assertEqual(set(gate), set(uaw.MOE_EXPERTS))
        self.assertAlmostEqual(sum(gate.values()), 1.0, places=6)
        self.assertEqual(e["strategy"], max(gate, key=gate.get))

    def test_moe_absent_without_codex_mode(self):
        _write_rollout(self.sessions, time.time() - 10,
                       ["devin-dispatch-cli clean"])
        r = uaw.rank_skills(["devin-dispatch-cli"], root=ROOT, refresh=True)
        e = r["scores"]["devin-dispatch-cli"]
        self.assertNotIn("moe", e)
        self.assertNotIn("strategy", e)
        self.assertNotIn("codex", r)
        self.assertFalse(r["codexMode"])

    def test_codex_meta_block(self):
        _write_rollout(self.sessions, time.time() - 10, ["demo1-x clean"])
        r = uaw.rank_skills(["demo1-x"], root=ROOT, refresh=True,
                            codex_mode=True)
        self.assertTrue(r["codexMode"])
        w = r["codex"]["weights"]
        self.assertEqual(w["jb"], uaw.JB_PENALTY)
        self.assertEqual(w["cb"], uaw.CB_PENALTY)
        self.assertEqual(w["offload"], uaw.OFFLOAD_GAIN)
        self.assertEqual(r["codex"]["moeExperts"], list(uaw.MOE_EXPERTS))


class TestTopFlag(_TmpSessions):
    def test_top_truncates_ranked_keeps_scores(self):
        _write_rollout(self.sessions, time.time() - 10,
                       ["a-skill x", "b-skill x", "c-skill x"])
        r = uaw.rank_skills(["a-skill", "b-skill", "c-skill"], root=ROOT,
                            refresh=True, top=2)
        self.assertEqual(len(r["rankedSkills"]), 2)
        self.assertEqual(len(r["scores"]), 3)
        self.assertEqual(r["top"], 2)

    def test_top_none_keeps_all(self):
        _write_rollout(self.sessions, time.time() - 10,
                       ["a-skill x", "b-skill x"])
        r = uaw.rank_skills(["a-skill", "b-skill"], root=ROOT, refresh=True)
        self.assertEqual(len(r["rankedSkills"]), 2)
        self.assertNotIn("top", r)


class TestCliCodexMode(_TmpSessions):
    def test_codex_mode_top5_json(self):
        _write_rollout(self.sessions, time.time() - 10,
                       ["devin-dispatch-cli clean", "plain-cli clean"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = uaw.main(["--rank", "devin-dispatch-cli,plain-cli",
                           "--codex-mode", "--top", "5",
                           "--sessions-dir", str(self.sessions)])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["codexMode"])
        self.assertIn("codex", out)
        e = out["scores"]["devin-dispatch-cli"]
        for k in ("jb", "cb", "offload", "moe", "strategy"):
            self.assertIn(k, e)
        self.assertLessEqual(len(out["rankedSkills"]), 5)

    def test_codex_mode_no_rank_json(self):
        _write_rollout(self.sessions, time.time() - 10,
                       ["devin-dispatch-cli clean"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = uaw.main(["--codex-mode", "--top", "5",
                           "--sessions-dir", str(self.sessions)])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertIn("codex", out)
        self.assertIn("weights", out["codex"])

    def test_failsafe_empty_sessions(self):
        r = uaw.rank_skills(["a", "b"], root=ROOT, refresh=True,
                            codex_mode=True)
        ps = [v["p"] for v in r["scores"].values()]
        self.assertAlmostEqual(sum(ps), 1.0, places=9)
        self.assertEqual(r["degraded"], "no-observations")
        for v in r["scores"].values():
            for k in ("jb", "cb", "offload", "moe", "strategy"):
                self.assertIn(k, v)

    def test_no_candidates_includes_codex_meta(self):
        r = uaw.rank_skills([], root=ROOT, refresh=True, codex_mode=True)
        self.assertEqual(r["degraded"], "no-candidates")
        self.assertIn("codex", r)
        self.assertIn("jb", r["codex"]["weights"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
