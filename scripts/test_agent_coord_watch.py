#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Isolated scenarios for the read-only coordination watch."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_coord_watch as watch

HEAD = "a" * 40
OLD = "b" * 40
def row(sid, paths, **extra):
    body = {
        "id": sid, "agent": extra.pop("agent", "codex"),
        "paths": paths, "state": "active", "confirmed": True,
        "lastActivityUtc": extra.pop("at", "2026-11-29T00:00:00+00:00"),
    }
    body.update(extra)
    return body


def kinds(report):
    return {item["kind"]: item for item in report["findings"]}


class CoordWatchTests(unittest.TestCase):
    def test_same_symbol_holds_only_the_later_session(self):
        report = watch.classify({"head": HEAD, "sessions": [
            row("early", ["scripts/x.py"], symbols=["scripts/x.py::run"]),
            row("late", ["scripts/x.py"], symbols=["scripts/x.py::run"],
                at="2026-11-29T02:00:00+00:00"),
        ]})
        found = kinds(report)["same-symbol"]
        self.assertEqual(found["band"], "high")
        self.assertEqual(found["action"], "hold-later")
        self.assertEqual(report["heldIds"], ["late"])

    def test_different_functions_stay_parallel(self):
        report = watch.classify({"head": HEAD, "sessions": [
            row("a", ["scripts/x.py"], symbols=["scripts/x.py::alpha"]),
            row("b", ["scripts/x.py"], symbols=["scripts/x.py::beta"]),
        ]})
        found = kinds(report)["parallel-functions"]
        self.assertEqual(found["band"], "low")
        self.assertEqual(found["action"], "keep-parallel")
        self.assertEqual(report["heldIds"], [])
        self.assertEqual(report["metrics"]["parallelPairs"], 1)
        self.assertEqual(report["metrics"]["conflictCount"], 0)

    def test_missing_symbols_do_not_serialize(self):
        report = watch.classify({"head": HEAD, "sessions": [
            row("a", ["scripts/x.py"]),
            row("b", ["scripts/x.py"], symbols=["scripts/x.py::beta"]),
        ]})
        found = kinds(report)["unknown-symbol-overlap"]
        self.assertEqual(found["band"], "medium")
        self.assertEqual(found["holdIds"], [])

    def test_duplicate_goal_on_same_paths_reuses(self):
        purpose = "repair public chat trace binding"
        report = watch.classify({"head": HEAD, "sessions": [
            row("a", ["main/java/a.java"], purpose=purpose),
            row("b", ["main/java/a.java"], purpose=purpose,
                at="2026-11-29T03:00:00+00:00"),
        ]})
        found = kinds(report)["duplicate-goal"]
        self.assertEqual(found["action"], "reuse-existing")
        self.assertEqual(found["holdIds"], ["b"])

    def test_stale_base_blocks_integrate_only(self):
        report = watch.classify({"head": HEAD, "sessions": [
            row("old", ["scripts/x.py"], symbols=["scripts/x.py::alpha"],
                baseCommit=OLD),
            row("new", ["scripts/x.py"], symbols=["scripts/x.py::beta"],
                baseCommit=HEAD),
        ]})
        found = kinds(report)["stale-base"]
        self.assertEqual(found["band"], "severe")
        self.assertEqual(found["action"], "block-integrate")
        self.assertEqual(found["holdIds"], [])
        self.assertIn("parallel-functions", kinds(report))

    def test_shared_port_stays_medium_until_restart_authority(self):
        shared = watch.classify({"head": HEAD, "sessions": [
            row("a", ["scripts/a.py"], ports=[18180]),
            row("b", ["scripts/b.py"], ports=[18180]),
        ]})
        self.assertEqual(kinds(shared)["port-overlap"]["band"], "medium")
        self.assertEqual(shared["heldIds"], [])
        restart = watch.classify({"head": HEAD, "sessions": [
            row("a", ["scripts/a.py"], ports=[18180], resources=["restart"]),
            row("b", ["scripts/b.py"], ports=[18180],
                at="2026-11-29T04:00:00+00:00"),
        ]})
        self.assertEqual(kinds(restart)["port-overlap"]["band"], "high")
        self.assertEqual(restart["heldIds"], ["b"])

    def test_expired_owner_is_not_killed_or_released(self):
        dead = watch.classify({"head": HEAD, "sessions": [
            row("gone", ["scripts/x.py"], state="expired", pid=99, pidAlive=False),
        ]})
        alive = watch.classify({"head": HEAD, "sessions": [
            row("busy", ["scripts/x.py"], state="expired", pid=100, pidAlive=True),
        ]})
        unknown = watch.classify({"head": HEAD, "sessions": [
            row("mystery", ["scripts/x.py"], state="expired", pidAlive=None,
                confirmed=False),
        ]})
        self.assertEqual(kinds(dead)["recoverable-lease"]["action"], "report-only")
        self.assertEqual(kinds(alive)["unconfirmed-active"]["band"], "medium")
        self.assertEqual(kinds(unknown)["unconfirmed-active"]["action"], "report-only")
        actions = [item["action"] for report in (dead, alive, unknown) for item in report["findings"]]
        self.assertTrue(set(actions) <= {"report-only"})
        self.assertEqual(dead["heldIds"], [])
        self.assertEqual(alive["heldIds"], [])

    def test_disjoint_work_and_restart_restore(self):
        report = watch.classify({"head": HEAD, "sessions": [
            row("a", ["scripts/a.py"], symbols=["scripts/a.py::run"]),
            row("b", ["scripts/b.py"], symbols=["scripts/b.py::run"]),
        ]})
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["metrics"]["parallelPairs"], 1)
        report["observedAtUtc"] = "2026-11-29T05:00:00+00:00"
        with tempfile.TemporaryDirectory() as folder:
            first = watch.write_board(folder, report)
            second = watch.write_board(folder, report)
            restored = watch.restore(folder)
            self.assertEqual(first, second)
            self.assertEqual(restored["observedAtUtc"], report["observedAtUtc"])
            self.assertFalse(restored["comparedToPrevious"]["baseline"])
            self.assertEqual(restored["comparedToPrevious"]["conflictDelta"], 0)
            self.assertTrue((Path(folder) / "data/agent-handoff/coord-watch/events.jsonl").is_file())

    def test_apply_is_refused(self):
        done = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).with_name("agent_coord_watch.py")), "apply"],
            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 3)
        self.assertEqual(json.loads(done.stdout)["reason"], "auto-apply-disabled")

    def test_gather_marks_omitted_leases_and_skips_old_journals(self):
        now = watch.parse_time("2026-11-29T05:00:00+00:00")
        who = {
            "leases": [{
                "leaseId": "lease-1", "topic": "task-1", "targetPaths": ["scripts/a.py"],
                "lifecycle": "live", "status": "active", "ownerProcessId": 0,
                "ownerState": "unknown", "expiresAtUtc": "2026-11-29T06:00:00+00:00",
            }],
            "claims": [{"taskId": "task-1", "agent": "codex", "released": False}],
            "leasesOmitted": 2,
            "activeJournals": [
                {"taskId": "task-1", "agent": "codex", "purpose": "covered",
                 "plannedScope": ["scripts/a.py"], "updatedAtUtc": "2026-11-29T04:00:00+00:00"},
                {"taskId": "old", "agent": "codex", "purpose": "historical",
                 "plannedScope": ["scripts/z.py"], "updatedAtUtc": "2026-10-01T00:00:00+00:00"},
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            snapshot = watch.gather(folder, who=who, now=now, head=HEAD)
        self.assertEqual(snapshot["historicalJournals"], 1)
        self.assertIn("leases-omitted:2", snapshot["sourceErrors"])
        self.assertEqual([item["id"] for item in snapshot["sessions"]], ["lease-1"])
        self.assertTrue(snapshot["sessions"][0]["confirmed"])
        self.assertIsNone(snapshot["sessions"][0]["pid"])


if __name__ == "__main__":
    unittest.main()
