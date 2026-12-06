const assert = require('node:assert/strict');
const { test } = require('node:test');
const { TelegramChatService } = require('../dist/tasks/telegram-chat.service');
const { BranchesService } = require('../dist/branches/branches.service');

const ownerKey = 'a'.repeat(64);
const otherKey = 'b'.repeat(64);
const nonce = n => n.toString(16).padStart(32, '0');
const tick = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve: () => resolve() };
};
const gate = { redact: text => ({ text, hits: [] }) };

const llm = (overrides = {}) => ({
  provider: 'ollama',
  model: 'synthetic',
  content: '',
  latencyMs: 1,
  ok: true,
  usage: { promptTokens: 0, completionTokens: 0, estimated: true },
  ...overrides,
});

const branchOut = (parsed, overrides = {}) => ({
  branch: 'synthetic',
  temperature: 0.1,
  parsed,
  llm: llm(overrides),
});

async function terminal(read) {
  const deadline = Date.now() + 500;
  do {
    const receipt = await read();
    if (receipt.finishedAt) return receipt;
    await tick();
  } while (Date.now() < deadline);
  assert.fail('receipt did not finish');
}

function branchConfig(overrides = {}) {
  return {
    cfg: {
      agents: {
        positive: {
          provider: 'ollama', baseUrl: 'http://127.0.0.1:11437/', model: 'positive-primary',
          temperature: 1.0, topP: 0.9, numCtx: 8192,
        },
        neutral: {
          provider: 'ollama', baseUrl: 'http://127.0.0.1:11438/', model: 'neutral-primary',
          fallbackModel: 'neutral-fallback', temperature: 0.25, topP: 0.9, numCtx: 8192,
        },
        negative: { provider: 'codex-oauth', model: 'negative-high', temperature: 0.2, fallbacks: [] },
      },
      loop: { positiveCandidates: 2 },
    },
    persona: () => 'synthetic persona',
    ...overrides,
  };
}

function branchesWithOllama(chat, cfg = branchConfig()) {
  const unused = async () => { throw new Error('unexpected outbound dependency'); };
  return new BranchesService(cfg, { chat }, { complete: unused }, { available: () => false, chat: unused }, { search: unused });
}

test('BranchesService neutral recovers from a model timeout through the configured fallback once', async () => {
  const calls = [];
  const branches = branchesWithOllama(async (_messages, options) => {
    calls.push(options.model);
    if (calls.length === 1) return llm({ ok: false, model: options.model, error: 'model_timeout' });
    return llm({ model: options.model, content: JSON.stringify({ chosen: ['P1'], plan: 'use the fallback plan' }) });
  });
  const out = await branches.neutral({ mode: 'dry', source: 'api' }, 'recover from timeout', [], null, null, '', undefined, Date.now() + 1000);
  assert.deepEqual(calls, ['neutral-primary', 'neutral-fallback']);
  assert.equal(out.llm.ok, true);
  assert.equal(out.llm.model, 'neutral-fallback');
  assert.equal(out.parsed.plan, 'use the fallback plan');
});

test('TelegramChatService turns a final model timeout into a terminal unavailable receipt without replay', async () => {
  let answerAttempts = 0;
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async answerConversation() {
      answerAttempts++;
      return llm({ ok: false, error: 'model_timeout' });
    },
  }, gate);
  const pending = service.submit(nonce(1), ownerKey, { question: '안녕', history: [], axes: [] });
  const receipt = await terminal(() => service.get(pending.runId, ownerKey));
  assert.equal(receipt.status, 'error');
  assert.equal(receipt.reason, 'local_reply_unavailable');
  assert.equal(receipt.answer, undefined);
  assert.equal(answerAttempts, 1);
  assert.equal(receipt.stages.length, 1);
  assert.equal(receipt.stages[0].failure, 'provider_unavailable');
});

test('TelegramChatService records a partial branch failure and still synthesizes an escalated answer', async () => {
  const calls = [];
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async positive() {
      calls.push('positive');
      return { out: branchOut({ candidates: [{ id: 'P1', idea: 'use a bounded retry budget' }] }) };
    },
    async negative() {
      calls.push('negative');
      return branchOut(null, { ok: false, error: 'model_timeout' });
    },
    async answerConversation(_goal, analysis) {
      calls.push('synthesis');
      assert.equal(analysis.candidates[0].id, 'P1');
      assert.deepEqual(analysis.counterexamples, []);
      return llm({ content: 'Partial analysis survived with an explicit caveat.' });
    },
  }, gate);
  const input = { question: 'Compare partial branch recovery options', history: [], axes: ['positive', 'negative', 'synthesis'] };
  const pending = service.submit(nonce(2), ownerKey, input);
  const receipt = await terminal(() => service.get(pending.runId, ownerKey));
  assert.deepEqual(calls, ['positive', 'negative', 'synthesis']);
  assert.equal(receipt.status, 'escalated');
  assert.equal(receipt.reason, 'analysis_incomplete');
  assert.equal(receipt.answer, 'Partial analysis survived with an explicit caveat.');
  const negativeStage = receipt.stages.find(stage => stage.role === 'negative');
  assert.equal(negativeStage.ok, false);
  assert.equal(negativeStage.failure, 'provider_unavailable');
  assert.equal(receipt.stages.find(stage => stage.role === 'positive').ok, true);
});

