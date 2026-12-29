#!/usr/bin/env python3
"""Unified /chat patch->build->owned-rollout->health->live-browser-proof cycle.

preflight + central_exec_coordinator port authority + active-writer check ->
split-output Gradle focused tests + :bootJar -> candidate probe + safe rollout
(safe_service_port_ctl.py + run/g2-runtime/manage.py) -> loopback actuator
health -> live Playwright verify -> receipt var/chat-vibe-refresh/cycles/<id>/.
Exit: 0 PASS | 3 FAIL/PARTIAL | 2 usage.
"""
import argparse, contextlib, hashlib, json, os, re, subprocess, sys, uuid
import urllib.error, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
SCOPE_PWSH = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/native/powershell/pwsh.exe'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SCHEMA = 'awx.chat-patch-verify-cycle.v1'
GATE_TESTS = ('com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest',
              'com.example.lms.service.FinalVerifierRuntimeContractTest',
              'com.example.lms.api.ChatApiMobileRestoreAndSearchFlagTest')
SOURCE_TREES = ('main/java', 'main/resources', 'src/test/java', 'src/test/resources',
                'src/chatUiTest/java', 'src/chatUiTest/resources')
AUTOREFRESH_TREES = ('main/java', 'main/resources')
AUTOREFRESH_BUILD_FILES = ('build.gradle.kts', 'settings.gradle.kts', 'gradle.properties',
                           'gradle/libs.versions.toml', 'app/build.gradle.kts')
BUILD_INPUT_FILES = (*AUTOREFRESH_BUILD_FILES, 'gradlew.bat', 'gradle.lockfile', 'app/gradle.lockfile',
                     'gradle/spring-reliability.gradle.kts', 'gradle/wrapper/gradle-wrapper.jar',
                     'gradle/wrapper/gradle-wrapper.properties', 'scripts/chat_verify_test_identity.gradle')
TARGETS = {'main': {'web': 18180, 'mgmt': 18181, 'action': 'promote',
                    'url': 'https://abandonwareai.kro.kr/chat'},
           'dev': {'web': 18190, 'mgmt': 18191, 'action': 'refresh-dev',
                   'url': 'http://127.0.0.1:18190/chat'}}
SELECTOR_RE = re.compile(r'[a-zA-Z0-9_.$]+')
_SECRET_RE = re.compile(
    r'(?i)((?:token|key|sig|signature|auth|secret|password)\s*[:=]\s*|\bBearer\s+)[^\s"\',;<>]+')
HELPERS = ('central_exec_coordinator.py', 'safe_service_port_ctl.py',
           'chat_public_browser_verify.mjs', 'chat_verify_test_identity.gradle')
AUDITED_DEPLOY_PATHS = (
    'run/g2-runtime', '__patch_drop__', 'scripts/chat_patch_verify_cycle.py',
    'scripts/chat_static_release.py', 'scripts/chat_scoped_js.py',
    'scripts/vibe_chat_autorefresh.py', 'scripts/vibe_chat_refresh.py', 'scripts/coop_verify.py',
    'scripts/use_project_keys.ps1', 'scripts/browser_model_select.js', *(f'scripts/{name}' for name in HELPERS),
)
GATED = ('port-inspect', 'build', 'candidate', 'rollout')

class CycleAbort(Exception):
    pass

def save_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('w', encoding='utf-8') as stream:
            json.dump(doc, stream, ensure_ascii=True, indent=1)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}

def json_body(text):
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        pass
    for line in reversed((text or '').splitlines()):
        if line.strip().startswith('{'):
            try:
                return json.loads(line.strip())
            except ValueError:
                continue
    return {}

def public_release_gap(candidate_sha, served_sha):
    """Name the gap between the verified candidate hash and the release the
    public surface is observed serving.

    Returns 'MATCH' when the served release carries the candidate hash,
    'PUBLIC_STALE' when both sides are observed but differ, and
    'NOT_OBSERVED' when either side is missing or holds no usable hash.
    The served side may be a full hash or a 'boot-<sha-prefix>' release name
    (release names embed the jar sha256 prefix, so a prefix match means the
    candidate is the served release)."""
    candidate = str(candidate_sha or '').strip().lower()
    served = str(served_sha or '').strip().lower()
    if served.startswith('boot-'):
        served = served[5:]
    if not re.fullmatch(r'[0-9a-f]+', candidate) \
            or not re.fullmatch(r'[0-9a-f]+', served):
        return 'NOT_OBSERVED'
    return 'MATCH' if candidate.startswith(served) else 'PUBLIC_STALE'

def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _ignored_source_name(name):
    low = name.lower()
    return (low.startswith('.') or '.bak-' in low
            or low.endswith(('.bak', '.tmp', '.swp', '.pem', '.key', '.p12', '.pfx', '.jks'))
            or low in {'auth.json', 'credentials.json', 'apikey.txt', 'openssl', 'opnessl'})


def source_fingerprints(root):
    """Compute sourceSha256 (incl. chatUiTest) and packagedDigestsSha256 (matches autorefresh)."""
    root = Path(root)
    all_digests = {}
    for rel_tree in SOURCE_TREES:
        base = root / rel_tree
        if not base.is_dir():
            continue
        for folder, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if not _ignored_source_name(d))
            for fn in sorted(files):
                if _ignored_source_name(fn):
                    continue
                p = Path(folder) / fn
                if p.is_symlink():
                    continue
                all_digests[p.relative_to(root).as_posix()] = sha256_file(p)
    for rel_file in BUILD_INPUT_FILES:
        p = root / rel_file
        if p.is_file() and not p.is_symlink() and not _ignored_source_name(p.name):
            all_digests[rel_file] = sha256_file(p)
    if not all_digests:
        return None, None
    pkg = {k: v for k, v in all_digests.items()
           if any(k.startswith(t + '/') for t in AUTOREFRESH_TREES)
           or k in AUTOREFRESH_BUILD_FILES}
    src_sha = hashlib.sha256(
        json.dumps(all_digests, sort_keys=True).encode('utf-8')).hexdigest()
    pkg_sha = hashlib.sha256(
        json.dumps(pkg, sort_keys=True).encode('utf-8')).hexdigest() if pkg else src_sha
    return src_sha, pkg_sha

def run_proc(argv, timeout, cwd):
    try:
        p = subprocess.run([str(a) for a in argv], cwd=str(cwd),
                           capture_output=True, encoding='utf-8',
                           errors='replace', timeout=timeout,
                           creationflags=NO_WINDOW)
        return {'exit': p.returncode, 'stdout': p.stdout or '',
                'stderr': p.stderr or ''}
    except (OSError, subprocess.TimeoutExpired) as error:
        return {'exit': -1, 'stdout': '', 'stderr': type(error).__name__}

def http_get(url, timeout=10):
    try:
        req = urllib.request.Request(url, headers={'Cache-Control': 'no-cache'})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as error:
        try:
            body = error.read().decode('utf-8', 'replace')
        except OSError:
            body = ''
        return error.code, body
    except OSError:
        return None, ''

def run_json_tool(ctx, argv, timeout=60):
    res = ctx['run'](argv, timeout, ctx['cfg']['root'])
    return json_body(res['stdout']), res['exit']

def detect_role(env, override):
    is_devin = env.get('DEVIN_RUN_ID') \
        or env.get('AWX_AGY_WORKER_ORIGIN') == 'devin'
    explicit = override or (env.get('AWX_EXEC_ROLE') or '').strip().lower()
    if explicit == 'worker' or (is_devin and not env.get('AWX_PORT_AUTH_TOKEN')):
        return 'worker'
    return 'coordinator'

def candidate_role_rejection(cfg, role):
    if cfg.get('design_ticket') and role != 'coordinator':
        return 'design-ticket-requires-coordinator'
    if cfg.get('audited_candidate') and role != 'coordinator':
        return 'audited-candidate-requires-coordinator'
    if (cfg.get('prepare_only') or cfg.get('promote_prepared')) and role != 'coordinator':
        return 'prepared-candidate-requires-coordinator'
    return None

def mark(ctx, name, status, reason=None, evidence=None):
    entry = {'name': name, 'status': status}
    if reason:
        entry['reason'] = reason
    if evidence is not None:
        entry['evidence'] = evidence
    ctx['steps'].append(entry)
    if status == 'FAIL' and ctx['classification'] is None:
        ctx['classification'] = reason or name + '-failed'

def fail(ctx, name, reason, evidence=None):
    mark(ctx, name, 'FAIL', reason, evidence)
    raise CycleAbort()

def skip_steps(ctx, names, reason):
    for name in names:
        mark(ctx, name, 'SKIPPED', reason)

def need(ctx, step, tool):
    if tool not in ctx['missing']:
        return False
    mark(ctx, step, 'NOT_RUN', 'script-missing')
    ctx['mutations_blocked'] = step + '-tool-missing'
    return True

def coord(ctx, action, *extra):
    cfg = ctx['cfg']
    argv = [PY, '-B', str(cfg['root'] / 'scripts/central_exec_coordinator.py'),
            action, *extra]
    if cfg.get('store'):
        argv += ['--store', str(cfg['store'])]
    return run_json_tool(ctx, argv)

def manage(ctx, *args, timeout=900):
    argv = [PY, '-B', str(ctx['cfg']['root'] / 'run/g2-runtime/manage.py'), *args]
    return run_json_tool(ctx, argv, timeout)

def scripts_missing(cfg):
    root = cfg['root']
    names = list(HELPERS) + ['gradlew.bat', 'manage.py']
    paths = [root / 'scripts' / n for n in HELPERS] + \
            [root / 'gradlew.bat', root / 'run/g2-runtime/manage.py']
    return {n for n, p in zip(names, paths) if not p.is_file()}

def invalid_test_selectors(tests):
    return [selector for selector in tests if not SELECTOR_RE.fullmatch(selector)]


def bind_design_ticket(ctx):
    from chat_static_release import StaticReleaseError, ticket_intent, postimages, plain
    from vibe_chat_autorefresh import is_manual_stop_active, snapshot_digest
    cfg = ctx['cfg']
    root = cfg['root']
    runtime = root / 'run/g2-runtime'
    try:
        if is_manual_stop_active(root):
            fail(ctx, 'preflight', 'manual-stop-active')
        if (runtime / 'access-boundary.json').exists():
            fail(ctx, 'preflight', 'access-boundary')
        tx = read_json(plain(root, runtime / 'transaction.json'))
        selected = read_json(plain(root, runtime / 'current.json'))
        if (tx.get('phase') not in ('complete', 'rolled-back') or not tx.get('release')
                or tx['release'] != selected['release'] or tx.get('pid') != selected['pid']):
            fail(ctx, 'preflight', 'runtime-recovery-pending')
        state = root / 'var/chat-vibe-refresh/automatic/state.json'
        if state.exists():
            refresh = json.loads(plain(root, state).read_text(encoding='utf-8-sig'))
            if refresh.get('target') != 'main' or not isinstance(refresh.get('baseline'), dict):
                fail(ctx, 'preflight', 'design-refresh-state-invalid')
            pin = refresh.get('pinnedRelease')
            if (refresh.get('pendingAttempt') is not None or ('pinnedRelease' in refresh and
                    (not isinstance(pin, dict) or pin.get('phase') not in ('passed', 'failed')))):
                fail(ctx, 'preflight', 'main-release-intent-already-active')
        doc, rc = coord(ctx, 'status', '--compact', '--read-only')
        matches = [t for t in doc.get('verifyQueue', ()) if t.get('id') == cfg['design_ticket']]
        if rc or len(matches) != 1:
            fail(ctx, 'preflight', 'design-ticket-unavailable')
        intent = ticket_intent(root, matches[0], cfg['expected_incumbent_sha256'])
        cfg.update(static_overlay=intent, tickets=[cfg['design_ticket']],
                   expected_packaged_sha=snapshot_digest(postimages(intent)))
    except StaticReleaseError as error:
        fail(ctx, 'preflight', str(error))
    except (BadZipFile, KeyError, TypeError, OSError, ValueError, AttributeError) as error:
        fail(ctx, 'preflight', 'design-evidence-unavailable', type(error).__name__)


