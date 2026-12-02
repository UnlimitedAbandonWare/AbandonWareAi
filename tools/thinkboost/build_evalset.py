"""Build a fixed eval set of real demo-1 tasks where the agent underperformed.
Source: Devin dispatcher runs (verdict != DONE/CHANNEL_DONE) since 2026-10-25, plus
Codex autonomy journals marked BLOCKED/FAILED. Read-only. Writes evalset.jsonl next to this file."""
import json, os, re, sys, glob
HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs"
SRC = os.path.abspath(os.path.join(HERE, "..", ".."))
BAD = {"PARTIAL", "EXITED_UNVERIFIED", "TIMEOUT", "TIMEOUT_STOP_UNCONFIRMED", "HOLD", "BLOCKED", "FAILED"}
N = int(sys.argv[1]) if len(sys.argv) > 1 else 16
def rd(p, n=None):
    try:
        with open(p, encoding="utf-8", errors="replace") as f: return f.read() if n is None else f.read(n)
    except OSError: return ""
items, seen = [], set()
for d in sorted(glob.glob(os.path.join(RUNS, "2026*")), reverse=True):
    name = os.path.basename(d)
    if name[:8] < "20261025": continue
    v = rd(os.path.join(d, "verdict.txt")).strip()
    if v not in BAD: continue
    m = re.match(r"\d{8}-\d{6}_PASTE_DEVIN_(.+?)_\d{8}", name)
    topic = re.sub(r"-?\d{4}$", "", m.group(1)) if m else name
    key = re.sub(r"[-_]?(r\d+|v\d+|\d+)$", "", topic)
    if key in seen: continue
    seen.add(key)
    items.append({"id": f"E{len(items)+1:02d}", "source": "devin", "run_dir": d, "topic": topic,
                  "verdict": v, "prompt_head": rd(os.path.join(d, "PROMPT.txt"), 6000)[-1800:],
                  "outcome_tail": rd(os.path.join(d, "stdout.txt"))[-1500:]})
    if len(items) >= N - 3: break
for j in sorted(glob.glob(os.path.join(SRC, "data", "agent-handoff", "codex-autonomy", "*", "journal.json")), key=os.path.getmtime, reverse=True)[:200]:
    t = rd(j)
    if not re.search(r'"status"\s*:\s*"(BLOCKED|FAILED|HOLD)"', t): continue
    d = os.path.dirname(j)
    items.append({"id": f"E{len(items)+1:02d}", "source": "codex", "run_dir": d, "topic": os.path.basename(d),
                  "verdict": re.search(r'"status"\s*:\s*"(\w+)"', t).group(1),
                  "prompt_head": rd(os.path.join(d, "BRIEF.md"), 1800), "outcome_tail": t[-1200:]})
    if len(items) >= N: break
out = os.path.join(HERE, "evalset.jsonl")
with open(out, "w", encoding="utf-8") as f:
    for it in items: f.write(json.dumps(it, ensure_ascii=False) + "\n")
print(f"evalset {len(items)} items -> {out}")
for it in items: print(it["id"], it["source"], it["verdict"], it["topic"][:60])
