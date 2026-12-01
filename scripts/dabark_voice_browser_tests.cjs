const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');

const root = process.env.DABARK_TEST_ROOT || path.resolve(__dirname, '..');
const modules = [path.join(root, 'var', 'input-verify', 'node_modules', 'playwright-core'), 'playwright-core'];
const {chromium} = require(modules.find(name => { try { require.resolve(name); return true; } catch { return false; } }) || 'playwright');
const entry = '/assets/dabark/';
const origin = 'https://abandonwareai.kro.kr';
const dummy = 'awxe_' + 'x'.repeat(42) + 'A';
const answer = '첫 문장입니다. 다음 문장도 그대로 읽습니다.';
const completed = {choices: [{finish_reason: 'stop', message: {content: answer}}]};

async function onPage(run) {
  const browser = await chromium.launch({channel: 'msedge', headless: true});
  try {
    const page = await browser.newPage({viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true});
    page.setDefaultTimeout(3000);
    const errors = [], calls = [], transcriptionCalls = [], unexpected = [], photoCalls = [];
    let photoOutcome = 'answer', photoFocus = null, photoCommand = null, photoEpoch = 1;
    let transcription = {json: {transcript: '오늘 운동 계획 알려 줘'}};
    let response = {json: completed};
    page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => {
      window.speechLog = [];window.mediaTimeline=[];
      window.failNextSpeech = false;
      Object.defineProperty(window, 'speechSynthesis', {value: {
        getVoices: () => [{lang: 'ko-KR', localService: true}],
        cancel() {window.mediaTimeline.push('speech-cancel');},
        speak(item) {
          window.speechLog.push(item.text);
          queueMicrotask(() => {
            if (window.failNextSpeech) {
              window.failNextSpeech = false;
              item.onerror?.({error: 'not-allowed'});
            } else { item.onstart?.(); item.onend?.(); }
          });
        }
      }});
      window.SpeechSynthesisUtterance = class {constructor(text) {this.text = text;}};
      window.audioEvents = [];
      Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {value: async options => {
        window.mediaTimeline.push('mic-open');
        window.audioEvents.push(options.audio.echoCancellation ? 'mic-open' : 'missing-echo-cancel');
        const track = {label: 'Synthetic', stop() {window.audioEvents.push('mic-stop');}};
        return {getTracks: () => [track], getAudioTracks: () => [track]};
      }});
      const channel = {connect: () => channel, disconnect() {}};
      window.AudioContext = class {
        constructor() {
          this.state = 'running'; this.sampleRate = 48000; this.destination = channel;
          this.audioWorklet = {addModule: async url => {window.audioEvents.push(url);}};
        }
        resume() {return Promise.resolve();}
        close() {return Promise.resolve();}
        createMediaStreamSource() {return channel;}
        createGain() {return {...channel, gain: {value: 1}};}
      };
      window.AudioWorkletNode = class {
        constructor(_context, name) {
          window.audioEvents.push(name);
          window.testAudioPort = this.port = {postMessage: name => {
            if (name === 'finish') queueMicrotask(() => this.port.onmessage({data: {stopped: true}}));
          }};
        }
        connect() {return channel;}
        disconnect() {}
      };
    });
    await page.route('**/*', route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin === origin && url.pathname === '/api/chat/transcribe') {
        transcriptionCalls.push({method: request.method(), auth: request.headers().authorization,
          contentType: request.headers()['content-type'], pcm: request.postDataBuffer()});
        return route.fulfill(transcription);
      }
      if (url.origin === origin && url.pathname === '/assets/display/display-voice.js')
        return route.fulfill({path: path.join(root, 'main/resources/static/assets/display/display-voice.js'),
          contentType: 'text/javascript; charset=utf-8'});
      if (url.origin === origin && url.pathname === '/api/chat/sync') {
        calls.push({method: request.method(), auth: request.headers().authorization,
          agent: request.headers()['x-openclaw-agent-id'], body: request.postDataJSON()});
        return route.fulfill(response);
      }
      if (url.origin === origin && url.pathname === '/assets/display/display-snapshot.js')
        return route.fulfill({path:path.join(root,'main/resources/static/assets/display/display-snapshot.js'),contentType:'text/javascript; charset=utf-8'});
      if (url.origin === origin && url.pathname.startsWith('/api/assist/display/')) {
        const action=url.pathname.slice('/api/assist/display/'.length),body=request.postDataJSON();photoCalls.push({action,body});
        if(photoOutcome==='denied')return route.fulfill({status:403,json:{}});
        let value={assistId:'11111111-1111-4111-8111-111111111111',epoch:photoEpoch,ready:true,focusProducer:true,focus:photoFocus,focusControl:photoCommand};
        if(action==='focus/settings/read')value={settingsVersion:1,settings:{enabled:false,snapshot:{enabled:false}}};
        if(action==='focus/open')value=photoFocus={serverInstanceId:'server',activationId:'activation',answerVersion:0,active:true,phase:'LISTENING'};
        if(action==='focus/input'){
          photoFocus={...photoFocus,questionText:body.text,turnId:'turn',phase:'SNAPSHOT'};
          photoCommand={kind:'snapshot',requestId:body.requestId,captureId:'capture-'+photoEpoch,source:'DUAL',sources:['phone','watch'],expiresInMs:3000};value=photoFocus;
        }
        if(action==='focus/snapshot/claim')value={claimed:true,granted:true};
        if(action==='focus/snapshot/result'){
          photoCommand=null;photoFocus={...photoFocus,phase:'ANSWER_READY',answerVersion:1,answerComplete:true,
            answerText:body.imageBase64?'사진에 대한 답변입니다.':'',reason:body.imageBase64?null:'snapshot_unusable'};value={accepted:true};
        }
        if(action==='link/code')value={code:'123456',validForMs:120000};
        return route.fulfill({json:value});
      }
      const types = {'index.html':'text/html', 'app.js':'text/javascript', 'voice-input.js':'text/javascript', 'style.css':'text/css',
        'camera-session.js':'text/javascript','camera-ui.js':'text/javascript'};
      const file = url.pathname.startsWith(entry) && url.pathname.slice(entry.length);
      if (url.origin === origin && types[file]) {
        const asset = path.join(root, 'main', 'resources', 'static', 'assets', 'dabark', file);
        return fs.existsSync(asset)
          ? route.fulfill({path: asset, contentType: types[file] + '; charset=utf-8'})
          : route.fulfill({status: 404, body: 'Dabark asset missing'});
      }
      unexpected.push(url.pathname);
      return route.abort();
    });
    const loaded = await page.goto(origin + entry + 'index.html');
    assert.equal(loaded.status(), 200, 'standalone Dabark page is not available');
    const readSpeech = () => page.evaluate(() => window.speechLog);
    const useToken = async () => {
      await page.locator('#agent-token').fill(dummy);
      await page.locator('#use-token').click();
      assert.equal(await page.locator('#agent-token').inputValue(), '');
    };
    const voiceInput = async () => {
      const listen = page.locator('#listen');
      await listen.click();
      await page.getByText('질문을 말하세요. 다 말한 뒤 마이크를 끄세요.', {exact: true}).waitFor();
      await page.evaluate(() => {
        const pcm = new ArrayBuffer(640);
        new Uint8Array(pcm).fill(17);
        window.testAudioPort.onmessage({data: {pcm}});
      });
      await listen.click();
    };
    await run({page, calls, readSpeech, useToken, voiceInput, transcriptionCalls, photoCalls,
      photoOutcome: value => {photoOutcome=value;},
      invalidatePhoto:()=>{photoFocus={...photoFocus,activationId:'changed',active:false,cameraMode:false};},
      respond: value => {response = value;}, transcribe: value => {transcription = value;}});
    assert.deepEqual(errors, []);
    assert.deepEqual(unexpected, []);
  } finally { await browser.close(); }
}

