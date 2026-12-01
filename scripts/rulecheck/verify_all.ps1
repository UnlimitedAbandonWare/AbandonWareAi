<#
.SYNOPSIS
Verify landed rulecheck lanes without modifying application sources.
.DESCRIPTION
Only the rulecheck test directory is tested. Evidence stays in var/rulecheck;
semantic smoke makes at most one request to the configured local Ollama port.
Missing lanes remain NOT_RUN. A failed lane is reported without being repaired.
#>
[CmdletBinding()]
param(
    [ValidateRange(0, 60)][int]$WaitMinutes = 60,
    [ValidateRange(10, 600)][int]$StepTimeoutSeconds = 180
)

$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$program = @'
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

root = Path(sys.argv[1]).resolve()
wait_minutes, step_timeout = map(int, sys.argv[2:4])
lane = root / 'scripts/rulecheck'
stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
out = root / 'var/rulecheck' / ('verify-' + stamp)
out.mkdir(parents=True, exist_ok=False)
rows = []
py = [sys.executable, '-B']
expected = [
    'catalog.py', 'rules_catalog.yaml', 'detectors/det_java_guards.py',
    'detectors/det_hypernova.py', 'detectors/det_secrets.py',
    'detectors/det_config.py', 'detectors/det_scripts.py',
    'detectors/det_lease.py', 'semantic.py', 'semantic_config.json',
    'autofix.py', 'run.py', 'report.py', 'rulecheck_hook.ps1',
    'hermes/install_hermes_rulecheck.ps1', 'hypernova_param_monitor.py',
]


def relative(path):
    return str(path.relative_to(root)).replace('\\', '/')


def record(name, status, code, detail, evidence=None):
    rows.append(dict(stage=name, status=status, exit=code, detail=detail,
                     evidence=relative(evidence) if evidence else ''))


def run(name, args):
    """Bound each subprocess; save bulk output instead of printing it."""
    log = out / (name + '.log')
    try:
        with log.open('w', encoding='utf-8') as stream:
            completed = subprocess.run(args, cwd=root, stdout=stream,
                                       stderr=subprocess.STDOUT, timeout=step_timeout)
        code = completed.returncode
    except subprocess.TimeoutExpired:
        code = 124
    except OSError as exc:
        log.write_text(type(exc).__name__, encoding='utf-8')
        code = 125
    (out / (name + '-command.json')).write_text(
        json.dumps(dict(argv=args, exit=code), indent=2), encoding='utf-8')
    return code, log


