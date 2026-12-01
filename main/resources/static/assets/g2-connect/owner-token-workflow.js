(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else if (root) root.G2OwnerTokenWorkflow = api;
})(typeof globalThis === 'object' ? globalThis : null, function () {
  'use strict';
  const ORIGIN = 'https://abandonwareai.kro.kr';
  const ROOT = '/api/public/g2/owner-token';
  const SCHEMA = 'g2-owner-token/v1';
  const PATH = '/api/chat/sync';
  const SCOPE = 'POST /api/chat/sync';
  const SKEW_MS = 120000;
  const NOTICE_MS = 15000;
  const REQUEST_MS = 10000;
  const POLL_MS = 2000;
  const TOTAL_MS = 120000;
  const MAX_POLLS = 60;
  const MAX_TIMER_MS = 2147483647;
  const MAX_DATE_MS = 8640000000000000;
  const MAX_ISSUER_SESSION_SECONDS = 31536000;
  const CHALLENGE_SECONDS = 180;
  const BASE = ['schemaVersion', 'serviceOrigin', 'endpointPath', 'scope', 'tokenTtlSeconds', 'requestsPerMinute'];
  const LIFETIME_FIELDS = ['persistent', 'issuerSessionMaxAgeSeconds'];
  const OPTIONAL_STATUS = ['ownerGate', 'ownerSession'];
  const BINDING_ERRORS = ['BINDING_REQUIRED', 'BINDING_MISMATCH', 'BINDING_EXPIRED'];
  const TERMINAL_CHALLENGE = ['CONSUMED', 'CANCELLED', 'EXPIRED', 'FAILED'];
  const CREDENTIAL_STATES = ['ACTIVE', 'EXPIRED', 'REVOKED'];
  const REISSUABLE = ['EXPIRED', 'REVOKE_ACKNOWLEDGED'];
  class Fault extends Error {
    constructor(code) { super(code); this.code = code; }
  }
  function demand(condition, code = 'CONTRACT') {
    if (!condition) throw new Fault(code);
  }
  function exact(value, keys) {
    demand(value !== null && typeof value === 'object' && !Array.isArray(value));
    const prototype = Object.getPrototypeOf(value);
    demand(prototype === Object.prototype || prototype === null);
    demand(Object.keys(value).sort().join('|') === keys.slice().sort().join('|'));
  }
  // Accept only named optional fields from the older and current server contracts.
  function looseKeys(value, required, optional) {
    demand(value !== null && typeof value === 'object' && !Array.isArray(value));
    const prototype = Object.getPrototypeOf(value);
    demand(prototype === Object.prototype || prototype === null);
    const allowed = required.concat(optional), keys = Object.keys(value);
    for (const key of keys) demand(allowed.indexOf(key) >= 0);
    for (const key of required) demand(Object.prototype.hasOwnProperty.call(value, key));
  }
  function ownerGateFields(value) {
    if (Object.prototype.hasOwnProperty.call(value, 'ownerGate'))
      demand(value.ownerGate === 'admin-session', 'OWNER_GATE');
    if (Object.prototype.hasOwnProperty.call(value, 'ownerSession'))
      demand(typeof value.ownerSession === 'boolean', 'OWNER_SESSION');
  }
  function versioned(value, extra) {
    exact(value, ['schemaVersion'].concat(extra));
    demand(value.schemaVersion === SCHEMA);
  }
  function baseFields(value) {
    demand(value.schemaVersion === SCHEMA && value.serviceOrigin === ORIGIN &&
      value.endpointPath === PATH && value.scope === SCOPE &&
      Number.isSafeInteger(value.tokenTtlSeconds) && value.tokenTtlSeconds > 0 &&
      value.tokenTtlSeconds <= MAX_DATE_MS / 1000 &&
      Number.isSafeInteger(value.requestsPerMinute) && value.requestsPerMinute > 0 &&
      value.requestsPerMinute <= 1000);
    const hasPersistent = Object.prototype.hasOwnProperty.call(value, 'persistent');
    const hasIssuerAge = Object.prototype.hasOwnProperty.call(value, 'issuerSessionMaxAgeSeconds');
    demand(hasPersistent === hasIssuerAge);
    if (hasPersistent) {
      demand(value.persistent === (value.tokenTtlSeconds > MAX_ISSUER_SESSION_SECONDS) &&
        value.issuerSessionMaxAgeSeconds ===
          CHALLENGE_SECONDS + Math.min(value.tokenTtlSeconds, MAX_ISSUER_SESSION_SECONDS));
    }
  }
  function base(value, extra) {
    looseKeys(value, BASE.concat(extra), LIFETIME_FIELDS);
    baseFields(value);
  }
  function statusFields(dto) {
    looseKeys(dto, BASE.concat(['issuanceEnabled', 'challenge', 'credential', 'csrf']),
      OPTIONAL_STATUS.concat(LIFETIME_FIELDS));
    baseFields(dto);
    ownerGateFields(dto);
    demand(typeof dto.issuanceEnabled === 'boolean');
  }
  function id(value) {
    demand(typeof value === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(value));
  }
  function epoch(value) {
    demand(Number.isSafeInteger(value) && value > 0 && value <= MAX_DATE_MS, 'EXPIRY');
  }
  function metadata(value, key) {
    if (value === null) return;
    versioned(value, [key, 'state', 'expiresAtEpochMs']);
    id(value[key]);
    // The inspected controller does not establish a complete state enum.
    // Opaque states never authorize issuance; only exact APPROVED does.
    demand(typeof value.state === 'string' && /^[A-Z][A-Z0-9_]{0,63}$/.test(value.state));
    epoch(value.expiresAtEpochMs);
  }
  function lifetime(seconds) {
    if (seconds % 3600 === 0) return (seconds / 3600) + ' hour' + (seconds === 3600 ? '' : 's');
    if (seconds % 60 === 0) return (seconds / 60) + ' minute' + (seconds === 60 ? '' : 's');
    return seconds + ' seconds';
  }
  function eraseToken(dto) {
    if (dto && typeof dto === 'object' && Object.prototype.hasOwnProperty.call(dto, 'token')) dto.token = '';
  }
  function scheduleExpiry(deps, expiresAt, expire) {
    let timer;
    function schedule() {
      const delay = Math.max(0, Math.min(MAX_TIMER_MS, expiresAt - deps.now()));
      timer = deps.setTimeoutImpl(function () {
        if (deps.now() < expiresAt) schedule();
        else expire();
      }, delay);
    }
    schedule();
    return function () { deps.clearTimeoutImpl(timer); };
  }
  function createWorkflow(deps) {
    if (!deps || deps.actualOrigin !== ORIGIN ||
      typeof deps.fetchImpl !== 'function' || typeof deps.now !== 'function' ||
      typeof deps.setTimeoutImpl !== 'function' || typeof deps.clearTimeoutImpl !== 'function' ||
      typeof deps.AbortControllerImpl !== 'function' ||
      typeof deps.csrfHeaderName !== 'string' || !/^X-[A-Za-z0-9-]{1,61}$/i.test(deps.csrfHeaderName) ||
      !deps.ui || !deps.ui.token || !deps.ui.details || !deps.ui.status) {
      throw new Error('OWNER_TOKEN_WIRING_REQUIRED');
    }
    const ui = deps.ui;
    const setTimer = deps.setTimeoutImpl;
    const clearTimer = deps.clearTimeoutImpl;
    const clipboard = deps.clipboard;
    const onChange = typeof deps.onChange === 'function' ? deps.onChange : function () {};
    let current = null, cancelExpiry = null, noticeTimer = null, lastTime = -1;
    let phase = 'IDLE', code = '', used = false, hidden = false, disposed = false;
    let issueAttempted = false, revokeAttempted = false, copying = false;
    let knownCredential = null;
    function tick() {
      const value = deps.now();
      demand(Number.isSafeInteger(value) && value >= 0 && value >= lastTime, 'CLOCK');
      lastTime = value;
      return value;
    }
    function state() {
      return Object.freeze({
        phase, code,
        canStart: !used && !hidden && !disposed,
        canCopy: phase === 'ISSUED' && current !== null && !hidden && !disposed && !copying &&
          !!clipboard && typeof clipboard.writeText === 'function',
        canRevoke: knownCredential !== null && !revokeAttempted && !hidden && !disposed
      });
    }
    function publish(next, reason = '') {
      phase = next; code = reason;
      if (REISSUABLE.indexOf(next) >= 0) used = false;
      ui.status.textContent = next + (reason ? ': ' + reason : '');
      onChange(state());
    }
    function wipe() {
      ui.token.textContent = '';
      ui.token.hidden = true;
      ui.details.textContent = '';
    }
    function cancel() {
      const previous = current;
      current = null;
      if (cancelExpiry !== null) { cancelExpiry(); cancelExpiry = null; }
      if (noticeTimer !== null) { clearTimer(noticeTimer); noticeTimer = null; }
      copying = false;
      if (previous) {
        previous.csrf = null;
        previous.controller.abort();
      }
    }
    function terminate(next, reason) {
      cancel(); wipe(); publish(next, reason);
    }
    function fail(ctx, error) {
      if (ctx && current !== ctx) return false;
      terminate('ERROR', error instanceof Fault ? error.code : 'OPERATION_FAILED');
      if (error instanceof Fault && BINDING_ERRORS.includes(error.bindingCode)) {
        ui.status.textContent = 'HTTP_DENIED (' + error.bindingCode + '). 페이지를 새로고침하세요. ' +
          'PC 승인 경로는 PC 도우미의 승인이 필요합니다. 위의 로그인하고 토큰 받기 버튼을 권장합니다.';
      }
      return false;
    }
    function context(budget) {
      const result = { controller: new deps.AbortControllerImpl(), deadline: tick() + budget, csrf: null };
      current = result;
      return result;
    }
    function guard(ctx) {
      demand(current === ctx && !hidden && !disposed && !ctx.controller.signal.aborted, 'STALE');
      demand(tick() < ctx.deadline, 'DEADLINE');
    }
    function bounded(ctx, work) {
      guard(ctx);
      const duration = Math.min(REQUEST_MS, ctx.deadline - tick());
      demand(duration > 0, 'DEADLINE');
      return new Promise(function (resolve, reject) {
        let settled = false, timer;
        const signal = ctx.controller.signal;
        function finish(fn, value) {
          if (settled) return;
          settled = true;
          clearTimer(timer);
          signal.removeEventListener('abort', aborted);
          fn(value);
        }
        function aborted() { finish(reject, new Fault('ABORTED')); }
        timer = setTimer(function () {
          finish(reject, new Fault('REQUEST_TIMEOUT'));
          ctx.controller.abort();
        }, duration);
        signal.addEventListener('abort', aborted, { once: true });
        if (signal.aborted) aborted();
        Promise.resolve().then(function () {
          guard(ctx);
          return work();
        }).then(function (value) { finish(resolve, value); }, function (error) { finish(reject, error); });
      });
    }
    function pause(ctx, duration) {
      guard(ctx);
      return new Promise(function (resolve, reject) {
        const signal = ctx.controller.signal;
        let timer;
        function aborted() {
          clearTimer(timer);
          signal.removeEventListener('abort', aborted);
          reject(new Fault('ABORTED'));
        }
        timer = setTimer(function () {
          signal.removeEventListener('abort', aborted);
          resolve();
        }, duration);
        signal.addEventListener('abort', aborted, { once: true });
        if (signal.aborted) aborted();
      });
    }
    function csrf(value) {
      exact(value, ['headerName', 'value']);
      demand(typeof value.headerName === 'string' &&
        value.headerName.toLowerCase() === deps.csrfHeaderName.toLowerCase(), 'CSRF');
      demand(typeof value.value === 'string' && /^[\x21-\x7e]{1,4096}$/.test(value.value), 'CSRF');
      return { headerName: deps.csrfHeaderName, value: value.value };
    }
    function status(dto) {
      statusFields(dto);
      demand(dto.issuanceEnabled === true, 'ISSUANCE_DISABLED');
      metadata(dto.challenge, 'challengeId');
      metadata(dto.credential, 'credentialId');
      const verifiedCsrf = csrf(dto.csrf);
      return { dto, csrf: verifiedCsrf };
    }
    async function read(ctx, suffix, method) {
      const route = ROOT + suffix;
      const headers = { Accept: 'application/json' };
      const options = {
        method, mode: 'same-origin', credentials: 'same-origin', cache: 'no-store',
        redirect: 'error', referrerPolicy: 'no-referrer', headers,
        signal: ctx.controller.signal
      };
      if (method === 'POST') {
        demand(ctx.csrf !== null, 'CSRF');
        headers['Content-Type'] = 'application/json';
        headers[ctx.csrf.headerName] = ctx.csrf.value;
        options.body = '{}';
      }
      return bounded(ctx, async function () {
        const response = await deps.fetchImpl(route, options);
        guard(ctx);
        if (response && response.status === 403) {
          let code = '';
          try {
            const type = response.headers && response.headers.get('Content-Type');
            if (typeof type === 'string' && /application\/json/i.test(type)) {
              const body = await response.json();
              if (body && BINDING_ERRORS.includes(body.error)) code = body.error;
            }
          } catch (_) {}
          guard(ctx);
          if (code) {
            const fault = new Fault('HTTP_DENIED');
            fault.bindingCode = code;
            throw fault;
          }
        }
        demand(response && response.status === 200 && response.ok === true,
          response && response.status === 429 ? 'RATE_LIMITED' :
          response && (response.status === 401 || response.status === 403) ? 'HTTP_DENIED' : 'HTTP_ERROR');
        demand(response.redirected === false && response.url === ORIGIN + route, 'RESPONSE_ORIGIN');
        demand(response.headers && typeof response.headers.get === 'function', 'RESPONSE_HEADERS');
        const contentType = response.headers.get('Content-Type');
        demand(typeof contentType === 'string' && /^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(contentType.trim()), 'CONTENT_TYPE');
        const cache = response.headers.get('Cache-Control');
        const directives = typeof cache === 'string' ? cache.toLowerCase().split(',').map(function (x) { return x.trim(); }) : [];
        demand(directives.includes('private') && directives.includes('no-store') &&
          String(response.headers.get('Pragma')).trim().toLowerCase() === 'no-cache', 'CACHE_POLICY');
        const dto = await response.json();
        try { guard(ctx); return dto; }
        catch (error) { eraseToken(dto); throw error; }
      });
    }
    function expiryNotice(ctx, expiresAt) {
      const left = Math.max(0, expiresAt - tick());
      ui.details.textContent = '토큰은 약 ' + Math.max(1, Math.ceil(left / 60000)) +
        '분 후 만료됩니다. 새 토큰 발급 또는 폐기 요청 시 이 토큰은 즉시 사용할 수 없게 됩니다.';
      if (left > 0) noticeTimer = setTimer(function () {
        if (current === ctx && phase === 'ISSUED' && !hidden && !disposed) expiryNotice(ctx, expiresAt);
      }, NOTICE_MS);
    }
    async function start() {
      if (!state().canStart) return false;
      used = true;
      issueAttempted = false;
      revokeAttempted = false;
      knownCredential = null;
      let ctx, issued, prior = null;
      try {
        ctx = context(TOTAL_MS);
        wipe(); publish('STARTING');
        const initial = status(await read(ctx, '/status', 'GET'));
        guard(ctx);
        const oldChallenge = initial.dto.challenge, oldCredential = initial.dto.credential;
        demand(oldChallenge === null || TERMINAL_CHALLENGE.indexOf(oldChallenge.state) >= 0,
          'EXISTING_SESSION_STATE');
        demand(oldCredential === null || CREDENTIAL_STATES.indexOf(oldCredential.state) >= 0,
          'EXISTING_SESSION_STATE');
        if (oldCredential !== null) prior = { id: oldCredential.credentialId,
          expiresAtEpochMs: oldCredential.expiresAtEpochMs, state: oldCredential.state };
        ctx.csrf = initial.csrf;
        const challenge = await read(ctx, '/challenges', 'POST');
        guard(ctx);
        base(challenge, ['challengeId', 'pairingCode', 'expiresAtEpochMs']);
        id(challenge.challengeId);
        demand(typeof challenge.pairingCode === 'string' && /^[A-Z0-9]{8,32}$/.test(challenge.pairingCode));
        epoch(challenge.expiresAtEpochMs);
        demand(challenge.expiresAtEpochMs > tick(), 'EXPIRY');
        ctx.deadline = Math.min(ctx.deadline, challenge.expiresAtEpochMs);
        guard(ctx);
        ui.details.textContent = 'Service: ' + ORIGIN + '\nPairing code: ' + challenge.pairingCode +
          '\nScope: ' + SCOPE + '\nToken lifetime: ' + lifetime(challenge.tokenTtlSeconds) +
          '; ' + challenge.requestsPerMinute + ' chat requests/minute.' +
          (prior !== null && prior.state === 'ACTIVE' ?
            '\n경고: 새 토큰 발급이 완료되면 기존 토큰은 즉시 폐기됩니다.' : '') +
          '\nOn this PC, verify these same details in the owner helper before approving once.';
        publish('WAITING_FOR_PC_APPROVAL');
        for (let attempt = 0; attempt < MAX_POLLS; attempt++) {
          const poll = status(await read(ctx, '/status', 'GET'));
          guard(ctx);
          const live = poll.dto.challenge;
          demand(live !== null && live.challengeId === challenge.challengeId &&
            live.expiresAtEpochMs === challenge.expiresAtEpochMs, 'CHALLENGE_MISMATCH');
          const seenCredential = poll.dto.credential;
          demand(seenCredential === null ? prior === null :
            prior !== null && seenCredential.credentialId === prior.id &&
            seenCredential.expiresAtEpochMs === prior.expiresAtEpochMs, 'UNEXPECTED_CREDENTIAL');
          ctx.csrf = poll.csrf;
          if (live.state === 'APPROVED') {
            demand(!issueAttempted, 'DUPLICATE_ISSUE');
            issueAttempted = true;
            const sentAt = tick();
            publish('ISSUING');
            issued = await read(ctx, '/issue', 'POST');
            guard(ctx);
            base(issued, ['credentialId', 'token', 'expiresAtEpochMs']);
            id(issued.credentialId);
            demand(typeof issued.token === 'string' && /^awxe_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/.test(issued.token), 'TOKEN_TYPE');
            epoch(issued.expiresAtEpochMs);
            const receivedAt = tick();
            const ttlMs = issued.tokenTtlSeconds * 1000;
            demand(issued.expiresAtEpochMs > receivedAt &&
              issued.expiresAtEpochMs >= sentAt + ttlMs - SKEW_MS &&
              issued.expiresAtEpochMs <= receivedAt + ttlMs + SKEW_MS, 'EXPIRY');
            knownCredential = { id: issued.credentialId, expiresAtEpochMs: issued.expiresAtEpochMs };
            ctx.deadline = issued.expiresAtEpochMs;
            ui.token.textContent = issued.token;
            issued.token = '';
            ui.token.hidden = false;
            cancelExpiry = scheduleExpiry(deps, issued.expiresAtEpochMs, function () {
              if (current === ctx) terminate('EXPIRED', 'TOKEN_CLEARED');
            });
            expiryNotice(ctx, issued.expiresAtEpochMs);
            publish('ISSUED', 'DISPLAY_ONCE_COPY_ONLY_BY_CLICK_CLEAR_CLIPBOARD_HISTORY_MANUALLY');
            return true;
          }
          if (attempt + 1 < MAX_POLLS) await pause(ctx, Math.min(POLL_MS, ctx.deadline - tick()));
        }
        throw new Fault('POLL_LIMIT');
      } catch (error) { return fail(ctx, error); }
      finally { eraseToken(issued); }
    }
    async function copyFromClick(event) {
      if (!event || event.isTrusted !== true || !state().canCopy) return false;
      const ctx = current;
      copying = true;
      publish('ISSUED', 'COPY_PENDING');
      try {
        guard(ctx);
        await bounded(ctx, function () { return clipboard.writeText(ui.token.textContent); });
        guard(ctx);
        copying = false;
        publish('ISSUED', 'COPIED_CLEAR_CLIPBOARD_HISTORY_MANUALLY');
        return true;
      } catch (error) { return fail(ctx, error); }
      finally {
        if (current === ctx && copying) {
          copying = false;
          publish(phase, code);
        }
      }
    }
    async function revoke() {
      if (!knownCredential) {
        if (used && !hidden && !disposed) terminate('STOPPED', issueAttempted ? 'SERVER_OUTCOME_UNKNOWN' : 'NO_KNOWN_CREDENTIAL');
        return false;
      }
      if (!state().canRevoke) return false;
      revokeAttempted = true;
      const expected = knownCredential;
      cancel(); wipe();
      let ctx;
      try {
        ctx = context(2 * REQUEST_MS);
        publish('REVOKING', 'TOKEN_CLEARED');
        const fresh = status(await read(ctx, '/status', 'GET'));
        guard(ctx);
        demand(fresh.dto.credential !== null && fresh.dto.credential.credentialId === expected.id &&
          fresh.dto.credential.expiresAtEpochMs === expected.expiresAtEpochMs, 'CREDENTIAL_MISMATCH');
        ctx.csrf = fresh.csrf;
        const answer = await read(ctx, '/revoke', 'POST');
        guard(ctx);
        metadata(answer, 'credentialId');
        demand(answer !== null && answer.credentialId === expected.id &&
          answer.expiresAtEpochMs === expected.expiresAtEpochMs, 'CREDENTIAL_MISMATCH');
        // Do not invent the unseen credential enum or claim downstream enforcement.
        knownCredential = null;
        terminate('REVOKE_ACKNOWLEDGED', 'TOKEN_CLEARED');
        return true;
      } catch (error) { return fail(ctx, error); }
    }
    function hide() {
      if (disposed) return;
      hidden = true;
      terminate('STOPPED', issueAttempted && !knownCredential ? 'SERVER_OUTCOME_UNKNOWN' : 'TOKEN_CLEARED');
    }
    function show() {
      if (disposed) return;
      hidden = false;
      publish(used ? phase : 'IDLE', used ? code : '');
    }
    function dispose() {
      if (disposed) return;
      disposed = true; hidden = true;
      terminate('DISPOSED', 'TOKEN_CLEARED');
    }
    wipe(); publish('IDLE');
    return Object.freeze({ start, copyFromClick, revoke, hide, show, dispose, state });
  }
  const TOKEN_RE = /^awxe_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/;
  const OWNER_SESSION_ISSUE = '/owner-session/issue';
  function kst(epochMs) {
    const shifted = new Date(epochMs + 9 * 3600000);
    function pad(n) { return String(n).padStart(2, '0'); }
    return shifted.getUTCFullYear() + '-' + pad(shifted.getUTCMonth() + 1) + '-' + pad(shifted.getUTCDate()) +
      ' ' + pad(shifted.getUTCHours()) + ':' + pad(shifted.getUTCMinutes()) + ' KST';
  }
  // Browser-only owner issuance: GET /status -> ownerSession gate -> POST /owner-session/issue.
  // The admin login session is the approval; no challenge polling or proof bytes are involved.
  function createOwnerSessionWorkflow(deps) {
    if (!deps || deps.actualOrigin !== ORIGIN ||
      typeof deps.fetchImpl !== 'function' || typeof deps.now !== 'function' ||
      typeof deps.setTimeoutImpl !== 'function' || typeof deps.clearTimeoutImpl !== 'function' ||
      typeof deps.AbortControllerImpl !== 'function' ||
      !deps.ui || !deps.ui.token || !deps.ui.details || !deps.ui.status || !deps.ui.gate) {
      throw new Error('OWNER_SESSION_WIRING_REQUIRED');
    }
    const ui = deps.ui;
    const setTimer = deps.setTimeoutImpl, clearTimer = deps.clearTimeoutImpl;
    const clipboard = deps.clipboard;
    const onChange = typeof deps.onChange === 'function' ? deps.onChange : function () {};
    const GATE = {
      CHECKING: '서버 발급 준비를 확인하고 있습니다…',
      READY: '관리자 로그인이 확인됐습니다. 토큰 발급을 누르면 새 토큰이 이 화면에 한 번 표시됩니다.',
      EXISTING: '기존 토큰이 있습니다. 자동으로 재발급하지 않습니다. 교체가 필요할 때만 토큰 발급을 누르세요.',
      LOGIN_REQUIRED: '관리자 로그인이 필요합니다. PC 관리자 계정으로 로그인한 뒤 이 페이지로 돌아오세요.',
      DISABLED: '토큰 발급 기능이 지금 비활성화되어 있습니다. 서버 운영자에게 발급 활성화를 확인해 주세요.',
      UNSUPPORTED: '이 서버는 브라우저 발급을 아직 지원하지 않습니다. 아래 PC 승인(고급) 경로를 사용해 주세요.'
    };
    let phase = 'UNCHECKED', code = '', disposed = false, hidden = false, ownerSession = null;
    let current = null, copying = false, issuedMeta = null, cancelExpiry = null, lastTick = -1;
    let autoIssueAllowed = false;
    function tick() {
      const value = deps.now();
      demand(Number.isSafeInteger(value) && value >= 0 && value >= lastTick, 'CLOCK');
      lastTick = value;
      return value;
    }
    function gate(text) { ui.gate.textContent = text; }
    function note(text) { ui.status.textContent = text; }
    function setPhase(next, reason = '') {
      // Lifecycle returns cannot clear a failed flow's code or its manual retry action.
      if (autoRecheckBlocked && code && (next === 'UNCHECKED' || next === 'HIDDEN')) {
        onChange(state()); return;
      }
      phase = next; code = reason;
      onChange(state());
    }
    function state() {
      const tokenBar = phase === 'ISSUED';
      return Object.freeze({
        phase, code, ownerSession,
        canAutoIssue: phase === 'READY' && autoIssueAllowed && !copying && !hidden && !disposed,
        busy: current !== null,
        showLogin: ['READY', 'ISSUING', 'ISSUED'].indexOf(phase) < 0,
        showIssue: phase === 'READY' || phase === 'ISSUING' || tokenBar,
        canIssue: (phase === 'READY' || tokenBar) && !copying && !hidden && !disposed,
        canRetry: (['ERROR', 'DISABLED', 'UNSUPPORTED'].indexOf(phase) >= 0 ||
          (phase === 'LOGIN_REQUIRED' && code !== '')) && !hidden && !disposed,
        showTokenBar: tokenBar,
        canCopy: tokenBar && issuedMeta !== null && !copying && !hidden && !disposed &&
          !!clipboard && typeof clipboard.writeText === 'function',
        canHide: tokenBar
      });
    }
    function wipe() {
      ui.token.textContent = '';
      ui.token.hidden = true;
      ui.details.textContent = '';
      if (cancelExpiry !== null) { cancelExpiry(); cancelExpiry = null; }
    }
    function cancel() {
      const previous = current;
      current = null;
      copying = false;
      if (previous) { previous.csrf = null; previous.controller.abort(); }
    }
    function context(budget) {
      const result = { controller: new deps.AbortControllerImpl(), deadline: tick() + budget, csrf: null };
      current = result;
      return result;
    }
    function guard(ctx) {
      demand(current === ctx && !hidden && !disposed && !ctx.controller.signal.aborted, 'STALE');
      demand(tick() < ctx.deadline, 'DEADLINE');
    }
    function bounded(ctx, work) {
      guard(ctx);
      const duration = Math.min(REQUEST_MS, ctx.deadline - tick());
      demand(duration > 0, 'DEADLINE');
      return new Promise(function (resolve, reject) {
        let settled = false, timer;
        const signal = ctx.controller.signal;
        function finish(fn, value) {
          if (settled) return;
          settled = true;
          clearTimer(timer);
          signal.removeEventListener('abort', aborted);
          fn(value);
        }
        function aborted() { finish(reject, new Fault('ABORTED')); }
        timer = setTimer(function () {
          finish(reject, new Fault('REQUEST_TIMEOUT'));
          ctx.controller.abort();
        }, duration);
        signal.addEventListener('abort', aborted, { once: true });
        if (signal.aborted) aborted();
        Promise.resolve().then(function () {
          guard(ctx);
          return work();
        }).then(function (value) { finish(resolve, value); }, function (error) { finish(reject, error); });
      });
    }
    // Status carries the csrf pair verbatim; the client only echoes it back on POST.
    function csrfPair(value) {
      looseKeys(value, ['headerName', 'value'], []);
      demand(typeof value.headerName === 'string' && /^X-[A-Za-z0-9-]{1,61}$/i.test(value.headerName) &&
        typeof value.value === 'string' && /^[\x21-\x7e]{1,4096}$/.test(value.value), 'CSRF');
      return { headerName: value.headerName, value: value.value };
    }
    async function send(ctx, suffix, method, token, replaceExisting = false) {
      const route = ROOT + suffix;
      const headers = { Accept: 'application/json' };
      const options = {
        method, mode: 'same-origin', credentials: 'same-origin', cache: 'no-store',
        redirect: 'error', referrerPolicy: 'no-referrer', headers,
        signal: ctx.controller.signal
      };
      if (method === 'POST') {
        demand(token !== null, 'CSRF');
        headers['Content-Type'] = 'application/json';
        headers[token.headerName] = token.value;
        if (replaceExisting) headers['X-Awx-G2-Enrollment'] = 'replace';
        options.body = '{}';
      }
      const response = await bounded(ctx, function () { return deps.fetchImpl(route, options); });
      guard(ctx);
      demand(response && typeof response.status === 'number', 'HTTP_ERROR');
      if (response.status === 200 && response.ok === true) {
        demand(response.redirected === false && response.url === ORIGIN + route, 'RESPONSE_ORIGIN');
        demand(response.headers && typeof response.headers.get === 'function', 'RESPONSE_HEADERS');
        const contentType = response.headers.get('Content-Type');
        demand(typeof contentType === 'string' &&
          /^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(contentType.trim()), 'CONTENT_TYPE');
        const cache = response.headers.get('Cache-Control');
        const directives = typeof cache === 'string' ? cache.toLowerCase().split(',').map(function (x) { return x.trim(); }) : [];
        demand(directives.includes('private') && directives.includes('no-store') &&
          String(response.headers.get('Pragma')).trim().toLowerCase() === 'no-cache', 'CACHE_POLICY');
        return await response.json();
      }
      const fault = new Fault(response.status === 429 ? 'RATE_LIMITED' : 'HTTP_ERROR');
      fault.httpStatus = response.status;
      try {
        const type = response.headers && typeof response.headers.get === 'function' ?
          response.headers.get('Content-Type') : null;
        if (typeof type === 'string' && /application\/json/i.test(type)) {
          const body = await bounded(ctx, function () { return response.json(); });
          if (body && typeof body === 'object' && !Array.isArray(body) &&
            typeof body.error === 'string' && /^[A-Z][A-Z0-9_]{0,63}$/.test(body.error)) fault.code = body.error;
        }
      } catch (ignored) {}
      try {
        const raw = response.headers && typeof response.headers.get === 'function' ?
          response.headers.get('Retry-After') : null;
        const parsed = raw === null ? NaN : Number(raw);
        if (Number.isSafeInteger(parsed) && parsed > 0 && parsed <= 86400) fault.retryAfterSeconds = parsed;
      } catch (ignored) {}
      throw fault;
    }
    async function sessionStatus(ctx) {
      let dto;
      try { dto = await send(ctx, '/status', 'GET', null); }
      catch (error) {
        if (!(error instanceof Fault) || error.httpStatus !== 403 || BINDING_ERRORS.indexOf(error.code) < 0) throw error;
        guard(ctx);
        // A stale-cookie response clears the binding; only this status GET may recover once.
        dto = await send(ctx, '/status', 'GET', null);
      }
      guard(ctx);
      const view = readStatusDto(dto);
      ownerSession = view.ownerSession;
      autoIssueAllowed = view.autoIssueAllowed;
      return view;
    }
    function readStatusDto(dto) {
      statusFields(dto);
      metadata(dto.credential, 'credentialId');
      const token = csrfPair(dto.csrf);
      return { ownerSession: Object.prototype.hasOwnProperty.call(dto, 'ownerSession') ? dto.ownerSession : null,
        enabled: dto.issuanceEnabled, csrf: token,
        autoIssueAllowed: dto.credential === null || ['EXPIRED', 'REVOKED'].indexOf(dto.credential.state) >= 0 };
    }
    function fail(ctx, error, duringIssue) {
      if (ctx && current !== ctx) return false;
      // Rejected requests never trigger lifecycle retries, including owner-session POST 401/403.
      autoRecheckBlocked = true;
      const name = error instanceof Fault ? error.code : 'OPERATION_FAILED';
      const retry = error instanceof Fault && Number.isSafeInteger(error.retryAfterSeconds) ?
        error.retryAfterSeconds : 0;
      if (name === 'ACTIVE_CREDENTIAL') {
        autoIssueAllowed = false;
        setPhase('READY');
        gate(GATE.EXISTING);
        note('등록된 Even 앱의 토큰을 계속 사용할 수 있습니다.');
      } else if (name === 'OWNER_LOGIN_REQUIRED') {
        ownerSession = false;
        setPhase('LOGIN_REQUIRED', name);
        gate(GATE.LOGIN_REQUIRED);
        if (duringIssue) note('발급이 거절됐습니다. 다시 로그인한 뒤 이 페이지에서 다시 눌러 주세요.');
      } else if (name === 'RATE_LIMITED') {
        setPhase('ERROR', name);
        gate('요청이 많습니다. 약 ' + (retry > 0 ? retry : 60) +
          '초 뒤 페이지를 다시 열거나 버튼을 눌러 주세요. 자동 재시도하지 않습니다.');
        if (duringIssue) note('요청 한도로 발급하지 못했습니다.');
      } else if (name === 'DISABLED') {
        setPhase('DISABLED', name);
        gate(GATE.DISABLED);
        if (duringIssue) note('발급 기능이 꺼져 있어 발급하지 못했습니다.');
      } else {
        setPhase('ERROR', name);
        gate('서버 발급 상태를 처리하지 못했습니다(' + name + '). 자동 재시도·재발급하지 않습니다.');
        if (duringIssue) note('발급을 완료하지 못했습니다.');
      }
      return false;
    }
    let autoRecheckBlocked = false;
    async function check() {
      if (disposed || hidden || current !== null) return false;
      const ctx = context(REQUEST_MS);
      setPhase('CHECKING');
      gate(GATE.CHECKING);
      try {
        const view = await sessionStatus(ctx);
        if (view.enabled !== true) { setPhase('DISABLED'); gate(GATE.DISABLED); return true; }
        if (view.ownerSession === null) { setPhase('UNSUPPORTED'); gate(GATE.UNSUPPORTED); return true; }
        if (view.ownerSession !== true) { setPhase('LOGIN_REQUIRED'); gate(GATE.LOGIN_REQUIRED); return true; }
        setPhase('READY'); gate(view.autoIssueAllowed ? GATE.READY : GATE.EXISTING);
        return true;
      } catch (error) { return fail(ctx, error, false); }
      finally { if (current === ctx) current = null; }
    }
    async function issue(options = {}) {
      if (disposed || hidden || current !== null || !state().canIssue) return false;
      const replaceExisting = options.automatic !== true && !autoIssueAllowed;
      const ctx = context(2 * REQUEST_MS + 5000);
      let issued = null;
      cancelTokenDisplay();
      setPhase('ISSUING');
      note('토큰 발급을 요청하고 있습니다…');
      try {
        const view = await sessionStatus(ctx);
        guard(ctx);
        if (view.enabled !== true) { setPhase('DISABLED'); gate(GATE.DISABLED); return true; }
        demand(view.ownerSession !== null, 'OWNER_SESSION');
        if (view.ownerSession !== true) {
          setPhase('LOGIN_REQUIRED'); gate(GATE.LOGIN_REQUIRED);
          note('로그인 상태가 바뀌었습니다. 다시 로그인한 뒤 이 페이지로 돌아오세요.');
          return true;
        }
        // Another tab may have issued a credential after the initial readiness check.
        if (!replaceExisting && !view.autoIssueAllowed) {
          setPhase('READY'); gate(GATE.EXISTING);
          return true;
        }
        issued = await send(ctx, OWNER_SESSION_ISSUE, 'POST', view.csrf, replaceExisting);
        try { guard(ctx); } catch (error) { eraseToken(issued); throw error; }
        base(issued, ['credentialId', 'token', 'expiresAtEpochMs']);
        id(issued.credentialId);
        demand(typeof issued.token === 'string' && TOKEN_RE.test(issued.token), 'TOKEN_TYPE');
        epoch(issued.expiresAtEpochMs);
        const receivedAt = tick();
        const ttlMs = issued.tokenTtlSeconds * 1000;
        demand(issued.expiresAtEpochMs > receivedAt &&
          issued.expiresAtEpochMs >= receivedAt + ttlMs - SKEW_MS &&
          issued.expiresAtEpochMs <= receivedAt + ttlMs + SKEW_MS, 'EXPIRY');
        issuedMeta = { credentialId: issued.credentialId, expiresAtEpochMs: issued.expiresAtEpochMs };
        ui.token.textContent = issued.token;
        issued.token = '';
        ui.token.hidden = false;
        cancelExpiry = scheduleExpiry(deps, issued.expiresAtEpochMs, function () {
          issuedMeta = null; wipe();
          if (!disposed && !hidden) {
            setPhase('READY'); gate(GATE.READY);
            note('토큰이 만료돼 화면에서 지웠습니다. 필요하면 다시 발급할 수 있습니다.');
          }
        });
        ui.details.textContent = 'Even 앱 URL: https://abandonwareai.kro.kr/api/chat/sync\n' +
          '허용 범위: POST /api/chat/sync\n' +
          '만료: ' + kst(issued.expiresAtEpochMs) + '\n' +
          '토큰을 복사해 Even 앱의 인증 값 칸에 붙여 넣으세요.';
        setPhase('ISSUED');
        note('토큰이 발급됐습니다. 토큰 복사를 눌러 Even 앱에 붙여 넣으세요.');
        return true;
      } catch (error) { return fail(ctx, error, true); }
      finally { eraseToken(issued); if (current === ctx) current = null; }
    }
    function cancelTokenDisplay() { wipe(); issuedMeta = null; }
    async function copyFromClick(event) {
      if (!event || event.isTrusted !== true || !state().canCopy) return false;
      copying = true;
      onChange(state());
      try {
        await clipboard.writeText(ui.token.textContent);
        copying = false;
        note('토큰을 복사했습니다. Even 앱에 붙여 넣은 뒤 클립보드 기록을 직접 지워 주세요.');
        onChange(state());
        return true;
      } catch (error) {
        copying = false;
        note('복사하지 못했습니다. 화면의 토큰을 직접 선택해 복사해 주세요.');
        onChange(state());
        return false;
      }
    }
    function hide() {
      if (disposed) return;
      if (phase === 'ISSUED' || !ui.token.hidden) {
        cancelTokenDisplay();
        if (phase === 'ISSUED') { setPhase('READY'); gate(GATE.READY); }
        note('화면의 토큰 표시를 지웠습니다. 서버 폐기가 확인된 것은 아닙니다.');
      }
    }
    // Navigation/page-hide: abort in-flight work, clear the token, gate re-checks on return.
    function pageWipe() {
      cancel(); cancelTokenDisplay();
      if (!disposed) setPhase('UNCHECKED');
    }
    function onHidden() {
      hidden = true;
      cancel(); cancelTokenDisplay();
      if (!disposed) setPhase('HIDDEN');
    }
    function onVisible() {
      if (disposed) return;
      hidden = false;
      if (phase === 'HIDDEN') setPhase('UNCHECKED');
      else onChange(state());
    }
    function recheck() {
      onVisible();
      if (disposed || current !== null || autoRecheckBlocked) return false;
      if (['UNCHECKED', 'LOGIN_REQUIRED', 'READY', 'ERROR', 'DISABLED', 'UNSUPPORTED'].indexOf(phase) < 0) return false;
      return check();
    }
    function dispose() {
      if (disposed) return;
      disposed = true; hidden = true;
      cancel(); cancelTokenDisplay();
      setPhase('DISPOSED');
    }
    return Object.freeze({ check, issue, copyFromClick, hide, pageWipe, onHidden, onVisible, recheck, dispose, state });
  }
  function bindOwnerSession(host, elements, wiring) {
    const registrations = [];
    function listen(target, type, callback) {
      if (!target) return;
      target.addEventListener(type, callback);
      registrations.push([target, type, callback]);
    }
    function update(value) {
      if (elements.login) elements.login.hidden = !value.showLogin;
      if (elements.issue) { elements.issue.hidden = !value.showIssue; elements.issue.disabled = !value.canIssue; }
      if (elements.retry) { elements.retry.hidden = !value.canRetry; elements.retry.disabled = !value.canRetry; }
      if (elements.badge) {
        elements.badge.textContent = ['UNCHECKED', 'CHECKING'].indexOf(value.phase) >= 0 ? '상태 확인 중…' :
          value.phase === 'ERROR' ? '확인 실패(' + value.code + ')' :
          value.ownerSession === true ? '관리자 로그인됨 ✓' : '로그인 필요';
        elements.badge.setAttribute('data-phase', value.phase);
      }
      if (elements.copy) { elements.copy.hidden = !value.showTokenBar; elements.copy.disabled = !value.canCopy; }
      if (elements.hide) { elements.hide.hidden = !value.showTokenBar; elements.hide.disabled = !value.canHide; }
    }
    const workflow = createOwnerSessionWorkflow({
      actualOrigin: host.location.origin,
      fetchImpl: function (input, options) { return host.fetch(input, options); },
      AbortControllerImpl: host.AbortController,
      clipboard: host.navigator && host.navigator.clipboard,
      now: wiring.now, setTimeoutImpl: wiring.setTimeoutImpl, clearTimeoutImpl: wiring.clearTimeoutImpl,
      ui: elements, onChange: update
    });
    listen(elements.issue, 'click', function (event) {
      if (event.isTrusted === true) return workflow.issue();
    });
    listen(elements.retry, 'click', function (event) {
      if (event.isTrusted === true) return workflow.check();
    });
    listen(elements.copy, 'click', function (event) { return workflow.copyFromClick(event); });
    listen(elements.hide, 'click', function (event) {
      if (event.isTrusted === true) workflow.hide();
    });
    listen(host, 'pagehide', function () { workflow.pageWipe(); });
    listen(host, 'pageshow', function () {
      if (host.document.hidden) workflow.onHidden(); else workflow.recheck();
    });
    listen(host.document, 'visibilitychange', function () {
      if (host.document.hidden) workflow.onHidden(); else workflow.recheck();
    });
    if (host.document.hidden) workflow.onHidden();
    update(workflow.state());
    return Object.freeze({
      workflow,
      dispose: function () {
        for (const entry of registrations.splice(0)) entry[0].removeEventListener(entry[1], entry[2]);
        workflow.dispose();
      }
    });
  }
  // Optional, explicitly called binding. Importing this file mounts nothing.
  // elements must be dedicated owner-token controls, not existing prepare/auth nodes.
  function bindBrowser(host, elements, wiring) {
    const registrations = [];
    function listen(target, type, callback) {
      target.addEventListener(type, callback);
      registrations.push([target, type, callback]);
    }
    function update(value) {
      elements.start.disabled = !value.canStart;
      elements.copy.disabled = !value.canCopy;
      elements.revoke.disabled = !value.canRevoke;
    }
    const workflow = createWorkflow({
      actualOrigin: host.location.origin,
      fetchImpl: function (input, options) { return host.fetch(input, options); },
      AbortControllerImpl: host.AbortController,
      clipboard: host.navigator && host.navigator.clipboard,
      now: wiring.now, setTimeoutImpl: wiring.setTimeoutImpl, clearTimeoutImpl: wiring.clearTimeoutImpl,
      csrfHeaderName: wiring.csrfHeaderName,
      ui: elements, onChange: update
    });
    listen(elements.start, 'click', function (event) {
      if (event.isTrusted === true) return workflow.start();
    });
    listen(elements.copy, 'click', function (event) { return workflow.copyFromClick(event); });
    listen(elements.revoke, 'click', function (event) {
      if (event.isTrusted === true) return workflow.revoke();
    });
    if (elements.hide) listen(elements.hide, 'click', function (event) {
      if (event.isTrusted === true) workflow.hide();
    });
    listen(host, 'pagehide', function () { workflow.hide(); });
    listen(host, 'pageshow', function () {
      if (host.document.hidden) workflow.hide(); else workflow.show();
    });
    listen(host.document, 'visibilitychange', function () {
      if (host.document.hidden) workflow.hide(); else workflow.show();
    });
    if (host.document.hidden) workflow.hide();
    return Object.freeze({
      workflow,
      dispose: function () {
        for (const entry of registrations.splice(0)) entry[0].removeEventListener(entry[1], entry[2]);
        workflow.dispose();
      }
    });
  }
  return Object.freeze({ createWorkflow, bindBrowser, createOwnerSessionWorkflow, bindOwnerSession, statusFields });
});
