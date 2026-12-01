"""D05 regression: exercise real summary/main logic with synthetic DB responses only.

The existing sibling test module is an unchanged canonical preimage. These tests
catch the faulty rows=None -> [] -> measured zero -> healthy branch, including
the main path with only its DB transport replaced. No DB or provider is called.
"""
import contextlib
import copy
from decimal import Decimal
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("job_receipt_inspect.py")
SPEC = importlib.util.spec_from_file_location("c5_job_receipt_inspect", SCRIPT)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)
ARTIFACT_ROOT = SCRIPT.parent
ZERO = {
    "stateCounts": {"ok": True, "rows": []},
    "typeCounts": {"ok": True, "rows": []},
    "stuckRunning": {"ok": True, "rows": []},
    "outcomeUnknown": {"ok": True, "rows": []},
    "failed": {"ok": True, "rows": []},
    "ttlCandidates": {"ok": True, "rows": []},
    "callbackCounts": {"ok": True, "rows": []},
    "receiptCounts": {"ok": True, "rows": []},
    "receiptOrphans": {"ok": True, "rows": [{"CNT": 0}]},
    "resultOrphans": {"ok": True, "rows": [{"CNT": 0}]},
}

COUNT_GROUPS = {
    "stateCounts": ({"STATE": "FAILED"}, ("totalJobs",), ("stateCounts", "FAILED")),
    "typeCounts": ({"JOB_TYPE": "fixture", "STATE": "FAILED"}, ("jobTypeCounts",),
                   ("jobTypeCounts", "fixture", "FAILED")),
    "ttlCandidates": ({"STATE": "SUCCEEDED"}, ("ttlCandidates", "total"),
                       ("ttlCandidates", "total")),
    "callbackCounts": ({"CALLBACK_STATE": "NONE"}, ("callbackCounts",),
                         ("callbackCounts", "NONE")),
    "receiptCounts": ({"RECEIPT_STATE": "PERSISTED"}, ("receipts", "byState"),
                       ("receipts", "byState", "PERSISTED")),
    "receiptOrphans": ({}, ("receipts", "orphanReceipts", "count"),
                         ("receipts", "orphanReceipts", "count")),
    "resultOrphans": ({}, ("receipts", "orphanResults", "count"),
                        ("receipts", "orphanResults", "count")),
}


