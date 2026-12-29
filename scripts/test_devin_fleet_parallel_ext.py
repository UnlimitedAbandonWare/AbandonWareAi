#!/usr/bin/env python3
"""Offline fleet tests. Mock coordinator, provider and evidence I/O, and join every thread."""
import ast
import json
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_fleet_orchestrate as fleet  # noqa: E402
import devin_fleet_parallel_ext as pext  # noqa: E402
import devin_fleet_supervisor_helper as sup_helper  # noqa: E402

VALID = {"access": "edit", "goal": "fix the flaky sync test now please",
         "acceptance": ["python -B scripts/foo_test.py -> PASS"],
         "context": ""}


def norms(n, access="edit"):
    return [dict(VALID, index=i, worker="f-w%d" % i,
                 title="w-task-%d" % i, access=access,
                 allowed_paths=["scripts/w%d.py" % i]) for i in range(n)]


class Args:
    store = r"X:\store"
    ttl_sec = 600
    dry_run = False
    force = False
    devin_sub = None


class Concurrency:
    """Count peak simultaneous entries into a fake seam."""

    def __init__(self, delay=0.03):
        self.delay = delay
        self.lock = threading.Lock()
        self.cur = self.peak = self.calls = 0

    def wrap(self, fn):
        def inner(*a, **k):
            with self.lock:
                self.cur += 1
                self.calls += 1
                self.peak = max(self.peak, self.cur)
            try:
                time.sleep(self.delay)
                return fn(*a, **k)
            finally:
                with self.lock:
                    self.cur -= 1
        return inner


class ParallelClaimTests(unittest.TestCase):
    def test_edit_workers_claim_concurrently_in_order(self):
        conc = Concurrency()

        def fake(argv, timeout=180):
            return {"status": "claimed", "claim": {"paths": ["x"]},
                    "exit": 0}
        with mock.patch.object(fleet, "run_process", conc.wrap(fake)):
            rows = pext.parallel_claim_edit(norms(8), r"X:\store", 600)
        self.assertEqual([r["claimStatus"] for r in rows], ["claimed"] * 8)
        self.assertEqual([r["worker"] for r in rows],
                         ["f-w%d" % i for i in range(8)])
        self.assertEqual(conc.calls, 8)
        self.assertGreaterEqual(conc.peak, 2)

    def test_readonly_dryrun_and_conflict_rows(self):
        def fake(argv, timeout=180):
            return {"status": "conflict", "reason": "held", "exit": 0}
        ns = norms(2) + norms(1, access="read-only")
        ns[2]["worker"] = "f-ro"
        with mock.patch.object(fleet, "run_process", fake):
            rows = pext.parallel_claim_edit(ns, r"X:\store", 60)
        self.assertEqual([r["claimStatus"] for r in rows],
                         ["conflict", "conflict", "n/a"])
        self.assertIn("claim_conflict", rows[0]["reason"])
        with mock.patch.object(fleet, "run_process",
                               lambda *a, **k: self.fail("no proc")):
            rows = pext.parallel_claim_edit(norms(2), r"X:\s", 60,
                                            dry_run=True)
        self.assertEqual([r["claimStatus"] for r in rows],
                         ["dry-run"] * 2)

    def test_one_bad_spawn_does_not_kill_the_batch(self):
        def fake(argv, timeout=180):
            if "f-w1" in argv:
                raise OSError("spawn denied")
            return {"status": "claimed", "exit": 0}
        with mock.patch.object(fleet, "run_process", fake):
            rows = pext.parallel_claim_edit(norms(3), r"X:\store", 60)
        self.assertEqual(rows[1]["claimStatus"], "error")
        self.assertIn("claim_exc", rows[1]["reason"])
        self.assertEqual([rows[0]["claimStatus"], rows[2]["claimStatus"]],
                         ["claimed", "claimed"])


