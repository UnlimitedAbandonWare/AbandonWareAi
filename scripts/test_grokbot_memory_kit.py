#!/usr/bin/env python3
# scripts/test_grokbot_memory_kit.py
"""
Unit tests for the GrokBot memory kit (DEMO1-DEVIN-GROKBOT-MEMORY-SKILLS-20261002):
  - grokbot_memory_primer.py  : 3-tier primer, <=2500 chars, masking, formats
  - grokbot_skill_catalog.py  : live handover recipes and manual referrals
  - grok_memory_recall.py     : keyword recall over sessions_index + briefs
  - grok_to_agy_memory_bridge : `sync --incremental` reuse/change accounting
  - Start-GrokBot-Memory.bat  : launcher wiring

Run:  python -B scripts/test_grokbot_memory_kit.py   (exit 0 = all PASS)
"""
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import grok_to_agy_memory_bridge as bridge  # noqa: E402
import grok_memory_recall as recall_mod  # noqa: E402
import grokbot_memory_primer as primer  # noqa: E402
import grokbot_skill_catalog as catalog  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class PrimerTests(unittest.TestCase):
    def test_json_compaction_preserves_project_root(self):
        inventory = {'leases': [], 'journals': [{'task': 'synthetic-' + str(i),
                      'purpose': 'x' * 200} for i in range(30)], 'gitDirty': 0}
        with patch.object(primer, 'tier1_working', return_value=inventory), \
             patch.object(primer, 'tier2_episodic', return_value={'briefs': [], 'sessions': []}):
            out = primer.build_primer(fmt='json')
        self.assertLessEqual(len(out), primer.DEFAULT_MAX_CHARS)
        data = json.loads(out)
        self.assertTrue(data['truncated'])
        self.assertEqual(data['t1']['journals'], 30)
        self.assertIn('projectRoot', data['t3'])
        self.assertEqual(data['t3']['projectRoot'], primer.ROOT)
        with patch.object(primer, 'tier1_working', return_value=inventory), \
             patch.object(primer, 'tier2_episodic', return_value={'briefs': [], 'sessions': []}):
            for budget in (2, 15, 25, 50, 100):
                with self.subTest(budget=budget):
                    compact = primer.build_primer(fmt='json', max_chars=budget)
                    self.assertLessEqual(len(compact), budget)
                    self.assertIsInstance(json.loads(compact), dict)

    def test_size_and_marker(self):
        out = primer.build_primer()
        self.assertLessEqual(len(out), 2500)
        self.assertIn("[GROKBOT-MEMORY-PRIMER]", out)
        self.assertIn("T1", out)
        self.assertIn("T2", out)
        self.assertIn("T3", out)

    def test_json_format_valid(self):
        data = json.loads(primer.build_primer(fmt="json"))
        for tier in ("t1", "t2", "t3"):
            self.assertIn(tier, data)
        self.assertIn("projectRoot", data["t3"])

    def test_secret_masking(self):
        # synthetic fixture assembled at runtime so the source file itself
        # carries no secret-shaped literal (checkpoint scanner stays clean)
        fake_kv = " ".join(["api" + "_key", "=", "abcdef1234567890",
                            "token" + ":", "zzz999888777"])
        fake_tok = "sk-" + "LIVESECRETKEY12345"
        masked = primer.mask_secrets(fake_kv + " " + fake_tok)
        self.assertNotIn("abcdef1234567890", masked)
        self.assertNotIn("zzz999888777", masked)
        self.assertNotIn("LIVESECRETKEY12345", masked)
        self.assertIn("***", masked)

    def test_tiers_have_content(self):
        out = primer.build_primer()
        self.assertRegex(out, r"leases active=\d+")
        self.assertRegex(out, r"journals in_progress=\d+")
        self.assertIn(r"C:\AbandonWare\demo-1\demo-1\src", out)
        self.assertIn("/chat", out)

    def test_small_cap_still_bounded(self):
        out = primer.build_primer(max_chars=900)
        self.assertLessEqual(len(out), 900)


