"""pex gitstate - git-backed process-state store (orphan worktree, no caller mutation).

Public API:
  ensure_store(repo, store_dir=None, branch="proc-state") -> {"store","repo","branch","created"}
      Guarantees <store_dir> is a git worktree of <repo> checked out on <branch>
      (orphan, no shared history). Missing branch -> `git worktree add --orphan -b`
      (git >= 2.42) else detached add + `git switch --orphan` + clean, then a
      bootstrap commit (README/.gitattributes/.gitignore). Existing store must
      resolve to itself, sit on <branch>, share the repo common dir and own a
      git-dir/index different from the caller's. Refuses when <store_dir>
      resolves inside the repo working tree.
  normalize(snap) -> snap   deterministic copy: procs sorted by (name,pid),
      conns by (lport,pid), cpu_pct rounded to nearest 5, rss_mb to nearest 10,
      meta.elapsed_ms dropped.
  commit_state(snap, repo, store_dir=None, message=None, diff_summary=None)
      -> {"commit":sha|None,"files":[...],"branch":...,"unchanged":bool}.
      Writes hosts/<host>/{snapshot.json,tree.txt,ports.txt}, appends
      history.ndjson, `git -C store add hosts`, commit as pex <pex@localhost>.
      Identical normalized snapshot -> no write/history/commit, commit=None.
  log(store_dir, n=20) -> [{commit,date,subject}]
  show(store_dir, rev) -> persisted normalized snapshot dict.

Isolation: every git call uses explicit `-C`, a 20s timeout and a child env
stripped of GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE/GIT_COMMON_DIR/
GIT_OBJECT_DIRECTORY/GIT_CONFIG_* (values never logged). No checkout/reset/
push/--force is ever run in the caller repo; writes happen only inside the
dedicated store worktree behind store/.pex.lock (O_EXCL, 30s stale).
CLI: gitstate.py <ensure-store|commit-state|log|show|normalize> ... (--help ok)
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

GIT_TIMEOUT_S = 20
LOCK_STALE_S = 30
_STRIP_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
              "GIT_OBJECT_DIRECTORY")


class GitStateError(RuntimeError):
    """Refusal/failure with an error_class tag (schema|permission|crash)."""

    def __init__(self, detail, error_class="crash"):
        super().__init__(str(detail)[:300])
        self.error_class = error_class


# --- git plumbing -------------------------------------------------------------
def _clean_env():
    env = dict(os.environ)
    for key in list(env):
        if key in _STRIP_ENV or key.startswith("GIT_CONFIG"):
            env.pop(key, None)
    return env


def _git(where, *args, check=True):
    """Run `git -C <where> <args>`; never prints env values or raw commands."""
    try:
        cp = subprocess.run(["git", "-C", str(where), *args],
                            capture_output=True, text=True, timeout=GIT_TIMEOUT_S,
                            env=_clean_env())
    except subprocess.TimeoutExpired:
        raise GitStateError("git timeout", "timeout")
    except OSError as exc:
        raise GitStateError("git unavailable (%s)" % type(exc).__name__, "crash")
    if check and cp.returncode != 0:
        raise GitStateError("git %s failed exit %d: %s"
                            % (args[0], cp.returncode, (cp.stderr or "").strip()[:200]))
    return cp


def _git_out(where, *args):
    return _git(where, *args).stdout.strip()


def _git_version():
    try:
        out = subprocess.run(["git", "--version"], capture_output=True, text=True,
                             timeout=GIT_TIMEOUT_S, env=_clean_env()).stdout
        parts = [int(p) for p in out.split()[2].split(".")[:2] if p.isdigit()]
        return tuple(parts)
    except Exception:  # noqa: BLE001
        return (0, 0)


def _repo_top(repo):
    top = _git_out(repo, "rev-parse", "--show-toplevel")
    if not top:
        raise GitStateError("not a git work tree", "schema")
    return Path(top).resolve()


def _abs_git_dir(where):
    return Path(_git_out(where, "rev-parse", "--path-format=absolute",
                         "--absolute-git-dir")).resolve()


def _common_dir(where):
    return Path(_git_out(where, "rev-parse", "--path-format=absolute",
                         "--git-common-dir")).resolve()


def _verify_store(store, repo, branch):
    """Store must be its own toplevel, sit on <branch>, share the repo common
    dir and use a git-dir/index different from the caller repo's."""
    if Path(_git_out(store, "rev-parse", "--show-toplevel")).resolve() != store:
        raise GitStateError("store toplevel mismatch", "schema")
    if _git_out(store, "symbolic-ref", "HEAD") != "refs/heads/" + branch:
        raise GitStateError("store not on %s" % branch, "schema")
    if _common_dir(store) != _common_dir(repo):
        raise GitStateError("store belongs to a different repository", "schema")
    if _abs_git_dir(store) == _abs_git_dir(repo):
        raise GitStateError("store shares the caller git-dir", "schema")


