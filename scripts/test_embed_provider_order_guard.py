"""Fixture-tree tests for embed_provider_order_guard.py.

Synthetic temp dirs only; no repo tree, network, GPU, or secret access.
"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parent))
import embed_provider_order_guard as guard

SCRIPT = Path(__file__).resolve().parent / "embed_provider_order_guard.py"


def write(root, rel, text):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def clean_tree(root):
    """Minimal tree that should PASS every check."""
    write(root, "main/resources/application-llm.yaml",
          "embedding:\n"
          "  provider: ${EMBED_PROVIDER:openai}\n"
          "  base-url: https://api.openai.com/v1\n")
    write(root, "configs/api-routing.yaml",
          "policy:\n  order: [free_local, low_cost, paid_quality]\n"
          "embedding:\n"
          "  order: [api-primary, api-secondary, ollama-local]\n"
          "  dimension_lock: true\n")
    write(root, "docs/agents-rules/x.md", "all good\n")


def run_cli(root, *extra):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = guard.main(["--root", str(root), *extra])
    return code, buf.getvalue()


class EmbedProviderOrderGuardTest(unittest.TestCase):

    def test_clean_tree_exit_0(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            code, out = run_cli(d)
            self.assertEqual(0, code, out)
            data = json.loads(out.splitlines()[0])
            self.assertEqual("PASS", data["status"])

    def test_ollama_default_warns_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/resources/application-llm.yaml",
                  "embedding:\n  provider: ${EMBED_PROVIDER:ollama}\n")
            code, out = run_cli(d)
            self.assertEqual(2, code, out)
            self.assertIn("app_defaults", out)
            self.assertIn("ollama", out)

    def test_ollama_default_strict_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/resources/application-llm.yaml",
                  "embedding:\n  provider: ${EMBED_PROVIDER:ollama}\n")
            code, out = run_cli(d, "--strict")
            self.assertEqual(1, code, out)
            self.assertIn("--strict", out)

    def test_literal_ollama_provider_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/resources/application-desktop-gpu-node.yml",
                  "embedding:\n  provider: ollama\n")
            code, out = run_cli(d)
            self.assertEqual(2, code, out)

    def test_intentional_local_defaults_allowed_with_api_first_profile(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            for rel in sorted(guard.ALLOWED_LOCAL_DEFAULTS):
                write(d, rel, "embedding:\n  provider: ${EMBED_PROVIDER:ollama}\n"
                      "  fallback:\n    provider: openai\n")
            write(d, "main/resources/application-local.yml",
                  "embedding:\n  provider: ${EMBED_PROVIDER:openai}\n")
            code, out = run_cli(d, "--strict")
            self.assertEqual(0, code, out)
            check = json.loads(out.splitlines()[0])["checks"][0]
            self.assertEqual(2, len(check["intentional_local_defaults"]))
            self.assertEqual([], check["files"])

    def test_allowlist_does_not_hide_product_profile_regression(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/resources/application-llm.yaml",
                  "embedding:\n  provider: ${EMBED_PROVIDER:ollama}\n")
            write(d, "main/resources/application-local.yml",
                  "embedding:\n  provider: ${EMBED_PROVIDER:ollama}\n")
            code, out = run_cli(d, "--strict")
            self.assertEqual(1, code, out)
            check = json.loads(out.splitlines()[0])["checks"][0]
            self.assertEqual(2, len(check["files"]))
            self.assertEqual([], check["intentional_local_defaults"])

    def test_unlisted_local_profile_still_warns_with_api_first_product(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/resources/application-local.yml",
                  "embedding:\n  provider: ${EMBED_PROVIDER:openai}\n")
            write(d, "main/resources/application-unlisted.yml",
                  "embedding:\n  provider: ollama\n")
            code, out = run_cli(d)
            self.assertEqual(2, code, out)
            self.assertIn("application-unlisted.yml", out)

    def test_allowlist_does_not_hide_added_legacy_local_default(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/resources/application-local.yml",
                  "embedding:\n  provider: ${EMBED_PROVIDER:openai}\n")
            write(d, "main/resources/application-llm.yaml",
                  "embedding:\n  provider: ollama\nembeddings:\n  provider: ollama\n")
            code, out = run_cli(d, "--strict")
            self.assertEqual(1, code, out)

    def test_provider_none_not_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/resources/application-verification.properties",
                  "embedding.provider=none\n")
            code, out = run_cli(d)
            self.assertEqual(0, code, out)

    def test_stale_wording_without_pointer_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "AGENTS.md",
                  "- product chat is API-first, RAG·embed stay 3090-local.\n")
            code, out = run_cli(d)
            self.assertEqual(1, code, out)
            self.assertIn("AGENTS.md:L1", out)

    def test_stale_wording_with_pointer_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "AGENTS.md",
                  "- RAG·embed stay 3090-local. "
                  "(폐기: DEMO1-EMBEDDING-API-FIRST.md 참고)\n")
            code, out = run_cli(d)
            self.assertEqual(0, code, out)

    def test_ollama_first_order_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "configs/api-routing.yaml",
                  "embedding:\n"
                  "  order: [ollama-local, api-primary, api-secondary]\n"
                  "  dimension_lock: true\n")
            code, out = run_cli(d)
            self.assertEqual(1, code, out)
            self.assertIn("api_routing_order", out)

    def test_missing_order_warns_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "configs/api-routing.yaml",
                  "policy:\n  order: [free_local]\n")
            code, out = run_cli(d)
            self.assertEqual(2, code, out)

    def test_dimension_lock_missing_warns(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "configs/api-routing.yaml",
                  "embedding:\n"
                  "  order: [api-primary, api-secondary, ollama-local]\n")
            code, out = run_cli(d)
            self.assertEqual(2, code, out)
            self.assertIn("dimension_lock", out)

    def test_hidden_mismatch_no_surface_warns(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/java/ai/abandonware/nova/boot/log/"
                     "NovaNoiseTurboFilter.java",
                  "class F { /* dimension mismatch in embedding vector */"
                  " FilterReply.DENY; }\n")
            code, out = run_cli(d)
            self.assertEqual(2, code, out)
            self.assertIn("dimension_visibility", out)

    def test_hidden_mismatch_with_surface_passes(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "main/java/ai/abandonware/nova/boot/log/"
                     "NovaNoiseTurboFilter.java",
                  "class F { /* dimension mismatch in embedding vector */"
                  " FilterReply.DENY; }\n")
            write(d, "main/java/com/example/lms/vector/"
                     "EmbeddingFingerprint.java",
                  "class G { String k = \"META_EMB_DIM\"; }\n")
            code, out = run_cli(d)
            self.assertEqual(0, code, out)

    def test_json_output_shape(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            code, out = run_cli(d, "--json")
            self.assertEqual(0, code, out)
            data = json.loads(out)
            self.assertEqual("PASS", data["status"])
            self.assertEqual(4, len(data["checks"]))
            self.assertEqual(
                {"app_defaults", "stale_wording", "api_routing_order",
                 "dimension_visibility"},
                {c["name"] for c in data["checks"]})

    def test_help_exit_0(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--help"],
            capture_output=True, text=True)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn("PASS/FAIL/WARN", proc.stdout)

    def test_cp949_console_output_safe(self):
        with tempfile.TemporaryDirectory() as d:
            clean_tree(d)
            write(d, "AGENTS.md",
                  "- 임베딩 로컬 우선 정책 유지\n")
            env = dict(os.environ, PYTHONIOENCODING="cp949")
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), "--root", d],
                capture_output=True, text=True, env=env)
            self.assertIn(proc.returncode, (0, 1, 2), proc.stderr)
            self.assertNotIn("UnicodeEncodeError", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
