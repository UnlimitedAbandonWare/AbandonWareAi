// Contract tests for A03-A08 mechanismProjection semantics (no network/API calls).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const PROJECTION_PATH = path.join(__dirname, '../main/resources/static/js/chat-mechanism-projection.js');
const TRACE_UI_PATH = path.join(__dirname, '../main/resources/static/js/chat-trace-ui.js');

function loadTraceHarness() {
  assert.ok(fs.existsSync(PROJECTION_PATH), 'chat-mechanism-projection.js must exist');
  const projectionApi = require(PROJECTION_PATH);
  const captured = new Map();
  const restored = new Map();
  const assistant = {
    dataset: { state: 'ready', sessionId: '101', turnId: '1' },
    matches: (s) => s === '.message.assistant',
    querySelector: () => ({ querySelectorAll: () => [] }),
  };
  const fakeWindow = {
    AwxChatMechanismProjection: projectionApi,
    AwxChatProgressView: {
      capture(node, summary) { captured.set(node, summary); },
      restore(node, summary, rebind) { restored.set(node, { summary, rebind }); },
    },
    ChatEvidenceGraph: { view: () => ({ status: 'ready', sources: [] }) },
  };
  const fakeDoc = {
    querySelector: () => null,
    getElementById: () => null,
    addEventListener: () => {},
  };
  const ctx = vm.createContext({
    window: fakeWindow,
    document: fakeDoc,
    WeakMap, Set, Map, Number, Object, Array, String, Boolean, Math,
    queueMicrotask: (fn) => fn(),
  });
  fakeWindow.window = fakeWindow;
  vm.runInContext(fs.readFileSync(TRACE_UI_PATH, 'utf8'), ctx);
  return { projectionApi, traceUi: fakeWindow.AwxChatTraceUi, assistant, captured, restored };
}

test('A04: observedCount distinguishes 0 from null/undefined/empty/NaN', () => {
  const { projectionApi } = loadTraceHarness();
  assert.equal(projectionApi.observedCount(0), 0);
  assert.equal(projectionApi.formatObservedCount(0), '0건');
  for (const bad of [null, undefined, '', '   ', Number.NaN, -1, 1.5]) {
    assert.equal(projectionApi.observedCount(bad), null);
    assert.equal(projectionApi.formatObservedCount(bad), '관측 정보 없음');
  }
});

test('U05: blockAssembly requires an explicit final signal after finalizing or recover=done', () => {
  const { buildMechanismProjection } = require(PROJECTION_PATH);
  const model = { id: 'model', status: 'running' };
  const recover = { id: 'recover', status: 'done' };
  const cases = [
    { status: 'finalizing', transformerBlocks: [model, { id: 'intake', status: 'finalizing' }] },
    { status: 'streaming', transformerBlocks: [model, recover] },
    { status: 'finalizing', transformerBlocks: [model, recover] },
  ];
  for (const fields of cases) {
    const projection = buildMechanismProjection(null, {}, fields);
    const { blockAssembly: assembly } = projection;
    assert.equal(assembly.liveStatus, fields.status);
    assert.equal(assembly.state, 'active');
    assert.equal(assembly.byId.answer.state, 'active');
    assert.equal(assembly.counts.assembled, 0);
    assert.equal(assembly.final, false);
    assert.equal(assembly.ready, false);
    if (fields.transformerBlocks.includes(recover)) {
      assert.equal(assembly.byId.recover.status, 'done');
      assert.equal(assembly.byId.recover.state, 'unseen');
    }

    const final = buildMechanismProjection(projection, {}, { status: 'ready' }).blockAssembly;
    assert.equal(final.final, true);
    assert.equal(final.ready, true);
    assert.equal(final.state, 'assembled');
    assert.equal(final.byId.answer.state, 'assembled');
    assert.deepEqual(final.byId.answer.evidence, ['ready.final']);
    assert.equal(final.counts.assembled, 1);
  }
});

