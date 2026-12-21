#!/usr/bin/env python3
"""test_uaw_dynamic_skill_bridge.py — UAW 다이나믹 스킬 브릿지 포커스 테스트.

검증 항목:
  - 볼츠만 소프트맥스 합계 = 1.0 (극단 온도/점수에서도 수치 안정)
  - EWMA 수렴 (상수/교대 metric)
  - 안티프래자일 서킷 브레이커 트리거 (Dawn Bypass: 연속 마찰 스킬 강등)
  - 무결성 캐시 쓰기/재사용
  - dot_tool_pick.pick() 의 uawDynamic 주입 + 브릿지 예외 시 fail-soft
  - grokbot_skill_catalog.match()/list 연동

실행: python -B -m unittest scripts/test_uaw_dynamic_skill_bridge.py (exit 0)
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import dot_tool_pick as dtp                      # noqa: E402
import grokbot_skill_catalog as gsc             # noqa: E402
import uaw_dynamic_skill_bridge as uaw          # noqa: E402


_ROLLOUT_SEQ = iter(range(10_000, 99_999))


def _write_rollout(dirpath: Path, day_offset: int, mtime: float,
                   lines: list[str]) -> Path:
    d = date.fromordinal(date.today().toordinal() - day_offset)
    name = ("rollout-%04d-%02d-%02dT09-00-00-aaaa%04d-bbbb-cccc-dddd.jsonl"
            % (d.year, d.month, d.day, next(_ROLLOUT_SEQ)))
    p = dirpath / name
    p.write_bytes("\n".join(lines).encode("utf-8") + b"\n")
    os.utime(p, (mtime, mtime))
    return p


def _tool_pair(skill, output, call_id="call-1", **result_fields):
    return [json.dumps({"type": "response_item", "payload": payload}) for payload in (
        {"type": "function_call", "name": skill,
         "arguments": "{}", "call_id": call_id},
        {"type": "function_call_output", "output": output,
         "call_id": call_id, **result_fields},
    )]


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


class TestBoltzmann(unittest.TestCase):
    def test_sums_to_one(self):
        for xs in ([0.0], [1.0, 2.0, 3.0], [-5.0, 0.0, 5.0, 10.0]):
            for tau in (0.05, 0.3, 1.0, 100.0):
                ps = uaw.boltzmann(xs, tau)
                self.assertEqual(len(ps), len(xs))
                self.assertAlmostEqual(sum(ps), 1.0, places=9)
                self.assertTrue(all(0.0 <= p <= 1.0 for p in ps))

    def test_numerically_stable_extremes(self):
        ps = uaw.boltzmann([1000.0, 0.0, -1000.0], 0.05)
        self.assertAlmostEqual(sum(ps), 1.0, places=9)
        self.assertAlmostEqual(ps[0], 1.0, places=6)
        # tau -> inf 면 균등 분포에 수렴
        ps = uaw.boltzmann([1.0, 2.0, 4.0], 1e9)
        self.assertTrue(all(abs(p - 1.0 / 3) < 1e-6 for p in ps))

    def test_empty_and_zero_tau(self):
        self.assertEqual(uaw.boltzmann([], 1.0), [])
        ps = uaw.boltzmann([1.0, 1.0], 0.0)  # tau 하한 클램프
        self.assertAlmostEqual(sum(ps), 1.0, places=9)


class TestEwma(unittest.TestCase):
    def test_converges_to_constant(self):
        e = uaw.ewma_series([1.0] * 100)
        self.assertAlmostEqual(e, 1.0, places=6)
        e = uaw.ewma_series([0.0] * 100)
        self.assertAlmostEqual(e, 0.0, places=6)

    def test_weights_recent_more(self):
        # 최근 값 1.0이 과거 0.0보다 크게 반영된다 (alpha=0.20).
        e = uaw.ewma_series([0.0] * 20 + [1.0] * 5)
        self.assertGreater(e, 0.5)
        self.assertLess(e, 1.0)

    def test_init_prior(self):
        self.assertEqual(uaw.ewma_series([], init=0.5), 0.5)


class TestAnnealing(unittest.TestCase):
    def test_temperature_anneals(self):
        self.assertEqual(uaw.temperature(0), uaw.TAU0)
        self.assertLess(uaw.temperature(100), uaw.temperature(10))
        self.assertEqual(uaw.temperature(10_000), uaw.TAU_MIN)


class TestCircuitBreaker(_TmpSessions):
    def _seed(self):
        now = time.time()
        # 세션1(가장 오래됨): bad 스킬 등장, 마찰 없음
        _write_rollout(self.sessions, 0, now - 300,
                       ['{"type":"response_item"} demo1-bad-skill start'])
        # 세션2,3: bad 스킬 등장 + apply_patch 실패/invalid hunk/lease 충돌
        for i, off in enumerate((200, 100)):
            _write_rollout(self.sessions, 0, now - off, _tool_pair(
                'demo1-bad-skill', 'invalid hunk source-lease-drift', status='failed'))
        # 세션4(최신): good 스킬만, 클린
        _write_rollout(self.sessions, 0, now - 10,
                       ['{"type":"response_item"} demo1-good-skill clean run'])

    def test_circuit_opens_and_bypasses(self):
        self._seed()
        r = uaw.rank_skills(["demo1-bad-skill", "demo1-good-skill"],
                            root=ROOT, refresh=True)
        self.assertEqual(r["circuitStatus"], "open")
        self.assertEqual(r["gear"], "dawn-bypass")
        self.assertIn("demo1-bad-skill", r["openSkills"])
        self.assertTrue(r["scores"]["demo1-bad-skill"]["circuitOpen"])
        self.assertFalse(r["scores"]["demo1-good-skill"]["circuitOpen"])
        # Dawn Bypass: 열린 서킷은 랭킹 최하위 — 대체 스킬 자동 승격
        self.assertEqual(r["rankedSkills"][0], "demo1-good-skill")
        self.assertEqual(r["rankedSkills"][-1], "demo1-bad-skill")
        # 연속 실패 카운트 확인
        self.assertGreaterEqual(
            r["scores"]["demo1-bad-skill"]["uses"], 1)
        self.assertEqual(r['scores']['demo1-bad-skill']['consecutiveFailures'], 2)
        obs = uaw.observe_sessions(skill_names=['demo1-bad-skill', 'demo1-good-skill'])
        linked = [s['linkedOutcomes'] for s in obs['sessions'] if s['linkedOutcomes']]
        self.assertEqual(len(linked), 2)
        self.assertTrue(all(e['demo1-bad-skill']['friction'] > 0 for e in linked))

    def test_mention_only_keeps_diagnostics_without_skill_penalty(self):
        now = time.time()
        for offset in (30, 10):
            _write_rollout(self.sessions, 0, now - offset, ['demo1-bad-skill needle invalid hunk'])
        out = uaw.rank_skills(['demo1-bad-skill'], refresh=True)
        self.assertEqual(out['rawSignatures']['applypatch_invalid_hunk'], 2)
        self.assertEqual(out['scores']['demo1-bad-skill']['uses'], 2)
        self.assertEqual(out['scores']['demo1-bad-skill']['frictionEwma'], 0)
        self.assertEqual(out['scores']['demo1-bad-skill']['consecutiveFailures'], 0)

    def test_success_between_failures_resets_streak(self):
        now = time.time()
        name = 'demo1-bad-skill'
        _write_rollout(self.sessions, 0, now - 20, _tool_pair(name, 'invalid hunk'))
        _write_rollout(self.sessions, 0, now - 10, [
            *_tool_pair(name, 'invalid hunk', 'early'),
            *_tool_pair(name, 'ok', 'success', exit_code=0),
            *_tool_pair(name, 'invalid hunk', 'later'),
        ])
        out = uaw.rank_skills([name], refresh=True)
        self.assertEqual(out['scores'][name]['consecutiveFailures'], 1)
        self.assertFalse(out['scores'][name]['circuitOpen'])

    def test_rank_distinguishes_mention_result_failure_and_unpaired_call(self):
        linked, unpaired = 'demo1-linked', 'demo1-unpaired'
        _write_rollout(self.sessions, 0, time.time(), [
            *_tool_pair(linked, f'invalid hunk {linked}'),
            _tool_pair(unpaired, 'unused', call_id='missing')[0],
        ])
        out = uaw.rank_skills([linked, unpaired], refresh=True)
        for name, expected in ((linked, [2, 1, 1, 0]), (unpaired, [1, 0, 0, 1])):
            row = out['scores'][name]
            self.assertEqual([row[key] for key in ('mentions', 'linkedResults', 'linkedFailures',
                                                  'unpairedCalls')], expected)

    def test_mention_needle_and_ambiguous_results_never_penalize(self):
        now = time.time()
        for offset in (30, 10):
            _write_rollout(self.sessions, 0, now - offset, [
                'demo1-bad-skill needle invalid hunk',
                *_tool_pair('demo1-bad-skill', 'invalid hunk', 'ambiguous', status='failed'),
                *_tool_pair('demo1-other', 'lease-conflict', 'ambiguous', status='failed'),
                *_tool_pair('demo1-bad-skill', 'needle invalid hunk', 'success', exit_code=0),
            ])
        out = uaw.rank_skills(['demo1-bad-skill', 'demo1-other'], refresh=True)
        for row in out['scores'].values():
            self.assertGreater(row['uses'], 0)
            self.assertEqual(row['frictionEwma'], 0)
            self.assertFalse(row['circuitOpen'])

    def test_no_sessions_degrades_neutral(self):
        # 빈 세션 dir → 관측 없음, 균등 중립 확률
        r = uaw.rank_skills(["skill-a", "skill-b"], root=ROOT, refresh=True)
        ps = [v["p"] for v in r["scores"].values()]
        self.assertAlmostEqual(sum(ps), 1.0, places=9)
        self.assertEqual(r["degraded"], "no-observations")


class TestRolloutScan(_TmpSessions):
    def test_lease_spellings_and_session_token_snapshot(self):
        events = [json.dumps({'type': 'event_msg', 'payload': {'type': 'token_count',
                   'info': {'total_token_usage': {'total_tokens': total},
                            'last_token_usage': {'total_tokens': last}}}})
                  for total, last in ((100, 100), (160, 60), (True, 8))]
        _write_rollout(self.sessions, 0, time.time(), [
            'demo1-skill lease-conflict lease conflict lease[- ]conflict invalid hunk',
            '{"total_tokens": 999}', *events])
        obs = uaw.observe_sessions(skill_names=['demo1-skill'])
        self.assertEqual(obs['sessions'][0]['friction'], 3)
        self.assertEqual(obs['sessions'][0]['rawSignatures']['lease_conflict'], 2)
        self.assertEqual(obs['sessions'][0]['tokens'], 160)
        stats = uaw.aggregate(obs, skill_names=['demo1-skill'])['skills']['demo1-skill']
        self.assertIsNone(stats.get('tokens'))

    def test_tail_boundary_lf_and_crlf(self):
        cap = uaw.MAX_ROLLOUT_TAIL_BYTES
        target = b'demo1-needle'
        path = _write_rollout(self.sessions, 0, time.time(), [])
        for ending in (b'\n', b'\r\n'):
            for delta in (-1, 0, 1):
                with self.subTest(ending=ending, delta=delta):
                    prefix = b'x' * 16 + ending
                    record = target + ending
                    path.write_bytes(prefix + record + b'x' * (cap - len(record) + delta))
                    obs = uaw.observe_sessions(skill_names=['demo1-needle'])
                    self.assertEqual(obs['sessions'][0]['mentions']['demo1-needle'], int(delta <= 0))
                    self.assertTrue(obs['sessions'][0]['truncated'])
        path.write_bytes(b'x' * cap + b' ' + target)
        obs = uaw.observe_sessions(skill_names=['demo1-needle'])
        self.assertEqual(obs['sessions'][0]['mentions']['demo1-needle'], 0)


class TestCache(_TmpSessions):
    def test_window_source_candidates_and_rules_bind_cache(self):
        _write_rollout(self.sessions, 2, time.time(), ['demo1-x clean'])
        ranking = lambda **kw: uaw.rank_skills(['demo1-x'], root=ROOT, **kw)
        self.assertEqual(ranking(days=7)['scores']['demo1-x']['uses'], 1)
        self.assertEqual(ranking(days=1)['scores']['demo1-x']['uses'], 0)
        self.assertEqual(ranking(days=1, refresh=True)['scores']['demo1-x']['uses'], 0)
        other = self.sessions.parent / 'other'
        other.mkdir()
        self.assertEqual(ranking(days=7, sessions_dir=other)['scores']['demo1-x']['uses'], 0)
        self.assertEqual(ranking(days=7)['scores']['demo1-x']['uses'], 1)
        self.assertIsNone(uaw.load_fresh_cache(ROOT))
        self.assertIsNotNone(uaw.load_fresh_cache(ROOT, skill_names=['demo1-x']))
        self.assertIsNone(uaw.load_fresh_cache(ROOT, skill_names=['demo1-y']))
        cache = json.loads(self.cache.read_text(encoding='utf-8'))
        for key, stale in [('referenceDate', (date.today() - timedelta(days=1)).isoformat()),
                           ('attributionRulesVersion', -1)]:
            with self.subTest(key=key):
                wrong = {**cache, 'context': {**cache['context'], key: stale}}
                self.cache.write_text(json.dumps(wrong), encoding='utf-8')
                self.assertIsNone(uaw.load_fresh_cache(ROOT, skill_names=['demo1-x']))
                with mock.patch.object(uaw, 'observe_sessions') as scan:
                    self.assertEqual(ranking(precomputed=wrong)['scores']['demo1-x']['uses'], 0)
                scan.assert_not_called()

    def test_cache_written_and_reused(self):
        _write_rollout(self.sessions, 0, time.time() - 10,
                       ["demo1-x clean"])
        uaw.rank_skills(["demo1-x"], root=ROOT, refresh=True)
        self.assertTrue(self.cache.is_file())
        data = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], uaw.SCHEMA)
        self.assertIn("demo1-x", data["skills"])
        # TTL 내 재호출은 캐시를 타고 동일 결과를 돌려준다
        t0 = time.perf_counter()
        r = uaw.rank_skills(["demo1-x"], root=ROOT)
        self.assertLess((time.perf_counter() - t0) * 1000, 500)
        self.assertIn("demo1-x", r["scores"])


class TestDotToolPickIntegration(_TmpSessions):
    def test_pick_injects_uaw_dynamic(self):
        _write_rollout(self.sessions, 0, time.time() - 10,
                       ["demo1-db-agent-cli clean"])
        default_out = dtp.pick(ROOT, "db check lmsdb")
        self.assertEqual(default_out["intent"], "db-check")
        self.assertIsNone(default_out.get("uawDynamic"))
        out = dtp.pick(ROOT, "db check lmsdb", uaw_cached_only=False)
        self.assertEqual(out["intent"], "db-check")
        dyn = out.get("uawDynamic")
        self.assertIsNotNone(dyn, "uawDynamic 필드 주입 필요")
        for key in ("boltzmannScore", "temperature", "gear",
                    "circuitStatus", "rankedSkills"):
            self.assertIn(key, dyn)
        self.assertIsInstance(dyn["boltzmannScore"], float)
        self.assertEqual(out["executionStatus"], "NOT_RUN")

    def test_pick_failsafe_on_bridge_error(self):
        with mock.patch.object(uaw, "rank_skills",
                               side_effect=RuntimeError("boom")) as rank:
            out = dtp.pick(ROOT, "db check lmsdb", uaw_cached_only=False)
        rank.assert_called_once()
        self.assertEqual(out["intent"], "db-check")
        self.assertEqual(out["primaryCommand"],
                         "python -B scripts/db_agent.py preset "
                         "nova-focus|lens-settings|counts")

    def test_use_proxy_does_not_override_stronger_match(self):
        cache = {"schema": uaw.SCHEMA, "context": uaw._observation_context(),
                 "generatedEpoch": time.time(), "totalUses": 100,
                 "skills": {"web-search": {"uses": 100}}}
        with mock.patch.object(uaw, "_load_cache", return_value=cache):
            out = dtp.pick(ROOT, "db check lmsdb for channel counts. No web search.")
        self.assertEqual(out["uawDynamic"]["rankedSkills"][0], "web-search")
        self.assertEqual(out["intent"], "db-check")
        self.assertEqual(out["executionStatus"], "NOT_RUN")

    def test_cached_only_pick_uses_one_snapshot_without_refresh(self):
        cache = {"schema": uaw.SCHEMA, "context": uaw._observation_context(),
                 "generatedEpoch": time.time(), "skills": {}}
        with (mock.patch.object(uaw, "_load_cache", side_effect=[cache, None]) as read,
              mock.patch.object(uaw, "observe_sessions", wraps=uaw.observe_sessions) as scan,
              mock.patch.object(uaw, "_write_cache", wraps=uaw._write_cache) as write):
            out = dtp.pick(ROOT, "db check lmsdb")
        read.assert_called_once()
        scan.assert_not_called()
        write.assert_not_called()
        self.assertIsNotNone(out.get("uawDynamic"))

    def test_same_fit_routes_use_health_and_circuit(self):
        entries = [(-2, 0, {"id": "alpha"}), (-2, 1, {"id": "beta"}),
                   (-1, 2, {"id": "gamma"})]
        scores = {"alpha": {"p": 0.81, "circuitOpen": True},
                  "beta": {"p": 0.04}, "gamma": {"p": 0.15}}
        with mock.patch.object(uaw, "rank_skills", return_value={"scores": scores}):
            ranked, _ = dtp._uaw_reweight(ROOT, entries)
            self.assertEqual([r[2]["id"] for r in ranked], ["beta", "alpha", "gamma"])
            scores["alpha"]["circuitOpen"] = False
            ranked, _ = dtp._uaw_reweight(ROOT, entries)
        self.assertEqual([r[2]["id"] for r in ranked], ["alpha", "beta", "gamma"])

    def test_cli_still_works(self):
        self.assertEqual(dtp.main(["--table"]), 0)


class TestGrokbotCatalogIntegration(_TmpSessions):
    def test_match_and_list(self):
        catalog = gsc.load_catalog()
        self.assertTrue(catalog, "레시피 카탈로그가 비어 있다")
        hits = gsc.match("handoff", catalog)
        self.assertTrue(hits, "match() 결과가 비어 있다")
        self.assertEqual(gsc.main(["list"]), 0)
        self.assertEqual(gsc.main(["list", "--json"]), 0)


class TestSkillNameDiscovery(unittest.TestCase):
    """D03 회귀: 경로·디렉터리 토큰이 스킬명으로 오인되지 않는다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.sessions = tmp / "sessions"
        self.sessions.mkdir()
        self.skill_root = tmp / "skillroots"
        self.cache = tmp / "uaw_skill_cache.json"
        self._old = {k: os.environ.get(k) for k in
                     ("UAW_SESSIONS_DIR", "UAW_SKILL_CACHE",
                      "UAW_SKILL_ROOTS")}
        os.environ["UAW_SESSIONS_DIR"] = str(self.sessions)
        os.environ["UAW_SKILL_CACHE"] = str(self.cache)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _install_skill(self, root, name):
        d = Path(root) / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text("# %s\n" % name, encoding="utf-8")
        return d

    @staticmethod
    def _mention_keys(obs):
        out = set()
        for s in obs["sessions"]:
            out.update((s.get("mentions") or {}).keys())
        return out

    def test_discover_skill_names_finds_skill_md(self):
        root = self.skill_root / "a"
        self._install_skill(root, "demo1-alpha")
        self._install_skill(root, "demo1-beta")
        nested = self.skill_root / "plugins" / "p1" / "skills"
        self._install_skill(nested, "plugin-skill")
        os.environ["UAW_SKILL_ROOTS"] = os.pathsep.join(
            [str(root), str(nested)])
        disc = uaw._discover_skill_names()
        self.assertEqual(disc["namesSource"], "env:UAW_SKILL_ROOTS")
        self.assertEqual(disc["names"],
                         ["demo1-alpha", "demo1-beta", "plugin-skill"])

    def test_discovery_reuses_directory_entries_and_sees_changes(self):
        root = self.skill_root
        nested = self._install_skill(root / "bundle", "actual")
        (root / "SKILL.md").touch()  # The container itself is not a skill.
        (root / "empty" / "SKILL.md").mkdir(parents=True)
        os.environ["UAW_SKILL_ROOTS"] = os.pathsep.join([str(root / "absent"), str(root)])
        with mock.patch.object(os, "stat", wraps=os.stat) as stat:
            found = uaw._discover_skill_names()
        self.assertEqual(found["names"], ["actual"])
        self.assertEqual(found["roots"], [root.as_posix()])
        self.assertFalse(any(Path(call.args[0]).name == "SKILL.md"
                             for call in stat.call_args_list))
        (nested / "SKILL.md").unlink()
        self._install_skill(root, "added")
        self.assertEqual(uaw._discover_skill_names()["names"], ["added"])

    def test_path_tokens_never_become_skill_names(self):
        root = self.skill_root / "a"
        self._install_skill(root, "real-skill-one")
        os.environ["UAW_SKILL_ROOTS"] = str(root)
        _write_rollout(self.sessions, 0, time.time() - 10, [
            "run C:\\AbandonWare\\demo-1\\demo-1\\src\\data\\"
            "agent-handoff\\x and docs/agents-rules/y "
            ".agents/skills/real-skill-one",
            "demo-1 agent-handoff agents-rules agent demo1 path noise"])
        obs = uaw.observe_sessions()
        self.assertEqual(obs["namesSource"], "env:UAW_SKILL_ROOTS")
        self.assertEqual(obs["skillNames"], ["real-skill-one"])
        mentions = self._mention_keys(obs)
        self.assertEqual(mentions, {"real-skill-one"})
        for bogus in ("demo-1", "agent", "agent-handoff", "agents-rules",
                      "skills", "data", "docs", "src"):
            self.assertNotIn(bogus, mentions)
        agg = uaw.aggregate(obs)
        self.assertEqual(set(agg["skills"]), {"real-skill-one"})
        self.assertEqual(agg["namesSource"], "env:UAW_SKILL_ROOTS")

    def test_no_skill_names_skips_mentions_cleanly(self):
        empty = self.skill_root / "empty"
        empty.mkdir(parents=True)
        os.environ["UAW_SKILL_ROOTS"] = str(empty)
        _write_rollout(self.sessions, 0, time.time() - 10,
                       ["demo1-anything agent-handoff noise"])
        obs = uaw.observe_sessions()
        self.assertEqual(obs["namesSource"], "env:UAW_SKILL_ROOTS")
        self.assertEqual(obs["skillNames"], [])
        for s in obs["sessions"]:
            self.assertFalse(s.get("mentions"))
        agg = uaw.aggregate(obs)
        self.assertEqual(agg["skills"], {})
        self.assertEqual(agg["namesSource"], "env:UAW_SKILL_ROOTS")

    def test_explicit_skill_names_override_discovery(self):
        root = self.skill_root / "a"
        self._install_skill(root, "discovered-skill")
        os.environ["UAW_SKILL_ROOTS"] = str(root)
        _write_rollout(self.sessions, 0, time.time() - 10,
                       ["explicit-skill-x mention discovered-skill mention"])
        obs = uaw.observe_sessions(skill_names=["explicit-skill-x"])
        self.assertEqual(obs["namesSource"], "explicit")
        self.assertEqual(self._mention_keys(obs), {"explicit-skill-x"})
        agg = uaw.aggregate(obs, skill_names=["explicit-skill-x"])
        self.assertEqual(agg["namesSource"], "explicit")
        self.assertEqual(set(agg["skills"]), {"explicit-skill-x"})

    def test_skill_name_does_not_match_inside_larger_token(self):
        root = self.skill_root / "a"
        self._install_skill(root, "pdf")
        os.environ["UAW_SKILL_ROOTS"] = str(root)
        _write_rollout(self.sessions, 0, time.time() - 10,
                       ["mypdf pdfx spawn_pdf pdf-parser pdf"])
        obs = uaw.observe_sessions()
        mentions = {}
        for s in obs["sessions"]:
            for k, v in (s.get("mentions") or {}).items():
                mentions[k] = mentions.get(k, 0) + v
        self.assertEqual(mentions, {"pdf": 1})

    def test_default_discovery_finds_repo_skills(self):
        os.environ.pop("UAW_SKILL_ROOTS", None)
        disc = uaw._discover_skill_names()
        self.assertEqual(disc["namesSource"], "discovered")
        self.assertIn("demo1-work-ledger", disc["names"])
        for bogus in ("demo-1", "agent", "agent-handoff", "agents-rules"):
            self.assertNotIn(bogus, disc["names"])

    def test_schema_version_v3(self):
        self.assertEqual(uaw.SCHEMA, "awx.uaw-skill-bridge.v3")


if __name__ == "__main__":
    unittest.main(verbosity=2)
