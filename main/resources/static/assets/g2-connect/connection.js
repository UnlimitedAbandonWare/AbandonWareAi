(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.G2Connect = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  var SERVICE_ORIGIN = 'https://abandonwareai.kro.kr';
  var PUBLIC_URL = SERVICE_ORIGIN + '/assets/g2-hub/index.html?hangul=bitmap#source=g2';
  function createPublicLaunchUrl() { return PUBLIC_URL; }
  function snapshot(phase, busy) {
    return Object.freeze({ phase: phase, busy: busy === true, answerStatus: 'NOT_CHECKED', deviceStatus: 'NOT_VERIFIED' });
  }
  function classifyAuthResponse(status, body, contentType) {
    if (status === 401) return snapshot('LOGIN_REQUIRED');
    if (status === 403) return snapshot('PERMISSION_REQUIRED');
    if (status === 429) return snapshot('RATE_LIMITED');
    if (status !== 200 || !/^application\/json(?:\s*;|\s*$)/i.test(String(contentType || '')) ||
        !body || typeof body !== 'object' || Array.isArray(body) ||
        body.schemaVersion !== 'awx.g2.auth-url.v1' || typeof body.phase !== 'string') return snapshot('CHECK_FAILED');
    if (body.phase === 'UNAVAILABLE') return snapshot('CONNECTION_UNAVAILABLE');
    if (body.phase === 'NO_OPERATION') return snapshot('CONNECTION_REQUIRED');
    return snapshot('STATUS_READ');
  }
  function createAuthChecker(options) {
    options = options || {};
    var current = snapshot('UNCHECKED'), closed = false, pending = null, controller = null, epoch = 0;
    var deadlineTimer = null, finishPending = null;
    var setTimer = options.setTimer || setTimeout, clearTimer = options.clearTimer || clearTimeout;
    var onChange = typeof options.onChange === 'function' ? options.onChange : function () {};
    function state() { return snapshot(current.phase, current.busy); }
    function publish(next) {
      current = next;
      try { onChange(state()); } catch (_) { /* UI observers do not own the request lifecycle. */ }
      return state();
    }
    function check() {
      if (closed) return Promise.resolve(state());
      if (pending) return pending;
      if (options.actualOrigin !== SERVICE_ORIGIN) return Promise.resolve(publish(snapshot('LOCAL_PREVIEW')));
      var Abort = options.AbortController;
      if (typeof options.fetchImpl !== 'function' || typeof Abort !== 'function') return Promise.resolve(publish(snapshot('CHECK_FAILED')));
      var stamp = ++epoch;
      controller = new Abort();
      publish(snapshot(current.phase, true));
      if (closed || stamp !== epoch) return Promise.resolve(state());
      var request, expired = false, requestController = controller;
      try {
        request = options.fetchImpl('/api/display/g2/auth', {
          method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
          headers: { Accept: 'application/json' }, signal: controller.signal
        });
      } catch (_) { request = Promise.reject(new Error('CHECK_FAILED')); }
      var boundary = new Promise(function (resolve) { finishPending = resolve; });
      var deadline = deadlineTimer = setTimer(function () {
        expired = true; requestController.abort();
        finishPending(publish(snapshot('CHECK_FAILED')));
      }, 10000);
      var work = Promise.resolve(request).then(async function (response) {
        if (expired || closed || stamp !== epoch) return state();
        var status = response && response.status;
        var type = response && response.headers && typeof response.headers.get === 'function' ? response.headers.get('Content-Type') : '';
        var body = null;
        if (status === 200 && /^application\/json(?:\s*;|\s*$)/i.test(String(type || '')) && typeof response.json === 'function') body = await response.json();
        if (expired || closed || stamp !== epoch) return state();
        return publish(classifyAuthResponse(status, body, type));
      });
      pending = Promise.race([work, boundary]).catch(function () {
        return expired || closed || stamp !== epoch ? state() : publish(snapshot('CHECK_FAILED'));
      }).finally(function () {
        clearTimer(deadline);
        if (stamp === epoch) { pending = null; controller = null; deadlineTimer = null; finishPending = null; }
      });
      return pending;
    }
    function dispose() {
      if (closed) return;
      closed = true; epoch++;
      if (controller) controller.abort();
      clearTimer(deadlineTimer); deadlineTimer = null;
      controller = null; pending = null;
      publish(snapshot('DISPOSED'));
      if (finishPending) { finishPending(state()); finishPending = null; }
    }
    return Object.freeze({ check: check, state: state, dispose: dispose });
  }
  function renderPublicQr(canvas, encoder, options) {
    var url = createPublicLaunchUrl();
    try {
      if (!canvas || !encoder || typeof encoder.encode !== 'function') throw new Error('QR_UNAVAILABLE');
      var qr = encoder.encode(url, 'M');
      var scale = options && Number.isFinite(options.scale) ? Math.max(1, Math.min(16, Math.floor(options.scale))) : 6;
      if (!Number.isSafeInteger(qr.size) || qr.size < 21 || !qr.modules || qr.modules.length !== qr.size * qr.size) throw new Error('QR_INVALID');
      var quiet = 4, side = (qr.size + quiet * 2) * scale;
      canvas.width = side; canvas.height = side;
      var ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('CANVAS_UNAVAILABLE');
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, side, side);
      ctx.fillStyle = '#000';
      for (var y = 0; y < qr.size; y++) for (var x = 0; x < qr.size; x++) {
        if (qr.modules[y * qr.size + x]) ctx.fillRect((x + quiet) * scale, (y + quiet) * scale, scale, scale);
      }
      return Object.freeze({ ok: true, url: url, size: qr.size, scale: scale, quiet: quiet, ecc: 'M' });
    } catch (_) {
      if (canvas) { canvas.width = 0; canvas.height = 0; }
      return Object.freeze({ ok: false, url: url, size: 0 });
    }
  }
  return Object.freeze({ createPublicLaunchUrl: createPublicLaunchUrl, classifyAuthResponse: classifyAuthResponse,
    createAuthChecker: createAuthChecker, renderPublicQr: renderPublicQr });
});
