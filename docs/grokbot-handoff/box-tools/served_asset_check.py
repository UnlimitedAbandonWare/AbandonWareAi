#!/usr/bin/env python3
"""Read-only check: is the browser actually getting the file you edited, is the
model id a saved setting points at selectable on the live server, and (with
--resolve) what model will a Nova Focus request REALLY use and why.

Usage (PowerShell, from the project root C:\\AbandonWare\\demo-1\\demo-1\\src):
  $env:PYTHONIOENCODING='utf-8'
  # 1) old mode (unchanged): served asset sha + catalog selectable
  python -B C:\\Users\\nninn\\grokbot-tools\\served_asset_check.py `
      main/resources/static/assets/display/display-focus-controls.js `
      --model llmrouter.openai-economy --model chatgpt-oauth:gpt-5.6-luna
  # 2) effective model resolver (symptom: model/settings/no answer)
  python -B C:\\Users\\nninn\\grokbot-tools\\served_asset_check.py --resolve
  python -B ... --resolve --owner-hash 33d5f21b86f3 --json-out var\\effective-model.json

--resolve joins four things nothing else joins:
  saved profile (nova_focus_profile via scripts/db_agent.py, SELECT only)
  + runtime catalog (/api/chat/models selectable)
  + recent focus terminal events (/api/diagnostics/debug/events)
  + runtime freshness (var/dev-reload/dev-reload.log last Spring restart vs
    source mtimes) + preset writer order in display-focus-controls.js
and prints verdict codes, worst first:
  MODEL_NOT_SELECTABLE  saved FIXED model is missing/not selectable -> fix the
                        WRITER (preset/save validation), not the default
  STALE_RUNTIME         a watched source changed after the last Spring restart
                        or a served asset differs from source -> reload first
  PRESET_WRITER_RISK    a preset regex list puts a non-selectable id before luna
  DEFAULT_SHADOWED_BY_PROFILE  owner is FIXED: AUTO/default edits cannot reach it
  PROFILE_UNREAD        profile could not be read (db_agent missing/failed)
  OK
Exit: 0 = OK/info only, 1 = any actionable verdict or mismatch, 2 = server
unreachable. No writes (except --json-out), no secrets: owner keys are only
shown as 12-hex hashes, settings_json is reduced to model fields.
"""
import argparse, datetime, hashlib, json, os, pathlib, re, subprocess, sys, urllib.request

KST = datetime.timezone(datetime.timedelta(hours=9))
SECRETISH = re.compile(r'(sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,}|ghp_[A-Za-z0-9]{12,}|Bearer\s+\S+|(?i:api[_-]?key|token|secret|password)\s*[=:]\s*\S+)')
WATCH_GLOBS = ['main/resources/application*.yml', 'main/java/com/example/lms/assist/NovaFocus*.java',
               'main/java/com/example/lms/service/ChatModelCatalogService.java',
               'main/resources/static/assets/display/display-focus*.js']
PRESET_JS = 'main/resources/static/assets/display/display-focus-controls.js'
ORDER = ['MODEL_NOT_SELECTABLE', 'STALE_RUNTIME', 'PRESET_WRITER_RISK', 'PROFILE_UNREAD',
         'DEFAULT_SHADOWED_BY_PROFILE', 'OK']
ACTIONABLE = {'MODEL_NOT_SELECTABLE', 'STALE_RUNTIME', 'PRESET_WRITER_RISK', 'PROFILE_UNREAD'}

def sha(b): return hashlib.sha256(b).hexdigest()
def mask(v):
    if isinstance(v, str): return SECRETISH.sub('***', v)
    if isinstance(v, dict): return {k: mask(x) for k, x in v.items()}
    if isinstance(v, list): return [mask(x) for x in v]
    return v
def kst(ms):
    try: return datetime.datetime.fromtimestamp(ms / 1000, KST).strftime('%Y-%m-%d %H:%M:%S KST')
    except Exception: return None

def http_json(url, timeout=8):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'Cache-Control': 'no-cache'}), timeout=timeout) as r:
        return json.load(r)

