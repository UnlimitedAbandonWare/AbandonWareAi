"""Telegram shipping against disposable bare Git repositories and optional bridge fixtures."""
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

import git_ship_telegram as ship
import test_git_ship_one_click_e2e as fixtures


BRANCH = fixtures.BRANCH
BRIDGE_ROOT = os.environ.get("GIT_TELEGRAM_BRIDGE_TEST_ROOT")


class TelegramShipTests(unittest.TestCase):
    # Reuse the existing Git-for-Windows fixture without inheriting unrelated tests.
    setUp_fixture = fixtures.OneClickE2E.setUp
    git = fixtures.OneClickE2E.git
    configure = fixtures.OneClickE2E.configure
    write = fixtures.OneClickE2E.write
    hook = fixtures.OneClickE2E.hook
    commit = fixtures.OneClickE2E.commit
    head = fixtures.OneClickE2E.head
    remote_head = fixtures.OneClickE2E.remote_head

    def setUp(self):
        self.setUp_fixture()
        self.write("configs/git-branch-context.json", json.dumps({"workBranch": BRANCH, "remote": "origin"}))
        self.base_sha = self.commit(self.repo, "Branch context fixture", "configs/git-branch-context.json")
        with patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            self.git(self.repo, "push", "origin", BRANCH, "HEAD:refs/heads/main")

    def approve(self, operation, paths):
        ship.create_approval(self.g, self.repo, operation, f"fixture-{operation}", paths)
        return int(time.time()) + 1

    def test_easy_ships_only_the_approved_content_and_deduplicates_across_reopen(self):
        self.write("scripts/eol.py", "x = 12\n")
        self.write("scripts/foreign.py", "x = 999\n")
        self.git(self.repo, "add", "--", "scripts/foreign.py")
        staged = self.git(self.repo, "ls-files", "--stage", "scripts/foreign.py")
        self.write("main/java/Example.java", "class Example { int unrelated; }\n")
        sent_at = self.approve("easy", ["scripts/eol.py"])

        result = ship.dispatch(self.g, self.repo, "easy", 101, sent_at, fixture=True)
        self.assertEqual(result["status"], "verified", result)
        self.assertEqual(result["remoteSha"], self.remote_head())
        self.assertEqual(self.git(self.remote, "diff-tree", "--no-commit-id", "--name-only", "-r", result["remoteSha"]), "scripts/eol.py")
        self.assertEqual(self.git(self.repo, "ls-files", "--stage", "scripts/foreign.py"), staged)
        self.assertIn("unrelated", (self.repo / "main/java/Example.java").read_text())
        for update_id in (101, 102):
            repeated = ship.dispatch(self.g, self.repo, "easy", update_id, sent_at, fixture=True)
            self.assertTrue(repeated["replay"], repeated)
            self.assertEqual(repeated["remoteSha"], self.remote_head())

    def test_main_executes_source_and_main_flows_and_links_the_verified_main(self):
        self.write("main/java/Example.java", "class Example { int approved; }\n")
        sent_at = self.approve("main", ["main/java/Example.java"])
        result = ship.dispatch(self.g, self.repo, "main", 201, sent_at, fixture=True)
        self.assertEqual(result["status"], "verified", result)
        self.assertEqual(result["remoteSha"], self.git(self.remote, "rev-parse", "refs/heads/main"))
        self.assertIn("int approved", self.git(self.remote, "show", "main:main/java/Example.java"))
        self.assertIn("int approved", self.git(self.remote, "show", f"{BRANCH}:main/java/Example.java"))
        self.assertIn(f"/commit/{result['remoteSha']}", ship.render(result))

    def test_changed_or_held_approval_does_not_publish_partial_selection(self):
        self.write("scripts/eol.py", "x = 12\n")
        self.write("scripts/foreign.py", "x = 34\n")
        sent_at = self.approve("easy", ["scripts/eol.py", "scripts/foreign.py"])
        self.git(self.repo, "add", "--", "scripts/foreign.py")
        result = ship.dispatch(self.g, self.repo, "easy", 301, sent_at, fixture=True)
        self.assertEqual(result["reason"], "approved-path-held-or-changed", result)
        self.assertEqual((self.head(), self.remote_head()), (self.base_sha, self.base_sha))

    def test_locked_candidate_blob_must_match_exact_approval(self):
        self.write("scripts/eol.py", "x = 12\n")
        sent_at = self.approve("easy", ["scripts/eol.py"])
        path = self.repo / ship.STATE / "selection.json"
        card = json.loads(path.read_bytes())
        card["blobs"]["scripts/eol.py"] = "a" * 40
        path.write_text(json.dumps(card), encoding="utf-8")
        result = ship.dispatch(self.g, self.repo, "easy", 350, sent_at, fixture=True)
        self.assertEqual(result["reason"], "approved-content-changed", result)
        self.assertEqual((self.head(), self.remote_head()), (self.base_sha, self.base_sha))

    def test_bot_replay_during_lock_and_process_interruption_never_start_engine(self):
        sent_at = self.approve("easy", [])
        with ship.concurrency.ShipLock(self.repo, timeout_s=0, lock_paths=ship.LOCK), \
                patch.object(ship, "execute", side_effect=AssertionError("must not start")):
            result = ship.dispatch(self.g, self.repo, "easy", 401, sent_at, fixture=True)
            self.assertEqual(result["reason"], "git-operation-active")
        with patch.object(ship, "execute", side_effect=RuntimeError("simulated process loss")):
            with self.assertRaises(RuntimeError):
                ship.dispatch(self.g, self.repo, "easy", 401, sent_at, fixture=True)
        for update_id in (401, 402):
            with patch.object(ship, "execute", side_effect=AssertionError("must not restart")):
                result = ship.dispatch(self.g, self.repo, "easy", update_id, sent_at, fixture=True)
                self.assertEqual(result["reason"], "interrupted-review-required")
        closed = ship.reconcile(self.g, self.repo, "fixture-easy", self.base_sha, self.base_sha, self.base_sha)
        self.assertEqual(closed["reason"], "reconciled-locally")

    def test_old_command_and_secret_change_stay_local(self):
        self.write("scripts/eol.py", 'api_key = "' + "sk-" + "Z" * 36 + '"\n')
        sent_at = self.approve("easy", ["scripts/eol.py"])
        with self.assertRaisesRegex(ship.git_ship.ShipError, "request-predates-approval"):
            ship.dispatch(self.g, self.repo, "easy", 500, sent_at - 1, fixture=True)
        result = ship.dispatch(self.g, self.repo, "easy", 501, sent_at, fixture=True)
        self.assertEqual(result["status"], "held", result)
        self.assertEqual(self.remote_head(), self.base_sha)
        self.assertNotIn("Z" * 36, ship.render(result))

    def test_signal_never_links_a_stale_checkpoint(self):
        current = {"state": "published", "branch": BRANCH, "sourceSha": self.base_sha}
        context = "a" * 40
        git_read = self.g.try_out
        with patch.object(ship, "remote_tip", side_effect=(self.base_sha, self.base_sha, context, self.base_sha)), \
                patch.object(self.g, "try_out", side_effect=lambda args: json.dumps(current) if args[0] == "show" else git_read(args)):
            result = ship.status(self.g, self.repo, signal=True, fixture=True)
        self.assertEqual(result["contextState"], "current", result)
        self.assertTrue(result["contextUrl"].endswith(f"/blob/{context}/CHECKPOINT.json"))
        current["sourceSha"] = "b" * 40
        with patch.object(ship, "remote_tip", return_value=context), patch.object(self.g, "try_out", return_value=json.dumps(current)):
            stale = ship.checkpoint(self.g, self.repo, BRANCH, self.base_sha, fixture=True)
        self.assertEqual(stale, {"contextState": "stale-or-unverified"})

    @unittest.skipUnless(BRIDGE_ROOT, "installed bridge fixture path required")
    def test_bridge_inbound_and_reply_with_real_bare_remote(self):
        from types import SimpleNamespace

        sys.path.insert(0, BRIDGE_ROOT)
        self.addCleanup(sys.path.pop, 0)
        from bridge.bridge import Bridge
        from bridge.config import MODE_LIVE
        from bridge.git_ship import GitCommands
        from bridge.journal import MemoryJournal, SENT
        from bridge.transport import MockSender

        owner = frozenset({17})
        config = SimpleNamespace(mode=MODE_LIVE, allowlist=owner, token_ready_for_policy=lambda: True)
        sender, journal = MockSender(), MemoryJournal()
        bridge = Bridge(config, None, None, sender, journal)
        outcomes = []

        def run(action, uid, sent_at):
            result = ship.dispatch(self.g, self.repo, action, uid, sent_at, fixture=True)
            outcomes.append(result)
            return ship.render(result)

        bridge.git_commands = GitCommands(run=run)
        for update_id, action, text in ((811, "easy", "easy fixture"), (812, "main", "main fixture")):
            self.write("docs/telegram.md", text + "\n")
            sent_at = self.approve(action, ["docs/telegram.md"])
            update = TelegramIngressTests().case(f"/git_{action}", date=sent_at, update_id=update_id)
            [decision] = bridge._accept_batch([update])
            self.assertEqual(decision.action, "git")
            bridge.git_commands.jobs["write"][0].join(timeout=45)
            bridge.git_commands.deliver(bridge)
            self.assertEqual(journal.state(update_id), SENT)
            result = outcomes[-1]
            self.assertEqual(result["status"], "verified", result)
            self.assertEqual(result["remoteSha"], self.git(self.remote, "rev-parse", result["branch"]))
            self.assertEqual(sender.sent[-1]["text"], ship.render(result))
        self.write("docs/telegram.md", "held fixture\n")
        sent_at = self.approve("easy", ["docs/telegram.md"])
        self.git(self.repo, "add", "--", "docs/telegram.md")
        bridge._accept_batch([TelegramIngressTests().case("/git_easy", date=sent_at, update_id=813)])
        bridge.git_commands.jobs["write"][0].join(timeout=45)
        bridge.git_commands.deliver(bridge)
        self.assertEqual(journal.state(813), SENT)
        self.assertIn("approved-path-held-or-changed", sender.sent[-1]["text"])


