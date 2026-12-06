const assert = require('node:assert/strict');
const { test } = require('node:test');
const { chatDepth, TelegramChatService } = require('../dist/tasks/telegram-chat.service');
const { BranchesService } = require('../dist/branches/branches.service');

test('Telegram local counterexample requests constrain the actual Ollama reply', async () => {
  const cfg = { cfg: { agents: { negative: { temperature: 0.2 }, neutral: {
    model: 'local-neutral', baseUrl: 'http://127.0.0.1:11438', numCtx: 16384,
  } } }, persona: () => 'Find failure cases.' };
  const risk = { id: 'N1', condition: '희소 그래프에서 필요한 연결이 누락된다.', consequence: '탐색이 관련 문서에 도달하지 못한다.',
    severity: 'med', repro: '같은 질의와 k를 고정해 Recall@k를 비교한다.' };
  let attempts = 0;
  const branches = new BranchesService(cfg, {
    async chat(_messages, options) {
      attempts++;
      assert.equal(options.model, 'local-neutral');
      const format = options.json.properties.risks;
      assert.deepEqual(format.items.required, ['id', 'condition', 'consequence', 'severity', 'repro']);
      assert.ok(format.items.properties.severity.enum.includes('med'));
      return { provider: 'ollama', model: options.model, ok: true, content: JSON.stringify({ risks: [risk] }) };
    },
  });
  const out = await branches.negative({ negativeProvider: 'local' }, 'Find a counterexample.', [], null, '',
    true, false, Date.now() + 2000, undefined, true);
  assert.match(out.parsed.risks[0].claim, /연결이 누락된다.*관련 문서에 도달하지 못한다/);
  assert.equal(out.parsed.risks[0].repro, risk.repro);
  assert.equal(attempts, 1);
});

test('Korean chat selects the required analysis depth', () => {
  for (const [question, prior, depth] of [
    ['안녕, 지금 작동하고 있어?', '', 'direct'],
    ['벡터 검색이 뭐야?', '', 'information'],
    ['RAG 검색 성능을 높이려면 어떻게 해야 해?', '', 'ideas'],
    ['방금 네가 제안한 방법의 반례를 찾아봐.', '', 'critique'],
    ['반대 관점에서는 어떻게 생각해?', '', 'critique'],
    ['방금 분석한 내용에 문제가 없는지 다시 검토해 줘.', 'RAG가 뭐야?', 'critique'],
    ['제약조건을 고려해 후보별 트레이드오프를 비교하고 최적안을 골라줘.', '', 'complex'],
    ['그중에서 가장 현실적인 방법은 뭐야?', '장단점과 반례를 검토해 줘.', 'critique'],
    ['기술적으로 검증하고 재현 가능한 증거를 평가해 줘.', '', 'technical'],
  ]) assert.equal(chatDepth(question, prior), depth, question);
});

test('same request is private, idempotent, and synthesizes actual role output', async () => {
  const role = (provider, parsed) => ({ parsed, llm: { ok: true, provider, model: provider, latencyMs: 1 } });
  const calls = [];
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async positive(_task, goal, _prior, web) {
      assert.match(goal, /GraphRAG/); assert.equal(web, false);
      calls.push('positive'); return { out: role('positive', { candidates: [{ id: 'a', idea: '관계 검색' }] }) };
    },
    async neutral(task) {
      assert.equal(task.mode, 'dry'); assert.equal(task.testCommand, undefined);
      calls.push('neutral'); return role('neutral', { plan: '하이브리드 검색', chosen: ['a'] });
    },
    async negative(_task, _goal, _prior, _neutral, evidence, local) {
      assert.equal(local, true); assert.equal(evidence, ''); calls.push('negative');
      return role('local-negative', { risks: [{ id: 'N1', claim: '관계가 없는 데이터', severity: 'high', repro: '간선 제거 후 재현율을 비교한다.' }] });
    },
    async answerConversation(goal, analysis) {
      assert.match(goal, /GraphRAG/); assert.match(JSON.stringify(analysis), /관계가 없는 데이터/);
      calls.push('synthesis'); return { ...role('local', null).llm, content: '관계가 없는 데이터가 반례입니다.' };
    },
  }, { redact: text => ({ text, hits: [] }) });
  const id = '1'.repeat(32), key = 'a'.repeat(64);
  const input = { question: '그것도 반례를 찾아봐.', history: [{ question: '벡터 검색', answer: 'GraphRAG를 고려했습니다.' }] };
  const pending = service.submit(id, key, input);
  service.submit(id, key, input);
  assert.throws(() => service.get(pending.runId, 'b'.repeat(64)), { status: 404 });
  await new Promise(resolve => setImmediate(resolve));
  const result = service.get(pending.runId, key);
  assert.equal(result.status, 'accepted');
  assert.deepEqual(calls, ['positive', 'neutral', 'negative', 'synthesis']);
  assert.match(result.answer, /반례입니다/);
  assert.equal(result.stages.find(stage => stage.role === 'negative').provider, 'local-negative');
});

