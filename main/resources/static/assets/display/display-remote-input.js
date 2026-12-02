/* display-remote-input.js — 공통 입력 계층
 * 모든 입력원(키보드/HID 리모컨·G2 템플·R1 링·손 제스처)을 AwInputArbiter 하나로 모은다.
 * SSOT: configs/input-devices.yaml → 미러는 display-input-arbiter.js DEFAULT_CONFIG.
 * 런타임 오버라이드: ?r1=1 / ?hand=1 / localStorage['awx.inputDevices'] (JSON 오버레이).
 * 손 제스처는 기본 OFF — 설정에서 명시적으로 켤 때만 수신.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory(require('./display-input-arbiter.js'));
  } else {
    root.AwRemoteInput = factory(root.AwInputArbiter);
  }
}(typeof self !== 'undefined' ? self : this, function (Arbiter) {
  'use strict';

  var STORAGE_KEY = 'awx.inputDevices';
  var INDICATOR_ID = 'awx-long-action-indicator';
  var INDICATOR_MS = 1600;

  function deepMerge(base, over) {
    if (!over || typeof over !== 'object') return base;
    Object.keys(over).forEach(function (k) {
      if (over[k] && typeof over[k] === 'object' && !Array.isArray(over[k]) &&
          base[k] && typeof base[k] === 'object' && !Array.isArray(base[k])) {
        deepMerge(base[k], over[k]);
      } else { base[k] = over[k]; }
    });
    return base;
  }

  /* runtime overrides: 쿼리 파라미터 → localStorage 순으로 얕게 병합 */
  function loadConfig(env) {
    env = env || {};
    var cfg = JSON.parse(JSON.stringify(Arbiter.DEFAULT_CONFIG));
    var search = (env.location && env.location.search) || '';
    var params = {};
    search.replace(/^[?]/, '').split('&').forEach(function (p) {
      var kv = p.split('='); if (kv[0]) params[kv[0]] = kv[1] || '1';
    });
    var storage = env.storage || (typeof localStorage !== 'undefined' ? localStorage : null);
    if (storage) {
      try {
        var raw = storage.getItem(STORAGE_KEY);
        if (raw) cfg = deepMerge(cfg, JSON.parse(raw));
      } catch (e) { /* 파싱 실패는 기본값 유지 */ }
    }
    if (params.r1 === '1') cfg.roles.even_r1.enabled = true;
    if (params.r1 === '0') cfg.roles.even_r1.enabled = false;
    if (params.hand === '1') cfg.roles.neural_band_hand.enabled = true;
    if (params.hand === '0') cfg.roles.neural_band_hand.enabled = false;
    if (params.invert === '1') cfg.roles.even_r1.invert_swipe = true;
    if (params.invert === '0') cfg.roles.even_r1.invert_swipe = false;
    return cfg;
  }

  /* LONG_ACTION 화면 표시 — 몰래 촬영 금지 규칙상 항상 눈에 보이는 배너 */
  function ensureLongActionIndicator(doc) {
    if (!doc || !doc.createElement) return null;
    var el = doc.getElementById ? doc.getElementById(INDICATOR_ID) : null;
    if (el) return el;
    el = doc.createElement('div');
    el.id = INDICATOR_ID;
    el.setAttribute('role', 'status');
    el.style.cssText = 'position:fixed;top:12px;left:50%;transform:translateX(-50%);' +
      'padding:8px 14px;border-radius:8px;background:#b00020;color:#fff;' +
      'font:600 14px/1.2 sans-serif;z-index:9999;display:none;';
    el.textContent = 'LONG ACTION';
    (doc.body || doc.documentElement).appendChild(el);
    return el;
  }
  var hideTimer = null;
  function showLongActionIndicator(doc, source) {
    var el = ensureLongActionIndicator(doc);
    if (!el) return;
    el.textContent = 'LONG ACTION' + (source ? ' · ' + source : '');
    el.style.display = 'block';
    var win = doc.defaultView || (typeof window !== 'undefined' ? window : null);
    var setT = win ? win.setTimeout : setTimeout, clrT = win ? win.clearTimeout : clearTimeout;
    if (hideTimer) clrT(hideTimer);
    hideTimer = setT(function () { el.style.display = 'none'; }, INDICATOR_MS);
  }

  /* 키보드 어댑터: keydown → arbiter.ingest({source:'HID'}) */
  function installKeyboard(target, arbiter, hooks) {
    hooks = hooks || {};
    if (!target || !target.addEventListener) return function () {};
    var handler = function (e) {
      if (hooks.shouldSkip && hooks.shouldSkip(e)) return; // 입력 필드 등
      var r = arbiter.ingest({ source: 'HID', type: 'key', value: e.key });
      if (r.accepted && r.action) {
        if (r.visibleIndicator && hooks.document) showLongActionIndicator(hooks.document, r.source);
        if (hooks.onAction) hooks.onAction(r.action, r, e);
      } else if (hooks.onRejected) {
        hooks.onRejected(r, e);
      }
    };
    target.addEventListener('keydown', handler);
    return function () { target.removeEventListener('keydown', handler); };
  }

  /* 진단 표시: 마지막 입력 출처 칩 + localStorage 스냅샷(같은 origin의 diagnostics 페이지가 읽음) */
  var CHIP_ID = 'awx-input-source';
  var DIAG_KEY = 'awx.inputDiag';
  function renderSourceChip(doc, source, action) {
    if (!doc || !doc.createElement) return;
    var el = doc.getElementById ? doc.getElementById(CHIP_ID) : null;
    if (!el) {
      el = doc.createElement('div');
      el.id = CHIP_ID;
      el.setAttribute('role', 'status');
      el.style.cssText = 'position:fixed;bottom:8px;left:8px;padding:3px 8px;border-radius:6px;' +
        'background:rgba(0,0,0,.55);color:#9fd;font:11px/1.4 monospace;z-index:9998;';
      (doc.body || doc.documentElement).appendChild(el);
    }
    el.hidden = false;
    el.textContent = 'IN ' + source + (action ? ' · ' + action : '');
  }
  function persistDiag(storage, diag, last) {
    if (!storage) return;
    try {
      storage.setItem(DIAG_KEY, JSON.stringify({
        last: last, enabled: diag.enabled, suppressed: diag.suppressed,
        corrections: diag.corrections, sources: Object.keys(diag.sources)
          .filter(function (s) { return diag.sources[s].count > 0; }),
        at: new Date().toISOString(),
      }));
    } catch (e) { /* quota 등 무시 */ }
  }

  /* 페이지 진입점: config 로드 → arbiter 생성 → 키보드 설치. 어댑터(R1·손)는 외부에서 연결. */
  function init(env) {
    env = env || {};
    var doc = env.document || (typeof document !== 'undefined' ? document : null);
    var storage = env.storage || (typeof localStorage !== 'undefined' ? localStorage : null);
    // Input diagnostics remain available on the dedicated developer page.
    // The ordinary Fold/Lens surface shows a chip only for an explicit debug mount.
    var sourceChip = doc && doc.getElementById ? doc.getElementById(CHIP_ID) : null;
    if (sourceChip && env.showSourceChip !== true) sourceChip.hidden = true;
    var cfg = loadConfig(env);
    var arbiter = Arbiter.createArbiter(cfg, {
      log: env.log, webBluetooth: env.webBluetooth,
      onAction: function (action, info) {
        if (info.indicator === 'required') showLongActionIndicator(doc, info.source);
        if (env.onAction) env.onAction(action, info);
      },
    });
    var ingest = function (ev) {
      var r = arbiter.ingest(ev);
      if (r.accepted && r.action) {
        if (env.showSourceChip === true) renderSourceChip(doc, r.source, r.action);
        persistDiag(storage, arbiter.diagnostics(), { source: r.source, action: r.action, ts: Date.now() });
      }
      return r;
    };
    var uninstall = env.keyboard === false ? function () {}
      : installKeyboard(env.keyboardTarget || (doc && doc.defaultView) || (typeof window !== 'undefined' ? window : null), arbiter,
          { document: doc, onAction: env.onKeyAction, onRejected: env.onRejected, shouldSkip: env.shouldSkip });
    var handle = {
      arbiter: arbiter,
      config: arbiter.config,
      corrections: arbiter.corrections,
      ingest: ingest,
      diagnostics: function () { return arbiter.diagnostics(); },
      showLongActionIndicator: function (src) { showLongActionIndicator(doc, src); },
      destroy: function () { uninstall(); },
    };
    if (typeof window !== 'undefined') window.AW_INPUT = handle;
    return handle;
  }

  return {
    init: init,
    loadConfig: loadConfig,
    installKeyboard: installKeyboard,
    ensureLongActionIndicator: ensureLongActionIndicator,
    showLongActionIndicator: showLongActionIndicator,
    STORAGE_KEY: STORAGE_KEY,
    DIAG_KEY: DIAG_KEY,
    INDICATOR_ID: INDICATOR_ID,
    renderSourceChip: renderSourceChip,
    persistDiag: persistDiag,
  };
}));