test('A03: plan declared/enabled/delegated and transformer recover=done/finalizing never imply completion', () => {
  const { traceUi, assistant, captured } = loadTraceHarness();
  traceUi.upsertSummary(assistant, {
    planStages: [
      { stage: 'analyze.selfAsk', status: 'declared' },
      { stage: 'retrieve.dynamicChain', status: 'enabled' },
      { stage: 'fuse.rrf.weighted', status: 'delegated' },
      { stage: 'rerank.biEncoder', status: 'executed' },
    ],
    executionTrace: {
      facts: {
        'rag.dynamic.route': 'GRAPH_RAG',
        'rag.dynamic.kgActivated': false,
        'rag.dynamic.kgReason': 'excluded_by_plan',
        'finalSigmoid.score': 1,
      },
      stages: [{ stage: 'recover', status: 'done' }, { stage: 'finalizing', status: 'complete' }],
    },
  });
  const proj = captured.get(assistant)?.mechanismProjection;
  assert.ok(proj, 'mechanismProjection must be attached');
  assert.equal(proj.route.id, 'GRAPH_RAG');
  assert.equal(proj.lanes.graph.evidenceLevel, 'planned');
  assert.equal(proj.lanes.graph.returnedCount, null);
  assert.equal(proj.planStages.find((s) => s.stage === 'analyze.selfAsk').statusLabel, '계획됨');
  assert.equal(proj.planStages.find((s) => s.stage === 'rerank.biEncoder').statusLabel, '실행 관측');
  assert.notEqual(proj.planStages.find((s) => s.stage === 'rerank.biEncoder').statusLabel, '완료');
  assert.equal(proj.answerCompleted, false);
  assert.equal(proj.recoveryObserved, false);
  assert.equal(proj.accuracyPercent, null);
});

test('A04: compression splits UTF-16 memory chars vs RAG docs and flags web_vector_estimate', () => {
  const { traceUi, assistant, captured } = loadTraceHarness();
  traceUi.upsertSummary(assistant, {
    executionTrace: {
      facts: {
        'prompt.memory.compressor.activated': true,
        'prompt.memory.compressor.inputLen': 1200,
        'prompt.memory.compressor.outputLen': 600,
        'llm.call.memoryIncluded': true,
        'rag.compress.applied': true,
        'rag.compress.beforeDocs': 12,
        'rag.compress.afterDocs': 4,
        'prompt.citableEvidenceCount': 4,
        'finalAnswer.publicEvidenceCount': 2,
        'finalContextCountSource': 'web_vector_estimate',
      },
    },
  });
  const proj = captured.get(assistant).mechanismProjection;
  assert.equal(proj.memoryCompression.unit, 'chars');
  assert.equal(proj.memoryCompression.before, 1200);
  assert.equal(proj.memoryCompression.after, 600);
  assert.equal(proj.memoryCompression.reductionPercent, 50);
  assert.equal(proj.documentCompression.unit, 'docs');
  assert.equal(proj.documentCompression.before, 12);
  assert.equal(proj.documentCompression.after, 4);
  assert.equal(proj.sourceCounts.promptCitable, 4);
  assert.equal(proj.sourceCounts.publicEvidence, 2);
  assert.equal(proj.sourceCounts.isEstimate, true);
  assert.equal(proj.sourceCounts.countSourceLabel, '검색 결과 합계 추정');
});