class ParallelDelegateTests(unittest.TestCase):
    def _claims(self, n=3):
        claims = [dict(claimStatus="claimed", claim={"p": i}, reason=None) for i in range(n)]
        claims[1] = dict(claimStatus="conflict", claim=None, reason="claim_conflict:held")
        return claims

    def test_delegate_concurrent_and_claim_blocks(self):
        conc = Concurrency()

        def fake(argv, devin_sub=None, timeout=180):
            return dict(ok=True, run_id="rid-" + argv[argv.index("--title") + 1], state="QUEUED")
        with mock.patch.object(fleet, "run_devin_sub", conc.wrap(fake)), \
             mock.patch("central_exec_coordinator.apply_delegated_run_bind") as bind:
            rows = pext.parallel_delegate(norms(3), self._claims())
        self.assertCountEqual([r.args[0]["run_id"] for r in bind.call_args_list], ["rid-w-task-0", "rid-w-task-2"])
        self.assertEqual(conc.calls, 2)  # conflicted worker never delegates
        self.assertEqual(rows[0]["run_id"], "rid-w-task-0")
        self.assertEqual(rows[0]["claim"], {"p": 0})
        self.assertTrue(rows[0]["delegated"])
        self.assertFalse(rows[1]["delegated"])
        self.assertEqual(rows[1]["reason"], "claim_conflict:held")
        self.assertGreaterEqual(conc.peak, 2)

    def test_two_phase_matches_sequential_row_shape(self):
        def fake_proc(argv, timeout=180):
            return dict(status="claimed", claim={"paths": ["x"]}, exit=0)

        def fake_sub(argv, devin_sub=None, timeout=180):
            return {"ok": True, "run_id": "rid-x", "state": "QUEUED"}
        ns = norms(2)
        with mock.patch.object(fleet, "run_process", fake_proc), \
             mock.patch.object(fleet, "run_devin_sub", fake_sub):
            seq = [fleet._claim_and_delegate(n, Args()) for n in ns]
            par = pext.parallel_claim_and_delegate(ns, Args())
        self.assertEqual([sorted(r) for r in par], [sorted(r) for r in seq])
        self.assertEqual(par, seq)

    def test_delegate_exception_isolated_per_worker(self):
        def fake(argv, devin_sub=None, timeout=180):
            if "w-task-1" in argv:
                raise OSError("pipe broke")
            return {"ok": True, "run_id": "rid", "state": "QUEUED"}
        with mock.patch.object(fleet, "run_devin_sub", fake):
            rows = pext.parallel_delegate(norms(3, access="read-only"))
        self.assertEqual([r["delegated"] for r in rows], [True, False, True])
        self.assertIn("delegate_exc", rows[1]["reason"])


class StatusDeltaTests(unittest.TestCase):
    def _workers(self):
        return [{"worker": "f-w%d" % i, "run_id": "rid%d" % i,
                 "state": "RUNNING", "terminal": False,
                 "accepted": None, "acceptanceStatus": "PENDING"}
                for i in range(20)]

    def _poll(self):
        by_id = {}
        for i in range(20):
            done = i < 3
            by_id["rid%d" % i] = {
                "state": "DONE" if done else "RUNNING",
                "terminal": done, "accepted": done,
                "acceptanceStatus": "PASS" if done else "PENDING"}
        return by_id

    def test_delta_returns_only_changed_rows_and_counts(self):
        ws = self._workers()
        out = pext.status_delta(ws, self._poll())
        self.assertEqual(len(out["changed"]), 3)
        self.assertEqual([r["worker"] for r in out["changed"]],
                         ["f-w0", "f-w1", "f-w2"])
        self.assertEqual(out["counts"],
                         {"total": 20, "terminal": 3, "accepted": 3,
                          "changed": 3, "unchanged": 17})
        self.assertFalse(out["allTerminal"])

    def test_second_identical_poll_is_empty_delta(self):
        ws = self._workers()
        by_id = self._poll()
        out = pext.status_delta(ws, by_id)
        for w, r in zip(ws, out["changed"]):
            w.update(state=r["state"], terminal=r["terminal"],
                     accepted=r["accepted"],
                     acceptanceStatus=r["acceptanceStatus"])
        out2 = pext.status_delta(ws, by_id)
        self.assertEqual(out2["changed"], [])
        self.assertEqual(out2["counts"]["unchanged"], 20)

    def test_all_terminal_flag(self):
        ws = self._workers()
        by_id = {w["run_id"]: {"state": "DONE", "terminal": True,
                               "accepted": True,
                               "acceptanceStatus": "PASS"}
                 for w in ws}
        self.assertTrue(pext.status_delta(ws, by_id)["allTerminal"])
        self.assertFalse(pext.status_delta([], by_id)["allTerminal"])