class CatalogTests(unittest.TestCase):
    def test_incomplete_scan_cannot_break_tie(self):
        rows = [dict(name=n, title="q", triggers=[], description="", sections=[])
                for n in ("b", "a")]
        scores = {"a": {"p": .1, "uses": 1}, "b": {"p": .9, "uses": 9}}
        with patch("uaw_dynamic_skill_bridge.load_fresh_cache",
                   return_value={"skills": scores, "errors": ["scan-failed"]}), \
                patch("uaw_dynamic_skill_bridge.rank_skills", return_value={"scores": scores}):
            self.assertEqual(catalog.match("q", rows)[0]["name"], "a")

    def test_tie_keeps_open_circuit_behind_healthy_recipe(self):
        rows = [dict(name=n, title="q", triggers=[], description="", sections=[])
                for n in ("a", "b")]
        scores = {"a": {"p": .99, "circuitOpen": True, "uses": 50},
                  "b": {"p": .01, "circuitOpen": False, "uses": 1}}
        with patch("uaw_dynamic_skill_bridge.load_fresh_cache", return_value={"skills": scores}), \
                patch("uaw_dynamic_skill_bridge.rank_skills", return_value={"scores": scores}):
            self.assertEqual(catalog.match("q", rows)[0]["name"], "b")

    def test_static_match_wins_and_only_valid_tie_evidence_reorders(self):
        def recipe(name, title):
            return dict(name=name, title=title, triggers=[], description="",
                        sections=[{"heading": "needle"}])
        strong, weak = recipe("a", "needle"), recipe("b", "")
        with patch.object(catalog, "_uaw_weights", return_value={"a": .01, "b": .99}):
            self.assertEqual(catalog.match("needle", [weak, strong]), [strong])
            weak["title"] = "needle"
            self.assertEqual(catalog.match("needle", [strong, weak]), [weak])
        for bad in ({}, {"b": 1}, {"a": 0, "b": 2}, {"a": 0, "b": float("inf")},
                    {"a": 0, "b": True}, {"a": 0, "b": "1"}):
            with patch.object(catalog, "_uaw_weights", return_value=bad):
                self.assertEqual(catalog.match("needle", [weak, strong]), [strong])

    def test_match_without_cache_never_collects(self):
        with patch("uaw_dynamic_skill_bridge.load_fresh_cache", return_value=None) as read, \
                patch("uaw_dynamic_skill_bridge.rank_skills") as rank:
            rows = [dict(name=n, title="q", triggers=[], description="", sections=[])
                    for n in ("b", "a")]
            self.assertEqual(catalog.match("q", rows)[0]["name"], "a")
            read.assert_called_once()
            rank.assert_not_called()

    def test_shared_description_terms_do_not_imply_brief_intent(self):
        for query in ('Grok', 'CLI', 'Grok CLI', '옛 Grok 대화에서 근거 찾기',
                      'CLI 계약 조사와 스킬 참조 점검을 병렬로'):
            with self.subTest(query=query):
                self.assertEqual(catalog.match(query), [])
        for query, expected in (
                ('Grok CLI 지시서 써줘', 'demo1-agy-directive-writer'),
                ('CLI multi-agent handoff', 'demo1-orchestra-synergy'),
                ('Grok report review', 'demo1-agent-report-review')):
            with self.subTest(query=query):
                hits = catalog.match(query)
                self.assertTrue(hits)
                self.assertEqual(hits[0]['name'], expected)

    def test_unique_description_keyword_still_selects_recipe(self):
        hits = catalog.match('broadcast')
        self.assertTrue(hits)
        self.assertEqual(hits[0]['name'], 'demo1-orchestra-synergy')
        self.assertTrue(hits[0]['manual'])
        self.assertIn('broadcast', hits[0]['description'])
        self.assertNotIn('broadcast', ' '.join(hits[0]['triggers']))

    def test_primary_skill_recipe_references_match_catalog_pack(self):
        rule = Path(ROOT, 'docs/agents-rules/DEMO1-GROKBOT-ROLE.md').read_text(encoding='utf-8')
        base = re.search(r'팩 SSOT `([^`]+/)`', rule)
        self.assertIsNotNone(base, 'canonical rule must declare its recipe base')
        recipe_base = Path(ROOT, base.group(1)).resolve()
        self.assertEqual(recipe_base, Path(catalog.PACK_DIR).resolve())
        self.assertTrue((recipe_base / 'HANDOVER.md').is_file())
        verified_manual = {
            'demo1-agy-directive-writer': '.agents/skills/demo1-agy-directive-writer/SKILL.md',
            'demo1-orchestra-synergy': '.agents/skills/demo1-orchestra-synergy/SKILL.md',
        }
        observed_manual = {}
        for recipe in catalog.load_catalog():
            with self.subTest(recipe=recipe['file']):
                self.assertFalse(recipe.get('missing'))
                if recipe.get('manual'):
                    observed_manual[recipe['name']] = recipe['file']
                    path = Path(ROOT, recipe['file'])
                else:
                    path = recipe_base / recipe['file']
                self.assertTrue(path.is_file())
                self.assertEqual(Path(recipe['path']).resolve(), path.resolve())
        self.assertEqual(observed_manual, verified_manual)

    def test_retired_inventory_is_not_eligible_for_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'HANDOVER.md').write_text(
                '| "retired recipe" | Old steps | archive.md |\n', encoding='utf-8')
            rows = catalog.load_catalog(tmp)
        self.assertEqual([(row['name'], row['missing']) for row in rows], [('archive', True)])
        self.assertEqual(catalog.match('retired recipe', rows), [])
        for legacy in ('demo1-agent-brief-writer', 'demo1-multi-agent-handoff'):
            self.assertEqual(catalog.match(legacy), [])

    def test_context_terms_are_read_from_the_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'HANDOVER.md').write_text(
                '---\ncontext-terms: acme\n---\n', encoding='utf-8')
            Path(tmp, 'fixture.md').write_text(
                '---\nname: fixture\ndescription: Acme publish\n---\n# Fixture\n', encoding='utf-8')
            rows = catalog.load_catalog(tmp)
        self.assertEqual(catalog.match('acme', rows), [])
        self.assertEqual(catalog.match('acme publish', rows), rows)

    def test_list_without_cache_never_collects_and_marks_manual_referrals(self):
        output = io.StringIO()
        with patch.object(sys, 'stdout', output), \
                patch('uaw_dynamic_skill_bridge.load_fresh_cache', return_value=None) as read, \
                patch('uaw_dynamic_skill_bridge.rank_skills') as rank:
            self.assertEqual(catalog.main(['list', '--json']), 0)
        read.assert_called_once()
        rank.assert_not_called()
        rows = json.loads(output.getvalue())
        self.assertEqual({row['name'] for row in rows if row.get('manual')},
                         {'demo1-agy-directive-writer', 'demo1-orchestra-synergy'})

    def test_load_catalog_min_four(self):
        cat = catalog.load_catalog()
        self.assertGreaterEqual(len(cat), 4)
        names = {r["name"] for r in cat}
        self.assertIn("demo1-agy-directive-writer", names)
        self.assertIn("demo1-top10-the-one-probe", names)

    def test_match_brief_writer(self):
        hits = catalog.match("지시서 써줘")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "demo1-agy-directive-writer")
        self.assertTrue(hits[0]["manual"])

    def test_match_top10(self):
        hits = catalog.match("Top10 biggest problems")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "demo1-top10-the-one-probe")

    def test_match_report_review(self):
        hits = catalog.match("report review 끝난거야")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["name"], "demo1-agent-report-review")

    def test_no_match_is_empty(self):
        self.assertEqual(catalog.match("zxqwvnevermatch"), [])