def check_assets(paths, root, base, prefix):
    rows, bad = [], 0
    for p in paths:
        rel = p.replace('\\', '/'); src = root / rel
        url_path = rel.split(prefix, 1)[1] if prefix in rel else rel
        url = base.rstrip('/') + '/' + url_path.lstrip('/')
        row = {'source': rel, 'url': url, 'sourceSha12': sha(src.read_bytes())[:12] if src.exists() else None}
        try:
            req = urllib.request.Request(url, headers={'Cache-Control': 'no-cache'})
            with urllib.request.urlopen(req, timeout=8) as r:
                body = r.read(); row.update(status=r.status, servedSha12=sha(body)[:12], cacheControl=r.headers.get('Cache-Control'))
        except Exception as e:
            row.update(error=type(e).__name__ + ': ' + str(e)[:120])
        row['match'] = row.get('servedSha12') is not None and row.get('servedSha12') == row['sourceSha12']
        bad |= not row['match']; rows.append(row)
    return rows, bad

def catalog_index(cat):
    if isinstance(cat, dict): cat = cat.get('models') or cat.get('items') or []
    return {x.get('id'): x for x in cat if isinstance(x, dict)}

def check_models(ids, by):
    rows, bad = [], 0
    for m in ids:
        x = by.get(m); row = {'id': m, 'present': x is not None}
        if x: row.update({k: x.get(k) for k in ('provider', 'modelId', 'selectable', 'reason', 'status')})
        bad |= not (x and x.get('selectable') is True); rows.append(row)
    return rows, bad

# ---- resolver pieces (each returns plain dicts; injectable for tests) ----
PROFILE_SQL = ("SELECT LOWER(LEFT(RAWTOHEX(HASH('SHA-256', STRINGTOUTF8(owner_key))),12)) AS owner_hash, "
               "settings_version, settings_json FROM nova_focus_profile WHERE channel='live' "
               "ORDER BY settings_version DESC LIMIT 20")

def read_profiles(root, runner=None):
    """SELECT-only through the project's existing scripts/db_agent.py."""
    agent = root / 'scripts' / 'db_agent.py'
    if runner is None:
        if not agent.exists(): return {'ok': False, 'reason': 'db_agent_missing'}
        def runner():
            env = dict(os.environ, PYTHONIOENCODING='utf-8')
            r = subprocess.run([sys.executable, '-B', str(agent), 'query', '--via', 'live', '--sql', PROFILE_SQL,
                                '--max-rows', '20'], capture_output=True, timeout=30, cwd=str(root), env=env)
            return r.returncode, r.stdout.decode('utf-8-sig', 'replace')
    try:
        code, out = runner(); d = json.loads(out)
    except Exception as e:
        return {'ok': False, 'reason': 'db_agent_failed:' + type(e).__name__}
    cols = d.get('columns', []); rows = []
    for item in d.get('rows', []):
        row = item if isinstance(item, dict) else dict(zip(cols, item)); row = {k.lower(): v for k, v in row.items()}
        try: s = json.loads(row.get('settings_json') or '{}')
        except Exception: s = {}
        rows.append({'ownerHash': str(row.get('owner_hash') or '')[:12], 'settingsVersion': row.get('settings_version'),
                     'answerSelection': mask(s.get('answerSelection')), 'webSearchEnabled': s.get('webSearchEnabled'),
                     'reasoningPreset': s.get('reasoningPreset')})
    return {'ok': bool(d.get('ok', code == 0)), 'via': d.get('via'), 'rows': rows}

def recent_focus(events, limit=5):
    if isinstance(events, dict): events = events.get('events') or events.get('items') or []
    out = []
    for e in events:
        d = (e.get('data') if isinstance(e, dict) else None) or {}
        if d.get('stage') != 'focus_terminal': continue
        am = d.get('answerModel') or {}
        out.append({'at': kst(e.get('tsMs') or d.get('observedAtMs') or 0), 'tsMs': e.get('tsMs'),
                    'ownerHash': str(d.get('ownerHash', '')).replace('hash:', '')[:12],
                    'outcome': d.get('outcome'), 'reasonCode': d.get('reasonCode'),
                    'exceptionClass': d.get('exceptionClass'), 'latencyMs': d.get('latencyMs'),
                    'serverInstanceHash': d.get('serverInstanceHash'),
                    'fallbackReason': am.get('focus.selection.fallbackReason') or am.get('fallbackReason'),
                    'selectedModel': am.get('selectedModel') or am.get('effectiveModel')})
    out.sort(key=lambda r: r.get('tsMs') or 0, reverse=True)
    return out[:limit]

