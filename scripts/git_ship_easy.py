#!/usr/bin/env python3
"""Git-Ship-Easy.bat용 원클릭 올리기와 대화형 Git 메뉴."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import datetime
import functools
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from urllib.request import url2pathname

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

if __package__:
    from . import git_ship, git_tools_cli
    from . import git_ship_concurrency, git_ship_env, git_ship_report, git_ship_scope, git_ship_sync
    try:
        from .demo1_skill_quality_audit import CORE_KEEP_SKILLS
    except ImportError:
        CORE_KEEP_SKILLS = frozenset()
else:  # python -B scripts\git_ship_easy.py 직접 실행
    import git_ship
    import git_ship_concurrency
    import git_ship_env
    import git_ship_report
    import git_ship_scope
    import git_ship_sync
    import git_tools_cli
    try:
        from demo1_skill_quality_audit import CORE_KEEP_SKILLS
    except ImportError:
        CORE_KEEP_SKILLS = frozenset()

RUNTIME_PREFIXES = ("var/", "build/", "data/agent-handoff/")
ADD_CHUNK = 200
SELECTION_RETRY = 3
LEASE_TIMEOUT_S = 20
ENTER_ALL_CONFIRM = 30
EASY_LOCK_WAIT_S = 3.0
EASY_LOCK_RETRIES = 30          # 30회 * 3초 = 최대 90초 대기
DEFAULT_STALE_LOCK_S = 90.0     # 이 시간 이상 방치된 lock만 고아 후보
BULK_DELETE_HOLD = 20           # 한 폴더 설명 안 되는 삭제가 이 개수 이상이면 보류
LAST_SHIP_JSON = git_ship_report.LAST_SHIP_JSON

USAGE = """사용법: Git-Ship-Easy.bat (더블클릭) 또는
  python -B scripts/git_ship_easy.py [--root <repo>] [--git-exe <git>]
    [--one-click [--plan-only] | --interactive | --plan-only | --auto]
