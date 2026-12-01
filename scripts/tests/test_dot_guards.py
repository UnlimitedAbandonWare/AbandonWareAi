"""Self-checks for the dot-guard tools — offline fixtures only.

Covers: runtime_launcher_classify verdicts on synthetic process tables,
restart_approval grant/check/consume/expiry through the real CLI,
safe_apply_patch 3-way conflict + STALE_BASE + foreign-hunk preservation on a
throwaway git repo, and deploy_stage_report stage ladder + session filter.

Run: python -B scripts/tests/test_dot_guards.py
Exit 0 = all checks behaved as expected; 1 = a check disagreed.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOW = int(time.time() * 1000)


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rlc = load("runtime_launcher_classify", "scripts/runtime_launcher_classify.py")
dsr = load("deploy_stage_report", "scripts/deploy_stage_report.py")
sap = load("safe_apply_patch", "scripts/safe_apply_patch.py")


def check(label, got, want):
    ok = got == want
    print(("PASS" if ok else "FAIL"), label,
          "" if ok else "(got=%r want=%r)" % (got, want))
    return ok


def proc(pid, ppid, name, cmd, age_s=60):
    return {"pid": pid, "ppid": ppid, "name": name, "cmd": cmd,
            "ms": NOW - age_s * 1000}


MAIN_CHAIN = [
    proc(100, 101, "java.exe",
         "java -cp build --server.port=18180 --awx.runtime.role=dev "
         "--awx.runtime.run-id=awx-chat-runtime-aa --spring.profiles.active=local,meta-display"),
    proc(101, 102, "java.exe", "java org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.7"),
    proc(102, 103, "java.exe", "java org.gradle.launcher.GradleMain bootRun --no-daemon"),
    proc(103, 0, "cmd.exe", 'cmd /c "gradlew.bat" bootRun --no-daemon'),
]

results = []

# ---- W1: runtime_launcher_classify -------------------------------------
v = rlc.classify(18180, [100], MAIN_CHAIN, NOW)
results.append(check("classify MAIN_LAUNCHER", (v["verdict"], v["exitCode"]),
                     ("MAIN_LAUNCHER", 0)))

v = rlc.classify(18180, [], MAIN_CHAIN, NOW)
results.append(check("classify NONE", (v["verdict"], v["exitCode"]), ("NONE", 0)))

second = [proc(300, 0, "java.exe",
             "java --server.port=18180 --awx.runtime.role=verify "
             "--awx.runtime.run-id=second-18180-ff --local-llm.enabled=false")]
v = rlc.classify(18180, [300], second, NOW)
results.append(check("classify SECOND_INSTANCE", (v["verdict"], v["exitCode"]),
                     ("SECOND_INSTANCE", 3)))

foreign = MAIN_CHAIN + [proc(200, 0, "powershell.exe",
                           "powershell -File scripts/start_rag_stack.ps1 "
                           "-MetaDisplay -ForceRestart", age_s=30)]
v = rlc.classify(18180, [100], foreign, NOW)
results.append(check("classify FOREIGN_RESTART", (v["verdict"], v["exitCode"]),
                     ("FOREIGN_RESTART", 3)))
results.append(check("foreign count", len(v["foreignLaunchers"]), 1))

# counter-case: a read-only -CheckOnly status probe must NOT count as foreign
checkonly = MAIN_CHAIN + [proc(201, 0, "powershell.exe",
                             "powershell -File scripts/start_rag_stack.ps1 -CheckOnly",
                             age_s=30)]
v = rlc.classify(18180, [100], checkonly, NOW)
results.append(check("CheckOnly not foreign", v["verdict"], "MAIN_LAUNCHER"))

weird = [proc(400, 0, "something.exe", "C:\\tools\\something.exe --serve")]
v = rlc.classify(18180, [400], weird, NOW)
results.append(check("classify UNKNOWN", (v["verdict"], v["exitCode"]), ("UNKNOWN", 2)))

# ---- W2: restart_approval ----------------------------------------------
TOOL_RA = ROOT / "scripts" / "restart_approval.py"


def ra(tmp, *argv):
    r = subprocess.run([sys.executable, "-B", str(TOOL_RA), "--dir", str(tmp), *argv],
                       capture_output=True, text=True)
    return r.returncode


with tempfile.TemporaryDirectory() as tmp:
    results.append(check("ra missing ->4", ra(tmp, "check", "--task", "t1"), 4))
    results.append(check("ra grant ->0", ra(tmp, "grant", "--task", "t1", "--by", "devin"), 0))
    results.append(check("ra check ->0", ra(tmp, "check", "--task", "t1"), 0))
    results.append(check("ra consume ->0", ra(tmp, "consume", "--task", "t1", "--by", "devin"), 0))
    results.append(check("ra consumed check ->6", ra(tmp, "check", "--task", "t1"), 6))
    results.append(check("ra grant ttl0 ->0", ra(tmp, "grant", "--task", "t2", "--ttl-hours", "0"), 0))
    results.append(check("ra expired ->5", ra(tmp, "check", "--task", "t2"), 5))
    results.append(check("ra bad-id ->2", ra(tmp, "check", "--task", "../x"), 2))

# ---- W3: safe_apply_patch ----------------------------------------------
TOOL_SAP = ROOT / "scripts" / "safe_apply_patch.py"
GIT = sap.find_git(None)
if not GIT:
    print("SKIP safe_apply_patch checks (git not found)")
else:
    def g(repo, *argv, **kw):
        return subprocess.run([GIT, "-C", str(repo), *argv], capture_output=True,
                              text=True, **kw)

    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        repo.mkdir()
        g(repo, "init", "-q")
        (repo / "f.txt").write_text("a\nb\nc\nd\ne\n", encoding="utf-8")
        g(repo, "add", "f.txt")
        g(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")

        # patch: b -> B1 (context a,b,c)
        (repo / "f.txt").write_text("a\nB1\nc\nd\ne\n", encoding="utf-8")
        patch = g(repo, "diff").stdout
        pf = Path(td) / "p.diff"
        pf.write_text(patch, encoding="utf-8")
        g(repo, "checkout", "--", "f.txt")

        def run_sap(*argv):
            return subprocess.run([sys.executable, "-B", str(TOOL_SAP),
                                   "--repo", str(repo), "--git", GIT, *argv],
                                  capture_output=True, text=True)

        # happy path: applies and preserves a foreign hunk elsewhere
        (repo / "f.txt").write_text("a\nb\nc\nD2\ne\n", encoding="utf-8")  # foreign d->D2
        r = run_sap("--patch", str(pf))
        body = (repo / "f.txt").read_text(encoding="utf-8")
        results.append(check("sap foreign-hunk apply ->0", r.returncode, 0))
        results.append(check("sap keeps foreign hunk", "D2" in body and "B1" in body, True))

        # conflict: same line edited both sides -> exit 3, file untouched
        g(repo, "checkout", "--", "f.txt")
        (repo / "f.txt").write_text("a\nX\nc\nd\ne\n", encoding="utf-8")
        before = (repo / "f.txt").read_bytes()
        r = run_sap("--patch", str(pf))
        results.append(check("sap conflict ->3", r.returncode, 3))
        results.append(check("sap conflict file unchanged",
                             (repo / "f.txt").read_bytes() == before, True))
        g(repo, "checkout", "--", "f.txt")

        # STALE_BASE: wrong declared sha -> warn; strict -> exit 5
        wrong = hashlib.sha256(b"nope").hexdigest()
        r = run_sap("--patch", str(pf), "--base", "f.txt=" + wrong, "--strict-base")
        results.append(check("sap stale-base strict ->5", r.returncode, 5))
        results.append(check("sap stale-base in output",
                             "STALE_BASE" in (r.stderr + r.stdout), True))

        # non-diff input refused -> exit 4
        nf = Path(td) / "whole.txt"
        nf.write_text("a\nb\nc\n", encoding="utf-8")
        r = run_sap("--patch", str(nf))
        results.append(check("sap non-diff ->4", r.returncode, 4))

# ---- W4/W5: deploy_stage_report ----------------------------------------
row = {"path": "x", "exists": True, "srcSha": "s1", "mtimeMs": 1000,
       "preparedChecked": True, "preparedExists": True, "preparedSha": "p9"}
results.append(check("stage PREPARED", dsr.compute_stage(dict(row))[0], "PREPARED"))

row2 = dict(row, preparedSha="s1")
results.append(check("stage SOURCE_APPLIED", dsr.compute_stage(dict(row2))[0],
                     "SOURCE_APPLIED"))

row3 = dict(row2, url="u", fetched=(200, "s1"))
results.append(check("stage SERVED(sha)", dsr.compute_stage(dict(row3))[0], "SERVED"))

row4 = dict(row2, url=None, jvmStartMs=2000)
results.append(check("stage SERVED(jvm)", dsr.compute_stage(dict(row4))[0], "SERVED"))

row5 = dict(row3, sessionGiven=True, sessionConfirmed=True)
results.append(check("stage DEVICE_CONFIRMED",
                     dsr.compute_stage(dict(row5))[0], "DEVICE_CONFIRMED"))

row6 = {"path": "x", "exists": False}
results.append(check("stage MISSING", dsr.compute_stage(dict(row6))[0], "MISSING"))

evts = [
    {"ts": "2026-10-12T01:00:00.000Z", "level": "ERROR", "sid": "s1", "where": "x.y", "data": {}},
    {"ts": "2026-10-12T01:01:00.000Z", "level": "INFO", "sid": "s2", "data": {"httpStatus": 200}},
    {"ts": "2026-10-12T01:02:00.000Z", "level": "INFO", "data": {"stage": "api.failure"}},
]
st = dsr.session_stats(evts, "s1")
results.append(check("session s1 events", st["sessionEvents"], 1))
results.append(check("session s1 errors", st["sessionErrors"], 1))
results.append(check("global errors", st["globalErrors"], 2))
results.append(check("session absent GLOBAL_ONLY",
                     dsr.session_stats(evts, "zzz")["globalOnly"], True))
results.append(check("httpStatus>=400 is error",
                     dsr.is_error_event({"level": "INFO", "data": {"httpStatus": 409}}), True))

print("%d/%d checks ok" % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
