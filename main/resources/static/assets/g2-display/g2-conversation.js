'use strict';
// g2-conversation.js — G2 대화 뷰: 질문→답변 턴을 Even AI 앱 대화 화면처럼 투영.
// 각 턴 = "› 질문\n답변" 블록. 합성 텍스트는 최신 턴이 먼저 와서 첫 페이지를 연다.
// 최근 MAX_TURNS 턴만 유지(렌즈는 스크롤백이 아니라 현재 맥락). 페이지 분할은
// G2Core.paginate에 위임 — 손실 없는 분할 불변(pages.join('')===composeText)을 물려받는다.
// 순수 함수만 — DOM·스토리지 없음. 영속화는 호출자가 'awx.g2.' 네임스페이스로 한다.
(function (global, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory(require('./g2-core.js'));
  } else {
    global.G2Conversation = factory(global.G2Core);
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function (G2Core) {

  var MAX_TURNS = 3;           // 최근 3턴 유지
  var QUESTION_PREFIX = '› ';  // Even AI 앱 대화 화면의 질문 마커

  function _s(v) { return typeof v === 'string' ? v : String(v == null ? '' : v); }

  // 저장본 복원용 정규화: {q,a} 문자열 턴만 남기고 최근 MAX_TURNS로 자른다.
  function normalizeTurns(turns) {
    if (!Array.isArray(turns)) return [];
    var out = [];
    for (var i = 0; i < turns.length; i++) {
      var t = turns[i];
      if (t && typeof t === 'object' &&
          (typeof t.q === 'string' || typeof t.a === 'string')) {
        out.push({ q: _s(t.q), a: _s(t.a) });
      }
    }
    return out.slice(-MAX_TURNS);
  }

  // 새 턴을 끝에 추가하고 최근 MAX_TURNS만 유지. 입력 배열은 바꾸지 않는다.
  function appendTurn(turns, question, answer) {
    var next = normalizeTurns(turns);
    next.push({ q: _s(question), a: _s(answer) });
    return next.slice(-MAX_TURNS);
  }

  // 턴 배열(시간순) → 표시 텍스트. 최신 턴이 앞에 와서 첫 페이지를 연다.
  function composeText(turns) {
    var list = normalizeTurns(turns);
    var blocks = [];
    for (var i = list.length - 1; i >= 0; i--) {
      var t = list[i];
      var block = QUESTION_PREFIX + t.q;
      if (t.a !== '') block += '\n' + t.a;
      blocks.push(block);
    }
    return blocks.join('\n');
  }

  // G2Core.paginate 위임 — 최신 턴의 첫 페이지가 pages[0]이 된다.
  function paginate(turns, budget) {
    if (!G2Core || typeof G2Core.paginate !== 'function') {
      throw new TypeError('g2-conversation: G2Core.paginate required');
    }
    return G2Core.paginate(composeText(turns), budget);
  }

  return {
    MAX_TURNS: MAX_TURNS,
    QUESTION_PREFIX: QUESTION_PREFIX,
    normalizeTurns: normalizeTurns,
    appendTurn: appendTurn,
    composeText: composeText,
    paginate: paginate
  };
});
