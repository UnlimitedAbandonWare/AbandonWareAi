import json, glob, os
from pathlib import Path

sessions = sorted(glob.glob(os.path.expanduser('~/.codex/sessions/2026/11/13/*.jsonl')), reverse=True)
print(f"Total sessions today: {len(sessions)}")

for s in sessions[:10]:
    name = Path(s).name
    print(f"\n=== Session: {name} ===")
    user_msgs = []
    errors = []
    tools_used = []
    
    with open(s, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            p = d.get("payload", {})
            if not isinstance(p, dict):
                continue
            
            # Check user input
            if t == "event_msg" and p.get("type") == "user_message":
                user_msgs.append(p.get("message", "")[:200])
            elif p.get("type") == "user_instruction":
                user_msgs.append(p.get("instruction", "")[:200])
            
            # Response item with message
            if t == "response_item":
                role = p.get("role")
                content = p.get("content")
                if role == "user":
                    user_msgs.append(str(content)[:200])
                if p.get("type") == "function_call":
                    tools_used.append(p.get("name"))
                if p.get("type") == "function_call_output":
                    output_str = str(p.get("output", ""))
                    if "error" in output_str.lower() or "failed" in output_str.lower() or "exception" in output_str.lower() or "conflict" in output_str.lower():
                        errors.append(output_str[:250])
                        
    if user_msgs:
        print("  User prompts:", user_msgs[:3])
    if tools_used:
        print("  Tools called:", list(set(tools_used))[:8])
    if errors:
        print(f"  Errors/Conflicts ({len(errors)}):")
        for err in errors[:3]:
            print("    -", repr(err.replace('\n', ' ')))