def step_preflight(ctx):
    cfg = ctx['cfg']
    bad = invalid_test_selectors(cfg['tests'])
    if bad:
        fail(ctx, 'preflight', 'invalid-test-selector', bad)
    ctx['missing'] = scripts_missing(cfg)
    ctx['role'] = detect_role(ctx['env'], cfg.get('role'))
    ctx['worker_id'] = cfg['cycle_id']
    rejection = candidate_role_rejection(cfg, ctx['role'])
    if rejection:
        fail(ctx, 'preflight', rejection)
    if cfg.get('design_ticket'):
        bind_design_ticket(ctx)
    if cfg.get('scoped_chat_js') or cfg.get('promote_prepared'):
        from chat_static_release import plain
        try:
            if cfg.get('promote_prepared'):
                previous = cfg['state_dir'] / 'cycles' / cfg['promote_prepared'] / 'receipt.json'
                previous_build = (read_json(plain(cfg['root'], previous)) or {}).get('build') or {}
                prior = previous_build.get('scopedChatJs')
                if prior is not None:
                    ctx['js_scope'] = validate_js_scope(ctx, 'preflight', prior['pin'])
                    prepared_candidate(ctx, 'preflight')
            elif (cfg.get('prepare_only') and cfg['target'] == 'main' and not cfg['tests']
                  and not cfg.get('static_overlay') and not cfg.get('audited_candidate')):
                ctx['js_scope'] = validate_js_scope(ctx, 'preflight', cfg['scoped_chat_js'])
            else:
                fail(ctx, 'preflight', 'invalid-scoped-js-mode')
        except (OSError, RuntimeError, TypeError, AttributeError, ValueError, KeyError) as error:
            fail(ctx, 'preflight', 'prepared-candidate-evidence-invalid', type(error).__name__)
    if intent := cfg.get('static_overlay'):
        from chat_static_release import StaticReleaseError, validate_intent, postimages
        try:
            validate_intent(intent)
        except StaticReleaseError as error:
            fail(ctx, 'preflight', str(error))
        expected = hashlib.sha256(json.dumps(postimages(intent), sort_keys=True).encode()).hexdigest()
        if (cfg['target'] != 'main' or ctx['role'] != 'coordinator' or cfg['verify_only']
                or cfg.get('audited_candidate') or cfg.get('expected_packaged_sha') != expected
                or cfg.get('expected_incumbent_sha256') != intent['baseJarSha256']):
            fail(ctx, 'preflight', 'static-overlay-scope-unbound')
    if cfg.get('audited_candidate'):
        ctx['audited_build'] = audited_candidate(ctx, 'preflight')
    mark(ctx, 'preflight', 'PASS', evidence={'target': cfg['target'],
         'role': ctx['role'], 'missing': sorted(ctx['missing']) or 'none'})

def step_authority(ctx):
    if need(ctx, 'authority', 'central_exec_coordinator.py'):
        return
    wid = ctx['worker_id']
    if ctx['role'] != 'coordinator':
        doc, rc = coord(ctx, 'enqueue-verify', '--worker', wid, '--note',
                        'chat-patch-verify-cycle ' + ctx['cfg']['target'])
        if rc != 0 or doc.get('status') != 'enqueued':
            fail(ctx, 'authority', 'enqueue-verify-failed', {'exit': rc})
        ctx['delegated'] = (doc.get('ticket') or {}).get('id', 'enqueued')
        mark(ctx, 'authority', 'PASS', 'worker-enqueued', ctx['delegated'])
        return
    doc, rc = coord(ctx, 'check-role', '--role', 'coordinator',
                    '--action', 'acquire-port-auth')
    if rc != 0 or not doc.get('allowed'):
        fail(ctx, 'authority', 'authority-check-failed', {'exit': rc})
    doc, rc = coord(ctx, 'acquire-port-auth', '--worker', wid,
                    '--role', 'coordinator', '--pid', str(os.getpid()),
                    '--fence-writers', '--ttl-sec',
                    str(ctx['cfg']['gradle_timeout'] + 2400))
    if doc.get('status') != 'acquired':
        fail(ctx, 'authority', 'authority-denied:' + str(doc.get('reason') or rc))
    ctx['authority'] = {'worker': wid, 'held': True}
    mark(ctx, 'authority', 'PASS', evidence='acquired')

def release_authority(ctx):
    auth = ctx.get('authority')
    if not auth or not auth.get('held'):
        return
    doc, rc = coord(ctx, 'release-port-auth', '--worker', auth['worker'])
    auth['released'] = rc == 0 and doc.get('status') == 'released'
    mark(ctx, 'authority-release', 'PASS' if auth['released'] else 'FAIL',
         evidence={'exit': rc})

def writer_check(ctx, step):
    cfg = ctx['cfg']
    doc, rc = coord(ctx, 'status', '--compact')
    if rc != 0 or not doc:
        fail(ctx, step, 'status-unavailable', {'exit': rc})
    if (doc.get('portAuth') or {}).get('worker') != ctx['worker_id']:
        fail(ctx, step, 'port-authority-lost')
    claims, ignored = [], []
    for claim in doc.get('claims') or []:
        worker = str(claim.get('worker'))
        if claim.get('worker') != ctx['worker_id']:
            (claims if conflicting_writer(ctx, claim) else ignored).append(worker)
    if claims:
        fail(ctx, step, 'active-writer', sorted(set(claims)))
    lease_cli = cfg['root'] / '__patch_drop__/source_edit_session.ps1'
    argv = [str(SCOPE_PWSH), '-NoProfile', '-NonInteractive',
            '-File', str(lease_cli), '-Action', 'status', '-Root', str(cfg['root']), '-Json']
    ldoc, lrc = run_json_tool(ctx, argv)
    if lrc != 0 or not isinstance(ldoc.get('sourceLeases'), list):
        fail(ctx, step, 'source-lease-status-unavailable', {'exit': lrc})
    held = ctx.get('rollout_lease')
    rows = ldoc['sourceLeases']
    if held:
        own = [row for row in rows if row.get('leaseId') == held['leaseId'] and row.get('status') == 'active']
        if len(own) != 1:
            fail(ctx, step, 'rollout-source-lease-lost')
        rows = [row for row in rows if row.get('leaseId') != held['leaseId']]
    source_conflicts = [row for row in rows if conflicting_writer(ctx, {'paths': row.get('targetPaths')})]
    if source_conflicts:
        active_n = sum(row.get('status') == 'active' for row in source_conflicts)
        expired_n = sum(row.get('status') == 'expired' for row in source_conflicts)
        reason = 'active-writer' if active_n > 0 else ('expired-source-lease' if expired_n > 0 else 'active-writer')
        evidence = {
            'layer': 'source-edit-lease', 'blockingCount': len(source_conflicts),
            'activeCount': active_n, 'expiredCount': expired_n,
        }
        if active_n == 0 and expired_n > 0:
            evidence['recoveryHint'] = 'python -B scripts/agent_scope_lease.py reclaim --dry-run'
        fail(ctx, step, reason, evidence)
    coop_cli = cfg['root'] / 'scripts/coop_verify.py'
    if coop_cli.is_file() and coop_cli.stat().st_size > 0:
        cdoc, crc = run_json_tool(ctx, [PY, '-B', str(coop_cli), 'status'])
        if crc != 0 or not isinstance(cdoc.get('writers'), dict):
            fail(ctx, step, 'cooperative-writer-status-unavailable', {'exit': crc})
        writers = cdoc['writers']
        registered = writers.get('all') or {}
        unknown_owners = set(writers.get('blockedUnknownOwner') or [])
        identities = set(writers.get('active') or []) | unknown_owners
        cooperative_conflicts = {key for key in identities
                                 if conflicting_writer(ctx, {'paths': (registered.get(key) or {}).get('changedPaths')})}
        if cooperative_conflicts:
            fail(ctx, step, 'active-writer', {
                'layer': 'cooperative-writer', 'blockingCount': len(cooperative_conflicts),
                'unknownOwnerCount': len(cooperative_conflicts & unknown_owners),
            })
    return {**doc, 'nonBlockingIgnored': sorted(set(ignored))}


def audited_fence_paths(build):
    return (*AUDITED_DEPLOY_PATHS, *build['handoffPostimages'], build['handoffReceipt'], build['candidateReceipt'])


def full_fence_paths():
    return (*SOURCE_TREES, *BUILD_INPUT_FILES, *AUDITED_DEPLOY_PATHS)


def rollout_fence_paths(ctx):
    if scope := ctx.get('js_scope'):
        return (*AUDITED_DEPLOY_PATHS, *scope['inputs'], scope['bundle'])
    if intent := ctx.get('cfg', {}).get('static_overlay'):
        from chat_static_release import postimages
        return (*AUDITED_DEPLOY_PATHS, *postimages(intent))
    if build := ctx.get('audited_build'):
        if build.get('classOverlay'):
            return audited_fence_paths(build)
        return (*full_fence_paths(), *audited_fence_paths(build))
    return full_fence_paths()


def conflicting_writer(ctx, claim):
    from central_exec_coordinator import canon, CoordError, overlap
    from rag_restart_policy import path_impact
    paths = claim.get('paths')
    if not isinstance(paths, list) or not paths:
        return True
    fences = rollout_fence_paths(ctx)
    try:
        if not all(isinstance(path, str) for path in paths):
            return True
        paths = [canon(path) for path in paths]
        scoped = bool(ctx.get('js_scope') or ctx.get('cfg', {}).get('static_overlay')
                      or (ctx.get('audited_build') or {}).get('classOverlay'))
        for path in paths:
            if any(overlap(path, fence.lower()) for fence in fences):
                return True
            # Audited overlays retain their exact source selection. Operational
            # inputs still fence rollout even for a narrowly scoped candidate.
            if scoped and path.startswith(('main/java/', 'main/resources/')):
                continue
            if path_impact(path) != 'unrelated':
                return True
        return False
    except CoordError:
        return True


def step_writer_check(ctx):
    doc = writer_check(ctx, 'writer-check')
    selected = ctx['cfg'].get('tickets')
    ctx['verify_tickets'] = ([] if ctx['cfg']['target'] != 'main'
                             or (ctx.get('audited_build') and not selected) else [
        ticket for ticket in doc.get('verifyQueue', ())
        if ticket.get('state') == 'pending' and (selected is None or ticket['id'] in selected)])
    mark(ctx, 'writer-check', 'PASS', evidence={'verifyPending': len(ctx['verify_tickets']),
                                               'nonBlockingIgnored': doc['nonBlockingIgnored']})


def matching_verify_tickets(ctx):
    from chat_static_release import postimages
    from central_exec_coordinator import canon, CoordError, has_completed_edit_binding
    from vibe_chat_autorefresh import scoped_postimages
    root = ctx['cfg']['root']
    matching = []
    for ticket in ctx['verify_tickets']:
        images = ticket.get('postimages')
        intent = ctx['cfg'].get('static_overlay')
        if intent and images != postimages(intent):
            continue
        if build := ctx.get('audited_build'):
            overlay = build.get('classOverlay') or {}
            sources = overlay.get('sourcePaths') or [overlay.get('sourcePath')]
            if (not isinstance(images, dict) or not images or not all(sources)
                    or not has_completed_edit_binding(ticket)
                    or ticket['completion']['taskId'] != build['handoff']
                    or ticket.get('paths') != sorted(images)
                    or sorted(source.lower() for source in sources) != sorted(images)
                    or images != build['handoffPostimages']
                    or overlay.get('compiledSources') != images):
                continue
        try:
            if images is None or (isinstance(images, dict) and images and has_completed_edit_binding(ticket)
                    and all(path == canon(path) for path in images)
                    and scoped_postimages(root, images) == images):
                matching.append(ticket['id'])
        except CoordError:
            continue
    return matching


