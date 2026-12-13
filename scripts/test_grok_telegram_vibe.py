#!/usr/bin/env python3
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scripts.grok_telegram_vibe as gtv


def ready_routes():
    return {
        "ready": True,
        "routes": {
            "/health": {"readiness": "ready"},
            "/runs/local-analysis": {"readiness": "ready"},
            "/runs/telegram-chat": {"readiness": "ready"},
        },
    }


def status_snapshot():
    return {
        "run_file": {"pid": 101, "mode": "live"},
        "bridge_processes": [{"pid": 101, "name": "python.exe"}],
        "permission_config": True,
        "inspect": {},
        "heartbeat": {
            "present": True,
            "status": "ok",
            "reasons": [],
            "warnings": [],
            "pid_matches_run_file": True,
        },
        "journal_health": {
            "orphaned": {"RECEIVED": 0, "SEND_STARTED": 0},
            "orphaned_total": 0,
            "malformed_lines": 0,
            "invalid_records": 0,
            "read_error": None,
        },
        "poller": {"status": "ok", "reasons": []},
        "route_readiness": ready_routes(),
    }


def diagnostics_snapshot():
    return {
        "heartbeat": {"status": "ok", "fresh": True},
        "journal_health": {"redacted": True, "orphaned": {"RECEIVED": 0, "SEND_STARTED": 0}},
        "poller": {"single_poller": True, "status": "ok"},
        "route_readiness": ready_routes(),
    }


