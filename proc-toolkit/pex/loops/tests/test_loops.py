"""pex loops contract tests - fixture-only, no live process/network access."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

LANE = Path(__file__).resolve().parents[1]
PEX = LANE.parent
FIXTURES = PEX / "_contract" / "fixtures"
SERIES = FIXTURES / "series"
SPEC = importlib.util.spec_from_file_location("pex_loops", LANE / "loops.py")
loops = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(loops)

PYKEY = "python.exe|0e2874cd3940"
NODEKEY = "node.exe|0d82b57f86b5"


def _series():
    return loops.load_series(SERIES)


def _cli(*argv, cwd=PEX):
    return subprocess.run([sys.executable, "-B", str(LANE / "loops.py"), *argv],
                          cwd=str(cwd), capture_output=True, text=True, timeout=30)


class LoadSeriesTests(unittest.TestCase):
    def test_series_sorted_by_taken_at(self):
        snaps = _series()
        self.assertEqual(len(snaps), 5)
        taken = [s["taken_at"] for s in snaps]
        self.assertEqual(taken, sorted(taken))
        self.assertTrue(taken[0].endswith("18:50:30+09:00"))

    def test_malformed_json_becomes_schema_pseudo_snap(self):
        snaps = loops.load_series(FIXTURES)
        bad = [s for s in snaps if s.get("errors")]
        self.assertTrue(any(e["error_class"] == "schema"
                            for s in bad for e in s["errors"]))
        findings = loops.detect(snaps)
        self.assertTrue(any(f["error_class"] == "schema" for f in findings))

    def test_ndjson_snapshot_and_bad_line(self):
        snap = json.loads((SERIES / "s1.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "history.ndjson"
            p.write_text(json.dumps(snap) + "\n"
                         + '{"taken_at":"x","count":4,"summary":"+1 -0"}\n'
                         + "{not json\n", encoding="utf-8")
            snaps = loops.load_series(td)
        full = [s for s in snaps if s.get("procs")]
        errs = [e for s in snaps for e in s.get("errors") or []]
        self.assertEqual(len(full), 1)
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["error_class"], "schema")

    def test_unreadable_dir_yields_schema_not_traceback(self):
        snaps = loops.load_series("no/such/dir-pex-loops")
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["errors"][0]["error_class"], "schema")


class DetectTests(unittest.TestCase):
    def test_python_worker_crash_loop(self):
        findings = loops.detect(_series())
        crash = [f for f in findings if f["error_class"] == "crash"]
        self.assertEqual(len(crash), 1)
        f = crash[0]
        self.assertEqual(f["key"], PYKEY)
        self.assertEqual(f["name"], "python.exe")
        self.assertEqual(f["restarts"], 5)
        self.assertEqual(len(f["uids"]), 5)
        self.assertAlmostEqual(f["period_s"], 60.0)
        self.assertEqual(f["error_class"], "crash")
        self.assertEqual(f["score"], 1.0)  # 5/6 base, period<120 boost -> cap
        self.assertEqual(f["first"], 1762681801.0)
        self.assertEqual(f["last"], 1762682041.0)

    def test_zombie_finding(self):
        findings = loops.detect(_series())
        z = [f for f in findings if f["error_class"] == "zombie"]
        self.assertEqual(len(z), 1)
        self.assertEqual(z[0]["key"], NODEKEY)
        self.assertEqual(z[0]["uids"], ["6000@1762681800"])

    def test_window_limits_counted_restarts(self):
        snaps = _series()
        crash = [f for f in loops.detect(snaps, window_s=100, min_restarts=3)
                 if f["error_class"] == "crash"]
        self.assertEqual(crash, [])
        small = loops.detect(snaps, window_s=100, min_restarts=2)
        py = [f for f in small if f["key"] == PYKEY]
        self.assertEqual(len(py), 1)
        self.assertLess(py[0]["restarts"], 5)
        self.assertEqual(py[0]["restarts"], 2)

    def test_min_restarts_threshold(self):
        crash = [f for f in loops.detect(_series(), min_restarts=6)
                 if f["error_class"] == "crash"]
        self.assertEqual(crash, [])
        self.assertEqual(
            len([f for f in loops.detect(_series(), min_restarts=5)
                 if f["error_class"] == "crash"]), 1)

    def test_same_uid_across_snaps_is_not_a_loop(self):
        snaps = _series()[:1] * 4  # same incarnation re-observed
        self.assertEqual([f for f in loops.detect(snaps)
                          if f["error_class"] == "crash"], [])

    def test_stable_uids_and_other_keys_quiet(self):
        keys = {f["key"] for f in loops.detect(_series())
                if f["error_class"] == "crash"}
        self.assertEqual(keys, {PYKEY})

    def test_malformed_inputs_never_traceback(self):
        for bad in (None, {}, {"procs": "x"}, {"procs": [None, {"pid": "y"}]},
                    {"procs": [{"key": 1, "uid": {}, "status": []}]}, "snap", 7):
            self.assertEqual(loops.detect([bad]), [])
        self.assertEqual(loops.detect("notalist"), [])
        self.assertEqual(loops.detect(None), [])

    def test_snapshot_errors_passthrough(self):
        snaps = [{"procs": [], "errors": [
            {"stage": "collect", "error_class": "permission", "detail": "denied"}]}]
        f = loops.detect(snaps)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["error_class"], "permission")
        self.assertEqual(loops.detect(snaps * 2), f)  # deduped across snaps

    def test_score_scales_without_boost(self):
        mk = lambda ct: {"procs": [{"key": "k|h", "uid": "p@%d" % ct,
                                    "name": "k", "create_time": float(ct),
                                    "status": "running"}]}
        # 300s gaps: no <120s boost; 3 uids / (3*2) = 0.5
        f = loops.detect([mk(0), mk(300), mk(600)], min_restarts=3)
        self.assertEqual(len(f), 1)
        self.assertAlmostEqual(f[0]["score"], 0.5)
        self.assertAlmostEqual(f[0]["period_s"], 300.0)


class CliTests(unittest.TestCase):
    def test_help_exit_0(self):
        r = _cli("--help")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_dir_exit_2_with_findings(self):
        r = _cli("--dir", str(SERIES))
        self.assertEqual(r.returncode, 2, r.stderr)
        report = json.loads(r.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["counts"]["crash"], 1)
        self.assertEqual(report["counts"]["zombie"], 1)
        self.assertEqual(report["snaps_loaded"], 5)

    def test_clean_dir_exit_0(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "s1.json").write_text(
                (SERIES / "s1.json").read_text(encoding="utf-8"), encoding="utf-8")
            r = _cli("--dir", td)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_dir_exit_1_no_traceback(self):
        r = _cli("--dir", "no/such/dir-pex-loops")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(json.loads(r.stdout)["error_class"], "schema")

    def test_fixtures_dir_has_schema_finding_exit_2(self):
        r = _cli("--dir", str(FIXTURES))
        self.assertEqual(r.returncode, 2)
        report = json.loads(r.stdout)
        self.assertGreaterEqual(report["counts"].get("schema", 0), 1)

    def test_format_text(self):
        r = _cli("--dir", str(SERIES), "--format", "text")
        self.assertEqual(r.returncode, 2)
        self.assertIn("CRASH " + PYKEY, r.stdout)
        self.assertIn("ZOMBIE " + NODEKEY, r.stdout)


if __name__ == "__main__":
    unittest.main()
