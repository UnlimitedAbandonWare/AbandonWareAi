from contextlib import ExitStack
import errno
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
import zipfile

spec = importlib.util.spec_from_file_location("smoke", Path(__file__).with_name("smoke_isolated_jar.py"))
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


class Response(io.BytesIO):
    status = 200


class IsolatedJarFreshnessTest(unittest.TestCase):
    def test_artifact_identity_reads_sha256_and_build_id_metadata(self):
        for entry, build_id in (
            ("BOOT-INF/classes/git.properties", "git-build"),
            ("git.properties", "root-git-build"),
            ("BOOT-INF/classes/META-INF/build-info.properties", "nested-meta-build"),
            ("META-INF/build-info.properties", "root-meta-build"),
        ):
            with self.subTest(entry=entry), tempfile.TemporaryDirectory() as directory:
                jar = Path(directory) / "identity.jar"
                with zipfile.ZipFile(jar, "w") as bundle:
                    bundle.writestr(entry, "awx.build.id=" + build_id + "\n")
                self.assertEqual(
                    (hashlib.sha256(jar.read_bytes()).hexdigest(), build_id),
                    smoke.artifact_identity(jar),
                )

    def run_smoke(self, *, live_id="built-123", health_only=True, health_status="UP",
                  fixture_error=None, boot_timeout=False, exit_log=None):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as patches:
            root = Path(directory)
            jar = root / "app.jar"
            with zipfile.ZipFile(jar, "w") as bundle:
                bundle.writestr("BOOT-INF/classes/git.properties", "awx.build.id=built-123\n")
            sha256 = hashlib.sha256(jar.read_bytes()).hexdigest()
            binding = {"jarSha256": sha256, "executionBinding": {}, "assets": []}
            fixture = Mock(server=SimpleNamespace(server_port=18191), rows=[], release=threading.Event())
            process = Mock(pid=8001, returncode=None)
            process.poll.side_effect = lambda: process.returncode
            if not health_only and live_id != "built-123":
                process.wait.side_effect = [subprocess.TimeoutExpired("java", 15), 0]
                process.kill.side_effect = lambda: setattr(process, "returncode", 0)
            else:
                process.terminate.side_effect = lambda: setattr(process, "returncode", 0)
            backend = Mock()
            backend.acquire.side_effect = [
                {"ok": True, "lease": {"leaseId": f"lease-{port}", "port": port}}
                for port in (25010, 25011)
            ]
            backend.release.return_value = {"ok": True}
            backend.process_identity.return_value = {"pid": 8001, "createTime": 1}
            backend.listen_owner.side_effect = lambda port: None if port == 18193 else 8001

            def launch(*args, stdout, **kwargs):
                if exit_log is not None:
                    stdout.write(exit_log.encode("utf-8"))
                    process.returncode = 1
                return process

            def response(request, **kwargs):
                is_health = request.full_url.endswith("/actuator/health")
                return Response(json.dumps({"status": health_status}).encode() if is_health else b"login")

            patches.enter_context(patch.object(smoke, "verify_runtime_binding", return_value=binding))
            patches.enter_context(patch.object(smoke, "AgentPortLease", return_value=backend))
            patches.enter_context(patch.object(smoke, "Fixture", return_value=fixture, side_effect=fixture_error))
            patches.enter_context(patch.object(smoke.socket, "socket"))
            popen = patches.enter_context(patch.object(smoke.subprocess, "Popen", side_effect=launch))
            reader = patches.enter_context(patch.object(smoke, "read_live_build_id", return_value=live_id))
            patches.enter_context(patch.object(smoke, "identity", return_value=[]))
            opener = patches.enter_context(patch.object(smoke.urllib.request, "build_opener"))
            opener.return_value.open.side_effect = response
            if boot_timeout:
                patches.enter_context(patch.object(smoke.time, "monotonic", side_effect=[0, 181]))
            ports = (
                dict(app_port=18190, fixture_port=18191, management_port=18192, netty_port=18193)
                if health_only else {}
            )
            report = smoke.smoke(jar, root / "output", binding_file=root / "binding.json",
                                 health_static_only=health_only, **ports)
            persisted = json.loads((root / "output" / "runtime.json").read_text(encoding="utf-8"))
            self.assertEqual(report, persisted)
            self.assertEqual(sha256, report["artifactSha256"])
            self.assertEqual("built-123", report["artifactBuildId"])
            self.assertTrue(report["ownedTemporaryRootRemoved"])
            return report, reader, process, backend, fixture, popen

    def test_matching_or_unavailable_info_keeps_health_success(self):
        for live_id in ("built-123", None):
            with self.subTest(live_id=live_id):
                report, reader, process, backend, fixture, _ = self.run_smoke(live_id=live_id)
                self.assertEqual(("passed", "ok"), (report["status"], report["failureClass"]))
                reader.assert_called_once_with(18192)
                process.terminate.assert_called_once()
                fixture.close.assert_called_once()
                backend.release.assert_not_called()

    def test_mismatch_kills_unresponsive_child_and_releases_only_our_leases(self):
        report, reader, process, backend, fixture, popen = self.run_smoke(live_id="different", health_only=False)
        reader.assert_called_once_with(25011)
        self.assertIn("--management.server.port=25011", popen.call_args.args[0])
        self.assertEqual(("incomplete", "stale_artifact"), (report["status"], report["failureClass"]))
        process.kill.assert_called_once()
        self.assertTrue(report["ownedProcessExited"])
        fixture.close.assert_called_once()
        self.assertEqual([
            call("isolated-jar-smoke", report["runId"], "lease-25011"),
            call("isolated-jar-smoke", report["runId"], "lease-25010"),
        ], backend.release.call_args_list)

    def test_setup_port_conflict_releases_lease_before_jvm_start(self):
        failure = OSError(errno.EADDRINUSE, "fixture bind failed")
        report, reader, _, backend, _, popen = self.run_smoke(health_only=False, fixture_error=failure)
        self.assertEqual("port_conflict", report["failureClass"])
        self.assertTrue(report["leasesReleased"])
        self.assertEqual(2, backend.release.call_count)
        reader.assert_not_called()
        popen.assert_not_called()

    def test_jvm_bind_error_is_a_port_conflict(self):
        report, reader, _, _, _, _ = self.run_smoke(exit_log="Web server failed to start. Port 18190 was already in use.")
        self.assertEqual("port_conflict", report["failureClass"])
        reader.assert_not_called()

    def test_readiness_deadline_and_unhealthy_response_have_distinct_classes(self):
        for kwargs, expected in (({"boot_timeout": True}, "boot_timeout"), ({"health_status": "DOWN"}, "health_fail")):
            with self.subTest(expected=expected):
                report, reader, _, _, _, _ = self.run_smoke(**kwargs)
                self.assertEqual(expected, report["failureClass"])
                reader.assert_not_called()

    def test_missing_jar_cli_emits_compile_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run(
                [smoke.sys.executable, "-B", str(Path(smoke.__file__).resolve()),
                 "--jar", str(root / "missing.jar"), "--output", str(root / "output"),
                 "--binding-file", str(root / "missing.json")],
                capture_output=True, text=True, encoding="utf-8", timeout=10,
            )
            self.assertEqual(1, result.returncode, result.stderr)
            self.assertEqual("compile_fail", json.loads(result.stdout)["failureClass"])
            self.assertFalse((root / "output").exists())


if __name__ == "__main__":
    unittest.main()
