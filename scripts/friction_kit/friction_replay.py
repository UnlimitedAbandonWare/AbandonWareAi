"""Redacted KST session replay; STALL is an observation, never a process kill."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import re
import sys

KST = timezone(timedelta(hours=9))
HOT = ('ChatWorkflow.java', 'LangChainConfig.java', 'HybridWebSearchProvider.java')
KINDS = [('h2_lock', r'Database may be already in use'), ('barrier', r'instructional-not-acceptance|rejected by the\s+barrier'),
         ('lease', r'lease'), ('port', r'already in use|BindException'), ('gradle', r'Build failed|compileJava FAILED|Compilation failed'),
         ('test', r'tests? failed|AssertionError'), ('timeout', r'timed out|timeout')]

def ts(value):
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return stamp.timestamp() if stamp.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None

def events(path):
    with path.open(encoding='utf-8', errors='replace') as stream:
        for line in stream:
            try:
                row = json.loads(line)
                if isinstance(row, dict):
                    yield row
            except ValueError:
                continue

def scan_events(rows, observed_at, stall_min=15):
    last, pending, gaps = None, None, []
    for row in rows:
        at = ts(row.get('timestamp'))
        if at is None or at > observed_at:
            continue
        if last is not None and at-last >= stall_min*60:
            gaps.append({'at':last, 'min':round((at-last)/60,1), 'before':'orch_msg' if pending else 'other'})
        p = row.get('payload') or {}
        typ = p.get('type')
        if typ in ('function_call', 'custom_tool_call'):
            pending = None
            if p.get('name','').rsplit('.',1)[-1] in ('send_message','followup_task'):
                try:
                    args = json.loads(p.get('arguments') or p.get('input') or '{}')
                    if isinstance(args,dict) and args.get('target') == '/root':
                        pending = p.get('call_id') or 'unidentified'
                except (ValueError, TypeError):
                    pass
        elif typ in ('function_call_output','custom_tool_call_output'):
            if not pending or p.get('call_id') != pending:
                pending = None
        elif row.get('type') == 'event_msg' and typ in ('item_completed','item_started','token_usage_record','token_count'):
            pass  # Transport bookkeeping is not a resumed or completed task.
        else:
            pending = None
        last = at
    return {'stalled':bool(pending and last is not None and observed_at-last >= stall_min*60), 'last':last, 'gaps':gaps}

def observe_stalls(directory, observed_at, stall_min=15):
    result = []
    for path in sorted(Path(directory).glob('*.jsonl')):
        observation = scan_events(events(path), observed_at, stall_min)
        if observation['stalled']:
            last = observation['last']
            result.append({'session':hashlib.sha256(path.name.encode()).hexdigest()[:12],
                           'state':'STALL_WAITING_ORCH', 'lastEventAt':datetime.fromtimestamp(last,timezone.utc).isoformat(),
                           'idleMinutes':round((observed_at-last)/60,1)})
    return result

def publish_stalls(root, rows):
    # [WHY 2026-10-25] empty rows = nothing to publish; the registry lock
    # [WHY 2026-10-25] below would still mkdir data/agent-queue and create
    # [WHY 2026-10-25] .board.lock inside the observed root for a no-op,
    # [WHY 2026-10-25] violating the read-only board contract
    # [WHY 2026-10-25] (scripts.test_selfimprove before/after snapshot RED).
    if not rows:
        return
    from scripts.orch.intent.intent import registry_lock
    directory = Path(root) / 'data/agent-queue'
    with registry_lock(directory):
        path = directory / 'BROADCAST.md'
        previous = path.read_text(encoding='utf-8') if path.exists() else ''
        additions = []
        for row in rows:
            key = f"STALL_WAITING_ORCH session={row['session']} last={row['lastEventAt']}"
            if key not in previous:
                additions.append('- '+key+f" idle={row['idleMinutes']}m; observation only\n")
        if additions:
            with path.open('a',encoding='utf-8') as stream:
                stream.write(('\n' if previous and not previous.endswith('\n') else '')+''.join(additions))

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date',default=datetime.now(KST).strftime('%Y/%m/%d'))
    parser.add_argument('--from',dest='frm',default='07:00')
    parser.add_argument('--hours',type=float,default=8)
    parser.add_argument('--stall-min',type=float,default=15)
    parser.add_argument('--out',default='var/friction-replay')
    parser.add_argument('--sessions-dir')
    args = parser.parse_args(argv)
    start = datetime.strptime(args.date.replace('/','-')+' '+args.frm,'%Y-%m-%d %H:%M').replace(tzinfo=KST).timestamp()
    end = start+args.hours*3600
    directory = Path(args.sessions_dir) if args.sessions_dir else Path.home()/'.codex/sessions'/args.date
    failures, hot, gaps, calls, sessions, barriers = Counter(), defaultdict(set), [], 0, 0, 0
    for path in sorted(directory.glob('*.jsonl')):
        sid = hashlib.sha256(path.name.encode()).hexdigest()[:12]
        selected = [r for r in events(path) if start <= (ts(r.get('timestamp')) or 0) <= end]
        sessions += bool(selected)
        gaps.extend(dict(g,session=sid) for g in scan_events(selected,end,args.stall_min)['gaps'])
        for row in selected:
            p = row.get('payload') or {}
            if p.get('type') in ('function_call','custom_tool_call'):
                calls += 1
                arg = str(p.get('arguments') or p.get('input') or '')
                for name in HOT:
                    if name in arg:
                        hour = datetime.fromtimestamp(ts(row['timestamp']),KST).strftime('%H:00')
                        hot[hour+' '+name].add(sid)
            elif p.get('type') in ('function_call_output','custom_tool_call_output'):
                output = str(p.get('output',''))[:6000]
                match = re.search(r'"?exit_code"?\s*[:=]\s*(\d+)|Exit code:\s*(\d+)',output)
                if match and int(next(g for g in match.groups() if g)):
                    kind = next((k for k,rx in KINDS if re.search(rx,output,re.I)),'other')
                    failures[kind] += 1
                    barriers += kind == 'barrier'
    result = {'window':f'{args.date} {args.frm} +{args.hours}h KST','sessions':sessions,'calls':calls,
              'failTotal':sum(failures.values()),'fails':dict(failures),'barrierRejectCount':barriers,
              'gaps':{'count':len(gaps),'orchMsgBefore':sum(g['before']=='orch_msg' for g in gaps),'top':sorted(gaps,key=lambda g:-g['min'])[:15]},
              'hotOverlap':{k:len(v) for k,v in sorted(hot.items()) if len(v)>1},
              'hotOverlapMeaning':'mentions only; not proven write ownership',
              'tailStalls':observe_stalls(directory,end,args.stall_min)}
    out = Path(args.out); out.mkdir(parents=True,exist_ok=True)
    path = out/'baseline.json'
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'sessions':sessions,'calls':calls,'failTotal':sum(failures.values()),'gapCount':len(gaps),
                     'orchGapCount':result['gaps']['orchMsgBefore'],'saved':str(path)},ensure_ascii=False))
    return 0

if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    sys.exit(main())
