"""Queue conflict regression: pre-binding notes must be owned, foreign text must not."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selfimprove.prescribe import prescribe


def _rows(kind, count):
    return [{"id": f"{kind.lower()}-{index}", "type_id": kind,
             "session": f"s{index % 2}", "ts": f"2026-11-01T00:00:0{index}Z",
             "source_file": "sessions/x.jsonl", "line": index + 1}
            for index in range(count)]


def _legacy_note(kind, observed):
    return (f"# {kind}\n\nPENDING_CAUSAL_REPRODUCTION; source apply not authorized by this card.\n"
            f"Observed={observed}; source=sessions/old.jsonl:1\n"
            f"Candidate owner: evidence_needed; next: trace original failing command before proposing a source edit.\n")


class TestQueueConflict(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.output = self.root / "var/selfimprove"
        self.output.mkdir(parents=True)
        self.queue_dir = self.root / "data/agent-queue/selfimprove"
        self.queue_dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _card(self, result):
        return next(c for c in result["top"] if c["type_id"] == "UNCLASSIFIED")

    def test_legacy_selfauthored_note_updates(self):
        # Pre-binding tool output with stale counts is self-authored, not foreign.
        (self.queue_dir / "UNCLASSIFIED.md").write_bytes(
            _legacy_note("UNCLASSIFIED", 3118).encode("utf-8"))
        result = prescribe(self.root, _rows("UNCLASSIFIED", 2), self.output)
        card = self._card(result)
        self.assertEqual("WRITTEN", card["queue"]["status"])
        self.assertIn("Feedback binding: ",
                      (self.queue_dir / "UNCLASSIFIED.md").read_text(encoding="utf-8"))
        self.assertEqual("COMPLETE", result["queuePublication"]["status"])
        self.assertTrue(any((self.output / "queue-history").iterdir()))

    def test_foreign_content_stays_conflict(self):
        (self.queue_dir / "UNCLASSIFIED.md").write_text(
            "# UNCLASSIFIED\n\nhuman triage note, do not overwrite\n", encoding="utf-8")
        result = prescribe(self.root, _rows("UNCLASSIFIED", 2), self.output)
        card = self._card(result)
        self.assertEqual("CONFLICT", card["queue"]["status"])
        self.assertEqual("foreign-or-manually-modified-queue", card["queue"]["reason"])

    def test_tampered_binding_stays_conflict(self):
        # A binding-bearing file that fails self-auth must not fall back to legacy.
        text = (_legacy_note("UNCLASSIFIED", 5) +
                'Feedback binding: {"schema":"awx.selfimprove-queue.v1","owner":null,'
                '"candidateIds":[],"bodySha256":"deadbeef"}\n')
        (self.queue_dir / "UNCLASSIFIED.md").write_text(text, encoding="utf-8")
        result = prescribe(self.root, _rows("UNCLASSIFIED", 2), self.output)
        card = self._card(result)
        self.assertEqual("CONFLICT", card["queue"]["status"])
        self.assertEqual("foreign-or-manually-modified-queue", card["queue"]["reason"])


if __name__ == "__main__":
    unittest.main()
