"""Offline regressions for independent lesson origins; fixtures are synthetic."""
import json
import io
import os
import shutil
import time
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path.cwd() / "scripts"))
import tool_learning_rag as learning


def receipt(batch="batch-a", sid="sol-01", key="codex:origin-a"):
    return {
        "_batch": batch, "_sid": sid, "_m": {"key": key},
        "status": "DONE", "task_type": "python-tooling",
        "source": {"agent": "codex", "path": "synthetic/source.jsonl"},
        "lessons": [{"situation": "quartz retry", "best_tool": "rg",
                     "confidence": 0.8, "evidence": ["synthetic fixture"]}],
    }


def merged(*rows):
    return learning.merge_lessons(list(rows), {})["lessons"][0]


class LessonOriginTests(unittest.TestCase):
    def test_reanalysis_is_not_independent_evidence(self):
        result = merged(receipt(), receipt("batch-b", "devin-01"))
        self.assertEqual((result["n_sessions"], result["confidence"]), (1, 0.8))

    def test_independent_source_adds_one_contribution(self):
        result = merged(receipt(), receipt("batch-b", key="codex:origin-b"))
        self.assertEqual((result["n_sessions"], result["n_reporting_sources"], result["confidence"]), (2, 2, 0.8))

    def test_exact_receipt_replay_is_idempotent(self):
        row = receipt()
        self.assertEqual(merged(row, row), merged(row))

    def test_all_analysis_provenance_is_retained(self):
        result = merged(receipt(), receipt("batch-b", "devin-01"))
        self.assertEqual(result["sessions"], ["batch-a/sol-01", "batch-b/devin-01"])
        self.assertEqual(len(result["sources"]), 2)
        self.assertEqual(result["n_analysis_runs"], 2)
        self.assertNotIn("origin_keys", result)
        self.assertNotIn("codex:origin-a", json.dumps(result))

    def test_missing_origin_preserves_legacy_receipt_identity(self):
        first, second = receipt(key=None), receipt("batch-b", key="")
        result = merged(first, second)
        self.assertEqual((result["n_sessions"], result["n_reporting_sources"], result["confidence"]), (2, 0, 0))
        self.assertEqual(merged(first, first)["n_sessions"], 1)

    def test_failed_analysis_remains_diagnostic_without_boosting_or_overwriting_evidence(self):
        failed = dict(receipt("failed", key="codex:origin-b"), status="FAILED")
        failed["lessons"][0].update(why="This lengthy unsupported claim must stay out of guidance.")
        supported = receipt()
        supported["lessons"][0].update(confidence=0.6, why="Bounded read.")
        result = merged(failed, supported)
        self.assertEqual((2, 1, 1, 0.6), (result["n_analysis_runs"], result["n_reporting_sources"],
                                        result["n_failed_analysis_runs"], result["confidence"]))
        self.assertEqual("Bounded read.", result["why"])
        self.assertEqual({"DONE", "FAILED"}, {row["analysis_status"] for row in result["sources"]})

    def test_non_list_evidence_cannot_become_a_reported_source(self):
        row = receipt()
        row["lessons"][0]["evidence"] = "a bare claim"
        result = merged(row)
        self.assertEqual((0, 0.0), (result["n_reporting_sources"], result["confidence"]))

    def test_failing_or_unrelated_lessons_cannot_be_returned_by_query(self):
        rejected = dict(receipt("rejected", key="codex:origin-b"), status="FAILED")
        rejected["lessons"][0]["situation"] = "unrelated rejected recommendation"
        rows = [receipt(), rejected]
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(learning, "CORPUS", Path(temp)), mock.patch.object(learning, "batch_dirs", return_value=[]):
                db = learning.merge_lessons(rows, {})
                generated = learning.write_corpus(db, rows, {}, {})
                self.assertEqual(2, len(db["lessons"]))
                self.assertEqual(1, generated["chunks"])
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(0, learning.cmd_query(SimpleNamespace(text="unrelated", k=3)))
                self.assertEqual("no matching chunks", output.getvalue().strip())

    def test_query_skips_legacy_recommendations_without_evidence_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            chunks = Path(temp) / "chunks"
            chunks.mkdir()
            (chunks / "old.md").write_text("---\nconfidence: 0.95\n---\n# quartz retry\n"
                                           "confidence_kind: heuristic\nn_reporting_sources: 2\n", encoding="utf-8")
            (chunks / "stat__codex__test.md").write_text(
                "---\ntags: [base-rate, stats]\n---\n# quartz base rate\n", encoding="utf-8")
            output = io.StringIO()
            with mock.patch.object(learning, "CORPUS", Path(temp)), redirect_stdout(output):
                self.assertEqual(0, learning.cmd_query(SimpleNamespace(text="quartz", k=3)))
            self.assertNotIn("old.md", output.getvalue())
            self.assertIn("stat__codex__test.md", output.getvalue())

    def test_origin_and_fallback_namespaces_cannot_collide(self):
        result = merged(receipt(key="batch-b/sol-01"), receipt("batch-b", key=None))
        self.assertEqual(result["n_sessions"], 2)

    def test_reported_source_path_cannot_override_manifest_identity(self):
        second = receipt("batch-b", "devin-01")
        second["source"]["path"] = "synthetic/moved-or-invented.jsonl"
        self.assertEqual(merged(receipt(), second)["n_sessions"], 1)

    def test_manifest_origin_survives_collect_results(self):
        with tempfile.TemporaryDirectory(prefix="lesson-origin-") as temporary:
            workspace = Path(temporary)
            for batch, sid in [("batch-a", "sol-01"), ("batch-b", "devin-01")]:
                folder = workspace / batch / sid
                folder.mkdir(parents=True)
                row = receipt(batch, sid)
                payload = {k: v for k, v in row.items() if not k.startswith("_")}
                (folder / "result.json").write_text(json.dumps(payload), encoding="utf-8")
                manifest = {"sessions": [{"sid": sid, "folder": str(folder), "key": "codex:origin-a"}]}
                (folder.parent / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with mock.patch.object(learning, "WS", workspace):
                rows = learning.collect_results()
            self.assertEqual(len(rows), 2)
            result = merged(*rows)
            self.assertEqual((result["n_sessions"], result["confidence"]), (1, 0.8))


class G2CycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="g2-corpus-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "candidate.py").write_text("def verified():\n    return 7\n", encoding="utf-8")
        self.policy = {"sources": [{"path": "scripts/candidate.py", "priority": 2}]}
        self.now = learning.dt.datetime(2026, 11, 14, tzinfo=learning.G2_END.tzinfo)

    def collect(self, policy=None):
        return learning.g2_collect_sources(policy or self.policy, self.root)

    def test_hashes_and_content_repeat_exactly(self):
        first, counts = self.collect()
        self.assertEqual(first, self.collect()[0])
        self.assertEqual(counts["files"], 1)
        self.assertTrue(first[0]["requiresReview"])
        self.assertFalse(first[0]["writesDataset"])

    def test_source_change_changes_identity(self):
        before = self.collect()[0][0]["id"]
        (self.root / "scripts" / "candidate.py").write_text("return_value = 8", encoding="utf-8")
        self.assertNotEqual(before, self.collect()[0][0]["id"])

    def test_traversal_and_secret_files_rejected(self):
        for path in ["../outside.py", "scripts/../outside.py", "scripts/.env", "C:/outside.py", "data/session.py"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                learning.g2_source_path(self.root, path)

    def test_embedded_credential_quarantines_whole_source(self):
        (self.root / "scripts" / "candidate.py").write_text('api_key = "' + "x" * 30 + '"', encoding="utf-8")
        rows, counts = self.collect()
        self.assertEqual(rows, [])
        self.assertEqual(counts["quarantined"], 1)

    def test_missing_source_is_not_successful_read(self):
        self.policy["sources"][0]["path"] = "scripts/missing.py"
        rows, counts = self.collect()
        self.assertEqual((rows, counts["missing"]), ([], 1))

    def test_priority_overrides_filename_order(self):
        (self.root / "scripts" / "z.py").write_text("return_value = 9", encoding="utf-8")
        self.policy["sources"].append({"path": "scripts/z.py", "priority": 1})
        self.assertEqual(self.collect()[0][0]["source"], "scripts/z.py")

    def test_deadline_and_unknown_delivery_are_not_redispatched(self):
        rows, _ = self.collect()
        self.assertEqual(learning.g2_plan(rows, {}, now=learning.G2_END), [])
        state = {"jobs": {rows[0]["id"] + ":baseline-v1": {"state": "DELIVERY_UNKNOWN"}}}
        self.assertEqual(learning.g2_plan(rows, state, now=self.now), [])

    def test_slots_never_exceed_ten(self):
        rows = [{"id": str(i)} for i in range(30)]
        state = {"jobs": {str(i): {"state": "RUNNING"} for i in range(9)}}
        self.assertEqual(len(learning.g2_plan(rows, state, now=self.now, limit=100)), 1)

    def test_cycle_honors_in_flight_limit_and_gradual_refill(self):
        rows, counts = self.collect()
        rows = [dict(rows[0], id=f"candidate-{i}") for i in range(3)]
        policy = dict(self.policy, maxInFlight=5, maxNewPerTick=1)
        active = ["RUNNING", "RUNNING", "PENDING", "DISPATCHING", "DELIVERY_UNKNOWN"]
        for statuses, expected in ((active, 0), (active + ["RUNNING"], 0), (active[:4], 1), (active[:2], 1)):
            with self.subTest(active=len(statuses)):
                workspace = self.root / f"work-{len(statuses)}"
                workspace.mkdir()
                jobs = {f"old-{i}": {"state": status} for i, status in enumerate(statuses)}
                (workspace / "state.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
                bridge = mock.Mock(return_value={"ok": True, "run_id": "fixture-refill", "state": "PENDING"})
                with mock.patch.object(learning, "g2_collect_sources", return_value=(rows, counts)):
                    receipt = learning.g2_cycle(policy, workspace, now=self.now, launch=True, bridge=bridge)
                self.assertEqual(receipt["newDispatches"], expected)
                self.assertEqual(bridge.call_count, expected)

    def test_new_epoch_reopens_comparison_not_source_identity(self):
        rows, _ = self.collect()
        state = {"jobs": {rows[0]["id"] + ":baseline-v1": {"state": "DONE"}}, "evaluationEpoch": "model-v2"}
        self.assertEqual(learning.g2_plan(rows, state, now=self.now), rows)

    def test_fenced_crash_and_report_do_not_promote(self):
        rows, counts = self.collect()
        workspace = self.root / "work"
        calls = []
        def bridge(args):
            calls.append(args[0])
            if args[0] == "delegate":
                raise learning.subprocess.TimeoutExpired("fixture", 1)
            return {"state": "DONE", "accepted": True}
        with mock.patch.object(learning, "g2_collect_sources", return_value=(rows, counts)):
            one = learning.g2_cycle(self.policy, workspace, now=self.now, launch=True, bridge=bridge)
            two = learning.g2_cycle(self.policy, workspace, now=self.now + learning.dt.timedelta(hours=1), launch=True, bridge=bridge)
        self.assertEqual(calls, ["delegate"])
        self.assertEqual((one["promoted"], two["trainingAccepted"]), (0, 0))
        self.assertEqual(two["pending"], 1)

    def test_auth_block_stops_all_new_dispatches(self):
        rows, counts = self.collect()
        self.policy["seedRuns"] = ["fixture-id"]
        with mock.patch.object(learning, "g2_collect_sources", return_value=(rows, counts)):
            receipt = learning.g2_cycle(self.policy, self.root / "work", now=self.now, launch=True,
                                      bridge=lambda a: {"state": "BLOCKED_AUTH", "reason": "401"})
        self.assertEqual((receipt["status"], receipt["newDispatches"]), ("HOLD", 0))

    def test_corrupt_state_is_not_reset_into_duplicate_work(self):
        workspace = self.root / "work"
        workspace.mkdir()
        (workspace / "state.json").write_text("{broken", encoding="utf-8")
        with self.assertRaises(ValueError):
            learning.g2_cycle(self.policy, workspace, now=self.now, launch=True,
                              bridge=lambda a: self.fail("must not dispatch"))

    def test_changed_source_keeps_previous_corpus_version(self):
        workspace = self.root / "work"
        rows, counts = self.collect()
        with mock.patch.object(learning, "g2_collect_sources", return_value=(rows, counts)):
            learning.g2_cycle(self.policy, workspace, now=self.now)
        (self.root / "scripts" / "candidate.py").write_text("return_value = 10", encoding="utf-8")
        rows, counts = self.collect()
        with mock.patch.object(learning, "g2_collect_sources", return_value=(rows, counts)):
            result = learning.g2_cycle(self.policy, workspace, now=self.now)
        self.assertEqual((result["corpusRecords"], result["currentRecords"]), (2, 1))

    def test_timer_prevents_fast_repeated_tick(self):
        rows, counts = self.collect()
        workspace = self.root / "work"
        with mock.patch.object(learning, "g2_collect_sources", return_value=(rows, counts)):
            learning.g2_cycle(self.policy, workspace, now=self.now, launch=True,
                              bridge=lambda a: {"run_id": "fixture", "state": "RUNNING"})
            result = learning.g2_cycle(self.policy, workspace, now=self.now, launch=True,
                                       bridge=lambda a: self.fail("must wait"))
        self.assertEqual(result["status"], "WAIT")

    def test_real_bridge_auth_envelope_stops_next_tick(self):
        rows, counts = self.collect()
        workspace = self.root / "work"
        bridge = mock.Mock(return_value={"ok": False, "run_id": "blocked-fixture", "state": "BLOCKED", "reason": "auth_no_retry: 401"})
        with mock.patch.object(learning, "g2_collect_sources", return_value=(rows, counts)):
            first = learning.g2_cycle(self.policy, workspace, now=self.now, launch=True, bridge=bridge)
            second = learning.g2_cycle(self.policy, workspace, now=self.now + learning.dt.timedelta(hours=1), launch=True, bridge=bridge)
        self.assertEqual(bridge.call_count, 1)
        self.assertEqual(first["stopReason"], "auth-or-rate-limit")
        self.assertEqual(second["status"], "HOLD")

    def test_malformed_paid_response_is_shape_hold(self):
        for reply in [None, [], {"answers": None}, {"answers": []}, {"answers": {"nextAction": None}},
                      {"answers": {"nextAction": {"choice": "verify", "probabilities": {"verify": float("nan"), "collect": 0}}}}]:
            with self.subTest(reply=reply):
                self.assertEqual(learning.g2_parse_jev(reply)["status"], "HOLD:response-shape")
        valid = {"answers": {"nextAction": {"choice": "verify", "probabilities": {"verify": 0.8, "collect": 0.2}}}}
        self.assertFalse(learning.g2_parse_jev(valid)["adopted"])

    def test_devin_example_requires_exact_source_span_and_hash(self):
        rows, _ = self.collect()
        row = rows[0]
        folder = self.root / "data/agent-handoff/devin-sub/fixture"
        folder.mkdir(parents=True)
        item = {k: row[k] for k in ("source", "sourceSha256", "startLine", "endLine")}
        item.update(question="What does the function return?", answer="It returns 7.")
        state = {"jobs": {"a": {"state": "DONE", "candidateId": row["id"], "runId": "fixture"}}}
        output = self.root / "work"
        with mock.patch.object(learning, "ROOT", self.root):
            (folder / "result.json").write_text(json.dumps({"learningExamples": [None, dict(item, sourceSha256="bad")]}))
            self.assertEqual(learning.g2_result_candidates(state, rows, output), 0)
            (folder / "result.json").write_text(json.dumps({"learningExamples": [item]}))
            self.assertEqual(learning.g2_result_candidates(state, rows, output), 1)
            self.assertEqual(learning.g2_result_candidates(state, rows, output), 1)

    def test_duplicate_and_non_object_source_do_not_duplicate_data(self):
        self.policy["sources"] += [dict(self.policy["sources"][0]), None]
        rows, counts = self.collect()
        self.assertEqual((len(rows), counts["quarantined"]), (1, 2))

    def test_missing_state_still_reserves_a_worker_slot(self):
        rows, counts = self.collect()
        with mock.patch.object(learning, "g2_collect_sources", return_value=(rows, counts)):
            result = learning.g2_cycle(self.policy, self.root / "work", now=self.now, launch=True,
                                      bridge=lambda a: {"ok": True, "run_id": "fixture", "state": None})
        self.assertEqual(result["pending"], 1)

    def test_paid_recovery_and_deadline_never_send(self):
        from apikit import jev_ledger as ledger
        import jev_campaign_budget as budget
        stats = {"corpusRecords": 64, "returned": 10, "trainingAccepted": 0}
        with mock.patch.dict(learning.os.environ, {"AI_GATEWAY_API_KEY": "test-only"}), \
             mock.patch.object(ledger, "gate", return_value=None), \
             mock.patch.object(ledger, "summarize", return_value={"totalUsd": 0}), \
             mock.patch.object(ledger, "iter_entries", return_value=[]), \
             mock.patch.object(budget, "status", return_value={"ok": True, "unknownHeldUsd": "0.001"}), \
             mock.patch.object(budget, "reserve") as reserve:
            result = learning.g2_jev_advice(stats, {}, self.root / "work", self.now)
            self.assertEqual(result["status"], "HOLD:campaign-recovery-needed")
            reserve.assert_not_called()
        with mock.patch.dict(learning.os.environ, {"AI_GATEWAY_API_KEY": "test-only"}), \
             mock.patch.object(ledger, "gate", return_value=None), \
             mock.patch.object(ledger, "summarize", return_value={"totalUsd": 0}), \
             mock.patch.object(ledger, "iter_entries", return_value=[]), \
             mock.patch.object(budget, "status", return_value={"ok": True}), \
             mock.patch.object(budget, "reserve", return_value={"ok": True}), \
             mock.patch.object(budget, "release_undispatched") as release, \
             mock.patch.object(budget, "mark_dispatched") as dispatch, \
             mock.patch.object(learning, "now_kst", return_value=learning.G2_END):
            result = learning.g2_jev_advice(stats, {}, self.root / "work", self.now)
            self.assertEqual(result["status"], "EXPIRED")
            release.assert_called_once()
            dispatch.assert_not_called()


class IngestPipelineTests(unittest.TestCase):
    """status / pick / grow ingest path against a synthetic workspace; no network, no paid API."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="tlr-ingest-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        digest = self.root / "data" / "agent-digest"
        (digest / "20261120").mkdir(parents=True)
        src = self.root / "rollout-abc.jsonl"
        src.write_text('{"event":"x"}\n' * 40, encoding="utf-8")
        (digest / "20261120" / "codex_abc123def456.md").write_text(
            "# codex abc123def456\n- source: %s\nfiles changed (1)\n- errors seen (0)\n(3.0 min)\n"
            "  - scripts/foo.py\n" % src, encoding="utf-8")
        idx = digest / "INDEX.md"
        idx.write_text("# idx\n| when | agent | verdict | id | task | digest |\n|---|---|---|---|---|---|\n"
                       "| 11-20 10:00 | codex | DONE | abc123def456 | fix foo | "
                       "data\\agent-digest\\20261120\\codex_abc123def456.md |\n", encoding="utf-8")
        run = self.root / "runs" / "20261120-100000_PASTE_DEVIN_probe-ingest_0123abcd"
        run.mkdir(parents=True)
        (run / "PROMPT.txt").write_text("p" * 2000, encoding="utf-8")
        (run / "stdout.txt").write_text("s" * 500, encoding="utf-8")
        (run / "exit_code.txt").write_text("0", encoding="utf-8")
        (run / "verdict.txt").write_text("DONE", encoding="utf-8")
        self.ws = self.root / "ws"
        self.ws.mkdir()
        patches = [
            mock.patch.object(learning, "ROOT", self.root),
            mock.patch.object(learning, "WS", self.ws),
            mock.patch.object(learning, "STATE", self.ws / "state.json"),
            mock.patch.object(learning, "CORPUS", self.root / "corpus"),
            mock.patch.object(learning, "INDEXMD", idx),
            mock.patch.object(learning, "DIGEST", digest),
            mock.patch.object(learning, "RUNS", self.root / "runs"),
            mock.patch.object(learning, "DOWNLOADS", self.root / "dl"),
            mock.patch.object(learning, "FRESH_MIN", 0),
            mock.patch.object(learning, "public_research_context", return_value=""),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def args(self, **kw):
        base = dict(ts="20990101-0000", codex=3, devin=5, total=2, dry=True, agents="both", model="", effort="")
        base.update(kw)
        return SimpleNamespace(**base)

    def _age_manifest(self, batch, hours=25):
        p = Path(batch) / "manifest.json"
        old = time.time() - hours * 3600
        os.utime(p, (old, old))

    def _manifest(self, batch):
        return json.loads((Path(batch) / "manifest.json").read_text(encoding="utf-8"))

    def _state(self):
        return json.loads((self.ws / "state.json").read_text(encoding="utf-8"))

    def _status_text(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0, learning.cmd_status(SimpleNamespace(verbose=False)))
        return out.getvalue()

    def test_dry_pick_writes_batch_without_touching_state(self):
        info = learning.do_pick(self.args())
        batch = Path(info["batch"])
        self.assertTrue(batch.name.startswith("dry-"))
        man = self._manifest(batch)
        self.assertEqual(len(man["sessions"]), info["picked"])
        self.assertTrue((batch / man["sessions"][0]["sid"] / "spec.md").exists())
        self.assertFalse((self.ws / "state.json").exists())

    def test_real_pick_marks_seen_and_status_counts_results(self):
        info = learning.do_pick(self.args(dry=False))
        man = self._manifest(info["batch"])
        state = self._state()
        self.assertEqual(len(state["seen"]), len(man["sessions"]))
        for m in man["sessions"]:
            (Path(m["folder"]) / "result.json").write_text(json.dumps({"status": "DONE"}), encoding="utf-8")
        text = self._status_text()
        self.assertIn("RESULT_DONE", text)
        self.assertNotIn("NO_RESULT", text)

    def test_status_reports_no_result_for_unfinished_sessions(self):
        learning.do_pick(self.args(dry=False, ts="20990101-0005"))
        self.assertIn("NO_RESULT", self._status_text())

    def test_empty_pick_creates_no_batch_or_state_row(self):
        learning.do_pick(self.args(dry=False, ts="20990101-0001"))  # consumes both candidates
        info = learning.do_pick(self.args(dry=False, ts="20990101-0002"))
        self.assertIsNone(info["batch"])
        self.assertEqual(info["picked"], 0)
        self.assertEqual([p.name for p in self.ws.iterdir() if p.is_dir()], ["20990101-0001"])
        state = self._state()
        self.assertEqual(state["batches"], ["20990101-0001"])

    def test_same_minute_picks_get_unique_batch_dirs(self):
        first = learning.do_pick(self.args(dry=False, ts="20990101-0003"))
        self._age_manifest(first["batch"])  # finish window passes -> keys requeue
        second = learning.do_pick(self.args(dry=False, ts="20990101-0003"))
        self.assertTrue(Path(second["batch"]).name.endswith("-2"))
        man = self._manifest(second["batch"])
        state = self._state()
        self.assertTrue(all(v == Path(second["batch"]).name for v in state["seen"].values()))
        self.assertEqual(len(man["sessions"]), len(self._manifest(first["batch"])["sessions"]))

    def test_resultless_seen_requeue_and_fresh_protection(self):
        info = learning.do_pick(self.args(dry=False, ts="20990101-0004"))
        state = self._state()
        keys = set(state["seen"])
        self.assertEqual(learning.resultless_seen(state), set())
        self._age_manifest(info["batch"])
        self.assertEqual(learning.resultless_seen(state), keys)
        man = self._manifest(info["batch"])
        done = man["sessions"][0]
        (Path(done["folder"]) / "result.json").write_text(json.dumps({"status": "DONE"}), encoding="utf-8")
        self.assertEqual(learning.resultless_seen(state), keys - {done["key"]})
        shutil.rmtree(info["batch"])
        self.assertEqual(learning.resultless_seen(state), keys)

    def test_dry_batch_results_stay_out_of_status_and_collect(self):
        info = learning.do_pick(self.args(dry=True, ts="20990101-0006"))
        for m in self._manifest(info["batch"])["sessions"]:
            (Path(m["folder"]) / "result.json").write_text(json.dumps({"status": "DONE", "lessons": []}), encoding="utf-8")
        self.assertNotIn("20990101-0006", self._status_text())
        self.assertEqual(learning.collect_results(), [])

    def test_grow_prepare_without_launch_makes_dry_batch(self):
        args = SimpleNamespace(prepare=2, launch=False, agents="both", model="", effort="", jev_max=0)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0, learning.cmd_grow(args))
        info = json.loads(out.getvalue())
        self.assertEqual(info["new_candidates"], 2)
        self.assertEqual(info["prepared"], 2)
        self.assertTrue(info["dry_run"])
        self.assertIn("dry-", info["batch"])
        self.assertIn("requeued", info)


if __name__ == "__main__":
    unittest.main(verbosity=2)
