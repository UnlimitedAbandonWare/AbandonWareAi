# Meta Display receiver.js 동기 계약 가이드 — 실시간 텍스트 전달 · URL 0개 보증
(2026-11-18 기준 `main/resources/static/assets/display/meta/receiver.js` 실측 정합 문서.
하드웨어 SSOT는 `docs/kb/2026-11-13-meta-rayban-display-spec-ssot.md`, 머신 리더블 계약은
`data/agent-handoff/meta-receiver-spec.json`을 따른다.
2차 독립 검증: `devin-7x-d2-meta-display-receiver-20261118-1034` — 전 앵커 재대조 일치.
3차 재확인: `devin-7x-d2-meta-display-receiver-20261118-1033` — 앵커·yml·보조 파일 대조 일치,
메타 경로 계약 테스트 62/62 pass; display/receiver.js Enter 페이징 선행 FAIL 1건 발견·기록.)

---

## 1. 대상과 범위

- **표면**: Meta Ray-Ban Display(MRBD) 우안 단안 600×600 LCOS HUD.
  `meta/index.html:5` viewport 고정, `:13` body 600×600/overflow:hidden/검정 배경.
- **경로**: 안경 브라우저 → `POST /api/assist/display/lens/text`(수신),
  `POST /api/assist/display/lens/gesture`(선택 전달). 릴레이 경로
  `/api/assist/display/relay/{poll,ack,diagnostics}`는 별개 표면(Fold6/테스트 카드)용.
- **본 문서의 한계**: receiver.js/index.html **읽기 전용 분석 산출물** — 소스 미변경.
  계약 수치 변경은 반드시 소스+계약 테스트(`scripts/meta_display_webapp_contract_tests.cjs`)와 함께.

## 2. 텍스트 버퍼링 지연 제로 원칙

렌즈는 "수신 즉시 렌더"가 계약이다. 클라이언트 측 지연 요소는 전송 계층 재시도뿐이며,
표현 계층(타이핑 효과·디바운스·부분 렌더 대기)에는 인위적 지연이 없다.

| 계층 | 동작 | 근거 |
|---|---|---|
| 수신 | POST 폴링 1회, 응답 도착 즉시 `apply()` → `notify()` → `paint()` 동기 체인 | receiver.js:216-234, 518-549 |
| 요청 타임아웃 | 4s (fetch AbortController / XHR timeout) | receiver.js:153,159 |
| 재시도 | 1s → 지수 백오프 상한 30s; 429/503은 서버 `Retry-After` 우선 | receiver.js:114-136,243 |
| 동시성 | `inflight` 가드로 in-flight 요청 최대 1개; pause()는 요청 abort | receiver.js:210-216,247 |
| 가시성 | `document.hidden` 시 폴링·페이지 타이머 정지, 복귀 시 재개 — 백그라운드 폴링 없음 | receiver.js:682 |
| TTL | 서버 `sentAt`/`expiresAt` 기준 — 클라이언트 표시 시간이 서버 마감을 늘리지 않음 | receiver.js:168-193 |

**금지 패턴**: 수신 텍스트를 로컬 큐에 쌓아 "자연스럽게" 흘려보내는 버퍼,
글자 단위 타이핑 지연, N ms 디바운스 후 렌더 — 모두 계약 위반.

## 3. 600×600 줄 예산 (Line Budget)

- **측정 상수**: `LENS_LINE_BUDGET=13`, `MIN_CAPTION_LINES=3` (receiver.js:267).
  스테이지 실측 높이 582px, 상태행 21px, 패딩 28px, gap 10px, line-height 1.25.
- **기본값/클램프**(receiver.js:11-25, `normDisplay`):
  - 폰트: transcript/hint 26px (20–36), 줄 수: transcript 4 (3–8), hint 페이지 11 (4–13)
  - TTL: 20s (1–100s), 자동 페이지 5s (0 또는 1–100s), 힌트 목표 1000자 (240–1100)
- **문자 상한**: 힌트 1180자, 페이지 계약 128쪽×120자(≤15360자), 전사 1400자,
  릴레이 캡션 2048자(롤링 16385자). 초과 응답은 `contract` 오류로 버림.
- **픽셀 우선**: 줄 수 예산만으로는 큰 폰트에서 큐 영역 침범 →
  `captionLineBudget`이 측정 힌트 높이를 뺀 픽셀 잔여를 전사에 배정(최소 3줄).
