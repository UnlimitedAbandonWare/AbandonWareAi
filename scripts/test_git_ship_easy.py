#!/usr/bin/env python3
"""test_git_ship_easy.py -- sandbox tests for scripts/git_ship_easy.py.

Runs in temp dirs only: git init + local commits, no network, no hooks,
never the real tree. Run: python -B -m unittest scripts.test_git_ship_easy -v
(this file only; never a suite)
"""
from __future__ import annotations

import atexit
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
EASY = SCRIPTS / "git_ship_easy.py"
BAT = ROOT / "Git-Ship.bat"
EASY_BAT = ROOT / "Git-Ship-Easy.bat"
GIT = os.environ.get("AWX_GIT_EXE") or shutil.which("git") or r"F:\git\cmd\git.exe"

# [WHY 2026-10-26] 속도 레인(wave34): cmd\git.exe는 wrapper라 호출마다
# mingw64\bin\git.exe를 한 번 더 띄운다(스폰 2개/호출). 실체 바이너리로 바꾸고
# PATH 맨 앞에 같은 dir을 넣어 git_staged_guard의 bare "git" 해석도 실체로
# 향하게 한다. 동일 바이너리라 git 판정·출력은 그대로다.
_inner_git = (Path(GIT).resolve().parent.parent / "mingw64" / "bin" / "git.exe")
if Path(GIT).parent.name.lower() == "cmd" and _inner_git.is_file():
    GIT = str(_inner_git)
os.environ["PATH"] = str(Path(GIT).parent) + os.pathsep + os.environ.get(
    "PATH", "")
os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")
# 스폰마다 시스템/글로벌 gitconfig를 다시 읽는 비용 제거(결과와 무관).
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
_gc_empty = Path(tempfile.gettempdir()) / "awx-test-gitconfig-empty"
try:
    _gc_empty.write_text("", encoding="ascii")
    os.environ["GIT_CONFIG_GLOBAL"] = str(_gc_empty)
except OSError:
    pass

sys.path.insert(0, str(ROOT))
from scripts import git_ship  # noqa: E402
from scripts import git_ship_easy as ge  # noqa: E402
from scripts import git_staged_guard  # noqa: E402


def git(repo, *args, check=True):
    proc = subprocess.run(
        [GIT, "--no-optional-locks", "-C", str(repo)] + list(args),
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    # 헬퍼 경로의 쓰기 명령도 _git_run_memo 가변 메모를 무효화한다.
    if args:
        _invalidate_memo(repo, args)
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} -> {proc.returncode}: {proc.stderr}")
    return proc