test('microphone startup errors release typing and ignore a late permission result',async()=>onPage(async({page,calls,useToken})=>{
  await useToken();
  await page.evaluate(()=>{
    window.captureCancels=0;
    window.DisplayVoice.createCapture=({onChange})=>({start:()=>new Promise(resolve=>{
      window.resolvePermission=resolve;window.failPermission=()=>onChange({phase:'ERROR',message:'마이크 권한 대기 시간이 끝났습니다.'});
    }),stop:async()=>{window.captureCancels++;}});
  });
  await page.locator('#listen').click();assert.equal(await page.locator('#send').isDisabled(),true);
  await page.evaluate(()=>window.failPermission());
  assert.equal(await page.locator('#send').isEnabled(),true);assert.equal(await page.locator('#listen').isEnabled(),true);
  assert.equal(await page.locator('#use-token').isEnabled(),true);
  assert.equal(await page.evaluate(()=>window.captureCancels),1);
  await page.evaluate(()=>window.resolvePermission(true));
  assert.equal(await page.locator('#listen').textContent(),'말하기');assert.equal(calls.length,0);
}));

test('unsettled microphone permission has an app deadline and permits a typed question',async()=>onPage(async({page,calls,useToken})=>{
  await useToken();await page.evaluate(()=>{
    const original=window.setTimeout;
    window.setTimeout=(fn,ms,...args)=>original(fn,ms===12000?0:ms,...args);
    window.DisplayVoice.createCapture=()=>({start:()=>new Promise(()=>{}),stop:async()=>{}});
  });
  await page.locator('#listen').click();await page.waitForTimeout(30);
  assert.equal(await page.locator('#send').isEnabled(),true);
  await page.locator('#question').fill('합성 텍스트 질문');await page.locator('#send').click();
  await page.getByText('답변을 받았습니다.',{exact:true}).waitFor();assert.equal(calls.length,1);
}));

