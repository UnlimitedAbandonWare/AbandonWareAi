#!/usr/bin/env python3
"""Read-only RAG runtime/source coordination proof plus serialized restart requests.

Subcommands never start, stop, kill, or restart the RAG runtime.  Mutating
operations are limited to var/shared-vision/restart-queue.json and are serialized
with the central_exec_coordinator store mutex.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

SCHEMA = 'awx.rag-server-coord.v1'
QUEUE_SCHEMA = 'awx.rag-restart-queue.v1'
HEALTHY = 'HEALTHY_SOURCE_MATCHED'
STALE = 'STALE_BUILD_DRIFT'
COLLISION = 'CONCURRENT_MUTATION_COLLISION'
UNHEALTHY = 'RUNTIME_UNHEALTHY_SOURCE_DEFECT'
EXIT_DEFER_ACTIVE_AGENT = 7
EXIT_ERROR = 6
HTTP_LIMIT = 128 * 1024

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, OSError, ValueError):
        pass


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return {}


def rel_or_abs(root, path):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, ValueError):
        return str(path)


def load_coord():
    try:
        import central_exec_coordinator as coord
        return coord
    except Exception:
        return None


def load_source_fingerprints():
    try:
        from chat_patch_verify_cycle import source_fingerprints
        return source_fingerprints
    except Exception:
        return None


def rag_domains():
    try:
        import chat_patch_verify_cycle as cycle
        values = list(cycle.SOURCE_TREES) + list(cycle.BUILD_INPUT_FILES) + list(cycle.AUDITED_DEPLOY_PATHS)
    except Exception:
        values = ['main/java', 'main/resources', 'run/g2-runtime',
                  'scripts/chat_patch_verify_cycle.py', 'scripts/vibe_chat_autorefresh.py',
                  'scripts/vibe_chat_refresh.py', 'scripts/safe_service_port_ctl.py']
    values += [
        'scripts/start_rag_stack.ps1', 'scripts/stop_rag_stack.ps1',
        'scripts/rag_server_coord.py', 'scripts/chat_ui_vibe_listener.ps1',
        'scripts/chat_ui_vibe_lifecycle.ps1', 'var/chat-vibe-refresh',
        'var/rag-launcher', 'var/shared-vision/restart-queue.json',
    ]
    return tuple(sorted({str(v).replace('\\', '/').lower() for v in values}))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_request(method, url, body=None, timeout=3):
    data = None
    headers = {'Cache-Control': 'no-cache'}
    if body is not None:
        data = body.encode('utf-8')
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
    status = 0
    content_type = ''
    content = ''
    error = ''
    try:
        with opener.open(request, timeout=timeout) as response:
            status = int(response.status)
            content_type = str(response.headers.get('Content-Type') or '')
            content = response.read(HTTP_LIMIT + 1).decode('utf-8', 'replace')
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        content_type = str(exc.headers.get('Content-Type') or '') if exc.headers else ''
        try:
            content = exc.read(HTTP_LIMIT + 1).decode('utf-8', 'replace')
        except OSError:
            content = ''
    except (OSError, ValueError, urllib.error.URLError) as exc:
        error = type(exc).__name__
    truncated = len(content.encode('utf-8', 'replace')) > HTTP_LIMIT
    return {'url': url, 'status': status, 'contentType': content_type,
            'body': content[:2048], 'truncated': truncated, 'error': error}


def parse_json_body(text):
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def load_manager(root):
    path = Path(root) / 'run' / 'g2-runtime' / 'manage.py'
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location('awx_g2_runtime_manage', str(path))
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def runtime_status(root):
    root = Path(root)
    base = root / 'run' / 'g2-runtime'
    result = {'base': str(base), 'roles': {}, 'managerAvailable': False, 'errors': []}
    manager = None
    try:
        manager = load_manager(root)
        result['managerAvailable'] = manager is not None
    except Exception as exc:
        result['errors'].append('manager-import:' + type(exc).__name__)
    for role in ('main', 'dev', 'candidate'):
        path = base / (role + '.json')
        if not path.is_file():
            continue
        row = read_json(path)
        pid = row.get('pid')
        alive = False
        probe_error = ''
        if manager is not None and isinstance(pid, int) and pid > 0:
            try:
                alive = bool(manager.same(manager.process(pid), row))
            except Exception as exc:
                probe_error = type(exc).__name__
        stored_ready = bool(row.get('ready', False))
        release = str(row.get('release') or '')
        result['roles'][role] = {
            'pid': pid, 'port': row.get('port'), 'alive': alive,
            'storedReady': stored_ready, 'ready': bool(alive and stored_ready),
            'release': PureWindowsPath(release).name if release else 'mutable-dev',
            'rootVisible': row.get('rootVisible'), 'mainClassVisible': row.get('mainClassVisible'),
            'probeError': probe_error,
        }
    current_path = base / 'current.json'
    result['current'] = {'path': str(current_path), 'exists': current_path.is_file()}
    if current_path.is_file():
        current = read_json(current_path)
        release = str(current.get('release') or '')
        result['current'].update({
            'release': release,
            'releaseName': PureWindowsPath(release).name if release else '',
            'id': current.get('id'), 'pid': current.get('pid'),
            'promoted': current.get('promoted'), 'inputKind': current.get('inputKind'),
        })
    return result


def iso_value(text):
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0.0


def latest_build(root):
    cycles = Path(root) / 'var' / 'chat-vibe-refresh' / 'cycles'
    rows = []
    try:
        candidates = [p for p in cycles.glob('*/build.json') if p.is_file()]
    except OSError:
        candidates = []
    for path in candidates:
        doc = read_json(path)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        rows.append((iso_value(doc.get('verifiedAt') or doc.get('startedAt')), mtime, str(path), path, doc))
    if not rows:
        return {'exists': False, 'path': '', 'error': 'latest-build-missing'}
    rows.sort(key=lambda row: (row[0], row[1], row[2]))
    _, _, _, path, doc = rows[-1]
    provenance = doc.get('sourceProvenance') if isinstance(doc.get('sourceProvenance'), dict) else {}
    return {
        'exists': True, 'path': str(path), 'buildId': doc.get('buildId'),
        'target': doc.get('target'), 'jar': doc.get('jar'), 'sha256': doc.get('sha256'),
        'sourceSha256': doc.get('sourceSha256'),
        'packagedDigestsSha256': doc.get('packagedDigestsSha256'),
        'archiveBuildId': provenance.get('archiveBuildId'),
        'archiveCommit': provenance.get('archiveCommit'),
        'headCommit': provenance.get('headCommit'),
        'startedAt': doc.get('startedAt'), 'verifiedAt': doc.get('verifiedAt'),
    }


def live_source_fingerprints(root):
    func = load_source_fingerprints()
    if func is None:
        return {'available': False, 'error': 'source-fingerprint-helper-unavailable'}
    try:
        source_sha, packaged_sha = func(root)
    except Exception as exc:
        return {'available': False, 'error': 'source-fingerprint:' + type(exc).__name__}
    return {'available': bool(source_sha and packaged_sha),
            'sourceSha256': source_sha, 'packagedDigestsSha256': packaged_sha,
            'error': '' if source_sha and packaged_sha else 'source-fingerprint-empty'}


def info_identity(doc):
    if not isinstance(doc, dict):
        return {'buildId': '', 'nestedBuildId': '', 'gitCommitId': '', 'buildHost': ''}
    awx = doc.get('awx') if isinstance(doc.get('awx'), dict) else {}
    build = doc.get('build') if isinstance(doc.get('build'), dict) else {}
    build_awx = build.get('awx') if isinstance(build.get('awx'), dict) else {}
    nested_build = build_awx.get('build') if isinstance(build_awx.get('build'), dict) else {}
    git = doc.get('git') if isinstance(doc.get('git'), dict) else {}
    commit = git.get('commit') if isinstance(git.get('commit'), dict) else {}
    commit_id = commit.get('id')
    if isinstance(commit_id, dict):
        git_commit = str(commit_id.get('full') or commit_id.get('abbrev') or '')
    else:
        git_commit = str(commit_id or '')
    return {
        'buildId': str(awx.get('buildId') or doc.get('awx.build.id') or ''),
        'nestedBuildId': str(nested_build.get('id') or ''),
        'gitCommitId': git_commit,
        'buildHost': str(awx.get('buildHost') or ''),
    }


def sha_prefix(release_name):
    name = str(release_name or '')
    if name.startswith('boot-'):
        value = name[5:]
        if re.fullmatch(r'[0-9a-f]{7,64}', value):
            return value
    return ''


def verify_source_match(root):
    root = Path(root)
    health = http_request('GET', 'http://127.0.0.1:18181/actuator/health')
    health_doc = parse_json_body(health['body'])
    health_ok = (health['status'] == 200 and isinstance(health_doc, dict)
                 and health_doc.get('status') == 'UP')

    info = http_request('GET', 'http://127.0.0.1:18181/actuator/info')
    info_doc = parse_json_body(info['body'])
    identity = info_identity(info_doc)
    info_ok = (info['status'] == 200 and bool(identity['buildId'] or identity['nestedBuildId'])
               and bool(identity['gitCommitId']))

    chat = http_request('GET', 'http://127.0.0.1:18180/chat')
    chat_ok = chat['status'] == 200

    validation = http_request('POST', 'http://127.0.0.1:18180/api/chat/sync', '{"message":""}')
    validation_json = 'application/json' in validation['contentType'].lower()
    validation_ok = validation['status'] == 400 and validation_json

    current_path = root / 'run' / 'g2-runtime' / 'current.json'
    current = read_json(current_path)
    release = str(current.get('release') or '')
    release_name = PureWindowsPath(release).name if release else ''
    release_prefix = sha_prefix(release_name)

    latest = latest_build(root)
    live = live_source_fingerprints(root)

    latest_sha = str(latest.get('sha256') or '')
    latest_pkg = str(latest.get('packagedDigestsSha256') or '')
    live_pkg = str(live.get('packagedDigestsSha256') or '')
    packaged_match = bool(latest_pkg and live_pkg and latest_pkg == live_pkg)
    artifact_match = bool(latest_sha and release_prefix and latest_sha.startswith(release_prefix))

    expected_build = str(latest.get('archiveBuildId') or '')
    observed_builds = {identity.get('buildId') or '', identity.get('nestedBuildId') or ''}
    actuator_build_match = None
    if expected_build and expected_build != 'unknown':
        actuator_build_match = expected_build in observed_builds
    expected_commit = str(latest.get('archiveCommit') or latest.get('headCommit') or '')
    git_match = None
    if expected_commit and expected_commit != 'unknown':
        observed_commit = identity['gitCommitId']
        git_match = observed_commit == expected_commit or (
            len(observed_commit) >= 7 and expected_commit.startswith(observed_commit))

    runtime_reasons = []
    if not health_ok:
        runtime_reasons.append('actuator-health-not-up')
    if not info_ok:
        runtime_reasons.append('actuator-info-identity-unavailable')
    if not current_path.is_file() or not current:
        runtime_reasons.append('current-json-missing')
    if not chat_ok:
        runtime_reasons.append('chat-page-not-200')
    if not validation_ok:
        runtime_reasons.append('sync-empty-validation-not-400-json')

    drift_reasons = []
    if not latest.get('exists'):
        drift_reasons.append('latest-build-missing')
    if not live.get('available'):
        drift_reasons.append('live-source-fingerprint-unavailable')
    if latest.get('exists') and live.get('available') and not packaged_match:
        drift_reasons.append('packaged-digest-differs-from-live-source')
    if latest.get('exists') and current_path.is_file() and not artifact_match:
        drift_reasons.append('current-release-not-latest-build-artifact')
    if actuator_build_match is False:
        drift_reasons.append('actuator-build-id-not-latest-build')
    if git_match is False:
        drift_reasons.append('actuator-git-commit-not-latest-build')

    return {
        'checkedAt': utc_now(),
        'http': {
            'actuatorHealth': {k: v for k, v in health.items() if k != 'body'},
            'actuatorHealthStatus': health_doc.get('status') if isinstance(health_doc, dict) else '',
            'actuatorHealthOk': health_ok,
            'actuatorInfo': {k: v for k, v in info.items() if k != 'body'},
            'actuatorInfoIdentity': identity,
            'actuatorInfoOk': info_ok,
            'chatPage': {k: v for k, v in chat.items() if k != 'body'},
            'chatPageOk': chat_ok,
            'syncValidation': {k: v for k, v in validation.items() if k != 'body'},
            'syncValidationOk': validation_ok,
        },
        'current': {
            'path': str(current_path), 'exists': current_path.is_file(),
            'release': release, 'releaseName': release_name,
            'releaseShaPrefix': release_prefix, 'id': current.get('id'),
            'pid': current.get('pid'), 'inputKind': current.get('inputKind'),
        },
        'latestBuild': latest,
        'liveSource': live,
        'comparisons': {
            'packagedDigestMatchesLiveSource': packaged_match,
            'currentReleaseMatchesLatestArtifact': artifact_match,
            'actuatorBuildMatchesLatestBuild': actuator_build_match,
            'actuatorGitMatchesLatestBuild': git_match,
        },
        'runtimeOk': not runtime_reasons,
        'sourceMatched': not drift_reasons,
        'runtimeReasons': runtime_reasons,
        'driftReasons': drift_reasons,
    }


def canonical_rag_domains(coord):
    domains = []
    for value in rag_domains():
        try:
            domains.append(coord.canon(value))
        except Exception:
            continue
    return tuple(sorted(set(domains)))


def impact_classifier():
    try:
        import rag_edit_impact_classifier as classifier
        return classifier
    except Exception:
        return None


def touches_rag(paths, coord, domains):
    if not isinstance(paths, list) or not paths:
        return True, 'unscoped-paths'
    classifier = impact_classifier()
    if classifier is not None:
        for raw in paths:
            try:
                detail = classifier.classify_path_detail(raw)
            except Exception:
                return True, 'impact-classifier-error'
            if detail.get('blocking') is True:
                category = str(detail.get('category') or 'IMPACTS_RUNTIME_BUILD').lower()
                return True, category + ':' + str(detail.get('normalizedPath') or raw)
        return False, ''
    for raw in paths:
        try:
            path = coord.canon(raw)
        except Exception:
            return True, 'invalid-path'
        for domain in domains:
            if coord.overlap(path, domain):
                return True, domain
    return False, ''


def ticket_paths(ticket):
    paths = ticket.get('paths') if isinstance(ticket.get('paths'), list) else []
    if paths:
        return paths
    postimages = ticket.get('postimages')
    if isinstance(postimages, dict) and postimages:
        return list(postimages.keys())
    return []


def active_conflicts(doc, coord, root):
    domains = canonical_rag_domains(coord)
    conflicts = []
    self_pid = os.getpid()
    now = coord.utc_now()
    try:
        run_lookup = coord.fleet_run_lookup(Path(root) / 'data' / 'agent-handoff' / 'devin-fleet')
    except Exception:
        run_lookup = None

    def liveness(entry):
        try:
            return coord.inspect_claim_liveness(entry, now=now, run_lookup=run_lookup)
        except Exception:
            return 'HOLD_AMBIGUOUS', 'liveness-inspection-error'

    auth = doc.get('portAuth')
    if isinstance(auth, dict) and auth:
        try:
            auth_pid = int(auth.get('pid') or 0)
        except (TypeError, ValueError):
            auth_pid = 0
        disposition, live_reason = liveness(auth)
        if auth_pid != self_pid and disposition != 'reclaimable':
            conflicts.append({'kind': 'port-authority', 'worker': str(auth.get('worker') or ''),
                              'reason': 'central-port-authority-held',
                              'ownerState': disposition, 'livenessReason': live_reason})
    for claim in doc.get('claims') or []:
        if not isinstance(claim, dict):
            continue
        try:
            claim_pid = int(claim.get('pid') or 0)
        except (TypeError, ValueError):
            claim_pid = 0
        if claim_pid and claim_pid == self_pid:
            continue
        hit, why = touches_rag(claim.get('paths'), coord, domains)
        disposition, live_reason = liveness(claim)
        if hit and disposition != 'reclaimable':
            conflicts.append({'kind': 'writer', 'worker': str(claim.get('worker') or ''),
                              'claimId': str(claim.get('id') or ''), 'reason': 'claim-overlaps-rag-domain',
                              'domain': why, 'pathCount': len(claim.get('paths') or []),
                              'ownerState': disposition, 'livenessReason': live_reason})
    for ticket in doc.get('verifyQueue') or []:
        if not isinstance(ticket, dict) or ticket.get('state') != 'pending':
            continue
        try:
            pid = int(ticket.get('pid') or 0)
        except (TypeError, ValueError):
            pid = 0
        if pid and pid == self_pid:
            continue
        hit, why = touches_rag(ticket_paths(ticket), coord, domains)
        if not hit:
            continue
        # Enqueued verification rows only record the submitter CLI's short-lived PID.
        # Only count a pending row as an active conflict if a local pid is proven alive
        # (and verified against start identity when available) or an active runId exists.
        if pid > 0:
            disposition, live_reason = liveness({**ticket, 'pid': pid})
            if disposition == 'reclaimable':
                continue
            try:
                state, _ = coord.pid_state(pid)
            except Exception:
                state = 'unknown'
            if state == 'exited' or (state == 'unknown' and disposition != 'live'):
                continue
        else:
            state = 'unknown'
            disposition, live_reason = 'HOLD_AMBIGUOUS', 'missing-ticket-pid'
        conflicts.append({'kind': 'verifier', 'worker': str(ticket.get('worker') or ''),
                          'ticketId': str(ticket.get('id') or ''), 'reason': 'pending-verifier-overlaps-rag-domain',
                          'domain': why, 'pidState': state, 'ownerState': disposition, 'livenessReason': live_reason})
    return conflicts


def coordination_status(root, store):
    coord = load_coord()
    store_path = Path(store) if store else Path(root) / 'var' / 'central-coord'
    if coord is None:
        return {'available': False, 'store': str(store_path), 'error': 'central-coordinator-import-failed',
                'conflicts': [], 'conflictCount': 0}
    try:
        doc = coord.read_status(coord.Store(store_path), read_only=True)
    except Exception as exc:
        return {'available': False, 'store': str(store_path), 'error': 'central-status:' + type(exc).__name__,
                'conflicts': [], 'conflictCount': 0}
    conflicts = active_conflicts(doc, coord, root)
    pending = [t for t in doc.get('verifyQueue') or [] if isinstance(t, dict) and t.get('state') == 'pending']
    return {
        'available': True, 'store': str(store_path),
        'claims': len(doc.get('claims') or []), 'verifyPending': len(pending),
        'portAuthHeld': bool(doc.get('portAuth')),
        'conflicts': conflicts[:20], 'conflictCount': len(conflicts),
    }


def classify(verification, coordination):
    if coordination.get('conflictCount'):
        return COLLISION
    if verification.get('runtimeReasons'):
        return UNHEALTHY
    if verification.get('driftReasons') or not verification.get('sourceMatched'):
        return STALE
    return HEALTHY


def queue_file(root):
    return Path(root) / 'var' / 'shared-vision' / 'restart-queue.json'


def empty_queue():
    return {'schemaVersion': QUEUE_SCHEMA, 'requests': []}


def load_queue(path):
    if not Path(path).is_file():
        return empty_queue()
    doc = read_json(path)
    if not isinstance(doc, dict):
        return empty_queue()
    if not isinstance(doc.get('requests'), list):
        doc['requests'] = []
    doc.setdefault('schemaVersion', QUEUE_SCHEMA)
    return doc


def save_queue(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc['schemaVersion'] = QUEUE_SCHEMA
    doc['updatedAt'] = utc_now()
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('w', encoding='utf-8') as stream:
            json.dump(doc, stream, ensure_ascii=True, indent=1)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def queue_summary(root):
    path = queue_file(root)
    doc = load_queue(path)
    pending = [r for r in doc.get('requests') or [] if isinstance(r, dict) and r.get('state') == 'pending']
    return {'path': str(path), 'exists': Path(path).is_file(), 'pendingCount': len(pending),
            'totalCount': len(doc.get('requests') or []),
            'pendingPackagedDigestsSha256': sorted({str(r.get('packagedDigestsSha256') or '') for r in pending if r.get('packagedDigestsSha256')})}


def requester_identity(coord):
    agent = 'user'
    if any(os.environ.get(name) for name in ('DEVIN', 'DEVIN_SESSION_ID')):
        agent = 'devin'
    elif any(os.environ.get(name) for name in ('CODEX_CI', 'CODEX_THREAD_ID')):
        agent = 'codex'
    elif os.environ.get('AWX_AGENT_WORKER'):
        agent = 'agent'
    pid_start = None
    host_hash = ''
    if coord is not None:
        try:
            _, pid_start = coord.pid_state(os.getpid())
            host_hash = coord.machine_host_hash()
        except Exception:
            pid_start = None
            host_hash = ''
    return {'agent': agent, 'pid': os.getpid(), 'pidStart': pid_start, 'hostHash': host_hash}


def requester_key(row):
    if not isinstance(row, dict):
        return ''
    return json.dumps({'agent': row.get('agent'), 'pid': row.get('pid'),
                       'pidStart': row.get('pidStart'), 'hostHash': row.get('hostHash')},
                      sort_keys=True, separators=(',', ':'))


def append_requester(entry, requester):
    rows = entry.setdefault('requesters', [])
    if not isinstance(rows, list):
        rows = []
        entry['requesters'] = rows
    original = entry.get('requester')
    if isinstance(original, dict) and all(requester_key(row) != requester_key(original) for row in rows):
        rows.append(original)
    if all(requester_key(row) != requester_key(requester) for row in rows):
        rows.append(requester)


def enqueue_restart(root, store, user_requested=False):
    verification = verify_source_match(root)
    coordination = coordination_status(root, store)
    state = classify(verification, coordination)
    coord = load_coord()
    if coord is None:
        return {'status': 'ERROR', 'reason': 'central-coordinator-import-failed'}, EXIT_ERROR
    now = utc_now()
    live = verification.get('liveSource') or {}
    packaged_sha = live.get('packagedDigestsSha256') or ''
    source_sha = live.get('sourceSha256') or ''
    requester = requester_identity(coord)
    store_obj = coord.Store(Path(store) if store else Path(root) / 'var' / 'central-coord')
    path = queue_file(root)
    try:
        with store_obj.mutex():
            doc = load_queue(path)
            requests = doc.setdefault('requests', [])
            existing = None
            if packaged_sha:
                for row in requests:
                    if (isinstance(row, dict) and row.get('state') == 'pending'
                            and row.get('packagedDigestsSha256') == packaged_sha):
                        existing = row
                        break
            if existing is not None:
                existing['coalescedCount'] = int(existing.get('coalescedCount') or 1) + 1
                existing['lastRequestedAt'] = now
                existing['classificationAtLastRequest'] = state
                existing['userRequested'] = bool(existing.get('userRequested') or user_requested)
                append_requester(existing, requester)
                status = 'COALESCED'
                entry = existing
            else:
                entry = {
                    'id': 'rr-' + uuid.uuid4().hex[:20], 'state': 'pending',
                    'requestedAt': now, 'lastRequestedAt': now,
                    'requester': requester, 'requesters': [requester],
                    'userRequested': bool(user_requested),
                    'packagedDigestsSha256': packaged_sha, 'sourceSha256': source_sha,
                    'classificationAtRequest': state, 'classificationAtLastRequest': state,
                    'coalescedCount': 1,
                    'latestBuildPath': rel_or_abs(root, (verification.get('latestBuild') or {}).get('path') or ''),
                    'currentReleaseName': (verification.get('current') or {}).get('releaseName') or '',
                }
                requests.append(entry)
                status = 'ENQUEUED'
            save_queue(path, doc)
    except Exception as exc:
        return {'status': 'ERROR', 'reason': 'restart-queue:' + type(exc).__name__}, EXIT_ERROR
    return {'status': status, 'queue': queue_summary(root), 'request': entry,
            'classification': state}, 0


def merge_requesters(primary, duplicate):
    for row in duplicate.get('requesters') or []:
        append_requester(primary, row)
    append_requester(primary, duplicate.get('requester') or {})


def coalesce_queue(root, store):
    coord = load_coord()
    if coord is None:
        return {'status': 'ERROR', 'reason': 'central-coordinator-import-failed'}, EXIT_ERROR
    store_obj = coord.Store(Path(store) if store else Path(root) / 'var' / 'central-coord')
    path = queue_file(root)
    merged = 0
    try:
        with store_obj.mutex():
            doc = load_queue(path)
            requests = doc.setdefault('requests', [])
            groups = {}
            for index, row in enumerate(requests):
                if not isinstance(row, dict) or row.get('state') != 'pending':
                    continue
                sha = str(row.get('packagedDigestsSha256') or '')
                if not sha:
                    continue
                groups.setdefault(sha, []).append((index, row))
            now = utc_now()
            for sha, rows in groups.items():
                if len(rows) < 2:
                    continue
                primary = rows[0][1]
                total = 0
                for _, row in rows:
                    total += int(row.get('coalescedCount') or 1)
                for _, duplicate in rows[1:]:
                    merge_requesters(primary, duplicate)
                    duplicate['state'] = 'coalesced'
                    duplicate['coalescedInto'] = primary.get('id')
                    duplicate['coalescedAt'] = now
                    merged += 1
                primary['coalescedCount'] = total
                primary['lastRequestedAt'] = now
            if merged:
                save_queue(path, doc)
    except Exception as exc:
        return {'status': 'ERROR', 'reason': 'restart-queue:' + type(exc).__name__}, EXIT_ERROR
    return {'status': 'COALESCED' if merged else 'NOOP', 'mergedCount': merged,
            'queue': queue_summary(root)}, 0


def preflight_stop(root, store, user_requested=False):
    coordination = coordination_status(root, store)
    if not coordination.get('available'):
        return {'status': 'ERROR', 'reason': coordination.get('error') or 'coordination-unavailable',
                'coordination': coordination, 'userRequested': bool(user_requested)}, EXIT_ERROR
    conflicts = coordination.get('conflicts') or []
    if user_requested:
        return {'status': 'CLEAR_USER_REQUESTED', 'coordination': coordination,
                'conflictCount': len(conflicts), 'userRequested': True}, 0
    if conflicts:
        return {'status': 'DEFER_ACTIVE_AGENT', 'coordination': coordination,
                'conflictCount': len(conflicts), 'userRequested': False}, EXIT_DEFER_ACTIVE_AGENT
    return {'status': 'CLEAR', 'coordination': coordination, 'conflictCount': 0,
            'userRequested': False}, 0


def _pinned_release_status(root):
    path = Path(root) / 'var' / 'chat-vibe-refresh' / 'automatic' / 'state.json'
    if not path.is_file():
        return {'present': False, 'status': 'missing', 'failed': False}
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {'present': True, 'status': 'unreadable', 'failed': False}
    pinned = doc.get('pinnedRelease') if isinstance(doc, dict) else None
    if not isinstance(pinned, dict):
        return {'present': True, 'status': 'absent', 'failed': False}
    status = str(pinned.get('status') or '')
    return {
        'present': True,
        'status': status,
        'reason': str(pinned.get('reason') or ''),
        'release': str(pinned.get('release') or ''),
        'failed': status.lower() == 'failed',
    }


def collect_diagnosis(root, store):
    runtime = {}
    verification = {}
    coordination = {}
    queue = {}
    errors = []
    for name, func in (
            ('runtime', lambda: runtime_status(root)),
            ('sourceMatch', lambda: verify_source_match(root)),
            ('coordination', lambda: coordination_status(root, store)),
            ('restartQueue', lambda: queue_summary(root))):
        try:
            value = func()
        except Exception as exc:
            value = {'error': type(exc).__name__}
            errors.append(name + ':' + type(exc).__name__)
        if name == 'runtime':
            runtime = value
        elif name == 'sourceMatch':
            verification = value
        elif name == 'coordination':
            coordination = value
        else:
            queue = value
    state = classify(verification, coordination)
    return {'status': 'DIAGNOSED', 'classification': state, 'readOnly': True,
            'runtime': runtime, 'sourceMatch': verification, 'coordination': coordination,
            'restartQueue': queue, 'pinnedRelease': _pinned_release_status(root),
            'collectionErrors': errors, 'checkedAt': utc_now()}


def status_report(root, store):
    return {'status': 'OK', 'runtime': runtime_status(root),
            'coordination': coordination_status(root, store),
            'restartQueue': queue_summary(root), 'readOnly': True, 'checkedAt': utc_now()}


def emit(doc, json_mode):
    if json_mode:
        print(json.dumps(doc, ensure_ascii=True, indent=1))
    else:
        print(json.dumps(doc, ensure_ascii=True, separators=(',', ':')))


def common_parser():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--root', default=argparse.SUPPRESS)
    parser.add_argument('--store', default=argparse.SUPPRESS)
    parser.add_argument('--user-requested', action='store_true', default=argparse.SUPPRESS)
    parser.add_argument('--json', action='store_true', default=argparse.SUPPRESS)
    return parser


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', default=None)
    parser.add_argument('--store', default=None)
    parser.add_argument('--user-requested', action='store_true')
    parser.add_argument('--json', action='store_true')
    common = common_parser()
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('status', 'verify-source-match', 'request-restart', 'preflight-stop',
                 'coalesce-queue', 'diagnose'):
        sub.add_parser(name, parents=[common])
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve() if getattr(args, 'root', None) else DEFAULT_ROOT.resolve()
    store = getattr(args, 'store', None)
    user_requested = bool(getattr(args, 'user_requested', False))
    json_mode = bool(getattr(args, 'json', False))
    try:
        if args.command == 'status':
            doc, code = status_report(root, store), 0
        elif args.command == 'verify-source-match':
            verification = verify_source_match(root)
            coordination = coordination_status(root, store)
            doc = {'status': classify(verification, coordination), 'classification': classify(verification, coordination),
                   'verification': verification, 'coordination': coordination, 'readOnly': True}
            code = 0
        elif args.command == 'request-restart':
            doc, code = enqueue_restart(root, store, user_requested)
        elif args.command == 'preflight-stop':
            doc, code = preflight_stop(root, store, user_requested)
        elif args.command == 'coalesce-queue':
            doc, code = coalesce_queue(root, store)
        elif args.command == 'diagnose':
            doc, code = collect_diagnosis(root, store), 0
        else:
            doc, code = {'status': 'ERROR', 'reason': 'unknown-command'}, 2
    except Exception as exc:
        doc, code = {'status': 'ERROR', 'reason': type(exc).__name__}, EXIT_ERROR
    doc.setdefault('schemaVersion', SCHEMA)
    doc.setdefault('root', str(root))
    emit(doc, json_mode)
    return code


if __name__ == '__main__':
    sys.exit(main())