def snapshot():
    """Hash lane inputs, excluding verifier-owned files and generated caches."""
    return {relative(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(lane.rglob('*')) if p.is_file()
            and '__pycache__' not in p.parts and '.pytest_cache' not in p.parts
            and '.bak-rulecheck-' not in p.name and p.name != 'verify_all.ps1'}


def publish():
    """Publish statuses even when a later stage fails."""
    (out / 'results.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
    text = ['# Rulecheck verification', '', 'Run: ' + relative(out), '',
            '| Stage | Status | Exit | Detail | Evidence |',
            '|---|---|---|---|---|']
    for row in rows:
        code = 'NOT_RUN' if row['exit'] is None else str(row['exit'])
        detail = str(row['detail']).replace('|', '/').replace('\n', ' ')
        text.append('| {stage} | {status} | {code} | {detail} | {evidence} |'.format(
            **{**row, 'code': code, 'detail': detail}))
    text += ['', 'Protected application-source writes by this verifier: 0.',
             'Lane hash changes are EXTERNAL_DRIFT; they never count as verifier repairs.',
             'Synthetic detection is not a runtime/provider success claim.', '']
    target = root / 'var/rulecheck/VERIFY.md'
    if target.exists():
        backup = target.with_name(target.name + '.bak-rulecheck-20261109')
        if not backup.exists():
            backup.write_bytes(target.read_bytes())
    target.write_text('\n'.join(text), encoding='utf-8')


def seed_check():
    """Pass in-memory changes with virtual paths to the frozen detector contract."""
    # Detectors import `from core import ...`; run.py puts the lane dir on sys.path.
    for location in (str(root), str(lane)):
        if location not in sys.path:
            sys.path.insert(0, location)
    from scripts.rulecheck.core import ChangedFile, discover_detectors
    seed_dir = root / 'var/rulecheck' / ('seed-' + stamp)
    seed_dir.mkdir()
    original = '\n'.join([
        'class VerificationFixture {',
        '  CitationGate citationGate;',
        '  FinalSigmoidGate finalSigmoidGate;',
        '  PIISanitizer piiSanitizer;',
        '  DomainWhitelist domainWhitelist;',
        '  void check() {',
        '    citationGate.check(answer);',
        '    finalSigmoidGate.apply(score);',
        '    piiSanitizer.sanitize(answer);',
        '    domainWhitelist.check(domain);',
        '  }', '}',
    ])
    revised = 'class VerificationFixture {\n  void check() {}\n}\n'
    hyper_old = '\n'.join([
        'double maxAdjustment = clamp(finiteOr(raw, 0.18d), 0.0d, 0.50d);',
        'double delta = Math.tanh(rawDelta);',
        'double guardBand = maxAdjustment;',
        'double score = BodeClamp.apply(delta);',
    ])
    samples = [
        ChangedFile('main/java/com/example/rulecheck/VerificationFixture.java',
                    original, revised, dict(enumerate(revised.splitlines(), 1)),
                    original.splitlines()),
        ChangedFile('main/java/com/nova/protocol/fusion/NovaNextFusionService.java',
                    hyper_old, 'double maxAdjustment = 0.90d;\n',
                    {1: 'double maxAdjustment = 0.90d;'}, hyper_old.splitlines()),
        ChangedFile('main/java/com/nova/protocol/properties/NovaNextProperties.java',
                    'private double maxAdjustment = 0.18d;\n',
                    'private double maxAdjustment = 0.90d;\n',
                    {1: 'private double maxAdjustment = 0.90d;'},
                    ['private double maxAdjustment = 0.18d;']),
    ]
    # These are text evidence under var, never files at the virtual source paths.
    for i, change in enumerate(samples, 1):
        (seed_dir / (str(i) + '-old.txt')).write_text(change.old_text, encoding='utf-8')
        (seed_dir / (str(i) + '-new.txt')).write_text(change.new_text, encoding='utf-8')
    findings, errors = [], []
    detectors = discover_detectors()
    expected_detectors = {Path(p).stem for p in expected if p.startswith('detectors/')}
    for name, detect in detectors.items():
        try:
            findings.extend(detect(samples))
        except Exception as exc:
            errors.append(name + ':' + type(exc).__name__)
    blocks = {(f.rule_id, f.file, f.line) for f in findings if f.severity == 'BLOCK'}
    evidence = seed_dir / 'findings.json'
    evidence.write_text(json.dumps(dict(
        virtualPaths=[c.path for c in samples], loadedDetectors=sorted(detectors),
        missingDetectors=sorted(expected_detectors - set(detectors)),
        uniqueBlocks=len(blocks), errors=errors,
        findings=[dict(rule_id=f.rule_id, severity=f.severity, file=f.file, line=f.line)
                  for f in findings]), indent=2), encoding='utf-8')
    ok = len(blocks) >= 3 and not errors and expected_detectors <= set(detectors)
    record('c-seed', 'PASS' if ok else 'FAIL', 0 if ok else 1,
           'unique BLOCK=' + str(len(blocks)) + '; virtual paths only', evidence)


def semantic_smoke():
    """Send one synthetic request, with no redirects or proxy/cloud fallback."""
    config_path = lane / 'semantic_config.json'
    if not config_path.exists():
        record('d-semantic', 'NOT_RUN', None, 'lane missing: semantic_config.json')
        return
    evidence = out / 'semantic.json'
    result = dict(attempts=0, provider='local-ollama', status='WARN')
    try:
        config = json.loads(config_path.read_text(encoding='utf-8-sig'))
        endpoint = os.environ.get('RULECHECK_SEMANTIC_ENDPOINT', config.get('endpoint', ''))
        model = os.environ.get('RULECHECK_SEMANTIC_MODEL', config.get('model', ''))
        url = urllib.parse.urlsplit(endpoint)
        if (url.scheme != 'http' or url.hostname != '127.0.0.1' or url.port != 11434
                or url.username or url.password or url.query or url.fragment):
            raise ValueError('endpoint_outside_authorized_local_ollama')
        if not isinstance(model, str) or not model.strip():
            raise ValueError('model_missing')
        body = json.dumps(dict(model=model, stream=False, temperature=0,
            max_tokens=128, messages=[dict(role='user', content=
            'Compliance smoke test using synthetic text only. Return a JSON object '
            'with findings as an empty array for this neutral sentence: hello world.')])).encode()
        request = urllib.request.Request(endpoint.rstrip('/') + '/chat/completions',
            data=body, headers={'Content-Type': 'application/json'})
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        timeout = min(max(float(config.get('timeoutSec', 60)), 1), 60)
        result.update(attempts=1, model=model)
        with opener.open(request, timeout=timeout) as response:
            payload = json.loads(response.read(1024 * 1024))
        content = payload['choices'][0]['message']['content']
        parsed = json.loads(content.strip().removeprefix('```json').removesuffix('```').strip())
        if not isinstance(parsed, dict) or not isinstance(parsed.get('findings'), list):
            raise ValueError('semantic_response_schema')
        result.update(status='PASS', actualModel=payload.get('model'), findings=len(parsed['findings']))
    except Exception as exc:
        result['reason'] = type(exc).__name__
        if isinstance(exc, urllib.error.HTTPError):
            result['httpStatus'] = exc.code
    evidence.write_text(json.dumps(result, indent=2), encoding='utf-8')
    # Contract: endpoint failures are nonblocking warnings, never a fake PASS.
    record('d-semantic', 'PASS' if result['status'] == 'PASS' else 'WARN',
           0 if result['status'] == 'PASS' else 1,
           'local requests=' + str(result['attempts']) + '; no retries', evidence)


before = snapshot()
deadline = time.monotonic() + wait_minutes * 60
while True:
    missing = [p for p in expected if not (lane / p).is_file()]
    if not missing or time.monotonic() >= deadline:
        break
    print('Lane wait: missing=' + str(len(missing)) + '; polling in <=300s', flush=True)
    time.sleep(min(300, max(0, deadline - time.monotonic())))
(out / 'lane-presence.json').write_text(json.dumps(dict(missing=missing), indent=2), encoding='utf-8')
record('lane-presence', 'PASS' if not missing else 'NOT_RUN', None,
       'all contract files landed' if not missing else 'lane missing: ' + ', '.join(missing),
       out / 'lane-presence.json')
start = snapshot()
(out / 'inputs-before.json').write_text(json.dumps(start, indent=2), encoding='utf-8')
try:
    code, log = run('a-tests', py + ['-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                                   'scripts/rulecheck/tests'])
    record('a-tests', 'PASS' if code == 0 else 'FAIL', code,
           'python -B -m pytest -q scripts/rulecheck/tests (cache writes disabled)', log)
    if (lane / 'run.py').exists():
        targets = [relative(p) for p in sorted(lane.rglob('*')) if p.is_file()
                   and p.suffix in {'.py', '.ps1', '.json', '.yaml', '.md'}
                   and '__pycache__' not in p.parts and '.bak-rulecheck-' not in p.name]
        result_path = out / 'self-check.json'
        code, log = run('b-self', py + ['scripts/rulecheck/run.py', '--files', *targets,
                                      '--enforce', '--json', str(result_path),
                                      '--md', str(out / 'self-check.md')])
        record('b-self', 'PASS' if code == 0 and result_path.exists() else 'FAIL', code,
               'all rulecheck code/config/docs; enforce BLOCK=0', log)
    else:
        record('b-self', 'NOT_RUN', None, 'lane missing: run.py')
    if any((lane / p).exists() for p in expected if p.startswith('detectors/')):
        try:
            seed_check()
        except Exception as exc:
            record('c-seed', 'FAIL', 1, type(exc).__name__)
    else:
        record('c-seed', 'NOT_RUN', None, 'detector lanes missing')
    semantic_smoke()
    if (lane / 'rulecheck_hook.ps1').exists():
        code, log = run('e-hook', ['powershell', '-NoProfile', '-File',
            'scripts/rulecheck/rulecheck_hook.ps1', '-Mode', 'post-edit',
            '-Files', 'scripts/rulecheck/core.py'])
        record('e-hook', 'PASS' if code == 0 else 'FAIL', code, 'post-edit core.py', log)
    else:
        record('e-hook', 'NOT_RUN', None, 'lane missing: rulecheck_hook.ps1')
    record('f-hermes', 'NOT_RUN', None,
           'installation requires b-self/c-seed PASS and independently GREEN installer tests')
finally:
    after = snapshot()
    drift = sorted(p for p in set(start) | set(after) if start.get(p) != after.get(p))
    (out / 'input-drift.json').write_text(json.dumps(dict(
        changedDuringWait=sorted(p for p in set(before) | set(start) if before.get(p) != start.get(p)),
        changedDuringVerification=drift, classification='EXTERNAL_DRIFT'), indent=2), encoding='utf-8')
    record('input-stability', 'FAIL' if drift else 'PASS', 1 if drift else 0,
           'EXTERNAL_DRIFT count=' + str(len(drift)), out / 'input-drift.json')
    publish()
print('VERIFY=' + relative(root / 'var/rulecheck/VERIFY.md'))
for row in rows:
    print(row['stage'] + '=' + row['status'] + '; exit=' + str(row['exit']))
sys.exit(1 if any(r['status'] == 'FAIL' for r in rows) else
         2 if any(r['status'] == 'NOT_RUN' and r['stage'] != 'f-hermes' for r in rows) else 0)
'@

$program | & python -B - $repoRoot $WaitMinutes $StepTimeoutSeconds
exit $LASTEXITCODE