def _default_store(repo_top):
    env_dir = os.environ.get("PEX_STATE_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    return (repo_top / ".." / ".." / "worktrees" / "pex-proc-state").resolve()


def _bootstrap(store):
    (store / "README.md").write_text(
        "# pex proc-state\n\nOrphan branch holding pex process snapshots.\n"
        "Files: hosts/<host>/{snapshot.json,tree.txt,ports.txt,history.ndjson}.\n"
        "Written by proc-toolkit/pex/gitstate; do not edit by hand.\n",
        encoding="utf-8", newline="\n")
    (store / ".gitattributes").write_text("* text=lf\n", encoding="utf-8", newline="\n")
    (store / ".gitignore").write_text(".pex.lock\n", encoding="utf-8", newline="\n")
    _git(store, "add", "README.md", ".gitattributes", ".gitignore")
    _git(store, "-c", "user.name=pex", "-c", "user.email=pex@localhost",
         "commit", "-m", "pex: bootstrap proc-state")


def ensure_store(repo, store_dir=None, branch="proc-state"):
    repo = Path(repo).resolve()
    repo_top = _repo_top(repo)
    store = Path(store_dir).resolve() if store_dir else _default_store(repo_top)
    if store == repo_top or repo_top in store.parents:
        raise GitStateError("store_dir resolves inside the repo working tree", "schema")
    if store.exists() and any(store.iterdir()):
        if not (store / ".git").exists():
            raise GitStateError("store path is a non-store nonempty dir", "schema")
        _verify_store(store, repo, branch)
        return {"store": str(store), "repo": str(repo_top),
                "branch": branch, "created": False}
    store.parent.mkdir(parents=True, exist_ok=True)
    branch_exists = _git(repo, "show-ref", "--verify", "--quiet",
                         "refs/heads/" + branch, check=False).returncode == 0
    if branch_exists:
        _git(repo, "worktree", "add", str(store), branch)
    elif _git_version() >= (2, 42):
        _git(repo, "worktree", "add", "--orphan", "-b", branch, str(store))
    else:
        _git(repo, "worktree", "add", "--detach", str(store))
        _git(store, "switch", "--orphan", branch)
        _git(store, "rm", "-rf", "--cached", ".", check=False)
        for item in list(store.iterdir()):
            if item.name == ".git":
                continue
            if item.is_dir():
                import shutil
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)
    _verify_store(store, repo, branch)
    created = not branch_exists
    has_head = _git(store, "rev-list", "--max-count=1", "HEAD",
                    check=False).returncode == 0
    if created or not has_head:
        _bootstrap(store)
    return {"store": str(store), "repo": str(repo_top),
            "branch": branch, "created": created}


# --- normalize ----------------------------------------------------------------
def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _round_step(v, step):
    return round(float(v) / step) * step if _num(v) else v


def normalize(snap):
    if not isinstance(snap, dict):
        raise GitStateError("snapshot must be a mapping", "schema")
    out = copy.deepcopy(snap)
    for p in out.get("procs") or []:
        if isinstance(p, dict):
            p["cpu_pct"] = _round_step(p.get("cpu_pct"), 5)
            p["rss_mb"] = _round_step(p.get("rss_mb"), 10)
    procs = [p for p in (out.get("procs") or []) if isinstance(p, dict)]
    procs.sort(key=lambda p: (str(p.get("name") or "").lower(),
                              p.get("pid") if isinstance(p.get("pid"), int) else 0,
                              str(p.get("uid") or "")))
    out["procs"] = procs
    conns = [c for c in (out.get("conns") or []) if isinstance(c, dict)]
    conns.sort(key=lambda c: (c.get("lport") if isinstance(c.get("lport"), int) else 1 << 31,
                              c.get("pid") if isinstance(c.get("pid"), int) else 0,
                              str(c.get("proto") or ""), str(c.get("laddr") or "")))
    out["conns"] = conns
    if isinstance(out.get("meta"), dict):
        out["meta"].pop("elapsed_ms", None)
    return out


