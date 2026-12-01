#!/usr/bin/env python3
"""Post-boot /chat readiness probe for demo-1.

The probe is read-only against the running services.  It never reads credential
files, never retries 401/403/429 responses, and stores only redacted counts,
hashes, statuses, and fixed route metadata.  A live model call is made only
when --with-chat-smoke is explicitly requested.

Exit contract: 0 = PASS/WARN (see JSON for degraded evidence), 2 = usage,
3 = FAIL.  The default report path is var/post-boot-recovery/chat-readiness.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCHEMA = 'awx.post-boot-chat-readiness.v1'
PASS = 'PASS'
WARN = 'WARN'
FAIL = 'FAIL'
NOT_RUN = 'NOT_RUN'
STATUS_ORDER = {PASS: 0, NOT_RUN: 0, WARN: 1, FAIL: 2}
MAX_HTTP_BODY_BYTES = 4 * 1024 * 1024
BUILD_ID_RE = re.compile(r'^[A-Za-z0-9._-]{1,128}$')
TRACE_ROUTE_RE = re.compile(r'^/api/diagnostics/trace/[A-Za-z0-9_./:-]{1,150}$')
SECRET_KEY_RE = re.compile(
    r'(api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|cookie|'
    r'credential|password|secret|client[_-]?secret|bearer)', re.IGNORECASE)
SECRET_VALUE_PATTERNS = (
    re.compile(r'Bearer\s+[A-Za-z0-9._~+-]{8,}', re.IGNORECASE),
    re.compile(r'\bsk-[A-Za-z0-9_-]{8,}\b'),
    re.compile(r'\bghp_[A-Za-z0-9_]{8,}\b'),
    re.compile(r'\bxox[baprs]-[A-Za-z0-9-]{8,}\b'),
    re.compile(r'\bAKIA[0-9A-Z]{12,}\b'),
)
SECRET_QUERY_RE = re.compile(
    r'([?&](?:token|key|sig|signature|auth|code|secret|password)=)[^\s&"\'<>]+',
    re.IGNORECASE)


def redact_text(value: Any, limit: int = 300) -> str:
    text = '' if value is None else str(value)
    text = SECRET_QUERY_RE.sub(r'\1<redacted>', text)
    for pattern in SECRET_VALUE_PATTERNS:
        text = pattern.sub('<redacted>', text)
    return text[:max(0, limit)]


def redact_obj(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            key_text = str(key)
            safe_scalar = item is None or isinstance(item, (bool, int, float))
            if SECRET_KEY_RE.search(key_text) and not safe_scalar:
                out[key_text] = '<redacted>'
            else:
                out[key_text] = redact_obj(item)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_obj(item) for item in value]
    return value


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_url(raw: str) -> str:
    try:
        parts = urllib.parse.urlsplit(raw)
        host = parts.hostname or ''
        if parts.port is not None:
            default = 443 if parts.scheme == 'https' else 80
            if parts.port != default:
                host = f'{host}:{parts.port}'
        return urllib.parse.urlunsplit((parts.scheme, host, parts.path or '/', '', ''))
    except Exception:
        return '<invalid-url>'


def api_url(chat_url: str, path: str) -> str:
    parts = urllib.parse.urlsplit(chat_url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, '', ''))


def json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


@dataclass
class HttpResult:
    status: int | None
    headers: dict[str, str]
    body: bytes
    final_url: str
    elapsed_ms: int
    error: str | None = None
    body_truncated: bool = False


class UrlLibHttpClient:
    """Bounded standard-library HTTP client.  It performs exactly one attempt."""

    def get(self, url: str, timeout: float) -> HttpResult:
        request = urllib.request.Request(
            url,
            headers={'Cache-Control': 'no-cache', 'User-Agent': 'awx-postboot-chat-readiness/1'})
        return self._open(request, timeout)

    def post_json(self, url: str, payload: dict[str, Any], timeout: float) -> HttpResult:
        request = urllib.request.Request(
            url,
            data=json_bytes(payload),
            method='POST',
            headers={
                'Accept': 'application/json',
                'Cache-Control': 'no-cache',
                'Content-Type': 'application/json',
                'User-Agent': 'awx-postboot-chat-readiness/1',
            })
        return self._open(request, timeout)

    def _open(self, request: urllib.request.Request, timeout: float) -> HttpResult:
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(MAX_HTTP_BODY_BYTES + 1)
                truncated = len(body) > MAX_HTTP_BODY_BYTES
                return HttpResult(
                    status=int(response.status),
                    headers={str(k).lower(): str(v) for k, v in response.headers.items()},
                    body=body[:MAX_HTTP_BODY_BYTES],
                    final_url=response.geturl() or request.full_url,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    body_truncated=truncated)
        except urllib.error.HTTPError as error:
            try:
                body = error.read(MAX_HTTP_BODY_BYTES + 1)
            except Exception:
                body = b''
            truncated = len(body) > MAX_HTTP_BODY_BYTES
            return HttpResult(
                status=int(error.code),
                headers={str(k).lower(): str(v) for k, v in (error.headers or {}).items()},
                body=body[:MAX_HTTP_BODY_BYTES],
                final_url=error.geturl() or request.full_url,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                body_truncated=truncated)
        except Exception as error:
            return HttpResult(
                status=None,
                headers={},
                body=b'',
                final_url=request.full_url,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                error=f'{type(error).__name__}:{redact_text(error, 140)}')


def parse_json_body(result: HttpResult) -> tuple[Any | None, str | None]:
    if result.error:
        return None, 'transport_error'
    if result.body_truncated:
        return None, 'response_too_large'
    try:
        return json.loads(result.body.decode('utf-8')), None
    except Exception as error:
        return None, f'invalid_json:{type(error).__name__}'


def make_check(name: str, status: str, summary: str, **details: Any) -> dict[str, Any]:
    return {
        'name': name,
        'status': status,
        'summary': redact_text(summary, 220),
        'details': redact_obj(details),
    }


def worst_status(checks: list[dict[str, Any]]) -> str:
    status = PASS
    for row in checks:
        row_status = row.get('status')
        if row_status == NOT_RUN:
            continue
        if STATUS_ORDER.get(str(row_status), 2) > STATUS_ORDER[status]:
            status = str(row_status)
    return status


def status_counts(checks: list[dict[str, Any]]) -> dict[str, int]:
    counts = {PASS: 0, WARN: 0, FAIL: 0, NOT_RUN: 0}
    for row in checks:
        key = str(row.get('status') or FAIL)
        counts[key if key in counts else FAIL] += 1
    return counts


def extract_build_id(info: Any) -> str | None:
    if not isinstance(info, dict):
        return None
    paths = (
        ('awx', 'buildId'),
        ('build', 'awx', 'build', 'id'),
        ('build', 'awx', 'buildId'),
        ('build', 'buildId'),
        ('build', 'id'),
        ('buildId',),
    )
    for path in paths:
        current: Any = info
        for key in path:
            if not isinstance(current, dict):
                current = None
                break
            current = current.get(key)
        if isinstance(current, str) and current.strip():
            return current.strip()
    return None


def valid_build_id(value: Any) -> bool:
    return isinstance(value, str) and bool(BUILD_ID_RE.fullmatch(value)) and value.lower() != 'unknown'


def default_tls_probe(host: str, port: int, timeout: float) -> dict[str, Any]:
    with socket.create_connection((host, port), timeout=timeout) as raw:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
            cipher = tls.cipher() or (None, None, None)
            return {
                'ok': True,
                'protocol': tls.version(),
                'cipherName': cipher[0],
                'peerCertificatePresent': bool(tls.getpeercert()),
            }


def default_tcp_probe(host: str, port: int, timeout: float) -> dict[str, Any]:
    with socket.create_connection((host, port), timeout=timeout):
        return {'ok': True}


def check_chat_page(name: str, url: str, client: Any, timeout: float) -> dict[str, Any]:
    result = client.get(url, timeout)
    evidence = {
        'url': safe_url(url),
        'finalUrl': safe_url(result.final_url),
        'httpStatus': result.status,
        'elapsedMs': result.elapsed_ms,
        'contentType': result.headers.get('content-type', ''),
        'bytes': len(result.body),
        'bodySha256': sha256_bytes(result.body) if result.body else None,
        'transportError': result.error,
    }
    if result.error:
        return make_check(name, FAIL, 'chat page transport failed', **evidence)
    if result.status != 200:
        return make_check(name, FAIL, f'chat page returned HTTP {result.status}', **evidence)
    text = result.body.decode('utf-8', 'replace')
    markers = {
        'chatForm': 'id="chatForm"' in text,
        'messageInput': 'id="messageInput"' in text,
        'sendBtn': 'id="sendBtn"' in text,
    }
    missing = [key for key, present in markers.items() if not present]
    evidence['domMarkers'] = markers
    evidence['missingMarkers'] = missing
    if missing:
        return make_check(name, FAIL, 'chat page missing required DOM markers', **evidence)
    return make_check(name, PASS, 'chat page served with required DOM markers', **evidence)


def check_caddy_tls(public_url: str, tls_probe: Callable[..., dict[str, Any]],
                    tcp_probe: Callable[..., dict[str, Any]], timeout: float) -> dict[str, Any]:
    parts = urllib.parse.urlsplit(public_url)
    host = parts.hostname or ''
    port = parts.port or 443
    details: dict[str, Any] = {'host': host, 'port': port}
    if parts.scheme != 'https' or not host:
        return make_check('caddyTlsProxy', FAIL, 'public chat URL is not HTTPS', **details)
    try:
        tls = tls_probe(host, port, timeout)
        details['tls'] = tls
        tls_ok = bool(isinstance(tls, dict) and tls.get('ok'))
        tls_error = None
    except Exception as error:
        tls_ok = False
        tls_error = f'{type(error).__name__}:{redact_text(error, 140)}'
        details['tlsError'] = tls_error
    try:
        local_tcp = tcp_probe('127.0.0.1', 443, min(timeout, 3.0))
        details['loopbackTcp443'] = local_tcp
    except Exception as error:
        details['loopbackTcp443'] = {
            'ok': False,
            'errorType': type(error).__name__,
            'note': 'public TLS remains authoritative when hairpin/loopback differs',
        }
    if tls_ok:
        return make_check('caddyTlsProxy', PASS, 'public TLS handshake completed', **details)
    return make_check('caddyTlsProxy', FAIL, 'public TLS handshake failed', **details)


def check_actuator(actuator_base: str, client: Any, timeout: float) -> tuple[dict[str, Any], str | None, dict[str, Any], dict[str, Any]]:
    base = actuator_base.rstrip('/')
    health_result = client.get(base + '/health', timeout)
    health, health_error = parse_json_body(health_result)
    info_result = client.get(base + '/info', timeout)
    info, info_error = parse_json_body(info_result)
    health_status = health.get('status') if isinstance(health, dict) else None
    build_id = extract_build_id(info)
    details = {
        'health': {
            'url': safe_url(base + '/health'),
            'httpStatus': health_result.status,
            'elapsedMs': health_result.elapsed_ms,
            'status': health_status,
            'error': health_result.error or health_error,
        },
        'info': {
            'url': safe_url(base + '/info'),
            'httpStatus': info_result.status,
            'elapsedMs': info_result.elapsed_ms,
            'buildId': build_id,
            'buildIdValid': valid_build_id(build_id),
            'error': info_result.error or info_error,
        },
    }
    failures = []
    if health_result.status != 200 or health_status != 'UP':
        failures.append('health_not_up')
    if info_result.status != 200 or not valid_build_id(build_id):
        failures.append('build_id_unproven')
    if failures:
        return make_check('actuatorHealthInfo', FAIL, 'actuator readiness unproven: ' + ','.join(failures), **details), build_id, health if isinstance(health, dict) else {}, info if isinstance(info, dict) else {}
    return make_check('actuatorHealthInfo', PASS, 'actuator health UP and buildId proven', **details), build_id, health, info


def heartbeat_release(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    release = payload.get('runtimeRelease')
    return release if isinstance(release, dict) else {}


def check_heartbeat(name: str, url: str, expected_build_id: str | None,
                    client: Any, timeout: float) -> tuple[dict[str, Any], dict[str, Any]]:
    result = client.get(url, timeout)
    payload, parse_error = parse_json_body(result)
    payload = payload if isinstance(payload, dict) else {}
    release = heartbeat_release(payload)
    observed = release.get('buildId')
    build_match = valid_build_id(expected_build_id) and observed == expected_build_id
    status_band = payload.get('statusBand')
    details = {
        'url': safe_url(url),
        'httpStatus': result.status,
        'elapsedMs': result.elapsed_ms,
        'statusBand': status_band,
        'reasonCode': payload.get('reasonCode'),
        'runtimeRelease': {
            'buildId': observed,
            'tag': release.get('tag'),
            'classpathKind': release.get('classpathKind'),
        },
        'expectedBuildId': expected_build_id,
        'buildIdMatch': build_match,
        'error': result.error or parse_error,
    }
    if result.error or result.status != 200 or parse_error:
        return make_check(name, FAIL, 'heartbeat endpoint unavailable or invalid', **details), payload
    if not build_match:
        return make_check(name, FAIL, 'heartbeat runtimeRelease buildId does not match actuator info', **details), payload
    if status_band != 'OK':
        return make_check(name, WARN, 'heartbeat build matches but core status is degraded', **details), payload
    return make_check(name, PASS, 'heartbeat runtimeRelease matches actuator buildId', **details), payload


def preferred_oauth_model(models: list[Any]) -> str | None:
    values = [str(item) for item in models if isinstance(item, str)]
    for preferred in ('gpt-6.2-sol', 'gpt-6.1-sol', 'gpt-6-sol', 'gpt-5.6-sol'):
        if preferred in values:
            return preferred
    return values[0] if values else None


def check_model_catalog(chat_url: str, client: Any, timeout: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    url = api_url(chat_url, '/api/chat/models')
    result = client.get(url, timeout)
    payload, parse_error = parse_json_body(result)
    rows = payload if isinstance(payload, list) else []
    rows = [row for row in rows if isinstance(row, dict)]
    oauth_rows = [row for row in rows if str(row.get('id') or '').startswith('chatgpt-oauth:')]
    oauth_selectable = [row for row in oauth_rows if row.get('selectable') is True]
    ollama_rows = [row for row in rows if str(row.get('provider') or '').lower() == 'ollama'
                   or str(row.get('endpointId') or '') == 'local-default']
    ollama_selectable = [row for row in ollama_rows if row.get('selectable') is True]
    oauth_models = [str(row.get('modelId') or row.get('id', '').removeprefix('chatgpt-oauth:'))
                    for row in oauth_selectable]
    preferred = preferred_oauth_model(oauth_models)
    details = {
        'url': safe_url(url),
        'httpStatus': result.status,
        'elapsedMs': result.elapsed_ms,
        'rowCount': len(rows),
        'oauthCount': len(oauth_rows),
        'oauthSelectableCount': len(oauth_selectable),
        'ollamaCount': len(ollama_rows),
        'ollamaSelectableCount': len(ollama_selectable),
        'preferredOAuthModel': preferred,
        'preferredOAuthRoute': 'chatgpt-oauth:' + preferred if preferred else None,
        'error': result.error or parse_error,
    }
    if result.error or result.status != 200 or parse_error:
        return make_check('modelAvailability', FAIL, 'model catalog unavailable or invalid', **details), rows
    if not oauth_selectable or not ollama_selectable:
        missing = []
        if not oauth_selectable:
            missing.append('chatgpt_oauth_selectable_missing')
        if not ollama_selectable:
            missing.append('ollama_selectable_missing')
        return make_check('modelAvailability', FAIL, 'model availability unproven: ' + ','.join(missing), **details), rows
    return make_check('modelAvailability', PASS, 'ChatGPT OAuth and Ollama selectable models are available', **details), rows


def parse_time_value(value: Any) -> float | None:
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
        except ValueError:
            return None
    return None


def read_json_file(path: Path) -> tuple[Any | None, str | None]:
    try:
        return json.loads(path.read_text(encoding='utf-8')), None
    except FileNotFoundError:
        return None, 'missing'
    except Exception as error:
        return None, f'{type(error).__name__}:{redact_text(error, 120)}'


def check_oauth_local_state(root: Path, now_epoch: float, max_age_seconds: float = 6 * 3600) -> dict[str, Any]:
    keepalive_path = root / 'var' / 'chatgpt-oauth-keepalive.json'
    catalog_path = root / 'data' / 'agent-handoff' / 'chatgpt-oauth' / 'models.json'
    keepalive, keepalive_error = read_json_file(keepalive_path)
    catalog, catalog_error = read_json_file(catalog_path)
    keepalive = keepalive if isinstance(keepalive, dict) else {}
    catalog = catalog if isinstance(catalog, dict) else {}
    models = catalog.get('models') if isinstance(catalog.get('models'), list) else []
    preferred = preferred_oauth_model(models)
    keepalive_at = parse_time_value(keepalive.get('atUtc'))
    catalog_at = parse_time_value(catalog.get('syncedAtUtc') or catalog.get('catalog_fetched_at'))
    newest = max([value for value in (keepalive_at, catalog_at) if value is not None], default=None)
    age = None if newest is None else max(0.0, now_epoch - newest)
    details = {
        'keepalivePath': 'var/chatgpt-oauth-keepalive.json',
        'catalogPath': 'data/agent-handoff/chatgpt-oauth/models.json',
        'credentialFilesRead': False,
        'keepaliveStatus': keepalive.get('status'),
        'refreshSuppressed': keepalive.get('refreshSuppressed'),
        'catalogStatus': catalog.get('status'),
        'catalogCount': len(models),
        'preferredOAuthModel': preferred,
        'evidenceAgeSeconds': None if age is None else int(age),
        'keepaliveError': keepalive_error,
        'catalogError': catalog_error,
    }
    healthy = keepalive.get('status') == 'healthy' and keepalive.get('refreshSuppressed') is not True
    synced = catalog.get('status') == 'synced' and bool(models)
    fresh = age is not None and age <= max_age_seconds
    if healthy and synced and preferred and fresh:
        return make_check('chatgptOauthState', PASS, 'OAuth keepalive and model catalog are healthy', **details)
    return make_check('chatgptOauthState', WARN, 'OAuth file evidence is missing, stale, or degraded; endpoint catalog remains authoritative', **details)


def rows_by_key(rows: Any, key: str) -> dict[str, dict[str, Any]]:
    out = {}
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get(key), str):
                out[str(row.get(key)).lower()] = row
    return out


def truthy(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.lower() in ('true', '1', 'yes'))


def provider_ready(row: dict[str, Any] | None, runtime: dict[str, Any] | None) -> bool:
    configured = bool(row and (row.get('status') == 'OK' or truthy(row.get('hasKey'))))
    if runtime:
        return truthy(runtime.get('enabled')) and truthy(runtime.get('credentialPresent'))
    return configured


def check_search_readiness(chat_url: str, heartbeat: dict[str, Any], client: Any, timeout: float) -> dict[str, Any]:
    url = api_url(chat_url, '/agent/db-context/pipeline-health')
    result = client.get(url, timeout)
    payload, parse_error = parse_json_body(result)
    base_details = {
        'url': safe_url(url),
        'httpStatus': result.status,
        'elapsedMs': result.elapsed_ms,
        'heartbeatStatusBand': heartbeat.get('statusBand'),
        'heartbeatReasonCode': heartbeat.get('reasonCode'),
        'error': result.error or parse_error,
        'noRetryOnAuthOrQuota': True,
    }
    if result.error:
        return make_check('searchBraveReadiness', FAIL, 'pipeline health transport failed; search readiness unproven', **base_details)
    if result.status in (401, 403):
        return make_check('searchBraveReadiness', WARN, 'pipeline health requires operator/auth context; provider detail unproven without retry', **base_details)
    if result.status == 404:
        return make_check('searchBraveReadiness', WARN, 'pipeline health endpoint unavailable; provider detail unproven', **base_details)
    if result.status != 200:
        return make_check('searchBraveReadiness', FAIL, f'pipeline health returned HTTP {result.status}', **base_details)
    if parse_error or not isinstance(payload, dict):
        return make_check('searchBraveReadiness', FAIL, 'pipeline health JSON invalid', **base_details)

    configured = rows_by_key(payload.get('webProviders'), 'provider')
    runtime = rows_by_key(payload.get('providerStatus'), 'provider')
    provider_names = sorted(set(configured) | set(runtime))
    ready_providers = [name for name in provider_names if provider_ready(configured.get(name), runtime.get(name))]
    brave_ready = provider_ready(configured.get('brave'), runtime.get('brave'))
    provider_runtime = payload.get('providerRuntime') if isinstance(payload.get('providerRuntime'), dict) else {}
    cooldown_remaining = provider_runtime.get('maxBackoffRemainingMs')
    try:
        cooldown_remaining_ms = int(cooldown_remaining or 0)
    except (TypeError, ValueError):
        cooldown_remaining_ms = 0
    details = dict(base_details)
    details.update({
        'providersObserved': provider_names,
        'providersReady': ready_providers,
        'braveReady': brave_ready,
        'braveEnabled': truthy((runtime.get('brave') or {}).get('enabled')),
        'braveCredentialPresent': truthy((runtime.get('brave') or {}).get('credentialPresent')) or truthy((configured.get('brave') or {}).get('hasKey')),
        'providerRuntimeCooldownMs': cooldown_remaining_ms,
        'pipelineStatus': payload.get('status'),
        'pipelineReason': payload.get('reason'),
    })
    if brave_ready and ready_providers and cooldown_remaining_ms <= 0:
        return make_check('searchBraveReadiness', PASS, 'web search and Brave provider readiness proven', **details)
    if ready_providers:
        reason = 'brave provider not ready' if not brave_ready else 'provider cooldown active'
        return make_check('searchBraveReadiness', WARN, 'web search fallback is ready but ' + reason, **details)
    return make_check('searchBraveReadiness', FAIL, 'no enabled web search provider with credential evidence', **details)


def fixed_trace_route(value: Any) -> bool:
    return isinstance(value, str) and bool(TRACE_ROUTE_RE.fullmatch(value))


def check_trace_capability(chat_url: str, heartbeat: dict[str, Any], client: Any,
                           timeout: float, probe_routes: bool) -> dict[str, Any]:
    trace = heartbeat.get('traceMemory') if isinstance(heartbeat.get('traceMemory'), dict) else {}
    harmony = heartbeat.get('chatHarmony') if isinstance(heartbeat.get('chatHarmony'), dict) else {}
    routes = {
        'traceMemoryHtml': trace.get('latestTraceRoute'),
        'traceMemoryCheckpoints': trace.get('latestCheckpointJsonRoute'),
        'chatHarmonyHtml': harmony.get('latestTraceRoute'),
    }
    route_valid = {key: fixed_trace_route(value) for key, value in routes.items()}
    capability = all(route_valid.values())
    observed = trace.get('status') == 'OK' or str(trace.get('latestStage') or 'unknown') not in ('', 'unknown')
    details: dict[str, Any] = {
        'capability': capability,
        'routeValid': route_valid,
        'routes': routes,
        'traceMemoryStatus': trace.get('status'),
        'chatHarmonyStatus': harmony.get('status'),
        'postBootAnswerTraceObserved': bool(observed),
    }
    probe_failures = []
    if probe_routes and capability:
        probes = {}
        for key, route in routes.items():
            url = api_url(chat_url, str(route))
            result = client.get(url, min(timeout, 5.0))
            reachable = result.status in (200, 401, 403)
            probes[key] = {
                'httpStatus': result.status,
                'reachableOrAuthHeld': reachable,
                'elapsedMs': result.elapsed_ms,
                'transportError': result.error,
            }
            if result.error or not reachable:
                probe_failures.append(key)
        details['routeProbes'] = probes
    if not capability:
        return make_check('traceCapability', FAIL, 'heartbeat does not expose fixed trace capability routes', **details)
    if probe_failures:
        return make_check('traceCapability', WARN, 'trace routes exposed but probe was not reachable: ' + ','.join(probe_failures), **details)
    summary = 'trace capability routes exposed'
    if not observed:
        summary += '; no post-boot answer trace observed yet'
    return make_check('traceCapability', PASS, summary, **details)


def json_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def int_or_none(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def check_central_deploy(root: Path, expected_build_id: str | None) -> dict[str, Any]:
    rels = {
        'main': Path('run/g2-runtime/main.json'),
        'current': Path('run/g2-runtime/current.json'),
        'transaction': Path('run/g2-runtime/transaction.json'),
        'lastResult': Path('run/g2-runtime/last-result.json'),
    }
    docs: dict[str, dict[str, Any]] = {}
    errors = {}
    for key, rel in rels.items():
        value, error = read_json_file(root / rel)
        docs[key] = json_dict(value)
        errors[key] = error
    main = docs['main']
    current = docs['current']
    transaction = docs['transaction']
    last_result = docs['lastResult']
    browser = json_dict(main.get('browserVerify')) or json_dict(json_dict(current.get('promotionProof')).get('browserVerify'))
    main_checks = json_dict(main.get('checks'))
    aggregate = json_dict(main_checks.get('aggregateHealth'))
    result = json_dict(last_result.get('result'))
    pids = {
        'main': int_or_none(main.get('pid')),
        'current': int_or_none(current.get('pid')),
        'transaction': int_or_none(transaction.get('pid')),
        'lastResult': int_or_none(result.get('pid')),
    }
    observed_pids = {key: value for key, value in pids.items() if value is not None}
    pid_consistent = len(set(observed_pids.values())) <= 1 and bool(observed_pids)
    current_id = current.get('id') or (Path(str(current.get('release') or '')).name if current.get('release') else None)
    release_names = {
        'main': Path(str(main.get('release') or '')).name if main.get('release') else None,
        'transaction': Path(str(transaction.get('release') or '')).name if transaction.get('release') else None,
        'current': current_id,
    }
    observed_releases = {key: value for key, value in release_names.items() if value}
    release_consistent = len(set(observed_releases.values())) <= 1 and bool(current_id)
    failures = []
    warnings = []
    if any(errors.values()):
        failures.append('state_file_missing_or_invalid')
    if main.get('ready') is not True:
        failures.append('main_not_ready')
    if aggregate.get('status') != 'UP':
        failures.append('aggregate_health_not_up')
    if transaction.get('phase') != 'complete':
        failures.append('transaction_not_complete')
    manage_running_pass = (
        last_result.get('status') == 'PASS'
        and (
            result.get('running') is True
            or (
                last_result.get('action') == 'promote'
                and result.get('promoted') is True
                and json_dict(result.get('health')).get('status') == 'UP'
            )
        )
    )
    if not manage_running_pass:
        failures.append('last_manage_result_not_running_pass')
    if not pid_consistent:
        failures.append('pid_mismatch')
    if not release_consistent:
        failures.append('release_mismatch')
    if not browser:
        warnings.append('browser_verify_proof_missing')
    else:
        if browser.get('verdict') != 'PASS':
            failures.append('browser_verify_not_pass')
        if browser.get('fresh') is False:
            failures.append('browser_verify_stale')
        proof_build = browser.get('buildId')
        if valid_build_id(proof_build) and valid_build_id(expected_build_id) and proof_build != expected_build_id:
            failures.append('browser_verify_build_mismatch')
    details = {
        'files': {key: str(value).replace('\\', '/') for key, value in rels.items()},
        'fileErrors': errors,
        'ready': main.get('ready'),
        'aggregateHealth': {'http': aggregate.get('http'), 'status': aggregate.get('status')},
        'browserVerify': {
            'verdict': browser.get('verdict'),
            'fresh': browser.get('fresh'),
            'buildId': browser.get('buildId'),
            'exitCode': browser.get('exitCode'),
        },
        'expectedBuildId': expected_build_id,
        'pids': pids,
        'pidConsistent': pid_consistent,
        'releaseNames': release_names,
        'releaseConsistent': release_consistent,
        'transactionPhase': transaction.get('phase'),
        'lastResultStatus': last_result.get('status'),
        'failures': failures,
        'warnings': warnings,
    }
    if failures:
        return make_check('centralDeployState', FAIL, 'central deploy state unproven: ' + ','.join(failures), **details)
    if warnings:
        return make_check('centralDeployState', WARN, 'central deploy running but proof is incomplete: ' + ','.join(warnings), **details)
    return make_check('centralDeployState', PASS, 'central deploy state is current, running, and browser-proven', **details)


def check_autorefresh_state(root: Path, now_epoch: float, max_age_seconds: float) -> dict[str, Any]:
    base = Path('var/chat-vibe-refresh/automatic')
    ticks = {}
    errors = {}
    for key, filename in (('main', 'last-tick.json'), ('dev', 'last-tick-dev.json')):
        value, error = read_json_file(root / base / filename)
        ticks[key] = json_dict(value)
        errors[key] = error
    completed, completed_error = read_json_file(root / base / 'last-completed.json')
    completed = json_dict(completed)
    tick_details = {}
    fresh_ticks = []
    bad_ticks = []
    wrong_path = []
    for key, tick in ticks.items():
        checked = parse_time_value(tick.get('checkedAtEpoch'))
        age = None if checked is None else max(0.0, now_epoch - checked)
        status = str(tick.get('status') or '')
        deployment_path = tick.get('deploymentPath')
        if checked is not None and age is not None and age <= max_age_seconds and status.upper() not in ('FAIL', 'ERROR', 'CRASH', 'DOWN'):
            fresh_ticks.append(key)
        if status.upper() in ('FAIL', 'ERROR', 'CRASH', 'DOWN'):
            bad_ticks.append(key)
        if deployment_path not in (None, 'central-cycle'):
            wrong_path.append(key)
        tick_details[key] = {
            'status': status or None,
            'target': tick.get('target'),
            'deploymentPath': deployment_path,
            'checkedAtEpoch': checked,
            'ageSeconds': None if age is None else int(age),
            'changedFiles': tick.get('changedFiles'),
            'error': errors[key],
        }
    details = {
        'ticks': tick_details,
        'freshTicks': fresh_ticks,
        'maxAgeSeconds': int(max_age_seconds),
        'lastCompleted': {
            'status': completed.get('status'),
            'reason': completed.get('reason'),
            'target': completed.get('target'),
            'error': completed_error,
        },
    }
    if bad_ticks or wrong_path:
        return make_check('autorefreshState', FAIL, 'autorefresh tick reports failure or wrong deployment path', **details)
    if not fresh_ticks:
        return make_check('autorefreshState', FAIL, 'no fresh central-cycle autorefresh tick evidence', **details)
    return make_check('autorefreshState', PASS, 'central autorefresh tick evidence is fresh', **details)


def check_chat_smoke(chat_url: str, client: Any, timeout: float, enabled: bool,
                     model: str, use_web_search: bool) -> dict[str, Any]:
    if not enabled:
        return make_check('chatSmoke', NOT_RUN, 'live chat smoke not requested')
    url = api_url(chat_url, '/api/chat/sync')
    payload = {
        'message': 'post-boot readiness probe: answer exactly OK',
        'model': model,
        'modelSelectionMode': 'strict',
        'strictModelSelection': True,
        'useRag': False,
        'useWebSearch': bool(use_web_search),
        'searchMode': 'AUTO',
        'executionMode': 'AUTO',
        'responseLength': 'short',
        'maxTokens': 128,
    }
    result = client.post_json(url, payload, timeout)
    body, parse_error = parse_json_body(result)
    body = body if isinstance(body, dict) else {}
    termination = json_dict(body.get('generationTermination'))
    content = body.get('content') if isinstance(body.get('content'), str) else ''
    model_used = body.get('modelUsed') if isinstance(body.get('modelUsed'), str) else ''
    trace_turn_id = int_or_none(body.get('traceTurnId'))
    evidence_count = len(body.get('evidence')) if isinstance(body.get('evidence'), list) else 0
    details = {
        'url': safe_url(url),
        'httpStatus': result.status,
        'elapsedMs': result.elapsed_ms,
        'requestedModel': model,
        'webSearchRequested': bool(use_web_search),
        'responseContentLength': len(content.strip()),
        'contentStored': False,
        'modelUsedPresent': bool(model_used.strip()),
        'modelUsedMatchesRequested': model_used.strip() == model,
        'modelUsedHash12': hashlib.sha256(model_used.encode('utf-8')).hexdigest()[:12] if model_used else None,
        'traceTurnIdPresent': trace_turn_id is not None,
        'evidenceCount': evidence_count,
        'generationTermination': {
            'status': termination.get('status'),
            'reason': termination.get('reason'),
            'finishReason': termination.get('finishReason'),
            'partial': termination.get('partial'),
            'hasText': termination.get('hasText'),
        },
        'error': result.error or parse_error,
    }
    if result.error or result.status != 200 or parse_error:
        return make_check('chatSmoke', FAIL, 'chat smoke call failed', **details)
    if not content.strip() or not model_used.strip() or trace_turn_id is None:
        return make_check('chatSmoke', FAIL, 'chat smoke did not prove answer, model, and traceTurnId', **details)
    if termination.get('status') in ('incomplete', 'partial'):
        return make_check('chatSmoke', WARN, 'chat smoke answered but generation was incomplete', **details)
    return make_check('chatSmoke', PASS, 'chat smoke proved model call and traceTurnId without storing answer text', **details)


@dataclass
class ReadinessConfig:
    root: Path
    out: Path
    public_url: str = 'https://abandonwareai.kro.kr/chat'
    local_chat_url: str = 'http://127.0.0.1:18180/chat'
    actuator_base: str = 'http://127.0.0.1:18181/actuator'
    timeout: float = 8.0
    max_autorefresh_age_seconds: float = 15 * 60
    probe_trace_routes: bool = False
    with_chat_smoke: bool = False
    chat_smoke_model: str = 'chatgpt-oauth:gpt-6.2-sol'
    chat_smoke_web_search: bool = True


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f'.tmp-{os.getpid()}')
    with temp.open('w', encoding='utf-8', newline='\n') as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write('\n')
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def run_readiness(config: ReadinessConfig, client: Any | None = None,
                  tls_probe: Callable[..., dict[str, Any]] | None = None,
                  tcp_probe: Callable[..., dict[str, Any]] | None = None,
                  now_epoch: float | None = None) -> dict[str, Any]:
    started = time.monotonic()
    now = time.time() if now_epoch is None else float(now_epoch)
    http = client or UrlLibHttpClient()
    tls = tls_probe or default_tls_probe
    tcp = tcp_probe or default_tcp_probe
    timeout = float(config.timeout)
    checks: list[dict[str, Any]] = []

    checks.append(check_chat_page('publicChatPage', config.public_url, http, timeout))
    checks.append(check_caddy_tls(config.public_url, tls, tcp, timeout))
    checks.append(check_chat_page('localChatPage', config.local_chat_url, http, timeout))

    actuator_check, build_id, _health, _info = check_actuator(config.actuator_base, http, timeout)
    checks.append(actuator_check)

    heartbeat_url = api_url(config.local_chat_url, '/api/chat/ui-heartbeat')
    heartbeat_check, heartbeat = check_heartbeat('localUiHeartbeat', heartbeat_url, build_id, http, timeout)
    checks.append(heartbeat_check)

    public_heartbeat_url = api_url(config.public_url, '/api/chat/ui-heartbeat')
    public_heartbeat_check, public_heartbeat = check_heartbeat('publicUiHeartbeat', public_heartbeat_url, build_id, http, timeout)
    checks.append(public_heartbeat_check)
    if not heartbeat and public_heartbeat:
        heartbeat = public_heartbeat

    model_check, _rows = check_model_catalog(config.local_chat_url, http, timeout)
    checks.append(model_check)
    checks.append(check_oauth_local_state(config.root, now))
    checks.append(check_search_readiness(config.local_chat_url, heartbeat, http, timeout))
    checks.append(check_trace_capability(config.local_chat_url, heartbeat, http, timeout, config.probe_trace_routes))
    checks.append(check_central_deploy(config.root, build_id))
    checks.append(check_autorefresh_state(config.root, now, config.max_autorefresh_age_seconds))
    checks.append(check_chat_smoke(config.local_chat_url, http, timeout, config.with_chat_smoke,
                                   config.chat_smoke_model, config.chat_smoke_web_search))

    overall = worst_status(checks)
    exit_code = 3 if overall == FAIL else 0
    generated = datetime.fromtimestamp(now, timezone.utc).isoformat().replace('+00:00', 'Z')
    report = {
        'schemaVersion': SCHEMA,
        'generatedAtUtc': generated,
        'status': overall,
        'exitCode': exit_code,
        'durationMs': int((time.monotonic() - started) * 1000),
        'targets': {
            'publicChat': safe_url(config.public_url),
            'localChat': safe_url(config.local_chat_url),
            'actuatorBase': safe_url(config.actuator_base),
            'report': str(config.out).replace('\\', '/'),
        },
        'policy': {
            'readOnly': True,
            'credentialFilesRead': False,
            'retriedAuthOrQuota': False,
            'chatSmokeExplicitOnly': True,
            'chatSmokeRequested': bool(config.with_chat_smoke),
        },
        'summary': status_counts(checks),
        'checks': checks,
    }
    redacted = redact_obj(report)
    atomic_write_json(config.out, redacted)
    return redacted


def positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError('must be a number') from error
    if number < 1.0 or number > 120.0:
        raise argparse.ArgumentTypeError('must be between 1 and 120 seconds')
    return number


def positive_age_seconds(value: str) -> float:
    try:
        number = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError('must be a number') from error
    if number < 30.0 or number > 24 * 3600.0:
        raise argparse.ArgumentTypeError('must be between 30 seconds and 24 hours')
    return number


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    default_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description='post-boot public/local /chat readiness probe')
    parser.add_argument('--root', default=str(default_root))
    parser.add_argument('--out', default=None)
    parser.add_argument('--public-url', default='https://abandonwareai.kro.kr/chat')
    parser.add_argument('--local-chat-url', default='http://127.0.0.1:18180/chat')
    parser.add_argument('--actuator-base', default='http://127.0.0.1:18181/actuator')
    parser.add_argument('--timeout', type=positive_float, default=8.0)
    parser.add_argument('--max-autorefresh-age-seconds', type=positive_age_seconds, default=15 * 60)
    parser.add_argument('--probe-trace-routes', action='store_true')
    parser.add_argument('--with-chat-smoke', action='store_true')
    parser.add_argument('--chat-smoke-model', default='chatgpt-oauth:gpt-6.2-sol')
    parser.add_argument('--chat-smoke-no-web', action='store_true')
    return parser.parse_args(argv)


def config_from_args(args: argparse.Namespace) -> ReadinessConfig:
    root = Path(args.root).resolve()
    out = Path(args.out).resolve() if args.out else root / 'var' / 'post-boot-recovery' / 'chat-readiness.json'
    return ReadinessConfig(
        root=root,
        out=out,
        public_url=args.public_url,
        local_chat_url=args.local_chat_url,
        actuator_base=args.actuator_base,
        timeout=float(args.timeout),
        max_autorefresh_age_seconds=float(args.max_autorefresh_age_seconds),
        probe_trace_routes=bool(args.probe_trace_routes),
        with_chat_smoke=bool(args.with_chat_smoke),
        chat_smoke_model=args.chat_smoke_model,
        chat_smoke_web_search=not bool(args.chat_smoke_no_web),
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = config_from_args(args)
    report = run_readiness(config)
    print(json.dumps({
        'schemaVersion': SCHEMA,
        'status': report['status'],
        'exitCode': report['exitCode'],
        'report': str(config.out).replace('\\', '/'),
        'summary': report['summary'],
    }, ensure_ascii=False, sort_keys=True))
    return int(report['exitCode'])


if __name__ == '__main__':
    sys.exit(main())
