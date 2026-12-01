"""Prove the runner's timing boundary includes non-generation work offline."""
import json
import subprocess
import time

from runner_fixture import NODE, ROOT, RunnerCase


class TimingReceiptTests(RunnerCase):
    def delayed_version(self):
        """Delay the version probe only, then execute the ordinary fake CLI."""
        preload = self.base / "slow version.mjs"
        preload.write_text(
            "import cp from 'node:child_process';"
            "import {syncBuiltinESMExports} from 'node:module';"
            "const original=cp.spawnSync;"
            "cp.spawnSync=(cmd,args,opts)=>{"
            "if(args.includes('--version'))"
            "Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,250);"
            "return original(cmd,args,opts);};syncBuiltinESMExports();",
            encoding="utf-8")
        command = [NODE, "--import", preload.as_uri(), *self.command()[1:]]
        started = time.perf_counter()
        result = subprocess.run(command, cwd=ROOT, env=self.env,
                                capture_output=True, text=True, timeout=15)
        elapsed_ms = (time.perf_counter() - started) * 1000
        return (*self.receipt(result), elapsed_ms)

    def test_total_wall_includes_version_work_and_preserves_child_duration(self):
        result, directory, meta, elapsed_ms = self.delayed_version()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(meta.get("timingFile"), "timing.json")
        timing = json.loads((directory / meta["timingFile"]).read_text(encoding="utf-8"))
        self.assertEqual(timing["boundary"], "main-entry-through-meta-write")
        self.assertGreaterEqual(timing["versionProbeMs"], 240)
        self.assertGreater(timing["childMs"], 0)
        self.assertGreaterEqual(timing["totalWallMs"], timing["versionProbeMs"] + timing["childMs"])
        self.assertLessEqual(timing["totalWallMs"], elapsed_ms + 20)
        # The existing fixture freezes Date: the legacy wall-clock child span
        # stays zero, while monotonic measurements must still observe work.
        self.assertEqual(meta["durationMs"], 0)
        self.assertIsNone(timing["queueMs"])

    def test_phases_reconcile_and_storage_is_within_finalization(self):
        result, directory, meta = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(meta.get("timingFile"), "timing.json")
        timing = json.loads((directory / meta["timingFile"]).read_text(encoding="utf-8"))
        phases = ("preflightMs", "versionProbeMs", "prepareChildMs", "childMs", "finalizationMs")
        for field in (*phases, "metadataWriteMs", "totalWallMs"):
            self.assertGreaterEqual(timing[field], 0)
        self.assertAlmostEqual(sum(timing[field] for field in phases), timing["totalWallMs"], delta=.01)
        self.assertLessEqual(timing["metadataWriteMs"], timing["finalizationMs"])
        self.assertIsNone(timing["queueMs"], "The runner cannot observe its caller's queue")

