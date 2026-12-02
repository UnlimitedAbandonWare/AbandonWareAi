/* display-remote-r1.js — Even R1 링 입력 어댑터
 * 근거: docs/wiki/even-r1-input-protocol.md (공식 Even Hub = 경로 A, 직접 BLE = 경로 B·역분석 추정).
 * 안전: 연결은 사용자 제스처(버튼)로만, advStart/DFU/건강데이터 명령 금지.
 * 출력: arbiter.ingest({source:'RING'|'GLASSES_L'|'GLASSES_R', ...}) — 중재는 arbiter 몫.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { root.AwRemoteR1 = factory(); }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var SERVICE = 'bae80001-4f05-4503-8e65-3af1f7329d1f';
  var CHR_WRITE1 = 'bae80010-4f05-4503-8e65-3af1f7329d1f';
  var CHR_NOTIFY1 = 'bae80011-4f05-4503-8e65-3af1f7329d1f';
  var CHR_WRITE2 = 'bae80012-4f05-4503-8e65-3af1f7329d1f';
  var CHR_NOTIFY2 = 'bae80013-4f05-4503-8e65-3af1f7329d1f';
  var NAME_PREFIXES = ['EVEN R1', 'BCL60'];

  /* BLE 알림 바이트 → 제스처 이름 (역분석 추정, 모르면 null + rawHex를 진단에 남김) */
  function parseR1Notification(bytes) {
    var b = Array.isArray(bytes) ? bytes : Array.prototype.slice.call(new Uint8Array(bytes && bytes.buffer ? bytes.buffer : bytes || []));
    if (b.length > 3) { // 길이 >3: 내부 0xFF 표식부터 3바이트 재해석
      var i = b.indexOf(0xFF);
      if (i >= 0 && i + 2 < b.length) b = b.slice(i, i + 3);
    }
    var hex = b.map(function (x) { return ('0' + (x & 0xff).toString(16)).slice(-2); }).join(' ');
    if (b.length === 3 && b[0] === 0xFF) {
      var type = b[1], param = b[2];
      if (type === 0x03) return { gesture: 'hold', raw: hex };
      if (type === 0x04 && param === 0x01) return { gesture: 'single_tap', raw: hex };
      if (type === 0x04 && param === 0x02) return { gesture: 'double_tap', raw: hex };
      if (type === 0x05) return { gesture: param < 0x80 ? 'swipe_up' : 'swipe_down', raw: hex };
      return { gesture: null, raw: hex };
    }
    if (b.length === 2 && b[0] <= 100) return { gesture: null, battery: b[0], raw: hex };
    if (b.length === 1) return { gesture: null, state: b[0] === 0x01 ? 'ready' : (b[0] === 0x00 ? 'menu' : 'unknown'), raw: hex };
    return { gesture: null, raw: hex };
  }

  var hubBindings = new WeakMap();

  /* 경로 A: Even Hub SDK 브리지 — .ehpk WebView 안에서만 동작. 있으면 이벤트를 중계. */
  function attachEvenHub(bridge, arbiter, opts) {
    opts = opts || {};
    if (!bridge || typeof bridge.onEvenHubEvent !== 'function' || !arbiter || typeof arbiter.ingest !== 'function') return false;
    var bindings = hubBindings.get(bridge);
    if (!bindings) { bindings = new WeakMap(); hubBindings.set(bridge, bindings); }
    var binding = bindings.get(arbiter);
    if (binding) {
      if (binding.uncertain) return false;
      binding.opts = opts; binding.active = true;
      return true;
    }
    binding = { opts: opts, active: true, uncertain: false, unsubscribe: null };
    bindings.set(arbiter, binding);
    try { binding.unsubscribe = bridge.onEvenHubEvent(function (event) {
      if (!binding.active) return;
      var eventOpts = binding.opts;
      if (!event || typeof event !== 'object') return;
      var envelopes = [event.sysEvent, event.textEvent, event.listEvent].filter(function (v) {
        return v && typeof v === 'object' && !Array.isArray(v);
      });
      // Explicit gestures beat an omitted zero in a source-only system envelope.
      var envelope = envelopes.find(function (v) { return [1, 2, 3, 9, 10].indexOf(v.eventType) >= 0; })
        || envelopes.find(function (v) { return v.eventType === 0 || v.eventType === undefined; });
      if (!envelope) return; // Audio, lifecycle and menu callbacks are not clicks.
      var code = envelope.eventType === undefined ? 0 : envelope.eventType;
      var rawSource = envelope.eventSource !== undefined ? envelope.eventSource
        : event.sysEvent && event.sysEvent.eventSource;
      var sourceMap = eventOpts.eventSourceMap || {};
      // Source 1 is documented as the simulator's right temple. Other numeric
      // sources require the caller's verified SDK enum map; absence is ambiguous.
      var src = Object.prototype.hasOwnProperty.call(sourceMap, rawSource) ? sourceMap[rawSource]
        : rawSource === 1 ? 'GLASSES_R' : rawSource;
      if (['RING', 'GLASSES_L', 'GLASSES_R'].indexOf(src) < 0) {
        if (eventOpts.onEvent) eventOpts.onEvent({ accepted: false, reason: 'unknown-hub-source', source: 'UNKNOWN' }, event);
        return;
      }
      var r = arbiter.ingest({ source: src, type: 'hub', value: code });
      if (eventOpts.onEvent) eventOpts.onEvent(r, event);
    }); } catch (error) {
      binding.active = false; binding.uncertain = true;
      if (typeof opts.onStatus === 'function') opts.onStatus('hub-subscribe-failed');
      return false;
    }
    return true;
  }

  // Caller owns teardown. Foreground/menu events do not imply app teardown.
  function detachEvenHub(bridge, arbiter) {
    var bindings = bridge && hubBindings.get(bridge), binding = bindings && bindings.get(arbiter);
    if (!binding || !binding.active) return false;
    binding.active = false; // Fence a late callback before asking the host to remove it.
    if (typeof binding.unsubscribe !== 'function') {
      if (typeof binding.opts.onStatus === 'function') binding.opts.onStatus('hub-unsubscribe-unavailable');
      return false; // UNKNOWN host removal; a later attach reuses this fenced callback.
    }
    try {
      var unsubscribe = binding.unsubscribe, result = unsubscribe();
      if (result && typeof result.then === 'function') {
        binding.uncertain = true;
        Promise.resolve(result).catch(function () {});
        if (typeof binding.opts.onStatus === 'function') binding.opts.onStatus('hub-unsubscribe-unknown');
        return false;
      }
      bindings.delete(arbiter);
      return true;
    } catch (error) {
      binding.uncertain = true;
      if (typeof binding.opts.onStatus === 'function') binding.opts.onStatus('hub-unsubscribe-failed');
      return false;
    }
  }

  /* 경로 B: 직접 Web Bluetooth. 반드시 사용자 제스처 컨텍스트에서 호출. */
  function createDirectBle(arbiter, opts) {
    opts = opts || {};
    var timing = (arbiter.config && arbiter.config.timing_ms) || {};
    var initDelay = timing.r1_init_delay || 300;
    var afterFc = timing.r1_after_fc || 200;
    var device = null, server = null, stopped = false;
    function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
    function emit(ev) { return arbiter.ingest(ev); }

    async function connect() {
      var nav = opts.navigator || (typeof navigator !== 'undefined' ? navigator : null);
      if (!nav || !nav.bluetooth) throw new Error('web-bluetooth-unsupported');
      device = await nav.bluetooth.requestDevice({
        filters: NAME_PREFIXES.map(function (p) { return { namePrefix: p }; }),
        optionalServices: [SERVICE, 0x180F],
      });
      device.addEventListener('gattserverdisconnected', function () {
        if (opts.onStatus) opts.onStatus('disconnected');
      });
      server = await device.gatt.connect();
      var svc = await server.getPrimaryService(SERVICE);
      var notifyChars = [];
      for (var i = 0; i < [CHR_NOTIFY1, CHR_NOTIFY2].length; i++) {
        try { notifyChars.push(await svc.getCharacteristic([CHR_NOTIFY1, CHR_NOTIFY2][i])); } catch (e) { /* 없는 특성은 건너뜀 */ }
      }
      if (!notifyChars.length) throw new Error('r1-no-notify-characteristic');
      for (var j = 0; j < notifyChars.length; j++) {
        notifyChars[j].addEventListener('characteristicvaluechanged', function (ev) {
          var parsed = parseR1Notification(ev.target.value);
          if (parsed.gesture) {
            var r = emit({ source: 'RING', type: 'gesture', value: parsed.gesture });
            if (opts.onEvent) opts.onEvent(r, parsed);
          } else if (opts.onRaw) {
            opts.onRaw(parsed); // 배터리/준비/미확인 바이트 → 진단 표시용
          }
        });
        await notifyChars[j].startNotifications();
      }
      // MentraOS 초기화 순서(역분석 추정): 0xFC(writeWithoutResponse) → 200ms → 0x11
      var w1 = await svc.getCharacteristic(CHR_WRITE1).catch(function () { return null; });
      var w2 = await svc.getCharacteristic(CHR_WRITE2).catch(function () { return null; });
      await sleep(initDelay);
      var fc = new Uint8Array([0xFC]);
      if (w1 && w1.writeValueWithoutResponse) await w1.writeValueWithoutResponse(fc);
      if (w2 && w2.writeValueWithoutResponse) await w2.writeValueWithoutResponse(fc);
      await sleep(afterFc);
      var ready = new Uint8Array([0x11]);
      if (w1 && w1.writeValueWithoutResponse) await w1.writeValueWithoutResponse(ready);
      if (opts.onStatus) opts.onStatus('connected');
      return device;
    }

    function disconnect() {
      stopped = true;
      try { if (server && server.connected) server.disconnect(); } catch (e) { /* 해제 실패 무시 */ }
    }

    return {
      connect: connect,
      disconnect: disconnect,
      isConnected: function () { return !!(server && server.connected && !stopped); },
      getDeviceName: function () { return device && device.name; },
    };
  }

  return {
    SERVICE: SERVICE,
    NAME_PREFIXES: NAME_PREFIXES,
    parseR1Notification: parseR1Notification,
    attachEvenHub: attachEvenHub,
    detachEvenHub: detachEvenHub,
    createDirectBle: createDirectBle,
  };
}));
