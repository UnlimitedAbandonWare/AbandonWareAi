const endpoint = 'https://generativelanguage.googleapis.com/v1beta/interactions';
const defaultModel = 'gemini-3.8-flash-lite-tts';
const pcmMime = 'audio/l16';
const sampleRate = 24_000;
const failureStatuses = new Set(['failed', 'cancelled', 'incomplete', 'requires_action']);

function failure(code, detail) {
  return Object.assign(new Error(`Gemini TTS ${detail}`), { code: `GEMINI_TTS_${code}` });
}

function throwIfAborted(signal) {
  if (signal?.aborted) throw new DOMException('Gemini TTS aborted', 'AbortError');
}

async function requestAudio({ text, voice, apiKey, signal, fetchImpl, model }) {
  throwIfAborted(signal);
  if ([text, voice, apiKey, model].some((value) => typeof value !== 'string' || !value.trim())) {
    throw failure('INPUT', 'requires text, voice, apiKey, and model');
  }

  let response;
  try {
    response = await fetchImpl(endpoint, {
      method: 'POST',
      redirect: 'error',
      signal,
      headers: {
        'x-goog-api-key': apiKey,
        'content-type': 'application/json',
        accept: 'text/event-stream',
      },
      body: JSON.stringify({
        model,
        input: [{ type: 'user_input', content: [{ type: 'text', text }] }],
        response_format: { type: 'audio', mime_type: pcmMime, sample_rate: sampleRate },
        generation_config: { speech_config: [{ voice }] },
        stream: true,
        store: false,
      }),
    });
  } catch {
    throwIfAborted(signal);
    throw failure('TRANSPORT', 'request failed');
  }

  try {
    throwIfAborted(signal);
    if (!response.ok) {
      const status = response.status;
      if (!Number.isInteger(status) || status < 100 || status > 599) {
        throw failure('HTTP', 'HTTP request failed');
      }
      throw Object.assign(failure('HTTP', `HTTP ${status}`), { status });
    }

    const mediaType = response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase();
    if (!response.body || mediaType !== 'text/event-stream') {
      throw failure('MALFORMED', 'expected an SSE response body');
    }
    return response.body;
  } catch (error) {
    void response.body?.cancel().catch(() => {});
    throw error;
  }
}

async function* readText(body, signal) {
  const reader = body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  const cancel = () => { void reader.cancel().catch(() => {}); };
  signal?.addEventListener('abort', cancel, { once: true });

  try {
    for (;;) {
      throwIfAborted(signal);
      let result;
      try {
        result = await reader.read();
      } catch {
        throwIfAborted(signal);
        throw failure('TRANSPORT', 'response stream failed');
      }
      throwIfAborted(signal);
      try {
        // Flush at EOF so a truncated UTF-8 sequence is rejected.
        yield decoder.decode(result.value, { stream: !result.done });
      } catch {
        throw failure('MALFORMED', 'invalid SSE text');
      }
      if (result.done) return;
    }
  } finally {
    signal?.removeEventListener('abort', cancel);
    cancel();
    reader.releaseLock();
  }
}

async function* readSse(body, signal) {
  let line = '';
  let afterCr = false;
  let eventName = '';
  let data = [];

  for await (let text of readText(body, signal)) {
    if (text.length === 0) continue;
    // A CR already ended the line, even when the paired LF arrives later.
    if (afterCr && text.startsWith('\n')) text = text.slice(1);
    afterCr = text.endsWith('\r');
    let start = 0;
    for (const newline of text.matchAll(/\r\n|\r|\n/g)) {
      line += text.slice(start, newline.index);
      start = newline.index + newline[0].length;

      if (line === '') {
        if (data.length) {
          throwIfAborted(signal);
          yield { eventName, data: data.join('\n') };
        }
        eventName = '';
        data = [];
      } else {
        const colon = line.indexOf(':');
        const field = colon === -1 ? line : line.slice(0, colon);
        const value = colon === -1 ? '' : line.slice(colon + 1).replace(/^ /, '');
        if (field === 'data') data.push(value);
        if (field === 'event') eventName = value;
      }
      line = '';
    }
    line += text.slice(start);
  }
}

function parseEvent(frame) {
  if (frame.data === '[DONE]' && (!frame.eventName || frame.eventName === 'done')) {
    return { event_type: 'done' };
  }

  let event;
  try {
    event = JSON.parse(frame.data);
  } catch {
    throw failure('MALFORMED', 'invalid SSE JSON');
  }
  if (!event || typeof event.event_type !== 'string' || !event.event_type
      || (frame.eventName && frame.eventName !== event.event_type)) {
    throw failure('MALFORMED', 'invalid SSE event type');
  }
  return event;
}

function decodeAudio(delta) {
  if ((delta.mime_type !== undefined && delta.mime_type !== pcmMime)
      || (delta.sample_rate !== undefined && delta.sample_rate !== sampleRate)
      || (delta.channels !== undefined && delta.channels !== 1)) {
    throw failure('MALFORMED', 'audio did not match the requested PCM format');
  }
  if (typeof delta.data !== 'string' || !delta.data) {
    throw failure('MALFORMED', 'audio delta has no inline data');
  }
  const bytes = Buffer.from(delta.data, 'base64');
  if (bytes.toString('base64') !== delta.data) {
    throw failure('MALFORMED', 'invalid audio base64');
  }
  return bytes;
}

/** Stream raw 24 kHz, mono, signed 16-bit little-endian PCM from Gemini. */
export async function* streamGeminiTts({
  text, voice, apiKey, signal, fetchImpl = globalThis.fetch, model = defaultModel,
}) {
  const body = await requestAudio({ text, voice, apiKey, signal, fetchImpl, model });
  let byteCount = 0;

  for await (const frame of readSse(body, signal)) {
    const event = parseEvent(frame);
    switch (event.event_type) {
      case 'step.delta': {
        if (typeof event.delta?.type !== 'string') {
          throw failure('MALFORMED', 'invalid step delta');
        }
        if (event.delta.type === 'audio') {
          const bytes = decodeAudio(event.delta);
          byteCount += bytes.length;
          yield bytes;
        }
        break;
      }
      case 'interaction.completed':
        if (event.interaction?.status !== 'completed') {
          throw failure('TERMINAL', 'interaction did not complete successfully');
        }
        if (!byteCount || byteCount % 2 !== 0) {
          throw failure('TERMINAL', 'interaction did not return complete PCM samples');
        }
        return;
      case 'interaction.status_update':
        if (failureStatuses.has(event.status)) {
          throw failure('TERMINAL', 'interaction did not complete successfully');
        }
        break;
      case 'error':
        throw failure('TERMINAL', 'upstream reported a stream error');
      case 'done':
        throw failure('TERMINAL', 'stream ended without successful completion');
    }
  }
  throw failure('TERMINAL', 'stream ended without successful completion');
}