test('A05: web OFF, codex indexed without searchCallObserved, receipts, vector UUID, fusion allowlist', () => {
  const { traceUi, assistant, captured } = loadTraceHarness();
  traceUi.upsertSummary(assistant, {
    webRequested: false,
    ragRequested: false,
    executionTrace: {
      facts: {
        'web.codex.mode': 'indexed',
        'web.codex.searchCallObserved': false,
        'web.codex.sourcesCount': 5,
        'web.codex.afterFilterCount': 3,
        'web.codex.contributedCount': 2,
        'chat.evidence.deliveryState': 'PROMOTED_WITHHELD_AT_RELEASE',
        'chat.subsystem.codexWebState': 'VERIFIED_OK',
        'chat.subsystem.codexReason': 'PROVIDER_BUSY',
      },
      searches: [
        { provider: 'brave', outcome: 'OK', returnedCount: 4, afterFilterCount: 0, clientAttemptObserved: true, providerReceiptObserved: false, providerAttemptId: 'hash:aaaaaaaaaaaa' },
        { provider: 'naver', outcome: 'CACHE_HIT', cacheHit: true, returnedCount: 2, afterFilterCount: 2, providerAttemptId: 'hash:bbbbbbbbbbbb' },
      ],
    },
    vectorRetrievals: [
      { executionId: '11111111-1111-1111-1111-111111111111', bindingVerified: true, outcome: 'OK', storeAttempts: 1, storeResponses: 1, rawMatchCount: 6, keptCount: 3 },
      { executionId: '11111111-1111-1111-1111-111111111111', bindingVerified: true, outcome: 'ZERO', storeAttempts: 1, storeResponses: 1, rawMatchCount: 0, keptCount: 0 },
    ],
    retrievalFusion: { method: 'BOGUS_METHOD', nonemptyInputs: 2, outputCount: 3 },
  });
  const proj = captured.get(assistant).mechanismProjection;
  assert.equal(proj.lanes.web.outcome, 'DISABLED_BY_REQUEST');
  assert.equal(proj.lanes.web.codex.searchObserved, false);
  assert.equal(proj.lanes.web.codex.afterFilterCount, 3);
  assert.equal(proj.lanes.web.codex.contributedCount, 2);
  assert.equal(proj.lanes.web.codex.deliveryState, 'PROMOTED_WITHHELD_AT_RELEASE');
  assert.equal(proj.evidenceDelivered, false);
  assert.equal(proj.lanes.web.rows.find((r) => r.provider === 'brave').outcome, 'UNKNOWN');
  assert.equal(proj.lanes.web.rows.find((r) => r.provider === 'naver').evidenceLevel, 'cache_observed');
  assert.equal(proj.lanes.vector.outcome, 'DISABLED_BY_REQUEST');
  assert.equal(proj.lanes.vector.hasConflict, true);
  assert.equal(proj.fusion, null);
});

test('A05/A06: WEIGHTED_RRF, KG start_observed, partial planStages merge, and explicit invalidation', () => {
  const { traceUi, assistant, captured } = loadTraceHarness();
  traceUi.upsertSummary(assistant, {
    webRequested: true,
    ragRequested: true,
    executionTrace: {
      facts: {
        'rag.dynamic.route': 'HYBRID_AGENTIC_RAG',
        'rag.dynamic.kgActivated': true,
        'rag.dynamic.kgReason': 'seeded_graph_authorized',
        'retrieval.order.executions': [{ origin: 'order_service', plan: ['VECTOR', 'KG'], handlerStarts: ['VECTOR', 'KG'], earlyStopped: false }],
        'prompt.citableEvidenceCount': 3,
      },
      searches: [
        { provider: 'brave', outcome: 'OK', returnedCount: 3, afterFilterCount: 2, clientAttemptObserved: true, providerReceiptObserved: true, providerAttemptId: 'hash:111111111111' },
        { provider: 'brave', outcome: 'OK', returnedCount: 4, afterFilterCount: 1, clientAttemptObserved: true, providerReceiptObserved: true, providerAttemptId: 'hash:222222222222' },
      ],
    },
    retrievalFusion: { method: 'WEIGHTED_RRF', nonemptyInputs: 2, outputCount: 3 },
  });
  let proj = captured.get(assistant).mechanismProjection;
  assert.equal(proj.fusion.method, 'WEIGHTED_RRF');
  assert.equal(proj.lanes.graph.evidenceLevel, 'start_observed');
  assert.equal(proj.lanes.web.isMultipleAttempts, true);

  // Partial planStages-only delivery preserves prior observations
  traceUi.upsertSummary(assistant, { planStages: [{ stage: 'prompt.build', status: 'executed' }] });
  proj = captured.get(assistant).mechanismProjection;
  assert.equal(proj.fusion.method, 'WEIGHTED_RRF');
  assert.equal(proj.sourceCounts.promptCitable, 3);

  // Explicit invalidation clears only the invalidated field
  traceUi.upsertSummary(assistant, {
    retrievalFusion: { method: 'INVALID_METHOD', nonemptyInputs: 1, outputCount: 1 },
    executionTrace: { facts: { 'chat.evidence.deliveryState': 'BAD_STATE' } },
  });
  proj = captured.get(assistant).mechanismProjection;
  assert.equal(proj.fusion, null);
  assert.equal(proj.lanes.web.codex.deliveryState, null);
  assert.equal(proj.evidenceDelivered, false);
  assert.equal(proj.lanes.graph.evidenceLevel, 'start_observed');
});

