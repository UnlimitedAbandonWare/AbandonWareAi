import os
import sys
import time
import json
import glob
import subprocess
from datetime import datetime

ROOT_DIR = r"C:\AbandonWare\demo-1\demo-1\src"
MANIFEST_PATH = os.path.join(ROOT_DIR, "data", "agent-handoff", "devin-batch-10", "ORCHESTRATION_MANIFEST.json")
DASHBOARD_PATH = os.path.join(ROOT_DIR, "data", "agent-handoff", "devin-batch-10", "ORCHESTRATION_DASHBOARD.md")
QUEUE_FILE = os.path.join(ROOT_DIR, "data", "agent-queue", "devin.md")
DISPATCHER = r"C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1"
INBOX = r"C:\Users\nninn\Downloads"
RUNS_DIR = r"C:\Users\nninn\grokbot-tools\devin-dispatch\runs"
SUPERVISOR_LOG = os.path.join(ROOT_DIR, "data", "agent-handoff", "devin-batch-10", "SUPERVISOR.log")

def log(msg):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{now}] {msg}"
    print(line, flush=True)
    try:
        with open(SUPERVISOR_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except:
        pass

def load_manifest():
    if not os.path.exists(MANIFEST_PATH):
        return None
    try:
        with open(MANIFEST_PATH, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception as e:
        log(f"Error loading manifest: {e}")
        return None

def save_manifest(manifest):
    try:
        with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
    except Exception as e:
        log(f"Error saving manifest: {e}")

def try_dispatch(brief_leaf):
    brief_path = os.path.join(INBOX, brief_leaf)
    if not os.path.exists(brief_path):
        log(f"Brief missing in inbox: {brief_path}")
        return False
    
    cmd = [
        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", DISPATCHER,
        "-Brief", brief_path,
        "-CpuWaitSeconds", "1"
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        out = (res.stdout or "") + (res.stderr or "")
        if '"ok":true' in out.replace(" ", "") or '"started":true' in out.replace(" ", ""):
            log(f"Successfully dispatched: {brief_leaf}")
            return True
        elif 'already_ran' in out or 'already_running' in out or 'already_done_elsewhere' in out:
            log(f"Already running or done: {brief_leaf}")
            return True
        else:
            log(f"Dispatch retry/waiting for {brief_leaf}: {out.strip()[:160]}")
            return False
    except Exception as e:
        log(f"Dispatch exception for {brief_leaf}: {e}")
        return False

def update_dashboard(manifest, done_count, running_count, queued_count):
    lines = [
        "# Devin Batch-10 Active Orchestration Dashboard",
        f"> Last Updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} KST",
        "",
        f"**Summary**: Total 10 | **DONE: {done_count}/10** | **RUNNING: {running_count}/10** | **QUEUED: {queued_count}/10**",
        "",
        "| ID | Role | Status | Description | Key Deliverable | Result / Progress |",
        "|---|---|---|---|---|---|"
    ]
    for r in manifest.get("roles", []):
        rid = r["id"]
        role = r["role"]
        st = r["status"]
        desc = r.get("frictionDescription", "")
        key = r.get("keyDeliverables", [""])[0] if r.get("keyDeliverables") else ""
        res = r.get("resultSummary", "")
        lines.append(f"| `{rid}` | `{role}` | **{st}** | {desc} | `{key}` | {res} |")
    
    try:
        with open(DASHBOARD_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception as e:
        log(f"Error writing dashboard: {e}")

def update_queue_file(manifest):
    if not os.path.exists(QUEUE_FILE):
        return
    try:
        with open(QUEUE_FILE, "r", encoding="utf-8") as f:
            content = f.read()
        for r in manifest.get("roles", []):
            rid = r["id"]
            if r.get("status") == "DONE":
                content = content.replace(f"- [ ] **[b10-", f"- [ ] **[b10-") # placeholder
                content = content.replace(f"- [ ] **[{rid}]", f"- [x] **[{rid}]")
        with open(QUEUE_FILE, "w", encoding="utf-8") as f:
            f.write(content)
    except Exception as e:
        log(f"Error updating queue file: {e}")

def main():
    log("=== Devin Batch-10 Active Supervisor Loop Started ===")
    max_loops = 360 # ~1 hour at 10s intervals
    loop = 0
    
    while loop < max_loops:
        loop += 1
        manifest = load_manifest()
        if not manifest:
            time.sleep(10)
            continue
        
        done_count = 0
        running_count = 0
        queued_count = 0
        
        for r in manifest.get("roles", []):
            rid = r["id"]
            out_dir = os.path.join(ROOT_DIR, r["outputDir"])
            res_file = os.path.join(out_dir, "result.json")
            
            if os.path.exists(res_file):
                try:
                    with open(res_file, "r", encoding="utf-8") as rf:
                        rdata = json.load(rf)
                        if rdata.get("status") == "DONE":
                            r["status"] = "DONE"
                            r["resultSummary"] = rdata.get("summary", "")[:120]
                            done_count += 1
                            continue
                except:
                    pass
            
            # Check runs
            brief_base = os.path.splitext(os.path.basename(r["briefFile"]))[0]
            matching = glob.glob(os.path.join(RUNS_DIR, f"*{brief_base}*"))
            if matching:
                r["status"] = "RUNNING"
                latest_run = sorted(matching)[-1]
                log_p = os.path.join(latest_run, "runner-output", "command.live.log")
                if os.path.exists(log_p):
                    try:
                        with open(log_p, "r", encoding="utf-8", errors="ignore") as lf:
                            lines = [l.strip() for l in lf if l.strip()]
                            if lines:
                                r["resultSummary"] = lines[-1][:120]
                    except:
                        pass
                running_count += 1
            else:
                r["status"] = "QUEUED"
                queued_count += 1
        
        # Check if b10-10 can be dispatched
        r10 = next((r for r in manifest.get("roles", []) if r["id"] == "b10-10"), None)
        if r10 and r10["status"] == "QUEUED":
            # If at least 5 workers are done or slots free up, try dispatching b10-10
            if done_count >= 5 or (done_count + running_count < 8):
                leaf = os.path.basename(r10["briefFile"])
                log(f"Attempting to dispatch b10-10 (done={done_count}/10)...")
                if try_dispatch(leaf):
                    r10["status"] = "RUNNING"
                    queued_count -= 1
                    running_count += 1
        
        save_manifest(manifest)
        update_dashboard(manifest, done_count, running_count, queued_count)
        update_queue_file(manifest)
        
        log(f"Loop {loop:03d}: DONE: {done_count}/10 | RUNNING: {running_count}/10 | QUEUED: {queued_count}/10")
        
        if done_count == 10:
            log("=== ALL 10 DEVIN WORKERS CONVERGED TO DONE! ===")
            break
            
        time.sleep(10)

if __name__ == "__main__":
    main()
