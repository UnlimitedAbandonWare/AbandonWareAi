import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import devin_free_model_policy as free_policy  # noqa: E402
import devin_search_plugin as plugin  # noqa: E402
import devin_search_research as research_module  # noqa: E402


CLAIM = {
    "claim": "The timeout is passed to Popen.communicate.",
    "url": "https://docs.python.org/3.14/library/subprocess.html#subprocess.run",
    "title": "Python subprocess documentation",
    "sourceType": "official-doc",
    "support": "The run() reference describes this timeout parameter.",
    "relevance": "direct",
    "confidence": "high",
    "uncertainty": "Process creation can add latency.",
}


class FakeBridge:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, *, timeout):
        self.calls.append(argv[:])
        if argv[0] == "delegate":
            return {"ok": True, "run_id": "20261127-120000-public-web-research-000001", "state": "PENDING"}
        ids = argv[argv.index("--run-id") + 1::2]
        if argv[0] == "status":
            return {"runs": [{"run_id": rid, "state": "NEEDS_CONFIRM", "started": True,
                              "modelSeen": "swe-2-1-max"} for rid in ids]}
        return {"results": [{"run_id": rid, "state": "NEEDS_CONFIRM",
                             "acceptanceStatus": "PASS",
                             "result_md": "BREADCRUMB\nRESEARCH_CARD: "
                             + json.dumps({"webObserved": True, "sources": [CLAIM]}) + "\nraw"}
                for rid in ids]}


class DevinSearchPluginPolicyTests(unittest.TestCase):
    def run_cli(self, *extra_args):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cache_root = Path(temp.name)
        bridge = FakeBridge()
        outputs = []
        real_research = research_module.research

        def research_with_fake_bridge(inputs, **kwargs):
            kwargs["bridge"] = bridge
            kwargs["cache_root"] = cache_root
            kwargs["fallback_route"] = lambda query: "openaiDeveloperDocs"
            output = real_research(inputs, **kwargs)
            outputs.append(output)
            return output

        argv = [
            "devin_search_plugin.py", "research", "--query", "Python subprocess timeout",
            *extra_args,
        ]
        env = {
            plugin.RESEARCH_MODEL_ENV: "",
            "DEVIN_SUB_DEPTH": "",
            "DEVIN_SUB_DISABLE": "",
            "AWX_AUTO_ROUTE_DEPTH": "",
        }
        with mock.patch.object(free_policy, "managed_model_id", return_value="swe-2-1-max"), \
             mock.patch.object(research_module, "research", research_with_fake_bridge), \
             mock.patch.object(plugin, "CACHE_DIR", cache_root), \
             mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(sys, "argv", argv):
            rc = plugin.main()
        return rc, bridge, outputs

    def test_default_research_model_is_managed_free_policy(self):
        rc, bridge, outputs = self.run_cli()
        self.assertEqual(rc, 0)
        self.assertEqual(outputs[0]["trace"]["requestedModel"], "swe-2-1-max")
        delegate = next(call for call in bridge.calls if call[0] == "delegate")
        self.assertEqual(delegate[delegate.index("--model") + 1], "swe-2-1-max")

    def test_legacy_free_switchback_requires_explicit_operator_override(self):
        for model in ("swe-2-max", "swe-2-flash-max"):
            with self.subTest(model=model):
                rc, bridge, outputs = self.run_cli("--model", model)
                self.assertEqual(rc, 0)
                self.assertEqual(outputs[0]["trace"]["requestedModel"], model)
                delegate = next(call for call in bridge.calls if call[0] == "delegate")
                self.assertEqual(delegate[delegate.index("--model") + 1], model)

    def test_paid_lightning_fast_cloud_and_unknown_models_are_blocked(self):
        blocked = (
            "swe-2-lightning",
            "swe-2-fast",
            "swe-2-cloud",
            "--cloud",
            "paid-swe-2-max",
            "gpt-6.2-sol",
        )
        for model in blocked:
            with self.subTest(model=model):
                with self.assertRaises(ValueError):
                    plugin.resolve_research_model(model)

    def test_blocked_cli_model_returns_2_before_research_dispatch(self):
        with mock.patch.object(research_module, "research") as research_call, \
             mock.patch.object(sys, "argv", [
                 "devin_search_plugin.py", "research", "--query", "Python subprocess timeout",
                 "--model=swe-2-lightning",
             ]):
            rc = plugin.main()
        self.assertEqual(rc, 2)
        research_call.assert_not_called()

    def test_managed_policy_failure_falls_back_to_swe_2_1_max(self):
        with mock.patch.object(free_policy, "managed_model_id", side_effect=OSError("missing config")):
            self.assertEqual(plugin.resolve_research_model(), "swe-2-1-max")
        with mock.patch.object(free_policy, "managed_model_id", return_value="swe-2-lightning"):
            self.assertEqual(plugin.resolve_research_model(), "swe-2-1-max")


if __name__ == "__main__":
    unittest.main()
