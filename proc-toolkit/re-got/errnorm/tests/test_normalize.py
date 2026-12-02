"""Offline acceptance checks; all temporary files stay in the owned lane."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "normalize.py"
SPEC = importlib.util.spec_from_file_location("re_got_errnorm", MODULE)
errnorm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(errnorm)
KEYS = {"error_class", "message", "pid", "port", "uid"}

# The first five records reuse the shared raw_errors.json fixture ideas.
SAMPLES = (
    ("fixture_crash", "crash", "Unhandled exception while reading process record with null pid"),
    ("fixture_zombie", "zombie", "port 8080 still bound by pid 9999 which is not running (zombie/orphan)"),
    ("fixture_timeout", "timeout", "operation exceeded deadline querying pid 300"),
    ("fixture_permission", "permission", "Access is denied when opening process 4 (WinError 5)"),
    ("schema_message", "schema", "Invalid process schema: port must be an integer"),
    ("windows_denied", "permission", "[WinError 5] Access is denied"),
    ("windows_timeout", "timeout", "[WinError 1460] This operation returned because the timeout period expired"),
    ("windows_missing", "schema", "[WinError 2] The system cannot find the file specified"),
    ("windows_crash", "crash", "The process terminated unexpectedly with exit code 1"),
    ("windows_deadpid", "zombie", "Process 9999 is not running"),
    ("java_denied", "permission", "java.nio.file.AccessDeniedException: protected directory"),
    ("java_timeout", "timeout", "java.net.SocketTimeoutException: Read timed out"),
    ("java_crash", "crash", "java.lang.NullPointerException at worker.run"),
    ("java_memory", "crash", "java.lang.OutOfMemoryError: Java heap space"),
    ("java_bind", "zombie", "java.net.BindException: Address already in use: bind port 18180"),
    ("java_schema", "schema", "java.lang.IllegalArgumentException: invalid argument"),
    ("python_permission", "permission", "PermissionError: [Errno 13] Permission denied"),
    ("python_timeout", "timeout", "TimeoutError: operation timed out"),
    ("python_crash", "crash", "Fatal Python error: Segmentation fault"),
    ("python_deadpid", "zombie", "ProcessLookupError: [Errno 3] No such process"),
    ("python_schema", "schema", "json.decoder.JSONDecodeError: Expecting value: line 1 column 1"),
    ("python_type", "schema", "TypeError: port must be int, not str"),
    ("http_401", "permission", "HTTP/1.1 401 Unauthorized"),
    ("http_403", "permission", "HTTP Error 403: Forbidden"),
    ("http_429", "permission", "HTTP 429 Too Many Requests"),
    ("http_408", "timeout", "HTTP status 408 Request Timeout"),
    ("http_504", "timeout", "HTTP/2 504 Gateway Timeout"),
    ("http_500", "crash", "HTTP/1.1 500 Internal Server Error"),
    ("http_502", "crash", "HTTP 502 Bad Gateway"),
    ("http_422", "schema", "HTTP status_code=422 Unprocessable Entity"),
    ("http_404", "schema", "HTTP 404 Not Found"),
    ("powershell_denied", "permission", "UnauthorizedAccessException: Access to the path is denied"),
    ("powershell_policy", "permission", "PSSecurityException: running scripts is disabled on this system"),
    ("powershell_timeout", "timeout", "OperationTimeoutException: command timed out"),
    ("powershell_schema", "schema", "CommandNotFoundException: The term 'missing' is not recognized"),
    ("powershell_crash", "crash", "Native process exited with code 1"),
    ("korean_permission", "permission", "액세스가 거부되었습니다. PID=4"),
    ("korean_timeout", "timeout", "요청 시간이 초과되었습니다. port=8080"),
    ("korean_missing", "schema", "지정된 파일을 찾을 수 없습니다."),
    ("korean_crash", "crash", "프로세스가 예기치 않게 종료되었습니다. pid=120"),
    ("korean_zombie", "zombie", "좀비 프로세스 pid=9999 port=8080"),
    ("unknown", "schema", "unrecognized diagnostic record"),
    ("bare_401", "permission", "401"),
    ("bare_403", "permission", "403"),
    ("bare_429", "permission", "429"),
    ("java_runtime", "crash", "Exception in thread main java.lang.IllegalStateException: worker failed"),
    ("python_runtime", "crash", "RuntimeError: worker unexpectedly stopped"),
    ("windows_symbolic_denied", "permission", "ERROR_ACCESS_DENIED opening process 4"),
    ("windows_symbolic_timeout", "timeout", "ERROR_SEM_TIMEOUT while waiting for port 8080"),
    ("windows_symbolic_missing", "schema", "ERROR_FILE_NOT_FOUND: missing input"),
    ("windows_wait_timeout", "timeout", "[WinError 258] The wait operation failed"),
    ("dead_pid_missing", "zombie", "PID 123 does not exist"),
    ("http_response_code", "permission", "HTTP response code: 429"),
)


class MessageSamples(unittest.TestCase):
    pass


def sample_test(expected, message):
    def test(self):
        result = errnorm.normalize(message)
        self.assertEqual(set(result), KEYS)
        self.assertEqual(result["error_class"], expected)
        self.assertEqual(result["message"], message)
    return test


for label, expected, message in SAMPLES:
    setattr(MessageSamples, "test_" + label, sample_test(expected, message))


class StructuredInputs(unittest.TestCase):
    def test_shared_fixture_shapes(self):
        cases = (
            ({"text": SAMPLES[0][2], "pid": None}, "crash"),
            ({"text": SAMPLES[1][2], "pid": 9999, "port": 8080}, "zombie"),
            ({"text": SAMPLES[2][2], "pid": 300}, "timeout"),
            ({"text": SAMPLES[3][2], "pid": 4, "code": 5}, "permission"),
            ({"unexpected": True}, "schema"),
        )
        for record, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(errnorm.normalize(record)["error_class"], expected)

    def test_extract_labeled_identifiers(self):
        result = errnorm.normalize("Access denied pid=123 port:18180 uid=S-1-5-21-9999")
        self.assertEqual((result["pid"], result["port"], result["uid"]), (123, 18180, "S-1-5-21-9999"))

    def test_process_id_sid_and_endpoint(self):
        result = errnorm.normalize("Timeout ProcessId: 42 endpoint=http://127.0.0.1:8080 S-1-5-18")
        self.assertEqual((result["pid"], result["port"], result["uid"]), (42, 8080, "S-1-5-18"))

    def test_korean_labels_and_ipv6(self):
        result = errnorm.normalize("시간이 초과되었습니다 프로세스 ID=10 포트=443 uid=1000 [::1]:443")
        self.assertEqual((result["pid"], result["port"], result["uid"]), (10, 443, "1000"))

    def test_ipv6_port(self):
        self.assertEqual(errnorm.normalize("Timeout connecting to [::1]:8443")["port"], 8443)

    def test_fields_override_text(self):
        original = {"text": "orphan pid=8 port=9 uid=old", "pid": 12, "port": 8080, "uid": "new"}
        result = errnorm.normalize(original)
        self.assertEqual((result["pid"], result["port"], result["uid"]), (12, 8080, "new"))
        self.assertEqual(original["pid"], 12)
        self.assertNotIn("error_class", original)

    def test_numeric_strings_and_numeric_uid(self):
        result = errnorm.normalize({"message": "Timeout", "pid": "123", "port": "8080", "uid": 1000})
        self.assertEqual((result["pid"], result["port"], result["uid"]), (123, 8080, "1000"))

    def test_missing_ids_are_null(self):
        result = errnorm.normalize("TimeoutError")
        self.assertEqual([result[k] for k in ("pid", "port", "uid")], [None, None, None])

    def test_http_status_fields_force_permission(self):
        for status in (401, 403, 429):
            with self.subTest(status=status):
                result = errnorm.normalize({"message": "request failed", "status_code": status, "error_class": "crash"})
                self.assertEqual(result["error_class"], "permission")

    def test_code_without_message(self):
        self.assertEqual(errnorm.normalize({"winerror": 5})["error_class"], "permission")
        self.assertEqual(errnorm.normalize({"status_code": 504})["error_class"], "timeout")

    def test_exception_type_is_evidence(self):
        result = errnorm.normalize({"message": "request failed", "type": "SocketTimeoutException"})
        self.assertEqual(result["error_class"], "timeout")
        self.assertEqual(result["message"], "request failed")

    def test_permission_dominates_timeout(self):
        self.assertEqual(errnorm.normalize("Timeout while handling HTTP 429")["error_class"], "permission")

    def test_permission_dominates_malformed_ids(self):
        result = errnorm.normalize({"message": "HTTP 403", "pid": "invalid"})
        self.assertEqual(result["error_class"], "permission")
        self.assertIsNone(result["pid"])

    def test_traceback_preserves_specific_cause(self):
        for cause, expected in (("TimeoutError", "timeout"), ("ValueError", "schema"), ("PermissionError", "permission")):
            self.assertEqual(errnorm.normalize("Traceback (most recent call last):\n" + cause)["error_class"], expected)

    def test_bare_traceback_is_crash(self):
        self.assertEqual(errnorm.normalize("Traceback (most recent call last):\nworker failed")["error_class"], "crash")

    def test_invalid_structured_ids(self):
        for field, value in (("pid", True), ("pid", -1), ("port", 65536), ("port", "http"), ("uid", [])):
            with self.subTest(field=field, value=value):
                result = errnorm.normalize({"message": "Timeout", field: value})
                self.assertEqual(result["error_class"], "schema")
                self.assertIsNone(result[field])

    def test_malformed_inputs_never_raise(self):
        for value in (None, [], 12, True, {}, {"message": []}, {"error_class": "unknown"}, {"text": None}):
            with self.subTest(value=value):
                result = errnorm.normalize(value)
                self.assertEqual(set(result), KEYS)
                self.assertEqual(result["error_class"], "schema")

    def test_no_number_only_false_positive(self):
        result = errnorm.normalize("worker pid=429 port=403 uid=401 timed out")
        self.assertEqual(result["error_class"], "timeout")
        self.assertEqual(result["pid"], 429)

    def test_idempotent(self):
        result = errnorm.normalize("Timeout pid=10 port=8080 uid=1000")
        self.assertEqual(errnorm.normalize(result), result)

    def test_malformed_text_identifiers(self):
        for text in ("Timeout pid=-1", "Timeout port=65536", "Timeout port=1.5"):
            with self.subTest(text=text):
                self.assertEqual(errnorm.normalize(text)["error_class"], "schema")

    def test_secret_assignments_are_redacted(self):
        secret = "synthetic-test-value"
        result = errnorm.normalize("HTTP 401 Authorization: Bearer " + secret + " api_key=" + secret)
        self.assertEqual(result["error_class"], "permission")
        self.assertNotIn(secret, result["message"])


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".test-", dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(MODULE), *map(str, args)], capture_output=True, timeout=5)

    def normalize_file(self, name, content):
        source = self.work / name
        source.write_bytes(content)
        output = self.work / "nested" / "result.json"
        process = self.run_cli("--in", source, "--out", output)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stdout, b"")
        self.assertEqual(process.stderr, b"")
        result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(set(result), KEYS)
        return result

    def test_text_cli(self):
        result = self.normalize_file("error.txt", b"Access denied pid=4 port=8080 uid=S-1-5-18")
        self.assertEqual((result["error_class"], result["pid"], result["port"]), ("permission", 4, 8080))

    def test_json_cli(self):
        result = self.normalize_file("error.json", json.dumps({"text": "orphan", "pid": 9999}).encode())
        self.assertEqual((result["error_class"], result["pid"]), ("zombie", 9999))

    def test_json_string_cli(self):
        result = self.normalize_file("error.json", json.dumps("HTTP 429").encode())
        self.assertEqual(result["error_class"], "permission")

    def test_utf8_bom_cli(self):
        result = self.normalize_file("error.txt", "액세스가 거부되었습니다".encode("utf-8-sig"))
        self.assertEqual(result["error_class"], "permission")

    def test_utf16_powershell_cli(self):
        result = self.normalize_file("error.txt", "시간이 초과되었습니다".encode("utf-16"))
        self.assertEqual(result["error_class"], "timeout")

    def test_cp949_windows_cli(self):
        result = self.normalize_file("error.txt", "지정된 파일을 찾을 수 없습니다".encode("cp949"))
        self.assertEqual(result["error_class"], "schema")

    def test_malformed_json_is_handled(self):
        result = self.normalize_file("error.json", b'{"message":')
        self.assertEqual(result["error_class"], "schema")

    def test_json_array_is_schema(self):
        result = self.normalize_file("error.json", b'[{"message":"Timeout"}]')
        self.assertEqual(result["error_class"], "schema")

    def test_missing_arguments_exit_two(self):
        process = self.run_cli()
        self.assertEqual(process.returncode, 2)
        self.assertNotIn(b"Traceback", process.stderr)

    def test_missing_input_exit_one(self):
        process = self.run_cli("--in", self.work / "missing.txt", "--out", self.work / "result.json")
        self.assertEqual(process.returncode, 1)
        self.assertFalse((self.work / "result.json").exists())
        self.assertNotIn(b"Traceback", process.stderr)

    def test_output_failure_exit_one(self):
        source = self.work / "input.txt"
        source.write_text("Timeout", encoding="utf-8")
        process = self.run_cli("--in", source, "--out", self.work)
        self.assertEqual(process.returncode, 1)
        self.assertNotIn(b"Traceback", process.stderr)

    def test_denied_secret_input_is_not_read(self):
        process = self.run_cli("--in", self.work / ".env.shared", "--out", self.work / "result.json")
        self.assertEqual(process.returncode, 1)
        self.assertNotIn(b"Traceback", process.stderr)


if __name__ == "__main__":
    unittest.main()
