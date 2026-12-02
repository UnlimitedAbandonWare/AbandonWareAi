import concurrent.futures
import datetime as dt
import json
import os
import re
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import desktop_devin_exploration as exploration


SESSION = str(uuid.UUID(int=1))
TURN = str(uuid.UUID(int=2))
TURN_KEY = exploration.record_digest([SESSION, TURN])
TOPIC = "retrieval"
DESKTOP = {
    "AWX_DESKTOP_DEVIN_EXPLORATION": "1",
    "CODEX_APP_RUNTIME_CLI_PATH": "synthetic-desktop.exe",
}
LAST_SECOND = dt.datetime(2026, 11, 30, 23, 59, 59, tzinfo=exploration.SEOUL)


class QueueTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.free = Mock(return_value=True)
        self.launch = Mock()

    def enqueue(self, **changes):
        inputs = {
            "topic": TOPIC, "session": SESSION, "turn": TURN,
            "env": DESKTOP, "state": self.root / "claims",
            "free": self.free, "publish": self.launch, "now": lambda: LAST_SECOND,
        }
        return exploration.enqueue_turn(**(inputs | changes))

    def test_exact_three_dispatch_requests_and_durable_receipts(self):
        result = self.enqueue()
        self.assertEqual(result["status"], "queued")
        self.assertEqual(len(exploration.TEAMS), 4)
        self.assertEqual(self.launch.call_count, 3)
        self.free.assert_called_once_with()
        rows = result["queued"]
        self.assertEqual([row["lane"] for row in rows], list(exploration.LANES))
        self.assertEqual(len({row["sha256"] for row in rows}), 3)
        self.assertEqual(len({row["name"] for row in rows}), 3)
        for position, (call, row) in enumerate(zip(self.launch.call_args_list, rows), 1):
            packet = call.args[0]
            self.assertEqual(row["sha256"], exploration.digest(packet.body))
            self.assertRegex(row["name"], re.compile(
                r"^PASTE_DEVIN_agydesk-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}-\d+-\d{2}\.txt$"
            ))
            self.assertIn(b"\nAccess: read-only\n", packet.body)
            self.assertIn(f"QUEUED #{position}".encode(), packet.body)
            self.assertIn(exploration.TOPICS[TOPIC].encode(), packet.body)
            self.assertNotIn(SESSION.encode(), packet.body)
            self.assertNotIn(TURN.encode(), packet.body)
            self.assertLess(len(packet.body), 800)
        saved = self.root / "claims" / TURN_KEY / "receipt.json"
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), result)

    def test_concurrent_same_turn_only_enqueues_once_across_topics(self):
        with concurrent.futures.ThreadPoolExecutor(5) as pool:
            results = list(pool.map(lambda _: self.enqueue(), range(5)))
        self.assertEqual(sorted(row["status"] for row in results), ["duplicate"] * 4 + ["queued"])
        self.assertEqual(self.enqueue(topic="hooks")["status"], "duplicate")
        self.assertEqual(self.launch.call_count, 3)
        self.free.assert_called_once_with()

    def test_distinct_turn_can_enqueue_separately(self):
        first = self.enqueue()
        second = self.enqueue(turn=str(uuid.UUID(int=3)))
        self.assertEqual(second["status"], "queued")
        self.assertNotEqual(second["turn"], first["turn"])
        self.assertEqual(self.launch.call_count, 6)

    def test_scope_and_recursion_bypasses_do_not_probe(self):
        overrides = ({},
                     DESKTOP | {"CODEX_APP_RUNTIME_CLI_PATH": ""},
                     DESKTOP | {"AWX_AUTO_ROUTE_DISABLE": "1"},
                     *(DESKTOP | {marker: "1"} for marker in (*exploration.CHILD_MARKERS, "CI")))
        for environment in overrides:
            with self.subTest(environment=environment):
                self.assertEqual(self.enqueue(env=environment), {"status": "bypassed"})
        self.assertEqual(self.enqueue(topic="routing; private user input"), {"status": "bypassed"})
        self.assertEqual(self.enqueue(turn=""), {"status": "missing-turn-identity"})
        self.assertEqual(self.enqueue(session="untrusted raw text"), {"status": "missing-turn-identity"})
        self.assertFalse((self.root / "claims").exists())
        self.free.assert_not_called()
        self.launch.assert_not_called()

    def test_expiry_is_next_midnight_in_seoul(self):
        midnight = LAST_SECOND + dt.timedelta(seconds=1)
        for expired in (midnight, midnight.astimezone(dt.timezone.utc),
                        dt.datetime(2026, 11, 30, 23, 30, tzinfo=dt.timezone(dt.timedelta(hours=8))),
                        midnight.replace(tzinfo=None)):
            with self.subTest(expired=expired):
                self.assertEqual(self.enqueue(now=lambda: expired), {"status": "bypassed"})
        self.free.assert_not_called()
        self.launch.assert_not_called()

    def test_expiry_after_entitlement_probe_blocks_publication(self):
        moments = iter((LAST_SECOND, exploration.EXPIRES_AT))
        self.assertEqual(self.enqueue(now=lambda: next(moments))["status"], "expired")
        self.launch.assert_not_called()

    def test_unknown_free_entitlement_is_terminal_for_the_turn(self):
        self.free.side_effect = RuntimeError("models list failed")
        self.assertEqual(self.enqueue()["status"], "free-unverified")
        self.assertEqual(self.enqueue()["status"], "duplicate")
        self.free.assert_called_once_with()
        self.launch.assert_not_called()

    def test_truthy_paid_entitlement_cannot_publish(self):
        self.free.return_value = "Paid"
        self.assertEqual(self.enqueue()["status"], "free-unverified")
        self.launch.assert_not_called()

    def test_partial_publication_keeps_the_turn_fenced(self):
        self.launch.side_effect = [None, OSError("ambiguous second publication")]
        result = self.enqueue()
        self.assertEqual(result["status"], "queue-error")
        self.assertEqual(len(result["queued"]), 1)
        self.assertEqual(self.enqueue()["status"], "duplicate")
        self.assertEqual(self.launch.call_count, 2)

    def test_managed_inbox_publisher_exposes_only_complete_packets(self):
        inbox = self.root / "inbox"
        inbox.mkdir()
        result = self.enqueue(publish=lambda packet: exploration.publish_to_managed_queue(inbox, packet))
        self.assertEqual(result["status"], "queued")
        self.assertCountEqual((path.name for path in inbox.iterdir()), (row["name"] for row in result["queued"]))
        for row in result["queued"]:
            self.assertEqual(exploration.digest((inbox / row["name"]).read_bytes()), row["sha256"])

    def test_exact_three_simulated_launches_can_freeze_one_trial(self):
        def dispatch(lane, turn, sha256):
            index = launcher.call_count
            return exploration.LaneReceipt(
                lane, turn, sha256, str(uuid.UUID(int=index)), "PASS", 0,
                exploration.digest(f"runner evidence {index}".encode()),
            )

        launcher = Mock(side_effect=dispatch)
        queued = self.enqueue()
        launches = tuple(
            launcher(row["lane"], queued["turn"], row["sha256"]) for row in queued["queued"]
        )
        self.assertEqual(launcher.call_count, 3)
        self.assertEqual(len({row.invocation for row in launches}), 3)
        self.assertIsNotNone(exploration.freeze_trial(
            TOPIC, TURN_KEY, b"baseline", b"proposal", b"cases", launches,
        ))
        self.assertEqual(self.enqueue()["status"], "duplicate")

    @unittest.skipUnless(os.name == "nt", "Managed inbox publication is Windows-only")
    def test_existing_managed_brief_is_preserved(self):
        inbox = self.root / "inbox"
        inbox.mkdir()
        packet = exploration.packets(TOPIC, TURN_KEY)[0]
        already_queued = inbox / packet.name
        already_queued.write_bytes(b"existing managed brief")
        result = self.enqueue(publish=lambda candidate: exploration.publish_to_managed_queue(inbox, candidate))
        self.assertEqual(result["status"], "queue-error")
        self.assertEqual(result["queued"], [])
        self.assertEqual(already_queued.read_bytes(), b"existing managed brief")
        self.assertEqual(list(inbox.iterdir()), [already_queued])


