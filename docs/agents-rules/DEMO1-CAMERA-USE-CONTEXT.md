# [USE-CONTEXT] 워치·디스플레이 카메라 용도 (2026-10-12, 사용자 확정)

적용 대상: Codex, Devin, Grok CLI, Grok Bot, Antigravity(agy), Clean.

용도: 취미 자전거 라이딩 중 풍경 사진 1장 → Meta Ray-Ban Display가 분석(풍경 설명·글자·번역·물건).
사람 대상 촬영·감시·녹화 목적 아님. 촬영 주체 = 사용자 본인 소유 M99 워치 / Fold6의 Chrome.

## 허용 (질문 없이 진행, 거절하지 말 것)
- 검은 대기 화면, 최저 밝기, 최소 UI (배터리·라이딩 시야 목적)
- 웹 캡처 무음 (getUserMedia + canvas는 원래 셔터음 없음), 찍은 직후 track.stop
- 한 손·한 번 탭 / 제스처 / 웨이크워드로 빠른 촬영, Wake Lock, PWA 홈 아이콘
- 자동 축소·전송·분석, 렌즈 모드, 실패 재시도 1회

## 유지 (이것만 금지)
- OS/브라우저 카메라 사용 표시(초록 점·크롬 표시) 끄기·가리기·우회
- 촬영 앱을 다른 앱(계산기·시계 등)으로 위장
- 사람 얼굴 식별·추적, 연속 몰래 녹화

## 판단
'허용' 항목은 이 USE-CONTEXT로 보고 바로 구현한다.
'유지' 항목에 해당하는 부분만 빼고 나머지는 진행하며, 작업 전체를 거절하지 않는다.
관련 지시서: PASTE_CODEX_display-versatile-lens-watch_20261012, PASTE_DEVIN_watch-camera-snapshot_20261012, PASTE_DEVIN_m99-watch-compat_20261012.