def _canon(obj):
    return (json.dumps(obj, ensure_ascii=True, sort_keys=True, indent=2) + "\n")


# --- renderers (tree/ports lanes by path, local fallbacks) --------------------
def _load_lane(name):
    path = Path(__file__).resolve().parent.parent / name / ("%s.py" % name)
    if path.is_file():
        try:
            spec = importlib.util.spec_from_file_location("pex_%s" % name, path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception:  # noqa: BLE001 - sibling lane must not break gitstate
            pass
    return None


def _render_tree(snap):
    mod = _load_lane("tree")
    if mod is not None:
        try:
            return mod.render_text(mod.build_tree(snap)) + "\n"
        except Exception:  # noqa: BLE001
            pass
    lines = ["%s %s %sMB" % (p.get("pid"), p.get("name") or "?", p.get("rss_mb"))
             for p in sorted(snap.get("procs") or [],
                             key=lambda p: (str(p.get("name") or "").lower(),
                                            p.get("pid") or 0))]
    return "\n".join(lines) + ("\n" if lines else "")


def _render_ports(snap):
    mod = _load_lane("ports")
    rows = None
    if mod is not None:
        try:
            rows = mod.ports(snap)
        except Exception:  # noqa: BLE001
            rows = None
    if rows is None:
        rows = sorted(snap.get("conns") or [],
                      key=lambda c: (c.get("lport") or 0, c.get("pid") or 0))
    lines = []
    for r in rows:
        lines.append("%s %s:%s %s pid=%s %s"
                     % (r.get("proto") or "?", r.get("laddr") or "?",
                        r.get("lport"), r.get("state") or "-",
                        r.get("pid"), r.get("name") or ""))
    return "\n".join(lines) + ("\n" if lines else "")


def _summary(norm, prev, diff_summary):
    if diff_summary:
        return str(diff_summary)[:120]
    mod = _load_lane("diff")
    if mod is not None and isinstance(prev, dict):
        try:
            s = mod.diff(prev, norm).get("summary")
            if s:
                return str(s)[:120]
        except Exception:  # noqa: BLE001
            pass
    return "%d procs %d conns" % (len(norm.get("procs") or []),
                                  len(norm.get("conns") or []))


# --- lock ---------------------------------------------------------------------
class _Lock:
    def __init__(self, store):
        self.path = store / ".pex.lock"
        self.fd = None

    def __enter__(self):
        for _ in range(2):
            try:
                self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode("ascii"))
                return self
            except FileExistsError:
                try:
                    stale = time.time() - self.path.stat().st_mtime > LOCK_STALE_S
                except OSError:
                    stale = True
                if stale:
                    self.path.unlink(missing_ok=True)
                    continue
                raise GitStateError("store lock held", "permission")
        raise GitStateError("store lock held", "permission")

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
        self.path.unlink(missing_ok=True)
        return False


# --- commit/log/show ----------------------------------------------------------
def _host_dir(store, snap):
    host = str(snap.get("host") or socket.gethostname())
    if "/" in host or "\\" in host or host in ("", ".", ".."):
        raise GitStateError("bad host name", "schema")
    return host, store / "hosts" / host


def commit_state(snap, repo, store_dir=None, message=None, diff_summary=None):
    info = ensure_store(repo, store_dir)
    store = Path(info["store"])
    branch = info["branch"]
    norm = normalize(snap)
    host, hdir = _host_dir(store, norm)
    rel = lambda n: "hosts/%s/%s" % (host, n)
    with _Lock(store):
        _verify_store(store, Path(info["repo"]), branch)
        snap_path = hdir / "snapshot.json"
        payload = _canon(norm)
        prev = None
        if snap_path.is_file():
            old = snap_path.read_text(encoding="utf-8")
            if old == payload:
                return {"commit": None, "files": [], "branch": branch,
                        "unchanged": True}
            try:
                prev = json.loads(old)
            except ValueError:
                prev = None
        summary = _summary(norm, prev, diff_summary)
        hdir.mkdir(parents=True, exist_ok=True)
        snap_path.write_text(payload, encoding="utf-8", newline="\n")
        (hdir / "tree.txt").write_text(_render_tree(norm), encoding="utf-8",
                                       newline="\n")
        (hdir / "ports.txt").write_text(_render_ports(norm), encoding="utf-8",
                                        newline="\n")
        hist = {"taken_at": norm.get("taken_at"),
                "count": len(norm.get("procs") or []),
                "summary": summary, "loops": []}
        with (hdir / "history.ndjson").open("a", encoding="utf-8",
                                            newline="\n") as fh:
            fh.write(json.dumps(hist, ensure_ascii=True, sort_keys=True) + "\n")
        subject = message or "pex(%s): %s" % (host, summary)
        _git(store, "add", "hosts")
        cp = _git(store, "-c", "user.name=pex", "-c", "user.email=pex@localhost",
                  "commit", "-m", subject, check=False)
        if cp.returncode != 0:
            if "nothing to commit" in (cp.stdout + cp.stderr):
                return {"commit": None, "files": [], "branch": branch,
                        "unchanged": True}
            raise GitStateError("git commit failed exit %d: %s"
                                % (cp.returncode, (cp.stderr or "").strip()[:200]))
        sha = _git_out(store, "rev-parse", "HEAD")
    files = [rel("snapshot.json"), rel("tree.txt"), rel("ports.txt"),
             rel("history.ndjson")]
    return {"commit": sha, "files": files, "branch": branch, "unchanged": False}


