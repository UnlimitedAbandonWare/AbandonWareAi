"""Fixture checks for economy_mode_guard. No product source writes."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GUARD = load("economy_mode_guard")

ORDER = "[devin_subscription, external_paid_api, codex_credits, free_tier, local_ollama]"
YAML = "version: test\npolicy:\n  agent_spend_order: " + ORDER + "\n"


class EconomyModeGuardTest(unittest.TestCase):
    def make_root(self) -> Path:
        tmp = Path(self._tmp.name)
        for d in ("docs/agents-rules", ".agents/skills/demo1-x", "configs"):
            (tmp / d).mkdir(parents=True, exist_ok=True)
        (tmp / "AGENTS.md").write_text("# ok\n", encoding="utf-8")
        (tmp / "docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md").write_text(
            "# ssot\n", encoding="utf-8")
        (tmp / ".agents/skills/demo1-x/SKILL.md").write_text("clean\n", encoding="utf-8")
        (tmp / "configs/agent-api-spend-guard.yaml").write_text(YAML, encoding="utf-8")
        return tmp

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._saved = os.environ.pop(GUARD.DISPATCH_ENV, None)
        os.environ[GUARD.DISPATCH_ENV] = str(Path(self._tmp.name) / "absent.ps1")
        self.addCleanup(self._restore)

    def _restore(self):
        os.environ.pop(GUARD.DISPATCH_ENV, None)
        if self._saved is not None:
            os.environ[GUARD.DISPATCH_ENV] = self._saved

    def test_clean_fixture_passes(self):
        root = self.make_root()
        report = GUARD.run(root)
        self.assertEqual("PASS", report["result"])
        self.assertEqual([], report["findings"])

    def test_injected_contradiction_fails(self):
        root = self.make_root()
        rules = root / "docs/agents-rules/DEMO1-X.md"
        rules.write_text("- 관련 파일은 끝까지 읽는다\n", encoding="utf-8")
        report = GUARD.run(root)
        self.assertEqual("FAIL", report["result"])
        hit = report["findings"][0]
        self.assertEqual("read-everything", hit["rule"])
        self.assertEqual("docs/agents-rules/DEMO1-X.md", hit["file"])
        self.assertEqual(1, hit["line"])

    def test_marker_exempts(self):
        root = self.make_root()
        rules = root / "docs/agents-rules/DEMO1-X.md"
        rules.write_text(
            "- 토큰 최대 활용은 2026-10-11 오전 한정 [economy-ok:historical]\n"
            "- Codex MAX-PUSH lease는 종료됐다\n",
            encoding="utf-8")
        self.assertEqual([], GUARD.scan_phrases(root))

    def test_old_spend_order_fails(self):
        root = self.make_root()
        (root / "configs/agent-api-spend-guard.yaml").write_text(
            "policy:\n  agent_spend_order: [codex_credits, external_paid_api, free_tier, local_ollama]\n",
            encoding="utf-8")
        report = GUARD.run(root)
        rules = {f["rule"] for f in report["findings"]}
        self.assertIn("spend-order", rules)
        self.assertIn("old-spend-order", rules)

    def test_dispatch_effort_default(self):
        root = self.make_root()
        dispatch = Path(self._tmp.name) / "codex_dispatch.ps1"
        dispatch.write_text("param([string]$Effort = 'medium')\n", encoding="utf-8")
        os.environ[GUARD.DISPATCH_ENV] = str(dispatch)
        self.assertEqual("PASS", GUARD.check_dispatch_effort(root)[0])
        dispatch.write_text("param([string]$Effort = 'ultra')\n", encoding="utf-8")
        self.assertEqual("FAIL", GUARD.check_dispatch_effort(root)[0])

    def test_current_tree_passes(self):
        report = GUARD.run(ROOT)
        stale = [f for f in report["findings"]]
        self.assertEqual([], stale)


if __name__ == "__main__":
    unittest.main()