test('S03: codex indexed without searchCallObserved never claims live search observed', () => {
  const { traceUi, assistant, captured } = loadTraceHarness();
  traceUi.upsertSummary(assistant, {
    webRequested: true,
    executionTrace: {
      facts: {
        'web.codex.mode': 'indexed',
        'web.codex.searchCallObserved': false,
        'web.codex.sourcesCount': 4,
      },
    },
  });
  const proj = captured.get(assistant).mechanismProjection;
  assert.equal(proj.lanes.web.codex.mode, 'indexed');
  assert.equal(proj.lanes.web.codex.searchObserved, false);
  assert.notEqual(proj.lanes.web.evidenceLevel, 'receipt_observed');
});

test('S03: transformerBlocks recover=done alone and intake=finalizing alone never claim recovery or completion', () => {
  const { projectionApi } = loadTraceHarness();
  const rec = projectionApi.buildMechanismProjection(null, {}, { transformerBlocks: [{ recover: 'done' }] });
  assert.equal(rec.recoveryObserved, false);
  assert.equal(rec.answerCompleted, false);
  const fin = projectionApi.buildMechanismProjection(null, {}, { transformerBlocks: [{ intake: 'finalizing' }] });
  assert.equal(fin.recoveryObserved, false);
  assert.equal(fin.answerCompleted, false);
});

test('S03: FinalSigmoid=1 produces null accuracyPercent and zero 100% claim in projection JSON', () => {
  const { projectionApi } = loadTraceHarness();
  const proj = projectionApi.buildMechanismProjection(null, {}, {
    executionTrace: { facts: { FinalSigmoid: 1, 'finalSigmoidGate.score': 1 } },
  });
  assert.equal(proj.accuracyPercent, null);
  assert.equal(JSON.stringify(proj).includes('100%'), false);
});

test('S03: deliveryState transition DELIVERED -> omitted (preserved) -> INVALID (cleared) + rebind reset', () => {
  const { projectionApi } = loadTraceHarness();
  let proj = projectionApi.buildMechanismProjection(null, {}, {
    executionTrace: { facts: { 'chat.evidence.deliveryState': 'DELIVERED_TO_ANSWER' } },
  });
  assert.equal(proj.lanes.web.codex.deliveryState, 'DELIVERED_TO_ANSWER');
  assert.equal(proj.evidenceDelivered, true);

  proj = projectionApi.buildMechanismProjection(proj, {}, { executionTrace: { facts: { observedModel: 'gpt-6.2-sol' } } });
  assert.equal(proj.lanes.web.codex.deliveryState, 'DELIVERED_TO_ANSWER');
  assert.equal(proj.evidenceDelivered, true);

  proj = projectionApi.buildMechanismProjection(proj, {}, { executionTrace: { facts: { 'chat.evidence.deliveryState': 'BAD_STATE' } } });
  assert.equal(proj.lanes.web.codex.deliveryState, null);
  assert.equal(proj.evidenceDelivered, false);

  const rebound = projectionApi.buildMechanismProjection(proj, {}, {}, { rebind: true });
  assert.equal(rebound.observedModel, null);
  assert.equal(rebound.evidenceDelivered, false);
});

test('S03: rejects impossible compression after>before and impossible fusion inputs=0 out>0', () => {
  const { projectionApi } = loadTraceHarness();
  const proj = projectionApi.buildMechanismProjection(null, {}, {
    retrievalFusion: { method: 'RRF', nonemptyInputs: 0, outputCount: 2 },
    executionTrace: {
      facts: {
        'prompt.memory.compressor.activated': true,
        'prompt.memory.compressor.inputLen': 50,
        'prompt.memory.compressor.outputLen': 90,
        'rag.compress.applied': true,
        'rag.compress.beforeDocs': 2,
        'rag.compress.afterDocs': 5,
      },
    },
  });
  assert.equal(proj.fusion, null);
  assert.equal(proj.memoryCompression, null);
  assert.equal(proj.documentCompression, null);
});

