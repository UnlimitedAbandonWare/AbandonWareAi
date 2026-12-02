import json
import glob
import os
import sys

manifest_path = "data/agent-handoff/devin-batch-10/ORCHESTRATION_MANIFEST.json"
runs_dir = r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs"

if not os.path.exists(manifest_path):
    print("Manifest not found:", manifest_path)
    sys.exit(1)

with open(manifest_path, "r", encoding="utf-8-sig") as f:
    manifest = json.load(f)

print("================================================================================")
print("             DEVIN BATCH-10 ORCHESTRATION STATUS (demo-1)                       ")
print("================================================================================")

done_count = 0
running_count = 0
queued_count = 0

for role in manifest.get("roles", []):
    rid = role["id"]
    rname = role["role"]
    out_dir = role["outputDir"]
    res_path = os.path.join(out_dir, "result.json")
    
    status = "QUEUED"
    summary = ""
    
    if os.path.exists(res_path):
        try:
            with open(res_path, "r", encoding="utf-8") as rf:
                rdata = json.load(rf)
                if rdata.get("status") == "DONE":
                    status = "DONE"
                    summary = rdata.get("summary", "")[:90]
        except Exception as e:
            summary = f"err: {e}"
    
    if status != "DONE":
        # check run dir
        brief_base = os.path.splitext(os.path.basename(role["briefFile"]))[0]
        matching_runs = glob.glob(os.path.join(runs_dir, f"*{brief_base}*"))
        if matching_runs:
            status = "RUNNING"
            # check latest live log
            latest_run = sorted(matching_runs)[-1]
            log_p = os.path.join(latest_run, "runner-output", "command.live.log")
            if os.path.exists(log_p):
                try:
                    with open(log_p, "r", encoding="utf-8", errors="ignore") as lf:
                        lines = [line.strip() for line in lf if line.strip()]
                        if lines:
                            summary = lines[-1][:90]
                except:
                    pass
    
    role["status"] = status
    if status == "DONE":
        done_count += 1
        icon = "[DONE]"
    elif status == "RUNNING":
        running_count += 1
        icon = "[RUN ]"
    else:
        queued_count += 1
        icon = "[WAIT]"
        
    print(f"{icon} {rid:7} | {rname:32} | {status:7} | {summary}")

print("--------------------------------------------------------------------------------")
print(f"Total: 10 | DONE: {done_count} | RUNNING: {running_count} | QUEUED: {queued_count}")
print("================================================================================")

# Save back updated status
with open(manifest_path, "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2, ensure_ascii=False)
