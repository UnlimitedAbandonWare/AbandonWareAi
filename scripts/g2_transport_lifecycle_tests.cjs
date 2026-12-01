'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const core = require(process.env.G2_LIFECYCLE_SOURCE || '../main/resources/static/assets/g2-display/g2-core.js');
const flush = () => new Promise(resolve => setImmediate(resolve));
const responseBody = {content: 'Grounded answer. 다음 문장.', sessionId: 7,
  evidence: [{title: 'Public evidence', marker: '1', source: 'https://example.org/evidence'}]};

function fixture({ignoreAbort = false, deferBody = false} = {}) {
  const calls = [], timers = new Map();
  let serial = 0, active = 0, aborts = 0;
  const client = core.createClient({
    setTimer(fn, ms) { const id = ++serial; timers.set(id, {fn, ms}); return id; },
    clearTimer(id) { timers.delete(id); },
    fetchImpl(url, options) {
      active++;
      return new Promise((resolve, reject) => {
        let ended = false, rejectBody;
        const end = () => { if (!ended) { ended = true; active--; } };
        const call = {url, options, reply(body = responseBody, status = 200) {
          if (!deferBody || status !== 200) end();
          resolve({ok: status === 200, status, headers: {get: () => null},
            json: () => deferBody ? new Promise((done, failed) => {
              rejectBody = failed; call.body = value => {end(); done(value);};
            }) : Promise.resolve(body)});
        }};
        options.signal?.addEventListener('abort', () => {
          aborts++;
          if (!ignoreAbort) {end(); reject(Error('aborted')); rejectBody?.(Error('aborted'));}
        }, {once: true});
        calls.push(call);
      });
    }
  });
  return {client, calls, timers, get active() {return active;}, get aborts() {return aborts;},
    fire() {const [id, timer] = timers.entries().next().value; timers.delete(id); timer.fn();}};
}

async function measure(iterations = 100) {
  const report = {units: 'deterministic client transport counts', iterations,
    input: 'same question, default budget, pending synthetic fetch; no provider calls', cases: {}};
  for (const action of ['reset', 'deadline']) {
    const f = fixture();
    const promises = [];
    let settled = 0;
    for (let i = 0; i < iterations; i++) {
      f.client.setMessage('same question');
      promises.push(f.client.submit().then(() => settled++));
      if (action === 'deadline') f.fire();
      f.client.newConversation();
    }
    await flush();
    report.cases[action] = {requests: f.calls.length, active: f.active, aborts: f.aborts,
      settled, timers: f.timers.size};
    for (const call of f.calls) call.reply();
    await Promise.all(promises);
  }
  const f = fixture(); f.client.setMessage('same question');
  const done = f.client.submit(); f.calls[0].reply(); await done;
  report.quality = {projectedAnswerAndEvidenceUnchanged:
    JSON.stringify(f.client.state.result) === JSON.stringify(core.projectResponse(responseBody)),
    completedTransportNotAborted: f.aborts === 0, requests: f.calls.length, timers: f.timers.size};
  return report;
}

function registerTests() {
  test('reset aborts the old transport and settles submit without waiting for a response', async () => {
    const f = fixture(); f.client.setMessage('question');
    let settled = false;
    const pending = f.client.submit().then(() => {settled = true;});
    f.client.newConversation(); await flush();
    assert.equal(f.calls[0].options.signal?.aborted, true);
    assert.equal(settled, true); assert.equal(f.active, 0); assert.equal(f.timers.size, 0);
    assert.equal(f.client.state.phase, 'IDLE'); await pending;
  });
  test('deadline aborts transport once, reports unknown outcome and never retries', async () => {
    const f = fixture(); f.client.setMessage('question');
    const pending = f.client.submit(); f.fire(); await pending;
    assert.equal(f.calls[0].options.signal?.aborted, true);
    assert.equal(f.client.state.error.code, 'outcome-unknown');
    await f.client.submit(); assert.equal(f.calls.length, 1);
    assert.equal(f.active, 0); assert.equal(f.aborts, 1); assert.equal(f.timers.size, 0);
  });
  test('an ignored abort and late response cannot release the next request resources', async () => {
    const f = fixture({ignoreAbort: true}); f.client.setMessage('old');
    const old = f.client.submit(); f.client.newConversation(); f.client.setMessage('new');
    const current = f.client.submit(); f.calls[0].reply(); await old; await flush();
    assert.equal(f.client.state.phase, 'LOADING'); assert.equal(f.timers.size, 1);
    assert.equal(f.calls[1].options.signal?.aborted, false);
    f.fire(); await current; assert.equal(f.calls[1].options.signal.aborted, true);
    assert.equal(f.client.state.error.code, 'outcome-unknown'); assert.equal(f.timers.size, 0);
  });
  test('deadline also aborts a stalled response body without publishing a partial answer', async () => {
    const f = fixture({deferBody: true}); f.client.setMessage('question');
    const pending = f.client.submit(); f.calls[0].reply(); await flush(); f.fire(); await pending;
    assert.equal(f.calls[0].options.signal?.aborted, true); assert.equal(f.active, 0);
    assert.equal(f.client.state.result, null); assert.equal(f.client.state.error.code, 'outcome-unknown');
  });
  test('normal completion preserves answer, evidence, budget and one-request contract', async () => {
    const f = fixture(); f.client.setMessage('question');
    const pending = f.client.submit(); f.calls[0].reply(); await pending; await f.client.submit();
    assert.deepEqual(f.client.state.result, core.projectResponse(responseBody));
    assert.equal(f.client.state.phase, 'RESULT'); assert.equal(f.calls.length, 1);
    assert.equal(f.calls[0].options.headers['X-Budget-Ms'], '20000');
    assert.equal(f.calls[0].options.credentials, 'same-origin');
    assert.equal(f.aborts, 0); assert.equal(f.timers.size, 0);
  });
  for (const status of [401, 403, 429]) test('HTTP ' + status + ' is terminal without retry', async () => {
    const f = fixture(); f.client.setMessage('question');
    const pending = f.client.submit(); f.calls[0].reply(null, status); await pending;
    await f.client.submit(); assert.equal(f.calls.length, 1);
    assert.equal(f.client.state.phase, 'ERROR'); assert.equal(f.client.state.result, null);
    assert.equal(f.timers.size, 0); f.client.newConversation(); assert.equal(f.aborts, 0);
  });
  test('100 same-input resets and deadlines leave no live transports, timers or promises', async () => {
    const report = await measure();
    for (const values of Object.values(report.cases)) {
      assert.deepEqual(values, {requests: 100, active: 0, aborts: 100, settled: 100, timers: 0});
    }
    assert.equal(report.quality.projectedAnswerAndEvidenceUnchanged, true);
    assert.equal(report.quality.completedTransportNotAborted, true);
  });
}

if (process.argv.includes('--measure')) {
  measure().then(report => {
    const destination = process.argv[process.argv.indexOf('--measure') + 1];
    require('node:fs').writeFileSync(path.resolve(destination), JSON.stringify(report, null, 2) + '\n');
    console.log(JSON.stringify(report));
  }).catch(error => {console.error(error.message); process.exitCode = 1;});
} else registerTests();