class CollectResultsTests(unittest.TestCase):
    def test_parallel_result_rollup_and_flags(self):
        conc = Concurrency()

        def fake(argv, devin_sub=None, timeout=180):
            rid = argv[-1]
            return {"ok": True, "state": "DONE", "accepted": True,
                    "acceptanceStatus": "PASS",
                    "result_dir": "runs/" + rid,
                    "result_json": {"status": "DONE", "summary": "s",
                                    "changedFiles": ["scripts/a.py",
                                                     {"path": "b/c.py"}]}}
        with mock.patch.object(fleet, "run_devin_sub", conc.wrap(fake)):
            out = pext.collect_results(["r%d" % i for i in range(6)])
        self.assertTrue(out["ok"] and out["allAccepted"]
                        and out["allTerminal"])
        self.assertEqual(conc.calls, 6)
        self.assertGreaterEqual(conc.peak, 2)
        self.assertEqual(out["runs"][0]["result_dir"], "runs/r0")
        self.assertEqual(out["runs"][0]["changedFiles"],
                         ["scripts/a.py", "b/c.py"])

    def test_result_exception_and_nonterminal(self):
        def fake(argv, devin_sub=None, timeout=180):
            if argv[-1] == "bad":
                raise OSError("gone")
            return {"ok": True, "state": "RUNNING", "accepted": None,
                    "result_json": {}}
        with mock.patch.object(fleet, "run_devin_sub", fake):
            out = pext.collect_results(["ok1", "bad", "ok2"])
        self.assertFalse(out["ok"])
        self.assertFalse(out["allTerminal"])
        self.assertIn("result_exc", out["runs"][1]["reason"])

    def test_duplicate_run_ids_fetch_once_first_seen(self):
        calls = []

        def fake(argv, devin_sub=None, timeout=180):
            rid = argv[-1]
            calls.append(rid)
            table = {
                "a": {"ok": True, "state": "DONE", "accepted": True,
                      "acceptanceStatus": "PASS"},
                "b": {"ok": True, "state": "RUNNING", "accepted": None,
                      "acceptanceStatus": "PENDING"},
                "bad": {"ok": False, "state": "FAILED", "accepted": False,
                        "acceptanceStatus": "FAIL", "reason": "boom"}}
            res = dict(table[rid])
            res["result_json"] = {"summary": rid}
            return res
        with mock.patch.object(fleet, "run_devin_sub", fake):
            out = pext.collect_results(
                ["a", "b", "a", "bad", "b", "a", "bad"])
        self.assertEqual(len(calls), 3)
        self.assertCountEqual(calls, ["a", "b", "bad"])
        self.assertEqual([r["run_id"] for r in out["runs"]],
                         ["a", "b", "bad"])
        self.assertFalse(out["ok"])
        self.assertFalse(out["allAccepted"])
        self.assertFalse(out["allTerminal"])
        self.assertTrue(out["runs"][0]["accepted"])
        self.assertIsNone(out["runs"][1]["accepted"])
        self.assertEqual(out["runs"][1]["state"], "RUNNING")
        self.assertFalse(out["runs"][2]["ok"])
        self.assertEqual(out["runs"][2]["reason"], "boom")