RESTART_RE = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[DEV-RELOAD\] .*Spring restart')
def freshness(root, log_text=None):
    log = root / 'var' / 'dev-reload' / 'dev-reload.log'
    if log_text is None:
        log_text = log.read_text(encoding='utf-8', errors='replace') if log.exists() else ''
    last = None
    for line in log_text.splitlines():
        m = RESTART_RE.match(line)
        if m: last = m.group(1)
    res = {'lastSpringRestart': (last + ' KST') if last else None, 'newerThanRestart': []}
    if not last: res['note'] = 'no Spring restart line in dev-reload.log'; return res
    t = datetime.datetime.strptime(last, '%Y-%m-%d %H:%M:%S').replace(tzinfo=KST).timestamp()
    for g in WATCH_GLOBS:
        for p in root.glob(g):
            if p.is_file() and p.stat().st_mtime > t + 1:
                res['newerThanRestart'].append({'file': p.relative_to(root).as_posix(),
                    'mtime': datetime.datetime.fromtimestamp(p.stat().st_mtime, KST).strftime('%H:%M:%S KST')})
    return res

PRESET_LINE = re.compile(r'\[[^\]\n]*/[^/\n]*/i[^\]\n]*\]')
def preset_order(root, by):
    p = root / PRESET_JS
    if not p.exists(): return {'file': PRESET_JS, 'present': False}
    hits = []
    for n, line in enumerate(p.read_text(encoding='utf-8', errors='replace').splitlines(), 1):
        if not re.search(r'/luna/i', line): continue
        for arr in PRESET_LINE.findall(line):
            pats = re.findall(r'/([^/\n]+)/i', arr)
            if not any('luna' in x for x in pats): continue
            first = pats[0]
            before = [x for x in pats[:pats.index(next(x for x in pats if 'luna' in x))]]
            # which catalog ids would the earlier patterns hit, and are they selectable?
            risky = []
            for pat in before:
                for cid, x in by.items():
                    if cid and re.search(pat, cid, re.I) and x.get('selectable') is not True:
                        risky.append(cid)
            hits.append({'line': n, 'patterns': pats, 'firstPattern': first,
                         'nonSelectableBeforeLuna': sorted(set(risky))})
    return {'file': PRESET_JS, 'present': True, 'lists': hits}

