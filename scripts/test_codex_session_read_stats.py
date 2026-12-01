import json
import tempfile
import unittest
from pathlib import Path

# [WHY 2026-10-25] `python -m unittest <path>` loads this file as a
# [WHY 2026-10-25] namespace-package member, so neither the checkout root nor
# [WHY 2026-10-25] scripts/ lands on sys.path; insert both so `scripts.*` and
# [WHY 2026-10-25] sibling imports resolve under every documented invocation.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_read_stats as m


def rec(t, **kw):
    return json.dumps({"type": t, "payload": kw})


class SessionReadStatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        f = self.dir / "rollout-2026-10-18T12-00-00-aaaa.jsonl"
        f.write_text("\n".join([
            rec("response_item", type="custom_tool_call", call_id="c1", name="exec",
                input='Get-Content AGENTS.md; Get-Content .agents\\skills\\demo1-x\\SKILL.md'),
            rec("response_item", type="custom_tool_call_output", call_id="c1", output="x" * 100),
            rec("response_item", type="custom_tool_call", call_id="c2", name="exec",
                input="Get-Content AGENTS.md"),
            rec("response_item", type="custom_tool_call_output", call_id="c2", output="y" * 200),
            rec("event_msg", type="token_count",
                info={"total_token_usage": {"input_tokens": 10, "output_tokens": 3}}),
            "not-json",
        ]), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_counts(self):
        res = m.scan(str(self.dir), 30, m.parse_ts("2026-10-18T00:00"), m.parse_ts("2026-10-19T00:00"))
        self.assertEqual(res["totals"]["sessions"], 1)
        self.assertEqual(res["files"]["AGENTS.md"]["reads"], 2)
        self.assertEqual(res["files"]["AGENTS.md"]["max_out"], 200)
        self.assertEqual(res["files"]["demo1-x/SKILL.md"]["reads"], 1)
        self.assertEqual(res["summary"]["agents_md_reads"], 2)
        self.assertEqual(res["summary"]["skill_md_reads_repo"], 1)
        self.assertEqual(res["totals"]["input_tokens"], 10)

    def test_locked_or_bad_file_skipped(self):
        bad = self.dir / "rollout-2026-10-18T13-00-00-bbbb.jsonl"
        bad.write_bytes(b"\xff\xfe\x00bad")
        res = m.scan(str(self.dir), 30, m.parse_ts("2026-10-18T00:00"), m.parse_ts("2026-10-19T00:00"))
        self.assertEqual(res["totals"]["sessions"], 2)  # bad parses as zero calls

    def test_modes(self):
        f = self.dir / "rollout-2026-10-18T14-00-00-cccc.jsonl"
        f.write_text("\n".join([
            rec("response_item", type="custom_tool_call", call_id="c3", name="exec",
                input="echo AGENTS.md AGENTS.md"),
            rec("response_item", type="custom_tool_call", call_id="c4", name="exec",
                input="Get-Content AGENTS.md; echo done"),
        ]), encoding="utf-8")
        a = [m.parse_ts("2026-10-18T00:00"), m.parse_ts("2026-10-19T00:00")]
        c = m.scan(str(self.dir), 30, *a, mode="calls")
        o = m.scan(str(self.dir), 30, *a, mode="occurrences")
        s = m.scan(str(self.dir), 30, *a, mode="shell-read")
        self.assertEqual(c["files"]["AGENTS.md"]["reads"], 4)
        self.assertEqual(o["files"]["AGENTS.md"]["reads"], 5)
        self.assertEqual(s["files"]["AGENTS.md"]["reads"], 3)
        self.assertEqual(s["files"]["demo1-x/SKILL.md"]["reads"], 1)

    def test_sessions_file_list(self):
        f = self.dir / "rollout-2026-10-18T14-00-00-dddd.jsonl"
        f.write_text(rec("response_item", type="custom_tool_call", call_id="c5",
                         name="exec", input="Get-Content AGENTS.md"),
                     encoding="utf-8")
        res = m.scan([str(f)], 30, m.parse_ts("2026-10-18T00:00"),
                     m.parse_ts("2026-10-19T00:00"))
        self.assertEqual(res["totals"]["sessions"], 1)
        self.assertEqual(res["files"]["AGENTS.md"]["reads"], 1)

    def test_function_call_arguments_scanned(self):
        # 새 롤아웃 포맷: function_call 은 input 대신 arguments(JSON 문자열)를 쓴다.
        f = self.dir / "rollout-2026-10-18T15-00-00-eeee.jsonl"
        f.write_text("\n".join([
            rec("response_item", type="function_call", call_id="f1", name="exec",
                arguments=json.dumps({"command": "Get-Content AGENTS.md"})),
            rec("response_item", type="function_call_output", call_id="f1",
                output="z" * 50),
        ]), encoding="utf-8")
        res = m.scan([str(f)], 30, m.parse_ts("2026-10-18T00:00"),
                     m.parse_ts("2026-10-19T00:00"))
        self.assertEqual(res["totals"]["calls"], 1)
        self.assertEqual(res["files"]["AGENTS.md"]["reads"], 1)

    def test_date_source_mtime(self):
        # 재개된 세션은 파일명 날짜가 오래됐지만 mtime 은 최신이다.
        import os
        f = self.dir / "rollout-2026-10-12T11-25-03-ffff.jsonl"
        f.write_text(rec("response_item", type="custom_tool_call", call_id="m1",
                         name="exec", input="Get-Content AGENTS.md"),
                     encoding="utf-8")
        recent = m.parse_ts("2026-10-31T12:00")
        os.utime(f, (recent, recent))
        win = [m.parse_ts("2026-10-30T00:00"), m.parse_ts("2026-11-01T00:00")]
        by_name = m.scan([str(f)], 30, *win, date_source="name")
        by_mtime = m.scan([str(f)], 30, *win, date_source="mtime")
        self.assertEqual(by_name["totals"]["sessions"], 0)
        self.assertEqual(by_mtime["totals"]["sessions"], 1)
        self.assertEqual(by_mtime["files"]["AGENTS.md"]["reads"], 1)


if __name__ == "__main__":
    unittest.main()
