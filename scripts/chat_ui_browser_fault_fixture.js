'use strict';

const http = require('node:http');
const crypto = require('node:crypto');
const { once } = require('node:events');

const FIXTURE_HOST = '127.0.0.1';
const ALLOWED_SCENARIOS = new Set(['error-late', 'cancel-late']);
const FAULT_MARKERS = {
  initial: 'synthetic_before_cancel',
  errorLateToken: 'late_synthetic_token',
  errorLateFinal: 'late_synthetic_final',
  cancelLateFinal: 'synthetic_cancel_late__',
};
const SAFE_PROXY_PATHS = new Set([
  '/chat-ui',
  '/css/chat-style.css',
  '/css/chat-display-bridge.css',
  '/css/chat-trace.css',
  '/js/fetch-wrapper.js',
  '/js/brain-state-ui.js',
  '/js/chat.js',
  '/js/image-jobs-ui.js',
  '/js/chat-display-bridge.js',
  '/js/chat-model-picker.js',
  '/js/chat-settings-bridge.js',
  '/js/chat-answer-renderer.js',
  '/js/chat-trace-ui.js',
  '/js/chat-trace-dock.js',
  '/js/vendor/chat/marked-18.0.14.min.js',
  '/js/vendor/chat/dompurify-3.4.15.min.js',
  '/js/vendor/chat/katex-0.18.7.min.js',
  '/assets/interview/interview-core.js',
  '/api/chat/ui-heartbeat',
  '/api/chat/models',
  '/api/chat/sessions',
  '/api/settings/preferences',
  '/agent/db-context/pipeline-health',
]);
const HOP_BY_HOP_HEADERS = new Set([
  'connection',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
]);

function sseEvent(name, payload) {
  return `event: ${name}\ndata: ${JSON.stringify(payload)}\n\n`;
}

function safeResponseHeaders(headers) {
  return Object.fromEntries(Object.entries(headers)
    .filter(([name]) => !HOP_BY_HOP_HEADERS.has(name.toLowerCase())));
}

