(function (host) {
  'use strict';
  const ORIGIN = 'https://abandonwareai.kro.kr';
  const STATUS = '/api/public/g2/owner-token/status';
  const doc = host.document;
  const TERMINAL_CHALLENGE = ['CONSUMED', 'CANCELLED', 'EXPIRED', 'FAILED'];
  const CREDENTIAL_STATES = ['ACTIVE', 'EXPIRED', 'REVOKED'];
  const BINDING_ERRORS = ['BINDING_REQUIRED', 'BINDING_MISMATCH', 'BINDING_EXPIRED'];
  let mounted = false;
  class ReadinessFault extends Error {
    constructor(code, bindingCode = '') { super(code); this.code = code; this.bindingCode = bindingCode; }
  }
  function requireValue(condition, code) {
    if (!condition) throw new ReadinessFault(code);
  }
  function sessionMeta(value, key) {
    if (value === null) return null;
    requireValue(typeof value === 'object' && !Array.isArray(value) &&
      Object.keys(value).sort().join('|') ===
        ['schemaVersion', key, 'state', 'expiresAtEpochMs'].sort().join('|') &&
      value.schemaVersion === 'g2-owner-token/v1' &&
      typeof value[key] === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(value[key]) &&
      typeof value.state === 'string' && /^[A-Z][A-Z0-9_]{0,63}$/.test(value.state) &&
      Number.isSafeInteger(value.expiresAtEpochMs) && value.expiresAtEpochMs > 0,
      'RESPONSE_CONTRACT');
    return value;
  }
  // Primary flow: admin login session gates a single POST issuance.
  function mountSession(api) {
    const get = function (id) { return doc.getElementById(id); };
    const elements = {
      login: get('g2-owner-session-login'), issue: get('g2-owner-session-issue'),
      copy: get('g2-owner-session-copy'), hide: get('g2-owner-session-hide'),
      token: get('g2-owner-token-value'), details: get('g2-owner-token-details'),
      status: get('g2-owner-token-status'), gate: get('g2-owner-token-readiness')
    };
    if (Object.values(elements).some(function (value) { return !value; })) return;
    elements.badge = get('g2-owner-session-badge');
    elements.retry = get('g2-owner-session-retry');
    if (host.location.origin !== ORIGIN) {
      elements.gate.textContent = '토큰 발급은 https://abandonwareai.kro.kr 의 이 페이지에서 사용할 수 있습니다.';
      return;
    }
    if (!api || typeof api.bindOwnerSession !== 'function' || typeof host.fetch !== 'function' ||
        typeof host.AbortController !== 'function' || typeof host.setTimeout !== 'function' ||
        typeof host.clearTimeout !== 'function' || !host.Date || typeof host.Date.now !== 'function') {
      elements.gate.textContent = '토큰 발급 화면의 연결 준비가 끝나지 않았습니다. 아래 PC 승인(고급) 경로를 사용해 주세요.';
      return;
    }
    try {
      const bound = api.bindOwnerSession(host, elements, {
        now: function () { return host.Date.now(); },
        setTimeoutImpl: function (callback, delay) { return host.setTimeout(callback, delay); },
        clearTimeoutImpl: function (timer) { host.clearTimeout(timer); }
      });
      // Only the initial check can auto-issue; lifecycle checks never rearm this document's attempt.
      let autoIssueAttempted = false;
      bound.workflow.check().then(function (ready) {
        if (!ready || autoIssueAttempted || doc.hidden || !bound.workflow.state().canAutoIssue) return;
        autoIssueAttempted = true;
        return bound.workflow.issue({ automatic: true });
      }).catch(function () {
        elements.gate.textContent = '토큰 발급 준비를 마치지 못했습니다. 자동 재시도하지 않습니다.';
      });
    } catch (_) {
      elements.gate.textContent = '토큰 발급 화면의 연결 준비가 끝나지 않았습니다. 아래 PC 승인(고급) 경로를 사용해 주세요.';
    }
  }
  // Advanced flow: PC owner approval via challenge polling (kept, collapsed on the page).
  function mountPc(api) {
    const get = function (id) { return doc.getElementById(id); };
    const elements = {
      start: get('g2-pc-token-start'), copy: get('g2-pc-token-copy'),
      revoke: get('g2-pc-token-revoke'), token: get('g2-pc-token-value'),
      details: get('g2-pc-token-details'), status: get('g2-pc-token-status')
    };
    const check = get('g2-pc-token-check');
    const hide = get('g2-pc-token-hide');
    const readiness = get('g2-pc-token-readiness');
    if (Object.values(elements).concat([check, hide, readiness]).some(function (value) { return !value; })) return;
    const messages = {
      UNCHECKED: '서버 발급 준비를 아직 확인하지 않았습니다. 발급 상태 확인을 눌러 주세요.',
      CHECKING: '서버 발급 상태만 확인하고 있습니다. 아직 PC 승인이나 토큰 발급을 시작하지 않았습니다.',
      READY: '서버 발급 준비를 확인했습니다. 토큰 발급 시작을 누르고 이 PC의 도우미에서 한 번 승인하세요. 아직 토큰은 발급하지 않았습니다.',
      READY_ROTATES_EXISTING: '아직 유효한 기존 토큰이 있습니다. 새 토큰 발급이 완료되면 기존 토큰은 즉시 폐기되어 Even 앱에 새 토큰을 다시 입력해야 합니다. 계속하려면 토큰 발급 시작을 누르세요.',
      READY_AFTER_TERMINAL: '이전 토큰은 만료되었거나 폐기되었습니다. 토큰 발급 시작을 누르고 이 PC의 도우미에서 한 번 승인하면 새 토큰을 발급합니다.',
      ISSUANCE_DISABLED: '토큰 발급 기능이 지금 비활성화되어 있습니다. 서버 운영자에게 발급 활성화를 확인해 주세요. 상태만 확인했으며 PC 승인과 토큰 발급은 시작하지 않았습니다.',
      LOCAL_PREVIEW: '토큰 발급 상태 확인은 https://abandonwareai.kro.kr 의 이 페이지에서 사용할 수 있습니다.',
      WIRING_REQUIRED: '토큰 발급 화면의 연결 준비가 끝나지 않았습니다. 토큰 발급을 시작하지 않았습니다.',
      EXISTING_SESSION_STATE: '이 브라우저에 기존 발급 진행 상태가 있습니다. 자동으로 이어받거나 교체하지 않습니다.',
      CSRF_WIRING: '서버의 요청 보호 정보를 확인하지 못했습니다. 토큰 발급을 시작하지 않았습니다.',
      HTTP_DENIED: '서버가 발급 상태 확인을 거절했습니다. 발급 기능이 꺼져 있으면 이 응답이 정상입니다. 이 화면에서 자동 재시도하지 않습니다.',
      RATE_LIMITED: '서버가 요청 한도를 알렸습니다. 이 화면에서 자동 재시도하지 않습니다.',
      HTTP_ERROR: '서버 발급 상태를 확인하지 못했습니다. 토큰 발급을 시작하지 않았습니다.',
      RESPONSE_CONTRACT: '서버 발급 정보가 이 화면의 고정 계약과 일치하지 않습니다. 토큰 발급을 시작하지 않았습니다.',
      REQUEST_TIMEOUT: '발급 상태 확인 시간이 초과되어 중단했습니다. 자동 재시도하지 않습니다.',
      READINESS_FAILED: '발급 상태 확인을 마치지 못했습니다. 토큰 발급을 시작하지 않았습니다.',
      STOPPED: '화면 표시와 진행을 중단했습니다. 자동 재시도·재발급·복원하지 않습니다. 서버 폐기가 확인된 것은 아닙니다.'
    };
    function notice(code, bindingCode) {
      readiness.textContent = code === 'HTTP_DENIED' && BINDING_ERRORS.includes(bindingCode) ?
        '브라우저의 이전 발급 연결을 확인하지 못했습니다(' + bindingCode + '). 페이지를 새로고침하세요. ' +
        'PC 승인 경로는 PC 도우미의 승인이 필요합니다. 위의 로그인하고 토큰 받기 버튼을 권장합니다.' : messages[code];
    }
    function lock() {
      elements.start.disabled = true;
      elements.copy.disabled = true;
      elements.revoke.disabled = true;
    }
    function wipe() {
      elements.token.textContent = '';
      elements.token.hidden = true;
      elements.details.textContent = '';
    }
    lock(); wipe();
    check.disabled = true;
    hide.disabled = true;
    let attempted = false, stopped = false, pending = null, binding = null;
    function stop() {
      if (stopped) return;
      if (!attempted) { check.disabled = true; return; }
      stopped = true;
      const controller = pending;
      pending = null;
      if (controller) controller.abort();
      if (binding) { binding.dispose(); binding = null; }
      wipe(); lock();
      check.disabled = true;
      hide.disabled = true;
      notice('STOPPED');
    }
    if (host.location.origin !== ORIGIN) { notice('LOCAL_PREVIEW'); return; }
    if (!api || typeof api.bindBrowser !== 'function' || typeof host.fetch !== 'function' ||
        typeof host.AbortController !== 'function' || typeof host.setTimeout !== 'function' ||
        typeof host.clearTimeout !== 'function' || !host.Date || typeof host.Date.now !== 'function') {
      notice('WIRING_REQUIRED'); return;
    }
    function readStatus(controller) {
      function guard() {
        requireValue(!stopped && !doc.hidden && pending === controller && !controller.signal.aborted, 'STOPPED');
      }
      async function request(recovered) {
        guard();
        const response = await host.fetch(STATUS, {
          method: 'GET', mode: 'same-origin', credentials: 'same-origin', cache: 'no-store',
          redirect: 'error', referrerPolicy: 'no-referrer',
          headers: { Accept: 'application/json' }, signal: controller.signal
        });
        guard();
        if (response && response.status === 403) {
          let code = '';
          try {
            const type = response.headers && response.headers.get('Content-Type');
            if (typeof type === 'string' && /application\/json/i.test(type)) {
              const body = await response.json();
              if (body && BINDING_ERRORS.includes(body.error)) code = body.error;
            }
          } catch (_) {}
          guard();
          if (code) {
            if (!recovered) return request(true);
            throw new ReadinessFault('HTTP_DENIED', code);
          }
        }
        return response;
      }
      return new Promise(function (resolve, reject) {
        let settled = false, timer = null;
        function finish(callback, value) {
          if (settled) return;
          settled = true;
          if (timer !== null) host.clearTimeout(timer);
          controller.signal.removeEventListener('abort', aborted);
          callback(value);
        }
        function aborted() { finish(reject, new ReadinessFault('STOPPED')); }
        controller.signal.addEventListener('abort', aborted, { once: true });
        timer = host.setTimeout(function () {
          finish(reject, new ReadinessFault('REQUEST_TIMEOUT'));
          controller.abort();
        }, 10000);
        Promise.resolve().then(function () { return request(false); }).then(async function (response) {
          guard();
          requireValue(response && response.status === 200 && response.ok === true,
            response && response.status === 429 ? 'RATE_LIMITED' :
            response && (response.status === 401 || response.status === 403) ? 'HTTP_DENIED' : 'HTTP_ERROR');
          requireValue(response.redirected === false && response.url === ORIGIN + STATUS &&
            response.headers && typeof response.headers.get === 'function', 'RESPONSE_CONTRACT');
          const type = response.headers.get('Content-Type');
          const cache = response.headers.get('Cache-Control');
          const directives = typeof cache === 'string' ? cache.toLowerCase().split(',').map(function (value) { return value.trim(); }) : [];
          requireValue(typeof type === 'string' && /^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(type.trim()) &&
            directives.includes('private') && directives.includes('no-store') &&
            String(response.headers.get('Pragma')).trim().toLowerCase() === 'no-cache', 'RESPONSE_CONTRACT');
          const dto = await response.json();
          guard();
          return dto;
        }).then(function (dto) { finish(resolve, dto); }, function (error) { finish(reject, error); });
      });
    }
    async function checkReadiness(event) {
      if (!event || event.isTrusted !== true || attempted || stopped || doc.hidden) return false;
      attempted = true;
      check.disabled = true;
      hide.disabled = false;
      notice('CHECKING');
      const controller = new host.AbortController();
      pending = controller;
      try {
        const dto = await readStatus(controller);
        try { api.statusFields(dto); }
        catch (_) { throw new ReadinessFault('RESPONSE_CONTRACT'); }
        requireValue(!stopped && !doc.hidden && pending === controller, 'STOPPED');
        if (dto.issuanceEnabled === false) {
          notice('ISSUANCE_DISABLED');
          hide.disabled = true;
          return false;
        }
        const challengeInfo = sessionMeta(dto.challenge, 'challengeId');
        const credentialInfo = sessionMeta(dto.credential, 'credentialId');
        requireValue(challengeInfo === null ||
          TERMINAL_CHALLENGE.indexOf(challengeInfo.state) >= 0, 'EXISTING_SESSION_STATE');
        requireValue(credentialInfo === null ||
          CREDENTIAL_STATES.indexOf(credentialInfo.state) >= 0, 'EXISTING_SESSION_STATE');
        const csrf = dto.csrf;
        requireValue(csrf !== null && typeof csrf === 'object' && !Array.isArray(csrf) &&
          Object.keys(csrf).sort().join('|') === 'headerName|value' &&
          typeof csrf.headerName === 'string' && /^X-[A-Za-z0-9-]{1,61}$/i.test(csrf.headerName) &&
          typeof csrf.value === 'string' && /^[\x21-\x7e]{1,4096}$/.test(csrf.value), 'CSRF_WIRING');
        binding = api.bindBrowser(host, elements, {
          csrfHeaderName: csrf.headerName,
          now: function () { return host.Date.now(); },
          setTimeoutImpl: function (callback, delay) { return host.setTimeout(callback, delay); },
          clearTimeoutImpl: function (timer) { host.clearTimeout(timer); }
        });
        notice(credentialInfo === null ? 'READY' :
          credentialInfo.state === 'ACTIVE' ? 'READY_ROTATES_EXISTING' : 'READY_AFTER_TERMINAL');
        return true;
      } catch (error) {
        if (stopped || pending !== controller) return false;
        if (binding) { binding.dispose(); binding = null; }
        wipe(); lock();
        hide.disabled = true;
        notice(error instanceof ReadinessFault ? error.code : 'READINESS_FAILED', error && error.bindingCode);
        return false;
      } finally {
        if (pending === controller) pending = null;
      }
    }
    check.addEventListener('click', checkReadiness);
    hide.addEventListener('click', function (event) { if (event.isTrusted === true) stop(); });
    function restoreUnchecked() {
      if (attempted || stopped || doc.hidden) return;
      notice('UNCHECKED');
      check.disabled = false;
    }
    host.addEventListener('pagehide', stop);
    host.addEventListener('pageshow', restoreUnchecked);
    doc.addEventListener('visibilitychange', function () {
      if (doc.hidden) stop(); else restoreUnchecked();
    });
    notice('UNCHECKED');
    check.disabled = doc.hidden;
  }
  function mount() {
    if (mounted) return;
    mounted = true;
    if (!doc.getElementById('g2-owner-token-panel')) return;
    const api = host.G2OwnerTokenWorkflow;
    mountSession(api);
    mountPc(api);
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', mount, { once: true });
  else mount();
})(window);
