const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');

const source = readFileSync('main/resources/static/js/chat-trace-ui.js', 'utf8');
const projection = new vm.Script(readFileSync('main/resources/static/js/chat-mechanism-projection.js', 'utf8'));
function overview(fields, assistant = {}) {
  const window = { location: { search: '?debug=1' }, AwxChatProgressView: { capture() {} } };
  const state = { summaryFields: {}, overview: {}, slot: {}, assistant };
  const document = { querySelector: () => null, addEventListener() {} };
  const context = vm.createContext({ window, document, state, fields, URLSearchParams });
  projection.runInContext(context);
  vm.runInContext(source.replace('  window.AwxChatTraceUi =',
    '  upsertSummary(state.assistant, fields);\n  showOverview(state, fields);\n  window.AwxChatTraceUi ='), context);
  return state.overview.textContent;
}

test('provider receipts, fusion, prompt sources and terminal sources keep separate counts', () => {
  const text = overview({
    searchProviders: [{provider: 'naver', outcome: 'OK', returnedCount: 8, afterFilterCount: 7,
      clientAttemptObserved: true, providerReceiptObserved: true}],
    retrievalFusion: { method: 'WEIGHTED_RRF', nonemptyInputs: 2, outputCount: 4 },
    executionTrace: { facts: { 'prompt.citableEvidenceCount': 3, 'finalAnswer.publicEvidenceCount': 1 } }
  });
  assert.match(text, /Naver: 검색 완료 · 반환 8건 · 필터 후 7건/);
  assert.match(text, /가중 RRF · 입력 목록 2개 · 반환 4건/);
  assert.match(text, /프롬프트 인용 가능 출처: 3/);
  assert.match(text, /최종 공개 출처: 1/);
  const limited = overview({
    searchProviders: [{ provider: 'naver', outcome: 'FAIL_SOFT', httpStatus: 429,
      clientAttemptObserved: true, providerReceiptObserved: true }]
  });
  assert.match(limited, /Naver: 요청 제한/);
  assert.doesNotMatch(limited, /Naver: 검색 완료/);
});

test('zero and missing counts are distinct and controller timing is separate from provider TTFT', () => {
  const text = overview({
    executionTrace: { facts: { 'finalAnswer.publicEvidenceCount': 0 },
      stages: [{ stage: 'stream_delivery', step: 'controller_first_body', component: 'ChatApiController',
        status: 'ok', durationMs: 25050 }] }
  });
  assert.match(text, /프롬프트 인용 가능 출처: 미관측/);
  assert.match(text, /최종 공개 출처: 0/);
  assert.match(text, /컨트롤러 시작 → 첫 본문: 25,050 ms/);
  assert.match(text, /제공자 TTFT: 미관측/);
});

test('ALLOW_NO_MEMORY is labeled as a prose and memory decision even when raw candidates exist', () => {
  const text = overview({
    executionTrace: { facts: { 'prompt.citableEvidenceCount': 6, 'finalAnswer.publicEvidenceCount': 0 },
      stages: [{ stage: 'evidence_guard', failureAction: 'allow_no_memory', returnedCount: 6 }] }
  });
  assert.match(text, /가드: 본문 허용, 메모리 저장 제외/);
  assert.match(text, /최종 공개 출처: 0 · 본문 인용 횟수: 0/);
  assert.doesNotMatch(text, /promot|승격/i);
});

test('Codex search receipts and subsystem status remain distinct from final citations', () => {
  const text = overview({ executionTrace: { facts: {
    'web.codex.control': 'auto', 'web.codex.mode': 'live', 'web.codex.searchCallObserved': true,
    'web.codex.sourcesCount': 3, 'web.codex.rescuedLegacyFailure': true,
    'chat.subsystem.codexWebState': 'VERIFIED_OK',
    'chat.subsystem.overallState': 'PARTIAL_WITH_RESIDUAL_FAILURE',
    'chat.subsystem.novaAnalyzeTimedOut': true,
    'finalAnswer.publicEvidenceCount': 1
  } } });
  assert.match(text, /Codex 검색: 정상 \/ 실시간 \/ 자동 \/ 원시 후보 3건 \/ 웹 검색 관측 \/ 기존 웹 대체/);
  assert.match(text, /하위상태: 부분 성공 · 일부 실패/);
  assert.match(text, /NovaAnalyze: 시간 초과/);
  assert.match(text, /최종 공개 출처: 1/);
});

test('subsystem badges distinguish failure, partial success and fallback recovery', () => {
  function element() {
    return {
      dataset: {}, children: [],
      querySelector(selector) { return this.children.find(child => '.' + child.className === selector); },
      prepend(child) { this.children.unshift(child); },
      replaceChildren(...children) { this.children = children; }
    };
  }
  const state = { summaryFields: {}, overview: {}, slot: {}, signals: element() };
  const fields = { executionTrace: { facts: {
    'chat.subsystem.overallState': 'PARTIAL_WITH_RESIDUAL_FAILURE',
    'chat.subsystem.legacyWebState': 'EXECUTION_FAILED',
    'chat.subsystem.agentOrchState': 'RECOVERED_BY_FALLBACK',
    'chat.subsystem.graphRagState': 'arbitrary label'
  } } };
  const window = { location: { search: '?debug=1' } };
  const document = { querySelector: () => null, addEventListener() {}, createElement: element };
  vm.runInNewContext(source.replace('  window.AwxChatTraceUi =',
    '  showOverview(state, fields);\n  showOverview(state, {});\n  window.AwxChatTraceUi ='),
  { state, fields, window, document, URLSearchParams });
  assert.equal(state.signals.children.length, 1);
  assert.deepEqual(state.signals.children[0].children.map(badge => [badge.textContent, badge.dataset.traceTone]), [
    ['전체 · 부분 성공 · 일부 실패', 'bypass'],
    ['기존 웹 · 실행 실패', 'strike'],
    ['에이전트 · 대체 경로로 복구', 'compression']
  ]);
});

test('agent verification describes an observed run and ignores route intent alone', () => {
  assert.doesNotMatch(overview({ executionTrace: { facts: {
    'rag.dynamic.route': 'HYBRID_AGENTIC_RAG'
  } } }), /nova-core|defense_verify/);
  const text = overview({ executionTrace: { facts: {
    'chat.agentOrch.executedAgents': 'nova-core',
    'chat.agentOrch.stage': 'defense_verify',
    'chat.agentOrch.verifyVerdict': 'FAILED',
    'chat.agentOrch.synergyApplied': false,
    'chat.agentOrch.roleSwapReason': 'http_429'
  } } });
  assert.match(text, /nova-core.*defense_verify.*FAILED.*http_429/);
});
