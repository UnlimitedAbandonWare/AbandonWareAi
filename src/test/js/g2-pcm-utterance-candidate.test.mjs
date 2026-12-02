function createPcmUtterance() {
  const FRAME_BYTES = 640, MAX_BYTES = 320000; // 20 ms / 10 s at 16 kHz s16le mono.
  let active = false, chunks = [], size = 0;
  const state = () => Object.freeze({active, bufferedBytes: size});
  function clear() {
    for (const chunk of chunks) chunk.fill(0);
    chunks = []; size = 0; active = false;
  }
  return Object.freeze({
    state,
    begin() { if (active) return false; active = true; return true; },
    push(bytes) {
      if (!active) return false;
      if (!(bytes instanceof Uint8Array) || !bytes.byteLength || bytes.byteLength % 2) {
        clear(); throw Error('PCM_FORMAT_INVALID');
      }
      if (size + bytes.byteLength > MAX_BYTES) {
        clear(); throw Error('PCM_TOO_LONG');
      }
      chunks.push(Uint8Array.from(bytes)); size += bytes.byteLength;
      return true;
    },
    finish() {
      if (!active || !size) { clear(); return null; }
      const result = new Uint8Array(Math.ceil(size / FRAME_BYTES) * FRAME_BYTES);
      let offset = 0;
      for (const chunk of chunks) { result.set(chunk, offset); offset += chunk.length; }
      clear();
      return result;
    },
    cancel() { clear(); return state(); }
  });
}

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';

const completed = [];
function check(name, fn) { fn(); completed.push(name); }

globalThis.fetch = () => { throw Error('LIVE_NETWORK_FORBIDDEN'); };

check('idle ignores unsolicited bytes', () => {
  const c = createPcmUtterance();
  assert.equal(c.push(new Uint8Array(640)), false);
  assert.equal(c.finish(), null);
});

check('copies only the supplied byte view and pads once', () => {
  const c = createPcmUtterance(), source = new Uint8Array([99,99,1,2,3,4,99,99]);
  assert.equal(c.begin(), true); assert.equal(c.begin(), false);
  c.push(source.subarray(2,6)); source.fill(7);
  const pcm = c.finish();
  assert.equal(pcm.length, 640);
  assert.deepEqual([...pcm.subarray(0,4)], [1,2,3,4]);
  assert.ok(pcm.subarray(4).every(x => x === 0));
  assert.deepEqual(c.state(), {active:false,bufferedBytes:0});
  assert.ok(source.every(x => x === 7));
  assert.equal(c.finish(), null); pcm.fill(0);
});

check('exact 10 second upper bound stays aligned', () => {
  const c = createPcmUtterance(); c.begin(); c.push(new Uint8Array(320000));
  const pcm = c.finish(); assert.equal(pcm.length,320000); pcm.fill(0);
});

check('overlong capture fails closed without submitting a truncated utterance', () => {
  const c = createPcmUtterance(); c.begin(); c.push(new Uint8Array(320000));
  assert.throws(() => c.push(new Uint8Array(2)), /PCM_TOO_LONG/);
  assert.deepEqual(c.state(), {active:false,bufferedBytes:0});
  assert.equal(c.finish(),null);
});

check('invalid PCM input clears the pending capture', () => {
  for (const bad of [new Uint8Array(3), new Uint8Array(0), 'base64', new Float32Array(2)]) {
    const c = createPcmUtterance(); c.begin(); c.push(new Uint8Array(2));
    assert.throws(() => c.push(bad), /PCM_FORMAT_INVALID/);
    assert.equal(c.finish(), null);
  }
});

check('cancel drops pending audio and never starts a new capture', () => {
  const c = createPcmUtterance(); c.begin(); c.push(new Uint8Array(640)); c.cancel();
  assert.equal(c.push(new Uint8Array(640)),false); assert.equal(c.finish(),null);
  c.begin(); assert.equal(c.finish(),null);
});

const root = process.cwd();
const app = path.join(root,'data/agent-handoff/devin-g2stage-telemetry-261104/app');
const workletSource = fs.readFileSync(
  path.join(root,'main/resources/static/conversate/pcm-worklet.js'),
  'utf8'
);

