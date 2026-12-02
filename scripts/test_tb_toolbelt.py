"""Offline contracts for toolbelt safety and truthful evidence."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


class ToolbeltContracts(unittest.TestCase):
    def load(self, name, path):
        self.assertTrue((ROOT / path).is_file(), f"missing toolbelt capability: {path}")
        return module(name, path)

    def test_trace_projection_excludes_prompts_and_credentials(self):
        m = self.load("trace_q", "tools/toolbelt/trace_q.py")
        projected = m.project({"requestId": "synthetic-1", "stage": "search",
                               "elapsedMs": 78000, "query": "private payload",
                               "authorization": "sensitive", "reasonCode": "rate_limit"})
        self.assertEqual(projected["elapsed_ms"], 78000)
        self.assertNotIn("private payload", json.dumps(projected))
        self.assertNotIn("sensitive", json.dumps(projected))

    def test_trace_sql_cannot_read_arbitrary_files_or_mutate(self):
        m = self.load("trace_q", "tools/toolbelt/trace_q.py")
        for sql in ("DROP TABLE events", "SELECT * FROM read_json_auto('private.json')",
                    "SELECT * FROM events; SELECT 1", "SELECT * FROM events -- comment"):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                m.validate_sql(sql)
        m.validate_sql("SELECT stage, count(*) FROM events GROUP BY stage")

    def test_trace_secret_paths_refused(self):
        m = self.load("trace_q", "tools/toolbelt/trace_q.py")
        for p in (".secrets/providers.json", ".env.local", "saved.auth.json", "state.json"):
            with self.subTest(path=p), self.assertRaises(ValueError):
                m.validate_input(Path(p))

    def test_coverage_absence_is_unobserved_and_uninstrumented_is_separate(self):
        m = self.load("coverage", "scripts/tb_changed_coverage.py")
        self.assertEqual(m.summarize({3, 4}, None)["status"], "NOT_OBSERVED")
        actual = m.summarize({3, 4, 5}, {3: 1, 4: 0})
        self.assertEqual(actual["executableChanged"], 2)
        self.assertEqual(actual["coveredChanged"], 1)
        self.assertEqual(actual["uninstrumentedChanged"], 1)
        self.assertEqual(actual["percent"], 50.0)

    def test_changed_lines_handles_deletion_and_multiple_hunks(self):
        m = self.load("coverage", "scripts/tb_changed_coverage.py")
        diff = "+++ b/main/java/a/A.java\n@@ -1,2 +1,3 @@\n keep\n-old\n+new\n+new2\n@@ -8 +9,0 @@\n-deleted\n"
        self.assertEqual(m.changed_lines(diff), {"main/java/a/A.java": {2, 3}})

    def test_bench_rejects_remote_and_unbounded_load(self):
        m = self.load("bench", "tools/toolbelt/chat_bench/bench.py")
        for url in ("https://abandonwareai.kro.kr", "http://127.0.0.1.evil:18180",
                    "http://user@127.0.0.1:18180", "http://localhost:18180"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                m.validate_target(url, 1, 10)
        for concurrency, requests in ((6, 10), (1, 61), (0, 1)):
            with self.assertRaises(ValueError):
                m.validate_target("http://127.0.0.1:18180", concurrency, requests)
        m.validate_target("http://127.0.0.1:18180", 1, 10)

    def test_browser_metadata_has_no_raw_body_or_auth(self):
        m = self.load("ui_smoke", "tools/toolbelt/ui_smoke.py")
        result = m.body_summary('data: {"reasonCode":"backend_unavailable","requestId":"synth-1","content":"private payload"}\n\n')
        self.assertEqual(result["reasonCodes"], ["backend_unavailable"])
        self.assertEqual(result["requestIds"], ["synth-1"])
        self.assertNotIn("private payload", json.dumps(result))

    def test_secret_report_does_not_return_secret_match(self):
        m = self.load("secret_scan", "tools/toolbelt/secret_scan.py")
        result = m.project_finding({"RuleID": "synthetic", "File": "a.java",
                                    "StartLine": 4, "Secret": "private payload", "Match": "private payload"})
        self.assertEqual(result, {"rule": "synthetic", "file": "a.java", "line": 4})

    def test_sse_failure_content_is_classified_without_returning_body(self):
        m = self.load("ui_smoke", "tools/toolbelt/ui_smoke.py")
        result = m.body_summary('data: {"type":"error","content":"backend_unavailable","requestId":"synth-2"}\n\n')
        self.assertIn("backend_unavailable", result["reasonCodes"])

    @unittest.skipUnless(importlib.util.find_spec("duckdb"), "duckdb not installed (ENV)")
    def test_duckdb_reads_real_metadata_and_preserves_missing_time(self):
        m = self.load("trace_q", "tools/toolbelt/trace_q.py")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            path.write_text('{"requestId":"synth","stage":"search","elapsedMs":78}\n'
                            '{"requestId":"synth","stage":"missing","query":"private payload"}\n', encoding="utf-8")
            result = m.query([path], "SELECT stage, elapsed_ms FROM events ORDER BY stage")
            self.assertEqual(result["rows"], [("missing", None), ("search", 78.0)])
            self.assertNotIn("private payload", json.dumps(result))

    def test_sse_phase_intervals_use_observed_transition_times(self):
        m = self.load("ui_smoke", "tools/toolbelt/ui_smoke.py")
        intervals = m.phase_intervals([{"stage":"started","atMs":10},
                                      {"stage":"waiting_for_default_model","atMs":1200},
                                      {"stage":"ok","atMs":79000}])
        self.assertEqual(intervals[1]["elapsedMs"], 77800)
        self.assertEqual(intervals[1]["stage"], "waiting_for_default_model-to-ok")

    def test_ui_trace_row_inherits_real_stream_request_id(self):
        m = self.load("trace_q", "tools/toolbelt/trace_q.py")
        rows = list(m.records({"cases":[{"firstBodyMs":80,"elapsedMs":100,
                    "streamMetadata":[{"requestId":"synth-stream"}]}]}))
        body = next(r for r in rows if r["stage"] == "ui-first-body")
        self.assertEqual(body["request_id"], "synth-stream")

    def test_logout_requires_successful_post_not_a_get_page(self):
        m = self.load("ui_smoke", "tools/toolbelt/ui_smoke.py")
        self.assertFalse(m.logout_observed([{"path":"/logout","method":"GET","httpStatus":404}]))
        self.assertTrue(m.logout_observed([{"path":"/logout","method":"POST","httpStatus":302}]))

    def test_deferred_security_is_distinct_from_a_failed_browser_probe(self):
        m = self.load("ui_smoke", "tools/toolbelt/ui_smoke.py")
        rows=[{"case":"invalid-account-admin","httpStatus":200,"protectionObserved":False},
              {"case":"valid-admin-login","status":"NOT_RUN"}]
        self.assertEqual(m.assess_auth(rows,False),"FAIL")
        self.assertEqual(m.assess_auth(rows,True),"DEFERRED_SECURITY")
        self.assertEqual(m.assess_auth(rows+[{"case":"auth-probe","status":"FAIL","failureClass":"TimeoutError"}],True),"FAIL")

    def test_browser_benchmark_cannot_pass_transport_only_or_partial_cases(self):
        m = self.load("bench", "tools/toolbelt/chat_bench/bench.py")
        row = {"status":"OBSERVED", "firstBodyMs":20, "elapsedMs":30,
               "completed":True, "httpStatus":200, "kind":"general"}
        result = m.assess_cases([row], 1)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["firstBodyMs"]["p50"], 20)
        for bad in ({**row,"firstBodyMs":None}, {**row,"completed":False},
                    {**row,"kind":"attachment","attachmentSentCount":0}):
            with self.subTest(row=bad):
                self.assertEqual(m.assess_cases([bad],1)["status"], "FAIL")
        self.assertEqual(m.assess_cases([row],2)["status"], "PARTIAL")

    def test_measured_failure_latency_is_preserved_without_becoming_a_pass(self):
        m = self.load("bench", "tools/toolbelt/chat_bench/bench.py")
        failed={"case":1,"status":"FAIL","firstBodyMs":20,"elapsedMs":30,
                "completed":True,"httpStatus":200,"kind":"attachment","holdObserved":True}
        result=m.assess_cases([failed],1)
        self.assertEqual(result["status"],"FAIL")
        self.assertEqual(result["successful"],0)
        self.assertEqual(result["firstBodyMsAllCases"],{"count":1,"p50":20,"p95":20})
        self.assertEqual(result["answerElapsedMsAllCases"]["count"],1)

    def test_resume_never_replays_an_observed_or_possibly_sent_chat(self):
        m = self.load("bench", "tools/toolbelt/chat_bench/bench.py")
        rows=[{"case":1,"status":"OBSERVED","elapsedMs":10},
              {"case":2,"status":"FAIL","elapsedMs":None,"httpStatus":None,"firstBodyMs":None},
              {"case":3,"status":"FAIL","elapsedMs":100,"httpStatus":None}]
        self.assertEqual(m.select_unsent_cases(rows,3), [1])
        for field,value in (("requestId","synthetic-request"),("ragRequested",False),
                            ("httpStatus",200),("firstBodyMs",0),("chatPosts",1)):
            with self.subTest(field=field):
                self.assertEqual(m.select_unsent_cases([rows[0],{**rows[1],field:value},rows[2]],3), [])
        with self.assertRaises(ValueError):
            m.select_unsent_cases([rows[0],rows[0]],2)


if __name__ == "__main__":
    unittest.main()
