#!/usr/bin/env python3
# scripts/test_dot_memory_thinking_boost.py
"""Unit tests for dot_memory_thinking_boost + dot_tool_pick trigger wiring.

Run: python -B -m unittest scripts/test_dot_memory_thinking_boost.py
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dot_memory_thinking_boost as boost  # noqa: E402
import dot_tool_pick  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_NOW = datetime(2026, 12, 6, 8, 10, tzinfo=timezone.utc)


def _write_live_state(handoff, generated="2026-12-06 17:05:00", sections=""):
    (handoff / "LIVE_STATE.md").write_text(
        "# LIVE_STATE (demo-1) - read this FIRST after any session/account switch\n"
        "\n"
        f"- Generated: **{generated} KST** by Get-LiveState.ps1\n"
        + sections
        + "## 7. Switch-time checklist\n"
        + "1. Use only section 1-3 numbers.\n",
        encoding="utf-8",
    )


def _cli(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = boost.main(argv)
    return code, buf.getvalue()


class TestSynonymExpansion(unittest.TestCase):
    def test_korean_memory_expands_to_english(self):
        terms = dict(boost.expand_terms("기억"))
        self.assertIn("memory", terms)
        self.assertEqual(terms["기억"], 1.0)
        self.assertLess(terms["memory"], 1.0)

    def test_thinking_expansion(self):
        terms = dict(boost.expand_terms("띵킹"))
        self.assertIn("thinking", terms)
        self.assertIn("reasoning", terms)

    def test_restart_g2_devin_groups(self):
        self.assertIn("18180", dict(boost.expand_terms("재시작")))
        self.assertIn("576x288", dict(boost.expand_terms("g2")))
        terms = dict(boost.expand_terms("devin"))
        self.assertIn("swe-2-1-max", terms)
        self.assertNotIn("swe-2-max", terms)


class TestRecall(unittest.TestCase):
    def test_explicit_history_is_available_without_injecting_it_into_prompts(self):
        with tempfile.TemporaryDirectory() as root:
            handoff = Path(root) / boost.HANDOFF
            handoff.mkdir(parents=True)
            (handoff / "DOT_MEMORY_LOG.md").write_text(
                "- 2026-12-04 Devin dispatch recommends SWE-2 Max\n"
                "- 2026-12-05 Devin dispatch accepted an unverified estimate\n",
                encoding="utf-8",
            )
            _write_live_state(
                handoff,
                sections="## 1. Devin (dispatch.config.json)\n"
                "- model in dispatcher: **swe-2-1-max**; policy confirmed\n",
            )
            recalled = boost.recall("devin dispatch", root=root)
            injected = boost.think("devin dispatch", root=root, now=SNAPSHOT_NOW)["memory_injection"]
            self.assertTrue(any("SWE-2 Max" in row["line"] for row in recalled))
            self.assertEqual([row["kind"] for row in injected], ["live"])
            self.assertIn("swe-2-1-max", injected[0]["line"])

    def test_prompt_rejects_superseded_rows_before_truncation_and_ranking(self):
        with tempfile.TemporaryDirectory() as root:
            handoff = Path(root) / boost.HANDOFF
            handoff.mkdir(parents=True)
            (handoff / "SHARED_MEMORY.md").write_text(
                "- [12-06 08:05] #old dot | NOTE | admission [SUPERSEDED]\n",
                encoding="utf-8",
            )
            _write_live_state(
                handoff,
                sections="## 1. Devin (dispatch.config.json)\n"
                + "- Ordinary new Devin admission: " + "history " * 22 + "[SUPERSEDED]\n"
                + "- Ordinary new Devin admission: proposed estimate [UNVERIFIED]\n"
                + "- Ordinary new Devin admission: **1** (approved fixture)\n"
                + "## 4. Newest PROJECT_STATUS lines (decisions)\n"
                + "- PROJECT_STATUS.md:123 > admission was an old estimate\n"
                + "## 6. SUPERSEDED - do not apply (historical caps/rules)\n"
                + "- Ordinary new Devin admission: **99**\n",
            )
            self.assertTrue(any(row["kind"] == "shared" for row in boost.recall("admission", root=root)))
            with patch.object(boost, "_read_text", wraps=boost._read_text) as read:
                injected = boost.think("admission", root=root, now=SNAPSHOT_NOW)["memory_injection"]
            self.assertEqual([Path(call.args[0]).name for call in read.call_args_list], ["LIVE_STATE.md"])
            self.assertEqual([row["line"] for row in injected], [
                "- Ordinary new Devin admission: **1** (approved fixture)",
            ])

    def test_prompt_with_conflicting_live_fields_does_not_suggest_either_value(self):
        with tempfile.TemporaryDirectory() as root:
            handoff = Path(root) / boost.HANDOFF
            handoff.mkdir(parents=True)
            _write_live_state(
                handoff,
                sections="## 1. Devin (dispatch.config.json)\n"
                "- Ordinary new Devin admission: **1**\n"
                "- Ordinary new Devin admission: **99**\n",
            )
            self.assertEqual(boost.think("admission", root=root, now=SNAPSHOT_NOW)["memory_injection"], [])

    def test_prompt_has_no_history_fallback_for_invalid_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            handoff = Path(root) / boost.HANDOFF
            handoff.mkdir(parents=True)
            (handoff / "DOT_MEMORY_PACK.md").write_text(
                "- admission was available in the historical fixture\n", encoding="utf-8",
            )
            self.assertTrue(boost.recall("admission", root=root))
            self.assertEqual(boost.think("admission", root=root, now=SNAPSHOT_NOW)["memory_injection"], [])
            for generated in ("2026-12-06 16:39:59", "2026-12-06 17:10:01", "invalid"):
                with self.subTest(generated=generated):
                    _write_live_state(
                        handoff, generated,
                        "## 1. Devin (dispatch.config.json)\n"
                        "- Ordinary new Devin admission: **99**\n",
                    )
                    self.assertEqual(boost.think("admission", root=root, now=SNAPSHOT_NOW)["memory_injection"], [])

    def test_prompt_requires_a_complete_snapshot_with_its_timestamp_in_the_prologue(self):
        with tempfile.TemporaryDirectory() as root:
            handoff = Path(root) / boost.HANDOFF
            handoff.mkdir(parents=True)
            live = handoff / "LIVE_STATE.md"
            _write_live_state(
                handoff,
                sections="## 1. Devin (dispatch.config.json)\n"
                "- Ordinary new Devin admission: **1**\n",
            )
            lines = live.read_text(encoding="utf-8").splitlines(keepends=True)
            for altered in (lines[:-2], lines[:2] + lines[3:] + lines[2:3]):
                with self.subTest(footer_present=any(line.startswith("## 7.") for line in altered)):
                    live.write_text("".join(altered), encoding="utf-8")
                    self.assertEqual(boost.think("admission", root=root, now=SNAPSHOT_NOW)["memory_injection"], [])

    def test_recall_returns_ranked_hits(self):
        hits = boost.recall("memory", limit=5, root=str(ROOT))
        self.assertTrue(hits, "memory 질의는 PACK/LOG를 반드시 맞춰야 한다")
        scores = [h["score"] for h in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for h in hits:
            self.assertIn(h["tier"], (1, 2, 3, 4, 5, 6, 7, 8))
            self.assertTrue(h["line"])

    def test_recall_synonym_hit(self):
        # 한국어 "기억"은 영어 memory 줄도 매칭해야 한다
        hits = boost.recall("기억", limit=10, root=str(ROOT))
        self.assertTrue(hits)
        self.assertTrue(any("memory" in h["line"].lower()
                            or "기억" in h["line"] for h in hits))

    def test_recall_empty_and_failsoft(self):
        self.assertEqual(boost.recall("", root=str(ROOT)), [])
        self.assertEqual(boost.recall("   ", root=str(ROOT)), [])
        # 없는 root 도 예외 없이 빈 리스트
        self.assertEqual(boost.recall("memory", root="Z:/nonexistent"), [])
        code, _ = _cli(["recall", ""])
        self.assertEqual(code, 2)
        code, out = _cli(["recall", "zzzz-no-such-term-qqq"])
        self.assertEqual(code, 2)
        self.assertIn("no recall hits", out)

    def test_recall_cli_json_and_budget(self):
        code, out = _cli(["recall", "memory", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["action"], "recall")
        self.assertTrue(payload["hits"])
        code, out = _cli(["recall", "devin", "--limit", "10"])
        self.assertEqual(code, 0)
        self.assertLessEqual(len(out.encode("utf-8")), 1700)


class TestExtendedSources(unittest.TestCase):
    """cv20-05: CONTEXT_PACK.md / SHARED_MEMORY.md / codex-session-summary.json
    + 한영 vibe 동의어 — 격리된 임시 코퍼스로 검증한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dmtb-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.base = os.path.join(self.tmp, "data", "agent-handoff")
        os.makedirs(self.base)

    def _write(self, name, text):
        path = os.path.join(self.base, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def _seed(self):
        self._write("CONTEXT_PACK.md",
                    "# Context Pack\ncodex vibe context pack line for 테스트\n")
        self._write("SHARED_MEMORY.md",
                    "# SHARED_MEMORY\n"
                    "- [11-25 11:12] #a1 dot | DECISION | codex memory sync 완료\n")
        self._write("codex-session-summary.json", json.dumps({
            "generatedAtUtc": "2026-11-25T00:00:00Z",
            "sessions": [{"file": "rollout-x.jsonl", "sessionId": "abc123def",
                          "lastTsUtc": "2026-11-24T22:00:00Z",
                          "modelProvider": "openai",
                          "originator": "codex_exec",
                          "latestUserRequest": "memory boost 최적화 작업"}]}))

    def test_vibe_synonyms(self):
        self.assertIn("codex", dict(boost.expand_terms("코덱스")))
        self.assertIn("optimization", dict(boost.expand_terms("최적화")))
        self.assertIn("vibe", dict(boost.expand_terms("바이브")))
        self.assertIn("세션", dict(boost.expand_terms("session")))
        self.assertIn("sync", dict(boost.expand_terms("동기화")))

    def test_new_tiers_indexed(self):
        self._seed()
        hits = boost.recall("코덱스 최적화", limit=10, root=self.tmp)
        kinds = {h["kind"] for h in hits}
        self.assertIn("ctx", kinds)
        self.assertIn("shared", kinds)
        self.assertIn("codex-session", kinds)
        self.assertIn(6, {h["tier"] for h in hits})
        self.assertIn(7, {h["tier"] for h in hits})
        self.assertIn(8, {h["tier"] for h in hits})

    def test_nested_context_pack_path(self):
        self._write(os.path.join("toolopt1101-context-pack", "CONTEXT_PACK.md"),
                    "# pack\nnested codex context pack line\n")
        hits = boost.recall("codex", limit=10, root=self.tmp)
        self.assertTrue(any(h["kind"] == "ctx"
                            and "toolopt1101-context-pack" in h["ref"]
                            for h in hits))

    def test_optional_sources_missing_is_failsoft(self):
        # 파일 하나도 없는 임시 root — 예외 없이 빈 리스트
        self.assertEqual(boost.recall("codex", root=self.tmp), [])

    def test_shared_memory_top3_cap(self):
        lines = ["# SHARED_MEMORY"]
        for i in range(10):
            lines.append("- [11-25 10:%02d] #x%d dot | NOTE | codex item %d"
                         % (i, i, i))
        self._write("SHARED_MEMORY.md", "\n".join(lines))
        hits = boost.recall("codex", limit=20, root=self.tmp)
        shared = [h for h in hits if h["kind"] == "shared"]
        self.assertLessEqual(len(shared), 3)
        for h in shared:
            self.assertTrue(h["when"].endswith("-11-25"))

    def test_malformed_session_json_failsoft(self):
        self._write("codex-session-summary.json", "{not json")
        self.assertEqual(boost.recall("codex", root=self.tmp), [])


class TestThink(unittest.TestCase):
    def test_scaffold_sections_and_injection(self):
        sc = boost.think("18180 restart 후 /chat 검증", root="Z:/nonexistent")
        self.assertIsNotNone(sc)
        for key in ("t0_intent", "t0_delta", "t0_hypothesis",
                    "t0_alternatives", "model_directive",
                    "memory_injection"):
            self.assertIn(key, sc)
        self.assertIn("gpt-6.2-sol", sc["model_directive"])
        self.assertIn("ultra", sc["model_directive"])
        self.assertGreaterEqual(len(sc["t0_alternatives"]), 2)
        self.assertEqual(sc["memory_injection"], [])

    def test_cli_text_sections(self):
        code, out = _cli(["think", "--task", "dot 메모리 회상 엔진 구현"])
        self.assertEqual(code, 0)
        for marker in ("[T0 Intent]", "[T0 Delta]",
                       "[T0 Hypothesis & Falsification]",
                       "[T0 Alternatives]", "[Model Directive]",
                       "[Memory Injection]"):
            self.assertIn(marker, out)
        self.assertIn("gpt-6.2-sol", out)

    def test_cli_json(self):
        code, out = _cli(["think", "--task", "memory boost",
                          "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["action"], "think")
        self.assertEqual(payload["executionStatus"], "NOT_RUN")

    def test_empty_task_rejected(self):
        self.assertIsNone(boost.think("", root=str(ROOT)))
        self.assertIsNone(boost.think("   ", root=str(ROOT)))


class TestToolPickWiring(unittest.TestCase):
    def test_new_triggers(self):
        cases = {"메모리": "dot-memory-recall",
                 "띵킹": "dot-thinking-protocol",
                 "과거 기록": "dot-memory-recall",
                 "그록 메모리": "grok-memory-recall"}
        for ask, want in cases.items():
            out = dot_tool_pick.pick(ROOT, ask)
            self.assertEqual(out.get("triggerId"), want,
                             "ask=%r -> %r (want %r)" % (
                                 ask, out.get("triggerId"), want))
            self.assertIn("dot_memory_thinking_boost.py",
                          out["primaryCommand"])

    def test_recipes(self):
        rid, entry = dot_tool_pick.recipe_lookup("memory")
        self.assertEqual(rid, "memory")
        self.assertIn("recall", entry["command"])
        rid, entry = dot_tool_pick.recipe_lookup("think")
        self.assertEqual(rid, "think")
        self.assertIn("think --task", entry["command"])


class TestStartupCost(unittest.TestCase):
    """pytk-D10: import 시 무거운 모듈(argparse)이 sys.modules 에 없어야 한다."""

    SCRIPT = ROOT / "scripts" / "dot_memory_thinking_boost.py"

    def _run(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(self.SCRIPT), *args],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", cwd=str(ROOT), timeout=60)

    def test_no_argparse_on_import(self):
        code = (
            "import importlib.util, sys;"
            "spec = importlib.util.spec_from_file_location('m', r'%s');"
            "m = importlib.util.module_from_spec(spec);"
            "spec.loader.exec_module(m);"
            "print('argparse' in sys.modules)"
        ) % str(self.SCRIPT)
        r = subprocess.run([sys.executable, "-B", "-c", code],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "False")

    def test_help_fast_exit(self):
        r = self._run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("usage", r.stdout.lower())

    def test_cli_json_parseable_subprocess(self):
        r = self._run("recall", "memory", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["action"], "recall")
        self.assertIn("hits", payload)
        r = self._run("think", "--task", "memory boost", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["action"], "think")

    def test_non_iterable_sessions_and_leap_day_shared_memory_safe(self):
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as tmp:
            handoff = Path(tmp) / "data" / "agent-handoff"
            handoff.mkdir(parents=True)
            (handoff / "codex-session-summary.json").write_text(
                json.dumps({"sessions": 42}), encoding="utf-8")
            (handoff / "SHARED_MEMORY.md").write_text(
                "[02-29 12:00] #abc dot | LEARN | leapday memory check\n",
                encoding="utf-8")
            now = datetime(2028, 1, 1, tzinfo=timezone.utc)
            hits = boost.recall("leapday", root=tmp, now=now)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["when"], "2027-02-28")

    def test_current_catalog_competes_on_visible_terms_without_promoting_drift(self):
        import dev_knowledge_catalog
        needle = "alpine saffron juniper quartz"
        with tempfile.TemporaryDirectory() as tmp:
            catalog = Path(tmp) / "docs/kb/historical-dev-knowledge-catalog.json"
            catalog.parent.mkdir(parents=True)
            catalog.write_text("{}", encoding="utf-8")
            base = Path(tmp) / boost.HANDOFF
            base.mkdir(parents=True)
            (base / "DOT_MEMORY_PACK.md").write_text("alpine saffron juniper", encoding="utf-8")
            entry = dict(id="SYNTHETIC", summary=needle, score=90, validityClass="IMMEDIATE_REUSE")
            for fresh, label, expected in [
                ("current", "IMMEDIATE_REUSE", "github-memory"),
                ("drifted", "IMMEDIATE_REUSE", "pack"),
                ("current", "CONFLICT_OR_OBSOLETE", "pack"),
                ("current", "NEEDS_VERIFICATION", "pack"),
                ("current", "ADAPT_FOR_CURRENT", "pack"),
            ]:
                with self.subTest(fresh=fresh, label=label):
                    doc = {"entries": [dict(entry, sourceFreshness=fresh, validityClass=label)]}
                    with patch.object(dev_knowledge_catalog, "query_catalog", return_value=doc):
                        hits = boost.recall(needle, root=tmp)
                    self.assertEqual(hits[0]["kind"], expected)

    def test_record_month_has_distinct_label_and_never_replaces_a_check_date(self):
        import dev_knowledge_catalog
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / dev_knowledge_catalog.DEFAULT_CATALOG_REL
            path.parent.mkdir(parents=True)
            path.write_text("{}", encoding="utf-8")
            entries = [dict(id="record", period="2026-07"),
                       dict(id="invalid", period="2026-15"),
                       dict(id="verified", period="2026-07", lastVerifiedAt="2026-07-29")]
            with patch.object(dev_knowledge_catalog, "query_catalog", return_value={"entries": entries}):
                hits = boost._github_knowledge_records(tmp, "history", None)
            self.assertEqual([row["when"] for row in hits], ["2026-07", "", "2026-07-29"])
            self.assertIn("record period", hits[0]["line"])
            self.assertNotIn("record period", hits[2]["line"])

    def test_historical_evidence_retains_relevance_and_warns_about_drift(self):
        import dev_knowledge_catalog
        with tempfile.TemporaryDirectory() as tmp:
            catalog = Path(tmp) / dev_knowledge_catalog.DEFAULT_CATALOG_REL
            catalog.parent.mkdir(parents=True)
            catalog.write_text("{}", encoding="utf-8")
            strong = dict(id="PAST", score=60, sourceFreshness="drifted",
                          validityClass="FAILURE_LESSON_PRESERVE", reports=["report.md"])
            weak = dict(id="OTHER", score=12, sourceFreshness="current")
            with patch.object(dev_knowledge_catalog, "query_catalog",
                              return_value={"entries": [strong, weak]}):
                hits = boost.recall("old failure", root=tmp)
            self.assertIn("#PAST", hits[0]["ref"])
            self.assertIn("DRIFTED", hits[0]["line"])
            self.assertEqual(hits[0]["when"], "")

    def test_bm25_github_memory_outranks_stale_and_future_timestamp_gets_zero_bonus(self):
        future = datetime(2099, 1, 1, tzinfo=timezone.utc)
        now = datetime(2026, 12, 13, tzinfo=timezone.utc)
        self.assertEqual(boost._recency_bonus(future, now=now), 0.0)
        hits = boost.recall("bm25 RRF dense recall 보류 이유", limit=5, root=str(ROOT))
        self.assertTrue(hits)
        self.assertEqual(hits[0]["kind"], "github-memory")
        self.assertIn(hits[0]["tier"], (1, 2, 3, 4, 5, 6, 7, 8))
        self.assertIn("BM25", hits[0]["line"].upper())


if __name__ == "__main__":
    unittest.main()