- **분할**: `splitHintPages`가 실측 밴드에서 이진 분할 + 공백 경계 우선 —
  본문 잘림·유실 없이 페이지화, 읽던 위치는 리플로 시 문자 오프셋(`hintAnchor`)으로 유지.

## 4. URL 0개 원칙 보증

렌즈에는 터치/커서가 없고 긴 URL은 600×600 가독성을 파괴한다. 보증은 3중이다.

1. **서버 생성 계층**: `conversate.focus.lens-answer-chars=280` 예산 +
   `lens-source-suffix`로 출처는 사이트명/제목만(`application-meta-display.yml:159-160`).
2. **클라이언트 표시 계층**: `formatCue`(receiver.js:364-434)가 표시 직전
   `https?://`·`www.` 완전 검증 로케이터만 제거. 코드펜스·인라인 코드는 literal 유지.
   링크뿐인 본문·구두점 잔해는 `"표시할 답변 본문이 없습니다."`로 대체.
   진단 채널(Plan/Mode/Aux/Guard/WebFailSoft)·무형식 검색 봉투 라인은 미표시.
3. **계약 상한**: 힌트/전사 문자 상한 초과 응답은 렌더 전 버림 — 우회 삽입 불가.

**검증 방법**: `node tools\lens_visual_check\lens_visual_check.cjs` 600×600 PNG에서
URL 문자열 부재를 육안 확인, `results.json` 줄 수 예산 점검.

## 5. TTS/음성 경로 Fail-Soft 계약

안경 텍스트 경로는 음성 경로 성공 여부와 무관하게 동작해야 한다(텍스트가 바닥선).

- **autoVoiceTrigger 모드**(서버 부여): `display.autoVoiceTrigger.modeEnabled` 시
  자동 페이지 정지, 힌트는 `fitAtomicHint` 원자 카드 1장(문장 단위 수용,
  초과 시 "힌트가 너무 길어요."). grant `state!=='ACTIVE'`·리스 만료
  (`activationValidUntil`/`hintDisplayValidUntil`, 최대 5s 타이머)·`hintsEnabled=false`
  → 힌트 즉시 철수 + 퇴역 키 등록(부활 금지).
- **오류 격리**: `audio-unavailable`/`audio-not-ready`/`audio_transport_failed` 등
  음성 오류는 음성 세션만 종료 — 텍스트 폴링 루프와 현재 표시 콘텐츠에 무접촉
  (display-conversate.js:273-299, display-voice.js).
- **표시 계층**: 계약 위반 응답은 렌더하지 않고 `표시 형식 오류 — 재시도 중…`,
  생성 대기는 `답변 생성 중…` 상태행으로만 표현.
- **종료 링크**: 403/404는 종료(DISCONNECTED)로 전사·힌트·포커스 즉시 삭제 후
  `reconnect_from_phone` 안내만 — 재연결 전용, 무한 재시도 없음.

## 6. 운영 체크리스트 (변경 시)

1. receiver.js/index.html/CSS/줄 예산 변경 → `lens_visual_check.cjs` PNG+results.json 필수
   (없으면 최대 PARTIAL — `DEMO1-LENS-VISUAL-VERIFY`).
2. 동일 파일군 MRBD UI 변경 → `mrbd_visual_gate.py` 전·후 게이트.
3. 계약 수치(상수·클램프·엔드포인트) 변경 시 `meta-receiver-spec.json` 본 문서 동기.
4. chat.js는 영구 동결 — 이 경로와 무관하며 어떤 경우도 미수정.

## 7. 미실행 항목 (NOT_RUN)

- 소스 미변경이므로 LENS_VISUAL_CHECK / MRBD_VISUAL_GATE / Gradle 빌드: NOT_RUN
  (사유: 읽기 전용 계약 문서 작업, UI 파일 변경 없음).
- 18180 라이브 렌즈 엔드포인트 실측: NOT_RUN (브리프 범위 = 소스 계약 점검 및 명문화).
- 부수 발견(선행 결함, 본 문서 범위 외): `node scripts\display_receiver_rag_contract_tests.cjs`
  1건 FAIL — `display/receiver.js:29`가 Enter 키 소스 페이징을 처리하지 않아
  테스트의 `'[2] Return policy'` 기대와 불일치(메타 렌즈 경로와 무관, 소스 미변경 상태 재현).
