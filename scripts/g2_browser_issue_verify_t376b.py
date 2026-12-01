#!/usr/bin/env python3
"""t376u d-browser-issue-verify: anonymous live verify of G2 browser owner-token issuance.

Checks (anonymous, https://abandonwareai.kro.kr):
  1. /assets/g2-connect/index.html loads (200)
  2. GET /api/public/g2/owner-token/status -> issuanceEnabled, ownerGate=admin-session,
     ownerSession=false, tokenTtlSeconds=604800
  3. '관리자 로그인' control visible (real browser via playwright-core if available)
  4. no 'PowerShell'/'ConfirmManualStart'/'g2_confirm_owner' text
  5. no 'awxe_' text in DOM
  6. exactly ONE anonymous POST /owner-session/issue (Origin + CSRF from status)
     -> 403 {"error":"OWNER_LOGIN_REQUIRED"}
  7. screenshot PNG under OWN folder

Never prints token/csrf/cookie values - presence counts and sha256 prefixes only.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = 'https://abandonwareai.kro.kr'
PAGE_URL = BASE + '/assets/g2-connect/index.html'
STATUS_URL = BASE + '/api/public/g2/owner-token/status'
ISSUE_URL = BASE + '/api/public/g2/owner-token/owner-session/issue'
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OWN = os.path.join(ROOT_DIR, 'data', 'agent-handoff', 't376u', 'd-browser-issue-verify')
RESULTS = os.path.join(OWN, 'verify-results.json')
SHOT = os.path.join(OWN, 'g2-connect-anon.png')
HELPER = os.path.join(OWN, 'shot_helper.cjs')
UA = {'User-Agent': 't376u-d-browser-issue-verify/1.0'}

checks = []
def rec(name, verdict, detail=''):
    checks.append({'check': name, 'verdict': verdict, 'detail': detail})
    print('%-28s %-8s %s' % (name, verdict, detail), flush=True)

def sha12(b):
    return hashlib.sha256(b).hexdigest()[:12]

def http(req):
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()

def main():
    os.makedirs(OWN, exist_ok=True)

    # --- 1. page loads -------------------------------------------------------
    code, hdrs, body = http(urllib.request.Request(PAGE_URL, headers=UA))
    html = body.decode('utf-8', 'replace')
    rec('page_loads', 'PASS' if code == 200 and len(html) > 1000 else 'FAIL',
        'http=%d bytes=%d sha256=%s' % (code, len(body), sha12(body)))
    with open(os.path.join(OWN, 'page.html'), 'w', encoding='utf-8') as f:
        f.write(html)

    # --- 2. status fields ----------------------------------------------------
    req = urllib.request.Request(STATUS_URL, headers=dict(UA, Origin=BASE, Accept='application/json'))
    code, shdrs, sbody = http(req)
    status = {}
    try:
        status = json.loads(sbody.decode('utf-8', 'replace'))
    except Exception:
        pass
    ok = (code == 200 and status.get('issuanceEnabled') is True
          and status.get('ownerGate') == 'admin-session'
          and status.get('ownerSession') is False
          and status.get('tokenTtlSeconds') == 604800)
    rec('status_fields', 'PASS' if ok else 'FAIL',
        'http=%d enabled=%r gate=%r ownerSession=%r ttl=%r schema=%r' % (
            code, status.get('issuanceEnabled'), status.get('ownerGate'),
            status.get('ownerSession'), status.get('tokenTtlSeconds'),
            status.get('schemaVersion')))
    safe_status = {k: ('<present>' if k == 'csrf' and status.get(k) else status.get(k))
                   for k in ('schemaVersion', 'serviceOrigin', 'endpointPath', 'scope',
                             'tokenTtlSeconds', 'requestsPerMinute', 'issuanceEnabled',
                             'challenge', 'credential', 'csrf', 'ownerGate', 'ownerSession')}
    with open(os.path.join(OWN, 'status.json'), 'w', encoding='utf-8') as f:
        json.dump(safe_status, f, ensure_ascii=False, indent=2)

    csrf = status.get('csrf') or {}
    cookies = []
    for k, v in shdrs.items():
        if k.lower() == 'set-cookie':
            cookies.append(v.split(';', 1)[0])
    cookie_hdr = '; '.join(cookies)
    rec('status_csrf_present', 'PASS' if csrf.get('headerName') and csrf.get('value') else 'FAIL',
        'header=%s valueLen=%d cookieCount=%d' % (
            csrf.get('headerName'), len(csrf.get('value') or ''), len(cookies)))

    # --- 3. ONE anonymous POST /owner-session/issue --------------------------
    post_headers = dict(UA)
    post_headers.update({'Origin': BASE, 'Content-Type': 'application/json',
                         'Accept': 'application/json'})
    if csrf.get('headerName') and csrf.get('value'):
        post_headers[csrf['headerName']] = csrf['value']
    if cookie_hdr:
        post_headers['Cookie'] = cookie_hdr
    pcode, phdrs, pbody = http(urllib.request.Request(
        ISSUE_URL, data=b'{}', headers=post_headers, method='POST'))
    try:
        perr = json.loads(pbody.decode('utf-8', 'replace')).get('error')
    except Exception:
        perr = None
    ok = pcode == 403 and perr == 'OWNER_LOGIN_REQUIRED'
    rec('issue_403_owner_login', 'PASS' if ok else 'FAIL',
        'http=%d error=%r (1 anonymous POST)' % (pcode, perr))
    with open(os.path.join(OWN, 'issue-response.json'), 'w', encoding='utf-8') as f:
        json.dump({'http': pcode, 'error': perr, 'bodySha256': sha12(pbody)},
                  f, ensure_ascii=False, indent=2)

    # --- 4/5. static text checks on served HTML ------------------------------
    legacy = [s for s in ('PowerShell', 'ConfirmManualStart', 'g2_confirm_owner') if s in html]
    rec('no_legacy_text_html', 'PASS' if not legacy else 'FAIL', 'hits=%r' % legacy)
    rec('no_awxe_html', 'PASS' if 'awxe_' not in html else 'FAIL',
        'awxe_ in served html' if 'awxe_' in html else 'clean')
    rec('login_control_in_html',
        'PASS' if ('id="g2-owner-session-login"' in html and '관리자 로그인' in html) else 'FAIL',
        'anchor present' if 'g2-owner-session-login' in html else 'anchor missing')

    # --- 6/7. real browser: visibility + rendered DOM + screenshot -----------
    helper_src = r"""
