import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts' / 'post_boot_chat_readiness.py'
NOW = 1_795_777_500.0

spec = importlib.util.spec_from_file_location('post_boot_chat_readiness_candidate', SCRIPT)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

PUBLIC_CHAT = 'https://abandonwareai.kro.kr/chat'
LOCAL_CHAT = 'http://127.0.0.1:18180/chat'
ACTUATOR = 'http://127.0.0.1:18181/actuator'
LOCAL_HEARTBEAT = 'http://127.0.0.1:18180/api/chat/ui-heartbeat'
PUBLIC_HEARTBEAT = 'https://abandonwareai.kro.kr/api/chat/ui-heartbeat'
MODELS = 'http://127.0.0.1:18180/api/chat/models'
PIPELINE = 'http://127.0.0.1:18180/agent/db-context/pipeline-health'
CHAT_SYNC = 'http://127.0.0.1:18180/api/chat/sync'


def result(url, status=200, payload=None, raw=None, error=None):
    if raw is None:
        raw = json.dumps(payload if payload is not None else {}).encode('utf-8')
        content_type = 'application/json'
    else:
        content_type = 'text/html'
    return mod.HttpResult(
        status=status,
        headers={'content-type': content_type},
        body=raw,
        final_url=url,
        elapsed_ms=3,
        error=error,
    )


class FakeHttpClient:
    def __init__(self, routes):
        self.routes = dict(routes)
        self.gets = []
        self.posts = []

    def get(self, url, timeout):
        self.gets.append(url)
        value = self.routes.get(('GET', url))
        if value is None:
            return result(url, status=404, payload={'reason': 'not_found'})
        return value

    def post_json(self, url, payload, timeout):
        self.posts.append((url, payload))
        value = self.routes.get(('POST', url))
        if value is None:
            return result(url, status=404, payload={'reason': 'not_found'})
        return value


def page_html(include_send=True):
    send = '<button id="sendBtn">send</button>' if include_send else ''
    return (
        '<!doctype html><html><head><meta name="_csrf" content="secret-csrf-value"></head>'
        '<body><form id="chatForm"><textarea id="messageInput"></textarea>' + send + '</form></body></html>'
    ).encode('utf-8')


def heartbeat(build_id='build-1', status_band='OK', trace_route='/api/diagnostics/trace/snapshots/latest-trace-memory/html'):
    return {
        'statusBand': status_band,
        'reasonCode': 'ready' if status_band == 'OK' else 'degraded',
        'runtimeRelease': {'buildId': build_id, 'tag': 'test-tag', 'classpathKind': 'jar'},
        'traceMemory': {
            'status': 'WARN',
            'latestStage': 'unknown',
            'latestTraceRoute': trace_route,
            'latestCheckpointJsonRoute': '/api/diagnostics/trace/snapshots/latest-trace-memory/checkpoints',
        },
        'chatHarmony': {
            'status': 'WARN',
            'latestTraceRoute': '/api/diagnostics/trace/snapshots/latest-harmony/html',
        },
    }


def model_rows(include_oauth=True, include_ollama=True):
    rows = []
    if include_oauth:
        rows.append({
            'id': 'chatgpt-oauth:gpt-6.2-sol',
            'provider': 'chatgpt_oauth',
            'endpointId': 'chatgpt-oauth',
            'modelId': 'gpt-6.2-sol',
            'selectable': True,
            'status': 'configured',
        })
    if include_ollama:
        rows.append({
            'id': 'gemma4:12b',
            'provider': 'Ollama',
            'endpointId': 'local-default',
            'modelId': 'gemma4:12b',
            'selectable': True,
            'status': 'installed',
        })
    return rows


def pipeline_payload(brave_ready=True, any_ready=True, cooldown_ms=0):
    brave = {
        'provider': 'brave',
        'status': 'OK' if brave_ready else 'DISABLED',
        'hasKey': brave_ready,
    }
    naver = {
        'provider': 'naver',
        'status': 'OK' if any_ready else 'DISABLED',
        'hasKey': any_ready,
    }
    return {
        'status': 'OK',
        'reason': 'healthy',
        'webProviders': [brave, naver],
        'providerStatus': [
            {'provider': 'brave', 'enabled': brave_ready, 'credentialPresent': brave_ready},
            {'provider': 'naver', 'enabled': any_ready, 'credentialPresent': any_ready},
        ],
        'providerRuntime': {'maxBackoffRemainingMs': cooldown_ms},
    }


