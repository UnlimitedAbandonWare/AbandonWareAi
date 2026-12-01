"""Both pre-push gates use committed blobs and exact reviewed allowances."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.test_git_publish_review import git, head, init_repo, run_review


@unittest.skipUnless(shutil.which("powershell"), "PowerShell unavailable")
class PrePushAllowanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="prepush-allowance-"))
        self.repo = init_repo(self.tmp / "repo")
        self.base = head(self.repo)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def commit_file(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.assertEqual(git(self.repo, "add", name).returncode, 0)
        self.assertEqual(git(self.repo, "commit", "-m", "fixture").returncode, 0)

    def secret_fixture(self, path="scripts/test_reviewed.py", reason="reviewed synthetic fixture"):
        self.value = "sk-" + "F" * 24
        self.commit_file(path, 'KEY = "' + self.value + '"\n')
        self.path = path
        self.oid = git(self.repo, "rev-parse", "HEAD:" + path).stdout.strip()
        self.allow_file = self.repo / "configs/git-guard-allow.json"
        self.allow_file.parent.mkdir(parents=True, exist_ok=True)
        self.write_allow(reason=reason)

    def write_allow(self, reason="reviewed synthetic fixture", oid=None):
        self.allow_file.write_text(json.dumps({"schema": "awx.git-guard-allow.v1", "entries": [
            {"path": self.path, "rule": "provider-key", "oid": oid or self.oid,
             "reason": reason}]}), encoding="utf-8")

    def gates(self, expected):
        tool = Path(__file__).resolve().with_name("git_secret_guard.ps1")
        ps = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                             "-File", str(tool), "-Mode", "pre-push"], cwd=self.repo,
                            capture_output=True, text=True, timeout=60)
        review = run_review(self.repo, "--base", self.base)
        if expected == 1:
            self.assertIn('[BLOCK]', ps.stdout, 'must block a finding, not a scanner error')
            self.assertEqual(review['data'].get('verdict'), 'BLOCKED')
        for name, code, output in (("powershell", ps.returncode, ps.stdout + ps.stderr),
                                   ("publish", review["code"], review["stdout"] + review["stderr"])):
            with self.subTest(gate=name):
                self.assertNotIn(self.value, output, "fixture value leaked")
                self.assertEqual(code, expected, name + " gate exit mismatch")
        return ps, review

    def test_a_exact_reviewed_test_blob_allowed(self):
        self.secret_fixture()
        self.gates(0)

    def test_b_changed_committed_oid_blocked(self):
        self.secret_fixture()
        self.commit_file(self.path, 'KEY = "' + self.value + 'x"\n')
        self.gates(1)

    def test_c_non_test_path_blocked(self):
        self.secret_fixture("main/fixture.py")
        self.gates(1)

    def test_d_empty_reason_blocked(self):
        self.secret_fixture(reason="  ")
        self.gates(1)

    def test_e_uncommitted_worktree_secret_ignored(self):
        self.value = "sk-" + "F" * 24
        self.commit_file("scripts/test_dirty.py", "clean = True\n")
        (self.repo / "scripts/test_dirty.py").write_text(self.value + "\n", encoding="utf-8")
        self.gates(0)

    def test_e_worktree_clean_cannot_hide_committed_secret(self):
        self.secret_fixture()
        self.allow_file.unlink()
        (self.repo / self.path).write_text("clean = True\n", encoding="utf-8")
        self.gates(1)

    def test_f_missing_or_broken_allowlist_blocked(self):
        self.secret_fixture()
        for payload in (None, "{", "[]", '{"entries": null}'):
            with self.subTest(payload=payload):
                if payload is None:
                    self.allow_file.unlink()
                else:
                    self.allow_file.write_text(payload, encoding="utf-8")
                self.gates(1)

    def test_abbreviated_allow_oid_blocked(self):
        self.secret_fixture()
        self.write_allow(oid=self.oid[:12])
        self.gates(1)

    def test_reviewed_blob_in_history_allowed_after_removal(self):
        self.secret_fixture()
        git(self.repo, "rm", self.path)
        self.assertEqual(git(self.repo, "commit", "-m", "remove fixture").returncode, 0)
        self.gates(0)

    def test_same_blob_at_non_test_path_still_blocked(self):
        self.secret_fixture("scripts/test_reviewed.py")
        self.commit_file("main/z_copy.py", 'KEY = "' + self.value + '"\n')
        self.gates(1)

    def test_case_distinct_git_paths_both_scanned(self):
        self.secret_fixture('scripts/test_case.py')
        self.assertEqual(git(self.repo, 'update-index', '--add', '--cacheinfo',
                             '100644,' + self.oid + ',scripts/Test_case.py').returncode, 0)
        self.assertEqual(git(self.repo, 'commit', '-m', 'case-distinct index path').returncode, 0)
        self.gates(1)

    def test_explicit_push_commit_controls_both_gates(self):
        self.secret_fixture()
        self.allow_file.unlink()
        tool = Path(__file__).resolve().with_name('git_secret_guard.ps1')
        proc = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-File', str(tool), '-Mode', 'pre-push', '-Commit', self.base],
                              cwd=self.repo, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        review = run_review(self.repo, '--candidate', self.base, '--base', self.base)
        self.assertEqual(review['code'], 0)
        self.assertNotIn(self.value, proc.stdout + proc.stderr + review['stdout'])

    def test_invalid_commit_fails_closed(self):
        tool = Path(__file__).resolve().with_name('git_secret_guard.ps1')
        proc = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-File', str(tool), '-Mode', 'pre-push', '-Commit', 'absent-ref'],
                              cwd=self.repo, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(proc.returncode, 0)

    def test_manual_mode_still_scans_worktree_without_allowance(self):
        self.secret_fixture()
        tool = Path(__file__).resolve().with_name('git_secret_guard.ps1')
        proc = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-File', str(tool), '-Mode', 'manual', '-Path', self.path],
                              cwd=self.repo, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn(self.value, proc.stdout + proc.stderr)

    def _run_prepush(self):
        tool = Path(__file__).resolve().with_name('git_secret_guard.ps1')
        return subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-File', str(tool), '-Mode', 'pre-push'], cwd=self.repo,
                              capture_output=True, text=True, timeout=120)

    def _drop_blob(self, path):
        oid = git(self.repo, "rev-parse", "HEAD:" + path).stdout.strip()
        loose = self.repo / ".git" / "objects" / oid[:2] / oid[2:]
        loose.chmod(0o666)
        loose.unlink()
        return oid

    def test_missing_blob_in_tree_fails_closed_after_retry(self):
        # gc 경합 재시도 뒤에도 진짜 missing blob은 차단돼야 한다.
        self.commit_file("scripts/missing_blob.py", "gone = True\n")
        oid = self._drop_blob("scripts/missing_blob.py")
        proc = self._run_prepush()
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, out)
        self.assertIn('[BLOCK]', out)
        self.assertIn('blob-scan-unavailable', out)
        self.assertIn('push-blob-unavailable', out)
        self.assertIn('scripts/missing_blob.py', out)
        self.assertIn(oid[:12], out)

    def test_missing_blob_does_not_mask_secret_findings(self):
        # missing blob 보류가 같은 커밋의 진짜 비밀값 발견을 덮지 않아야 한다.
        self.value = "sk-" + "F" * 24
        self.commit_file("main/fixture_secret.py", 'KEY = "' + self.value + '"\n')
        self.commit_file("scripts/missing_blob.py", "gone = True\n")
        self._drop_blob("scripts/missing_blob.py")
        proc = self._run_prepush()
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, out)
        self.assertIn('openai', out)
        self.assertIn('blob-scan-unavailable', out)
        self.assertIn('main/fixture_secret.py', out)
        self.assertIn('scripts/missing_blob.py', out)
        self.assertNotIn(self.value, out)

    def test_binary_blob_scanned_without_crash(self):
        # NUL이 섞인 blob은 텍스트 스캔 대상이 아니고 스캔이 죽으면 안 된다.
        (self.repo / "scripts").mkdir(exist_ok=True)
        (self.repo / "scripts" / "payload.bin").write_bytes(
            b"\x00\xff\x01" + b"BINARY" * 16 + b"\x00")
        self.assertEqual(git(self.repo, "add", "scripts/payload.bin").returncode, 0)
        self.assertEqual(git(self.repo, "commit", "-m", "binary fixture").returncode, 0)
        proc = self._run_prepush()
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertNotIn('blob-scan-unavailable', out)

    def test_empty_blob_scanned_clean(self):
        self.commit_file("scripts/empty.txt", "")
        proc = self._run_prepush()
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertNotIn('blob-scan-unavailable', out)

    def test_git_quoted_nonascii_path_scanned_not_crashed(self):
        # git ls-files quotes non-ASCII names as "dir/\ooo" octal escapes; the
        # quoted string used to reach Test-Path and abort the scan. After
        # decoding, the real file must be scanned and its finding reported.
        self.commit_file("scripts/한글-secret.txt", 'KEY = "sk-' + 'F' * 24 + '"\n')
        tool = Path(__file__).resolve().with_name('git_secret_guard.ps1')
        proc = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-File', str(tool), '-Mode', 'manual'],
                              cwd=self.repo, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertIn('[BLOCK]', proc.stdout + proc.stderr)
        self.assertIn('-secret.txt', proc.stdout + proc.stderr)
        self.assertNotIn('ArgumentException', proc.stdout + proc.stderr)
        self.assertNotIn('unreadable-path', proc.stdout + proc.stderr)

    def _guard_env(self, *path_dirs):
        env = dict(os.environ)
        env.pop("AWX_PYTHON", None)
        keep = [str(d) for d in path_dirs]
        keep.append(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"))
        for exe in ("powershell", "git"):
            found = shutil.which(exe)
            self.assertIsNotNone(found, exe + " required on host PATH")
            keep.append(str(Path(found).parent))
        env["PATH"] = os.pathsep.join(keep)
        return env

    def _run_prepush_with_env(self, env):
        tool = Path(__file__).resolve().with_name("git_secret_guard.ps1")
        ps = shutil.which("powershell")
        return subprocess.run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass",
                               "-File", str(tool), "-Mode", "pre-push"], cwd=self.repo,
                              capture_output=True, text=True, timeout=120, env=env)

    def test_windowsapps_stub_first_path_finds_working_python(self):
        # Regression: PATH에서 WindowsApps stub이 먼저 잡혀도 진짜 python을 찾아야 한다.
        self.secret_fixture()
        stub_dir = self.tmp / "WindowsApps"
        stub_dir.mkdir()
        shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "where.exe",
                    stub_dir / "python.exe")
        env = self._guard_env(stub_dir, Path(sys.executable).parent)
        proc = self._run_prepush_with_env(env)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("allowed path=", out)
        self.assertIn("findings=0", out)
        self.assertNotIn(self.value, out)

    def test_no_python_blocks_with_diagnostic_fields(self):
        # python이 아예 없으면 여전히 차단돼야 하고 원인(exit/python)이 보여야 한다.
        self.secret_fixture()
        env = self._guard_env()
        proc = self._run_prepush_with_env(env)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertIn("allowance-check-unavailable", out)
        self.assertIn("exit=", out)
        self.assertIn("python=", out)
        self.assertNotIn(self.value, out)

    def test_allowlisted_fixture_allowed_with_resolved_python(self):
        self.secret_fixture()
        proc = self._run_prepush_with_env(self._guard_env(Path(sys.executable).parent))
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("allowed path=", out)
        self.assertNotIn(self.value, out)

    def test_unlisted_fake_key_still_blocked(self):
        # 허용 목록에 없는 가짜 키는 resolver 도입 후에도 BLOCK돼야 한다.
        self.value = "sk-" + "G" * 24
        self.commit_file("scripts/test_unlisted.py", 'KEY = "' + self.value + '"\n')
        proc = self._run_prepush_with_env(self._guard_env(Path(sys.executable).parent))
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, out)
        self.assertIn("[BLOCK]", out)
        self.assertIn("scripts/test_unlisted.py", out)
        self.assertNotIn(self.value, out)

    def test_empty_oid_and_new_rule_metadata_blocked_not_invalid(self):
        # helper가 받는 metadata는 path/rule/oid 전부 문자열이어야 한다.
        # <project-secrets> 유사항목(oid 빈값) + sensitive-assignment 신규 rule이
        # 섞여도 invalid-allowance-metadata(exit 2)가 아니라 정당한 BLOCK이어야 한다.
        self.commit_file(".secrets/token.txt", "x = 1\n")
        self.value = "fX9qR2mL7pT4vB8nK3wZ6yJ5hG1dS0a"
        self.commit_file("docs/app.properties", 'api_key = "' + self.value + '"\n')
        proc = self._run_prepush_with_env(self._guard_env(Path(sys.executable).parent))
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, out)
        self.assertIn("[BLOCK]", out)
        self.assertIn("project-secrets-area", out)
        self.assertIn("sensitive-assignment", out)
        self.assertNotIn("allowance-check-unavailable", out)
        self.assertNotIn(self.value, out)

    def test_git_quoted_nonascii_clean_path_scanned_not_skipped(self):
        # The decoded name must resolve to the real worktree file — clean
        # non-ASCII paths scan to zero findings instead of warn-skipping.
        self.commit_file("scripts/한글-clean.txt", "clean = True\n")
        tool = Path(__file__).resolve().with_name('git_secret_guard.ps1')
        proc = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-File', str(tool), '-Mode', 'manual'],
                              cwd=self.repo, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn('unreadable-path', proc.stdout + proc.stderr)
        self.assertNotIn('ArgumentException', proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
