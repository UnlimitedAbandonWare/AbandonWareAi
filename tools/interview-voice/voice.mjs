import { VoiceError } from './rag.mjs';
import { spokenSentences, TTS_MODEL, usesVoiceCore } from './voice-policy.mjs';

export { spokenSentences } from './voice-policy.mjs';

export const VOICES = ['Kore', 'Aoede', 'Puck', 'Charon'];
const PCM_CHUNK = 4_800;
const PCM_LIMIT = 24_000 * 2 * 15;
export async function* geminiAudio({ text, voice, apiKey, signal }) {
  let adapter;
  try { adapter = await import('./gemini-tts.mjs'); }
  catch { throw new VoiceError('tts_adapter_unavailable', 503); }
  signal.throwIfAborted();
  yield* adapter.streamGeminiTts({ text, voice, apiKey, signal, model: TTS_MODEL });
}

async function sendSentence(streamTts, options, emit, budget) {
  let carry = Buffer.alloc(0);
  let audio = false;
  for await (const part of streamTts(options)) {
    options.signal.throwIfAborted();
    if (!Buffer.isBuffer(part) || part.length > PCM_LIMIT) throw new VoiceError('tts_invalid_pcm');
    const pcm = carry.length ? Buffer.concat([carry, part]) : part;
    const evenLength = pcm.length - pcm.length % 2;
    carry = pcm.subarray(evenLength);
    if (budget.bytes + evenLength > PCM_LIMIT) throw new VoiceError('tts_audio_limit');
    for (let offset = 0; offset < evenLength; offset += PCM_CHUNK) {
      options.signal.throwIfAborted();
      const data = pcm.subarray(offset, Math.min(evenLength, offset + PCM_CHUNK));
      audio = true;
      budget.bytes += data.length;
      await emit('audio', { seq: budget.seq++, pcm: data.toString('base64') }, options.signal);
    }
  }
  if (!audio || carry.length) throw new VoiceError('tts_incomplete_pcm');
}

export async function deliverTurn({ turn, signal, ask, streamTts, apiKey, emit }) {
  const answer = await ask(turn, signal);
  signal.throwIfAborted();
  await emit('answer', answer, signal);
  if (!turn.speak) return;
  if (!apiKey) throw new VoiceError('tts_disabled', 503);
  const sentences = spokenSentences(answer.reply);
  if (usesVoiceCore(turn)) sentences.splice(1);
  if (!sentences.length) throw new VoiceError('tts_no_safe_sentence');
  const deadline = AbortSignal.timeout(22_000);
  const speechSignal = AbortSignal.any([signal, deadline]);
  const budget = { bytes: 0, seq: 0 };
  try {
    for (const text of sentences) {
      await sendSentence(streamTts, { text, voice: turn.voice, apiKey, signal: speechSignal }, emit, budget);
    }
  } catch (error) {
    signal.throwIfAborted();
    if (deadline.aborted) throw new VoiceError('tts_timeout', 504);
    if (error instanceof VoiceError) throw error;
    const status = error?.status ?? error?.statusCode;
    if ([401, 403, 429].includes(status)) throw new VoiceError('tts_http_' + status, status);
    throw new VoiceError('tts_unavailable');
  }
}
