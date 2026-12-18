"""Two chat scripts only, rebuilt on the selected Boot JAR with hash-bound test evidence.

Before approving an intent, review the source-to-release hunks and the isolated
class-load and compiler logs. The pin preserves that review, it cannot grant it.
"""
from collections import Counter
import json
import re
import subprocess
from zipfile import ZipFile

from chat_static_release import META, SHA, TEMPLATE, digest, incumbent, plain, sha, verify_delta, write_archive

NAMES = ('chat-model-picker.js', 'chat.js')
ENTRY = 'BOOT-INF/classes/static/js/'
SOURCES = tuple('main/resources/static/js/' + name for name in NAMES)
CHECKS = ('scripts/chat_model_picker_behavior_tests.cjs', 'scripts/chat_ui_reasoning_restore_contract_tests.js',
          'scripts/chat_send_e2e_a1_a10_verify.mjs')
TOOLS = ('scripts/chat_scoped_js.py', 'scripts/chat_patch_verify_cycle.py', 'scripts/chat_static_release.py',
         'run/g2-runtime/manage.py', 'run/g2-runtime/spawn.py', 'scripts/chat_public_browser_verify.mjs')
BUNDLE = 'var/chat-vibe-refresh/scoped-js'
FILES = (*NAMES, 'package.json', 'candidate.json', 'jar-e2e.json', 'java.json', 'junit.log',
         'incumbent-java.json', 'incumbent-junit.log', 'comparison.json')


def require(ok, label):
    if not ok:
        raise ValueError('js-scope-' + label)


def browser_ok(report, assets):
    rows = report.get('freshness', {}).get('probed', [])
    if (report.get('verdict') != 'PASS' or report.get('heartbeat', {}).get('match') is not True
            or report.get('freshness', {}).get('fresh') is not True or set(assets) != set(NAMES)):
        return False
    for name, value in assets.items():
        found = [r for r in rows if r.get('path') == '/js/' + name]
        if (len(found) != 1 or found[0].get('httpStatus') != 200 or found[0].get('result') != 'FRESH'
                or found[0].get('expected') != value or found[0].get('sha256') != value):
            return False
    return True


def java_gate(doc, log, selectors, jar_sha):
    require(doc.get('verdict') == 'PASS' and doc.get('candidateSha256') == jar_sha
            and doc.get('javaExitCode') == 0 and doc.get('compileExitCode') == 0 and doc.get('testsRun', 0) > 0
            and doc['archivedTests'] is True and doc['networkDenied'] is True
            and doc['testsPassed'] == doc['testsRun'] and doc['candidateUnchanged'] is True
            and doc['compiledTestsUnchanged'] is True and doc['classOrigins']['valid'] is True
            and not doc['executionErrors'] and not doc['unexpectedTestSelectors']
            and doc['countsMatch'] is True and set(doc['observedSelectors']) == set(selectors)
            and set(doc['selectors']) == set(selectors), 'java-proof')
    counts, ids = Counter(), set()
    for row in log.splitlines():
        require(not row.startswith('GATE_ERROR\t'), 'java-error')
        if row.startswith('GATE_RESULT\t'):
            _, selector, kind, status, identity = row.split('\t', 4)
            require(status == 'SUCCESSFUL', 'failed-test')
            if kind == 'test':
                require(identity not in ids and '[class:' + selector + ']' in identity, 'test-identity')
                ids.add(identity)
                counts[selector] += 1
    require(len(ids) == doc['testsRun'] and set(counts) == set(selectors)
            and dict(counts) == doc['expectedTests']
            and all(doc['results'][s] == {'SUCCESSFUL': counts[s]} for s in selectors), 'test-counts')
    return ids


