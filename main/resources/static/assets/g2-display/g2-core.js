'use strict';
// g2-core.js — Even Realities G2 클라이언트 코어 (순수 함수 + 주입형 클라이언트).
// 캔버스: 576x288 px PER EYE, mono green 4bpp(0..15 레벨), SDK 텍스트 컨테이너 계약.
// Meta 표면과 완전 분리: 어떤 Meta 모듈·경로도 가져오거나 참조하지 않는다.
(function (global, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { global.G2Core = factory(); }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {

  // ── 텍스트 레이아웃 = g2-text-budget.js 소유 모듈에 위임 (devin-g2d-layoutowner) ──
  // 이 파일은 lossless pager 계약만 유지한다; 단위 모델(widthUnits)·밴드·열 예산은
  // 소유 모듈에서 가져온다. 폴백 리터럴은 소유 모듈 부재 시에만 (MARGINS 동일값).
  var TL = (typeof module === 'object' && module.exports)
    ? require('./g2-text-budget.js')
    : (typeof globalThis !== 'undefined' ? globalThis.G2TextBudget || null : null);
  var _band = TL ? TL.bands({ padY: 12, statusLines: 1, transcriptLines: 0, separator: false }) : { totalLines: 8 };
  var _cols = TL ? TL.columns({ padX: 16 }) : { narrowUnits: 45 };
  function _widthUnits(cp) { return TL ? TL.widthUnits(cp) : (cp === 9 ? 4 : 1); }

  // ── 지오메트리·예산 SSOT (per-eye 576x288, mono-green-16) ─────────────
  var G2_LAYOUT = {
    canvasPerEye: { widthPx: TL ? TL.G2.widthPx : 576, heightPx: TL ? TL.G2.heightPx : 288 },
    maxUnitsPerLine: _cols.narrowUnits,            // 45 narrow units (CJK=2) — owner unit model
    maxCharsPerLine: _cols.narrowUnits,            // back-compat alias (units, not chars)
    maxLinesPerPage: _band.totalLines,             // 8 content lines (padY12+status1)
    pageCharBudget: _cols.narrowUnits * _band.totalLines, // 360 — secondary char cap
    mono: { textLevel: 15, backgroundLevel: 0, fg: 15, bg: 0, minContrastDelta: 8 },
    containers: [
      { id: 'g2-main-text', xPosition: 0, yPosition: 0, width: 576, height: 288 }
    ]
  };
  var G2_MONO = G2_LAYOUT.mono;
  var G2_CONTAINERS = G2_LAYOUT.containers;
  var G2_CLIENT_BUDGET_MS = 20000;    // 서버에 알리는 처리 예산 (X-Budget-Ms)
  var G2_DEADLINE_MARGIN_MS = 5000;   // 클라이언트 deadline = 예산 + 여유분

  // ── 모노크롬 강도 클램프: 어떤 입력이든 정수 0..15 ──────────────────────
  function monoLevel(v) {
    var n = Number(v);
    if (!Number.isFinite(n)) return 0;
    n = Math.floor(n);
    return n < 0 ? 0 : (n > 15 ? 15 : n);
  }

  // ── 요청 fg/bg 쌍을 최소 대비로 보정 (읽을 수 없는 쌍 금지) ────────────
  function resolveMonoPair(req) {
    var fg = monoLevel(req && req.fg);
    var bg = monoLevel(req && req.bg);
    var d = G2_MONO.minContrastDelta;
    if (Math.abs(fg - bg) >= d) return { fg: fg, bg: bg };
    if (fg >= bg) {
      bg = fg - d;
      if (bg < 0) { bg = 0; fg = d; }
    } else {
      fg = bg + d;
      if (fg > 15) { fg = 15; bg = 15 - d; }
    }
    return { fg: fg, bg: bg };
  }

  // ── 인용 URL 안전성: 공개 절대 http/https만 통과, 나머지는 null ─────────
  var IPV4_PRIVATE = [
    /^0\./, /^10\./, /^127\./, /^169\.254\./, /^192\.168\./,
    /^172\.(1[6-9]|2[0-9]|3[0-1])\./, /^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\./,
    /^198\.(18|19)\./
  ];
  function safeSourceUrl(raw) {
    if (typeof raw !== 'string' || raw.length === 0 || raw.length > 2048) return null;
    if (/[\\@\s]/.test(raw)) return null; // userinfo·역슬래시 호스트 혼동 차단
    var u;
    try { u = new URL(raw); } catch (e) { return null; }
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return null;
    var h = u.hostname.toLowerCase();
    if (!h) return null;
    if (h.charAt(0) === '[' || h.indexOf(':') !== -1) return null; // IPv6 전체 차단(루프백·ULA·mapped)
    if (h.charAt(h.length - 1) === '.') return null;              // 후행 절대 도트
    if (h === 'localhost' || /\.localhost$/.test(h) ||
        /\.local$/.test(h) || /\.internal$/.test(h)) return null;
    if (h.indexOf('.') === -1) return null;                       // 단일 레이블 인트라넷
    if (/^\d+\.\d+\.\d+\.\d+$/.test(h)) {
      for (var i = 0; i < IPV4_PRIVATE.length; i++) {
        if (IPV4_PRIVATE[i].test(h)) return null;
      }
    }
    return raw;
  }

  // ── 서버 DTO → G2 카드 투영: 허용 필드만, 비공개 컨텍스트는 버린다 ──────
  function projectResponse(body) {
    if (!body || typeof body !== 'object' || typeof body.content !== 'string') {
      throw new TypeError('g2: response does not match the content DTO');
    }
    var sessionId = Number.isSafeInteger(body.sessionId) ? body.sessionId : null;
    var sources = [];
    if (Array.isArray(body.evidence)) {
      for (var i = 0; i < body.evidence.length; i++) {
        var e = body.evidence[i] || {};
        sources.push({
          title: typeof e.title === 'string' ? e.title : '',
          marker: e.marker === undefined || e.marker === null ? '' : String(e.marker),
          url: safeSourceUrl(e.source)
        });
      }
    }
    return { answer: body.content, sessionId: sessionId, sources: sources };
  }

  // ── 그래프뮘 클러스터 분할 (서로게이트·ZWJ·결합문자 절단 금지) ───────────
  var segmenter = (typeof Intl !== 'undefined' && Intl.Segmenter)
    ? new Intl.Segmenter('und', { granularity: 'grapheme' }) : null;
  function graphemes(text) {
    if (segmenter) {
      return Array.from(segmenter.segment(text), function (s) { return s.segment; });
    }
    return Array.from(text); // Segmenter 부재 환경 — 코드포인트 단위 최소 보장
  }

  // ── 페이지네이터: 손실 없는 연속 분할 ──────────────────────────────────
  // 불변: pages.join('') === text, 페이지당 ≤ budget 코드포인트,
  // 페이지 내 \n-분리 라인당 ≤ maxUnitsPerLine(소유 모듈 단위, CJK=2),
  // 시뮬레이션 렌더 행 ≤ maxLinesPerPage.
  // 시뮬레이션 규칙(테스트와 동일): \r|\n → 새 행, 글리프 폭 = owner widthUnits (\t → 4).
  function paginate(text, budget) {
    if (typeof text !== 'string') text = text === undefined || text === null ? '' : String(text);
    var maxUnits = G2_LAYOUT.maxUnitsPerLine;
    var maxLines = G2_LAYOUT.maxLinesPerPage;
    var pageBudget = (Number.isInteger(budget) && budget > 0) ? budget : G2_LAYOUT.pageCharBudget;

    var pages = [], buf = '', bufLen = 0, lineLen = 0, rows = 1, cols = 0, cr = false;

    // 클러스터를 (rows, cols, lineLen) 상태에 적용하는 시뮬레이터
    function apply(cps, st) {
      for (var i = 0; i < cps.length; i++) {
        var ch = cps[i];
        if (ch === '\n' && st.cr) { st.cr = false; st.line = 0; continue; } // CRLF = 행 1개
        if (ch === '\r' || ch === '\n') {
          st.rows++; st.cols = 0; st.line = 0; st.cr = (ch === '\r');
        } else {
          st.cr = false;
          var w = _widthUnits(ch.codePointAt(0));
          if (st.cols + w > maxUnits) { st.rows++; st.cols = 0; }
          st.cols += w;
          st.line++;
        }
      }
      return st;
    }

    var clusters = graphemes(text);
    for (var i = 0; i < clusters.length; i++) {
      var g = clusters[i];
      var cps = g.length === 1 ? [g] : Array.from(g);
      var probe = apply(cps, { rows: rows, cols: cols, line: lineLen, cr: cr });
      if (buf !== '' &&
          (bufLen + cps.length > pageBudget || probe.line > maxUnits || probe.rows > maxLines)) {
        pages.push(buf);
        buf = ''; bufLen = 0; lineLen = 0; rows = 1; cols = 0;
        probe = apply(cps, { rows: 1, cols: 0, line: 0, cr: cr });
      }
      buf += g; bufLen += cps.length;
      rows = probe.rows; cols = probe.cols; lineLen = probe.line; cr = probe.cr;
    }
    if (buf !== '') pages.push(buf);
    return pages;
  }

  // ── 양안 레이아웃: 좌·우 각각 독립 576x288 좌표계, 동일 내용(미러 금지) ──
  function perEyeLayout(content) {
    var c = G2_LAYOUT.canvasPerEye;
    function eye() {
      return { x: 0, y: 0, width: c.widthPx, height: c.heightPx, content: content };
    }
    return { left: eye(), right: eye() };
  }

  // ── 동기 클라이언트: 단일 진행 요청, 멱등 키, resend 금지, 실패 폐쇄 ────
  var STATUS_ERROR = {
    400: 'invalid-input', 403: 'session-forbidden', 409: 'request-conflict',
    413: 'input-too-large', 422: 'request-mismatch', 429: 'rate-limited',
    503: 'admission-unavailable'
  };

  function uuid() {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
      var r = (Math.random() * 16) | 0;
      return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
    });
  }

  function createClient(deps) {
    deps = deps || {};
    var fetchImpl = deps.fetchImpl ||
      (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    var setTimer = deps.setTimer || function (fn, ms) { return setTimeout(fn, ms); };
    var clearTimer = deps.clearTimer || function (id) { clearTimeout(id); };
    var endpoint = deps.endpoint || '/api/chat/sync';
    var budgetMs = Number.isFinite(deps.budgetMs) ? deps.budgetMs : G2_CLIENT_BUDGET_MS;
    var deadlineMs = budgetMs +
      (Number.isFinite(deps.deadlineMarginMs) ? deps.deadlineMarginMs : G2_DEADLINE_MARGIN_MS);
    var projectResult = deps.projectResult || projectResponse;

    var client = {
      state: {
        device: 'g2',
        phase: 'IDLE',
        sessionId: null,
        error: null,
        metrics: { requestId: null },
        result: null
      }
    };
    var message = '';
    var submittedMessage = null; // 동일 본문 재전송 금지(한 비행 = 한 번)
    var inflight = false;
    var epoch = 0;
    var timerId = null;
    var cancelRequest = null;

    client.setMessage = function (m) {
      message = typeof m === 'string' ? m : String(m === undefined || m === null ? '' : m);
    };

    client.newConversation = function () {
      epoch++;
      if (timerId !== null) { clearTimer(timerId); timerId = null; }
      if (cancelRequest) cancelRequest();
      cancelRequest = null;
      inflight = false;
      submittedMessage = null;
      client.state.phase = 'IDLE';
      client.state.sessionId = null;
      client.state.error = null;
      client.state.result = null;
      client.state.metrics.requestId = null;
    };

    client.submit = function () {
      if (inflight) return Promise.resolve();           // 진행 중 중복 전송 금지
      if (message.trim() === '') return Promise.resolve(); // 빈 질문은 전송 없음
      if (!deps.allowRepeatedMessages && submittedMessage === message) return Promise.resolve();

      var myEpoch = ++epoch;
      var payload = { message: message, sessionId: client.state.sessionId, inputType: 'text' };
      submittedMessage = message;
      inflight = true;
      client.state.phase = 'LOADING';
      client.state.error = null;

      return new Promise(function (resolve) {
        var done = false;
        var controller = typeof AbortController === 'function' ? new AbortController() : null;
        function finish() {
          if (done) return;
          done = true;
          // A replaced request still settles, but no longer owns shared resources.
          if (epoch === myEpoch) {
            if (timerId !== null) { clearTimer(timerId); timerId = null; }
            inflight = false;
            cancelRequest = null;
          }
          resolve();
        }
        function abortRequest() {
          if (controller) controller.abort();
          finish();
        }
        function stale() { return epoch !== myEpoch || client.state.phase !== 'LOADING'; }
        function fail(code, extra) {
          if (stale()) return;
          client.state.phase = 'ERROR';
          var err = { code: code };
          if (extra) for (var k in extra) err[k] = extra[k];
          client.state.error = err;
        }

        cancelRequest = abortRequest;
        timerId = setTimer(function () {
          fail('outcome-unknown'); // deadline 초과 — 재전송 없이 실패 확정
          abortRequest();
        }, deadlineMs);

        var req;
        try {
          req = fetchImpl(endpoint, {
            method: 'POST',
            credentials: 'same-origin',
            signal: controller ? controller.signal : undefined,
            headers: {
              'Content-Type': 'application/json',
              'X-Budget-Ms': String(budgetMs),
              'Idempotency-Key': uuid()
            },
            body: JSON.stringify(payload)
          });
        } catch (e) {
          fail('outcome-unknown');
          return finish();
        }

        Promise.resolve(req).then(function (res) {
          if (stale()) return finish();
          if (!res || !res.ok) {
            var status = res ? res.status : 0;
            var extra = null;
            // The local preview bridge can allow another explicit submit.
            if ((status === 409 || status >= 500) && res.headers && typeof res.headers.get === 'function') {
              var recovery = res.headers.get('X-Awx-G2-Recovery');
              if (status === 409 && recovery === 'reset-session') {
                client.state.sessionId = null;
                submittedMessage = null;
              } else if (recovery === 'retry') {
                submittedMessage = null;
              }
            }
            if (status === 429 && res.headers && typeof res.headers.get === 'function') {
              var ra = Number(res.headers.get('Retry-After'));
              if (Number.isFinite(ra)) extra = { retryAfterSeconds: ra };
            }
            fail(STATUS_ERROR[status] || 'request-failed', extra);
            return finish();
          }
          res.json().then(function (bodyJson) {
            if (stale()) return finish();
            try {
              var projected = projectResult(bodyJson); // 실패 시 폐쇄 오류
              client.state.result = projected;
              client.state.sessionId = projected.sessionId;
              client.state.metrics.requestId =
                (res.headers && typeof res.headers.get === 'function')
                  ? res.headers.get('X-Request-Id') : null;
              client.state.phase = 'RESULT';
            } catch (e2) {
              client.state.phase = 'ERROR';
              client.state.error = { code: 'response-invalid' };
            }
            finish();
          }, function () {
            fail('response-invalid'); // ok 응답인데 JSON이 아님 — 원문 노출 없이 실패
            finish();
          });
        }, function (error) {
          fail(deps.requestError ? deps.requestError(error) : 'outcome-unknown');
          finish();
        });
      });
    };

    return client;
  }

  return {
    G2_LAYOUT: G2_LAYOUT,
    G2_PAGE_BUDGET: G2_LAYOUT.pageCharBudget,
    G2_MONO: G2_MONO,
    G2_CONTAINERS: G2_CONTAINERS,
    G2_CLIENT_BUDGET_MS: G2_CLIENT_BUDGET_MS,
    G2_DEADLINE_MARGIN_MS: G2_DEADLINE_MARGIN_MS,
    monoLevel: monoLevel,
    monoIntensity: monoLevel,
    widthUnits: _widthUnits,
    resolveMonoPair: resolveMonoPair,
    contrastPair: resolveMonoPair,
    safeSourceUrl: safeSourceUrl,
    projectResponse: projectResponse,
    paginate: paginate,
    paginateG2: paginate,
    perEyeLayout: perEyeLayout,
    layoutEyes: perEyeLayout,
    renderPerEye: perEyeLayout,
    createClient: createClient
  };
});
