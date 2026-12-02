"""Read-only G2 QR URL -> active HTML -> exact tested JS verification.

This does not decode QR images, deploy files, access accounts, or test a device.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ORIGIN = 'https://abandonwareai.kro.kr'
LAUNCH = ORIGIN + '/assets/g2-hub/index.html?hangul=bitmap#source=g2'
REQUIRED_IDS = {'g2-question-form','g2-question-input','g2-question-submit','g2-question-answer','g2-question-device'}
MODULE_PATH = re.compile(r'/assets/g2-hub/assets/index-[A-Za-z0-9_-]+\.js\Z')
DIGEST = re.compile(r'[a-f0-9]{64}\Z')

class EntryParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.modules = []; self.ids = set()
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs: self.ids.add(attrs['id'])
        if tag == 'script' and attrs.get('type','').lower() == 'module': self.modules.append(attrs.get('src',''))

def verify_entry(expected, decoded_url, reader):
    def fail(reason): return {'status':'MISMATCH','reason':reason,'qrDecode':'NOT_RUN_BY_THIS_TOOL','physicalLens':'NOT_RUN'}
    if not isinstance(expected,dict) or expected.get('schema') != 'g2.qr-entry-release.v1': return fail('MANIFEST_INVALID')
    if expected.get('launchUrl') != LAUNCH or decoded_url != LAUNCH: return fail('UNSAFE_LAUNCH_URL')
    module = expected.get('moduleUrl',''); parts = urlsplit(module)
    if (parts.scheme+'://'+parts.netloc != ORIGIN or not MODULE_PATH.fullmatch(parts.path)
            or parts.query or parts.fragment or not DIGEST.fullmatch(expected.get('entrySha256',''))
            or not DIGEST.fullmatch(expected.get('moduleSha256',''))): return fail('MANIFEST_INVALID')
    entry = LAUNCH.split('#',1)[0]
    try: status, mime, html = reader(entry)
    except Exception: return fail('ENTRY_READ_FAILED')
    if 300 <= status < 400: return fail('REDIRECT_REJECTED')
    if status != 200: return fail('ENTRY_HTTP_STATUS')
    if mime.split(';',1)[0].strip().lower() != 'text/html': return fail('ENTRY_CONTENT_TYPE')
    try:
        parsed = EntryParser(); parsed.feed(html.decode('utf-8-sig'))
    except Exception: return fail('ENTRY_PARSE_FAILED')
    if len(parsed.modules) != 1: return fail('MODULE_COUNT_MISMATCH')
    active = urljoin(entry,parsed.modules[0]); active_parts = urlsplit(active)
    if active_parts.scheme+'://'+active_parts.netloc != ORIGIN: return fail('CROSS_ORIGIN_MODULE')
    if active_parts.query or active_parts.fragment: return fail('UNSAFE_MODULE_URL')
    if active != module: return fail('ENTRY_BUNDLE_MISMATCH')
    if not REQUIRED_IDS.issubset(parsed.ids): return fail('QUESTION_UI_MISSING')
    if hashlib.sha256(html).hexdigest() != expected['entrySha256']: return fail('ENTRY_HASH_MISMATCH')
    try: status, mime, js = reader(module)
    except Exception: return fail('BUNDLE_READ_FAILED')
    if 300 <= status < 400: return fail('REDIRECT_REJECTED')
    if status != 200: return fail('BUNDLE_HTTP_STATUS')
    if mime.split(';',1)[0].strip().lower() not in {'text/javascript','application/javascript'}: return fail('BUNDLE_CONTENT_TYPE')
    if hashlib.sha256(js).hexdigest() != expected['moduleSha256']: return fail('BUNDLE_HASH_MISMATCH')
    return {'status':'MATCH','entryUrl':entry,'entrySha256':expected['entrySha256'],
            'moduleUrl':module,'moduleSha256':expected['moduleSha256'],
            'qrDecode':'NOT_RUN_BY_THIS_TOOL','realModel':'NOT_RUN','phoneScan':'NOT_RUN','physicalLens':'NOT_RUN'}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl): return None

def public_reader():
    opener = build_opener(NoRedirect())  # No cookie jar, authentication, token, or credential reader.
    def read(url):
        request = Request(url,method='GET',headers={'Accept':'text/html,application/javascript','Cache-Control':'no-cache'})
        try:
            with opener.open(request,timeout=15) as response:
                body = response.read(2*1024*1024+1)
                if len(body)>2*1024*1024: raise ValueError('ASSET_TOO_LARGE')
                return response.status,response.headers.get('Content-Type',''),body
        except HTTPError as failure:
            return failure.code,'',b''
    return read

def fixture_reader(root):
    root = Path(root).resolve()
    def read(url):
        target = (root/urlsplit(url).path.lstrip('/')).resolve()
        if not target.is_relative_to(root): raise ValueError('FIXTURE_PATH_INVALID')
        return 200,'text/html' if target.suffix=='.html' else 'text/javascript',target.read_bytes()
    return read

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected',required=True)
    parser.add_argument('--decoded-launch-url',required=True,help='Only the known public G2 URL, never an auth/grant QR payload')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--fixture-root'); modes.add_argument('--public-check',action='store_true')
    parser.add_argument('--output',required=True)
    args = parser.parse_args()
    expected = json.loads(Path(args.expected).read_text(encoding='utf-8-sig'))
    result = verify_entry(expected,args.decoded_launch_url,fixture_reader(args.fixture_root) if args.fixture_root else public_reader())
    result.update(atUtc=datetime.now(timezone.utc).isoformat(),mode='OFFLINE_FIXTURE' if args.fixture_root else 'PUBLIC_READ_ONLY_GET')
    output = Path(args.output)
    if output.exists(): raise FileExistsError('OUTPUT_ALREADY_EXISTS')
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result))
    return 0 if result['status']=='MATCH' else 1
if __name__=='__main__': raise SystemExit(main())