test('mobile: one spoken question reuses exactly one native G2 completion; replay is local', async () => onPage(async ({page, calls, readSpeech, useToken, voiceInput, transcriptionCalls}) => {
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await useToken();
  await page.locator('#voice-toggle').click();
  assert.equal((await readSpeech()).length, 1, 'local audio check on the user gesture');
  await voiceInput();
  await page.getByText('답변을 받았습니다.', {exact: true}).waitFor();
  assert.equal(await page.locator('#answer-text').textContent(), answer);
  assert.equal(await page.locator('#answer-view').getAttribute('open'), null);
  assert.equal(calls.length, 1);
  assert.deepEqual(transcriptionCalls.map(({method, auth, contentType, pcm}) => [method, !!auth, contentType, pcm.length, pcm[0]]),
    [['POST', false, 'application/octet-stream', 640, 17]]);
  assert.deepEqual(await page.evaluate(() => window.audioEvents),
    ['mic-open', '/assets/display/pcm-worklet.js', 'conversate-pcm', 'mic-stop']);
  assert.equal(calls[0].method, 'POST');
  assert.equal(calls[0].auth === 'Bearer ' + dummy, true);
  assert.deepEqual(calls[0].body, {model: 'openclaw', stream: false, messages: [{role: 'user', content: '오늘 운동 계획 알려 줘'}]});
  assert.equal((await readSpeech()).at(-1), answer);
  await page.locator('#replay').click();
  assert.deepEqual((await readSpeech()).slice(1), [answer, answer]);
  assert.equal(calls.length, 1);
  assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
}));

test('two turns send only the current question in the Dabark namespace', async () => onPage(async ({page, calls, useToken}) => {
  await useToken();
  const questions = ['첫 번째 질문', '두 번째 질문'];
  for (const question of questions) {
    await page.locator('#question').fill(question);
    await page.locator('#send').click();
    await page.getByText('답변을 받았습니다.', {exact: true}).waitFor();
  }
  assert.deepEqual(calls.map(call => call.body.messages),
    questions.map(content => [{role: 'user', content}]));
  assert.deepEqual(calls.map(call => call.agent), ['dabark', 'dabark']);
}));

test('incomplete replies and authorization failures stay silent and never retry', async () => onPage(async ({page, calls, readSpeech, useToken, respond}) => {
  await useToken();
  await page.locator('#voice-toggle').click();
  respond({json: {choices: [{finish_reason: 'length', message: {content: '미완료 답변'}}]}});
  await page.locator('#question').fill('질문 하나');
  await page.locator('#send').click();
  await page.getByText('완료된 답변을 받지 못했습니다.', {exact: true}).waitFor();
  respond({status: 403, body: 'denied'});
  await page.locator('#question').fill('질문 둘');
  await page.locator('#send').click();
  await page.getByText(/연결 토큰을 확인/).waitFor();
  assert.equal(await page.locator('#send').isDisabled(), true);
  assert.equal(await page.locator('#replay').isDisabled(), true);
  assert.equal((await readSpeech()).length, 1);
  assert.equal(calls.length, 2);
}));

