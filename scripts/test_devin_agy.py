"""Devin compatibility commands must refuse all legacy Antigravity launch actions."""
import contextlib
import io
import json
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import devin_agy


class TestDevinAgy(unittest.TestCase):
    def test_retired_actions_never_launch_children(self):
        for action in ("ask", "search", "verify", "review", "raw"):
            for flag in ("-p", "--print", "--prompt"):
                with self.subTest(action=action, flag=flag), patch.object(subprocess, "Popen") as spawn:
                    with contextlib.redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(devin_agy.main([action, flag, "fixture"]), 3)
                    spawn.assert_not_called()
                    self.assertEqual(json.loads(out.getvalue())["status"],
                                     "antigravity_external_execution_disabled")

    def test_model_free_route_still_classifies_public_sources(self):
        with patch.object(subprocess, "Popen") as spawn:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(devin_agy.main(["route", "Spring Boot", "--plate", "W1_AUTH"]), 0)
            spawn.assert_not_called()
            self.assertEqual(json.loads(out.getvalue())["plate_effective"], "W1_AUTH")


    def test_admin_command_retains_local_receipt_contract(self):
        result = {"stdout": "fixture", "stderr": "", "exit_code": 0, "is_admin": True}
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(devin_agy, "HANDOFF_DIR", Path(directory)), \
                    patch("scripts.run_admin.run_admin", return_value=result) as run:
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    rc = devin_agy.main(["--timeout", "9", "admin-run", "fixture-statement", "--json"])
                self.assertEqual(rc, 0)
                run.assert_called_once_with(command="fixture-statement", timeout_sec=9, direct=False)
                receipt = json.loads(out.getvalue())
                self.assertEqual(receipt["status"], "SUCCESS")
                self.assertTrue((Path(receipt["evidence_dir"]) / "meta.json").is_file())


if __name__ == "__main__":
    unittest.main()
