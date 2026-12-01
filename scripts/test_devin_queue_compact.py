#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# scripts/devin_queue_compact.py 단위 테스트 (fixture는 임시 디렉터리, 실 큐 미접촉)
import importlib
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
qc = importlib.import_module("scripts.devin_queue_compact")


class DevinQueueCompactTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.queue = root / "devin.md"
        self.runs = root / "runs"
        self.inbox = root / "inbox"
        self.runs.mkdir()
        self.inbox.mkdir()

    def _brief(self, name, header_lines):
        p = self.inbox / name
        p.write_text("\n".join(header_lines) + "\n", encoding="utf-8")
        return p

    def _run_dir(self, name):
        (self.runs / name).mkdir()

    def _write_queue(self, lines, newline="\r\n"):
        self.queue.write_bytes(newline.join(lines).encode("utf-8"))

    def test_marks_ran_line_with_run_dir(self):
        self._brief("PASTE_DEVIN_alpha_20261020.txt", ["# brief", "status: QUEUED #2", "body"])
        self._run_dir("20261020-120000_PASTE_DEVIN_alpha_20261020_ab12cd34")
        self._write_queue([
            "# header",
            "- [ ] alpha task | PASTE_DEVIN_alpha_20261020.txt | P1 | GrokBot | open",
        ])
        plan = qc.scan_queue(self.queue, self.runs, self.inbox)
        self.assertEqual(plan.counts["ran"], 1)
        res = qc.apply_plan(plan)
        self.assertTrue(res["applied"])
        text = self.queue.read_text(encoding="utf-8")
        self.assertIn("- [x] alpha task", text)
        self.assertIn("auto: ran 20261020-120000_PASTE_DEVIN_alpha_20261020_ab12cd34", text)
        self.assertIn(".bak-qcompact-", res["backup"])

    def test_rerun_ok_stays_open(self):
        self._brief("PASTE_DEVIN_beta_20261021.txt", ["RERUN-OK reason: edited", "body"])
        self._run_dir("20261021-010203_PASTE_DEVIN_beta_20261021_0011aabb")
        self._write_queue(["- [ ] beta | PASTE_DEVIN_beta_20261021.txt | open"])
        plan = qc.scan_queue(self.queue, self.runs, self.inbox)
        self.assertEqual(plan.counts["rerun-ok"], 1)
        res = qc.apply_plan(plan)
        self.assertEqual(res["applied"], 0)
        self.assertIn("- [ ] beta", self.queue.read_text(encoding="utf-8"))

    def test_missing_brief_marked(self):
        self._write_queue(["- [ ] gone | PASTE_DEVIN_gone_20261019.txt | open"])
        plan = qc.scan_queue(self.queue, self.runs, self.inbox)
        self.assertEqual(plan.counts["missing-brief"], 1)
        qc.apply_plan(plan)
        text = self.queue.read_text(encoding="utf-8")
        self.assertIn(
            "- [x] gone | PASTE_DEVIN_gone_20261019.txt | open | auto: brief-missing",
            text,
        )

    def test_pending_and_done_untouched(self):
        self._brief("PASTE_DEVIN_gamma_20261022.txt", ["# brief", "status: QUEUED #9"])
        self._write_queue([
            "- [ ] gamma | PASTE_DEVIN_gamma_20261022.txt | open",
            "- [x] old | PASTE_DEVIN_old_20261010.txt | done",
            "- [ ] no brief line at all",
        ])
        plan = qc.scan_queue(self.queue, self.runs, self.inbox)
        self.assertEqual(plan.counts["open"], 2)
        self.assertEqual(plan.counts["brief"], 1)
        self.assertEqual(plan.counts["pending"], 1)
        res = qc.apply_plan(plan)
        self.assertEqual(res["applied"], 0)
        raw = self.queue.read_bytes()
        self.assertIn(b"- [ ] gamma", raw)
        self.assertIn(b"- [x] old", raw)

    def test_crlf_utf8_preserved(self):
        self._brief("PASTE_DEVIN_delta_20261023.txt", ["# t"])
        self._run_dir("20261023-101010_PASTE_DEVIN_delta_20261023_deadbeef")
        self._write_queue([
            "# \ud050 \ud5e4\ub354 \ud55c\uae00",
            "- [ ] delta | PASTE_DEVIN_delta_20261023.txt | open",
        ])
        plan = qc.scan_queue(self.queue, self.runs, self.inbox)
        qc.apply_plan(plan)
        raw = self.queue.read_bytes()
        self.assertIn(b"\r\n", raw)
        text = raw.decode("utf-8")
        self.assertIn("\ud050 \ud5e4\ub354", text)
        self.assertIn("auto: ran", text)

    def test_aborts_when_queue_changed(self):
        self._brief("PASTE_DEVIN_eps_20261024.txt", ["# t"])
        self._run_dir("20261024-101010_PASTE_DEVIN_eps_20261024_0badf00d")
        self._write_queue(["- [ ] eps | PASTE_DEVIN_eps_20261024.txt | open"])
        plan = qc.scan_queue(self.queue, self.runs, self.inbox)
        self._write_queue([
            "- [ ] eps | PASTE_DEVIN_eps_20261024.txt | open",
            "- [ ] concurrent append",
        ])
        res = qc.apply_plan(plan)
        self.assertFalse(res["applied"])
        self.assertTrue(res["aborted"])
        text = self.queue.read_text(encoding="utf-8")
        self.assertIn("- [ ] eps", text)
        self.assertIn("concurrent append", text)


if __name__ == "__main__":
    unittest.main()
