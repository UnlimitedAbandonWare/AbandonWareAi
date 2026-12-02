'use strict';

const fs = require('node:fs');
const path = require('node:path');

const origin = 'https://dabark-preview.invalid';
const entry = '/assets/dabark/index.html';
const answer = '로컬 프리뷰에서 생성한 다바크 응답입니다.';
const assetTypes = new Map([
  [entry, 'text/html'],
  ['/assets/dabark/style.css', 'text/css'],
  ...['app', 'voice-input', 'camera-session', 'camera-ui'].map(name => [
    `/assets/dabark/${name}.js`, 'text/javascript'
  ]),
  ...['display-voice', 'display-snapshot'].map(name => [`/assets/display/${name}.js`, 'text/javascript'])
]);

function fixture(route, url, method, state, staticRoot) {
  const type = assetTypes.get(url.pathname);
  if (method === 'GET' && type) {
    const file = path.join(staticRoot, url.pathname);
    const contentType = `${type}; charset=utf-8`;
    if (url.pathname !== '/assets/dabark/app.js') return route.fulfill({path: file, contentType});
    const body = fs.readFileSync(file, 'utf8');
    const productionOrigin = "const origin = 'https://abandonwareai.kro.kr';";
    // Bind only the copy served inside this offline browser context to the fixture origin.
    if (body.split(productionOrigin).length !== 2) throw Error('dabark_origin_contract');
    return route.fulfill({contentType, body: body.replace(productionOrigin, `const origin = '${origin}';`)});
  }
  if (method !== 'POST') return null;
  switch (url.pathname) {
    case '/api/chat/sync':
      state.chat++;
      return route.fulfill({json: {choices: [{finish_reason: 'stop', message: {content: answer}}]}});
    case '/api/chat/transcribe':
      state.transcriptions++;
      return route.fulfill({json: {transcript: '가상 마이크로 입력한 질문입니다.'}});
    case '/api/assist/display/phone-test':
      state.camera++;
      return route.fulfill({status: 503, json: {}});
    default:
      return null;
  }
}

async function setup(context) {
  await context.addInitScript(expectedOrigin => {
    if (location.origin !== expectedOrigin || !location.pathname.endsWith('/index.html')) return;
    window.previewSpeechCount = 0;
    Object.defineProperty(window, 'speechSynthesis', {value: {
      getVoices: () => [{lang: 'ko-KR', localService: true}],
      cancel() {},
      speak(item) {
        window.previewSpeechCount++;
        queueMicrotask(() => { item.onstart?.(); item.onend?.(); });
      }
    }});
    window.SpeechSynthesisUtterance = class {
      constructor(text) { this.text = text; }
    };
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {value: async options => {
      if (!options.audio || options.video) throw new DOMException('합성 음성 전용', 'NotAllowedError');
      const track = {label: 'Synthesized audio', stop() {}};
      return {getTracks: () => [track], getAudioTracks: () => [track]};
    }});
    const channel = {connect: () => channel, disconnect() {}};
    window.AudioContext = class {
      state = 'running';
      sampleRate = 48000;
      destination = channel;
      audioWorklet = {addModule: async () => {}};
      async resume() {}
      async close() {}
      createMediaStreamSource() { return channel; }
      createGain() { return {...channel, gain: {value: 1}}; }
    };
    window.AudioWorkletNode = class {
      port = {postMessage: command => {
        if (command !== 'finish') return;
        queueMicrotask(() => {
          this.port.onmessage({data: {pcm: new ArrayBuffer(640)}});
          this.port.onmessage({data: {stopped: true}});
        });
      }};
      connect() {}
      disconnect() {}
    };
    document.addEventListener('DOMContentLoaded', () => {
      const form = document.getElementById('token-form');
      const field = document.getElementById('agent-token');
      field.value = 'awxe_' + 'x'.repeat(42) + 'A';
      form.requestSubmit();
      document.getElementById('connection').hidden = true;
      document.getElementById('chat-status').textContent = '로컬 프리뷰에서 글과 합성 음성으로 질문할 수 있습니다.';
      document.getElementById('mic-note').textContent = '말하기를 누른 뒤 듣기 끝내기를 누르면 합성 음성으로 질문합니다.';
    }, {once: true});
  }, origin);
}

module.exports = {origin, entry, answer, fixture, setup};