class RecallTests(unittest.TestCase):
    def test_returns_list(self):
        hits = recall_mod.recall("JEV", limit=3)
        self.assertIsInstance(hits, list)
        self.assertLessEqual(len(hits), 3)

    def test_hit_shape_and_score_order(self):
        hits = recall_mod.recall("JEV", limit=3)
        for h in hits:
            for key in ("kind", "ref", "when", "line", "score"):
                self.assertIn(key, h)
        scores = [h["score"] for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_keyword_actually_matches(self):
        hits = recall_mod.recall("JEV", limit=3)
        self.assertTrue(hits, "expected at least one hit for 'JEV' in live index")
        self.assertTrue(any("jev" in (h["line"] + h["ref"]).lower() for h in hits))

    def test_empty_query(self):
        self.assertEqual(recall_mod.recall(""), [])


class IncrementalSyncTests(unittest.TestCase):
    """Sandboxed bridge run: monkeypatched SESSIONS_BASE/MEMORY_BASE/OUTPUT_*."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.tmp.name
        self._saved = {k: getattr(bridge, k) for k in
                       ("SESSIONS_BASE", "MEMORY_BASE", "OUTPUT_JSON", "OUTPUT_DOC",
                        "OUTPUT_RULE")}
        demo1_dir = os.path.join(base, "sessions",
                                 "C%3A%5CAbandonWare%5Cdemo-1%5Cdemo-1%5Csrc")
        old_ts = time.time() - 48 * 3600  # 2 days ago -> outside the 24h window
        self.sids = []
        for i in range(3):
            sid = f"test-session-{i:04d}-fake"
            self.sids.append(sid)
            sd = os.path.join(demo1_dir, sid)
            os.makedirs(sd)
            for name, payload in (
                ("summary.json", json.dumps({"generated_title": f"Fake Session {i}",
                                             "session_summary": f"fixture summary {i}",
                                             "updated_at": "2026-10-01T00:00:00Z",
                                             "num_messages": 2})),
                ("chat_history.jsonl",
                 json.dumps({"role": "user", "content": f"fixture prompt {i}"}) + "\n"
                 + json.dumps({"role": "assistant", "content": "ok"}) + "\n"),
            ):
                p = os.path.join(sd, name)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(payload)
                os.utime(p, (old_ts, old_ts))
            os.utime(sd, (old_ts, old_ts))
        bridge.SESSIONS_BASE = os.path.join(base, "sessions")
        bridge.MEMORY_BASE = os.path.join(base, "memory-v2", "workspaces")  # absent
        bridge.OUTPUT_JSON = os.path.join(base, "out", "sessions_index.json")
        bridge.OUTPUT_DOC = os.path.join(base, "out", "INDEX.md")
        bridge.OUTPUT_RULE = os.path.join(base, "out", "rule.md")

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(bridge, k, v)
        self.tmp.cleanup()

    def test_incremental_reuses_unchanged(self):
        sessions, _, _, stats = bridge.run_sync()
        self.assertEqual(len(sessions), 3)
        sessions2, _, _, stats2 = bridge.run_sync(incremental=True)
        self.assertEqual(len(sessions2), 3)
        self.assertEqual(stats2["reused"], 3)
        self.assertEqual(stats2["changed"], 0)

    def test_incremental_reextracts_changed(self):
        bridge.run_sync()
        # touch one session's chat_history into the future => changed
        victim = os.path.join(bridge.SESSIONS_BASE,
                              "C%3A%5CAbandonWare%5Cdemo-1%5Cdemo-1%5Csrc",
                              self.sids[0], "chat_history.jsonl")
        future = time.time() + 5
        os.utime(victim, (future, future))
        _, _, _, stats = bridge.run_sync(incremental=True, window_hours=0)
        self.assertEqual(stats["changed"], 1)
        self.assertEqual(stats["reused"], 2)

    def test_incremental_falls_back_without_index(self):
        # no OUTPUT_JSON yet -> incremental degenerates to full collect
        _, _, _, stats = bridge.run_sync(incremental=True)
        self.assertEqual(stats["changed"], 3)

    def test_outputs_written(self):
        bridge.run_sync(incremental=True)
        self.assertTrue(os.path.exists(bridge.OUTPUT_JSON))
        data = json.load(open(bridge.OUTPUT_JSON, encoding="utf-8"))
        self.assertEqual(data["totalSessions"], 3)


class MemoryTopicsTests(unittest.TestCase):
    """collect_memory_topics reads only the primary workspace — any other
    workspace dir is never opened, and its absence is not an error."""

    def test_other_workspace_never_read_and_absence_safe(self):
        with tempfile.TemporaryDirectory() as base:
            ws_base = os.path.join(base, "memory-v2", "workspaces")
            other_ws = os.path.join(ws_base, "legacy-other-deadbeef", "topics")
            os.makedirs(other_ws)
            with open(os.path.join(other_ws, "old-topic.md"), "w",
                      encoding="utf-8") as f:
                f.write("# old topic\nlegacy workspace content\n")
            saved = bridge.MEMORY_BASE
            try:
                bridge.MEMORY_BASE = ws_base
                topics = bridge.collect_memory_topics()
            finally:
                bridge.MEMORY_BASE = saved
            self.assertEqual(topics, [])


class LauncherBatTests(unittest.TestCase):
    def test_bat_exists_and_wires_kit(self):
        bat = os.path.join(ROOT, "Start-GrokBot-Memory.bat")
        self.assertTrue(os.path.exists(bat), "Start-GrokBot-Memory.bat missing")
        text = open(bat, "r", encoding="utf-8", errors="ignore").read()
        self.assertIn("grok_to_agy_memory_bridge.py sync --incremental", text)
        self.assertIn("grokbot_memory_primer.py", text)
        self.assertIn("--copy", text)


def main():
    suite = unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"\n[grokbot-memory-kit] ran={result.testsRun} "
          f"failures={len(result.failures)} errors={len(result.errors)}")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
