"""Fixture-dict coverage for coop_verify.foreign_product_journal.

Pure gate only — no Gradle, no store, no live leases. A not-released journal
whose plannedScope names ChatWorkflow.java or chat.js must yield
SKIP_FOREIGN_JOURNAL; every other input yields PROCEED.
"""
import importlib.util
from pathlib import Path
import sys
import unittest


SCRIPT = Path(__file__).with_name("coop_verify.py")
SPEC = importlib.util.spec_from_file_location("coop_verify", SCRIPT) if SCRIPT.exists() else None
CV = importlib.util.module_from_spec(SPEC) if SPEC else None
if SPEC:
    sys.modules.setdefault("coop_verify", CV)
    SPEC.loader.exec_module(CV)


def journal(scope, **kw):
    record = {"taskId": "fixture-task", "agent": "foreign",
              "plannedScope": scope, "status": "in_progress",
              "endedAtUtc": None}
    record.update(kw)
    return record


class ForeignProductJournalTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(CV, "coop_verify helper is not implemented")

    def test_live_journal_naming_chatworkflow_skips(self):
        j = journal(["main/java/com/example/lms/service/ChatWorkflow.java",
                     "src/test/java"])
        self.assertEqual(CV.foreign_product_journal([j]),
                         CV.SKIP_FOREIGN_JOURNAL)
        self.assertEqual(CV.foreign_product_journal([j]),
                         "SKIP_FOREIGN_JOURNAL")

    def test_live_journal_naming_chat_js_skips(self):
        j = journal(["main/resources/static/assets/chat/chat.js"])
        self.assertEqual(CV.foreign_product_journal([j]),
                         "SKIP_FOREIGN_JOURNAL")

    def test_windows_separator_and_casefold_still_skip(self):
        for scope in ([r"main\java\com\example\lms\service\ChatWorkflow.java"],
                      ["main/java/com/example/lms/service/CHATWORKFLOW.JAVA"],
                      ["main/resources/static/CHAT.JS"]):
            with self.subTest(scope=scope):
                self.assertEqual(CV.foreign_product_journal([journal(scope)]),
                                 "SKIP_FOREIGN_JOURNAL")

    def test_basename_match_never_substring(self):
        for scope in (["web/chat.js.map"], ["src/MyChatWorkflow.java"],
                      ["docs/ChatWorkflow.java.md"]):
            with self.subTest(scope=scope):
                self.assertEqual(CV.foreign_product_journal([journal(scope)]),
                                 "PROCEED")

    def test_released_journals_proceed(self):
        released = [
            journal(["a/ChatWorkflow.java"], status="closed",
                    endedAtUtc="2026-11-25T00:00:00+00:00"),
            journal(["a/chat.js"], status="closed"),
            journal(["a/chat.js"], status=None, state="RELEASED"),
            journal(["a/chat.js"], status=None,
                    endedAtUtc="2026-11-25T00:00:00+00:00"),
        ]
        for j in released:
            with self.subTest(journal=j):
                self.assertEqual(CV.foreign_product_journal([j]), "PROCEED")

    def test_live_signal_beats_stray_end_marker(self):
        j = journal(["a/chat.js"],
                    endedAtUtc="2026-11-25T00:00:00+00:00")
        self.assertEqual(CV.foreign_product_journal([j]),
                         "SKIP_FOREIGN_JOURNAL")

    def test_unknown_status_stays_live_and_skips(self):
        for status in (None, "", "mystery"):
            with self.subTest(status=status):
                j = journal(["a/chat.js"], status=status)
                self.assertEqual(CV.foreign_product_journal([j]),
                                 "SKIP_FOREIGN_JOURNAL")

    def test_mixed_journals_only_live_product_scope_skips(self):
        closed = journal(["a/ChatWorkflow.java"], status="closed",
                         endedAtUtc="2026-11-25T00:00:00+00:00")
        live_other = journal(["scripts/coop_verify.py"])
        live_product = journal(["main/resources/static/chat.js"])
        self.assertEqual(
            CV.foreign_product_journal([closed, live_other]), "PROCEED")
        self.assertEqual(
            CV.foreign_product_journal([closed, live_product]),
            "SKIP_FOREIGN_JOURNAL")

    def test_scope_given_as_string_skips(self):
        j = journal("main/resources/static/chat.js")
        self.assertEqual(CV.foreign_product_journal([j]),
                         "SKIP_FOREIGN_JOURNAL")

    def test_empty_and_scopeless_inputs_proceed(self):
        cases = [None, [], [{}], ["not-a-dict", None], [journal([])],
                 [journal(None)],
                 [journal(["main/java/com/example/lms/service"])]]
        for journals in cases:
            with self.subTest(journals=journals):
                self.assertEqual(CV.foreign_product_journal(journals),
                                 "PROCEED")


if __name__ == "__main__":
    unittest.main()
