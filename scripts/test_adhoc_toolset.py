# -*- coding: utf-8 -*-
"""test_adhoc_toolset.py -- Regression & integrity harness for ad-hoc scripts.

Lane2 audit-harness brief (perf-opt-20261116): unit + integration coverage for
  1. scripts/lazy_rule_lookup.py               (rule keyword/file lookup)
  2. scripts/stale_receipt_janitor.py          (orphaned lock sweep + PID check)
  3. scripts/devin_result_citation_verifier.py (evidence citation contract)
  4. scripts/uaw_rag_weight_eval.py            (RAG reranker weight evaluation)
  5. scripts/session_inventory_fast.py         (kept: earlier regression lane)

Coverage: normal CLI/API paths plus edge cases -- corrupt/empty/non-dict JSON,
missing files, damaged encodings, dead/nonexistent PIDs, malformed contract
inputs, oversized payloads -- and regression assertions guarding current
behaviour. Every filesystem touch happens inside tempfile sandboxes; nothing
under the repo is mutated by this suite.
"""
import contextlib
import copy
import io
import json
import math
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# uaw_rag_weight_eval does `from devin_accuracy_eval import ...` (top-level).
sys.path.insert(0, str(ROOT / "scripts"))

import scripts.lazy_rule_lookup as lrl
import scripts.stale_receipt_janitor as srj
import scripts.devin_result_citation_verifier as drcv
import scripts.session_inventory_fast as sif
import scripts.uaw_rag_weight_eval as urwe
from scripts.answer_quality.core import ContractError

DEAD_PID = 2 ** 30  # far above realistic Windows/Linux PID ranges
GOOD_RUN_ID = "20261116-120000-abc123"


