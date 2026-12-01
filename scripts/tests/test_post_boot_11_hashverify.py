import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HASHVERIFY_DIR = Path(os.environ.get("HASHVERIFY_HOME", r"C:\Users\nninn\grokbot-tools\hashverify"))
HASHVERIFY = HASHVERIFY_DIR / "hashverify.py"
STAGED_DIR = ROOT / "data" / "agent-handoff" / "post-boot-20261127" / "staged_patches" / "w11"
STAGED_IGNORE = STAGED_DIR / "auto_ignore.txt"
STAGED_PATCH = STAGED_DIR / "patch.diff"
RUNTIME_PATTERNS = ("run/g2-runtime/**", "var/**", "build/**")
RUNTIME_PATHS = {
    "run/g2-runtime/main.json",
    "run/g2-runtime/runs/main-1/java.pid",
    "var/codex-runtime/state.json",
    "build/reports/out.txt",
}


def staged_patterns():
    return [
        line.strip()
        for line in STAGED_IGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def write_file(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestPostBoot11HashVerify(unittest.TestCase):
    def setUp(self):
        self.assertTrue(HASHVERIFY.is_file(), f"missing hashverify.py: {HASHVERIFY}")
        self.assertTrue(STAGED_IGNORE.is_file(), f"missing staged ignore: {STAGED_IGNORE}")
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.patterns = staged_patterns()

    def tearDown(self):
        self.tmp.cleanup()

    def run_hv(self, *args):
        cmd = [sys.executable, "-B", str(HASHVERIFY)] + [str(arg) for arg in args]
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )

    def seed_root(self, root):
        write_file(root, "main/java/com/example/App.java", "class App {}\n")
        write_file(root, "run/g2-runtime/main.json", '{"pid":1}\n')
        write_file(root, "var/codex-runtime/state.json", '{"ready":false}\n')
        write_file(root, "build/reports/out.txt", "initial output\n")

    def mutate_runtime(self, root):
        write_file(root, "run/g2-runtime/main.json", '{"pid":2,"rebooted":true}\n')
        write_file(root, "run/g2-runtime/runs/main-1/java.pid", "12345\n")
        write_file(root, "var/codex-runtime/state.json", '{"ready":true}\n')
        write_file(root, "build/reports/out.txt", "generated output v2\n")

    def snap(self, root, base):
        cp = self.run_hv("snap", "--root", root, "--out", base, "--no-default-prune")
        self.assertEqual(0, cp.returncode, cp.stdout + cp.stderr)

    def make_batch(self, root, base, batch, session=None):
        args = ["batch", "--root", root, "--out", batch, "--base", base]
        for pattern in self.patterns:
            args += ["--ignore", pattern]
        if session:
            args += ["--session", session]
        cp = self.run_hv(*args)
        self.assertEqual(0, cp.returncode, cp.stdout + cp.stderr)

    def verify(self, batch, out_dir):
        cp = self.run_hv("verify", "--batch", batch, "--out-dir", out_dir, "--lenient-claims")
        report_path = Path(out_dir) / "VERIFY_REPORT.json"
        self.assertTrue(report_path.is_file(), cp.stdout + cp.stderr)
        return json.loads(report_path.read_text(encoding="utf-8")), cp

    def test_staged_patch_adds_runtime_ignores(self):
        self.assertIn("proc-toolkit/re-got/confirm/**", self.patterns)
        for pattern in RUNTIME_PATTERNS:
            self.assertIn(pattern, self.patterns)
        self.assertTrue(STAGED_PATCH.is_file(), f"missing staged patch: {STAGED_PATCH}")
        patch = STAGED_PATCH.read_text(encoding="utf-8")
        for pattern in RUNTIME_PATTERNS:
            self.assertIn("+" + pattern, patch)

    def test_runtime_noise_is_ignored_and_claimed_source_edit_is_attributed(self):
        root = self.base / "claimed-case"
        root.mkdir()
        base = self.base / "claimed-base.hvs"
        batch = self.base / "claimed-batch.json"
        self.seed_root(root)
        self.snap(root, base)
        self.mutate_runtime(root)
        write_file(root, "main/java/com/example/App.java", "class App { }\n")
        self.make_batch(
            root,
            base,
            batch,
            "s01|codex|main/**||main/java/com/example/App.java",
        )

        report, cp = self.verify(batch, self.base / "claimed-out")

        self.assertEqual(0, cp.returncode, cp.stdout + cp.stderr)
        self.assertEqual("PASS", report["overall"])
        self.assertEqual(4, report["stats"]["ignored"])
        self.assertEqual(1, report["stats"]["changed"])
        self.assertEqual([], report["orphans"])
        self.assertEqual(RUNTIME_PATHS, set(report["ignoredChanges"]))
        self.assertEqual(["main/java/com/example/App.java"], [c["path"] for c in report["changes"]])
        self.assertEqual(1, len(report["sessions"]))
        session = report["sessions"][0]
        self.assertEqual("PASS", session["verdict"])
        self.assertIn("main/java/com/example/App.java", session["attributed"])

    def test_unexpected_orphan_still_fails(self):
        root = self.base / "orphan-case"
        root.mkdir()
        base = self.base / "orphan-base.hvs"
        batch = self.base / "orphan-batch.json"
        self.seed_root(root)
        self.snap(root, base)
        self.mutate_runtime(root)
        write_file(root, "docs/unexpected-post-boot.txt", "not runtime noise\n")
        self.make_batch(root, base, batch)

        report, cp = self.verify(batch, self.base / "orphan-out")

        self.assertEqual(1, cp.returncode, cp.stdout + cp.stderr)
        self.assertEqual("FAIL", report["overall"])
        self.assertEqual(4, report["stats"]["ignored"])
        self.assertEqual(1, report["stats"]["changed"])
        self.assertEqual(
            [{"path": "docs/unexpected-post-boot.txt", "kind": "added"}],
            report["orphans"],
        )
        self.assertFalse(any(item["path"].startswith(("run/g2-runtime/", "var/", "build/")) for item in report["orphans"]))


if __name__ == "__main__":
    unittest.main()