test('S05: rejects free-form untrusted reason and countScope strings via token allowlist', () => {
  const { projectionApi } = loadTraceHarness();
  const proj = projectionApi.buildMechanismProjection(null, {}, {
    planStages: [
      { stage: 'analyze.selfAsk', status: 'declared', reason: 'valid_reason_1' },
      { stage: 'retrieve.dynamicChain', status: 'enabled', reason: '<script>unsafe prompt text</script>' },
    ],
    executionTrace: {
      searches: [
        { provider: 'brave', outcome: 'OK', returnedCount: 1, afterFilterCount: 1, clientAttemptObserved: true, providerReceiptObserved: true, countScope: 'unsafe raw snippet here' },
      ],
    },
  });
  assert.equal(proj.planStages[0].reason, 'valid_reason_1');
  assert.equal(proj.planStages[1].reason, null);
  assert.equal(proj.lanes.web.rows[0].countScope, null);
});

test('web receipts replace provisional rows and deduplicate only the same provider attempt', () => {
  const { projectionApi } = loadTraceHarness();
  const build = (prev, fields) => projectionApi.buildMechanismProjection(prev, {}, fields);
  const row = { provider: 'exa', outcome: 'OK', clientAttemptObserved: true, providerReceiptObserved: true,
    returnedCount: 3, afterFilterCount: 2, providerAttemptId: 'hash:111111111111' };
  const provisional = build(null, { searchProviders: [{ ...row, returnedCount: 6 }] });
  const final = build(provisional, { searchProviders: [], executionTrace: { searches: [row, row] } });
  assert.equal(final.lanes.web.rows.length, 1);
  assert.equal(final.lanes.web.rows[0].returnedCount, 3);
  assert.equal(build(final, { searchProviders: [{ ...row, returnedCount: 9 }] }).lanes.web.rows[0].returnedCount, 3);
  assert.equal(build(null, { searchProviders: [row], executionTrace: { searches: [] } }).lanes.web.rows.length, 0);
  const conflict = build(null, { executionTrace: { searches: [row, { ...row, providerReceiptObserved: false }] } });
  assert.equal(conflict.lanes.web.rows[0].outcome, 'UNKNOWN');
  const multiple = build(null, { executionTrace: { searches: [row, { ...row, provider: 'tavily' }] } });
  assert.equal(multiple.lanes.web.rows.length, 2);
  assert.equal(multiple.lanes.web.isMultipleAttempts, true);
  for (const candidate of [
    { ...row, outcome: 'TRUE_ZERO', returnedCount: 0, afterFilterCount: 0 },
    { ...row, outcome: 'FILTER_ZERO', afterFilterCount: 0 },
    { ...row, outcome: 'CACHE_HIT', cacheHit: true, clientAttemptObserved: false, providerReceiptObserved: false },
    { ...row, outcome: 'SKIPPED', clientAttemptObserved: false, providerReceiptObserved: false },
    { ...row, outcome: 'FAIL_SOFT', failureReason: 'RATE_LIMIT', httpStatus: 429 },
    { ...row, outcome: 'FAIL_SOFT', failureReason: 'TIMEOUT_OR_BUDGET', providerReceiptObserved: false }
  ]) {
    assert.equal(build(null, { searchProviders: [candidate] }).lanes.web.rows[0].outcome, candidate.outcome);
  }
});

