#!/usr/bin/env python3
"""test_devin_uaw_priority_harmony.py - Unit tests for devin_uaw_priority_harmony.py."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts import devin_uaw_priority_harmony as harmony
from scripts.devin_uaw_priority_harmony import (
    UAW_PRIORITY_BANDS,
    anchor_compress,
    classify_uaw_band,
    compute_boltzmann_ranking,
    compose_devin_brief,
    load_queue_tasks,
    synthesize_user_plus,
    STANDARD_DEVIN_SKILL_PRESET,
    task_uaw_band,
)


class TestDevinUawPriorityHarmony(unittest.TestCase):
    def test_anchor_compress_server(self):
        gear, files = anchor_compress("18180 서버 재기동 필요")
        self.assertEqual(gear, "Hypernova")
        self.assertTrue(len(files) <= 3)
        self.assertIn("Start-RAG.bat", files)

    def test_anchor_compress_api(self):
        gear, files = anchor_compress("Gemini Search Grounding API 연동")
        self.assertEqual(gear, "Brave")
        self.assertTrue(len(files) <= 3)
        self.assertIn("main/java/com/example/lms/service/ChatWorkflow.java", files)

    def test_builtin_anchors_exist_and_g2_excludes_meta(self):
        root = Path(__file__).resolve().parents[1]
        for phrase in ("Caddy 인증서", "Gemini API", "타임아웃", "Meta 디스플레이", "G2 안경"):
            with self.subTest(phrase=phrase):
                _, files = anchor_compress(phrase)
                self.assertTrue(all((root / path).is_file() for path in files), files)
        _, files = anchor_compress("G2 안경")
        self.assertIn("main/resources/static/assets/g2-connect/app.js", files)
        self.assertTrue(all("/meta/" not in path for path in files))

    def test_named_displays_keep_their_distinct_receivers_within_scope_limit(self):
        meta = "main/resources/static/assets/display/meta/receiver.js"
        lens = "main/resources/static/assets/display/receiver.js"
        g2 = "main/resources/static/assets/g2-connect/app.js"
        for phrase, expected in (
            ("AWX Lens Display receiver", {lens}),
            ("Compare Even G2 and AWX Lens Display receiver", {lens, g2}),
            ("Compare Meta Display, AWX Lens Display and Even G2", {meta, lens, g2}),
        ):
            with self.subTest(phrase=phrase):
                _, files = anchor_compress(phrase)
                self.assertEqual(set(files) & {meta, lens, g2}, expected)
                self.assertLessEqual(len(files), 3)

    def test_anchor_compress_custom_files(self):
        custom = ["file1.java", "file2.java", "file3.java", "file4.java"]
        gear, files = anchor_compress("anything", custom_files=custom)
        self.assertEqual(gear, "Custom")
        self.assertEqual(len(files), 3)  # Capped to 3 files
        self.assertEqual(files, ["file1.java", "file2.java", "file3.java"])

    def test_boltzmann_ranking(self):
        tasks = [
            {"id": "A", "penalty": 5.0},
            {"id": "B", "penalty": 1.0},
            {"id": "C", "penalty": 0.2},
        ]
        ranked = compute_boltzmann_ranking(tasks)
        self.assertEqual(len(ranked), 3)
        # Highest penalty must have highest weight
        self.assertEqual(ranked[0]["id"], "A")
        total_weight = sum(t["weight"] for t in ranked)
        self.assertAlmostEqual(total_weight, 1.0, places=2)

    def test_compose_brief(self):
        prompt = "채팅 타임아웃 튜닝"
        gear = "Standard"
        files = ["main/java/com/example/lms/service/ChatWorkflow.java"]
        plus = synthesize_user_plus(prompt, gear)
        brief = compose_devin_brief(prompt, gear, files, plus)

        self.assertTrue(brief.startswith(STANDARD_DEVIN_SKILL_PRESET))
        self.assertIn("USER IDEA: 채팅 타임아웃 튜닝", brief)
        self.assertIn("Standard Gear", brief)
        self.assertIn("[ANTI-STOP]", brief)
        self.assertIn("[RECEIPT-CHECK]", brief)


class TestUawCorePriorityBands(unittest.TestCase):
    """UAW.txt [uaw:core-priority-and-device-adapters] P0->P3 mapping."""

    def test_band_tuple_matches_uaw_order(self):
        # UAW.txt:59 declares P0 /chat core -> P1 device adapters ->
        # P2 chat_patch_verify_cycle -> P3 /interview aux surfaces.
        self.assertEqual(UAW_PRIORITY_BANDS, ("P0", "P1", "P2", "P3"))

    def test_classify_bands_from_text(self):
        cases = [
            ("/chat 답변 품질 개선", "P0"),
            ("RAG 검색과 메모리 도구 호출", "P0"),
            ("18180 서버 헬스체크 복구", "P0"),
            ("Even G2 안경 디스플레이 어댑터", "P1"),
            ("meta-rayban-display 렌즈 캡션", "P1"),
            ("smartphone-dabark wearable 연결", "P1"),
            ("chat_patch_verify_cycle 중앙 배포 검증", "P2"),
            ("safe restart 자동 롤백 파이프라인", "P2"),
            ("/interview 보조 페이지 분리", "P3"),
            ("문서 오타 수정", None),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(classify_uaw_band(text), expected)

    def test_keyword_boundaries_prevent_false_bands(self):
        # "chat" must not match inside chat_patch_verify_cycle; "rag" must not
        # match inside "fragment".
        self.assertEqual(classify_uaw_band("chat_patch_verify_cycle"), "P2")
        self.assertIsNone(classify_uaw_band("fragment 정리"))
        self.assertEqual(classify_uaw_band("verify cycle 운영"), "P2")

    def test_band_tie_resolves_to_higher_priority(self):
        # One P0 hit vs one P3 hit -> P0 wins the tie per UAW precedence.
        self.assertEqual(classify_uaw_band("chat 페이지 interview"), "P0")

    def test_task_uaw_band_explicit_field_wins(self):
        self.assertEqual(
            task_uaw_band({"desc": "/interview 페이지", "uaw_band": "P0"}), "P0")
        self.assertEqual(task_uaw_band({"desc": "x", "band": "p2"}), "P2")

    def test_task_uaw_band_invalid_field_falls_back_to_text(self):
        self.assertEqual(
            task_uaw_band({"desc": "/interview 페이지", "uaw_band": "P9"}), "P3")

    def test_ranking_orders_uaw_bands_p0_to_p3(self):
        tasks = [
            {"id": "p3", "desc": "/interview 보조 페이지", "penalty": 9.0},
            {"id": "p2", "desc": "chat_patch_verify_cycle 롤백", "penalty": 1.0},
            {"id": "p1", "desc": "even-g2 디스플레이", "penalty": 2.0},
            {"id": "p0", "desc": "/chat 답변 품질", "penalty": 0.5},
            {"id": "none", "desc": "문서 오타 수정", "penalty": 8.0},
        ]
        ranked = compute_boltzmann_ranking(tasks)
        self.assertEqual([t["id"] for t in ranked],
                         ["p0", "p1", "p2", "p3", "none"])
        self.assertEqual([t["uaw_band"] for t in ranked],
                         ["P0", "P1", "P2", "P3", None])

    def test_explicit_band_drives_rank_over_text(self):
        tasks = [
            {"id": "claimed-p0", "desc": "문서 정리", "uaw_band": "P0",
             "penalty": 1.0},
            {"id": "text-p3", "desc": "/interview 분리", "penalty": 9.0},
        ]
        ranked = compute_boltzmann_ranking(tasks)
        self.assertEqual(ranked[0]["id"], "claimed-p0")
        self.assertEqual(ranked[0]["uaw_band"], "P0")

    def test_weight_softmax_still_sums_to_one_across_bands(self):
        tasks = [
            {"id": "a", "desc": "/chat 품질", "penalty": 2.0},
            {"id": "b", "desc": "/interview", "penalty": 2.0},
        ]
        ranked = compute_boltzmann_ranking(tasks)
        total = sum(t["weight"] for t in ranked)
        self.assertAlmostEqual(total, 1.0, places=12)


class TestUawQueueDedupe(unittest.TestCase):
    """Queued tasks must never be duplicated by the ranking."""

    def test_duplicate_ids_ranked_once_first_wins(self):
        tasks = [
            {"id": "dup", "desc": "/chat 품질", "penalty": 3.0},
            {"id": "other", "desc": "/interview", "penalty": 1.0},
            {"id": "dup", "desc": "/chat 품질 재제출", "penalty": 9.0},
        ]
        ranked = compute_boltzmann_ranking(tasks)
        self.assertEqual(len(ranked), 2)
        self.assertEqual([t["id"] for t in ranked].count("dup"), 1)
        dup = next(t for t in ranked if t["id"] == "dup")
        self.assertEqual(dup["penalty"], 3.0)
        self.assertEqual(dup["desc"], "/chat 품질")

    def test_identical_bodies_without_id_dedupe(self):
        body = {"desc": "/chat 품질", "penalty": 2.0}
        ranked = compute_boltzmann_ranking(
            [dict(body), dict(body),
             {"id": "x", "desc": "/interview", "penalty": 1.0}])
        self.assertEqual(
            len([t for t in ranked if t.get("desc") == "/chat 품질"]), 1)
        self.assertEqual(len(ranked), 2)

    def test_same_desc_different_ids_are_kept(self):
        tasks = [
            {"id": "a", "desc": "/chat 품질", "penalty": 1.0},
            {"id": "b", "desc": "/chat 품질", "penalty": 1.0},
        ]
        self.assertEqual(len(compute_boltzmann_ranking(tasks)), 2)

    def test_load_queue_tasks_reads_only_open_lines(self):
        with tempfile.TemporaryDirectory() as td:
            queue = Path(td) / "devin.md"
            queue.write_text(
                "## Chat core repair\n"
                "- [x] PASTE_DEVIN_done.txt | done1 | P0 | agy | done\n"
                "- [ ] PASTE_DEVIN_chat-fix.txt | chatfix | P0 | devin | open\n"
                "- [~] PASTE_DEVIN_claimed.txt | claimed | P1 | devin | claimed\n"
                "## Interview page split\n"
                "- [ ] PASTE_DEVIN_iv.txt | P3 | New Bot | QUEUED 2026-11-26 | open\n"
                "- [ ] PASTE_DEVIN_chat-fix.txt | chatfix | P0 | devin | open\n",
                encoding="utf-8")
            tasks = load_queue_tasks(queue)
        # Brief filename is identity; [x]/[~] lines are excluded; the second
        # open line uses the legacy "| P3 | lane |" layout with no id field.
        self.assertEqual([t["id"] for t in tasks],
                         ["PASTE_DEVIN_chat-fix.txt", "PASTE_DEVIN_iv.txt",
                          "PASTE_DEVIN_chat-fix.txt"])
        self.assertEqual(tasks[0]["queue_priority"], "P0")
        self.assertEqual(tasks[0]["penalty"], 4.0)
        self.assertEqual(tasks[0]["queue_ref"], "chatfix")
        self.assertEqual(tasks[1]["queue_priority"], "P3")
        self.assertEqual(tasks[1]["penalty"], 1.0)
        self.assertIn("Chat core repair", tasks[0]["desc"])
        self.assertIn("Interview page split", tasks[1]["desc"])
        ranked = compute_boltzmann_ranking(tasks)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0]["id"], "PASTE_DEVIN_chat-fix.txt")
        self.assertEqual(ranked[0]["uaw_band"], "P0")
        self.assertEqual(ranked[1]["uaw_band"], "P3")

    def test_load_queue_tasks_missing_file_is_empty(self):
        self.assertEqual(load_queue_tasks("no/such/queue.md"), [])

    def test_rank_tasks_queue_cli_json(self):
        with tempfile.TemporaryDirectory() as td:
            queue = Path(td) / "devin.md"
            queue.write_text(
                "## Chat core repair\n"
                "- [ ] PASTE_DEVIN_chat-fix.txt | chatfix | P0 | devin | open\n"
                "## Interview page split\n"
                "- [ ] PASTE_DEVIN_iv.txt | iv | P3 | agy | open\n",
                encoding="utf-8")
            argv = ["prog", "--rank-tasks", "--queue", str(queue), "--json"]
            with patch.object(sys, "argv", argv), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(harmony.main(), 0)
        ranked = json.loads(out.getvalue())
        self.assertEqual([t["id"] for t in ranked],
                         ["PASTE_DEVIN_chat-fix.txt", "PASTE_DEVIN_iv.txt"])
        self.assertEqual(ranked[0]["uaw_band"], "P0")


if __name__ == "__main__":
    unittest.main()