test('provider rejection stops the analysis sequence without replay', async () => {
  let attempts = 0;
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async positive() {
      attempts++;
      return { out: { llm: { ok: false, error: 'ollama_no_retry:HTTP 429' }, parsed: null } };
    },
  }, { redact: text => ({ text, hits: [] }) });
  const id = '2'.repeat(32), key = 'a'.repeat(64);
  const { runId } = service.submit(id, key, { question: '기술적으로 검증해 줘.', history: [] });
  await new Promise(resolve => setImmediate(resolve));
  const result = service.get(runId, key);
  assert.equal(result.reason, 'provider_rate_limit');
  assert.equal(result.verification, 'local_only');
  assert.equal(attempts, 1);
});

test('active cancellation keeps the slot until the provider drains and drops the late answer', async () => {
  let settle;
  let receivedControl;
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    answerConversation(_dialogue, _analysis, _deadline, control) {
      receivedControl = control;
      return new Promise(resolve => { settle = resolve; });
    },
  }, { redact: text => ({ text, hits: [] }) });
  const id = '3'.repeat(32), key = 'a'.repeat(64);
  const input = { question: '안녕', history: [] };
  const { runId } = service.submit(id, key, input);
  await new Promise(resolve => setImmediate(resolve));
  assert.throws(() => service.cancel(runId, 'b'.repeat(64)), { status: 404 });
  assert.equal(service.cancel(runId, key).status, 'cancelling');
  assert.equal(receivedControl.signal.aborted, true);
  assert.throws(() => service.submit('4'.repeat(32), key, input), { status: 503 });
  settle({ ok: true, model: 'local', provider: 'ollama', content: '늦게 도착한 응답' });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(service.get(runId, key).reason, 'run_cancelled');
  assert.equal(service.get(runId, key).answer, undefined);
});

test('an empty counterexample result does not satisfy an explicit review request', async () => {
  const result = (parsed) => ({ parsed, llm: { ok: true, provider: 'ollama', model: 'local', latencyMs: 1 } });
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    positive: async () => ({ out: result({ candidates: [{ id: 'P1', idea: '혼합 검색' }] }) }),
    neutral: async () => result({ chosen: ['P1'], plan: '단계별 채택' }),
    negative: async () => result({ risks: [] }),
    answerConversation: async () => ({ ...result(null).llm, content: '단계별로 검토했습니다.' }),
  }, { redact: text => ({ text, hits: [] }) });
  const key = 'a'.repeat(64);
  const { runId } = service.submit('5'.repeat(32), key, { question: '트레이드오프와 반례를 비교해 줘.', history: [] });
  await new Promise(resolve => setImmediate(resolve));
  const receipt = service.get(runId, key);
  assert.equal(receipt.counterexamples, 0);
  assert.equal(receipt.status, 'escalated');
  assert.equal(receipt.reason, 'analysis_incomplete');
  assert.equal(receipt.stages.map(stage => stage.role).join(','), 'positive,neutral,negative,revisit,synthesis');
});

