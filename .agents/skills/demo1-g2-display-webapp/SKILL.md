---
name: demo1-g2-display-webapp
description: "Use when starting or coordinating an Even Realities G2 display task in demo-1 · G2 디스플레이 웹앱"
status: draft (New Bot/Devin 2026-11-03), dot ratifies
---

# Even Realities G2 작업 진입

status: draft (New Bot/Devin 2026-11-03), dot ratifies — 미러 원본 `demo1-meta-display-webapp`; 형제 레인 `devin-g2-skills-261103g2` 초안을 fix576 geometry(576×288/eye)로 재컷해 설치.

첫 목표는 질문/preset → 기존 sync → 처리 상태 → 답변·출처 카드 → G2 렌즈 출력이다. 이 스킬은 현재 요청에 맞는 G2 역할 하나를 선택한다. 실제 단계의 판단과 검증은 선택한 역할이 맡는다.

## 역할 선택

| 현재 작업 | 사용할 역할 |
|---|---|
| G2 E0 접수, 중단된 작업, 다음 단계, 누락·오래된 기록 | [demo1-g2-display-resume](../demo1-g2-display-resume/SKILL.md) |
| G2 요청/응답 처리, 카드·입력·SDK 브리지 구현이나 client 결함 | [demo1-g2-display-sync-client](../demo1-g2-display-sync-client/SKILL.md) |
| G2 표시 서버/프리뷰 켜기, 필요 서비스 자동 준비, 시작 전 진단 | [demo1-g2-display-verification](../demo1-g2-display-verification/SKILL.md)의 서버 시작 절차 |
| G2 프리뷰/런처 재시작을 사용자가 명시 요청 | [demo1-g2-display-restart](../demo1-g2-display-restart/SKILL.md) |
| G2 E3 실제 Spring sync/세션, E4 공식 Even Simulator, 완료 증거 판단 | [demo1-g2-display-verification](../demo1-g2-display-verification/SKILL.md) |
| G2 렌즈 표시 규칙: 전사/힌트 유지, 페이지 간격, 생성 주기(모노 line budget) | [demo1-g2-display-simple-caption](../demo1-g2-display-simple-caption/SKILL.md) — G2 전용 설정 surface에 연결·저장·복원. resume이 아님 |

이미 단계가 명확한 요청은 해당 역할로 바로 들어간다. 처음 여러 단계가 섞인 요청은 resume로 현재 상태를 확인한 뒤 다음 역할로 이어간다. 같은 selector 결과와 근거를 재사용하고 역할들이 동일한 심사를 반복하지 않는다.

## 공통 경계

- 대상은 Even Realities G2다 — **576×288 px PER EYE, mono green 4bpp/16 levels, SDK container composition**(`DisplayProfile.G2_576x288_MONO16`이 SSOT). Meta Ray-Ban Display(`assets/display/meta/**`, `application-meta-display.yml`, `demo1-meta-display-*` 스킬·BAT·서버 수명)는 이 계열의 변경 표면이 아니며 역방향도 같다. 두 기기는 기능 의미만 공유하고 geometry·색상·전송 경로·스킬을 공유하지 않는다.
- G2 소유 네임스페이스(형제 레인 devin-g2-collide/profile/render-261103g2 + fix576 지도와 정렬): 클라이언트 `main/resources/static/assets/g2-display/`, 설정 키 `g2.display.*`(`application-g2-display.yml`), Spring profile `g2-display`, 렌즈 채널 `g2*`(`g2`, `g2-test-*`), localStorage `awx.g2.*`, 계약 `com.example.lms.display.g2`(`DisplayProfile`, `G2LensBudget`, `G2DisplayContract`, `G2TextLayout`), 시작 배치는 G2 전용 BAT(`Start-G2*` 제안 — 명칭 apply 시 확정). 어디에도 `meta` 키·경로·`awx.meta.*`를 재사용하지 않는다.
- 기존 `/api/chat/sync`, `/api/assist/**` SSE, DTO, cookie 소유권, PromptBuilder, source guard를 재사용한다. 새 BFF/API/provider/debugger/watcher 또는 중복 승인 절차를 만들지 않는다. G2 렌즈 전송은 공식 `@evenrealities/even_hub_sdk` `EvenAppBridge` container 계약(추정 — 공식 문서 재확인 필요)을 따르며 Meta의 HTTP-DOM receiver 계약을 그대로 이식하지 않는다.
- GEOMETRY(해소됨, 재확인 의무 유지): 576×288/eye·16 green levels — 근거 `docs/superpowers/specs/2026-09-13-g2-conversate-output-design.md:30`, 공식 Even Hub 문서, `data/agent-handoff/devin-g2b-fix576-261103g2b/DESIGN.md` §0. 구 640×400 지시값은 superseded — 재등장하는 staged artifact는 격리한다. apply 시 `DisplayProfile`과 공식 스펙을 다시 읽어 확정한다(mutable-spec, 조용한 값 교체 금지).
- 자동 선택은 실행 증명이 아니다. selector가 권한을 만들거나 새 patch를 실행하지 않는다.

## 운영 계약

입력: `userScope, selectedStage, currentRoot, existingEvidence, verificationBudget`.
출력: `selectedRole, selectedStage, reusedEvidence, nextSingleProof, deviceFinalProof`.

이 진입점은 판단만 하며 새로운 상태 파일이나 소스를 쓰지 않는다. 기본 조사 15분/20개 근거, 진단 30초, 보고 30행이며 구현 시간은 현재 GoalContract를 따른다. 근거가 충분하면 곧바로 해당 역할로 이동한다.

원문 질문/답변/cookie/token/internal path를 보고서에 남기지 않고 기존 secret scanner의 count/hash/reason을 사용한다. 소유권·preimage·secret 위반은 해당 변경만 fail-closed, Simulator/서버 부재는 해당 실행 단계만 보류한다. 과거 PASS나 파일 존재만으로 provider·실기기 완료를 주장하지 않는다.

Meta 계열과 대칭으로 분리된 역할이다. Meta 쪽 공통 계약·selector·검증 도구를 복사해 쓰지 않고, G2 전용 counterpart(`references/` 계획: `g2-source-contract.md`, `g2-continuation-contract.md`; `scripts/` 계획: `next_step.py` G2판 — 미생성, 생성 전까지 Meta 산출물을 G2 근거로 쓰지 않는다)를 둔다. 진입점/역할 문서가 바뀌면 selector의 taskBinding이 달라져 기존 기록의 재확인을 요구한다.

반증 사례: G2 요청에 `assets/display/meta/` 파일을 고치거나, Meta selector·600×600 PNG 증거를 G2 단계 근거로 쓰거나, 구 640×400 가정의 합성 preview만으로 E4/Simulator 완료를 주장하면 역할 선택을 수정한다.

- 브라우저로 /chat을 시험할 때 모델 선택은 `demo1-codex-browser-agent` / `demo1-test-model-policy`를 따른다.
