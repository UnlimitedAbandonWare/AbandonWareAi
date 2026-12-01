---
name: demo1-g2-display-verification
description: "Use when starting the G2 preview/launcher or verifying G2 sync/Even Simulator evidence · G2 디스플레이 검증"
status: "draft (New Bot/Devin 2026-11-03), dot ratifies"
---

# G2 Display 실제 동작 검증

status: draft (New Bot/Devin 2026-11-03), dot ratifies — 미러 원본: `demo1-meta-display-verification` + `data/agent-handoff/devin-g2-skills-261103g2/skills/` 초안. geometry는 `devin-g2b-fix576-261103g2b` 확정 SSOT로 이미 재절단됨.

G2(Even Realities) 전용이다: **576×288 px per eye · 모노 green 4bpp/16단 · SDK container composition(DOM/CSS 아님)**. Meta의 600×600·컬러·DOM 증거를 G2 판정에 쓰지 않고, G2 증거를 Meta 판정에 쓰지 않는다. `640x400`/`G2_640x400_MONO`는 폐기된 값 — 관측하면 policy-conflict로 기록한다.

E3의 실제 표시 surface 연결·세션과 E4의 공식 Even Simulator 관측을 맡는다. E1/E2 구현 검사를 별도 리뷰로 반복하지 않는다. 어떤 단계가 실제로 입증됐는지 결과를 나눠 기록한다.

## G2 검증 2축 (필수 분리)

1. **dot 오프라인 하네스 — 공통 vs 기기 어댑터**: 공통 답변 데이터 계층이 기기 파라미터를 모르는 채로 유지되고, display/input/runtime 어댑터만 기기 계약을 소유하는지 검사한다. Meta 전용 필드·타이밍·경로가 G2 어댑터로 새지 않는지(역방향도 동일) 체크로 남긴다. 현재 기준 = dot 후보 `candidate-artifacts/g2-launcher-20261103-sol61-8c43/tests/test_g2_launcher.py`와 g2-meta-compare 하네스(synthetic 전용 — PASS는 라이브/실기기 승격 근거가 아니다).
2. **576×288 모노 비주얼 체크**: `node tools\lens_visual_check\lens_visual_check.cjs --sizes 576x288`(18180이 아닌 로컬 소스 serve 시 `--serve-source` 병행)로 per-eye 캔버스 PNG + `results.json`을 만든다. Meta 기본 600×600 결과를 G2 증거로 쓰지 않는다. G2 전용 모노 렌더 도구(`g2-mono-renderer` 계열 — apply 시 확정)가 설치되면 SDK container 합성 기준 실렌더가 이 축의 1차 증거이고 브라우저 실렌더는 보조다. LIVE_PASS 없이 DONE 보고 금지 — Meta LENS-VISUAL-VERIFY와 같은 규칙, 다른 artifact.

## 요청 범위와 검사 모드

최신 사용자·위임 범위에서 `synthetic-ui` / `local-live` / `official-simulator` 중 요청된 모드를 먼저 기록하고, 허용된 모드의 기존 검사만 실행한다. 이 스킬 선택이나 E3/E4 목록이 실행 범위를 넓히지 않는다. 문서·스킬 제작만 요청됐으면 브라우저/API 실행은 NOT_RUN이다.

- `synthetic-ui`: 허용된 SDK-경계 합성 검사만 수행한다(초기화 1회, 최신 카드 합치기, 같은 버전 무시, 이전 epoch 무시, stop/expiry 우선 지우기, 연결 실패, 잘못된 카드, HTML→텍스트 처리). 실제 모델/API 생성 0회·기기 전송 0회이며 provider observed는 `NOT_APPLICABLE`이다.
- `local-live`: 실제 서비스 검증이 요청된 경우에만 아래 E3를 수행한다.
- `official-simulator`: 실제 공식 Even Simulator 사용이 요청된 경우에만 E4를 수행한다. 실행 불가는 E4만 `simulator-unavailable`로 둔다.

