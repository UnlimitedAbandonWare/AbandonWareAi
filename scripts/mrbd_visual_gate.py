#!/usr/bin/env python3
"""MRBD visual gate (SSOT docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md).

Renders the REAL Meta Ray-Ban Display page (main/resources/static/assets/display/meta/index.html
+ receiver.js) at 600x600 in headless Chromium against a fake lens API (no server, 18180 untouched),
over font x line-count x hint/cue/status cases. Writes screenshots + verdict.json + SUMMARY.md to
var/diagnostics/mrbd-visual/<ts>-<label>/ and exits 1 when any HIGH finding (overlap, outside 600x600,
clipped text, stage overflow, lost transcript tail) exists.

  python -B scripts/mrbd_visual_gate.py                       # current tree
  python -B scripts/mrbd_visual_gate.py --receiver X.js --label staged   # temp copy, real file untouched
  python -B scripts/mrbd_visual_gate.py --patch data/.../STAGED.patch --base X.js --label staged
  python -B scripts/mrbd_visual_gate.py --static-root DIR --label copy   # render + hash from DIR tree
  python -B scripts/mrbd_visual_gate.py --overlays --label overlay-live  # Luna/Nova overlay cases
  python -B scripts/mrbd_visual_gate.py --quick               # 12 worst cases only
  python -B scripts/mrbd_visual_gate.py --dry-run --json      # resolved config, no browser, no artifacts
Exit: 0 PASS/WARN only, 1 FAIL, 2 setup error.
"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATIC = os.path.join(ROOT, 'main', 'resources', 'static')
RECEIVER = os.path.join(STATIC, 'assets', 'display', 'meta', 'receiver.js')
DRIVER = os.path.join(HERE, 'mrbd_visual_gate.cjs')
OVERLAY_CASES = os.path.join(HERE, 'mrbd_overlay_cases.json')

KO = ('지금 말씀하신 일정은 다음 주 화요일 오후 세 시로 확정하고 회의실은 삼층 대회의실을 쓰기로 했습니다. '
      '자료는 월요일까지 공유하고 예산 표는 재무팀 검토를 받은 뒤 최종본으로 올리겠습니다. ')
KO_SHORT = ('네 맞아요. 화요일 세 시요. 삼층 회의실입니다. 자료는 월요일까지. 예산은 재무팀 검토 후. '
            '장비는 미리 빌려요. 질문 있으세요? 좋습니다. 다음 안건으로 가죠. ')
HINT = ('핵심 답변: 일정 확정은 화요일 15시, 장소는 3층 대회의실입니다. 근거는 지난 회의록과 예산 검토 결과이며, '
        '질문이 나오면 재무팀 승인 일정과 자료 공유 마감(월요일)을 먼저 말하세요. 추가로 위험 요인은 장비 대여 지연입니다. ')


def text_of(base, n):
    s = (base * (n // len(base) + 2))
    return s[:n].rstrip()


def disp(tf, hf, tl, hl, **kw):
    d = dict(transcriptFontPx=tf, hintFontPx=hf, transcriptMaxLines=tl, hintPageLines=hl,
             transcriptTtlMs=100000, hintTtlMs=100000, autoPageMs=0, hintTargetChars=1100)
    d.update(kw)
    return d


def case(cid, group, desc, display, conversation='', hint='', **extra):
    import re
    conv = conversation
    c = {'id': cid, 'group': group, 'desc': desc,
         'payload': {'conversation': conv, 'hint': hint, 'hintId': ('h-' + cid) if hint else None,
                     'display': display},
         'expect': {}}
    if conv:
        c['expect']['transcriptTail'] = re.sub(r'\s+', ' ', conv).strip()
        c['expect']['minTranscriptLines'] = 3
    if hint:
        c['expect']['hint'] = True
    if c['payload']['hintId'] is None:
        del c['payload']['hintId']
    c.update(extra)
    return c


def build_cases(quick=False):
    cs = []
    conv, hint = text_of(KO_SHORT, 280), text_of(HINT, 1100)
    longconv = text_of(KO, 280)
    for f in (20, 26, 30, 36):
        for tl in (3, 8):
            for hl in (4, 13):
                cs.append(case(f'cue-f{f}-t{tl}-h{hl}', 'cue+transcript', 'worst case: long hint + 280-char transcript (short clauses fill the band)',
                               disp(f, f, tl, hl), conv, hint))
            cs.append(case(f'tr-f{f}-t{tl}', 'transcript-only', 'no cue, long transcript', disp(f, f, tl, 11), conv))
            cs.append(case(f'longsent-f{f}-t{tl}', 'long-sentence', 'transcript of long sentences, cut mid-sentence (ASR streaming)', disp(f, f, tl, 11), longconv))
        cs.append(case(f'cueonly-f{f}-h13', 'cue-only', 'hint only, no transcript', disp(f, f, 4, 13), '', hint))
    for name, d in (('DEFAULT', disp(26, 26, 4, 11)), ('READ_EASY', disp(30, 30, 8, 8)), ('DENSE', disp(22, 22, 8, 13))):
        cs.append(case(f'preset-{name}', 'preset', 'LensDisplayPrefs preset', d, conv, hint))
    cs.append(case('mixed-h36-t20-t8-h13', 'mixed', 'big hint, small transcript', disp(20, 36, 8, 13), conv, hint))
    cs.append(case('mixed-h20-t36-t8-h13', 'mixed', 'small hint, big transcript', disp(36, 20, 8, 13), conv, hint))
    cs.append(case('longsent-cue-f36-t8-h13', 'long-sentence', 'long sentences + long cue', disp(36, 36, 8, 13), longconv, hint))
    cs.append(case('short-cue-f36-t8', 'cue+transcript', 'one-line hint, big transcript', disp(36, 36, 8, 13), conv, '네, 화요일 15시입니다.'))
    tok = 'https://abandonwareai.kro.kr/assist/display/lens/' + 'x' * 160
    cs.append(case('token-f36-t3', 'unbroken', 'unbroken URL token in transcript+hint', disp(36, 36, 3, 4), tok[:280], tok))
    en = text_of('The meeting is confirmed for Tuesday at 3 pm in the third-floor conference room; budget review follows. ', 280)
    cs.append(case('english-f30-t8-h13', 'language', 'English text', disp(30, 30, 8, 13), en, text_of('Answer first: Tuesday 3 pm, room 3F. Then mention the finance sign-off and Monday deadline. ', 1100)))
    av = disp(36, 36, 8, 13, autoVoiceTrigger={'modeEnabled': True, 'hintsEnabled': True, 'hintLines': 9, 'hintChars': 500, 'language': 'ko'})
    c = case('autovoice-f36-t8', 'autovoice', 'auto-voice atomic hint mode', av, conv, text_of(HINT, 500))
    c['payload']['autoVoiceTrigger'] = {'state': 'ACTIVE', 'appliedHintLines': 9, 'appliedHintChars': 500}
    cs.append(c)
    for cid, st, rx, d in (('status-expired-404', 404, 'expired', 'link expired (long status line)'),
                           ('status-denied-403', 403, 'denied', 'link denied'),
                           ('status-waiting', None, 'Waiting', 'connected, nothing to show')):
        c = case(cid, 'status', d, disp(36, 36, 8, 13))
        if st:
            c['httpStatus'] = st
        c['waitStatus'] = rx
        cs.append(c)
    if quick:
        keep = {'longsent-f36-t3', 'cue-f36-t8-h13', 'cue-f36-t8-h4', 'cue-f30-t8-h13', 'cue-f20-t8-h13', 'tr-f36-t8', 'cueonly-f36-h13',
                'preset-READ_EASY', 'mixed-h36-t20-t8-h13', 'mixed-h20-t36-t8-h13', 'token-f36-t3', 'autovoice-f36-t8', 'status-expired-404'}
        cs = [c for c in cs if c['id'] in keep]
    return cs


def apply_unified(src_text, patch_text):
    """Minimal unified-diff applier for a single file (context must match exactly)."""
    import re
    lines = src_text.split('\n')
    out, i = [], 0
    hunks = re.split(r'^(?=@@ )', patch_text, flags=re.M)[1:]
    for h in hunks:
        hl = h.split('\n')
        m = re.match(r'@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@', hl[0])
        old = [l[1:] for l in hl[1:] if l[:1] in (' ', '-')]
        new = [l[1:] for l in hl[1:] if l[:1] in (' ', '+')]
        start = int(m.group(1)) - 1
        cands = [p for p in range(max(i, start - 399), min(len(lines), start + 400))
                 if lines[p:p + len(old)] == old]
        if not cands:
            raise ValueError('hunk does not apply: ' + hl[0])
        best_d = min(abs(p - start) for p in cands)
        nearest = [p for p in cands if abs(p - start) == best_d]
        if len(nearest) > 1:
            raise ValueError('ambiguous hunk context (%d matches, %d at closest distance %d): %s'
                             % (len(cands), len(nearest), best_d, hl[0]))
        pos = nearest[0]
        out.extend(lines[i:pos])
        out.extend(new)
        i = pos + len(old)
    out.extend(lines[i:])
    return '\n'.join(out)


def find_node_pw():
    cands = [os.path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core'),
             os.path.join(ROOT, 'node_modules', 'playwright-core'), os.path.join(ROOT, 'node_modules', 'playwright'),
             os.path.join(os.environ.get('APPDATA', ''), 'npm', 'node_modules', 'openclaw', 'node_modules', 'playwright-core'),
             'playwright-core', 'playwright']
    chrome = next((p for p in (os.environ.get('MRBD_GATE_CHROME', ''),
                               r'C:\Program Files\Google\Chrome\Application\chrome.exe',
                               '/usr/bin/google-chrome', '/usr/bin/chromium') if p and os.path.exists(p)), '')
    return [c for c in cands if not os.path.isabs(c) or os.path.exists(c)], chrome


def sha12(p):
    import hashlib
    return hashlib.sha256(open(p, 'rb').read()).hexdigest()[:12].upper()


def hash_source_paths(static_root, receiver_override):
    """Files the verdict hashes: the receiver actually rendered (override wins)
    and index.html — both under static_root unless an override path is given."""
    meta = os.path.join(static_root, 'assets', 'display', 'meta')
    recv = os.path.abspath(receiver_override) if receiver_override else os.path.join(meta, 'receiver.js')
    return recv, os.path.join(meta, 'index.html')


def parse_args(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--receiver', help='render this receiver.js copy instead of the tree file')
    ap.add_argument('--patch', help='unified diff to apply to --base (or tree receiver.js) in a temp copy')
    ap.add_argument('--base', help='base file for --patch (default: receiver.js under --static-root/tree)')
    ap.add_argument('--static-root', help='serve AND hash this static tree (staged copy) instead of the live one')
    ap.add_argument('--overlays', action='store_true', help='run overlay cases (mrbd_overlay_cases.json) instead of the transcript matrix')
    ap.add_argument('--label', default='tree')
    ap.add_argument('--out', help='output dir (default var/diagnostics/mrbd-visual/<ts>-<label>)')
    ap.add_argument('--quick', action='store_true')
    ap.add_argument('--dry-run', action='store_true',
                    help='print the resolved gate config and exit 0 (no browser, no artifacts)')
    ap.add_argument('--json', action='store_true',
                    help='emit machine-readable JSON on stdout (dry-run config or run verdict)')
    return ap.parse_args(argv)


def dry_run_conf(a, static_root, ts, out):
    """Resolve the gate config without writing artifacts or launching the browser."""
    import shutil
    pw, chrome = find_node_pw()
    cases = load_cases(a)
    return {'gate': 'mrbd-visual', 'dryRun': True, 'label': a.label, 'ts': ts, 'out': out,
            'staticRoot': static_root,
            'receiverOverride': os.path.abspath(a.receiver) if a.receiver else None,
            'patch': a.patch, 'base': a.base, 'overlays': bool(a.overlays), 'quick': bool(a.quick),
            'chrome': chrome, 'playwrightCandidates': pw, 'node': shutil.which('node'),
            'cases': len(cases), 'caseIds': [c['id'] for c in cases]}


def load_cases(a):
    if a.overlays:
        import json
        cases = json.load(open(OVERLAY_CASES, encoding='utf-8'))
        for c in cases:
            c['overlay'] = True
        return cases
    return build_cases(a.quick)


def main(argv=None):
    import json, time
    a = parse_args(argv)
    static_root = os.path.abspath(a.static_root) if a.static_root else STATIC
    ts = time.strftime('%Y%m%d-%H%M%S')
    out = os.path.abspath(a.out or os.path.join(ROOT, 'var', 'diagnostics', 'mrbd-visual', f'{ts}-{a.label}'))
    if a.dry_run:
        conf = dry_run_conf(a, static_root, ts, out)
        if a.json:
            print(json.dumps(conf, ensure_ascii=False))
        else:
            print(f"mrbd_visual_gate dry-run label={a.label} cases={conf['cases']}"
                  f" overlays={conf['overlays']} quick={conf['quick']}")
            print('out: ' + conf['out'])
            print('staticRoot: ' + conf['staticRoot'])
            print('node: ' + str(conf['node']) + ' chrome: ' + (conf['chrome'] or '(none)'))
            print('playwright: ' + (', '.join(conf['playwrightCandidates']) or '(none)'))
            if conf['receiverOverride']:
                print('receiverOverride: ' + conf['receiverOverride'])
        return 0
    os.makedirs(out, exist_ok=True)
    import shutil, subprocess
    recv = a.receiver
    if a.patch:
        base = a.base or os.path.join(static_root, 'assets', 'display', 'meta', 'receiver.js')
        patched = apply_unified(open(base, encoding='utf-8').read(), open(a.patch, encoding='utf-8').read())
        recv = os.path.join(out, 'receiver.patched.js')
        open(recv, 'w', encoding='utf-8', newline='').write(patched)
    recv = os.path.abspath(recv) if recv else None
    pw, chrome = find_node_pw()
    cases = load_cases(a)
    conf = {'label': a.label, 'out': out, 'staticRoot': static_root, 'receiverOverride': recv, 'chrome': chrome,
            'playwrightCandidates': pw, 'cases': cases}
    cpath = os.path.join(out, 'gate-config.json')
    json.dump(conf, open(cpath, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    node = shutil.which('node')
    if not node:
        print('GATE_SETUP_ERROR node not found'); return 2
    t0 = time.time()
    r = subprocess.run([node, DRIVER, cpath], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
    open(os.path.join(out, 'driver.log'), 'w', encoding='utf-8').write(r.stdout + '\n' + r.stderr)
    if r.returncode != 0 or not os.path.exists(os.path.join(out, 'raw-results.json')):
        print('GATE_SETUP_ERROR driver exit', r.returncode, (r.stderr or r.stdout)[-400:]); return 2
    raw = json.load(open(os.path.join(out, 'raw-results.json'), encoding='utf-8'))
    res = raw['results']
    counts = {k: sum(1 for x in res if x['verdict'] == k) for k in ('PASS', 'WARN', 'FAIL')}
    rules = {}
    for x in res:
        for f in x['findings']:
            rules[f"{f['sev']}:{f['rule']}"] = rules.get(f"{f['sev']}:{f['rule']}", 0) + 1
    target, index_path = hash_source_paths(static_root, recv)
    verdict = {'gate': 'mrbd-visual', 'label': a.label, 'ts': ts, 'receiver': os.path.relpath(target, ROOT) if target.startswith(ROOT) else target,
               'receiver_sha12': sha12(target), 'index_sha12': sha12(index_path),
               'cases': len(res), 'counts': counts, 'rules': rules, 'page_errors': raw.get('pageErrors', []),
               'elapsed_s': round(time.time() - t0, 1), 'contact_sheet': 'contact-sheet.png',
               'fails': [{'id': x['id'], 'shot': x['shot'], 'findings': x['findings']} for x in res if x['verdict'] != 'PASS'],
               'result': 'FAIL' if counts['FAIL'] else 'PASS'}
    if a.static_root:
        verdict['staticRoot'] = os.path.relpath(static_root, ROOT) if static_root.startswith(ROOT) else static_root
    json.dump(verdict, open(os.path.join(out, 'verdict.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    md = [f"# MRBD visual gate {a.label} {ts}", f"receiver {verdict['receiver']} sha12 {verdict['receiver_sha12']} | index sha12 {verdict['index_sha12']}",
          f"RESULT {verdict['result']} cases={len(res)} PASS={counts['PASS']} WARN={counts['WARN']} FAIL={counts['FAIL']} rules={rules}",
          f"page errors: {len(verdict['page_errors'])}", '', '| case | verdict | findings | shot |', '|---|---|---|---|']
    for x in res:
        md.append(f"| {x['id']} | {x['verdict']} | {'; '.join(f['rule'] + ' ' + f['detail'] for f in x['findings'])[:220]} | {x['shot']} |")
    open(os.path.join(out, 'SUMMARY.md'), 'w', encoding='utf-8').write('\n'.join(md) + '\n')
    if a.json:
        print(json.dumps(verdict, ensure_ascii=False))
    else:
        print(f"mrbd_visual_gate: {verdict['result']} label={a.label} cases={len(res)} PASS={counts['PASS']} WARN={counts['WARN']} FAIL={counts['FAIL']} rules={rules}")
        print('artifact: ' + out)
    return 1 if counts['FAIL'] else 0


if __name__ == '__main__':
    sys.exit(main())