class QueryErrorsTest(unittest.TestCase):
    def setUp(self):
        ARTIFACT_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="c5-query-errors-", dir=ARTIFACT_ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)

    def main_payload(self, results, *, fixture):
        out = self.work / "inspect.json"
        args = ["--root", str(self.work), "--json-out", str(out),
                "--now-ms", "1700000000000", "--jdbc-url-env", "C5_SYNTHETIC_JDBC"]
        if fixture:
            path = self.work / "fixture.json"
            path.write_text(json.dumps({"queries": results}), encoding="utf-8")
            args += ["--fixture", str(path)]
            transport = contextlib.nullcontext()
        else:
            # main checks file existence; this path is never executed because
            # the transport alone is replaced below. SQL construction is real.
            args += ["--db-agent", str(Path(__file__).resolve())]
            keys = {sql: key for key, sql in MOD.build_queries(1700000000000, 50).items()}

            def synthetic_query(root, db_agent, sql, env, h2_file, timeout):
                return copy.deepcopy(results[keys[sql]])

            transport = patch.object(MOD, "run_db_agent_query", side_effect=synthetic_query)
        with patch.dict(MOD.os.environ, {}, clear=True), transport, contextlib.redirect_stdout(io.StringIO()):
            code = MOD.main(args)
        return code, json.loads(out.read_text(encoding="utf-8"))

    def test_successful_zero_is_still_healthy(self):
        summary = MOD.summarize(copy.deepcopy(ZERO), 50)
        self.assertEqual("healthy", summary["verdict"])
        self.assertEqual(0, summary["totalJobs"])
        self.assertEqual(0, summary["stuck"]["count"])
        self.assertEqual(0, summary["failed"]["count"])
        self.assertIs(True, summary.get("complete"))
        self.assertIs(True, summary["stuck"].get("observed"))
        self.assertIs(True, summary["failed"].get("observed"))

    def test_each_failed_query_is_unknown_instead_of_zero(self):
        unknown_field = {
            "stateCounts": ("totalJobs",),
            "typeCounts": ("jobTypeCounts",),
            "stuckRunning": ("stuck", "count"),
            "outcomeUnknown": ("outcomeUnknown", "exhausted"),
            "failed": ("failed", "count"),
            "ttlCandidates": ("ttlCandidates", "total"),
            "callbackCounts": ("callbackCounts",),
            "receiptCounts": ("receipts", "byState"),
            "receiptOrphans": ("receipts", "orphanReceipts", "count"),
            "resultOrphans": ("receipts", "orphanResults", "count"),
        }
        for key, field in unknown_field.items():
            with self.subTest(query=key):
                results = copy.deepcopy(ZERO)
                results[key] = {"ok": False, "rows": None, "error": "synthetic-query-error"}
                summary = MOD.summarize(results, 50)
                self.assertEqual("unknown", summary["verdict"])
                self.assertIs(False, summary.get("complete"))
                value = summary
                for part in field:
                    value = value[part]
                self.assertIsNone(value)

    def test_failed_stuck_and_failed_queries_are_not_observed(self):
        results = copy.deepcopy(ZERO)
        for key in ("stuckRunning", "failed"):
            results[key] = {"ok": False, "rows": None, "error": "synthetic-timeout"}
        summary = MOD.summarize(results, 50)
        self.assertEqual("unknown", summary["verdict"])
        for key in ("stuck", "failed"):
            self.assertIs(False, summary[key].get("observed"))
            self.assertIsNone(summary[key]["count"])
            self.assertEqual([], summary[key]["candidates"])
        self.assertIsNone(summary["stuck"]["truncated"])

    def test_failed_queries_cannot_publish_untrusted_rows(self):
        for key in ("stuckRunning", "failed"):
            with self.subTest(query=key):
                results = copy.deepcopy(ZERO)
                results[key] = {"ok": False, "rows": [{"TASK_ID": "synthetic-untrusted"}],
                                "error": "synthetic-query-error"}
                summary = MOD.summarize(results, 50)
                self.assertEqual("unknown", summary["verdict"])
                field = "stuck" if key == "stuckRunning" else "failed"
                self.assertEqual([], summary[field]["candidates"])
                self.assertIsNone(summary[field]["count"])

    def test_known_attention_survives_another_query_failure(self):
        results = copy.deepcopy(ZERO)
        results["stuckRunning"]["rows"] = [{"TASK_ID": "synthetic-expired-lease"}]
        results["failed"] = {"ok": False, "rows": None, "error": "synthetic-timeout"}
        summary = MOD.summarize(results, 50)
        self.assertEqual("attention", summary["verdict"])
        self.assertEqual(1, summary["stuck"]["count"])
        self.assertIs(False, summary.get("complete"))
        self.assertIsNone(summary["failed"]["count"])
        self.assertIs(False, summary["failed"].get("observed"))

    def test_main_preserves_query_errors_on_both_input_paths(self):
        for fixture in (True, False):
            with self.subTest(fixture=fixture):
                results = copy.deepcopy(ZERO)
                results["stuckRunning"] = {"ok": False, "rows": None, "error": "synthetic-timeout"}
                results["failed"] = {"ok": False, "rows": None, "error": "synthetic-schema-unavailable"}
                code, payload = self.main_payload(results, fixture=fixture)
                self.assertEqual(0, code)  # existing contract: executed, not healthy
                self.assertEqual(0, payload["exitCode"])
                self.assertIs(True, payload["reachable"])
                self.assertEqual("unknown", payload["verdict"])
                self.assertEqual("unknown", payload["summary"]["verdict"])
                self.assertEqual({"stuckRunning": "synthetic-timeout",
                                  "failed": "synthetic-schema-unavailable"}, payload["queryErrors"])
                self.assertIsNone(payload["summary"]["stuck"]["count"])
                self.assertIsNone(payload["summary"]["failed"]["count"])

    def test_missing_fixture_query_is_unknown(self):
        results = copy.deepcopy(ZERO)
        del results["failed"]
        code, payload = self.main_payload(results, fixture=True)
        self.assertEqual(0, code)
        self.assertEqual("unknown", payload["verdict"])
        self.assertEqual({"failed": "fixture-missing"}, payload["queryErrors"])
        self.assertIsNone(payload["summary"]["failed"]["count"])

    def test_missing_summary_query_is_unknown(self):
        results = copy.deepcopy(ZERO)
        del results["stuckRunning"]
        summary = MOD.summarize(results, 50)
        self.assertEqual("unknown", summary["verdict"])
        self.assertIsNone(summary["stuck"]["count"])

    def test_live_shaped_state_failure_retains_unreachable_contract(self):
        results = copy.deepcopy(ZERO)
        results["stateCounts"] = {"ok": False, "rows": None, "error": "synthetic-unreachable"}
        code, payload = self.main_payload(results, fixture=False)
        self.assertEqual(3, code)
        self.assertIs(False, payload["reachable"])
        self.assertEqual("unreachable", payload["verdict"])
        self.assertIsNone(payload["summary"])
        self.assertEqual("synthetic-unreachable", payload["firstError"])
        self.assertEqual({"stateCounts": "synthetic-unreachable"}, payload["queryErrors"])

    def test_failed_state_aggregate_retains_attention_with_unavailable_details(self):
        results = copy.deepcopy(ZERO)
        results["stateCounts"]["rows"] = [{"STATE": "FAILED", "CNT": 3}]
        results["failed"] = {"ok": False, "rows": None, "error": "synthetic-detail-timeout"}
        summary = MOD.summarize(results, 50)
        self.assertEqual("attention", summary["verdict"])
        self.assertEqual({"FAILED": 3}, summary["stateCounts"])
        self.assertIs(False, summary["complete"])
        self.assertIsNone(summary["failed"]["count"])
        self.assertIs(False, summary["failed"]["observed"])
        for fixture in (True, False):
            with self.subTest(fixture=fixture):
                code, payload = self.main_payload(results, fixture=fixture)
                self.assertEqual(0, code)
                self.assertEqual("attention", payload["verdict"])
                self.assertEqual({"FAILED": 3}, payload["summary"]["stateCounts"])
                self.assertIsNone(payload["summary"]["failed"]["count"])
                self.assertIs(False, payload["summary"]["complete"])
                self.assertEqual({"failed": "synthetic-detail-timeout"}, payload["queryErrors"])

    def test_failed_type_aggregate_retains_attention_with_unavailable_state_and_details(self):
        results = copy.deepcopy(ZERO)
        results["typeCounts"]["rows"] = [{"JOB_TYPE": "fixture", "STATE": "FAILED", "CNT": 2}]
        results["stateCounts"] = {"ok": False, "rows": None, "error": "synthetic-state-timeout"}
        results["failed"] = {"ok": False, "rows": None, "error": "synthetic-detail-timeout"}
        summary = MOD.summarize(results, 50)
        self.assertEqual("attention", summary["verdict"])
        self.assertEqual({"fixture": {"FAILED": 2}}, summary["jobTypeCounts"])
        self.assertIsNone(summary["stateCounts"])
        self.assertIsNone(summary["totalJobs"])
        self.assertIsNone(summary["failed"]["count"])
        self.assertIs(False, summary["complete"])
        # The fixture path summarizes all synthetic responses. The live-shaped
        # stateCounts failure still short-circuits to unreachable in the original test.
        code, payload = self.main_payload(results, fixture=True)
        self.assertEqual(0, code)
        self.assertEqual("attention", payload["verdict"])
        self.assertEqual({"fixture": {"FAILED": 2}}, payload["summary"]["jobTypeCounts"])
        self.assertIsNone(payload["summary"]["failed"]["count"])
        self.assertEqual({"stateCounts": "synthetic-state-timeout",
                          "failed": "synthetic-detail-timeout"}, payload["queryErrors"])

    def test_failed_aggregate_with_successful_empty_details_cannot_be_healthy(self):
        results = copy.deepcopy(ZERO)
        results["stateCounts"]["rows"] = [{"STATE": "FAILED", "CNT": 3}]
        summary = MOD.summarize(results, 50)
        self.assertEqual("attention", summary["verdict"])
        self.assertEqual({"FAILED": 3}, summary["stateCounts"])
        self.assertIs(True, summary["complete"])
        self.assertEqual(0, summary["failed"]["count"])
        self.assertIs(True, summary["failed"]["observed"])
        for fixture in (True, False):
            with self.subTest(fixture=fixture):
                code, payload = self.main_payload(results, fixture=fixture)
                self.assertEqual(0, code)
                self.assertEqual("attention", payload["verdict"])
                self.assertEqual({"FAILED": 3}, payload["summary"]["stateCounts"])
                self.assertEqual(0, payload["summary"]["failed"]["count"])
                self.assertIs(True, payload["summary"]["complete"])
                self.assertEqual({}, payload["queryErrors"])

    def test_unobserved_failed_aggregates_do_not_create_attention(self):
        for key, row in (("stateCounts", {"STATE": "FAILED", "CNT": 3}),
                         ("typeCounts", {"JOB_TYPE": "fixture", "STATE": "FAILED", "CNT": 2})):
            with self.subTest(query=key):
                results = copy.deepcopy(ZERO)
                results[key] = {"ok": False, "rows": [row], "error": "synthetic-query-error"}
                summary = MOD.summarize(results, 50)
                self.assertEqual("unknown", summary["verdict"])
                self.assertIs(False, summary["complete"])
                field = "stateCounts" if key == "stateCounts" else "jobTypeCounts"
                self.assertIsNone(summary[field])

    def count_results(self, key, value, *, missing=False):
        results = copy.deepcopy(ZERO)
        row = copy.deepcopy(COUNT_GROUPS[key][0])
        if not missing:
            row["CNT"] = value
        results[key]["rows"] = [row]
        return results

    def summarize_checked(self, results):
        try:
            return MOD.summarize(results, 50)
        except (TypeError, ValueError, OverflowError, AttributeError) as exc:
            self.fail("malformed count must not abort diagnosis: " + type(exc).__name__)

    def assert_invalid_count(self, key, results):
        summary = self.summarize_checked(results)
        self.assertEqual("unknown", summary["verdict"])
        self.assertIs(False, summary["complete"])
        value = summary
        for field in COUNT_GROUPS[key][1]:
            value = value[field]
        self.assertIsNone(value)
        self.assertEqual("invalid-count", summary.get("queryErrors", {}).get(key))

    def test_malformed_counts_are_unknown_across_all_count_groups(self):
        for key in COUNT_GROUPS:
            for label, value in [("null", None), ("negative", -1), ("fraction", 0.5),
                                 ("text", "not-an-integer"), ("true", True), ("false", False),
                                 ("nan", float("nan")), ("infinity", float("inf")),
                                 ("empty", ""), ("fraction-string", "0.5")]:
                with self.subTest(query=key, value=label):
                    self.assert_invalid_count(key, self.count_results(key, value))

    def test_missing_count_keys_and_null_uppercase_are_not_zero_or_alias_fallback(self):
        for key in COUNT_GROUPS:
            with self.subTest(query=key, case="missing"):
                self.assert_invalid_count(key, self.count_results(key, None, missing=True))
            with self.subTest(query=key, case="null-uppercase"):
                results = self.count_results(key, None)
                results[key]["rows"][0]["cnt"] = 3
                self.assert_invalid_count(key, results)

    def test_known_detail_failure_survives_every_malformed_count_group(self):
        for key in COUNT_GROUPS:
            with self.subTest(query=key):
                results = self.count_results(key, "not-an-integer")
                results["failed"]["rows"] = [{"TASK_ID": "synthetic-known-failed"}]
                summary = self.summarize_checked(results)
                self.assertEqual("attention", summary["verdict"])
                self.assertIs(False, summary["complete"])
                self.assertEqual(1, summary["failed"]["count"])
                self.assertIs(True, summary["failed"]["observed"])
                self.assertEqual("invalid-count", summary.get("queryErrors", {}).get(key))

    def test_known_aggregate_failure_survives_other_invalid_counts_and_mixed_rows(self):
        cases = []
        results = self.count_results("stateCounts", 3)
        results["typeCounts"]["rows"] = [{"JOB_TYPE": "fixture", "STATE": "PENDING", "CNT": None}]
        cases.append((results, "typeCounts"))
        results = self.count_results("typeCounts", 2)
        results["stateCounts"]["rows"] = [{"STATE": "PENDING", "CNT": "not-an-integer"}]
        cases.append((results, "stateCounts"))
        results = self.count_results("stateCounts", 3)
        results["stateCounts"]["rows"].append({"STATE": "PENDING", "CNT": None})
        cases.append((results, "stateCounts"))
        for results, invalid in cases:
            with self.subTest(invalid=invalid, rows=len(results[invalid]["rows"])):
                summary = self.summarize_checked(results)
                self.assertEqual("attention", summary["verdict"])
                self.assertIs(False, summary["complete"])
                field = "stateCounts" if invalid == "stateCounts" else "jobTypeCounts"
                self.assertIsNone(summary[field])
                self.assertEqual("invalid-count", summary.get("queryErrors", {}).get(invalid))

    def test_nonnegative_integral_driver_and_numeric_string_forms_keep_exact_counts(self):
        for key in COUNT_GROUPS:
            for label, value, expected in [
                    ("zero-int", 0, 0), ("zero-float", 0.0, 0), ("zero-string", "0", 0),
                    ("zero-decimal", Decimal("0"), 0), ("zero-decimal-string", "0.0", 0),
                    ("positive-int", 3, 3), ("positive-float", 3.0, 3), ("positive-string", "3", 3),
                    ("positive-decimal", Decimal("3.0"), 3), ("positive-decimal-string", "3.0", 3),
                    ("positive-exponent-string", "3e0", 3)]:
                with self.subTest(query=key, form=label):
                    summary = self.summarize_checked(self.count_results(key, value))
                    self.assertIs(True, summary["complete"])
                    self.assertEqual({}, summary.get("queryErrors", {}))
                    measured = summary
                    for field in COUNT_GROUPS[key][2]:
                        measured = measured[field]
                    self.assertEqual(expected, measured)
                    self.assertIs(type(measured), int)
                    want = "attention" if expected > 0 and key in {
                        "stateCounts", "typeCounts", "receiptOrphans"} else "healthy"
                    self.assertEqual(want, summary["verdict"])

    def test_main_reports_redacted_validation_and_transport_errors_without_aborting(self):
        results = self.count_results("stateCounts", "synthetic-private-count-marker")
        results["failed"]["rows"] = [{"TASK_ID": "synthetic-known-failed"}]
        results["stuckRunning"] = {"ok": False, "rows": None, "error": "synthetic-timeout"}
        for fixture in (True, False):
            with self.subTest(fixture=fixture):
                try:
                    code, payload = self.main_payload(results, fixture=fixture)
                except (TypeError, ValueError, OverflowError) as exc:
                    self.fail("main must report independent known failure: " + type(exc).__name__)
                self.assertEqual(0, code)
                self.assertEqual("attention", payload["verdict"])
                self.assertIs(False, payload["summary"]["complete"])
                self.assertIsNone(payload["summary"]["stateCounts"])
                self.assertEqual(1, payload["summary"]["failed"]["count"])
                self.assertEqual({"stateCounts": "invalid-count", "stuckRunning": "synthetic-timeout"},
                                 payload["queryErrors"])
                self.assertNotIn("synthetic-private-count-marker", json.dumps(payload))

    def test_missing_or_nonlist_rows_are_unobserved_instead_of_zero(self):
        for key in COUNT_GROUPS:
            for label, rows in [("null", None), ("string", "synthetic-not-rows"),
                                ("object", {"CNT": 0})]:
                with self.subTest(query=key, rows=label):
                    results = copy.deepcopy(ZERO)
                    results[key] = {"ok": True, "rows": rows}
                    summary = self.summarize_checked(results)
                    self.assertEqual("unknown", summary["verdict"])
                    self.assertIs(False, summary["complete"])
                    self.assertEqual("invalid-rows", summary.get("queryErrors", {}).get(key))

    def test_orphan_aggregate_requires_one_count_row(self):
        for key in ("receiptOrphans", "resultOrphans"):
            for rows in ([], [{"CNT": 0}, {"CNT": 0}]):
                with self.subTest(query=key, rows=len(rows)):
                    results = copy.deepcopy(ZERO)
                    results[key]["rows"] = rows
                    self.assert_invalid_count(key, results)

    def test_count_validation_does_not_mutate_input_results(self):
        results = self.count_results("stateCounts", "3.0")
        results["typeCounts"]["rows"] = [{"JOB_TYPE": "fixture", "STATE": "PENDING", "CNT": None}]
        before = copy.deepcopy(results)
        self.summarize_checked(results)
        self.assertEqual(before, results)


if __name__ == "__main__":
    unittest.main()
