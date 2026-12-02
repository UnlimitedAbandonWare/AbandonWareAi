// g2-input-map.js — configs/g2/g2-input-map.yml (devin-g2c-input-261103g2c staged draft)의 JS 미러.
// YAML이 사람용 SSOT; 이 파일은 /g2/ 정적 심이 읽는 동일 내용 사본이다. apply 시 두 파일을 함께 갱신한다.
// Even Hub 템플 이벤트 코드 → G2 액션 매핑 (geometry SSOT: 576x288/eye, mono 4bpp).
(function (global, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { global.G2InputMap = factory(); }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var G2_INPUT_MAP = {
    version: 1,
    status: 'proposal',
    device: 'even_g2',
    canvas: { widthPx: 576, heightPx: 288 },
    perEye: true,
    colorDepthBits: 4,
    actions: ['SCROLL_UP', 'SCROLL_DOWN', 'SELECT', 'BACK', 'LONG_ACTION'],
    // temple_events: CLICK/SCROLL_TOP/SCROLL_BOTTOM/DOUBLE_CLICK/LONG_PRESS(+release).
    templeEvents: {
      0: 'SELECT',        // CLICK_EVENT (single_tap)
      1: 'SCROLL_UP',     // SCROLL_TOP_EVENT (swipe_up)
      2: 'SCROLL_DOWN',   // SCROLL_BOTTOM_EVENT (swipe_down)
      3: 'BACK',          // DOUBLE_CLICK_EVENT (double_tap)
      9: 'LONG_ACTION',   // LONG_PRESS_EVENT (hold, sysEvent)
      10: null            // LONG_PRESS_RELEASE_EVENT — 신호 전용, 액션 없음
    },
    sources: ['even_g2_touch', 'even_r1', 'hid_remote'],
    priorityG2: ['even_g2_touch', 'even_r1', 'hid_remote'],
    featureMap: {
      one_turn_text: 'temple-hold(9)->g2-mic-asr-ptt; release(10)->stop; fallback=phone-composer',
      hint: 'temple-swipe-up/down->page-prev/next; auto-advance keeps shared server cycle',
      focus_multi: 'tap(0)->pick-list; double-tap(3)->close; followups=g2-asr',
      voice_asr: 'audioControl(true)+g2-microphone 16kHz/16bit/mono; phone-mic fallback',
      settings: 'G2LensDisplayPrefs(576x288 mono range)+g2-device.settings.json',
      cue_cycle: 'shared-server-cycle; channel=g2 persisted prefs',
      resume: 'waitForEvenAppBridge->startup-container recreate; ble_reconnect_backoff reuse',
      caption: 'same-4-actions(pagePrev/pageNext/listPick/close); listEvent script list'
    },
    unmapped: [
      'on_device_text_entry->asr-or-phone-only',
      'camera_capture->n/a',
      'long_action_indicator->mono-status-container'
    ],
    diagnosticsShared: ['awx.inputDevices', 'awx.inputDiag'],
    diagnosticsG2: 'awx.g2.'
  };

  // 코드 → 액션. 미등록 코드와 release(10)는 null — 호출자는 신호로만 취급.
  function actionForEvent(code) {
    if (!Object.prototype.hasOwnProperty.call(G2_INPUT_MAP.templeEvents, code)) return null;
    return G2_INPUT_MAP.templeEvents[code];
  }

  return { G2_INPUT_MAP: G2_INPUT_MAP, actionForEvent: actionForEvent };
});