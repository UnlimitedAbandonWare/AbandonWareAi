"""Tests for server_trace_digest.py — fixture-only, zero live calls.

Run:  python -B -m unittest scripts.test_server_trace_digest
   or python -B scripts/test_server_trace_digest.py
All inputs are synthetic fixtures under scripts/fixtures/server_trace/repo or
generated temp repos; no live server, no network, no real log copies.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server_trace_digest as std  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "server_trace" / "repo"
PY = sys.executable or "python"
SCRIPT = Path(std.__file__).resolve()


def run_digest(args):
    """In-process digest call; returns (exit_code, stdout)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = std.main(args)
    return code, buf.getvalue()


def digest_json(fixture, extra=None):
    args = ["--root", str(fixture), "--json", "--no-write"] + list(extra or [])
    code, out = run_digest(args)
    return code, json.loads(out)


def signal_names(doc):
    return {s["signal"] for s in doc["signals"]}


def copy_fixture(tmpdir):
    dst = Path(tmpdir) / "repo"
    shutil.copytree(FIXTURE, dst)
    return dst


def install_boot_noise_rules(root):
    """Keep synthetic DDL cases independent of the checkout's noise policy."""
    configs = root / "configs"
    configs.mkdir(exist_ok=True)
    rule = {
        "id": "boot_ddl",
        "sourceKinds": ["console"],
        "pattern": r"GenerationTarget encountered exception accepting command",
    }
    (configs / "server-trace-noise.json").write_text(
        json.dumps({"rules": [rule]}), encoding="utf-8",
    )


def make_run_repo(tmpdir, out_log_body, run_id="20261005-030000-cccc0003"):
    root = Path(tmpdir)
    rd = root / "var" / "rag-launcher" / run_id
    rd.mkdir(parents=True)
    (rd / "chat-ui-vibe-listener-18180.out.log").write_text(out_log_body,
                                                          encoding="utf-8")
    (root / "var" / "rag-launcher" / "LATEST.json").write_text(
        json.dumps({"runId": run_id}), encoding="utf-8")
    return root


class FixtureRepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="std_fx_")
        self.repo = copy_fixture(self.tmp)
        install_boot_noise_rules(self.repo)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _digest(self, extra=None):
        return digest_json(self.repo, extra)

    def test_01_console_block_fold_fields(self):
        """Exception block folds to one event: app topFrame + deepest rootCause."""
        code, doc = self._digest()
        self.assertEqual(code, 4)  # real errors present
        excs = [e for e in doc["top"] if e["kind"] == "exception"
                and e.get("exceptionClass") == "com.example.lms.DeepException"]
        self.assertTrue(excs)
        e = excs[0]
        self.assertEqual(e["rootCause"], "com.example.lms.DeepException")
        self.assertEqual(e["topFrame"], "com.example.lms.fake.Boom.run")
        self.assertTrue(e["firstTs"].startswith("2026-10-05T01:00:07"))

    def test_02_same_exception_same_fingerprint(self):
        """Blocks differing only in digits/uuid -> one fingerprint, count=2."""
        _, doc = self._digest()
        excs = [e for e in doc["top"] if e["kind"] == "exception"
                and e.get("exceptionClass") == "com.example.lms.DeepException"]
        self.assertEqual(len(excs), 1)
        self.assertEqual(excs[0]["count"], 2)

    def test_03_boot_ddl_noise(self):
        """Duplicate-index DDL warn -> noise 'boot_ddl', hidden unless --include-noise."""
        _, doc = self._digest()
        self.assertGreaterEqual(doc["counts"]["noise"].get("boot_ddl", 0), 1)
        self.assertTrue(all(e["noise"] != "boot_ddl" for e in doc["top"]))
        _, doc2 = self._digest(extra=["--include-noise"])
        self.assertTrue(any(e["noise"] == "boot_ddl" for e in doc2["top"]))

    def test_04_embedded_debug_json_skipped(self):
        """A {"ts":...} line inside console counts as dup, never a second event."""
        _, doc = self._digest()
        self.assertEqual(doc["coverage"]["consoleDebugJsonDupes"], 1)
        self.assertTrue(all("hash:dup1" not in str(e["fingerprint"])
                            for e in doc["top"]))

    def test_05_timestamp_normalization(self):
        """debug_event Z -> KST; trace epoch s -> KST; failure_pattern ms -> KST."""
        _, doc = self._digest()
        de_ts = [e["firstTs"] for e in doc["top"] if e["source"] == "debug_event"]
        self.assertTrue(any("01:30" in t for t in de_ts), de_ts)  # 16:30Z
        by_src = {}
        for e in doc["top"]:
            by_src.setdefault(e["source"], e)
        for src in ("debug_event", "trace", "failure_pattern"):
            self.assertIn(src, by_src, f"missing {src} in top")
            self.assertTrue(by_src[src]["firstTs"].endswith("+09:00"),
                            by_src[src]["firstTs"])

    def test_06_request_filter(self):
        _, doc = self._digest(extra=["--request", "req-1"])
        ids = {e.get("requestId") for e in doc["top"]}
        self.assertEqual(ids, {"req-1"})
        _, doc2 = self._digest(extra=["--request", "nope"])
        self.assertEqual(doc2["top"], [])
        self.assertIn("requestId", doc2["coverage"].get("note", ""))

    def test_07_expected_vs_unexpected_exit(self):
        """STOP pid=4242 in newer run -> expected_restart(INFO); else ERROR."""
        err = (self.repo / "var/rag-launcher/20261005-010000-aaaa0001"
               / "chat-ui-vibe-listener-18180.err.log")
        stop_ts = datetime(2026, 10, 5, 2, 0, 3).timestamp()  # local KST
        os.utime(err, (stop_ts, stop_ts))
        _, doc = self._digest()
        self.assertIn("expected_restart", signal_names(doc))
        ex = [e for e in doc["top"] if e["kind"] == "exit"]
        self.assertTrue(ex)
        self.assertEqual(ex[0]["reason"], "expected_restart")
        self.assertEqual(ex[0]["level"], "INFO")
        # genuine exception keeps ERROR even when restart is expected
        real = [e for e in doc["top"] if e["level"] == "ERROR"]
        self.assertTrue(real)

        shutil.rmtree(self.repo / "var/rag-launcher/20261005-020000-bbbb0002")
        code, doc2 = self._digest()
        self.assertIn("unexpected_exit", signal_names(doc2))
        self.assertNotIn("expected_restart", signal_names(doc2))
        self.assertEqual(code, 4)
        ex2 = [e for e in doc2["top"] if e["kind"] == "exit"]
        self.assertEqual(ex2[0]["reason"], "unexpected_exit")
        self.assertEqual(ex2[0]["level"], "ERROR")

    def test_08_latest_completed_with_newer_dir(self):
        _, doc = self._digest()
        self.assertEqual(doc["runSelection"]["mode"], "latest_completed")
        self.assertEqual(doc["runId"], "20261005-010000-aaaa0001")
        sig = [s for s in doc["signals"]
               if s["signal"] == "newer_run_in_progress"]
        self.assertTrue(sig)
        self.assertEqual(sig[0]["dir"], "20261005-020000-bbbb0002")

    def test_09_redaction_no_secret_values(self):
        """Fixture secrets never appear verbatim in latest.json / latest.md."""
        code, _ = run_digest(["--root", str(self.repo)])  # real write into tmp repo
        self.assertEqual(code, 4)
        out_dir = self.repo / "var" / "agent-trace"
        j = (out_dir / "latest.json").read_text(encoding="utf-8")
        m = (out_dir / "latest.md").read_text(encoding="utf-8")
        # WHY: canary strings are concatenated so this file carries no literal
        # secret-looking text (same convention as scripts/test_log_redact.py);
        # the joined runtime values are identical to the previous literals.
        for secret in ("sk-" + "live-abc123def456ghi789",
                       "hunt" + "er2",
                       "Bearer " + "sk-"):
            self.assertNotIn(secret, j)
            self.assertNotIn(secret, m)

    def test_10_broken_json_counted(self):
        _, doc = self._digest()
        src = [s for s in doc["sources"] if s["name"] == "debug_event"][0]
        self.assertGreaterEqual(src["parseErrors"], 1)

    def test_12_json_single_doc_and_cp949(self):
        """--json = exactly one JSON object; cp949 stdout never crashes."""
        env = dict(os.environ, PYTHONIOENCODING="cp949")
        p = subprocess.run(
            [PY, "-B", str(SCRIPT), "--root", str(self.repo),
             "--json", "--no-write"],
            capture_output=True, text=True, env=env, cwd=str(ROOT))
        self.assertIn(p.returncode, (0, 2, 3, 4), p.stderr[-300:])
        doc = json.loads(p.stdout)  # single doc, parseable
        self.assertEqual(doc["schemaVersion"], "awx.server_trace_digest.v1")
        p2 = subprocess.run(
            [PY, "-B", str(SCRIPT), "--root", str(self.repo), "--no-write"],
            capture_output=True, text=True, env=env, cwd=str(ROOT))
        self.assertIn(p2.returncode, (0, 2, 3, 4), p2.stderr[-300:])


class SyntheticRepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="std_syn_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_11_exit_codes(self):
        """bad arg=1, no sources=3, noise-only=0, single error=4."""
        code, _ = run_digest(["--nonsense-arg"])
        self.assertEqual(code, 1)

        empty = Path(self.tmp) / "e"
        (empty / "var").mkdir(parents=True)
        code, out = run_digest(["--root", str(empty), "--json", "--no-write"])
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)["verdict"], "no_data")

        noise_only = make_run_repo(Path(self.tmp) / "n", (
            '2026-10-05T03:00:05.100+0900 WARN  [ ] o.h.t.s.i.E - '
            'GenerationTarget encountered exception accepting command : '
            'Error executing DDL "create index idx_x" via JDBC\n'
            'org.h2.jdbc.JdbcSQLSyntaxErrorException: Index "IDX_X" '
            'already exists; SQL statement:\n'
            '\tat org.h2.X.y(X.java:1)\n'))
        install_boot_noise_rules(noise_only)
        code, out = run_digest(["--root", str(noise_only),
                                "--json", "--no-write"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["verdict"], "clean")

        err_repo = make_run_repo(Path(self.tmp) / "r2", (
            '2026-10-05T03:00:05.100+0900 ERROR [ ] c.e.lms.X - '
            'single failure 111\n'))
        code, out = run_digest(["--root", str(err_repo), "--json", "--no-write"])
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(out)["verdict"], "error")

    def test_jvm_crash_file_respects_analysis_window(self):
        root = make_run_repo(Path(self.tmp), "")
        crash = root / "hs_err_pid123.log"
        crash.write_text("synthetic JVM crash\n", encoding="utf-8")
        since = "2026-10-05T03:00:00+09:00"
        cutoff = datetime.fromisoformat(since).timestamp()
        for offset, expected in ((-1, False), (0, True), (60, True)):
            with self.subTest(offset=offset):
                os.utime(crash, (cutoff + offset, cutoff + offset))
                code, doc = digest_json(root, ["--since", since])
                self.assertEqual("jvm_crash_file" in signal_names(doc), expected)
                self.assertEqual(code, 4 if expected else 0)

    def test_13_write_integrity(self):
        """latest.* atomic (no .tmp residue), history rotates to <=20 files."""
        repo = copy_fixture(Path(self.tmp) / "w")
        hist = repo / "var" / "agent-trace" / "history"
        hist.mkdir(parents=True)
        for i in range(25):
            (hist / f"202001{i:04d}-old{i:02d}.json").write_text(
                "{}", encoding="utf-8")
        code, _ = run_digest(["--root", str(repo)])
        self.assertEqual(code, 4)
        files = sorted(hist.glob("*.json"))
        self.assertLessEqual(len(files), 20)
        self.assertFalse(list((repo / "var" / "agent-trace").glob("*.tmp")))
        latest = json.loads(
            (repo / "var" / "agent-trace" / "latest.json").read_text("utf-8"))
        self.assertEqual(latest["runId"], "20261005-010000-aaaa0001")
        self.assertTrue((repo / "var" / "agent-trace" / "latest.md").is_file())

    def test_15_stack_block_overflow_bounded(self):
        """Stack block > BLOCK_STORE_MAX: deepest Caused-by/topFrame kept,
        stored lines capped, dropped lines reported in coverage."""
        deep = "Caused by: com.example.lms.DeepException: boom 999\n"
        body = ('2026-10-05T03:00:05.100+0900 ERROR [ ] c.e.lms.X - outer fail\n'
                + ''.join(f'\tat com.example.lms.fake.Frame{i}.run(F.java:{i})\n'
                          for i in range(std.BLOCK_STORE_MAX + 50))
                + deep
                + '\tat com.example.lms.deeper.Y.y(Y.java:1)\n')
        repo = make_run_repo(Path(self.tmp) / "ovf", body)
        code, out = run_digest(["--root", str(repo), "--json", "--no-write"])
        doc = json.loads(out)
        self.assertEqual(code, 4)
        excs = [e for e in doc["top"] if e["kind"] == "exception"]
        self.assertTrue(excs)
        self.assertEqual(excs[0]["rootCause"], "com.example.lms.DeepException")
        self.assertEqual(excs[0]["topFrame"], "com.example.lms.fake.Frame0.run")
        self.assertGreaterEqual(excs[0].get("stackDropped", 0), 1)
        self.assertGreaterEqual(
            doc["coverage"].get("consoleStackLinesDropped", 0), 1)

    def test_16_event_store_cap_preserves_verdict(self):
        """Past MAX_EVENTS, events are counted not stored; ERROR verdict kept."""
        body = ''.join(
            f'2026-10-05T03:00:{i:02d}.100+0900 ERROR [ ] c.e.lms.X - '
            f'boom {i}\n' for i in range(10))
        repo = make_run_repo(Path(self.tmp) / "cap", body)
        old = std.MAX_EVENTS
        std.MAX_EVENTS = 3
        try:
            code, out = run_digest(["--root", str(repo),
                                    "--json", "--no-write"])
        finally:
            std.MAX_EVENTS = old
        doc = json.loads(out)
        self.assertEqual(code, 4)
        self.assertIn("event_store_capped", signal_names(doc))
        self.assertGreaterEqual(doc["coverage"]["eventsDropped"], 1)

    def test_14_disk_report_no_mutation(self):
        """--disk-report is read-only: identical dir listing before/after."""
        repo = copy_fixture(Path(self.tmp) / "d")
        before = sorted(str(p.relative_to(repo)) for p in repo.rglob("*"))
        code, out = run_digest(["--root", str(repo), "--disk-report",
                                "--no-write"])
        self.assertEqual(code, 4)
        after = sorted(str(p.relative_to(repo)) for p in repo.rglob("*"))
        self.assertEqual(before, after)
        self.assertIn("[DISK]", out)
        self.assertIn("moved=0 deleted=0", out)


if __name__ == "__main__":
    unittest.main()
