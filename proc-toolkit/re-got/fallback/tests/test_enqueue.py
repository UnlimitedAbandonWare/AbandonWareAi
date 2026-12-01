"""Synthetic fallback acceptance checks; never inspect or launch live agents."""

import contextlib
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


MODULE_PATH = Path(__file__).resolve().parents[1] / "enqueue.py"
SPEC = importlib.util.spec_from_file_location("re_got_fallback_enqueue", MODULE_PATH)
enqueue = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(enqueue)
EXTERNAL_LINTER = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\brief_lint.py")


class EnqueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".test-", dir=MODULE_PATH.parent)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.verdict = self.root / "verdict.json"
        self.graph = self.root / "graph.json"
        self.queue = self.root / "queue.md"
        self.outbox = self.root / "outbox"
        self.dispatch = self.root / "dispatch"
        self.dispatch.mkdir()
        dispatcher = patch.object(enqueue, "DISPATCH_DIR", self.dispatch, create=True)
        dispatcher.start()
        self.addCleanup(dispatcher.stop)
        self.write_json(self.verdict, {
            "verdict": "PROMOTE", "score": 0.9, "primary_class": "crash",
            "reasons": ["Probe implicates a process"],
            "next": {"executor": "devin-fanout", "why": "Independent analysis"},
        })
        suspects = [
            {"pid": 100 + i, "port": 18180 + i, "name": "fixture.exe",
             "score": 0.9, "reason": "Synthetic crashed holder"}
            for i in range(6)
        ]
        self.write_json(self.graph, {
            "run_id": "fixture", "attempt": 0, "classes": ["crash"],
            "nodes": [{"id": "probe:deadpid", "kind": "probe",
                       "error_class": "crash", "suspects": suspects,
                       "evidence": ["Fixture process absent from snapshot"]}],
            "edges": [],
            "rag_hits": [{"path": "proc-toolkit/scores/SCOREBOARD.md", "line": 4}],
        })

    @staticmethod
    def write_json(path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def invoke(self, *extra, live=0):
        argv = ["--verdict", str(self.verdict), "--graph", str(self.graph),
                "--run", "fixture", "--queue", str(self.queue),
                "--outbox", str(self.outbox), *extra]
        output = io.StringIO()
        with patch.object(enqueue, "count_live_devin_roots", return_value=live), \
                contextlib.redirect_stdout(output):
            code = enqueue.main(argv)
        return code, json.loads(output.getvalue())

    def test_dry_run_creates_briefs_and_specs_but_no_queue(self):
        code, result = self.invoke("--assume-no-slot", "--dry-run", "--fanout", "3")
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "dry_run")
        self.assertEqual(len(result["briefs"]), 3)
        self.assertEqual(len(result["specs"]), 3)
        self.assertEqual(result["queued"], 0)
        self.assertFalse(self.queue.exists())
        for brief, spec_path in zip(result["briefs"], result["specs"]):
            self.assertRegex(Path(brief).name, r"^PASTE_DEVIN_re-got-fixture-\d+_\d{8}\.txt$")
            self.assertEqual(enqueue.lint_brief(Path(brief).read_text(encoding="utf-8")), [])
            spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
            self.assertEqual(set(spec), {"id", "runner", "brief_path", "workdir",
                                         "timeout_s", "dry_run", "out_dir", "cap"})
            self.assertEqual(spec["runner"], "devin")
            self.assertTrue(spec["dry_run"])
            self.assertEqual(Path(spec["brief_path"]), Path(brief))

    def test_non_dry_run_appends_exact_n_lines_preserving_original_bytes(self):
        original = b"# Existing queue\r\nUnrelated task\r\n"
        self.queue.write_bytes(original)
        code, result = self.invoke("--assume-no-slot", "--fanout", "3")
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "queued")
        self.assertEqual(result["queued"], 3)
        payload = self.queue.read_bytes()
        self.assertTrue(payload.startswith(original))
        lines = payload[len(original):].decode("utf-8").splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(all("상태: QUEUED #50" in line for line in lines))
        for path, line in zip(result["briefs"], lines):
            self.assertIn(path, line)
            self.assertIn("verify: SOL 6.2 CLI", line)
        self.assertFalse(any(json.loads(Path(p).read_text(encoding="utf-8"))["dry_run"]
                             for p in result["specs"]))

    def test_missing_queue_newline_is_preserved_and_entries_are_separate(self):
        self.queue.write_bytes(b"existing without newline")
        code, result = self.invoke("--assume-no-slot", "--fanout", "2")
        self.assertEqual(code, 0)
        self.assertEqual(result["queued"], 2)
        self.assertEqual(len(self.queue.read_text(encoding="utf-8").splitlines()), 3)

    def test_dry_run_does_not_change_existing_queue(self):
        self.queue.write_bytes(b"unchanged\r\n")
        self.invoke("--assume-no-slot", "--dry-run")
        self.assertEqual(self.queue.read_bytes(), b"unchanged\r\n")

    def test_no_overwrite_across_repeated_calls_or_spec_collision(self):
        _, first = self.invoke("--assume-no-slot", "--dry-run", "--fanout", "2")
        originals = {path: Path(path).read_bytes() for path in first["briefs"] + first["specs"]}
        second_code, second = self.invoke("--assume-no-slot", "--dry-run", "--fanout", "2")
        self.assertEqual(second_code, 0)
        self.assertTrue(all(Path(p).stem.endswith("-2") for p in second["briefs"]))
        for path, before in originals.items():
            self.assertEqual(Path(path).read_bytes(), before)
        third_brief = Path(first["briefs"][0]).with_stem(Path(first["briefs"][0]).stem + "-3")
        third_spec = third_brief.with_suffix(".spec.json")
        third_spec.write_bytes(b"reserved by another writer")
        _, third = self.invoke("--assume-no-slot", "--dry-run")
        self.assertTrue(Path(third["briefs"][0]).stem.endswith("-4"))
        self.assertEqual(third_spec.read_bytes(), b"reserved by another writer")

    def test_suspects_are_partitioned_without_loss_or_duplication(self):
        _, result = self.invoke("--assume-no-slot", "--dry-run", "--fanout", "3")
        partitions = []
        for path in result["briefs"]:
            text = Path(path).read_text(encoding="utf-8")
            section = text.split("## Suspects\n", 1)[1].split("\n## ", 1)[0]
            partitions.append(json.loads(section.strip()))
            self.assertIn("Fixture process absent from snapshot", text)
            self.assertIn("SCOREBOARD.md:4", text)
            self.assertIn("result.json", text)
            self.assertIn("verify: SOL 6.2 CLI", text)
            self.assertIn("gpt-6.2-sol", text)
        self.assertEqual([len(part) for part in partitions], [2, 2, 2])
        self.assertEqual(sorted(s["pid"] for part in partitions for s in part), list(range(100, 106)))

    def test_capacity_is_cap_minus_live(self):
        code, result = self.invoke("--assume-no-slot", "--dry-run", "--fanout", "6", "--cap", "5", live=3)
        self.assertEqual(code, 0)
        self.assertEqual(result["available"], 2)
        self.assertEqual(len(result["briefs"]), 2)
        content = "\n".join(Path(p).read_text(encoding="utf-8") for p in result["briefs"])
        for pid in range(100, 106):
            self.assertIn(f'"pid": {pid}', content)

    def test_canonical_account_and_model_cooldowns_prevent_enqueue(self):
        deadline = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
        for scopes, reason in (
            ({"account": {"cooldownUntilUtc": deadline}}, "account_cooldown_wait"),
            ({"models": {"swe-2-1-max": {"cooldownUntilUtc": deadline}}}, "model_cooldown_wait"),
        ):
            with self.subTest(reason=reason):
                self.write_json(self.dispatch / "ratelimit-cooldown.json", {"scopeVersion": 1, **scopes})
                code, result = self.invoke("--assume-no-slot", "--fanout", "3")
                self.assertEqual((code, result["status"], result["reason"]), (2, "blocked", reason))
                self.assertEqual(result["available"], 0)
                self.assertEqual(result["alternate_order"], ["sol", "grok", "mcp_cli"])
                self.assertFalse(self.queue.exists())
                self.assertFalse(self.outbox.exists())

    def test_expired_cooldown_holds_until_solo_recovery_is_proven(self):
        deadline = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        entry = {"cooldownUntilUtc": deadline}
        cooldown = self.dispatch / "ratelimit-cooldown.json"
        drain = self.dispatch / "recovery-drain.json"
        self.write_json(cooldown, {"scopeVersion": 1, "account": entry})
        self.write_json(drain, {"active": False, "probe": {"generation": "probe-fixture"}})
        held_code, held = self.invoke("--assume-no-slot")
        self.assertEqual((held_code, held["reason"]), (2, "free_recovery_wait"))
        self.assertFalse(self.queue.exists())
        self.write_json(drain, {"active": False})
        held_code, held = self.invoke("--assume-no-slot")
        self.assertEqual((held_code, held["reason"]), (2, "free_recovery_wait"))
        self.assertFalse(self.queue.exists())
        entry["recoveredUntilUtc"] = deadline.replace("+00:00", "Z")
        self.write_json(cooldown, {"scopeVersion": 1, "account": entry})
        self.write_json(drain, {"ramp": {"stage": 2, "cap": 2}})
        code, result = self.invoke("--assume-no-slot", "--fanout", "6", "--dry-run", live=1)
        self.assertEqual((code, result["cap"], result["available"]), (0, 2, 1))
        self.assertEqual(len(result["briefs"]), 1)

    def test_malformed_canonical_state_holds_without_queue_writes(self):
        (self.dispatch / "recovery-drain.json").write_text("{broken", encoding="utf-8")
        code, result = self.invoke("--assume-no-slot")
        self.assertEqual((code, result["status"], result["reason"]),
                         (2, "blocked", "dispatch_state_unconfirmed"))
        self.assertFalse(self.queue.exists())
        self.assertFalse(self.outbox.exists())

    def test_ramp_snapshot_must_belong_to_current_recovery_epoch(self):
        self.write_json(self.dispatch / "ratelimit-cooldown.json",
                        {"scopeVersion": 1, "rateEpoch": "current"})
        drain = self.dispatch / "recovery-drain.json"
        self.write_json(drain, {"ramp": {"epoch": "old", "stage": 20, "cap": 20}})
        code, result = self.invoke("--assume-no-slot")
        self.assertEqual((code, result["reason"]), (2, "dispatch_state_unconfirmed"))
        self.assertFalse(self.outbox.exists())
        self.assertFalse(self.queue.exists())

        self.write_json(drain, {"ramp": {"epoch": "current", "stage": 4, "cap": 2}})
        code, result = self.invoke("--assume-no-slot", "--dry-run", "--fanout", "5", live=1)
        self.assertEqual((code, result["cap"], result["available"]), (0, 2, 1))
        self.assertEqual(len(result["briefs"]), 1)

    def test_permission_verdict_does_not_requeue_work(self):
        self.write_json(self.verdict, {
            "verdict": "ABANDON", "primary_class": "permission",
            "next": {"executor": "human"},
        })
        code, result = self.invoke("--assume-no-slot")
        self.assertEqual((code, result["status"], result["reason"], result["error_class"]),
                         (2, "blocked", "permission_no_retry", "permission"))
        self.assertFalse(self.queue.exists())
        self.assertFalse(self.outbox.exists())

    def test_full_or_overfull_capacity_writes_nothing(self):
        for live in (20, 22):
            with self.subTest(live=live):
                code, result = self.invoke("--assume-no-slot", "--fanout", "3", live=live)
                self.assertEqual(code, 2)
                self.assertEqual(result["status"], "cap_full")
                self.assertEqual(result["briefs"], [])
                self.assertFalse(self.queue.exists())
                self.assertFalse(self.outbox.exists())

    def test_slot_available_does_not_enqueue(self):
        code, result = self.invoke("--dry-run", live=1)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "slot_available")
        self.assertFalse(self.outbox.exists())

    def test_invalid_fanout_and_cap_are_schema_errors(self):
        for option in ("--fanout", "--cap"):
            for value in ("0", "21", "-1", "no"):
                with self.subTest(option=option, value=value):
                    code, result = self.invoke(option, value, "--assume-no-slot")
                    self.assertEqual(code, 2)
                    self.assertEqual(result["error_class"], "schema")
        self.assertFalse(self.outbox.exists())

    def test_malformed_inputs_never_emit_tracebacks_or_queue(self):
        for value in ([], {"nodes": "wrong"}, {"nodes": [None]},
                      {"nodes": [{"kind": "probe", "suspects": "wrong"}]},
                      {"nodes": [{"kind": "probe", "suspects": [None]}]}):
            with self.subTest(value=value):
                self.write_json(self.graph, value)
                code, result = self.invoke("--assume-no-slot")
                self.assertEqual(code, 2)
                self.assertEqual(result["error_class"], "schema")
        self.graph.write_text("{broken", encoding="utf-8")
        code, result = self.invoke("--assume-no-slot")
        self.assertEqual(code, 2)
        self.assertEqual(result["error_class"], "schema")
        self.assertFalse(self.queue.exists())

    def test_bad_run_id_cannot_escape_outbox(self):
        for run in ("../escape", "bad\nqueue", "..", "a/b", "a\\b"):
            with self.subTest(run=run):
                code, result = self.invoke("--run", run, "--assume-no-slot")
                self.assertEqual(code, 2)
                self.assertEqual(result["error_class"], "schema")
        self.assertFalse(self.outbox.exists())

    def test_secret_paths_are_rejected_before_reading(self):
        sensitive = self.root / ".env"
        sensitive.write_text("private fixture", encoding="utf-8")
        code, result = self.invoke("--graph", str(sensitive), "--assume-no-slot")
        self.assertEqual(code, 2)
        self.assertEqual(result["error_class"], "permission")
        self.assertNotIn("private fixture", json.dumps(result))

    def test_missing_input_is_blocked_with_no_artifacts(self):
        self.graph.unlink()
        code, result = self.invoke("--assume-no-slot")
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(self.outbox.exists())

    def test_malformed_verdict_is_schema_error(self):
        for field, value in (("primary_class", []), ("verdict", {})):
            with self.subTest(field=field):
                self.write_json(self.verdict, {"verdict": "PROMOTE", field: value})
                code, result = self.invoke("--assume-no-slot", "--dry-run")
                self.assertEqual(code, 2)
                self.assertEqual(result["error_class"], "schema")

    def test_graph_with_only_suspect_nodes_keeps_identifiers(self):
        self.write_json(self.graph, {"nodes": [{"id": "suspect:100", "kind": "suspect", "score": 0.8}]})
        code, result = self.invoke("--assume-no-slot", "--dry-run")
        self.assertEqual(code, 0)
        text = Path(result["briefs"][0]).read_text(encoding="utf-8")
        self.assertIn("suspect:100", text)
        self.assertIn("No probe evidence supplied", text)
        self.write_json(self.graph, {"nodes": [{"kind": "suspect", "score": "invalid"}]})
        code, result = self.invoke("--assume-no-slot", "--dry-run")
        self.assertEqual(code, 2)
        self.assertEqual(result["error_class"], "schema")

    def test_empty_suspects_create_one_evidence_needed_brief(self):
        self.write_json(self.graph, {"nodes": [], "edges": [], "classes": []})
        code, result = self.invoke("--assume-no-slot", "--dry-run", "--fanout", "20")
        self.assertEqual(code, 0)
        self.assertEqual(len(result["briefs"]), 1)

    def test_fanout_20_never_exceeds_hard_ceiling(self):
        self.write_json(self.graph, {"nodes": [{"kind": "probe", "id": "probe:test", "suspects": [
            {"pid": i, "score": 0.5} for i in range(30)
        ]}]})
        code, result = self.invoke("--assume-no-slot", "--dry-run", "--fanout", "20")
        self.assertEqual(code, 0)
        self.assertEqual(len(result["briefs"]), 20)

    def test_queue_write_failure_keeps_prepared_artifacts_and_reports_blocked(self):
        self.queue.mkdir()
        code, result = self.invoke("--assume-no-slot", "--fanout", "2")
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["queued"], 0)
        self.assertEqual(len(result["briefs"]), 2)
        self.assertTrue(all(Path(p).is_file() for p in result["briefs"]))

    def test_census_timeout_is_fail_closed(self):
        output = io.StringIO()
        with patch.object(enqueue, "count_live_devin_roots", side_effect=subprocess.TimeoutExpired("census", 8)), \
                contextlib.redirect_stdout(output):
            code = enqueue.main(["--verdict", str(self.verdict), "--graph", str(self.graph),
                                 "--run", "fixture", "--outbox", str(self.outbox),
                                 "--queue", str(self.queue), "--assume-no-slot"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue())["error_class"], "timeout")
        self.assertFalse(self.outbox.exists())

    def test_census_failure_is_fail_closed_without_retry(self):
        output = io.StringIO()
        with patch.object(enqueue, "count_live_devin_roots", side_effect=PermissionError("private details")) as census, \
                contextlib.redirect_stdout(output):
            code = enqueue.main(["--verdict", str(self.verdict), "--graph", str(self.graph),
                                 "--run", "fixture", "--outbox", str(self.outbox),
                                 "--queue", str(self.queue), "--assume-no-slot"])
        result = json.loads(output.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(result["error_class"], "permission")
        self.assertNotIn("private details", output.getvalue())
        self.assertEqual(census.call_count, 1)
        self.assertFalse(self.outbox.exists())

    def test_synthetic_credential_material_is_redacted(self):
        graph = json.loads(self.graph.read_text(encoding="utf-8"))
        graph["nodes"][0]["evidence"] = ["api_key=synthetic-private-value Authorization: Bearer synthetic-token"]
        self.write_json(self.graph, graph)
        _, result = self.invoke("--assume-no-slot", "--dry-run")
        text = Path(result["briefs"][0]).read_text(encoding="utf-8")
        self.assertNotIn("synthetic-private-value", text)
        self.assertNotIn("synthetic-token", text)
        self.assertIn("[REDACTED]", text)

    def test_lint_rejects_missing_required_headless_markers(self):
        self.assertTrue(enqueue.lint_brief("A short incomplete brief"))
        _, result = self.invoke("--assume-no-slot", "--dry-run")
        text = Path(result["briefs"][0]).read_text(encoding="utf-8")
        for marker in ("[ANTI-STOP]", "@skill devin-cli-headless-spec", "verify: SOL 6.2 CLI", "result.json"):
            with self.subTest(marker=marker):
                self.assertTrue(enqueue.lint_brief(text.replace(marker, "removed")))

    def test_defaults_are_contract_paths_and_limits(self):
        args = enqueue.parser().parse_args(["--verdict", str(self.verdict), "--graph", str(self.graph), "--run", "fixture"])
        self.assertEqual(args.cap, 20)
        self.assertEqual(args.fanout, 1)
        self.assertEqual(Path(args.queue), enqueue.PROJECT_ROOT / "data/agent-queue/devin.md")
        self.assertEqual(Path(args.outbox), MODULE_PATH.parent / "outbox")

    def test_cli_missing_args_reports_single_json_line(self):
        completed = subprocess.run([sys.executable, "-B", str(MODULE_PATH)], capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(len(completed.stdout.splitlines()), 1)
        self.assertEqual(json.loads(completed.stdout)["error_class"], "schema")
        self.assertEqual(completed.stderr, "")

    @unittest.skipUnless(EXTERNAL_LINTER.is_file(), "external brief_lint.py absent; contract lint exercised instead")
    def test_generated_brief_passes_external_linter(self):
        _, result = self.invoke("--assume-no-slot", "--dry-run")
        completed = subprocess.run([sys.executable, "-B", str(EXTERNAL_LINTER), result["briefs"][0]],
                                   capture_output=True, text=True, timeout=15)
        self.assertEqual(completed.returncode, 0, "external brief_lint.py rejected the synthetic brief")


if __name__ == "__main__":
    unittest.main()
