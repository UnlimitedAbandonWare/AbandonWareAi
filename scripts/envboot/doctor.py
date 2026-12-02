"""Source-backed Windows environment doctor. check/report default to read-only.

Default checks read no secrets. Explicit provider checks read named Process
credentials only, reuse apikit HTTP/classification, and never generate content.
Gateway checks preserve the existing gate/ledger. No restarts. JSON is
the last stdout line; human summaries go to stderr. Exit 0 PASS/1 FAIL/2 WARN.
The manifest uses the JSON subset of YAML 1.2, avoiding bootstrap dependencies.
"""
import argparse
from datetime import datetime, timezone
import importlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

SCHEMA = 'awx.envboot.v1'
ROOT = Path(__file__).resolve().parents[2]
VERSION = re.compile(r'(?<!\d)(\d+\.\d+(?:\.\d+){0,2})(?!\d)')
ENV_NAME = re.compile(r'\$\{([A-Z][A-Z0-9_]*)(?=\})')
READ_ONLY_COMMANDS = {
    ('java', '-version'), ('git', '--version'), ('uv', '--version'),
    ('pytest', '--version'), ('ruff', '--version'), ('node', '--version'),
    ('rg', '--version'), ('gh', '--version'), ('ollama', '--version'),
    ('powershell', '-NoProfile', '-Command', '$PSVersionTable.PSVersion.ToString()'),
    ('tools/toolbelt/.venv/Scripts/python.exe', '--version'),
    ('tools/toolbelt/.runtime/jq.exe', '--version'),
    ('tools/toolbelt/.runtime/hyperfine.exe', '--version'),
    ('tools/toolbelt/.runtime/k6.exe', 'version'),
    ('tools/toolbelt/.runtime/gitleaks.exe', 'version'),
    ('var/codex-tools/caddy/caddy.exe', 'version'),
}
READ_ONLY_COMMANDS.update(
    ('tools/toolbelt/.venv/Scripts/python.exe', '-c',
     "from importlib.metadata import version; print(version('" + name + "'))")
    for name in ('duckdb', 'playwright', 'ast-grep-cli'))


def safe_path(root, relative):
    relative = Path(relative)
    path = (root / relative).resolve()
    resolved_root = root.resolve()
    if relative.is_absolute() or not path.is_relative_to(resolved_root):
        raise ValueError('PATH_OUTSIDE_ROOT')
    parts = relative.parts + path.relative_to(resolved_root).parts
    if any(p.lower() == '.secrets' or p.lower().startswith('.env') or
           p.lower() in ('application-local.yml', 'application-machine.yml') or
           Path(p).suffix.lower() in ('.pem', '.key', '.pfx', '.p12', '.jks')
           for p in parts):
        raise ValueError('PROTECTED_PATH')
    return path


def run(argv, root, timeout=1.5):
    """Output stays local and is reduced to allowlisted metadata by callers."""
    try:
        result = subprocess.run(argv, cwd=root, capture_output=True,
                                encoding='utf-8', errors='replace', timeout=timeout,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return result.returncode, result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        return -2, ''
    except OSError:
        return -1, ''


def required_env(root, sources):
    names = set()
    for source in sources:
        for line in safe_path(root, source).read_text(encoding='utf-8-sig').splitlines():
            if not line.lstrip().startswith('#'):
                names.update(ENV_NAME.findall(line.split(' #', 1)[0]))
    return sorted(names)


def load_config(root, relative):
    config = json.loads(safe_path(root, relative).read_text(encoding='utf-8-sig'))
    if not isinstance(config, dict) or config.get('schemaVersion') != 1 or not isinstance(config.get('items'), list):
        raise ValueError('CONFIG_SCHEMA')
    ids = set()
    for item in config['items']:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str):
            raise ValueError('CONFIG_ITEM')
        if item['id'] in ids or item['severity'] not in ('BLOCKER', 'WARN', 'INFO'):
            raise ValueError('CONFIG_ITEM')
        ids.add(item['id'])
        if not item.get('evidence'):
            raise ValueError('CONFIG_EVIDENCE')
        if item.get('kind') == 'tool':
            command = item.get('command')
            if not isinstance(command, list) or not all(isinstance(x, str) for x in command) or tuple(command) not in READ_ONLY_COMMANDS:
                raise ValueError('CHECK_COMMAND_REFUSED')
    return config


