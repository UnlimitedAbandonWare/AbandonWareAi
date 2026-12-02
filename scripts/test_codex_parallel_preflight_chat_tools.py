"""CT13: pure chat_tool_collisions — chat tool paths appearing in journal
plannedScope. Fixture dicts only; no filesystem, journals or network touched."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import codex_parallel_preflight as PF


class ChatToolCollisions(unittest.TestCase):
    """Two fixture journals: a desktop peer scoping two chat tools directly,
    and a fleet peer scoping one chat tool plus an unrelated dir."""
    JOURNALS = [
        {"schemaVersion": "awx.work_journal.v1", "taskId": "desk-peer-1",
         "status": "in_progress",
         "plannedScope": ["scripts/chat_patch_verify_cycle.py",
                          "scripts/vibe_chat_refresh.py"]},
        {"schemaVersion": "awx.work_journal.v1", "taskId": "fleet-peer-1",
         "status": "in_progress",
         "plannedScope": ["scripts/chat_public_browser_verify.mjs",
                          "docs/agents-rules/"]},
    ]

    def test_two_fixture_journals_default_tools(self):
        hits = PF.chat_tool_collisions(self.JOURNALS, None)
        self.assertEqual(hits, ["chat_patch_verify_cycle.py",
                                "chat_public_browser_verify.mjs",
                                "vibe_chat_refresh.py"])
        self.assertNotIn("main_chat_target_probe.py", hits)

    def test_default_argument_and_generator_input(self):
        # tool_paths omitted entirely + a generator journal iterable.
        hits = PF.chat_tool_collisions(iter(self.JOURNALS))
        self.assertEqual(hits, ["chat_patch_verify_cycle.py",
                                "chat_public_browser_verify.mjs",
                                "vibe_chat_refresh.py"])

    def test_explicit_tool_paths_and_dir_scope(self):
        self.assertEqual(
            PF.chat_tool_collisions(self.JOURNALS,
                                    ["main_chat_target_probe.py"]), [])
        # A bare planned-scope dir collides with the scripts-resident tools.
        all_four = PF.chat_tool_collisions(
            [{"plannedScope": ["scripts"]}], None)
        self.assertEqual(all_four, sorted(PF.DEFAULT_CHAT_TOOL_PATHS))

    def test_no_collision_and_junk(self):
        self.assertEqual(PF.chat_tool_collisions([], None), [])
        self.assertEqual(
            PF.chat_tool_collisions([{"plannedScope": ["docs/"]}], None), [])
        self.assertEqual(
            PF.chat_tool_collisions(["not-a-dict", {"plannedScope": None}],
                                    None), [])


if __name__ == "__main__":
    unittest.main()
