"""Resume output errors must not publish dangling receipts or truncate prior files."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

# [WHY 2026-10-25] `python -m unittest <path>.py` imports this file as a
# [WHY 2026-10-25] namespace-package member, so scripts/ never lands on
# [WHY 2026-10-25] sys.path; mirror work_journal.py's own insert to keep the
# [WHY 2026-10-25] module import working under every documented invocation.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import work_journal as wj


SCRIPT = Path(__file__).with_name("work_journal.py")


class ResumeOutputBoundaryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.task = "output-error-fixture"
        wj.open_journal(self.root, self.task, "fixture", "Synthetic output boundary", [])
        self.journal = self.root / wj.BASE / self.task / "journal.json"
        self.original_journal = self.journal.read_bytes()
        self.packet = self.root / "packet.json"
        self.card = self.root / "RESUME.md"

    def arguments(self, out="packet.json", card="RESUME.md", resume=True):
        args = ["handoff", "--root", str(self.root), "--task", self.task, "--out", out]
        if resume:
            args += ["--resume-card", card]
        return args

    def test_typed_checkpoint_survives_missing_stop_callback_and_prevents_replay(self):
        import agy_dot_relay

        task = "typed-recovery-fixture"
        done, active = "scripts/done.py", "scripts/active.py"
        (self.root / "scripts").mkdir()
        (self.root / done).write_text("verified", encoding="utf-8")
        (self.root / active).write_text("in progress", encoding="utf-8")
        wj.open_journal(self.root, task, "agy", "Resume both steps", [done, active])
        with patch.object(agy_dot_relay, "fast_git_anchor", return_value=("test", "a" * 40)), \
                patch.object(wj, "_step_evidence", return_value="b" * 64):
            wj.add_note(self.root, task, "verify", "Verified complete", [done], step="done",
                        state="DONE", owner="agy", cycle="verified-1")
            wj.add_note(self.root, task, "plan", "Registration recorded", [active],
                        step="active", state="ACTIVE", owner="devin", run_id="native-run-1")
            with self.assertRaisesRegex(wj.ck.CheckpointError, "completed-step-requires-new-id"):
                wj.add_note(self.root, task, "plan", "Duplicate request", [done],
                            step="done", state="PENDING", owner="codex")
            packet = wj.handoff(self.root, task)["desktopContinuity"]
        self.assertEqual(packet["interruption"], {})
        self.assertEqual(packet["reuse"], ["done"])
        self.assertEqual(packet["ready"], [])
        self.assertEqual(packet["actions"]["active"]["runId"], "native-run-1")
        self.assertEqual(packet["actions"]["active"]["action"], "PRESERVE_RUN")
        self.assertEqual(packet["steps"][0]["checkpointSha256"], "b" * 64)

    def cli(self, **kwargs):
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(SCRIPT),
                                 *self.arguments(**kwargs)], capture_output=True,
                                text=True, encoding="utf-8", timeout=30)
        self.assertEqual(self.original_journal, self.journal.read_bytes())
        self.assertEqual("", result.stderr)
        return result.returncode, json.loads(result.stdout)

    def entry(self, **kwargs):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", [str(SCRIPT), *self.arguments(**kwargs)]), (
                redirect_stdout(stdout)), redirect_stderr(stderr):
            code = wj.main()
        self.assertEqual(self.original_journal, self.journal.read_bytes())
        self.assertEqual("", stderr.getvalue())
        return code, json.loads(stdout.getvalue())

    def prior_outputs(self):
        self.packet.write_bytes(b"old-packet-sentinel\n")
        self.card.write_bytes(b"old-card-sentinel\n")

    def assert_io_error(self, result):
        code, stdout = result
        self.assertEqual(2, code)
        self.assertEqual({"status": "error", "reason": "journal-io-or-evidence-error"}, stdout)

    def assert_prior_outputs(self):
        self.assertEqual(b"old-packet-sentinel\n", self.packet.read_bytes())
        self.assertEqual(b"old-card-sentinel\n", self.card.read_bytes())
        self.assertEqual([], list(self.root.glob("*.tmp")))

    def test_N6_missing_card_parent_publishes_no_dangling_packet(self):
        result = self.cli(out="missing-parent-packet.json", card="new-card-directory/RESUME.md")
        self.assert_io_error(result)
        self.assertFalse((self.root / "missing-parent-packet.json").exists())
        self.assertFalse((self.root / "new-card-directory").exists())
        self.assertEqual([], list(self.root.glob("*.tmp")))

    def test_missing_card_parent_preserves_existing_packet(self):
        self.packet.write_bytes(b"old-packet-sentinel\n")
        self.assert_io_error(self.cli(card="new-card-directory/RESUME.md"))
        self.assertEqual(b"old-packet-sentinel\n", self.packet.read_bytes())
        self.assertFalse((self.root / "new-card-directory").exists())

    def test_missing_packet_parent_preserves_existing_card(self):
        self.card.write_bytes(b"old-card-sentinel\n")
        self.assert_io_error(self.cli(out="new-packet-directory/packet.json"))
        self.assertEqual(b"old-card-sentinel\n", self.card.read_bytes())
        self.assertFalse((self.root / "new-packet-directory").exists())
        self.assertEqual([], list(self.root.glob("*.tmp")))

    def test_partial_card_write_failure_preserves_prior_outputs(self):
        self.prior_outputs()
        original_open = Path.open
        root = self.root

        class PartialWrite:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.stream.close()

            def __getattr__(self, name):
                return getattr(self.stream, name)

            def write(self, data):
                self.stream.write(data[:4])
                self.stream.flush()
                raise OSError("synthetic interrupted card write")

        def interrupted_open(path, mode="r", *args, **kwargs):
            stream = original_open(path, mode, *args, **kwargs)
            if path.parent == root and path.name.startswith("RESUME.md") and any(x in mode for x in "wx"):
                return PartialWrite(stream)
            return stream

        with patch.object(Path, "open", interrupted_open):
            self.assert_io_error(self.entry())
        self.assert_prior_outputs()

    def test_packet_commit_failure_rolls_back_existing_card_atomically(self):
        self.prior_outputs()
        original_replace = os.replace

        def fail_packet(source, destination):
            if Path(destination) == self.packet:
                raise OSError("synthetic packet commit failure")
            return original_replace(source, destination)

        with patch.object(os, "replace", fail_packet):
            self.assert_io_error(self.entry())
        self.assert_prior_outputs()

    def test_packet_commit_failure_leaves_no_new_card_or_packet(self):
        original_replace = os.replace

        def fail_packet(source, destination):
            if Path(destination) == self.packet:
                raise OSError("synthetic packet commit failure")
            return original_replace(source, destination)

        with patch.object(os, "replace", fail_packet):
            self.assert_io_error(self.entry())
        self.assertFalse(self.packet.exists())
        self.assertFalse(self.card.exists())
        self.assertEqual([], list(self.root.glob("*.tmp")))

    def test_packet_is_committed_only_after_complete_atomic_card_replacement(self):
        self.prior_outputs()
        original_replace, original_open = os.replace, Path.open
        card_replacements, packet_replacements, direct_writes = [], [], []

        def observed_open(path, mode="r", *args, **kwargs):
            if path == self.card and any(x in mode for x in "wa"):
                direct_writes.append(mode)
            return original_open(path, mode, *args, **kwargs)

        def observed_replace(source, destination):
            if Path(destination) == self.card:
                card_replacements.append(Path(source))
            if Path(destination) == self.packet:
                packet_replacements.append(Path(source))
                receipt = json.loads(Path(source).read_text(encoding="utf-8"))["resumeCard"]
                self.assertEqual(receipt["sha256"], hashlib.sha256(self.card.read_bytes()).hexdigest())
                self.assertEqual(1, len(card_replacements))
                self.assertEqual(b"old-packet-sentinel\n", self.packet.read_bytes())
            return original_replace(source, destination)

        with patch.object(os, "replace", observed_replace), patch.object(Path, "open", observed_open):
            code, packet = self.entry()
        self.assertEqual(0, code)
        self.assertEqual([], direct_writes)
        self.assertEqual(1, len(packet_replacements))
        self.assertEqual(packet, json.loads(self.packet.read_text(encoding="utf-8")))
        self.assertEqual([], list(self.root.glob("*.tmp")))

    def test_unflagged_json_missing_parent_keeps_existing_error_contract(self):
        self.assert_io_error(self.cli(out="new-packet-directory/packet.json", resume=False))
        self.assertFalse((self.root / "new-packet-directory").exists())
        self.assertFalse(self.card.exists())


class ListCompactOutputTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def open(self, task, agent="fixture"):
        wj.open_journal(self.root, task, agent, "Synthetic compact fixture", ["scripts/x.py"])

    def close(self, task):
        wj.close_journal(self.root, task, "verified", "compact fixture done", touch_status=False)

    def cli(self, *extra):
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(SCRIPT),
                                 "list", "--root", str(self.root), *extra],
                                capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(0, result.returncode)
        self.assertEqual("", result.stderr)
        return result.stdout

    def test_compact_emits_one_pipe_line_per_journal(self):
        self.open("compact-fixture-a", agent="devin")
        self.open("compact-fixture-b", agent="grok")
        lines = self.cli("--compact").splitlines()
        self.assertEqual(2, len(lines))
        for line in lines:
            self.assertRegex(line, r"^[^|]+ \| [^|]+ \| [^|]+ \| files=\d+ \| updated=\S+$")
        self.assertTrue(any(line.startswith("compact-fixture-a | in_progress | devin | files=1 |")
                            for line in lines))
        self.assertTrue(any(line.startswith("compact-fixture-b | in_progress | grok | files=1 |")
                            for line in lines))

    def test_one_line_alias_matches_compact(self):
        self.open("compact-fixture-c")
        self.assertEqual(self.cli("--compact"), self.cli("--one-line"))

    def test_default_list_output_stays_json(self):
        self.open("compact-fixture-d")
        payload = json.loads(self.cli())
        self.assertEqual("awx.work_journal.list.v1", payload["schemaVersion"])
        self.assertEqual(1, len(payload["tasks"]))
        self.assertEqual("compact-fixture-d", payload["tasks"][0]["taskId"])

    def test_active_compact_with_no_active_journals_emits_marker(self):
        self.open("compact-fixture-e")
        self.close("compact-fixture-e")
        self.assertEqual(["ACTIVE_JOURNALS=0"], self.cli("--active", "--compact").splitlines())

    def test_active_compact_lists_only_in_progress(self):
        self.open("compact-fixture-f")
        self.open("compact-fixture-g")
        self.close("compact-fixture-g")
        lines = self.cli("--active", "--compact").splitlines()
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("compact-fixture-f |"))

    def test_compact_with_no_journals_emits_zero_marker(self):
        self.assertEqual(["JOURNALS=0"], self.cli("--compact").splitlines())


if __name__ == "__main__":
    unittest.main()
