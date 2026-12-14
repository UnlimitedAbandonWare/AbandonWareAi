"""Focused tests for codex_sandbox_prepare_preflight.py - synthetic fixtures.

No live .codex reads, no subprocess, no ACL mutation. Temp trees simulate
sandbox logs, runtimes bins, and deny coverage (injected acl_probe).
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_sandbox_prepare_preflight as pf  # noqa: E402


def _opts(**kw):
    class A:
        pass
    a = A()
    a.root = kw.get("root", str(Path(__file__).resolve().parents[1]))
    a.sandbox_dir = kw.get("sandbox_dir")
    a.runtimes_root = kw.get("runtimes_root")
    a.codex_home = kw.get("codex_home")
    a.deny_user = kw.get("deny_user", "HOST\\user")
    a.no_subprocess = kw.get("no_subprocess", True)
    a.acl_probe = kw.get("acl_probe")
    a.fixture_errors = kw.get("fixture_errors")
    return a


def _write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _mk_tree(tmp: Path, log_lines=None, with_runtime=True,
             codex_home=True, setup_error=None):
    home = tmp / ".codex"
    if codex_home:
        sb = home / ".sandbox"
        sb.mkdir(parents=True)
        if log_lines is not None:
            _write(sb / "sandbox.2026-11-09.log", "\n".join(log_lines))
        if setup_error is not None:
            _write(home / "setup_error.json", json.dumps(setup_error))
    runtimes = tmp / "runtimes"
    if with_runtime:
        b = runtimes / "cua_node" / "abc123" / "bin"
        b.mkdir(parents=True)
        (b / "node_repl.exe").write_bytes(b"x")
        (b / "VCRUNTIME140_1.dll").write_bytes(b"y")
        (b / "readme.txt").write_bytes(b"z")  # non-exec ext
    return home, runtimes


class ErrorLineClassification(unittest.TestCase):
    """Directive contract: PREPARE != policy DENIED != pending != runtime."""

    def test_prepare_markers(self):
        for line in (
                "setup error: setup refresh had errors",
                "exec-server rejected request (-32603): helper_unknown_error",
                "runtime read/execute validation failed: x open ACL target",
                "setup refresh completed with errors",
                "share violation (os error 32)"):
            self.assertEqual(pf.classify_error_line(line), "PREPARE_FAILED", line)

    def test_policy_denied_markers(self):
        for line in (
                "write denied AskForApprovalNever",
                "command denied by policy",
                "user denied the request",
                "tool call not approved by user"):
            self.assertEqual(pf.classify_error_line(line), "POLICY_DENIED", line)

    def test_pending_markers(self):
        for line in ("approval pending on host UI",
                     "awaiting approval for exec",
                     "requires approval before continue"):
            self.assertEqual(pf.classify_error_line(line), "PENDING_APPROVAL", line)

    def test_runtime_and_benign(self):
        self.assertEqual(pf.classify_error_line("hide users: failed"), "BENIGN")
        self.assertEqual(pf.classify_error_line("os error 5 access denied"),
                         "RUNTIME_ERROR")
        self.assertEqual(pf.classify_error_line("nullpointer exception"),
                         "RUNTIME_ERROR")
        self.assertEqual(pf.classify_error_line("all good"), "NOISE")

    def test_classes_are_disjoint(self):
        classes = {pf.classify_error_line(l) for l in (
            "setup refresh had errors", "denied by policy",
            "awaiting approval", "os error 5")}
        self.assertEqual(classes, {"PREPARE_FAILED", "POLICY_DENIED",
                                   "PENDING_APPROVAL", "RUNTIME_ERROR"})


class RefreshClassification(unittest.TestCase):
    def test_completed(self):
        tail = ["setup error: setup refresh had errors",
                "setup binary completed errors=[]"]
        self.assertEqual(pf.classify_refresh(tail), "completed")

    def test_failed_after_completed_uses_last(self):
        tail = ["setup binary completed errors=[]",
                "setup error: setup refresh had errors"]
        self.assertEqual(pf.classify_refresh(tail), "failed")

    def test_unknown_and_empty(self):
        self.assertEqual(pf.classify_refresh(["noise line"]), "unknown")
        self.assertEqual(pf.classify_refresh([]), "unknown")


class NativeProbeOutput(unittest.TestCase):
    def test_utf8_child_output_on_cp949_desktop(self):
        native = mock.Mock(stdout="실행 결과".encode("utf-8"), returncode=0)
        with mock.patch.object(pf.subprocess, "run", return_value=native):
            self.assertEqual(pf._subp(["fixture.exe"]), ("실행 결과", 0))

    def test_windows_code_page_fallback(self):
        native = mock.Mock(stdout="실행 결과".encode("cp949"), returncode=2)
        with mock.patch.object(pf.subprocess, "run", return_value=native), \
                mock.patch("locale.getpreferredencoding", return_value="cp949"):
            self.assertEqual(pf._subp(["fixture.exe"]), ("실행 결과", 2))


class Verdicts(unittest.TestCase):
    def _completed(self, coverage, count=2):
        return {"signals": {
            "codexHomeExists": True, "lastRefresh": "completed",
            "execFileCount": count, "denyCoverage": coverage,
        }, "notObserved": []}

    def _coverage(self, **updates):
        cov = {"checked": 2, "covered": 2, "missing": 0,
               "probeErrors": 0, "truncated": 0}
        cov.update(updates)
        return cov

    def _assert_incomplete(self, res):
        verdict, code, reasons, repair = pf.verdict(res)
        self.assertEqual((verdict, code), ("BLOCKED_INDETERMINATE", 3))
        self.assertIsNone(repair)
        self.assertTrue(reasons)

    def test_disabled_desktop_service_blocks_even_with_healthy_acl_evidence(self):
        res = self._completed(self._coverage())
        res["signals"].update(appVersion="26.1209.2770.0", desktopService={
            "state": "Stopped", "startMode": "Disabled",
        })
        self.assertEqual(pf.verdict(res), (
            "BLOCKED_DESKTOP_SERVICE", 3, ["desktop-sandbox-service:disabled"], None,
        ))

    def test_disabled_service_does_not_offer_acl_heal(self):
        res = self._completed(self._coverage())
        res["signals"].update(lastRefresh="failed", desktopService={
            "state": "Stopped", "startMode": "Disabled",
        })
        self.assertEqual(pf.verdict(res)[0], "BLOCKED_DESKTOP_SERVICE")
        self.assertIsNone(pf.verdict(res)[3])

    def test_service_recovery_restores_original_preflight_path(self):
        res = self._completed(self._coverage())
        res["signals"].update(appVersion="26.1209.5187.0", desktopService={
            "state": "Running", "startMode": "Auto",
        })
        self.assertEqual(pf.verdict(res)[:2], ("PASS", 0))

    def test_unobserved_service_is_indeterminate_for_installed_desktop(self):
        res = self._completed(self._coverage())
        res["signals"].update(appVersion="26.1209.5187.0", desktopService=None)
        self._assert_incomplete(res)

    def test_completed_without_coverage_blocks(self):
        self._assert_incomplete(self._completed(None))

    def test_completed_probe_errors_block(self):
        for errors in (1, 2):
            with self.subTest(errors=errors):
                self._assert_incomplete(self._completed(self._coverage(
                    checked=2-errors, covered=2-errors, probeErrors=errors)))

    def test_completed_truncated_blocks(self):
        self._assert_incomplete(self._completed(self._coverage(
            checked=600, covered=600, truncated=1), count=601))

    def test_completed_count_mismatch_blocks(self):
        for count, cov in ((0, self._coverage(checked=0, covered=0)),
                           (3, self._coverage()),
                           (2, self._coverage(covered=1))):
            with self.subTest(count=count, coverage=cov):
                self._assert_incomplete(self._completed(cov, count=count))

    def test_missing_with_incomplete_coverage_stays_repairable(self):
        for extras in ({"probeErrors": 1}, {"truncated": 1}):
            with self.subTest(extras=extras):
                result = pf.verdict(self._completed(self._coverage(
                    checked=1, covered=0, missing=1, **extras)))
                self.assertEqual(result[:2], ("PREPARE_FAILED_REPAIRABLE", 2))
                self.assertTrue(any("deny-coverage-missing" in r
                                    for r in result[2]))
                self.assertTrue(any("incomplete" in r for r in result[2]))
                self.assertIsNotNone(result[3])

    def test_repairable_on_os32_and_failed_refresh(self):
        with tempfile.TemporaryDirectory() as td:
            home, rt = _mk_tree(Path(td), log_lines=[
                "setup error: setup refresh had errors",
                "runtime read/execute validation failed: "
                "open ACL target (os error 32)"])
            res = pf.collect(_opts(codex_home=str(home),
                                   runtimes_root=str(rt),
                                   acl_probe=lambda p, u: False))
            v, code, reasons, repair = pf.verdict(res)
            self.assertEqual(v, "PREPARE_FAILED_REPAIRABLE")
            self.assertEqual(code, 2)
            self.assertTrue(any("os-error-32" in r or "lastRefresh" in r
                                for r in reasons))
            self.assertIn("codex_sandbox_doctor.ps1 -Action Heal",
                          repair["heal"])

    def test_repairable_on_deny_gap_even_when_refresh_ok(self):
        with tempfile.TemporaryDirectory() as td:
            home, rt = _mk_tree(Path(td), log_lines=[
                "setup binary completed errors=[]"])
            res = pf.collect(_opts(codex_home=str(home),
                                   runtimes_root=str(rt),
                                   acl_probe=lambda p, u: False))
            v, code, reasons, repair = pf.verdict(res)
            self.assertEqual(v, "PREPARE_FAILED_REPAIRABLE")
            self.assertTrue(any("deny-coverage-missing" in r for r in reasons))

    def test_pass_when_covered_and_completed(self):
        with tempfile.TemporaryDirectory() as td:
            home, rt = _mk_tree(Path(td), log_lines=[
                "setup binary completed errors=[]"])
            res = pf.collect(_opts(codex_home=str(home),
                                   runtimes_root=str(rt),
                                   acl_probe=lambda p, u: True))
            v, code, reasons, repair = pf.verdict(res)
            self.assertEqual(v, "PASS")
            self.assertEqual(code, 0)
            self.assertIsNone(repair)

    def test_env_missing(self):
        with tempfile.TemporaryDirectory() as td:
            res = pf.collect(_opts(codex_home=str(Path(td) / "nohome"),
                                   runtimes_root=str(Path(td) / "nort")))
            v, code, reasons, repair = pf.verdict(res)
            self.assertEqual(v, "ENV_MISSING")
            self.assertEqual(code, 3)

    def test_indeterminate_when_log_unreadable_signals(self):
        with tempfile.TemporaryDirectory() as td:
            home, rt = _mk_tree(Path(td), log_lines=None, with_runtime=True)
            res = pf.collect(_opts(codex_home=str(home),
                                   runtimes_root=str(rt),
                                   acl_probe=None))
            v, code, reasons, repair = pf.verdict(res)
            self.assertEqual(v, "BLOCKED_INDETERMINATE")
            self.assertEqual(code, 3)
            self.assertIn("sandboxLog:none-found", res["notObserved"])

    def test_setup_error_json_marks_repairable(self):
        with tempfile.TemporaryDirectory() as td:
            home, rt = _mk_tree(Path(td), log_lines=[
                "setup binary completed errors=[]"],
                setup_error={"code": "helper_unknown_error"})
            res = pf.collect(_opts(codex_home=str(home),
                                   runtimes_root=str(rt),
                                   acl_probe=lambda p, u: True))
            v, code, reasons, repair = pf.verdict(res)
            self.assertEqual(v, "PREPARE_FAILED_REPAIRABLE")
            self.assertTrue(any("helper_unknown_error" in r for r in reasons))


class CoverageCompleteness(unittest.TestCase):
    """Historical refresh success cannot replace valid current observations."""

    def _completed(self, **updates):
        signals = {"codexHomeExists": True, "lastRefresh": "completed",
                   "execFileCount": 2, "denyCoverage": self._coverage()}
        signals.update(updates)
        return {"signals": signals, "notObserved": []}

    def _coverage(self, **updates):
        cov = {"checked": 2, "covered": 2, "missing": 0,
               "probeErrors": 0, "truncated": 0}
        cov.update(updates)
        return cov

    def _verdict(self, res):
        try:
            return pf.verdict(res)
        except (AttributeError, TypeError, ValueError) as exc:
            self.fail("observation input validation raised " + type(exc).__name__)

    def _assert_indeterminate(self, res):
        v, code, reasons, repair = self._verdict(res)
        self.assertEqual((v, code, repair), ("BLOCKED_INDETERMINATE", 3, None))
        self.assertTrue(reasons)

    def test_completed_without_coverage_is_indeterminate(self):
        self._assert_indeterminate(self._completed(denyCoverage=None))

    def test_completed_with_probe_errors_is_indeterminate(self):
        self._assert_indeterminate(self._completed(denyCoverage=self._coverage(
            checked=0, covered=0, probeErrors=2)))

    def test_completed_with_truncated_coverage_is_indeterminate(self):
        self._assert_indeterminate(self._completed(
            execFileCount=601, denyCoverage=self._coverage(
                checked=600, covered=600, truncated=1)))

    def test_completed_with_count_mismatch_is_indeterminate(self):
        self._assert_indeterminate(self._completed(denyCoverage=self._coverage(
            checked=1, covered=1)))

    def test_invalid_coverage_counts_are_indeterminate(self):
        absent = object()
        for value in (absent, None, [], "invalid", 2, True):
            with self.subTest(coverage_type=type(value).__name__):
                res = self._completed(denyCoverage=value)
                if value is absent:
                    del res["signals"]["denyCoverage"]
                self._assert_indeterminate(res)
        for field in ("execFileCount", *self._coverage()):
            for value in (absent, None, -1, "2", True, False, 2.0):
                with self.subTest(field=field, value_type=type(value).__name__):
                    res = self._completed()
                    target = (res["signals"] if field == "execFileCount"
                              else res["signals"]["denyCoverage"])
                    if value is absent:
                        del target[field]
                    else:
                        target[field] = value
                    self._assert_indeterminate(res)
        for count, cov in (
                (2, self._coverage(covered=0, missing=1)),
                (2, self._coverage(checked=1, covered=0, missing=1)),
                (2, self._coverage(covered=3, missing=-1)),
                (0, self._coverage(checked=0, covered=0)),
                (-2, self._coverage(checked=-2, covered=-2)),
                (True, self._coverage(checked=True, covered=True)),
                (2.0, self._coverage(checked=2.0, covered=2.0))):
            with self.subTest(count=count, coverage=cov):
                self._assert_indeterminate(self._completed(
                    execFileCount=count, denyCoverage=cov))

    def test_complete_coverage_preserves_pass(self):
        res = self._completed()
        res["notObserved"] = ["appVersion:subprocess-disabled",
                              "doctorTask:subprocess-disabled"]
        v, code, reasons, repair = self._verdict(res)
        self.assertEqual((v, code, repair), ("PASS", 0, None))

    def test_confirmed_failure_preserves_repairable(self):
        for cov in (self._coverage(covered=1, missing=1),
                    self._coverage(checked=1, covered=0, missing=1, probeErrors=1),
                    self._coverage(checked=1, covered=0, missing=1, truncated=1)):
            with self.subTest(coverage=cov):
                v, code, reasons, repair = self._verdict(self._completed(denyCoverage=cov))
                self.assertEqual((v, code), ("PREPARE_FAILED_REPAIRABLE", 2))
                self.assertTrue(any("deny-coverage-missing:1" in r for r in reasons))
                self.assertIsNotNone(repair)
        for failure in ({"setupErrorCode": "helper_unknown_error"},
                        {"lastRefresh": "failed"}, {"logSummary": {"os32": 1}}):
            for cov in (None, [], self._coverage(missing="invalid"),
                        self._coverage(checked=0, covered=0, probeErrors=2)):
                with self.subTest(failure=failure, coverage=cov):
                    v, code, reasons, repair = self._verdict(self._completed(
                        denyCoverage=cov, **failure))
                    self.assertEqual((v, code), ("PREPARE_FAILED_REPAIRABLE", 2))
                    self.assertTrue(any("incomplete" in r for r in reasons))
                    self.assertIsNotNone(repair)

    def test_cli_no_subprocess_cannot_claim_full_pass(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home, rt = _mk_tree(root, log_lines=["setup binary completed errors=[]"])
            before = {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file()
                      else None for p in root.rglob("*")}
            output = io.StringIO()
            with mock.patch.object(pf, "_subp", side_effect=AssertionError(
                    "operational subprocess forbidden")) as subp:
                with contextlib.redirect_stdout(output):
                    code = pf.main(["--root", td, "--codex-home", str(home),
                                    "--runtimes-root", str(rt), "--no-subprocess"])
                subp.assert_not_called()
            result = json.loads(output.getvalue())
            self.assertEqual((code, result["verdict"], result["repair"]),
                             (3, "BLOCKED_INDETERMINATE", None))
            self.assertEqual(result["schemaVersion"], pf.SCHEMA)
            after = {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file()
                     else None for p in root.rglob("*")}
            self.assertEqual(before, after)


class AclParse(unittest.TestCase):
    def test_icacls_deny_match(self):
        text = ("node_repl.exe DESKTOP-M5NOV6K\\nninn:(DENY)(WD,AD)\n"
                "            BUILTIN\\Users:(RX)\n"
                "Successfully processed 1 files")
        self.assertTrue(pf.parse_icacls_denied(text, "DESKTOP-M5NOV6K\\nninn"))

    def test_icacls_allow_only(self):
        text = "x.exe HOST\\user:(RX)\nSuccessfully processed 1 files"
        self.assertFalse(pf.parse_icacls_denied(text, "HOST\\user"))

    def test_icacls_wrong_user(self):
        text = "x.exe OTHER\\bob:(DENY)(WD)\nSuccessfully processed 1 files"
        self.assertFalse(pf.parse_icacls_denied(text, "HOST\\user"))


class CliContract(unittest.TestCase):
    def _run(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = pf.main(argv)
        return code, json.loads(buf.getvalue())

    def test_fixture_errors_mode_groups_classes(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "errors.txt"
            _write(f, "setup refresh had errors\n"
                      "denied by policy\n"
                      "awaiting approval\n"
                      "os error 5\n"
                      "hide users: failed\n")
            code, out = self._run(["--fixture-errors", str(f)])
            self.assertEqual(code, 0)
            self.assertEqual(out["errorClasses"]["PREPARE_FAILED"], 1)
            self.assertEqual(out["errorClasses"]["POLICY_DENIED"], 1)
            self.assertEqual(out["errorClasses"]["PENDING_APPROVAL"], 1)
            self.assertEqual(out["errorClasses"]["RUNTIME_ERROR"], 1)
            self.assertEqual(out["errorClasses"]["BENIGN"], 1)

    def test_cli_writes_nothing_and_json(self):
        with tempfile.TemporaryDirectory() as td:
            home, rt = _mk_tree(Path(td), log_lines=[
                "setup binary completed errors=[]"])
            before = {str(p) for p in Path(td).rglob("*")}
            code, out = self._run(["--codex-home", str(home),
                                   "--runtimes-root", str(rt),
                                   "--no-subprocess"])
            after = {str(p) for p in Path(td).rglob("*")}
            self.assertEqual(before, after)  # read-only gate
            self.assertEqual(out["schemaVersion"], pf.SCHEMA)
            self.assertIn("verdict", out)
            self.assertEqual(code, 3)
            self.assertEqual(out["verdict"], "BLOCKED_INDETERMINATE")


if __name__ == "__main__":
    unittest.main()
