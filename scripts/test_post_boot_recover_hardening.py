import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import post_boot_recover as recovery


NOW = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
BOOT_EPOCH = NOW.timestamp() - 120
BOOT_ID = 621355968000000000 + int(BOOT_EPOCH) * 10_000_000


def completed(argv, payload=None, code=0):
    return subprocess.CompletedProcess(argv, code, json.dumps(payload), "")


class PostBootHardeningTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        self.dropins = self.root / "configs" / "post-boot.d"
        self.dropins.mkdir(parents=True)

    def write_json(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def run_dag(self, runner, **kwargs):
        return recovery.run_recovery(
            root=self.root, state_dir=self.root / "state", runner=runner,
            boot_probe=lambda: BOOT_ID, clock=lambda: NOW,
            network_probe=lambda: {"status": "up"}, auth_probe=lambda: {"status": "healthy"},
            **kwargs,
        )

    def test_real_dropins_report_names_including_owned_and_on_demand_services(self):
        with patch.object(recovery, "tcp_open", return_value=False):
            result = recovery.run_recovery(
                root=recovery.ROOT, state_dir=self.root / "state", dry_run=True,
                boot_probe=lambda: BOOT_ID, runner=completed_runtime_audit,
                network_probe=lambda: {"status": "up"}, auth_probe=lambda: {"status": "healthy"},
                probe_hook=lambda spec, context: "down",
            )
        loaded = set(result["stages"][1]["detail"]["dropinServicesLoaded"])
        self.assertTrue({"MemHub", "MemHubWaveRunner", "GrokBot-RationaleHub", "hermes-gateway",
                         "sandboxdoctor", "mouse-nudge", "rulecheck-autolaunch", "openclaw-gateway",
                         "chatgpt-oauth-keepalive", "awx-mcp-http", "Ollama-11434", "Ollama-11438"} <= loaded)
        self.assertEqual("INACTIVE_ON_DEMAND", result["services"]["awx-mcp-http"]["status"])
        self.assertEqual("INACTIVE_ON_DEMAND", result["bridges"]["hermes-gateway"]["status"])

    def test_rule_breaker_launcher_and_on_demand_port_overlap(self):
        self.write_json(self.dropins / "a-on-demand.json", {
            "name": "gpu-on-demand", "enabled": True, "tier": "tier3_on_demand",
            "ports": [11438], "command": ["scripts/gpu.ps1"],
        })
        self.write_json(self.dropins / "rule-breaker.json", {
            "schema": "post-boot-startup-dropin/v1", "name": "rule-breaker", "enabled": True,
            "tier": "tier2_high", "ports": [18290, 11437, 11438],
            "launcher": {"kind": "powershell-hidden", "script": "scripts/rb.ps1", "arguments": ["-Run"]},
        })
        (self.scripts / "rb.ps1").touch()
        loaded = recovery.load_manifest_dropins(self.root)
        self.assertEqual(["gpu-on-demand", "rule-breaker"], [item.name for item in loaded])
        breaker = loaded[-1]
        self.assertEqual((18290, 11437, 11438), breaker.ports)
        argv, _, error = recovery.recovery_argv(breaker, self.root)
        self.assertIsNone(error)
        self.assertIn(str(self.scripts / "rb.ps1"), argv)
        self.assertIn("-Run", argv)
        self.assertIn("Hidden", argv)
        runner = unittest.mock.Mock(side_effect=completed_runtime_audit)
        readiness = iter(("down", "down", "healthy", "healthy"))
        with patch.object(recovery, "ports_snapshot", return_value={}):
            result = self.run_dag(runner, specs=[breaker], max_wait_sec=1,
                                  probe_hook=lambda spec, context: next(readiness))
        self.assertEqual("RECOVERED", result["services"][breaker.name]["status"])
        self.assertEqual(1, runner.call_count)

    def test_health_url_checks_its_declared_port_and_tcp_dependencies(self):
        self.write_json(self.dropins / "rule-breaker.json", {
            "id": "rule-breaker", "enabled": True, "tier": "tier2_high",
            "ports": [11438, 18290, 11437], "command": ["scripts/rb.ps1"],
            "healthUrl": "http://127.0.0.1:18290/health",
        })
        spec = recovery.load_manifest_dropins(self.root)[0]
        with patch.object(recovery, "loopback_http_status", return_value=200) as http, \
                patch.object(recovery, "tcp_open", side_effect=lambda port, **_: port != 11438) as tcp:
            result = recovery.probe_spec(spec, {})
        http.assert_called_once_with(18290, "/health", timeout=0.75)
        self.assertEqual([call.args[0] for call in tcp.call_args_list], [11438, 11437])
        self.assertEqual(result["status"], "down")
        self.assertIn("11438", result["detail"])

    def test_health_url_keeps_existing_nested_and_loopback_port_boundaries(self):
        manifest = self.dropins / "example.json"
        for nested, flat, expected_kind, expected in (
            ({"url": "http://127.0.0.1:18290/nested"}, "http://127.0.0.1:18290/flat", "http", "/nested"),
            ({}, "http://example.invalid:18290/remote", "tcp", ""),
            ({}, "http://127.0.0.1:18291/undeclared", "tcp", ""),
        ):
            with self.subTest(flat=flat):
                self.write_json(manifest, {
                    "id": "example", "enabled": True, "tier": "tier2_high", "ports": [18290],
                    "command": ["scripts/rb.ps1"], "health": nested, "healthUrl": flat,
                })
                spec = recovery.load_manifest_dropins(self.root)[0]
                self.assertEqual((spec.kind, spec.http_path), (expected_kind, expected))

    def test_idle_ticker_requires_no_busy_runs_and_required_files(self):
        ticker = self.root / "devin-sub"
        ticker.mkdir()
        dispatch = self.root / "devin-dispatch"
        dispatch.mkdir()
        (ticker / "devin_sub.py").touch()
        self.write_json(dispatch / "dispatch.config.json", {})
        self.write_json(dispatch / "last-watch.json", {})
        workload = {"ok": True, "tickerAlive": False, "states": {}}

        def runner(argv, timeout, cwd):
            self.assertEqual("pool-status", argv[-1])
            return completed(argv, workload)

        with patch.object(recovery, "devin_sub_root", return_value=ticker), patch.object(
            recovery, "tools_root", return_value=self.root,
        ):
            idle = recovery.probe_devin_sub_ticker(self.root, runner)
            self.assertEqual({"status": "healthy", "detail": "idle-clean"}, idle)
            workload["states"] = {"PENDING": 1}
            self.assertEqual("down", recovery.probe_devin_sub_ticker(self.root, runner)["status"])
            workload["states"] = {}
            (dispatch / "dispatch.config.json").unlink()
            self.assertEqual("down", recovery.probe_devin_sub_ticker(self.root, runner)["status"])

    def test_terminal_reconciliation_requires_a_confirmed_next_tick(self):
        ticker = self.root / "devin-sub"
        ticker.mkdir()
        (ticker / "devin_sub.py").touch()
        dispatch = self.root / "devin-dispatch"
        dispatch.mkdir()
        self.write_json(dispatch / "dispatch.config.json", {})
        task = dict(registered=True, result=0, age=210, due=90)
        pool = dict(ok=True, schema="managed-agent-pool.v1", tickerAlive=0, tickerDemand="reconcile",
                    states={"NEEDS_CONFIRM": 190, "DELIVERY_UNKNOWN": 80})

        def probe(receipt=task, **extra):
            calls = []
            def runner(argv, timeout, cwd):
                calls.append(argv[-1])
                return completed(argv, dict(pool, **extra) if argv[-1] == "pool-status" else receipt)
            with patch.object(recovery, "tools_root", return_value=self.root):
                result = recovery.probe_devin_sub_idle(ticker, runner, self.root)
            return result, len(calls)

        self.assertEqual(probe(), ({"status": "healthy", "detail": "reconciliation-scheduled"}, 2))
        for mutation in (dict(registered=False), dict(result=2), dict(due=0), dict(due=301),
                         dict(age=-1), dict(age=361), dict(age=None), dict(result=False)):
            self.assertEqual(probe(dict(task, **mutation))[0]["status"], "down")
        for change in (dict(tickerDemand=None), dict(tickerDemand="live"), dict(schema="future"),
                       dict(states={"PENDING": 1}), dict(states={"RUNNING": 1}), dict(busy=True)):
            self.assertEqual(probe(**change), ({"status": "down", "detail": "busy-no-live-ticker"}, 1))
        self.assertTrue(probe(devin={"accountPaused": True})[0]["deferRecovery"])
        self.assertEqual(probe(tickerAlive=10)[0]["detail"], "pool-status-live")

    def test_memsync_requires_fresh_status_and_successful_scheduled_task(self):
        (self.scripts / "memsync.py").touch()
        memsync = next(spec for spec in recovery.default_specs() if spec.name == "memsync")
        age, last_result, exit_code = 899, 0, 0

        def runner(argv, timeout, cwd):
            if argv[-1] == "status":
                return completed(argv, {"age_sec": age}, exit_code)
            return completed(argv, {"exists": True, "state": "Ready", "lastTaskResult": last_result})

        for age, last_result, exit_code, expected in (
            (899, 0, 0, "healthy"), (900, 0, 0, "healthy"), (901, 0, 0, "down"),
            (50, 2, 0, "down"), (50, 0, 3, "down"),
        ):
            with self.subTest(age=age, last_result=last_result, exit_code=exit_code):
                self.assertEqual(expected, recovery.probe_core(memsync, self.root, runner)["status"])

    def test_recent_preboot_live_state_is_refreshed_through_canonical_launcher(self):
        live_dir = self.root / "live-state"
        live_dir.mkdir()
        live_state = live_dir / "LIVE_STATE.md"
        launcher = live_dir / "Get-LiveState.ps1"
        launcher.touch()
        live_state.touch()
        os.utime(live_state, (BOOT_EPOCH - 5, BOOT_EPOCH - 5))
        livestate = next(spec for spec in recovery.default_specs() if spec.name == "livestate")

        def runner(argv, timeout, cwd):
            self.assertIn(str(launcher), argv)
            self.assertIn("Hidden", argv)
            os.utime(live_state, (NOW.timestamp(), NOW.timestamp()))
            return completed(argv)

        with patch.object(recovery, "tools_root", return_value=self.root):
            receipt = self.run_dag(runner, specs=[livestate])
        row = receipt["services"]["livestate"]
        self.assertEqual("down", row["probeBefore"]["status"])
        self.assertEqual("RECOVERED", row["status"])

    def test_runtime_state_runs_in_locks_ports_before_services_in_both_modes(self):
        (self.scripts / "post_boot_runtime_state.py").touch()
        (self.scripts / "desktop_vibe_recovery.py").touch()
        target = recovery.default_specs()[1]

        for dry_run, mode in ((True, "--dry-run"), (False, "--apply")):
            calls = []

            def runner(argv, timeout, cwd):
                calls.append(argv)
                return completed_runtime_audit(argv, timeout, cwd)

            def probe(spec, context):
                self.assertIn(mode, calls[0])
                return "healthy"

            with self.subTest(mode=mode):
                result = self.run_dag(runner, specs=[target], dry_run=dry_run, probe_hook=probe)
                self.assertEqual(1, len(calls))
                self.assertEqual("DONE", result["stages"][3]["detail"]["runtimeState"]["status"])

    def test_oauth_recovery_uses_hidden_wrapper(self):
        wrapper = self.scripts / "post_boot_oauth_keepalive.ps1"
        wrapper.touch()
        spec = next(spec for spec in recovery.default_specs() if spec.recovery == "oauth-run")
        argv, _, error = recovery.recovery_argv(spec, self.root)
        self.assertIsNone(error)
        self.assertEqual([str(wrapper), "-Run"], argv[-2:])
        self.assertIn("Hidden", argv)

    def test_cold_start_waits_for_http_and_telegram_hold_is_nonblocking(self):
        (self.scripts / "desktop_vibe_recovery.py").touch()
        core, bridge = recovery.default_specs()[1], recovery.default_specs()[-1]
        calls = []

        def runner(argv, timeout, cwd):
            calls.append(argv)
            return completed(argv, {"status": "WAIT"}, code=2)

        with patch.object(recovery, "loopback_http_status", side_effect=[None, 503, 200, 200]) as http, \
             patch.object(recovery, "ports_snapshot", return_value={}), \
             patch.object(recovery, "probe_telegram", return_value={"status": "down"}), \
             patch.object(recovery, "telegram_hold_decision", return_value={"action": "fatal", "reason": "http_429"}):
            result = self.run_dag(runner, specs=[core, bridge], max_wait_sec=2)
        self.assertEqual(1, len(calls))
        self.assertEqual(4, http.call_count)
        self.assertEqual("RECOVERED", result["services"][core.name]["status"])
        self.assertEqual("HOLD_FATAL", result["bridges"][bridge.name]["guardStatus"])
        self.assertEqual("PARTIAL", result["status"])
        with patch.object(recovery, "run_recovery", return_value=result), patch("builtins.print"):
            self.assertEqual(0, recovery.main(["--compact"]))

    def test_readiness_429_stops_polling_and_stays_held_on_next_tick(self):
        (self.scripts / "desktop_vibe_recovery.py").touch()
        core = recovery.default_specs()[1]
        runner = unittest.mock.Mock(side_effect=completed_runtime_audit)
        with patch.object(recovery, "loopback_http_status", side_effect=[None, 429]) as http, \
             patch.object(recovery, "ports_snapshot", return_value={}):
            first = self.run_dag(runner, specs=[core])
            next_tick = self.run_dag(runner, specs=[core], watchdog_tick=True)
        self.assertEqual(2, http.call_count)
        self.assertEqual(1, runner.call_count)
        for result in (first, next_tick):
            self.assertEqual("BLOCKED", result["status"])
            self.assertEqual("HOLD_FATAL", result["services"][core.name]["guardStatus"])

    def test_missing_critical_readiness_at_deadline_still_blocks(self):
        (self.scripts / "desktop_vibe_recovery.py").touch()
        core = recovery.default_specs()[1]
        with patch.object(recovery, "loopback_http_status", return_value=503), \
             patch.object(recovery, "ports_snapshot", return_value={}), patch.object(recovery, "sleep") as sleep:
            result = self.run_dag(completed_runtime_audit, specs=[core], max_wait_sec=0)
        sleep.assert_not_called()
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual("readiness-deadline-exceeded", result["services"][core.name]["reason"])

    def test_fatal_launcher_reasons_ignore_incidental_digits(self):
        self.assertEqual("429", recovery.fatal_reason_from_text('"reason":"http-access-boundary-429"'))
        self.assertEqual("403", recovery.fatal_reason_from_text('"statusCode":403'))
        for code in (401, 403, 429):
            self.assertEqual(str(code), recovery.fatal_reason_from_text('{"status":"OLLAMA_BLOCKED","httpStatus":%d}' % code))
        self.assertIsNone(recovery.fatal_reason_from_text('"finishedAt":"01:23:45.429000Z"'))

    def test_rule_breaker_ollama_401_403_429_latches_fatal_without_retry(self):
        (self.scripts / "post_boot_rule_breaker.ps1").write_text("# stub", encoding="utf-8")
        self.write_json(self.dropins / "rule-breaker.json", {
            "schema": "post-boot-startup-dropin/v1",
            "id": "rule-breaker",
            "enabled": True,
            "tier": "tier2_high",
            "ports": [18290, 11437, 11438],
            "command": ["scripts/post_boot_rule_breaker.ps1", "-Headless", "-Json"],
            "healthUrl": "http://127.0.0.1:18290/health",
        })
        spec = recovery.load_manifest_dropins(self.root)[0]
        for idx, code in enumerate((401, 403, 429)):
            with self.subTest(http_status=code):
                launcher_calls = []

                def runner(argv, timeout, cwd, code=code, calls=launcher_calls):
                    calls.append(argv)
                    return subprocess.CompletedProcess(
                        argv, 1,
                        stdout=json.dumps({"status": "OLLAMA_BLOCKED", "httpStatus": code}),
                        stderr="",
                    )

                with patch.object(recovery, "probe_spec", return_value={"status": "down", "detail": "down"}), \
                     patch.object(recovery, "ports_snapshot", return_value={}):
                    first = recovery.run_recovery(
                        root=self.root, state_dir=self.root / f"state-{code}-{idx}", runner=runner,
                        boot_probe=lambda: BOOT_ID, clock=lambda: NOW,
                        network_probe=lambda: {"status": "up"}, auth_probe=lambda: {"status": "healthy"},
                        specs=[spec], max_wait_sec=0,
                    )
                    next_tick = recovery.run_recovery(
                        root=self.root, state_dir=self.root / f"state-{code}-{idx}", runner=runner,
                        boot_probe=lambda: BOOT_ID, clock=lambda: NOW,
                        network_probe=lambda: {"status": "up"}, auth_probe=lambda: {"status": "healthy"},
                        specs=[spec], watchdog_tick=True, max_wait_sec=0,
                    )
                self.assertEqual(1, len(launcher_calls))
                self.assertEqual("HOLD_FATAL", first["services"][spec.name]["guardStatus"])
                self.assertEqual(str(code), first["services"][spec.name]["reason"])
                self.assertEqual("HOLD_FATAL", next_tick["services"][spec.name]["guardStatus"])
                self.assertEqual("fatal-hold", next_tick["services"][spec.name]["action"])


def completed_runtime_audit(argv, timeout, cwd):
    return completed(argv, {"status": "OK", "summary": {}})


if __name__ == "__main__":
    unittest.main()
