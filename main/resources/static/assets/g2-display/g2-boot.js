// g2-boot.js — G2 웹 심(seam): g2-profile + g2-core + g2-mono-renderer + g2-input-map을
// /g2/ 프리뷰 표면에 배선한다. 스토리지는 'awx.g2.' 네임스페이스만 사용.
// Meta 모듈·경로·키는 어떤 형태로도 참조하지 않는다(격리 계약).
// 형제 레인 산출물: core=devin-g2c-corejs-261103g2c, mono=devin-g2c-mono-261103g2c,
// input=devin-g2c-input-261103g2c(configs/g2/g2-input-map.yml의 JS 미러와 짝).
(function () {
  'use strict';
  var STORE_PREFIX = 'awx.g2.';
  var mem = {};
  var store = {
    get: function (k, d) {
      try {
        var v = localStorage.getItem(STORE_PREFIX + k);
        if (v === null) return (k in mem) ? mem[k] : d;
        return JSON.parse(v);
      } catch (e) { return (k in mem) ? mem[k] : d; }
    },
    set: function (k, v) {
      mem[k] = v;
      try { localStorage.setItem(STORE_PREFIX + k, JSON.stringify(v)); } catch (e) { /* storage blocked — mem fallback만 */ }
    }
  };

  function el(id) { return document.getElementById(id); }
  function setStatus(t) { var s = el('g2-status'); if (s) s.textContent = t; }

  function boot() {
    var profile = (typeof G2Profile !== 'undefined') ? G2Profile.selectProfile('g2') : undefined;
    if (!profile) { setStatus('g2 profile missing'); return; }
    if (typeof G2Core === 'undefined') { setStatus('g2 core missing'); return; }

    var mono = (typeof G2MonoRenderer !== 'undefined') ? G2MonoRenderer : null;
    var input = (typeof G2InputMap !== 'undefined') ? G2InputMap : null;
    var client = G2Core.createClient({ endpoint: store.get('endpoint', '/api/chat/sync') });
    var sid = store.get('sessionId', null);
    if (typeof sid === 'number' && Number.isSafeInteger(sid)) client.state.sessionId = sid;

    var pages = [];
    var pageNo = store.get('page', 0) | 0;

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

    function project(answerText) {
      var clean = mono ? mono.sanitizeText(answerText) : String(answerText == null ? '' : answerText);
      pages = G2Core.paginate(clean);
      pageNo = 0;
      render();
    }

    function showState() {
      var st = client.state;
      store.set('sessionId', st.sessionId);
      if (st.phase === 'ERROR') {
        setStatus('error: ' + ((st.error && st.error.code) || 'unknown'));
      } else if (st.phase === 'RESULT' && st.result) {
        project(st.result.answer);
        setStatus('ok' + (st.metrics && st.metrics.requestId ? ' · ' + st.metrics.requestId : ''));
      } else {
        setStatus(String(st.phase || 'idle').toLowerCase());
      }
    }

    var form = el('g2-composer'), msg = el('g2-message');
    if (form) {
      form.addEventListener('submit', function (ev) {
        ev.preventDefault();
        if (msg) client.setMessage(msg.value);
        Promise.resolve(client.submit()).then(showState);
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

    // 템플/허브 이벤트 심 — configs/g2/g2-input-map.yml 액션 의미론과 동일.
    function action(code) {
      var a = input ? input.actionForEvent(code) : null;
      if (a === 'SCROLL_UP') turn(-1);
      else if (a === 'SCROLL_DOWN') turn(1);
      else if (a === 'SELECT') { if (form && typeof form.requestSubmit === 'function') form.requestSubmit(); }
      else if (a === 'BACK') { client.newConversation(); pages = []; pageNo = 0; render(); store.set('sessionId', null); setStatus('closed'); }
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

    window.G2Seam = { store: store, client: client, actionForCode: action, turn: turn, profile: profile };
    setStatus('ready — ' + profile.container.widthPx + 'x' + profile.container.heightPx + ' per eye, mono-green-16');
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();