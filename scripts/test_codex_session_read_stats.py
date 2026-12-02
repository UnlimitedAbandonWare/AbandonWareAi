import json
import os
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
    def test_omitted_upper_bound_keeps_discovered_files_with_clock_skew(self):
        from unittest.mock import patch
        with patch.object(m, 'session_ts', return_value=100.01), patch.object(m.time, 'time', return_value=100):
            result = m.scan(str(self.dir), 30, since_ts=0)
        self.assertEqual(result['totals']['sessions'], 1)
        self.assertIsNone(result['window']['until_utc'])

    def test_external_document_labels_do_not_expose_private_parent_names(self):
        for doc in ('INDEX.md', 'SKILL.md', 'AGENTS.md'):
            for prefix in ('C:/Users/synthetic-person/private-project/private-customer/',
                           'C:/Users/synthetic-person/private project/private-customer/',
                           '/home/synthetic-person/private-project/private-customer/'):
                with self.subTest(doc=doc, prefix=prefix):
                    labels = m.files_in('Get-Content ' + prefix + doc)
                    self.assertTrue(labels)
                    self.assertNotIn('private-', json.dumps(sorted(labels)))
                    self.assertNotIn('synthetic-person', json.dumps(sorted(labels)))
        labels = m.files_in('Get-Content /home/synthetic-person/private-project/docs/agents-rules/private-customer.md')
        self.assertTrue(labels)
        self.assertNotIn('private-customer', json.dumps(sorted(labels)))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        from unittest.mock import patch
        self.repo_patch = patch.object(m, 'REPO_ROOT', str(self.dir), create=True)
        self.repo_patch.start()
        for relative in ('.agents/skills/demo1-x/SKILL.md', 'x/SKILL.md'):
            doc = self.dir / relative
            doc.parent.mkdir(parents=True, exist_ok=True)
            doc.write_text('synthetic document', encoding='utf-8')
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
        self.repo_patch.stop()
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
        self.assertEqual(res["totals"]["sessions"], 2)
        self.assertEqual(res["coverage"]["invalid_records"], 2)
        self.assertEqual(res["coverage"]["sessions_with_token_snapshot"], 1)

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

    def test_overlapping_specs_scan_each_session_once(self):
        path = next(self.dir.glob("rollout-*.jsonl"))
        inputs = [str(self.dir), str(self.dir) + os.sep + ".", path.as_posix()]
        window = {"since_ts": 0, "until_ts": m.parse_ts("2026-10-19T00:00")}
        expected = m.scan(str(self.dir), 30, **window)
        self.assertEqual(m.scan(inputs, 30, **window), expected)
        self.assertEqual(expected["totals"]["sessions"], 1)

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

    def test_id_pairing_counts_every_call_without_misattributing_output(self):
        path = self.dir / "pairing.jsonl"
        path.write_text("\n".join([
            rec("response_item", type="custom_tool_call", input="Get-Content AGENTS.md"),
            rec("response_item", type="custom_tool_call", input="Get-Content x/SKILL.md"),
            rec("response_item", type="custom_tool_call_output", output="unpaired"),
            rec("response_item", type="function_call", call_id="d", arguments="AGENTS.md"),
            rec("response_item", type="function_call", call_id="d", arguments="x/SKILL.md"),
            rec("response_item", type="function_call_output", call_id="d", output="ambiguous"),
            rec("response_item", type="function_call", call_id="p", arguments="AGENTS.md AGENTS.md x/SKILL.md"),
            rec("response_item", type="function_call_output", call_id="p", output="abc"),
            rec("response_item", type="function_call", call_id="e", arguments="AGENTS.md"),
            rec("response_item", type="function_call_output", call_id="e", output=""),
            rec("response_item", type="function_call", call_id="m", arguments="AGENTS.md"),
        ]), encoding="utf-8")
        res = m.scan([str(path)], 1, since_ts=0, mode="occurrences")
        self.assertEqual(res["totals"]["calls"], 7)
        self.assertIn("all observed tool calls", res["units"]["totals.calls"])
        self.assertEqual(res["coverage"]["calls_without_unique_output"], 5)
        self.assertEqual(res["coverage"]["unpaired_outputs"], 2)
        self.assertEqual(res["totals"]["out_bytes"], 3)
        self.assertIn("uniquely paired outputs", res["units"]["totals.out_bytes"])
        self.assertEqual(res["files"]["AGENTS.md"]["out_bytes"], 3)
        self.assertEqual(res["files"]["x/SKILL.md"]["out_bytes"], 3)

    def test_shell_mode_ignores_nested_instructions_and_non_read_verbs(self):
        path = self.dir / "nested.jsonl"
        path.write_text("\n".join([
            rec("response_item", type="function_call", name="spawn_agent",
                arguments=json.dumps({"message": "Get-Content AGENTS.md"})),
            rec("response_item", type="function_call", name="exec_command",
                arguments=json.dumps({"cmd": "Get-Item AGENTS.md; echo AGENTS.md"})),
            rec("response_item", type="function_call", name="exec_command",
                arguments=json.dumps({"cmd": "Get-Content x/SKILL.md", "other": "AGENTS.md"})),
        ]), encoding="utf-8")
        res = m.scan([str(path)], 1, since_ts=0, mode="shell-read")
        self.assertEqual(list(res["files"]), ["x/SKILL.md"])

    def test_bounded_tail_marks_lost_prefix_and_invalid_suffix(self):
        path = self.dir / "newest.jsonl"
        call = rec("response_item", type="function_call", call_id="c", arguments="AGENTS.md")
        suffix = (call + '\n{"partial"').encode()
        path.write_bytes(b"x" * 1024 + b"\n" + suffix)
        res = m.scan([str(self.dir)], 1, since_ts=0, max_files=1, tail_bytes=len(suffix))
        self.assertEqual(res["coverage"]["eligible_sessions"], 2)
        self.assertEqual(res["coverage"]["selected_sessions"], 1)
        self.assertEqual(res["coverage"]["tail_cut_sessions"], 1)
        self.assertEqual(res["coverage"]["invalid_records"], 1)
        self.assertEqual(res["coverage"]["calls_without_unique_output"], 1)
        self.assertEqual(res["totals"]["calls"], 1)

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
