#!/usr/bin/env python3
"""Offline integration tests for scripts/junie_provider_adapter.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import junie_provider_adapter as adapter  # noqa: E402


class JunieProviderAdapterTests(unittest.TestCase):
    def _init_project(self, td: str, *, enabled: bool = False) -> tuple[Path, Path]:
        root = Path(td)
        (root / "configs").mkdir()
        (root / "scripts").mkdir()
        (root / "configs/agent-roles.yaml").write_text(
            "schemaVersion: 1\n"
            "executor_primary: devin\n"
            "grok_takeover: false\n"
            f"junie_lite_enabled: {'true' if enabled else 'false'}\n"
            "junie_lite_max_concurrent: 2\n",
            encoding="utf-8",
        )
        store = root / "coord-store"
        store.mkdir()
        return root, store

    def test_disabled_by_default_refuses_without_spawning(self):
        with tempfile.TemporaryDirectory() as td:
            root, store = self._init_project(td, enabled=False)
            with patch("junie_provider_adapter.subprocess.run") as mock_run:
                res = adapter.run_task(
                    task="Analyze sample", project=root, access="read-only",
                    store=store, out_dir=root / "out",
                )
                par_res = adapter.run_parallel_tasks(
                    [{"worker": "w1", "access": "read-only", "task": "Inspect"}],
                    concurrency=1, project=root, store=store, out_dir=root / "par-out",
                )
            self.assertFalse(res["ok"])
            self.assertEqual(res["reason"], "junie_disabled")
            self.assertEqual(res["providerAttempts"], 0)
            self.assertFalse(par_res["ok"])
            self.assertEqual(par_res["reason"], "junie_disabled")
            self.assertEqual(par_res["executed"], 0)
            mock_run.assert_not_called()

            # Verify --force-enabled CLI flag was removed (no bypass possible).
            with self.assertRaises(SystemExit):
                adapter.main(["run", "--task", "x", "--force-enabled"])

    def test_billing_guard_blocks_paid_flags_and_models_and_strips_env(self):
        with tempfile.TemporaryDirectory() as td:
            root, store = self._init_project(td, enabled=True)
            for bad_kwargs in (
                {"model_arg": "claude-sonnet-5"},
                {"model_arg": "gpt-6.1-terra"},
                {"extra_args": ["--auth", "perm-1234567890"]},
                {"extra_args": ["--provider", "openai"]},
            ):
                with self.subTest(bad_kwargs=bad_kwargs):
                    res = adapter.run_task(
                        task="Test", project=root, access="read-only",
                        store=store, **bad_kwargs,
                    )
                    self.assertFalse(res["ok"])
                    self.assertTrue(res["billingRisk"])
                    self.assertFalse(res["retrySafe"])

            with patch.dict(os.environ, {"JUNIE_API_KEY": "secret-should-strip", "JUNIE_OPENAI_API_KEY": "sk-secret"}), \
                 patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")):
                dry = adapter.run_task(
                    task="Check env strip", project=root, access="read-only",
                    store=store, dry_run=True,
                )
                self.assertTrue(dry["ok"])
                self.assertIn("JUNIE_API_KEY", dry["strippedEnvVars"])
                self.assertIn("JUNIE_OPENAI_API_KEY", dry["strippedEnvVars"])
                self.assertIn("junie-lite", dry["command"])

    def test_empty_stdin_eof_and_exit_zero_json_error_classifications(self):
        with tempfile.TemporaryDirectory() as td:
            root, store = self._init_project(td, enabled=True)
            cases = [
                ({"errors": ["Cannot find authorization. Please authenticate before running Junie."]}, "AUTH_REQUIRED"),
                ({"errors": ["HTTP 401 unauthorized"]}, "AUTH_FAILED_401"),
                ({"errors": ["HTTP 403 forbidden"]}, "ACCESS_DENIED_403"),
                ({"errors": ["HTTP 429 rate limit exceeded"]}, "RATE_LIMITED_429"),
                ({"errors": ["Model capacity exhausted"]}, "CAPACITY_EXHAUSTED"),
            ]
            for idx, (payload, expected_outcome) in enumerate(cases):
                out_dir = root / f"out-{idx}"
                def fake_run(cmd, **kwargs):
                    self.assertEqual(kwargs.get("input"), "")
                    self.assertNotIn("JUNIE_API_KEY", kwargs.get("env", {}))
                    json_file = Path(cmd[cmd.index("--json-output-file") + 1])
                    json_file.parent.mkdir(parents=True, exist_ok=True)
                    json_file.write_text(json.dumps(payload), encoding="utf-8")
                    return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

                with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                     patch("junie_provider_adapter.subprocess.run", side_effect=fake_run):
                    res = adapter.run_task(
                        task="Probe errors", project=root, access="read-only",
                        store=store, out_dir=out_dir,
                    )
                self.assertFalse(res["ok"])
                self.assertEqual(res["outcome"], expected_outcome)
                self.assertFalse(res["retrySafe"])

    def test_edit_claim_release_and_conflict_rejection_and_llm_usage(self):
        with tempfile.TemporaryDirectory() as td:
            root, store = self._init_project(td, enabled=True)
            target = root / "scripts/sample.py"
            target.write_text("x = 1\n", encoding="utf-8")

            # Pre-hold foreign claim in same temp store -> must refuse with claim_conflict
            c_hold = adapter._coord_cmd("claim-edit", store, worker="foreign-worker", paths=["scripts/sample.py"])
            self.assertEqual(c_hold.get("status"), "claimed")
            blocked = adapter.run_task(
                task="Edit sample", project=root, access="edit",
                allowed_paths=["scripts/sample.py"], store=store, out_dir=root / "out-conflict",
            )
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["reason"], "claim_conflict")
            adapter._coord_cmd("release-edit", store, worker="foreign-worker",
                               run_id=c_hold["claim"].get("runId"), claim_gen=c_hold["claim"].get("generation"))

            real_run = subprocess.run

            def fake_edit_run(cmd, **kwargs):
                if any("central_exec_coordinator.py" in str(part) for part in cmd):
                    return real_run(cmd, **kwargs)
                target.write_text("x = 2\n", encoding="utf-8")
                json_file = Path(cmd[cmd.index("--json-output-file") + 1])
                doc = {
                    "sessionId": "session-261202-100000-abcd",
                    "result": "Updated x = 2",
                    "llmUsage": [{"model": "junie-lite/gpt-6-luna", "calls": 3, "cost": 0.0, "inputTokens": 100, "outputTokens": 20}],
                }
                json_file.write_text(json.dumps(doc), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=json.dumps(doc), stderr="")

            with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                 patch("junie_provider_adapter.subprocess.run", side_effect=fake_edit_run):
                res = adapter.run_task(
                    task="Edit sample", project=root, access="edit",
                    allowed_paths=["scripts/sample.py"], worker="j-edit-1",
                    store=store, out_dir=root / "out-edit",
                )
            self.assertTrue(res["ok"])
            self.assertEqual(res["observedModels"], ["junie-lite/gpt-6-luna"])
            self.assertEqual(res["totalCost"], 0.0)
            self.assertEqual(len(res["changedFiles"]), 1)
            self.assertNotEqual(res["changedFiles"][0]["preSha256"], res["changedFiles"][0]["postSha256"])
            self.assertTrue(Path(res["receiptPath"]).is_file())

            # Claim must be released after try/finally!
            recheck = adapter._coord_cmd("claim-edit", store, worker="next-worker", paths=["scripts/sample.py"])
            self.assertEqual(recheck.get("status"), "claimed")

    def test_parallel_run_isolated_caches_and_halts_on_429(self):
        with tempfile.TemporaryDirectory() as td:
            root, store = self._init_project(td, enabled=True)
            tasks = [{"worker": f"w{i}", "access": "read-only", "task": f"Inspect {i}"} for i in range(1, 6)]
            seen_caches = []

            def fake_ok(cmd, **kwargs):
                cache = cmd[cmd.index("--cache-dir") + 1]
                seen_caches.append(cache)
                json_file = Path(cmd[cmd.index("--json-output-file") + 1])
                doc = {"sessionId": f"s-{len(seen_caches)}", "result": "OK", "llmUsage": [{"model": "junie-lite/gpt-6-luna", "cost": 0.0}]}
                json_file.write_text(json.dumps(doc), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=json.dumps(doc), stderr="")

            with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                 patch("junie_provider_adapter.get_free_ram_gb", return_value=24.0), \
                 patch("junie_provider_adapter.get_cpu_pct", return_value=20.0), \
                 patch("junie_provider_adapter.subprocess.run", side_effect=fake_ok):
                # Cap in _init_project is 2 -> requesting concurrency=5 MUST fail closed with 0 executions.
                over_cap = adapter.run_parallel_tasks(tasks, concurrency=5, project=root, store=store, out_dir=root / "batch-over")
                self.assertFalse(over_cap["ok"])
                self.assertEqual(over_cap["reason"], "concurrency_exceeds_cap")
                self.assertEqual(over_cap["executed"], 0)
                self.assertEqual(over_cap["maxConcurrent"], 2)

                res = adapter.run_parallel_tasks(tasks, concurrency=2, project=root, store=store, out_dir=root / "batch2")
            self.assertTrue(res["ok"])
            self.assertEqual(res["succeeded"], 5)
            self.assertEqual(len(set(seen_caches)), 5)

            # Overlap rejected before spawning anything
            overlap_tasks = [
                {"worker": "a", "access": "edit", "allowed_paths": ["scripts/x.py"], "task": "edit x"},
                {"worker": "b", "access": "edit", "allowed_paths": ["scripts/x.py"], "task": "edit x again"},
            ]
            ov = adapter.run_parallel_tasks(overlap_tasks, concurrency=2, project=root, store=store)
            self.assertFalse(ov["ok"])
            self.assertEqual(ov["reason"], "scope_overlap")

            # Halt immediately on 429 across waves
            def fake_429(cmd, **kwargs):
                json_file = Path(cmd[cmd.index("--json-output-file") + 1])
                doc = {"errors": ["HTTP 429 too many requests"]}
                json_file.write_text(json.dumps(doc), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=json.dumps(doc), stderr="")

            with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                 patch("junie_provider_adapter.get_free_ram_gb", return_value=24.0), \
                 patch("junie_provider_adapter.get_cpu_pct", return_value=20.0), \
                 patch("junie_provider_adapter.subprocess.run", side_effect=fake_429):
                halted = adapter.run_parallel_tasks(tasks, concurrency=2, project=root, store=store, out_dir=root / "batch429")
            self.assertFalse(halted["ok"])
            self.assertEqual(halted["haltedReason"], "RATE_LIMITED_429")
            self.assertEqual(halted["executed"], 2)  # stopped after wave 1, did not run remaining 3

    def test_handoff_roundtrip_and_stale_preimage_and_toggle_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            root, _ = self._init_project(td, enabled=True)
            f1 = root / "scripts/f1.py"
            f1.write_text("v1\n", encoding="utf-8")
            pkt_path = root / "handoff.json"
            exp = adapter.export_handoff(
                task_id="t-handoff", from_agent="devin", to_agent="junie-lite",
                replaces_run_id="devin-run-123", goal="Complete remaining check",
                acceptance=["unittest exits 0"], allowed_paths=["scripts/f1.py"],
                project=root, out_file=pkt_path,
            )
            self.assertTrue(exp["ok"])
            imp1 = adapter.import_handoff(pkt_path, project=root)
            self.assertTrue(imp1["ok"])
            f1.write_text("v2\n", encoding="utf-8")
            imp2 = adapter.import_handoff(pkt_path, project=root)
            self.assertFalse(imp2["ok"])
            self.assertEqual(imp2["reason"], "handoff_preimage_changed")

            # Toggle disable / enable rollback preserves executor_primary and grok_takeover
            t_off = adapter.toggle_roles_config(enable=False, max_concurrent=1, root=root)
            self.assertTrue(t_off["ok"])
            self.assertFalse(t_off["enabled"])
            raw_yaml = (root / "configs/agent-roles.yaml").read_text(encoding="utf-8")
            self.assertIn("executor_primary: devin", raw_yaml)
            self.assertIn("grok_takeover: false", raw_yaml)

    def test_missing_usage_fails_closed_claim_order_and_router_caller(self):
        with tempfile.TemporaryDirectory() as td:
            root, store = self._init_project(td, enabled=True)
            target = root / "scripts/sample.py"
            target.write_text("v = 1\n", encoding="utf-8")

            # 1) Exit 0 without llmUsage MUST fail closed.
            def fake_no_usage(cmd, **kwargs):
                json_file = Path(cmd[cmd.index("--json-output-file") + 1])
                doc = {"sessionId": "s-missing", "result": "READY"}
                json_file.write_text(json.dumps(doc), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=json.dumps(doc), stderr="")

            with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                 patch("junie_provider_adapter.subprocess.run", side_effect=fake_no_usage):
                res_missing = adapter.run_task(
                    task="Check", project=root, access="read-only",
                    store=store, out_dir=root / "out-missing-usage",
                )
            self.assertFalse(res_missing["ok"])
            self.assertEqual(res_missing["reason"], "missing_usage_telemetry")

            # 2) Preimage & postimage MUST both execute while central claim is held.
            events = []
            def fake_coord(action, *args, **kwargs):
                events.append(f"coord:{action}")
                if action == "claim-edit":
                    return {"status": "claimed", "claim": {"runId": "r1", "generation": 1}}
                return {"status": "released"}

            def fake_hash(proj, paths):
                events.append("hash")
                return {p: "h1" if events.count("hash") == 1 else "h2" for p in paths}

            def fake_subproc(cmd, **kwargs):
                events.append("junie")
                json_file = Path(cmd[cmd.index("--json-output-file") + 1])
                doc = {"sessionId": "s-order", "result": "OK", "llmUsage": [{"model": "junie-lite/gpt-6-luna", "cost": 0.0}]}
                json_file.write_text(json.dumps(doc), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=json.dumps(doc), stderr="")

            with patch("junie_provider_adapter._coord_cmd", side_effect=fake_coord), \
                 patch("junie_provider_adapter._snapshot_hashes", side_effect=fake_hash), \
                 patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                 patch("junie_provider_adapter.subprocess.run", side_effect=fake_subproc):
                res_order = adapter.run_task(
                    task="Edit", project=root, access="edit", allowed_paths=["scripts/sample.py"],
                    store=store, out_dir=root / "out-order",
                )
            self.assertTrue(res_order["ok"])
            self.assertEqual(events, ["coord:claim-edit", "hash", "junie", "hash", "coord:release-edit"])

            # 3) recommend_route uses devin_orch_router and declines high-difficulty tasks cleanly.
            with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                 patch("junie_provider_adapter.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="26.11.4", stderr="")), \
                 patch("junie_free_policy.check_junie_config_files", return_value={"ok": True, "reason": "config_clean"}):
                low_rec = adapter.recommend_route({"task_class": "unit_test", "difficulty": "low"}, project=root)
                high_rec = adapter.recommend_route({"task_class": "bug_fix", "difficulty": "high"}, project=root, devin_state={"status": "saturated"})
                declined = adapter.run_task(
                    task="Hard fix", project=root, access="read-only",
                    task_class="bug_fix", difficulty="high", store=store, out_dir=root / "out-declined",
                )
            self.assertEqual(low_rec["provider"], "junie-lite")
            self.assertEqual(high_rec["provider"], "devin")
            self.assertFalse(declined["ok"])
            self.assertEqual(declined["reason"], "router_declined:devin")

    def test_concurrent_direct_runs_respect_cap_and_recheck_expiry_and_strict_cost(self):
        import threading

        with tempfile.TemporaryDirectory() as td:
            root, store = self._init_project(td, enabled=True)  # cap=2
            # 1) 5 concurrent direct run_task calls MUST admit only 2 simultaneously.
            entered = []
            release_gate = threading.Event()
            lock = threading.Lock()

            def blocking_run(cmd, **kwargs):
                with lock:
                    entered.append(len(entered) + 1)
                release_gate.wait(timeout=5.0)
                json_file = Path(cmd[cmd.index("--json-output-file") + 1])
                doc = {"sessionId": f"s-{len(entered)}", "result": "OK", "llmUsage": [{"model": "junie-lite/gpt-6-luna", "cost": 0.0}]}
                json_file.write_text(json.dumps(doc), encoding="utf-8")
                return SimpleNamespace(returncode=0, stdout=json.dumps(doc), stderr="")

            results = []
            threads = []
            with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                 patch("junie_provider_adapter.subprocess.run", side_effect=blocking_run):
                for idx in range(5):
                    th = threading.Thread(
                        target=lambda i=idx: results.append(
                            adapter.run_task(
                                task=f"Direct {i}", project=root, access="read-only",
                                worker=f"dw-{i}", store=store, out_dir=root / f"direct-{i}",
                            )
                        )
                    )
                    threads.append(th)
                    th.start()
                deadline = adapter.time.monotonic() + 3.0
                while adapter.time.monotonic() < deadline and (len(entered) + sum(1 for r in results if not r.get("ok"))) < 5:
                    adapter.time.sleep(0.02)
                release_gate.set()
                for th in threads:
                    th.join(timeout=5.0)

            self.assertEqual(len(results), 5)
            self.assertEqual(len(entered), 2)
            self.assertEqual(sum(1 for r in results if r.get("ok")), 2)
            capped = [r for r in results if r.get("reason") == "concurrency_cap_reached"]
            self.assertEqual(len(capped), 3)
            self.assertTrue(all(r.get("providerAttempts") == 0 for r in capped))

            # After release, another direct call succeeds cleanly.
            with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                 patch("junie_provider_adapter.subprocess.run", side_effect=blocking_run):
                after = adapter.run_task(task="After", project=root, access="read-only", store=store, out_dir=root / "direct-after")
            self.assertTrue(after["ok"])

            # 2) Missing or unparseable cost in llmUsage MUST fail closed with billingRisk=True.
            for idx, bad_doc in enumerate((
                {"sessionId": "s-nocost", "result": "OK", "llmUsage": [{"model": "junie-lite"}]},
                {"sessionId": "s-badcost", "result": "OK", "llmUsage": [{"model": "junie-lite", "cost": "unknown"}]},
            )):
                def fake_bad(cmd, payload=bad_doc, **kwargs):
                    json_file = Path(cmd[cmd.index("--json-output-file") + 1])
                    json_file.write_text(json.dumps(payload), encoding="utf-8")
                    return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

                with patch("junie_provider_adapter.resolve_junie_exe", return_value=Path("C:/fake/junie.exe")), \
                     patch("junie_provider_adapter.subprocess.run", side_effect=fake_bad):
                    bad_res = adapter.run_task(
                        task="Cost check", project=root, access="read-only",
                        store=store, out_dir=root / f"out-badcost-{idx}",
                    )
                self.assertFalse(bad_res["ok"])
                self.assertTrue(bad_res["billingRisk"])

            # 3) Expired junie_lite_policy_recheck_kst in project YAML MUST refuse before spawning.
            (root / "configs/agent-roles.yaml").write_text(
                "junie_lite_enabled: true\njunie_lite_max_concurrent: 2\njunie_lite_policy_recheck_kst: '2020-01-01T00:00:00+09:00'\n",
                encoding="utf-8",
            )
            with patch("junie_provider_adapter.subprocess.run") as mock_exp:
                exp_res = adapter.run_task(task="Expired", project=root, access="read-only", store=store, out_dir=root / "out-exp")
            self.assertFalse(exp_res["ok"])
            self.assertEqual(exp_res["reason"], "policy_recheck_required")
            self.assertEqual(exp_res["providerAttempts"], 0)
            mock_exp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
