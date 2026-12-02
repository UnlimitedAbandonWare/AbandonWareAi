---
trigger: always_on
---

# COMMON_RULES — demo-1 에이전트 지시서 공통 규칙 (P6-S S2)

지시서에는 이 블록 대신 `COMMON_RULES: .agents/rules/demo1-common-brief-rules.md 적용` 한 줄만 적는다.
충돌 시 AGENTS.md가 이긴다. 출처: A=AGENTS.md, C=P6 Codex 지시서, D=P6 Devin 지시서 (숫자=줄).

## 금지
- git push/pull/fetch/merge/rebase/reset/clean/히스토리 재작성, `add -A`/`.`/`commit -a`/`--no-verify`, 남의 staged 탈취, remote 변경. 커밋은 `agent_git_vibe_commit.py` 단일 진입뿐. [A:320-337 C:161 D:130]
- 실제 외부 API·유료 호출 0. mock/fixture 통과는 live 검증 아님 → `NOT_RUN(실제 확인 안 함)` 표기. [A:430 C:50,165 D:32,131]
- `.secrets`/`.env*`/키 파일 열람·출력·커밋 금지. 비밀·토큰·사용자 원문은 env 이름·해시·길이만. [A:292-293,350 C:54,162 D:132]
- 전체 suite·global clean·새 npm/pip 패키지 금지. focused 테스트만. [A:203 C:161 D:23,129]
- 데이터셋·체크포인트 원본 쓰기·삭제 금지(사본만). 남의 lease·staging·미커밋·HOLD 보존. [C:8,163-164 D:19,33,128]

## lease·기록
- 변경 작업: journal open→preimage→검증→note. 자기 파일만 `source_edit_session.ps1` begin→heartbeat→end. foreign live lease는 비겹침 작업+request-release 1회, stale은 `lease_conflict_autoflow.py reclaim`만. 종료 시 lease 0. [A:218-226,231-232 C:48 D:30]

## NOT_RUN·보고
- 안 돌린 확인은 `NOT_RUN + 이유`(PASS 전환 금지). 돌린 범위만 PASS(명령·exit·tests/failures/skipped). [A:302-303 C:180,186 D:15]
- REPORT 맨 위: `실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0`. [D:151]

