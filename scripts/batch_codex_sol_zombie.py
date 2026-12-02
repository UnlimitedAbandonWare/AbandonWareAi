#!/usr/bin/env python3
"""batch_codex_sol_zombie.py — Launches 4 parallel Codex SOL 6.1 Ultra jobs for Zombie Resource Canceller."""
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
AGY_CODEX = REPO_ROOT / "scripts" / "agy_codex_sol.py"

SOL_TASKS = [
    {
        "id": "SOL-1",
        "topic": "zombie-canceller-architecture-guard",
        "prompt": """[SOL-1: Architecture & Safety Boundary SSOT]
Create/Update docs/architecture/ZOMBIE_RESOURCE_CANCELLER.md and establish the safety boundary for the Zombie Resource Canceller.
Requirements:
1. Strict Whitelist: Protect Antigravity, active Devin CLI, codex.exe, ollama, Grok Bot, ChatGPT, IDE (VSCode/IntelliJ), and Windows critical system processes.
2. Two-Stage Termination Protocol: Graceful SIGTERM (with 10-15s drain grace period) -> Force SIGKILL fallback.
3. Target Domains: (a) Orphan python/node/java/conhost/gradle processes, (b) Dead/stale listening ports (18180, 18190, 8080, 5173, 9898), (c) Stale locks/leases and temporary residues.
4. Output Markdown documentation with complete Mermaid workflow diagram, safety rules, and error budgets.
Save file directly to docs/architecture/ZOMBIE_RESOURCE_CANCELLER.md and report summary."""
    },
    {
        "id": "SOL-2",
        "topic": "resource-quant-metric-spec-engine",
        "prompt": """[SOL-2: Resource Quantification Metric Model & Engine]
Implement scripts/resource_metric_engine.py and docs/architecture/RESOURCE_QUANT_METRIC_SPEC.md.
Requirements:
1. Define mathematical quantification metrics:
   - ZombieScore based on Boltzmann annealing & EWMA: ZombieScore = w1*(idle_time/3600) + w2*(mem_mb/500) + w3*orphan_depth + w4*unresponsive_flag.
   - Resource Yield: Total reclaimed RAM (MB), freed port count, cleaned lock count, disk byte yield.
2. Provide a Python class ResourceMetricEngine with methods:
   - evaluate_process(pid, name, mem_bytes, create_time, ppid_alive, unresponsive) -> ZombieScore dict
   - compute_batch_yield(before_snapshot, after_snapshot) -> dict
   - export_jsonl_receipt(data, path)
3. Ensure no external dependencies beyond stdlib, fully typed, unit-testable.
Verify by running python -B scripts/resource_metric_engine.py --self-test."""
    },
    {
        "id": "SOL-3",
        "topic": "zombie-process-detector-logic",
        "prompt": """[SOL-3: Orphan Process & Ghost Port Diagnostic Algorithm]
Implement scripts/zombie_process_detector.py with robust orphan identification logic.
Requirements:
1. Process Tree Traversal: Check PPID existence. If parent is dead or belongs to svchost/init unexpectedly while being a known runner (node/python/java/gradle), flag as orphan candidate.
2. Dead/Ghost Port Detection: Inspect ports (18180, 18190, 8080, 5173, 9898). If a listening port has zero active ESTABLISHED connections and fails a fast HTTP/TCP health probe (10s timeout), classify as STALE_ORPHAN_PORT.
3. Whitelist Enforcement: Never flag processes matching whitelist regexes (Antigravity, devin, codex, ollama, Grok, etc.).
4. CLI options: --scan, --json, --threshold <score>.
Verify with self-test."""
    },
    {
        "id": "SOL-4",
        "topic": "canceller-safety-test-harness",
        "prompt": """[SOL-4: Zombie Canceller Comprehensive Safety Test Harness]
Implement tests/test_zombie_resource_canceller.py to guard against regressions, false positives, and verify live safety.
Requirements:
1. Mock Process & Port Fixtures: Test whitelist protection (ensures Antigravity/Ollama/Devin are NEVER targeted).
2. Metric Engine Verification: Verify ZombieScore calculations and JSONL receipt emission.
3. Stale Lease & Lock cleanup tests: Verify stale files are cleaned while active leases remain untouched.
4. Two-stage termination mock tests.
5. Provide pure pytest/unittest runner with 100% PASS and 0 failure.
Verify with python -m unittest tests/test_zombie_resource_canceller.py."""
    }
]

def main():
    print("=== Launching Codex SOL 6.1 Ultra Fleet (SOL-1 ~ SOL-4) ===")
    procs = []
    for t in SOL_TASKS:
        print(f"\n[{t['id']}] Dispatching Codex SOL for {t['topic']} (ultra)...")
        cmd = [
            sys.executable, "-B", str(AGY_CODEX), "exec",
            "--effort", "ultra",
            "--danger",
            t["prompt"]
        ]
        # Start in background subprocess to run in parallel
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        procs.append((t["id"], t["topic"], p))
        time.sleep(1)

    print(f"\nAll 4 Codex SOL tasks launched in background. Monitoring output...")
    for sol_id, topic, p in procs:
        out, err = p.communicate()
        print(f"\n--- Result for {sol_id} ({topic}) [Exit: {p.returncode}] ---")
        if out:
            print(out[:500] + ("..." if len(out) > 500 else ""))
        if err:
            print(f"[STDERR] {err[:300]}")

if __name__ == "__main__":
    main()
