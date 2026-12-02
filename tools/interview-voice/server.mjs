import { createServer } from 'node:http';
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { listenKorean, MAX_ASR_CHUNK } from './asr.mjs';
import { askRag, ragConfig, TOPICS, VoiceError } from './rag.mjs';
import { deliverTurn, geminiAudio, VOICES } from './voice.mjs';
import { ttsPolicy } from './voice-policy.mjs';

const ASSETS = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/app.mjs', ['app.mjs', 'text/javascript; charset=utf-8']],
  ['/style.css', ['style.css', 'text/css; charset=utf-8']],
]);
const ID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const SESSION = /^[A-Za-z0-9_-]{43}$/;
const SESSION_TTL = 45 * 60_000;
const digest = value => createHash('sha256').update(value).digest();

function settings(env, port) {
  const origin = new URL(env.VOICE_ORIGIN || 'http://127.0.0.1:' + port);
  if (origin.href !== origin.origin + '/' || origin.username || origin.password
      || !(origin.protocol === 'https:' || origin.origin === 'http://127.0.0.1:' + port)) {
    throw new VoiceError('app_origin_configuration', 503);
  }
  const appToken = env.VOICE_APP_TOKEN;
  const secrets = [env.VOICE_RAG_TOKEN, env.VOICE_DEEPGRAM_KEY, env.VOICE_GEMINI_KEY];
  if (!/^[A-Za-z0-9_-]{24,256}$/.test(appToken || '') || secrets.includes(appToken)) {
    throw new VoiceError('app_token_configuration', 503);
  }
  const textOnly = env.VOICE_TEXT_ONLY === '1';
  return {
    origin: origin.origin, host: origin.host, appTokenHash: digest(appToken),
    rag: ragConfig(env.VOICE_RAG_ORIGIN, secrets[0], env.VOICE_RAG_MODEL),
    asrKey: textOnly ? null : secrets[1] || null,
    ttsKey: textOnly ? null : secrets[2] || null,
  };
}

function security(res) {
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'no-referrer');
  res.setHeader('Permissions-Policy', 'microphone=(self)');
  res.setHeader('Content-Security-Policy', "default-src 'self'; script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'");
}

function json(res, status, value) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(value));
}

function noContent(res) {
  res.writeHead(204).end();
}

async function readBody(req, type, limit) {
  if (req.headers['content-type'] !== type) throw new VoiceError('content_type', 415);
  if (Number(req.headers['content-length']) > limit) throw new VoiceError('body_limit', 413);
  const chunks = [];
  let size = 0;
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > limit) throw new VoiceError('body_limit', 413);
    chunks.push(chunk);
  }
  return Buffer.concat(chunks, size);
}

async function readJson(req) {
  const bytes = await readBody(req, 'application/json', 8_192);
  let value;
  try { value = JSON.parse(bytes.toString('utf8')); }
  catch { throw new VoiceError('body_json', 400); }
  if (!value || Array.isArray(value) || typeof value !== 'object' || typeof value.id !== 'string' || !ID.test(value.id)) {
    throw new VoiceError('work_id', 400);
  }
  return value;
}

function requestedTurn(body) {
  if (typeof body.text !== 'string' || !body.text.trim() || body.text.trim().length > 2_000
      || typeof body.topic !== 'string' || !Object.hasOwn(TOPICS, body.topic) || typeof body.concise !== 'boolean'
      || typeof body.speak !== 'boolean' || !VOICES.includes(body.voice)) {
    throw new VoiceError('turn_input', 400);
  }
  return { text: body.text.trim(), topic: body.topic, concise: body.concise, speak: body.speak, voice: body.voice };
}

function authenticatedToken(req) {
  const header = req.headers.authorization || '';
  return header.startsWith('Bearer ') && header.length <= 263 ? header.slice(7) : '';
}

function getWork(owner, req, kind) {
  const work = owner.work;
  if (!work || work.id !== req.headers['x-work-id'] || (kind && work.kind !== kind)) {
    throw new VoiceError('work_missing', 409);
  }
  return work;
}

function startSse(res, work) {
  res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8', 'X-Accel-Buffering': 'no' });
  res.flushHeaders();
  res.once('close', () => work.controller.abort());
  return async (event, data, signal = work.controller.signal) => {
    signal.throwIfAborted();
    if (res.destroyed) throw new VoiceError('disconnected', 499);
    if (!res.write('event: ' + event + '\ndata: ' + JSON.stringify(data) + '\n\n')) {
      await once(res, 'drain', { signal });
    }
  };
}

async function runWork(res, owner, work, operation) {
  const emit = startSse(res, work);
  const deadline = setTimeout(() => {
    work.controller.abort();
    res.destroy();
  }, 62_000);
  try {
    await operation(emit, work.controller.signal);
    await emit('done', {});
  } catch (error) {
    if (!work.controller.signal.aborted) {
      await emit('error', { code: error instanceof VoiceError ? error.code : 'work_failed' }).catch(() => {});
    }
  } finally {
    clearTimeout(deadline);
    work.controller.abort();
    if (owner.work === work) owner.work = null;
    res.end();
  }
}

