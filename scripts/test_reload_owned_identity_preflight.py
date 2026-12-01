"""Focused tests for reload_owned_identity_preflight.py - synthetic fixtures.

Protection assertions (per directive): unknown service / PID reuse /
wrong path / active foreign test / ambiguous ownership must all HOLD.
Never queries WMI; rows are injected exports; var/dev-reload fixtures
live under temp roots.
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reload_owned_identity_preflight as pf  # noqa: E402

T0 = "2026-11-09T08:00:00+00:00"
T1 = "2026-11-09T08:00:10+00:00"   # +10s
T2 = "2026-11-09T08:01:00+00:00"   # +70s
ROOT = r"C:\AbandonWare\demo-1\demo-1\src"
WATCH_CMD = ('powershell.exe -NoProfile -File '
             '"C:\\AbandonWare\\demo-1\\demo-1\\src\\scripts'
             '\\dev_reload_watch.ps1"')


def _ctx(root=ROOT, state=None, evidence_absent=True, log_stopped=False,
         snapshots=None, rows=None):
    ctx = {"rootPrefix": pf.normalize_root(root),
           "watchState": state,
           "snapshots": snapshots or {},
           "devReloadEvidenceAbsent": evidence_absent,
           "logStopped": log_stopped}
    return ctx


def _row(pid, name="powershell.exe", cmd=None, created=T0):
    return {"processId": pid, "processName": name,
            "creationDate": created, "commandLine": cmd}


class ReadableCommands(unittest.TestCase):
    def test_watcher_this_root_owned(self):
        cls, reason, _ = pf.classify_row(
            _row(100, cmd=WATCH_CMD), _ctx())
        self.assertEqual(cls, "OWNED_WATCHER")

    def test_foreign_readable(self):
        cls, reason, _ = pf.classify_row(
            _row(100, cmd="powershell.exe -File other.ps1"), _ctx())
        self.assertEqual(cls, "FOREIGN")

    def test_watcher_wrong_path_holds(self):
        wrong = WATCH_CMD.replace(r"C:\AbandonWare", r"D:\Other")
        cls, reason, _ = pf.classify_row(_row(100, cmd=wrong), _ctx())
        self.assertEqual(cls, "UNPROVEN_OVERLAP")
        self.assertEqual(reason, "cmd-watcher-wrong-or-unrooted")

    def test_watcher_relative_path_holds(self):
        rel = "powershell.exe -File scripts\\dev_reload_watch.ps1"
        cls, reason, _ = pf.classify_row(_row(100, cmd=rel), _ctx())
        self.assertEqual(cls, "UNPROVEN_OVERLAP")


class BlindRowDisjointness(unittest.TestCase):
    def test_no_evidence_disjoint(self):
        cls, reason, _ = pf.classify_row(_row(500), _ctx(evidence_absent=True))
        self.assertEqual(cls, "FOREIGN_DISJOINT")

    def test_log_stopped_disjoint(self):
        cls, reason, _ = pf.classify_row(
            _row(500), _ctx(evidence_absent=False, state=None,
                            log_stopped=True))
        self.assertEqual(cls, "FOREIGN_DISJOINT")

    def test_predates_dead_watcher_arm(self):
        state = {"pid": 900, "pidLive": False, "updatedAt": pf._epoch(T2),
                 "armCreation": T1}
        # blind row created BEFORE dead watcher's last arm -> disjoint
        cls, reason, _ = pf.classify_row(
            _row(500, created=T0), _ctx(evidence_absent=False, state=state))
        self.assertEqual(cls, "FOREIGN_DISJOINT")

    def test_after_dead_watcher_arm_holds(self):
        state = {"pid": 900, "pidLive": False, "updatedAt": pf._epoch(T0),
                 "armCreation": T0}
        # blind row newer than the last arm -> possible fresh unrecorded
        cls, reason, _ = pf.classify_row(
            _row(500, created=T2), _ctx(evidence_absent=False, state=state))
        self.assertEqual(cls, "UNPROVEN_OVERLAP")

    def test_state_pid_live_match_owned(self):
        state = {"pid": 700, "pidLive": True, "updatedAt": pf._epoch(T0),
                 "armCreation": T0}
        cls, reason, _ = pf.classify_row(
            _row(700, created=T0), _ctx(evidence_absent=False, state=state))
        self.assertEqual(cls, "OWNED_WATCHER")

    def test_pid_reuse_ambiguous_holds(self):
        state = {"pid": 700, "pidLive": False, "updatedAt": pf._epoch(T0),
                 "armCreation": T0}
        cls, reason, _ = pf.classify_row(
            _row(700, created=T2), _ctx(evidence_absent=False, state=state))
        self.assertEqual(cls, "UNPROVEN_OVERLAP")
        self.assertEqual(reason, "pid-reuse-ambiguous")


class SnapshotRules(unittest.TestCase):
    def _ctx_elevated(self, verdict):
        snap = {100: {"verdict": verdict, "creationDate": T0}}
        return _ctx(evidence_absent=False, snapshots=snap)

    def test_elevated_watcher(self):
        cls, _, _ = pf.classify_row(_row(100), self._ctx_elevated("watcher"))
        self.assertEqual(cls, "OWNED_WATCHER")

    def test_elevated_foreign(self):
        cls, _, _ = pf.classify_row(_row(100), self._ctx_elevated("foreign"))
        self.assertEqual(cls, "FOREIGN_DISJOINT")


class GateVerdicts(unittest.TestCase):
    def test_admit_when_all_proven(self):
        rows = [
            _row(1, cmd="powershell.exe -File x.ps1"),          # foreign
            _row(2, cmd=WATCH_CMD),                              # owned watcher
            _row(3), _row(4), _row(5),                           # blind
        ]
        out = pf.gate(rows, _ctx(evidence_absent=True))
        self.assertEqual(out["verdict"], "ADMIT")
        self.assertEqual(out["counts"]["unprovenOverlap"], 0)
        self.assertEqual(out["counts"]["ownedWatcher"], 1)
        self.assertEqual(out["counts"]["foreignDisjoint"], 3)

    def test_dot_report_shape_16_blind(self):
        # 19 rows: 3 readable + 16 blind foreign -> gate admits when no
        # watcher evidence exists (today it throws unproven and stops).
        rows = [_row(i + 1) for i in range(16)]
        rows += [_row(20, cmd="powershell.exe -File a.ps1"),
                 _row(21, cmd="powershell.exe -File b.ps1"),
                 _row(22, cmd="powershell.exe -File c.ps1")]
        out = pf.gate(rows, _ctx(evidence_absent=True))
        self.assertEqual(out["verdict"], "ADMIT")
        self.assertEqual(out["counts"]["foreignDisjoint"], 16)

    def test_hold_on_unknown_service(self):
        out = pf.gate([_row(9)], _ctx(evidence_absent=False))
        self.assertEqual(out["verdict"], "HOLD")
        self.assertEqual(out["hold"][0]["pid"], 9)

    def test_hold_on_active_foreign_test_shape(self):
        # state live, blind row cannot be disjointed -> HOLD
        state = {"pid": 700, "pidLive": True, "updatedAt": pf._epoch(T0),
                 "armCreation": T0}
        rows = [_row(700, created=T0), _row(800, created=T1)]
        out = pf.gate(rows, _ctx(evidence_absent=False, state=state))
        self.assertEqual(out["verdict"], "HOLD")
        self.assertEqual(out["hold"][0]["pid"], 800)


class CliAndHelpers(unittest.TestCase):
    def test_epoch_variants(self):
        self.assertEqual(pf._epoch("/Date(1762708800000)/"), 1762708800.0)
        self.assertIsNone(pf._epoch("not-a-date"))
        self.assertIsNone(pf._epoch(None))
        self.assertTrue(pf.same_instant(T0, T0))
        self.assertFalse(pf.same_instant(T0, T1))

    def test_not_powershell_disjoint(self):
        cls, _, _ = pf.classify_row(
            _row(1, name="svchost.exe"), _ctx())
        self.assertEqual(cls, "FOREIGN_DISJOINT")

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as td:
            rows_f = Path(td) / "rows.json"
            rows_f.write_text(json.dumps(
                {"rows": [_row(1)]}), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = pf.main(["--root", td, "--rows", str(rows_f)])
            out = json.loads(buf.getvalue())
            self.assertEqual(code, 0)
            self.assertEqual(out["verdict"], "ADMIT")
            # HOLD path
            vdir = Path(td) / "var" / "dev-reload"
            vdir.mkdir(parents=True)
            (vdir / "watch.state.json").write_text(json.dumps(
                {"pid": 42, "status": "armed",
                 "updatedAt": T0}), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = pf.main(["--root", td, "--rows", str(rows_f)])
            out = json.loads(buf.getvalue())
            self.assertEqual(code, 3)
            self.assertEqual(out["verdict"], "HOLD")


class IdentityBindingTests(unittest.TestCase):
    """A current PID cannot attest its own identity or reuse stale evidence."""

    def _gate(self, created=T1, snapshot_time=T0, watcher=True,
              with_snapshot=True, arm_creation=None):
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "var" / "dev-reload"
            state_dir.mkdir(parents=True)
            (state_dir / "watch.state.json").write_text(json.dumps(
                {"pid": 700, "status": "armed", "updatedAt": T0}),
                encoding="utf-8")
            rows = [_row(700, created=created)]
            snapshot = {"writerElevated": True, "rows": [{
                "processId": 700, "creationDate": snapshot_time,
                "commandLen": 42, "commandHash": "synthetic",
                "isDevWatch": watcher, "rootHit": watcher,
            }]} if with_snapshot else None
            return pf.gate(rows, pf.build_ctx(
                td, rows, snapshot, arm_creation=arm_creation))

    def test_build_ctx_does_not_self_attest_pid(self):
        self.assertEqual(self._gate(with_snapshot=False)["verdict"], "HOLD")

    def test_stale_watcher_snapshot_holds(self):
        # Even an otherwise matching independent state must not mask stale
        # snapshot evidence. Ten seconds is a different PID incarnation.
        self.assertEqual(self._gate(arm_creation=T1)["verdict"], "HOLD")

    def test_stale_foreign_snapshot_holds(self):
        self.assertEqual(self._gate(watcher=False)["verdict"], "HOLD")

    def test_invalid_snapshot_time_holds(self):
        for stamp in (None, "not-a-date"):
            with self.subTest(stamp=stamp):
                self.assertEqual(self._gate(snapshot_time=stamp)["verdict"],
                                 "HOLD")

    def test_matching_snapshot_preserves_verdict(self):
        for watcher, expected in ((True, "OWNED_WATCHER"),
                                  (False, "FOREIGN_DISJOINT")):
            with self.subTest(watcher=watcher):
                result = self._gate(created=T0, watcher=watcher)
                self.assertEqual(result["verdict"], "ADMIT")
                self.assertEqual(result["rows"][0]["class"], expected)

    def test_independent_state_requires_exact_creation(self):
        self.assertEqual(self._gate(with_snapshot=False,
                                    arm_creation=T0)["verdict"], "HOLD")
        self.assertEqual(self._gate(created=T0, with_snapshot=False,
                                    arm_creation=T0)["verdict"], "ADMIT")


class ProtectionAssertions(unittest.TestCase):
    """Directive mutants: every ambiguous shape must HOLD, never ADMIT."""

    def test_all_mutants_hold(self):
        state_live = {"pid": 700, "pidLive": True,
                      "updatedAt": pf._epoch(T0), "armCreation": T0}
        cases = {
            "unknown-service": ([_row(9)], _ctx(evidence_absent=False)),
            "pid-reuse": ([_row(700, created=T2)],
                          _ctx(evidence_absent=False,
                               state={"pid": 700, "pidLive": False,
                                      "updatedAt": pf._epoch(T0),
                                      "armCreation": T0})),
            "wrong-path": ([_row(9, cmd=WATCH_CMD.replace(
                               "C:\\AbandonWare", "D:\\x"))], _ctx()),
            "active-foreign-test": ([_row(700, created=T0),
                                     _row(800, created=T1)],
                                    _ctx(evidence_absent=False,
                                         state=state_live)),
            "ambiguous-ownership": ([_row(42, name="pwsh.exe",
                                          created=T1)],
                                    _ctx(evidence_absent=False,
                                         state=state_live)),
        }
        for name, (rows, ctx) in cases.items():
            out = pf.gate(rows, ctx)
            self.assertEqual(out["verdict"], "HOLD", name)


if __name__ == "__main__":
    unittest.main()
