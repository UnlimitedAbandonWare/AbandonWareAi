---
name: agy-display-verify
description: >-
  Use when Grok Bot starts the Meta Display Spring server or verifies
  sync/Simulator evidence — real lens geometry (600x600 gate), E3 live
  /api/chat/sync + session continuity, E4 official Simulator, G2/Even
  display answers with 0 URLs and core-points-only text.
  Port of .agents/skills/demo1-meta-display-verification · 디스플레이 검증
---

# Display 실제 동작 검증 (Grok 포트)

E3의 실제 Spring 연결·세션과 E4의 공식 Simulator 관측을 맡는다. E1/E2 구현 검사를 별도 리뷰로 반복하지 않는다. 어떤 단계가 실제로 입증됐는지 결과를 나눠 기록한다.

## 검사 모드

최신 사용자·위임 범위에서 `synthetic-ui` / `local-live` / `official-simulator` 중 요청된 모드를 먼저 기록하고, 허용된 모드의 기존 검사만 실행한다. 문서·스킬 제작만 요청됐으면 브라우저/API 실행은 NOT_RUN이다.

- `synthetic-ui`: 허용된 합성 UI/fixture 검사만. 실제 모델/API 생성 0회·안경 전송 0회, provider observed는 `NOT_APPLICABLE`.
- `local-live`: 실제 서비스 검증이 요청된 경우에만 아래 E3 수행.
- `official-simulator`: 실제 공식 확장 사용이 요청된 경우에만 E4 수행. 확장 부재는 E4만 `simulator-unavailable`.

기존 `targetHashes/checks` 근거에 검사 모드·명시된 `revision`·실제 시험 묶음·HTTP 제공 자산별 SHA-256 대응을 남긴다. 변경 파일+필수 공통 의존 자산 전체가 동일 revision·동일 바이트여야 한다. HTTP를 실제 관측하지 않았으면 제공 바이트는 NOT_RUN이며 로컬 파일 해시로 채우지 않는다. 후보 UI/HTTP 검증, `sourceApplied`, 실제 local sync, 공식 Simulator, 실기기 결과는 각각 기록하고 후보/HTTP PASS로 이후 단계를 승격하지 않는다.

## 서버 시작과 자동 준비

사용자가 Display 서버를 켜거나 필요한 서비스를 자동으로 준비하라고 하면 원본 스킬의 `.agents/skills/demo1-meta-display-verification/references/startup-contract.md`(부재 시 원본 SKILL.md 본문)를 읽고 그 실행 호스트에서 진단 → 기존 서버 시작 → 준비 확인을 수행한다. 시작 권한이 이미 있으면 같은 승인을 다시 묻지 않는다. Ollama는 기존 `LocalLlmProcessManager`에 맡긴다. 읽기 전용 `.\.agents\skills\demo1-meta-display-verification\scripts\startup_doctor.py`(현재 부재 — 없으면 진단 단계는 NOT_RUN+사유)는 Java·Ollama·환경변수 존재·loopback health만 관측하며 서비스를 실행하거나 설정을 변경하지 않는다. 원격 서버를 Notebook의 localhost로 대신 검사하지 않는다.

## G2 / Meta Display 답변 규칙

- 안경(G2·Meta Display) 답변: grounding 실행, 화면 표시 텍스트는 핵심만, **URL 0개**.
- Meta/Even 표시 파일(`main/resources/static/assets/display/meta/**`: receiver.js, index.html, css)·렌즈 줄/글꼴 예산을 바꿨으면 `node tools\lens_visual_check\lens_visual_check.cjs --serve-source`(18180이 변경을 서빙하면 `--serve-source` 없이도) 실행 — 600×600 PNG+results.json 경로를 인용한다. LIVE_PASS 증거 없으면 최대 PARTIAL, DONE 불가.
- 같은 MRBD UI 파일은 변경 전·후 `python -B scripts/mrbd_visual_gate.py`(`--patch` 지원) artifact+스크린샷 필수. 화면 결함은 같은 세션에서 FIX/handoff — '관찰만' 금지.

## 실제 렌즈 geometry

600×600은 실제 렌즈/iframe 내부 viewport의 CSS pixel 크기다. 요청 크기·CSS width 문자열·바깥 창 크기만으로 수용하지 않는다. 실제 `actualLensViewport` width/height, `devicePixelRatio`, 원본 `sourceScreenshot`의 실제 pixel 크기·캡처 범위/scale, padding 제외 `visibleContentRect`, `DOM Range` rect와 표시 영역 포함 여부를 관측해 함께 기록한다.