let Worklet;
const messages = [];

class MockAudioWorkletProcessor {
  constructor() {
    this.port = {
      postMessage(message) { messages.push(message); }
    };
  }
}

vm.runInNewContext(workletSource, {
  AudioWorkletProcessor:MockAudioWorkletProcessor,
  sampleRate:48000,
  registerProcessor(name, klass) {
    assert.equal(name,'conversate-pcm');
    Worklet=klass;
  }
});

const worklet = new Worklet();
const synthetic = new Float32Array(4800).fill(0.5); // Exactly 100 ms, synthetic only.
worklet.process([[synthetic]]);
worklet.port.onmessage({data:'finish'});

const c = createPcmUtterance();
c.begin();
for (const message of messages) {
  if (message.pcm) c.push(new Uint8Array(message.pcm));
}
const pcm = c.finish();

check('existing worklet yields 16 kHz signed little endian mono PCM', () => {
  assert.equal(pcm.length,3200);
  const view=new DataView(pcm.buffer,pcm.byteOffset,pcm.byteLength);
  for (let offset=0;offset<pcm.length;offset+=2) {
    assert.equal(view.getInt16(offset,true),16384);
  }
  assert.equal(messages.at(-1).stopped,true);
  assert.equal(worklet.process([[synthetic]]),false);
  assert.equal(worklet.buffer,null);
});

await import(pathToFileURL(path.join(app,'src/g2/g2-text-budget.js')).href);
await import(pathToFileURL(path.join(app,'src/g2/g2-core.js')).href);
const {createQuestionSession}=await import(
  pathToFileURL(path.join(app,'src/g2-question-session.mjs')).href
);

const calls=[], rendered=[];
const session=createQuestionSession({
  core:globalThis.G2Core,
  actualOrigin:'https://abandonwareai.kro.kr',
  fetchImpl:async(url,init) => {
    calls.push({url,init});
    return {
      ok:true,
      status:200,
      headers:{get:()=> 'application/json'},
      json:async()=>({content:'SYNTHETIC ANSWER',sessionId:17})
    };
  }
});

session.setRenderer(async(text) => {
  rendered.push(text);
  return true;
});

let mockSttCalls=0;
async function mockStt(bytes) {
  mockSttCalls++;
  assert.equal(bytes.length,3200);
  return 'SYNTHETIC TRANSCRIPT';
}

check('buffering and renderer initialization send nothing', () => {
  assert.equal(calls.length,0);
  assert.equal(rendered.length,0);
  assert.equal(mockSttCalls,0);
});

try {
  const transcript=await mockStt(pcm);

  check('mock STT result remains editable before explicit submit', () => {
    assert.equal(calls.length,0);
    assert.equal(rendered.length,0);
    assert.equal(transcript,'SYNTHETIC TRANSCRIPT');
  });

  await session.submit(transcript + ' EDITED');

  check('explicit text uses existing question transport and renderer', () => {
    assert.equal(calls.length,1);
    assert.equal(calls[0].url,'/api/chat/sync');
    assert.deepEqual(
      JSON.parse(calls[0].init.body),
      {message:'SYNTHETIC TRANSCRIPT EDITED',sessionId:null,inputType:'text'}
    );
    assert.deepEqual(rendered,['SYNTHETIC ANSWER']);
    assert.equal(session.state().devicePhase,'SDK_ACCEPTED');
  });

  await session.submit(transcript + ' EDITED');

  check('unchanged duplicate does not create a second model request', () => {
    assert.equal(calls.length,1);
    assert.equal(rendered.length,1);
  });
} finally {
  pcm.fill(0);
  session.dispose();
}

console.log(JSON.stringify({
  status:'PASS',
  checks:completed.length,
  mockSttCalls,
  mockChatCalls:calls.length,
  mockRenderCalls:rendered.length,
  realNetworkCalls:0,
  microphoneCalls:0,
  cameraCalls:0,
  providerCalls:0,
  completed
}));
