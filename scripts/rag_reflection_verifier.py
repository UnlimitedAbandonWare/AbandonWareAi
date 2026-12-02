#!/usr/bin/env python3
"""Read-only proof of a RAG build and its edited behavior on the same service."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from rag_restart_scanner import PORTS, clean_id, jar_build_id, port_probe, process_probe, release_id

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 'awx.rag_reflection_verify.v1'
SOURCE_EDITED = 'SOURCE_EDITED'
BUILD_AND_TEST_PASSED = 'BUILD_AND_TEST_PASSED'
PENDING_SERVER_REFLECTION = 'PENDING_SERVER_REFLECTION'
SERVER_RESTARTED = 'SERVER_RESTARTED'
SERVICE_REFLECTION_VERIFIED = 'SERVICE_REFLECTION_VERIFIED'
STAGES = (SOURCE_EDITED, BUILD_AND_TEST_PASSED, PENDING_SERVER_REFLECTION,
          SERVER_RESTARTED, SERVICE_REFLECTION_VERIFIED)
REFLECTION_NOT_VERIFIED = 'REFLECTION_NOT_VERIFIED'
WEAK_EVIDENCE = 'PID_OR_HTTP200_ONLY_INSUFFICIENT'
SOURCE_CHANGED = 'SOURCE_POSTIMAGE_CHANGED'
SOURCE_EVIDENCE_UNAVAILABLE = 'SOURCE_BUILD_EVIDENCE_UNAVAILABLE'
PUBLIC_URL = 'https://abandonwareai.kro.kr/chat'
MAX_RESPONSE_BYTES = 1024 * 1024
_MISSING = object()
PROTECTED_PARTS = frozenset({'.git', '.aws', '.codex', '.auth', '.secrets', 'secrets', 'auth.json',
                             'credentials.json', 'secrets.json', 'owner-token.json', 'access-boundary.json'})


def mapping(value):
    return value if isinstance(value, dict) else {}


def protected_path(path):
    return any(part.lower().startswith('.env') or part.lower() in PROTECTED_PARTS for part in path.parts)


def read_receipt(path, *, expected_sha256=None):
    try:
        if (path.suffix.lower() != '.json' or protected_path(path) or path.resolve() != path
                or not path.is_file() or path.stat().st_size > MAX_RESPONSE_BYTES):
            return {}
        with path.open('rb') as stream:
            data = stream.read(MAX_RESPONSE_BYTES + 1)
        if len(data) <= MAX_RESPONSE_BYTES and (
                expected_sha256 is None or hashlib.sha256(data).hexdigest() == expected_sha256):
            return mapping(json.loads(data.decode('utf-8-sig')))
    except (OSError, ValueError, RuntimeError):
        pass
    return {}


def file_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def source_postimages(root, paths):
    """Return canonical path hashes and newest edit time, or fail closed."""
    images = {}
    newest = None
    for name in paths:
        path = root / str(name).replace('\\', '/')
        relative = path.relative_to(root)
        if not relative.parts or path.resolve() != path or '..' in relative.parts or protected_path(relative):
            raise ValueError('source-path-invalid')
        try:
            before = path.stat()
        except FileNotFoundError:
            images[relative.as_posix()] = None
            continue
        if not path.is_file():
            raise ValueError('source-not-a-file')
        digest = file_digest(path)
        after = path.stat()
        if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
            raise ValueError('source-changed-during-read')
        images[relative.as_posix()] = digest
        newest = max(newest or 0, after.st_mtime)
    return images, newest


def reflection_decision(evidence=None, *, postimages=None, target=None,
                        built=False, pending=False, restarted=False):
    """Project the shared stages and require verifier evidence for completion."""
    proof = mapping(evidence)
    local = mapping(proof.get('localReflection'))
    fingerprint = mapping(proof.get('fingerprintEvidence'))
    expected = mapping(fingerprint.get('expected'))
    observed = mapping(fingerprint.get('observed'))
    scoped = (target is None or proof.get('target') == target) and (
        postimages is None or all(mapping(proof.get('sourcePostimages')).get(path, _MISSING) == digest
                                  for path, digest in postimages.items()))
    native = proof.get('schemaVersion') == SCHEMA and scoped
    if (native and proof.get('verified') is True and proof.get('stage') == SERVICE_REFLECTION_VERIFIED
            and local.get('fingerprintMatched') is True and local.get('featureProbePassed') is True
            and proof.get('fingerprintMatched') is True and proof.get('featureProbePassed') is True
            and expected and all(clean_id(value) == value and value and observed.get(key) == value
                                 for key, value in expected.items())):
        return SERVICE_REFLECTION_VERIFIED, None
    if restarted or (native and proof.get('stage') == SERVER_RESTARTED):
        stage = SERVER_RESTARTED
    elif pending or evidence is not None:
        stage = PENDING_SERVER_REFLECTION
    else:
        stage = BUILD_AND_TEST_PASSED if built else SOURCE_EDITED
    reason = WEAK_EVIDENCE if native and proof.get('reason') == WEAK_EVIDENCE else REFLECTION_NOT_VERIFIED
    return stage, reason


def server_affecting_paths(paths, *, include_unknown=False):
    from rag_edit_impact_classifier import classify_path_detail
    from rag_restart_policy import path_impact

    affected = []
    for path in paths:
        impact = path_impact(path)
        detail = classify_path_detail(path)
        if impact == 'runtime' or (detail['blocking'] and (
                detail['reason'] != 'unknown-fail-closed' or (include_unknown and impact == 'unknown'))):
            affected.append(path)
    return affected


def url_parts(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme in ('http', 'https') and parts.hostname and not parts.fragment
                and parts.username is None and parts.password is None and '\\' not in url
                and not any(ord(char) <= 32 for char in url)):
            return parts, parts.port or (443 if parts.scheme == 'https' else 80)
    except (ValueError, TypeError):
        pass
    return None, None


def http_probe(url, *, read_body=True):
    """Make a bounded GET directly to the requested origin, without redirects."""
    parts, port = url_parts(url)
    if parts is None:
        return {}
    connect = http.client.HTTPSConnection if parts.scheme == 'https' else http.client.HTTPConnection
    conn = connect(parts.hostname, port, timeout=2)
    try:
        path = parts.path or '/'
        conn.request('GET', path + ('?' + parts.query if parts.query else ''))
        response = conn.getresponse()
        if response.status != 200 or not read_body:
            return {'httpStatus': response.status}
        data = response.read(MAX_RESPONSE_BYTES + 1)
        body = data.decode('utf-8', errors='replace') if len(data) <= MAX_RESPONSE_BYTES else None
        return {'httpStatus': response.status, 'body': body}
    except (OSError, http.client.HTTPException, ValueError):
        return {}
    finally:
        conn.close()


def response_json(body):
    if isinstance(body, dict):
        return body
    try:
        return mapping(json.loads(body))
    except (ValueError, TypeError):
        return {}


def ids_from_response(response):
    if response.get('httpStatus') != 200:
        return {}
    doc = response_json(response.get('body'))
    sections = (doc, mapping(doc.get('awx')), mapping(doc.get('runtimeRelease')), mapping(doc.get('build')))
    return {key: observed.pop() for key in ('buildId', 'releaseId', 'artifactHash')
            if len(observed := {valid for section in sections if (valid := clean_id(section.get(key)))}) == 1}


def timestamp(value):
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return stamp.timestamp() if stamp.tzinfo is not None else None
    except (AttributeError, ValueError, OSError, OverflowError):
        return None


def listener_is(port, pid):
    return set(port_probe(port).get('listenerPids', ())) == {pid}


def observed_runtime(root, target, *, check_artifact=False):
    runtime = root / 'run/g2-runtime'
    record = read_receipt(runtime / f'{target}.json')
    port = PORTS[target]
    raw_pid = record.get('pid')
    pid = raw_pid if type(raw_pid) is int and raw_pid > 0 else None
    base = f'http://127.0.0.1:{port}'
    app = http_probe(base + '/chat', read_body=False)
    process = process_probe(pid, record, root, target, port) if pid else {}
    identity = {'pid': pid, 'pidAlive': process.get('pidAlive'), 'httpStatus': app.get('httpStatus')}
    owned = (pid and record.get('port') == port and process.get('pidAlive') is True
             and process.get('cmdLineMatched') is True and listener_is(port, pid))
    if not owned:
        return identity
    identity['startedAt'] = record.get('created') or record.get('started')
    actuator = f'http://127.0.0.1:{port + 1}' if listener_is(port + 1, pid) else base
    info = http_probe(actuator + '/actuator/info')
    if actuator != base and info.get('httpStatus') in (None, 404):
        actuator = base
        info = http_probe(actuator + '/actuator/info')
    ids = ids_from_response(info)
    if not ids and info.get('httpStatus') not in (401, 403, 429):
        ids = ids_from_response(http_probe(actuator + '/actuator/health'))
    identity.update(ids)
    running_release = release_id(record)
    if identity.get('buildId') and running_release:
        jar = runtime / 'releases' / running_release / 'app.jar'
        if jar.resolve() == jar and jar_build_id(jar) == identity['buildId']:
            identity.setdefault('releaseId', running_release)
            if check_artifact:
                try:
                    digest = file_digest(jar)
                    if running_release == 'boot-' + digest[:20]:
                        identity.setdefault('artifactHash', digest)
                except OSError:
                    pass
    return identity


def request_probe(probe, url):
    try:
        value = probe(url)
        return {'featurePassed': value} if type(value) is bool else mapping(value)
    except (OSError, ValueError, RuntimeError, http.client.HTTPException):
        return {}


def feature_passed(response, substring, json_field):
    if not substring and not json_field:
        return response.get('featurePassed') is True
    if response.get('httpStatus') != 200:
        return False
    body = response.get('body')
    if substring and (not isinstance(body, str) or substring not in body):
        return False
    if json_field:
        keys, equality, expected = json_field.partition('=')
        value = response_json(body)
        for key in keys.split('.'):
            value = mapping(value).get(key, _MISSING)
        if value is _MISSING:
            return False
        if equality:
            try:
                expected = json.loads(expected)
            except ValueError:
                pass
            return type(value) is type(expected) and value == expected
    return True


def restart_observed(identity, newest, receipt, mode):
    started = timestamp(identity.get('startedAt'))
    if newest is not None and started is not None:
        return started >= newest and identity.get('pidAlive') is True
    return bool(mode == 'BAT_RESTART' and identity.get('pidAlive') is True and identity.get('pid')
                and identity.get('pid') == receipt.get('pid')
                and (receipt.get('started') is True or receipt.get('restarted') is True
                     or receipt.get('decision') == 'STARTED'))


def matches_fingerprint(expected, observed):
    return bool(expected and all(value is not None and value == observed.get(key) for key, value in expected.items()))


def build_fingerprints(build):
    return {key: valid for key, value in (
        ('buildId', build.get('buildId')), ('releaseId', build.get('releaseId')),
        ('artifactHash', build.get('artifactHash') or build.get('buildFingerprint')
         or build.get('sha256') or build.get('fingerprint'))) if (valid := clean_id(value))}


def source_build_failure(root, images, expected, build, receipt_ids):
    """Require source evidence tied to the same build identity being verified."""
    shared = expected.keys() & receipt_ids.keys()
    if not shared or any(expected[key] != receipt_ids[key] for key in shared):
        return SOURCE_EVIDENCE_UNAVAILABLE
    postimages = mapping(build.get('sourcePostimages'))
    if any(path in postimages and postimages[path] != digest for path, digest in images.items()):
        return SOURCE_CHANGED
    if images and images.keys() <= postimages.keys():
        return None

    fingerprints = build.get('sourceFingerprints', (build.get('sourceSha256'), build.get('packagedDigestsSha256')))
    if (not isinstance(fingerprints, (list, tuple)) or len(fingerprints) != 2
            or not all(isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) for value in fingerprints)):
        return SOURCE_EVIDENCE_UNAVAILABLE
    from chat_patch_verify_cycle import BUILD_INPUT_FILES, SOURCE_TREES, _ignored_source_name, source_fingerprints

    for path in images.keys() - postimages.keys():
        covered = path in BUILD_INPUT_FILES or any(path.startswith(tree + '/') for tree in SOURCE_TREES)
        if not covered or any(_ignored_source_name(part) for part in Path(path).parts):
            return SOURCE_EVIDENCE_UNAVAILABLE
    try:
        current = source_fingerprints(root)
    except OSError:
        return SOURCE_EVIDENCE_UNAVAILABLE
    return None if tuple(fingerprints) == current else SOURCE_CHANGED


def public_observation(url, probe, run, expected, substring, json_field):
    parts, _ = url_parts(url)
    checked = bool(run and parts and parts.scheme == 'https')
    response = request_probe(probe, url) if checked else {}
    status = response.get('httpStatus')
    verified = (bool(substring or json_field) and matches_fingerprint(expected, ids_from_response(response))
                and feature_passed(response, substring, json_field))
    note = 'Public surface was not checked.'
    if checked:
        note = ('Public response independently matched the build and feature.' if verified else
                'Reachability check only. Public reflection requires independent build and feature proof.')
    display_url = parts._replace(query='').geturl() if parts else None
    return {'url': display_url, 'checked': checked, 'reachable': status is not None,
            'httpStatus': status, 'verifiedSeparately': verified, 'note': note}


def verify_service_reflection(*, target='main', changed_paths=(), expected_build_id=None,
                              expected_release_id=None, expected_artifact_hash=None, probe_url=None,
                              expected_substring=None, expected_json_field=None, public_url=PUBLIC_URL,
                              skip_public=False, repo_root=None, state_root=None, probe_fn=None,
                              identity_fn=None, runtime=None, reflection_mode=None, build_receipt=None):
    """Verify local identity and a targeted probe, with independent public reachability.

    Inject identity_fn(target) and probe_fn(url) in sandboxed callers. An injected
    probe may return a boolean when it implements the feature assertion itself.
    build_receipt may supply the build-time source evidence as a mapping or JSON path.
    """
    root = Path(repo_root or state_root or ROOT).resolve()
    state = Path(state_root or root).resolve()
    state = state / 'var' if state == root else state
    explicit_expected = {key: clean_id(value) for key, value in (
        ('buildId', expected_build_id), ('releaseId', expected_release_id), ('artifactHash', expected_artifact_hash))
        if value is not None}
    paths = tuple(changed_paths)
    images, newest, source_error = inspect_sources(root, paths)
    if build_receipt is None:
        suffix = '' if target == 'main' else '-dev'
        build_receipt = state / f'rag-launcher/last-good-build{suffix}.json'
    build = (read_receipt(Path(build_receipt).absolute()) if isinstance(build_receipt, (str, Path))
             else mapping(build_receipt))
    receipt_ids = build_fingerprints(build)
    expected = explicit_expected or receipt_ids
    base = f'http://127.0.0.1:{PORTS[target]}'
    read_identity = identity_fn or (lambda name: observed_runtime(root, name, check_artifact='artifactHash' in expected)
                                    if root == ROOT and state == ROOT / 'var' else {})
    live = dict(mapping(read_identity(target)))
    probe = probe_fn or http_probe
    endpoint = probe_url or base
    parts, port = url_parts(endpoint)
    eligible = bool(parts and parts.scheme == 'http' and parts.hostname == '127.0.0.1' and port == PORTS[target])
    tested = eligible and (probe_fn is not None or bool(probe_url and (expected_substring or expected_json_field)))
    response = request_probe(probe, endpoint) if tested else {}
    if tested and mapping(read_identity(target)) != live:
        live = {key: live.get(key) for key in ('pid', 'pidAlive', 'httpStatus', 'startedAt')}
    after, _, after_error = inspect_sources(root, paths) if tested else (images, newest, source_error)
    source_failure = (SOURCE_CHANGED if source_error or after_error or images != after else
                      source_build_failure(root, images, expected, build, receipt_ids))
    if not explicit_expected and source_failure:
        expected = {}
    matched = matches_fingerprint(expected, live)
    passed = feature_passed(response, expected_substring, expected_json_field)
    restarted = restart_observed(live, newest, mapping(runtime), reflection_mode)
    status = live.get('httpStatus') or response.get('httpStatus')
    verified = matched and passed and source_failure is None
    reason = source_failure or REFLECTION_NOT_VERIFIED
    if verified:
        reason = 'VERIFIED'
    elif source_failure != SOURCE_CHANGED and (not matched or not passed) and (
            live.get('pidAlive') is True or status == 200):
        reason = WEAK_EVIDENCE
    stage = SERVICE_REFLECTION_VERIFIED if verified else SERVER_RESTARTED if restarted else PENDING_SERVER_REFLECTION
    public = public_observation(public_url, probe, not skip_public and (root == ROOT or probe_fn is not None),
                                {} if source_failure else expected, expected_substring, expected_json_field)
    local = {'url': base, 'reachable': status is not None, 'httpStatus': status, 'pid': live.get('pid'),
             'pidAlive': live.get('pidAlive'), 'releaseId': clean_id(live.get('releaseId')),
             'buildId': clean_id(live.get('buildId')), 'fingerprintMatched': matched, 'featureProbePassed': passed}
    observed = {key: clean_id(live.get(key)) for key in expected}
    return {'schemaVersion': SCHEMA, 'target': target, 'verified': verified, 'stage': stage, 'reason': reason,
            'fingerprintMatched': matched, 'featureProbePassed': passed, 'sourcePostimages': images,
            'fingerprintEvidence': {'expected': expected, 'observed': observed},
            'localReflection': local, 'publicReflection': public}


def inspect_sources(root, paths):
    try:
        images, newest = source_postimages(root, paths)
        return images, newest, False
    except (OSError, ValueError, RuntimeError):
        return {}, None, True


def verify_reflection(*, target='main', root=None, repo_root=None, state_root=None, changed_paths=(), build=None,
                      expected_fingerprint=None, runtime=None, reflection_mode=None, probe_fn=None,
                      identity_fn=None):
    """Adapter for the sibling orchestrator's build/bridge callback contract."""
    build = mapping(build)
    fingerprint = expected_fingerprint or build.get('sha256') or build.get('fingerprint')
    feature = mapping(build.get('featureProbe'))
    return verify_service_reflection(
        target=target, repo_root=repo_root or root, state_root=state_root, changed_paths=changed_paths,
        expected_artifact_hash=fingerprint, runtime=runtime, reflection_mode=reflection_mode,
        probe_url=feature.get('url'), expected_substring=feature.get('expectedSubstring'),
        expected_json_field=feature.get('expectedJsonField'), skip_public=True,
        probe_fn=probe_fn, identity_fn=identity_fn, build_receipt=build or None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('verify',))
    parser.add_argument('--target', choices=PORTS, default='main')
    parser.add_argument('--changed-path', action='append', default=[])
    parser.add_argument('--expected-build-id')
    parser.add_argument('--expected-release-id')
    parser.add_argument('--expected-artifact-hash')
    parser.add_argument('--build-receipt', type=Path, help='Build JSON containing its fingerprint and source evidence')
    parser.add_argument('--probe-url')
    parser.add_argument('--expected-substring')
    parser.add_argument('--expected-json-field', help='Dotted JSON field, optionally followed by =<expected value>')
    parser.add_argument('--public-url', default=PUBLIC_URL)
    parser.add_argument('--skip-public', action='store_true')
    parser.add_argument('--repo-root', type=Path)
    parser.add_argument('--state-root', type=Path)
    parser.add_argument('--json', action='store_true')
    args = vars(parser.parse_args(argv))
    args.pop('action')
    compact = args.pop('json')
    args['changed_paths'] = args.pop('changed_path')
    print(json.dumps(verify_service_reflection(**args), indent=None if compact else 2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
