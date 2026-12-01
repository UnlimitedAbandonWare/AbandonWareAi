"""pex redact contract tests - masking positives, untouched negatives,
idempotency, cmd_hash stability, fuzz. No secrets read; no process touched."""
from __future__ import annotations

import hashlib
import importlib.util
import random
import string
import subprocess
import sys
import unittest
from pathlib import Path

LANE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("pex_redact", LANE / "redact.py")
redact = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(redact)

POSITIVE = [  # (argv_in, argv_expected)
    (["--api-key=abc"], ["--api-key=***"]),
    (["--api-key", "abc"], ["--api-key", "***"]),
    (["--token=x"], ["--token=***"]),
    (["--token", "x"], ["--token", "***"]),
    (["--password", "hunter2"], ["--password", "***"]),
    (["--password=hunter2"], ["--password=***"]),
    (["--secret=zzz"], ["--secret=***"]),
    (["--passwd=q"], ["--passwd=***"]),
    (["--pwd=r"], ["--pwd=***"]),
    (["--auth=a"], ["--auth=***"]),
    (["--credential=c"], ["--credential=***"]),
    (["--private-key=d"], ["--private-key=***"]),
    (["--access-key=e"], ["--access-key=***"]),
    (["--client-secret=f"], ["--client-secret=***"]),
    (["--session=g"], ["--session=***"]),
    (["--apikey=h"], ["--apikey=***"]),
    (["--API-KEY=i"], ["--API-KEY=***"]),
    (["--Token", "j"], ["--Token", "***"]),
    (["-password", "k"], ["-password", "***"]),
    (["--accessToken=l"], ["--accessToken=***"]),
    (["--refresh_token=m"], ["--refresh_token=***"]),
    (["--signing-key=n"], ["--signing-key=***"]),
    (["--authorization=o"], ["--authorization=***"]),
    (["OPENAI_API_KEY=sk-abc"], ["OPENAI_API_KEY=***"]),
    (["AWS_SECRET_ACCESS_KEY=x"], ["AWS_SECRET_ACCESS_KEY=***"]),
    (["DB_PASSWORD=p"], ["DB_PASSWORD=***"]),
    (["SESSION_ID=s1"], ["SESSION_ID=***"]),
    (["mysql", "-u", "root", "-psecretpw"], ["mysql", "-u", "root", "-p***"]),
    (["mysqldump", "-prootpass", "db"], ["mysqldump", "-p***", "db"]),
    (["C:\\bin\\mysql.exe", "-pFoo123"], ["C:\\bin\\mysql.exe", "-p***"]),
    (["curl", "https://user:pw@example.com/x"],
     ["curl", "https://user:***@example.com/x"]),
    (["--dsn", "postgres://u:p@db:5432/app"], ["--dsn", "postgres://u:***@db:5432/app"]),
    (["redis://:pw@h:6379/0"], ["redis://:***@h:6379/0"]),
    (["--header", "Authorization: Bearer abc.tok"],
     ["--header", "Authorization: Bearer ***"]),
    (["Bearer", "tok123"], ["Bearer", "***"]),
    (["sk-abc123XYZ789"], ["***"]),
    (["sk-proj-abc123XYZ789"], ["***"]),
    (["sk_live_" + "4eC39HqLyjWDarjtT1zdp7dc"], ["***"]),
    (["ghp_" + "0123456789abcdefghijAB"], ["***"]),
    (["github_pat_" + "11ABCDEFG0abcdefghijklmnop"], ["***"]),
    (["xoxb-" + "1234-5678-abcdef"], ["***"]),
    (["AKIAIOSFODNN7EXAMPLE"], ["***"]),
    (["eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
      "eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def45"], ["***"]),
    (["aAbBcCdD1234567890aAbBcCdD1234567890aAbB"], ["***"]),
    (["data=" + "a" * 40], ["data=***"]),
    (["java", "-Dspring.datasource.password=pw", "-jar", "app.jar"],
     ["java", "-Dspring.datasource.password=***", "-jar", "app.jar"]),
    (["run", "--secret-key", "val", "--port", "8080"],
     ["run", "--secret-key", "***", "--port", "8080"]),
    (["x", "--token", "a", "--token", "b"], ["x", "--token", "***", "--token", "***"]),
]

NEGATIVE = [
    ["--port", "8080"],
    ["--server.port=18180"],
    ["-jar", "app.jar"],
    ["--prompt-file", "C:\\runs\\a\\PROMPT.txt"],
    ["node", "vite.js", "--host", "0.0.0.0"],
    ["python", "-m", "http.server", "8000"],
    ["git", "-C", "C:\\repo", "status"],
    ["--verbose"],
    ["jupyter", "--no-auth", "--port", "8888"],
    ["author=john"],
    ["tokenize=true"],
    ["tool", "-p", "8080"],
    ["sometool", "-psecret"],
    ["curl", "https://example.com/path"],
    ["curl", "https://user@example.com"],
    ["user@host:~/path"],
    ["C:\\Windows\\explorer.exe"],
    ["pwsh", "-NoLogo"],
    ["cmd", "/c", "gradlew.bat", "test"],
    ["--classpath=libs/app.jar"],
    ["--max-old-space-size=4096"],
    ["-Xmx2g"],
    ["PATH=/usr/bin:/bin"],
    ["HOME=/home/u"],
    ["DEBUG=1"],
    ["--from", "s1.json"],
    ["--scope", "dev"],
    ["--passwordless"],
    ["kubectl", "get", "secrets"],
]


