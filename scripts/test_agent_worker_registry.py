import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "agent_worker_registry.py"


def run(*args, root):
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--root", str(root), *args],
        capture_output=True, text=True, timeout=60)
    out = proc.stdout.strip()
    return proc.returncode, json.loads(out) if out else {}


class AgentWorkerRegistryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_register_heartbeat_list(self):
        code, out = run("register", "--id", "w1", "--role", "glm_worker",
                        "--task", "t1", "--agent", "codex", root=self.root)
        self.assertEqual(code, 0, out)
        self.assertTrue(out["ok"])
        self.assertEqual(out["worker"]["status"], "registered")
        self.assertEqual(out["worker"]["liveness"], "fresh")

        code, out = run("heartbeat", "--id", "w1", root=self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out["worker"]["status"], "active")

        code, out = run("list", root=self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["workers"][0]["workerId"], "w1")

    def test_classify_requires_cause(self):
        run("register", "--id", "w1", "--role", "r", root=self.root)
        code, out = run("classify", "--id", "w1", "--state", "blocked",
                        root=self.root)
        self.assertEqual(code, 2)
        self.assertEqual(out["error"], "state-and-cause-required")

        code, out = run("classify", "--id", "w1", "--state", "blocked",
                        "--cause", "lease-conflict", root=self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out["worker"]["causeCode"], "lease-conflict")
        self.assertEqual(out["policy"]["decision"], "retry")

    def test_retry_policy_max_once_and_same_cause(self):
        run("register", "--id", "w1", "--role", "r", root=self.root)
        run("classify", "--id", "w1", "--state", "error",
            "--cause", "tool-failure", root=self.root)
        code, out = run("retry", "--id", "w1", root=self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["worker"]["retries"], 1)
        self.assertEqual(out["worker"]["status"], "active")

        # second failure, different cause: retries exhausted -> abort-report
        run("classify", "--id", "w1", "--state", "error",
            "--cause", "no-response", root=self.root)
        code, out = run("retry", "--id", "w1", root=self.root)
        self.assertEqual(code, 4)
        self.assertEqual(out["policy"]["decision"], "abort-report")
        self.assertEqual(out["policy"]["reason"], "max-retries-1")

    def test_same_cause_repeat_aborts_even_before_max(self):
        run("register", "--id", "w1", "--role", "r", root=self.root)
        run("classify", "--id", "w1", "--state", "blocked",
            "--cause", "lease-conflict", root=self.root)
        run("retry", "--id", "w1", root=self.root)
        run("classify", "--id", "w1", "--state", "blocked",
            "--cause", "lease-conflict", root=self.root)
        code, out = run("retry-decision", "--id", "w1", root=self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out["policy"]["decision"], "abort-report")
        self.assertEqual(out["policy"]["reason"], "same-cause-repeated")

    def test_sweep_marks_stale_no_response(self):
        run("register", "--id", "w1", "--role", "r", "--ttl-sec", "1",
            root=self.root)
        import time
        time.sleep(1.1)
        code, out = run("sweep", "--mark", root=self.root)
        self.assertEqual(code, 0)
        self.assertEqual(len(out["staleWorkers"]), 1)
        code, out = run("status", "--id", "w1", root=self.root)
        self.assertEqual(out["worker"]["status"], "blocked")
        self.assertEqual(out["worker"]["causeCode"], "no-response")

    def _dead_pid(self):
        """Spawn a trivial process, reap it, and return its now-free pid."""
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        pid = proc.pid
        proc.wait(timeout=30)
        return pid

    def test_sweep_dead_workers_marks_gone_pid(self):
        pid = self._dead_pid()
        run("register", "--id", "w1", "--role", "r", "--pid", str(pid),
            root=self.root)
        code, out = run("sweep", "--sweep-dead-workers", root=self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out["deadWorkers"]), 1)
        self.assertEqual(out["deadWorkers"][0]["workerId"], "w1")
        self.assertEqual(out["marked"], True)
        code, out = run("status", "--id", "w1", root=self.root)
        self.assertEqual(out["worker"]["status"], "closed")
        self.assertEqual(out["worker"]["result"], "aborted")
        self.assertEqual(out["worker"]["causeCode"], "pid-gone")

    def test_sweep_dead_workers_keeps_live_pid(self):
        run("register", "--id", "w1", "--role", "r", "--pid",
            str(os.getpid()), root=self.root)
        code, out = run("sweep", "--sweep-dead-workers", root=self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["deadWorkers"], [])
        code, out = run("status", "--id", "w1", root=self.root)
        self.assertNotEqual(out["worker"]["status"], "closed")

    def test_sweep_dead_workers_dry_run_no_mutation(self):
        pid = self._dead_pid()
        run("register", "--id", "w1", "--role", "r", "--pid", str(pid),
            root=self.root)
        code, out = run("sweep", "--sweep-dead-workers", "--dry-run",
                        root=self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out["deadWorkers"]), 1)
        self.assertEqual(out["marked"], False)
        code, out = run("status", "--id", "w1", root=self.root)
        self.assertNotEqual(out["worker"]["status"], "closed")

    def test_sweep_dead_workers_skips_terminal_and_nopid(self):
        run("register", "--id", "w1", "--role", "r", root=self.root)
        pid = self._dead_pid()
        run("register", "--id", "w2", "--role", "r", "--pid", str(pid),
            root=self.root)
        run("close", "--id", "w2", "--result", "done", root=self.root)
        code, out = run("sweep", "--sweep-dead-workers", root=self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["deadWorkers"], [])

    def test_classify_pid_gone_cause_accepted(self):
        run("register", "--id", "w1", "--role", "r", root=self.root)
        code, out = run("classify", "--id", "w1", "--state", "blocked",
                        "--cause", "pid-gone", root=self.root)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["worker"]["causeCode"], "pid-gone")

    def test_close_terminal(self):
        run("register", "--id", "w1", "--role", "r", root=self.root)
        code, out = run("close", "--id", "w1", "--result", "done",
                        root=self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out["worker"]["status"], "closed")
        code, out = run("register", "--id", "w1", "--role", "r",
                        root=self.root)
        self.assertNotEqual(out.get("ok"), True)

    def test_missing_worker(self):
        code, out = run("heartbeat", "--id", "ghost", root=self.root)
        self.assertEqual(code, 3)
        self.assertEqual(out["error"], "worker-not-found")

    def test_json_flag_emits_parseable_json(self):
        run("register", "--id", "w1", "--role", "r", root=self.root)
        code, out = run("list", "--json", root=self.root)
        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["count"], 1)
        self.assertEqual(out["workers"][0]["workerId"], "w1")

    def test_module_import_stays_lazy(self):
        # startup probes must stay out of module scope so `import` and
        # `--help` stay cheap; os/time/pathlib/re are already loaded by
        # the interpreter itself, so they are not meaningful probes.
        code = (
            "import sys;sys.path.insert(0, " + repr(str(SCRIPT.parent)) + ");"
            "import agent_worker_registry;"
            "print(sorted(m for m in ('argparse','datetime','json','ctypes')"
            " if m in sys.modules))")
        proc = subprocess.run([sys.executable, "-B", "-c", code],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
