(function (host) {
  'use strict';
  const ORIGIN = 'https://abandonwareai.kro.kr';
  const PATH = '/api/chat/sync';
  const TIMEOUT_MS = 25000;
  const TOKEN_RE = /^awxe_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/;
  const TEST_MESSAGE = '연결 테스트입니다. 한 줄로만 답해 주세요.';
  const doc = host.document;
  let mounted = false;
  function mount() {
    if (mounted) return;
    mounted = true;
    const get = function (id) { return doc.getElementById(id); };
    const button = get('even-agent-test');
    const status = get('even-agent-test-status');
    const issuerNote = get('even-agent-issuer-note');
    const tokenValue = get('g2-owner-token-value');
    const pcTokenValue = get('g2-pc-token-value');
    const tokenStatus = get('g2-owner-token-status');
    const pcTokenStatus = get('g2-pc-token-status');
    const readiness = get('g2-owner-token-readiness');
    const pcReadiness = get('g2-pc-token-readiness');
    if (!button || !status || !tokenValue || !tokenStatus) return;
    const isPublic = host.location.origin === ORIGIN;
    let pageClosed = false, pending = null, translating = false;
    const PHASE_KO = {
      IDLE: '아직 토큰을 발급하지 않았습니다.',
      STARTING: '토큰 발급을 시작하고 있습니다…',
      WAITING_FOR_PC_APPROVAL: '이 PC의 도우미에서 한 번 승인해 주세요. 승인을 기다리고 있습니다.',
      ISSUING: '승인이 확인돼 토큰을 발급하고 있습니다…',
      ISSUED: '토큰이 발급됐습니다. 토큰 복사를 눌러 Even 앱의 인증 값 칸에 붙여 넣으세요.',
      EXPIRED: '토큰이 만료돼 화면에서 지웠습니다.',
      REVOKING: '토큰 폐기를 요청하고 있습니다…',
      REVOKE_ACKNOWLEDGED: '토큰 폐기가 서버에 접수됐습니다.',
      STOPPED: '화면 표시와 진행을 중단했습니다. 자동 재시도·재발급·복원하지 않습니다.',
      ERROR: '토큰 발급 중 문제가 생겨 중단했습니다.',
      DISPOSED: '토큰 발급 확인을 마쳤습니다.'
    };
    function now() { return host.Date && typeof host.Date.now === 'function' ? host.Date.now() : Date.now(); }
    function publish(phase, message) {
      status.setAttribute('data-phase', phase);
      status.textContent = message;
    }
    // owner-token-workflow.js writes raw phase enums on the PC path; users get Korean instead (M4).
    function translateTokenStatus() {
      if (translating || !pcTokenStatus) return;
      const raw = (pcTokenStatus.textContent || '').trim();
      const match = raw.match(/^([A-Z][A-Z0-9_]*)\b/);
      if (match && PHASE_KO[match[1]] && raw !== PHASE_KO[match[1]]) {
        translating = true;
        pcTokenStatus.textContent = PHASE_KO[match[1]];
        translating = false;
      }
    }
    // The displayed token (awxe_…) only exists while a workflow holds ISSUED state.
    function displayedToken() {
      const session = (tokenValue.textContent || '').trim();
      if (TOKEN_RE.test(session)) return session;
      const pc = pcTokenValue ? (pcTokenValue.textContent || '').trim() : '';
      return TOKEN_RE.test(pc) ? pc : '';
    }
    function issued() {
      return displayedToken() !== '';
    }
    function refresh() {
      if (!isPublic) {
        button.disabled = true;
        publish('LOCAL_PREVIEW', '연결 테스트는 https://abandonwareai.kro.kr 의 이 페이지에서 사용할 수 있습니다.');
      } else {
        translateTokenStatus();
        if (pending === null) button.disabled = !issued();
      }
      if (issuerNote) {
        const rt = ((readiness ? readiness.textContent : '') || '') +
          ((pcReadiness ? pcReadiness.textContent : '') || '');
        issuerNote.hidden = rt.indexOf('비활성화') < 0 && rt.indexOf('거절') < 0 && rt.indexOf('로그인이 필요') < 0;
      }
    }
    function evidenceCount(body) {
      if (!body || typeof body !== 'object' || Array.isArray(body)) return null;
      const keys = ['usedEvidenceIds', 'evidenceIds', 'evidence', 'evidenceCounts',
        'citations', 'sources', 'sourceCounts', 'groundingSources'];
      for (const key of keys) {
        const v = body[key];
        if (Array.isArray(v)) return v.length;
        if (Number.isSafeInteger(v)) return v;
        if (v && typeof v === 'object' && !Array.isArray(v)) {
          let n = 0, found = false;
          for (const k in v) if (Number.isSafeInteger(v[k])) { n += v[k]; found = true; }
          if (found) return n;
        }
      }
      for (const wrap of ['evidenceCounts', 'metadata', 'awx']) {
        const w = body[wrap];
        if (w && typeof w === 'object' && !Array.isArray(w)) {
          const c = evidenceCount(w);
          if (c !== null) return c;
        }
      }
      return null;
    }
    function handleResponse(request, started) {
      return async function (response) {
        const ms = now() - started;
        if (pending !== request || pageClosed) return;
        if (request.timedOut) throw new Error('TEST_TIMEOUT');
        if (!response) {
          publish('TEST_FAILED', '응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.');
          return;
        }
        if (response.status === 200) {
          let content = '', cited = null, finishReason;
          try {
            const body = typeof response.json === 'function' ? await response.json() : null;
            const choice = body && Array.isArray(body.choices) ? body.choices[0] : null;
            const message = choice && choice.message;
            content = message && typeof message.content === 'string' ? message.content : '';
            finishReason = choice && choice.finish_reason;
            cited = evidenceCount(body);
          } catch (_) { /* A reply without readable native content fails below. */ }
          if (pending !== request || pageClosed) return;
          if (request.timedOut) throw new Error('TEST_TIMEOUT');
          const lines = content.split(/\r?\n/).filter(function (line) {
            return line.replace(/\p{Cf}/gu, '').trim().length > 0;
          }).length;
          if (lines === 0) {
            publish('TEST_FAILED', 'HTTP 200 응답을 받았지만 Even 앱에서 읽을 수 있는 답변이 없습니다. 서버 응답 형식을 확인해 주세요.');
            return;
          }
          if (finishReason !== 'stop') {
            publish('TEST_FAILED', 'HTTP 200 응답을 받았지만 답변이 완료되지 않았습니다. 잠시 후 다시 시도해 주세요.');
            return;
          }
          let note = '연결 확인됐습니다. HTTP 200 · ' + ms + 'ms · 답변 ' + lines + '줄 수신';
          note += cited === null ? ' · 근거 수는 서버 내부 기록으로만 남습니다.' : ' · 내부 근거 ' + cited + '건 반영';
          publish('TEST_OK', note);
          return;
        }
        if (response.status === 401) {
          publish('TEST_FAILED', '토큰이 거절됐습니다(401). 만료·폐기됐을 수 있습니다. 아래 토큰 발급 절차로 새 토큰을 받아 Even 앱에 다시 입력하세요.');
          return;
        }
        if (response.status === 403) {
          publish('TEST_FAILED', '서버가 요청을 거절했습니다(403). 토큰의 허용 범위(POST /api/chat/sync)와 발급 상태를 확인하세요.');
          return;
        }
        if (response.status === 429) {
          publish('TEST_FAILED', '분당 요청 한도에 걸렸습니다(429). 잠시 후 다시 시도해 주세요.');
          return;
        }
        if (response.status === 502) {
          publish('TEST_FAILED', '네이티브 완성 경로를 사용할 수 없습니다(502, native_completion_unavailable). 잠시 후 다시 시도해 주세요.');
          return;
        }
        publish('TEST_FAILED', '예상하지 못한 응답입니다(HTTP ' + response.status + '). 서버 상태를 확인해 주세요.');
      };
    }
    button.addEventListener('click', function (event) {
      if (!event || event.isTrusted !== true || !isPublic || button.disabled || pageClosed || pending) return;
      const token = displayedToken();
      if (!TOKEN_RE.test(token)) { refresh(); return; }
      const controller = typeof host.AbortController === 'function' ? new host.AbortController() : null;
      const request = { controller: controller, timedOut: false };
      pending = request;
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      publish('TESTING', 'Even 앱과 같은 형식으로 요청을 한 번 보내고 있습니다… (최대 25초)');
      const started = now();
      const timer = host.setTimeout(function () {
        request.timedOut = true;
        if (controller) controller.abort();
      }, TIMEOUT_MS);
      let call;
      try {
        call = host.fetch(PATH, {
          method: 'POST', mode: 'same-origin', credentials: 'omit', cache: 'no-store',
          redirect: 'error', referrerPolicy: 'no-referrer',
          headers: {
            Accept: 'application/json',
            'Content-Type': 'application/json',
            Authorization: 'Bearer ' + token,
            'x-openclaw-agent-id': 'main'
          },
          body: JSON.stringify({
            model: 'openclaw',
            messages: [{ role: 'user', content: TEST_MESSAGE }]
          }),
          signal: controller ? controller.signal : undefined
        });
      } catch (_) {
        call = Promise.reject(new Error('REQUEST_BUILD_FAILED'));
      }
      Promise.resolve(call).then(handleResponse(request, started)).catch(function () {
        if (pending !== request || pageClosed) return;
        if (request.timedOut) {
          publish('TEST_TIMEOUT', '25초 안에 응답이 오지 않아 중단했습니다. Even 앱도 약 30초에 중단합니다. 잠시 후 다시 시도해 주세요.');
        } else {
          publish('TEST_FAILED', '요청을 보내지 못했습니다. 네트워크와 서버 상태를 확인해 주세요.');
        }
      }).finally(function () {
        host.clearTimeout(timer);
        if (pending === request) {
          pending = null;
          button.setAttribute('aria-busy', 'false');
          refresh();
        }
      });
    });
    if (typeof host.MutationObserver === 'function') {
      const observer = new host.MutationObserver(function () { refresh(); });
      const watch = { childList: true, characterData: true, subtree: true, attributes: true };
      observer.observe(tokenValue, watch);
      if (pcTokenValue) observer.observe(pcTokenValue, watch);
      observer.observe(tokenStatus, watch);
      if (pcTokenStatus) observer.observe(pcTokenStatus, watch);
      if (readiness) observer.observe(readiness, watch);
      if (pcReadiness) observer.observe(pcReadiness, watch);
    }
    host.addEventListener('pagehide', function () {
      pageClosed = true;
      if (pending && pending.controller) pending.controller.abort();
      pending = null;
      button.setAttribute('aria-busy', 'false');
      button.disabled = true;
    });
    host.addEventListener('pageshow', function () {
      pageClosed = false;
      refresh();
    });
    refresh();
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', mount, { once: true });
  else mount();
})(window);