class TestMasking(unittest.TestCase):
    def test_positive_cases(self):
        for src, want in POSITIVE:
            with self.subTest(src=src):
                self.assertEqual(want, redact.redact_cmdline(src))

    def test_negative_cases(self):
        for src in NEGATIVE:
            with self.subTest(src=src):
                self.assertEqual(list(src), redact.redact_cmdline(src))

    def test_length_preserved(self):
        for src, _want in POSITIVE:
            self.assertEqual(len(src), len(redact.redact_cmdline(src)))

    def test_idempotent(self):
        for src, _want in POSITIVE + [(s, s) for s in NEGATIVE]:
            once = redact.redact_cmdline(src)
            self.assertEqual(once, redact.redact_cmdline(once))

    def test_none_and_nonlist(self):
        self.assertEqual([], redact.redact_cmdline(None))
        self.assertEqual([], redact.redact_cmdline([]))
        out = redact.redact_cmdline(["a", None, 3, "--token", "x"])
        self.assertEqual(["a", "", "3", "--token", "***"], out)


class TestCmdHash(unittest.TestCase):
    def test_empty(self):
        self.assertEqual("da39a3ee5e6b", redact.cmd_hash([]))

    def test_fixture_hashes(self):
        self.assertEqual("869c1ea271cb",
                         redact.cmd_hash(["C:\\Windows\\explorer.exe"]))
        self.assertEqual(
            "7bad6fd487e5",
            redact.cmd_hash(["java", "-jar", "app.jar",
                             "--server.port=18180", "--api-key=***"]))

    def test_stable_across_secret_values(self):
        a = redact.cmd_hash(["java", "-jar", "app.jar", "--api-key=AAA111"])
        b = redact.cmd_hash(["java", "-jar", "app.jar", "--api-key=BBB222"])
        c = redact.cmd_hash(["java", "-jar", "app.jar", "--api-key=***"])
        self.assertEqual(a, b)
        self.assertEqual(b, c)

    def test_next_arg_form_stable(self):
        a = redact.cmd_hash(["mysql", "-pfoo"])
        b = redact.cmd_hash(["mysql", "-pbar"])
        self.assertEqual(a, b)

    def test_matches_raw_sha_spec(self):
        argv = ["x", "--token", "y"]
        expect = hashlib.sha1(
            "\x00".join(redact.redact_cmdline(argv)).encode("utf-8")
        ).hexdigest()[:12]
        self.assertEqual(expect, redact.cmd_hash(argv))


class TestText(unittest.TestCase):
    def test_bearer(self):
        out = redact.redact_text("Authorization: Bearer abc.def.ghi")
        self.assertIn("Bearer ***", out)
        self.assertNotIn("abc.def.ghi", out)

    def test_sk_in_text(self):
        out = redact.redact_text("key is sk-abcdef12345 end")
        self.assertNotIn("sk-abcdef12345", out)

    def test_kv_pairs(self):
        for text in ("api_key=zzz", "password: hunter2", '"token": "abc"'):
            out = redact.redact_text(text)
            self.assertIn("***", out)
            self.assertNotIn("zzz", out)
            self.assertNotIn("hunter2", out)
            self.assertNotIn("abc", out)

    def test_flag_value_in_text(self):
        out = redact.redact_text("run --token abc123 now")
        self.assertIn("--token ***", out)

    def test_url_and_pem(self):
        out = redact.redact_text("dsn mysql://u:p@h/db "
                                 "-----BEGIN RSA PRIVATE KEY-----stuff-----END RSA PRIVATE KEY-----")
        self.assertIn("mysql://u:***@h/db", out)
        self.assertNotIn("stuff", out)

    def test_normal_text_untouched(self):
        s = "the quick brown fox --port 8080 author=me"
        self.assertEqual(s, redact.redact_text(s))
        self.assertEqual("", redact.redact_text(None))


class TestFuzz(unittest.TestCase):
    def test_fuzz_500_no_exception(self):
        rng = random.Random(20261109)
        alphabet = (string.ascii_letters + string.digits + string.punctuation +
                    " \t\n\x00-_=:/@.é")
        for _ in range(500):
            n = rng.randrange(0, 200)
            s = "".join(rng.choice(alphabet) for _ in range(n))
            redact.redact_text(s)
            redact.redact_cmdline([s])
            redact.cmd_hash([s])
            redact.redact_cmdline([s, s, s])


class TestCli(unittest.TestCase):
    def test_help_exit0(self):
        r = subprocess.run([sys.executable, "-B", str(LANE / "redact.py"), "--help"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(0, r.returncode)

    def test_cmdline_roundtrip(self):
        r = subprocess.run([sys.executable, "-B", str(LANE / "redact.py"),
                            "--token", "abc"], capture_output=True, text=True,
                           timeout=30)
        self.assertEqual(0, r.returncode)
        self.assertIn('"***"', r.stdout)


if __name__ == "__main__":
    unittest.main()
