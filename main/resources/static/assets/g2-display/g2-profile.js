'use strict';
// g2-profile.js — Even Realities G2 장치 프로파일 선택 계약.
// fix576 SSOT: 캔버스 576x288 px PER EYE(구 1차 웨이브 지시값 superseded — 벤더 근거 없음),
// mono-green-16(4bpp, 0..15). Meta(600x600 컬러)와 상수를 공유하지 않는다.
(function (global, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { global.G2Profile = factory(); }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {

  var G2_PROFILE = {
    device: 'even-g2',
    // panel 키 폐기 — 별도 물리 패널 수치는 벤더 인용 부재. per-eye SDK canvas(container)만 SSOT.
    container: { widthPx: 576, heightPx: 288, perEye: true }, // Even Hub SDK 눈당 텍스트 캔버스
    colorModel: 'mono-green-16',
    colorLevels: 16,
    sessionNamespace: 'g2',
    eyes: ['left', 'right'],
    perEyeCoordinateSpace: true,
    binocularContent: 'identical'
  };

  // 알 수 없는 이름은 폐쇄 실패(undefined) — G2 외 프로파일은 여기서 만들지 않는다.
  function selectProfile(name) {
    return name === 'g2' ? G2_PROFILE : undefined;
  }

  return { G2_PROFILE: G2_PROFILE, profile: G2_PROFILE, selectProfile: selectProfile };
});
