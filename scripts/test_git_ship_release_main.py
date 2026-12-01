"""Main release contract, real Git against temporary local bare repos only."""
import atexit
import contextlib
import datetime
import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# [WHY 2026-10-26] 속도 레인(wave35, 199be638/d8c566d9 패턴): cmd\git.exe는
# wrapper라 호출마다 mingw64\bin\git.exe를 한 번 더 띄운다(스폰 2개/호출).
# git_ship.DEFAULT_GIT(=AWX_GIT_EXE)·test_git_ship.GIT는 임포트 시점에
# 바인딩되므로 scripts 임포트보다 먼저 실체 바이너리+config-free env를 고정한다.
GIT = os.environ.get("AWX_GIT_EXE") or shutil.which("git") or r"F:\git\cmd\git.exe"
_inner_git = (Path(GIT).resolve().parent.parent / "mingw64" / "bin" / "git.exe")
if Path(GIT).parent.name.lower() == "cmd" and _inner_git.is_file():
    GIT = str(_inner_git)
os.environ["AWX_GIT_EXE"] = GIT
os.environ["PATH"] = str(Path(GIT).parent) + os.pathsep + os.environ.get(
    "PATH", "")
os.environ.setdefault("GIT_TERMINAL_PROMPT", "0")
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
_gc_empty = Path(tempfile.gettempdir()) / "awx-test-gitconfig-empty"
try:
    _gc_empty.write_text("", encoding="ascii")
    os.environ["GIT_CONFIG_GLOBAL"] = str(_gc_empty)
except OSError:
    pass

import scripts.test_git_ship as _tgs
from scripts import git_ship as ship, git_ship_easy as easy, git_staged_guard
from scripts.test_git_ship import ShipCase
# [WHY] 199be638 속도 기계 재사용: Git.run 읽기메모(쓰기 verb마다 플러시) +
# persistent cat-file --batch + in-proc staged guard + hardlink repo copy.
# ls-remote·lease probe 등 원격/상태 질의는 메모 대상이 아니다(규칙 유지).
from scripts.test_git_ship_easy import (
    _REPO_MEMO, _copy_repo, _drop_batches, _drop_memo, _git_run_memo,
    _guard_git, _inproc_staged_guard, _invalidate_memo, _rmtree_rw)

SOURCE = "codex/owned-runtime-browser-restart"


def git(repo, *args, check=True):
    """test_git_ship.git와 동일 + 쓰기 verb가 지나가면 repo 가변 메모를 버린다."""
    if args:
        _invalidate_memo(repo, args)
    return _tgs.git(repo, *args, check=check)


def _inproc_lease_probe(root, timeout=20):
    """[WHY 2026-10-26] load_active_lease_paths는 호출마다 sys.executable로
    repo/scripts/agent_scope_lease.py를 띄운다(release apply당 2회, ~0.3s).
    _inproc_staged_guard와 같은 이유로 fixture 스크립트를 runpy in-proc으로
    실행한다: 같은 파일·같은 cwd·같은 argv("who"), stdout JSON과
    missing/error/ok 판정 분기도 load_active_lease_paths 원본과 동일.
    결과는 매 호출마다 실제 실행해 새로 계산한다(캐시 아님)."""
    script = Path(root) / "scripts" / "agent_scope_lease.py"
    if not script.is_file():
        return set(), "missing", 0
    buf, argv, cwd = io.StringIO(), sys.argv[:], os.getcwd()
    try:
        os.chdir(str(root))
        sys.argv = [str(script), "who"]
        with contextlib.redirect_stdout(buf):
            try:
                runpy.run_path(str(script), run_name="__main__")
            except SystemExit as exc:
                if exc.code not in (None, 0):
                    return set(), "error", 0
            except Exception:
                return set(), "error", 0
    finally:
        sys.argv = argv
        os.chdir(cwd)
    try:
        data = json.loads(buf.getvalue())
    except ValueError:
        return set(), "error", 0
    if not isinstance(data, dict) or not isinstance(
            data.get("leases"), list) or len(data["leases"]) >= 512:
        return set(), "error", 0
    paths, count = set(), 0
    for lease in data.get("leases") or []:
        if lease.get("lifecycle") == "live" or lease.get("status") == "active":
            count += 1
            paths.update(ship._norm(str(p))
                         for p in lease.get("targetPaths") or [])
        elif lease.get("lifecycle") in ("orphan", "corrupt"):
            return paths, "error", count
    return paths, "ok", count


