# reconcile.py - Abara 2026-11-02: sync demoreview brief "상태:" lines with dispatcher run evidence.
# DONE when verdict DONE/CHANNEL_DONE, or EXITED_UNVERIFIED + runner status passed/exit0 + stdout "STATUS: DONE".
# Unstarted shard briefs older than 5h -> RETIRED. Backups in Downloads\_demoreview_status_bak\<ts>\. usage: reconcile.py [--dry-run]
import os, re, sys, json, glob, time, shutil, datetime
DL = os.path.join(os.environ['USERPROFILE'], 'Downloads')
RUNS = r'C:\Users\nninn\grokbot-tools\devin-dispatch\runs'
dry = '--dry-run' in sys.argv
now = time.time(); ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
SHARD = re.compile(r'^PASTE_DEVIN_demoreview-\d{8}-\d{2}-s\d+_\d{8}\.txt$')
ST = re.compile(r'^(\ufeff?)상태:\s*QUEUED[^\r\n]*', re.M)
runs = sorted(os.listdir(RUNS)) if os.path.isdir(RUNS) else []
def rd(p):
    try: return open(p, encoding='utf-8', errors='replace').read()
    except Exception: return ''
def judge(stem):
    hits = [r for r in runs if stem in r]
    best = None
    for r in reversed(hits):
        d = os.path.join(RUNS, r); v = rd(os.path.join(d, 'verdict.txt')).strip()
        if v in ('DONE', 'CHANNEL_DONE'): return ('DONE', r, v)
        if v == 'EXITED_UNVERIFIED':
            try: s = json.loads(rd(os.path.join(d, 'runner-summary.json')) or '{}')
            except Exception: s = {}
            if str(s.get('status')) == 'passed' and s.get('exitCode') in (0, '0') and re.search(r'(?im)(상태|STATUS)\s*:\s*DONE', rd(os.path.join(d, 'stdout.txt'))):
                return ('DONE', r, 'EXITED_UNVERIFIED+runner-passed+STATUS:DONE')
        best = best or ('RUN', r, v)
    return best
cnt = {'before_stale': 0, 'done': 0, 'retired': 0, 'kept': 0, 'after_stale': 0}
for p in sorted(glob.glob(os.path.join(DL, 'PASTE_DEVIN_demoreview-*.txt'))):
    fn = os.path.basename(p); raw = open(p, 'rb').read(); txt = raw.decode('utf-8', errors='replace')
    m = ST.search(txt)
    if not m: continue
    age_h = (now - os.path.getmtime(p)) / 3600; shard = bool(SHARD.match(fn))
    stale = age_h > 5
    if stale: cnt['before_stale'] += 1
    j = judge(fn[:-4]); new = None
    if j and j[0] == 'DONE': new = f'상태: DONE (reconciled {ts} 소유: Abara; evidence run={j[1]} verdict={j[2]}) | was: ' + m.group(0).lstrip('\ufeff')[4:].strip(); cnt['done'] += 1
    elif shard and stale and not j: new = f'상태: RETIRED (reconciled {ts} 소유: Abara; never started, age {age_h:.1f}h > 5h) | was: ' + m.group(0).lstrip('\ufeff')[4:].strip(); cnt['retired'] += 1
    else:
        cnt['kept'] += 1
        if stale: cnt['after_stale'] += 1
        continue
    print(f'{fn}: -> {new[:60]}')
    if not dry:
        bd = os.path.join(DL, '_demoreview_status_bak', ts); os.makedirs(bd, exist_ok=True); shutil.copy2(p, bd)
        out = txt[:m.start()] + m.group(1) + new + txt[m.end():]
        open(p, 'wb').write(out.encode('utf-8'))
print('RECONCILE ' + json.dumps(cnt))