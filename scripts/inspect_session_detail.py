import json
from pathlib import Path

path = Path(r"C:\Users\nninn\.codex\sessions\2026\11\13\rollout-2026-11-13T11-21-51-01a1d2b6-1759-7752-9d96-a52861967699.jsonl")
with open(path, "r", encoding="utf-8", errors="replace") as f:
    for line in f:
        d = json.loads(line)
        p = d.get("payload", {})
        if not isinstance(p, dict):
            continue
        if p.get("type") == "function_call":
            print(f"CALL: {p.get('name')} args={str(p.get('arguments'))[:200]}")
        elif p.get("type") == "function_call_output":
            out = str(p.get("output", ""))
            if "exit_code\":1" in out or "error" in out.lower() or "failed" in out.lower():
                print(f"OUT_ERR: {out[:300]}")