test('provider attempts survive replay, empty final, omitted final and conflicting receipts honestly', () => {
  const { buildMechanismProjection: build, describeSearchRow } = require(PROJECTION_PATH);
  const row = { provider: 'brave', outcome: 'OK', clientAttemptObserved: true,
    providerReceiptObserved: true, httpStatus: 200, returnedCount: 2, providerAttemptId: 'hash:111111111111' };
  const rows = [row, { ...row, providerAttemptId: 'hash:222222222222' }, { ...row, provider: 'naver' }, row];
  const start = build(null, {}, { searchProviders: rows });
  assert.equal(start.lanes.web.rows.length, 3);
  const next = searches => build(start, {}, { executionTrace: { searches } }).lanes.web;
  assert.match(next(undefined).observationNote, /잠정/);
  const empty = next([]);
  assert.equal(empty.rows.length, 0);
  assert.equal(empty.outcome, 'NOT_OBSERVED');
  assert.match(empty.observationNote, /잠정.*3건/);
  assert.equal(next(rows).observationNote, null);
  const timed = next([{ ...row, queryHash: 'hash:0123456789ab', latencyMs: 83 }]);
  assert.match(describeSearchRow(timed.rows[0]).text, /0123456789ab.*83\s*ms/);
  const failed = rows.map(r => ({ ...r, outcome: 'EXCEPTION', httpStatus: null, providerReceiptObserved: false }));
  for (const observed of [true, false]) {
    const web = build(null, {}, { executionTrace: { searches: failed, facts: {
      'web.codex.invoked': observed, 'web.codex.searchCallObserved': observed,
      'web.codex.rescuedLegacyFailure': observed } } }).lanes.web;
    assert.equal(web.codex.rescuedLegacy, observed);
    assert.equal(web.rows.length, 3);
    assert.ok(web.rows.every(r => r.outcome !== 'OK' && r.reason === 'no_receipt'));
  }
  const clash = next([row, { ...row, httpStatus: 201 }]).rows[0];
  assert.equal(clash.reason, 'conflict');
  assert.equal(clash.httpStatus, null);
  const partial = build(start, {}, { executionTrace: { searches: rows, facts: {
    'search.receipts.omittedCount': 9, 'search.receipts.compacted': true } } });
  assert.match(partial.lanes.web.observationNote, /9건 생략/);
  assert.match(build(partial, {}, {}).lanes.web.observationNote, /9건 생략/);
  assert.equal(next([{ ...row, receiptKind: 'hybrid_provider_search_method' }]).rows.length, 0);
  for (const [patch, label] of [
    [{ receiptBinding: 'unknown' }, /연결 확인 불가/], [{ httpStatus: 401 }, /인증/],
    [{ httpStatus: 403 }, /인증/], [{ httpStatus: 429 }, /요청 제한/], [{ httpStatus: 503 }, /제공자 오류/],
    [{ failureClass: 'CLIENT_CANCELLED' }, /취소/], [{ failureClass: 'BREAKER_OR_COOLDOWN' }, /대기/],
    [{ failureClass: 'TIMEOUT_OR_BUDGET' }, /시간/],
    [{ failureReason: 'timeout', providerReceiptObserved: false, httpStatus: null }, /시간 초과/],
    [{ failureReason: 'CLIENT_CANCELLED', providerReceiptObserved: false, httpStatus: null }, /취소/]
  ]) {
    const failed = next([{ ...row, ...patch }, { ...row, provider: 'naver' }]).rows;
    assert.match(describeSearchRow(failed[0]).text, label);
    assert.notEqual(failed[0].outcome, 'OK');
    assert.equal(failed[1].outcome, 'OK');
  }
});

test('three observed searches with matching hashes replay once per attempt', () => {
  const { buildMechanismProjection: build, describeSearchRow } = require(PROJECTION_PATH);
  const attempts = [10, 4, 10].map((returnedCount, i) => ({
    provider: i === 2 ? 'naver' : 'brave', returnedCount, httpStatus: 200, receiptKind: 'provider_wire',
    clientAttemptObserved: true, providerReceiptObserved: true, outcome: 'OK', latencyMs: 200 + i,
    queryHash: 'hash:' + String(i % 2 + 1).repeat(12), providerAttemptId: 'hash:' + String(i + 1).repeat(12)
  }));
  const fields = { executionTrace: { searches: [...attempts, attempts[1]] } };
  const web = build(build(null, {}, fields), {}, fields).lanes.web;
  assert.deepEqual(web.rows.map(r => [r.provider, r.httpStatus, r.returnedCount]),
    [['brave', 200, 10], ['brave', 200, 4], ['naver', 200, 10]]);
  assert.equal(new Set(web.rows.map(r => r.queryHash)).size, 2);
  assert.ok(web.rows.every(r => describeSearchRow(r).text.includes(r.latencyMs + ' ms')));
});

