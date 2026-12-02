"""Exercise runner exit receipts with offline Node child-process results."""
import json
from pathlib import Path
import subprocess

from runner_fixture import NODE, ROOT, RUNNER, RunnerCase


class ExitReceiptTests(RunnerCase):
    def invoke_result(self, result):
        """Inject only the synthetic child result; run the actual receipt writer."""
        preload = self.base / "child result.mjs"
        preload.write_text(
            "import cp from 'node:child_process';"
            "import {syncBuiltinESMExports} from 'node:module';"
            "const real=cp.spawnSync;"
            f"const result={json.dumps(result)};"
            "cp.spawnSync=(cmd,args,opts)=>args.includes('--version')"
            "?real(cmd,args,opts):({...result,stdout:'',stderr:''});"
            "syncBuiltinESMExports();", encoding="utf-8")
        command = [NODE, "--import", preload.as_uri(), *self.command()[1:]]
        result = subprocess.run(command, cwd=ROOT, env=self.env,
                                capture_output=True, text=True, timeout=10)
        return self.receipt(result)

    def test_signal_is_not_timeout_or_success(self):
        for signal in ("SIGTERM", "SIGINT"):
            with self.subTest(signal=signal):
                result, _, meta = self.invoke_result({"status": None, "signal": signal})
                self.assertEqual(meta["exitKind"], "signal")
                self.assertEqual(meta["signal"], signal)
                self.assertEqual(meta["receiptReason"], "signal")
                self.assertNotIn(result.returncode, (0, 124))
                self.assertEqual(meta["exit"], result.returncode)
                self.assertFalse(meta["resumeConfirmed"])

    def test_timeout_spawn_error_and_provider_exit_remain_distinct(self):
        cases = (({"status": None, "signal": "SIGTERM", "error": {"code": "ETIMEDOUT"}},
                  124, "timeout"),
                 ({"status": None, "signal": None, "error": {"code": "ENOENT"}},
                  2, "spawn-error"),
                 ({"status": 7, "signal": None}, 7, "exit"))
        for child, expected_exit, expected_kind in cases:
            with self.subTest(kind=expected_kind):
                result, _, meta = self.invoke_result(child)
                self.assertEqual(result.returncode, expected_exit)
                self.assertEqual(meta["exitKind"], expected_kind)

