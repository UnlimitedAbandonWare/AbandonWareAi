const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const chat = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
const topLevel = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;

function declaration(name) {
  const start = new RegExp('\n(?:function|const) ' + name + '\\b').exec(chat);
  assert.ok(start, 'chat.js declaration missing: ' + name);
  const rest = chat.slice(start.index + 1);
  const next = topLevel.exec(rest);
  return next ? rest.slice(0, next.index) : rest;
}

function loadEmptyEvidenceHelpers() {
  const context = vm.createContext({
    Set,
    UNKNOWN_ANSWER_MODES: new Set(),
  });
  const functions = [
    'normalizedAnswerMode', 'finalAnswerMode', 'projectExecutionTraceForEvidence',
    'evidenceTraceFacts', 'boundedEvidenceCount', 'hasPositiveEvidenceCount',
    'successfulRetrievalCount', 'evidenceRetrievalRows', 'allExecutedRetrievalsZero',
    'webRetrievalReturnedHits', 'finalVerificationIncompleteWithZeroPublicCitations',
    'emptyEvidenceState'
  ];
  vm.runInContext(functions.map(declaration).join('\n'), context);
  return context;
}

test('distinguishes timeout, auth restriction, true zero, and non-search general answers', () => {
  const { emptyEvidenceState } = loadEmptyEvidenceHelpers();

  const timeoutState = emptyEvidenceState({
    answerMode: 'RAG',
    executionTrace: {
      facts: { 'chat.search.light.requested': true },
      searches: [{ provider: 'Naver', outcome: 'TIMEOUT_OR_BUDGET', returnedCount: 0 }]
    }
  });
  assert.equal(timeoutState.badgeLabel, '검색 확인 미완료');

  const requestedWithoutReceipt = emptyEvidenceState({
    answerMode: 'RAG',
    executionTrace: {
      facts: {
        'chat.search.light.requested': true,
        'finalAnswer.releaseReason': 'unresolved_identity_clarification_required'
      },
      searches: []
    }
  });
  assert.equal(requestedWithoutReceipt.badgeLabel, '검색 확인 미완료');

  const restricted = emptyEvidenceState({
    answerMode: 'RAG',
    executionTrace: {
      facts: {},
      searches: [{ provider: 'Brave', outcome: 'RATE_LIMIT', returnedCount: 0 }]
    }
  });
  assert.equal(restricted.badgeLabel, '검색 제한·설정 확인');

  const trueZero = emptyEvidenceState({
    answerMode: 'RAG',
    executionTrace: {
      facts: {},
      searches: [{ provider: 'Naver', outcome: 'TRUE_ZERO', returnedCount: 0 }]
    }
  });
  assert.equal(trueZero.badgeLabel, '검색 결과 없음');

  const generalDirect = emptyEvidenceState({
    answerMode: 'ALL_ROUNDER',
    executionTrace: {
      facts: { 'rag.dynamic.route': 'DIRECT_ANSWER' },
      searches: [{ provider: 'Naver', outcome: 'SKIPPED', returnedCount: 0 }]
    }
  });
  assert.equal(generalDirect.badgeLabel, '대화 맥락/일반 답변');
});

test('marks partial verification with web hits and zero public citations as retrieved-unverified', () => {
  const { emptyEvidenceState } = loadEmptyEvidenceHelpers();
  const state = emptyEvidenceState({
    answerMode: 'RAG',
    executionTrace: {
      facts: {
        'prompt.webCount': 3,
        'finalAnswer.publicEvidenceCount': 0,
        'finalAnswer.verificationStatus': 'partial',
        'finalAnswer.releaseStatus': 'HOLD'
      },
      searches: [{ provider: 'Naver', outcome: 'OK', returnedCount: 3 }]
    }
  });
  assert.equal(state.badgeLabel, '검색 자료 확보 · 답변 검증 미완료');
});