test('web assembly preserves observed execution when a different lane is skipped', () => {
  const { buildMechanismProjection } = require(PROJECTION_PATH);
  const brave = { provider: 'brave', outcome: 'OK', returnedCount: 4, afterFilterCount: 4,
    clientAttemptObserved: true, providerReceiptObserved: true };
  const cases = [
    ['VERIFIED_OK', 'SKIPPED_BY_POLICY', [brave], {}, 'docked'],
    ['SKIPPED_BY_POLICY', 'VERIFIED_OK', [], { 'web.codex.contributedCount': 2 }, 'docked'],
    ['SKIPPED_BY_POLICY', 'SKIPPED_BY_POLICY', [], {}, 'skipped'],
    ['EXECUTION_FAILED', 'VERIFIED_OK', [brave], {}, 'detached_failed'],
    ['VERIFIED_OK', 'SKIPPED_BY_POLICY', [{ ...brave, outcome: 'CACHE_HIT', cacheHit: true }], {}, 'docked'],
    ['SKIPPED_BY_POLICY', 'PROVIDER_BUSY', [], {}, 'active'],
  ];
  for (const [legacy, codex, searches, extra, expected] of cases) {
    const trace = { facts: { 'chat.subsystem.legacyWebState': legacy, 'chat.subsystem.codexWebState': codex, ...extra }, searches };
    const live = buildMechanismProjection(null, {}, { webRequested: true, executionTrace: trace });
    const restored = buildMechanismProjection(null, {}, { webRequested: true, executionTrace: trace }, { rebind: true });
    assert.equal(live.blockAssembly.byId.web.state, expected, `${legacy}/${codex}`);
    assert.equal(restored.blockAssembly.byId.web.state, expected);
  }
  const disabled = buildMechanismProjection(null, {}, { webRequested: false, executionTrace: { searches: [brave] } });
  assert.equal(disabled.blockAssembly.byId.web.state, 'skipped');
  const skippedRows = ['brave', 'naver'].map(provider => ({ provider, outcome: 'SKIPPED' }));
  const older = buildMechanismProjection(null, {}, { webRequested: true, executionTrace: { searches: skippedRows } });
  assert.equal(older.blockAssembly.byId.web.state, 'skipped');
  const started = buildMechanismProjection(null, {}, { webRequested: true, executionTrace: {
    searches: skippedRows, facts: { 'web.codex.invoked': true },
  } });
  assert.equal(started.blockAssembly.byId.web.state, 'active');
});

test('subsystem status allowlist preserves budget and provider state across rebind', () => {
  const { buildMechanismProjection } = require(PROJECTION_PATH);
  const fields = { executionTrace: { facts: {
    'chat.subsystem.legacyWebState': 'BUDGET_EXHAUSTED',
    'chat.subsystem.codexWebState': 'PROVIDER_BUSY',
    'chat.subsystem.vectorRagState': 'some arbitrary diagnostic',
  } } };
  const live = buildMechanismProjection(null, {}, fields);
  assert.equal(live.subsystems.states.legacyWebState, 'BUDGET_EXHAUSTED');
  assert.equal(live.subsystems.states.codexWebState, 'PROVIDER_BUSY');
  assert.equal(live.subsystems.states.vectorRagState, undefined);
  assert.deepEqual(buildMechanismProjection(null, {}, fields, { rebind: true }).subsystems, live.subsystems);
});

test('verified vector store calls stay visible without inventing a retrieval outcome', () => {
  const { buildMechanismProjection } = require(PROJECTION_PATH);
  const row = { executionId: '11111111-1111-1111-1111-111111111111', bindingVerified: true,
    outcome: 'UNKNOWN', storeAttempts: 2, storeResponses: 2, rawMatchCount: null, keptCount: null };
  const project = (...vectorRetrievals) => buildMechanismProjection(null, {}, { vectorRetrievals }).lanes.vector;
  const v = project(row, row);
  assert.equal(v.storeAttempts, 2);
  assert.equal(v.storeResponses, 2);
  assert.equal(v.returnedCount, null);
  assert.equal(v.keptCount, null);
  assert.equal(v.evidenceLevel, 'summary_only');
  assert.equal(v.outcome, 'UNKNOWN');
  assert.deepEqual(v.receiptIssues, ['UNKNOWN_OUTCOME']);
  for (const patch of [{ storeResponses: 3 }, { bindingVerified: false }, { executionId: null },
    { storeAttempts: '2' }, { storeResponses: 0 }, { rawMatchCount: 4, keptCount: 2 }]) {
    assert.equal(project({ ...row, ...patch }).storeResponses, null);
  }
  const conflict = project(row, { ...row, storeResponses: 1 });
  assert.equal(conflict.hasConflict, true);
  assert.equal(conflict.storeResponses, null);
  assert.equal(project(row, { ...row, executionId: '22222222-2222-2222-2222-222222222222' }).storeAttempts, null);
});

