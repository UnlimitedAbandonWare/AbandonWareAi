#!/usr/bin/env python3
"""test_mcp_arg_sanitizer.py — MCP 도구 인자 스키마 새니타이저 단위 테스트.

Codex 세션 마찰 분석에서 실패로 관측된 케이스들:
- glm_agent.glm_delegate_task role 정규식(^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$) 위반
- codex_app.read_thread turnLimit > 10
- automation update 계열 targetThreadId 누락
"""
import re
import unittest

from scripts.mcp_arg_sanitizer import (
    ROLE_SLUG_RE,
    sanitize_automation_update,
    sanitize_read_thread,
    sanitize_role,
    sanitize_tool_input,
)


class TestSanitizeRole(unittest.TestCase):
    def test_korean_verifier_maps_to_hinted_slug(self):
        self.assertEqual(sanitize_role("검수자"), "verifier_geomsuja")

    def test_known_korean_roles_get_english_hint(self):
        self.assertEqual(sanitize_role("리뷰어"), "reviewer_ribyueo")
        self.assertEqual(sanitize_role("판정관"), "judge_panjeonggwan")

    def test_unknown_korean_role_falls_back_to_romanization(self):
        out = sanitize_role("총괄")
        self.assertRegex(out, ROLE_SLUG_RE)
        self.assertEqual(out, "chonggwal")

    def test_already_valid_ascii_role_is_unchanged(self):
        self.assertEqual(sanitize_role("reviewer-1"), "reviewer-1")
        self.assertEqual(sanitize_role("agent.v2_x"), "agent.v2_x")

    def test_invalid_leading_chars_are_stripped(self):
        for raw in ("!검수자", "-리뷰", "_lead", "  reviewer  "):
            out = sanitize_role(raw)
            self.assertRegex(out, ROLE_SLUG_RE, msg=f"{raw!r} -> {out!r}")
            self.assertTrue(out[0].isalnum())

    def test_special_chars_become_separators(self):
        out = sanitize_role("reviewer (밤) shift/2")
        self.assertRegex(out, ROLE_SLUG_RE)
        self.assertNotIn(" ", out)
        self.assertNotIn("(", out)

    def test_length_is_capped_at_64(self):
        out = sanitize_role("r" * 200)
        self.assertRegex(out, ROLE_SLUG_RE)
        self.assertLessEqual(len(out), 64)
        out = sanitize_role("검수자 " + "a" * 200)
        self.assertRegex(out, ROLE_SLUG_RE)
        self.assertLessEqual(len(out), 64)

    def test_empty_and_non_string_input_get_safe_default(self):
        for raw in ("", "   ", None, 123, "\t\n"):
            out = sanitize_role(raw)
            self.assertRegex(out, ROLE_SLUG_RE, msg=f"{raw!r} -> {out!r}")


class TestSanitizeReadThread(unittest.TestCase):
    def test_turn_limit_above_10_is_clamped(self):
        self.assertEqual(sanitize_read_thread({"turnLimit": 15})["turnLimit"], 10)
        self.assertEqual(sanitize_read_thread({"turnLimit": 999})["turnLimit"], 10)

    def test_turn_limit_within_range_is_kept(self):
        self.assertEqual(sanitize_read_thread({"turnLimit": 10})["turnLimit"], 10)
        self.assertEqual(sanitize_read_thread({"turnLimit": 3})["turnLimit"], 3)

    def test_string_turn_limit_is_coerced(self):
        self.assertEqual(sanitize_read_thread({"turnLimit": "25"})["turnLimit"], 10)

    def test_non_numeric_turn_limit_becomes_cap(self):
        self.assertEqual(sanitize_read_thread({"turnLimit": "all"})["turnLimit"], 10)

    def test_missing_turn_limit_is_untouched_and_other_keys_kept(self):
        out = sanitize_read_thread({"threadId": "t-1", "verbose": True})
        self.assertNotIn("turnLimit", out)
        self.assertEqual(out["threadId"], "t-1")
        self.assertTrue(out["verbose"])

    def test_input_dict_is_not_mutated(self):
        src = {"turnLimit": 50}
        sanitize_read_thread(src)
        self.assertEqual(src["turnLimit"], 50)


class TestSanitizeAutomationUpdate(unittest.TestCase):
    def test_missing_target_thread_id_gets_default(self):
        out = sanitize_automation_update({"action": "update"})
        self.assertTrue(out["targetThreadId"])

    def test_empty_target_thread_id_gets_default(self):
        out = sanitize_automation_update({"targetThreadId": ""})
        self.assertTrue(out["targetThreadId"])

    def test_thread_id_fallback_is_used_before_default(self):
        out = sanitize_automation_update({"threadId": "thr-abc"})
        self.assertEqual(out["targetThreadId"], "thr-abc")

    def test_existing_target_thread_id_is_preserved(self):
        out = sanitize_automation_update({"targetThreadId": "thr-keep", "threadId": "thr-x"})
        self.assertEqual(out["targetThreadId"], "thr-keep")


class TestSanitizeToolInput(unittest.TestCase):
    """실제 마찰 로그 재현: 정화 후 스키마 검증을 통과해야 한다."""

    def test_glm_delegate_task_korean_role(self):
        out = sanitize_tool_input(
            "glm_agent.glm_delegate_task",
            {"role": "검수자", "task": "review diff"},
        )
        self.assertRegex(out["role"], ROLE_SLUG_RE)
        self.assertEqual(out["role"], "verifier_geomsuja")
        self.assertEqual(out["task"], "review diff")

    def test_codex_app_read_thread_turn_limit(self):
        out = sanitize_tool_input(
            "codex_app.read_thread",
            {"threadId": "thr-1", "turnLimit": 25},
        )
        self.assertEqual(out["turnLimit"], 10)
        self.assertEqual(out["threadId"], "thr-1")

    def test_automation_manage_update_target(self):
        out = sanitize_tool_input(
            "devin_automation_manage",
            {"action": "update", "automationId": "auto-1"},
        )
        self.assertTrue(out["targetThreadId"])

    def test_combined_role_and_limit(self):
        out = sanitize_tool_input(
            "codex_app.read_thread",
            {"role": "분석가", "turnLimit": 42},
        )
        self.assertRegex(out["role"], ROLE_SLUG_RE)
        self.assertEqual(out["turnLimit"], 10)

    def test_clean_input_passes_through(self):
        src = {"role": "planner-1", "turnLimit": 5}
        out = sanitize_tool_input("codex_app.read_thread", src)
        self.assertEqual(out["role"], "planner-1")
        self.assertEqual(out["turnLimit"], 5)

    def test_none_and_empty_args(self):
        self.assertEqual(sanitize_tool_input("any.tool", None), {})
        self.assertEqual(sanitize_tool_input("", {"turnLimit": 30})["turnLimit"], 10)


if __name__ == "__main__":
    unittest.main()