@unittest.skipUnless(BRIDGE_ROOT, "installed bridge fixture path required")
class TelegramIngressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, BRIDGE_ROOT)
        cls.addClassCleanup(sys.path.pop, 0)

    def case(self, text, *, user=17, chat=17, date=None, update_id=900):
        return {"update_id": update_id, "message": {"chat": {"type": "private", "id": chat},
                "from": {"id": user}, "date": int(time.time()) if date is None else date, "text": text}}

    def test_owner_only_fixed_commands_and_async_result(self):
        from types import SimpleNamespace
        from bridge import journal
        from bridge.config import MODE_LIVE
        from bridge.git_ship import GitCommands
        from bridge.policy import classify_update

        allow = frozenset({17})
        for update in (self.case("/git_easy", user=18), self.case("/git_easy", chat=18),
                       self.case("/git_main C:/tmp"), self.case("/git_easy && dir")):
            self.assertEqual(classify_update(update, allowlist=allow).action, "deny")
        replies = []
        service = SimpleNamespace(config=SimpleNamespace(mode=MODE_LIVE, allowlist=allow),
                                  journal=journal.MemoryJournal(),
                                  _safe_send=lambda *args, **_: replies.append(args[1]) or True)
        commands = GitCommands(run=lambda action, uid, date: f"fixture {action} {uid}")
        update = self.case("/git_main")
        commands.submit(service, classify_update(update, allowlist=allow), update)
        commands.jobs["write"][0].join(timeout=2)
        commands.deliver(service)
        self.assertEqual(replies[-1], "fixture main 900")
        self.assertEqual(service.journal.state(900), journal.SENT)
        stale = self.case("/git_easy", date=int(time.time()) - 301, update_id=901)
        commands.submit(service, classify_update(stale, allowlist=allow), stale)
        self.assertEqual(service.journal.state(901), journal.REFUSED)


if __name__ == "__main__":
    unittest.main()