def resolve(a, root, http=http_json, profile_runner=None, log_text=None):
    base = a.base.rstrip('/'); out = {'checkedAt': datetime.datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S KST')}
    try: by = catalog_index(http(base + '/api/chat/models'))
    except Exception as e: return {'verdicts': ['SERVER_UNREACHABLE'], 'error': type(e).__name__ + ': ' + str(e)[:120]}, 2
    try: focus = recent_focus(http(base + '/api/diagnostics/debug/events?limit=500'))
    except Exception as e: focus = []; out['eventsError'] = type(e).__name__
    out['recentFocusTerminals'] = focus
    owner = (a.owner_hash or '').replace('hash:', '')[:12] or next((f['ownerHash'] for f in focus if f['ownerHash']), '')
    out['ownerHash'] = owner or None
    prof = read_profiles(root, profile_runner); verdicts = []; why = []
    row = None
    if prof.get('ok'):
        cands = [r for r in prof['rows'] if not owner or r['ownerHash'] == owner]
        row = max(cands, key=lambda r: r.get('settingsVersion') or 0) if cands else None
    out['profile'] = row if row else {'readOk': prof.get('ok'), 'reason': prof.get('reason') or 'owner_not_found'}
    if row is None:
        verdicts.append('PROFILE_UNREAD'); why.append('saved profile not read; do not assume AUTO/defaults apply')
    sel = (row or {}).get('answerSelection') or {}
    mode = sel.get('mode') or ('AUTO' if row else None)
    model = sel.get('modelId'); routing = sel.get('routing') or {}
    eff = {'mode': mode, 'requestedModel': model, 'executionTarget': routing.get('executionTarget'),
           'fallbackAllowed': routing.get('effectiveFallbackAllowed', routing.get('fallbackAllowed'))}
    if mode == 'FIXED':
        x = by.get(model); eff['catalog'] = {k: x.get(k) for k in ('selectable', 'reason', 'provider', 'modelId')} if x else None
        if not x or x.get('selectable') is not True:
            verdicts.append('MODEL_NOT_SELECTABLE')
            why.append(f'FIXED {model} is {"absent" if not x else "selectable=" + str(x.get("selectable"))} in /api/chat/models'
                       + ('; fallback OFF -> admission fails before ChatWorkflow' if not eff['fallbackAllowed'] else ''))
        verdicts.append('DEFAULT_SHADOWED_BY_PROFILE')
        why.append('owner is FIXED: AUTO default / yml default changes do not reach this owner')
    out['effective'] = eff
    out['freshness'] = fr = freshness(root, log_text)
    if fr.get('newerThanRestart'):
        verdicts.append('STALE_RUNTIME'); why.append(f"{len(fr['newerThanRestart'])} watched file(s) changed after last Spring restart {fr['lastSpringRestart']}")
    if a.paths:
        assets, bad = check_assets(a.paths, root, base, a.static_prefix); out['assets'] = assets
        if bad and 'STALE_RUNTIME' not in verdicts: verdicts.append('STALE_RUNTIME'); why.append('served asset sha != source sha')
    out['presetWriter'] = pw = preset_order(root, by)
    if any(h['nonSelectableBeforeLuna'] for h in pw.get('lists', [])):
        verdicts.append('PRESET_WRITER_RISK')
        why.append('preset list matches a non-selectable id before luna: ' + ', '.join(
            f"{PRESET_JS}:{h['line']} -> {h['nonSelectableBeforeLuna']}" for h in pw['lists'] if h['nonSelectableBeforeLuna']))
    if not verdicts: verdicts = ['OK']
    verdicts = sorted(set(verdicts), key=ORDER.index)
    out['verdicts'] = verdicts; out['why'] = why
    out['next'] = {'MODEL_NOT_SELECTABLE': 'fix the writer (preset picks selectable only + save-time validation); do not edit AUTO defaults',
                   'STALE_RUNTIME': 'reload via demo1-dev-reload and re-run this check before any live test',
                   'PRESET_WRITER_RISK': 'reorder/filter preset by catalog selectable (lease owner only)',
                   'PROFILE_UNREAD': 'read the profile (db_agent SELECT) before choosing a file',
                   'DEFAULT_SHADOWED_BY_PROFILE': 'target the saved FIXED selection path, not defaults',
                   'OK': 'model path is reachable; look downstream (ChatWorkflow/provider)'}[verdicts[0]]
    return out, (1 if set(verdicts) & ACTIONABLE else 0)

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('paths', nargs='*', help='source files (relative to --root)')
    ap.add_argument('--root', default='.')
    ap.add_argument('--base', default='http://127.0.0.1:18180')
    ap.add_argument('--static-prefix', default='main/resources/static/')
    ap.add_argument('--model', action='append', default=[], help='catalog id to check')
    ap.add_argument('--resolve', action='store_true', help='effective model resolver (Nova Focus)')
    ap.add_argument('--owner-hash', default='', help='12-hex ownerHash; default = owner of latest focus_terminal')
    ap.add_argument('--json-out', default='', help='also write the JSON result here')
    a = ap.parse_args(argv)
    root = pathlib.Path(a.root).resolve()
    if a.resolve:
        out, code = resolve(a, root)
        if a.model:
            try: out['models'] = check_models(a.model, catalog_index(http_json(a.base.rstrip('/') + '/api/chat/models')))[0]
            except Exception: pass
    else:
        out, bad = {'assets': [], 'models': []}, 0
        out['assets'], bad = check_assets(a.paths, root, a.base, a.static_prefix)
        if a.model:
            try: cat = http_json(a.base.rstrip('/') + '/api/chat/models')
            except Exception as e:
                print(json.dumps({'error': 'catalog_unreachable', 'detail': str(e)[:120]})); return 2
            rows, b2 = check_models(a.model, catalog_index(cat)); out['models'] = rows; bad |= b2
        code = 1 if bad else 0
    text = json.dumps(mask(out), ensure_ascii=False, indent=2)
    if a.json_out: pathlib.Path(a.json_out).write_text(text, encoding='utf-8')
    print(text)
    return code

if __name__ == '__main__':
    sys.exit(main())