const fixtureRole = (parsed, provider = 'ollama') => ({ parsed, llm: { ok: true, provider, model: 'fixture', latencyMs: 1 } });
const ownerKey = 'a'.repeat(64);
const wrongKey = 'b'.repeat(64);
const nonce = n => n.toString(16).padStart(32, '0');
const tick = () => new Promise(setImmediate);
const terminal = async (read) => {
  const deadline = Date.now() + 2500;
  do {
    const receipt = await read();
    if (receipt.finishedAt) return receipt;
    await tick();
  } while (Date.now() < deadline);
  assert.fail('receipt did not finish');
};

test('d18: one active conversation and eight concurrent queued receipts drain in FIFO order', async (t) => {
  const starts = [];
  let release;
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async answerConversation(goal) {
      starts.push(Number(goal.match(/Queue entry (\d+)/)[1]));
      if (starts.length === 1) await new Promise(resolve => { release = resolve; });
      return { ...fixtureRole(null).llm, content: 'Done' };
    },
  }, { redact: text => ({ text, hits: [] }) });
  t.after(() => { service.onModuleDestroy(); release?.(); });
  const input = n => ({ question: `Queue entry ${n}`, history: [], axes: [] });
  const receipts = await Promise.all(Array.from({ length: 9 }, (_, n) =>
    Promise.resolve().then(() => service.submit(nonce(n), ownerKey, input(n)))));
  for (const [n, receipt] of receipts.entries()) {
    assert.equal(receipt.requestId, nonce(n));
    assert.equal(receipt.runId, `rb-chat-${nonce(n)}`);
    assert.ok(Number.isFinite(Date.parse(receipt.ackAt)));
    assert.equal(receipt.status, n === 0 ? 'running' : 'queued');
    assert.equal(receipt.currentStage, n === 0 ? 'starting' : 'queued');
  }
  assert.throws(() => service.submit(nonce(9), ownerKey, input(9)), { status: 503, message: 'conversation_queue_full' });
  await tick();
  assert.deepEqual(starts, [0]);
  release();
  const results = await Promise.all(receipts.map(({ runId }) => terminal(() => service.get(runId, ownerKey))));
  assert.ok(results.every(result => result.status === 'accepted'));
  assert.deepEqual(starts, [0, 1, 2, 3, 4, 5, 6, 7, 8]);
});