export function createVoiceServer({
  env = process.env, port = 18184, ragFetch = fetch, streamTts = geminiAudio, createSocket, now = Date.now,
} = {}) {
  const config = settings(env, port);
  const owners = new Map();
  function begin(owner, kind, id) {
    if (owner.used.has(id)) throw new VoiceError('work_duplicate', 409);
    if (owner.used.size >= 60) throw new VoiceError('session_work_limit', 429);
    const others = Array.from(owners.values()).filter(other => other !== owner && other.work).length;
    if (others >= 3) throw new VoiceError('work_capacity', 429);
    owner.work?.controller.abort();
    owner.used.add(id);
    return owner.work = { id, kind, controller: new AbortController(), asr: null };
  }

  function purgeExpired(now) {
    for (const [token, owner] of owners) {
      if (owner.expires <= now) {
        owner.work?.controller.abort();
        owners.delete(token);
      }
    }
  }

  function authenticate(req, res, requestTime) {
    const token = authenticatedToken(req);
    if (req.method === 'POST' && req.url === '/api/session') {
      if (!token || !timingSafeEqual(digest(token), config.appTokenHash)) throw new VoiceError('app_auth', 401);
      if (req.headers['transfer-encoding'] || Number(req.headers['content-length']) > 0) {
        throw new VoiceError('unexpected_body', 400);
      }
      if (owners.size >= 8) throw new VoiceError('session_capacity', 429);
      const session = randomBytes(32).toString('base64url');
      owners.set(session, { expires: requestTime + SESSION_TTL, used: new Set(), work: null });
      return json(res, 201, {
        session,
        availability: {
          rag: config.rag ? 'configured' : 'disabled', ragBarrier: 'full_answer',
          asr: config.asrKey ? 'configured' : 'disabled', tts: config.ttsKey ? 'configured' : 'disabled',
        },
        status: { ttsPolicy: ttsPolicy(requestTime) },
      });
    }
    const owner = SESSION.test(token) && owners.get(token);
    if (!owner) throw new VoiceError('session_auth', 401);
    return owner;
  }

  async function beginAsr(req, res, owner) {
    if (!config.asrKey) throw new VoiceError('asr_disabled', 503);
    const { rate, id } = await readJson(req);
    if (!Number.isInteger(rate) || rate < 8_000 || rate > 96_000) throw new VoiceError('asr_sample_rate', 400);
    const work = begin(owner, 'asr', id);
    await runWork(res, owner, work, async (emit, signal) => {
      work.asr = listenKorean({ rate, apiKey: config.asrKey, signal, emit, createSocket });
      await work.asr.ready;
      await emit('ready', {});
      await emit('draft', { text: await work.asr.result });
    });
  }

  async function routeWork(req, res, owner) {
    const route = req.method + ' ' + req.url;
    switch (route) {
      case 'POST /api/turn': {
        const body = await readJson(req);
        const turn = requestedTurn(body);
        const work = begin(owner, 'turn', body.id);
        return runWork(res, owner, work, (emit, signal) => deliverTurn({
          turn, signal, streamTts, apiKey: config.ttsKey, emit,
          ask: (input, abort) => askRag(config.rag, input, abort, ragFetch),
        }));
      }
      case 'POST /api/asr':
        return beginAsr(req, res, owner);
      case 'POST /api/asr/chunk': {
        const work = getWork(owner, req, 'asr');
        const raw = req.headers['x-sequence'];
        if (!work.asr || !/^\d{1,5}$/.test(raw || '')) throw new VoiceError('asr_sequence', 409);
        const pcm = await readBody(req, 'application/octet-stream', MAX_ASR_CHUNK);
        getWork(owner, req, 'asr').asr.push(Number(raw), pcm);
        return noContent(res);
      }
      case 'POST /api/asr/finish': {
        const work = getWork(owner, req, 'asr');
        if (!work.asr) throw new VoiceError('asr_not_recording', 409);
        work.asr.finish();
        return noContent(res);
      }
      case 'DELETE /api/work':
        getWork(owner, req).controller.abort();
        return noContent(res);
      case 'DELETE /api/session':
        owner.work?.controller.abort();
        owners.delete(authenticatedToken(req));
        return noContent(res);
      default:
        throw new VoiceError('not_found', 404);
    }
  }

  return createServer({ requestTimeout: 10_000, headersTimeout: 5_000,
    connectionsCheckingInterval: 1_000, keepAliveTimeout: 4_000 }, async (req, res) => {
    security(res);
    try {
      if (req.headers.host !== config.host || (req.headers.origin && req.headers.origin !== config.origin)
          || req.headers['sec-fetch-site'] === 'cross-site') throw new VoiceError('app_origin', 403);
      const asset = req.method === 'GET' && ASSETS.get(req.url);
      if (asset) {
        const [name, type] = asset;
        const bytes = await readFile(new URL(name, import.meta.url));
        res.writeHead(200, { 'Content-Type': type }).end(bytes);
        return;
      }
      if (!req.url.startsWith('/api/')) throw new VoiceError('not_found', 404);
      const requestTime = now();
      purgeExpired(requestTime);
      const owner = authenticate(req, res, requestTime);
      if (owner) await routeWork(req, res, owner);
      if (!req.complete) req.resume();
    } catch (error) {
      if (!req.complete && !res.headersSent) res.setHeader('Connection', 'close');
      req.resume();
      if (res.destroyed) return;
      if (res.headersSent) { res.end(); return; }
      json(res, error instanceof VoiceError ? error.status : 500, {
        code: error instanceof VoiceError ? error.code : 'server_error',
      });
    }
  });
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  try {
    const port = Number(process.env.VOICE_PORT || 18184);
    if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new VoiceError('app_port_configuration');
    const server = createVoiceServer({ port });
    server.on('error', () => {
      console.error('interview-voice: listener_failed');
      process.exitCode = 1;
    });
    server.listen(port, '127.0.0.1', () => console.log('interview-voice: loopback listening on port ' + port));
  } catch (error) {
    console.error('interview-voice: ' + (error instanceof VoiceError ? error.code : 'startup_failed'));
    process.exitCode = 1;
  }
}
