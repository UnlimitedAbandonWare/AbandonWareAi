#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/contracts.py."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch import contracts as c  # noqa: E402


class ContractsUnitTests(unittest.TestCase):
    def test_stat_and_stage_constants(self) -> None:
        self.assertEqual(len(c.STAT_NAMES), 8)
        self.assertEqual(len(c.PARTY_STAGES), 6)
        self.assertIn("pre_support", c.PARTY_STAGES)
        self.assertIn("recirculate", c.PARTY_STAGES)

    def test_priority_and_task_normalization(self) -> None:
        self.assertEqual(c.priority_to_int("P0"), 0)
        self.assertEqual(c.priority_to_int("critical"), 0)
        self.assertEqual(c.priority_to_int("P3"), 3)
        td = c.TaskDescriptor.normalize({
            "title": "Fix Chat Workflow",
            "access": "edit",
            "priority": "P0",
            "allowed_paths": ["main/java/com/example/lms/service/ChatWorkflow.java"],
            "goal": "repair workflow prompt build",
            "acceptance": ["gradlew test -> PASS"],
        })
        self.assertEqual(td.priority, 0)
        self.assertEqual(td.task_class, "java_core_edit")
        self.assertEqual(td.difficulty, "high")

    def test_capability_profile_roundtrip_and_posteriors(self) -> None:
        prof = c.AgentCapabilityProfile(
            agent_id="devin:swe-2-1-max",
            agent_family="devin",
            model="swe-2-1-max",
            role_archetype="worker",
            alpha=12.0,
            beta=4.0,
            cooldown_alpha=18.0,
            cooldown_beta=2.0,
        )
        self.assertAlmostEqual(prof.posterior_accept_mean(), 0.75)
        self.assertAlmostEqual(prof.cooldown_survival_mean(), 0.90)
        restored = c.AgentCapabilityProfile.from_dict(prof.to_dict())
        self.assertEqual(restored.agent_id, prof.agent_id)
        self.assertEqual(set(restored.stats), set(c.STAT_NAMES))

    def test_validate_jev_request_wire_blocks_zdr(self) -> None:
        ok_payload = {
            "model": c.JEV_MODEL_ID,
            "state": {"taskClass": "python_script_edit"},
            "questions": {"route_strategy": {"type": "choice", "instructions": "Pick"}},
            "providerOptions": {"gateway": {"only": ["typesafe-ai"]}},
        }
        self.assertEqual(c.validate_jev_request_wire(ok_payload), (True, "ok"))

        bad_zdr = {
            "model": c.JEV_MODEL_ID,
            "state": {},
            "questions": {"q": {"type": "boolean", "instructions": "?"}},
            "providerOptions": {"gateway": {"only": ["typesafe-ai"], "zeroDataRetention": False}},
        }
        ok, reason = c.validate_jev_request_wire(bad_zdr)
        self.assertFalse(ok)
        self.assertEqual(reason, "zdr_forbidden_on_hobby")

    def test_task_descriptor_preserves_web_packet_and_loadout_caps_three_skills(self) -> None:
        td = c.TaskDescriptor.normalize({
            "worker": "w-web",
            "title": "web packet task",
            "goal": "route /chat",
            "web_task_packet": {"schema": "awx.orch.web-task-packet.v1", "intent": "web_search", "effort": "high"},
        })
        self.assertEqual(td.metadata["web_task_packet"]["schema"], "awx.orch.web-task-packet.v1")
        lo = c.WeaponArtifactLoadout.from_dict({
            "loadout_id": "test",
            "agent_family": "codex",
            "stage": "burst_attack",
            "task_class": "java_core_edit",
            "skills": ["s1", "s2", "s1", "s3", "s4", "s5"],
        })
        self.assertEqual(lo.skills, ("s1", "s2", "s3"))


if __name__ == "__main__":
    unittest.main()