터미널(콘솔)이 아닌 곳에서는 메뉴를 띄우지 않고 끝납니다 (exit 2)."""


# ---------------------------------------------------------------- util

def _norm(path: str) -> str:
    return path.replace("\\", "/")


def _file_size(root, path):
    try:
        return (Path(root) / path).stat().st_size
    except OSError:
        return None


def _size_label(n):
    if n is None:
        return "-"
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f}MB"
    if n >= 1024:
        return f"{n / 1024:.1f}KB"
    return f"{n}B"


def resolve_git_exe(explicit=None):
    return git_ship_env.resolve_git_exe(explicit)


def _flush():
    try:
        sys.stdout.flush()
    except Exception:
        pass


def _ask(input_fn, prompt):
    _flush()
    try:
        return input_fn(prompt)
    except EOFError:
        return "q"


def _yes(ans) -> bool:
    return (ans or "").strip().lower() in ("y", "yes")


def _force_utf8():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _stdin_is_console():
    """stdin이 진짜 콘솔인지.

    Windows CRT _isatty(= sys.stdin.isatty())는 NUL 같은 문자 디바이스에서도
    True를 반환해 리다이렉션을 못 가린다. 콘솔 판정은 GetConsoleMode로 한다."""
    if os.name != "nt":
        return sys.stdin.isatty()
    try:
        import ctypes
        import msvcrt
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        mode = ctypes.c_uint32()
        return bool(ctypes.windll.kernel32.GetConsoleMode(
            handle, ctypes.byref(mode)))
    except Exception:
        return sys.stdin.isatty()


def _noninteractive_requested() -> bool:
    """에이전트 세션 명시 플래그: conPTY 콘솔이 있어도 입력 대기를 금지한다.

    콘솔 핸들은 있는데 사람이 없는 에이전트 환경(Devin/Codex 원격 PTY)에서
    input()이 무한 대기하는 것을 막는다. AWX_NONINTERACTIVE=1로 설정한다."""
    return os.environ.get("AWX_NONINTERACTIVE", "").strip().lower() in ("1", "true", "yes", "on")


def _agent_session():
    return any(os.environ.get(name) for name in (
        "AWX_AGENT_SESSION", "CODEX_CI", "CODEX_THREAD_ID", "CODEX_SESSION_ID",
        "DEVIN", "DEVIN_SESSION_ID", "DEVIN_TASK_ID", "DEVIN_SUB_DEPTH"))


def _interactive_ok(args) -> bool:
    return (not (_noninteractive_requested()
                 or getattr(args, "non_interactive", False))
            and _stdin_is_console())


def _publish_allowed(non_interactive=False):
    return (os.environ.get("AWX_PUBLISH_APPROVED") == "1"
            or not (non_interactive or _noninteractive_requested() or _agent_session()))


# --------------------------------------- per-call invariant read cache
#
# [WHY 2026-10-25] wave17 프로파일 실측: test_git_ship_easy 한 판에서
# Git.run 1126 spawn(44.7s). 그 중 rev-parse --absolute-git-dir(100회),
# --abbrev-ref HEAD(68회), --show-toplevel(30회), remote get-url(16회)처럼
# 한 플로우 호출 안에서 답이 절대 안 바뀌는 읽기가 반복된다. 이 장식자는
# "한 번의 플로우 호출" 범위 안에서만 그 불변 읽기 결과를 g 인스턴스에
# 메모한다. HEAD sha(status/diff/ls-remote처럼 커밋·push·인덱스 쓰기 사이에
# 바뀌는 값)는 캐시하지 않고, 호출이 끝나면 원래 g.run을 복원한다.
# @{upstream}은 push -u가 바꿀 수 있지만 현재 모든 플로우는 push 전에만 읽고
# push 후 같은 호출 범위에서 다시 읽지 않는다(검증: cmd_status/resolve_range_args
# 모두 push 이전, cmd_verify는 upstream을 읽지 않음).

_INV_EXACT = {
    ("rev-parse", "--absolute-git-dir"),
    ("rev-parse", "--show-toplevel"),
    ("rev-parse", "--abbrev-ref", "HEAD"),
    ("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"),
    ("rev-parse", "--path-format=absolute", "--git-common-dir"),
}
_INV_PREFIX = (("remote", "get-url"), ("check-ref-format",))


def _inv_key(args, input_text):
    if input_text is not None:
        return None
    key = tuple(str(a) for a in args)
    if key in _INV_EXACT or any(key[:len(p)] == p for p in _INV_PREFIX):
        return key
    return None


def _inv_enter(g):
    """이 호출 범위에서 쓸 불변 읽기 캐시를 g.run 위에 얹는다(중첩 허용)."""
    st = getattr(g, "_easy_inv", None)
    if st is not None:
        st["depth"] += 1
        return
    orig = g.run
    cache = {}

    def run(args, timeout=git_ship.GIT_TIMEOUT, input_text=None):
        key = _inv_key(args, input_text)
        if key is None:
            return orig(args, timeout=timeout, input_text=input_text)
        if key not in cache:
            cache[key] = orig(args, timeout=timeout, input_text=input_text)
        return cache[key]

    g.run = run
    g._easy_inv = {"orig": orig, "depth": 1}


def _inv_exit(g):
    st = getattr(g, "_easy_inv", None)
    if st is None:
        return
    st["depth"] -= 1
    if st["depth"] <= 0:
        g.run = st["orig"]
        del g._easy_inv


def _inv_cached(fn):
    """첫 인자가 git_ship.Git인 플로우 진입점용. 호출 범위 안에서 불변 읽기만 재사용."""
    @functools.wraps(fn)
    def inner(g, *a, **kw):
        _inv_enter(g)
        try:
            return fn(g, *a, **kw)
        finally:
            _inv_exit(g)
    return inner


# ------------------------------------------------------- lease / status

def load_active_lease_paths(root, timeout=LEASE_TIMEOUT_S):
    """활성(live/active) lease의 targetPaths 모음. 확인 불가면 빈 집합+상태."""
    return git_ship.load_active_lease_paths(root, timeout)


def collect_changes(g):
    """porcelain -z -uall 변경 목록. [{'xy': ' M'|'??'|..., 'path': norm}].

    -uall: 추적 안 된 디렉터리를 통째로 'dir/'가 아니라 파일 단위로 풀어
    junk/lease/gitignore 판정이 파일별로 먹히게 한다."""
    out = g.out(["status", "--porcelain", "-z", "-uall"])
    parts = [p for p in out.split("\0") if p]
    entries, i = [], 0
    while i < len(parts):
        field = parts[i]
        i += 1
        xy, path = field[:2], field[3:]
        if xy[:1] in ("R", "C"):
            i += 1  # 이름바꾼 파일의 이전 경로 건너뛰기(새 경로만 취급)
        entries.append({"xy": xy, "path": _norm(path)})
    return entries


def _needs_add(entry):
    xy = entry["xy"]
    return xy == "??" or (len(xy) > 1 and xy[1] != " ")


def classify_changes(g, root, entries, lease_paths):
    """기본 후보(cand)와 기본 제외(excl=[(entry, 이유)])로 나눈다."""
    cand, excl = [], []
    ignored = git_ship.check_ignored(
        g, [e["path"] for e in entries if _needs_add(e)])
    for e in entries:
        if not _needs_add(e):
            continue  # 이미 올라간 상태는 '원래 올라가 있던 파일' 쪽에서 다룬다
        p = e["path"]
        st = e["xy"].strip() or "M"
        rule = next((rid for rid, fn in git_ship.JUNK_RULES if fn(p, st)), None)
        if p in lease_paths:
            excl.append((e, "에이전트 작업 중(lease)"))
        elif _name_hold(p):
            excl.append((e, "junk 규칙(" + _name_hold(p) + ")"))
        elif rule:
            excl.append((e, f"junk 규칙({rule})"))
        elif p.startswith(RUNTIME_PREFIXES):
            excl.append((e, "실행 산출물"))
        elif p in ignored:
            excl.append((e, ".gitignore 대상"))
        elif "D" in e["xy"]:
            cand.append(e)              # 삭제 대상은 읽을 파일이 없다
        else:
            size = _file_size(root, p)
            e["size"] = size
            if size is not None and size > git_ship.DEFAULT_MAX_MB * 1024 * 1024:
                excl.append((e, f"{git_ship.DEFAULT_MAX_MB:.0f}MB 초과({_size_label(size)})"))
            else:
                cand.append(e)
    return cand, excl


def parse_selection(text, count):
    """"1 3 5-9" -> {1,3,5,6,7,8,9}; '' -> 전부; q -> 'cancel'."""
    s = (text or "").strip().lower()
    if s in ("q", "quit", "x"):
        return "cancel"
    if s == "":
        return set(range(1, count + 1))
    picks = set()
    for tok in re.split(r"[\s,]+", s):
        if not tok:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", tok)
        if not m:
            raise ValueError(f"이해 못하는 입력: {tok}")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        lo, hi = min(a, b), max(a, b)
        if lo < 1 or hi > count:
            raise ValueError(f"번호 범위(1~{count}) 밖: {tok}")
        picks.update(range(lo, hi + 1))
    if not picks:
        raise ValueError("고른 파일이 없어요")
    return picks


def _git_process_running():
    """실행 중인 git.exe가 있는지. True/False, 확인 불가면 None."""
    try:
        if os.name == "nt":
            proc = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq git.exe", "/NH"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=10)
            if proc.returncode != 0:
                return None
            return "git.exe" in proc.stdout.lower()
        proc = subprocess.run(["pgrep", "-x", "git"],
                              capture_output=True, timeout=10)
        if proc.returncode == 2:
            return None
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return None


@_inv_cached
def check_stale_lock(g, threshold_s=DEFAULT_STALE_LOCK_S, proc_check=None):
    """index.lock의 방치 상태와 고아(orphan) 여부를 돌려준다.

    고아 = lock이 threshold_s 이상 방치 + 실행 중인 git 프로세스 없음.
    프로세스 확인이 불가(None)면 isOrphan은 False -- 모르면 절대 건드리지 않는다."""
    lock = git_ship.index_lock_path(g)
    info = {"present": False, "path": str(lock), "ageSeconds": None,
            "isStale": False, "gitProcessRunning": None, "isOrphan": False}
    if not lock.is_file():
        return info
    info["present"] = True
    try:
        st = lock.stat()
    except OSError:
        return info
    info["ageSeconds"] = round(time.time() - st.st_mtime, 1)
    info["sizeBytes"] = st.st_size
    info["isStale"] = info["ageSeconds"] >= threshold_s
    if info["isStale"]:
        running = (proc_check or _git_process_running)()
        info["gitProcessRunning"] = running
        info["isOrphan"] = running is False
    return info


def _offer_break_orphan(g, info, input_fn, out, stale_threshold_s, proc_check):
    """고아 index.lock을 사용자 승인(y) 뒤에만 삭제한다.
    True=해제해서 계속 진행, False=락 유지하고 안전 중단."""
    age = info.get("ageSeconds")
    age_txt = f"{age:g}" if isinstance(age, (int, float)) else "?"
    out(f"[경고] index.lock이 {age_txt}초 동안 남아있고, "
        "실행 중인 git.exe 프로세스가 없습니다.")
    out("(에이전트가 비정상 종료되어 락이 해제되지 못했을 수 있습니다)")
    _flush()
    if not _yes(_ask(input_fn,
                     "고아 락을 강제로 삭제하고 권한을 회수하여 "
                     "계속 진행할까요? (y/N) ")):
        out("락을 유지하고 중단해요. 잠깐 뒤 다시 시도하세요.")
        _flush()
        return False
    again = check_stale_lock(g, threshold_s=stale_threshold_s,
                             proc_check=proc_check)
    if not again["present"]:
        return True                       # 묻는 사이 상대가 정리했다
    if not again["isOrphan"]:
        out("지금은 git 프로세스가 보여요. 락은 그대로 두고 중단해요.")
        _flush()
        return False
    try:
        Path(info["path"]).unlink()
    except FileNotFoundError:
        return True
    except OSError:
        out("락 삭제에 실패했어요. 그대로 두고 중단해요.")
        _flush()
        return False
    out("고아 락을 해제했습니다. 작업을 계속 진행합니다.")
    _flush()
    return True


@_inv_cached
def wait_for_lock(g, out=print, sleep=None, wait_s=None, retries=None,
                  notify_interval_s=6.0, input_fn=None,
                  stale_threshold_s=DEFAULT_STALE_LOCK_S, proc_check=None):
    """index.lock이 풀릴 때까지 기다린다 (기본 30회*3초=최대 90초).

    대기 중엔 notify_interval_s마다 진행 상황을 알린다. 오래 방치된 고아
    락(git 프로세스 없음)이면 사용자 승인(y) 뒤에만 강제 해제한다 --
    input_fn이 없으면 절대 지우지 않는다."""
    sleep = time.sleep if sleep is None else sleep
    wait_s = EASY_LOCK_WAIT_S if wait_s is None else wait_s
    retries = EASY_LOCK_RETRIES if retries is None else retries
    lock = git_ship.index_lock_path(g)
    tries = 0
    next_notify = notify_interval_s
    while lock.is_file() and tries < retries:
        if tries == 0:
            out("에이전트가 git을 쓰는 중이라 기다려요 (index.lock 감지)...")
            _flush()
        info = check_stale_lock(g, threshold_s=stale_threshold_s,
                                proc_check=proc_check)
        if info["isOrphan"]:
            if input_fn is None:
                break                     # 비대화: 삭제 불가, 타임아웃 처리로
            return _offer_break_orphan(g, info, input_fn, out,
                                       stale_threshold_s, proc_check)
        tries += 1
        sleep(wait_s)
        elapsed = tries * wait_s
        if elapsed >= next_notify:
            out(f"[대기 중 {elapsed:g}초 경과] 다른 에이전트 git 작업 중... "
                "(취소: Ctrl+C)")
            _flush()
            next_notify += notify_interval_s
    if lock.is_file():
        info = check_stale_lock(g, threshold_s=stale_threshold_s,
                                proc_check=proc_check)
        if info["isOrphan"] and input_fn is not None:
            return _offer_break_orphan(g, info, input_fn, out,
                                       stale_threshold_s, proc_check)
        out("끝까지 lock이 안 풀렸어요. lock 파일은 지우지 않고 그대로 둡니다.")
        _flush()
        return False
    return True


def _git_path_batches(g, command, paths, out, input_fn=None, failures=None,
                      hold_all=False):
    plist = sorted(paths)

    def _why(err):
        return command[0] + (" pathspec 실패" if "pathspec" in err.lower()
                             else " 실패")

    for i in range(0, len(plist), ADD_CHUNK):
        chunk = plist[i:i + ADD_CHUNK]
        def attempt(batch):
            rc, _o, err = g.run(command + ["--"] + [":(literal)" + p for p in batch])
            if rc and "index.lock" in err and wait_for_lock(g, out):
                rc, _o, err = g.run(command + ["--"] + [":(literal)" + p for p in batch])
            return rc, err
        rc, err = attempt(chunk)
        if not rc:
            continue
        if failures is None or ("pathspec" not in err.lower() and not hold_all):
            raise git_ship.ShipError(git_ship.EXIT_ERROR, "git " + command[0] +
                                     " 실패: " + git_ship.sanitize(err))
        if len(chunk) == 1:
            failures[chunk[0]] = [_why(err)]
            continue
        # One repartition, then singleton probes; no recursive retries.
        half = max(1, len(chunk) // 2)
        for batch in (chunk[:half], chunk[half:]):
            if not batch:
                continue
            rc, err = attempt(batch)
            if not rc:
                continue
            if len(batch) == 1:
                failures[batch[0]] = [_why(err)]
                continue
            for path in batch:
                rc, err = attempt([path])
                if rc:
                    failures[path] = [_why(err)]


def _git_add(g, paths, out, input_fn=None, failures=None):
    _git_path_batches(g, ["add"], paths, out, input_fn, failures)


def _git_restore_staged(g, paths, out, input_fn=None, failures=None):
    _git_path_batches(g, ["restore", "--staged"], paths, out, input_fn,
                      failures, hold_all=True)


# ------------------------------------------------------ auto-hold rules

def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest_moved(root):
    """data/agent-handoff/**/moved-skills-manifest.json 전부 병합.

    반환 {'.agents/skills/<name>/<rel>': {'skill': name, 'rel': rel, 'sha256': sha}}
    -- rel은 '/' 정규화. 읽기 실패 파일은 건너뛴다. MAX_PATH를 넘는 등
    걸을 수 없는 폴더도 건너뛴다 (rglob은 FileNotFoundError를 삼키지 않음)."""
    moved = {}
    hand = Path(root) / "data" / "agent-handoff"
    if not hand.is_dir():
        return moved
    for dirpath, _dirs, files in os.walk(hand, onerror=lambda _e: None):
        if "moved-skills-manifest.json" not in files:
            continue
        p = Path(dirpath) / "moved-skills-manifest.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for skill, rec in data.items():
            for rel, sha in ((rec or {}).get("files") or {}).items():
                rel_n = str(rel).replace("\\", "/")
                moved[f".agents/skills/{skill}/{rel_n}"] = {
                    "skill": skill, "rel": rel_n, "sha256": sha}
    return moved


def _manifest_explained(root, moved, path):
    """삭제 경로가 닫힌 매니페스트 + data/agent-archive sha-일치 사본으로
    설명되면 True (그 삭제를 커밋에 넣어도 안전)."""
    rec = moved.get(path)
    if not rec:
        return False
    arc = Path(root) / "data" / "agent-archive" / "skills" / \
        rec["skill"] / rec["rel"]
    try:
        return arc.is_file() and _sha256_file(arc) == rec["sha256"]
    except OSError:
        return False


def _under_any_prefix(path, prefixes):
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def _referenced_skill_names(root):
    """live 참조되는 스킬명 + 코어 @skill keep 집합.

    - AGENTS.md/agents.md: bare name 등장 = live 참조 (archive 경로 언급 제외).
    - INDEX.md/SEMANTIC_INDEX.md: archive 항목(canonicalId+archive source)도
      이름을 포함하므로 `.agents/skills/<name>` live 경로만 참조로 센다.
    """
    names = set(CORE_KEEP_SKILLS)
    doc_parts = []
    index_parts = []
    for rel, sink in (("AGENTS.md", doc_parts), ("agents.md", doc_parts),
                      (".agents/skills/INDEX.md", index_parts),
                      (".agents/skills/SEMANTIC_INDEX.md", index_parts)):
        try:
            sink.append(
                (Path(root) / rel).read_text(
                    encoding="utf-8", errors="replace"))
        except OSError:
            pass
    doc_blob = "\n".join(doc_parts)
    index_blob = "\n".join(index_parts)
    candidates = set()
    for base in (Path(root) / ".agents" / "skills",
                 Path(root) / "data" / "agent-archive" / "skills"):
        try:
            candidates |= {d.name for d in base.iterdir() if d.is_dir()}
        except OSError:
            continue
    for n in candidates:
        live_docs = re.sub(
            r"(?:data/)?agent-archive/skills/" + re.escape(n), "", doc_blob)
        if n in live_docs or (".agents/skills/" + n) in index_blob:
            names.add(n)
    return names


def _name_hold(path):
    name = Path(path).name.lower()
    if name in {"$null", "nul", "con"} or (name.startswith("$") and "." not in name):
        return "셸 출력 파일명"
    if name.endswith(".bak") or ".bak-" in name:
        return "백업 사본"
    return None


def compute_auto_holds(root, g, cand, pre_rows, lease_paths):
    """Enter 자동 올리기에서 빼야 할 경로 -> [이유] dict.

    규칙 (질문 없이 자동, 목록만 출력):
      - 한 폴더에서 설명 안 되는 삭제가 BULK_DELETE_HOLD개 이상
      - AGENTS/INDEX가 live 참조하는 스킬의 SKILL.md 삭제, 코어 @skill 삭제
      - [AD] 인덱스엔 추가됐는데 디스크에 없음
      - 활성 lease 경로 (stage된 것도)"""
    holds = {}

    def add(path, why):
        holds.setdefault(path, []).append(why)

    moved = load_manifest_moved(root)
    deletes = sorted({e["path"] for e in cand if "D" in e["xy"]} |
                     {_norm(p) for st, p in pre_rows if st.startswith("D")})
    unexplained_by_dir = {}
    for p in deletes:
        if not _manifest_explained(root, moved, p):
            unexplained_by_dir.setdefault(
                p.rsplit("/", 1)[0] if "/" in p else ".", []).append(p)
    for paths in unexplained_by_dir.values():
        if len(paths) >= BULK_DELETE_HOLD:
            for p in paths:
                add(p, "설명 안 되는 대량 삭제(한 폴더 "
                    f"{BULK_DELETE_HOLD}개+)")

    ref_names = _referenced_skill_names(root)
    for p in deletes:
        parts = p.split("/")
        if len(parts) >= 4 and parts[0] == ".agents" \
                and parts[1] == "skills" \
                and parts[-1].upper() == "SKILL.MD" \
                and parts[2] in ref_names:
            add(p, "참조 중인 스킬의 SKILL.md 삭제")

    rows = [(e["xy"].strip(), e["path"]) for e in cand] + list(pre_rows)
    for st, p in rows:
        pn = _norm(p)
        why = _name_hold(pn)
        if why:
            add(pn, why)
        if "D" in st:
            pass                            # 삭제는 디스크에 없는 게 정상
        elif not (Path(root) / pn).exists():
            add(pn, "올라갔는데 디스크에 없음(AD)" if st == "A"
                else "파일 없음")
            continue
        else:
            size = _file_size(root, pn)
            if size is not None and size > git_ship.DEFAULT_MAX_MB * 1024 * 1024:
                add(pn, "10MB 초과")
        if _under_any_prefix(pn, lease_paths):
            add(pn, "에이전트 작업 중(lease)")
    for finding in git_ship.find_junk(g, git_ship.DEFAULT_MAX_MB):
        add(_norm(finding["path"]), "junk 규칙(" + finding["rule"] + ")")
    return holds


def build_auto_ship_selection(g, root, lease_paths, *, post_scan_holds=None,
                              dependency_groups=None):
    """Build Easy's read-only selection, including staged changes.

    Pass scan results as a mapping from paths to lists of hold reasons.
    Linked changed paths are deferred together through dependency_groups.
    The returned paths are normalized, unique, and exclude held paths.
    """
    entries = collect_changes(g)
    staged = git_ship.staged_name_status(g)
    candidates, excluded = classify_changes(g, root, entries, lease_paths)
    holds = compute_auto_holds(root, g, candidates, staged, lease_paths)
    for path, reasons in (post_scan_holds or {}).items():
        holds.setdefault(_norm(path), []).extend(reasons)

    ready = {entry["path"]: entry for entry in candidates}
    for status, path in staged:
        path = _norm(path)
        ready.setdefault(path, {"xy": status, "path": path})
    held = dict.fromkeys(holds, "")
    git_ship_scope.hold_dependent_paths(ready, held, dependency_groups)
    for path in sorted(held.keys() - holds.keys()):
        holds[path] = [held[path]]

    return {"candidates": candidates, "excluded": excluded, "staged": staged,
            "holds": holds, "paths": list(ready)}


# ------------------------------------------------------------- outputs

def _ab(n):
    return "?" if n is None else str(n)


@_inv_cached
def show_overview(g, root, out):
    st = git_ship.cmd_status(g, None)
    lease_paths, lease_state, lease_count = load_active_lease_paths(root)
    lock = "있음" if st["indexLock"]["present"] else "없음"
    lease_note = (f"{lease_count}건" if lease_state == "ok"
                      else f"확인 실패({lease_state})")
    out(f"브랜치: {st['branch']} | 바뀐 파일: {st['changedCount']} | "
        f"커밋 대기(stage): {st['stagedCount']} | "
        f"원격 대비 앞 {_ab(st['ahead'])} / 뒤 {_ab(st['behind'])} | "
        f"활성 lease: {lease_note} | index.lock: {lock}")
    return st, lease_paths


def _print_change_lists(cand, excl, out):
    if cand:
        out("바뀐 파일 (Enter=전부, 번호=일부 예: 1 3 5-9, q=취소):")
        for i, e in enumerate(cand[:29], 1):
            st = e["xy"].strip() or "M"
            out(f"  {i:>3}. [{st:>3}] {_size_label(e.get('size')):>8}  {e['path']}")
    if len(cand) > 29:
        out(f"  ... 외 {len(cand) - 29}개")
    if excl:
        out("기본 제외 (이유):")
        for e, why in excl[:29]:
            out(f"       {e['path']}  -- {why}")

    if len(excl) > 29:
        out(f"  ... 외 {len(excl) - 29}개")


_HOOK_RULE_HINTS = {
    "provider-key": "API 키 모양 문자열 (테스트용 가짜 키도 모양만 같으면 걸림)",
    "sensitive-assignment": "키·비밀번호 대입처럼 보이는 줄 (코드 오탐일 수 있음)",
    "binary-scan-unavailable": "글자로 못 읽는 파일 (바이너리·바로가기·특수 파일)",
    "credential-path": "비밀값이 들어가는 경로/파일 이름",
    "credential-or-database-path": "키·DB 확장자 파일",
    "private-profile": "비공개 설정 파일 이름",
    "runtime-data-path": "실행 데이터 경로 (data/, var/ 등)",
    "private-or-generated-path": "비공개·생성 폴더 (.secrets, build, models 등)",
    "invalid-index-path": "git 경로 형식 이상",
    "blob-size-limit": "2MB를 넘는 파일",
    "symlink-or-submodule": "심볼릭 링크/서브모듈",
    "unmerged-index": "합병 충돌이 남은 상태",
}


def _hook_hint(rule):
    hints = [_HOOK_RULE_HINTS.get(r.strip(), r.strip())
             for r in str(rule).split(",") if r.strip()]
    return "; ".join(hints) if hints else "알 수 없는 규칙"


def _explain(g, err, out):
    """영어 스택 대신 한 줄 한국어 원인 + 다음 행동."""
    if err.code == git_ship.EXIT_HOOK:
        out("커밋 전 비밀값 검사(pre-commit 훅)가 막았어요. 값은 보여 주지 않아요.")
        findings = (err.details or {}).get("hookFindings")
        if findings is None:
            try:
                guard = git_ship.run_staged_guard(g.root, g.exe)
                findings = git_ship.map_guard_findings(
                    g, guard.get("findings"))
            except git_ship.ShipError:
                findings = []
        for f in (findings or [])[:29]:
            out(f"  {f['path']}  규칙={f['rule']}  -- {_hook_hint(f['rule'])}")
        reason = (err.details or {}).get("reason")
        if reason:
            out(f"  검사기 상태: {reason}")
        out("해당 파일을 빼고 다시 고르거나, 메뉴 5번으로 올라간 파일을"
            " 내린 뒤 다시 시도하세요.")
    elif err.code == git_ship.EXIT_SECRET:
        out("비밀값처럼 보이는 내용이 발견돼 멈췄어요. 값은 보여 주지 않아요.")
        try:
            scan = git_ship.run_scan(g, staged=True)
            for f in [f for f in scan["findings"] if f["class"] == "real"][:29]:
                out(f"  {f['path']}  규칙={f['rule']}")
        except git_ship.ShipError:
            pass
        out("해당 파일에서 값을 지운 뒤 다시 시도하세요.")
    elif err.code == git_ship.EXIT_LOCK:
        out("다른 에이전트가 git을 쓰는 중이라 끝내지 못했어요. "
            "잠깐 뒤 다시 시도하세요.")
    elif err.code == git_ship.EXIT_POLICY:
        out(f"규칙상 거부됐어요: {err.message}")
    elif err.code == git_ship.EXIT_VERIFY:
        out(f"올린 뒤 원격과 맞지 않아요: {err.message}")
    else:
        out(f"오류가 났어요: {err.message}")


def _print_verify(res, out):
    if res["ok"]:
        out(f"원격과 같아요: {res['branch']} {res['head'][:12]}")
    elif not res["remoteReachable"]:
        out(f"원격에 연결하지 못했어요: {res['branch']} head={res['head'][:12]}")
    else:
        out(f"원격과 달라요: remote={res['remoteSha'] or '없음'} "
            f"head={res['head'][:12]}")
    if res.get("prUrl"):
        out(f"PR 만들기: {res['prUrl']}")


# ------------------------------------------------------------- actions

@_inv_cached
def status_flow(g, out):
    st = git_ship.cmd_status(g, None)
    out(f"브랜치: {st['branch']}  head: {st['head'][:12]}")
    out(f"원격: {st['upstream'] or '없음'}  앞: {st['ahead']}  뒤: {st['behind']}")
    out(f"커밋 대기(stage): {st['stagedCount']}  "
        f"바뀐 파일: {st['changedCount']}")
    lk = st["indexLock"]
    if lk["present"]:
        out(f"index.lock: 있음 (크기 {lk.get('sizeBytes')}B, "
            f"{lk.get('ageSeconds')}초 전)")
    else:
        out("index.lock: 없음")
    return 0


@_inv_cached
def verify_flow(g, out):
    res = git_ship.cmd_verify(g, SimpleNamespace(remote="origin"))
    _print_verify(res, out)
    return 0 if res["ok"] else git_ship.EXIT_VERIFY


@_inv_cached
def pending_main_flow(g, out=print):
    args = SimpleNamespace(source=git_ship.DEFAULT_MAIN_SOURCE, remote="origin")
    result = git_ship.cmd_pending_main(g, args)
    out(f"main에 올릴 코덱스 커밋: {result['pendingCount']}개")
    out("공통 조상: " + ("있음" if result["commonAncestor"] else "없음/확인 불가"))
    for commit in result["commits"][:5]:
        out(f"  {commit['sha12']} {commit['date']} {commit['subject']}")
    if not result["ok"]:
        out(result.get("reason", "원격 상태 확인이 필요해요."))
    return result


@_inv_cached
def release_main_flow(g, root, input_fn=input, out=print, plan_only=False):
    if not plan_only and collect_changes(g):
        if _yes(_ask(input_fn, "커밋 안 된 변경이 있어요. 먼저 3번 커밋+push를 할까요? [y/N]> ") or ""):
            code = commit_flow(g, root, input_fn, out, push=True)
            if code:
                return code
    pending_main_flow(g, out)
    args = SimpleNamespace(source=git_ship.DEFAULT_MAIN_SOURCE, remote="origin",
                           apply=False, expect_main=None)
    plan = git_ship.cmd_release_main(g, args)
    for name, gate in plan["gates"].items():
        out(f"{name}: {'통과' if gate['ok'] else '보류'} ({gate['reason']})")
    out(f"확인한 main: {plan['mainSha']}")
    if plan_only:
        out("비대화 환경: 계획만 표시했어요. 반영하려면 콘솔에서 7번을 선택하세요.")
        return 2
    if not plan["ok"]:
        out("게이트가 통과하지 않아 main 반영을 보류했어요.")
        return git_ship.EXIT_POLICY
    if not plan["pendingCount"]:
        out("이미 main에 모두 반영되어 있어요.")
        return 0
    if (_ask(input_fn, "올리려면 main 이라고 입력> ") or "").strip() != "main":
        out("취소했어요.")
        return 0
    previous = {key: os.environ.get(key) for key in ("AWX_PUBLISH_APPROVED", "AWX_RELEASE_MAIN_EXPECT")}
    try:
        os.environ["AWX_PUBLISH_APPROVED"] = "1"
        os.environ["AWX_RELEASE_MAIN_EXPECT"] = plan["mainSha"]
        args.apply = True
        args.expect_main = plan["mainSha"]
        result = git_ship.cmd_release_main(g, args)
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    if result.get("published"):
        out(f"main 반영 완료: {result['oldMain']} → {result['newMain']}")
        out("https://github.com/UnlimitedAbandonWare/AbandonWareAi/commits/main")
        out(f"되돌리기: git revert -m 1 {result['newMain']} 후 7번으로 다시 올리기")
    return 0


def _commit_args(message, apply):
    return SimpleNamespace(
        message=message, message2=None, apply=apply,
        skip_guard=False, reason="", max_mb=git_ship.DEFAULT_MAX_MB,
        lock_wait=git_ship.DEFAULT_LOCK_WAIT_S,
        lock_retries=git_ship.DEFAULT_LOCK_RETRIES)


def _push_args(apply):
    return SimpleNamespace(apply=apply, remote="origin", base=None,
                           skip_guard=False, reason="")


def _apply_push(g):
    """push --apply. 승인 env는 이 프로세스 안에서만 잠깐 켜고 기존 값을 복원한다."""
    previous = os.environ.get("AWX_PUBLISH_APPROVED")
    os.environ["AWX_PUBLISH_APPROVED"] = "1"
    try:
        return git_ship.cmd_push(g, _push_args(True))
    finally:
        if previous is None:
            os.environ.pop("AWX_PUBLISH_APPROVED", None)
        else:
            os.environ["AWX_PUBLISH_APPROVED"] = previous


def _offer_unstage(g, paths, input_fn, out):
    """커밋 실패 뒤 이번 실행에서 직접 올린 파일만 내릴지 묻는다.
    원래부터 stage돼 있던 파일은 절대 손대지 않는다."""
    if not paths:
        return
    if not _yes(_ask(input_fn,
                     f"이번에 올린 {len(paths)}개를 다시 내릴까요? (y/N) ")):
        out("올라간 파일은 그대로 둡니다.")
        return
    if not wait_for_lock(g, out, input_fn=input_fn):
        return
    try:
        _git_restore_staged(g, paths, out, input_fn=input_fn)
    except git_ship.ShipError as e:
        _explain(g, e, out)
        return
    out(f"{len(paths)}개를 내렸어요. 파일 내용은 그대로예요.")


def commit_flow(g, root, input_fn=input, out=print, push=False):
    try:
        return _commit_selection_flow(g, root, input_fn, out, push)
    except Exception as err:
        existing_sha = None
        last_file = Path(root) / LAST_SHIP_JSON
        if last_file.is_file():
            try:
                existing_sha = json.loads(last_file.read_text(encoding="utf-8")).get("commitSha")
            except (OSError, ValueError):
                existing_sha = None
        result = {"holds": {}, "excludedCount": 0, "excluded": [], "shipped": 0, "unstaged": [],
                  "commitSha": existing_sha, "pushed": False, "verified": None}
        code = _fail_ship(result, "verify", err, out, root)
        _write_last_ship(root, result)
        return code


def _commit_selection_flow(g, root, input_fn=input, out=print, push=False):
    """One selection; Enter includes safe staging, m preserves foreign staging."""
    rows = git_ship.staged_name_status(g)
    leases, state, _count = load_active_lease_paths(root)
    cand, excl = classify_changes(g, root, collect_changes(g), leases)
    _print_change_lists(cand, excl, out)
    if rows:
        target = Path(root) / "var/git-ship-easy/staged-foreign.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(f"[{st}] {p}" for st, p in rows) + "\n", encoding="utf-8")
        counts = {}; folders = {}
        for st, p in rows:
            counts[st] = counts.get(st, 0) + 1
            folder = p.split("/")[0] if "/" in p else "."
            folders[folder] = folders.get(folder, 0) + 1
        out(f"원래 올라가 있던 파일 {len(rows)}개 · 상태 {counts}")
        out("상위 폴더: " + str(dict(sorted(folders.items())[:10])))
        for st, p in rows[:10]:
            out(f"  [{st}] {p}")
        out(f"전체 목록: {target}")
    raw = (_ask(input_fn, "[Enter] 안전한 것 전부(자동 보류 적용)  [m] 내 파일만  [q] 취소 (번호 선택 가능)> ") or "").strip().lower()
    if raw == "q":
        out("취소했어요.")
        return 0
    paths = None
    if raw:
        try:
            picks = set(range(1, len(cand)+1)) if raw == "m" else parse_selection(raw, len(cand))
            if picks == "cancel":
                return 0
            paths = {cand[i-1]["path"] for i in picks}
        except ValueError as err:
            out(str(err))
            return git_ship.EXIT_POLICY
        if not paths:
            out("내 파일 중 커밋할 변경이 없어요. 기존 stage는 그대로예요.")
            return 0
    return auto_ship_flow(g, root, out=out, commit_only=not push, selected_paths=paths)


@_inv_cached
def unstage_flow(g, input_fn=input, out=print):
    """[5. 올라간 파일 내리기] stage만 취소한다. 작업 파일 내용은 그대로."""
    rows = git_ship.staged_name_status(g)
    if not rows:
        out("올라가 있는 파일이 없어요.")
        return 0
    out(f"올라가 있는 파일 {len(rows)}개 (내려도 파일 내용은 그대로):")
    for st, p in rows[:29]:
        out(f"  [{st}] {p}")
    if len(rows) > 29:
        out(f"  ... 외 {len(rows) - 29}개")
    if not _yes(_ask(input_fn, "전부 내릴까요? (y/N) ")):
        out("취소했어요.")
        return 0
    if not wait_for_lock(g, out, input_fn=input_fn):
        out("index.lock이 안 풀려 멈췄어요. 잠깐 뒤 다시 시도하세요.")
        return git_ship.EXIT_LOCK
    try:
        _git_restore_staged(g, [p for _st, p in rows], out, input_fn=input_fn)
    except git_ship.ShipError as e:
        _explain(g, e, out)
        return e.code
    out(f"{len(rows)}개를 내렸어요. 파일 내용은 그대로예요.")
    return 0


@_inv_cached
def push_flow(g, input_fn=input, out=print, push_fn=None, verify_fn=None):
    """[3. 커밋+push] 의 push 부분. push_fn/verify_fn은 테스트용 주입점."""
    branch = git_ship.current_branch(g)
    if branch in git_ship.PROTECTED_BRANCHES:
        out(f"{branch} 브랜치는 올리기를 하지 않아요 (git_ship 규칙).")
        return git_ship.EXIT_POLICY
    push_fn = push_fn or (lambda: _apply_push(g))
    verify_fn = verify_fn or (
        lambda: git_ship.cmd_verify(g, SimpleNamespace(remote="origin")))
    try:
        plan = git_ship.cmd_push(g, _push_args(False))  # 미리보기
    except git_ship.ShipError as e:
        _explain(g, e, out)
        return e.code
    pp = plan["push"]
    sc = pp["scanCounts"]
    out(f"올리기 미리보기: {pp['branch']} -> {pp['remote']} (범위 {pp['range']})")
    out(f"  비밀값 검사: real={sc['real']} fake={sc['fake']} word={sc['word']}")
    if pp.get("bigBlobWarnings"):
        out("  큰 파일 경고: " + ", ".join(pp["bigBlobWarnings"]))
    if not _yes(_ask(input_fn, f"origin/{branch} 로 진짜 올릴까요? (Y/N) ")):
        out("올리기를 취소했어요.")
        return 0
    if not wait_for_lock(g, out, input_fn=input_fn):
        out("index.lock이 안 풀려 올리기를 멈췄어요. "
            "커밋은 되어 있으니 메뉴 3으로 다시 올리세요.")
        return git_ship.EXIT_LOCK
    try:
        res = push_fn()
    except git_ship.ShipError as e:
        _explain(g, e, out)
        return e.code
    if res.get("push", {}).get("pushed"):
        pp2 = res["push"]
        out(f"올렸어요: remote={pp2['remoteSha'][:12]} "
            f"head={pp2['head'][:12]}")
    vres = verify_fn()
    _print_verify(vres, out)
    return 0 if vres.get("ok") else git_ship.EXIT_VERIFY


# ----------------------------------------------------------- auto ship

def _write_last_ship(root, record):
    """var/git-ship-easy/last-ship.json 에 이번 Enter 결과를 원자적·마스킹 기록한다."""
    try:
        git_ship_report.write_ship_receipt(root, dict(record))
    except OSError:
        pass


HOLDS_DUMP = "var/git-ship/last-holds.txt"


def _write_last_holds(root, holds):
    """자동 보류 전체 목록을 파일에 남긴다 (잘려도 전부 읽을 수 있게)."""
    try:
        t = Path(root) / HOLDS_DUMP
        t.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{p}  -- {'; '.join(whys)}"
                 for p, whys in sorted(holds.items())]
        t.write_text("\n".join(lines) + ("\n" if lines else ""),
                     encoding="utf-8")
        return HOLDS_DUMP
    except OSError:
        return None


def _hold_lines(holds, out, root=None, examples=3):
    if not holds:
        return
    out(f"자동 보류 {len(holds)}개 (이번 Enter에서 제외):")
    groups = {}
    for p, whys in sorted(holds.items()):
        groups.setdefault("; ".join(whys), []).append(p)
    for why, paths in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        out(f"  [{len(paths)}개] {why}")
        for p in paths[:examples]:
            out(f"    {p}")
        if len(paths) > examples:
            out(f"    ... 외 {len(paths) - examples}개")
    if root is not None:
        dump = _write_last_holds(root, holds)
        if dump:
            out(f"  전체 목록: {dump}")


def _remote_ahead(g, remote, branch):
    """원격 head가 우리 head를 포함해 앞서 있으면 remote sha, 아니면 None.

    fetch 없이 보는 판정: 로컬 upstream ref는 옛날일 수 있으므로
    ls-remote로 실제 원격 head를 본다. diverge(서로 다른 커밋)는
    '앞섬'이 아니라 push가 거절되며 그때 안내한다."""
    rsha = git_ship.ls_remote_sha(g, remote, branch)
    if not rsha:
        return None
    head = git_ship.head_sha(g)
    if rsha == head:
        return None
    rc, _o, _e = g.run(["merge-base", "--is-ancestor", head, rsha])
    return rsha if rc == 0 else None


def _rel_or_name(root, filename):
    """프로젝트 상대 경로만. 루트 밖이거나 해석 불가면 파일 이름만."""
    name = str(filename)
    try:
        rel = os.path.relpath(name, str(root))
    except (OSError, ValueError):
        return Path(name).name
    if rel.startswith(".."):
        return Path(name).name
    return _norm(rel)


def _fail_ship(result, step, err, out, root=None):
    result["failedStep"] = step
    message = err.message if isinstance(err, git_ship.ShipError) else type(err).__name__
    if root is not None and isinstance(err, OSError) and getattr(err, "filename", None):
        message += ": " + _rel_or_name(root, err.filename)
    for _rule, pattern in git_ship.PATTERNS:
        message = pattern.sub("[redacted]", message)
    message = re.sub(r"(?:pcsk_|sb_secret_)[A-Za-z0-9_-]+", "[redacted]", message)
    message = re.sub(r"(?i)(authorization|password|api[_-]?key|token|secret)\s*[:=]\s*[^\s,;]+", r"\1=[redacted]", message)
    result["error"] = git_ship.sanitize(message)
    out(f"실패 단계={step}: {result['error']}")
    return err.code if isinstance(err, git_ship.ShipError) else git_ship.EXIT_ERROR


def _ship_remote_urls(g, remote):
    urls = []
    for mode in ([], ["--push"]):
        lines = g.out(["remote", "get-url", *mode, "--all", "--", remote]).splitlines()
        if len(lines) != 1:
            raise git_ship.ShipError(git_ship.EXIT_POLICY, "remote-url-ambiguous")
        urls.append(lines[0])
    return tuple(urls)


def _local_bare_remote(g, root, urls):
    paths = []
    for url in urls:
        if url.lower().startswith("file:"):
            parsed = urlsplit(url)
            if parsed.netloc.lower() not in ("", "localhost") or parsed.query or parsed.fragment:
                return False
            url = url2pathname(parsed.path)
        elif "://" in url or "::" in url:
            return False
        path = (root / url).resolve()
        if not path.is_dir():
            return False
        paths.append(path)
    return (paths[0] == paths[1] and
            (g.try_out(["-C", str(paths[0]), "rev-parse", "--is-bare-repository"]) or "").strip() == "true")


def _ship_branch(g):
    ref = (g.try_out(["symbolic-ref", "--quiet", "HEAD"]) or "").strip()
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ""


def _one_click_env(g, root, remote, allow_local_remote, env_check, summary):
    env = env_check(root, git_exe=g.exe, remote=remote)
    summary["branch"] = env.get("branch")
    issues = env.get("issues") or []
    urls = None
    is_local = False
    allow_local = allow_local_remote or os.environ.get("AWX_SHIP_ALLOW_LOCAL_REMOTE") == "1"
    if allow_local and (env.get("ok") or (issues and all(row["code"] == "WRONG_REMOTE" for row in issues))):
        try:
            urls = _ship_remote_urls(g, remote)
            is_local = _local_bare_remote(g, root, urls)
        except (git_ship.ShipError, OSError, ValueError):
            pass  # Keep the environment check's original remediation.
    if not env.get("ok") and not is_local:
        summary["nextActions"] = [row["remediation"] for row in issues if row.get("remediation")]
        raise git_ship.ShipError(git_ship.EXIT_POLICY, ", ".join(row["code"] for row in issues) or "environment-blocked")
    if git_ship.repo_root(g).resolve() != root:
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "runner-repo-root-mismatch")
    urls = urls or _ship_remote_urls(g, remote)
    branch = _ship_branch(g)
    if not branch or branch.casefold() in git_ship.PROTECTED_BRANCHES:
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "work-branch-unavailable")
    summary["branch"] = branch
    if not is_local:
        summary["remoteUrl"] = urls[1]
    return urls, is_local


def _one_click_auth(g, root, remote, auth_check, summary):
    auth = auth_check(root, git_exe=g.exe, remote=remote)
    summary.update(authStatus=auth.get("status"), authHttpStatus=auth.get("http_status"))
    if not auth.get("ok"):
        if auth.get("remediation"):
            summary["nextActions"].append(auth["remediation"])
        message = " | ".join(filter(None, (auth.get("status"), auth.get("reason"))))
        raise git_ship.ShipError(git_ship.EXIT_POLICY, message or "CHECK_FAILED")


def _one_click_ownership(root, ownership, *, on_wait=None):
    own = (ownership(root) if on_wait is None else
           git_ship_concurrency.wait_for_ownership(root, ownership, on_wait=on_wait))
    if not own.get("ok"):
        raise git_ship.ShipError(git_ship.EXIT_POLICY, own.get("state") or "ownership-unavailable")
    return own


def _new_claim_holds(paths, own):
    lease = set(own.get("foreignLeasePaths", [])) | set(own.get("foreignScopeClaimPaths", []))
    coordinator = set(own.get("foreignCoordinatorClaimPaths", []))
    held = {}
    for path in paths:
        if git_ship_scope._overlaps(path, lease):
            held[path] = ["foreign-lease"]
        elif git_ship_scope._overlaps(path, coordinator):
            held[path] = ["coordinator-claim"]
    return held


def _one_click_scope(g, root, own, collect, summary):
    scope = collect(g, root, lease_paths=[*own.get("foreignLeasePaths", []),
                    *own.get("foreignScopeClaimPaths", [])],
                    coord_paths=own.get("foreignCoordinatorClaimPaths", []), max_mb=2.0)
    if not scope.get("ok"):
        raise git_ship.ShipError(git_ship.EXIT_POLICY, scope.get("reason") or "scope-unavailable")
    ready = {row["path"]: row for row in scope["ready"]}
    excluded = [(row["path"], row["reason"]) for row in scope["excluded"]]
    quarantined = [(row["path"], f"quarantined:{row['reason']}") for row in scope["quarantined"]]
    deferred = [(row["path"], row["reason"]) for row in scope["deferred"]]
    summary["quarantined"].update(quarantined)
    summary["excluded"] = excluded + quarantined
    summary["holds"].update((path, [reason]) for path, reason in deferred + quarantined)
    summary["remainingChanges"].extend([*ready, *summary["holds"]])
    leaks = scope["ignoredCoreLeaks"]
    summary["ignoredCoreLeaks"] = [row["path"] for row in leaks.get("leaks", [])]
    if leaks.get("warning") or leaks.get("ok") is None:
        summary["nextActions"].append("Git ignore 규칙에 가려진 코어 파일과 검사 상태를 확인하세요.")
    summary["scopeCounts"] = {**scope["counts"], "foreignStaging": sum(
        row["status"][0] not in (" ", "?") for row in scope["entries"])}
    return ready


def _one_click_scan(g, root, ready, scan, summary):
    hashes = git_ship_concurrency.hash_worktree_files(root, ready)
    clean = list(ready)
    while clean:
        result = scan(g, root, clean, max_mb=2.0)
        findings = [row for row in result.get("findings", []) if row["class"] == "real"]
        junk = result.get("junk", [])
        guard = result.get("guard", [])
        if result.get("reason") or (not result.get("ok") and not findings and not junk and not guard):
            raise git_ship.ShipError(git_ship.EXIT_SECRET, result.get("reason") or "isolated-scan-failed")
        blocked = {}
        for rows, prefix in ((findings, "secret-scan"), (junk, "junk-scan")):
            for row in rows:
                path = row["path"]
                if path not in clean:
                    raise git_ship.ShipError(git_ship.EXIT_SECRET, "isolated-scan-path-unresolved")
                blocked.setdefault(path, []).append(f"{prefix}:{row['rule']}")
        for row in guard:
            path = row["path"]
            if path not in clean:
                raise git_ship.ShipError(git_ship.EXIT_SECRET, "isolated-scan-path-unresolved")
            if path not in blocked:
                blocked[path] = [f"pre-commit-guard:{row['rule']}"]
        if not blocked:
            if len(result.get("findings", [])) >= git_ship.MAX_FINDINGS:
                raise git_ship.ShipError(git_ship.EXIT_SECRET, "isolated-scan-finding-limit")
            break
        summary["holds"].update(blocked)
        summary["quarantined"].update((path, "; ".join(reasons)) for path, reasons in blocked.items())
        summary["excluded"].extend((path, "; ".join(reasons)) for path, reasons in blocked.items())
        clean = [path for path in clean if path not in blocked]
    return clean, hashes


def _one_click_commit(g, root, paths, hashes, ready, commit, summary):
    message = git_ship_scope.generate_commit_message(
        paths, status_map={path: ready[path]["status"] for path in paths},
        domains={path: ready[path]["domain"] for path in paths},
    )
    result = commit(g, root, paths, hashes, message)
    reason = result.get("deferred")
    deferred_reasons = result.get("deferredReasons", {})
    for path in result.get("deferredPaths", []):
        summary["holds"].setdefault(path, []).append(deferred_reasons.get(path, "toctou-changed"))
    sha = result.get("sha") or result.get("commit") or result.get("committed")
    if sha:
        summary.update(commitSha=sha, localSha=sha)
    if not result.get("ok") and reason not in ("toctou-changed", "staged-or-unmerged"):
        code = {"index-lock": git_ship.EXIT_LOCK, "commit-failed": git_ship.EXIT_HOOK}.get(reason, git_ship.EXIT_ERROR)
        detail = result.get("detail")
        raise git_ship.ShipError(code, f"{reason or 'commit-failed'}" + (f" | {detail}" if detail else ""))
    committed = set(result.get("committedPaths", []))
    summary["shipped"] = len(committed)
    summary["domainCounts"] = dict(Counter(ready[path]["domain"] for path in committed))
    handled = committed | (set(paths) - set(result.get("deferredPaths", [])) if result.get("outcome") == "noop" else set())
    summary["remainingChanges"] = [path for path in summary["remainingChanges"] if path not in handled]


def _one_click_sync(g, root, remote, max_retries, is_local, sync, summary, *, approval=None):
    key = "AWX_PUBLISH_APPROVED"
    previous = os.environ.get(key)
    os.environ[key] = "1"
    try:
        baseline = {"expected_remote": approval.source} if approval is not None else {}
        result = sync(g, root, summary["branch"], remote=remote, head=summary["localSha"],
                      max_retries=max_retries, verify_api=not is_local, allow_projection=True, **baseline)
    except git_ship_sync.SyncFailure as exc:
        result = {**exc.fields, "ok": False, "status": exc.status, "reason": exc.reason}
    finally:
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous
    status = result.get("status")
    published = result.get("publishedOid")
    remote_sha = result.get("remoteCurrent", result.get("remoteBefore", summary["remoteSha"]))
    if status == "pushed" or result.get("pushAccepted") or "remoteAfter" in result:
        remote_sha = result.get("remoteAfter")
    verification = result.get("verification") or {}
    verified = (result.get("ok") and status in ("pushed", "noop") and bool(published)
                and remote_sha == published
                and result.get("localHeadPreserved") is not False
                and (is_local or (verification.get("ok") and not verification.get("skipped"))))
    pushed = (status == "pushed" or bool(result.get("pushAccepted"))
              or bool(published and result.get("remoteAfter") == published and status != "noop"))
    if status in ("pushed", "noop") and not verified:
        status = "verify-incomplete"
    summary.update(status=status, verified=bool(verified),
                   pushed=pushed,
                   remoteSha=remote_sha,
                   localSha=result.get("localHeadAfter") or result.get("localHead") or summary["localSha"],
                   pushMode=result.get("pushMode") or ("noop" if status == "noop" else None),
                   pushAttempts=result.get("pushAttempts", 0))
    for key in ("projection", "localHeadPreserved", "backoffSleeps", "candidateOid", "publishedOid", "verification"):
        if key in result:
            summary[key] = result[key]
    if not verified:
        summary["nextActions"].extend(result.get("steps") or ["로컬 커밋을 유지한 상태에서 원격 설정과 실패 사유를 확인하세요."])
        reason = result.get("reason") or status or "sync-failed"
        detail = result.get("error")
        code = git_ship.EXIT_VERIFY if status == "verify-incomplete" else git_ship.EXIT_ERROR
        raise git_ship.ShipError(code, f"{reason}" + (f" | {detail}" if detail else ""))


def _one_click_outcomes(summary):
    status = summary["status"]
    if summary["verified"]:
        publication = "verified-remote"
    elif summary["pushed"] or status == "verify-incomplete":
        publication = "unverified-remote"
    elif summary["commitSha"]:
        publication = "local-commit-only"
    else:
        publication = "not-published"

    outcome = publication if publication != "not-published" else status
    if summary["scopeInspected"] and not summary["planOnly"]:
        if summary["holds"] and not summary["shipped"]:
            outcome = "blocked-only"
        elif summary["holds"] and summary["verified"]:
            outcome = "partial-ship"
        elif status == "noop" and summary["verified"]:
            was_published = (summary["commitSha"] or summary["localSha"] != summary["remoteSha"]
                             or summary["remoteAtScope"] != summary["remoteSha"])
            outcome = "already-published-candidate" if was_published else "noop"
    return outcome, publication


def _one_click_finish(root, summary, out, code, *, live_foreign_lock=False):
    excluded = {path for path, _ in summary["excluded"]}
    held = set(summary["holds"])
    quarantined = set(summary["quarantined"])
    # Preserve both legacy lists while counting each quarantined path once.
    summary["excludedCount"] = len(excluded)
    summary["uniqueScopeCounts"] = {"excluded": len(excluded - quarantined), "held": len(held - quarantined),
                                    "quarantined": len(quarantined), "total": len(excluded | held)}
    summary["outcome"], summary["publicationStatus"] = _one_click_outcomes(summary)
    summary["partialShip"] = summary["outcome"] == "partial-ship"
    if summary["holds"]:
        summary["nextActions"].append("보류된 파일의 사유를 확인한 뒤 소유 에이전트와 반영 범위를 조정하세요.")
    if summary["failedStep"] and not summary["nextActions"] and not summary.get("lockFailure"):
        summary["nextActions"].append("실패 단계의 사유를 확인한 뒤 다시 실행하세요.")
    if not summary["planOnly"] and root.is_dir():
        try:
            git_ship_report.write_ship_receipt(root, summary, live_foreign_lock=live_foreign_lock)
        except OSError:
            summary["receiptError"] = "receipt-write-failed"
            summary["shipOutcome"] = summary["outcome"]
            summary["outcome"] = "receipt-write-failed"
            summary["nextActions"].append("last-ship.json의 쓰기 권한을 확인하세요.")
            if not code:
                summary.update(failedStep="report", error="receipt-write-failed")
                code = git_ship.EXIT_ERROR
    try:
        out("[8/8] 모든 단계 처리 완료 — 최종 반영 보고서를 출력합니다.")
        git_ship_report.print_final_summary(summary, out=out)
        out(f"[결과] {summary['outcome']} · 게시: {summary['publicationStatus']}")
        if summary["scopeInspected"]:
            counts = summary["uniqueScopeCounts"]
            out(f"[범위] 제외 {counts['excluded']}개 / 보류 {counts['held']}개 / "
                f"격리 {counts['quarantined']}개 (총 {counts['total']}개)")
    except OSError:
        pass
    return code


def _lock_seconds(name, default):
    try:
        seconds = float(os.environ.get(name, default))
    except ValueError:
        return default
    return seconds if math.isfinite(seconds) and seconds >= 0 else default


def _one_click_wait_for_locks(root, locks, emit, summary):
    slice_s = _lock_seconds("AWX_SHIP_LOCK_SLICE_S", 30.0)
    max_wait_s = _lock_seconds("AWX_SHIP_LOCK_MAX_WAIT_S", 180.0)
    started = time.monotonic()
    next_report = started
    recovered = []
    elapsed = 0.0

    def on_wait(diag):
        nonlocal next_report
        now = time.monotonic()
        if now < next_report:
            return
        next_report = now + 5.0
        path, pid, stage = (diag.get(key) or "미확인" for key in ("lockPath", "ownerPid", "ownerStage"))
        if diag.get("category") == "active_owner":
            emit(f"[대기] 다른 Git 작업({path}, PID {pid}, 단계: {stage})이 진행 중입니다 — "
                 f"종료 후 자동으로 이어서 실행합니다... (경과 {now - started:.1f}s)")
        else:
            emit(f"[대기] 작업 잠금({path}) 해제를 확인하고 있습니다... (경과 {now - started:.1f}s)")

    while True:
        lock = git_ship_concurrency.ShipLock(root, timeout_s=max(0.0, min(slice_s, max_wait_s - elapsed)))
        if hasattr(lock, "configure"):
            lock.configure(on_wait=on_wait, wait_report_interval_s=5.0, stage="lock", mode="one-click")
        try:
            locks.enter_context(lock)
        except git_ship_concurrency.ShipLockTimeout as exc:
            recovered.extend(getattr(lock, "recovered_orphans", None) or [])
            diag = getattr(exc, "diagnostics", None) or git_ship_concurrency.inspect_locks(root)
            if exc.lock_path or exc.category:
                diag = {**diag, "lockPath": exc.lock_path or diag.get("lockPath"),
                        "category": exc.category or diag.get("category")}
            elapsed = time.monotonic() - started
            if (diag.get("category") == "active_owner" and diag.get("ownerPid") not in (None, os.getpid())
                    and slice_s > 0 and elapsed < max_wait_s):
                continue
            summary["lockFailure"] = {**diag, "waitedSeconds": round(elapsed, 3)}
            raise
        recovered.extend(getattr(lock, "recovered_orphans", None) or [])
        if recovered:
            summary["recoveredOrphanLocks"] = recovered
            paths = ", ".join(f"{item['lockPath']}, PID {item['deadPid']}" for item in recovered)
            emit(f"[복구] 비정상 종료된 이전 잠금 기록({paths})을 안전하게 복구했습니다.")
        return lock, elapsed + (getattr(lock, "waited_s", 0.0) or 0.0)


def _update_ship_stage(lock, stage):
    if lock is not None and hasattr(lock, "update_stage"):
        lock.update_stage(stage)


def _ls_remote_sha_bounded(g, root, remote, branch, *, retries=2, delay_s=1.0):
    limit = max(0, int(retries))
    for attempt in range(limit + 1):
        try:
            return git_ship_sync._ls_remote_sha(g, root, remote, branch)
        except git_ship_sync.SyncFailure as exc:
            if exc.reason != "remote-unreachable" or attempt >= limit:
                raise
            time.sleep(max(0.0, float(delay_s)))


def one_click_ship_flow(g, root, *, plan_only=False, out=print, remote="origin",
                        allow_local_remote=False, max_retries=3, env_check_fn=None,
                        auth_check_fn=None, ownership_fn=None, scope_fn=None, scan_fn=None,
                        commit_fn=None, sync_fn=None, non_interactive=False, approval=None, result_out=None) -> int:
    """Ship scoped core changes using an isolated index and verified remote sync."""
    root = Path(root).resolve()
    summary = {"root": str(root), "planOnly": plan_only, "status": "plan" if plan_only else "error",
               "scopeInspected": False,
               "holds": {}, "excluded": [], "quarantined": {}, "remainingChanges": [], "nextActions": [],
               "shipped": 0, "domainCounts": {}, "commitSha": None, "pushed": False,
               "verified": None, "failedStep": None, "error": ""}
    step = "env"
    code = 0
    env_check = env_check_fn or git_ship_env.check_environment
    ownership = ownership_fn or functools.partial(git_ship_concurrency.load_unified_ownership, allow_writer_fence=True)
    seen_fence = set()
    publish_allowed = plan_only or _publish_allowed(non_interactive)
    harness_seams = (auth_check_fn is not None or sync_fn is not None) and not non_interactive and not _agent_session()

    def _emit(text):
        try:
            out(git_ship_report.redact_text(text, root=root))
            if out is print:
                sys.stdout.flush()
        except OSError:
            pass

    def on_fence_wait(own):
        owner = own.get("fenceOwner") or {}
        key = (owner.get("pid"), owner.get("pidStart"))
        if key not in seen_fence:
            seen_fence.add(key)
            _emit(f"[대기] 코디네이터 작업(PID {owner.get('pid', '미확인')})이 쓰기 잠금을 보유하고 있습니다 — "
                  "해제 후 자동으로 이어서 실행합니다...")

    with ExitStack() as locks:
        lock = None
        lock_acquired = bool(plan_only)
        try:
            _emit("[1/8] Git 자동 반영 작업을 시작합니다 — 저장소 및 실행 환경을 확인합니다...")
            urls, is_local = _one_click_env(g, root, remote, allow_local_remote, env_check, summary)
            if not is_local and not publish_allowed and not harness_seams:
                step = "approval"
                summary["nextActions"].append("AWX_PUBLISH_APPROVED=1 승인 후 다시 실행하세요.")
                raise git_ship.ShipError(git_ship.EXIT_POLICY, "publish-approval-required")
            summary["localSha"] = git_ship.head_sha(g)
            _emit(f"[2/8] 저장소 확인 완료(브랜치: {summary['branch']}) — GitHub 인증 및 원격 상태를 확인합니다...")
            auth_check = auth_check_fn or git_ship_env.check_github_auth
            if not is_local:
                step = "auth"
                _one_click_auth(g, root, remote, auth_check, summary)
            try:
                summary["remoteSha"] = git_ship_sync._ls_remote_sha(g, root, remote, summary["branch"])
            except git_ship_sync.SyncFailure as exc:
                haystack = " ".join(
                    str(part or "") for part in (
                        getattr(exc, "status", None),
                        getattr(exc, "reason", None),
                        (getattr(exc, "fields", None) or {}).get("error"),
                    )
                ).lower()
                if re.search(r"auth|401|403|429|rate[-_ ]?limit|too many requests", haystack):
                    raise
            except git_ship.ShipError:
                pass
            step = "lock"
            if not plan_only:
                _emit("[3/8] 작업 잠금(ship.lock, daily.lock) 상태를 확인합니다...")
                lock, waited_s = _one_click_wait_for_locks(root, locks, _emit, summary)
                lock_acquired = True
                if waited_s > 0:
                    _emit(f"[3/8] 앞선 작업 종료 확인 및 잠금 획득 완료({waited_s:.1f}s) — "
                          "저장소·원격 기준선을 재확인합니다.")
                    step = "env"
                    previous_urls, was_local = urls, is_local
                    urls, is_local = _one_click_env(g, root, remote, allow_local_remote, env_check, summary)
                    if not is_local and not publish_allowed and not harness_seams:
                        step = "approval"
                        summary["nextActions"].append("AWX_PUBLISH_APPROVED=1 승인 후 다시 실행하세요.")
                        raise git_ship.ShipError(git_ship.EXIT_POLICY, "publish-approval-required")
                    if not is_local and (was_local or urls != previous_urls):
                        step = "auth"
                        _one_click_auth(g, root, remote, auth_check, summary)
                else:
                    _emit("[3/8] 작업 잠금 획득 완료.")
            step = "ownership"
            _emit("[4/8] 다른 에이전트 작업 충돌(리스·코디네이터 클레임) 및 원격 기준선을 확인합니다...")
            _update_ship_stage(lock, step)
            own = _one_click_ownership(root, ownership, on_wait=on_fence_wait)
            step = "remote"
            _update_ship_stage(lock, step)
            local_sha = git_ship.head_sha(g)
            remote_sha = _ls_remote_sha_bounded(
                g, root, remote, summary["branch"], retries=2 if max_retries > 0 else 0)
            relation = "동일" if local_sha == remote_sha else ("SHA 다름" if remote_sha else "원격 브랜치 없음")
            summary.update(localSha=local_sha, remoteSha=remote_sha, remoteAtScope=remote_sha,
                           remoteComparison=relation)
            step = "scope"
            _update_ship_stage(lock, step)
            _emit("[5/8] 반영 가능한 핵심 소스를 탐색하고 제외·보호 규칙을 검사합니다...")
            ready = _one_click_scope(g, root, own, scope_fn or git_ship_scope.collect_and_classify, summary)
            if approval is not None:
                approval.check_base(g, remote_sha)
                ready = approval.select(ready)
            summary["scopeInspected"] = True
            counts = summary["scopeCounts"]
            _emit(f"[5/8] 탐색 완료 — 반영 가능 {counts['ready']}개, 보류 {counts['deferred']}개, "
                  f"대량삭제 격리 {counts['quarantined']}개, 제외 {counts['excluded']}개.")
            if plan_only:
                summary["domainCounts"] = dict(Counter(row["domain"] for row in ready.values()))
                _print_one_click_preview(summary, _emit)
            else:
                step = "scan"
                _update_ship_stage(lock, step)
                if ready:
                    _emit("[6/8] 격리 인덱스 보안 검사 및 안전한 커밋을 진행합니다...")
                clean, hashes = _one_click_scan(g, root, ready, scan_fn or git_ship_concurrency.scan_in_isolated_index, summary)
                if clean:
                    step = "ownership"
                    holds = _new_claim_holds(clean, _one_click_ownership(root, ownership))
                    summary["holds"].update(holds)
                    clean = [path for path in clean if path not in holds]
                if approval is not None:
                    approval.require_paths(clean)
                if clean:
                    step = "commit"
                    _update_ship_stage(lock, step)
                    _commit_one_click_paths(g, root, remote, urls, is_local, env_check, ownership,
                                            clean, hashes, ready, commit_fn, summary, approval=approval)
                else:
                    _emit("[6/8] 새로 커밋할 핵심 변경이 없습니다...")
                step = "ownership"
                _update_ship_stage(lock, step)
                _emit("[7/8] GitHub 푸시 및 원격 브랜치·트리 정합성을 검증합니다...")
                _one_click_ownership(root, ownership)
                step = "push"
                _update_ship_stage(lock, step)
                _check_ship_refs(g, root, remote, urls, is_local, env_check, summary)
                if approval is not None and not clean:
                    approval.check_base(g, remote_sha)
                _one_click_sync(g, root, remote, max_retries, is_local, sync_fn or git_ship_sync.sync_and_push, summary,
                                approval=approval)
                step = "report"
                _update_ship_stage(lock, step)
        except git_ship_concurrency.ShipLockTimeout as exc:
            code, step = git_ship.EXIT_LOCK, "lock"
            summary["error"] = str(exc).partition(":")[0] or "ship-lock-timeout"
            failure = summary.get("lockFailure") or getattr(exc, "diagnostics", None) or {}
            summary["lockFailure"] = failure
            _emit("[3/8] " + git_ship_report.format_lock_failure(failure, root=root))
        except git_ship_concurrency.GitConcurrencyError as exc:
            code, summary["error"] = git_ship.EXIT_ERROR, exc.reason
            if exc.reason == "ship-lock-permission-denied":
                code, step = git_ship.EXIT_LOCK, "lock"
                failure = exc.details.get("diagnostics") or exc.details
                summary["lockFailure"] = failure
                _emit("[3/8] " + git_ship_report.format_lock_failure(failure, root=root))
        except git_ship.ShipError as exc:
            code = exc.code
            step = "verify" if step == "push" and code == git_ship.EXIT_VERIFY else step
            summary["error"] = git_ship_env.sanitize_error(exc.message, root=root)
        except git_ship_sync.SyncFailure as exc:
            code, summary["error"] = git_ship.EXIT_ERROR, exc.reason
        except git_ship_scope.ScopeError as exc:
            code, summary["error"] = git_ship.EXIT_ERROR, exc.reason
        except (OSError, ValueError, RuntimeError) as exc:
            code, summary["error"] = git_ship.EXIT_ERROR, type(exc).__name__
        if code:
            summary["failedStep"] = step
        if not plan_only and not lock_acquired:
            if step == "lock":
                lock_contended = True
            else:
                try:
                    lock_contended = git_ship_concurrency.inspect_locks(root).get("category") in (
                        "active_owner", "sharing_violation", "lingering_child_handle")
                except OSError:
                    lock_contended = True
        else:
            lock_contended = False
        code = _one_click_finish(root, summary, _emit, code, live_foreign_lock=lock_contended)
        if result_out is not None:
            result_out.update(summary)
        return code


def _check_ship_refs(g, root, remote, urls, is_local, env_check, summary):
    env = env_check(root, git_exe=g.exe, remote=remote)
    if not env.get("ok"):
        issues = [issue for issue in env.get("issues", []) if not (is_local and issue["code"] == "WRONG_REMOTE")]
        if issues or not env.get("issues"):
            summary["nextActions"].extend(issue["remediation"] for issue in issues if issue.get("remediation"))
            raise git_ship.ShipError(git_ship.EXIT_POLICY, ", ".join(issue["code"] for issue in issues) or "environment-blocked")
    if (_ship_branch(g) != summary["branch"] or git_ship.head_sha(g) != summary["localSha"]
            or _ship_remote_urls(g, remote) != urls):
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "branch-head-or-remote-changed")


def _commit_one_click_paths(g, root, remote, urls, is_local, env_check, ownership,
                            clean, hashes, ready, commit, summary, *, approval=None):
    def recheck(paths):
        _check_ship_refs(g, root, remote, urls, is_local, env_check, summary)
        if approval is not None:
            approval.check_base(g, approval.source)
            approval.require_paths(paths)
        holds = _new_claim_holds(paths, _one_click_ownership(root, ownership))
        if holds:
            summary["holds"].update(holds)
            raise git_ship.ShipError(git_ship.EXIT_POLICY, "ownership-changed-before-commit")

    if approval is not None:
        commit = functools.partial(git_ship_concurrency.safe_commit_paths, before_commit=recheck,
                                   approved_blobs=approval.blobs, dependency_groups=[tuple(clean)])
        hashes = approval.hashes
    elif commit is None:
        commit = functools.partial(git_ship_concurrency.safe_commit_paths, before_commit=recheck)
    else:
        recheck(clean)
    _one_click_commit(g, root, clean, hashes, ready, commit, summary)
    if approval is not None and summary["shipped"] != len(clean):
        raise git_ship.ShipError(git_ship.EXIT_POLICY, "approved-content-changed")


def _print_one_click_preview(summary, out):
    n = summary["scopeCounts"]
    out(f"원클릭 미리보기 · 준비 {n['ready']}개 · 보류 {n['deferred']}개 · "
        f"외부 stage {n['foreignStaging']}개 · CRLF {n['crlfOnly']}개 · "
        f"격리 {n['quarantined']}개 · 제외 {n['excluded']}개 · "
        f"무시된 코어 {len(summary['ignoredCoreLeaks'])}개 · 원격 {summary['remoteComparison']}")


def auto_ship_flow(g, root, input_fn=input, out=print, push_fn=None,
                   verify_fn=None, commit_only=False, selected_paths=None, *, one_click=False):
    """Hold unsafe paths, commit selected bytes, and persist every exit."""
    if one_click:
        return one_click_ship_flow(_OneClickGit(str(root), g.exe), root, out=out)
    return _legacy_auto_ship_flow(g, root, input_fn, out, push_fn, verify_fn, commit_only, selected_paths)


@_inv_cached
def _legacy_auto_ship_flow(g, root, input_fn, out, push_fn, verify_fn, commit_only, selected_paths):
    result = {"holds": {}, "excludedCount": 0, "excluded": [], "shipped": 0,
              "stagedThenHeld": 0, "unstaged": [], "commitSha": None,
              "pushed": False, "verified": None, "failedStep": None, "error": ""}
    step = "verify"
    try:
        branch = git_ship.current_branch(g)
        step = "lock"
        if not wait_for_lock(g, out):
            raise git_ship.ShipError(git_ship.EXIT_LOCK, "index.lock 대기 실패")
        step = "collect"
        entries = collect_changes(g)
        rows = git_ship.staged_name_status(g)
        pre = {_norm(p) for _st, p in rows}
        step = "lease"
        leases, state, _count = load_active_lease_paths(root)
        if state == "error":
            raise git_ship.ShipError(git_ship.EXIT_POLICY, "lease 상태 확인 실패")
        step = "classify"
        cand, excl = classify_changes(g, root, entries, leases)
        result["excludedCount"] = len(excl)
        result["excluded"] = [
            {"path": item[0]["path"], "reason": item[1]}
            for item in excl[:200]
            if isinstance(item, tuple) and len(item) == 2
            and isinstance(item[0], dict) and "path" in item[0]
        ]
        step = "holds"
        holds = compute_auto_holds(root, g, cand, rows, leases)
        if selected_paths is not None:
            holds = {p: w for p, w in holds.items() if p in selected_paths}
            cand = [e for e in cand if e["path"] in selected_paths]
        result["holds"] = holds
        def unstage(paths):
            failures = {}
            _git_restore_staged(g, paths, out, failures=failures)
            holds.update(failures)
            result["unstaged"].extend(p for p in paths if p not in failures)
            out(f"보류된 {len(paths)-len(failures)}개를 인덱스에서만 뺐어요 (파일 내용은 그대로).")
        step = "restore"
        held = sorted(pre & set(holds))
        if held:
            unstage(held)
        step = "add"
        ship = [e["path"] for e in cand if e["path"] not in holds]
        added = set()
        if ship:
            failures = {}
            _git_add(g, ship, out, failures=failures)
            holds.update(failures)
            added = set(ship) - set(failures)
        scope = {_norm(p) for _st, p in git_ship.staged_name_status(g)} - set(holds)
        if selected_paths is not None:
            scope &= set(selected_paths)
        if scope:
            # Candidate index also excludes a held path whose unstage failed.
            step = "scan"
            with git_ship._commit_index(g, sorted(scope)):
                scan = git_ship.run_scan(g, staged=True)
                for finding in scan["findings"]:
                    if finding["class"] == "real":
                        holds.setdefault(finding["path"], []).append("비밀값 검사: " + finding["rule"])
                step = "guard"
                guard = git_ship.run_staged_guard(g.root, g.exe)
                findings = git_ship.map_guard_findings(g, guard.get("findings"))
                if guard.get("ok") is not True and not findings:
                    raise git_ship.ShipError(git_ship.EXIT_HOOK, "검사기 확인 실패: " + str(guard.get("reason") or "unknown"))
                for finding in findings:
                    if finding["path"] not in scope:
                        raise git_ship.ShipError(git_ship.EXIT_HOOK, "검사 경로 확인 실패")
                    holds.setdefault(finding["path"], []).append("pre-commit 가드: " + finding["rule"])
            step = "restore"
            blocked = sorted(scope & set(holds))
            if blocked:
                unstage(blocked)
                result["stagedThenHeld"] = len(added & set(blocked))
            scope -= set(holds)
        _hold_lines(holds, out, root=root)
        if scope:
            step = "commit"
            msg = "chore: 자동 올리기 " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            try:
                res = git_ship.cmd_commit(g, _commit_args(msg, True), paths=sorted(scope))
            except git_ship.ShipError as err:
                if err.code == git_ship.EXIT_SECRET:
                    step = "scan"
                elif err.code == git_ship.EXIT_HOOK:
                    step = "guard"
                raise
            result["commitSha"] = res["sha"]
            result["shipped"] = res["fileCount"]
            out(f"커밋했어요: {res['sha'][:12]}  파일 {res['fileCount']}개")
        else:
            out("커밋할 변경이 없어요.")
        remaining = len(git_ship.staged_name_status(g))
        out(f"남은 stage: {remaining}개")
        if commit_only:
            return dict(result, sha=result["commitSha"], remainingStaged=remaining)
        step = "push"
        st = git_ship.cmd_status(g, None)
        remote_ahead = _remote_ahead(g, "origin", branch)
        if (st["behind"] or 0) > 0 or remote_ahead:
            raise git_ship.ShipError(git_ship.EXIT_VERIFY, "원격이 앞서 있어요. 올리기를 보류했어요.")
        if branch in git_ship.PROTECTED_BRANCHES:
            raise git_ship.ShipError(git_ship.EXIT_POLICY, f"{branch} 브랜치는 올리기를 하지 않아요")
        if st["ahead"] == 0 and not result["commitSha"]:
            step = "verify"
            vres = (verify_fn or (lambda: git_ship.cmd_verify(g, SimpleNamespace(remote="origin"))))()
        else:
            pres = (push_fn or (lambda: _apply_push(g)))()
            result["pushed"] = bool(pres.get("push", {}).get("pushed"))
            if result["pushed"]:
                out("올렸어요: push 완료")
            step = "verify"
            vres = (verify_fn or (lambda: git_ship.cmd_verify(g, SimpleNamespace(remote="origin"))))()
        result["verified"] = bool(vres.get("ok"))
        _print_verify(vres, out)
        if not result["verified"]:
            raise git_ship.ShipError(git_ship.EXIT_VERIFY, "원격 SHA가 로컬 HEAD와 다르거나 확인 실패")
        return 0
    except Exception as err:
        return _fail_ship(result, step, err, out, root)
    finally:
        _write_last_ship(root, result)


def run_menu_action(g, root, ans, input_fn=input, out=print):
    """메뉴 선택 하나 실행. 반환 'quit'이면 끝내기."""
    if ans == "1":
        return status_flow(g, out)
    if ans == "2":
        return commit_flow(g, root, input_fn, out)
    if ans == "3":
        return commit_flow(g, root, input_fn, out, push=True)
    if ans == "4":
        return verify_flow(g, out)
    if ans == "5":
        return unstage_flow(g, input_fn, out)
    if ans == "6":
        return pending_main_flow(g, out)
    if ans == "7":
        return release_main_flow(g, root, input_fn, out)
    if ans == "":
        return auto_ship_flow(g, root, input_fn, out, one_click=True)
    if ans in ("0", "q"):
        return "quit"
    out("0~7 중에서 고르세요.")
    return None


# -------------------------------------------------------------- menu

def plan_only(root, git_exe, out=print):
    """첫 화면 + 기본 제외 목록 + Enter 자동 올리기 미리보기.
    stage/commit/push는 0 -- git에 아무것도 쓰지 않는다."""
    g = git_ship.Git(str(root), git_exe)
    st, lease_paths = show_overview(g, root, out)
    selection = build_auto_ship_selection(g, root, lease_paths)
    out("== 미리보기 (plan-only: stage/commit/push 없음) ==")
    _print_change_lists(selection["candidates"], selection["excluded"], out)
    staged = selection["staged"]
    if staged:
        out("이미 올라가 있는 파일:")
        for st_code, p in staged[:29]:
            out(f"  [{st_code}] {p}")
    if len(staged) > 29:
        out(f"  ... 외 {len(staged) - 29}개")
    ready = set(selection["paths"])
    ship_count = sum(entry["path"] in ready for entry in selection["candidates"])
    kept_staged = sum(1 for _s, p in staged if _norm(p) in ready)
    drop_staged = len(staged) - kept_staged
    out(f"== Enter 미리보기: 커밋될 {ship_count + kept_staged}개 "
        f"(신규 {ship_count} + 기존 stage {kept_staged}) · "
        f"보류 {len(selection['holds'])}개 · 인덱스에서 뺄 {drop_staged}개 · "
        f"push 대상 {st['branch']} (앞 {_ab(st['ahead'])} / "
        f"뒤 {_ab(st['behind'])}) ==")
    _hold_lines(selection["holds"], out)
    return 0


def build_arg_parser():
    p = argparse.ArgumentParser(prog="git_ship_easy.py")
    p.add_argument("--root", default=".")
    p.add_argument("--git-exe", default=None)
    p.add_argument("--plan-only", action="store_true",
                   help="첫 화면과 기본 제외 목록만 출력하고 종료")
    p.add_argument("--auto", action="store_true", help="콘솔 없이 자동 올리기")
    p.add_argument("--one-click", action="store_true", help="코어 변경을 안전하게 커밋하고 원격에 반영")
    p.add_argument("--interactive", action="store_true", help="대화형 콘솔 메뉴 열기")
    p.add_argument("--menu", choices=("6", "7"), help="6 조회 / 7 반영 (비대화 환경에서는 계획만)")
    p.add_argument("--non-interactive", "-NonInteractive", dest="non_interactive",
                   action="store_true",
                   help="입력 대기 없이 종료(exit 2) — AWX_NONINTERACTIVE=1과 동일")
    git_tools_cli.add_subcommands(p)
    return p


class _OneClickGit(git_ship.Git):
    def run(self, args, timeout=git_ship.GIT_TIMEOUT, input_text=None):
        proc = git_ship_env._run(self.exe, self.root, ["--no-optional-locks", *map(str, args)],
                                 timeout=timeout, input_text=input_text)
        return proc.returncode, proc.stdout, proc.stderr


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    _force_utf8()
    root = os.path.abspath(args.root)
    explicit_git = args.git_exe if args.git_exe is not None else os.environ.get("AWX_GIT_EXE")
    try:
        git_exe = resolve_git_exe(explicit_git)
        if explicit_git and git_ship_env._run(git_exe, None, ["--version"]).returncode != 0:
            raise OSError("explicit Git executable failed")
    except (OSError, subprocess.TimeoutExpired):
        print("GIT_UNAVAILABLE: --git-exe 또는 AWX_GIT_EXE 실행 파일을 확인하세요.")
        return git_ship.EXIT_POLICY
    if args.command:
        return git_tools_cli.dispatch(args, git_exe)
    if args.one_click:
        return one_click_ship_flow(_OneClickGit(root, git_exe), root, plan_only=args.plan_only,
                                   non_interactive=args.non_interactive)
    if args.menu:
        g = git_ship.Git(root, git_exe)
        try:
            if args.menu == "6":
                return 0 if pending_main_flow(g)["ok"] else git_ship.EXIT_POLICY
            return release_main_flow(g, root, plan_only=args.plan_only or _agent_session() or not _interactive_ok(args))
        except git_ship.ShipError as e:
            print(f"main 반영 확인 실패: {e.message}")
            return e.code
    if args.plan_only:
        try:
            return plan_only(root, git_exe)
        except git_ship.ShipError as e:
            print(f"git 상태를 읽지 못했어요: {e.message}")
            return e.code
    if args.auto:
        g = git_ship.Git(root, git_exe)
        if not _publish_allowed(args.non_interactive):
            try:
                urls = _ship_remote_urls(g, "origin")
            except git_ship.ShipError as e:
                print(e.message)
                return e.code
            if not _local_bare_remote(g, Path(root), urls):
                print("publish-approval-required: AWX_PUBLISH_APPROVED=1")
                return git_ship.EXIT_POLICY
        return auto_ship_flow(g, root, input_fn=lambda _p: "")
    if _agent_session() or not _interactive_ok(args):
        print(USAGE)
        return 2
    g = git_ship.Git(root, git_exe)
    try:
        show_overview(g, root, print)
    except git_ship.ShipError as e:
        print(f"git 상태를 읽지 못했어요: {e.message}")
        return e.code
    while True:
        print()
        print("  Enter = 자동 올리기(커밋+push+확인)   0/q = 끝내기")
        print("  1. 상태 보기   2. 커밋하기   3. 커밋 + push(올리기)")
        print("  4. 원격과 맞는지 확인   5. 올라간 파일 내리기(내용은 그대로)")
        print("  6. main에 올릴 커밋 보기   7. main에 올리기(merge 커밋 + push)")
        ans = (_ask(input, "선택> ") or "").strip()
        try:
            if run_menu_action(g, root, ans, input, print) == "quit":
                break
        except git_ship.ShipError as e:
            _explain(g, e, print)
    print("끝냈어요.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
