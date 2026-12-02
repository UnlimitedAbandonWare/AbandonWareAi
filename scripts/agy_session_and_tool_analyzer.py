# -*- coding: utf-8 -*-
"""agy_session_and_tool_analyzer.py -- Antigravity Session & Tool Collision Deep Analyzer.

Analyzes recent Antigravity sessions in C:\\Users\\nninn\\.gemini\\antigravity\\brain,
quantifies tool usage patterns, and discovers conflicting, duplicated, or dead skills/tools.
"""
import os
import glob
import json
import datetime
from pathlib import Path
from collections import Counter

BRAIN_DIR = Path(r"C:\Users\nninn\.gemini\antigravity\brain")
SKILLS_DIR = Path(r"C:\Users\nninn\.gemini\antigravity\skills")
REPO_ROOT = Path(__file__).resolve().parent.parent
HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff" / "agy-cleanup-20261116"

def analyze_sessions():
    sessions = sorted(glob.glob(str(BRAIN_DIR / "*")), key=os.path.getmtime, reverse=True)
    session_data = []
    global_tool_counts = Counter()
    global_cmd_types = Counter()
    
    for s in sessions:
        if not os.path.isdir(s):
            continue
        sid = os.path.basename(s)
        tpath = os.path.join(s, ".system_generated", "logs", "transcript.jsonl")
        if not os.path.exists(tpath):
            continue
            
        mtime = datetime.datetime.fromtimestamp(os.path.getmtime(tpath)).strftime("%Y-%m-%d %H:%M:%S")
        size_b = os.path.getsize(tpath)
        tool_counts = Counter()
        first_user = ""
        user_turns = 0
        agent_turns = 0
        
        with open(tpath, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                    stype = obj.get("type", "")
                    if stype == "USER_INPUT":
                        user_turns += 1
                        if not first_user:
                            first_user = obj.get("content", "")[:120].replace("\n", " ").strip()
                    elif stype == "PLANNER_RESPONSE":
                        agent_turns += 1
                    for tc in obj.get("tool_calls", []):
                        name = tc.get("name") or tc.get("tool_name") or "unknown"
                        tool_counts[name] += 1
                        global_tool_counts[name] += 1
                        if name == "run_command":
                            cmd = tc.get("args", {}).get("CommandLine", "").strip()
                            cmd_head = cmd.split()[0] if cmd else "empty"
                            global_cmd_types[cmd_head] += 1
                except Exception:
                    pass
                    
        session_data.append({
            "id": sid,
            "mtime": mtime,
            "size_kb": round(size_b / 1024, 1),
            "user_turns": user_turns,
            "agent_turns": agent_turns,
            "first_user": first_user,
            "tool_counts": dict(tool_counts)
        })
        
    return session_data, global_tool_counts, global_cmd_types

def analyze_skills():
    if not SKILLS_DIR.exists():
        return [], []
    items = sorted(os.listdir(SKILLS_DIR))
    grokbots = [x for x in items if x.startswith("grokbot-")]
    canonical = [x for x in items if not x.startswith("grokbot-")]
    
    conflicts = []
    for g in grokbots:
        target_name = g.replace("grokbot-", "")
        # Check direct or variant match
        matched = []
        for c in canonical:
            if c == target_name:
                matched.append(c)
            elif c.replace("-", "") == target_name.replace("-", ""):
                matched.append(c)
            elif c.replace("demo1", "demo-1") == target_name or c.replace("demo-1", "demo1") == target_name:
                matched.append(c)
        if matched:
            conflicts.append({
                "legacy_grokbot_skill": g,
                "canonical_skill": matched[0],
                "reason": "Redundant grokbot legacy duplicate of modern demo1 skill"
            })
    return items, conflicts

def main():
    session_data, tool_counts, cmd_types = analyze_sessions()
    all_skills, conflicts = analyze_skills()
    
    report_path = HANDOFF_DIR / "D1_SESSION_AUDIT.md"
    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("# Antigravity Session & Tool Collision Audit Report\n\n")
        f.write(f"- Generated At: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S KST')}\n")
        f.write(f"- Analyzed Sessions: {len(session_data)}\n")
        f.write(f"- Total Antigravity Skills: {len(all_skills)}\n")
        f.write(f"- Conflicting Legacy Duplicate Skills: {len(conflicts)}\n\n")
        
        f.write("## 1. Global Tool Frequency in Antigravity Sessions\n\n")
        f.write("| Tool Name | Invocation Count | Status |\n")
        f.write("|---|---:|---|\n")
        all_known = ["run_command", "read_file", "write_file", "edit_file", "search_web", "manage_task", "schedule", "ask_question", "swarm", "search_marketplace", "list_plugin_accounts", "invoke_subagent", "define_subagent", "manage_subagents", "send_message"]
        for t in all_known:
            cnt = tool_counts.get(t, 0)
            status = "ACTIVE_CORE" if cnt > 50 else ("OCCASIONAL" if cnt > 0 else "ZERO_USE (PRUNE/BYPASS CANDIDATE)")
            f.write(f"| `{t}` | {cnt} | {status} |\n")
            
        f.write("\n## 2. Conflicting & Redundant Skills in `~/.gemini/antigravity/skills`\n\n")
        f.write("| Legacy Grokbot Skill (Stale) | Active Modern Canonical Skill | Collision Risk |\n")
        f.write("|---|---|---|\n")
        for c in conflicts:
            f.write(f"| `{c['legacy_grokbot_skill']}` | `{c['canonical_skill']}` | HIGH (Ambiguous routing & stale prompt) |\n")
            
        f.write("\n## 3. Recent Sessions Summary (Top 8)\n\n")
        for s in session_data[:8]:
            f.write(f"### Session `{s['id'][:8]}` ({s['mtime']})\n")
            f.write(f"- Size: {s['size_kb']} KB | User turns: {s['user_turns']} | Agent turns: {s['agent_turns']}\n")
            f.write(f"- First Prompt: {s['first_user']}\n")
            f.write(f"- Tools Used: {s['tool_counts']}\n\n")

    print(f"Report written to {report_path}")
    print(f"Analyzed {len(session_data)} sessions. Found {len(conflicts)} conflicting skills.")

if __name__ == "__main__":
    main()
