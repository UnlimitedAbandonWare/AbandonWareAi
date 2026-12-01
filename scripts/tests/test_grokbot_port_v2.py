#!/usr/bin/env python3
"""Focused tests for the grokbot port kit.

Covers (directive W4):
  P1  E/F profile sections keep their own ## headers through
      grokbot_port_v2.convert_facts + grokbot_bot_import v2 apply.
  P2  star lines under ## YYYY-MM-DD and extra-log "- <date>" dash lines
      parse to dated episode records.
  P3  secret-pattern allowlist: FAKE test values and the self-ask- skill
      prefix are allowlisted; a real-looking key is not.
  P4  importing the same converted source twice -> episodes_new == 0.

Run:  python -B -m unittest scripts.tests.test_grokbot_port_v2 -v
      python -B scripts/tests/test_grokbot_port_v2.py -v
"""
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest

SCRIPTS = str(pathlib.Path(__file__).resolve().parent.parent)
sys.path.insert(0, SCRIPTS)
import grokbot_bot_import as g          # noqa: E402
import grokbot_port_v2 as cv            # noqa: E402

FACTS = (
    "# Grok Bot profile comments\n"
    "# 출처: test fixture\n"
    "## A. 번호 규칙\n"
    "R1 말투: 한국어.\n"
    "## D. 새 규칙\n"
    "N1 [demo-1 도구] 규칙.\n"
    "## E. 2026-10-10 추가된 규칙\n"
    "N2 E절 고유 규칙.\n"
    "## 로그 (최근 기록)\n"
    "# 추출법 메모\n"
    "## 2026-10-06\n"
    "★ 20:2x PASTE_X_t_20261006.txt (1,234 B, sha12 aaaa1111bbbb) 첫 기록.\n"
    "- 19:0x 대시 줄은 episode가 아님.\n"
    "★ 방 abc123: sha12 없는 둘째 기록.\n"
    "## 공유 사용자 메모리\n"
    "U1 [profile] one.\n"
    "## F. 2026-10-11 마지막 추가 규칙\n"
    "N3 F절 고유 규칙.\n"
    "## G. 공유 사용자 메모리 추가분 (scope=user)\n"
    "U2 [extra] two.\n"
)

EXTRA_LOG = (
    "- 2026-10-10 16:2x: PASTE_Y_x_20261010.txt (9,228 B, a145299a1efe) 작업.\n"
    "- 2026-09-29: Jev 401 정리 기록.\n"
)


def write_v2(tmp: str, facts: str = FACTS, extra: str = EXTRA_LOG) -> str:
    src = os.path.join(tmp, "v2-import")
    for rel, text in cv.convert_facts(facts, extra).items():
        fp = os.path.join(src, *rel.split("/"))
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        with open(fp, "w", encoding="utf-8") as fh:
            fh.write(text)
    return src


def run_plan(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = g.main(argv)
    lines = [l for l in buf.getvalue().splitlines() if l.strip()]
    return code, json.loads(lines[-1])


class PortV2Test(unittest.TestCase):
    def test_p1_ef_sections_keep_own_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write_v2(tmp)
            profile = pathlib.Path(
                os.path.join(src, "memory", "MEMORY_PROFILE.md")
            ).read_text(encoding="utf-8")
            self.assertIn("## E. 2026-10-10 추가된 규칙", profile)
            self.assertIn("## F. 2026-10-11 마지막 추가 규칙", profile)
            _comments, sections = g.parse_profile_v2(profile)
            self.assertIn("E", sections)
            self.assertIn("F", sections)
            self.assertTrue(sections["E"]["title"].startswith("## E."))
            self.assertIn("N2 E절 고유 규칙.", sections["E"]["lines"])
            self.assertIn("N3 F절 고유 규칙.", sections["F"]["lines"])
            out = os.path.join(tmp, "out")
            code, _plan = run_plan(["--src", src, "--apply", "--out-root", out])
            self.assertEqual(code, 0)
            doc = pathlib.Path(
                os.path.join(out, "docs", "GROKBOT_BOT_RULES.md")
            ).read_text(encoding="utf-8")
            self.assertIn("## E. 2026-10-10 추가된 규칙", doc)
            self.assertIn("## F. 2026-10-11 마지막 추가 규칙", doc)

    def test_p2_star_lines_and_dates_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write_v2(tmp)
            files, _ = g.read_export(src)
            recs, skipped = g.collect_episodes_v2(files)
            self.assertEqual(skipped, 0)
            by_date = {}
            for r in recs:
                by_date.setdefault(r["date"], []).append(r)
            self.assertIn("2026-10-06", by_date)   # facts log block
            self.assertIn("2026-10-10", by_date)   # extra-log block
            self.assertIn("2026-09-29", by_date)
            ksts = {r["kst"] for r in by_date["2026-10-06"]}
            self.assertIn("20:2x", ksts)
            # "★16:2x:" (colon-terminated, extra-log shape) carries no kst
            # token -- V2_TIME_RE needs a trailing space; digest is unaffected
            ex = by_date["2026-10-10"]
            self.assertEqual(len(ex), 1)
            self.assertIsNone(ex[0]["kst"])
            self.assertEqual(ex[0]["sha12"], "a145299a1efe")
            self.assertEqual(len(recs), 4)

    def test_p3_allowlist_fake_and_self_ask(self):
        text = (
            "key = sk-" + "FAKE" * 6 + "\n"               # FAKE -> allowed
            "name: self-ask-2026" + "1011-port-kit-skill\n"  # boundary -> no hit
            "to" + "ken = self-ask-" + "x" * 20 + "\n"    # self-ask -> allowed
            "to" + "ken = sk-" + "a" * 30 + "\n"          # real shape -> hit
        )
        hits = cv.scan_text(text)
        # "self-ask-<slug>" never hits the sk- rule (left boundary), while a
        # key/token line mentioning self-ask stays allowlisted; the FAKE
        # canary is allowlisted; the long literal key is a real hit.
        self.assertEqual(len(hits), 3)
        allowed = [h for h in hits if h[2]]
        real = [h for h in hits if not h[2]]
        self.assertEqual(len(allowed), 2)
        self.assertEqual([h[0] for h in allowed], [1, 3])
        self.assertEqual(len(real), 1)
        self.assertEqual(real[0][0], 4)

    def test_p4_reimport_episodes_new_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write_v2(tmp)
            out = os.path.join(tmp, "out")
            code, plan1 = run_plan(["--src", src, "--apply", "--out-root", out])
            self.assertEqual(code, 0)
            self.assertEqual(plan1["episodes_new"], 4)
            code, plan2 = run_plan(["--src", src, "--apply", "--out-root", out])
            self.assertEqual(code, 0)
            self.assertEqual(plan2["episodes_new"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