def http_reason(status):
    if status == 200:
        return 'HTTP_OK'
    return {401: 'AUTH_FAILED', 403: 'FORBIDDEN', 429: 'RATE_LIMITED',
            503: 'BACKEND_UNAVAILABLE'}.get(status, 'HTTP_UNEXPECTED')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def local_json(url, timeout):
    # Never follow a local redirect to a provider or login page.
    if not re.fullmatch(r'http://127\.0\.0\.1:\d+/[A-Za-z0-9_./-]*', url):
        raise ValueError('NONLOCAL_HTTP_REFUSED')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status, json.loads(response.read(262145))
    except urllib.error.HTTPError as failure:
        return failure.code, {}


def provider_modules(provider):
    """Reuse public apikit modules without its all-scope credential-loading CLI."""
    scripts = str(ROOT / 'scripts')
    sys.path.insert(0, scripts)
    try:
        return (importlib.import_module('apikit.common'),
                importlib.import_module('apikit.providers.' + provider))
    finally:
        sys.path.remove(scripts)


def provider_probe(row, timeout):
    row.update(providerCalls=0, providerRetries=0, secretValueReads=0,
               credentialAccepted=False)
    provider = row['id']
    # Existing search checks consume quota. No credential read or paid fallback.
    if provider in ('naver', 'brave'):
        row['reasonCode'] = 'SEARCH_QUOTA_OPT_IN_NOT_SUPPORTED'
        return row
    endpoints = {
        'openai': ('openai', 'https://api.openai.com/v1/models', 'bearer', 'data'),
        'gemini': ('gemini', 'https://generativelanguage.googleapis.com/v1beta/models', 'x-goog', 'models'),
        'gateway': ('jev', 'https://ai-gateway.vercel.sh/v1/credits', 'bearer', None),
    }
    if provider not in endpoints:
        row['reasonCode'] = 'PROVIDER_UNSUPPORTED'
        return row
    module, url, auth, catalog = endpoints[provider]
    common, helper = provider_modules(module)
    # Only this provider's existing credential names, never config-supplied names.
    process = {name: os.environ[name] for name in helper.SPEC['key_envs'] if name in os.environ}
    row['secretValueReads'] = len(process)
    ki = common.resolve_key(helper.SPEC['key_envs'], secrets={}, scopes={'Process': process})
    if not ki['value']:
        row['reasonCode'] = 'CREDENTIAL_MISSING'
        return row
    if ki['mismatch']:
        row['reasonCode'] = 'CREDENTIAL_SOURCE_CONFLICT'
        return row
    value = ki['value'].strip()
    # Match existing apikit placeholder admission before any outbound attempt.
    if value.lower() in ('__missing__', 'dummy', 'dummy-key', 'null', 'test', 'changeme', 'change-me',
                         'none', 'n/a', 'na', 'todo', 'tbd', 'placeholder', 'ollama', 'your-api-key') or value.lower().startswith(
            ('sk-local', 'sk-dummy', 'change_me', 'your_', 'your-')) or ('${' in value and '}' in value) or (value.startswith('<') and value.endswith('>')):
        row['reasonCode'] = 'CREDENTIAL_DUMMY'
        return row
    if provider == 'gateway':
        refused = helper._gateway_gate(ki)
        if refused:
            row.update(reasonCode='PROVIDER_POLICY_REFUSED')
            # Gate vocabulary only; never forward arbitrary diagnostics.
            if refused in ('period-ended', 'ledger-unavailable', 'daily-cap', 'period-cap', 'cooldown'):
                row['gateReason'] = refused
            return row
    row['providerCalls'] = 1  # one outbound attempt, including timeout/network errors
    result = common.http_request('GET', url, common.AUTH_STYLES[auth](value), timeout=timeout)
    classification, _, _ = common.classify(helper.SPEC, result)
    status = result.get('status')
    row.update(httpStatus=status, elapsedMs=result.get('ms'))
    if status in (401, 403):
        row.update(status='FAIL', severity='BLOCKER', reasonCode=http_reason(status))
    if provider == 'gateway':
        try:
            helper._ledger_record('envboot-credits', {'http': status, 'cls': classification}, sent=True)
            row['ledgerWriteFailed'] = False
        except (OSError, ValueError, KeyError, TypeError):
            row['ledgerWriteFailed'] = True
    if status in (401, 403):
        return row
    if status != 200 or classification != common.OK:
        reason = http_reason(status) if status else 'PROVIDER_NETWORK_UNAVAILABLE'
        row.update(status='WARN', reasonCode=reason if classification == common.OK or status != 200 else 'PROVIDER_REJECTED')
        return row
    try:
        data = json.loads(result.get('text') or '')
        if not isinstance(data, dict):
            raise ValueError('schema')
        if catalog:
            models = data.get(catalog)
            if not isinstance(models, list) or not all(isinstance(m, dict) for m in models):
                raise ValueError('schema')
            row['modelCount'] = len(models)
        elif not all(isinstance(data.get(field), (int, float, str)) and
                     not isinstance(data[field], bool) and float(data[field]) >= 0
                     for field in ('balance', 'total_used')):
            raise ValueError('schema')
    except (ValueError, TypeError):
        row.update(status='WARN', reasonCode='RESPONSE_SCHEMA_INVALID')
        return row
    row.update(status='PASS', reasonCode='AUTHENTICATED_METADATA_ONLY', credentialAccepted=True)
    if row.get('ledgerWriteFailed'):
        row.update(status='WARN', reasonCode='PROVIDER_LEDGER_WRITE_FAILED')
    return row


