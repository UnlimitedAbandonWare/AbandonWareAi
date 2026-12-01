# -*- coding: utf-8 -*-
"""generate_codex_protected_allowlist.py -- Extracts and protects all scripts referenced by Codex.
"""
import re
import glob
import json
import os
from pathlib import Path

ROOT = Path(r"C:\AbandonWare\demo-1\demo-1\src")
HANDOFF = ROOT / "data" / "agent-handoff" / "agy-cleanup-20261116"

def build_codex_allowlist():
    protected_scripts = set()
    sources = {}

    # 1. Parse AGENTS.md
    agents_md = ROOT / "AGENTS.md"
    if agents_md.exists():
        txt = agents_md.read_text(encoding="utf-8", errors="ignore")
        for m in re.findall(r'(?:scripts[\\/][A-Za-z0-9_\-.]+|[A-Za-z0-9_\-.]+\.(?:py|ps1|bat|cmd|sh))', txt):
            base = os.path.basename(m)
            protected_scripts.add(base)
            sources.setdefault(base, []).append("AGENTS.md")

    # 2. Parse docs/agents-rules/*.md
    for doc in glob.glob(str(ROOT / "docs" / "agents-rules" / "*.md")):
        bdoc = os.path.basename(doc)
        txt = open(doc, "r", encoding="utf-8", errors="ignore").read()
        for m in re.findall(r'(?:scripts[\\/][A-Za-z0-9_\-.]+|[A-Za-z0-9_\-.]+\.(?:py|ps1|bat|cmd|sh))', txt):
            base = os.path.basename(m)
            protected_scripts.add(base)
            sources.setdefault(base, []).append(f"rules/{bdoc}")

    # 3. Known critical core scripts for Codex / SOL 6.1
    core_codex = [
        "memsync.py", "db_agent.py", "dot_tool_pick.py", "chan.py",
        "agent_git_vibe_commit.py", "codex_question_classifier.py",
        "doc_tier_check.py", "mrbd_visual_gate.py", "wiki_lint.py",
        "wiki_refresh.py", "codex_session_friction.py", "codex_session_read_stats.py",
        "pc_codex_gate.ps1", "codex_dispatch.ps1", "Get-LiveState.ps1",
        "test_adhoc_toolset.py", "atomic_safe_cleaner.py", "session_inventory_fast.py",
        "perf_storage_dashboard.py", "devin_accuracy_eval.py", "lazy_rule_lookup.py"
    ]
    for c in core_codex:
        protected_scripts.add(c)
        sources.setdefault(c, []).append("core_codex_manual_pin")

    # Filter only python/powershell/bat/cmd
    filtered = sorted([s for s in protected_scripts if s.endswith((".py", ".ps1", ".cmd", ".bat", ".sh"))])
    
    result = {
        "description": "Codex & SOL 6.1 Protected Scripts Allowlist - Immutable, Never Delete",
        "total_protected_count": len(filtered),
        "protected_scripts": filtered,
        "sample_mappings": {k: sources[k][:3] for k in filtered[:30]}
    }
    
    HANDOFF.mkdir(parents=True, exist_ok=True)
    out_file = HANDOFF / "CODEX_PROTECTED_SCRIPTS.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
        
    print(f"Generated {out_file} with {len(filtered)} protected scripts.")

if __name__ == "__main__":
    build_codex_allowlist()
