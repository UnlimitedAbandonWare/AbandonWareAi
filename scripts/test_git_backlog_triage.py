from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_scope_lease import CLAIM_SCHEMA
import git_backlog_triage as triage
from test_git_auto_commit_orchestrator import make_repo, write


class TriageTest(unittest.TestCase):
    def test_ownership_finds_own_claim_beyond_compact_limit(self):
        path = "scripts/owned.py"
        claims = [{"topic": f"older-{index}", "targets": [f"scripts/older{index}.py"]}
                  for index in range(32)]
        claims.append({"topic": "owned", "taskId": "task", "agent": "codex",
                       "targets": [path], "leaseLifecycle": "live"})

        def lease_tool(repo, script, args):
            self.assertEqual(script, "agent_scope_lease.py")
            full = "--all" in args
            return 0, {"claims": claims if full else claims[:32],
                       "claimsOmitted": 0 if full else 1, "leasesOmitted": 0,
                       "leaseCounts": {}, "leases": [{"topic": "owned",
                       "lifecycle": "live", "targetPaths": [path]}]}

        with tempfile.TemporaryDirectory() as tmp, patch.object(
                triage, "tool_json", side_effect=lease_tool):
            blocked, _, _ = triage.ownership(Path(tmp), "task", "codex")
        self.assertNotIn(path, blocked)
        self.assertIn("scripts/older31.py", blocked)

    def test_ownership_recovers_exact_claim_when_global_walk_omits_it(self):
        task, topic, owner = "late-task", "late-topic", "late-owner"
        path = "scripts/owned.py"
        lease = {"topic": topic, "lifecycle": "live", "targetPaths": [path],
                 "leaseId": "fixture-id", "taskIdHash": sha256(task.encode()).hexdigest(),
                 "ownerHash": sha256(owner.encode()).hexdigest()}
        report = {"leases": [lease], "claims": [], "leasesOmitted": 0, "claimsOmitted": 0,
                  "leaseCounts": {}}
        claim = {"schemaVersion": CLAIM_SCHEMA, "taskId": task,
                 "agent": "codex", "topic": topic, "ownerId": owner, "leaseId": "fixture-id"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(triage, "tool_json", return_value=(0, report)):
            repo = Path(tmp)
            claim_path = triage.claim_ref(task, topic)
            write(repo, claim_path, json.dumps(claim))
            self.assertNotIn(path, triage.ownership(repo, task, "codex")[0])
            write(repo, claim_path, json.dumps({**claim, "ownerId": "other-owner"}))
            self.assertIn(path, triage.ownership(repo, task, "codex")[0])

    def test_categorizes_foreign_staged_temp_and_bulk(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            write(repo, "scripts/local.py", "a=1")
            write(repo, "scripts/test_local.py", "a=1")
            rows = [{"path": f"docs/bulk/{n}.md", "status": " D", "deleted": True} for n in range(17)]
            rows += [{"path": path, "status": status, "deleted": False} for path, status in (
                ("scripts/foreign.py", " M"), ("scripts/local.py", " M"), ("scripts/test_local.py", " M"),
                ("run/output.py", " M"), ("scripts/staged.py", "M "), ("scripts/auth.json", " M"))]
            with (patch.object(triage, "exact_root", return_value=True),
                  patch.object(triage, "tracked_entries", return_value=rows),
                  patch.object(triage, "untracked_entries", return_value=([], {})),
                  patch.object(triage, "ownership", return_value=({"scripts/foreign.py"}, {}, 0))):
                report = triage.triage(repo)
            self.assertEqual(report["deferredBulkDelete"], 17)
            self.assertEqual(report["deferredForeignLease"], 1)
            self.assertEqual(report["excludedTempJunk"], 1)
            self.assertEqual(report["excludedProtected"], 1)
            self.assertEqual(report["deferredStagedOrUnmerged"], 1)
            self.assertEqual(report["safeUnits"][0]["paths"], ["scripts/local.py", "scripts/test_local.py"])
            self.assertTrue(report["safeUnits"][0]["verifyAvailable"])

    def test_bounded_windows_safe_walk(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp) / "repo")
            write(repo, ".gitignore", "scripts/ignored.py\n")
            for name in ("scripts/untracked.py", "scripts/ignored.py", "scripts/build/out.py",
                         "scripts/.secrets/blocked.py", "docs/guide.md", "docs/denied/ref.md",
                         "UsersnninnAppDataLocalTemp-do-not-open/temp.py"):
                write(repo, name, "sample")
            original = triage.os.scandir

            def guarded(directory):
                if Path(directory).name == "denied":
                    raise PermissionError
                return original(directory)

            with patch.object(triage.os, "scandir", side_effect=guarded):
                visible, stats = triage.untracked_entries(repo)
            self.assertEqual([r["path"] for r in visible], ["docs/guide.md", "scripts/untracked.py"])
            self.assertEqual(stats["inaccessibleDirectories"], 1)
            with patch.object(triage, "MAX_SCANNED", 1):
                _, bounded = triage.untracked_entries(repo)
            self.assertTrue(bounded["truncated"])


if __name__ == "__main__":
    unittest.main()