## 역할 경계
- 보조(도구) 에이전트는 제품 소스(main/java·resources·src/test·frontend·chat.js) 수정 0 — 지시서 역할 줄이 정한다. Gradle도 지시서가 정함(보조 기본 금지, `build\` 재사용 금지). [D:6-7,31]

## 에이전트 인계 3-Pack
- 다른 에이전트(Devin/Grok CLI 등)의 분석·로그를 지시서나 프롬프트에 넣을 때 아래 3요소만, 합계 20줄 이내로 정제한다. [C:WP2]
  1) 결론 ≤3줄 — 무엇을 확인했고 무엇이 문제인지.
  2) 근거 `file:line` 목록 — 라이브 트리에서 실제 확인한 위치만, 추정 제외.
  3) 필수 diff 또는 핵심 에러 ≤10줄 — 수정에 필요한 최소 블록.
- 배경 설명·시행착오 과정·대화 핑퐁·50줄 이상 비정제 원시 로그의 통붙여넣기 금지. 유입되면 수신자는 요약을 요구하고 정지한다. [C:WP2 RED/H-2]

## No-local 질문 배정 계약 (2026-10-25, brief-contract-only)
- 기존 OAuth 허용 경로를 사용하는 no-local 실제 질문 배정은 `QUESTION_EXECUTION: true`와 아래 `execution-contract` JSON을 명시한다. `LIVE_READY: true`도 계약 필수 표식이다. 일반 소스/문서 작업의 기존 brief 형식은 유지한다.
- 이 검사는 배정 선언의 일치만 확인한다. `questionAuthorization: approved`는 기존 사용자 승인을 사실/근거 섹션으로 연결한 선언이며 새 실행 권한이 아니다. `questionCap`은 양의 정수인 최대 질문 수이며 실제 소비 횟수를 집계하지 않는다.
- `localGeneration: forbidden`은 API0·NoGpu·기존 모델 유지로 완화되지 않는다. 모델 목록을 바꾸지 않고 요청/선호 모델과 모든 가능한 fallback을 `remote-oauth`/`remote-api`/`local`로 분류하고 비밀 없는 근거 앵커를 쓴다. local·unknown·근거 없는 경로는 FAIL이다. OAuth는 기존 OAuth 근거로 분류하며 이름만 보고 API와 혼동하지 않는다.
- `fallbackEvidence.strict`를 명시하고, fallback 비활성 근거(`disabled`, 빈 routes) 또는 전 경로 분류(`classified`, 비어 있지 않은 routes)를 기록한다. non-strict도 같은 근거가 필요하다. 아래 예시는 허용 경로 추가나 실제 fallback 비활성화를 수행하지 않는다.
- `requiredSearchMode`는 `AUTO|ON|OFF|ANY`. saved defaults는 참고이며 현재 대화 control과 관측 payload를 각각 기록한다. saved AUTO/대화 OFF 자체로 제품 버그를 추론하지 않는다. 요구 모드와 다른 control/payload는 `SEARCH_REQUIREMENT_MISMATCH`이다.
- 증거층 `actual-payload|preview|source|mock|not-observed`를 구분한다. actual-payload 선언에는 근거·요청/선호 경로·strict·검색 모드가 필요하며 배정과 일치해야 한다. preview/source/mock만으로 actual 관측을 대체하지 않는다. 미관측은 `HOLD_PAYLOAD_NOT_OBSERVED`, 이때 live-ready 주장은 FAIL이다.
- PASS도 `BRIEF_READY_ONLY`, `runtimeGuard: false`, `evidenceVerification: declaration-only`이다. checker가 근거 파일의 진실성, Chrome 전송, 서버 선택 provider, 실제 검색 성공을 검증하거나 전송을 차단하지 않는다. 실행자는 실제 payload를 별도로 확인해야 한다. 제품 UI/hook/endpoint·모델목록·fallback 정책은 변경하지 않는다.

```execution-contract
{
  "questionAuthorization": "approved",
  "questionCap": 1,
  "localGeneration": "forbidden",
  "allowedRouteEvidence": [
    {"role": "requested", "route": "chatgpt-oauth:gpt-5.6-luna", "classification": "remote-oauth", "evidence": "catalog:line"},
    {"role": "preferred", "route": "chatgpt-oauth:gpt-5.6-luna", "classification": "remote-oauth", "evidence": "catalog:line"}
  ],
  "fallbackEvidence": {"strict": true, "status": "disabled", "routes": [], "evidence": "policy:line"},
  "requiredSearchMode": "AUTO",
  "payloadEvidenceLevel": {
    "level": "not-observed", "savedSearchMode": "AUTO", "controlSearchMode": "AUTO"
  }
}
```

이 예시는 질문 HOLD를 유지한다. 실제 관측 뒤에만 level을 actual-payload로 선언하고 evidence, requestedRoute, preferredRoute, strict, payloadSearchMode를 채운다. 원문 질문·개인정보·자격정보는 계약에 넣지 않는다. 검사: `python -B scripts/dot_brief_check.py --brief <file> --json`.

## VIBE_OPEN (2026-10-06, 스위치 `configs/vibe-open.yaml`)
- enabled 동안 보안 검증·접근 인증 질문(보호형 환경 URL·관리자 로그인/로그아웃 차단·CSRF·PROTO_OPEN·Display/Fold6/interview/debug studio 인증·내부 도구 토큰·"보안 강화할까요")은 모든 화면·모든 에이전트에서 사용자에게 묻지 않는다.
- 자동 답: "현재 개방 상태 유지 + DEFERRED_SECURITY 기록" — 관측 HTTP status만 근거, PASS/FAIL 집계 제외, `docs/security/SECURITY_DEBT.md`에 1행.
- 보안을 더 잠그는 방향(인증 추가·잠금·proto-open off)도 자동 "하지 않음+DEBT"다; 기존 통제 해제·제거는 여전히 ASK_ONCE.
- 비밀값·삭제·push·배포는 질문 대상이 아니라 그냥 금지 — VIBE_OPEN이 약하게 만들지 않는다. 상세: `docs/security/VIBE_OPEN.md`.
