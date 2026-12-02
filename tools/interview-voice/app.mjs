const MAX_SECONDS = 45;
const NOTE_LIMIT = 24;
const STORAGE_KEY = 'interview-voice-reviewed-v1';
const PROFILE_KEY = 'interview-voice-agent-settings-v1';
const TOPICS = ['interview', 'development', 'bicycle'];
const VOICES = ['Kore', 'Aoede', 'Puck', 'Charon'];

function normalizeProfileSettings(value) {
  const profiles = Object.fromEntries(TOPICS.map(topic => {
    const profile = value?.profiles?.[topic];
    const voice = VOICES.find(name => name === profile?.voice);
    return [topic, {
      concise: profile?.concise !== false,
      voice: voice || VOICES[0],
      speak: voice !== undefined && profile?.speak === true,
    }];
  }));
  return { topic: TOPICS.includes(value?.topic) ? value.topic : TOPICS[0], profiles };
}

export function readProfileSettings(storage) {
  try {
    const value = (storage ?? globalThis.localStorage).getItem(PROFILE_KEY);
    return normalizeProfileSettings(JSON.parse(value));
  } catch { return normalizeProfileSettings(null); }
}

export function saveProfileSettings(settings, storage) {
  try {
    (storage ?? globalThis.localStorage).setItem(PROFILE_KEY, JSON.stringify(normalizeProfileSettings(settings)));
    return true;
  } catch { return false; }
}

export function formatTtsPolicy(policy, observedAt = new Date()) {
  if (policy?.billing !== 'google-project' || typeof policy.model !== 'string'
      || !/^[a-z0-9][a-z0-9._-]{0,95}$/i.test(policy.model)) return '';
  const model = '합성 모델 ' + policy.model;
  const { input, output } = policy.priceUsdPerMillion ?? {};
  if (![input, output].every(price => Number.isFinite(price) && price >= 0)) return model;
  const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 6 });
  const date = new Intl.DateTimeFormat('ko-KR', { dateStyle: 'medium' }).format(observedAt);
  return model + ' · 유료 100만 토큰당 입력 ' + usd.format(input) + ' / 출력 ' + usd.format(output)
    + ' USD (' + date + ' 조회)';
}

export function updateNotes(notes, { action, topic, id, text, approved }) {
  if (!TOPICS.includes(topic)) return notes;
  const same = note => note.topic === topic && note.id === id;
  if (action === 'reset') return notes.filter(note => note.topic !== topic);
  if (action === 'delete') return notes.filter(note => !same(note));
  if (action !== 'save' || approved !== true || typeof text !== 'string' || !text.trim()
      || text.trim().length > 600 || typeof id !== 'string' || !id) return notes;
  return [...notes.filter(note => !same(note)), { topic, id, text: text.trim() }]
    .filter((note, index, all) => note.topic !== topic
      || all.slice(index + 1).filter(later => later.topic === topic).length < NOTE_LIMIT);
}

export function reviewedContext(notes, topic, query) {
  const words = new Set(query.toLowerCase().match(/[\p{L}\p{N}]{2,}/gu) || []);
  return notes.filter(note => note.topic === topic).map(note => {
    const content = note.text.toLowerCase();
    return { text: note.text, matches: [...words].filter(word => content.includes(word)).length };
  }).filter(note => note.matches > 0).sort((a, b) => b.matches - a.matches).slice(0, 3).map(note => note.text);
}

function coded(code) { return Object.assign(new Error(code), { code }); }
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