@contextlib.contextmanager
def freeze_rollout_sources(ctx):
    cfg = ctx['cfg']
    path = (cfg['cycle_dir'] / 'rollout-targets.json').resolve()
    intent = cfg.get('static_overlay')
    overlay = (ctx.get('audited_build') or {}).get('classOverlay')
    if scope := ctx.get('js_scope'):
        from chat_scoped_js import SOURCES
        targets = [{'path': path, 'sha256': scope['inputs'][path]} for path in SOURCES]
    elif overlay:
        paths = overlay.get('sourcePaths') or [overlay['sourcePath']]
        postimages = ctx['audited_build']['handoffPostimages']
        targets = [{'path': source, 'sha256': postimages[source.lower()]} for source in paths]
    elif intent:
        from chat_static_release import postimages
        targets = [{'path': name, 'sha256': image} for name, image in postimages(intent).items()]
    else:
        targets = [{'path': 'build.gradle.kts', 'sha256': sha256_file(cfg['root'] / 'build.gradle.kts')}]
    target_paths = {row['path'].lower() for row in targets}
    reserves = [name for name in rollout_fence_paths(ctx) if name.lower() not in target_paths]
    save_json(path, {'targets': targets,
                     'reservePaths': list(dict.fromkeys(reserves))})
    cmd = [str(SCOPE_PWSH), '-NoProfile', '-NonInteractive',
           '-File', str(cfg['root'] / '__patch_drop__/source_edit_session.ps1'),
           '-Root', str(cfg['root']), '-Role', 'desktop', '-Topic', ctx['worker_id'],
           '-OwnerId', ctx['worker_id']]
    doc, rc = run_json_tool(ctx, [*cmd, '-Action', 'begin', '-TargetManifest', str(path),
                                 '-OwnerProcessId', str(os.getpid()), '-TtlMinutes', '45', '-Json'])
    if rc in (4, 5, 7):
        fail(ctx, 'writer-check', 'active-writer')
    if rc != 0 or not doc.get('acquired') or not doc.get('leaseId') or not doc.get('fingerprint'):
        fail(ctx, 'rollout', 'rollout-source-lease-unavailable', {'exit': rc})
    ctx['rollout_lease'] = doc
    try:
        yield
    finally:
        _, rc = run_json_tool(ctx, [*cmd, '-Action', 'end', '-LeaseFingerprint', doc['fingerprint'],
                                  '-ReleaseDisposition', 'abort', '-Json'])
        ctx.pop('rollout_lease', None)
        if rc != 0:
            mark(ctx, 'rollout-lease-release', 'FAIL', 'rollout-source-lease-release-failed')

DESKTOP_BUILD_BASE = Path('D:/auto/build')


def cycle_build_root(root, base):
    identity = os.environ.get('COMPUTERNAME', '') + '\0' + os.path.normcase(str(root))
    return base / ('cycle-' + hashlib.sha256(identity.encode()).hexdigest()[:16])


def recorded_desktop_jar(root, jar, expected):
    """Trust only this checkout's exact Gradle output with a matching local receipt."""
    from chat_static_release import plain
    base = cycle_build_root(root, DESKTOP_BUILD_BASE)
    try:
        run, project, folder, name = jar.relative_to(base).parts
        if (not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', run) or (project, folder) != ('root', 'libs')
                or not name.endswith('.jar') or ':' in name or name.endswith('-plain.jar')):
            return False
        receipt = root / 'var/chat-vibe-refresh/cycles' / run / 'build.json'
        for path in (jar, receipt):
            if plain(Path(path.anchor), path).stat().st_nlink != 1:
                return False
        doc = read_json(receipt)
        return (_completed_build(doc) and doc.get('buildId') == run and doc.get('sha256') == expected
                and doc.get('jar') == str(jar) and doc.get('testIdentitySchema') == 1
                and bool(doc.get('selectors')) and doc['selectors'] == doc.get('observedSelectors'))
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def gradlew_argv(cfg):
    argv = ['cmd.exe', '/d', '/c', 'gradlew.bat', '--offline', '--no-daemon',
            '--max-workers=2', '-Pawx.splitBuildOutputs=true',
            '-Pawx.buildRootDir=' + (str(cfg['build_root']) if cfg.get('external_build') else ''),
            '-Pawx.buildHostId=' + cfg['cycle_id'], '--init-script',
            str(cfg['root'] / 'scripts/chat_verify_test_identity.gradle'), ':test']
    for selector in cfg['selectors']:
        argv += ['--tests', selector]
    if cfg.get('project_cache_dir'):
        argv += ['--project-cache-dir', str(cfg['project_cache_dir'])]
    return argv + [':bootJar']

def validate_js_scope(ctx, step, pin):
    from chat_scoped_js import validate
    try:
        return validate(ctx['cfg']['root'], pin, GATE_TESTS)
    except (OSError, RuntimeError, TypeError, AttributeError, ValueError, KeyError, BadZipFile) as exc:
        detail = str(exc) if re.fullmatch('js-scope-[a-z-]+', str(exc)) else type(exc).__name__
        fail(ctx, step, 'scoped-js-evidence-invalid', detail)


def checked_build_source(ctx, step):
    root = ctx['cfg']['root']
    info, rc = run_json_tool(ctx, [PY, '-B', str(root / 'scripts/codex_git_inspect.py'),
                                  '--root', str(root), 'head-rev', '--json'], timeout=25)
    head = info.get('commit')
    if scope := ctx.get('js_scope'):
        if (rc or info.get('ok') is not True or head != scope['jsHead']
                or validate_js_scope(ctx, step, scope['pin']) != scope):
            fail(ctx, step, 'scoped-js-source-changed')
        return scope['pin'], scope['packaged'], scope['backendHead']
    src_sha, pkg_sha = source_fingerprints(root)
    if rc or info.get('ok') is not True or not isinstance(head, str) \
            or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', head) or not src_sha or not pkg_sha:
        fail(ctx, step, 'build-source-identity-unavailable')
    return src_sha, pkg_sha, head


def archive_source_proof(jar, head):
    try:
        entry = 'BOOT-INF/classes/git.properties'
        with Path(jar).open('rb') as stream:
            before = os.fstat(stream.fileno())
            with ZipFile(stream) as archive:
                if archive.namelist().count(entry) != 1 or archive.getinfo(entry).file_size > 64 * 1024:
                    return None
                props = archive.read(entry).decode('utf-8')
            stream.seek(0)
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            after = os.fstat(stream.fileno())
        current = Path(jar).stat()
        if (before.st_mtime_ns, before.st_size, before.st_ino) != (
                after.st_mtime_ns, after.st_size, after.st_ino) or not os.path.samestat(after, current):
            return None
        build_ids = re.findall(r'^awx\.build\.id=([A-Za-z0-9._-]{1,128})$', props, re.MULTILINE)
        commits = re.findall(r'^git\.commit\.id=(\S+)$', props, re.MULTILINE)
        if len(build_ids) == len(commits) == 1 and commits[0] in (head, 'unknown'):
            return digest, {'headCommit': head, 'archiveCommit': commits[0], 'archiveBuildId': build_ids[0]}
    except (OSError, UnicodeError, BadZipFile):
        pass
    return None


