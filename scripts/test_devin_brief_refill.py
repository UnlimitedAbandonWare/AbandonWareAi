"""test_devin_brief_refill.py - fake-tree tests for devin_brief_refill.py.

Fixture per brief: 5 free slots, 1 waiting brief, 2 recent PARTIAL digest
rows -> exactly 2 candidates, exactly 1 pinned-file overlap.
Eligibility split mirrors devin_dispatch.ps1 -Watch: QUEUED #n mark,
queue-file refs, auto-enqueue mtime window, already-ran name/hash,
hard status markers, DISPATCH GATE, scope_unproven.
Run: python -B scripts/test_devin_brief_refill.py  (expect PASS, exit 0)
"""
import datetime as dt
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devin_brief_refill as ref  # noqa: E402


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


class RefillFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="refilltest-")
        t = self.tmp
        self.cfg = os.path.join(t, "dispatch.config.json")
        self.locks = os.path.join(t, "locks")
        self.runs = os.path.join(t, "runs")
        self.dl = os.path.join(t, "downloads")
        self.queue = os.path.join(t, "devin.md")
        self.evergreen = os.path.join(t, "devin-evergreen.md")
        self.state = os.path.join(t, "state.json")
        self.index = os.path.join(t, "INDEX.md")
        self.chan = os.path.join(t, "GROK_DOT_CHANNEL.md")
        self.handoff = os.path.join(t, "agent-handoff")
        self.out = os.path.join(t, "out")
        for d in (self.locks, self.runs, self.dl, self.handoff, self.out):
            os.makedirs(d, exist_ok=True)

        _w(self.cfg, json.dumps({"maxConcurrent": 10}))
        # 5 active locks -> 10-5 = 5 free slots; _stale*/singleton excluded.
        for i in range(5):
            files = ["scripts/alpha.py"] if i == 0 else []
            _w(os.path.join(self.locks, "lock%d.json" % i),
               json.dumps({"files": files}))
        os.makedirs(os.path.join(self.locks, "_stale_20990101"))
        _w(os.path.join(self.locks, "_dispatch.singleton.lock"), "{}")
        _w(os.path.join(self.locks, "_stale_old.json"), "{}")

        # 1 waiting brief (QUEUED #n + proven write scope) + blocked cases:
        # already-ran (run dir + state.json name + state.json hash),
        # RETIRED header, folder-only 수정 허용 (scope_unproven).
        _w(os.path.join(self.dl, "PASTE_DEVIN_wait-one_20990101.txt"),
           "line1\nline2\n상태: QUEUED #3\n"
           "- 수정 허용: scripts/wait_one.py\nrest\n")
        _w(os.path.join(self.dl, "PASTE_DEVIN_has-run_20990101.txt"),
           "상태: QUEUED #9\n- 수정 허용: scripts/has_run.py\n")
        _w(os.path.join(self.dl, "PASTE_DEVIN_done_20990101.txt"),
           "상태: DONE\n")
        os.makedirs(os.path.join(
            self.runs, "20990101-010101_PASTE_DEVIN_has-run_20990101_ab12cd34"))

        # already-ran via state.json brief NAME (no run dir for this one).
        _w(os.path.join(self.dl, "PASTE_DEVIN_ran-name_20990101.txt"),
           "상태: QUEUED #7\n- 수정 허용: scripts/ran_name.py\n")
        # already-ran via state.json brief HASH.
        ran_hash_body = "상태: QUEUED #8\n- 수정 허용: scripts/ran_hash.py\n"
        _w(os.path.join(self.dl, "PASTE_DEVIN_ran-hash_20990101.txt"),
           ran_hash_body)
        ran_hash = hashlib.sha256(ran_hash_body.encode("utf-8")).hexdigest()
        # RETIRED header -> status_marker.
        _w(os.path.join(self.dl, "PASTE_DEVIN_retired_20990101.txt"),
           "상태: RETIRED\n- 수정 허용: scripts/retired.py\n")
        # folder-only 수정 허용 (no file w/ extension) -> scope_unproven.
        _w(os.path.join(self.dl, "PASTE_DEVIN_folderscope_20990101.txt"),
           "상태: QUEUED #4\n- 수정 허용: scripts/\n")
        _w(self.state, json.dumps({
            "installedAt": "2020-01-01T00:00:00+09:00",
            "runs": {
                "a" * 64: {"brief": os.path.join(
                    self.dl, "PASTE_DEVIN_ran-name_20990101.txt"),
                    "runDir": "runs\\x1"},
                ran_hash: {"brief": os.path.join(
                    self.dl, "PASTE_DEVIN_ran-hash_20990101.txt"),
                    "runDir": "runs\\x2"},
            }}))

        # queue file: 0 unchecked (one done line only)
        _w(self.queue, "- [x] finished item\n")
        _w(self.evergreen, "")

        # digest: 2 recent PARTIAL, 1 old PARTIAL (>48h), 1 DONE.
        now = dt.datetime.now()
        recent = now.strftime("%m-%d %H:%M")
        old = (now - dt.timedelta(days=10)).strftime("%m-%d %H:%M")
        _w(self.index, (
            "| when(KST) | agent | verdict | id | task | digest |\n"
            "|---|---|---|---|---|---|\n"
            "| %s | devin | PARTIAL | run-alpha-1 | fix scripts/alpha.py "
            "overlap case | data\\agent-digest\\x\\devin_a.md |\n"
            "| %s | codex | PARTIAL | run-beta-2 | fix scripts/beta.py "
            "no overlap | data\\agent-digest\\x\\codex_b.md |\n"
            "| %s | devin | PARTIAL | run-old-3 | old scripts/gamma.py "
            "| data\\agent-digest\\x\\devin_c.md |\n"
            "| %s | devin | DONE | run-done-4 | scripts/done.py "
            "| data\\agent-digest\\x\\devin_d.md |\n"
        ) % (recent, recent, old, recent))

        # channel: only an old BLOCKED line -> contributes nothing.
        _w(self.chan,
           "[2020-01-01 00:00 KST] devin -> grok | BLOCKED | old-task\n")

    def _argv(self):
        return [
            "--config", self.cfg, "--locks-dir", self.locks,
            "--runs-dir", self.runs, "--downloads-dir", self.dl,
            "--queue-file", self.queue, "--evergreen-file", self.evergreen,
            "--state-file", self.state,
            "--digest-index", self.index,
            "--channel-file", self.chan, "--handoff-dir", self.handoff,
            "--out-dir", self.out,
        ]

    def test_proposal_two_candidates_one_overlap(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ref.main(self._argv() + ["--json"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertNotIn("NO_REFILL", out)
        payload = json.loads(out[out.index("{"):])
        self.assertEqual(payload["freeSlots"], 5)
        self.assertEqual(payload["waiting"], 1)
        self.assertEqual(payload["waitingEligible"], 1)
        self.assertEqual(
            payload["queuedBriefs"], ["PASTE_DEVIN_wait-one_20990101.txt"])
        blocked = payload["waitingBlocked"]
        self.assertEqual(blocked.get("already_ran"), 3)
        self.assertEqual(blocked.get("status_marker"), 2)
        self.assertEqual(blocked.get("scope_unproven"), 1)
        cands = payload["candidates"]
        self.assertEqual(len(cands), 2)
        overlaps = [c for c in cands if c["overlap"]]
        self.assertEqual(len(overlaps), 1)
        self.assertIn("scripts/alpha.py", overlaps[0]["expectedFiles"])
        names = [c["id"] for c in cands]
        self.assertIn("run-alpha-1", names)
        self.assertIn("run-beta-2", names)
        self.assertNotIn("run-old-3", names)
        props = [f for f in os.listdir(self.out) if f.startswith("PROPOSAL_")]
        self.assertEqual(len(props), 1)
        with open(os.path.join(self.out, props[0]), encoding="utf-8") as f:
            body = f.read()
        self.assertIn("run-alpha-1", body)

    def test_no_refill_when_waiting_ge3(self):
        _w(self.queue, "- [ ] a\n- [ ] b\n- [ ] c\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ref.main(self._argv())
        self.assertEqual(rc, 0)
        self.assertIn("NO_REFILL", buf.getvalue())
        props = [f for f in os.listdir(self.out) if f.startswith("PROPOSAL_")]
        self.assertEqual(len(props), 0)

    def test_blocked_reasons_split(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ref.main(self._argv() + ["--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue()[buf.getvalue().index("{"):])
        blocked = payload["waitingBlocked"]
        self.assertEqual(blocked["already_ran"], 3)
        self.assertEqual(blocked["status_marker"], 2)
        self.assertEqual(blocked["scope_unproven"], 1)
        self.assertEqual(payload["waitingEligible"], 1)

    def test_rerun_ok_unblocks_ran_name(self):
        _w(os.path.join(self.dl, "PASTE_DEVIN_ran-name_20990101.txt"),
           "RERUN-OK try2\n상태: QUEUED #7\n- 수정 허용: scripts/ran_name.py\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ref.main(self._argv() + ["--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue()[buf.getvalue().index("{"):])
        self.assertEqual(payload["waitingBlocked"].get("already_ran"), 2)
        self.assertEqual(payload["waitingEligible"], 2)
        self.assertIn("PASTE_DEVIN_ran-name_20990101.txt",
                      payload["queuedBriefs"])

    def test_queue_ref_makes_unmarked_eligible(self):
        _w(self.queue, "- [ ] see PASTE_DEVIN_unmarked_20990101.txt\n")
        _w(os.path.join(self.dl, "PASTE_DEVIN_unmarked_20990101.txt"),
           "no status line\n- 수정 허용: scripts/unmarked.py\n")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ref.main(self._argv() + ["--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue()[buf.getvalue().index("{"):])
        self.assertIn("PASTE_DEVIN_unmarked_20990101.txt",
                      payload["queuedBriefs"])

    def test_no_refill_when_slots_lt3(self):
        for i in range(5, 9):
            _w(os.path.join(self.locks, "lock%d.json" % i), "{}")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ref.main(self._argv())
        self.assertEqual(rc, 0)
        self.assertIn("NO_REFILL", buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