export async function readEvents(response, signal, onEvent) {
  if (!response.headers.get('content-type')?.startsWith('text/event-stream') || !response.body) {
    throw coded('stream_content');
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let pending = '';
  const abort = () => { reader.cancel().catch(() => {}); };
  signal.addEventListener('abort', abort, { once: true });
  try {
    for (;;) {
      signal.throwIfAborted();
      const { value, done } = await reader.read();
      signal.throwIfAborted();
      if (done) throw coded('stream_incomplete');
      pending += decoder.decode(value, { stream: true });
      for (let end; (end = pending.indexOf('\n\n')) >= 0;) {
        const frame = pending.slice(0, end);
        pending = pending.slice(end + 2);
        if (frame.length > 9_000) throw coded('stream_frame');
        const match = /^event: ([a-z]+)\ndata: (.+)$/.exec(frame);
        if (!match) throw coded('stream_frame');
        const event = match[1];
        const data = JSON.parse(match[2]);
        signal.throwIfAborted();
        if (event === 'error') throw coded(data.code);
        if (event === 'done') {
          await onEvent(event, data);
          return;
        }
        await onEvent(event, data);
      }
      if (pending.length > 9_000) throw coded('stream_frame');
    }
  } finally {
    signal.removeEventListener('abort', abort);
    await reader.cancel().catch(() => {});
  }
}

export function createPlayer(context) {
  const active = new Set();
  let nextTime = 0;
  let seq = 0;
  let generation = 0;
  return {
    async enqueue(data, signal) {
      if (!Number.isInteger(data.seq) || data.seq < 0) throw coded('audio_sequence');
      if (data.seq < seq) return;
      if (data.seq !== seq) throw coded('audio_sequence');
      const current = generation;
      while (nextTime - context.currentTime > 1.5) {
        signal.throwIfAborted();
        if (generation !== current) throw coded('audio_cancelled');
        await delay(35);
      }
      signal.throwIfAborted();
      if (generation !== current) throw coded('audio_cancelled');
      const pcm = atob(data.pcm);
      if (!pcm.length || pcm.length % 2 || pcm.length > 4_800) throw coded('audio_pcm');
      const audio = context.createBuffer(1, pcm.length / 2, 24_000);
      const samples = audio.getChannelData(0);
      for (let i = 0; i < samples.length; i++) {
        const sample = pcm.charCodeAt(i * 2) | (pcm.charCodeAt(i * 2 + 1) << 8);
        samples[i] = ((sample << 16) >> 16) / 32_768;
      }
      const source = context.createBufferSource();
      source.buffer = audio;
      source.connect(context.destination);
      active.add(source);
      source.onended = () => {
        source.disconnect();
        active.delete(source);
      };
      const start = Math.max(context.currentTime + 0.035, nextTime);
      source.start(start);
      nextTime = start + audio.duration;
      seq++;
    },
    stop() {
      generation++;
      for (const source of active) source.stop();
      active.clear();
      nextTime = 0;
      seq = 0;
    },
  };
}

function pcm16(samples) {
  const pcm = new ArrayBuffer(samples.length * 2);
  const data = new DataView(pcm);
  for (let i = 0; i < samples.length; i++) {
    const sample = Math.max(-1, Math.min(1, samples[i]));
    data.setInt16(i * 2, sample < 0 ? sample * 32768 : sample * 32767, true);
  }
  return pcm;
}

function installWorklet() {
  class MicPcm extends AudioWorkletProcessor {
    constructor() {
      super();
      this.frame = new Float32Array(Math.round(sampleRate / 10));
      this.offset = 0;
      this.finished = false;
      this.port.onmessage = () => {
        this.finished = true;
        this.send();
        this.port.postMessage(null);
      };
    }
    send() {
      if (this.offset) {
        const pcm = pcm16(this.frame.subarray(0, this.offset));
        this.port.postMessage(pcm, [pcm]);
      }
      this.offset = 0;
    }
    process(inputs) {
      if (this.finished) return false;
      const samples = inputs[0]?.[0];
      if (!samples) return true;
      for (const sample of samples) {
        this.frame[this.offset++] = sample;
        if (this.offset === this.frame.length) this.send();
      }
      return true;
    }
  }
  registerProcessor('interview-mic', MicPcm);
}

function showApp() {
  const $ = id => document.getElementById(id);
  const state = { session: '', work: null, draft: null, player: null, audio: null, files: [], ttsAvailable: false };
  const settings = readProfileSettings();
  const status = text => { $('status').textContent = text; };
  const topic = () => settings.topic;
  const show = (id, visible) => { $(id).hidden = !visible; };

  function renderProfile() {
    const { concise, speak, voice } = settings.profiles[topic()];
    $('topic').value = topic();
    $('concise').checked = concise;
    $('speak').checked = speak;
    $('speak').disabled = !state.ttsAvailable;
    $('voice').value = voice;
  }

  function persistProfile() {
    $('profile-storage').textContent = saveProfileSettings(settings)
      ? '' : '이 브라우저에 설정을 저장할 수 없습니다.';
  }

  function saveActiveProfile() {
    settings.profiles[topic()] = {
      concise: $('concise').checked, speak: $('speak').checked, voice: $('voice').value,
    };
    persistProfile();
  }

  function errorText(error) {
    const code = /^[a-z0-9_]{1,60}$/.test(error?.code || '') ? error.code : 'operation_failed';
    const labels = {
      app_auth: '접속 토큰을 확인하세요.',
      session_auth: '세션이 만료되었습니다. 다시 접속하세요.',
      asr_no_speech: '인식된 확정 발화가 없습니다.',
      asr_incomplete: '인식 공급자의 종료 확인을 받지 못했습니다.',
      rag_disabled: 'RAG 접속이 설정되지 않았습니다.',
      rag_format: 'RAG가 요구한 답변 형식을 반환하지 않았습니다.',
      stream_incomplete: '종료 확인 없이 연결이 끊겼습니다.',
      mic_unavailable: '마이크를 사용할 수 없습니다. 사이트 권한과 HTTPS를 확인하세요.',
      audio_file: '파일을 디코딩할 수 없습니다. 지원 형식과 길이를 확인하세요.',
      audio_duration: '녹음 길이는 45초까지 지원합니다.',
    };
    return (labels[code] || '요청을 완료하지 못했습니다.') + ' (' + code + ')';
  }

  async function api(path, { method = 'POST', token = state.session, body, work, signal = work?.controller.signal,
    pcm, seq } = {}) {
    const headers = { Authorization: 'Bearer ' + token };
    if (work) headers['X-Work-Id'] = work.id;
    if (body) headers['Content-Type'] = 'application/json';
    if (pcm) {
      headers['Content-Type'] = 'application/octet-stream';
      headers['X-Sequence'] = String(seq);
    }
    const response = await fetch(path, {
      method, headers, body: pcm || (body ? JSON.stringify(body) : undefined),
      redirect: 'error', signal, cache: 'no-store',
    });
    if (!response.ok) {
      const value = await response.json().catch(() => ({}));
      throw coded(value.code || 'http_' + response.status);
    }
    return response;
  }

  function cancel() {
    const old = state.work;
    state.work = null;
    state.player?.stop();
    if (!old) return;
    old.controller.abort();
    old.stopCapture?.();
    api('/api/work', { method: 'DELETE', work: old, signal: AbortSignal.timeout(2_000) }).catch(() => {});
    $('finish').disabled = true;
  }

  function start(kind) {
    cancel();
    const work = { id: crypto.randomUUID(), controller: new AbortController(), topic: topic(), kind };
    state.work = work;
    return work;
  }

  function isCurrent(work) { return state.work === work && !work.controller.signal.aborted; }

  function fail(work, error) {
    if (!isCurrent(work)) return;
    cancel();
    status(errorText(error));
  }

  function finish(work, message) {
    if (!isCurrent(work)) return;
    state.work = null;
    $('finish').disabled = true;
    status(message);
  }

  function loadNotes() {
    try {
      const value = JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]');
      return Array.isArray(value) ? value.filter(note => note && TOPICS.includes(note.topic)
        && typeof note.text === 'string' && typeof note.id === 'string') : [];
    } catch { return []; }
  }

  function modifyNotes(change) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(updateNotes(loadNotes(), { topic: topic(), ...change })));
      renderNotes();
    } catch { status('이 브라우저에 연습 기록을 저장할 수 없습니다.'); }
  }

  function noteText(text) {
    const box = document.createElement('textarea');
    box.value = text;
    box.maxLength = 600;
    box.rows = 2;
    box.setAttribute('aria-label', '검토한 전사 발췌');
    return box;
  }

  function button(label, action) {
    const item = document.createElement('button');
    item.type = 'button';
    item.textContent = label;
    item.onclick = action;
    return item;
  }

  function renderNotes() {
    const list = $('notes');
    list.replaceChildren();
    for (const note of loadNotes().filter(item => item.topic === topic())) {
      const row = document.createElement('li');
      const box = noteText(note.text);
      row.append(box, button('수정 저장', () => modifyNotes({
        action: 'save', id: note.id, text: box.value, approved: true,
      })), button('삭제', () => modifyNotes({ action: 'delete', id: note.id })));
      list.append(row);
    }
    show('review', state.draft?.topic === topic());
  }

  function showAnswer(data) {
    $('reply').textContent = data.reply;
    for (const key of ['relevance', 'star', 'next', 'example']) {
      $(key).textContent = data[key] || '';
    }
    $('feedback').open = false;
    show('feedback', typeof data.relevance === 'string');
    $('evidence').textContent = '응답 모델 ' + data.model + ' · 확인된 인용 자료 제공 안 됨';
    show('answer', true);
  }

  function showMatches(notes) {
    $('retrieved').replaceChildren(...notes.map(text => {
      const item = document.createElement('li');
      const excerpt = document.createElement('p');
      excerpt.textContent = text;
      const use = document.createElement('button');
      use.type = 'button';
      use.textContent = '질문에 발췌 넣기';
      use.onclick = () => {
        const input = $('input');
        const context = '참고할 내 발췌: ' + text;
        const question = input.value.trim();
        if (question.includes(context)) return;
        const draft = [question, context].filter(Boolean).join('\n\n');
        if (draft.length > input.maxLength) {
          status('질문을 줄인 뒤 발췌를 넣어 주세요.');
          return;
        }
        input.value = draft;
        input.focus();
        status('발췌를 입력란에 넣었습니다. 보내기 전에 내용을 검토하세요.');
      };
      item.append(excerpt, use);
      return item;
    }));
    show('local-context', Boolean(notes.length));
  }

  async function preparePlayback() {
    try {
      state.audio ||= new AudioContext();
      state.player ||= createPlayer(state.audio);
      await Promise.race([state.audio.resume(), delay(1_500)]);
      return state.audio.state === 'running';
    } catch { return false; }
  }

  async function sendTurn() {
    const text = $('input').value.trim();
    if (!text) return;
    const work = start('turn');
    const { concise, voice, speak: optedIn } = settings.profiles[work.topic];
    const requestedSpeech = optedIn && state.ttsAvailable;
    show('answer', false);
    status('RAG 완결 답변 대기 중…');
    try {
      const speak = requestedSpeech && await preparePlayback();
      if (!isCurrent(work)) return;
      showMatches(reviewedContext(loadNotes(), work.topic, text));
      let answered = false;
      const response = await api('/api/turn', { work, body: {
        id: work.id, topic: work.topic, text, concise, speak, voice,
      } });
      await readEvents(response, work.controller.signal, async (kind, data) => {
        if (!isCurrent(work)) return;
        if (kind === 'answer' && !answered) {
          answered = true;
          showAnswer(data);
          status(speak ? '낭독 음성 받는 중…' : '답변 확인 중…');
        } else if (kind === 'audio' && answered && speak) {
          await state.player.enqueue(data, work.controller.signal);
        } else if (kind !== 'done' || !answered) {
          throw coded('turn_event');
        }
      });
      const textStatus = optedIn ? '답변 완료 · 낭독을 사용할 수 없습니다.' : '답변 완료';
      finish(work, speak ? '답변과 낭독 수신 완료' : textStatus);
    } catch (error) { fail(work, error); }
  }

  function sendPcm(work, pcm) {
    return api('/api/asr/chunk', { work, pcm, seq: work.seq++ });
  }

  async function beginAsr(work, rate) {
    work.seq = 0;
    let drafted = false;
    const ready = Promise.withResolvers();
    const consume = (async () => {
      const response = await api('/api/asr', { work, body: { id: work.id, rate } });
      await readEvents(response, work.controller.signal, (kind, data) => {
        if (!isCurrent(work)) return;
        if (kind === 'ready') {
          ready.resolve();
        } else if (kind === 'transcript') {
          $('transcript').textContent = [data.stable, data.partial].filter(Boolean).join(' / ');
        } else if (kind === 'draft' && !drafted) {
          drafted = true;
          state.draft = { topic: work.topic, id: work.id };
          $('input').value = data.text;
          $('snippet').value = data.text.slice(0, 600);
          renderNotes();
        } else if (kind !== 'done' || !drafted) {
          throw coded('asr_event');
        }
      });
      finish(work, '전사 완료 · 확인 후 보내기를 누르세요.');
    })();
    consume.catch(error => { ready.reject(error); fail(work, error); });
    await ready.promise;
  }

  async function startMic() {
    const work = start('mic');
    state.draft = null;
    renderNotes();
    $('transcript').textContent = '';
    status('마이크 연결 중…');
    let stream;
    let context;
    try {
      try {
        if (!navigator.mediaDevices?.getUserMedia || !globalThis.AudioWorkletNode) throw coded('mic_unavailable');
        stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
        if (!isCurrent(work)) { stream.getTracks().forEach(track => track.stop()); return; }
        context = new AudioContext();
        work.stopCapture = () => {
          stream.getTracks().forEach(track => track.stop());
          context.close().catch(() => {});
        };
        await context.resume();
        await context.audioWorklet.addModule('/app.mjs');
      } catch { throw coded('mic_unavailable'); }
      if (!isCurrent(work)) return;
      await beginAsr(work, context.sampleRate);
      if (!isCurrent(work)) return;
      const source = context.createMediaStreamSource(stream);
      const node = new AudioWorkletNode(context, 'interview-mic');
      work.drain = Promise.resolve();
      let queued = 0;
      let finishRequested = false;
      node.port.onmessage = ({ data }) => {
        if (!isCurrent(work)) return;
        if (data === null) {
          work.stopCapture();
          work.drain.then(() => api('/api/asr/finish', { work })).catch(error => fail(work, error));
          return;
        }
        if (++queued > 20) { fail(work, coded('mic_backpressure')); return; }
        work.drain = work.drain.then(() => sendPcm(work, data)).finally(() => queued--);
        work.drain.catch(error => fail(work, error));
      };
      work.stopMic = () => {
        if (finishRequested) return;
        finishRequested = true;
        $('finish').disabled = true;
        status('확정 전사 대기 중…');
        node.port.postMessage('finish');
      };
      const autoStop = setTimeout(work.stopMic, (MAX_SECONDS - 1) * 1_000);
      const releaseMic = work.stopCapture;
      work.stopCapture = () => { clearTimeout(autoStop); releaseMic(); };
      source.connect(node).connect(context.destination);
      $('finish').disabled = false;
      status('듣는 중…');
    } catch (error) {
      stream?.getTracks().forEach(track => track.stop());
      fail(work, error);
    }
  }

  async function transcribeFile(file) {
    if (!file) return;
    const work = start('file');
    state.draft = null;
    renderNotes();
    $('transcript').textContent = '';
    status('선택한 녹음 읽는 중…');
    try {
      let audio;
      if (file.size > 12 * 1024 * 1024) throw coded('audio_file');
      try { audio = await new OfflineAudioContext(1, 1, 16_000).decodeAudioData(await file.arrayBuffer()); }
      catch { throw coded('audio_file'); }
      if (audio.duration > MAX_SECONDS) throw coded('audio_duration');
      if (!isCurrent(work)) return;
      await beginAsr(work, audio.sampleRate);
      status('선택한 녹음을 전사하는 중…');
      const samples = audio.getChannelData(0);
      const slice = Math.round(audio.sampleRate / 10);
      for (let offset = 0; offset < samples.length; offset += slice) {
        if (!isCurrent(work)) return;
        await sendPcm(work, pcm16(samples.subarray(offset, offset + slice)));
        if (offset + slice < samples.length) await delay(85);
      }
      await api('/api/asr/finish', { work });
    } catch (error) { fail(work, error); }
  }

  function selectFiles(files) {
    state.files = Array.from(files).filter(file => /\.(wav|mp3|m4a|aac|ogg|opus|webm|flac)$/i.test(file.name)).slice(0, 100);
    const select = $('recording');
    select.replaceChildren(new Option('파일 선택', ''), ...state.files.map((file, index) => new Option(file.name, index)));
    $('transcribe').disabled = true;
  }

  function setAvailability(availability) {
    const { asr, rag, tts } = availability;
    state.ttsAvailable = tts === 'configured' && typeof AudioContext === 'function';
    $('capabilities').textContent = [
      rag === 'configured' ? 'RAG 설정됨 · 완결 답변 대기' : 'RAG 설정 필요',
      asr === 'configured' ? '전사 설정됨' : '음성 전사 꺼짐',
      state.ttsAvailable ? '낭독 가능' : '낭독 이용 불가',
    ].join(' / ');
    $('send').disabled = rag !== 'configured';
    renderProfile();
    show('capture', asr === 'configured');
  }

  function showTtsPolicy(policy) {
    const label = formatTtsPolicy(policy);
    $('tts-policy').textContent = label;
    show('tts-policy', Boolean(label));
  }

  $('connect').onsubmit = async event => {
    event.preventDefault();
    if ($('connect-button').disabled) return;
    const token = $('token').value;
    $('token').value = '';
    $('connect-button').disabled = true;
    try {
      const connected = await api('/api/session', { token, signal: AbortSignal.timeout(5_000) });
      const { session, availability, status: providerStatus } = await connected.json();
      state.session = session;
      setAvailability(availability);
      showTtsPolicy(providerStatus?.ttsPolicy);
      show('connect', false);
      show('workspace', true);
      show('stop', true);
      renderNotes();
      status('접속되었습니다.');
    } catch (error) { status(errorText(error)); }
    finally { $('connect-button').disabled = false; }
  };
  $('prompt').onsubmit = event => { event.preventDefault(); void sendTurn(); };
  $('find-notes').onclick = () => {
    const matches = reviewedContext(loadNotes(), topic(), $('input').value);
    showMatches(matches);
    status(matches.length ? '저장한 발췌를 찾았습니다.' : '이 주제에서 일치하는 발췌가 없습니다.');
  };
  for (const id of ['concise', 'speak', 'voice']) $(id).onchange = saveActiveProfile;
  $('topic').onchange = () => {
    const selected = $('topic').value;
    if (!TOPICS.includes(selected) || selected === topic()) return;
    cancel();
    settings.topic = selected;
    renderProfile();
    persistProfile();
    state.draft = null;
    $('input').value = '';
    $('snippet').value = '';
    $('transcript').textContent = '';
    show('answer', false);
    show('local-context', false);
    renderNotes();
    status('주제를 바꿨습니다.');
  };
  $('mic').onclick = () => { void startMic(); };
  $('finish').onclick = () => state.work?.stopMic?.();
  $('stop').onclick = () => { cancel(); status('중지했습니다.'); };
  $('file').onchange = event => { selectFiles(event.target.files); event.target.value = ''; };
  $('folder').onchange = event => { selectFiles(event.target.files); event.target.value = ''; };
  $('recording').onchange = () => { $('transcribe').disabled = $('recording').value === ''; };
  $('transcribe').onclick = () => { void transcribeFile(state.files[$('recording').value]); };
  $('save-note').onclick = () => {
    if (state.draft?.topic === topic() && $('snippet').value.trim()) {
      modifyNotes({ action: 'save', id: state.draft.id, text: $('snippet').value, approved: true });
    }
  };
  $('reset-notes').onclick = () => modifyNotes({ action: 'reset' });
  $('exit').onclick = () => {
    cancel();
    const token = state.session;
    state.session = '';
    state.draft = null;
    $('input').value = '';
    $('snippet').value = '';
    $('transcript').textContent = '';
    selectFiles([]);
    show('answer', false);
    show('local-context', false);
    show('workspace', false);
    show('stop', false);
    show('tts-policy', false);
    $('tts-policy').textContent = '';
    show('connect', true);
    api('/api/session', { method: 'DELETE', token, signal: AbortSignal.timeout(2_000) }).catch(() => {});
    status('세션을 종료했습니다.');
  };
  addEventListener('pagehide', () => { cancel(); });
}

if (typeof AudioWorkletProcessor === 'function') installWorklet();
else if (typeof document !== 'undefined') showApp();
