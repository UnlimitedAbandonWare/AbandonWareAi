"""Lane B demoreview hourly tick (16:00+ KST). usage: python -B tick.py --n 12 [--dry-run] [--start 16:00]
1) compact+aggregate finished earlier hours  2) retire unstarted stale-hour briefs  3) generate N shard briefs for this hour
4) lint all  5) dispatch up to resource-guarded slots (rest stay QUEUED #9 for the 5-min watcher)  6) <=15-line summary."""
import argparse, glob, json, os, re, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from awx_tick_lib import *
import gen as G, aggregate as A
ap = argparse.ArgumentParser(); ap.add_argument("--n", type=int, default=12); ap.add_argument("--dry-run", action="store_true")
ap.add_argument("--start", default="16:00"); a = ap.parse_args()
t = now(); hour = t.strftime("%Y%m%d-%H"); N = max(10, min(20, a.n)) if a.n >= 10 else max(1, a.n)
HUB = os.path.join(SRC, r"data\agent-handoff")
msgs = []
# 1) compact/aggregate earlier hours not yet compacted
for d in sorted(glob.glob(os.path.join(HUB, "demoreview-2026*"))):
    hd = os.path.basename(d).replace("demoreview-", "")
    if hd >= hour or os.path.exists(os.path.join(d, "COMPACTED")): continue
    if a.dry_run: msgs.append(f"would compact {hd}"); continue
    stat, sev, rep, tot, made = A.aggregate(d)
    msgs.append(f"hour {hd}: reported {rep}/{tot} new {stat['new']} rep {stat['repeat']} res {stat['resolved']} H{sev['HIGH']}/M{sev['MED']}/L{sev['LOW']} fix+{len(made)}")
# 2) retire unstarted briefs of earlier hours
ret = 0
for p in glob.glob(os.path.join(DL, "PASTE_DEVIN_demoreview-2026*-s*_20261101.txt")):
    m = re.search(r"demoreview-(\d{8}-\d{2})-s", p)
    # abara-1919: cap-held shards survive one tick (3h cadence); retire only >5h old
    if m and m.group(1) < (t - __import__("datetime").timedelta(hours=5)).strftime("%Y%m%d-%H") and not started(p) and not running(p):
        txt = open(p, encoding="utf-8").read()
        if "상태: QUEUED" in txt and not a.dry_run:
            open(p, "w", encoding="utf-8", newline="\r\n").write(re.sub(r"상태: QUEUED #\d+", "상태: RETIRED (stale hour)", txt, 1)); ret += 1
if ret: msgs.append(f"retired {ret} stale unstarted shard briefs")
before = t.strftime("%H:%M") < a.start
if before and not a.dry_run:
    msgs.append(f"BEFORE_{a.start}: lane B idle (no briefs written/dispatched)"); paths = []
else:
    outdir = tempfile.mkdtemp(prefix="demoreview-dry-") if a.dry_run else DL
    sys.argv = ["gen.py", "--n", str(N), "--hour", hour, "--out", outdir]
    import io, contextlib
    with contextlib.redirect_stdout(io.StringIO()): paths = G.main()
    lp = [p for p in paths if lint(p)[0]]
    msgs.append(f"generated {len(paths)} shard briefs ({'dry: ' + outdir if a.dry_run else 'Downloads'}) lint PASS {len(lp)}/{len(paths)}")
    pub = sum(s.get("public", 0) for s in json.load(open(os.path.join(os.path.dirname(G.__file__), "shards.json"), encoding="utf-8")) if s["k"] in G.ORDER[:N])
    msgs.append(f"public sends assigned this hour: {pub} (cap 3)")
todo = [p for p in paths if not running(p) and not started(p)]
n, res = slots(len(todo))
ok_n = 0
for p in todo[:n]:
    rc, out = dispatch(p, a.dry_run)
    if rc == 0 and ('"ok":  true' in out or "dryRun" in out or '"ok": true' in out): ok_n += 1
    else: msgs.append(f"dispatch {os.path.basename(p)[12:50]} rc={rc} {out.strip().splitlines()[-1][:70] if out.strip() else ''}")
msgs.append(f"{'dry-run would start' if a.dry_run else 'started'} {ok_n}/{len(todo)}; slots={n} (free {res['freeGB']}GB cpu {res['cpu']}% live {res['live']}); rest wait as QUEUED #9")
memf = os.path.join(HUB, "demoreview-memory", "MEMORY.md")
msgs.append(f"MEMORY.md {os.path.getsize(memf) if os.path.exists(memf) else 0} B (cap 6144)")
flag = "DRYRUN" if a.dry_run else state_flag(os.path.join(HUB, "demoreview-memory"), {"hour": hour, "m": [m for m in msgs if not m.startswith(('started', 'MEMORY'))]})
print(f"[demoreview] {t:%Y-%m-%d %H:%M} KST {flag} hour={hour} N={N}")
for m in msgs[:14]: print(m)