async function telegramHttp(t, branches) {
  const { Test } = require('@nestjs/testing');
  const { TelegramChatController } = require('../dist/tasks/telegram-chat.controller');
  const { SecretGateService } = require('../dist/policy/secret-gate.service');
  const module = await Test.createTestingModule({
    controllers: [TelegramChatController],
    providers: [TelegramChatService, { provide: BranchesService, useValue: branches },
      { provide: SecretGateService, useValue: new SecretGateService({ cfg: { policy: { secretEnvNames: [] } } }) }],
  }).compile();
  const app = module.createNestApplication({ logger: false });
  t.after(() => app.close());
  await app.listen(0, '127.0.0.1');
  const url = `${await app.getUrl()}/runs/telegram-chat`;
  return async (method, suffix, status, body, key = ownerKey) => {
    const response = await fetch(url + suffix, {
      method, headers: { 'x-rb-cancel-capability': key, 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(2500),
    });
    assert.equal(response.status, status);
    return response.json();
  };
}

test('d18: loopback intake correlates owner, escalation, UTF-16 output, and idempotency', async (t) => {
  const calls = [];
  const reverse = { problemReframe: { original: 'Tune the threshold', reframed: 'Check the empty partition invariant' },
    invertedAssumptions: ['A partition can be empty'], alternativePaths: ['Validate inputs first'] };
  const answer = `${'x'.repeat(2996)}💡${'y'.repeat(3400)}`;
  const http = await telegramHttp(t, {
    usesLocalConversationProviders: () => true,
    positive: async () => { calls.push('positive'); return { out: fixtureRole({ candidates: [{ id: 'P1', idea: 'Partition by type' }] }) }; },
    negative: async (_task, _goal, _prior, _proposal, _evidence, localOnly, _wide, _deadline, _control, counterexample) => {
      calls.push('negative');
      assert.equal(localOnly, true);
      assert.equal(counterexample, true);
      return fixtureRole({ risks: [{ id: 'N1', claim: 'An empty partition loses its rows', severity: 'high', evidence: 'src/partition.ts:42 empty input path' }] });
    },
    reverse: async (goal, depth, priors, deadline, control, options) => {
      calls.push('reverse');
      assert.equal(goal, options.task.goal);
      assert.equal(depth, 2);
      assert.deepEqual(priors, []);
      assert.ok(deadline > Date.now());
      assert.equal(control.signal.aborted, false);
      assert.equal(options.localOnly, false);
      assert.notEqual(options.task.negativeProvider, 'local');
      return fixtureRole(reverse, goal.includes('Local fallback fixture') ? 'ollama' : 'codex-oauth');
    },
    answerConversation: async (_goal, analysis) => {
      calls.push('synthesis');
      assert.deepEqual(analysis.reverseReview, reverse);
      assert.equal(analysis.counterexamples[0].id, 'N1');
      return { ...fixtureRole(null).llm, content: answer };
    },
  });
  const axes = ['positive', 'negative', 'counterexample', 'reverse', 'synthesis'];
  for (const [n, preference, question, tier, reason] of [
    [11, 'auto', 'Compare partition tradeoffs', 'high', 'evidenced_counterexample_conflict'],
    [12, 'high', 'Local fallback fixture', 'mid', 'user_requested_high'],
  ]) {
    const input = { requestId: nonce(n), question, mode: 'reverse', axes, modelPreference: preference,
      history: [{ question: 'Why did this fail?', answer: 'The invariant is unresolved.' },
        { question: 'It still fails', answer: 'The previous change did not resolve it.' }] };
    const pending = await http('POST', '', 202, input);
    assert.equal(pending.requestId, input.requestId);
    assert.equal(pending.runId, `rb-chat-${input.requestId}`);
    assert.ok(Number.isFinite(Date.parse(pending.ackAt)));
    const route = `/${pending.runId}`;
    await http('GET', route, 404, undefined, wrongKey);
    await http('POST', '', 404, input, wrongKey);
    const receipt = await terminal(() => http('GET', route, 200));
    assert.equal(receipt.status, 'accepted');
    assert.equal(receipt.requestId, pending.requestId);
    assert.equal(receipt.ackAt, pending.ackAt);
    assert.equal(receipt.currentStage, 'finished');
    assert.deepEqual(receipt.axes, axes);
    assert.equal(receipt.escalationReason, reason);
    assert.equal(receipt.reframeRequired, true);
    assert.equal(receipt.modelTier, tier);
    assert.deepEqual(receipt.stages.map(stage => [stage.role, stage.modelTier]),
      [['positive', 'local'], ['negative', 'mid'], ['reverse_escalate', tier], ['synthesis', 'local']]);
    assert.deepEqual(receipt.stages[2].axes, ['reverse', 'causal', 'alternative']);
    assert.deepEqual(receipt.sections.map(section => section.kind), ['answer', 'review']);
    assert.equal(receipt.sections[0].text, answer);
    assert.ok(receipt.chunks.length > 1);
    for (const chunk of receipt.chunks) {
      assert.ok(chunk.length <= 3000);
      assert.doesNotMatch(chunk, /[\uD800-\uDFFF]/u);
    }
    assert.equal(receipt.chunks.join(''), receipt.sections.map(section => `${section.title}\n${section.text}`).join('\n\n'));
    assert.deepEqual(await http('POST', '', 202, input), receipt);
    await http('POST', '', 409, { ...input, modelPreference: 'local' });
  }
  assert.deepEqual(calls, ['positive', 'negative', 'reverse', 'synthesis', 'positive', 'negative', 'reverse', 'synthesis']);
});

test('d18: loopback cancellation rejects the wrong owner and drains active work before the next request', async (t) => {
  const calls = [];
  let release;
  let activeControl;
  const http = await telegramHttp(t, {
    usesLocalConversationProviders: () => true,
    async answerConversation(goal, _analysis, _deadline, control) {
      const label = /Cancellation entry \d+/.exec(goal)[0];
      calls.push(label);
      if (!activeControl) {
        activeControl = control;
        await new Promise(resolve => { release = resolve; });
      }
      return { ...fixtureRole(null).llm, content: 'Finished' };
    },
  });
  t.after(() => release?.());
  const submit = n => http('POST', '', 202, { requestId: nonce(n), question: `Cancellation entry ${n}`, history: [], axes: [] });
  const active = await submit(20);
  const queued = await submit(21);
  const successor = await submit(22);
  assert.equal(active.status, 'running');
  assert.equal(queued.status, 'queued');
  assert.equal(successor.status, 'queued');
  for (const receipt of [active, queued]) await http('POST', `/${receipt.runId}/cancel`, 404, undefined, wrongKey);
  assert.equal(activeControl.signal.aborted, false);
  const cancelled = await http('POST', `/${queued.runId}/cancel`, 200);
  assert.equal(cancelled.requestId, queued.requestId);
  assert.equal(cancelled.reason, 'run_cancelled');
  assert.equal((await http('POST', `/${active.runId}/cancel`, 200)).status, 'cancelling');
  assert.equal(activeControl.signal.aborted, true);
  assert.equal((await http('GET', `/${successor.runId}`, 200)).status, 'queued');
  release();
  const result = await terminal(() => http('GET', `/${active.runId}`, 200));
  assert.equal(result.reason, 'run_cancelled');
  assert.equal(result.answer, undefined);
  assert.equal((await terminal(() => http('GET', `/${successor.runId}`, 200))).status, 'accepted');
  assert.deepEqual(calls, ['Cancellation entry 20', 'Cancellation entry 22']);
});

test('SOL-3 counterexample: modelPreference=local with reframeRequired executes local reverse before synthesis', async () => {
  const calls = [];
  const role = (provider, parsed) => ({ parsed, llm: { ok: true, provider, model: 'local-qwen', latencyMs: 1 } });
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async positive() { calls.push('positive'); return { out: role('ollama', { candidates: [{ id: 'P1', idea: 'idempotent consumer' }] }) }; },
    async reverse(_goal, _depth, _prior, _deadline, _control, opts) {
      assert.equal(opts?.localOnly, true);
      assert.equal(opts?.task?.negativeProvider, 'local');
      calls.push('reverse');
      return role('ollama', {
        invertedAssumptions: ['offset must advance before durable persist'],
        sequenceInversion: ['persist DPAPI queue before saving offset'],
        causalChain: [{ cause: 'early offset commit', effect: 'lost message on restart' }],
        problemReframe: { original: 'retry failed poll', reframed: 'make intake durable before cursor commit' },
        alternativePaths: ['outbox journal'],
      });
    },
    async negative() {
      calls.push('negative');
      return role('ollama-local-negative', {
        risks: [{ id: 'R1', claim: '저장 직후 종료 시 유실', severity: 'high', repro: '오프셋 저장 직후 프로세스를 강제 종료해 유실 발생을 확인한다.' }],
      });
    },
    async answerConversation(_goal, analysis) {
      calls.push('synthesis');
      assert.equal(analysis.reverseReview.problemReframe.reframed, 'make intake durable before cursor commit');
      return { ...role('ollama', null).llm, content: '문제를 재정의해 영속 큐 저장 후 오프셋을 커밋합니다.' };
    },
  }, { redact: text => ({ text, hits: [] }) });
  const id = '9'.repeat(32), key = 'a'.repeat(64);
  const sub = service.submit(id, key, { question: 'This still fails. Local only.', history: [], modelPreference: 'local' });
  await new Promise(resolve => setTimeout(resolve, 20));
  const receipt = service.get(sub.runId, key);
  assert.equal(receipt.status, 'accepted');
  assert.equal(receipt.reframeRequired, true);
  assert.equal(receipt.modelTier, 'local');
  assert.ok(calls.indexOf('reverse') >= 0 && calls.indexOf('reverse') < calls.indexOf('synthesis'), `expected reverse before synthesis, got ${calls}`);
});
