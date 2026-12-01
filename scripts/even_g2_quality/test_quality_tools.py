"""Exercise S5 with synthetic credentials, stub HTTP, and fake SOL run artifacts.

Usage: python -B -m unittest discover -s scripts/even_g2_quality -p test_quality_tools.py -v
No application JVM or model process is started.
"""

import base64
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.even_g2_quality import judge
from scripts.even_g2_quality import run_harness as harness

TEST_TOKEN = "awxe_" + "a" * 43


@contextmanager
def stub_server(statuses, log_path=None):
    """Serve deterministic replies; entries are a status or (status, headers, payload) tuples."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((body, dict(self.headers)))
            entry = statuses[min(len(received) - 1, len(statuses) - 1)]
            status, extra, payload = ((entry + (None,) * (3 - len(entry)))
                                      if isinstance(entry, tuple) else (entry, {}, None))
            if log_path:
                with log_path.open("a", encoding="utf-8") as log:
                    log.write("[AWX][g2-agent] fallback=none\n")
                    log.write(json.dumps({"event": "OK", "backend": "fake", "sessionHash": "test", "prompt": "excluded"}) + "\n")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Model-Used", "fake-model")
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            if status == 302:
                self.send_header("Location", "http://127.0.0.1:1/token-must-not-go-here")
            self.end_headers()
            self.wfile.write(json.dumps(payload if payload is not None else
                                        {"choices": [{"message": {"content": "테스트 답변입니다."}}]}).encode())

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/api/chat/sync", received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class SeedTests(unittest.TestCase):
    def test_exact_java_snapshot_schema_and_utf8_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test-owner/credentials.json"
            result = harness.seed_token(path, TEST_TOKEN)
            entries = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(result["entryCount"], 1)
            self.assertEqual(len(entries), 1)
            self.assertEqual(set(entries[0]), {"tokenHash", "credentialId", "expiresAt", "scope"})
            expected = base64.urlsafe_b64encode(hashlib.sha256(TEST_TOKEN.encode("utf-8")).digest()).decode().rstrip("=")
            self.assertEqual(entries[0]["tokenHash"], expected)
            self.assertEqual(entries[0]["scope"], "POST /api/chat/sync")
            self.assertEqual(entries[0]["expiresAt"], 253402300799000)
            self.assertNotIn(TEST_TOKEN, path.read_text(encoding="utf-8"))

    def test_replacement_backs_up_previous_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            harness.seed_token(path, TEST_TOKEN, "g2c_first")
            old = path.read_bytes()
            harness.seed_token(path, "awxe_" + "b" * 43, "g2c_second")
            self.assertEqual(path.with_name(path.name + ".bak-even3-0645").read_bytes(), old)
            self.assertEqual(json.loads(path.read_text())[0]["credentialId"], "g2c_second")

    def test_invalid_seed_never_creates_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            with self.assertRaises(ValueError):
                harness.seed_token(path, "invalid")
            self.assertFalse(path.exists())

    def test_foreign_temporary_seed_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            temporary = path.with_name("credentials.json.tmp")
            temporary.write_text("owned by another writer", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                harness.seed_token(path, TEST_TOKEN)
            self.assertEqual(temporary.read_text(), "owned by another writer")
            self.assertFalse(path.exists())


class HarnessTests(unittest.TestCase):
    def test_fallback_scenarios_and_invalid_cap(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scenarios.json"
            scenarios, source = harness.load_scenarios(path)
            self.assertEqual((len(scenarios), source), (3, "built-in"))
            path.write_text(json.dumps([{"id": "too-many", "type": "test", "turns": [{"user": "q"}] * 41}]), encoding="utf-8")
            with self.assertRaises(ValueError):
                harness.load_scenarios(path)

    def test_single_message_followups_and_log_evidence(self):
        scenarios = [{"id": "followup", "type": "test", "turns": [{"user": "첫 질문"}, {"user": "그다음은?"}]}]
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "instance.log"
            log.write_text("[AWX][g2-agent] fallback=historical\n", encoding="utf-8")
            with stub_server([200], log) as (url, received), patch.object(harness.time, "sleep") as sleep:
                output = Path(directory) / "run"
                summary = harness.run_scenarios(harness.RunConfig(url, output, "after", (log,), is_stub=True), scenarios, TEST_TOKEN)
            rows = [json.loads(line) for line in (output / "transcripts.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(summary["status"], "COMPLETE")
            self.assertEqual(summary["sent"], 2)
            self.assertTrue(sleep.called)
            self.assertEqual(received[1][0], {"messages": [{"role": "user", "content": "그다음은?"}], "stream": False})
            headers = {k.lower(): v for k, v in received[0][1].items()}
            self.assertEqual(headers["host"], "abandonwareai.kro.kr")
            self.assertEqual(headers["x-forwarded-proto"], "https")
            self.assertEqual(headers["authorization"], "Bearer " + TEST_TOKEN)
            self.assertEqual(rows[0]["model_used"], "fake-model")
            self.assertEqual(rows[0]["fallback"], "none")
            self.assertNotIn("prompt", rows[0]["failover_events"][0])
            self.assertNotIn(TEST_TOKEN, (output / "transcripts.jsonl").read_text(encoding="utf-8"))

    def test_auth_rate_and_redirect_stop_without_retry(self):
        for status in (401, 403, 429, 302):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                with stub_server([status, 200]) as (url, received):
                    scenarios = [{"id": "stop", "type": "test", "turns": [{"user": "q"}, {"user": "q2"}]}]
                    summary = harness.run_scenarios(harness.RunConfig(url, Path(directory) / "run", "after", is_stub=True), scenarios, TEST_TOKEN)
                    self.assertEqual(len(received), 1)
                    self.assertEqual(summary["stop_reason"], f"HTTP_{status}")

    def test_refuse_main_port_and_cap_before_network(self):
        scenarios = [{"id": "test", "type": "test", "turns": [{"user": "q"}]}]
        for config in (harness.RunConfig("http://127.0.0.1:18180/api/chat/sync", Path("unused"), "after"),
                       harness.RunConfig("http://127.0.0.1:18190/api/chat/sync", Path("unused"), "after", max_sends=41),
                       harness.RunConfig("http://127.0.0.1:18190/api/chat/sync", Path("unused"), "after", gap_seconds=1)):
            with self.assertRaises(ValueError):
                harness.run_scenarios(config, scenarios, TEST_TOKEN)

    def test_unobserved_fallback_is_unknown_and_bad_json_ignored(self):
        evidence = harness.parse_evidence('noise\n[awx.g2.failover] {bad\n{"event":"FAIL","prompt":"private","kind":"TIMEOUT"}')
        self.assertIsNone(evidence["fallback"])
        self.assertEqual(evidence["failover_events"], [{"event": "FAIL", "kind": "TIMEOUT"}])

    def test_instance_command_passes_label_and_fixed_baseline_props(self):
        command = harness.instance_command("start", "before")
        self.assertIn("-LiveAuthorized", command)
        self.assertEqual(command[command.index("-Label") + 1], "before")
        self.assertEqual(command[command.index("-Props") + 1],
                         "awx.g2.agent.cli.enabled=false;awx.g2.agent.memory.enabled=false;awx.g2.agent.model=")
        self.assertNotIn(TEST_TOKEN, " ".join(command))
        self.assertNotIn("-Props", harness.instance_command("start", "after"))


class PacingAndStopTests(unittest.TestCase):
    def test_gap_floor_is_6_5_and_configurable_upward(self):
        scenarios = [{"id": "t", "type": "t", "turns": [{"user": "q"}]}]
        with self.assertRaises(ValueError):
            harness.run_scenarios(harness.RunConfig("http://127.0.0.1:18190/api/chat/sync",
                                                    Path("unused"), "after", gap_seconds=6.4),
                                  scenarios, TEST_TOKEN)
        self.assertEqual(harness.RunConfig("http://127.0.0.1:18190/api/chat/sync",
                                           Path("unused"), "after").gap_seconds, 6.5)
        self.assertEqual(harness.RunConfig("http://127.0.0.1:18190/api/chat/sync",
                                           Path("unused"), "after", gap_seconds=9.0).gap_seconds, 9.0)

    def test_gap_sleep_uses_minimum(self):
        scenarios = [{"id": "t", "type": "t", "turns": [{"user": "a"}, {"user": "b"}]}]
        with tempfile.TemporaryDirectory() as directory, \
                stub_server([200]) as (url, _), patch.object(harness.time, "sleep") as sleep:
            harness.run_scenarios(harness.RunConfig(url, Path(directory) / "run", "after", is_stub=True),
                                  scenarios, TEST_TOKEN)
        slept = sleep.call_args.args[0]
        self.assertGreater(slept, 6.0)
        self.assertLessEqual(slept, 6.5)

    def test_first_429_stops_even_with_retry_after_header(self):
        statuses = [(429, {"Retry-After": "2"}), 200]
        with tempfile.TemporaryDirectory() as directory, \
                stub_server(statuses) as (url, received), patch.object(harness.time, "sleep") as sleep:
            summary = harness.run_scenarios(
                harness.RunConfig(url, Path(directory) / "run", "after", is_stub=True),
                [{"id": "t", "type": "t", "turns": [{"user": "q"}]}], TEST_TOKEN)
            rows = [json.loads(line) for line in
                    (Path(directory) / "run" / "transcripts.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(received), 1)
        self.assertEqual(summary["status"], "STOPPED")
        self.assertEqual(summary["stop_reason"], "HTTP_429")
        self.assertEqual(summary["http_sends"], 1)
        self.assertEqual(rows[0]["http_status"], 429)
        self.assertFalse(rows[0]["retried"])
        sleep.assert_not_called()

    def test_429_hint_over_20_seconds_or_absent_stops(self):
        for headers in ({}, {"Retry-After": "21"}):
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as directory:
                with stub_server([(429, headers), 200]) as (url, received):
                    summary = harness.run_scenarios(
                        harness.RunConfig(url, Path(directory) / "run", "after", is_stub=True),
                        [{"id": "t", "type": "t", "turns": [{"user": "q"}, {"user": "q2"}]}], TEST_TOKEN)
                self.assertEqual(len(received), 1)
                self.assertEqual(summary["stop_reason"], "HTTP_429")

    def test_first_429_stops_even_with_json_retry_hint(self):
        statuses = [(429, {}, {"error": {"retryAfterSeconds": 3}}), 200]
        with tempfile.TemporaryDirectory() as directory, \
                stub_server(statuses) as (url, received), patch.object(harness.time, "sleep") as sleep:
            summary = harness.run_scenarios(
                harness.RunConfig(url, Path(directory) / "run", "after", is_stub=True),
                [{"id": "t", "type": "t", "turns": [{"user": "q"}, {"user": "q2"}]}], TEST_TOKEN)
        self.assertEqual(len(received), 1)
        self.assertEqual(summary["http_sends"], 1)
        self.assertEqual(summary["stop_reason"], "HTTP_429")
        sleep.assert_not_called()

    def test_401_and_403_never_retried(self):
        for status in (401, 403):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                with stub_server([(status, {"Retry-After": "1"}), 200]) as (url, received):
                    summary = harness.run_scenarios(
                        harness.RunConfig(url, Path(directory) / "run", "after", is_stub=True),
                        [{"id": "t", "type": "t", "turns": [{"user": "q"}]}], TEST_TOKEN)
                self.assertEqual(len(received), 1)
                self.assertEqual(summary["stop_reason"], f"HTTP_{status}")

    def test_instance_command_no_reseed_flag(self):
        command = harness.instance_command("start", "after", no_reseed=True)
        self.assertIn("-NoReseed", command)
        self.assertNotIn("-NoReseed", harness.instance_command("start", "after"))
        self.assertNotIn("-NoReseed", harness.instance_command("stop", "after", no_reseed=True))


class LatencySplitTests(unittest.TestCase):
    def test_latency_stats_useful_only(self):
        rows = [{"http_status": 200, "error": None, "canned_delay": False, "latency_ms": 100},
                {"http_status": 200, "error": None, "canned_delay": True, "latency_ms": 50},
                {"http_status": 200, "error": None, "canned_delay": False, "latency_ms": 300},
                {"http_status": 429, "error": "HTTP_ERROR", "canned_delay": False, "latency_ms": 10}]
        stats = harness.latency_stats(rows)
        self.assertEqual((stats["useful_count"], stats["p50_ms"], stats["p95_ms"]), (2, 100, 300))
        self.assertEqual((stats["canned_delay_count"], stats["canned_delay_p50_ms"]), (1, 50))

    def test_canned_phrase_and_delay_marker_detected(self):
        canned = "답변이 지연되고 있어요. 잠시 후 다시 질문해 주세요."
        self.assertTrue(harness.is_canned_delay("앞뒤 " + canned + " 텍스트", None))
        self.assertTrue(harness.is_canned_delay("normal answer", "delay"))
        self.assertFalse(harness.is_canned_delay("normal answer", "none"))
        self.assertFalse(harness.is_canned_delay("normal answer", None))

    def test_canned_rows_split_in_summary(self):
        canned = "답변이 지연되고 있어요. 잠시 후 다시 질문해 주세요."
        statuses = [200, (200, {}, {"choices": [{"message": {"content": canned}}]}), 200]
        with tempfile.TemporaryDirectory() as directory, \
                stub_server(statuses) as (url, _), patch.object(harness.time, "sleep"):
            summary = harness.run_scenarios(
                harness.RunConfig(url, Path(directory) / "run", "after", is_stub=True),
                [{"id": "t", "type": "t", "turns": [{"user": "a"}, {"user": "b"}, {"user": "c"}]}],
                TEST_TOKEN)
            rows = [json.loads(line) for line in
                    (Path(directory) / "run" / "transcripts.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(summary["status"], "COMPLETE")
        self.assertEqual(summary["canned_delay"], 1)
        self.assertEqual(summary["useful_answers"], 2)
        self.assertTrue(rows[1]["canned_delay"])
        self.assertFalse(rows[0]["canned_delay"])


class EvidenceCorrelationTests(unittest.TestCase):
    def test_credential_session_hash_matches_jvm_double_hash(self):
        self.assertEqual(harness.credential_session_hash("g2c_test_cred"),
                         "b66817c6cec3629ca839182268104f44d8089c77919d0d58a7c94cd64cc14d50")
        self.assertIsNone(harness.credential_session_hash(""))

    def test_read_credential_id_only_from_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            path.write_text(json.dumps([{"tokenHash": "x", "credentialId": "g2c_even3_quality",
                                         "expiresAt": 1, "scope": "s"}]), encoding="utf-8")
            self.assertEqual(harness.read_credential_id(path), "g2c_even3_quality")
            self.assertIsNone(harness.read_credential_id(Path(directory) / "missing.json"))

    def test_parse_evidence_filters_to_run_session(self):
        target = harness.credential_session_hash("g2c_even3_quality")
        other = "0" * 64
        lines = "\n".join(json.dumps(event) for event in [
            {"event": "PROBE", "backend": "codex", "sessionHash": other},
            {"event": "ATTEMPT", "backend": "codex", "sessionHash": target},
            {"event": "FAIL", "backend": "codex", "sessionHash": target, "kind": "TIMEOUT"},
            {"event": "FALLBACK", "backend": "api", "sessionHash": target},
            {"event": "OK", "backend": "agy", "sessionHash": other},
        ])
        evidence = harness.parse_evidence(lines, target)
        self.assertEqual([event["event"] for event in evidence["failover_events"]],
                         ["ATTEMPT", "FAIL", "FALLBACK"])
        self.assertEqual(evidence["final_backend"], "api")
        self.assertEqual(evidence["fallback_reason"], "TIMEOUT")
        self.assertEqual(evidence["correlation"], "sessionHash+time-window")

    def test_parse_evidence_without_hash_stays_time_window(self):
        evidence = harness.parse_evidence('{"event":"OK","backend":"api","sessionHash":"x"}')
        self.assertEqual(len(evidence["failover_events"]), 1)
        self.assertIn("time-window-only", evidence["correlation"])


@unittest.skipUnless(os.name == "nt", "PowerShell 5.1 launcher plan runs on Windows")
class LauncherPlanTests(unittest.TestCase):
    def test_before_plan_deduplicates_properties_and_uses_memory(self):
        command = harness.instance_command("plan", "before") + [
            "-Props", "awx.g2.agent.cli.enabled=true;awx.g2.agent.model=example"]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(process.returncode, 0)
        plan = json.loads(process.stdout)
        self.assertEqual(plan["ports"], [18190, 18191, 18192])
        self.assertTrue(plan["isolatedMemory"])
        self.assertEqual(plan["props"], ["--awx.g2.agent.cli.enabled=false", "--awx.g2.agent.model=",
                                         "--awx.g2.agent.memory.enabled=false"])

    def test_plan_refuses_reserved_port_override(self):
        command = harness.instance_command("plan", "after") + ["-Props", "server.port=18180"]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(process.returncode, 2)
        self.assertEqual(json.loads(process.stdout)["reason"], "test-agent-property-refused")

    def test_no_reseed_prepare_fails_without_credentials(self):
        command = harness.instance_command("prepare", "after") + [
            "-NoReseed", "-CredentialsPath", "var/g2-owner-test/e08-missing.json"]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(process.returncode, 2)
        self.assertEqual(json.loads(process.stdout)["reason"], "test-credentials-missing")

    def test_no_reseed_prepare_reuses_existing_file(self):
        command = harness.instance_command("prepare", "after") + [
            "-NoReseed", "-CredentialsPath", "scripts/even_g2_quality/scenarios.json"]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(process.returncode, 0)
        plan = json.loads(process.stdout)
        self.assertEqual(plan["status"], "REUSED")
        self.assertEqual(plan["credentialsFile"], "scripts/even_g2_quality/scenarios.json")


class JudgeTests(unittest.TestCase):
    @staticmethod
    def scores(score=4):
        return {axis: {"score": score, "reason": "Brief reason."} for axis in judge.AXES}

    def test_parse_scores_and_reject_invalid_or_duplicate_json(self):
        valid = self.scores()
        self.assertEqual(judge.parse_scores("RESULT: PASS\n```json\n" + json.dumps(valid) + "\n```"), valid)
        self.assertEqual(judge.parse_scores(json.dumps({"turns": [{"i": 1, "n": 4}], "overall": valid, "verdict": "PASS"})), valid)
        for score in (0, 6, True, 4.0):
            with self.assertRaises(ValueError):
                judge.parse_scores(json.dumps(self.scores(score)))
        with self.assertRaises(ValueError):
            judge.parse_scores(json.dumps(valid) + json.dumps(valid))

    def test_aggregation_keeps_unscored_and_unknown_separate(self):
        judgments = [{"label": "before", "status": "PASS", "scores": self.scores(2)},
                     {"label": "after", "status": "PASS", "scores": self.scores(4)},
                     {"label": "after", "status": "NOT_RUN"}]
        rows = [{"label": "before", "scenario_id": "a", "turn": 1, "answer": "a", "fallback": "unconfirmed"},
                {"label": "after", "scenario_id": "a", "turn": 1, "answer": "b\nc", "fallback": None}]
        summary = judge.aggregate(judgments, judge.metric_records(rows))
        self.assertEqual(summary["labels"]["after"]["scores"]["continuity"], 4)
        self.assertEqual(summary["labels"]["after"]["unscored"], 1)
        self.assertIsNone(summary["labels"]["after"]["fallback_rate"])
        self.assertEqual(summary["labels"]["before"]["fallback_rate"], 1)
        self.assertIn("| continuity | 2 | 4 |", judge.markdown_table(summary))
        self.assertEqual(summary["score_status"], "PARTIAL")

    def test_metrics_extension_and_repetition(self):
        row = {"label": "after", "scenario_id": "a", "turn": 1, "answer": "a b c a b c", "fallback": "none"}
        module = SimpleNamespace(compute_metrics=lambda text: {"characters": len(text)})
        record = judge.metric_records([row], module)[0]
        self.assertEqual(record["extension_status"], "PASS")
        self.assertGreater(record["repetition"], 0)
        self.assertFalse(record["fallback_flag"])

    def test_delivered_d17_metrics_contract_and_scenario_history(self):
        rows = [{"label": "after", "scenario_id": scenario, "turn": number, "user": "q",
                 "answer": answer, "fallback": "none", "expect_keywords": ["answer"]}
                for scenario, number, answer in (("a", 1, "answer"), ("a", 2, "next"), ("b", 1, "different"))]
        compute = SimpleNamespace(score_turn=lambda previous, question, answer, meta: {"previous": previous, "meta": meta})
        records = judge.metric_records(rows, compute)
        self.assertEqual(records[1]["extension_metrics"]["previous"], ["answer"])
        self.assertEqual(records[2]["extension_metrics"]["previous"], [])
        self.assertEqual(records[0]["extension_metrics"]["meta"]["expect_keywords"], ["answer"])

    def test_fake_dispatch_completion_and_model_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            (run / "exit_code.txt").write_text("0", encoding="utf-8")
            (run / "last_message.md").write_text(json.dumps(self.scores()), encoding="utf-8")
            (run / "meta.json").write_text(json.dumps({"model": "gpt-6.2-sol"}), encoding="utf-8")
            (run / "codex_args.json").write_text(json.dumps(["exec", "-m", "gpt-6.2-sol"]), encoding="utf-8")
            self.assertEqual(judge.poll_result(run, 1)["status"], "PASS")
            (run / "meta.json").write_text(json.dumps({
                "model": "gpt-6.2-sol",
                "modelCheck": {"state": "ALERT", "actual": "gpt-6.1-sol"},
            }), encoding="utf-8")
            self.assertEqual(judge.poll_result(run, 1)["reason"], "judge model mismatch")
            (run / "meta.json").write_text(json.dumps({"model": "other"}), encoding="utf-8")
            self.assertEqual(judge.poll_result(run, 1)["reason"], "judge model mismatch")
            (run / "exit_code.txt").write_text("1", encoding="utf-8")
            self.assertEqual(judge.poll_result(run, 1)["status"], "FAIL")

    def test_missing_completion_is_not_run(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(judge.poll_result(Path(directory), 0)["status"], "NOT_RUN")

    def test_one_sided_scores_cannot_complete_before_after_comparison(self):
        summary = judge.aggregate([{"label": "after", "scenario_id": "a", "status": "PASS", "scores": self.scores()}], [])
        self.assertEqual(summary["score_status"], "PARTIAL")
        self.assertEqual(summary["paired_scenarios"], 0)

    def test_complete_paired_aggregation(self):
        judgments = [{"label": label, "scenario_id": "a", "status": "PASS", "scores": self.scores()}
                     for label in ("before", "after")]
        summary = judge.aggregate(judgments, [])
        self.assertEqual(summary["score_status"], "PASS")
        self.assertEqual(summary["paired_scenarios"], 1)

    def test_main_prepares_briefs_without_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            transcripts = base / "transcripts.jsonl"
            rows = [{"label": label, "scenario_id": "a", "turn": 1, "user": "hello", "answer": "hi",
                     "http_status": 200, "fallback": None} for label in ("before", "after")]
            transcripts.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
            with patch.object(judge, "dispatch_judge") as dispatch, patch.object(judge, "_load_metrics", return_value=None):
                with patch("builtins.print"):
                    result = judge.main(["--transcripts", str(transcripts), "--output", str(base / "judge")])
            dispatch.assert_not_called()
            self.assertEqual(result, 1)
            summary = json.loads((base / "judge/comparison.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["score_status"], "PARTIAL")
            self.assertIsNone(summary["labels"]["before"]["scores"]["naturalness"])
            self.assertEqual(len(list((base / "judge").glob("judge-*.md"))), 2)

    def test_dispatch_contract_with_fake_process_and_fake_run_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "var/grokbot-codex-runs/fake-run"
            fake = SimpleNamespace(returncode=0, stdout=json.dumps({"runDir": str(run)}))
            with patch.object(judge, "ROOT", root), patch.object(judge.subprocess, "run", return_value=fake) as spawn:
                with patch.object(judge, "poll_result", return_value={"status": "PASS", "scores": self.scores()}) as poll:
                    result = judge.dispatch_judge(root / "brief.md", 1)
            self.assertEqual(result["status"], "PASS")
            command = spawn.call_args.args[0]
            self.assertEqual(command[command.index("-Model") + 1], "gpt-6.2-sol")
            self.assertEqual(command[command.index("-Effort") + 1], "high")
            self.assertEqual(command[command.index("-Sandbox") + 1], "read-only")
            poll.assert_called_once_with(run, 1)

    def test_brief_contains_whole_conversation_and_read_only_contract(self):
        rows = [{"turn": 1, "user": "one", "answer": "answer", "http_status": 200},
                {"turn": 2, "user": "follow up", "answer": "continued", "http_status": 200}]
        brief = judge.build_brief(rows, judge.FALLBACK_RUBRIC)
        self.assertIn("READ-ONLY", brief)
        self.assertIn("SCOPE: Score only the supplied synthetic quality transcript.", brief)
        self.assertIn('"user": "follow up"', brief)
        self.assertIn("EFFORT: high", brief)


@unittest.skipUnless(os.name == "nt", "DACL seed protection is Windows-only")
class SeedProtectionTests(unittest.TestCase):
    """A failed protection writer must never install a permissive snapshot."""

    def test_seed_protects_temporary_file_before_install(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            calls = []

            def fake_run(command, **kwargs):
                calls.append(list(command))
                self.assertFalse(path.exists())
                self.assertTrue(path.with_name("credentials.json.tmp").exists())
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch.object(harness.subprocess, "run", side_effect=fake_run):
                result = harness.seed_token(path, TEST_TOKEN)
            self.assertEqual(result["entryCount"], 1)
            temporary = str(path.with_name("credentials.json.tmp"))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][-2:], ["-Path", temporary])
            self.assertTrue(calls[0][-3].endswith("protect_seed.ps1"))

    def test_acl_writer_failure_fails_seed_with_fixed_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"

            def fake_run(command, **kwargs):
                return SimpleNamespace(returncode=1, stdout="", stderr="denied")

            with patch.object(harness.subprocess, "run", side_effect=fake_run):
                with self.assertRaises(ValueError) as ctx:
                    harness.seed_token(path, TEST_TOKEN)
            self.assertEqual(str(ctx.exception), "credential protection failed")
            self.assertFalse(path.exists())
            self.assertFalse(path.with_name("credentials.json.tmp").exists())

    def test_acl_writer_timeout_fails_seed_with_fixed_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            with patch.object(harness.subprocess, "run",
                              side_effect=subprocess.TimeoutExpired("powershell.exe", 15)):
                with self.assertRaises(ValueError) as ctx:
                    harness.seed_token(path, TEST_TOKEN)
            self.assertEqual(str(ctx.exception), "credential protection failed")
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