def probe(root, item, timeout=1.5, network=False, credentials=False):
    row = {k: item[k] for k in ('id', 'severity', 'evidence')}
    row.update(status='PASS', reasonCode='PRESENT')

    def fail(reason, **metadata):
        row.update(status='FAIL' if item['severity'] == 'BLOCKER' else 'WARN',
                   reasonCode=reason, **metadata)
        return row

    kind = item['kind']
    try:
        if kind == 'python':
            row.update(version=platform.python_version())
            if sys.version_info < (3, 9):
                return fail('PYTHON_VERSION_UNSUPPORTED')
        elif kind == 'tool':
            command = list(item['command'])
            name = command[0]
            if '/' in name or '\\' in name:
                located = safe_path(root, name)
                exists = located.is_file()
                command[0] = str(located)
            else:
                exists = bool(shutil.which(name))
            if not exists:
                for candidate in item.get('candidates', []):
                    # External paths are presence-only public tool locations.
                    path = Path(candidate) if Path(candidate).is_absolute() else safe_path(root, candidate)
                    if path.is_file():
                        return fail('PATH_REFRESH_REQUIRED')
                return fail('TOOL_MISSING')
            code, output = run(command, root, timeout)
            if code != 0:
                return fail('COMMAND_TIMEOUT' if code == -2 else 'COMMAND_FAILED')
            found = VERSION.search(output)
            if not found:
                return fail('VERSION_UNOBSERVED')
            row['version'] = found.group(1)
            if item.get('minimum'):
                def parts(version):
                    return tuple(int(p) for p in version.split('.'))
                if (parts(row['version']) + (0,) * 4)[:4] < (parts(item['minimum']) + (0,) * 4)[:4]:
                    return fail('VERSION_TOO_LOW', version=row['version'])
        elif kind in ('path', 'directory'):
            path = safe_path(root, item['path'])
            exists = path.is_dir() if kind == 'directory' else path.is_file()
            if not exists:
                return fail('PATH_MISSING')
        elif kind == 'contract':
            text = safe_path(root, item['path']).read_text(encoding='utf-8-sig')
            if not all(re.search(pattern, text) for pattern in item['patterns']):
                return fail('CONTRACT_MISMATCH')
        elif kind == 'env':
            names = item.get('names', []) + required_env(root, item.get('sources', []))
            missing = sorted(set(names) - set(os.environ))
            row.update(requiredCount=len(set(names)), missingNames=missing)
            if missing:
                return fail('ENV_NAME_MISSING', missingNames=missing)
            row['reasonCode'] = 'ENV_NAMES_PRESENT_VALUES_NOT_READ'
        elif kind == 'provider':
            row['hasEnvName'] = any(name in os.environ for name in item['names'])
            row.update(status='NOT_RUN', reasonCode='CREDENTIAL_VALIDITY_NOT_PROBED')
            if credentials:
                return provider_probe(row, timeout)
        elif kind == 'env_file':
            # Presence only: never open .env or .secrets.
            row.update(present=(root / '.env').is_file(), reasonCode='PRESENCE_ONLY_VALUES_NOT_READ')
        elif kind == 'port':
            with socket.create_connection(('127.0.0.1', item['port']), timeout=timeout):
                row['reasonCode'] = 'TCP_REACHABLE_NOT_SERVICE_PROOF'
        elif kind in ('health', 'models'):
            status, data = local_json(item['url'], timeout)
            row['httpStatus'] = status
            if status != 200:
                return fail(http_reason(status), httpStatus=status)
            if not isinstance(data, dict):
                return fail('RESPONSE_SCHEMA_INVALID', httpStatus=status)
            if kind == 'health':
                if data.get('status') != 'UP':
                    return fail('HEALTH_NOT_UP', httpStatus=status)
                row['reasonCode'] = 'HEALTH_UP'
            else:
                models = data.get('models', [])
                if not isinstance(models, list):
                    return fail('RESPONSE_SCHEMA_INVALID')
                names = {m.get('name') for m in models if isinstance(m, dict)}
                missing = [m for m in item.get('requiredModels', []) if m not in names]
                row.update(modelCount=len(models), missingModels=missing)
                if missing:
                    return fail('MODEL_MISSING', modelCount=len(models), missingModels=missing)
                row['reasonCode'] = 'CATALOG_ONLY_NOT_GENERATION_PROOF'
        elif kind == 'tls':
            if not network:
                row.update(status='NOT_RUN', reasonCode='NETWORK_OPT_IN_REQUIRED')
            else:
                # Reuse the existing public certificate reader; never touch Caddy storage.
                spec = importlib.util.spec_from_file_location('envboot_tls', root / 'scripts/tls_cert_watch.py')
                helper = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(helper)
                observed = helper.inspect_tls(item['domain'], 443, None, timeout / 2)
                verdict = helper.evaluate(observed, datetime.now(timezone.utc))
                row.update(remainingDays=verdict['remainingDays'], trustVerified=verdict['trustVerified'], reasonCode=verdict['reasonCode'])
                if verdict['exitCode']:
                    return fail(verdict['reasonCode'], remainingDays=verdict['remainingDays'])
        elif kind == 'leases':
            folder = safe_path(root, '__patch_drop__/source-edit-locks')
            row.update(reservationCount=sum(1 for _ in folder.glob('*.lock/lease.json')),
                       reasonCode='COUNT_ONLY_NOT_TARGET_CONFLICT')
        elif kind == 'live_test':
            spec = importlib.util.spec_from_file_location('envboot_live_test', root / 'scripts/live_test_window.py')
            helper = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(helper)
            observed = helper._evaluate(safe_path(root, 'var/live-test/active.json'))
            row.update(active=observed['active'], markerStatus=observed['status'])
            if observed['active']:
                return fail('LIVE_TEST_ACTIVE_NO_RESTART', active=True)
        elif kind == 'git_hygiene':
            code, output = run(['git', 'ls-files', '-z'], root, timeout)
            if code:
                return fail('GIT_PROBE_FAILED')
            tracked = [p for p in output.split('\x00') if p]
            suspect = [p for p in tracked if '.secrets' in Path(p).parts or
                       (Path(p).name == '.env') or Path(p).suffix.lower() in ('.pem', '.key', '.pfx', '.p12', '.jks')]
            row.update(trackedCount=len(tracked), suspectCount=len(suspect))
            if suspect:
                return fail('TRACKED_SECRET_PATH')
            code, _ = run(['git', 'check-ignore', '--no-index', '-q', '.env'], root, timeout)
            other, _ = run(['git', 'check-ignore', '--no-index', '-q', '.secrets/envboot-probe'], root, timeout)
            if code or other:
                return fail('SECRET_IGNORE_MISSING')
            row['reasonCode'] = 'PATH_HYGIENE_ONLY_CONTENT_SCAN_NOT_RUN'
        else:
            return fail('UNKNOWN_CHECK_KIND')
    except (OSError, ValueError, KeyError, TypeError, ImportError):
        return fail('PROBE_UNAVAILABLE')
    return row


