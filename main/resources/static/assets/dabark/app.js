(() => {
  'use strict';
  const origin = 'https://abandonwareai.kro.kr';
  const tokenPattern = /^awxe_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/;
  const maxWait = 25000;
  const $ = id => document.getElementById(id);
  const controls = {
    token: $('agent-token'), useToken: $('use-token'), connection: $('connection'),
    question: $('question'), send: $('send'), listen: $('listen'), chatStatus: $('chat-status'),
    toggle: $('voice-toggle'), stop: $('stop-voice'), replay: $('replay'), voiceStatus: $('voice-status'),
    answer: $('answer-text'), answerView: $('answer-view')
  };
  const synth = window.speechSynthesis;
  const canSpeak = !!(synth && window.SpeechSynthesisUtterance);
  const voiceInput = window.DabarkVoiceInput;
  const canListen = voiceInput?.supported() === true;
  const canConnect = window.location.origin === origin;
  let token = '', latestAnswer = '', pending = null, capture = null, utterance = null, autoVoice = false, confirmingVoice = false;

  function updateControls() {
    const waiting = !token || !!pending;
    controls.useToken.disabled = !canConnect || !!pending || !!capture;
    controls.send.disabled = waiting || !!capture;
    controls.listen.disabled = waiting || !canListen || !!capture && !capture.listening;
    controls.listen.textContent = capture ? '듣기 끝내기' : '말하기';
    controls.toggle.disabled = !canSpeak || !!capture;
    controls.toggle.setAttribute('aria-pressed', String(autoVoice));
    controls.toggle.textContent = autoVoice ? '자동 낭독 끄기' : confirmingVoice ? '소리 확인 중지' : '음성 켜기 · 소리 확인';
    controls.stop.disabled = !utterance;
    controls.replay.disabled = !canSpeak || !latestAnswer || !!capture || !!pending;
  }

  function setAnswer(text) {
    latestAnswer = text;
    controls.answer.textContent = text;
    controls.answerView.hidden = !text;
    controls.answerView.open = false;
  }

  function stopVoice() {
    confirmingVoice = false;
    if (utterance) {
      utterance = null;
      synth.cancel();
    }
    updateControls();
  }

  function speak(text, isCheck = false) {
    if (!canSpeak || !text) return false;
    stopVoice();
    const lang = /\p{Script=Hangul}/u.test(text) ? 'ko' : 'en';
    const voices = synth.getVoices().filter(voice => voice.localService === true);
    const voice = voices.find(voice => voice.lang.toLowerCase().split(/[-_]/)[0] === lang) || voices[0];
    if (!voice) {
      controls.voiceStatus.textContent = '기기 음성을 찾지 못했습니다. 휴대폰의 텍스트 읽어주기 설정에서 음성을 설치해 주세요.';
      return false;
    }
    const item = new SpeechSynthesisUtterance(text);
    item.voice = voice;
    item.lang = voice.lang;
    utterance = item;
    confirmingVoice = isCheck;
    item.onstart = () => {
      if (utterance === item) controls.voiceStatus.textContent = '휴대폰에서 낭독 중입니다.';
    };
    const finish = error => {
      if (utterance !== item) return;
      utterance = null;
      if (isCheck) {
        confirmingVoice = false;
        autoVoice = !error;
      }
      controls.voiceStatus.textContent = error
        ? '소리를 재생하지 못했습니다. 화면에서 음성을 다시 켜거나 답변 다시 듣기를 누르세요.'
        : autoVoice ? '자동 낭독이 켜져 있습니다.' : '낭독이 끝났습니다.';
      updateControls();
    };
    item.onend = () => finish(false);
    item.onerror = () => finish(true);
    updateControls();
    try { synth.speak(item); } catch { finish(true); return false; }
    return true;
  }

  function httpMessage(status) {
    if (status === 401 || status === 403) return '연결 토큰을 확인한 뒤 다시 적용하세요.';
    if (status === 429) return '요청이 너무 많습니다. 잠시 후 새 질문을 보내 주세요.';
    if (status === 502 || status === 503) return '에이전트가 지금 답변할 수 없습니다.';
    return '답변을 받지 못했습니다. 잠시 후 새 질문을 보내 주세요.';
  }

  async function ask(raw) {
    const question = raw.trim();
    if (!canConnect || !token || pending || capture || !question) return;
    if (question.length > controls.question.maxLength) {
      controls.chatStatus.textContent = '질문을 2,000자 이하로 줄여 주세요.';
      return;
    }
    stopVoice();
    setAnswer('');
    const request = new AbortController();
    pending = request;
    controls.chatStatus.textContent = '답변을 기다리고 있습니다…';
    updateControls();
    const timer = setTimeout(() => request.abort(), maxWait);
    try {
      const response = await fetch('/api/chat/sync', {
        method: 'POST', mode: 'same-origin', credentials: 'omit', redirect: 'error',
        cache: 'no-store', referrerPolicy: 'no-referrer', signal: request.signal,
        headers: {Accept: 'application/json', 'Content-Type': 'application/json',
          Authorization: 'Bearer ' + token, 'x-openclaw-agent-id': 'dabark'},
        body: JSON.stringify({model: 'openclaw', stream: false, messages: [{role: 'user', content: question}]})
      });
      if (pending !== request) return;
      if (response.status !== 200) {
        if (response.status === 401 || response.status === 403) {
          token = '';
          controls.connection.open = true;
        }
        controls.chatStatus.textContent = httpMessage(response.status);
        return;
      }
      const body = await response.json().catch(() => null);
      if (pending !== request || request.signal.aborted) return;
      const choice = body?.choices?.[0];
      const text = choice?.message?.content;
      if (choice?.finish_reason !== 'stop' || typeof text !== 'string' || !text.trim()) {
        controls.chatStatus.textContent = '완료된 답변을 받지 못했습니다.';
        return;
      }
      setAnswer(text);
      controls.chatStatus.textContent = '답변을 받았습니다.';
      if (autoVoice) speak(text);
    } catch {
      if (pending === request) controls.chatStatus.textContent = request.signal.aborted
        ? '25초 안에 답변이 오지 않았습니다. 새 질문을 보내 주세요.'
        : '연결할 수 없습니다. 네트워크를 확인하고 새 질문을 보내 주세요.';
    } finally {
      clearTimeout(timer);
      if (pending === request) {
        if (request.signal.aborted) controls.chatStatus.textContent = '25초 안에 답변이 오지 않았습니다. 새 질문을 보내 주세요.';
        pending = null;
        updateControls();
      }
    }
  }

  function captureMessage(reason) {
    if (reason === 'denied') return '음성 전사가 거절됐습니다. 연결을 확인하거나 글로 질문하세요.';
    if (reason === 'limited') return '음성 전사 요청이 너무 많습니다. 잠시 후 다시 시도하거나 글로 질문하세요.';
    if (reason === 'no-transcript') return '음성을 인식하지 못했습니다. 다시 말하거나 글로 질문하세요.';
    return '음성 전사를 마치지 못했습니다. 글로 질문할 수도 있습니다.';
  }

  function releaseCapture(session) {
    clearTimeout(session.timer);
    if (capture !== session) return false;
    capture = null;
    updateControls();
    return true;
  }

  async function finishCapture(session) {
    if (capture !== session || !session.listening) return;
    session.listening = false;
    clearTimeout(session.timer);
    controls.chatStatus.textContent = '마이크를 끄고 질문을 확인하고 있습니다…';
    updateControls();
    try {
      const text = await session.engine.finish();
      if (!releaseCapture(session)) return;
      controls.question.value = text;
      void ask(text);
    } catch (error) {
      if (releaseCapture(session)) controls.chatStatus.textContent = captureMessage(error?.message);
    }
  }

  async function startCapture() {
    if (!canListen || !token || pending || capture) return;
    stopVoice();
    const session = {listening: false, timer: null};
    session.engine = voiceInput.create(state => {
      if (capture !== session || state.phase !== 'ERROR' || !session.listening) return;
      if (releaseCapture(session)) controls.chatStatus.textContent = state.message;
      void session.engine.cancel();
    });
    capture = session;
    controls.chatStatus.textContent = '마이크를 준비하고 있습니다…';
    updateControls();
    const started = await session.engine.start();
    if (capture !== session) return;
    if (!started) {
      releaseCapture(session);
      controls.chatStatus.textContent = '마이크를 시작하지 못했습니다. 권한을 확인하거나 글로 질문하세요.';
      return;
    }
    session.listening = true;
    // Leave margin for the final buffered PCM frame before the 10 s API limit.
    session.timer = setTimeout(() => void finishCapture(session), 9500);
    controls.chatStatus.textContent = '질문을 말하세요. 다 말한 뒤 마이크를 끄세요.';
    updateControls();
  }

  $('token-form').addEventListener('submit', event => {
    event.preventDefault();
    if (!canConnect || pending || capture) return;
    const value = controls.token.value.trim();
    controls.token.value = '';
    stopVoice();
    setAnswer('');
    if (!tokenPattern.test(value)) {
      token = '';
      controls.chatStatus.textContent = '에이전트 토큰 형식을 확인해 주세요.';
      updateControls();
      return;
    }
    token = value;
    controls.connection.open = false;
    controls.chatStatus.textContent = '토큰이 적용됐습니다. 말하거나 질문을 입력하세요.';
    updateControls();
  });
  $('question-form').addEventListener('submit', event => {
    event.preventDefault();
    void ask(controls.question.value);
  });
  controls.listen.addEventListener('click', () => {
    if (capture) void finishCapture(capture);
    else void startCapture();
  });
  controls.toggle.addEventListener('click', () => {
    if (autoVoice || confirmingVoice) {
      autoVoice = false;
      stopVoice();
      controls.voiceStatus.textContent = '자동 낭독을 껐습니다.';
    } else {
      speak('다바크 음성 확인입니다.', true);
    }
    updateControls();
  });
  controls.stop.addEventListener('click', () => {
    stopVoice();
    controls.voiceStatus.textContent = '낭독을 중지했습니다.';
  });
  controls.replay.addEventListener('click', () => { if (!capture && !pending) speak(latestAnswer); });
  window.addEventListener('pagehide', () => {
    const oldRequest = pending, oldCapture = capture;
    pending = capture = null;
    autoVoice = false;
    token = '';
    controls.token.value = '';
    controls.question.value = '';
    oldRequest?.abort();
    if (oldCapture) {
      clearTimeout(oldCapture.timer);
      void oldCapture.engine.cancel();
    }
    stopVoice();
    setAnswer('');
    controls.connection.open = true;
    controls.chatStatus.textContent = '연결 설정에서 에이전트 토큰을 적용하세요.';
    controls.voiceStatus.textContent = '';
    updateControls();
  });

  if (canSpeak) synth.getVoices();
  if (!canConnect) controls.chatStatus.textContent = '에이전트 연결은 공식 HTTPS 페이지에서만 사용할 수 있습니다. 음성 확인은 여기서도 가능합니다.';
  if (!canListen) $('mic-note').textContent = '이 브라우저는 음성 입력을 지원하지 않습니다. 글로 질문해 주세요.';
  if (!canSpeak) controls.voiceStatus.textContent = '이 브라우저는 음성 낭독을 지원하지 않습니다.';
  updateControls();
})();