class TestGrokTelegramVibe(unittest.TestCase):
    def test_check_status(self):
        snapshot = status_snapshot()
        with tempfile.TemporaryDirectory() as td:
            run_file = Path(td) / "run" / "bridge-instance.json"
            with patch.object(gtv, "status", return_value=snapshot), \
                 patch.object(gtv, "RUN_FILE", run_file):
                result = gtv.check_status()

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["degraded_reasons"], [])
        self.assertEqual(result["classification"]["components"]["route_readiness"], "ready")

    def test_status_includes_diagnostic_fields(self):
        diagnostics = diagnostics_snapshot()
        with patch.object(gtv, "_read_run_file", return_value={"pid": 101, "mode": "live"}), \
             patch.object(gtv, "_find_bridge_pids", return_value=[{"pid": 101}]), \
             patch.object(gtv, "inspect_work_dir", return_value={"projectTrusted": True}), \
             patch.object(gtv, "PERMISSION_CONFIG", Path(__file__)), \
             patch.object(gtv, "operational_diagnostics", return_value=diagnostics):
            result = gtv.status()

        for key in ("heartbeat", "journal_health", "poller", "route_readiness"):
            self.assertIn(key, result)
        self.assertTrue(result["journal_health"]["redacted"])
        self.assertIn("/runs/telegram-chat", result["route_readiness"]["routes"])

    def test_verify_json_includes_diagnostic_fields(self):
        diagnostics = diagnostics_snapshot()
        stdout = io.StringIO()
        with patch.object(sys, "argv", ["grok_telegram_vibe.py", "verify"]), \
             patch.object(sys, "stdout", stdout), \
             patch.object(gtv, "inspect_work_dir", return_value={"projectTrusted": True}), \
             patch.object(gtv, "PERMISSION_CONFIG", Path(__file__)), \
             patch.object(gtv, "operational_diagnostics", return_value=diagnostics):
            code = gtv.main()

        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        for key in ("heartbeat", "journal_health", "poller", "route_readiness"):
            self.assertIn(key, payload)
        self.assertTrue(payload["journal_health"]["redacted"])
        self.assertIn("/runs/local-analysis", payload["route_readiness"]["routes"])

    def test_journal_health_counts_orphans_without_ids_or_text(self):
        rows = [
            {"update_id": 77000101, "state": "RECEIVED", "user_id": 880000001,
             "chat_id": 890000001, "text": "private-text-marker"},
            {"update_id": 77000101, "state": "SEND_STARTED", "user_id": 880000001,
             "chat_id": 890000001, "text": "private-text-marker"},
            {"update_id": 77000102, "state": "RECEIVED", "user_id": 880000002,
             "chat_id": 890000002},
            {"update_id": 77000103, "state": "RECEIVED", "user_id": 880000003,
             "chat_id": 890000003},
            {"update_id": 77000103, "state": "SENT", "user_id": 880000003,
             "chat_id": 890000003},
            {"run_id": "rb-local-private-marker", "update_id": 77000104,
             "user_id": 880000004, "chat_id": 890000004, "state": "RB_PENDING"},
        ]
        with tempfile.TemporaryDirectory() as td:
            journal = Path(td) / "bridge-journal.jsonl"
            lines = [json.dumps(row) for row in rows]
            lines.extend(['{"not":"a decision"}', '{broken-json'])
            journal.write_text("\n".join(lines) + "\n", encoding="utf-8")
            result = gtv.journal_health(journal)

        self.assertEqual(result["orphaned"], {"RECEIVED": 1, "SEND_STARTED": 1})
        self.assertEqual(result["orphaned_total"], 2)
        self.assertEqual(result["transition_counts"]["RECEIVED"], 3)
        self.assertEqual(result["malformed_lines"], 1)
        self.assertEqual(result["invalid_records"], 1)
        payload = json.dumps(result)
        for marker in ("77000101", "880000001", "890000001", "private-text-marker",
                       "rb-local-private-marker", '"user_id"', '"chat_id"', '"text"',
                       '"run_id"', '"update_id"'):
            self.assertNotIn(marker, payload)

    def test_heartbeat_health_reports_freshness_and_hides_nonce(self):
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        nonce = "a" * 32
        with tempfile.TemporaryDirectory() as td:
            heartbeat = Path(td) / "bridge-heartbeat.json"
            heartbeat.write_text(json.dumps({
                "pid": 4321,
                "nonce": nonce,
                "utc": (now - timedelta(seconds=30)).isoformat(),
                "last_poll_ok_utc": (now - timedelta(seconds=30)).isoformat(),
                "consecutive_errors": 0,
                "state": "polling",
            }), encoding="utf-8")
            with patch.object(gtv, "HEARTBEAT_FILE", heartbeat):
                fresh = gtv.heartbeat_health({"pid": 4321}, now)
                heartbeat.write_text(json.dumps({
                    "pid": 4321,
                    "nonce": nonce,
                    "utc": (now - timedelta(seconds=300)).isoformat(),
                    "last_poll_ok_utc": (now - timedelta(seconds=300)).isoformat(),
                    "consecutive_errors": 0,
                    "state": "polling",
                }), encoding="utf-8")
                stale = gtv.heartbeat_health({"pid": 4321}, now)

        self.assertEqual(fresh["status"], "ok")
        self.assertTrue(fresh["fresh"])
        self.assertTrue(fresh["pid_matches_run_file"])
        self.assertNotIn(nonce, json.dumps(fresh))
        self.assertEqual(stale["status"], "degraded")
        self.assertIn("heartbeat_stale", stale["reasons"])

    def test_poller_health_single_and_multiple_pollers(self):
        single = gtv.poller_health([{"pid": 101, "name": "python.exe"}], {"pid": 101})
        multiple = gtv.poller_health([
            {"pid": 101, "name": "python.exe"},
            {"pid": 202, "name": "python.exe"},
        ], {"pid": 101})

        self.assertTrue(single["single_poller"])
        self.assertTrue(single["owned_single_poller"])
        self.assertEqual(single["status"], "ok")
        self.assertFalse(multiple["single_poller"])
        self.assertEqual(multiple["status"], "degraded")
        self.assertIn("multiple_bridge_pollers", multiple["reasons"])

    def test_route_readiness_uses_side_effect_free_validation_probe(self):
        seen = {}

        def prober(path, *, method, body, headers):
            seen[path] = {"method": method, "body": body, "headers": headers}
            if path == "/health":
                return {"http_status": 200, "invalid_json": False, "transport_error": None,
                        "body": {"ok": True, "ready": True, "positiveReady": True, "neutralReady": True}}
            return {"http_status": 400, "body": {"message": "bad request"},
                    "invalid_json": False, "transport_error": None}

        result = gtv.rule_breaker_route_readiness(prober)

        self.assertTrue(result["ready"])
        self.assertEqual(seen["/runs/local-analysis"]["body"], {})
        self.assertEqual(seen["/runs/telegram-chat"]["body"], {})
        self.assertRegex(seen["/runs/telegram-chat"]["headers"]["x-rb-cancel-capability"], r"^[0-9a-f]{64}$")
        for path in ("/health", "/runs/local-analysis", "/runs/telegram-chat"):
            self.assertEqual(result["routes"][path]["readiness"], "ready")
        self.assertNotIn("0" * 64, json.dumps(result))

    def test_route_readiness_reports_missing_telegram_route(self):
        def prober(path, *, method, body, headers):
            if path == "/health":
                return {"http_status": 200, "invalid_json": False, "transport_error": None,
                        "body": {"ok": True, "ready": True, "positiveReady": True, "neutralReady": True}}
            if path == "/runs/telegram-chat":
                return {"http_status": 404, "body": None, "invalid_json": False, "transport_error": None}
            return {"http_status": 400, "body": {}, "invalid_json": False, "transport_error": None}

        result = gtv.rule_breaker_route_readiness(prober)

        self.assertFalse(result["ready"])
        route = result["routes"]["/runs/telegram-chat"]
        self.assertEqual(route["readiness"], "not_found")
        self.assertFalse(route["route_present"])

    def test_classification_separates_route_blockers_from_journal_warnings(self):
        snapshot = status_snapshot()
        snapshot["route_readiness"] = ready_routes()
        snapshot["route_readiness"]["ready"] = False
        snapshot["route_readiness"]["routes"]["/runs/telegram-chat"] = {"readiness": "not_found"}
        snapshot["journal_health"]["orphaned"] = {"RECEIVED": 2, "SEND_STARTED": 1}
        snapshot["journal_health"]["orphaned_total"] = 3

        classification = gtv._classification(snapshot, bridge_ok=True, hold=False)

        self.assertEqual(classification["status"], "degraded")
        self.assertIn("rule_breaker_route_not_ready:/runs/telegram-chat:not_found",
                      classification["degraded_reasons"])
        self.assertIn("orphaned_journal_states:RECEIVED=2,SEND_STARTED=1",
                      classification["warnings"])
        self.assertFalse(any("orphaned_journal" in reason
                             for reason in classification["degraded_reasons"]))

    def test_status_action_prints_degraded_classification(self):
        report = status_snapshot()
        report.update({
            "status": "degraded",
            "degraded_reasons": ["rule_breaker_route_not_ready:/runs/telegram-chat:not_found"],
            "warnings": [],
            "classification": {"status": "degraded"},
        })
        stdout = io.StringIO()
        with patch.object(sys, "argv", ["grok_telegram_vibe.py", "status"]), \
             patch.object(sys, "stdout", stdout), \
             patch.object(gtv, "check_status", return_value=report):
            code = gtv.main()

        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["status"], "degraded")
        self.assertIn("rule_breaker_route_not_ready:/runs/telegram-chat:not_found",
                      payload["degraded_reasons"])
        self.assertIn("classification", payload)

    def test_stop_leaves_unverified_process_to_managed_launcher(self):
        processes = [{"pid": 19420, "name": "python.exe"}]
        with patch.object(gtv, "_find_bridge_pids", return_value=processes), \
             patch.object(gtv, "_run_ps", return_value={"exit": 1}) as launcher, \
             patch.object(gtv.subprocess, "run") as direct, \
             patch.object(gtv.time, "sleep"):
            result = gtv.stop_bridge()

        launcher.assert_called_once_with(gtv.STOP_PS1, [])
        direct.assert_not_called()
        self.assertEqual(result["orphans_killed"], [])
        self.assertEqual(result["remaining"], [19420])

    def test_restart_does_not_launch_after_stop_refusal(self):
        stop = {"launcher_stop": {"exit": 1}, "remaining": [19420]}
        with patch.object(gtv, "stop_bridge", return_value=stop), \
             patch.object(gtv, "start_bridge", return_value={"exit": 0, "stdout": ""}) as launch, \
             patch.object(gtv, "_read_run_file", return_value={"pid": 19420}), \
             patch.object(gtv.subprocess, "run") as command:
            command.return_value.stdout = "alive"
            result = gtv.restart_bridge("mock")

        launch.assert_not_called()
        self.assertEqual(result["start_exit"], None)
        self.assertEqual(result["owned_instance"], None)

    def test_autolearn_report_health_defaults_off_and_reads_persisted_flag(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "autolearn-monitor-settings.json"
            missing = gtv.autolearn_report_health(cfg)
            self.assertFalse(missing["settings_present"])
            self.assertFalse(missing["periodic_report_enabled"])
            self.assertEqual(missing["default_periodic_report"], "off")
            self.assertEqual(missing["dot_risk_owner"], "agy_dot_risk_guard")

            cfg.write_text(json.dumps({"enabled": True, "periodicReportEnabled": False}), encoding="utf-8")
            disabled = gtv.autolearn_report_health(cfg)
            self.assertTrue(disabled["settings_present"])
            self.assertFalse(disabled["periodic_report_enabled"])

            cfg.write_text(json.dumps({"enabled": True, "periodicReportEnabled": True}), encoding="utf-8")
            active = gtv.autolearn_report_health(cfg)
            self.assertTrue(active["periodic_report_enabled"])


if __name__ == "__main__":
    unittest.main()