def repair(root, item, install=False):
    """Only explicitly allowlisted user/local repairs; no arbitrary config shell."""
    mode = item.get('repair')
    if mode == 'mkdir':
        if item.get('path') != 'var/envboot':
            raise ValueError('REPAIR_PATH_REFUSED')
        path = safe_path(root, item['path'])
        if path.relative_to(root.resolve()) != Path('var/envboot'):
            raise ValueError('REPAIR_PATH_REFUSED')
        existed = path.is_dir()
        path.mkdir(parents=True, exist_ok=True)
        return dict(id=item['id'], reasonCode='ALREADY_PRESENT' if existed else 'DIRECTORY_CREATED')
    installers = {'ruff': ['uv', 'tool', 'install', 'ruff'],
                  'pytest': ['uv', 'tool', 'install', 'pytest']}
    if install and mode in installers:
        code, _ = run(installers[mode], root, 60)
        return dict(id=item['id'], reasonCode='INSTALL_EXIT_ZERO_RECHECK_REQUIRED' if code == 0 else 'INSTALL_FAILED', exitCode=code)
    return dict(id=item['id'], reasonCode='MANUAL_ACTION_REQUIRED', action=item.get('manual', 'Review the requirement evidence.'))


def collect(root, config, fast=False, network=False, only=(), provider_credentials=False):
    start = time.monotonic()
    budget = 4.0 if fast else 30.0
    rows = []
    for item in config['items']:
        if only and item['id'] not in only:
            continue
        if fast and (not item.get('fast') or item['severity'] != 'BLOCKER'):
            if only:
                rows.append(dict(id=item['id'], severity=item['severity'], status='NOT_RUN', reasonCode='FAST_EXCLUDED', evidence=item['evidence']))
            continue
        remaining = budget - (time.monotonic() - start)
        if remaining <= 0.05:
            rows.append(dict(id=item['id'], severity=item['severity'], status='NOT_RUN', reasonCode='BUDGET_EXHAUSTED', evidence=item['evidence']))
            continue
        rows.append(probe(root, item, min(1.5, remaining), network, provider_credentials and not fast))
    counts = {level: sum(r['severity'] == level and r['status'] != 'PASS' for r in rows)
              for level in ('BLOCKER', 'WARN', 'INFO')}
    status = 'FAIL' if counts['BLOCKER'] else 'WARN' if not rows or any(r['status'] != 'PASS' for r in rows) else 'PASS'
    return dict(schemaVersion=SCHEMA, status=status, counts=counts, checks=rows,
                elapsedMs=round((time.monotonic() - start) * 1000), fast=fast,
                providerCalls=sum(r.get('providerCalls', 0) for r in rows),
                providerRetries=0, secretValueReads=sum(r.get('secretValueReads', 0) for r in rows),
                checkedAtUtc=datetime.now(timezone.utc).isoformat())


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    if sys.version_info < (3, 9):
        print(json.dumps(dict(schemaVersion=SCHEMA, status='FAIL', reasonCode='PYTHON_VERSION_UNSUPPORTED', minimum='3.9')))
        return 1
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('command', choices=('check', 'fix', 'report'))
    cli.add_argument('--root', type=Path, default=ROOT)
    cli.add_argument('--config', default='configs/envboot.yaml')
    cli.add_argument('--fast', action='store_true', help='Blocker-only, 4s total probe budget')
    cli.add_argument('--network', action='store_true', help='Read public TLS metadata; no provider credentials')
    cli.add_argument('--provider-credentials', action='store_true',
                     help='Explicitly authorize named Process credential reads and one metadata GET/provider; Gateway gate/ledger apply')
    cli.add_argument('--json', action='store_true', help='JSON only, no stderr summary')
    cli.add_argument('--only', action='append', default=[], help='Requirement ID; repeatable')
    cli.add_argument('--install', action='store_true', help='fix: allow bounded uv tool installs for pytest/ruff')
    args = cli.parse_args(argv)
    if args.provider_credentials and (args.fast or args.command == 'fix'):
        cli.error('--provider-credentials requires a full check/report, never fast/fix')
    root = args.root.resolve()
    try:
        config = load_config(root, args.config)
        ids = {item['id'] for item in config['items']}
        if set(args.only) - ids:
            raise ValueError('UNKNOWN_REQUIREMENT')
        repairs = []
        if args.command == 'fix':
            before = collect(root, config, only=args.only)
            failing = {r['id'] for r in before['checks'] if r['status'] != 'PASS'}
            repairs = [repair(root, i, args.install) for i in config['items'] if i['id'] in failing]
        result = collect(root, config, args.fast, args.network, args.only, args.provider_credentials)
        if repairs:
            result['repairs'] = repairs
        if args.command == 'report':
            result['manualActions'] = [dict(id=i['id'], command=i.get('manual', 'Review requirement evidence.'))
                                      for i in config['items'] if any(r['id'] == i['id'] and r['status'] != 'PASS' for r in result['checks'])]
    except (OSError, ValueError, KeyError, TypeError):
        result = dict(schemaVersion=SCHEMA, status='FAIL', reasonCode='CONFIG_INVALID')
    if not args.json:
        print('Env doctor: ' + result['status'] + ' ' + json.dumps(result.get('counts', {})), file=sys.stderr)
        for row in result.get('manualActions', []):
            print(row['id'] + ': ' + row['command'], file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    return {'PASS': 0, 'FAIL': 1, 'WARN': 2}[result['status']]


if __name__ == '__main__':
    sys.exit(main())