기존 `targetHashes/checks`의 근거에 검사 모드, 명시된 `revision`, 후보·실제로 시험한 묶음·HTTP 제공 자산별 SHA-256 대응을 남긴다. G2 고정 파일 목록(apply 시 확정 — `assets/g2-display/` 정적 자산 + SDK adapter + 공통 의존 자산) 전체가 동일 revision·동일 바이트여야 한다. HTTP를 실제 관측하지 않았으면 제공 바이트는 NOT_RUN이다.

후보 UI/HTTP 검증, `sourceApplied`, 실제 local sync, 공식 Simulator, 실기기 결과는 각각 기록한다. 후보/HTTP PASS로 이후 단계를 승격하지 않는다.

## 서버 시작과 자동 준비

사용자가 G2 표시용 서버·프리뷰를 켜거나 필요한 서비스를 자동으로 준비하라고 하면 G2 시작 계약(apply 시 생성 — `references/g2-startup-contract.md`)을 읽고 그 실행 호스트에서 진단 → 기존 G2 대상 시작 → 준비 확인을 수행한다. 시작 권한이 이미 있으면 같은 승인을 다시 묻지 않는다. 읽기 전용 doctor 스크립트(apply 시 생성 — `scripts/g2_startup_doctor.py`)는 Java·브리지 전제·환경변수 존재·loopback health만 관측한다. 진단 결과만으로 실제 sync나 완료를 기록하지 않는다. G2 프리뷰/런처 재시작은 [demo1-g2-display-restart](../demo1-g2-display-restart/SKILL.md)가 소유하며 Meta/RAG 서버(18180–18182)는 이 스킬의 대상이 아니다.

## 실제 렌즈 geometry

`DisplayProfile.G2_576x288_MONO16` = 576×288 px per eye · mono green 16 levels(4bpp) · SDK container 합성(absolute 좌표, 고정 시스템 폰트, 정확히 1개 isEventCapture container). per-eye 의미: 서버 측 사전 레이아웃은 한쪽 눈의 576×288 캔버스를 예산으로 삼고, 1152-wide 버퍼를 레이아웃하지 않는다. 요청 크기·CSS width 문자열·시뮬레이터 창 크기만으로 수용하지 않는다. apply 시점에 공식 Even 문서·설치 SDK 버전으로 재확인한다(mutable-spec).

수용 기준: 실제 표시 surface가 선언된 profile 크기와 일치하고, container/텍스트 배치가 `G2TextLayout`/`G2LensBudget` 측정 예산 안에 들어오며, 모노(단색 green levels) 렌더에서만 검증한다. 컬러 팔레트·CSS gradient·`#000`-transparent 가정은 G2에 적용하지 않는다. resize/crop으로 만든 이미지는 원본 증거를 대체하지 않는다. 합성 metadata PASS는 실제 화면 관측이나 공식 Simulator 증거가 아니다.

## E3: 실제 앱과 sync

1. 실제 G2 표시 진입점(apply 시 확정 — `assets/g2-display/` 정적 자산, `/api/assist/display/**`의 `g2`/`g2-test-*` 채널, 또는 승인된 standalone 프리뷰)을 열고 선언된 manifest/bridge 상태와 첫 화면을 확인한다. 정적 파일 서버만 열렸다면 서버 검증으로 기록하지 않는다. 기존 프로세스를 임의로 재시작하지 않는다. Meta `assets/display/meta/` 자산·`meta` 채널·18180–18182 포트로 G2 증거를 만들지 않는다.
2. 명시적 질문 전송으로 실제 `/api/chat/sync`(또는 선언된 G2 sync 경로)의 status, 응답 shape, 요청 수, 오류 처리를 확인한다. 안전한 테스트 입력을 쓰며 원문 질문·답변은 관측 후 보고서에 복사하지 않는다. fixture 결과와 실제 교환을 구분한다.
3. 동일 맥락의 다음 질문에서 서버 sessionId가 이어지는지 확인한다. cookie 값은 읽거나 출력하지 않는다. 403/409/429/503은 현재 원인으로 분류한다. admission 503을 숨기려고 API/security/Redis 설정을 바꾸지 않는다.
4. 실제 왕복 시간·sourceCount·httpStatus·requestId만 allowlist로 기록한다. modelUsed/HTTP200/화면 답변만으로 provider attempt/response 계보를 주장하지 않는다.

