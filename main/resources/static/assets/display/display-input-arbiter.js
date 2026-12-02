/* display-input-arbiter.js — 입력 기기 중재 레이어 (Ray-Ban Display·G2·R1·손 밴드)
 * SSOT: configs/input-devices.yaml — DEFAULT_CONFIG는 그 미러(테스트가 동기를 강제한다).
 * UMD: 브라우저 window.AwInputArbiter / Node require 공용.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { root.AwInputArbiter = factory(); }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var LOG_PREFIX = '[AWX][input-fix]';
  var VALID_ACTIONS = ['SCROLL_UP', 'SCROLL_DOWN', 'SELECT', 'BACK', 'LONG_ACTION'];
  var KNOWN_DEVICES = ['even_r1', 'hid_remote', 'even_g2_touch', 'neural_band_hand'];
  // 진단 표시용 입력 출처 → 기기. rayban_display는 input:false(조작원 아님).
  var SOURCE_TO_DEVICE = {
    RING: 'even_r1',
    GLASSES_L: 'even_g2_touch',
    GLASSES_R: 'even_g2_touch',
    HAND: 'neural_band_hand',
    HID: 'hid_remote',
  };
  // Even Hub 공식 이벤트 값 (docs/wiki/even-r1-input-protocol.md).
  var HUB_EVENT_ACTION = { 0: 'SELECT', 1: 'SCROLL_UP', 2: 'SCROLL_DOWN', 3: 'BACK', 9: 'LONG_ACTION', 10: null };

  // configs/input-devices.yaml 미러. YAML을 바꾸면 여기도 함께 바꾼다(파리티 테스트).
  var DEFAULT_CONFIG = {
    version: 1,
    roles: {
      rayban_display: { role: 'view_and_capture', input: false, capture: true },
      neural_band_hand: { enabled: false, experimental_bridge_to_r1: false },
      even_r1: { enabled: false, hand: 'right', invert_swipe: 'auto' },
      even_g2_touch: { enabled: true },
      hid_remote: { enabled: true },
    },
    actions: VALID_ACTIONS.slice(),
    keymap: {
      SCROLL_UP: ['ArrowUp', 'PageUp', 'AudioVolumeUp'],
      SCROLL_DOWN: ['ArrowDown', 'PageDown', 'AudioVolumeDown'],
      SELECT: ['Enter', ' '],
      BACK: ['Escape', 'Backspace'],
    },
    r1_gestures: {
      swipe_up: 'SCROLL_UP', swipe_down: 'SCROLL_DOWN',
      single_tap: 'SELECT', double_tap: 'BACK', hold: 'LONG_ACTION',
    },
    hand_gestures: {
      swipe_up: 'SCROLL_UP', swipe_down: 'SCROLL_DOWN',
      single_tap: 'SELECT', double_tap: 'BACK', hold: 'LONG_ACTION',
    },
    timing_ms: { long_press: 600, dedupe_window: 150, r1_init_delay: 300, r1_after_fc: 200, ble_reconnect_backoff: [1000, 3000, 10000] },
    priority: ['even_r1', 'hid_remote', 'even_g2_touch', 'neural_band_hand'],
  };

  function deepCopy(v) { return JSON.parse(JSON.stringify(v)); }

  /* ── 최소 YAML 파서: 이 파일 문법(2단 맵·인라인/대시 리스트·스칼라)만 지원 ── */
  function yamlScalar(s) {
    if (s === 'true') return true;
    if (s === 'false') return false;
    if (/^-?\d+$/.test(s)) return parseInt(s, 10);
    if ((s[0] === '"' && s[s.length - 1] === '"') || (s[0] === "'" && s[s.length - 1] === "'")) {
      return s.slice(1, -1);
    }
    return s;
  }
  function stripComment(line) {
    var inS = false, inD = false;
    for (var i = 0; i < line.length; i++) {
      var c = line[i];
      if (c === "'" && !inD) inS = !inS;
      else if (c === '"' && !inS) inD = !inD;
      else if (c === '#' && !inS && !inD && (i === 0 || line[i - 1] === ' ' || line[i - 1] === '\t')) {
        return line.slice(0, i);
      }
    }
    return line;
  }
  function parseInputConfigYaml(text) {
    var root = {}, stack = [{ indent: -1, obj: root }];
    String(text).split(/\r?\n/).forEach(function (raw) {
      var line = stripComment(raw);
      if (!line.trim()) return;
      var indent = line.length - line.replace(/^[ ]+/, '').length;
      var body = line.trim();
      while (stack.length > 1 && indent <= stack[stack.length - 1].indent) stack.pop();
      var parent = stack[stack.length - 1].obj;
      if (body[0] === '-') { // 대시 리스트 항목
        var item = yamlScalar(body.slice(1).trim());
        if (Array.isArray(parent)) parent.push(item);
        return;
      }
      var m = body.match(/^([^:]+):(.*)$/);
      if (!m) return;
      var key = m[1].trim(), rest = m[2].trim();
      if (rest === '') { // 중첩 맵 시작 — 다음 줄이 '- '이면 리스트가 되므로 늦게 결정
        var child = {};
        parent[key] = child;
        stack.push({ indent: indent, obj: child, key: key, parent: parent });
        return;
      }
      if (rest[0] === '[') {
        parent[key] = rest.replace(/^\[|\]$/g, '').split(',').map(function (s) { return yamlScalar(s.trim()); }).filter(function (s) { return s !== ''; });
      } else {
        parent[key] = yamlScalar(rest);
      }
      // 대시 리스트 지원: 빈 맵 키의 부모를 배열로 교체할 수 있게 기록
      var top = stack[stack.length - 1];
      if (top.obj === parent[key] && top.parent) { /* noop */ }
    });
    // 빈 맵 키 다음 줄 '- ' 항목을 받으려면 사후 교정이 필요 — 간소화: 'sources' 스타일만 지원
    // (위 루프에서 '- ' 항목은 parent가 배열일 때만 들어가므로, 빈 맵을 배열로 재방문)
    fixDashLists(text, root);
    return root;
  }
  function fixDashLists(text, root) {
    // 'key:' 아래 들여쓴 '- v' 항목을 배열로 재구성(간단 1단계만 지원)
    var lines = String(text).split(/\r?\n/);
    var i, m, key, indent;
    for (i = 0; i < lines.length; i++) {
      var line = stripComment(lines[i]);
      m = line.match(/^([ ]*)([^:]+):[ ]*$/);
      if (!m) continue;
      key = m[2].trim(); indent = m[1].length;
      var items = [];
      var j = i + 1;
      for (; j < lines.length; j++) {
        var l2 = stripComment(lines[j]);
        if (!l2.trim()) continue;
        var ind2 = l2.length - l2.replace(/^[ ]+/, '').length;
        if (ind2 <= indent) break;
        var dm = l2.trim().match(/^-[ ]+(.*)$/);
        if (!dm) break;
        items.push(yamlScalar(dm[1].trim()));
      }
      if (items.length && root[key] && typeof root[key] === 'object' && !Array.isArray(root[key]) && !Object.keys(root[key]).length) {
        root[key] = items;
      }
      if (items.length && indent === 0 && root[key] === undefined) root[key] = items;
    }
    return root;
  }

  /* ── W3: 런타임 자동 교정 (원본 불변, 사본을 고침) ── */
  function validateAndFixConfig(raw, opts) {
    opts = opts || {};
    var log = typeof opts.log === 'function' ? opts.log : function (m) { if (typeof console !== 'undefined') console.warn(m); };
    var webBluetooth = opts.webBluetooth !== undefined ? opts.webBluetooth
      : (typeof navigator !== 'undefined' && !!navigator.bluetooth);
    var config = deepCopy(raw || DEFAULT_CONFIG);
    var byRule = {}; // 규칙당 경고 1줄
    function correct(rule, message) {
      if (!byRule[rule]) { byRule[rule] = []; log(LOG_PREFIX + ' ' + rule + ': ' + message); }
      byRule[rule].push(message);
    }
    var corrections = [];
    function rec(rule, message) { correct(rule, message); corrections.push({ rule: rule, message: message }); }

    config.roles = config.roles || {};
    KNOWN_DEVICES.forEach(function (d) { config.roles[d] = config.roles[d] || {}; });
    config.actions = Array.isArray(config.actions) && config.actions.length ? config.actions.slice() : VALID_ACTIONS.slice();
    var actionSet = {};
    config.actions.forEach(function (a) { actionSet[a] = true; });

    // (1) keymap: 같은 키가 두 동작에 — actions 선언 순서가 빠른 쪽만 유지
    config.keymap = config.keymap || {};
    var seen = {};
    config.actions.forEach(function (action) {
      var keys = config.keymap[action];
      if (!Array.isArray(keys)) return;
      config.keymap[action] = keys.filter(function (k) {
        if (seen[k]) { rec('keymap-conflict', 'key "' + k + '" kept on ' + seen[k] + ', removed from ' + action); return false; }
        seen[k] = action; return true;
      });
    });

    // (2) 제스처 테이블의 알 수 없는 동작/이름 제거
    ['r1_gestures', 'hand_gestures'].forEach(function (table) {
      config[table] = config[table] || {};
      Object.keys(config[table]).forEach(function (g) {
        if (!actionSet[config[table][g]]) { rec('unknown-action', table + '.' + g + ' -> ' + config[table][g] + ' dropped'); delete config[table][g]; }
      });
    });

    // (3) 꺼진 기기·알 수 없는 기기를 priority에서 제거 (주 입력 오지정 교정)
    config.priority = Array.isArray(config.priority) ? config.priority.slice() : KNOWN_DEVICES.slice();
    config.priority = config.priority.filter(function (d) {
      if (KNOWN_DEVICES.indexOf(d) < 0) { rec('priority-unknown', 'unknown device "' + d + '" removed from priority'); return false; }
      if (config.roles[d] && config.roles[d].enabled === false) { rec('priority-disabled', 'disabled device "' + d + '" removed from priority'); return false; }
      return true;
    });
    if (!config.priority.length) config.priority = ['hid_remote'];

    // (4) Official Hub input does not require the direct Web Bluetooth transport.
    if (config.roles.even_r1.enabled === true && !webBluetooth && opts.evenHubInput !== true) {
      config.roles.even_r1.enabled = false;
      rec('r1-no-webbluetooth', 'even_r1 enabled but Web Bluetooth unsupported -> runtime disabled');
    }

    // (5) R1 옵션·타이밍 안전값
    var r1 = config.roles.even_r1;
    if (r1.hand !== 'left' && r1.hand !== 'right') { r1.hand = 'right'; rec('invalid-r1-option', 'hand -> right'); }
    if (r1.invert_swipe !== 'auto' && r1.invert_swipe !== true && r1.invert_swipe !== false) { r1.invert_swipe = 'auto'; rec('invalid-r1-option', 'invert_swipe -> auto'); }
    config.timing_ms = config.timing_ms || {};
    if (!(config.timing_ms.dedupe_window > 0)) { config.timing_ms.dedupe_window = 150; rec('invalid-timing', 'dedupe_window -> 150'); }
    if (!(config.timing_ms.long_press > 0)) { config.timing_ms.long_press = 600; rec('invalid-timing', 'long_press -> 600'); }

    return { config: config, corrections: corrections };
  }

  /* ── W2: 중재기 ── */
  function createArbiter(rawConfig, opts) {
    opts = opts || {};
    var now = typeof opts.now === 'function' ? opts.now : function () { return Date.now(); };
    var onAction = typeof opts.onAction === 'function' ? opts.onAction : function () {};
    var fixed = validateAndFixConfig(rawConfig, opts);
    var config = fixed.config;

    // 역방향 keymap: 키 → 동작
    var keyToAction = {};
    Object.keys(config.keymap).forEach(function (action) {
      (config.keymap[action] || []).forEach(function (k) { keyToAction[k] = action; });
    });
    // invert_swipe 해석: auto = 왼손이면 반전
    var invert = config.roles.even_r1.invert_swipe === true ||
      (config.roles.even_r1.invert_swipe === 'auto' && config.roles.even_r1.hand === 'left');
    var INVERT_GESTURE = { swipe_up: 'swipe_down', swipe_down: 'swipe_up' };

    var last = null; // {action, device, source, ts}
    var stats = { sources: {}, suppressed: {}, lastLongAction: null };
    Object.keys(SOURCE_TO_DEVICE).forEach(function (s) { stats.sources[s] = { count: 0, lastAction: null, lastTs: null }; });
    ['dedupe', 'device-disabled', 'unknown-event', 'priority'].forEach(function (r) { stats.suppressed[r] = 0; });

    function enabled(source) {
      var dev = SOURCE_TO_DEVICE[source];
      if (!dev) return false;
      var role = config.roles[dev];
      return !!(role && role.enabled === true);
    }
    function priorityIndex(source) {
      var dev = SOURCE_TO_DEVICE[source];
      var i = config.priority.indexOf(dev);
      return i < 0 ? config.priority.length : i;
    }
    function resolveAction(ev) {
      var v = ev.value;
      if (ev.type === 'key') return Object.prototype.hasOwnProperty.call(keyToAction, v) ? keyToAction[v] : undefined;
      if (ev.type === 'hub') return (v in HUB_EVENT_ACTION) ? HUB_EVENT_ACTION[v] : undefined; // undefined = 알 수 없는 값, null = 비동작 신호(10)
      if (ev.type === 'gesture') {
        var table = ev.source === 'HAND' ? config.hand_gestures : config.r1_gestures;
        var g = v;
        if (ev.source === 'RING' && invert && INVERT_GESTURE[g]) g = INVERT_GESTURE[g];
        return (g in table) ? table[g] : undefined;
      }
      return undefined;
    }

    function ingest(ev) {
      var ts = typeof ev.ts === 'number' ? ev.ts : now();
      var source = String(ev.source || 'HID');
      if (!(source in SOURCE_TO_DEVICE)) { stats.suppressed['unknown-event']++; return { accepted: false, reason: 'unknown-event', source: source }; }
      if (!enabled(source)) { stats.suppressed['device-disabled']++; return { accepted: false, reason: 'device-disabled', source: source }; }
      var action = resolveAction(ev);
      if (action === undefined) { stats.suppressed['unknown-event']++; return { accepted: false, reason: 'unknown-event', source: source }; }
      if (action === null) { return { accepted: true, action: null, source: source, signal: true }; } // 10: LONG_PRESS_RELEASE — 동작 없는 신호
      var window_ = config.timing_ms.dedupe_window;
      if (last && ts - last.ts < window_ && last.source !== source) {
        if (last.action === action) { stats.suppressed.dedupe++; return { accepted: false, reason: 'dedupe', source: source, action: action }; }
        if (priorityIndex(source) > priorityIndex(last.source)) { stats.suppressed.priority++; return { accepted: false, reason: 'priority', source: source, action: action }; }
      }
      last = { action: action, device: SOURCE_TO_DEVICE[source], source: source, ts: ts };
      var st = stats.sources[source];
      st.count++; st.lastAction = action; st.lastTs = ts;
      var isLong = action === 'LONG_ACTION';
      if (isLong) stats.lastLongAction = { source: source, ts: ts, indicator: 'shown' };
      var info = { source: source, device: last.device, ts: ts, indicator: isLong ? 'required' : undefined };
      onAction(action, info);
      return { accepted: true, action: action, source: source, device: last.device, visibleIndicator: isLong };
    }

    function diagnostics() {
      var en = {};
      KNOWN_DEVICES.forEach(function (d) { en[d] = !!(config.roles[d] && config.roles[d].enabled === true); });
      return {
        enabled: en, sources: stats.sources, suppressed: stats.suppressed,
        corrections: fixed.corrections.map(function (c) { return c.rule; }),
        lastLongAction: stats.lastLongAction,
        config: { dedupe_window: config.timing_ms.dedupe_window, priority: config.priority.slice(), invertResolved: invert },
      };
    }

    return { ingest: ingest, diagnostics: diagnostics, config: config, corrections: fixed.corrections };
  }

  return {
    DEFAULT_CONFIG: DEFAULT_CONFIG,
    SOURCE_TO_DEVICE: SOURCE_TO_DEVICE,
    HUB_EVENT_ACTION: HUB_EVENT_ACTION,
    LOG_PREFIX: LOG_PREFIX,
    parseInputConfigYaml: parseInputConfigYaml,
    validateAndFixConfig: validateAndFixConfig,
    createArbiter: createArbiter,
  };
}));
