#!/usr/bin/env python3
"""batch_codex_sol_rollback_conflict.py — Launches 2 parallel Codex SOL 6.1 Ultra jobs for Rollback Conflict Resolution."""
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AGY_CODEX = REPO_ROOT / "scripts" / "agy_codex_sol.py"

SOL_TASKS = [
    {
        "id": "SOL-ROLLBACK-1",
        "topic": "codex-session-friction-analysis",
        "prompt": """[SOL-1: Codex Session Friction & Remnant Rollback Analysis]
Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Goal: Analyze recent Codex rollout session logs and friction telemetry in C:\\Users\\nninn\\.codex\\sessions and scripts/codex_session_friction.py.
Key targets:
1. Identify why source_lease_drift (30 occurrences) and lease-conflict failures happen across grokbot-tools and scripts.
2. Identify why applypatch_invalid_hunk (41) and applypatch_expected_lines (47) occur during tool code updates (remnants of .bak files and conflicting rollback comments).
3. Document findings in data/agent-handoff/CODEX_SESSION_ROLLBACK_ANALYSIS.md with specific failure cases, session files, and structural fixes.
Report RESULT: PASS with the summary of findings and verify no lease drift remains."""
    },
    {
        "id": "SOL-ROLLBACK-2",
        "topic": "powershell-tooling-atomic-rollback",
        "prompt": """[SOL-2: PowerShell & Tooling Safe Atomic Rollback Engine]
Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Goal: Resolve the conflict risks caused by LLM-injected rollback and revert codes across PowerShell scripts and helper tools.
Key targets:
1. Inspect tools that create permanent .bak-* and .staged.py files (e.g. C:\\Users\\nninn\\grokbot-tools\\auto-route, codex-loop, and scripts/).
2. Implement scripts/atomic_tool_guard.py that enforces in-memory/worktree transactions, automatically preventing persistent .bak pollution and handling FileShare.Delete lock collisions.
3. Remove conflicting and stale .staged.py files (agent_preflight.staged.py, agent_scope_lease.staged.py, codex_work_checkpoint.staged.py, etc.) safely if verified obsolete.
Report RESULT: PASS and verify with a test script."""
    }
]

def main():
    print("=== Launching Codex SOL 6.1 Ultra Fleet (SOL-1 & SOL-2) ===")
    procs = []
    for t in SOL_TASKS:
        print(f"\n[{t['id']}] Dispatching Codex SOL for {t['topic']} (ultra)...")
        cmd = [
            sys.executable, "-B", str(AGY_CODEX), "exec",
            "--effort", "ultra",
            "--danger",
            t["prompt"]
        ]
        # Start detached in background
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        procs.append((t["id"], t["topic"], p))
        time.sleep(2)

    print(f"\nBoth Codex SOL 6.1 tasks launched. PID list: {[p.pid for _, _, p in procs]}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