## E4: 공식 Even Simulator

실제 사용 가능한 환경과 공식 Even Simulator로 G2 출력을 열고 표시·갱신·지우기·연결 실패 동작을 관측한다(`evenhub-simulator http://localhost:<실제포트>` — 실행 가능 여부 자체를 먼저 확인; `docs/superpowers/specs/2026-09-13-g2-conversate-output-design.md:46`). Simulator 존재와 실제 사용을 구분한다.

Simulator가 없거나 실행할 수 없으면 `simulator-unavailable`로 E4만 보류한다. custom 576×288 preview나 합성 테스트를 official-simulator kind로 기록하지 않는다. 실기기가 없으면 렌즈 가독성·한국어 렌더·펌웨어·Even 앱 인증 맥락은 미확인이다.

## 기록과 후속 작업

실행한 항목만 기존 E3/E4 기록으로 남긴다. observedAt은 실제 시각이고 evidence/target hash는 검증한 파일을 가리켜야 한다. 일부만 끝났으면 전체 단계 PASS를 만들지 않는다.

source-backed client 결함을 찾으면 현재 사용자 수정 범위에서 G2 sync client 역할(apply 시 `demo1-g2-display-sync-client`)로 그 결함만 연결한다. 기록 문제는 G2 재개 역할(apply 시 `demo1-g2-display-resume`)로 연결한다.

`harnessAdapterSplit/monoVisual576x288/clientTests/localSync/sessionContinuity/officialSimulator/publicHttps/hardware/runtimeLineageVerdict/deviceFinalProof`를 따로 출력한다. 공개 HTTPS·Even 앱 로그인·사이드로드와 실기기는 기존 E5 범위이며 E4 완료로 자동 실행하지 않는다.

## 운영 계약

- 입력: `userScope, selectedStage, currentTargets, existingTestEvidence, browserAvailability, runtimeEvidence`.
- 출력: `checkResults(command/expected/observed/owner), stageEvidence, unmetChecks, nextSingleProof, deviceFinalProof`.
- owner/mutation: 기본 관측 및 현재 실행자의 redacted 검증 기록만. API·DB·보안·credential·배포 변경은 이 역할의 기본 표면이 아니다.
- 한도: 초기 조사 15분/20개 근거, 진단 30초, 기존 작업서 timeout, 전체는 현재 GoalContract 한도. 보고 30행.
- 실패: bridge-unavailable, simulator-unavailable, session-forbidden, request-conflict, rate-limited, admission-unavailable, provider-lineage-missing, geometry-drift(576×288 외 관측)을 구분한다. 각 의존 단계만 fail-closed로 보류한다.
- redaction/rollback: 기존 scanner는 count만 기록한다. 질문/답변/토큰/cookie/internal path 원문을 남기지 않는다. 이번 관측 기록만 정정하고 실제 guard/원본 증거는 보존한다.
- 중복 방지 근거: Meta verification과 같은 책임을 G2 전용 surface·공식 Even toolchain으로 분리했다. Meta의 Simulator 증거·600×600 관측을 G2 판정으로 재사용하지 않는다.
- 반증 사례: fixture GREEN으로 실제 RAG를 PASS 처리하거나, Meta Simulator 결과를 Even Simulator로 기록하거나, 640×400·컬러 렌더를 G2 geometry로 수용하거나, 없는 latency를 0으로 채우거나, 브리지 없는 환경을 연결 성공으로 기록하면 실패다.

- 브라우저로 /chat을 시험할 때 모델 선택은 `demo1-codex-browser-agent` / `demo1-test-model-policy`를 따른다.
- VIBE_OPEN(`configs/vibe-open.yaml`)이면 G2 표시 접근 인증 검사는 HTTP status만 기록하고 `DEFERRED_SECURITY`로 표기(PASS/FAIL 제외) — 잠금·토큰 게이트를 제안하지 않는다.