class EvidenceRollupTests(unittest.TestCase):
    def _workers(self, n=4):
        return [{"worker": "f-w%d" % i, "run_id": "rid%d" % i}
                for i in range(n)]

    def _collect(self, n=3, extra=None):
        runs = [{"run_id": "rid%d" % i, "ok": True, "state": "DONE",
                 "accepted": True, "status": "DONE", "summary": "s%d" % i,
                 "result_dir": "runs/rid%d" % i, "changedFiles": []}
                for i in range(n)]
        runs += list(extra or [])
        return {"ok": True, "allAccepted": True, "allTerminal": True,
                "runs": runs}

    def test_rollup_packets_per_worker_and_emit(self):
        def build(rd, repo_root):
            return {"runId": Path(rd).name, "status": "DONE",
                    "changedFiles": [{"path": "a"}],
                    "verification": {"filesOk": True}}
        extra = [{"run_id": "rid3", "ok": True, "state": "DONE",
                  "accepted": True, "status": "DONE", "summary": "s3",
                  "result_dir": None, "changedFiles": []}]
        with tempfile.TemporaryDirectory() as td:
            out = pext.evidence_rollup(self._workers(4),
                                       collect=self._collect(3, extra),
                                       packet_builder=build, out_dir=td)
            self.assertTrue(out["ok"])
            self.assertEqual(out["packets"], 3)
            self.assertGreater(out["packetBytes"], 0)
            self.assertEqual(out["packetErrors"], 0)
            w3 = out["workers"][3]
            self.assertNotIn("packet", w3)
            self.assertEqual(w3["summary"], "s3")
            emitted = sorted(Path(td).glob("*.packet.json"))
            self.assertEqual(len(emitted), 3)
            doc = json.loads(emitted[0].read_text(encoding="utf-8"))
            self.assertEqual(doc["verification"], {"filesOk": True})

    def test_packet_failure_degrades_not_blocks(self):
        def build(rd, repo_root):
            raise ValueError("bad dir")
        out = pext.evidence_rollup(self._workers(1),
                                   collect=self._collect(1),
                                   packet_builder=build)
        self.assertTrue(out["ok"])
        self.assertEqual(out["packetErrors"], 1)
        self.assertEqual(out["workers"][0]["packetError"], "ValueError")

    def test_rollup_collects_when_not_injected(self):
        def fake(argv, devin_sub=None, timeout=180):
            return {"ok": True, "state": "DONE", "accepted": True,
                    "result_json": {"status": "DONE"}}
        with mock.patch.object(fleet, "run_devin_sub", fake):
            out = pext.evidence_rollup(self._workers(2),
                                       packet_builder=lambda rd, rr: {})
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["workers"]), 2)
        self.assertEqual(out["packets"], 0)  # no result_dir -> no packet

    def test_rollup_joins_native_result_and_export_by_registration_id(self):
        rid = "20260101-000000-rollup-abcdef"
        with tempfile.TemporaryDirectory() as td:
            result_dir, native_dir = (Path(td) / name for name in (rid, "dispatch"))
            result_dir.mkdir()
            native_dir.mkdir()
            result = {"status": "DONE", "changedFiles": []}
            (result_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
            export = native_dir / "conversation.export"
            export.write_text(json.dumps({"schema_version": "ATIF-v1.7", "steps": [
                {"source": "agent", "metrics": {"prompt_tokens": 3}}
            ]}), encoding="utf-8")

            def native(argv, *_args):
                if argv[0] == "status":
                    return {"runs": [{"run_id": rid, "result_dir": str(result_dir)}]}
                self.assertEqual(argv, ["result", "--max-chars", "0", "--run-id", rid])
                return {"ok": True, "results": [{"run_id": rid, "ok": True, "state": "DONE",
                        "accepted": True, "acceptanceStatus": "PASS", "result_json": result}]}

            with mock.patch.object(fleet, "run_devin_sub", side_effect=native) as call:
                with mock.patch("devin_fleet_rebalancer._locate_via_devin_sub_ledger", return_value=export) as locate:
                    out = pext.evidence_rollup([{"worker": "w1", "run_id": rid}], repo_root=td)
            self.assertEqual(call.call_args_list[-1].args[0], ["status", "--run-id", rid])
            locate.assert_called_once_with(rid)
            self.assertEqual(out["packets"], 1)
            self.assertEqual(out["workers"][0]["packet"]["atif"]["promptTokens"], 3)


class CanonicalAdmissionTests(unittest.TestCase):
    def _host(self, td, snapshot, cfg=None):
        root = Path(td)
        bridge = root / "devin-sub" / "devin_sub.py"
        dispatch = root / "devin-dispatch"
        dispatch.mkdir(parents=True)
        (dispatch / "ratelimit-cooldown.json").write_text(
            json.dumps(snapshot), encoding="utf-8")
        if cfg is not None:
            (dispatch / "dispatch.config.json").write_text(
                json.dumps(cfg), encoding="utf-8")
        return root, bridge

    def test_recovery_snapshot_carries_canonical_recovery_and_ramp(self):
        snap = {"scopeVersion": 1, "account": {}, "models": {"swe-2-1-max": {}},
                "recovery": {"probePending": True, "probeScope": "account"},
                "ramp": {"stage": 4, "cap": 4}}
        with tempfile.TemporaryDirectory() as td:
            _root, bridge = self._host(td, snap)
            out = pext.account_admission_status(
                bridge, datetime(2026, 1, 2, tzinfo=timezone.utc), ("swe-2-1-max",))
        self.assertEqual(out["state"], "no_account_deadline")
        self.assertEqual(out["models"]["swe-2-1-max"]["state"], "no_model_deadline")
        self.assertTrue(out["recovery"]["probePending"])
        self.assertEqual(out["ramp"], {"stage": 4, "cap": 4})

    def test_capacity_uses_canonical_ramp_cap_and_ceiling_20(self):
        snap = {"scopeVersion": 1, "account": {}, "models": {"swe-2-1-max": {}},
                "recovery": {"probePending": False}, "ramp": {"stage": 8, "cap": 7},
                "recentModelOutcomes": {"swe-2-1-max": {
                    "finished": 8, "passed": 1, "limited": 4, "totalSec": 99999.0}}}
        with tempfile.TemporaryDirectory() as td:
            root, _bridge = self._host(td, snap, {"freeMaxConcurrent": 99})
            dispatch = root / "devin-dispatch"
            cap = sup_helper.read_live_dispatcher_capacity(dispatch)
            for model in ("swe-2-1-max", "swe-2-flash-max"):
                policy = {"model": model, "paidFallback": False, "freeUntilExclusive": "2020-01-01T00:00:00Z"}
                config = {"freeMaxConcurrent": 20, "managedLocalModel": policy}
                (dispatch / "dispatch.config.json").write_text(json.dumps(config), encoding="utf-8")
                expired = sup_helper.read_live_dispatcher_capacity(dispatch)
                self.assertEqual((expired["model"], expired["effectiveModelCap"], expired["reason"]),
                                 (model, 0, "free_window_expired_recheck_required"))
            config["managedLocalModel"] = {
                "model": "swe-2-1-max", "paidFallback": False, "freeUntilExclusive": None,
            }
            (dispatch / "dispatch.config.json").write_text(json.dumps(config), encoding="utf-8")
            standard = sup_helper.read_live_dispatcher_capacity(dispatch)
            self.assertEqual((standard["model"], standard["effectiveModelCap"], standard["reason"]),
                             ("swe-2-1-max", 7, "canonical_ramp"))
        self.assertEqual((cap["ceiling"], cap["configuredCap"]), (20, 20))
        self.assertEqual((cap["effectiveModelCap"], cap["reason"]), (7, "canonical_ramp"))
        self.assertEqual(sup_helper.canonical_free_ceiling({}), 3)

    def test_capacity_holds_for_cooldown_or_probe(self):
        base = {"scopeVersion": 1, "models": {}, "recovery": {"probePending": False},
                "ramp": {"stage": 20, "cap": 20}}
        cases = [
            ({"account": {"cooldownUntilUtc": "2999-01-01T00:00:00Z"}}, "account_cooldown_wait"),
            ({"account": {"cooldownUntilUtc": "2020-01-01T00:00:00Z"}}, "free_recovery_wait"),
            ({"account": {}, "recovery": {"probePending": True}}, "free_recovery_wait")]
        with tempfile.TemporaryDirectory() as td:
            root, _bridge = self._host(td, base, {"freeMaxConcurrent": 20})
            gate = root / "devin-dispatch" / "ratelimit-cooldown.json"
            for extra, reason in cases:
                snap = dict(base, **extra)
                if "recovery" not in extra:
                    snap["recovery"] = dict(base["recovery"])
                gate.write_text(json.dumps(snap), encoding="utf-8")
                cap = sup_helper.read_live_dispatcher_capacity(root / "devin-dispatch")
                self.assertEqual((cap["effectiveModelCap"], cap["reason"]), (0, reason))


class SelfGuardTests(unittest.TestCase):
    def test_file_and_function_budgets(self):
        caps = {"devin_fleet_parallel_ext.py": 300,
                "test_devin_fleet_parallel_ext.py": 450}
        for name, cap in caps.items():
            src = Path(__file__).resolve().parent / name
            text = src.read_text(encoding="utf-8")
            self.assertLess(len(text.splitlines()), cap, name)
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef,
                                     ast.AsyncFunctionDef)):
                    self.assertLessEqual(node.end_lineno - node.lineno,
                                         60, "%s:%s" % (name, node.name))


if __name__ == "__main__":
    unittest.main()
