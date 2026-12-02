import { VoiceError } from './rag.mjs';

export const MAX_RECORD_SECONDS = 45;
export const MAX_ASR_CHUNK = 20_000;
const LISTEN = 'wss://api.deepgram.com/v1/listen';
const TRANSCRIPT_LIMIT = 2_000;

function socketError(event, fallback) {
  const status = event?.error?.status ?? event?.error?.cause?.status;
  return [401, 403, 429].includes(status)
    ? new VoiceError('asr_http_' + status, status) : new VoiceError(fallback);
}

export function listenKorean({ rate, apiKey, signal, emit, createSocket = (url, options) => new WebSocket(url, options) }) {
  const params = new URLSearchParams({
    model: 'nova-3', language: 'ko', encoding: 'linear16', channels: '1',
    sample_rate: String(rate), interim_results: 'true', endpointing: '300', mip_opt_out: 'true',
  });
  const socket = createSocket(LISTEN + '?' + params, { headers: { Authorization: 'Token ' + apiKey } });
  const opened = Promise.withResolvers();
  const result = Promise.withResolvers();
  let phase = 'opening';
  let terminal = false;
  let metadata = false;
  let nextSeq = 0;
  let bytes = 0;
  let finishTimer;
  const segments = new Map();
  let notification = Promise.resolve();
  let pendingTranscripts = 0;
  const deadline = setTimeout(() => complete(new VoiceError('asr_time_limit', 504)), 60_000);
  const connectTimer = setTimeout(() => complete(new VoiceError('asr_connect_timeout', 504)), 6_000);
  const keepAlive = setInterval(() => {
    if (phase === 'recording' && socket.readyState === 1 && socket.bufferedAmount < 64_000) {
      socket.send('{"type":"KeepAlive"}');
    }
  }, 4_000);

  function complete(error, text) {
    if (terminal) return;
    terminal = true;
    clearTimeout(connectTimer);
    clearTimeout(deadline);
    clearTimeout(finishTimer);
    clearInterval(keepAlive);
    signal.removeEventListener('abort', abort);
    if (socket.readyState < 2) socket.close();
    if (error) {
      opened.reject(error);
      result.reject(error);
    } else {
      result.resolve(text);
    }
  }

  function abort() {
    complete(signal.reason);
  }

  function transcript() {
    return Array.from(segments).sort(([a], [b]) => a - b).map(([, text]) => text).join(' ');
  }

  function onMessage({ data }) {
    if (terminal || signal.aborted) return;
    if (typeof data !== 'string' || data.length > 128_000) return complete(new VoiceError('asr_invalid_message'));
    let event;
    try { event = JSON.parse(data); }
    catch { return complete(new VoiceError('asr_invalid_message')); }
    if (event?.type === 'Error') return complete(new VoiceError('asr_provider_error'));
    if (event?.type === 'Metadata' && phase === 'finishing') metadata = true;
    if (event?.type !== 'Results') return;
    const candidate = event.channel?.alternatives?.[0]?.transcript;
    const text = typeof candidate === 'string' ? candidate.trim() : '';
    if (!text) return;
    if (event.is_final === true) {
      if (!Number.isFinite(event.start) || event.start < 0) return complete(new VoiceError('asr_invalid_message'));
      segments.set(event.start, text);
    }
    const committed = transcript();
    if (committed.length + (event.is_final === true ? 0 : text.length) > TRANSCRIPT_LIMIT) {
      return complete(new VoiceError('asr_transcript_limit'));
    }
    const payload = { stable: committed, partial: event.is_final === true ? '' : text };
    if (++pendingTranscripts > 32) return complete(new VoiceError('asr_delivery_backpressure'));
    notification = notification.then(() => {
      if (!terminal) return emit('transcript', payload, signal);
    }).finally(() => pendingTranscripts--);
    notification.catch(() => complete(new VoiceError('asr_delivery')));
  }

  socket.addEventListener('open', () => {
    if (terminal) return;
    clearTimeout(connectTimer);
    phase = 'recording';
    opened.resolve();
  });
  socket.addEventListener('message', onMessage);
  socket.addEventListener('error', event => complete(socketError(event, 'asr_connection')));
  socket.addEventListener('close', ({ code }) => {
    if (terminal) return;
    const text = transcript();
    if (phase !== 'finishing' || code !== 1000 || !metadata) return complete(new VoiceError('asr_incomplete'));
    if (!text) return complete(new VoiceError('asr_no_speech', 422));
    notification.then(() => complete(null, text), () => complete(new VoiceError('asr_delivery')));
  });
  signal.addEventListener('abort', abort, { once: true });
  if (signal.aborted) abort();
  // A connection may fail before either promise is awaited by the request handler.
  opened.promise.catch(() => {});
  result.promise.catch(() => {});

  return {
    ready: opened.promise,
    result: result.promise,
    push(seq, pcm) {
      if (terminal || phase !== 'recording') throw new VoiceError('asr_not_recording', 409);
      if (seq < nextSeq) return;
      if (seq !== nextSeq) throw new VoiceError('asr_sequence', 409);
      if (!pcm.length || pcm.length % 2 || pcm.length > MAX_ASR_CHUNK) throw new VoiceError('asr_invalid_chunk', 400);
      if (bytes + pcm.length > rate * 2 * MAX_RECORD_SECONDS) throw new VoiceError('asr_audio_limit', 413);
      if (socket.readyState !== 1 || socket.bufferedAmount > 64_000) throw new VoiceError('asr_backpressure', 503);
      socket.send(pcm);
      bytes += pcm.length;
      nextSeq++;
    },
    finish() {
      if (phase === 'finishing' && !terminal) return;
      if (terminal || phase !== 'recording') throw new VoiceError('asr_not_recording', 409);
      if (!bytes) throw new VoiceError('asr_no_audio', 422);
      phase = 'finishing';
      finishTimer = setTimeout(() => complete(new VoiceError('asr_final_timeout', 504)), 7_000);
      socket.send('{"type":"CloseStream"}');
    },
  };
}
