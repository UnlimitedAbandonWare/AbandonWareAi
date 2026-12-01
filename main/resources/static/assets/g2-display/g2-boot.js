// g2-boot.js — G2 웹 심(seam): g2-profile + g2-core + g2-mono-renderer + g2-input-map을
// /g2/ 프리뷰 표면에 배선한다. 스토리지는 'awx.g2.' 네임스페이스만 사용.
// Meta 모듈·경로·키는 어떤 형태로도 참조하지 않는다(격리 계약).
// 형제 레인 산출물: core=devin-g2c-corejs-261103g2c, mono=devin-g2c-mono-261103g2c,
// input=devin-g2c-input-261103g2c(configs/g2/g2-input-map.yml의 JS 미러와 짝).
(function () {
  'use strict';
  function createStore(browser) {
    var prefix = browser ? 'awx.g2.browser.' : 'awx.g2.';
    var mem = {};
    return {
    get: function (k, d) {
      try {
        var v = (browser ? sessionStorage : localStorage).getItem(prefix + k);
        if (v === null) return (k in mem) ? mem[k] : d;
        return JSON.parse(v);
      } catch (e) { return (k in mem) ? mem[k] : d; }
    },
    set: function (k, v) {
      mem[k] = v;
      try { (browser ? sessionStorage : localStorage).setItem(prefix + k, JSON.stringify(v)); } catch (e) { /* memory fallback */ }
    }
    };
  }

  function el(id) { return document.getElementById(id); }
  function setStatus(t) { var s = el('g2-status'); if (s) s.textContent = t; }

  function boot() {
    var browser = new URLSearchParams(location.search).get('mode') === 'browser';
    var store = createStore(browser);
    var profile = (typeof G2Profile !== 'undefined') ? G2Profile.selectProfile('g2') : undefined;
    if (!profile) { setStatus('g2 profile missing'); return; }
    if (typeof G2Core === 'undefined') { setStatus('g2 core missing'); return; }

    var mono = (typeof G2MonoRenderer !== 'undefined') ? G2MonoRenderer : null;
    var input = (typeof G2InputMap !== 'undefined') ? G2InputMap : null;
    var conv = (typeof G2Conversation !== 'undefined') ? G2Conversation : null;
    var browserChat = window.G2BrowserChat;
    if (browser && (!window.G2Dashboard || !browserChat)) {
      setStatus('브라우저 대화 모듈을 불러오지 못했습니다.');
      el('g2-message').disabled = true;
      return;
    }
    var dashboard = browser ? window.G2Dashboard.mount(store) : null;
    var transport = dashboard ? browserChat.createFetch(dashboard.searchMode) : window.fetch.bind(window);
    function scopedFetch(endpoint, init) {
      return transport(endpoint, Object.assign({}, init, {
        headers: Object.assign({}, init.headers, {'X-Awx-Chat-Surface': 'g2-preview'})
      }));
    }
    var client = G2Core.createClient(dashboard ? {
      endpoint: '/api/chat/stream',
      allowRepeatedMessages: true,
      fetchImpl: scopedFetch,
      projectResult: function (body) {
        return Object.assign(G2Core.projectResponse(body), { preview: body.preview });
      },
      requestError: function (error) {
        return error instanceof browserChat.PreviewFailure ? error.reason : 'outcome-unknown';
      }
    } : { endpoint: '/api/chat/sync', fetchImpl: scopedFetch });
    var sid = store.get('previewSessionId', null);
    if (typeof sid === 'number' && Number.isSafeInteger(sid)) client.state.sessionId = sid;

    var pages = [];
    var pageNo = store.get('page', 0) | 0;
    var turns = conv ? conv.normalizeTurns(store.get('turns', [])) : [];
    var projected = null; // 마지막으로 턴으로 올린 RESULT — 한 응답 = 한 턴
    var viewGeneration = 0;

    function render() {
      var text = pages.length ? pages[Math.min(pageNo, pages.length - 1)] : '';
      var l = el('eye-left'), r = el('eye-right');
      // 양안 동일 내용 — SDK가 좌우 컨테이너를 합성한다(미러 금지, per-eye 576x288).
      if (l) l.textContent = text;
      if (r) r.textContent = text;
      var no = el('g2-page-no');
      if (no) no.textContent = pages.length ? (pageNo + 1) + '/' + pages.length : '';
      store.set('page', pageNo);
    }

    function project(questionText, answerText) {
      var clean = mono && !dashboard ? mono.sanitizeText(answerText) : String(answerText == null ? '' : answerText);
      if (conv) {
        // Even AI 앱 대화 화면 계약: "› 질문\n답변" 턴을 쌓아 최신 턴이 첫 페이지를 연다.
        var q = mono && !dashboard ? mono.sanitizeText(questionText) : String(questionText == null ? '' : questionText);
        turns = conv.appendTurn(turns, q, clean);
        store.set('turns', turns);
        pages = conv.paginate(turns);
      } else {
        pages = G2Core.paginate(clean); // 모듈 부재 시 구동작 — 답변만 표시
      }
      pageNo = 0;
      render();
    }

    function showState(questionForResult) {
      var st = client.state;
      store.set('previewSessionId', st.sessionId);
      if (st.phase === 'ERROR') {
        setStatus('error: ' + ((st.error && st.error.code) || 'unknown'));
      } else if (st.phase === 'RESULT' && st.result) {
        if (st.result !== projected) { // 새 RESULT만 턴 추가 — 건너뛴 submit의 재호출 방어
          projected = st.result;
          var question = dashboard ? browserChat.redact(questionForResult) : questionForResult;
          project(question, st.result.answer);
          if (dashboard) dashboard.record(question, st.result.answer, st.result.preview);
        }
        setStatus('ok' + (st.metrics && st.metrics.requestId ? ' · ' + st.metrics.requestId : ''));
      } else {
        setStatus(String(st.phase || 'idle').toLowerCase());
      }
      if (dashboard) dashboard.update(st);
    }

    var form = el('g2-composer'), msg = el('g2-message');
    if (form) {
      form.addEventListener('submit', function (ev) {
        ev.preventDefault();
        if (!msg || client.state.phase === 'LOADING' || !msg.value.trim()) return;
        // 승인된 submit만 RESULT를 만든다. 질문은 이 요청 클로저에 고정해
        // 진행 중/빈 입력/동일 본문으로 건너뛴 뒤 입력이 앞 질문 자리를 차지하지 못하게 한다.
        var q = msg.value.trim();
        var view = ++viewGeneration;
        if (dashboard) msg.value = '';
        client.setMessage(q);
        var submission = client.submit();
        if (dashboard) dashboard.update(client.state);
        Promise.resolve(submission).then(function () {
          if (view !== viewGeneration) return;
          if (dashboard && client.state.phase === 'ERROR' && !msg.value) msg.value = q;
          showState(q);
        });
      });
    }

    function turn(d) {
      if (!pages.length) return;
      pageNo = (pageNo + d + pages.length) % pages.length;
      render();
    }
    var prev = el('g2-prev'), next = el('g2-next');
    if (prev) prev.addEventListener('click', function () { turn(-1); });
    if (next) next.addEventListener('click', function () { turn(1); });

    function resetConversation() {
      viewGeneration++;
      client.newConversation();
      turns = [];
      projected = null;
      pages = [];
      pageNo = 0;
      store.set('turns', turns);
      store.set('previewSessionId', null);
      render();
      setStatus('closed');
      if (dashboard) {
        msg.value = '';
        dashboard.reset();
        msg.focus();
      }
    }
    if (dashboard) el('g2-new-chat').addEventListener('click', resetConversation);

    // 템플/허브 이벤트 심 — configs/g2/g2-input-map.yml 액션 의미론과 동일.
    function action(code) {
      var a = input ? input.actionForEvent(code) : null;
      if (a === 'SCROLL_UP') turn(-1);
      else if (a === 'SCROLL_DOWN') turn(1);
      else if (a === 'SELECT') { if (form && typeof form.requestSubmit === 'function') form.requestSubmit(); }
      else if (a === 'BACK') resetConversation();
      else if (a === 'LONG_ACTION') setStatus('hold: ptt-requested');
      return a;
    }
    window.addEventListener('awx-g2-event', function (ev) {
      var c = ev && ev.detail && ev.detail.code;
      if (typeof c === 'number') action(c);
    });
    // 데스크톱 프리뷰 보조 — G2 하드웨어 키는 없다. 템플 이벤트 코드만 흉내낸다.
    window.addEventListener('keydown', function (ev) {
      if (ev.key === 'ArrowUp') action(1);
      else if (ev.key === 'ArrowDown') action(2);
      else if (ev.key === 'Escape') action(3);
    });

    if (conv && turns.length) { pages = conv.paginate(turns); render(); } // 새로고침/재연결 후 대화 복원
    window.G2Seam = { store: store, client: client, actionForCode: action, turn: turn, profile: profile };
    setStatus('ready — ' + profile.container.widthPx + 'x' + profile.container.heightPx + ' per eye, mono-green-16');
    if (dashboard) dashboard.update(client.state);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