# ----------------------------------------------------------------------
# persistent cat-file --batch-check 파이프 (d8c566d9 persistent-host 패턴)
# ----------------------------------------------------------------------
# cmd_pending_main/_release_plan은 plan 한 번에 `cat-file -e` 2개 +
# `cat-file --batch-check=` 1개를 스폰한다(release apply는 plan 2회).
# batch-check 프로토콜은 입력 한 줄당 출력 한 줄이라 repo당 지속 프로세스
# 하나를 파이프로 재사용해도 결과가 spawn과 같다(매 질의마다 라이브 odb를
# 읽는다 — 메모/캐시 아님). 프로세스가 죽으면 원래 경로로 폴백한다.
_CF_FMT = "%(objectname) %(objecttype) %(objectsize)"
_CF_PROCS = {}


def _cf_proc(root):
    key = str(Path(root).resolve())
    proc = _CF_PROCS.get(key)
    if proc is None or proc.poll() is not None:
        proc = subprocess.Popen(
            [GIT, "--no-optional-locks", "-C", key, "cat-file",
             "--batch-check=" + _CF_FMT],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        _CF_PROCS[key] = proc
    return proc


def _cf_ask(root, lines):
    """batch-check 질의 lines를 보내고 답 lines 리스트를 돌려준다.
    실패/불일치면 None -> 호출자가 원래 spawn 경로를 쓴다."""
    proc = _cf_proc(root)
    try:
        proc.stdin.write(("\n".join(lines) + "\n").encode("ascii"))
        proc.stdin.flush()
        return [proc.stdout.readline().decode("ascii", "replace").rstrip("\n")
                for _ in lines]
    except (OSError, ValueError):
        _CF_PROCS.pop(str(Path(root).resolve()), None)
        return None


def _catfile_pipe(root, qargs, input_text):
    """ship이 쓰는 두 cat-file 형태만 파이프로 처리한다:
    - ("-e", <rev>)       : header가 "... missing"이면 rc!=0, 아니면 0.
    - ("--batch-check=<그 fmt>",) + input_text : 질의 줄 수만큼 읽어 그대로 반환.
    그 외 인수/포맷은 None을 돌려 원래 Git.run 경로를 타게 한다."""
    if qargs[:1] == ("-e",) and len(qargs) == 2 and input_text is None:
        out = _cf_ask(root, [qargs[1]])
        if out is None or len(out) != 1 or not out[0]:
            return None
        if out[0].endswith(" missing") or len(out[0].split()) != 3:
            return (1, "", "")
        return (0, "", "")
    if (len(qargs) == 1 and qargs[0] == "--batch-check=" + _CF_FMT
            and input_text is not None):
        lines = [ln for ln in input_text.splitlines() if ln.strip()]
        out = _cf_ask(root, lines)
        if out is None or len(out) != len(lines):
            return None
        return (0, "\n".join(out) + ("\n" if out else ""), "")
    return None


# [WHY] 이 파일에서 remote URL은 setUp의 config 교체 이후 바뀌지 않는다
# (remote set-url/config 쓰기 호출 없음 — grep으로 확인). 그래서
# get-url 계열은 repo-불변 "i" 티어로 메모한다. 새로 config를 바꾸는
# 헬퍼를 추가하면 이 블록을 먼저 지워야 한다.
_CFG_IMMUTABLE = (("remote", "get-url"), ("remote", "get-url", "--push"))


def _release_git_run(self, args, timeout=ship.GIT_TIMEOUT,
                     input_text=None):
    t = tuple(str(a) for a in args)
    if t[:1] == ("cat-file",):
        res = _catfile_pipe(self.root, t[1:], input_text)
        if res is not None:
            return res
    if input_text is None and any(
            t[:len(p)] == p for p in _CFG_IMMUTABLE):
        key = (str(Path(self.root).resolve()), "i", t)
        if key in _REPO_MEMO:
            return _REPO_MEMO[key]
        res = _git_run_memo(self, args, timeout=timeout,
                            input_text=input_text)
        _REPO_MEMO[key] = res
        return res
    return _git_run_memo(self, args, timeout=timeout, input_text=input_text)


def _drop_cf_procs(tmp):
    base = str(Path(tmp).resolve())
    for key, proc in list(_CF_PROCS.items()):
        if key.startswith(base):
            try:
                proc.kill()
            except OSError:
                pass
            _CF_PROCS.pop(key, None)


def _kill_all_cf():
    for proc in _CF_PROCS.values():
        try:
            proc.kill()
        except OSError:
            pass


atexit.register(_kill_all_cf)


def _copy_bare(src, dst):
    """[WHY] bare origin도 objects는 content-addressed라 _copy_repo와 같은
    이유로 hardlink 복제한다(테스트당 copytree 워크 ~30파일 절감)."""
    dst.mkdir()
    for item in src.iterdir():
        if item.name == "objects":
            try:
                shutil.copytree(item, dst / "objects", copy_function=os.link)
            except OSError:
                _rmtree_rw(dst / "objects")
                shutil.copytree(item, dst / "objects")
        elif item.is_dir():
            shutil.copytree(item, dst / item.name)
        else:
            shutil.copy2(item, dst / item.name)


class MainReleaseCase(ShipCase):
    # [WHY 2026-10-25] ShipCase.setUp의 테스트별 git init/config/bare origin/
    # remote add/commit/push ~10 spawn 대신 클래스당 템플릿 repo+origin 1회 +
    # 테스트마다 copytree (test_git_ship_easy.py _copy_repo_template /
    # test_conditional_local_git.py setUpClass 패턴). origin URL만 사본으로 고친다.
    @classmethod
    def setUpClass(cls):
        cls._tpl_tmp = Path(tempfile.mkdtemp(prefix="gitship-main-tpl-"))
        cls._tpl_repo = cls._tpl_tmp / "repo"
        cls._tpl_origin = cls._tpl_tmp / "origin.git"
        cls._tpl_repo.mkdir()
        git(cls._tpl_repo, "init", "-b", "main")
        git(cls._tpl_repo, "config", "user.email", "t@example.invalid")
        git(cls._tpl_repo, "config", "user.name", "sandbox")
        cls._tpl_origin.mkdir()
        git(cls._tpl_origin, "init", "--bare", "-b", "main")
        git(cls._tpl_repo, "remote", "add", "origin", str(cls._tpl_origin))
        (cls._tpl_repo / "README.md").write_text("hello\n", encoding="utf-8")
        git(cls._tpl_repo, "add", "README.md")
        git(cls._tpl_repo, "commit", "-m", "init")
        (cls._tpl_repo / ".git" / "info" / "exclude").write_text(
            "var/\nscripts/\n", encoding="utf-8")
        toolsdir = cls._tpl_repo / "scripts"
        toolsdir.mkdir()
        (toolsdir / "agent_scope_lease.py").write_text(
            'import json\nfrom pathlib import Path\n'
            'leases=[json.loads(p.read_text()) for p in Path("__patch_drop__/source-edit-locks").glob("*/lease.json")]\n'
            'print(json.dumps({"leases":leases}))\n', encoding="utf-8")
        git(cls._tpl_repo, "push", "origin", "main")
        cls._tpl_head = git(cls._tpl_repo, "rev-parse", "HEAD").stdout.strip()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tpl_tmp, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gitship-"))
        self.repo = self.tmp / "repo"
        self.origin = self.tmp / "origin.git"
        _copy_repo(self._tpl_repo, self.repo)
        _copy_bare(self._tpl_origin, self.origin)
        # remote set-url 스폰 대신 config 텍스트만 교체(결과 동일, 불일치 시
        # 실제 git 명령으로 폴백한다).
        cfg = self.repo / ".git" / "config"
        text = cfg.read_text(encoding="utf-8")
        if str(self._tpl_origin) in text:
            cfg.write_text(text.replace(str(self._tpl_origin),
                                        str(self.origin)), encoding="utf-8")
        else:
            git(self.repo, "remote", "set-url", "origin", str(self.origin))
        self.old = self._tpl_head
        self.g = ship.Git(str(self.repo), ship.DEFAULT_GIT)
        # Git.run 읽기메모 + persistent cat-file --batch + in-proc staged guard
        # + in-proc lease probe (실행은 매회, 인터프리터 스폰만 제거).
        for target, attr, repl in (
                (ship, "run_staged_guard", _inproc_staged_guard),
                (ship, "load_active_lease_paths", _inproc_lease_probe),
                (git_staged_guard, "git", _guard_git),
                (ship.Git, "run", _release_git_run)):
            p = patch.object(target, attr, repl)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(_drop_batches, self.tmp)
        self.addCleanup(_drop_cf_procs, self.tmp)

    def source(self, unrelated=False):
        if unrelated:
            git(self.repo, "checkout", "--orphan", SOURCE)
            git(self.repo, "read-tree", "--empty")
            self.w("README.md", "source\n")
        else:
            git(self.repo, "checkout", "-b", SOURCE)
        self.w("feature.txt", "feature\n")
        git(self.repo, "add", "README.md", "feature.txt")
        git(self.repo, "commit", "-m", "source feature")
        git(self.repo, "push", "origin", SOURCE)
        return self.head()

    def args(self, **kw):
        return SimpleNamespace(source=SOURCE, remote="origin", apply=False,
                               expect_main=kw.pop("expect_main", self.remote_sha("main")), **kw)

    def w(self, rel, text):
        # worktree 직접 쓰기는 git 쓰기와 같이 가변 메모를 무효화한다.
        p = super().w(rel, text)
        _drop_memo(self.repo)
        return p

    def release(self, **kw):
        _drop_memo(self.repo)  # apply 경계 보험: 호출 직전 메모를 비운다.
        a = self.args(**kw)
        a.apply = True
        with patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "1"}):
            return ship.cmd_release_main(self.g, a)

    def fingerprint(self):
        return (self.head(), git(self.repo, "branch", "--show-current").stdout,
                git(self.repo, "status", "--porcelain=v1", "-uall").stdout,
                git(self.repo, "write-tree").stdout)

    def test_a_unrelated_merge_two_parents_and_main_only_preserved(self):
        self.w("main-only.txt", "old asset\n")
        git(self.repo, "add", "main-only.txt")
        git(self.repo, "commit", "-m", "main asset")
        git(self.repo, "push", "origin", "main")
        old = self.head()
        src = self.source(unrelated=True)
        self.w("dirty.txt", "preserve me\n")
        before = self.fingerprint()
        result = self.release()
        new = self.remote_sha("main")
        self.assertEqual(git(self.repo, "show", "-s", "--format=%P", new).stdout.strip(), old + " " + src)
        self.assertEqual(git(self.repo, "show", new + ":README.md").stdout, "source\n")
        self.assertEqual(git(self.repo, "show", new + ":main-only.txt").stdout, "old asset\n")
        self.assertEqual(before, self.fingerprint())
        self.assertTrue(result["published"])
        self.assertEqual(len(json.loads((self.repo / ship.LAST_RELEASE_MAIN_JSON).read_text())["parents"]), 2)
        self.assertEqual(len(git(self.repo, "worktree", "list", "--porcelain").stdout.split("worktree ")) - 1, 1)

    def test_b_second_release_normal_merge(self):
        self.source(unrelated=True)
        self.release()
        previous = self.remote_sha("main")
        self.w("next.txt", "next\n")
        git(self.repo, "add", "next.txt")
        git(self.repo, "commit", "-m", "next feature")
        git(self.repo, "push", "origin", SOURCE)
        result = self.release()
        self.assertTrue(result["commonAncestor"])
        self.assertEqual(result["parents"], [previous, self.head()])

    def test_c_expected_sha_mismatch_no_remote_change(self):
        self.source()
        with self.assertRaises(ship.ShipError) as err:
            self.release(expect_main="0" * 40)
        self.assertIn("G1", err.exception.message)
        self.assertEqual(self.old, self.remote_sha("main"))

    def test_d_secret_gate_redacts_commit_subject_and_value(self):
        self.source()
        value = "sk-" + "Ab9Z" * 9
        self.w("app.properties", "api=" + value + "\n")
        git(self.repo, "add", "app.properties")
        git(self.repo, "commit", "-m", "secret " + value)
        git(self.repo, "push", "origin", SOURCE)
        plan = ship.cmd_release_main(self.g, self.args())
        self.assertFalse(plan["gates"]["G3"]["ok"])
        self.assertNotIn(value, json.dumps(plan))
        with self.assertRaises(ship.ShipError):
            self.release()
        self.assertEqual(self.old, self.remote_sha("main"))

    def test_e_local_source_ahead(self):
        self.source()
        self.w("ahead.txt", "not published\n")
        git(self.repo, "add", "ahead.txt")
        git(self.repo, "commit", "-m", "ahead")
        plan = ship.cmd_release_main(self.g, self.args())
        self.assertFalse(plan["gates"]["G2"]["ok"])
        self.assertIn("3", plan["gates"]["G2"]["reason"])
        with self.assertRaises(ship.ShipError):
            self.release()

    def test_f_related_conflict_aborts_remote_unchanged(self):
        self.source()
        self.w("README.md", "source changes\n")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-m", "source conflict")
        git(self.repo, "push", "origin", SOURCE)
        git(self.repo, "checkout", "main")
        self.w("README.md", "main changes\n")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-m", "main conflict")
        git(self.repo, "push", "origin", "main")
        old = self.head()
        git(self.repo, "checkout", SOURCE)
        before = self.fingerprint()
        with self.assertRaises(ship.ShipError) as err:
            self.release()
        self.assertEqual(err.exception.details["conflicts"], ["README.md"])
        self.assertEqual(old, self.remote_sha("main"))
        self.assertEqual(before, self.fingerprint())
        self.assertEqual(len(git(self.repo, "worktree", "list", "--porcelain").stdout.split("worktree ")) - 1, 1)

    def test_g_no_force_arguments_or_refspecs(self):
        self.source(unrelated=True)
        calls = []
        original = ship.Git.run
        def record(g, args, **kwargs):
            calls.append(list(map(str, args)))
            return original(g, args, **kwargs)
        with patch.object(ship.Git, "run", record):
            self.release()
        for call in calls:
            self.assertFalse({"-f", "--force", "--force-with-lease"}.intersection(call))
            self.assertFalse(any(a.startswith("+") for a in call))

    def test_h_archive_existing_refs_never_overwritten(self):
        self.source(unrelated=True)
        git(self.repo, "push", "origin", self.old + ":refs/heads/archive/main-old")
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        tag = "refs/tags/archive/main-" + stamp + "-" + self.old[:8]
        git(self.repo, "push", "origin", self.head() + ":" + tag)
        self.release()
        self.assertEqual(self.remote_sha("archive/main-old"), self.old)
        self.assertEqual(git(self.repo, "ls-remote", "origin", tag).stdout.split()[0], self.head())

    def test_i_pending_and_plan_do_not_write_refs_index_or_checkout(self):
        self.source()
        before = self.fingerprint()
        refs = git(self.repo, "show-ref").stdout
        fetch_head = self.repo / ".git" / "FETCH_HEAD"
        ship.cmd_pending_main(self.g, self.args())
        ship.cmd_release_main(self.g, self.args())
        self.assertEqual(before, self.fingerprint())
        self.assertEqual(refs, git(self.repo, "show-ref").stdout)
        self.assertFalse(fetch_head.exists())

    def test_j_menu_confirmation_main_only_and_noninteractive(self):
        self.source()
        for answer in ("", "y", "MAIN", "no"):
            with patch.object(ship, "cmd_release_main", wraps=ship.cmd_release_main) as release:
                easy.release_main_flow(self.g, self.repo, input_fn=lambda _: answer, out=lambda _: None)
                self.assertTrue(all(not c.args[1].apply for c in release.call_args_list))
        for choice, expected in (("6", 0), ("7", 2)):
            with patch.object(easy, "_stdin_is_console", return_value=False), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(easy.main(["--root", str(self.repo), "--menu", choice]), expected)
        self.assertEqual(self.old, self.remote_sha("main"))

    def test_approval_missing_is_refused(self):
        self.source()
        a = self.args()
        a.apply = True
        with patch.dict(os.environ, {"AWX_PUBLISH_APPROVED": "0"}):
            with self.assertRaises(ship.ShipError):
                ship.cmd_release_main(self.g, a)

    def test_live_lease_and_index_lock_refuse(self):
        self.source()
        lockdir = self.repo / "__patch_drop__" / "source-edit-locks" / "peer.lock"
        lockdir.mkdir(parents=True)
        (lockdir / "lease.json").write_text(json.dumps({"status": "active"}))
        self.assertFalse(ship.cmd_release_main(self.g, self.args())["gates"]["G5"]["ok"])
        (lockdir / "lease.json").unlink()
        lockdir.rmdir()
        lock = self.repo / ".git" / "index.lock"
        lock.write_text("peer")
        self.assertFalse(ship.cmd_release_main(self.g, self.args())["gates"]["G5"]["ok"])
        self.assertTrue(lock.exists())

    def test_stale_remote_objects_explicit_evidence_needed(self):
        self.source()
        # Point remote main at a source commit already present locally; no fetch needed.
        git(self.origin, "update-ref", "refs/heads/main", self.head())
        plan = ship.cmd_pending_main(self.g, self.args())
        self.assertEqual(plan["mainSha"], self.head())
        self.assertEqual(plan["pendingCount"], 0)

    def test_dirty_menu_reuses_commit_flow_then_continues(self):
        self.source()
        self.w("dirty.txt", "pending local\n")
        answers = iter(("y", "main"))
        with patch.object(easy, "commit_flow", return_value=0), \
                patch.object(ship, "cmd_release_main", wraps=ship.cmd_release_main) as release:
            self.assertEqual(easy.release_main_flow(self.g, self.repo, lambda _: next(answers), lambda _: None), 0)
            self.assertTrue(any(c.args[1].apply for c in release.call_args_list))

    def test_pending_unicode_cli_under_windows_legacy_encoding(self):
        self.source()
        git(self.repo, "commit", "--allow-empty", "-m", "release \ufeff emoji \U0001f680")
        git(self.repo, "push", "origin", SOURCE)
        proc = self.ship("pending-main", "--json", env={"PYTHONIOENCODING": "cp949"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])

    def test_subdirectory_root_still_checks_repository_leases(self):
        self.source()
        toolsdir = self.repo / "scripts"
        toolsdir.mkdir(exist_ok=True)
        (toolsdir / "agent_scope_lease.py").write_text(
            'print(\'{"leases":[{"lifecycle":"live","status":"active","targetPaths":[]}]}\')\n')
        subdir = self.repo / "nested"
        subdir.mkdir()
        plan = ship.cmd_release_main(ship.Git(str(subdir), self.g.exe), self.args())
        self.assertFalse(plan["gates"]["G5"]["ok"])

    def test_malformed_lease_report_is_unavailable(self):
        self.source()
        toolsdir = self.repo / "scripts"
        toolsdir.mkdir(exist_ok=True)
        (toolsdir / "agent_scope_lease.py").write_text("print('{}')\n")
        self.assertFalse(ship.cmd_release_main(self.g, self.args())["gates"]["G5"]["ok"])

    def test_console_menu_plan_only_never_asks_or_applies(self):
        self.source()
        self.w("dirty.txt", "uncommitted\n")
        with patch.object(easy, "_stdin_is_console", return_value=True), \
                patch("builtins.input", side_effect=AssertionError("dry run must not ask")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(easy.main(["--root", str(self.repo), "--menu", "7", "--plan-only"]), 2)
        self.assertEqual(self.old, self.remote_sha("main"))

    def test_generic_subject_credential_is_redacted(self):
        self.source()
        value = "private-credential-" + "Ab9Z" * 8
        git(self.repo, "commit", "--allow-empty", "-m", "password=" + value)
        git(self.repo, "push", "origin", SOURCE)
        self.assertNotIn(value, json.dumps(ship.cmd_pending_main(self.g, self.args())))

    def test_cleanup_failure_preserves_publication_result_and_reports_path(self):
        self.source()
        original = ship.Git.run
        cleanup_args = []
        def record(g, args, **kwargs):
            if args[:2] == ["worktree", "remove"]:
                cleanup_args.append(args)
                return 1, "", "synthetic cleanup failure"
            return original(g, args, **kwargs)
        try:
            with patch.object(ship.Git, "run", record):
                result = self.release()
            self.assertTrue(result["published"])
            self.assertFalse(result["cleanup"]["ok"])
            self.assertEqual(result["newMain"], self.remote_sha("main"))
        finally:
            for args in cleanup_args:
                original(self.g, args)
                from pathlib import Path
                Path(args[2]).parent.rmdir()

    def test_missing_lease_checker_blocks_release(self):
        self.source()
        (self.repo / "scripts" / "agent_scope_lease.py").unlink()
        self.assertFalse(ship.cmd_release_main(self.g, self.args())["gates"]["G5"]["ok"])

    def test_blob_warning_and_hard_limit_reuse_existing_helper(self):
        self.source()
        with patch.object(ship, "_oversize_in_range", return_value=[("big.bin", 51 * 1024 * 1024)]):
            plan = ship.cmd_release_main(self.g, self.args())
            self.assertTrue(plan["gates"]["G4"]["ok"])
            self.assertTrue(plan["gates"]["G4"]["warnings"])
        with patch.object(ship, "_oversize_in_range", return_value=[("big.bin", 101 * 1024 * 1024)]):
            with self.assertRaises(ship.ShipError):
                self.release()
        self.assertEqual(self.old, self.remote_sha("main"))

    def test_confirmation_env_is_restored_on_apply_failure(self):
        self.source()
        real = ship.cmd_release_main
        def refuse(g, args):
            if args.apply:
                raise ship.ShipError(ship.EXIT_POLICY, "synthetic refusal")
            return real(g, args)
        env = {"AWX_PUBLISH_APPROVED": "previous", "AWX_RELEASE_MAIN_EXPECT": self.old}
        with patch.dict(os.environ, env), patch.object(ship, "cmd_release_main", refuse):
            with self.assertRaises(ship.ShipError):
                easy.release_main_flow(self.g, self.repo, lambda _: "main", lambda _: None)
            for key, value in env.items():
                self.assertEqual(os.environ[key], value)


if __name__ == "__main__":
    unittest.main()
