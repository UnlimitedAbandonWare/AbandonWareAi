"""Tests for agent_gpu_lane_check.py — synthetic fixtures only; no live
Ollama, Hermes, provider, or GPU calls."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import agent_gpu_lane_check as glc

SCRIPT = ROOT / "scripts" / "agent_gpu_lane_check.py"


def run_cli(*argv):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


class ParseParamBTest(unittest.TestCase):
    def test_parses_tagged_sizes(self):
        cases = {
            "hermes4:14b-q5": 14.0,
            "qwen3-coder:30b": 30.0,
            "hermes3:8b": 8.0,
            "qwen3.5:9b": 9.0,
            "qwen3-embedding:4b": 4.0,
            "deepseek-r1:70b": 70.0,
            "qwen2.5:14B": 14.0,
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(expected, glc.parse_param_b(name))

    def test_moe_total_weights_count(self):
        # 8x7B MoE는 활성 7B가 아니라 총 56B 가중치가 VRAM에 오른다 -> 차단 대상
        self.assertEqual(56.0, glc.parse_param_b("mixtral:8x7b"))

    def test_unsized_names_return_none(self):
        for name in ("gemma3", "llama3.1", "", "   ", "hermes4"):
            with self.subTest(name=name):
                self.assertIsNone(glc.parse_param_b(name))

    def test_version_numbers_are_not_params(self):
        # "llama3.2:3b"의 3.2는 버전이고 파라미터는 3b
        self.assertEqual(3.0, glc.parse_param_b("llama3.2:3b"))


class ClassifyModelTest(unittest.TestCase):
    def test_boundary_14b_is_ok(self):
        r = glc.classify_model("hermes4:14b-q5")
        self.assertEqual("OK", r["verdict"])
        self.assertEqual(14.0, r["paramB"])

    def test_over_14b_is_blocked(self):
        for name in ("qwen3-coder:30b", "deepseek-r1:70b", "mixtral:8x7b"):
            with self.subTest(name=name):
                r = glc.classify_model(name)
                self.assertEqual("BLOCKED", r["verdict"])
                self.assertIn("exceeds_14B_limit", r["reason"])
                self.assertEqual("hermes4:14b-q5", r["recommendedModel"])

    def test_under_limit_is_ok(self):
        for name in ("hermes3:8b", "qwen3.5:9b", "qwen3-embedding:4b"):
            with self.subTest(name=name):
                self.assertEqual("OK", glc.classify_model(name)["verdict"])

    def test_unknown_size_is_unknown(self):
        r = glc.classify_model("gemma3")
        self.assertEqual("UNKNOWN", r["verdict"])
        self.assertIsNone(r["paramB"])

    def test_custom_limit(self):
        r = glc.classify_model("hermes3:8b", limit_b=7.0)
        self.assertEqual("BLOCKED", r["verdict"])


class ParseOllamaPsTest(unittest.TestCase):
    def test_extracts_first_column(self):
        out = (
            "NAME                       ID              SIZE      PROCESSOR    UNTIL\n"
            "hermes4:14b-q5             abc123          10 GB     100% GPU     4 minutes\n"
            "qwen3-coder:30b            def456          18 GB     100% GPU     2 minutes\n"
        )
        self.assertEqual(["hermes4:14b-q5", "qwen3-coder:30b"],
                         glc.parse_ollama_ps(out))

    def test_empty_output(self):
        self.assertEqual([], glc.parse_ollama_ps(""))
        self.assertEqual([], glc.parse_ollama_ps("NAME  ID  SIZE\n"))


class StatusTest(unittest.TestCase):
    def test_collect_status_shape(self):
        # 라이브 관측 대상(ollama ps/Hermes 설정)은 환경 의존 — 구조·판정 일관성만 검증
        report = glc.collect_status()
        self.assertIn(report["verdict"], {"OK", "BLOCKED", "UNKNOWN", "INCONCLUSIVE"})
        self.assertEqual(report["observed"], len(report["checks"]))
        for c in report["checks"]:
            self.assertIn(c["verdict"], {"OK", "BLOCKED", "UNKNOWN"})
            self.assertIn(c["source"], {"ollama_ps", "hermes_config"})
        if any(c["verdict"] == "BLOCKED" for c in report["checks"]):
            self.assertEqual("BLOCKED", report["verdict"])


class CliTest(unittest.TestCase):
    def test_check_safe_exits_0(self):
        r = run_cli("check", "hermes4:14b-q5")
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("[OK]", r.stdout)

    def test_check_heavy_exits_1(self):
        r = run_cli("check", "qwen3-coder:30b")
        self.assertEqual(1, r.returncode)
        self.assertIn("[BLOCK]", r.stdout)
        self.assertIn("hermes4:14b-q5", r.stdout)
        self.assertIn("hermes_model_switch.py", r.stdout)

    def test_check_unknown_exits_4_and_override_0(self):
        self.assertEqual(4, run_cli("check", "gemma3").returncode)
        self.assertEqual(0, run_cli("check", "--allow-unknown", "gemma3").returncode)

    def test_check_json(self):
        r = run_cli("check", "deepseek-r1:70b", "--json")
        self.assertEqual(1, r.returncode)
        data = json.loads(r.stdout)
        self.assertEqual("BLOCKED", data["verdict"])
        self.assertEqual(70.0, data["paramB"])

    def test_recommend_exits_0(self):
        r = run_cli("recommend")
        self.assertEqual(0, r.returncode)
        self.assertIn("hermes4:14b-q5", r.stdout)
        self.assertIn("chatgpt-oauth", r.stdout)

    def test_status_json_shape(self):
        r = run_cli("status", "--json")
        self.assertIn(r.returncode, {0, 1, 2, 4})
        data = json.loads(r.stdout)
        self.assertIn("verdict", data)
        self.assertIn("sources", data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
