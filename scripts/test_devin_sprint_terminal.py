"""Exercise sprint lifecycle methods without importing or dispatching the fleet."""
import ast
from pathlib import Path
import time
from typing import Any, Dict, List, Optional
import unittest

SOURCE = Path(__file__).with_name("devin_3h_max_loop.py")

def isolated_manager():
    tree = ast.parse(SOURCE.read_bytes(), filename=str(SOURCE))
    manager = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                   and node.name == "Devin3HLoopManager")
    manager.body = [node for node in manager.body if isinstance(node, ast.FunctionDef)
                    and node.name in {"_classify_terminal", "_tick_pending"}]
    names = {"TERMINAL_OK_STATUSES", "TERMINAL_BAD_STATUSES", "PENDING_RESOLVE_TICKS", "SPAWN_GRACE_SEC", "FINISH_GRACE_SEC"}
    constants = [node for node in tree.body if isinstance(node, ast.Assign)
                 and any(isinstance(target, ast.Name) and target.id in names for target in node.targets)]
    active = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "is_run_active")
    ns = dict(time=time, List=List, Dict=Dict, Any=Any, Optional=Optional)
    exec(compile(ast.Module(body=[*constants, active, manager], type_ignores=[]), str(SOURCE), "exec"), ns)
    return ns[manager.name], ns

class SprintTerminalTests(unittest.TestCase):
    def setUp(self):
        cls, self.ns = isolated_manager()
        self.manager = cls()
        self.manager.pending_sprints = {1: {"seenActive": True, "absentTicks": 0, "dispatchedAt": time.time()}}
        self.manager._pending_prefix = lambda _: "fixture-1"
        self.manager.sprints_done = []
        self.manager.consec_dispatch_failures = 0
        self.manager.sprint_failures = 0
        self.manager.dispatch_failures = 0
        self.manager.log = lambda _: None

    def ticks(self, rows, multiplier=1):
        for _ in range(self.ns["PENDING_RESOLVE_TICKS"] * multiplier):
            self.manager._tick_pending(rows)

    def test_disappearance_without_terminal_receipt_retains_slot(self):
        self.ticks([], 4)
        self.assertEqual([], self.manager.sprints_done)
        self.assertIn(1, self.manager.pending_sprints)
        self.assertEqual(0, self.manager.consec_dispatch_failures)

    def test_later_terminal_receipt_resolves_retained_slot(self):
        self.ticks([], 3)
        self.ticks([{"brief": "fixture-1", "status": "passed", "_stale": True}])
        self.assertEqual(["Sprint-1:DONE"], self.manager.sprints_done)
        self.assertFalse(self.manager.pending_sprints)

    def test_failed_terminal_still_counts_failure(self):
        self.ticks([{"brief": "fixture-1", "status": "failed", "_stale": True}])
        self.assertEqual(["Sprint-1:FAILED"], self.manager.sprints_done)
        self.assertEqual(1, self.manager.sprint_failures)

    def test_running_sprint_stays_pending(self):
        self.ticks([{"brief": "fixture-1", "status": "running"}])
        self.assertEqual([], self.manager.sprints_done)
        self.assertIn(1, self.manager.pending_sprints)

    def test_failed_probe_does_not_advance(self):
        self.ticks(None)
        self.assertEqual(0, self.manager.pending_sprints[1]["absentTicks"])
        self.assertEqual([], self.manager.sprints_done)

    def test_foreign_terminal_does_not_release_this_slot(self):
        self.ticks([{"brief": "foreign-2", "status": "passed", "_stale": True}], 4)
        self.assertEqual([], self.manager.sprints_done)
        self.assertIn(1, self.manager.pending_sprints)

    def test_never_seen_launch_keeps_existing_grace_failure(self):
        self.manager.pending_sprints[1].update(seenActive=False, dispatchedAt=time.time() - self.ns["SPAWN_GRACE_SEC"] - 1)
        self.ticks([])
        self.assertEqual(["Sprint-1:LAUNCH_UNCONFIRMED"], self.manager.sprints_done)
        self.assertEqual(1, self.manager.dispatch_failures)

    def test_elapsed_grace_cannot_turn_missing_receipt_into_success(self):
        grace = self.ns.get("FINISH_GRACE_SEC", self.ns["SPAWN_GRACE_SEC"])
        self.manager.pending_sprints[1]["dispatchedAt"] = time.time() - grace - 1
        self.ticks([])
        self.assertNotIn("Sprint-1:DONE", self.manager.sprints_done)
        if not self.manager.pending_sprints:
            self.assertEqual(["Sprint-1:FINISH_UNCONFIRMED"], self.manager.sprints_done)
            self.assertEqual(1, self.manager.sprint_failures)

if __name__ == "__main__":
    unittest.main()