test('the first blocked sound check leaves auto voice off and can be retried on the next tap', async () => onPage(async ({page, readSpeech}) => {
  await page.evaluate(() => { window.failNextSpeech = true; });
  const toggle = page.locator('#voice-toggle');
  await toggle.click();
  await page.getByText(/소리를 재생하지 못했습니다/).waitFor();
  assert.equal(await toggle.getAttribute('aria-pressed'), 'false');
  await toggle.click();
  await page.getByText('자동 낭독이 켜져 있습니다.', {exact: true}).waitFor();
  assert.equal(await toggle.getAttribute('aria-pressed'), 'true');
  assert.equal((await readSpeech()).length, 2);
}));

test('invalid replacement disconnects the previous credential before another question', async () => onPage(async ({page, calls, useToken}) => {
  await useToken();
  await page.getByText('연결 설정', {exact: true}).click();
  await page.locator('#agent-token').fill('invalid');
  await page.locator('#use-token').click();
  assert.equal(await page.locator('#send').isDisabled(), true);
  assert.equal(calls.length, 0);
}));

test('transcription refusal stops the microphone without generating a G2 response or retrying', async () => onPage(async ({page, calls, readSpeech, useToken, voiceInput, transcriptionCalls, transcribe}) => {
  await useToken();
  transcribe({status: 403, body: 'denied'});
  await voiceInput();
  await page.getByText(/음성 전사가 거절됐습니다/).waitFor();
  assert.equal(calls.length, 0);
  assert.equal(transcriptionCalls.length, 1);
  assert.deepEqual(await readSpeech(), []);
  assert.equal(await page.evaluate(() => window.audioEvents.at(-1)), 'mic-stop');
}));

