import unittest, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import lens_evidence_guard as g

BRIEF_LENS = "## 2. 범위\n- 수정 허용: main/resources/static/assets/display/meta/receiver.js\n- 변경 금지: chat.js\n"
BRIEF_OTHER = "- 수정 허용: scripts/foo.py\n- 변경 금지: main/resources/static/assets/display/meta/index.html\n"


class T(unittest.TestCase):
    def test_brief_detect(self):
        self.assertTrue(g.brief_touches_lens(BRIEF_LENS))
        self.assertFalse(g.brief_touches_lens(BRIEF_OTHER))  # deny-list mention only

    def test_allow_paragraph_only(self):
        t = "- 수정 허용: data/agent-handoff/x/ 아래만\n\n## 3. 작업\nW1. receiver.js:331 capLines 읽기\n"
        self.assertFalse(g.brief_touches_lens(t))

    def test_not_touched_passthrough(self):
        self.assertEqual(g.decide("DONE", False, [])[0], "DONE")

    def test_done_without_evidence_downgrades(self):
        self.assertEqual(g.decide("DONE", True, [])[0], "PARTIAL_LENSVV")

    def test_source_only_downgrades(self):
        ev = [{"path": "x", "gate": "SOURCE_ONLY_PASS(...)", "sizes": ["600x600"]}]
        self.assertEqual(g.decide("DONE", True, ev)[0], "PARTIAL_LENSVV")

    def test_live_pass_keeps_done(self):
        ev = [{"path": "x", "gate": "LIVE_PASS", "sizes": ["600x600"]}]
        self.assertEqual(g.decide("DONE", True, ev)[0], "DONE")

    def test_live_pass_wrong_size(self):
        ev = [{"path": "x", "gate": "LIVE_PASS", "sizes": ["640x350"]}]
        self.assertEqual(g.decide("DONE", True, ev)[0], "PARTIAL_LENSVV")

    def test_channel_done_downgrades(self):
        self.assertEqual(g.decide("CHANNEL_DONE", True, [])[0], "PARTIAL_LENSVV")

    def test_never_upgrades(self):
        ev = [{"path": "x", "gate": "LIVE_PASS", "sizes": ["600x600"]}]
        self.assertEqual(g.decide("FAILED", True, ev)[0], "FAILED")

    # lensattr-20261019
    def test_context_sibling_bullet_not_allowed(self):
        t = ("- 수정 허용 (Allowed files): the ledger dir only (patch built on %TEMP% copy)\n"
             "- Live call cap 0.\n"
             "- Codex judge-batch11 is landing on the live tree: meta\\receiver.js, meta\\index.html\n")
        self.assertFalse(g.brief_touches_lens(t))

    def test_bullet_label_child_list(self):
        t = "- 수정 허용(예산, 정확한 목록):\n  - main/resources/static/assets/display/meta/receiver.js\n- other\n"
        self.assertTrue(g.brief_touches_lens(t))

    def test_heading_label(self):
        t = "## 수정 허용\n수정 허용: main\\resources\\static\\assets\\display\\meta\\index.html\n## Acceptance\n"
        self.assertTrue(g.brief_touches_lens(t))

    def test_plain_label_bullets(self):
        t = "수정 허용:\n- scripts/foo.py\n- main/resources/static/assets/display/meta/receiver.js\n받는 이: Devin\n"
        self.assertTrue(g.brief_touches_lens(t))

    def test_midline_label_ignored(self):
        t = "W3. 이 run에서 수정 허용 범위 밖: meta/receiver.js 읽기만\n"
        self.assertFalse(g.brief_touches_lens(t))

    def test_run_mentions_lens(self):
        self.assertTrue(g.run_mentions_lens("files main/resources/static/assets/display/meta/receiver.js", []))
        self.assertFalse(g.run_mentions_lens("files ChatApiController.java; STATUS: DONE", []))

    # lensguard-staged-20261101: d1 misfire fix
    def test_marker_body_only(self):
        t = ("# DISPATCH HEADER\n- 수정 허용: assets\\display\\meta\\receiver.js\n"
             "---- BRIEF FOLLOWS ----\n- 수정 허용: scripts/foo.py\n- 변경 금지: main\\**\n")
        self.assertFalse(g.brief_touches_lens(t))

    def test_english_forbidden_in_allow_list(self):
        t = ("수정 허용:\n- scripts/foo.py\n- Forbidden edits: main\\resources\\static\\assets\\display\\meta\\receiver.js\n")
        self.assertFalse(g.brief_touches_lens(t))

    def test_forbidden_brief_mtime_done(self):
        # (a) forbid-only brief + no own lens change -> mtime hits foreign -> DONE kept
        body = ("- 수정 허용 (Allowed files): the ledger dir only\n"
                "- 변경 금지 (Forbidden edits, read-only): main\\** on the live tree (incl. assets\\display\\**)\n")
        self.assertFalse(g.brief_touches_lens(body))
        self.assertTrue(g.brief_forbids_lens(body))
        att, un = g.filter_attributed(
            ["main/resources/static/assets/display/meta/receiver.js"], False, body,
            "audit receiver.js:335 statusLine; STATUS: DONE", [])
        self.assertEqual(att, [])
        self.assertEqual(un, ["main/resources/static/assets/display/meta/receiver.js"])
        self.assertEqual(g.decide("DONE", bool(att), [])[0], "DONE")

    def test_forbidden_main_star_english(self):
        body = "- Forbidden edits (read-only): main\\** and src\\test\\** on the live tree\n"
        self.assertTrue(g.brief_forbids_lens(body))

    def test_allowed_lens_changed_no_evidence(self):
        # (b) lens allowed + changed + no evidence -> PARTIAL_LENSVV kept
        att, un = g.filter_attributed(
            ["main/resources/static/assets/display/meta/receiver.js"], True, BRIEF_LENS,
            "files meta/receiver.js", [])
        self.assertEqual(att, ["main/resources/static/assets/display/meta/receiver.js"])
        self.assertEqual(g.decide("DONE", bool(att) or g.brief_touches_lens(BRIEF_LENS), [])[0],
                         "PARTIAL_LENSVV")

    def test_no_forbid_scope_keeps_attribution(self):
        # brief without lens-forbid scope: existing stdout-mention attribution stays
        body = "- 수정 허용: scripts/foo.py\n"
        att, un = g.filter_attributed(
            ["main/resources/static/assets/display/meta/receiver.js"], False, body,
            "wrote main/resources/static/assets/display/meta/receiver.js", [])
        self.assertEqual(att, ["main/resources/static/assets/display/meta/receiver.js"])
        self.assertEqual(un, [])


if __name__ == "__main__":
    unittest.main()