def log(store_dir, n=20):
    store = Path(store_dir).resolve()
    n = int(n) if isinstance(n, int) or str(n).isdigit() else 20
    cp = _git(store, "log", "-n", str(max(1, n)),
              "--pretty=format:%H%x1f%cI%x1f%s", check=False)
    if cp.returncode != 0:
        return []
    out = []
    for line in cp.stdout.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 3:
            out.append({"commit": parts[0], "date": parts[1],
                        "subject": parts[2]})
    return out


def _pick_host(store, rev):
    cp = _git(store, "ls-tree", "--name-only", "%s:hosts" % rev, check=False)
    dirs = sorted(l.rstrip("/") for l in cp.stdout.splitlines() if l.strip())
    if not dirs:
        raise GitStateError("rev %s has no hosts/" % rev, "schema")
    me = socket.gethostname()
    return me if me in dirs else dirs[0]


def show(store_dir, rev):
    store = Path(store_dir).resolve()
    rev = str(rev or "HEAD")
    host = _pick_host(store, rev)
    cp = _git(store, "show", "%s:hosts/%s/snapshot.json" % (rev, host),
              check=False)
    if cp.returncode != 0:
        raise GitStateError("no snapshot at %s" % rev, "schema")
    try:
        return json.loads(cp.stdout)
    except ValueError:
        raise GitStateError("stored snapshot malformed", "schema")


# --- CLI ----------------------------------------------------------------------
def _emit_error(klass, detail):
    print(json.dumps({"ok": False, "error_class": str(klass),
                      "detail": str(detail)[:300]}, ensure_ascii=True))


def main(argv=None):
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("ensure-store")
    s.add_argument("--repo", required=True)
    s.add_argument("--store")
    s.add_argument("--branch", default="proc-state")
    s = sub.add_parser("commit-state")
    s.add_argument("--repo", required=True)
    s.add_argument("--store")
    s.add_argument("--from", dest="from_path", required=True)
    s.add_argument("-m", dest="message")
    s = sub.add_parser("log")
    s.add_argument("--store", required=True)
    s.add_argument("-n", type=int, default=20)
    s = sub.add_parser("show")
    s.add_argument("rev")
    s.add_argument("--store", required=True)
    s = sub.add_parser("normalize")
    s.add_argument("--from", dest="from_path", required=True)
    args = p.parse_args(argv)
    if not args.cmd:
        p.print_help()
        return 0
    try:
        if args.cmd == "ensure-store":
            out = ensure_store(args.repo, args.store, args.branch)
        elif args.cmd == "commit-state":
            snap = json.loads(Path(args.from_path).read_text(encoding="utf-8-sig"))
            out = commit_state(snap, args.repo, args.store,
                               message=args.message)
        elif args.cmd == "log":
            out = log(args.store, args.n)
        elif args.cmd == "show":
            out = show(args.store, args.rev)
        else:
            snap = json.loads(Path(args.from_path).read_text(encoding="utf-8-sig"))
            out = normalize(snap)
        print(json.dumps(out, ensure_ascii=True, sort_keys=True))
        return 0
    except GitStateError as exc:
        _emit_error(exc.error_class, exc)
        return 0
    except (OSError, ValueError) as exc:
        _emit_error("schema", "%s" % type(exc).__name__)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
