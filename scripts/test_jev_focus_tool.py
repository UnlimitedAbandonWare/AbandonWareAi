#!/usr/bin/env python3
"""scripts/jev_focus_tool.py 계약 테스트 (오프라인, 외부 호출 0).

케이스: FOCUS(당면 과제 집중), EXPAND(잠재 확장), FAIL_SOFT(입력 결함 시 FOCUS 보존).
실행: python -B scripts/test_jev_focus_tool.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL_PATH = os.path.join(ROOT, "scripts", "jev_focus_tool.py")


def load_tool():
    spec = importlib.util.spec_from_file_location("jev_focus_tool", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class JevFocusToolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_focus_when_probability_meets_threshold(self):
        # 당면 과제 포커스 필요도가 임계값 이상이면 FOCUS로 판정한다.
        result = self.tool.evaluate("fix this error now", probability=0.9, threshold=0.65)
        self.assertEqual("FOCUS", result["verdict"])
        self.assertEqual(0.9, result["probability"])
        self.assertEqual(0.65, result["threshold"])

    def test_focus_query_heuristic(self):
        result = self.tool.evaluate("fix this file bug now urgent", threshold=0.5)
        self.assertEqual("FOCUS", result["verdict"])
        self.assertGreaterEqual(result["probability"], 0.5)

    def test_expand_when_probability_below_threshold(self):
        # 포커스 필요도가 낮으면 잠재 확장(EXPAND)을 허용한다.
        result = self.tool.evaluate("explore alternatives", probability=0.2, threshold=0.65)
        self.assertEqual("EXPAND", result["verdict"])

    def test_expand_query_heuristic(self):
        result = self.tool.evaluate(
            "compare and explore alternatives research related multi-hop graph expand",
            threshold=0.9)
        self.assertEqual("EXPAND", result["verdict"])

    def test_fail_soft_empty_query(self):
        # 빈 입력은 예외 없이 FOCUS(보존)로 떨어진다.
        result = self.tool.evaluate("")
        self.assertEqual("FOCUS", result["verdict"])
        self.assertIn("reason", result)

    def test_fail_soft_none_and_garbage(self):
        for bad in (None, 0, [], "\x00\x01"):
            result = self.tool.evaluate(bad)
            self.assertEqual("FOCUS", result["verdict"], repr(bad))

    def test_fail_soft_bad_probability(self):
        result = self.tool.evaluate("fix bug", probability=float("nan"), threshold=0.65)
        self.assertEqual("FOCUS", result["verdict"])
        result = self.tool.evaluate("fix bug", probability=1.7, threshold=0.65)
        self.assertEqual("FOCUS", result["verdict"])

    def test_threshold_boundary_is_focus(self):
        result = self.tool.evaluate("q", probability=0.65, threshold=0.65)
        self.assertEqual("FOCUS", result["verdict"])

    def test_cli_mock_json_exit_zero(self):
        proc = subprocess.run(
            [sys.executable, "-B", TOOL_PATH, "--mock", "--query", "fix this error",
             "--probability", "0.9", "--json"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual("FOCUS", payload["verdict"])

    def test_cli_exit_codes(self):
        focus = subprocess.run(
            [sys.executable, "-B", TOOL_PATH, "--mock", "--query", "fix now",
             "--probability", "0.95"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(0, focus.returncode, focus.stderr)
        expand = subprocess.run(
            [sys.executable, "-B", TOOL_PATH, "--mock", "--query", "explore graph",
             "--probability", "0.1"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(3, expand.returncode, expand.stderr)


class JevClassifyBriefTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_classify_paste_devin_focus(self):
        # PASTE_DEVIN 지시서는 kind=paste_devin, FOCUS 판정과 추천 태그를 돌려준다.
        text = ("PASTE_DEVIN_x fix this error in ChatService now\n"
                "수정 허용: main/java/Foo.java")
        result = self.tool.classify_brief(text)
        self.assertEqual("FOCUS", result["verdict"])
        self.assertEqual("paste_devin", result["briefKind"])
        self.assertIn("@objective-executor", result["skillTags"])
        self.assertIn("@demo1-staged-method", result["skillTags"])

    def test_classify_expand_brief(self):
        # 확장 탐색 브리프는 EXPAND로 판정한다.
        result = self.tool.classify_brief(
            "explore compare alternatives research related graph multi-hop expand discover")
        self.assertEqual("EXPAND", result["verdict"])
        self.assertIn("skillTags", result)

    def test_classify_fail_soft_garbage(self):
        # 어떤 입력 결함에도 FOCUS + 기본 태그로 fail-soft한다.
        for bad in (None, "", 0, [], "\x00\x01"):
            result = self.tool.classify_brief(bad)
            self.assertEqual("FOCUS", result["verdict"], repr(bad))
            self.assertEqual("@objective-executor", result["skillTags"][0], repr(bad))

    def test_classify_domain_tag_meta_display(self):
        result = self.tool.classify_brief("Meta lens caption 렌즈 캡션 표시 문구 고쳐줘")
        self.assertIn("@demo1-meta-display-simple-caption", result["skillTags"])

    def test_classify_tags_baseline_first_unique(self):
        result = self.tool.classify_brief("fix bug 오류 debug 디버그")
        tags = result["skillTags"]
        self.assertEqual(len(tags), len(set(tags)))
        self.assertEqual("@objective-executor", tags[0])
        self.assertIn("@demo1-evidence-debugging", tags)

    def test_cli_classify_json_exit_zero(self):
        proc = subprocess.run(
            [sys.executable, "-B", TOOL_PATH, "--classify-brief",
             "--query", "PASTE_DEVIN_x fix this error now", "--json"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual("FOCUS", payload["verdict"])
        self.assertEqual("paste_devin", payload["briefKind"])
        self.assertIn("@objective-executor", payload["skillTags"])

    def test_cli_classify_expand_exit_three(self):
        proc = subprocess.run(
            [sys.executable, "-B", TOOL_PATH, "--classify-brief",
             "--query", "explore compare alternatives research expand graph"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(3, proc.returncode, proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