def base_routes(build_id='build-1'):
    return {
        ('GET', PUBLIC_CHAT): result(PUBLIC_CHAT, raw=page_html()),
        ('GET', LOCAL_CHAT): result(LOCAL_CHAT, raw=page_html()),
        ('GET', ACTUATOR + '/health'): result(ACTUATOR + '/health', payload={'status': 'UP'}),
        ('GET', ACTUATOR + '/info'): result(ACTUATOR + '/info', payload={'awx': {'buildId': build_id}}),
        ('GET', LOCAL_HEARTBEAT): result(LOCAL_HEARTBEAT, payload=heartbeat(build_id)),
        ('GET', PUBLIC_HEARTBEAT): result(PUBLIC_HEARTBEAT, payload=heartbeat(build_id)),
        ('GET', MODELS): result(MODELS, payload=model_rows()),
        ('GET', PIPELINE): result(PIPELINE, payload=pipeline_payload()),
    }


def write_json(root, rel, payload):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')


def make_state(root, now=NOW, build_id='build-1'):
    release = 'run/g2-runtime/releases/boot-1'
    browser = {
        'verdict': 'PASS',
        'fresh': True,
        'buildId': build_id,
        'exitCode': 0,
        'url': PUBLIC_CHAT,
    }
    write_json(root, 'run/g2-runtime/main.json', {
        'pid': 1234,
        'ready': True,
        'release': release,
        'checks': {'aggregateHealth': {'http': 200, 'status': 'UP'}},
        'browserVerify': browser,
    })
    write_json(root, 'run/g2-runtime/current.json', {
        'id': 'boot-1',
        'pid': 1234,
        'release': release,
        'promotionProof': {'browserVerify': browser},
    })
    write_json(root, 'run/g2-runtime/transaction.json', {
        'phase': 'complete',
        'pid': 1234,
        'release': release,
    })
    write_json(root, 'run/g2-runtime/last-result.json', {
        'status': 'PASS',
        'result': {'running': True, 'pid': 1234},
    })
    write_json(root, 'var/chatgpt-oauth-keepalive.json', {
        'schemaVersion': 'awx.chatgpt-oauth-keepalive.v1',
        'status': 'healthy',
        'refreshSuppressed': False,
        'atUtc': '2026-11-27T11:00:00Z',
    })
    write_json(root, 'data/agent-handoff/chatgpt-oauth/models.json', {
        'schemaVersion': 'awx.chatgpt-oauth-models.v1',
        'status': 'synced',
        'syncedAtUtc': '2026-11-27T11:00:00Z',
        'models': ['gpt-6.2-sol', 'gpt-6.1-sol'],
    })
    tick = {
        'status': 'WAITING_FOR_SOURCE_LEASE',
        'target': 'main',
        'changedFiles': 2,
        'checkedAtEpoch': now - 5,
        'deploymentPath': 'central-cycle',
    }
    write_json(root, 'var/chat-vibe-refresh/automatic/last-tick.json', tick)
    write_json(root, 'var/chat-vibe-refresh/automatic/last-tick-dev.json', dict(tick, target='dev'))
    write_json(root, 'var/chat-vibe-refresh/automatic/last-completed.json', {
        'status': 'PASS',
        'target': 'main',
        'reason': '',
    })


def make_config(root, **overrides):
    values = {
        'root': root,
        'out': root / 'var' / 'post-boot-recovery' / 'chat-readiness.json',
        'timeout': 1.0,
        'max_autorefresh_age_seconds': 900.0,
    }
    values.update(overrides)
    return mod.ReadinessConfig(**values)


def run_probe(root, client, config=None):
    return mod.run_readiness(
        config or make_config(root),
        client=client,
        tls_probe=lambda host, port, timeout: {'ok': True, 'protocol': 'TLSv1.3', 'peerCertificatePresent': True},
        tcp_probe=lambda host, port, timeout: {'ok': True},
        now_epoch=NOW,
    )


def check(report, name):
    for row in report['checks']:
        if row['name'] == name:
            return row
    raise AssertionError('missing check ' + name)