test('camera: explicit capture uses existing relay and photo answer, preserving native voice contract',async()=>onPage(async({page,photoCalls,calls,useToken})=>{
  await useToken();assert.equal(photoCalls.length,0);
  await page.evaluate(()=>{window.DisplaySnapshot.createSnapshotter=()=>({stop(){},captureOnce:async()=>({ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'})});});
  await page.locator('#camera-connect').click();await page.locator('#camera-ask').waitFor({state:'visible'});
  await page.locator('#camera-scenario').selectOption('development');await page.locator('#question').fill('이 오류를 설명해 줘');
  await page.locator('#camera-ask').click();await page.getByText('사진 답변을 받았습니다.',{exact:true}).waitFor();
  assert.equal(calls.length,0);assert.equal(photoCalls.filter(c=>c.action==='focus/snapshot/result').length,1);
  assert.ok(photoCalls.find(c=>c.action==='focus/input').body.text.includes('개발 관련 대화'));
  assert.equal(await page.locator('#send').isEnabled(),true);
  if(process.env.DABARK_SCREENSHOT_DIR)await page.screenshot({path:path.join(process.env.DABARK_SCREENSHOT_DIR,'dabark-camera-mobile.png'),fullPage:true});
  await page.locator('#camera-disconnect').click();await page.locator('#question').fill('일반 음성 질문');await page.locator('#send').click();
  await page.getByText('답변을 받았습니다.',{exact:true}).waitFor();assert.equal(calls.length,1);
  assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0);
}));

test('camera: no images returns to normal voice controls without inventing a picture answer',async()=>onPage(async({page,photoCalls,calls,useToken})=>{
  await useToken();await page.evaluate(()=>{window.DisplaySnapshot.createSnapshotter=()=>({stop(){},captureOnce:async()=>({ok:false,error:'camera_black_frame'})});});
  await page.locator('#camera-connect').click();await page.locator('#camera-ask').click();
  await page.getByText(/두 카메라에서 사용할 사진을 받지 못했습니다/).waitFor();
  assert.equal(await page.locator('#listen').isEnabled(),true);assert.equal(await page.locator('#camera-answer').isHidden(),true);
  assert.equal(photoCalls.filter(c=>c.action==='focus/snapshot/result').length,1);assert.equal(calls.length,0);
}));

test('camera: denied connection stops without retry and leaves native voice available',async()=>onPage(async({page,photoCalls,useToken,photoOutcome})=>{
  await useToken();photoOutcome('denied');await page.locator('#camera-connect').click();
  await page.getByText(/카메라 연결 권한을 확인하세요/).waitFor();assert.equal(photoCalls.length,1);
  assert.equal(await page.locator('#listen').isEnabled(),true);assert.equal(await page.locator('#camera-ask').isDisabled(),true);
}));

test('camera: watch layout fits 200px and pagehide stops waiting capture',async()=>onPage(async({page,photoCalls})=>{
  await page.setViewportSize({width:200,height:320});
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  if(process.env.DABARK_SCREENSHOT_DIR)await page.screenshot({path:path.join(process.env.DABARK_SCREENSHOT_DIR,'dabark-camera-watch.png'),fullPage:true});
  await page.evaluate(()=>{window.snapshotStops=0;window.DisplaySnapshot.createSnapshotter=()=>({stop(){window.snapshotStops++;},captureOnce:()=>new Promise(()=>{})});});
  await page.locator('#camera-source').selectOption('watch');await page.locator('#camera-connect').click();await page.locator('#camera-ask').click();
  await page.getByText(/이 기기의 사진을 확인 중/).waitFor();await page.evaluate(()=>window.dispatchEvent(new Event('pagehide')));
  assert.ok(await page.evaluate(()=>window.snapshotStops>0));assert.equal(photoCalls.some(c=>c.action==='focus/snapshot/result'),false);
}));

test('camera: photo microphone stops synthesis first and blocks sound-check until stopped',async()=>onPage(async({page,useToken})=>{
  await useToken();await page.locator('#camera-connect').click();
  await page.evaluate(()=>{window.audioEvents=[];window.mediaTimeline=[];});await page.locator('#camera-voice').click();
  await page.getByText(/사진에 대해 질문하세요/).waitFor();
  const events=await page.evaluate(()=>window.mediaTimeline);
  assert.ok(events.indexOf('speech-cancel')>=0&&events.indexOf('speech-cancel')<events.indexOf('mic-open'));
  assert.equal(await page.locator('#voice-toggle').isDisabled(),true);
  await page.locator('#camera-cancel').click();assert.equal(await page.locator('#voice-toggle').isEnabled(),true);
}));

test('camera: pagehide during a photo request preserves native token-cleared state',async()=>onPage(async({page,useToken})=>{
  await useToken();await page.evaluate(()=>{window.DisplaySnapshot.createSnapshotter=()=>({stop(){},captureOnce:()=>new Promise(()=>{})});});
  await page.locator('#camera-connect').click();await page.locator('#camera-ask').click();
  await page.getByText(/이 기기의 사진을 확인 중/).waitFor();await page.evaluate(()=>window.dispatchEvent(new Event('pagehide')));
  for(const id of ['send','listen','replay'])assert.equal(await page.locator('#'+id).isDisabled(),true,id);
}));

test('camera: invalidated capture unlocks UI and discards late output',async()=>onPage(async({page,useToken,photoCalls,invalidatePhoto})=>{
  await useToken();await page.evaluate(()=>{window.snapshotStops=0;window.DisplaySnapshot.createSnapshotter=()=>({stop(){window.snapshotStops++;},captureOnce:()=>new Promise(resolve=>window.releasePhoto=resolve)});});
  await page.locator('#camera-connect').click();await page.locator('#camera-ask').click();
  await page.getByText(/이 기기의 사진을 확인 중/).waitFor();assert.equal(await page.locator('#send').isDisabled(),true);
  invalidatePhoto();await page.waitForFunction(()=>!document.getElementById('native-controls').disabled);
  assert.equal(await page.locator('#send').isEnabled(),true);assert.ok(await page.evaluate(()=>window.snapshotStops>0));
  await page.evaluate(()=>window.releasePhoto({ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'}));
  assert.equal(photoCalls.some(c=>c.action==='focus/snapshot/result'),false);
}));