test('separate verified store operations remain distinct and missing history never reuses an earlier answer', () => {
  const { buildMechanismProjection } = require(PROJECTION_PATH);
  const a = { executionId: '11111111-1111-1111-1111-111111111111', bindingVerified: true,
    outcome: 'UNKNOWN', storeAttempts: 2, storeResponses: 2 };
  const b = { ...a, executionId: '22222222-2222-2222-2222-222222222222', storeResponses: 1 };
  const project = (...vectorRetrievals) => buildMechanismProjection(null, {}, { vectorRetrievals });
  const live = project(a, a, b);
  assert.deepEqual(live.lanes.vector.storeOperations, [{ attempts: 2, responses: 2 }, { attempts: 2, responses: 1 }]);
  assert.equal(live.lanes.vector.storeAttempts, null);
  for (const rows of [[a, b, { ...b, storeResponses: 2 }], [a, { ...b, bindingVerified: false }],
    [a, { ...b, storeResponses: 4 }], [a, { ...b, outcome: 'OK', rawMatchCount: 2, keptCount: 1 }]]) {
    assert.equal(project(...rows).lanes.vector.storeOperations, null);
  }
  const historical = buildMechanismProjection(live, {}, { executionTrace: { facts: {} } }, { restored: true });
  assert.equal(historical.lanes.vector.historyWithoutCounts, true);
  assert.equal(historical.lanes.vector.storeOperations, undefined);
  assert.equal(historical.lanes.vector.outcome, 'NOT_OBSERVED');
});

test('vector receipts separate incomplete observations from conflicting executions', () => {
  const { buildMechanismProjection } = require(PROJECTION_PATH);
  const good = { executionId: '11111111-1111-1111-1111-111111111111', bindingVerified: true,
    outcome: 'OK', storeAttempts: 1, storeResponses: 1, rawMatchCount: 3, keptCount: 2 };
  const project = (...vectorRetrievals) => buildMechanismProjection(null, {}, { vectorRetrievals }).lanes.vector;
  assert.equal(project().outcome, 'NOT_OBSERVED');
  for (const [partial, issue] of [[{ executionId: null }, 'MISSING_EXECUTION_ID'],
    [{ bindingVerified: false }, 'UNVERIFIED_BINDING'], [{ storeResponses: null }, 'MISSING_COUNTS'],
    [{ keptCount: 4 }, 'INVALID_RECEIPT']]) {
    const vector = project({ ...good, ...partial });
    assert.equal(vector.outcome, 'UNKNOWN');
    assert.equal(vector.hasConflict, false);
    assert.deepEqual(vector.receiptIssues, [issue]);
  }
  const conflict = project(good, { ...good, keptCount: 1 }, good);
  assert.equal(conflict.hasConflict, true);
  assert.equal(conflict.keptCount, null);
  const distinct = project(good, { ...good, executionId: '22222222-2222-2222-2222-222222222222' });
  assert.equal(distinct.hasConflict, false);
  assert.equal(distinct.evidenceLevel, 'receipt_observed');
  assert.equal(distinct.keptCount, null);
  const mixed = project(good, { ...good, bindingVerified: false });
  assert.equal(mixed.hasConflict, false);
  assert.equal(mixed.keptCount, 2);
  for (const keptCount of [-1, 1.1, 1000001]) {
    assert.deepEqual(project({ ...good, keptCount }).receiptIssues, ['INVALID_RECEIPT']);
  }
});
