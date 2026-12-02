#!/usr/bin/env python3
"""Self-contained check for tf_ledger_digest.py (no pytest).
Run: python -B scripts\\tf_fallback\\test_tf_ledger_digest.py
Exit 0 = all checks pass, 1 = at least one failure.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DIGEST = os.path.join(HERE, "tf_ledger_digest.py")


def run_digest(*args):
    return subprocess.run(
        [sys.executable, "-B", DIGEST, *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace")


def check(name, cond, detail=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, detail))
    return bool(cond)


def main():
    ok = True
    tmp = tempfile.mkdtemp(prefix="tf-ledger-test-")
    ledger = os.path.join(tmp, "fallback-ledger.jsonl")

    rows = [
        {"at": "2026-11-12 01:00:00 KST", "runId": "r1", "root": "rootA",
         "from": "devin:a", "to": "devin:b", "reason": "stall", "action": "deferred"},
        {"at": "2026-11-12 01:01:00 KST", "runId": "r1", "root": "rootA",
         "from": "devin:b", "to": "devin:c", "reason": "stall",
         "action": "launched_from_deferred"},
        {"at": "2026-11-12 01:02:00 KST", "runId": "r2", "root": "rootA",
         "from": "devin:c", "to": "devin:d", "reason": "exit", "action": "launched"},
        {"at": "2026-11-12 01:03:00 KST", "runId": "r3", "root": "rootB",
         "from": "codex:x", "to": "codex:y", "reason": "exit",
         "action": "launch_failed"},
    ]
    for i in range(4, 12):
        rows.append({"at": "2026-11-12 01:%02d:00 KST" % i, "runId": "r%d" % i,
                     "root": "rootC", "from": "m%d" % i, "to": "m%d" % (i + 1),
                     "reason": "timeout" if i % 2 else "stall",
                     "action": "retry" if i % 2 else "deferred"})
    rows.append({"at": "2026-11-12 02:00:00 KST"})  # partial: no root/reason

    with open(ledger, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
        fh.write("{not json\n")  # one corrupt line

    p = run_digest("--ledger", ledger)
    out = p.stdout
    ok &= check("exit0", p.returncode == 0, "exit=%d stderr=%s"
                % (p.returncode, p.stderr.strip()[:120]))
    ok &= check("entry-count", "entries: 13 (skipped: 1)" in out)
    ok &= check("reason-count", "stall: 6" in out and "exit: 2" in out
                and "timeout: 4" in out and "?: 1" in out)
    ok &= check("action-count", "deferred: 5" in out and "launched: 1" in out
                and "launch_failed: 1" in out and "retry: 4" in out)
    ok &= check("chain-rootA",
                "rootA: devin:a -> devin:b -> devin:c -> devin:d" in out)
    ok &= check("chain-rootB", "rootB: codex:x -> codex:y" in out)
    recent = out.split("recent 10:", 1)[1] if "recent 10:" in out else ""
    recent_lines = [l for l in recent.splitlines() if " | " in l]
    ok &= check("recent-10-count", len(recent_lines) == 10,
                "got %d" % len(recent_lines))
    ok &= check("recent-10-tail", "runId" not in recent or "r1 |" not in recent)
    ok &= check("recent-last", recent_lines and "runId" not in recent_lines[-1]
                and "2026-11-12 02:00:00 KST" in recent_lines[-1])

    p2 = run_digest("--ledger", os.path.join(tmp, "missing.jsonl"))
    ok &= check("missing-file", p2.returncode == 0
                and "no ledger" in p2.stdout,
                "exit=%d" % p2.returncode)

    empty = os.path.join(tmp, "empty.jsonl")
    open(empty, "w", encoding="utf-8").close()
    p3 = run_digest("--ledger", empty)
    ok &= check("empty-file", p3.returncode == 0
                and "entries: 0" in p3.stdout and "recent 0:" in p3.stdout,
                "exit=%d" % p3.returncode)

    print("RESULT: %s" % ("ALL PASS" if ok else "FAILURES"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