def _completed_build(doc):
    if not isinstance(doc, dict) or type(doc.get('tests')) is not int or doc['tests'] <= 0:
        return False
    try:
        started = datetime.fromisoformat(doc.get('startedAt'))
        verified = datetime.fromisoformat(doc.get('verifiedAt'))
        return started <= verified <= datetime.now(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return False


def reuse_prior_build(ctx, source):
    cycles = ctx['cfg']['state_dir'] / 'cycles'
    if not cycles.is_dir():
        return None
    for path in sorted(cycles.glob('*/build.json'),
                       key=lambda p: p.stat().st_mtime, reverse=True):
        doc = read_json(path)
        # A scoped archive can share the checkout fingerprint with a full build.
        if not _completed_build(doc) or any(k in doc for k in ('scopedChatJs', 'classOverlay', 'staticOverlay')):
            continue
        jar = Path(str(doc.get('jar') or ''))
        src_sha, pkg_sha, head = source
        if (doc.get('sourceSha256'), doc.get('packagedDigestsSha256')) != (src_sha, pkg_sha):
            continue
        # Gradle --tests filters form a set. Keep the original proof and require
        # every recorded selector to have run, even when only argument order changed.
        selectors = doc.get('selectors')
        if (doc.get('testIdentitySchema') != 1 or not isinstance(selectors, list)
                or not selectors or not all(isinstance(item, str) for item in selectors)
                or doc.get('observedSelectors') != selectors
                or sorted(selectors) != sorted(ctx['cfg']['selectors'])):
            continue
        provenance = doc.get('sourceProvenance')
        if doc.get('target') == ctx['cfg']['target'] and doc.get('startedAt') and doc.get('sha256') \
                and isinstance(provenance, dict) and provenance.get('headCommit') == head \
                and (not ctx['cfg'].get('prepare_only') or provenance.get('archiveCommit') == head) \
                and archive_source_proof(jar, head) == (doc['sha256'], provenance):
            return dict(doc, reusedFrom=path.parent.name)
    return None

def parse_test_xml(directory):
    executed = failed = 0
    observed = set()
    for path in directory.glob('TEST-*.xml'):
        suite = ET.parse(path).getroot()
        suite_failures = int(suite.get('failures', 0)) + int(suite.get('errors', 0))
        case_failures = 0
        for case in suite.findall('testcase'):
            if case.find('skipped') is not None:
                continue
            executed += 1
            if case.find('failure') is not None or case.find('error') is not None:
                case_failures += 1
                continue
            class_name = case.get('classname', '')
            if SELECTOR_RE.fullmatch(class_name):
                observed.add(class_name)
        failed += max(suite_failures, case_failures)
    # Gradle XML uses JUnit display names. Only Gradle's native descriptors can
    # prove the requested method when the same invocation also selects its class.
    identity = read_json(directory / 'awx-observed-tests.json')
    receipt = identity.get('methods', []) if isinstance(identity, dict) else []
    methods = {name for name in receipt if isinstance(name, str) and SELECTOR_RE.fullmatch(name)
               and name.rpartition('.')[0] in observed} if isinstance(receipt, list) else set()
    return executed, failed, observed | methods


def verify_audited_java_overlay(root, jar, incumbent_sha, source_path, build_id):
    from chat_static_release import META, incumbent, verify_delta

    if not isinstance(source_path, str) or not re.fullmatch(
            r'main/java/(?:[A-Za-z_$][A-Za-z0-9_$]*/)+[A-Za-z_$][A-Za-z0-9_$]*\.java', source_path):
        raise ValueError('class overlay source')
    selection = incumbent(root)
    if not incumbent_sha or not selection or selection[0] != incumbent_sha or sha256_file(selection[1]) != incumbent_sha:
        raise ValueError('class overlay incumbent')
    stem = 'BOOT-INF/classes/' + source_path.removeprefix('main/java/').removesuffix('.java')
    outer = stem + '.class'
    with ZipFile(selection[1]) as before, ZipFile(jar) as after:
        names = before.namelist()
        if len(names) != len(set(names)) or names != after.namelist() or outer not in names:
            raise ValueError('class overlay inventory')
        replacements = {}
        for name in names:
            if name == outer or (name.startswith(stem + '$') and name.endswith('.class')):
                content = after.read(name)
                if content != before.read(name):
                    replacements[name] = content
        if outer not in replacements:
            raise ValueError('class overlay is empty')
        meta = before.read(META)
        stamp, count = re.subn(rb'(?m)^awx\.build\.id=[A-Za-z0-9._-]+(?=\r?$)',
                               b'awx.build.id=' + build_id.encode('ascii'), meta)
        if count != 1 or stamp == meta or after.read(META) != stamp:
            raise ValueError('class overlay build stamp')
        replacements[META] = stamp
        verify_delta(before, jar, replacements)
    return sorted(replacements)


def verify_audited_java_archive_delta(root, jar, incumbent_sha, source_paths, build_id, entries):
    from chat_static_release import META, incumbent

    selection = incumbent(root)
    if not incumbent_sha or not selection or selection[0] != incumbent_sha or sha256_file(selection[1]) != incumbent_sha:
        raise ValueError('class overlay incumbent')
    sources = [source.removeprefix('main/java/').removesuffix('.java') for source in source_paths]
    stems = ['BOOT-INF/classes/' + source for source in sources]
    outer = {stem + '.class' for stem in stems}
    owned_class = re.compile('(?:' + '|'.join(map(re.escape, stems)) + r')(?:\$[A-Za-z0-9_$]+)?\.class')
    if not isinstance(entries, dict) or not (outer | {META}) <= entries.keys():
        raise ValueError('class overlay delta declaration')
    for name, images in entries.items():
        if (name != META and not owned_class.fullmatch(name) or not isinstance(images, dict)
                or images.keys() != {'before', 'after'}
                or not re.fullmatch(r'[0-9a-f]{64}', images['after'])
                or images['before'] is not None and not re.fullmatch(r'[0-9a-f]{64}', images['before'])
                or images['before'] == images['after']):
            raise ValueError('class overlay delta entry')
    additions = {name for name, images in entries.items() if images['before'] is None}
    if additions & (outer | {META}):
        raise ValueError('class overlay outer addition')
    with ZipFile(selection[1]) as before, ZipFile(jar) as after:
        names = before.namelist()
        after_names = after.namelist()
        if (before.comment != after.comment or len(names) != len(set(names)) or len(after_names) != len(set(after_names))
                or set(after_names) != set(names) | additions or set(names) & additions
                or [name for name in after_names if name not in additions] != names
                or not (entries.keys() - additions <= set(names))):
            raise ValueError('class overlay delta inventory')
        for name in after_names:
            new = after.getinfo(name)
            new_hash = hashlib.sha256(after.read(new)).hexdigest()
            change = entries.get(name)
            if name in additions:
                parent = name.split('$', 1)[0] + '.class'
                if new.compress_type != before.getinfo(parent).compress_type or new_hash != change['after']:
                    raise ValueError('class overlay added class mismatch')
                continue
            old = before.getinfo(name)
            old_hash = hashlib.sha256(before.read(old)).hexdigest()
            if old.compress_type != new.compress_type or (change or {'before': old_hash, 'after': old_hash}) != {
                    'before': old_hash, 'after': new_hash}:
                raise ValueError('class overlay undeclared change or hash mismatch')
            if change is None and any(getattr(old, attr) != getattr(new, attr) for attr in (
                    'flag_bits', 'extra', 'comment', 'internal_attr', 'external_attr', 'date_time', 'create_system')):
                raise ValueError('class overlay undeclared entry metadata change')
        stamp, count = re.subn(rb'(?m)^awx\.build\.id=[A-Za-z0-9._-]+(?=\r?$)',
                               b'awx.build.id=' + build_id.encode('ascii'), before.read(META))
        if count != 1 or after.read(META) != stamp:
            raise ValueError('class overlay build stamp')
    return sorted(entries)


def audited_candidate(ctx, step):
    from central_exec_coordinator import canon, CoordError, overlap
    from vibe_chat_autorefresh import assert_plain

    cfg = ctx['cfg']
    root, task, sha = cfg['root'], cfg['audited_candidate'], cfg['expected_jar_sha256']
    handoff = root/'data/agent-handoff/codex-autonomy'/task
    runtime = root/'run/g2-runtime/releases'/('boot-'+sha[:20])
    jar = runtime/'app.jar'

    def checked(path):
        for entry in (*reversed(path.parents), path):
            if entry.is_relative_to(root):
                assert_plain(entry)
        return path

    try:
        journal = read_json(checked(handoff/'journal.json'))
        evidence = read_json(checked(handoff/'verification.json'))
        release = evidence['release']
        tests = evidence['checks']['java']
        started = datetime.fromisoformat(journal['startedAtUtc'])
        if (journal['taskId'] != task or journal['status'] != 'closed' or evidence['task'] != task
                or evidence['sourceHashList'] != 'source-hashes.json'
                or not isinstance(tests['total'], int) or tests['total'] <= 0 or tests['passed'] != tests['total']
                or started.tzinfo is None or started > datetime.now(timezone.utc)
                or release['jarSha256'] != sha or evidence['checks']['candidateBrowser'] != 'PASS'):
            raise ValueError('audit')
        old_receipt = release['candidateReceipt']
        if not re.fullmatch(r'var/chat-browser-verify/candidate-[A-Za-z0-9.-]+\.json', old_receipt):
            raise ValueError('candidate receipt')
        browser = read_json(checked(root/old_receipt))
        heartbeat = browser['heartbeat']
        if (browser['verdict'] != 'PASS' or browser['url'] != 'http://127.0.0.1:19950/chat'
                or heartbeat['match'] is not True or release['buildId'] != heartbeat['runtimeRelease']['buildId']
                or browser['freshness']['fresh'] is not True):
            raise ValueError('candidate proof')
        with checked(handoff/'source-hashes.json').open(encoding='utf-8-sig') as stream:
            sources = json.load(stream)
        postimages = {}
        for image in sources:
            path = image['path']
            normalized = canon(path)
            if any(overlap(normalized, tree.lower()) for tree in SOURCE_TREES):
                current = sha256_file(checked(root/path))
                if current != image['postSha256']:
                    raise ValueError('source postimage')
                postimages[normalized] = current
        manifest = read_json(checked(runtime/'manifest.json'))
        if (not postimages or manifest.get('kind') != 'verified-boot-jar'
                or manifest.get('jarSha256') != sha or sha256_file(checked(jar)) != sha):
            raise ValueError('staged archive')
        with ZipFile(jar) as archive:
            props = archive.read('BOOT-INF/classes/git.properties').decode('utf-8')
        if re.findall(r'^awx\.build\.id=([A-Za-z0-9._-]{1,128})$', props, re.MULTILINE) != [release['buildId']]:
            raise ValueError('archived build ID')
        overlay = None
        if 'classOverlayDelta' in release:
            delta = release['classOverlayDelta']
            if 'classOverlaySource' in release or delta.keys() != {'sources', 'entries'}:
                raise ValueError('class overlay schema')
            compiled_sources = {}
            for row in delta['sources']:
                source, digest = row['path'], row['compiledSourceSha256']
                if (not re.fullmatch(r'main/java/(?:[A-Za-z_][A-Za-z0-9_]*/)+[A-Za-z_][A-Za-z0-9_]*\.java', source)
                        or canon(source) not in postimages or not re.fullmatch(r'[0-9a-f]{64}', digest)
                        or sha256_file(checked(handoff/'compiled-sources'/(digest + '.java'))) != digest):
                    raise ValueError('class overlay source binding')
                if canon(source) in compiled_sources:
                    raise ValueError('duplicate class overlay source')
                compiled_sources[canon(source)] = digest
            source_paths = [row['path'] for row in delta['sources']]
            if not source_paths or (len(source_paths) == 1 and not cfg.get('tickets')):
                raise ValueError('class overlay source inventory')
            overlay = {'sourcePaths': source_paths, 'compiledSources': compiled_sources,
                       'changedEntries': verify_audited_java_archive_delta(
                root, jar, cfg.get('expected_incumbent_sha256'), source_paths, release['buildId'], delta['entries'])}
        elif 'classOverlaySource' in release:
            source = release['classOverlaySource']
            if not isinstance(source, str) or canon(source) not in postimages:
                raise ValueError('class overlay postimage')
            overlay = {'sourcePath': source, 'changedEntries': verify_audited_java_overlay(
                root, jar, cfg.get('expected_incumbent_sha256'), source, release['buildId'])}
        verified = journal['endedAtUtc']
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, CoordError, BadZipFile) as error:
        fail(ctx, step, 'audited-candidate-evidence-invalid', type(error).__name__)
    return {'buildId': release['buildId'], 'target': 'main', 'jar': str(jar), 'sha256': sha,
            'tests': tests['total'], 'startedAt': started.isoformat(), 'verifiedAt': verified,
            'handoff': task, 'handoffPostimages': postimages,
            'handoffReceipt': handoff.relative_to(root).as_posix(), 'candidateReceipt': old_receipt,
            **({'classOverlay': overlay} if overlay else {})}


def prepared_candidate(ctx, step):
    from chat_static_release import plain

    cfg = ctx['cfg']
    root = cfg['root']
    receipt_path = cfg['state_dir'] / 'cycles' / cfg['promote_prepared'] / 'receipt.json'
    try:
        receipt = read_json(plain(root, receipt_path))
        build, proof = receipt['build'], receipt['preparedCandidate']
        digest, manifest = cfg['expected_jar_sha256'], cfg['expected_manifest_sha256']
        if (receipt['schema'] != SCHEMA or receipt['cycleId'] != cfg['promote_prepared']
                or receipt['target'] != 'main' or receipt['mode'] != 'prepare-only'
                or receipt['verdict'] != 'PASS' or receipt['rollout'] is not None
                or proof['jarSha256'] != digest or build['sha256'] != digest
                or proof['manifestSha256'] != manifest
                or proof['incumbentSha256'] != cfg['expected_incumbent_sha256']
                or build['tests'] <= 0 or build['testIdentitySchema'] != 1
                or not set(GATE_TESTS) <= set(build['observedSelectors'])):
            raise ValueError('receipt')
        staged = root / 'run/g2-runtime/releases' / ('boot-' + digest[:20])
        jar = plain(root, staged / 'app.jar')
        provenance = build['sourceProvenance']
        if (provenance['archiveCommit'] != provenance['headCommit']
                or archive_source_proof(jar, provenance['headCommit']) != (digest, provenance)
                or sha256_file(plain(root, staged / 'manifest.json')) != manifest):
            raise ValueError('staged archive')
        report = candidate_browser_report(cfg, proof['browserReport'], provenance['archiveBuildId'])
        if sha256_file(report) != proof['browserReportSha256']:
            raise ValueError('browser report')
        if build.get('scopedChatJs') != ctx.get('js_scope'):
            raise ValueError('changed JS scope')
        if scope := ctx.get('js_scope'):
            from chat_scoped_js import archive, browser_ok
            if (proof['incumbentSha256'] != scope['base'] or digest != scope['sha256']
                    or build['tests'] != scope['tests'] or proof['buildId'] != scope['buildId']
                    or not browser_ok(read_json(report), scope['assets'])
                    or archive(root, scope, jar, False) != build['changedEntries']):
                raise ValueError('scoped JS delta')
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, BadZipFile) as error:
        fail(ctx, step, 'prepared-candidate-evidence-invalid', type(error).__name__)
    if checked_build_source(ctx, step) != (build['sourceSha256'], build['packagedDigestsSha256'],
                                           provenance['headCommit']):
        fail(ctx, step, 'prepared-candidate-source-changed')
    return {**build, 'jar': str(jar)}