const fs=require('fs'),path=require('path');
const ROOT=process.env.AWX_ROOT;
function loadPw(){
  for(const t of [path.join(ROOT,'var','input-verify','package.json'),
                  path.join(ROOT,'tools','lens_visual_check','package.json'),
                  path.join(ROOT,'package.json')]){
    try{return require('module').createRequire(t)('playwright-core')}catch(e){}
  }
  try{return require('playwright-core')}catch(e){}
  return null;
}
const pw=loadPw();
if(!pw){console.log(JSON.stringify({ok:false,err:'NO_PLAYWRIGHT'}));process.exit(3)}
const CH=[process.env.LVC_CHROME,
  path.join(process.env.LOCALAPPDATA||'','ms-playwright','chromium-1187','chrome-win','chrome.exe'),
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe']
  .find(p=>p&&fs.existsSync(p));
if(!CH){console.log(JSON.stringify({ok:false,err:'NO_CHROME'}));process.exit(3)}
(async()=>{
  const out={ok:true,chrome:path.basename(CH)};
  const b=await pw.chromium.launch({executablePath:CH,headless:true});
  const pg=await b.newPage({viewport:{width:760,height:900}});
  const resp=await pg.goto(process.env.TARGET,{waitUntil:'domcontentloaded',timeout:30000});
  out.pageHttp=resp?resp.status():0;
  await pg.waitForTimeout(6000);
  const el=await pg.$('#g2-owner-session-login');
  out.loginVisible=el?await el.isVisible():false;
  out.loginText=el?(await el.innerText()).trim():null;
  out.readiness=await pg.evaluate(()=>{const e=document.getElementById('g2-owner-token-readiness');return e?e.textContent.trim():null});
  const bodyText=await pg.evaluate(()=>document.body.innerText);
  const dom=await pg.evaluate(()=>document.documentElement.outerHTML);
  out.legacyHits=['PowerShell','ConfirmManualStart','g2_confirm_owner'].filter(s=>bodyText.includes(s));
  out.awxeInDom=dom.includes('awxe_');
  await pg.screenshot({path:process.env.SHOT,fullPage:true});
  await b.close();
  console.log(JSON.stringify(out));
})().catch(e=>{console.log(JSON.stringify({ok:false,err:String(e&&e.message||e).slice(0,200)}));process.exit(4)});
"""
    with open(HELPER, 'w', encoding='utf-8', newline='\n') as f:
        f.write(helper_src)
    env = dict(os.environ, AWX_ROOT=ROOT_DIR, TARGET=PAGE_URL, SHOT=SHOT)
    try:
        r = subprocess.run(['node', HELPER], capture_output=True, text=True,
                           timeout=90, env=env)
        bj = {}
        try:
            bj = json.loads((r.stdout or '').strip().splitlines()[-1])
        except Exception:
            pass
    except Exception as e:
        bj = {'ok': False, 'err': 'SPAWN:' + str(e)[:120]}
        r = None
    with open(os.path.join(OWN, 'browser-probe.json'), 'w', encoding='utf-8') as f:
        json.dump(bj, f, ensure_ascii=False, indent=2)

    if bj.get('ok'):
        rec('login_control_visible',
            'PASS' if bj.get('loginVisible') and '관리자 로그인' in (bj.get('loginText') or '') else 'FAIL',
            'visible=%r text=%r readiness=%r' % (
                bj.get('loginVisible'), bj.get('loginText'), bj.get('readiness')))
        rec('no_legacy_text_dom', 'PASS' if not bj.get('legacyHits') else 'FAIL',
            'hits=%r' % bj.get('legacyHits'))
        rec('no_awxe_dom', 'PASS' if not bj.get('awxeInDom') else 'FAIL',
            'rendered DOM clean' if not bj.get('awxeInDom') else 'awxe_ FOUND in DOM')
        rec('screenshot', 'PASS' if os.path.isfile(SHOT) and os.path.getsize(SHOT) > 10000 else 'FAIL',
            SHOT if os.path.isfile(SHOT) else 'missing')
    else:
        for n in ('login_control_visible', 'no_legacy_text_dom', 'no_awxe_dom', 'screenshot'):
            rec(n, 'NOT_RUN', 'browser unavailable: %s' % bj.get('err'))

    verdict = 'PASS' if all(c['verdict'] == 'PASS' for c in checks) else \
              ('PARTIAL' if any(c['verdict'] == 'PASS' for c in checks) else 'FAIL')
    summary = {'verdict': verdict, 'at': time.strftime('%Y-%m-%d %H:%M:%S'),
               'target': PAGE_URL, 'checks': checks}
    with open(RESULTS, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print('VERDICT: %s -> %s' % (verdict, RESULTS), flush=True)
    return 0 if verdict == 'PASS' else (2 if verdict == 'PARTIAL' else 1)

if __name__ == '__main__':
    sys.exit(main())
