#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""brave_quota_census 단위 테스트 (devin-uaw-05)."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta

from scripts import brave_quota_census as bqc


def _now_utc():
    return datetime.now().replace(microsecond=0)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + ".000Z"


class ParseTsTests(unittest.TestCase):
    def test_ndjson_ts(self):
        obj = {"ts": "2026-11-10T20:36:32.733Z"}
        dt, kind = bqc.parse_ts("{}", obj)
        self.assertEqual((dt.year, dt.month, dt.day, dt.hour), (2026, 11, 10, 20))
        self.assertEqual(kind, "utc")

    def test_plain_line_ts(self):
        dt, kind = bqc.parse_ts("2026-11-11 08:01:02 INFO [AWX][search][brave] x", None)
        self.assertEqual((dt.day, dt.hour), (11, 8))
        self.assertEqual(kind, "local")

    def test_no_ts(self):
        dt, kind = bqc.parse_ts("no date here", None)
        self.assertIsNone(dt)


class ClassifyTests(unittest.TestCase):
    def test_brave_429(self):
        line = '2026-11-11 08:00:00 WARN [AWX][search][brave] provider failure httpStatus=429'
        cats = bqc.classify(line, None)
        self.assertIn("brave_429", cats)
        self.assertIn("brave_failure", cats)
        self.assertIn("brave_mentions", cats)

    def test_quota(self):
        cats = bqc.classify("[Brave] Local monthly quota exhausted; quotaExhausted=true", None)
        self.assertIn("brave_quota", cats)
        self.assertIn("brave_quota_exhausted", cats)

    def test_quota_init_not_exhausted(self):
        cats = bqc.classify("[Brave] Local monthly quota initialized to 950", None)
        self.assertIn("brave_quota", cats)
        self.assertNotIn("brave_quota_exhausted", cats)

    def test_timeout(self):
        cats = bqc.classify("[AWX][search][brave] provider failure failureReason=timeout", None)
        self.assertIn("brave_timeout", cats)
        self.assertIn("brave_failure", cats)

    def test_empty(self):
        cats = bqc.classify("[AWX2AF2][search][brave] zero results returnedCount=0", None)
        self.assertIn("brave_empty", cats)

    def test_naver_fallback_no_brave_needed(self):
        cats = bqc.classify("[Hybrid] Brave primary skipped (breaker/cooldown). Falling back to Naver.", None)
        self.assertIn("naver_fallback", cats)
        self.assertIn("brave_skip", cats)

    def test_gemini_rescue(self):
        cats = bqc.classify("[Hybrid] Gemini expansion returned snippets via searchRescue", None)
        self.assertIn("gemini_rescue", cats)

    def test_unrelated_line(self):
        self.assertEqual(bqc.classify("totally unrelated INFO line", None), set())

    def test_naver_alone_not_brave(self):
        cats = bqc.classify("Naver API 429 Too Many Requests; returning empty", None)
        self.assertNotIn("brave_429", cats)
        self.assertNotIn("brave_mentions", cats)


class CensusTests(unittest.TestCase):
    def _write(self, path, lines):
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")

    def test_day_buckets_and_window(self):
        now = _now_utc()
        recent = now - timedelta(hours=5)
        old = now - timedelta(days=30)
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "debug-events.ndjson")
            lines = [
                json.dumps({"ts": _iso(recent), "probe": "WEB_SEARCH",
                            "message": "search trace console summary",
                            "data": {"provider": "Hybrid(Brave+Naver):BOUNDED"},
                            "fingerprint": "hash:f1"}),
                json.dumps({"ts": _iso(recent), "probe": "MODEL_GUARD",
                            "message": "[AWX][search][brave] provider failure httpStatus=429 quota",
                            "fingerprint": "hash:f2"}),
                json.dumps({"ts": _iso(old), "probe": "MODEL_GUARD",
                            "message": "[brave] quota exhausted",
                            "fingerprint": "hash:f3"}),
                "plain text no signal",
            ]
            self._write(f, lines)
            res = bqc.census([f], days=7, report_tz_offset=0, mtime_fallback=False)
            self.assertEqual(res["files_scanned"], 1)
            self.assertEqual(res["lines_scanned"], 4)
            self.assertEqual(res["totals"]["web_search"], 1)
            self.assertEqual(res["totals"]["brave_429"], 1)
            self.assertEqual(res["totals"]["brave_quota"], 1)
            self.assertEqual(res["out_of_window"], 1)
            day = (recent + timedelta(hours=0)).strftime("%Y-%m-%d")
            self.assertIn(day, res["days"])

    def test_fingerprint_dedup(self):
        now = _now_utc()
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "a.ndjson")
            line = json.dumps({"ts": _iso(now), "probe": "WEB_SEARCH",
                               "message": "x brave", "fingerprint": "hash:same"})
            self._write(f, [line, line])
            res = bqc.census([f], days=7, report_tz_offset=0, mtime_fallback=False)
            self.assertEqual(res["totals"]["web_search"], 1)

    def test_realpath_dedup_same_file(self):
        now = _now_utc()
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "a.ndjson")
            line = json.dumps({"ts": _iso(now), "probe": "WEB_SEARCH",
                               "message": "x brave", "fingerprint": "hash:z"})
            self._write(f, [line])
            res = bqc.census([f, os.path.join(td, ".", "a.ndjson")],
                             days=7, report_tz_offset=0, mtime_fallback=False)
            self.assertEqual(res["files_scanned"], 1)

    def test_mtime_fallback_undated(self):
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "x.log")
            self._write(f, ["brave quota exhausted no-date"])
            res = bqc.census([f], days=7, report_tz_offset=0, mtime_fallback=True)
            self.assertEqual(res["undated_lines"], 1)
            self.assertEqual(res["totals"]["brave_quota"], 1)


class OutputSafetyTests(unittest.TestCase):
    def test_no_raw_content_in_outputs(self):
        now = _now_utc()
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "a.ndjson")
            secretish = "queryHash=abc123 apiKey=SECRETVALUE body=RAWBODY"
            line = json.dumps({"ts": _iso(now), "probe": "WEB_SEARCH",
                               "message": "brave " + secretish,
                               "data": {"q": secretish}, "fingerprint": "hash:s"})
            bqc_out = os.path.join(td, "o.md")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(line + "\n")
            res = bqc.census([f], days=7, report_tz_offset=0)
            md = bqc.render_markdown(res)
            js = json.dumps(res, ensure_ascii=False)
            self.assertNotIn("SECRETVALUE", md)
            self.assertNotIn("RAWBODY", md)
            self.assertNotIn("abc123", js)
            self.assertNotIn("SECRETVALUE", js)

    def test_main_writes_files(self):
        now = _now_utc()
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "a.ndjson")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": _iso(now), "probe": "WEB_SEARCH",
                                     "message": "brave ok", "fingerprint": "hash:m"}) + "\n")
            jp = os.path.join(td, "r.json")
            mp = os.path.join(td, "r.md")
            rc = bqc.main([td, "--json", jp, "--md", mp, "--tz-offset-hours", "0"])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(jp))
            data = json.load(open(jp, encoding="utf-8"))
            self.assertEqual(data["totals"]["web_search"], 1)
            self.assertEqual(len(data["files"]), 1)
            self.assertEqual(data["files"][0]["lines"], 1)


if __name__ == "__main__":
    unittest.main()