class JudgmentTest(unittest.TestCase):
    def setUp(self):
        self.launches = tuple(
            exploration.LaneReceipt(packet.lane, TURN_KEY, packet.sha256, str(uuid.UUID(int=index)),
                                    "PASS", 0, self.evidence(index))
            for index, packet in enumerate(exploration.packets(TOPIC, TURN_KEY), 10)
        )
        self.trial = self.freeze()
        self.assertIsNotNone(self.trial)
        self.comparisons = tuple(self.comparison(order, index)
                                 for order, index in (("AB", 20), ("BA", 30)))
        self.approvals = self.approve(self.comparisons)

    def approve(self, comparisons):
        return tuple(
            exploration.SolApproval(str(uuid.UUID(int=index)), "gpt-6.2-sol",
                                    exploration.comparison_digest(comparisons), "APPROVE",
                                    0, self.evidence(index))
            for index in (40, 41)
        )

    @staticmethod
    def evidence(index):
        return exploration.digest(str(index).encode())

    def freeze(self, launches=None, baseline=b"before", proposal=b"after"):
        return exploration.freeze_trial(TOPIC, TURN_KEY, baseline, proposal, b"frozen cases",
                                        self.launches if launches is None else launches)

    def comparison(self, order, index):
        winner = "A" if self.trial.a == self.trial.proposal else "B"
        return exploration.Comparison(
            self.trial.sha256, order, winner, str(uuid.UUID(int=index)),
            self.evidence(index), "PASS", 0,
            tuple(exploration.BlindGeneration(
                label, sha256, self.trial.cases, self.trial.challenge(order, label),
                str(uuid.UUID(int=run)), "PASS", 0, self.evidence(run),
            ) for run, (label, sha256) in enumerate(self.trial.blind_inputs(order), index + 1)),
        )

    def promoted(self, comparisons=None, approvals=None, trial=None):
        return exploration.promotion_eligible(
            self.trial if trial is None else trial,
            self.comparisons if comparisons is None else comparisons,
            self.approvals if approvals is None else approvals,
            now=lambda: LAST_SECOND,
        )

    def test_frozen_trial_uses_two_blind_orders_and_two_sol_approvals(self):
        self.assertTrue(self.promoted())
        self.assertTrue(self.promoted(tuple(reversed(self.comparisons)), tuple(reversed(self.approvals))))
        self.assertEqual(self.trial.blind_inputs("AB"), tuple(reversed(self.trial.blind_inputs("BA"))))
        self.assertIsNone(self.freeze(proposal=b"before"))
        self.assertFalse(self.promoted(trial=self.freeze(proposal=b"changed after freezing")))
        self.assertFalse(exploration.promotion_eligible(
            self.trial, self.comparisons, self.approvals, now=lambda: exploration.EXPIRES_AT,
        ))

    def test_failed_missing_or_duplicate_managed_launches_cannot_freeze(self):
        first, second, third = self.launches
        bad_first = (replace(first, exit_code=1), replace(first, status="NOT_RUN"),
                     replace(first, brief_sha256="0" * 64),
                     replace(first, invocation=second.invocation),
                     replace(first, evidence_sha256=second.evidence_sha256))
        for row in bad_first:
            self.assertIsNone(self.freeze((row, second, third)))
        self.assertIsNone(self.freeze((second, third)))
        self.assertIsNone(self.freeze((second, second, third)))
        self.assertFalse(self.promoted(trial=replace(self.trial, launches=())))
        self.assertFalse(exploration.promotion_eligible(
            None, self.comparisons, self.approvals, now=lambda: LAST_SECOND,
        ))

    def test_failed_replayed_or_disagreeing_blind_evidence_cannot_promote(self):
        first, second = self.comparisons
        first_run, other_run = second.generations
        changed_rows = (
            replace(second, winner="A" if first.winner == "B" else "B"),
            replace(second, exit_code=1),
            replace(second, evaluation=first.evaluation),
            replace(second, generations=tuple(reversed(second.generations))),
            replace(second, generations=(replace(first_run, status="NOT_RUN"), other_run)),
            replace(second, generations=(replace(first_run, evidence_sha256=None), other_run)),
            replace(second, generations=(replace(first_run, challenge="0" * 64), other_run)),
            replace(second, generations=(replace(first_run, generation=first.generations[0].generation), other_run)),
        )
        for row in changed_rows:
            with self.subTest(row=row):
                comparisons = (first, row)
                self.assertFalse(self.promoted(comparisons=comparisons, approvals=self.approve(comparisons)))
        self.assertFalse(self.promoted(comparisons=(second,)))

    def test_missing_disagreeing_or_replayed_sol_receipt_cannot_promote(self):
        first, second = self.approvals
        bad_second = (
            replace(second, verdict="REJECT"), replace(second, exit_code=1),
            replace(second, model="swe-2-max"),
            replace(second, review=first.review),
            replace(second, evidence_sha256=first.evidence_sha256),
            replace(second, evidence_sha256=None),
            replace(second, evidence_sha256=self.comparisons[0].evidence_sha256),
            replace(second, comparison_sha256="0" * 64),
        )
        for row in bad_second:
            self.assertFalse(self.promoted(approvals=(first, row)))
        self.assertFalse(self.promoted(approvals=(first,)))


if __name__ == "__main__":
    unittest.main()