def validate(root, pin, selectors):
    require(isinstance(pin, str) and SHA.fullmatch(pin), 'pin')
    folder = BUNDLE + '/' + pin

    def read(name):
        return plain(root, root / folder / name).read_bytes()

    raw = read('intent.json')
    require(sha(raw) == pin, 'intent')
    manifest = json.loads(raw)
    inputs = {path: digest(plain(root, root / path)) for path in (*SOURCES, *CHECKS, *TOOLS)}
    require(manifest['inputs'] == inputs and set(manifest['files']) == set(FILES), 'input-change')
    files = {name: read(name) for name in FILES}
    require({name: sha(data) for name, data in files.items()} == manifest['files'], 'evidence-change')
    package, candidate, e2e, gate = (json.loads(files[n]) for n in FILES[2:6])
    jar_sha, build = package['archiveSha256'], package['buildId']
    base = incumbent(root)
    require(base and base[0] == package['incumbent'] == candidate['expectedIncumbent']
            and digest(base[1]) == base[0], 'incumbent')
    require(SHA.fullmatch(jar_sha) and jar_sha == candidate['sha256'] == candidate['browser']['jarSha256']
            and candidate['browser']['verdict'] == 'PASS' and candidate['health']['status'] == 'UP'
            and candidate['browser']['buildId'] == candidate['buildId'] == build == gate['archiveBuildId']
            and re.fullmatch(r'[a-f0-9]{40}', package['head'])
            and candidate['testSha256'] == inputs[CHECKS[-1]]
            and all(package['files'][path]['current'] == inputs[path] for path in (*SOURCES, *CHECKS[:-1])),
            'provenance')
    assets = {n: sha(files[n]) for n in NAMES}
    require(all(package['files'][p]['release'] == assets[n] for p, n in zip(SOURCES, NAMES)), 'source')
    require(candidate['checks']['jar-e2e']['exit'] == 0 and e2e['url'] == 'http://127.0.0.1:19950/chat'
            and e2e['pass'] is True and e2e['assetParity']['pass'] is True
            and all(e2e['viewports'][device][f'A{i}']['status'] == 'PASS'
                    for device in ('pc', 'mobile') for i in range(2, 11)), 'browser-tests')
    rows = e2e['assetParity']['assets']
    require(len({r['path'] for r in rows}) == len(rows) == 6
            and all(r['status'] == 200 and r['match'] is True
                    and r['workspaceSha256'] == r['servedSha256'] for r in rows)
            and all(any(r['path'] == '/js/' + n and r['servedSha256'] == h for r in rows)
                    for n, h in assets.items()), 'assets')
    require(sha(files['junit.log']) == gate['junitLogSha256'], 'junit-log')
    baseline = json.loads(files['incumbent-java.json'])
    comparison = json.loads(files['comparison.json'])
    ids = java_gate(gate, files['junit.log'].decode('utf8', 'replace'), selectors, jar_sha)
    require(comparison['candidateReceiptSha256'] == sha(files['java.json'])
            and comparison['incumbentReceiptSha256'] == sha(files['incumbent-java.json'])
            and comparison['matchingTestOutcomes'] == len(ids)
            and comparison['identicalArchivedTestSourcesAndCompiledClasses'] is True
            and baseline['testSources'] == gate['testSources']
            and baseline['junitLogSha256'] == sha(files['incumbent-junit.log'])
            and java_gate(baseline, files['incumbent-junit.log'].decode('utf8', 'replace'), selectors, base[0]) == ids,
            'baseline-gates')
    with ZipFile(base[1]) as z:
        commits = re.findall(rb'(?m)^git\.commit\.id=([a-f0-9]{40})\r?$', z.read(META))
        require(len(commits) == 1 and all(sha(z.read(ENTRY + n)) == package['files'][p]['serving']
                                         for p, n in zip(SOURCES, NAMES)), 'base-identity')
    require(gate['archiveCommit'] == commits[0].decode() and len(gate['testSources']) == len(selectors),
            'test-revision')
    for selector, test in zip(selectors, gate['testSources'], strict=True):
        path = 'src/test/java/' + selector.replace('.', '/') + '.java'
        blob = subprocess.run(['git', 'cat-file', 'blob', gate['archiveCommit'] + ':' + path],
                              cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
        require(blob.returncode == 0 and test['path'] == path and sha(blob.stdout) == test['sha256'],
                'test-source')
    return dict(pin=pin, bundle=folder, inputs=inputs, assets=assets, base=base[0], sha256=jar_sha,
                buildId=build, jsHead=package['head'], backendHead=commits[0].decode(),
                packaged=sha(json.dumps(assets, sort_keys=True).encode()), tests=len(ids))


def replacements(z, bodies, base, head, build):
    require(set(bodies) == set(NAMES) and re.fullmatch(r'home-perf-\d{8}-[0-9a-f]{12}', build)
            and build.endswith('-' + sha(b''.join(bodies[n] for n in NAMES))[:12]), 'build-id')
    names = z.namelist()
    require(len(names) == len(set(names)) and not any(
        re.fullmatch(r'META-INF/[^/]+\.(?:SF|RSA|DSA|EC)', n, re.I) for n in names), 'inventory')
    for n in NAMES:
        require(bodies[n] and z.read(ENTRY + n) != bodies[n]
                and re.search(rb'''src=["']/js/''' + re.escape(n.encode()) + rb'''[?"']''', z.read(TEMPLATE)),
                'unlinked-or-unchanged')
    props, count = re.subn(rb'(?m)^awx\.build\.id=[a-zA-Z0-9._-]+(?=\r?$)',
                           b'awx.build.id=' + build.encode(), z.read(META))
    require(count == 1 and b'awx.homePerf.' not in props and props != z.read(META), 'stamp')
    props += (b'\nawx.homePerf.baseJarSha256=' + base.encode() + b'\nawx.homePerf.jsHead=' + head.encode()
              + b'\nawx.homePerf.sourceMode=incumbent-with-scoped-js-changes\n')
    return {**{ENTRY + n: bodies[n] for n in NAMES}, META: props}


def archive(root, scope, jar, create):
    base, source = incumbent(root)
    require(base == scope['base'] and digest(source) == base, 'base-changed')
    bodies = {n: plain(root, root / scope['bundle'] / n).read_bytes() for n in NAMES}
    require({n: sha(b) for n, b in bodies.items()} == scope['assets'], 'asset-change')
    with ZipFile(source) as z:
        delta = replacements(z, bodies, base, scope['jsHead'], scope['buildId'])
        if create:
            jar.parent.mkdir(parents=True, exist_ok=True)
            plain(root, jar.parent)
            with jar.open('xb') as stream:
                write_archive(z, stream, delta)
        verify_delta(z, jar, delta)
    require(digest(source) == base and digest(jar) == scope['sha256'], 'archive-change')
    return sorted(delta)
