"""Offline contract tests for scripts/scoped_browser_smoke.py."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load_module(name: str = "scoped_browser_smoke_under_test"):
    spec = importlib.util.spec_from_file_location(name, HERE / "scoped_browser_smoke.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, status=200, body=b"ok", content_type="text/html"):
        self.status = status
        self._body = body
        self.headers = {"content-type": content_type}

    def read(self, _limit=-1):
        return self._body

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class ScopedBrowserSmokeTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()

    def target(self, plan, target_id):
        matches = [row for row in plan["targets"] if row["id"] == target_id]
        self.assertEqual(len(matches), 1, plan["targets"])
        return matches[0]

    def test_spring_static_targets_dev_chat_with_devwatch_fallback(self):
        plan = self.mod.build_plan([
            "main/resources/static/js/chat.js",
        ], root=ROOT, dry_run=True)
        target = self.target(plan, "spring-static:dev-chat")
        self.assertEqual(target["url"], "http://127.0.0.1:18190/chat")
        self.assertEqual(target["expectedStatus"], 200)
        self.assertEqual(target["verifier"], "scripts/chat_public_browser_verify.mjs")
        self.assertIn("scripts/chat_public_browser_verify.mjs", target["command"])
        self.assertFalse(target["mutatesPort"])
        self.assertEqual(target["alternates"][0]["id"], "spring-static:devwatch-state")
        self.assertEqual(target["alternates"][0]["statePath"], "var/dev-reload/watch.state.json")
        self.assertFalse(target["alternates"][0]["probeEligible"])
        self.assertEqual(plan["classification"][0]["lane"], "spring-static")

    def test_next_dev_auto_route_selects_ops_preview_only_for_ops_preview_change(self):
        plan = self.mod.build_plan([
            "frontend/src/app/ops-preview/page.js",
        ], root=ROOT, dry_run=True)
        self.assertEqual([row["url"] for row in plan["targets"]], ["http://127.0.0.1:3000/ops-preview"])
        self.assertEqual(plan["targets"][0]["route"], "/ops-preview")
        self.assertFalse(plan["targets"][0]["mutatesPort"])

    def test_next_dev_auto_route_selects_chat_and_combines_mixed_routes(self):
        chat_plan = self.mod.build_plan([
            "frontend/src/app/chat/page.js",
        ], root=ROOT, dry_run=True)
        self.assertEqual([row["url"] for row in chat_plan["targets"]], ["http://127.0.0.1:3000/chat"])

        mixed = self.mod.build_plan([
            "frontend/src/app/chat/page.js",
            "frontend/src/app/ops-preview/page.js",
        ], root=ROOT, dry_run=True, next_port=3017)
        self.assertEqual(
            [row["url"] for row in mixed["targets"]],
            ["http://127.0.0.1:3017/chat", "http://127.0.0.1:3017/ops-preview"],
        )

    def test_python_worker_targets_healthz_once(self):
        plan = self.mod.build_plan([
            "scripts/rationale_hub/hub_server.py",
        ], root=ROOT, dry_run=True)
        target = self.target(plan, "python-worker:rationale-healthz")
        self.assertEqual(target["kind"], "health")
        self.assertEqual(target["url"], "http://127.0.0.1:18310/healthz")
        self.assertEqual(target["expectedStatus"], 200)
        self.assertIn("health", target["command"])
        self.assertIn("--url", target["command"])
        self.assertFalse(target["mutatesPort"])

    def test_spring_main_targets_central_public_browser_verifier(self):
        plan = self.mod.build_plan([
            "main/java/com/example/lms/service/ChatService.java",
        ], root=ROOT, target_name="main", dry_run=True)
        target = self.target(plan, "spring:main-chat")
        self.assertEqual(target["url"], "https://abandonwareai.kro.kr/chat")
        self.assertEqual(target["selection"], "central-chat-public-browser-verify")
        self.assertEqual(target["verifier"], "scripts/chat_public_browser_verify.mjs")
        self.assertIn("https://abandonwareai.kro.kr/chat", target["command"])
        self.assertEqual(plan["safety"]["neverRestartPorts"], [18180, 443])
        self.assertIn("meta-display-spring", plan["portRegistry"]["referencedServices"])

    def test_spring_dev_uses_dev_chat_loopback_target(self):
        plan = self.mod.build_plan(layers=["spring"], root=ROOT, target_name="dev", dry_run=True)
        target = self.target(plan, "spring:dev-chat")
        self.assertEqual(target["url"], "http://127.0.0.1:18190/chat")
        self.assertEqual(target["selection"], "dev-chat-public-browser-verify")
        self.assertIsNone(target["registryService"])

    def test_explicit_layers_are_comma_normalized_and_ordered(self):
        plan = self.mod.build_plan(
            layers=["python-worker,spring", "python-worker"], root=ROOT, dry_run=True)
        self.assertEqual(plan["inputs"]["layers"], ["python-worker", "spring"])
        self.assertEqual(
            [row["lane"] for row in plan["targets"]],
            ["spring", "python-worker"],
        )

    def test_next_port_rejects_spring_owned_ports(self):
        for port in (18180, 18190):
            with self.subTest(port=port):
                with self.assertRaises(ValueError):
                    self.mod.build_plan(layers=["next-dev"], root=ROOT, next_port=port)

    def test_positional_layer_names_are_accepted_as_layer_inputs(self):
        plan = self.mod.build_plan(["spring-static", "python-worker"], root=ROOT, dry_run=True)
        self.assertEqual(plan["inputs"]["paths"], [])
        self.assertEqual(plan["inputs"]["positionalLayers"], ["spring-static", "python-worker"])
        self.assertEqual(
            [row["id"] for row in plan["targets"]],
            ["spring-static:dev-chat", "python-worker:rationale-healthz"],
        )

    def test_static_devwatch_mode_is_explicitly_non_http(self):
        plan = self.mod.build_plan(
            layers=["spring-static"], root=ROOT, dry_run=True, static_mode="devwatch")
        target = self.target(plan, "spring-static:devwatch-state")
        self.assertEqual(target["kind"], "devwatch-check")
        self.assertFalse(target["probeEligible"])
        self.assertNotIn("url", target)
        self.assertEqual(target["alternates"][0]["url"], "http://127.0.0.1:18190/chat")
        self.assertEqual(plan["counts"]["httpTargets"], 0)

    def test_path_file_sensitive_names_are_refused_before_reading(self):
        for name in (".env", "auth.json", "token.txt", "credentials.json"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.mod.read_path_file(str(ROOT / name))

    def test_invalid_input_blocks_all_targets(self):
        plan = self.mod.build_plan([
            "main/java/com/example/lms/Foo.java",
            "../outside/Foo.java",
        ], root=ROOT, dry_run=True)
        self.assertEqual(plan["scopeStatus"], "input-path-blocked")
        self.assertEqual(plan["targets"], [])
        self.assertEqual(plan["counts"]["invalidInputs"], 1)

    def test_probe_http_passes_once_and_hashes_without_storing_body(self):
        calls = []

        def opener(request, timeout):
            calls.append((request.full_url, timeout))
            return FakeResponse(200, b'{"status":"ok"}', "application/json")

        target = {"id": "t", "lane": "python-worker", "kind": "health",
                  "url": "http://127.0.0.1:18310/healthz", "expectedStatus": 200}
        result = self.mod.probe_http(target, timeout=1.5, opener=opener)
        self.assertEqual(calls, [("http://127.0.0.1:18310/healthz", 1.5)])
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["verdict"], "PASS")
        self.assertTrue(result["ok"])
        self.assertEqual(result["bodyBytes"], len(b'{"status":"ok"}'))
        self.assertRegex(result["bodySha256"], r"^[0-9a-f]{64}$")
        self.assertNotIn("bodyExcerpt", result)

    def test_probe_auth_hold_never_retries(self):
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            raise urllib.error.HTTPError(
                request.full_url, 429, "rate", {"content-type": "text/plain"}, io.BytesIO(b"busy"))

        target = {"id": "t", "lane": "spring", "kind": "browser",
                  "url": "https://abandonwareai.kro.kr/chat", "expectedStatus": 200}
        result = self.mod.probe_http(target, opener=opener)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["status"], 429)
        self.assertEqual(result["verdict"], "AUTH_HOLD")
        self.assertEqual(result["errorKind"], "auth_hold")
        self.assertFalse(result["ok"])

    def test_probe_plan_verdict_pass_and_fail(self):
        plan = self.mod.build_plan(layers=["python-worker"], root=ROOT, dry_run=False)

        def ok_opener(request, timeout):
            return FakeResponse(200, b"ok")

        results = self.mod.probe_targets(plan, opener=ok_opener)
        self.mod.apply_probe_results(plan, results)
        self.assertEqual(plan["verdict"], "PASS")
        self.assertEqual(plan["counts"]["probed"], 1)
        self.assertEqual(plan["counts"]["probePassed"], 1)

        failing = self.mod.build_plan(layers=["python-worker"], root=ROOT, dry_run=False)

        def missing_opener(request, timeout):
            return FakeResponse(404, b"missing")

        self.mod.apply_probe_results(failing, self.mod.probe_targets(failing, opener=missing_opener))
        self.assertEqual(failing["verdict"], "FAIL")

    def test_cli_dry_run_prints_plan_and_never_probes(self):
        original = self.mod.probe_targets

        def forbidden_probe(*_args, **_kwargs):
            raise AssertionError("dry-run performed an HTTP probe")

        self.mod.probe_targets = forbidden_probe
        stdout = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout):
                code = self.mod.main(["frontend/src/app/ops-preview/page.js", "--dry-run"])
        finally:
            self.mod.probe_targets = original
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["dryRun"])
        self.assertEqual(payload["verdict"], "PLANNED")
        self.assertEqual(payload["probeResults"], [])
        self.assertEqual(payload["targets"][0]["url"], "http://127.0.0.1:3000/ops-preview")

    def test_dev_url_and_profile_build_non_admin_local_smoke_target(self):
        plan = self.mod.build_plan(
            root=ROOT,
            dry_run=True,
            dev_url="http://127.0.0.1:5173/dashboard",
            profile="dash-dev",
        )
        target = self.target(plan, "local-dev:url-smoke")
        self.assertEqual(target["lane"], "local-dev")
        self.assertEqual(target["url"], "http://127.0.0.1:5173/dashboard")
        self.assertFalse(target["mutatesPort"])
        self.assertFalse(target["requiresAdmin"])
        self.assertEqual(
            target["command"],
            [
                "node", "scripts/codex_browser_agent.js",
                "--url-smoke", "http://127.0.0.1:5173/dashboard",
                "--user-data-dir", "var/vibe-browser-profiles/dash-dev",
            ],
        )

    def test_dev_url_rejects_external_credentials_and_orphan_profile(self):
        with self.assertRaises(ValueError):
            self.mod.build_plan(root=ROOT, dry_run=True, profile="dash-dev")
        for bad_url in (
            "https://example.com/dashboard",
            "http://user:pass@127.0.0.1:3000/dashboard",
            "http://127.0.0.1:3000/dashboard?token=secret-value",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    self.mod.build_plan(root=ROOT, dry_run=True, dev_url=bad_url)


if __name__ == "__main__":
    unittest.main()
