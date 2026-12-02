import os, re, sys, argparse, hashlib

# Extended display-pages checker (brief devin-display-core-cachebust-20261019):
# fails when a script shared by >=2 display pages is unpinned (?v missing) or
# carries split ?v keys across pages. Single-page scripts unpinned = WARN only.
ap = argparse.ArgumentParser()
ap.add_argument('--root', required=True)
ap.add_argument('--expect-sha8', action='store_true',
                help='also require every shared token to equal sha8-<sha256[:8]> of the referenced file')
a = ap.parse_args()

PAGES = [
    'main/resources/static/assets/display/index.html',
    'main/resources/static/assets/display/companion.html',
    'main/resources/static/assets/display/lens.html',
]
SRC_RE = re.compile(r'<script[^>]+src="([^"?]+)(?:\?v=([^"]*))?"')

refs = {}  # script path -> {page: token-or-None}
for page in PAGES:
    hp = os.path.join(a.root, page.replace('/', os.sep))
    try:
        text = open(hp, encoding='utf-8', errors='replace').read()
    except OSError:
        print('MISSING_HTML ' + page)
        sys.exit(2)
    page_dir = os.path.dirname(page)
    for m in SRC_RE.finditer(text):
        url, tok = m.group(1), m.group(2)
        if url.startswith('/'):
            script = 'main/resources/static' + url
        else:
            script = page_dir + '/' + url
        refs.setdefault(script, {})[page] = tok

viol, warn, covered = [], [], []
for script in sorted(refs):
    per = refs[script]
    if len(per) < 2:
        if any(t is None for t in per.values()):
            warn.append('WARN-SINGLE-UNPINNED %s (%d page)' % (script, len(per)))
        else:
            covered.append('COVERED-SINGLE %s (%d page)' % (script, len(per)))
        continue
    toks = set(per.values())
    script_fs = os.path.join(a.root, script.replace('/', os.sep))
    sha8 = None
    if a.expect_sha8:
        try:
            sha8 = 'sha8-' + hashlib.sha256(open(script_fs, 'rb').read()).hexdigest()[:8]
        except OSError:
            viol.append('VIOLATION-MISSING-FILE %s' % script)
            continue
    if None in toks:
        viol.append('VIOLATION-UNPINNED %s pages=%s' % (script, sorted(per)))
    elif len(toks) > 1:
        viol.append('VIOLATION-SPLIT %s keys=%s pages=%s' % (script, sorted(toks), sorted(per)))
    elif sha8 and toks != {sha8}:
        viol.append('VIOLATION-NONSHA8 %s token=%s expected=%s' % (script, sorted(toks)[0], sha8))
    else:
        covered.append('COVERED %s key=%s pages=%d' % (script, sorted(toks)[0], len(per)))

for r in covered:
    print(r)
for r in warn:
    print(r)
for r in viol:
    print(r)
print('counts: covered=%d warn=%d violations=%d' % (len(covered), len(warn), len(viol)))
sys.exit(1 if viol else 0)