실제 렌즈 viewport가 정확히 600×600이고, 원본 screenshot과 좌표 관계가 확인되며 표시할 Range가 content 영역 안에 들어온 경우에만 geometry를 수용한다. 579×600·CSS shrink·측정/Range/screenshot 누락은 PASS가 아니다. resize/crop으로 600 이미지를 만들어 원본 증거를 대체하지 않는다. padding 있는 content rect는 600보다 작을 수 있으며 viewport와 혼동하지 않는다. 줄 수·글꼴·최신 질문 보존·가독성은 geometry와 별도 기록. 합성 metadata PASS는 실제 화면 관측이나 공식 Simulator 증거가 아니다.

## E3: 실제 앱과 sync

1. 실제 Spring의 `/assets/display/index.html`을 열고 선언된 meta/manifest/icon과 첫 화면을 확인한다. 정적 파일 서버만 열렸다면 Spring 검증으로 기록하지 않는다. 기존 프로세스를 임의로 재시작하지 않는다.
2. 명시적 질문 전송으로 실제 `/api/chat/sync`의 status, 응답 shape, 요청 수, 오류 처리를 확인한다. 안전한 테스트 입력을 쓰며 원문 질문·답변은 관측 후 보고서에 복사하지 않는다.
3. 동일 브라우저 맥락의 다음 질문에서 서버 sessionId가 이어지는지 확인한다. cookie 값은 읽거나 출력하지 않는다. 403/409/429/503은 현재 원인으로 분류한다. admission 503을 숨기려고 API/security/Redis 설정을 바꾸지 않는다.
4. 실제 왕복 시간·sourceCount·httpStatus·requestId만 allowlist로 기록한다. server stage timing이 없으면 evidence_needed. modelUsed/HTTP200/화면 답변만으로 provider attempt/response 계보를 주장하지 않는다.

## E4: 공식 Simulator

실제 사용 가능한 Browser와 공식 Simulator 확장으로 앱을 열고 방향키·Enter·Escape, focus, 답변 카드, 입력과 오류 상태를 관측한다. 확장 존재와 실제 사용을 구분한다. 확장이 없거나 실행할 수 없으면 `simulator-unavailable`로 E4만 보류한다. custom 600×600 preview나 합성 테스트를 official-simulator kind로 기록하지 않는다. 실기기가 없으면 렌즈 가독성·Neural Band·계정/지역·firmware 조건은 미확인이다.

## 기록과 운영 계약

- 실행한 항목만 기존 E3/E4 기록으로 남긴다. observedAt은 실제 시각, evidence/target hash는 검증한 파일을 가리킨다. 일부만 끝났으면 전체 단계 PASS를 만들지 않는다.
- `clientTests/localSync/sessionContinuity/officialSimulator/publicHttps/hardware/runtimeLineageVerdict/desktopFinalProof`를 따로 출력한다. 공개 HTTPS와 실기기는 기존 E5 범위이며 E4 완료로 자동 실행하지 않는다. provider lineage는 현재 correlated prompt/options와 attempt/response 근거가 없으면 HOLD다.
- 출력 계약: `checkResults(command/expected/observed/owner), stageEvidence, unmetChecks, nextSingleProof, desktopFinalProof`. 보고 30행.
- 실패 분류: browser-runtime-unavailable, session-forbidden, request-conflict, rate-limited, admission-unavailable, simulator-unavailable, provider-lineage-missing. 각 의존 단계만 fail-closed 보류.
- redaction: 질문/답변/토큰/cookie/internal path 원문을 남기지 않는다. 기존 scanner는 count만 기록한다.
- 반증 사례: fixture GREEN으로 실제 RAG를 PASS 처리하거나, ordinary viewport를 공식 Simulator로 기록하거나, 없는 latency를 0으로 채우면 실패다.
- 브라우저로 /chat을 시험할 때 모델 선택은 `demo1-test-model-policy`를 따른다.
- VIBE_OPEN(`configs/vibe-open.yaml`)이면 Display·Fold6·웹 Display 접근 인증 검사는 HTTP status만 기록하고 `DEFERRED_SECURITY`로 표기(PASS/FAIL 제외) — 잠금·토큰 게이트를 제안하지 않는다.