test('TelegramChatService stops 401, 403, and 429 provider rejections immediately with zero replay', async () => {
  for (const [index, status, expected] of [
    [10, 401, 'provider_auth'],
    [11, 403, 'provider_auth'],
    [12, 429, 'provider_rate_limit'],
  ]) {
    let positiveAttempts = 0;
    let downstreamAttempts = 0;
    const service = new TelegramChatService({
      usesLocalConversationProviders: () => true,
      async positive() {
        positiveAttempts++;
        return { out: branchOut(null, { ok: false, error: `ollama_no_retry:HTTP ${status}` }) };
      },
      async negative() {
        downstreamAttempts++;
        return branchOut({ risks: [] });
      },
      async answerConversation() {
        downstreamAttempts++;
        return llm({ content: 'must not be reached' });
      },
    }, gate);
    const pending = service.submit(nonce(index), ownerKey, {
      question: `terminal provider status ${status}`, history: [], axes: ['positive', 'negative', 'synthesis'],
    });
    const receipt = await terminal(() => service.get(pending.runId, ownerKey));
    assert.equal(receipt.status, 'error');
    assert.equal(receipt.reason, expected);
    assert.equal(positiveAttempts, 1);
    assert.equal(downstreamAttempts, 0);
    assert.equal(receipt.stages.length, 1);
    assert.equal(receipt.stages[0].failure, expected);
  }
});

test('BranchesService neutral never replays 401, 403, or 429 into its fallback model', async () => {
  for (const status of [401, 403, 429]) {
    const calls = [];
    const branches = branchesWithOllama(async (_messages, options) => {
      calls.push(options.model);
      return llm({ ok: false, model: options.model, error: `ollama_no_retry:HTTP ${status}` });
    });
    const out = await branches.neutral({ mode: 'dry', source: 'api' }, `terminal status ${status}`, [], null, null, '', undefined, Date.now() + 1000);
    assert.deepEqual(calls, ['neutral-primary']);
    assert.equal(out.llm.ok, false);
    assert.match(out.llm.error, new RegExp(`HTTP ${status}`));
    assert.equal(out.parsed, null);
  }
});

test('concurrent receipts are isolated by owner capability and wrong owners cannot observe or cancel them', async (t) => {
  const blocker = deferred();
  const started = [];
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async answerConversation(goal) {
      const label = goal.includes('owner one') ? 'one' : 'two';
      started.push(label);
      if (label === 'one') await blocker.promise;
      return llm({ content: `done ${label}` });
    },
  }, gate);
  t.after(() => { blocker.resolve(); service.onModuleDestroy(); });
  const first = service.submit(nonce(20), ownerKey, { question: 'owner one isolation', history: [], axes: [] });
  const second = service.submit(nonce(21), otherKey, { question: 'owner two isolation', history: [], axes: [] });
  await tick();
  assert.deepEqual(started, ['one']);
  assert.throws(() => service.get(first.runId, otherKey), { status: 404 });
  assert.throws(() => service.get(second.runId, ownerKey), { status: 404 });
  assert.throws(() => service.cancel(first.runId, otherKey), { status: 404 });
  assert.throws(() => service.cancel(second.runId, ownerKey), { status: 404 });
  const cancelled = service.cancel(second.runId, otherKey);
  assert.equal(cancelled.reason, 'run_cancelled');
  blocker.resolve();
  const firstResult = await terminal(() => service.get(first.runId, ownerKey));
  assert.equal(firstResult.status, 'accepted');
  assert.equal(firstResult.answer, 'done one');
  assert.deepEqual(started, ['one']);
});

test('active cancellation holds admission until the provider drains, drops the late answer, then runs the queued successor', async (t) => {
  let release;
  const blocked = new Promise(resolve => { release = resolve; });
  const started = [];
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async answerConversation(goal) {
      const label = goal.includes('drain active') ? 'active' : 'successor';
      started.push(label);
      if (label === 'active') await blocked;
      return llm({ content: `late ${label} answer` });
    },
  }, gate);
  t.after(() => { release?.(); service.onModuleDestroy(); });
  const input = label => ({ question: `drain ${label}`, history: [], axes: [] });
  const active = service.submit(nonce(30), ownerKey, input('active'));
  const successor = service.submit(nonce(31), ownerKey, input('successor'));
  await tick();
  assert.deepEqual(started, ['active']);
  assert.equal(service.cancel(active.runId, ownerKey).status, 'cancelling');
  assert.throws(() => service.submit(nonce(32), ownerKey, input('blocked')), { status: 503, message: 'conversation_cancelling' });
  assert.equal(service.get(successor.runId, ownerKey).status, 'queued');
  assert.deepEqual(started, ['active']);
  release();
  const cancelled = await terminal(() => service.get(active.runId, ownerKey));
  assert.equal(cancelled.reason, 'run_cancelled');
  assert.equal(cancelled.answer, undefined);
  const finishedSuccessor = await terminal(() => service.get(successor.runId, ownerKey));
  assert.equal(finishedSuccessor.status, 'accepted');
  assert.equal(finishedSuccessor.answer, 'late successor answer');
  assert.deepEqual(started, ['active', 'successor']);
});

test('UTF-16 surrogate pairs survive Telegram chunk boundaries without corruption', async () => {
  const answer = `${'x'.repeat(2996)}💡${'y'.repeat(3400)}`;
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async answerConversation() {
      return llm({ content: answer });
    },
  }, gate);
  const pending = service.submit(nonce(40), ownerKey, { question: 'chunk this answer', history: [], axes: [] });
  const receipt = await terminal(() => service.get(pending.runId, ownerKey));
  assert.equal(receipt.status, 'accepted');
  assert.equal(receipt.sections[0].text, answer);
  assert.ok(receipt.chunks.length > 1);
  for (const chunk of receipt.chunks) {
    assert.ok(chunk.length <= 3000);
    assert.doesNotMatch(chunk, /[\uD800-\uDFFF]/u);
  }
  assert.equal(receipt.chunks[0].length, 2999);
  assert.ok(receipt.chunks[1].startsWith('💡'));
  assert.equal(receipt.chunks.join(''), receipt.sections.map(section => `${section.title}\n${section.text}`).join('\n\n'));
});
