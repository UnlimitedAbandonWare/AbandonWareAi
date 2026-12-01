import json
from pathlib import Path
import subprocess
import time
from runner_fixture import ROOT, RunnerCase


class ArtifactTests(RunnerCase):
    def test_same_second_sequential_runs_are_unique_and_preserved(self):
        first, first_dir, meta = self.invoke("ONE")
        self.assertEqual(first.returncode, 0)
        before = self.snapshot(first_dir)
        second, second_dir, _ = self.invoke("TWO")
        self.assertEqual(second.returncode, 0)
        self.assertNotEqual(first_dir, second_dir)
        self.assertEqual(before, self.snapshot(first_dir))
        self.assert_marker(first_dir, meta, "ONE")

    def test_same_second_ten_runs_are_unique_and_preserved(self):
        receipts, snapshots = [], []
        for i in range(10):
            receipt = self.invoke(str(i))
            receipts.append(receipt)
            snapshots.append(self.snapshot(receipt[1]))
        self.assertTrue(all(r.returncode == 0 for r, _, _ in receipts))
        self.assertEqual(len({d for _, d, _ in receipts}), 10)
        for i, (_, directory, meta) in enumerate(receipts):
            self.assert_marker(directory, meta, str(i))
            self.assertEqual(snapshots[i], self.snapshot(directory))

    def test_overlapping_runs_do_not_share_artifacts(self):
        barrier = self.base / "barrier"
        children = []
        try:
            for marker in ("ONE", "TWO"):
                children.append(subprocess.Popen(self.command(marker, barrier=str(barrier)),
                    cwd=ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            deadline = time.monotonic() + 10
            while not all(Path(f"{barrier}.{m}").exists() for m in ("ONE", "TWO")):
                self.assertLess(time.monotonic(), deadline, "both fake calls must enter before release")
                time.sleep(.01)
            self.assertTrue(all(p.poll() is None for p in children))
            Path(f"{barrier}.release").touch()
            receipts = []
            for p in children:
                out, err = p.communicate(timeout=15)
                self.assertEqual(p.returncode, 0, err)
                receipts.append(self.receipt(subprocess.CompletedProcess(p.args, p.returncode, out, err)))
            self.assertNotEqual(receipts[0][1], receipts[1][1])
            for marker, (_, directory, meta) in zip(("ONE", "TWO"), receipts):
                self.assert_marker(directory, meta, marker)
        finally:
            for p in children:
                if p.poll() is None:
                    p.kill()
                p.communicate()

    def test_spaces_role_and_inline_schema_remain_supported(self):
        schema = '{"type":"object","properties":{"ok":{"type":"boolean"}}}'
        result, directory, meta = self.invoke(marker='true', extra=("--schema", schema))
        self.assertEqual(result.returncode, 0)
        self.assertIn("-codex-same-role--", directory.name)
        self.assertEqual(json.loads((directory / "schema.json").read_text()), json.loads(schema))
        self.assertEqual(Path(meta["args"][meta["args"].index("--output-schema") + 1]), directory / "schema.json")
        self.assertEqual(meta["mode"], "plan")
        self.assertIn("read-only", meta["args"])
