"""Fixture tests for scripts/cycle_metrics.py (cycle1101-cycle-metrics).

Covers W1: median duration, rerun detection, <1min run count, and
queue-depth vs free-slot calculation from fake inputs. Read-only module.
"""
import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import cycle_metrics

NOW = dt.datetime(2026, 11, 1, 13, 0, 0)


def _mk_run(runs: Path, name: str, start: dt.datetime, end: dt.datetime):
    d = runs / name
    d.mkdir()
    meta = d / "meta.json"
    meta.write_text("{}", encoding="utf-8")
    for p in (meta, d):
        os.utime(p, (end.timestamp(), end.timestamp()))


def _mk_fixtures(tmp: Path):
    runs = tmp / "runs"
    runs.mkdir()
    # alpha runs twice (rerun), beta once; durations 10min / 0.5min / 20min
    _mk_run(runs, "20261101-100000_PASTE_DEVIN_alpha_20261101_aaa11111",
            dt.datetime(2026, 11, 1, 10, 0, 0), dt.datetime(2026, 11, 1, 10, 10, 0))
    _mk_run(runs, "20261101-110000_PASTE_DEVIN_alpha_20261101_bbb22222",
            dt.datetime(2026, 11, 1, 11, 0, 0), dt.datetime(2026, 11, 1, 11, 0, 30))
    _mk_run(runs, "20261101-120000_PASTE_DEVIN_beta_20261101_ccc33333",
            dt.datetime(2026, 11, 1, 12, 0, 0), dt.datetime(2026, 11, 1, 12, 20, 0))

    queue = tmp / "devin.md"
    queue.write_text("# head\n\n## 큐\n\n- [ ] open-a\n- [ ] open-b\n"
                     "- [~] claimed-c\n- [x] done-d\n", encoding="utf-8")

    locks = tmp / "locks"
    locks.mkdir()
    (locks / "a.json").write_text("{}", encoding="utf-8")
    (locks / "b.json").write_text("{}", encoding="utf-8")
    (locks / "not-a-lock.tmp").write_text("x", encoding="utf-8")

    config = tmp / "dispatch.config.json"
    config.write_text(json.dumps({"maxConcurrent": 5}), encoding="utf-8")

    return runs, queue, locks, config


class CycleMetricsFixtureTest(unittest.TestCase):
    def test_codex_sessions_use_the_report_window(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runs, queue, locks, config = _mk_fixtures(root)
            sessions = root / "sessions"
            sessions.mkdir()
            for clock in ("10-59-59", "12-00-00", "13-00-01"):
                (sessions / f"rollout-2026-11-01T{clock}-fixture.jsonl").write_text(
                    "{}\n", encoding="utf-8")
            report = cycle_metrics.collect(str(runs), str(queue), str(locks), str(config),
                                          sessions_dir=str(sessions), now=NOW, hours=2.0,
                                          task_xml=cycle_metrics.SCHTASKS_XML_5M)
            self.assertEqual(report["codex_sessions"]["status"], "ok")
            self.assertEqual(report["codex_sessions"]["sessions"], 1)

    def test_fixture_metrics(self):
        with tempfile.TemporaryDirectory() as td:
            runs, queue, locks, config = _mk_fixtures(Path(td))
            res = cycle_metrics.collect(
                runs_dir=str(runs), queue_file=str(queue),
                locks_dir=str(locks), config_path=str(config),
                reload_dir=str(Path(td) / "no-reload"), sessions_dir=None,
                now=NOW, hours=24.0,
                task_xml=cycle_metrics.SCHTASKS_XML_5M)

            r = res["runs"]
            self.assertEqual(r["total"], 3)
            self.assertEqual(r["median_min"], 10.0)
            self.assertEqual(r["under_1m"], 1)
            self.assertGreaterEqual(r["reruns"]["total"], 1)

            q = res["queue"]
            self.assertEqual(q["open"], 2)
            self.assertEqual(q["claimed"], 1)
            self.assertEqual(q["done"], 1)
            self.assertEqual(q["max_concurrent"], 5)
            self.assertEqual(q["active_locks"], 2)
            self.assertEqual(q["free_slots"], 3)

            self.assertEqual(res["dispatch_watch"]["tick_interval_s"], 300)
            self.assertEqual(res["codex_sessions"]["status"], "NOT_AVAILABLE")
            self.assertEqual(res["reload_and_smoke"]["status"], "NOT_AVAILABLE")


    def test_collect_uses_one_lock_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            runs,queue,locks,config=_mk_fixtures(Path(directory))
            config.write_text(json.dumps({"maxConcurrent": 5}), encoding="utf-8-sig")
            first=[str(locks/'a.json'),str(locks/'b.json')]
            with patch.object(cycle_metrics.glob,'glob',side_effect=[first,first[:1]]) as enumerate_locks, patch.object(cycle_metrics.pulse,'compute',wraps=cycle_metrics.pulse.compute) as compute:
                result=cycle_metrics.collect(str(runs),str(queue),str(locks),str(config),sessions_dir=None,now=NOW,hours=24.0,task_xml=cycle_metrics.SCHTASKS_XML_5M)
            self.assertEqual(result['queue']['active_locks'],compute.call_args.args[3],'sections must share the same lock observation')
            enumerate_locks.assert_called_once()
            self.assertEqual(result['queue']['active_locks'],2)
            self.assertEqual(result['queue']['max_concurrent'],5)
            self.assertEqual(result['queue']['free_slots'],3)
            self.assertEqual(result['runs']['total'],3)

if __name__ == "__main__":
    unittest.main()