class TestLazyRuleLookup(unittest.TestCase):
    def test_load_rules_structure(self):
        rules, err = lrl.load_rules()
        self.assertIsNone(err)
        self.assertGreater(len(rules), 0)
        for r in rules:
            self.assertIn("id", r)
            self.assertIn("cat", r)

    def test_query_filtering(self):
        rules, _ = lrl.load_rules()
        hits = lrl.match_query(rules, "python")
        self.assertGreater(len(hits), 0)
        self.assertTrue(any("python" in h["id"] or "python" in str(h.get("keys", [])) for h in hits))

    def test_file_pattern_matching(self):
        rules, _ = lrl.load_rules()
        hits = lrl.match_file(rules, "scripts/my_helper.py")
        ids = [h["id"] for h in hits]
        self.assertIn("python-scripts", ids)
        self.assertIn("common-length", ids)  # cat=common covers '*'

    def test_query_no_match(self):
        rules, _ = lrl.load_rules()
        hits = lrl.match_query(rules, "xyz_nonexistent_token_999")
        self.assertEqual(len(hits), 0)

    def test_load_rules_missing_file(self):
        rules, err = lrl.load_rules(ROOT / "no_such_summary_xyz.json")
        self.assertEqual(rules, [])
        self.assertIsNotNone(err)

    def test_load_rules_corrupt_json(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.json"
            bad.write_text("{not json !!!", encoding="utf-8")
            rules, err = lrl.load_rules(bad)
            self.assertEqual(rules, [])
            self.assertIsNotNone(err)

    def test_load_rules_damaged_encoding(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "enc.json"
            bad.write_bytes(b"\xff\xfe\x00{bad")
            rules, err = lrl.load_rules(bad)
            self.assertEqual(rules, [])
            self.assertIsNotNone(err)

    def test_load_rules_non_dict_root_documented_crash(self):
        # AUDIT-FINDING F2: a syntactically valid JSON list/string root escapes
        # the (OSError, ValueError) guard and raises AttributeError instead of
        # returning an error tuple. Pinned here as the CURRENT behaviour.
        with tempfile.TemporaryDirectory() as d:
            weird = Path(d) / "list.json"
            weird.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(AttributeError):
                lrl.load_rules(weird)

    def test_match_query_empty_and_multi_term(self):
        rules, _ = lrl.load_rules()
        self.assertEqual(lrl.match_query(rules, "   "), list(rules))
        # AND semantics: a two-term query must be a subset of each single term.
        hits = lrl.match_query(rules, "python scripts")
        self.assertTrue(all(h in lrl.match_query(rules, "python") for h in hits))

    def test_match_query_huge_term_list(self):
        rules, _ = lrl.load_rules()
        hits = lrl.match_query(rules, " ".join(["python"] * 2000))
        self.assertIsInstance(hits, list)

    def test_match_file_glob_and_windows_sep(self):
        rules = [
            {"id": "glob", "cat": "c", "src": "", "targets": ["scripts/**"]},
            {"id": "star", "cat": "common", "src": "", "targets": ["*"]},
            {"id": "narrow", "cat": "c", "src": "", "targets": ["build.gradle"]},
        ]
        hits = {r["id"] for r in lrl.match_file(rules, "scripts\\deep\\x.py")}
        self.assertEqual(hits, {"glob", "star"})
        self.assertIn("narrow", {r["id"] for r in lrl.match_file(rules, "foo/build.gradle")})
        # target "*" always matches; non-matching narrower rules stay out.
        self.assertEqual({r["id"] for r in lrl.match_file(rules, "nomatch.zzz")}, {"star"})

    def test_main_exit_codes(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(lrl.main(["--query", "zzz-definitely-nothing-1"]), 0)
        self.assertIn("no rules matched", buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(lrl.main(["--all", "--json"]), 0)
        parsed = json.loads(buf.getvalue())
        self.assertIsInstance(parsed, list)
        self.assertGreater(len(parsed), 0)

    def test_main_load_failure_returns_1(self):
        orig = lrl.load_rules
        lrl.load_rules = lambda path=None: ([], "boom")
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(lrl.main(["--all"]), 1)
        finally:
            lrl.load_rules = orig


class TestStaleReceiptJanitor(unittest.TestCase):
    def _lock(self, d, name, obj=None, raw=None, mtime=None):
        p = Path(d) / name
        if raw is not None:
            p.write_text(raw, encoding="utf-8")
        else:
            p.write_text(json.dumps(obj), encoding="utf-8")
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def test_is_pid_alive_negative(self):
        self.assertFalse(srj.is_pid_alive(-1))
        self.assertFalse(srj.is_pid_alive(0))

    def test_is_pid_alive_self_and_dead(self):
        self.assertTrue(srj.is_pid_alive(os.getpid()))
        self.assertFalse(srj.is_pid_alive(DEAD_PID))

    def test_extract_pid_various_formats(self):
        self.assertEqual(srj.extract_pid({"pid": 1234}), 1234)
        self.assertEqual(srj.extract_pid({"owner_pid": "5678"}), 5678)
        self.assertIsNone(srj.extract_pid({"other": "value"}))
        self.assertIsNone(srj.extract_pid({"pid": "invalid_int"}))

    def test_extract_pid_edge_values(self):
        self.assertIsNone(srj.extract_pid({"pid": "12.5"}))
        self.assertIsNone(srj.extract_pid({"pid": None}))
        self.assertEqual(srj.extract_pid({"pid": " 42 "}), 42)
        self.assertEqual(srj.extract_pid({"pid": 9.0}), 9)

    def test_parse_lock_safe(self):
        with tempfile.TemporaryDirectory() as d:
            good = self._lock(d, "a.lock", {"pid": 9999, "test": True})
            parsed = srj.parse_lock(good)
            self.assertEqual(parsed.get("pid"), 9999)
            bad = self._lock(d, "b.lock", raw="corrupted json content {{{")
            self.assertIsNone(srj.parse_lock(bad))

    def test_parse_lock_non_dict_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            arr = self._lock(d, "arr.lock", raw="[1, 2]")
            self.assertIsNone(srj.parse_lock(arr))  # JSON ok but not an object
            self.assertIsNone(srj.parse_lock(Path(d) / "ghost.lock"))

    def test_parse_lock_utf8_bom_is_unparsed(self):
        # AUDIT-FINDING F3: BOM-prefixed lock receipts never parse (json.loads
        # rejects the \ufeff), so they are reported "unparsed" and left alone.
        with tempfile.TemporaryDirectory() as d:
            bom = Path(d) / "bom.lock"
            bom.write_bytes(b"\xef\xbb\xbf" + json.dumps({"pid": DEAD_PID}).encode())
            self.assertIsNone(srj.parse_lock(bom))
            rec = srj.classify_lock(bom, time.time(), 60)
            self.assertEqual(rec["status"], "unparsed")

    def test_is_lock_file_suffix_matrix(self):
        with tempfile.TemporaryDirectory() as d:
            yes = [self._lock(d, n, {}, ) for n in ("a.lock", "b.lock.json", "C.LOCK")]
            no = [self._lock(d, n, {}) for n in ("d.json", "e.lock.txt", "f.locks")]
            self.assertTrue(all(srj.is_lock_file(p) for p in yes))
            self.assertTrue(all(not srj.is_lock_file(p) for p in no))
            sub = Path(d) / "dir.lock"
            sub.mkdir()
            self.assertFalse(srj.is_lock_file(sub))

    def test_iter_lock_files_excludes_archive_dir(self):
        with tempfile.TemporaryDirectory() as d:
            arch = Path(d) / "_stale_archive"
            arch.mkdir()
            self._lock(arch, "old.lock", {"pid": DEAD_PID})
            self._lock(d, "live.lock", {"pid": DEAD_PID})
            names = [p.name for p in srj.iter_lock_files(Path(d))]
            self.assertEqual(names, ["live.lock"])

    def test_classify_lock_status_matrix(self):
        with tempfile.TemporaryDirectory() as d:
            now = time.time()
            cases = {
                "unparsed.lock": ("unparsed", {"raw": "{{{"}, None),
                "nopid.lock": ("no_pid", {"note": "x"}, None),
                "active.lock": ("active", {"pid": os.getpid()}, None),
                "stale.lock": ("stale", {"pid": DEAD_PID}, now - 7200),
                "grace.lock": ("grace", {"pid": DEAD_PID}, now),
            }
            for name, (want, payload, mtime) in cases.items():
                if "raw" in payload:
                    p = self._lock(d, name, raw=payload["raw"], mtime=mtime)
                else:
                    p = self._lock(d, name, payload, mtime=mtime)
                rec = srj.classify_lock(p, now, 3600)
                self.assertEqual(rec["status"], want, f"{name}: {rec}")

    def test_classify_lock_future_started_at_stays_grace(self):
        # A future-dated startedAt pushes evidence_ts ahead of now -> age<0.
        with tempfile.TemporaryDirectory() as d:
            now = time.time()
            future = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now + 86400))
            p = self._lock(d, "future.lock", {"pid": DEAD_PID, "startedAt": future},
                           mtime=now - 10 ** 6)
            rec = srj.classify_lock(p, now, 3600)
            self.assertEqual(rec["status"], "grace")

    def test_parse_started_at_variants(self):
        self.assertIsNone(srj._parse_started_at("not a date"))
        self.assertIsNone(srj._parse_started_at(12345))
        self.assertIsNone(srj._parse_started_at(""))
        self.assertIsInstance(srj._parse_started_at("2026-11-16T12:00:00"), float)
        self.assertIsInstance(srj._parse_started_at("2026-11-16T12:00:00+09:00"), float)

    def test_source_slug(self):
        self.assertEqual(srj.source_slug(Path("locks")), "locks")
        self.assertEqual(srj.source_slug(Path("var/grokbot-codex-runs/.locks")),
                         "grokbot-codex-runs-locks")

    def test_archive_target_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            arch = Path(d) / "_stale_archive"
            arch.mkdir()
            first = srj.archive_target(arch, Path("locks"), "x.lock")
            first.write_text("a", encoding="utf-8")
            second = srj.archive_target(arch, Path("locks"), "x.lock")
            self.assertTrue(second.name.endswith(".1"))

    def test_sweep_dry_then_apply_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            scan = Path(d) / "locks"
            scan.mkdir()
            arch = scan / "_stale_archive"  # archive inside scan: exclusion proof
            now = time.time()
            stale = self._lock(scan, "orphan.lock", {"pid": DEAD_PID}, mtime=now - 7200)
            keep = self._lock(scan, "fresh.lock", {"pid": DEAD_PID}, mtime=now)

            dry = srj.sweep([scan], arch, 3600, dry_run=True, now=now)
            self.assertEqual((dry["scanned"], dry["stale"], dry["moved"]), (2, 1, 0))
            self.assertTrue(stale.exists())  # dry-run must not move
            item = next(i for i in dry["items"] if i["status"] == "stale")
            self.assertIn("locks__orphan.lock", item["archive_to"])

            applied = srj.sweep([scan], arch, 3600, dry_run=False, now=now)
            self.assertEqual(applied["moved"], 1)
            self.assertFalse(stale.exists())
            self.assertTrue((arch / "locks__orphan.lock").exists())
            self.assertTrue(keep.exists())

            again = srj.sweep([scan], arch, 3600, dry_run=False, now=now)
            self.assertEqual((again["stale"], again["moved"]), (0, 0))

    def test_main_json_and_missing_dir(self):
        with tempfile.TemporaryDirectory() as d:
            scan = Path(d) / "locks"
            scan.mkdir()
            self._lock(scan, "x.lock", {"pid": DEAD_PID}, mtime=time.time() - 7200)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = srj.main(["--scan-dir", str(scan), "--json"])
            self.assertEqual(rc, 0)
            summary = json.loads(buf.getvalue())
            self.assertEqual(summary["stale"], 1)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = srj.main(["--scan-dir", str(Path(d) / "nope"), "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["scanned"], 0)


class TestCitationVerifier(unittest.TestCase):
    GOOD = {
        "status": "PARTIAL", "summary": "s", "evidence": ["scripts/a.py:1"],
        "acceptance": [{"check": "c", "result": "PASS", "evidence": "x -> exit 0"}],
        "changedFiles": ["scripts/a.py"],
    }

    def test_format_evidence_file(self):
        res = drcv.format_evidence("scripts/foo.py:10-20")
        self.assertEqual(res, "scripts/foo.py:10-20")
        res2 = drcv.format_evidence("scripts\\foo.py:L10-L20")
        self.assertEqual(res2, "scripts/foo.py:10-20")

    def test_format_evidence_multi_range_and_wrappers(self):
        self.assertEqual(drcv.format_evidence("a/b.py:1-3,7"), "a/b.py:1-3,7")
        self.assertEqual(drcv.format_evidence("(a/b.py:4)"), "a/b.py:4")
        self.assertEqual(drcv.format_evidence("a/b.py: L10 - L20 "), "a/b.py:10-20")

    def test_format_evidence_cmd_variants(self):
        self.assertEqual(drcv.format_evidence("pytest -q -> exit 2"), "pytest -q -> exit 2")
        self.assertEqual(drcv.format_evidence("build.bat exit=3"), "build.bat -> exit 3")
        self.assertEqual(drcv.format_evidence("exit code 5"), "cmd -> exit 5")
        self.assertEqual(drcv.format_evidence("run.sh exited 0"), "run.sh -> exit 0")

    def test_classify_evidence(self):
        self.assertEqual(drcv.classify_evidence("scripts/foo.py:42"), "file")
        self.assertEqual(drcv.classify_evidence("python run.py -> exit 0"), "cmd")
        self.assertIsNone(drcv.classify_evidence("random unclassified string"))

    def test_embedded_citation_is_not_top_level_evidence(self):
        # Contract strictness: a citation buried in prose does NOT classify at
        # top level (it is only rescued inside acceptance evidence as md-cite).
        self.assertIsNone(drcv.classify_evidence("see scripts/x.py:10 for details"))

    def test_line_max(self):
        self.assertEqual(drcv._line_max("1-3,7"), 7)
        self.assertEqual(drcv._line_max("9"), 9)

    def test_validate_minimal_pass(self):
        rep = drcv.validate_result(dict(self.GOOD))
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(rep["violations"], [])

    def test_validate_missing_keys_and_bad_status(self):
        rep = drcv.validate_result({})
        codes = [v["code"] for v in rep["violations"]]
        self.assertEqual(codes.count("missing-key"), 5)
        rep2 = drcv.validate_result(dict(self.GOOD, status="COMPLETE"))
        self.assertIn("status-invalid", [v["code"] for v in rep2["violations"]])

    def test_validate_done_requires_all_pass(self):
        obj = dict(self.GOOD, status="DONE",
                   acceptance=[{"check": "c", "result": "FAIL",
                                "evidence": "scripts/a.py:1"}])
        codes = [v["code"] for v in drcv.validate_result(obj)["violations"]]
        self.assertIn("status-acceptance-conflict", codes)

    def test_validate_not_run_needs_reason(self):
        bad = dict(self.GOOD, acceptance=[{"check": "c", "result": "NOT_RUN", "evidence": " "}])
        self.assertIn("acceptance-evidence-missing",
                      [v["code"] for v in drcv.validate_result(bad)["violations"]])
        good = dict(self.GOOD, acceptance=[{"check": "c", "result": "NOT_RUN",
                                            "evidence": "blocked by quota"}])
        self.assertEqual(drcv.validate_result(good)["verdict"], "PASS")

    def test_validate_acceptance_freetext_with_citation(self):
        obj = dict(self.GOOD, acceptance=[{"check": "c", "result": "PASS",
                                           "evidence": "see scripts/a.py:2 works"}])
        rep = drcv.validate_result(obj)
        self.assertEqual(rep["verdict"], "PASS")
        self.assertGreaterEqual(rep["stats"]["file"], 2)

    def test_validate_evidence_invalid_shapes(self):
        for ev, want in (([], "evidence-empty"), ("str", "evidence-invalid"),
                         ([{"x": 1}], "evidence-invalid"), (["prose only"], "evidence-unclassified")):
            codes = [v["code"] for v in drcv.validate_result(dict(self.GOOD, evidence=ev))["violations"]]
            self.assertIn(want, codes, ev)

    def test_validate_changed_files_and_non_dict(self):
        self.assertIn("changedfiles-invalid",
                      [v["code"] for v in drcv.validate_result(
                          dict(self.GOOD, changedFiles="x"))["violations"]])
        rep = drcv.validate_result([1, 2])
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertEqual(rep["violations"][0]["code"], "result-json-invalid")

    def test_validate_md_breadcrumb(self):
        rep = drcv.validate_result(dict(self.GOOD), md_text="BREADCRUMB: t\nsee scripts/a.py:1\n")
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(rep["stats"]["md_citations"], 1)
        rep2 = drcv.validate_result(dict(self.GOOD), md_text="no breadcrumb here\n")
        self.assertIn("breadcrumb-missing", [v["code"] for v in rep2["violations"]])

    def test_file_checks_missing_and_out_of_range(self):
        obj = dict(self.GOOD, evidence=["scripts/lazy_rule_lookup.py:99999",
                                        "scripts/ghost_file_zzz.py:1"])
        codes = [v["code"] for v in drcv.validate_result(obj, root=ROOT)["violations"]]
        self.assertIn("line-out-of-range", codes)
        self.assertIn("file-missing", codes)

    def test_oversized_cited_file_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            big = Path(d) / "big.py"
            big.write_text("x = 1\n" * 8, encoding="utf-8")
            viol = []
            drcv._check_files([f"{big.name}:999"], Path(d), viol, max_bytes=10)
            self.assertEqual(viol, [])  # >max_bytes -> range check skipped, not flagged

    def test_verify_end_to_end_and_missing_md(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "result.json").write_text(json.dumps(self.GOOD), encoding="utf-8")
            Path(d, "result.md").write_text("BREADCRUMB: t\n", encoding="utf-8")
            rep = drcv.verify(Path(d), None, False)
            self.assertEqual(rep["verdict"], "PASS")
            Path(d, "result.md").unlink()
            rep = drcv.verify(Path(d), None, False)
            self.assertEqual(rep["verdict"], "FAIL")
            self.assertEqual(rep["violations"][0]["code"], "result-md-missing")

    def test_fix_result_json_normalizes(self):
        with tempfile.TemporaryDirectory() as d:
            jp = Path(d) / "result.json"
            obj = dict(self.GOOD, evidence=["scripts\\lazy_rule_lookup.py:L5"])
            jp.write_text(json.dumps(obj), encoding="utf-8")
            changed, parsed = drcv.fix_result_json(jp)
            self.assertEqual(changed, 1)
            self.assertEqual(parsed["evidence"][0], "scripts/lazy_rule_lookup.py:5")
            self.assertEqual(drcv.fix_result_json(jp)[0], 0)  # idempotent

    def test_main_target_missing_exit_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(drcv.main(["no_such_dir_xyz_999"]), 2)

    def test_validate_large_evidence_list(self):
        obj = dict(self.GOOD, evidence=[f"scripts/a.py:{i}" for i in range(1, 5001)])
        rep = drcv.validate_result(obj)
        self.assertEqual(rep["stats"]["file"], 5000)


class TestUawRagWeightEval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.benchmark = json.loads(urwe.BENCHMARK.read_text(encoding="utf-8"))
        cls.initial = cls.benchmark["initial"]

    def test_dot_happy_and_mismatch(self):
        self.assertAlmostEqual(urwe.dot([1, 0, 0], [0.5, 9, 9]), 0.5)
        with self.assertRaises(ContractError):
            urwe.dot([1, 1], [0.5])

    def test_dot_rejects_bad_features(self):
        for feats in ([float("nan")], [float("inf")], [-float("inf")], [20000], ["x"], "na"):
            with self.assertRaises(ContractError, msg=repr(feats)):
                urwe.dot([1.0] * (len(feats) if isinstance(feats, list) else 1), feats)

    def test_dot_weights_unvalidated_quirk(self):
        # AUDIT-FINDING F6: dot() validates features only; a NaN weight yields
        # a NaN score. Internal callers pre-validate via dot([1]*n, initial).
        self.assertTrue(math.isnan(urwe.dot([float("nan")], [1.0])))

    def test_train_fixture_converges(self):
        learned = urwe.train(self.benchmark, self.initial)
        self.assertEqual(len(learned), len(self.initial))
        self.assertTrue(all(math.isfinite(w) for w in learned))

    def test_train_contract_errors(self):
        with self.assertRaises(ContractError):
            urwe.train(dict(self.benchmark, schema="wrong"), self.initial)
        for bad_initial in ([], list(range(13)), "x"):
            with self.assertRaises(ContractError, msg=repr(bad_initial)):
                urwe.train(self.benchmark, bad_initial)
        for key, val in (("step", 0), ("step", 1.5), ("iterations", 0),
                         ("iterations", 17), ("training", [])):
            bad = copy.deepcopy(self.benchmark)
            bad[key] = val
            with self.assertRaises(ContractError, msg=f"{key}={val}"):
                urwe.train(bad, self.initial)

    def test_train_short_feature_row_rejected(self):
        bad = copy.deepcopy(self.benchmark)
        bad["training"][0]["supported"] = [0.1, 0.2]  # len 2 vs weights len 3
        with self.assertRaises(ContractError):
            urwe.train(bad, self.initial)

    def test_begin_cold(self):
        state = urwe.begin(self.benchmark, {})
        self.assertEqual(state["weights"]["initial"], self.initial)
        self.assertIn(state["phase"], {"judging", "unchanged"})
        self.assertRegex(state["inputDigest"], r"^[0-9a-f]{64}$")
        if state["phase"] == "judging":
            self.assertEqual(len(state["plan"]["jobs"]), 5)
            self.assertEqual(state["assignments"], {"a": {}, "b": {}})

    def test_begin_carry_forward_only_on_improvement(self):
        prev = {"weights": {"initial": [9, 9, 9], "learned": [0.1, 0.2, 0.3]},
                "score": {"decision": "REVIEW_CANDIDATE"}}
        self.assertEqual(urwe.begin(self.benchmark, prev)["weights"]["initial"], [0.1, 0.2, 0.3])
        prev2 = {"weights": {"initial": [9, 9, 9], "learned": [0.1, 0.2, 0.3]},
                 "score": {"decision": "HOLD_NO_IMPROVEMENT"}}
        self.assertEqual(urwe.begin(self.benchmark, prev2)["weights"]["initial"], [9, 9, 9])

    def test_comparison_plan_topic_contract(self):
        bad = copy.deepcopy(self.benchmark)
        bad["heldout"] = bad["heldout"][:-1]
        with self.assertRaises(ContractError):
            urwe.comparison_plan(bad, self.initial, self.initial)
        bad2 = copy.deepcopy(self.benchmark)
        bad2["heldout"][0]["topic"] = "bogus"
        with self.assertRaises(ContractError):
            urwe.comparison_plan(bad2, self.initial, self.initial)

    def test_run_id_contract(self):
        self.assertIsNotNone(urwe.RUN_ID.fullmatch(GOOD_RUN_ID))
        for bad in ("bogus", "2026-11-16", GOOD_RUN_ID.upper(), GOOD_RUN_ID + "_x"):
            self.assertIsNone(urwe.RUN_ID.fullmatch(bad), bad)

    def test_ready_run_edges(self):
        with self.assertRaises(ContractError):
            urwe.ready_run("not a run id")
        self.assertFalse(urwe.ready_run("20990101-000000-nonexistent-run"))

    def test_issue_policy_hold_dedups_last_hold(self):
        saved = []
        state, dest = {}, {}
        jobs = [("g", "t", "ctx", dest, "case-1")]
        urwe.issue(state, jobs, saved.append, lambda: "quota_hold", lambda *a: {"ok": True})
        self.assertEqual(state["lastHold"], "quota_hold")
        self.assertEqual(dest, {})
        self.assertEqual(len(saved), 1)
        urwe.issue(state, jobs, saved.append, lambda: "quota_hold", lambda *a: {"ok": True})
        self.assertEqual(len(saved), 1)  # same hold reason -> no extra save

    def test_issue_delegate_failure_sets_hold(self):
        saved = []
        state, dest = {}, {}
        urwe.issue(state, [("g", "t", "ctx", dest, "case-1")], saved.append,
                   lambda: None, lambda *a: {"ok": False})
        self.assertEqual((state["phase"], state["lastHold"]), ("hold", "dispatch_unconfirmed"))
        self.assertEqual(dest["case-1"], "reserved")  # reservation persists for retry

    def test_issue_delegate_bad_run_id_sets_hold(self):
        for reply in ({"ok": True, "run_id": "bogus"}, {"ok": True, "run_id": 123}):
            state, dest = {}, {}
            urwe.issue(state, [("g", "t", "ctx", dest, "case-1")], lambda v: None,
                       lambda: None, lambda *a: reply)
            self.assertEqual(state["phase"], "hold", reply)

    def test_issue_delegate_success_and_idempotency(self):
        saved = []
        calls = []
        state, dest = {}, {}
        def delegate(t, g, c):
            calls.append(t)
            return {"ok": True, "run_id": GOOD_RUN_ID}
        urwe.issue(state, [("g", "t", "ctx", dest, "case-1")], saved.append,
                   lambda: None, delegate)
        self.assertEqual(dest["case-1"], GOOD_RUN_ID)
        self.assertNotIn("hold", state.get("phase", ""))
        self.assertEqual(len(saved), 2)  # reserved + confirmed
        urwe.issue(state, [("g", "t", "ctx", dest, "case-1")], saved.append,
                   lambda: None, delegate)
        self.assertEqual(len(calls), 1)  # already assigned -> no second dispatch

    def test_panel_score_requires_ten_runs(self):
        with self.assertRaises(ContractError):
            urwe.panel_score({"assignments": {"a": {}, "b": {}}, "plan": {}})

    def test_tick_policy_hold_and_dispatch_failure(self):
        def save_json(path, value):
            Path(path).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        with tempfile.TemporaryDirectory() as d:
            def boom(*a):
                raise AssertionError("delegate must not fire under a policy hold")
            urwe.tick(Path(d), save_json, lambda: "maintenance_window", boom)
            state = json.loads((Path(d) / "rag-reranker" / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["phase"], "judging")
            self.assertEqual(state["lastHold"], "maintenance_window")
        with tempfile.TemporaryDirectory() as d:
            state_path = Path(d) / "rag-reranker" / "state.json"
            urwe.tick(Path(d), save_json, lambda: None, lambda *a: {"ok": False})
            state = json.loads(state_path.read_text(encoding="utf-8"))
            # issue() marks hold in memory only; what persists is the "reserved"
            # destination marker. The NEXT tick hits the dispatch_unconfirmed
            # require and durably saves phase=hold. Regression-pinned contract.
            self.assertEqual(state["phase"], "judging")
            reserved = [v for row in state["assignments"].values() for v in row.values()]
            self.assertIn("reserved", reserved)
            urwe.tick(Path(d), save_json, lambda: None, lambda *a: {"ok": False})
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["phase"], "hold")
            self.assertEqual(state["lastHold"], "dispatch_unconfirmed")


class TestFastSessionInventory(unittest.TestCase):
    def test_bucket_ranges(self):
        self.assertEqual(sif.bucket(0), "0")
        self.assertEqual(sif.bucket(500), "<1KB")
        self.assertEqual(sif.bucket(5000), "1-10KB")
        self.assertEqual(sif.bucket(50000), "10-100KB")
        self.assertEqual(sif.bucket(500000), "100KB-1MB")
        self.assertEqual(sif.bucket(5000000), "1-10MB")
        self.assertEqual(sif.bucket(50000000), ">10MB")

    def test_session_date_extraction(self):
        self.assertEqual(sif.session_date("2026/11/16/rollout-1.jsonl"), "2026-11-16")
        self.assertEqual(sif.session_date("2026\\11\\16\\rollout-1.jsonl"), "2026-11-16")
        self.assertEqual(sif.session_date("root_file.jsonl"), "")


if __name__ == "__main__":
    unittest.main()