function createFaultFixture({
  targetHost = FIXTURE_HOST,
  targetPort,
  scenario = 'error-late',
  lateDelayMs = 75,
} = {}) {
  if (targetPort !== null && (!Number.isInteger(targetPort) || targetPort <= 0 || targetPort > 65535)) {
    throw new TypeError('targetPort must be a valid TCP port');
  }
  if (targetHost !== FIXTURE_HOST && targetHost !== 'localhost') {
    throw new TypeError('targetHost must be loopback');
  }
  if (!ALLOWED_SCENARIOS.has(scenario)) {
    throw new TypeError(`unsupported scenario: ${scenario}`);
  }
  const streams = new Map();
  const observation = { streams: [], cancels: [] };
  const now = () => performance.timeOrigin + performance.now();
  const server = http.createServer((request, response) => {
    const requestUrl = new URL(request.url || '/', `http://${FIXTURE_HOST}`);

    if (request.method === 'POST'
        && requestUrl.pathname === '/api/chat/stream'
        && scenario === 'error-late') {
      request.resume();
      response.writeHead(200, {
        'content-type': 'text/event-stream; charset=utf-8',
        'cache-control': 'no-cache',
        connection: 'keep-alive',
      });
      const stream = observeStream(response);
      writeFrame(response, stream, 'error', { type: 'error', data: 'synthetic_failure' });
      scheduleLate(response, stream, FAULT_MARKERS.errorLateFinal, FAULT_MARKERS.errorLateToken);
      return;
    }

    if (request.method === 'POST'
        && requestUrl.pathname === '/api/chat/stream'
        && scenario === 'cancel-late') {
      request.resume();
      response.writeHead(200, {
        'content-type': 'text/event-stream; charset=utf-8',
        'cache-control': 'no-cache',
        connection: 'keep-alive',
      });
      const stream = observeStream(response);
      writeFrame(response, stream, 'session', {
        type: 'session',
        sessionId: 424242,
        runToken: 'synthetic-run',
      });
      writeFrame(response, stream, 'token', { type: 'token', data: FAULT_MARKERS.initial });
      return;
    }

    if (request.method === 'POST'
        && requestUrl.pathname === '/api/chat/cancel'
        && scenario === 'cancel-late') {
      request.resume();
      observation.cancels.push({ at: now(), status: 200 });
      response.writeHead(200, { 'content-type': 'application/json; charset=utf-8' });
      response.end(JSON.stringify({ ok: true, cancelled: true, fixture: true }));
      for (const [streamResponse, stream] of streams) {
        scheduleLate(streamResponse, stream, FAULT_MARKERS.cancelLateFinal);
      }
      return;
    }

    if (targetPort === null || request.method !== 'GET' || !SAFE_PROXY_PATHS.has(requestUrl.pathname)) {
      request.resume();
      response.writeHead(404, { 'content-type': 'application/json; charset=utf-8' });
      response.end(JSON.stringify({ error: 'fixture_route_not_allowed' }));
      return;
    }

    const upstreamRequest = http.request({
      host: targetHost,
      port: targetPort,
      path: request.url,
      method: 'GET',
    }, (upstreamResponse) => {
      const headers = safeResponseHeaders(upstreamResponse.headers);
      if (requestUrl.pathname !== '/js/chat.js') {
        response.writeHead(upstreamResponse.statusCode || 502, headers);
        upstreamResponse.pipe(response);
        return;
      }

      const chunks = [];
      upstreamResponse.on('data', (chunk) => chunks.push(chunk));
      upstreamResponse.on('end', () => {
        const body = Buffer.concat(chunks);
        headers['content-length'] = String(body.length);
        headers['x-awx-asset-sha256'] = crypto.createHash('sha256').update(body).digest('hex');
        response.writeHead(upstreamResponse.statusCode || 502, headers);
        response.end(body);
      });
    });
    upstreamRequest.once('error', () => {
      if (response.headersSent) {
        response.destroy();
        return;
      }
      response.writeHead(502, { 'content-type': 'application/json; charset=utf-8' });
      response.end(JSON.stringify({ error: 'fixture_upstream_unavailable' }));
    });
    upstreamRequest.end();
  });

  function completeIfObserved() {
    if (observation.streams.length && observation.streams.every(s => s.closedAt && s.late))
      server.emit('faultObservationComplete');
  }

  function observeStream(response) {
    const stream = { status: response.statusCode, openedAt: now(), frames: [] };
    streams.set(response, stream);
    observation.streams.push(stream);
    response.once('close', () => {
      stream.closedAt = now();
      stream.termination = response.writableFinished ? 'server-ended' : 'client-closed';
      completeIfObserved();
    });
    return stream;
  }

  function writeFrame(response, stream, type, payload, terminal = false) {
    stream.frames.push({ type, at: now() });
    const frame = sseEvent(type, payload);
    if (terminal) response.end(frame);
    else response.write(frame);
  }

  function scheduleLate(response, stream, final, token) {
    if (stream.lateScheduled) return;
    stream.lateScheduled = true;
    setTimeout(() => {
      const closed = response.destroyed || response.writableEnded;
      stream.late = { at: now(), disposition: closed ? 'closed-before-late' : 'written-to-stream' };
      if (!closed) {
        if (token) writeFrame(response, stream, 'token', { type: 'token', data: token });
        writeFrame(response, stream, 'final', { type: 'final', data: final }, true);
      }
      completeIfObserved();
    }, Math.max(0, lateDelayMs));
  }

  server.observation = observation;
  server.waitForObservation = async () => {
    if (observation.streams.length && observation.streams.every(s => s.closedAt && s.late)) return;
    await once(server, 'faultObservationComplete', { signal: AbortSignal.timeout(5000) });
  };
  return server;
}

function readArg(args, name, fallback) {
  const index = args.indexOf(name);
  return index >= 0 && index + 1 < args.length ? args[index + 1] : fallback;
}

function main(args = process.argv.slice(2)) {
  const listenPort = Number.parseInt(readArg(args, '--listen-port', ''), 10);
  const targetPort = Number.parseInt(readArg(args, '--target-port', ''), 10);
  const scenario = readArg(args, '--scenario', 'error-late');
  const lateDelayMs = Number.parseInt(readArg(args, '--late-delay-ms', '75'), 10);
  if (!Number.isInteger(listenPort) || listenPort <= 0 || listenPort > 65535) {
    throw new TypeError('--listen-port must be a valid TCP port');
  }

  const server = createFaultFixture({ targetPort, scenario, lateDelayMs });
  server.listen(listenPort, FIXTURE_HOST, () => {
    process.stdout.write(`${JSON.stringify({
      type: 'chat_ui_browser_fault_fixture_ready',
      listenHost: FIXTURE_HOST,
      listenPort,
      targetHost: FIXTURE_HOST,
      targetPort,
      scenario,
      rawPromptStored: false,
      rawStreamStored: false,
    })}\n`);
  });
  const shutdown = () => server.close(() => process.exit(0));
  process.once('SIGINT', shutdown);
  process.once('SIGTERM', shutdown);
}

module.exports = { createFaultFixture, FAULT_MARKERS };

if (require.main === module) {
  try {
    main();
  } catch (error) {
    process.stderr.write(`${JSON.stringify({
      type: 'chat_ui_browser_fault_fixture_error',
      error: error && error.name ? error.name : 'Error',
    })}\n`);
    process.exitCode = 1;
  }
}
