"""Exercise hook installation and failure paths using disposable Git repositories.

Run: python -B -m pytest -q scripts/rationale_hub/tests/test_hook_install.py
No provider, remote, or canonical repository Git writes are used.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[3]
HOOK = ROOT / ".githooks/post-commit"
CHECKER = ROOT / "scripts/rationale_hub/hook_install_check.py"
GIT = shutil.which("git")
SH = (Path(GIT).resolve().parents[1] / "usr/bin/sh.exe"
      if os.name == "nt" and GIT else Path(shutil.which("sh") or "/bin/sh"))


def _env(repo: Path, *, restricted: bool = False, bin_dir: Path | None = None) -> dict:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"):
        env.pop(key, None)
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CEILING_DIRECTORIES=str(repo.parent),
               GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="hook-fixture",
               GIT_AUTHOR_EMAIL="hook-fixture@localhost",
               GIT_COMMITTER_NAME="hook-fixture",
               GIT_COMMITTER_EMAIL="hook-fixture@localhost",
               RAT_ROOT=str(repo), RAT_STORE=str(repo / "var/rationale-hub"),
               RAT_GIT=GIT or "git", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    if restricted:
        paths = [str(Path(GIT).parent), str(SH.parent)]
        if bin_dir:
            paths.insert(0, str(bin_dir))
        env["PATH"] = os.pathsep.join(paths)
    return env


def _git(repo: Path, *args: str, env: dict | None = None, check: bool = True):
    return subprocess.run([GIT, "-C", str(repo), *args], env=env or _env(repo),
                          capture_output=True, timeout=25, check=check)


def _repo(path: Path, *, hook: bytes | None = None, real_cli: bool = False) -> Path:
    path.mkdir(parents=True)
    template = path / "empty-template"
    template.mkdir()
    _git(path, "init", "--quiet", "--template=" + str(template))
    _git(path, "config", "core.hooksPath", ".githooks")
    hooks = path / ".githooks"
    hooks.mkdir()
    (hooks / "post-commit").write_bytes(HOOK.read_bytes() if hook is None else hook)
    (hooks / "post-commit").chmod(0o755)
    for name in ("pre-commit", "pre-push"):
        (hooks / name).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (hooks / name).chmod(0o755)
    scripts = path / "scripts/rationale_hub"
    scripts.mkdir(parents=True)
    if real_cli:
        for name in ("rat_cli.py", "rat_core.py", "collect.py"):
            shutil.copyfile(ROOT / "scripts/rationale_hub" / name, scripts / name)
    else:
        (scripts / "rat_cli.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    return path


def _hook(repo: Path, env: dict):
    return subprocess.run([str(SH), ".githooks/post-commit"], cwd=repo, env=env,
                          capture_output=True, timeout=5)


def _wait_file(path: Path, timeout: float = 8) -> str:
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if path.exists():
            return path.read_text(encoding="utf-8")
        time.sleep(0.025)
    pytest.fail("detached fixture did not produce its bounded delivery marker")


def _interpreter(repo: Path, name: str, body: str) -> Path:
    bin_dir = repo / "fixture bin"
    bin_dir.mkdir(exist_ok=True)
    script = bin_dir / name
    script.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    script.chmod(0o755)
    return bin_dir


@pytest.fixture
def checker():
    assert CHECKER.is_file(), "read-only hook installation checker is missing"
    spec = importlib.util.spec_from_file_location("rat_hook_install_check", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_missing_interpreter_logs_one_line_and_exits_zero(tmp_path):
    repo = _repo(tmp_path / "repo with spaces")
    env = _env(repo, restricted=True)
    result = _hook(repo, env)
    assert result.returncode == 0
    assert result.stdout == result.stderr == b""
    log = repo / "var/rationale-hub/logs/hook-skip.log"
    assert log.is_file(), "missing Python must leave a skip diagnostic"
    assert log.read_text(encoding="utf-8").splitlines() == [
        "post-commit skipped: python-unavailable"]
    assert _hook(repo, env).returncode == 0
    assert len(log.read_text(encoding="utf-8").splitlines()) == 2


def test_unwritable_log_destination_never_blocks(tmp_path):
    repo = _repo(tmp_path / "repo")
    (repo / "var").write_text("not a directory", encoding="utf-8")
    result = _hook(repo, _env(repo, restricted=True))
    assert result.returncode == 0
    assert result.stdout == result.stderr == b""


@pytest.mark.parametrize("name,first", [("python", "-B"), ("py", "-3")])
def test_interpreter_resolution_preserves_arguments(tmp_path, name, first):
    repo = _repo(tmp_path / "repo with spaces")
    bin_dir = _interpreter(repo, name, 'printf "%s\\n" "$@" > "$RAT_ROOT/invoked"')
    if name == "python":
        _interpreter(repo, "py", 'echo wrong > "$RAT_ROOT/wrong"')
    assert _hook(repo, _env(repo, restricted=True, bin_dir=bin_dir)).returncode == 0
    args = _wait_file(repo / "invoked").splitlines()
    assert args[0] == first
    assert args[-1] == "post-commit"
    assert args[-2].replace("\\", "/").endswith("scripts/rationale_hub/rat_cli.py")
    assert not (repo / "wrong").exists()


def test_failed_interpreter_does_not_block(tmp_path):
    repo = _repo(tmp_path / "repo")
    bin_dir = _interpreter(repo, "python", 'echo done > "$RAT_ROOT/failed"\nexit 17')
    result = _hook(repo, _env(repo, restricted=True, bin_dir=bin_dir))
    assert result.returncode == 0
    assert result.stdout == result.stderr == b""
    assert _wait_file(repo / "failed").strip() == "done"


def test_slow_interpreter_remains_detached(tmp_path):
    repo = _repo(tmp_path / "repo")
    bin_dir = _interpreter(repo, "python", 'sleep 2\necho done > "$RAT_ROOT/detached"')
    start = time.perf_counter()
    assert _hook(repo, _env(repo, restricted=True, bin_dir=bin_dir)).returncode == 0
    assert time.perf_counter() - start < 1.5
    assert _wait_file(repo / "detached").strip() == "done"


@pytest.mark.parametrize("mode", ["outside-repo", "missing-cli"])
def test_unavailable_repo_or_cli_is_nonblocking(tmp_path, mode):
    repo = tmp_path / "repo"
    if mode == "missing-cli":
        _repo(repo)
        (repo / "scripts/rationale_hub/rat_cli.py").unlink()
        result = _hook(repo, _env(repo, restricted=True))
    else:
        repo.mkdir()
        result = subprocess.run([str(SH), str(HOOK)], cwd=repo, env=_env(repo),
                                capture_output=True, timeout=5)
    assert result.returncode == 0


def test_real_cli_writes_note_and_preserves_pre_hooks(tmp_path):
    repo = _repo(tmp_path / "real repo with spaces", real_cli=True)
    pre = repo / ".githooks/pre-commit"
    pre.write_text('#!/bin/sh\necho checked >> pre-ran\nexit 0\n', encoding="utf-8")
    protected = {name: (repo / ".githooks" / name).read_bytes()
                 for name in ("pre-commit", "pre-push")}
    _git(repo, "commit", "--allow-empty", "-m", "fixture\n\nWhy: hook smoke")
    sha = _git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    record = repo / "var/rationale-hub/records" / ("RAT-C" + sha[:12] + ".json")
    assert json.loads(_wait_file(record, 15))["why"] == "hook smoke"
    until = time.monotonic() + 15
    while time.monotonic() < until:
        note = _git(repo, "notes", "--ref", "refs/notes/rationale", "show", sha, check=False)
        if note.returncode == 0:
            break
        time.sleep(0.05)
    assert note.returncode == 0
    assert json.loads(note.stdout)["why"] == "hook smoke"
    assert (repo / "pre-ran").read_text(encoding="utf-8").strip() == "checked"
    assert protected == {name: (repo / ".githooks" / name).read_bytes() for name in protected}


def test_rejecting_pre_commit_still_blocks_commit(tmp_path):
    repo = _repo(tmp_path / "repo")
    (repo / ".githooks/pre-commit").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    bin_dir = _interpreter(repo, "python", 'echo wrong > "$RAT_ROOT/post-ran"')
    result = _git(repo, "commit", "--allow-empty", "-m", "fixture",
                  env=_env(repo, restricted=True, bin_dir=bin_dir), check=False)
    assert result.returncode != 0
    assert not (repo / "post-ran").exists()


def test_checker_reports_missing_note_without_writing(tmp_path, checker, monkeypatch):
    repo = _repo(tmp_path / "repo", hook=b"#!/bin/sh\nexit 0\n")
    _git(repo, "commit", "--allow-empty", "-m", "fixture")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    before = sorted(str(p.relative_to(repo)) for p in repo.rglob("*"))
    result = checker.check_install(repo, recent=3)
    assert result["schemaVersion"] == 1
    assert result["hooksPath"]["matches"] is True
    assert result["recentCommits"]["checked"] == 1
    assert result["recentCommits"]["missing"] == 1
    assert result["ok"] is False
    assert before == sorted(str(p.relative_to(repo)) for p in repo.rglob("*"))


def test_checker_accepts_notes_without_exposing_contents(tmp_path, checker):
    repo = _repo(tmp_path / "repo", hook=b"#!/bin/sh\nexit 0\n")
    _git(repo, "commit", "--allow-empty", "-m", "fixture")
    _git(repo, "notes", "--ref", "refs/notes/rationale", "add", "-m", "private fixture text")
    result = checker.check_install(repo, recent=1)
    assert result["ok"] is True
    assert result["recentCommits"]["noted"] == 1
    assert "private fixture text" not in json.dumps(result)


@pytest.mark.parametrize("mode", ["hooks-path", "missing-hook", "syntax"])
def test_checker_detects_installation_errors(tmp_path, checker, mode):
    repo = _repo(tmp_path / "repo")
    if mode == "hooks-path":
        _git(repo, "config", "core.hooksPath", "other-hooks")
    elif mode == "missing-hook":
        (repo / ".githooks/pre-push").unlink()
    else:
        (repo / ".githooks/post-commit").write_text("#!/bin/sh\nif then\n", encoding="utf-8")
    result = checker.check_install(repo)
    assert result["ok"] is False
    if mode == "hooks-path":
        assert result["hooksPath"]["matches"] is False
    elif mode == "missing-hook":
        assert result["hooks"]["pre-push"]["exists"] is False
    else:
        assert result["hooks"]["post-commit"]["syntax"] == "FAIL"


def test_checker_invalid_root_and_cli_json(tmp_path, checker, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    result = checker.check_install(tmp_path)
    assert result["ok"] is False
    assert result["reason"] == "not-a-git-repository"
    proc = subprocess.run([sys.executable, "-B", str(CHECKER), "--root", str(tmp_path)],
                          capture_output=True, timeout=10)
    assert proc.returncode == 1
    assert json.loads(proc.stdout)["reason"] == "not-a-git-repository"