class TestPostBoot20ChatReadiness(unittest.TestCase):
    def make_root(self, tmp):
        root = Path(tmp)
        make_state(root)
        return root

    def test_extract_build_id_actuator_variants(self):
        self.assertEqual('build-a', mod.extract_build_id({'awx': {'buildId': 'build-a'}}))
        self.assertEqual('build-b', mod.extract_build_id({'build': {'awx': {'build': {'id': 'build-b'}}}}))
        self.assertEqual('build-c', mod.extract_build_id({'build': {'buildId': 'build-c'}}))
        self.assertIsNone(mod.extract_build_id({'build': {'artifact': 'x'}}))

    def test_redaction_masks_secret_text_but_preserves_boolean_evidence(self):
        redacted = mod.redact_obj({
            'accessToken': 'abcdef123456',
            'braveCredentialPresent': True,
            'nested': {'authorization': 'Bearer abcdef1234567890'},
            'note': 'call ?token=abc123 with Bearer abcdef1234567890',
        })
        self.assertEqual('<redacted>', redacted['accessToken'])
        self.assertTrue(redacted['braveCredentialPresent'])
        self.assertEqual('<redacted>', redacted['nested']['authorization'])
        self.assertNotIn('abc123', redacted['note'])
        self.assertNotIn('abcdef1234567890', redacted['note'])

    def test_end_to_end_pass_writes_redacted_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            client = FakeHttpClient(base_routes())
            report = run_probe(root, client)
            self.assertEqual('PASS', report['status'])
            self.assertEqual(0, report['exitCode'])
            self.assertEqual('awx.post-boot-chat-readiness.v1', report['schemaVersion'])
            self.assertEqual(1, report['summary'][mod.NOT_RUN])
            self.assertEqual(len(report['checks']) - 1, report['summary'][mod.PASS])
            out = root / 'var' / 'post-boot-recovery' / 'chat-readiness.json'
            self.assertTrue(out.is_file())
            stored = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(report, stored)
            raw = out.read_text(encoding='utf-8')
            self.assertNotIn('secret-csrf-value', raw)
            self.assertNotIn('access_token', raw)
            self.assertFalse(check(report, 'chatgptOauthState')['details']['credentialFilesRead'] is None)
            self.assertEqual('TLSv1.3', check(report, 'caddyTlsProxy')['details']['tls']['protocol'])
            self.assertEqual('gpt-6.2-sol', check(report, 'modelAvailability')['details']['preferredOAuthModel'])

    def test_build_id_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            routes = base_routes(build_id='build-1')
            routes[('GET', LOCAL_HEARTBEAT)] = result(LOCAL_HEARTBEAT, payload=heartbeat('other-build'))
            routes[('GET', PUBLIC_HEARTBEAT)] = result(PUBLIC_HEARTBEAT, payload=heartbeat('other-build'))
            report = run_probe(root, FakeHttpClient(routes))
            self.assertEqual('FAIL', report['status'])
            self.assertEqual(3, report['exitCode'])
            self.assertEqual('FAIL', check(report, 'localUiHeartbeat')['status'])
            self.assertEqual('FAIL', check(report, 'publicUiHeartbeat')['status'])
            self.assertFalse(check(report, 'localUiHeartbeat')['details']['buildIdMatch'])

    def test_pipeline_auth_hold_warns_and_is_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            routes = base_routes()
            routes[('GET', PIPELINE)] = result(PIPELINE, status=403, payload={'reason': 'forbidden'})
            client = FakeHttpClient(routes)
            report = run_probe(root, client)
            self.assertEqual('WARN', report['status'])
            self.assertEqual(0, report['exitCode'])
            self.assertEqual('WARN', check(report, 'searchBraveReadiness')['status'])
            self.assertEqual(1, client.gets.count(PIPELINE))

    def test_brave_missing_degrades_but_web_fallback_does_not_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            routes = base_routes()
            routes[('GET', PIPELINE)] = result(PIPELINE, payload=pipeline_payload(brave_ready=False, any_ready=True))
            report = run_probe(root, FakeHttpClient(routes))
            row = check(report, 'searchBraveReadiness')
            self.assertEqual('WARN', row['status'])
            self.assertFalse(row['details']['braveReady'])
            self.assertIn('naver', row['details']['providersReady'])
            self.assertEqual('WARN', report['status'])

    def test_no_enabled_search_provider_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            routes = base_routes()
            routes[('GET', PIPELINE)] = result(PIPELINE, payload=pipeline_payload(brave_ready=False, any_ready=False))
            report = run_probe(root, FakeHttpClient(routes))
            self.assertEqual('FAIL', check(report, 'searchBraveReadiness')['status'])
            self.assertEqual('FAIL', report['status'])

    def test_model_catalog_requires_oauth_and_ollama(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            routes = base_routes()
            routes[('GET', MODELS)] = result(MODELS, payload=model_rows(include_ollama=False))
            report = run_probe(root, FakeHttpClient(routes))
            row = check(report, 'modelAvailability')
            self.assertEqual('FAIL', row['status'])
            self.assertEqual(0, row['details']['ollamaSelectableCount'])
            self.assertEqual('FAIL', report['status'])

    def test_central_pid_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            write_json(root, 'run/g2-runtime/transaction.json', {
                'phase': 'complete',
                'pid': 9999,
                'release': 'run/g2-runtime/releases/boot-1',
            })
            report = run_probe(root, FakeHttpClient(base_routes()))
            row = check(report, 'centralDeployState')
            self.assertEqual('FAIL', row['status'])
            self.assertIn('pid_mismatch', row['details']['failures'])

    def test_central_promote_last_result_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            write_json(root, 'run/g2-runtime/last-result.json', {
                'action': 'promote',
                'status': 'PASS',
                'result': {
                    'promoted': True,
                    'release': 'boot-1',
                    'pid': 1234,
                    'health': {'http': 200, 'status': 'UP'},
                },
            })
            report = run_probe(root, FakeHttpClient(base_routes()))
            row = check(report, 'centralDeployState')
            self.assertEqual('PASS', row['status'])
            self.assertEqual([], row['details']['failures'])

    def test_autorefresh_stale_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            write_json(root, 'var/chat-vibe-refresh/automatic/last-tick.json', {
                'status': 'IDLE',
                'target': 'main',
                'checkedAtEpoch': NOW - 2000,
                'deploymentPath': 'central-cycle',
            })
            write_json(root, 'var/chat-vibe-refresh/automatic/last-tick-dev.json', {
                'status': 'IDLE',
                'target': 'dev',
                'checkedAtEpoch': NOW - 2000,
                'deploymentPath': 'central-cycle',
            })
            report = run_probe(root, FakeHttpClient(base_routes()))
            self.assertEqual('FAIL', check(report, 'autorefreshState')['status'])
            self.assertEqual('FAIL', report['status'])

    def test_chat_smoke_proves_model_trace_without_answer_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            routes = base_routes()
            secret_answer = 'OK Bearer abcdef1234567890'
            routes[('POST', CHAT_SYNC)] = result(CHAT_SYNC, payload={
                'content': secret_answer,
                'sessionId': 77,
                'modelUsed': 'chatgpt-oauth:gpt-6.2-sol',
                'ragUsed': False,
                'traceTurnId': 44,
                'evidence': [{'title': 'redacted-fixture'}],
                'generationTermination': {'status': 'complete', 'finishReason': 'stop', 'hasText': True},
            })
            config = make_config(root, with_chat_smoke=True)
            client = FakeHttpClient(routes)
            report = run_probe(root, client, config)
            row = check(report, 'chatSmoke')
            self.assertEqual('PASS', row['status'])
            self.assertTrue(row['details']['traceTurnIdPresent'])
            self.assertTrue(row['details']['modelUsedMatchesRequested'])
            self.assertEqual(1, len(client.posts))
            url, payload = client.posts[0]
            self.assertEqual(CHAT_SYNC, url)
            self.assertEqual('chatgpt-oauth:gpt-6.2-sol', payload['model'])
            self.assertTrue(payload['useWebSearch'])
            raw = (root / 'var' / 'post-boot-recovery' / 'chat-readiness.json').read_text(encoding='utf-8')
            self.assertNotIn(secret_answer, raw)
            self.assertNotIn('abcdef1234567890', raw)

    def test_public_chat_missing_marker_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            routes = base_routes()
            routes[('GET', PUBLIC_CHAT)] = result(PUBLIC_CHAT, raw=page_html(include_send=False))
            report = run_probe(root, FakeHttpClient(routes))
            row = check(report, 'publicChatPage')
            self.assertEqual('FAIL', row['status'])
            self.assertEqual(['sendBtn'], row['details']['missingMarkers'])

    def test_trace_route_shape_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            routes = base_routes()
            bad = heartbeat('build-1', trace_route='https://evil.example/trace')
            routes[('GET', LOCAL_HEARTBEAT)] = result(LOCAL_HEARTBEAT, payload=bad)
            routes[('GET', PUBLIC_HEARTBEAT)] = result(PUBLIC_HEARTBEAT, payload=bad)
            report = run_probe(root, FakeHttpClient(routes))
            row = check(report, 'traceCapability')
            self.assertEqual('FAIL', row['status'])
            self.assertFalse(row['details']['capability'])

    def test_cli_accepts_autorefresh_age_and_chat_smoke_flags(self):
        args = mod.parse_args([
            '--root', str(ROOT),
            '--max-autorefresh-age-seconds', '900',
            '--with-chat-smoke',
            '--chat-smoke-no-web',
            '--probe-trace-routes',
        ])
        config = mod.config_from_args(args)
        self.assertEqual(900.0, config.max_autorefresh_age_seconds)
        self.assertTrue(config.with_chat_smoke)
        self.assertFalse(config.chat_smoke_web_search)
        self.assertTrue(config.probe_trace_routes)


if __name__ == '__main__':
    unittest.main()
