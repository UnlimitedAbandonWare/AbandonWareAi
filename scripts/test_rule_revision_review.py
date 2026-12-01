import hashlib
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rule_revision_review import evaluate_revisions, plan_roles


class RuleRevisionReviewTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.original = self.root / "AGENTS.md"
        self.original.write_bytes(b"Original rule\n")
        self.anchor = {"source": "AGENTS.md", "line": 1,
                       "sha256": hashlib.sha256(b"Original rule").hexdigest()}

    def row(self, identifier, state="current", replaces=()):
        return {"id": identifier, "key": "worker.model", "scope": "desktop",
                "value": identifier, "state": state, "ref": self.anchor,
                "supersedes": list(replaces)}

    def evaluate(self, *rules):
        return evaluate_revisions(self.root, {"schemaVersion": 1, "rules": list(rules)})

    def test_proposal_keeps_effective_rule_and_original(self):
        out = self.evaluate(self.row("old"), self.row("new", "proposal", ["old"]))
        self.assertEqual(out["effective"], {"desktop/worker.model": "old"})
        self.assertEqual(out["edges"], [{"from": "old", "to": "new", "status": "REVIEW_REQUIRED"}])
        self.assertEqual(self.original.read_bytes(), b"Original rule\n")

    def test_verified_historical_record_has_explicit_edge(self):
        out = self.evaluate(self.row("old", "historical"), self.row("new", replaces=["old"]))
        self.assertEqual(out["edges"], [{"from": "old", "to": "new", "status": "SUPERSEDED"}])
        self.assertEqual(out["effective"], {"desktop/worker.model": "new"})

    def test_competing_current_rules_hold_and_stale_anchor_does_not_activate(self):
        self.assertEqual(self.evaluate(self.row("old"), self.row("next"))["effective"], {})
        contested = self.evaluate(self.row("old"), self.row("next"), self.row("proposal", "proposal", ["old"]))
        self.assertEqual(contested["rules"][-1]["status"], "HOLD")
        self.original.write_bytes(b"Changed independently\n")
        self.assertEqual(self.evaluate(self.row("old"))["effective"], {})

    def test_historical_fork_requires_review(self):
        review = self.evaluate(self.row("old", "historical"), self.row("one", "historical", ["old"]),
                               self.row("two", "historical", ["old"]), self.row("proposed", "proposal", ["old"]))
        self.assertEqual({edge["status"] for edge in review["edges"]}, {"HOLD"})
        self.assertEqual(review["rules"][-1]["status"], "HOLD")
        self.assertTrue(review["reviewRequired"])

    def test_explicit_proposal_cannot_bypass_effective_predecessor(self):
        old = self.row("old", "historical")
        active = self.row("active", replaces=["old"])
        invalid = self.row("invalid", "proposal", ["old"])
        implicit = self.row("implicit", "proposal")
        report = self.evaluate(old, active, invalid, implicit)
        self.assertEqual(report["rules"][-2]["status"], "HOLD")
        self.assertEqual(report["edges"][-1], {"from": "active", "to": "implicit", "status": "REVIEW_REQUIRED"})

    def test_cycle_and_cross_scope_edge_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate(self.row("a", "proposal", ["b"]), self.row("b", "proposal", ["a"]))
        different = self.row("new", "proposal", ["old"])
        different["scope"] = "elsewhere"
        with self.assertRaises(ValueError):
            self.evaluate(self.row("old"), different)

    def test_no_location_or_stored_approval_can_smuggle_authority(self):
        with self.assertRaises(ValueError):
            self.evaluate({**self.row("old"), "approvedBy": "worker"})
        with self.assertRaises(ValueError):
            self.evaluate({**self.row("old"), "ref": {**self.anchor, "source": "../AGENTS.md"}})


class RolePlanningTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 22, 6, 0, tzinfo=timezone.utc)
        self.runtime = {
            "generatedAtKst": "2026-11-22 14:59:00 KST",
            "live": {"freeRamGB": 12, "cpuPercent": 30, "devinHeadlessRuns": 4, "codexExecRuns": 1},
            "devinConfig": {"minFreeRamGB": 4, "cpuPegPercent": 80, "cpuSoftCapPercent": 90,
                            "minFreeRamForSoftCapGB": 4, "maxConcurrent": 5, "hardCapAbsolute": 20,
                            "softCap": 10, "perOwnerMax": 4, "maxStartsPerTick": 2,
                            "honorPoolTargetCap": False, "standingTargetDevin": 20},
            "codex": {"gateCodexDispatch": {"cap": 6, "cpuPeg": 101}},
        }
        self.roster = {
            "limits": {"devin": 20, "codex": 2}, "active": {"devin": 1, "codex": 1},
            "roles": [
                {"id": "review", "priority": 3, "eligible": ["codex"]},
                {"id": "discovery", "priority": 2, "eligible": ["devin", "codex"]},
                {"id": "drift", "priority": 1, "eligible": ["devin"]},
            ],
        }
        self.cooldown = {"checkedAtUtc": "2026-11-22T05:59:00Z", "cooldownUntilUtc": None, "active": False}

    def plan(self):
        return plan_roles(self.runtime, self.cooldown, self.roster, self.now, 30)

    def test_task_caps_and_live_capacity_both_apply(self):
        out = self.plan()
        self.assertEqual(out["available"], {"devin": 1, "codex": 1})
        self.assertEqual(out["assignments"], {"review": "codex", "discovery": "devin"})
        self.assertEqual(out["waiting"], ["drift"])

    def test_stale_and_cooldown_fail_closed_on_affected_lanes(self):
        self.cooldown["cooldownUntilUtc"] = "2026-11-22T06:15:00Z"
        self.cooldown["active"] = True
        self.assertEqual(self.plan()["assignments"], {"review": "codex"})
        self.runtime["generatedAtKst"] = "2026-11-22 10:00:00 KST"
        self.assertEqual(self.plan()["assignments"], {})

    def test_capacity_change_refills_without_global_configuration_change(self):
        self.runtime["live"]["devinHeadlessRuns"] = 1
        self.assertEqual(self.plan()["available"]["devin"], 2)
        self.assertEqual(self.plan()["assignments"]["drift"], "devin")
        self.runtime["live"]["cpuPercent"] = 85
        self.assertEqual(self.plan()["available"]["devin"], 0)

    def test_missing_gate_or_stale_cooldown_leaves_the_other_lane_available(self):
        self.runtime["codex"]["gateCodexDispatch"] = {"exists": False, "cap": None, "cpuPeg": None}
        self.assertEqual(self.plan()["assignments"], {"discovery": "devin"})
        self.runtime["codex"]["gateCodexDispatch"] = {"exists": True, "cap": 6, "cpuPeg": 101}
        self.cooldown["checkedAtUtc"] = "2026-11-22T05:10:00Z"
        self.assertEqual(self.plan()["assignments"], {"review": "codex"})

    def test_flexible_role_yields_its_preference_to_fill_a_specialist_slot(self):
        self.roster["roles"] = [{"id": "flex", "eligible": ["codex", "devin"], "priority": 3},
                                {"id": "judge", "eligible": ["codex"], "priority": 2}]
        self.assertEqual(self.plan()["assignments"], {"flex": "devin", "judge": "codex"})


if __name__ == "__main__":
    unittest.main()
