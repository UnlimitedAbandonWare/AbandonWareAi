"""Shared helpers for thinkboost / demoreview ticks (Grok Bot 2026-11-01). Read-mostly; writes only briefs + ledgers."""
import datetime as dt, glob, hashlib, json, os, re, subprocess
SRC = r"C:\AbandonWare\demo-1\demo-1\src"
DL = r"C:\Users\nninn\Downloads"
DISP = r"C:\Users\nninn\grokbot-tools\devin-dispatch"
LINT = os.path.join(SRC, r"data\agent-handoff\devin-briefopt-lint-261101\lint_brief.ps1")
KST = dt.timezone(dt.timedelta(hours=9))
def now(): return dt.datetime.now(KST)
def ps(args, timeout=180):
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"] + args,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")
def write_brief(name, body):
    p = os.path.join(DL, name)
    with open(p, "w", encoding="utf-8", newline="\r\n") as f: f.write(body)
    return p
def sha12(p): return hashlib.sha256(open(p, "rb").read()).hexdigest()[:12]
def lint(p):
    rc, out = ps(["-File", LINT, "-Path", p], 60)
    return rc == 0, out
def live_locks():
    res = []
    for f in glob.glob(os.path.join(DISP, "locks", "*.json")):
        try: res.append(json.load(open(f, encoding="utf-8-sig")).get("brief", ""))
        except Exception: pass
    return res
def running(brief_path):
    return any(os.path.basename(b).lower() == os.path.basename(brief_path).lower() for b in live_locks())
def started(brief_path):
    stem = os.path.splitext(os.path.basename(brief_path))[0]
    return bool(glob.glob(os.path.join(DISP, "runs", f"*_{stem}_*")))
def run_verdict(brief_path):
    stem = os.path.splitext(os.path.basename(brief_path))[0]
    ds = sorted(glob.glob(os.path.join(DISP, "runs", f"*_{stem}_*")))
    if not ds: return None
    try: return open(os.path.join(ds[-1], "verdict.txt"), encoding="utf-8-sig").read().strip() or "RUNNING?"
    except OSError: return "RUNNING?"
def resources():
    rc, out = ps(["-Command", "$o=Get-CimInstance Win32_OperatingSystem;$c=(Get-CimInstance Win32_Processor|Measure-Object LoadPercentage -Average).Average;\"$([math]::Round($o.FreePhysicalMemory/1MB,1)) $c\""], 60)
    try: free, cpu = out.split()[:2]; return float(free), float(cpu)
    except Exception: return 0.0, 100.0
def slots(want, min_free=4.0, per_run_gb=1.2, cpu_max=90.0, cap=20):
    """How many new runs we may start now (resource guard on top of dispatcher cap/lowmem)."""
    free, cpu = resources()
    live = len(live_locks())
    by_ram = int(max(0, free - min_free) // per_run_gb)
    n = max(0, min(want, cap - live, by_ram)) if cpu < cpu_max else 0
    return n, {"freeGB": free, "cpu": cpu, "live": live, "byRam": by_ram}
def dispatch(brief_path, dry=False):
    args = ["-File", os.path.join(DISP, "devin_dispatch.ps1"), "-Brief", brief_path]
    if dry: args.append("-DryRun")
    rc, out = ps(args, 240)
    return rc, out
def state_flag(ledger, state):
    f = os.path.join(ledger, "tick_state.json")
    h = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:12]
    old = ""
    try: old = json.load(open(f)).get("h", "")
    except Exception: pass
    os.makedirs(ledger, exist_ok=True)
    json.dump({"h": h, "at": now().isoformat(), "state": state}, open(f, "w"), ensure_ascii=False)
    return "CHANGED" if h != old else "NOCHANGE"
COMMON = ("공통 규칙: git 쓰기 금지(commit/push/stash/add), .env/.secrets/auth.json 열람 금지, 401/403/429 재시도 금지, "
          "프로세스 kill 금지, 로컬 서버 재시작 금지. 수정 전 백업(.bak-<topic>-20261101). 1 run 약 25분(TIMEBOX 25min). "
          "허용 파일 밖 수정 금지. AGENTS.md·규칙·스킬 파일은 직접 수정 금지(STAGED patch만). "
          "외부 유료 API는 cap이지 목표가 아님: 기본은 무료/오프라인, 꼭 필요할 때만.")