def scripted(*answers):
    it = iter(answers)

    def fn(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError

    return fn


def _make_repo_template(tmpdir):
    """init+config+README 커밋까지 끝낸 템플릿 repo를 tmpdir/'repo'에 만든다."""
    tpl = Path(tmpdir) / "repo"
    tpl.mkdir()
    git(tpl, "init", "-b", "main")
    git(tpl, "config", "user.email", "t@example.invalid")
    git(tpl, "config", "user.name", "sandbox")
    (tpl / "README.md").write_text("hello\n", encoding="utf-8")
    git(tpl, "add", "README.md")
    git(tpl, "commit", "-m", "init")
    return tpl


_TPL = {}


def _shared_tpl():
    """[WHY 2026-10-25] ShipCase/MainReleaseCase 패턴(ba46d926/816a2f97):
    클래스마다 git init/config/commit spawn을 반복하지 않고 프로세스당
    repo+bare origin 템플릿을 1회 만들어 공유한다(atexit 정리)."""
    if "repo" not in _TPL:
        _TPL["tmp"] = Path(tempfile.mkdtemp(prefix="gitship-tpl-"))
        _TPL["repo"] = _make_repo_template(_TPL["tmp"])
        origin = _TPL["tmp"] / "origin.git"
        origin.mkdir()
        git(origin, "init", "--bare", "-b", "main")
        _TPL["origin"] = origin
        atexit.register(shutil.rmtree, str(_TPL["tmp"]),
                        ignore_errors=True)
    return _TPL


def _inproc_staged_guard(root, git_exe=None):
    """[WHY 2026-10-25] git_ship.run_staged_guard는 호출마다 sys.executable
    자식 프로세스를 띄운다(이 파일 기준 47 spawn). git_staged_guard.scan()이
    같은 verdict dict를 spawn 없이 계산하므로 테스트에서는 in-proc로 바꿔
    붙인다. SAFE_ENV/PATH 주입과 GuardFailure -> {"ok": False, "reason"}
    매핑은 subprocess 경로(git_staged_guard.main)와 동일하다."""
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    exe = Path(git_exe or GIT)
    if exe.is_absolute() and exe.is_file():
        env["PATH"] = str(exe.parent) + os.pathsep + os.environ.get(
            "PATH", "")
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        try:
            return git_staged_guard.scan(str(root))
        except git_staged_guard.GuardFailure as failure:
            return {"ok": False, "reason": str(failure)}
        except (OSError, ValueError):
            return {"ok": False, "reason": "scan-input-unreadable"}
    finally:
        for key, val in saved.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val


_GUARD_GIT_ORIG = git_staged_guard.git
_GIT_RUN_ORIG = git_ship.Git.run
_BATCH_PROCS = {}
_REPO_MEMO = {}
_GUARD_MEMO = {}  # guard git()은 bytes 반환 -- Git.run의 3-tuple과 키 공유 금지

# 같은 repo 안에서는 절대 안 바뀌는 질의만 메모한다(b5454392 memoizer 패턴).
# index/HEAD/ref/파일 상태처럼 테스트가 바꾸는 값은 절대 캐시하지 않는다.
_IMMUTABLE_GIT_QUERIES = frozenset({
    ("rev-parse", "--absolute-git-dir"),
    ("rev-parse", "--show-toplevel"),
    ("rev-parse", "--git-common-dir"),
    ("rev-parse", "--path-format=absolute", "--git-common-dir"),
})

# repo 상태를 바꾸는 명령이 한 번이라도 지나가면 그 repo의 가변 메모를 버린다.
# 그래서 읽기 전용 질의 결과도 캐시해도 실제 질의와 항상 같다(직후에 쓰기
# 명령이 없으면 두 번째 같은 질의는 정의상 같은 값). 원격 상태 질의
# (ls-remote/remote show)는 다른 repo가 origin을 바꿀 수 있어 제외한다.
_GIT_READ_PREFIXES = (
    ("diff",), ("ls-files",), ("ls-tree",), ("rev-list",),
    ("rev-parse",), ("log",), ("show",), ("for-each-ref",), ("show-ref",),
    ("merge-base",), ("cat-file",), ("check-ignore",), ("check-attr",),
    ("describe",), ("name-rev",), ("count-objects",), ("var",),
    ("verify-pack",), ("fsck",), ("blame",), ("annotate",),
    ("whatchanged",), ("range-diff",), ("shortlog",),
    ("remote", "get-url"), ("remote", "-v"),
)
_GIT_WRITE_VERBS = {
    "add", "commit", "checkout", "switch", "restore", "reset", "rebase",
    "merge", "cherry-pick", "revert", "stash", "push", "fetch", "pull",
    "branch", "tag", "symbolic-ref", "update-ref", "read-tree", "write-tree",
    "commit-tree", "update-index", "checkout-index", "mktree", "hash-object",
    "rm", "mv", "am", "apply", "clean", "gc", "repack", "pack-refs",
    "worktree", "init", "clone", "config", "reflog", "prune", "replace",
    "notes", "sparse-checkout", "submodule", "stage", "filter-branch",
    "index-pack", "pack-objects", "unpack-objects", "commit-graph",
    "multi-pack-index", "maintenance", "format-patch", "mergetool",
    "bisect", "receive-pack", "send-pack", "rerere", "update-server-info",
    "bundle", "imap-send", "fast-import", "instaweb",
}


def _drop_memo(root):
    """worktree를 직접 쓰는 테스트 헬퍼(w/unlink)도 git 쓰기와 같이 취급."""
    base = str(Path(root).resolve())
    for key in [k for k in _REPO_MEMO if k[0] == base and k[1] == "m"]:
        _REPO_MEMO.pop(key, None)


def _git_verb(t):
    """argv가 `-c k=v` 설정 쌍으로 시작할 수 있어 실제 subcommand를 찾는다."""
    i = 0
    while i + 1 < len(t) and t[i] in ("-c", "--config", "--config-env"):
        i += 2
    return t[i:] if i < len(t) else t


def _invalidate_memo(root, args):
    sub = _git_verb(tuple(str(a) for a in args))
    if not sub:
        return
    mutating = sub[0] in _GIT_WRITE_VERBS or (
        sub[0] == "remote" and len(sub) > 1
        and sub[1] not in ("get-url", "-v"))
    if mutating:
        _drop_memo(root)


def _git_run_memo(self, args, timeout=git_ship.GIT_TIMEOUT, input_text=None):
    _invalidate_memo(self.root, args)
    key = None
    if input_text is None:
        t = tuple(str(a) for a in args)
        root = str(Path(self.root).resolve())
        if t in _IMMUTABLE_GIT_QUERIES or t[:1] == ("check-ref-format",):
            key = (root, "i", t)
        elif any(t[:len(p)] == p for p in _GIT_READ_PREFIXES):
            key = (root, "m", t)
    if key is not None and key in _REPO_MEMO:
        return _REPO_MEMO[key]
    res = _GIT_RUN_ORIG(self, args, timeout=timeout, input_text=input_text)
    if key is not None:
        _REPO_MEMO[key] = res
    return res


def _batch_proc(root):
    """[WHY 2026-10-26] git_staged_guard.scan은 stage된 blob마다
    `cat-file -s` + `cat-file blob` 스폰 2개를 쓴다(d8c566d9 persistent-host
    패턴). repo당 `cat-file --batch` 자식 하나를 띄워 파이프로 재사용한다."""
    key = str(Path(root).resolve())
    proc = _BATCH_PROCS.get(key)
    if proc is None or proc.poll() is not None:
        proc = subprocess.Popen(
            [GIT, "--no-optional-locks", "-C", key, "cat-file", "--batch"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        _BATCH_PROCS[key] = proc
    return proc


def _guard_git(root, *args):
    """scan() 전용 git() 대체: cat-file 질의만 배치 프로세스로 돌리고 나머지
    인수는 원래 git_staged_guard.git 그대로(real spawn, 결과 동일)."""
    if args == ("rev-parse", "--show-toplevel"):
        # repo 루트 경로는 불변 -- scan마다 반복 스폰하지 않는다.
        key = str(Path(root).resolve())
        if key not in _GUARD_MEMO:
            _GUARD_MEMO[key] = _GUARD_GIT_ORIG(root, *args)
        return _GUARD_MEMO[key]
    if len(args) == 3 and args[0] == "cat-file" and args[1] in ("-s", "blob"):
        proc = _batch_proc(root)
        try:
            proc.stdin.write((args[2] + "\n").encode("ascii"))
            proc.stdin.flush()
            header = proc.stdout.readline().decode("ascii", "replace")
            parts = header.split()
            if len(parts) < 3 or parts[1] == "missing":
                raise git_staged_guard.GuardFailure("git-command-failed")
            blob = proc.stdout.read(int(parts[2]))
            proc.stdout.read(1)  # --batch trailing LF
        except (OSError, ValueError):
            _BATCH_PROCS.pop(str(Path(root).resolve()), None)
            raise git_staged_guard.GuardFailure(
                "git-unavailable-or-timeout") from None
        if args[1] == "-s":
            return (parts[2] + "\n").encode("ascii")
        return blob
    return _GUARD_GIT_ORIG(root, *args)


def _rmtree_rw(path):
    """Windows에서 git objects는 read-only라 rmtree가 PermissionError로 죽는다.
    실패한 파일에 쓰기 권한을 주고 재시도한다."""
    def _fix(func, p, _exc):
        try:
            os.chmod(p, 0o666)
        except OSError:
            pass
        func(p)
    shutil.rmtree(path, onerror=_fix)


def _apply_unblock_seed(repo):
    """UnblockCase.seed()의 레시피를 모듈 함수로 뺀 것(내용 동일)."""
    def w(rel, text):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    w('.agents/skills/INDEX.md', '.agents/skills/referenced/SKILL.md\n')
    w('.agents/skills/referenced/SKILL.md', 'skill\n')
    for i in range(25):
        w(f'delete/f{i}.txt', 'old\n')
    for i in range(20):
        w(f'foreign/m{i}.txt', 'old\n')
    git(repo, 'add', '.agents', 'delete', 'foreign')
    git(repo, 'commit', '-m', 'seed')
    for i in range(20):
        w(f'foreign/m{i}.txt', 'new\n')
        w(f'foreign/a{i}.txt', 'added\n')
    for p in (repo / 'delete').iterdir():
        p.unlink()
    (repo / '.agents/skills/referenced/SKILL.md').unlink()
    for name in ('$null', 'x.md.bak-20261004-dotcard', 'guard.txt'):
        w(name, 'synthetic\n')
    git(repo, 'add', 'foreign', 'delete', '.agents', '$null',
        'x.md.bak-20261004-dotcard', 'guard.txt')
    w('mine.txt', 'mine\n')


def _seeded_tpl():
    """[WHY 2026-10-26] UnblockCase 4개 테스트가 같은 seed 레시피(파일 ~90개
    + add/commit 스폰)를 매번 재생한다. 공유 seeded 템플릿을 1회 만들어
    copytree로 재사용한다(816a2f97 공유 repo 패턴과 동일)."""
    if "seeded" not in _TPL:
        seeded = _TPL["tmp"] / "seeded-repo"
        shutil.copytree(_shared_tpl()["repo"], seeded)
        _apply_unblock_seed(seeded)
        _TPL["seeded"] = seeded
    return _TPL["seeded"]


def _drop_batches(tmp):
    base = str(Path(tmp).resolve())
    for key, proc in list(_BATCH_PROCS.items()):
        if key.startswith(base):
            try:
                proc.kill()
            except OSError:
                pass
            _BATCH_PROCS.pop(key, None)
    for key in list(_REPO_MEMO):
        if isinstance(key[0], str) and key[0].startswith(base):
            _REPO_MEMO.pop(key, None)
    for key in list(_GUARD_MEMO):
        if key.startswith(base):
            _GUARD_MEMO.pop(key, None)


def _kill_all_batches():
    for proc in _BATCH_PROCS.values():
        try:
            proc.kill()
        except OSError:
            pass


atexit.register(_kill_all_batches)


def _copy_repo(src, dst):
    """[WHY 2026-10-26] .git/objects는 content-addressed write-once라 템플릿
    inode가 절대 안 바뀐다 -> hardlink로 즉시 복제. logs/HEAD·COMMIT_EDITMSG
    처럼 git이 in-place로 append/rewrite하는 파일이 있어 objects만 링크하고
    나머지 .git 파일·worktree는 실복사한다."""
    dst.mkdir()
    shutil.copytree(src / ".git", dst / ".git",
                    ignore=shutil.ignore_patterns("objects"))
    try:
        shutil.copytree(src / ".git" / "objects", dst / ".git" / "objects",
                        copy_function=os.link)
    except OSError:
        _rmtree_rw(dst / ".git" / "objects")
        shutil.copytree(src / ".git" / "objects", dst / ".git" / "objects")
    for item in src.iterdir():
        if item.name == ".git":
            continue
        if item.is_dir():
            shutil.copytree(item, dst / item.name)
        else:
            shutil.copy2(item, dst / item.name)


def _copy_repo_template(case, prefix):
    """공유 템플릿 repo를 새 tmp dir로 copytree하고 tmp/repo/g/out을 채운다.
    테스트마다 in-proc staged guard를 켠다(테스트 안의 mock.patch.object가
    git_ship.run_staged_guard를 다시 patch하면 그쪽이 우선한다)."""
    case.tmp = Path(tempfile.mkdtemp(prefix=prefix))
    _copy_repo(_shared_tpl()["repo"], case.tmp / "repo")
    case.repo = case.tmp / "repo"
    case.g = git_ship.Git(str(case.repo), GIT)
    case.out = []
    guard_patch = mock.patch.object(
        git_ship, "run_staged_guard", _inproc_staged_guard)
    guard_patch.start()
    case.addCleanup(guard_patch.stop)
    batch_patch = mock.patch.object(git_staged_guard, "git", _guard_git)
    batch_patch.start()
    case.addCleanup(batch_patch.stop)
    run_patch = mock.patch.object(git_ship.Git, "run", _git_run_memo)
    run_patch.start()
    case.addCleanup(run_patch.stop)
    case.addCleanup(_drop_batches, case.tmp)


class EasyCase(unittest.TestCase):
    def setUp(self):
        _copy_repo_template(self, "gitship-easy-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers ---------------------------------------------------------
    def w(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        _drop_memo(self.repo)
        return p

    def head_count(self):
        return int(git(self.repo, "rev-list", "--count", "HEAD").stdout.strip())

    def staged(self):
        return [p for p in git(
            self.repo, "diff", "--cached", "--name-only").stdout.splitlines()
            if p]

    def joined(self):
        return "\n".join(self.out)

    # (1) 기본 선택에서 lease/junk/.pyc/실행산출물이 빠진다
    def test_default_excludes_lease_junk_pyc(self):
        self.w("keep.txt", "k\n")
        self.w("leased.txt", "l\n")
        self.w("x.pyc", "pyc\n")
        self.w("var/run.log", "log\n")
        self.w("data/agent-handoff/t.txt", "t\n")
        entries = ge.collect_changes(self.g)
        with mock.patch.object(
                ge, "load_active_lease_paths",
                lambda root, timeout=20: ({"leased.txt"}, "ok", 1)):
            cand, excl = ge.classify_changes(
                self.g, self.repo, entries, {"leased.txt"})
        self.assertEqual([e["path"] for e in cand], ["keep.txt"])
        reasons = {e["path"]: why for e, why in excl}
        self.assertIn("lease", reasons["leased.txt"])
        self.assertIn("junk", reasons["x.pyc"])
        self.assertIn("실행 산출물", reasons["var/run.log"])
        self.assertIn("실행 산출물", reasons["data/agent-handoff/t.txt"])

    # (2) 번호/범위 선택 해석
    def test_parse_selection(self):
        self.assertEqual(ge.parse_selection("1 3 5-9", 9),
                         {1, 3, 5, 6, 7, 8, 9})
        self.assertEqual(ge.parse_selection("  ", 3), {1, 2, 3})
        self.assertEqual(ge.parse_selection("q", 3), "cancel")
        self.assertEqual(ge.parse_selection("3-1", 3), {1, 2, 3})
        with self.assertRaises(ValueError):
            ge.parse_selection("99", 3)
        with self.assertRaises(ValueError):
            ge.parse_selection("abc", 3)

    # (3) 미리보기 단계까지는 커밋 0
    def test_cancel_before_stage_commits_nothing(self):
        self.w('a.txt','a\n')
        rc=ge.commit_flow(self.g,self.repo,input_fn=scripted('q'),out=self.out.append)
        self.assertEqual(rc,0);self.assertEqual(self.head_count(),1)
        self.assertEqual(self.staged(),[])

    def test_commit_y_creates_commit(self):
        self.w("a.txt", "a\n")
        res = ge.commit_flow(
            self.g, str(self.repo), input_fn=scripted("", "fix a", "y"),
            out=self.out.append)
        self.assertIsInstance(res, dict)
        self.assertEqual(self.head_count(), 2)
        self.assertIn("커밋했어요", self.joined())
        self.assertEqual(self.staged(), [])

    # (5) 비밀값 파일이 stage되면 커밋 거부, 출력에 값 없음
    def test_secret_held_and_value_hidden(self):
        secret='sk-'+'Qm7vX2pL9wK4tR8zN5bH3jF6'
        self.w('secret.txt',f'key = "{secret}"\n')
        res=ge.commit_flow(self.g,self.repo,input_fn=scripted(''),out=self.out.append)
        self.assertIsInstance(res,dict);self.assertEqual(self.head_count(),1)
        self.assertIn('secret.txt',res['holds']);self.assertNotIn(secret,self.joined())
        self.assertIn('openai',self.joined())

    def test_lock_wait_keeps_lock(self):
        lock = self.repo / ".git" / "index.lock"
        lock.write_text("", encoding="ascii")
        ok = ge.wait_for_lock(self.g, out=self.out.append,
                              sleep=lambda s: None, wait_s=0, retries=3)
        self.assertFalse(ok)
        self.assertTrue(lock.is_file())

    # (7) 비대화형 실행이면 exit 2, 입력을 기다리지 않음
    def test_noninteractive_exits_2_fast(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-B", str(EASY), "--root", str(self.repo)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10, env=env)
        self.assertEqual(proc.returncode, 2)

    # (8) 원래 stage돼 있던 남의 파일은 기본으로 커밋에 안 들어가고 그대로
    def test_foreign_staged_untouched(self):
        self.w('other.txt','other\n');git(self.repo,'add','other.txt')
        self.w('mine.txt','mine\n')
        before=git(self.repo,'ls-files','-s','other.txt').stdout
        res=ge.commit_flow(self.g,self.repo,input_fn=scripted('m'),out=self.out.append)
        self.assertIsInstance(res,dict);self.assertEqual(self.head_count(),2)
        self.assertEqual(self.staged(),['other.txt'])
        self.assertEqual(git(self.repo,'ls-files','-s','other.txt').stdout,before)
        self.assertIn('원래 올라가 있던 파일',self.joined())

    def test_push_refused_on_main(self):
        calls = []
        rc = ge.push_flow(self.g, input_fn=scripted("y"), out=self.out.append,
                          push_fn=lambda: calls.append(1),
                          verify_fn=lambda: calls.append(2))
        self.assertEqual(rc, git_ship.EXIT_POLICY)
        self.assertEqual(calls, [])
        self.assertIn("올리기를 하지 않아요", self.joined())

    # (10) Git-Ship.bat 인수 경로의 실행 명령줄이 수정 전과 같음
    def test_bat_arg_path_unchanged(self):
        text = BAT.read_text(encoding="utf-8")
        self.assertIn('py -3 -B "%PROJECT_ROOT%\\scripts\\git_ship.py" %*', text)
        self.assertIn('python -B "%PROJECT_ROOT%\\scripts\\git_ship.py" %*', text)
        self.assertIn('if "%~1"=="" goto easy', text)
        self.assertIn('call "%~dp0Git-Ship-Easy.bat" %*', text)

    # (11) $null/.lnk 같은 쓰레기는 후보가 아니라 제외 목록으로
    def test_junk_excluded_from_candidates(self):
        for name in ("$null", "x.lnk", "x.url", "Thumbs.db", "desktop.ini"):
            self.w(name, "junk\n")
        self.w("keep.txt", "k\n")
        entries = ge.collect_changes(self.g)
        cand, excl = ge.classify_changes(self.g, self.repo, entries, set())
        self.assertEqual([e["path"] for e in cand], ["keep.txt"])
        excluded = {e["path"]: why for e, why in excl}
        for name in ("$null", "x.lnk", "x.url", "Thumbs.db", "desktop.ini"):
            self.assertIn(name, excluded, name)
            self.assertIn("junk", excluded[name])

    # (12) 훅 검사가 막으면 미리보기 단계에서 한국어로 경로+규칙, 커밋 없음
    def test_hook_blocked_path_held_and_explained_in_korean(self):
        fake='sk-'+'FAKEKEY1234567890abcd'
        self.w('scripts/test_f.py',f'KEY = "{fake}"\n')
        res=ge.commit_flow(self.g,self.repo,input_fn=scripted(''),out=self.out.append)
        self.assertIsInstance(res,dict);self.assertEqual(self.head_count(),1)
        self.assertIn('scripts/test_f.py',res['holds'])
        self.assertIn('provider-key',self.joined());self.assertNotIn(fake,self.joined())

    def test_holding_selected_paths_preserves_foreign_stage(self):
        fake='sk-'+'FAKEKEY1234567890abcd'
        self.w('other.txt','other\n');git(self.repo,'add','other.txt')
        self.w('scripts/test_f.py',f'KEY = "{fake}"\n')
        res=ge.commit_flow(self.g,self.repo,input_fn=scripted('m'),out=self.out.append)
        self.assertIsInstance(res,dict);self.assertEqual(self.staged(),['other.txt'])
        self.assertTrue((self.repo/'scripts/test_f.py').is_file())
        self.assertIn('인덱스에서만',self.joined())

    def test_cancel_keeps_existing_stage(self):
        self.w('other.txt','safe\n');git(self.repo,'add','other.txt')
        rc=ge.commit_flow(self.g,self.repo,input_fn=scripted('q'),out=self.out.append)
        self.assertEqual(rc,0);self.assertEqual(self.staged(),['other.txt'])

    def test_enter_all_over_30_has_one_selection(self):
        for i in range(35):self.w(f'f{i:02d}.txt','x\n')
        prompts=[]
        def answer(prompt):prompts.append(prompt);return ''
        res=ge.commit_flow(self.g,self.repo,input_fn=answer,out=self.out.append)
        self.assertIsInstance(res,dict);self.assertEqual(len(prompts),1)
        self.assertEqual(self.staged(),[]);self.assertEqual(self.head_count(),2)
        self.assertLessEqual(sum('. [' in x for x in self.out),30)

    def test_enter_all_under_30_no_confirm(self):
        for i in range(3):self.w(f's{i}.txt','x\n')
        res=ge.commit_flow(self.g,self.repo,input_fn=scripted(''),out=self.out.append)
        self.assertIsInstance(res,dict);self.assertEqual(self.staged(),[])
        self.assertNotIn('정말 전부',self.joined())

    def test_unstage_flow_clears_stage_only(self):
        self.w("a.txt", "a\n")
        self.w("b.txt", "b\n")
        git(self.repo, "add", "a.txt", "b.txt")
        rc = ge.unstage_flow(self.g, input_fn=scripted("n"),
                             out=self.out.append)
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.staged()), 2)
        rc = ge.unstage_flow(self.g, input_fn=scripted("y"),
                             out=self.out.append)
        self.assertEqual(rc, 0)
        self.assertEqual(self.staged(), [])
        self.assertTrue((self.repo / "a.txt").exists())
        self.assertTrue((self.repo / "b.txt").exists())

    # -- WP1: 대기 중 주기적 진행 알림 ------------------------------------

    def _lock_path(self):
        # [WHY 2026-10-26] rev-parse 스폰 절약: sandbox repo는 항상
        # <repo>/.git 구조(비 bare·비 worktree)라 직접 잡는다.
        return self.repo / ".git" / "index.lock"

    # (18) lock 대기 중 침묵하지 않고 경과 알림이 나온다
    def test_wait_for_lock_progress(self):
        lock = self._lock_path()
        lock.write_text("held", encoding="ascii")
        ok = ge.wait_for_lock(self.g, out=self.out.append,
                              sleep=lambda s: None, wait_s=3, retries=3,
                              notify_interval_s=6)
        self.assertFalse(ok)
        self.assertTrue(lock.is_file())
        j = self.joined()
        self.assertIn("기다려요", j)
        self.assertIn("[대기 중 6초 경과]", j)
        self.assertIn("index.lock", j)

    # (19) 대기 도중 lock이 풀리면 True로 돌아간다
    def test_wait_for_lock_release_continues(self):
        lock = self._lock_path()
        lock.write_text("held", encoding="ascii")
        calls = {"n": 0}

        def fake_sleep(s):
            calls["n"] += 1
            if calls["n"] >= 2:
                lock.unlink()

        ok = ge.wait_for_lock(self.g, out=self.out.append,
                              sleep=fake_sleep, wait_s=3, retries=5,
                              notify_interval_s=3)
        self.assertTrue(ok)
        self.assertFalse(lock.is_file())
        self.assertIn("기다려요", self.joined())

    # -- WP2: Wait & Ship (commit/push가 lock 해제를 기다렸다 진행) --------

    def _wait_unlock_spy(self, lock, calls):
        """wait_for_lock을 감싸 실제 대기 경로를 타면서 첫 sleep 때 lock 해제."""
        orig = ge.wait_for_lock

        def wrapped(g, out=print, **kw):
            calls.append(1)

            def drop(_s):
                lock.unlink(missing_ok=True)

            return orig(g, out=out, sleep=drop, wait_s=0.01, retries=30, **kw)
        return wrapped

    # (20) 커밋 실행 직전 lock을 기다렸다가 풀리면 커밋이 완료된다
    def test_commit_waits_then_commits_after_unlock(self):
        self.w("a.txt", "a\n")
        git(self.repo, "add", "a.txt")  # 미리 stage -> 선택 없이 진행
        lock = self._lock_path()
        lock.write_text("held", encoding="ascii")
        calls = []
        with mock.patch.object(ge, "wait_for_lock",
                               self._wait_unlock_spy(lock, calls)):
            res = ge.commit_flow(
                self.g, str(self.repo),
                input_fn=scripted(""), out=self.out.append)
        self.assertIsInstance(res, dict)
        self.assertEqual(self.head_count(), 2)
        self.assertGreaterEqual(len(calls), 1)
        self.assertIn("기다려요", self.joined())
        self.assertIn("커밋했어요", self.joined())

    # (21) push 직전 lock을 기다렸다가 풀리면 실제 push_fn까지 도달한다
    def test_push_waits_then_pushes_after_unlock(self):
        origin = self.tmp / "origin.git"
        origin.mkdir()
        git(origin, "init", "--bare", "-b", "main")
        git(self.repo, "remote", "add", "origin", str(origin))
        git(self.repo, "checkout", "-b", "ship/wait")
        lock = self._lock_path()
        lock.write_text("held", encoding="ascii")
        waits = []
        calls = []
        with mock.patch.object(ge, "wait_for_lock",
                               self._wait_unlock_spy(lock, waits)):
            rc = ge.push_flow(
                self.g, input_fn=scripted("y"), out=self.out.append,
                push_fn=lambda: calls.append("push") or
                {"push": {"pushed": False}},
                verify_fn=lambda: {"ok": True, "branch": "ship/wait",
                                   "head": "0" * 40, "remoteSha": "0" * 40,
                                   "remoteReachable": True})
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["push"])
        self.assertGreaterEqual(len(waits), 1)
        self.assertIn("기다려요", self.joined())

    # (22) lock이 안 풀리면 push_fn을 호출하지 않고 EXIT_LOCK으로 중단
    def test_push_stuck_lock_never_calls_push(self):
        git(self.repo, "checkout", "-b", "ship/stuck")
        lock = self._lock_path()
        lock.write_text("held", encoding="ascii")
        calls = []
        with mock.patch.object(ge, "EASY_LOCK_WAIT_S", 0.01), \
                mock.patch.object(ge, "EASY_LOCK_RETRIES", 2):
            rc = ge.push_flow(
                self.g, input_fn=scripted("y"), out=self.out.append,
                push_fn=lambda: calls.append("push") or {},
                verify_fn=lambda: {"ok": True})
        self.assertEqual(rc, git_ship.EXIT_LOCK)
        self.assertEqual(calls, [])
        self.assertTrue(lock.is_file())

    # -- WP3: 고아 index.lock 감지 + 승인 해제 ------------------------------

    # (23) 오래된 lock + git 프로세스 없음 -> orphan 판정, git 살아있으면 아님
    def test_check_stale_lock_orphan(self):
        lock = self._lock_path()
        lock.write_text("held", encoding="ascii")
        old = time.time() - 120
        os.utime(lock, (old, old))
        info = ge.check_stale_lock(self.g, threshold_s=90,
                                   proc_check=lambda: False)
        self.assertTrue(info["present"])
        self.assertTrue(info["isStale"])
        self.assertFalse(info["gitProcessRunning"])
        self.assertTrue(info["isOrphan"])
        info2 = ge.check_stale_lock(self.g, threshold_s=90,
                                    proc_check=lambda: True)
        self.assertFalse(info2["isOrphan"])
        # 기준 시간 미만이면 stale 아님
        fresh = self._lock_path()
        os.utime(fresh, (time.time(), time.time()))
        info3 = ge.check_stale_lock(self.g, threshold_s=90,
                                    proc_check=lambda: False)
        self.assertFalse(info3["isStale"])

    # (24) 고아 lock에서 y -> 삭제 후 계속(True); n -> lock 유지 + 중단(False)
    def test_orphan_lock_break_on_yes_and_decline(self):
        lock = self._lock_path()
        lock.write_text("held", encoding="ascii")
        old = time.time() - 120
        os.utime(lock, (old, old))
        ok = ge.wait_for_lock(
            self.g, out=self.out.append, sleep=lambda s: None,
            wait_s=0, retries=3, stale_threshold_s=90,
            proc_check=lambda: False, input_fn=scripted("n"))
        self.assertFalse(ok)
        self.assertTrue(lock.is_file())
        self.assertIn("유지", self.joined())
        self.out.clear()
        ok = ge.wait_for_lock(
            self.g, out=self.out.append, sleep=lambda s: None,
            wait_s=0, retries=3, stale_threshold_s=90,
            proc_check=lambda: False, input_fn=scripted("y"))
        self.assertTrue(ok)
        self.assertFalse(lock.is_file())
        self.assertIn("고아 락을 해제했습니다", self.joined())

    # (25) input_fn이 없으면(비대화) 고아 lock도 절대 지우지 않는다
    def test_orphan_lock_never_deleted_without_input(self):
        lock = self._lock_path()
        lock.write_text("held", encoding="ascii")
        old = time.time() - 120
        os.utime(lock, (old, old))
        ok = ge.wait_for_lock(
            self.g, out=self.out.append, sleep=lambda s: None,
            wait_s=0, retries=2, stale_threshold_s=90,
            proc_check=lambda: False, input_fn=None)
        self.assertFalse(ok)
        self.assertTrue(lock.is_file())

    # -- WP4: 커밋 대상 합산 안내 -------------------------------------------

    # (26) 신규 N개 + 기존 staged M개 = 총 X개 커밋 대상 안내
    def test_commit_count_includes_new_and_existing(self):
        self.w('old.txt','o\n');git(self.repo,'add','old.txt')
        self.w('new1.txt','n\n');self.w('new2.txt','n\n')
        res=ge.commit_flow(self.g,self.repo,input_fn=scripted(''),out=self.out.append)
        self.assertIsInstance(res,dict);self.assertEqual(res['shipped'],3)
        self.assertEqual(res['remainingStaged'],0)

    # (27) 자동 보류 목록은 사유별로 묶고 전체는 파일에 남긴다
    def test_hold_lines_groups_by_reason_and_writes_full_list(self):
        holds = {f"uploads/chat/{i}.md": ["대량 삭제"] for i in range(5)}
        holds[".env.example"] = ["비밀값 검사: sensitive-assignment"]
        ge._hold_lines(holds, self.out.append, root=self.repo)
        text = self.joined()
        self.assertIn("[5개] 대량 삭제", text)
        self.assertIn("uploads/chat/0.md", text)
        self.assertIn("... 외 2개", text)
        self.assertIn("[1개] 비밀값 검사: sensitive-assignment", text)
        dump = self.repo / "var/git-ship/last-holds.txt"
        self.assertTrue(dump.is_file())
        body = dump.read_text(encoding="utf-8").splitlines()
        self.assertEqual(6, len([l for l in body if l.strip()]))
        self.assertTrue(any(".env.example" in l for l in body))

    def test_plan_only_leaves_no_lease_trace_or_hold_dump(self):
        lease_script = self.repo / "scripts/agent_scope_lease.py"
        lease_script.parent.mkdir()
        shutil.copyfile(SCRIPTS / lease_script.name, lease_script)
        held = self.w("held.txt", "staged and then removed\n")
        git(self.repo, "add", held.name)
        held.unlink()
        _drop_memo(self.repo)

        with mock.patch.dict(os.environ, {"AWX_LEASE_NO_TRACE": "0"}):
            self.assertEqual(0, ge.plan_only(self.repo, GIT, self.out.append))
        self.assertIn("    held.txt", self.out)
        self.assertIn("활성 lease: 0건", self.joined())
        self.assertEqual([], [path for path in ("var/agent-leases", ge.HOLDS_DUMP)
                              if (self.repo / path).exists()])

    def test_lease_read_only_commands_can_skip_trace(self):
        for action, args in (("who", []), ("check", ["--path", "README.md"])):
            for env_flag in (False, True):
                with self.subTest(action=action, env_flag=env_flag):
                    env = {**os.environ, "AWX_LEASE_NO_TRACE": str(int(env_flag))}
                    flags = [] if env_flag else ["--no-trace"]
                    proc = subprocess.run(
                        [sys.executable, "-B", str(SCRIPTS / "agent_scope_lease.py"),
                         "--root", str(self.repo), action, "--no-cache", *flags, *args],
                        env=env, capture_output=True, text=True, encoding="utf-8",
                        timeout=20)
                    self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
                    self.assertEqual(action, json.loads(proc.stdout)["action"])
                    self.assertFalse((self.repo / "var/agent-leases").exists())


class AutoShipCase(unittest.TestCase):
    """T1~T10: 빈 Enter = 자동 올리기(auto_ship_flow) fixture 검증.

    전부 temp dir의 git init + bare 로컬 원격에서만 돌린다. 실제 저장소/
    네트워크는 절대 건드리지 않는다."""

    def setUp(self):
        _copy_repo_template(self, "gitship-auto-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers ---------------------------------------------------------
    def w(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        _drop_memo(self.repo)
        return p

    def joined(self):
        return "\n".join(self.out)

    def head_count(self):
        return int(git(self.repo, "rev-list", "--count", "HEAD").stdout.strip())

    def staged(self):
        return [p for p in git(
            self.repo, "diff", "--cached", "--name-only").stdout.splitlines()
            if p]

    def make_origin(self):
        # [WHY 2026-10-25] 테스트마다 git init --bare를 새로 하지 않고 공유
        # bare 템플릿 copytree (816a2f97 ShipCase와 같은 레시피)
        origin = self.tmp / "origin.git"
        shutil.copytree(_shared_tpl()["origin"], origin)
        git(self.repo, "remote", "add", "origin", str(origin))
        return origin

    def ahead_behind(self):
        out = git(self.repo, "rev-list", "--left-right", "--count",
                  "@{u}...HEAD").stdout.split()
        return int(out[0]), int(out[1])

    def write_manifest(self, skill, files):
        """files: {rel: text}. 매니페스트 + data/agent-archive 사본을 만든다."""
        entries = {}
        for rel, text in files.items():
            arc = self.repo / "data" / "agent-archive" / "skills" / skill / rel
            arc.parent.mkdir(parents=True, exist_ok=True)
            arc.write_text(text, encoding="utf-8")
            entries[rel] = hashlib.sha256(text.encode("utf-8")).hexdigest()
        man = self.repo / "data" / "agent-handoff" / "t" / \
            "moved-skills-manifest.json"
        man.parent.mkdir(parents=True, exist_ok=True)
        man.write_text(json.dumps({skill: {"files": entries}}),
                       encoding="utf-8")
        _drop_memo(self.repo)

    # T1: Enter -> 커밋 1개 + push -> 앞 0 / 뒤 0
    def test_t1_enter_commits_pushes_and_verifies(self):
        self.make_origin()
        git(self.repo, "checkout", "-b", "ship/t1")
        self.w("a.txt", "a\n")
        rc = ge.auto_ship_flow(self.g, str(self.repo),
                               input_fn=scripted(), out=self.out.append)
        self.assertEqual(rc, 0)
        self.assertEqual(self.head_count(), 2)
        self.assertEqual(self.ahead_behind(), (0, 0))
        j = self.joined()
        self.assertIn("커밋했어요", j)
        self.assertIn("올렸어요", j)
        last = self.repo / "var" / "git-ship-easy" / "last-ship.json"
        rec = json.loads(last.read_text(encoding="utf-8"))
        self.assertTrue(rec["pushed"])
        self.assertTrue(rec["verified"])

    # T2: 매니페스트 없는 대량 삭제(25개) -> HOLD, 나머지만 커밋·push
    def test_t2_unexplained_bulk_delete_is_held(self):
        self.make_origin()
        git(self.repo, "checkout", "-b", "ship/t2")
        self.w(".gitignore", "data/\n")
        for i in range(25):
            self.w(f"uploads/chat/f{i:02d}.md", f"doc{i}\n")
        self.w("keep.txt", "k\n")
        git(self.repo, "add", ".gitignore", "uploads", "keep.txt")
        git(self.repo, "commit", "-m", "seed")
        for i in range(25):
            (self.repo / "uploads" / "chat" / f"f{i:02d}.md").unlink()
        self.w("new.txt", "n\n")
        rc = ge.auto_ship_flow(self.g, str(self.repo),
                               input_fn=scripted(), out=self.out.append)
        self.assertEqual(rc, 0)
        j = self.joined()
        self.assertIn("자동 보류 25개", j)
        self.assertIn("대량 삭제", j)
        show = git(self.repo, "show", "--name-status",
                   "--pretty=format:", "HEAD").stdout
        self.assertIn("new.txt", show)
        self.assertNotIn("uploads/chat/", show)   # 삭제는 커밋에 안 들어감
        git(self.repo, "cat-file", "-e", "HEAD:uploads/chat/f00.md")

    # T3: 매니페스트로 설명되는 삭제 -> 커밋에 포함
    def test_t3_manifest_explained_delete_is_committed(self):
        self.make_origin()
        git(self.repo, "checkout", "-b", "ship/t3")
        self.w(".gitignore", "data/\n")
        self.w(".agents/skills/foo-skill/SKILL.md", "skill body\n")
        git(self.repo, "add", ".gitignore", ".agents")
        git(self.repo, "commit", "-m", "seed")
        (self.repo / ".agents" / "skills" / "foo-skill" /
         "SKILL.md").unlink()
        self.write_manifest("foo-skill", {"SKILL.md": "skill body\n"})
        rc = ge.auto_ship_flow(self.g, str(self.repo),
                               input_fn=scripted(), out=self.out.append)
        self.assertEqual(rc, 0)
        show = git(self.repo, "show", "--name-status",
                   "--pretty=format:", "HEAD").stdout
        self.assertIn("D", show)
        self.assertIn(".agents/skills/foo-skill/SKILL.md", show)
        self.assertNotIn("자동 보류", self.joined())

    # T4: [AD] -> 인덱스에서만 빠지고 디스크·다른 stage 그대로
    def test_t4_ad_unstaged_only(self):
        self.make_origin()
        git(self.repo, "checkout", "-b", "ship/t4")
        self.w("ghost.txt", "g\n")
        git(self.repo, "add", "ghost.txt")
        (self.repo / "ghost.txt").unlink()          # AD 상태
        self.w("keep.txt", "k\n")
        git(self.repo, "add", "keep.txt")
        rc = ge.auto_ship_flow(self.g, str(self.repo),
                               input_fn=scripted(), out=self.out.append)
        self.assertEqual(rc, 0)
        j = self.joined()
        self.assertIn("AD", j)
        self.assertIn("인덱스에서만 뺐어요", j)
        ls = git(self.repo, "ls-files", "ghost.txt").stdout.strip()
        self.assertEqual(ls, "")                     # 인덱스에서 제거됨
        self.assertFalse((self.repo / "ghost.txt").exists())  # 디스크 그대로
        show = git(self.repo, "show", "--name-status",
                   "--pretty=format:", "HEAD").stdout
        self.assertIn("keep.txt", show)              # 다른 stage는 커밋됨
        self.assertNotIn("ghost.txt", show)

    # T5: main 브랜치 -> push 거부, 커밋은 로컬 유지
    def test_t5_main_branch_commit_kept_no_push(self):
        self.make_origin()
        calls = []
        self.w("a.txt", "a\n")
        rc = ge.auto_ship_flow(
            self.g, str(self.repo), input_fn=scripted(), out=self.out.append,
            push_fn=lambda: calls.append(1) or {"push": {"pushed": True}},
            verify_fn=lambda: {"ok": True})
        self.assertEqual(rc, git_ship.EXIT_POLICY)
        self.assertEqual(self.head_count(), 2)       # 커밋은 남음
        self.assertEqual(calls, [])                  # push는 안 부름
        self.assertIn("올리기를 하지 않아요", self.joined())

    # T6: 비밀 문자열 stage -> 커밋·push 안 됨, 값 출력 없음
    def test_t6_staged_secret_held_without_blocking_safe_push(self):
        self.make_origin()
        git(self.repo, "checkout", "-b", "ship/t6")
        secret = "sk-" + "Qm7vX2pL9wK4tR8zN5bH3jF6"
        self.w("secret.txt", f'key = "{secret}"\n')
        git(self.repo, "add", "secret.txt")
        calls = []
        rc = ge.auto_ship_flow(
            self.g, str(self.repo), input_fn=scripted(), out=self.out.append,
            push_fn=lambda: calls.append(1) or {"push": {"pushed": True}},
            verify_fn=lambda: {"ok": True,"branch":"ship/t6","head":"a"*40})
        self.assertEqual(rc, 0)
        self.assertEqual(self.head_count(), 1)
        self.assertEqual(calls, [1])
        self.assertNotIn(secret, self.joined())
        self.assertEqual(self.staged(),[])
        self.assertTrue((self.repo/"secret.txt").is_file())

    # T7: 원격이 앞섬 -> push 안 하고 안내, 커밋은 로컬 유지
    def test_t7_remote_ahead_skips_push(self):
        origin = self.make_origin()
        git(self.repo, "checkout", "-b", "ship/t7")
        git(self.repo, "push", "-u", "origin", "ship/t7")
        other = self.tmp / "other"
        git(self.tmp, "clone", str(origin), str(other))
        git(other, "config", "user.email", "o@example.invalid")
        git(other, "config", "user.name", "other")
        git(other, "checkout", "ship/t7")
        (other / "remote.txt").write_text("r\n", encoding="utf-8")
        git(other, "add", "remote.txt")
        git(other, "commit", "-m", "remote ahead")
        git(other, "push", "origin", "ship/t7")
        git(self.repo, "fetch", "origin", "ship/t7")  # upstream 최신화
        self.w("mine.txt", "m\n")
        calls = []
        rc = ge.auto_ship_flow(
            self.g, str(self.repo), input_fn=scripted(), out=self.out.append,
            push_fn=lambda: calls.append(1) or {"push": {"pushed": True}},
            verify_fn=lambda: {"ok": True})
        self.assertEqual(rc, git_ship.EXIT_VERIFY)
        self.assertEqual(self.head_count(), 2)       # 내 커밋은 남음
        self.assertEqual(calls, [])
        self.assertIn("앞서 있어요", self.joined())

    # T8: 커밋만 있고 바뀐 것 없음 -> push만 다시
    def test_t8_ahead_only_pushes_again(self):
        self.make_origin()
        git(self.repo, "checkout", "-b", "ship/t8")
        git(self.repo, "push", "-u", "origin", "ship/t8")
        self.w("a.txt", "a\n")
        git(self.repo, "add", "a.txt")
        git(self.repo, "commit", "-m", "pending")
        rc = ge.auto_ship_flow(self.g, str(self.repo),
                               input_fn=scripted(), out=self.out.append)
        self.assertEqual(rc, 0)
        self.assertEqual(self.head_count(), 2)       # 새 커밋 없음
        self.assertEqual(self.ahead_behind(), (0, 0))
        j = self.joined()
        self.assertIn("커밋할 변경이 없어요", j)
        self.assertIn("올렸어요", j)

    # T9: 콘솔 아닌 stdin -> exit 2
    def test_t9_nonconsole_stdin_exits_2(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-B", str(EASY), "--root", str(self.repo)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10, env=env)
        self.assertEqual(proc.returncode, 2)

    # T10: 빈 Enter는 자동 올리기, 0/q는 끝내기
    def test_t10_enter_is_autoship_zero_quits(self):
        calls = []
        with mock.patch.object(ge, "auto_ship_flow",
                               lambda *a, **k: calls.append("auto") or 0):
            ge.run_menu_action(self.g, str(self.repo), "",
                               input_fn=scripted(), out=self.out.append)
        self.assertEqual(calls, ["auto"])
        for ans in ("0", "q"):
            self.assertEqual(
                ge.run_menu_action(self.g, str(self.repo), ans,
                                   input_fn=scripted(),
                                   out=self.out.append), "quit")



class UnblockCase(unittest.TestCase):
    # [WHY 2026-10-25] AutoShipCase.setUp을 그대로 쓴다(템플릿은 공유 _TPL)
    setUp = AutoShipCase.setUp
    tearDown = AutoShipCase.tearDown
    w = AutoShipCase.w
    staged = AutoShipCase.staged
    head_count = AutoShipCase.head_count
    make_origin = AutoShipCase.make_origin
    joined = AutoShipCase.joined
    write_manifest = AutoShipCase.write_manifest

    def seed(self):
        # [WHY 2026-10-26] 동일 레시피 재생 대신 공유 seeded 템플릿 복제.
        _rmtree_rw(self.repo)
        _copy_repo(_seeded_tpl(), self.repo)
        _drop_memo(self.repo)

    def test_u1_menu_single_question_bounded_foreign_summary(self):
        self.seed(); prompts=[]
        def answer(prompt):
            prompts.append(prompt); return ''
        res=ge.commit_flow(self.g, self.repo, input_fn=answer, out=self.out.append)
        self.assertIsInstance(res, dict)
        self.assertEqual(len(prompts),1)
        self.assertLessEqual(sum('foreign/' in line for line in self.out),30)
        self.assertTrue((self.repo/'var/git-ship-easy/staged-foreign.txt').is_file())
        self.assertEqual(git(self.repo,'show','HEAD:mine.txt').stdout,'mine\n')

    def test_u2_mine_only_preserves_foreign_blobs(self):
        self.seed()
        before=git(self.repo,'diff','--cached','--raw','-z').stdout
        res=ge.commit_flow(self.g,self.repo,input_fn=scripted('m'),out=self.out.append)
        self.assertIsInstance(res,dict)
        self.assertEqual(git(self.repo,'diff','--cached','--raw','-z').stdout,before)
        self.assertEqual(git(self.repo,'show','--pretty=format:','--name-only','HEAD').stdout.strip(),'mine.txt')

    def test_u3_auto_holds_junk_guard_and_deletes_but_ships_clean(self):
        self.seed(); self.make_origin(); git(self.repo,'checkout','-b','ship/unblock')
        def guard(root,exe):
            rows=git_ship.staged_name_status(self.g)
            findings=[{'pathHash':hashlib.sha256(p.encode()).hexdigest(),'rule':'fixture-guard'}
                      for st,p in rows if p=='guard.txt']
            return {'ok':not findings,'findings':findings}
        with mock.patch.object(git_ship,'run_staged_guard',side_effect=guard):
            rc=ge.auto_ship_flow(self.g,self.repo,out=self.out.append)
        self.assertEqual(rc,0)
        record=json.loads((self.repo/ge.LAST_SHIP_JSON).read_text(encoding='utf-8'))
        self.assertEqual(len(record['holds']),29)
        self.assertEqual(len(record['unstaged']),29)
        self.assertTrue(record['pushed'])
        for p in ('$null','x.md.bak-20261004-dotcard','guard.txt'):
            self.assertTrue((self.repo/p).is_file())
            self.assertNotIn(p,self.staged())
        self.assertEqual(git(self.repo,'show','HEAD:mine.txt').stdout,'mine\n')

    def test_auto_all_added_files_held_reports_zero_shipped(self):
        self.w('held.txt', 'safe\n')
        finding = {'pathHash': hashlib.sha256(b'held.txt').hexdigest(),
                   'rule': 'fixture-guard'}
        with mock.patch.object(git_ship, 'run_staged_guard',
                               return_value={'ok': False, 'findings': [finding]}), \
                mock.patch.object(git_ship, 'cmd_commit') as commit:
            result = ge.auto_ship_flow(self.g, self.repo, commit_only=True,
                                       selected_paths=['held.txt'], out=self.out.append)
        self.assertEqual(result['shipped'], 0)
        self.assertIsNone(result['commitSha'])
        self.assertEqual(result['stagedThenHeld'], 1)
        commit.assert_not_called()
        record = json.loads((self.repo / ge.LAST_SHIP_JSON).read_text(encoding='utf-8'))
        self.assertEqual(record['shipped'], 0)

    def test_u4_failures_always_record_step_and_redacted_single_line(self):
        self.make_origin(); git(self.repo,'checkout','-b','ship/errors')
        cases=[('restore','_git_restore_staged'),('add','_git_add'),
               ('scan','run_scan'),('guard','run_staged_guard'),
               ('commit','cmd_commit'),('push',None),('verify',None)]
        for step,symbol in cases:
            with self.subTest(step=step):
                self.w('a.txt',step+'\n'); self.w('$null','synthetic\n')
                git(self.repo,'add','$null')
                secret='gsk_'+'A'*24
                err=git_ship.ShipError(1,'synthetic '+secret+'\nsecond line')
                target=ge if step in ('restore','add') else git_ship
                ctx=mock.patch.object(target,symbol,side_effect=err) if symbol else mock.patch.object(ge,'_remote_ahead',return_value=None)
                kw={'push_fn':lambda:{'push':{'pushed':False}},'verify_fn':lambda:{'ok':True,'branch':'ship/errors','head':'a'*40}}
                if step=='push': kw['push_fn']=mock.Mock(side_effect=err)
                if step=='verify': kw['verify_fn']=mock.Mock(side_effect=err)
                with ctx:
                    rc=ge.auto_ship_flow(self.g,self.repo,out=self.out.append,**kw)
                rec=json.loads((self.repo/ge.LAST_SHIP_JSON).read_text(encoding='utf-8'))
                self.assertNotEqual(rc,0)
                self.assertEqual(rec['failedStep'],step)
                if rec['commitSha'] is None:
                    self.assertEqual(rec['shipped'], 0)
                self.assertNotIn('\n',rec['error'])
                self.assertNotIn(secret,rec['error']); self.assertNotIn(secret,self.joined())
                self.assertTrue(any(rec['error'] in line and step in line for line in self.out))

    def test_u5_auto_nonconsole_exit_matches_result(self):
        self.make_origin(); git(self.repo,'checkout','-b','ship/cli')
        self.w('mine.txt','mine\n')
        proc=subprocess.run([sys.executable,'-B',str(EASY),'--root',str(self.repo),
                             '--git-exe',GIT,'--auto'],stdin=subprocess.DEVNULL,
                            capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertEqual(proc.returncode,0,proc.stderr)
        rec=json.loads((self.repo/ge.LAST_SHIP_JSON).read_text(encoding='utf-8'))
        self.assertTrue(rec['pushed']); self.assertTrue(rec['verified'])
        self.assertIsNone(rec['failedStep']); self.assertEqual(rec['error'],'')

    def test_u6_menu_three_single_question_pushes_selected_only(self):
        self.seed(); self.make_origin();git(self.repo,'checkout','-b','ship/menu3')
        before=git(self.repo,'diff','--cached','--raw','-z').stdout
        prompts=[]
        def answer(prompt):prompts.append(prompt);return 'm'
        rc=ge.run_menu_action(self.g,self.repo,'3',input_fn=answer,out=self.out.append)
        self.assertEqual(rc,0);self.assertEqual(len(prompts),1)
        self.assertEqual(git(self.repo,'diff','--cached','--raw','-z').stdout,before)
        self.assertEqual(git(self.repo,'rev-parse','HEAD').stdout.strip(),
                         git(self.repo,'ls-remote','origin','refs/heads/ship/menu3').stdout.split()[0])

    def test_u7_pathspec_repartition_holds_only_bad_path_and_keeps_disk(self):
        self.w('good.txt','safe\n');self.w('bad.txt','safe\n')
        before=(self.repo/'bad.txt').read_bytes(); real=self.g.run; calls=[]
        def run(argv,**kw):
            if argv[0]=='add' and '--' in argv:
                calls.append(argv)
                if any(p.endswith('bad.txt') for p in argv):
                    return 1,'',"fatal: pathspec 'bad.txt' did not match any files"
            return real(argv,**kw)
        with mock.patch.object(self.g,'run',side_effect=run):
            res=ge.auto_ship_flow(self.g,self.repo,commit_only=True,out=self.out.append)
        self.assertIsInstance(res,dict);self.assertIn('bad.txt',res['holds'])
        self.assertEqual(git(self.repo,'show','HEAD:good.txt').stdout,'safe\n')
        self.assertEqual((self.repo/'bad.txt').read_bytes(),before)
        self.assertLessEqual(len(calls),6)

    def test_u8_menu_setup_failure_is_persisted(self):
        self.w('old.txt','safe\n');git(self.repo,'add','old.txt')
        original=Path.write_text
        def write(path,*a,**kw):
            if path.name=='staged-foreign.txt':raise OSError('synthetic summary failure')
            return original(path,*a,**kw)
        with mock.patch.object(Path,'write_text',new=write):
            rc=ge.commit_flow(self.g,self.repo,input_fn=scripted(),out=self.out.append)
        self.assertNotEqual(rc,0)
        rec=json.loads((self.repo/ge.LAST_SHIP_JSON).read_text(encoding='utf-8'))
        self.assertEqual(rec['failedStep'],'verify');self.assertEqual(rec['error'],'OSError')

    # (U9) MAX_PATH를 넘는 깊은 폴더가 있어도 manifest 탐색·올리기가 멈추지 않는다
    def test_u9_deep_dir_manifest_walk_does_not_crash(self):
        if os.name != "nt":
            self.skipTest("MAX_PATH 재현은 Windows 전용")
        self.make_origin(); git(self.repo,'checkout','-b','ship/deep')
        deep = self.repo / "data" / "agent-handoff" / "deep"
        for i in range(8):
            deep = deep / ("d" * 30 + str(i))
        os.makedirs("\\\\?\\" + str(deep))
        self.write_manifest("moved-skill", {"SKILL.md": "moved\n"})
        self.w("keep.txt", "k\n")
        try:
            moved = ge.load_manifest_moved(str(self.repo))
            self.assertIn(".agents/skills/moved-skill/SKILL.md", moved)
            res = ge.auto_ship_flow(self.g, str(self.repo),
                                    input_fn=scripted(), out=self.out.append)
            self.assertEqual(res, 0)
            self.assertEqual(
                git(self.repo, "show", "HEAD:keep.txt").stdout, "k\n")
        finally:
            shutil.rmtree(
                "\\\\?\\" + str(
                    self.repo / "data" / "agent-handoff" / "deep"),
                ignore_errors=True)

    # (U10) 수집 뒤 사라진 신규 파일은 '파일 없음' hold로 건너뛴다
    def test_u10_vanished_candidate_is_held_not_crash(self):
        self.w("keep.txt", "k\n")
        fake = [{"xy": "??", "path": "ghost.txt"},
                {"xy": "??", "path": "keep.txt"}]
        with mock.patch.object(ge, "collect_changes", return_value=fake):
            res = ge.auto_ship_flow(self.g, str(self.repo),
                                    out=self.out.append, commit_only=True)
        self.assertIsInstance(res, dict)
        self.assertIn("파일 없음", res["holds"]["ghost.txt"][0])
        self.assertEqual(
            git(self.repo, "show", "HEAD:keep.txt").stdout, "k\n")

    # (U11) lease 확인 실패는 FileNotFoundError가 아니라 정책 보류(lease 단계)
    def test_u11_lease_error_is_policy_hold(self):
        self.w("a.txt", "a\n")
        with mock.patch.object(
                ge, "load_active_lease_paths",
                lambda root, timeout=20: (set(), "error", 0)):
            res = ge.auto_ship_flow(self.g, str(self.repo),
                                    out=self.out.append, commit_only=True)
        self.assertEqual(res, git_ship.EXIT_POLICY)
        rec = json.loads(
            (self.repo / ge.LAST_SHIP_JSON).read_text(encoding="utf-8"))
        self.assertEqual(rec["failedStep"], "lease")

    # (U12) FileNotFoundError 기록에는 단계 이름 + 프로젝트 상대 경로가 붙는다
    def test_u12_fnf_error_carries_step_and_relpath(self):
        target = str(self.repo / "sub" / "gone.txt")
        err = FileNotFoundError(3, "no such file", target)
        with mock.patch.object(ge, "collect_changes", side_effect=err):
            res = ge.auto_ship_flow(self.g, str(self.repo),
                                    out=self.out.append, commit_only=True)
        self.assertNotEqual(res, 0)
        rec = json.loads(
            (self.repo / ge.LAST_SHIP_JSON).read_text(encoding="utf-8"))
        self.assertEqual(rec["failedStep"], "collect")
        self.assertIn("sub/gone.txt", rec["error"])
        self.assertNotIn(str(self.repo), rec["error"])

    # (U13) 삭제된 추적 파일은 읽기 없이 그대로 삭제 커밋된다
    def test_u13_deleted_file_commits_deletion(self):
        self.make_origin(); git(self.repo, "checkout", "-b", "ship/del")
        self.w("gone.txt", "g\n"); git(self.repo, "add", "gone.txt")
        git(self.repo, "commit", "-m", "seed")
        (self.repo / "gone.txt").unlink()
        res = ge.auto_ship_flow(self.g, str(self.repo), out=self.out.append,
                                commit_only=True)
        self.assertIsInstance(res, dict)
        show = git(self.repo, "show", "--name-status", "--pretty=format:",
                   "HEAD").stdout
        self.assertIn("D", show)
        self.assertIn("gone.txt", show)

    def test_auto_ship_records_excluded_paths_in_last_ship(self):
        self.make_origin(); git(self.repo, "checkout", "-b", "ship/excl")
        (self.repo / "bad.bin").write_bytes(b"\x00\x01\x02")
        (self.repo / "var").mkdir(exist_ok=True)
        (self.repo / "var" / "temp.log").write_text("runtime\n", encoding="utf-8")
        rc = ge.auto_ship_flow(
            self.g, str(self.repo), out=self.out.append,
            push_fn=lambda: {"push": {"pushed": False}},
            verify_fn=lambda: {"ok": True, "branch": "ship/excl", "head": git(self.repo, "rev-parse", "HEAD").stdout.strip()},
        )
        self.assertEqual(rc, 0, "\n".join(self.out))
        rec = json.loads((self.repo / ge.LAST_SHIP_JSON).read_text(encoding="utf-8"))
        self.assertGreaterEqual(rec["excludedCount"], 1)
        self.assertTrue(any(e["path"] == "var/temp.log" for e in rec["excluded"]), rec)
        self.assertIn("bad.bin", rec["holds"], rec)


class NonInteractiveCase(unittest.TestCase):
    """AWX_NONINTERACTIVE/--non-interactive: conPTY 콘솔이 있어도 대기 금지."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gitship-noninteractive-"))
        self.addCleanup(lambda: shutil.rmtree(str(self.tmp), ignore_errors=True))
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.env = dict(os.environ)
        self.env.pop("AWX_NONINTERACTIVE", None)
        self.env.pop("AWX_PUBLISH_APPROVED", None)

    def _env(self, **patch):
        env = dict(self.env)
        env.update(patch)
        return env

    def test_env_flag_exits2_even_with_console(self):
        # conPTY 콘솔이 있어도(_stdin_is_console True) 환경 플래그면 exit 2.
        env = self._env(AWX_NONINTERACTIVE="1")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ge, "_stdin_is_console", return_value=True), \
                mock.patch("builtins.input", side_effect=AssertionError("prompted")):
            self.assertEqual(ge.main(["--root", str(self.repo)]), 2)

    def test_flag_exits2_even_with_console(self):
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(ge, "_stdin_is_console", return_value=True), \
                mock.patch("builtins.input", side_effect=AssertionError("prompted")):
            self.assertEqual(
                ge.main(["--root", str(self.repo), "--non-interactive"]), 2)

    @unittest.skipUnless(os.name == "nt", "cmd.exe is Windows-only")
    def test_batch_unknown_flag_ignores_inherited_errorlevel(self):
        proc = subprocess.run(
            ["cmd.exe", "/d", "/c", EASY_BAT.name, "--unknown-flag"],
            cwd=ROOT, env=self._env(ERRORLEVEL="99", AWX_RAG_NO_PAUSE="1", AWX_GIT_EXE=GIT),
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20)
        self.assertIn("unrecognized arguments: --unknown-flag", proc.stderr)
        self.assertEqual(2, proc.returncode, proc.stdout + proc.stderr)

    def test_interactive_ok_truth_table(self):
        class A:
            non_interactive = False
        class B(A):
            non_interactive = True
        with mock.patch.object(ge, "_stdin_is_console", return_value=True):
            with mock.patch.dict(os.environ, self.env, clear=True):
                self.assertTrue(ge._interactive_ok(A()))
                self.assertFalse(ge._interactive_ok(B()))
            env = self._env(AWX_NONINTERACTIVE="1")
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertFalse(ge._interactive_ok(A()))
            env = self._env(AWX_NONINTERACTIVE="0")
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertTrue(ge._interactive_ok(A()))
            for value in ("true", "1"):
                env = self._env(AWX_NONINTERACTIVE=value)
                with self.subTest(flag=value), mock.patch.dict(os.environ, env, clear=True):
                    self.assertFalse(ge._interactive_ok(A()))
            for value in ("false", "0"):
                env = self._env(AWX_NONINTERACTIVE=value)
                with self.subTest(flag=value), mock.patch.dict(os.environ, env, clear=True):
                    self.assertTrue(ge._interactive_ok(A()))

    def test_menu_7_noninteractive_forces_plan_only(self):
        env = self._env(AWX_NONINTERACTIVE="1")
        seen = {}
        def capture(g, root, plan_only):
            seen["plan_only"] = plan_only
            return 0
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ge, "_stdin_is_console", return_value=True), \
                mock.patch.object(ge, "release_main_flow", side_effect=capture), \
                mock.patch("builtins.input", side_effect=AssertionError("prompted")):
            self.assertEqual(
                ge.main(["--root", str(self.repo), "--menu", "7"]), 0)
        self.assertIs(seen.get("plan_only"), True)

    def test_bat_pause_guards_honor_noninteractive(self):
        # .bat pause 경로는 소스 수준 계약: 가드 없는 pause는 에이전트를 멈춘다.
        for name in ("Git-Ship-Easy.bat", "Git-Ship.bat", "Close-RAG.bat"):
            text = (ROOT / name).read_text(encoding="utf-8", errors="replace")
            self.assertIn("AWX_NONINTERACTIVE", text, name)
        status = (ROOT / "Status-RAG.bat").read_text(encoding="utf-8",
                                                   errors="replace")
        self.assertIn('if defined AWX_NONINTERACTIVE set "RAG_PAUSE="', status)


_PUBLISH_GATE_ENV_KEYS = frozenset({
    "AWX_NONINTERACTIVE", "AWX_PUBLISH_APPROVED", "AWX_AGENT_SESSION",
    "AWX_SHIP_ALLOW_LOCAL_REMOTE", "CODEX_CI", "CODEX_THREAD_ID",
    "CODEX_SESSION_ID", "DEVIN", "DEVIN_SESSION_ID", "DEVIN_TASK_ID",
    "DEVIN_SUB_DEPTH",
})


def _publish_gate_env(**updates):
    blocked = {key.upper() for key in _PUBLISH_GATE_ENV_KEYS}
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in blocked}
    for key, value in updates.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = str(value)
    return env


@unittest.skipUnless(os.name == "nt", "requires Windows cmd.exe")
class BatchLauncherCase(unittest.TestCase):
    """Git-Ship-Easy.bat process contract, using fake Python executables in temp."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gitship-bat-"))
        self.addCleanup(lambda: shutil.rmtree(str(self.tmp), ignore_errors=True))
        self.root = self.tmp / "root"
        self.bin = self.tmp / "bin"
        self.root.mkdir()
        self.bin.mkdir()
        self.bat = self.root / EASY_BAT.name
        shutil.copyfile(EASY_BAT, self.bat)
        scripts = self.root / "scripts"
        scripts.mkdir()
        (scripts / "git_ship_easy.py").write_text(
            "# fixture child; fake Python executables never run it\n",
            encoding="utf-8")
        self.log = self.tmp / "invocations.log"
        self.fake_exe = self.bin / "fake-python-runtime.exe"
        self._compile_fake_python()
        self.comspec = os.environ.get("COMSPEC") or str(
            Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe")

    def _compile_fake_python(self):
        windir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
        csc = next((str(path) for path in (
            Path(windir) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
            Path(windir) / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe",
        ) if path.is_file()), None)
        if csc is None:
            self.skipTest(".NET Framework csc.exe is required for a fake python.exe")
        source = "\n".join((
            "using System;",
            "using System.IO;",
            "using System.Linq;",
            "internal static class FakePython",
            "{",
            "    private static int EnvInt(string name, int fallback)",
            "    {",
            "        string value = Environment.GetEnvironmentVariable(name) ?? \"\";",
            "        int parsed;",
            "        return int.TryParse(value, out parsed) ? parsed : fallback;",
            "    }",
            "",
            "    private static int Main(string[] args)",
            "    {",
            "        string exe = Path.GetFileNameWithoutExtension(Environment.GetCommandLineArgs()[0]).ToLowerInvariant();",
            "        bool probe = args.Any(arg => arg == \"-c\");",
            "        string log = Environment.GetEnvironmentVariable(\"FAKE_PYTHON_LOG\") ?? \"\";",
            "        if (log.Length > 0)",
            "        {",
            "            string kind = probe ? \"probe\" : \"child \" + string.Join(\" \", args);",
            "            File.AppendAllText(log, exe + \" \" + kind + Environment.NewLine);",
            "        }",
            "        string prefix = exe == \"py\" ? \"FAKE_PY\" : \"FAKE_PYTHON\";",
            "        if (probe)",
            "        {",
            "            return EnvInt(prefix + \"_MAJOR\", 3) >= 3 ? 0 : 1;",
            "        }",
            "        return EnvInt(prefix + \"_CHILD_RC\", 0);",
            "    }",
            "}",
        ))
        cs = self.tmp / "FakePython.cs"
        cs.write_text(source, encoding="ascii")
        proc = subprocess.run(
            [csc, "/nologo", "/target:exe", f"/out:{self.fake_exe}", str(cs)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20)
        if proc.returncode:
            self.skipTest("fake python.exe compile failed: " + proc.stdout + proc.stderr)

    def _copy_fake_python(self, *names):
        for name in names:
            shutil.copyfile(self.fake_exe, self.bin / (name + ".exe"))

    def _fixture_env(self):
        return {
            "PATH": str(self.bin),
            "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
            "COMSPEC": self.comspec,
            "AWX_RAG_NO_PAUSE": "1",
            "AWX_GIT_EXE": GIT,
            "FAKE_PYTHON_LOG": str(self.log),
            "FAKE_PY_MAJOR": "3",
            "FAKE_PY_CHILD_RC": "0",
            "FAKE_PYTHON_MAJOR": "3",
            "FAKE_PYTHON_CHILD_RC": "0",
        }

    def run_bat(self, *args, envpatch=None):
        env = self._fixture_env()
        for key, value in (envpatch or {}).items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = str(value)
        return subprocess.run(
            [self.comspec, "/d", "/c", str(self.bat), *map(str, args)],
            cwd=str(self.root), env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15)

    def _log_lines(self):
        return (self.log.read_text(encoding="utf-8", errors="replace").splitlines()
                if self.log.is_file() else [])

    def _child_lines(self):
        return [line for line in self._log_lines() if " child " in line]

    def _reset_log(self):
        self.log.unlink(missing_ok=True)

    def test_batch_file_is_crlf_only_and_copy_preserves_bytes(self):
        data = EASY_BAT.read_bytes()
        self.assertGreater(data.count(b"\r\n"), 50)
        self.assertEqual(data.count(b"\r\n"), data.count(b"\n"))
        self.assertEqual(2, data.decode("ascii").count("sys.version_info[0]>=3"))
        self.assertEqual(data, self.bat.read_bytes())

    def test_python2_probe_is_rejected_exit4_without_child(self):
        self._copy_fake_python("py", "python")
        proc = self.run_bat("--one-click", envpatch={
            "FAKE_PY_MAJOR": "2", "FAKE_PYTHON_MAJOR": "2"})
        rendered = proc.stdout + proc.stderr
        self.assertEqual(4, proc.returncode, rendered)
        self.assertIn("no usable Python 3 interpreter", rendered)
        self.assertEqual(["py probe", "python probe"], self._log_lines())

    def test_invalid_explicit_git_is_rejected_exit4_without_fallback(self):
        self._copy_fake_python("py", "python")
        invalid_git = self.bin / "invalid-git.exe"
        shutil.copyfile(self.fake_exe, invalid_git)
        cases = (
            ("missing", str(self.tmp / "missing-git.exe"), "0", False),
            ("probe-fails", str(invalid_git), "1", True),
        )
        for name, git_exe, child_rc, expect_probe in cases:
            self._reset_log()
            with self.subTest(case=name):
                proc = self.run_bat("--one-click", envpatch={
                    "AWX_GIT_EXE": git_exe, "FAKE_PYTHON_CHILD_RC": child_rc})
                rendered = proc.stdout + proc.stderr
                self.assertEqual(4, proc.returncode, rendered)
                self.assertIn("AWX_GIT_EXE is not a runnable Git executable", rendered)
                lines = self._log_lines()
                self.assertEqual(expect_probe, any(
                    line.startswith("invalid-git child --version") for line in lines))
                self.assertFalse(any(line.startswith(("py probe", "python probe",
                                                     "py child ", "python child "))
                                     for line in lines))

    def test_missing_py_falls_back_to_python_once_and_propagates_child_exit(self):
        self._copy_fake_python("python")
        proc = self.run_bat("--one-click", envpatch={"FAKE_PYTHON_CHILD_RC": "7"})
        rendered = proc.stdout + proc.stderr
        self.assertEqual(7, proc.returncode, rendered)
        lines = self._log_lines()
        self.assertEqual("python probe", lines[0])
        self.assertEqual(1, sum(line.startswith("python child ") for line in lines))
        self.assertFalse(any(line.startswith("py child ") for line in lines))

    def test_unusable_py_probe_has_no_post_child_retry(self):
        self._copy_fake_python("py", "python")
        proc = self.run_bat("--one-click", envpatch={
            "FAKE_PY_MAJOR": "2", "FAKE_PYTHON_CHILD_RC": "9"})
        rendered = proc.stdout + proc.stderr
        self.assertEqual(9, proc.returncode, rendered)
        lines = self._log_lines()
        self.assertEqual("py probe", lines[0])
        self.assertEqual("python probe", lines[1])
        self.assertEqual(1, sum(line.startswith("python child ") for line in lines))
        self.assertFalse(any(line.startswith("py child ") for line in lines))

    def test_batch_noninteractive_truth_table_controls_one_click_mode(self):
        self._copy_fake_python("py", "python")
        cases = (
            ("cli", ("--non-interactive",), {}, False),
            ("env-1", (), {"AWX_NONINTERACTIVE": "1"}, False),
            ("env-true", (), {"AWX_NONINTERACTIVE": "true"}, False),
            ("env-0", (), {"AWX_NONINTERACTIVE": "0"}, True),
            ("env-false", (), {"AWX_NONINTERACTIVE": "false"}, True),
            ("human-double-click", (), {}, True),
        )
        for name, args, extra, want_one_click in cases:
            self._reset_log()
            with self.subTest(case=name):
                proc = self.run_bat(*args, envpatch=extra)
                child = "\n".join(self._child_lines())
                rendered = proc.stdout + proc.stderr + child
                self.assertEqual(0, proc.returncode, rendered)
                self.assertEqual(want_one_click, "--one-click" in child, rendered)
                if name == "cli":
                    self.assertIn("--non-interactive", child)


class LockEnvCase(unittest.TestCase):
    def test_invalid_ship_lock_env_values_fall_back_inside_bounds(self):
        for name, default in (("AWX_SHIP_LOCK_SLICE_S", 30.0),
                              ("AWX_SHIP_LOCK_MAX_WAIT_S", 180.0)):
            for value in ("not-a-number", "-0.1", "NaN", "inf", "-inf"):
                with self.subTest(name=name, value=value), \
                        mock.patch.dict(os.environ, {name: value}):
                    self.assertEqual(default, ge._lock_seconds(name, default))
            for value, expected in (("0", 0.0), ("0.25", 0.25), ("180", 180.0)):
                with self.subTest(name=name, value=value), \
                        mock.patch.dict(os.environ, {name: value}):
                    self.assertEqual(expected, ge._lock_seconds(name, default))


class OneClickSummaryCase(unittest.TestCase):
    def test_unique_scope_counts_dedup_overlap_and_quarantine_once(self):
        tmp = Path(tempfile.mkdtemp(prefix="gitship-summary-"))
        self.addCleanup(lambda: shutil.rmtree(str(tmp), ignore_errors=True))
        summary = {
            "root": str(tmp), "planOnly": True, "status": "plan",
            "scopeInspected": True,
            "holds": {"a": ["held"], "q": ["quarantined:x"], "h": ["held2"]},
            "excluded": [("q", "quarantined:x"), ("q", "quarantined:x"),
                         ("e", "runtime"), ("a", "also-excluded")],
            "quarantined": {"q": "quarantined:x"},
            "remainingChanges": [], "nextActions": [], "shipped": 0,
            "domainCounts": {}, "commitSha": None, "pushed": False,
            "verified": None, "failedStep": None, "error": "",
        }
        out = []
        rc = ge._one_click_finish(tmp, summary, out.append, 0)
        self.assertEqual(0, rc)
        self.assertEqual({"excluded": 2, "held": 2, "quarantined": 1, "total": 4},
                         summary["uniqueScopeCounts"])
        self.assertEqual(3, summary["excludedCount"])
        self.assertIn("제외 2개 / 보류 2개 / 격리 1개 (총 4개)",
                      "\n".join(out))


class ApprovalGateCase(unittest.TestCase):
    def setUp(self):
        _copy_repo_template(self, "gitship-approval-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _main_args(self, *extra):
        return ["--root", str(self.repo), "--git-exe", GIT, *extra]

    def _prepare_one_click_repo(self, remote_url):
        hooks = self.repo / ".githooks"
        hooks.mkdir()
        for name in ("pre-commit", "pre-push"):
            hook = hooks / name
            hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            if os.name != "nt":
                hook.chmod(0o755)
        git(self.repo, "config", "core.hooksPath", ".githooks")
        git(self.repo, "checkout", "-b", "ship/approval")
        git(self.repo, "remote", "add", "origin", remote_url)

    def _receipt(self):
        return json.loads((self.repo / ge.LAST_SHIP_JSON).read_text(encoding="utf-8"))

    def test_main_invalid_awx_git_exe_exit4_without_fallback(self):
        missing = self.tmp / "missing-git.exe"
        env = _publish_gate_env(AWX_GIT_EXE=str(missing))
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ge, "auto_ship_flow", return_value=0) as ship, \
                redirect_stdout(out):
            rc = ge.main(["--root", str(self.repo), "--auto"])
        self.assertEqual(git_ship.EXIT_POLICY, rc)
        ship.assert_not_called()
        self.assertIn("GIT_UNAVAILABLE", out.getvalue())

    def test_auto_noninteractive_and_agent_nonlocal_remote_require_approval(self):
        url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
        git(self.repo, "remote", "add", "origin", url)
        cases = (
            ("env-noninteractive", {"AWX_NONINTERACTIVE": "1"}, ()),
            ("cli-noninteractive", {}, ("--non-interactive",)),
            ("agent", {"DEVIN_SESSION_ID": "fixture-agent"}, ()),
        )
        for name, updates, extra in cases:
            with self.subTest(case=name):
                out = io.StringIO()
                env = _publish_gate_env(**updates)
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(ge, "auto_ship_flow", return_value=0) as ship, \
                        redirect_stdout(out):
                    rc = ge.main(self._main_args("--auto", *extra))
                self.assertEqual(git_ship.EXIT_POLICY, rc)
                ship.assert_not_called()
                self.assertIn("publish-approval-required", out.getvalue())

    def test_auto_noninteractive_bare_local_remote_still_runs(self):
        origin = self.tmp / "origin.git"
        shutil.copytree(_shared_tpl()["origin"], origin)
        git(self.repo, "remote", "add", "origin", str(origin))
        out = io.StringIO()
        env = _publish_gate_env(AWX_NONINTERACTIVE="1")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ge, "auto_ship_flow", return_value=0) as ship, \
                redirect_stdout(out):
            rc = ge.main(self._main_args("--auto"))
        self.assertEqual(0, rc)
        ship.assert_called_once()

    def test_auto_publish_approved_nonlocal_remote_runs(self):
        url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
        git(self.repo, "remote", "add", "origin", url)
        out = io.StringIO()
        env = _publish_gate_env(AWX_NONINTERACTIVE="1", AWX_PUBLISH_APPROVED="1")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ge, "auto_ship_flow", return_value=0) as ship, \
                redirect_stdout(out):
            rc = ge.main(self._main_args("--auto"))
        self.assertEqual(0, rc)
        ship.assert_called_once()

    def test_one_click_noninteractive_and_agent_nonlocal_remote_require_approval(self):
        url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
        self._prepare_one_click_repo(url)
        auth_result = {"ok": False, "status": "AUTH_REQUIRED",
                       "reason": "fixture-no-network"}
        cases = (
            ("env-noninteractive", {"AWX_NONINTERACTIVE": "1"}, ()),
            ("cli-noninteractive", {}, ("--non-interactive",)),
            ("agent", {"DEVIN_SESSION_ID": "fixture-agent"}, ()),
        )
        for name, updates, extra in cases:
            with self.subTest(case=name):
                out = io.StringIO()
                env = _publish_gate_env(**updates)
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(ge.git_ship_env, "check_github_auth",
                                          return_value=auth_result) as auth, \
                        redirect_stdout(out):
                    rc = ge.main(self._main_args("--one-click", *extra))
                self.assertEqual(git_ship.EXIT_POLICY, rc, out.getvalue())
                auth.assert_not_called()
                rec = self._receipt()
                self.assertEqual("approval", rec["failedStep"])
                self.assertEqual("publish-approval-required", rec["error"])

    def test_one_click_human_double_click_reaches_auth_not_approval_gate(self):
        url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
        self._prepare_one_click_repo(url)
        auth_result = {"ok": False, "status": "AUTH_REQUIRED",
                       "reason": "fixture-no-network"}
        out = io.StringIO()
        with mock.patch.dict(os.environ, _publish_gate_env(), clear=True), \
                mock.patch.object(ge.git_ship_env, "check_github_auth",
                                  return_value=auth_result) as auth, \
                redirect_stdout(out):
            rc = ge.main(self._main_args("--one-click"))
        self.assertEqual(git_ship.EXIT_POLICY, rc, out.getvalue())
        self.assertEqual(1, auth.call_count)
        rec = self._receipt()
        self.assertEqual("auth", rec["failedStep"])
        self.assertNotEqual("publish-approval-required", rec["error"])

    def test_one_click_publish_approved_nonlocal_remote_reaches_auth(self):
        url = "https://github.com/UnlimitedAbandonWare/AbandonWareAi.git"
        self._prepare_one_click_repo(url)
        auth_result = {"ok": False, "status": "AUTH_REQUIRED",
                       "reason": "fixture-no-network"}
        out = io.StringIO()
        env = _publish_gate_env(AWX_NONINTERACTIVE="1", AWX_PUBLISH_APPROVED="1")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ge.git_ship_env, "check_github_auth",
                                  return_value=auth_result) as auth, \
                redirect_stdout(out):
            rc = ge.main(self._main_args("--one-click"))
        self.assertEqual(git_ship.EXIT_POLICY, rc, out.getvalue())
        self.assertEqual(1, auth.call_count)
        rec = self._receipt()
        self.assertEqual("auth", rec["failedStep"])
        self.assertNotEqual("publish-approval-required", rec["error"])


if __name__ == "__main__":
    unittest.main()