def candidate_browser_report(cfg, report_path, build_id):
    from chat_static_release import plain

    report = Path(report_path)
    if (report.parent != cfg['browser_dir'] or not report.is_absolute()
            or not re.fullmatch(r'candidate-[A-Za-z0-9.-]+\.json', report.name)):
        raise ValueError('browser report path')
    report = plain(cfg['root'], report)
    browser = read_json(report)
    if (browser['verdict'] != 'PASS' or browser['url'] != 'http://127.0.0.1:19950/chat'
            or browser['heartbeat']['match'] is not True or browser['freshness']['fresh'] is not True
            or browser['heartbeat']['runtimeRelease']['buildId'] != build_id):
        raise ValueError('browser build proof')
    return report


def step_build(ctx):
    cfg = ctx['cfg']
    if cfg.get('promote_prepared'):
        ctx['build'] = prepared_candidate(ctx, 'build')
        mark(ctx, 'build', 'PASS', 'prepared-candidate', {'sha256': ctx['build']['sha256'][:12]})
        return
    if scope := ctx.get('js_scope'):
        from chat_scoped_js import archive
        started = datetime.now(timezone.utc).isoformat()
        source, packaged, head = checked_build_source(ctx, 'build')
        jar = cfg['cycle_dir'] / 'scoped-chat.jar'
        try:
            changed = archive(cfg['root'], scope, jar, True)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, BadZipFile) as error:
            fail(ctx, 'build', 'scoped-js-archive-invalid', type(error).__name__)
        proof = archive_source_proof(jar, head)
        if not proof or proof[0] != scope['sha256'] or proof[1]['archiveBuildId'] != scope['buildId']:
            fail(ctx, 'build', 'archive-source-identity-mismatch')
        ctx['build'] = dict(buildId=scope['buildId'], target='main', jar=str(jar), sha256=proof[0],
                            sourceSha256=source, packagedDigestsSha256=packaged, sourceProvenance=proof[1],
                            scopedChatJs=scope, changedEntries=changed, selectors=list(GATE_TESTS),
                            observedSelectors=list(GATE_TESTS), testIdentitySchema=1, tests=scope['tests'],
                            startedAt=started, verifiedAt=datetime.now(timezone.utc).isoformat())
        save_json(cfg['cycle_dir'] / 'build.json', ctx['build'])
        mark(ctx, 'build', 'PASS', 'scoped-chat-js', {'changedEntries': changed, 'tests': scope['tests']})
        return
    if intent := cfg.get('static_overlay'):
        from chat_static_release import StaticReleaseError, prepare
        started = datetime.now(timezone.utc).isoformat()
        try:
            artifact = prepare(cfg['root'], cfg['cycle_dir'] / 'static-overlay.jar', intent, cfg['cycle_id'])
        except StaticReleaseError as error:
            fail(ctx, 'build', str(error))
        except (BadZipFile, KeyError, OSError, ValueError, RuntimeError) as error:
            fail(ctx, 'build', 'static-overlay-build-evidence-unavailable', type(error).__name__)
        ctx['build'] = {**artifact, 'buildId': cfg['cycle_id'], 'target': cfg['target'],
                        'packagedDigestsSha256': cfg['expected_packaged_sha'], 'startedAt': started}
        save_json(cfg['cycle_dir'] / 'build.json', ctx['build'])
        mark(ctx, 'build', 'PASS', 'static-overlay', {'changedEntries': artifact['changedEntries']})
        return
    if ctx.get('audited_build'):
        ctx['build'] = ctx['audited_build']
        mark(ctx, 'build', 'PASS', 'audited-candidate', {'tests': ctx['build']['tests'], 'sha256': ctx['build']['sha256'][:12]})
        return
    if need(ctx, 'build', 'gradlew.bat'):
        return
    if need(ctx, 'build', 'scripts/chat_verify_test_identity.gradle'):
        return
    source = checked_build_source(ctx, 'build')
    src_sha, pkg_sha, head = source
    if cfg.get('expected_packaged_sha') and pkg_sha != cfg['expected_packaged_sha']:
        fail(ctx, 'build', 'source-changed-before-build')
    reused = reuse_prior_build(ctx, source) if cfg['skip_unchanged'] else None
    if reused:
        ctx['build'] = reused
        save_json(cfg['cycle_dir'] / 'build.json', reused)
        mark(ctx, 'build', 'PASS', 'reused-unchanged',
             {'sha256': reused['sha256'][:12], 'from': reused['reusedFrom']})
        return
    if cfg.get('external_build') and not cfg['build_root'].is_relative_to(cfg['root']):
        # Reject layouts the deployment manager cannot attest before launching Gradle.
        if (cfg['build_root'] != cycle_build_root(cfg['root'], DESKTOP_BUILD_BASE)
                or cfg['state_dir'] != cfg['root'] / 'var/chat-vibe-refresh'
                or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', cfg['cycle_id'])):
            fail(ctx, 'build', 'unsupported-external-build-layout')
    started = datetime.now(timezone.utc).isoformat()
    res = ctx['run'](gradlew_argv(cfg), cfg['gradle_timeout'], cfg['root'])
    cfg['cycle_dir'].mkdir(parents=True, exist_ok=True)
    (cfg['cycle_dir'] / 'gradle.log').write_text(
        (res['stdout'] or '') + '\n--- stderr ---\n' + (res['stderr'] or ''),
        encoding='utf-8', errors='replace')
    if res['exit'] != 0:
        fail(ctx, 'build', 'build-failed', f"gradle exit {res['exit']}")
    out = cfg['build_root'] / cfg['cycle_id']
    if cfg.get('external_build'):
        out = out / 'root'  # awxProjectBuildDir gives each Gradle project its own directory.
    executed, failed_count, observed = parse_test_xml(out / 'test-results' / 'test')
    missing = [selector for selector in cfg['selectors'] if selector not in observed]
    if not executed or failed_count or missing:
        fail(ctx, 'build', 'focused-tests-unverified',
             {'executed': executed, 'failed': failed_count, 'missingSelectors': missing})
    jars = [p for p in (out / 'libs').glob('*.jar')
            if not p.name.endswith('-plain.jar')]
    if len(jars) != 1:
        fail(ctx, 'build', 'boot-jar-ambiguous', len(jars))
    if checked_build_source(ctx, 'build') != source:
        fail(ctx, 'build', 'source-changed-during-build')
    proof = archive_source_proof(jars[0], head)
    if proof is None:
        fail(ctx, 'build', 'archive-source-identity-mismatch')
    digest, provenance = proof
    ctx['build'] = {'buildId': cfg['cycle_id'], 'target': cfg['target'],
                    'jar': str(jars[0]), 'sha256': digest,
                    'sourceSha256': src_sha,
                    'packagedDigestsSha256': pkg_sha,
                    'sourceProvenance': provenance,
                    'selectors': list(cfg['selectors']),
                    'observedSelectors': list(cfg['selectors']),
                    'testIdentitySchema': 1,
                    'tests': executed, 'startedAt': started,
                    'verifiedAt': datetime.now(timezone.utc).isoformat()}
    save_json(cfg['cycle_dir'] / 'build.json', ctx['build'])
    mark(ctx, 'build', 'PASS',
         evidence={'tests': executed, 'sha256': ctx['build']['sha256'][:12]})

def step_port_inspect(ctx):
    if ctx['cfg']['target'] == 'main':
        if need(ctx, 'port-inspect', 'manage.py'):
            return
        doc, rc = manage(ctx, 'main-preflight', timeout=45)
        if doc.get('reason') == 'another-runtime-operation-active':
            fail(ctx, 'port-inspect', 'operation-busy')
        if doc.get('verdict') == 'foreign':
            fail(ctx, 'port-inspect', 'foreign-pid', doc)
        if rc or doc.get('verdict') not in ('free', 'owned'):
            fail(ctx, 'port-inspect', 'port-inspect-failed', {'exit': rc, 'reason': doc.get('reason')})
        ctx['main_preflight'] = doc
        mark(ctx, 'port-inspect', 'PASS', evidence=doc)
        return
    if need(ctx, 'port-inspect', 'safe_service_port_ctl.py'):
        return
    web = TARGETS[ctx['cfg']['target']]['web']
    argv = [PY, '-B', str(ctx['cfg']['root'] / 'scripts/safe_service_port_ctl.py'),
            'inspect', '--port', str(web), '--json']
    doc, rc = run_json_tool(ctx, argv)
    verdict = doc.get('verdict')
    if verdict == 'foreign':
        fail(ctx, 'port-inspect', 'foreign-pid', doc.get('listeners'))
    if verdict not in ('free', 'owned'):
        fail(ctx, 'port-inspect', 'port-inspect-failed', {'exit': rc})
    mark(ctx, 'port-inspect', 'PASS', evidence={'verdict': verdict,
         'listeners': doc.get('listeners')})

def step_candidate(ctx):
    if need(ctx, 'candidate', 'manage.py'):
        return
    build = ctx['build']
    cfg = ctx['cfg']
    if cfg.get('promote_prepared'):
        mark(ctx, 'candidate', 'PASS', 'prepared-browser-proof')
        return
    if cfg.get('prepare_only'):
        provenance = build['sourceProvenance']
        if provenance['archiveCommit'] != provenance['headCommit']:
            fail(ctx, 'candidate', 'candidate-commit-unproven')
    from vibe_chat_autorefresh import protected_name
    try:
        with ZipFile(build['jar']) as jar:
            if any(protected_name(part) for name in jar.namelist() for part in name.split('/')):
                fail(ctx, 'candidate', 'protected-archive-entry-present')
    except (OSError, BadZipFile):
        fail(ctx, 'candidate', 'verified-archive-unreadable')
    intent = cfg.get('static_overlay')
    flags = ('--browser-verify',) if intent or cfg.get('prepare_only') else ()
    doc, rc = manage(ctx, 'candidate', '--boot-jar', build['jar'], '--sha256', build['sha256'], *flags)
    if rc == 0 and doc.get('candidatePassed'):
        if cfg.get('prepare_only'):
            from chat_static_release import plain
            proof = doc.get('browserVerify') or {}
            sha = build['sha256']
            provenance = build['sourceProvenance']
            incumbent, status = manage(ctx, 'attest-main', timeout=45)
            try:
                incumbent_sha = incumbent.get('jarSha256') or ''
                if (status or not re.fullmatch(r'[0-9a-f]{64}', incumbent_sha)
                        or proof.get('verdict') != 'PASS' or proof.get('jarSha256') != sha
                        or proof.get('buildId') != provenance['archiveBuildId']):
                    raise ValueError('candidate identity')
                report = candidate_browser_report(cfg, proof['report'], provenance['archiveBuildId'])
                if scope := ctx.get('js_scope'):
                    from chat_scoped_js import browser_ok
                    if incumbent_sha != scope['base'] or not browser_ok(read_json(report), scope['assets']):
                        raise ValueError('scoped JS candidate browser')
                root = cfg['root']
                release = root / 'run/g2-runtime/releases' / ('boot-' + sha[:20])
                if archive_source_proof(plain(root, release / 'app.jar'), provenance['headCommit']) != (sha, provenance):
                    raise ValueError('staged archive')
                ctx['prepared_candidate'] = {'jarSha256': sha, 'incumbentSha256': incumbent_sha,
                    'buildId': provenance['archiveBuildId'], 'browserReport': str(report),
                    'browserReportSha256': sha256_file(report),
                    'manifestSha256': sha256_file(plain(root, release / 'manifest.json'))}
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as error:
                fail(ctx, 'candidate', 'prepared-candidate-evidence-invalid', type(error).__name__)
            if checked_build_source(ctx, 'candidate') != (build['sourceSha256'], build['packagedDigestsSha256'],
                                                            provenance['headCommit']):
                fail(ctx, 'candidate', 'source-changed-during-build')
        if intent:
            from chat_static_release import asset_proven, plain
            proof = doc.get('browserVerify') or {}
            report = Path(proof.get('report') or '')
            if (proof.get('jarSha256') != build['sha256'] or proof.get('buildId') != build['buildId']
                    or not report.is_absolute() or not report.is_relative_to(ctx['cfg']['browser_dir'])
                    or not asset_proven(read_json(report), intent)):
                fail(ctx, 'candidate', 'static-overlay-candidate-browser-proof-missing')
            root = ctx['cfg']['root']
            release = root / 'run/g2-runtime/releases' / ('boot-' + build['sha256'][:20])
            build['manifestSha256'] = sha256_file(plain(root, release / 'manifest.json'))
            build['candidateBrowserReport'] = str(report)
            save_json(ctx['cfg']['cycle_dir'] / 'build.json', build)
        mark(ctx, 'candidate', 'PASS', evidence={'pid': doc.get('pid')})
        return
    if doc.get('reason') == 'another-runtime-operation-active':
        fail(ctx, 'candidate', 'operation-busy')
    fail(ctx, 'candidate', 'candidate-failed', doc.get('reason') or f'exit-{rc}')

def step_rollout(ctx):
    cfg = ctx['cfg']
    build = ctx['build']
    if cfg['target'] == 'main' and need(ctx, 'browser', 'chat_public_browser_verify.mjs'):
        return
    writer_check(ctx, 'rollout')
    intent = cfg.get('static_overlay')
    if intent:
        from chat_static_release import StaticReleaseError, read_style, read_intro
        try:
            read_style(cfg['root'], intent)
            if 'introSha256' in intent:
                read_intro(cfg['root'], intent)
        except StaticReleaseError as error:
            fail(ctx, 'rollout', str(error))
    elif ctx.get('audited_build'):
        if audited_candidate(ctx, 'rollout') != build:
            fail(ctx, 'rollout', 'audited-candidate-changed')
    elif cfg.get('promote_prepared'):
        if prepared_candidate(ctx, 'rollout') != build:
            fail(ctx, 'rollout', 'prepared-candidate-changed')
    elif checked_build_source(ctx, 'rollout') != (
            build['sourceSha256'], build['packagedDigestsSha256'], build['sourceProvenance']['headCommit']):
        fail(ctx, 'rollout', 'source-changed-during-build')
    if cfg.get('tickets') and (intent or ctx.get('audited_build')):
        from central_exec_coordinator import Store, reserve_rollout_tickets
        store = Store(cfg.get('store') or cfg['root'] / 'var/central-coord')
        if (set(matching_verify_tickets(ctx)) != set(cfg['tickets'])
                or not reserve_rollout_tickets(store, ctx['worker_id'], ctx['verify_tickets'])):
            fail(ctx, 'rollout', 'design-ticket-changed' if intent else 'audited-ticket-changed')
    preflight = ctx.get('main_preflight', {})
    if cfg['target'] == 'main' and (preflight.get('verdict') == 'free' or
                                  preflight.get('recoveryPending') or
                                  preflight.get('selectionMatches') is False):
        if cfg.get('expected_incumbent_sha256'):
            fail(ctx, 'rollout', 'pinned-incumbent-recovery-required')
        recovery, rc = manage(ctx, 'ensure')
        if rc or not (recovery.get('running') or recovery.get('recovered')):
            reason = recovery.get('reason') or 'recovery-pending'
            kind = ('manual-stop-active' if reason == 'manual-stop-active'
                    else 'operation-busy' if reason == 'another-runtime-operation-active'
                    else 'access-boundary' if 'access-boundary' in reason
                    else 'foreign-pid' if 'port-occupied-main' in reason or 'ownership' in reason
                    else 'runtime-recovery-pending' if recovery.get('waitingForShutdown')
                    else 'main-recovery-failed')
            fail(ctx, 'rollout', kind, reason)
    stamp = '--build-started-at' if cfg['target'] == 'main' else '--verified-at'
    flags = ('--browser-verify', '--require-graceful') if cfg['target'] == 'main' else ()
    if cfg['target'] == 'main' and cfg['with_chat_smoke']:
        flags += ('--with-chat-smoke',)
    if cfg.get('trace_live_model'):
        flags += ('--trace-live-model', cfg['trace_live_model'])
    if ctx.get('audited_build') or cfg.get('promote_prepared') or intent:
        flags += ('--require-exact-jar',)
    if intent:
        flags += ('--require-static-style', intent['path'] + '=' + intent['after'])
    if cfg.get('expected_incumbent_sha256'):
        flags += ('--expected-incumbent-sha256', cfg['expected_incumbent_sha256'])
    manifest_sha = build.get('manifestSha256') if intent else cfg.get('expected_manifest_sha256')
    if manifest_sha:
        flags += ('--expected-manifest-sha256', manifest_sha)
    doc, rc = manage(ctx, TARGETS[cfg['target']]['action'], '--boot-jar',
                     build['jar'], '--sha256', build['sha256'], stamp,
                     build['startedAt'], *flags)
    if rc == 0 and any(doc.get(k) for k in ('promoted', 'devStarted', 'unchanged')):
        ctx['rollout'] = doc
        mark(ctx, 'rollout', 'PASS', evidence={k: doc.get(k) for k in
             ('promoted', 'devStarted', 'unchanged', 'release', 'pid', 'health')
             if k in doc})
        return
    reason = str(doc.get('reason') or f'exit-{rc}')
    kind = 'manual-stop-active' if reason == 'manual-stop-active' else \
        'access-boundary' if 'access-boundary' in reason else \
        'graceful-shutdown-unavailable' if 'graceful-shutdown-unavailable' in reason else \
        'runtime-recovery-pending' if reason in ('graceful-shutdown-recovery-pending',
                                                'graceful-shutdown-still-draining') else \
        'foreign-pid' if any(t in reason for t in
        ('ownership', 'foreign', 'listener')) else \
        'operation-busy' if 'another-runtime-operation-active' in reason \
        else 'rollout-failed'
    fail(ctx, 'rollout', kind, reason)

def step_health(ctx):
    cfg = ctx['cfg']
    base = f"http://127.0.0.1:{TARGETS[cfg['target']]['mgmt']}/actuator"
    code, body = ctx['http'](base + '/health', 10)
    if code in (401, 403, 429):
        fail(ctx, 'health', 'access-boundary', f'http-{code}')
    status = json_body(body).get('status')
    if code != 200 or status != 'UP':
        mark(ctx, 'health', 'FAIL', 'health-degraded',
             {'http': code, 'status': status})
        return
    info_code, info_body = ctx['http'](base + '/info', 10)
    info = json_body(info_body)
    build_id = ((info.get('awx') or {}).get('buildId')
                or (((info.get('build') or {}).get('awx') or {})
                    .get('build') or {}).get('id')
                or (info.get('build') or {}).get('buildId')
                or info.get('buildId'))
    ctx['health_build_id'] = build_id
    evidence = {'http': code, 'status': status, 'infoHttp': info_code,
                'buildId': build_id}
    if 'manage.py' not in ctx['missing']:
        doc, _ = manage(ctx, 'status', timeout=60)
        live = doc.get(cfg['target']) or {}
        evidence['runtime'] = {k: live.get(k) for k in
                               ('pid', 'alive', 'release', 'ready') if k in live}
    mark(ctx, 'health', 'PASS', evidence=evidence)

def step_browser(ctx):
    cfg = ctx['cfg']
    if need(ctx, 'browser', 'chat_public_browser_verify.mjs'):
        ctx['mutations_blocked'] = None
        return
    out = cfg['browser_dir'] / (cfg['cycle_id'] + '.json')
    argv = ['node', str(cfg['root'] / 'scripts/chat_public_browser_verify.mjs'),
            '--url', TARGETS[cfg['target']]['url'], '--out', str(out),
            '--screenshot']
    expected_bid = None
    if (ctx.get('build') or {}).get('jar'):
        jar = Path(ctx['build']['jar'])
        if jar.is_relative_to(cycle_build_root(cfg['root'], DESKTOP_BUILD_BASE)):
            # Browser inputs stay workspace-local. The manager has already staged this exact jar.
            from chat_static_release import plain
            sha = ctx['build']['sha256']
            jar = cfg['root'] / 'run/g2-runtime/releases' / ('boot-' + sha[:20]) / 'app.jar'
            if sha256_file(plain(cfg['root'], jar)) != sha:
                fail(ctx, 'browser', 'staged-archive-mismatch')
        argv += ['--boot-jar', str(jar)]
        expected_bid = (
            ((ctx['build'].get('sourceProvenance') or {}).get('archiveBuildId'))
            or ctx['build'].get('buildId')
            or ctx.get('health_build_id')
        )
        if expected_bid:
            argv += ['--expected-build-id', str(expected_bid)]
    if cfg.get('with_chat_smoke'):
        argv.append('--with-chat-smoke')
    if cfg.get('browser_user_data_dir'):
        argv += ['--user-data-dir', str(cfg['browser_user_data_dir'])]
    if cfg.get('browser_channel'):
        argv += ['--browser-channel', str(cfg['browser_channel'])]
    if cfg.get('require_operator_auth'):
        argv.append('--require-operator-auth')
    res = ctx['run'](argv, 300, cfg['root'])
    doc = json_body(res['stdout'])
    ctx['browser'] = doc
    report_doc = read_json(out) if out.is_file() else {}
    fresh_blk = report_doc.get('freshness') if isinstance(report_doc, dict) else None
    hb_blk = report_doc.get('heartbeat') if isinstance(report_doc, dict) else None
    if isinstance(fresh_blk, dict) and fresh_blk.get('fresh') is False:
        fail(ctx, 'browser', 'browser-stale-assets', {'exit': res['exit'], 'freshness': fresh_blk})
    if isinstance(hb_blk, dict) and hb_blk.get('match') is False:
        fail(ctx, 'browser', 'browser-heartbeat-mismatch', {'exit': res['exit'], 'heartbeat': hb_blk})
    if res['exit'] == 0 and doc.get('verdict') == 'PASS':
        if expected_bid:
            release = hb_blk.get('runtimeRelease') if isinstance(hb_blk, dict) else None
            if (not isinstance(release, dict) or hb_blk.get('match') is not True
                    or release.get('buildId') != str(expected_bid)):
                fail(ctx, 'browser', 'browser-heartbeat-unverified', {'exit': res['exit']})
        mark(ctx, 'browser', 'PASS', evidence={'report': doc.get('out')})
        return
    nav = (read_json(out).get('navigation') or {}).get('httpStatus')
    kind = 'public-unreachable' if cfg['target'] == 'main' \
        and (nav is None or nav >= 500) else 'browser-failed'
    fail(ctx, 'browser', kind,
         {'exit': res['exit'], 'nav': nav, 'verdict': doc.get('verdict')})

def served_release(ctx):
    """Release name the target is observed serving: the health step's live
    manage-status release ('boot-<sha-prefix>' or 'mutable-dev'), else the
    release the rollout doc reported."""
    for step in ctx['steps']:
        if step['name'] != 'health':
            continue
        evidence = step.get('evidence')
        runtime = evidence.get('runtime') if isinstance(evidence, dict) \
            else None
        if runtime and runtime.get('release'):
            return runtime['release']
    return (ctx.get('rollout') or {}).get('release')

def _tail_redacted(path, lines=40):
    try:
        rows = Path(path).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []
    return [_SECRET_RE.sub(r'\1<redacted>', line)[:300] for line in rows[-lines:]]


def collect_failure_bundle(ctx):
    cfg = ctx['cfg']
    bundle = {'schema': 'awx.chat-failure-bundle.v1', 'cycleId': cfg['cycle_id'],
              'target': cfg['target'], 'classification': ctx['classification'],
              'failedSteps': [s for s in ctx['steps'] if s.get('status') == 'FAIL']}
    tx = cfg['root'] / 'run/g2-runtime/transaction.json'
    if tx.is_file():
        bundle['transaction'] = read_json(tx)
    glog = cfg['cycle_dir'] / 'gradle.log'
    if glog.is_file():
        bundle['gradleLogTail'] = _tail_redacted(glog)
    runs_dir = cfg['root'] / 'run/g2-runtime/runs'
    if runs_dir.is_dir():
        recent = sorted(runs_dir.glob(cfg['target'] + '-*'),
                        key=lambda p: p.stat().st_mtime, reverse=True)
        for cand_prefix in ('candidate-*', cfg['target'] + '-*'):
            hit = sorted(runs_dir.glob(cand_prefix),
                         key=lambda p: p.stat().st_mtime, reverse=True)
            if hit:
                rdir = hit[0]
                bundle.setdefault('runtimeLogTails', {})[rdir.name] = {
                    fn: _tail_redacted(rdir / fn)
                    for fn in ('stdout.log', 'stderr.log', 'launcher.log')
                    if (rdir / fn).is_file()}
        _ = recent
    out = cfg['cycle_dir'] / 'failure-bundle.json'
    save_json(out, bundle)
    return str(out)


def finalize(ctx):
    cfg = ctx['cfg']
    steps = ctx['steps']
    ctx['verdict'] = 'FAIL' if any(s['status'] == 'FAIL' for s in steps) else \
        'PARTIAL' if ctx.get('delegated') or \
        any(s['status'] == 'NOT_RUN' for s in steps) else 'PASS'
    if ctx['classification'] is None:
        ctx['classification'] = 'delegated' if ctx.get('delegated') else 'ok'
    ctx['receipt'] = {
        'schema': SCHEMA, 'cycleId': cfg['cycle_id'], 'target': cfg['target'],
        'expectedPackagedSha': cfg.get('expected_packaged_sha'),
        'staticOverlay': cfg.get('static_overlay'),
        'role': ctx.get('role'), 'mode': 'verify-only' if cfg['verify_only'] else
        'prepare-only' if cfg.get('prepare_only') else 'full', 'verdict': ctx['verdict'],
        'classification': ctx['classification'],
        'delegatedTicket': ctx.get('delegated'), 'steps': steps,
        'build': ctx.get('build'), 'rollout': ctx.get('rollout'),
        'browser': ctx.get('browser'), 'authority': ctx.get('authority'),
        'verifyQueueResolved': ctx.get('verify_queue_resolved'),
        'startedAt': ctx['startedAt'],
        'finishedAt': datetime.now(timezone.utc).isoformat(),
        'receiptPath': str(cfg['cycle_dir'] / 'receipt.json')}
    if ctx.get('prepared_candidate') and ctx['verdict'] == 'PASS':
        ctx['receipt']['preparedCandidate'] = ctx['prepared_candidate']
    if ctx['verdict'] == 'FAIL':
        with contextlib.suppress(OSError):
            ctx['receipt']['failureBundlePath'] = collect_failure_bundle(ctx)
    browser = ctx.get('browser') or {}
    rollout = ctx.get('rollout') or {}
    served_sha = browser.get('jarSha256')
    gap = public_release_gap((ctx.get('build') or {}).get('sha256'), served_sha) \
        if browser.get('verdict') == 'PASS' else 'NOT_OBSERVED'
    if gap == 'PUBLIC_STALE' and rollout.get('artifactMatch') == 'equivalent-content':
        gap = 'CONTENT_MATCH'
    if gap != 'NOT_OBSERVED':
        ctx['receipt']['publicReleaseGap'] = gap
    save_json(cfg['cycle_dir'] / 'receipt.json', ctx['receipt'])

def run_cycle(cfg, runner=None, http=None, env=None):
    ctx = {'cfg': cfg, 'run': runner or run_proc, 'http': http or http_get,
           'env': os.environ if env is None else env, 'steps': [],
           'classification': None, 'verdict': 'FAIL', 'build': None,
           'authority': None, 'delegated': None,
           'startedAt': datetime.now(timezone.utc).isoformat()}
    handlers = (step_port_inspect, step_build, step_candidate, step_rollout)
    try:
        step_preflight(ctx)
        if cfg['verify_only']:
            skip_steps(ctx, ('authority', 'writer-check') + GATED, 'verify-only')
        else:
            step_authority(ctx)
            if ctx.get('delegated'):
                skip_steps(ctx, ('writer-check',) + GATED,
                           'delegated-to-coordinator')
            else:
                step_writer_check(ctx)
                with freeze_rollout_sources(ctx):
                    if not (cfg.get('prepare_only') or cfg.get('promote_prepared')):
                        ctx['verify_pending'] = matching_verify_tickets(ctx)
                    if cfg['target'] == 'main' and cfg.get('tickets') and not set(cfg['tickets']) <= set(ctx['verify_pending']):
                        fail(ctx, 'verify-queue', 'requested-tickets-unmatched')
                    for name, func in zip(GATED, handlers):
                        if cfg.get('prepare_only') and name == 'rollout':
                            mark(ctx, name, 'SKIPPED', 'prepare-only')
                        elif ctx.get('mutations_blocked'):
                            mark(ctx, name, 'SKIPPED', ctx['mutations_blocked'])
                        else:
                            func(ctx)
        if cfg.get('prepare_only'):
            skip_steps(ctx, ('health', 'browser'), 'prepare-only-use-candidate-browser')
            if not ctx.get('prepared_candidate'):
                fail(ctx, 'candidate-receipt', 'prepared-candidate-proof-missing')
        elif ctx.get('delegated'):
            skip_steps(ctx, ('health', 'browser'), 'delegated-to-coordinator')
        elif cfg['target'] == 'main' and ctx.get('rollout'):
            proof = ctx['rollout'].get('browserVerify') or {}
            if (proof.get('verdict') != 'PASS' or not SELECTOR_RE.fullmatch(
                    (proof.get('buildId') or '').replace('-', '_'))
                    or not re.fullmatch(r'[0-9a-f]{64}', proof.get('jarSha256') or '')):
                fail(ctx, 'browser', 'transaction-public-proof-missing')
            ctx['browser'] = proof
            if proof['jarSha256'] != ctx['build']['sha256'] and (ctx.get('audited_build') or cfg.get('static_overlay')
                    or cfg.get('promote_prepared')
                    or ctx['rollout'].get('artifactMatch') != 'equivalent-content'):
                fail(ctx, 'browser', 'transaction-public-jar-mismatch')
            if cfg.get('promote_prepared') and proof['buildId'] != ctx['build']['sourceProvenance']['archiveBuildId']:
                fail(ctx, 'browser', 'transaction-public-build-id-mismatch')
            if scope := ctx.get('js_scope'):
                from chat_scoped_js import browser_ok
                if not browser_ok(read_json(Path(proof['report'])), scope['assets']):
                    fail(ctx, 'browser', 'scoped-js-public-browser-proof-missing')
            if ctx.get('audited_build') and proof['buildId'] != ctx['build']['buildId']:
                fail(ctx, 'browser', 'transaction-public-build-id-mismatch')
            if intent := cfg.get('static_overlay'):
                from chat_static_release import asset_proven
                if (proof['buildId'] != ctx['build']['buildId']
                        or not asset_proven(read_json(Path(proof.get('report') or '')), intent)):
                    fail(ctx, 'browser', 'static-overlay-public-browser-proof-missing')
            mark(ctx, 'health', 'PASS', evidence={'runtime': ctx['rollout']})
            mark(ctx, 'browser', 'PASS', evidence={'report': proof.get('report')})
        else:
            step_health(ctx)
            step_browser(ctx)
        if ctx.get('audited_build') and cfg.get('tickets') and not ctx.get('rollout'):
            fail(ctx, 'verify-queue', 'audited-ticket-rollout-missing')
        if ctx.get('verify_pending') and not any(s['status'] in ('FAIL', 'NOT_RUN') for s in ctx['steps']):
            tickets = [arg for ticket in ctx['verify_pending'] for arg in ('--ticket', ticket)]
            rdoc, rc = coord(ctx, 'resolve-verify', '--role', 'coordinator', '--worker',
                            ctx['worker_id'], '--cycle-id', cfg['cycle_id'], *tickets)
            ctx['verify_queue_resolved'] = rdoc if rc == 0 else {'exit': rc}
            if rc != 0:
                fail(ctx, 'verify-queue', 'queue-resolution-failed')
            if cfg.get('tickets') and (
                    rdoc.get('verdict') != 'verified' or not isinstance(rdoc.get('resolvedIds'), list)
                    or not set(cfg['tickets']) <= set(rdoc['resolvedIds'])):
                fail(ctx, 'verify-queue', 'requested-tickets-unresolved')
    except CycleAbort:
        ctx['verdict'] = 'FAIL'
    except (KeyboardInterrupt, SystemExit):
        ctx['classification'] = 'cycle-interrupted'
        mark(ctx, 'cycle', 'FAIL', 'cycle-interrupted')
        raise
    except (OSError, ValueError, RuntimeError, ET.ParseError) as error:
        mark(ctx, 'cycle', 'FAIL', 'cycle-evidence-unavailable', type(error).__name__)
    finally:
        with contextlib.suppress(Exception):
            release_authority(ctx)
        finalize(ctx)
    return ctx['receipt']

def build_config(args):
    root = Path(args.root).resolve() if args.root else ROOT
    cfg = {'root': root, 'state_dir': root / 'var/chat-vibe-refresh',
           'browser_dir': root / 'var/chat-browser-verify',
           'build_root': root / 'build'}
    for key in ('target', 'verify_only', 'dry_run', 'skip_unchanged', 'role',
                'store', 'project_cache_dir', 'gradle_timeout', 'with_chat_smoke', 'trace_live_model',
                'browser_user_data_dir', 'browser_channel', 'require_operator_auth',
                'prepare_only', 'promote_prepared', 'scoped_chat_js', 'design_ticket'):
        cfg[key] = getattr(args, key)
    cfg['tests'] = tuple(args.test or ())
    cfg['expected_packaged_sha'] = args.expected_packaged_sha
    cfg['tickets'] = args.ticket
    cfg['audited_candidate'] = args.audited_candidate
    cfg['expected_jar_sha256'] = args.expected_jar_sha256
    cfg['expected_incumbent_sha256'] = args.expected_incumbent_sha256
    cfg['expected_manifest_sha256'] = args.expected_manifest_sha256
    cfg['selectors'] = tuple(dict.fromkeys((*GATE_TESTS, *cfg['tests'])))
    cfg['cycle_id'] = args.cycle_id or 'cycle-{}-{}'.format(
        datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S'),
        uuid.uuid4().hex[:6])
    for key in ('state_dir', 'browser_dir'):
        if getattr(args, key):
            cfg[key] = Path(getattr(args, key))
    external = args.build_root or os.environ.get('AWX_BUILD_ROOT_DIR', '').strip()
    # Use the migrated desktop layout only for the installed checkout and cache.
    if (not external and os.name == 'nt' and root == ROOT and root.drive.lower() == 'c:'
            and Path(os.environ.get('GRADLE_USER_HOME', '')) == Path('D:/gradle-cache')):
        external = DESKTOP_BUILD_BASE
    if external:
        base = (root / external).resolve()
        if re.search(r'[&|<>^%!"\r\n]', str(base)):
            raise ValueError('invalid-build-root')
        cfg['build_root'] = cycle_build_root(root, base)
        cfg['external_build'] = True
        cache = cfg['project_cache_dir']
        # Relocate the per-dispatch cache allocated by scoped_reload_router.
        if not cache or Path(cache).parent == root / 'var/chat-vibe-refresh/project-caches':
            name = Path(cache).name if cache else cfg['cycle_id']
            cfg['project_cache_dir'] = cfg['build_root'] / 'project-caches' / name
    cfg['cycle_dir'] = cfg['state_dir'] / 'cycles' / cfg['cycle_id']
    return cfg

def plan(cfg, env=None):
    target = TARGETS[cfg['target']]
    role = detect_role(os.environ if env is None else env, cfg.get('role'))
    rejection = ('invalid-test-selector' if invalid_test_selectors(cfg['tests'])
                 else candidate_role_rejection(cfg, role))
    authority = not rejection and not cfg['verify_only']
    delegated = authority and role == 'worker'
    mutating = authority and not delegated
    steps = [{'name': n, 'run': mutating} for n in ('writer-check',) + GATED]
    by_name = {step['name']: step for step in steps}
    if cfg['target'] == 'main':
        by_name['port-inspect'].update(tool='run/g2-runtime/manage.py', action='main-preflight',
                                       ports=list(range(target['web'], target['web'] + 3)))
    else:
        by_name['port-inspect'].update(tool='safe_service_port_ctl.py', port=target['web'])
    if cfg.get('design_ticket'):
        by_name['build'].update(tool='chat_static_release.py', designTicket=cfg['design_ticket'],
                                expectedIncumbentSha256=cfg['expected_incumbent_sha256'])
    elif cfg.get('promote_prepared'):
        by_name['build'].update(preparedCandidate=cfg['promote_prepared'], expectedJarSha256=cfg['expected_jar_sha256'])
    elif cfg.get('scoped_chat_js'):
        by_name['build'].update(tool='chat_scoped_js.py', intentSha256=cfg['scoped_chat_js'])
    elif cfg['audited_candidate']:
        by_name['build'].update(auditedCandidate=cfg['audited_candidate'], expectedJarSha256=cfg['expected_jar_sha256'])
    else:
        by_name['build'].update(command=gradlew_argv(cfg) if mutating else None, tool='gradlew.bat')
    by_name['candidate'].update(tool='run/g2-runtime/manage.py')
    rollout = mutating and not cfg.get('prepare_only')
    by_name['rollout'].update(tool='run/g2-runtime/manage.py', run=rollout,
                              action=target['action'] if rollout else None)
    authority_action = 'enqueue-verify' if delegated else ('acquire-port-auth' if mutating else None)
    steps.insert(0, {'name': 'authority', 'run': authority,
                     'action': authority_action,
                     'tool': 'central_exec_coordinator.py'})
    preflight = {'name': 'preflight'}
    if rejection:
        preflight['reason'] = rejection
    steps.insert(0, preflight)
    verify = not rejection and not delegated and not cfg.get('prepare_only')
    steps += [{'name': 'health', 'run': verify,
               'url': f"http://127.0.0.1:{target['mgmt']}/actuator/health"},
              {'name': 'browser', 'run': verify, 'url': target['url'],
               'tool': 'chat_public_browser_verify.mjs'},
              {'name': 'receipt',
               'path': str(cfg['cycle_dir'] / 'receipt.json')}]
    return {'schema': SCHEMA, 'dryRun': True, 'cycleId': cfg['cycle_id'],
            'target': cfg['target'], 'verifyOnly': cfg['verify_only'], 'role': role,
            'prepareOnly': cfg.get('prepare_only', False),
            'selectors': [] if cfg.get('design_ticket') else list(cfg['selectors']),
            'skipBuildIfUnchanged': cfg['skip_unchanged'],
            'helpersPresent': {n: (cfg['root'] / 'scripts' / n).is_file()
                               for n in HELPERS},
            'steps': steps}

def build_parser():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--target', choices=sorted(TARGETS), required=True)
    p.add_argument('--test', action='append',
                   help='extra exact test class or class.method selector (repeatable)')
    p.add_argument('--role', choices=('worker', 'coordinator'), default=None)
    p.add_argument('--verify-only', action='store_true',
                   help='skip build/restart; run health + browser verify')
    p.add_argument('--dry-run', action='store_true',
                   help='print the plan JSON without executing anything')
    p.add_argument('--skip-build-if-unchanged', dest='skip_unchanged',
                   action='store_true',
                   help='reuse a prior verified build whose jar still matches')
    p.add_argument('--with-chat-smoke', action='store_true',
                   help='also send a synthetic composer prompt in browser verify')
    p.add_argument('--browser-user-data-dir',
                   help='reuse this repository-var browser profile in browser verify')
    p.add_argument('--browser-channel', choices=('chrome', 'msedge'),
                   help='use this installed browser channel in browser verify')
    p.add_argument('--require-operator-auth', action='store_true',
                   help='require browser verify to prove an operator-authenticated session')
    p.add_argument('--trace-live-model',
                   help='gate main promotion on three real replies and stored traces using an approved OAuth model')
    p.add_argument('--audited-candidate', help='promote an existing locally audited candidate by handoff task ID')
    p.add_argument('--prepare-only', action='store_true', help='build and browser-verify without changing main')
    p.add_argument('--scoped-chat-js', metavar='INTENT_SHA256',
                   help='prepare two tested JS assets on the verified main JAR')
    p.add_argument('--promote-prepared', metavar='CYCLE_ID', help='promote an approved prepare-only cycle without rebuilding')
    p.add_argument('--expected-jar-sha256', help='pin the immutable staged archive')
    p.add_argument('--expected-incumbent-sha256', help='pin the selected main archive')
    p.add_argument('--expected-manifest-sha256', help='pin the staged launch manifest')
    p.add_argument('--expected-packaged-sha', help=argparse.SUPPRESS)
    p.add_argument('--ticket', action='append', help=argparse.SUPPRESS)
    p.add_argument('--design-ticket', help='one completed stylesheet ticket with optional RAG walkthrough copy')
    for name, extra in (('cycle-id', {}), ('store', {}), ('root', {}),
                        ('state-dir', {}), ('browser-dir', {}),
                        ('build-root', {}), ('project-cache-dir', {}),
                        ('gradle-timeout', {'type': int, 'default': 3600})):
        p.add_argument('--' + name, help=argparse.SUPPRESS, **extra)
    return p

def _stdio_fix():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if callable(reconfigure):
            try:
                reconfigure(encoding='utf-8', errors='replace')
            except (OSError, ValueError):
                pass

def validated_args(parser, argv):
    args = parser.parse_args(argv)
    cfg = vars(args)
    model = cfg['trace_live_model']
    if model and (cfg['target'] != 'main' or cfg['verify_only'] or cfg['with_chat_smoke']
                  or not re.fullmatch(r'chatgpt-oauth:[A-Za-z0-9._-]{1,96}', model)):
        parser.error('--trace-live-model requires a main promotion and an OAuth model')
    prepared = cfg['promote_prepared']
    if cfg['design_ticket'] is not None:
        from central_exec_coordinator import ID_RE
        if (not ID_RE.fullmatch(cfg['design_ticket']) or cfg['target'] != 'main' or cfg['role'] != 'coordinator'
                or not re.fullmatch(r'[0-9a-f]{64}', cfg['expected_incumbent_sha256'] or '')
                or any(cfg[k] is not None for k in ('test', 'ticket', 'root', 'store', 'state_dir', 'browser_dir',
                       'build_root', 'project_cache_dir', 'expected_packaged_sha', 'audited_candidate', 'cycle_id',
                       'expected_jar_sha256', 'expected_manifest_sha256', 'scoped_chat_js', 'promote_prepared',
                       'browser_user_data_dir', 'browser_channel'))
                or cfg['verify_only'] or cfg['skip_unchanged'] or cfg['prepare_only'] or cfg['require_operator_auth']):
            parser.error('--design-ticket requires native main coordinator, pinned incumbent and exclusive scope')
        return args
    if cfg['scoped_chat_js'] is not None and (
            not re.fullmatch(r'[0-9a-f]{64}', cfg['scoped_chat_js']) or not cfg['prepare_only']
            or cfg['test'] or cfg['skip_unchanged'] or cfg['expected_packaged_sha']
            or any(cfg[k] for k in ('root', 'state_dir', 'browser_dir', 'build_root', 'store'))):
        parser.error('--scoped-chat-js requires a pinned native prepare-only cycle')
    if cfg['prepare_only'] and (cfg['target'] != 'main' or cfg['verify_only'] or cfg['ticket']
            or cfg['audited_candidate'] or prepared or model or cfg['with_chat_smoke']
            or cfg['browser_user_data_dir'] or cfg['require_operator_auth'] or cfg['browser_channel']):
        parser.error('--prepare-only requires an isolated main candidate without rollout or session options')
    if prepared and (cfg['audited_candidate'] or not cfg['expected_incumbent_sha256']
                     or not cfg['expected_manifest_sha256'] or cfg['require_operator_auth']
                     or cfg['browser_user_data_dir'] or cfg['browser_channel']):
        parser.error('--promote-prepared requires all three hashes and the managed public browser')
    candidate = cfg['audited_candidate'] or prepared
    expected = cfg['expected_jar_sha256']
    if candidate and cfg['ticket']:
        from central_exec_coordinator import ID_RE
        if (prepared or cfg['role'] != 'coordinator' or not cfg['expected_incumbent_sha256']
                or len(cfg['ticket']) != 1 or not ID_RE.fullmatch(cfg['ticket'][0])):
            parser.error('one completed Java ticket requires a pinned audited coordinator promotion')
    if (bool(candidate) != bool(expected) or (candidate and (
            cfg['target'] != 'main' or cfg['verify_only'] or cfg['expected_packaged_sha']
            or cfg['test'] or cfg['skip_unchanged'] or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', candidate)
            or not re.fullmatch(r'[0-9a-f]{64}', expected)))):
        parser.error('candidate promotion requires a pinned main candidate without build options')
    for pin in ('expected_incumbent_sha256', 'expected_manifest_sha256'):
        if cfg[pin] and (not candidate or not re.fullmatch(r'[0-9a-f]{64}', cfg[pin])):
            parser.error('--' + pin.replace('_', '-') + ' requires a pinned candidate')
    if cfg['prepare_only'] and cfg['cycle_id'] and not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', cfg['cycle_id']):
        parser.error('--prepare-only requires a valid cycle ID')
    return args


def main(argv=None, runner=None, http=None, env=None):
    _stdio_fix()
    cfg = build_config(validated_args(build_parser(), argv))
    if cfg['dry_run']:
        print(json.dumps(plan(cfg, env=env), ensure_ascii=True, indent=2))
        return 0
    receipt = run_cycle(cfg, runner=runner, http=http, env=env)
    queue = receipt.get('verifyQueueResolved') or {}
    summary = {'verdict': receipt['verdict'], 'classification': receipt['classification'],
               'receipt': receipt['receiptPath'],
               'verifiedTicketIds': queue.get('resolvedIds', []) if queue.get('verdict') == 'verified' else []}
    if cfg.get('prepare_only'):
        summary.update(mode=receipt['mode'], rollout=receipt['rollout'],
                       preparedCandidate=receipt.get('preparedCandidate'))
    print(json.dumps(summary, ensure_ascii=True))
    return 0 if receipt['verdict'] == 'PASS' else 3

if __name__ == '__main__':
    sys.exit(main())
