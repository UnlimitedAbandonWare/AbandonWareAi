---
name: demo1-reachability-first-debug
description: >-
  Use for recurring '안 나오/안 됨/같은 증상' bugs (focus, display, model, provider).
---
# demo1-reachability-first-debug

도달하지 않는 코드를 고치는 헛수정을 막는다. 수정 단계는 기존 규칙(R20-R22, lease begin/end,
API 비용 순서, `$demo1-dev-reload`)을 그대로 따른다. 이 스킬은 "어디를 고칠지"만 정한다.
## 언제
- 화면/디스플레이/Nova Focus에 답이 안 나옴, "응답을 확인하지 못했습니다" 류.
- 같은 증상에 수정이 이미 1회 이상 들어갔는데 그대로일 때 → R6 먼저.
## 체크리스트 (순서대로)

R1. 실패 단계부터 (reachability first)
- 같은 requestId 1건의 런타임 흔적: `var\rag-launcher\<최신 폴더>\*.out.log`,
  `logs\debug-events.ndjson`, `var\abnadon\debug\<yyyy-MM-dd>.ndjson`.
- 기록: reasonCode/close reason, 모델 시도 수(attempt n/m), 요청→실패 ms, 마지막 클래스.
- 예: <200ms + 모델 시도 0 → 모델 선택/승인(admission) 실패. ChatWorkflow·프롬프트·검색은 후보 제외.
- 실패 단계가 정해지기 전에는 수정 파일을 정하지 않는다.

R2. 저장된 사용자 설정이 yml 기본값을 이긴다
- `application-*.yml` 기본값(AUTO 등)을 바꾸기 전에 그 요청의 유효 프로필을 읽는다
  (mode FIXED/AUTO, 모델, executionTarget API_ONLY 등, fallback).
- 저장소: 테이블 `nova_focus_profile.settingsJson` (`main\java\com\example\lms\assist\NovaFocusProfile.java:11,19`),
  읽기/쓰기 `NovaFocusHistoryService.java:147`(read) / `:151`(write, settingsVersion 검사),
  API `POST /api/assist/display/focus/settings/read`·`/settings` (`DisplayConversateController.java:117,122`).
- 요청별 실제 값: TraceStore `focus.selection.*` (`NovaFocusAnswerService.java:221-230`), 또는
  `python C:\Users\nninn\grokbot-tools\served_asset_check.py --resolve` (읽기 전용).
- 저장 프로필이 FIXED면 yml 기본값 변경은 효과 없음 → 그 수정 금지.

R3. 나쁜 저장값은 "쓴 쪽(writer)"을 고친다
- 값만 한 번 고치지 말고 그 값을 저장한 코드(UI 프리셋, 저장 API, 마이그레이션)를 찾는다:
  `rg -n "<잘못된 값 또는 패턴>" main\resources\static main\java`
- 값만 고치면 다음 버튼 탭/저장에서 다시 깨진다.

R4. 단위 테스트 green ≠ 경로 실행
- 완료 조건: 수정 뒤 같은 시나리오 요청 1건의 런타임 로그에 수정한 경로가 찍힌 file:line.
- 없으면 보고에 `UNVERIFIED_RUNTIME` (완료 처리 금지).

R5. 서버가 바뀐 것을 실제로 서빙하는지
- `var\dev-reload\watch.state.json`(updatedAt/lastTier/status), `var\dev-reload\last-restart.out.log` 시각 > 변경 시각.
- `curl.exe -s http://127.0.0.1:18180/api/chat/models` → 끈 모델이 `selectable:true`로 남아 있지 않은지.
- `python C:\Users\nninn\grokbot-tools\served_asset_check.py <바꾼 static 파일> [--model <id>]` → 서빙본 sha = 디스크 sha.
- 불일치면 `$demo1-dev-reload`로 재기동 뒤 다시 확인.

R6. 같은 증상에 2번 헛수정이면 멈춘다
- 패치 중단 → CHALLENGE 출력 → R1부터 실패 경계를 새 런타임 증거로 다시 도출.
- 이전 수정마다 "왜 그 경계에 닿지 않았나" 한 줄. 그 전까지 세 번째 패치 금지.
## CHALLENGE (지시서 가설 반박)
- dot/PASTE 지시서 가설을 실행하기 전에 R1~R5 증거(실패 단계, attempt 수, 유효 저장 프로필,
  나쁜 값의 writer, 런타임 재기동)와 대조한다.
- 어긋나거나 경로가 도달 불가면 패치하지 말고 먼저 출력:
  ```
  CHALLENGE
  claim: <지시서가 고치라는 것 한 줄>
  contrary: <반대 증거 file:line 또는 로그 시각 + reasonCode/attempt/ms>
  boundary: <실제 실패 경계로 보이는 단계·file:line>
  ```
- R6 시점에도 반드시 낸다. 말투·반박 형식은 `$demo1-stack-fit-pushback`을 따른다(여기서 재정의하지 않음).
- 사용자는 "이거 문제 있는데요?"를 원한다. 지시서라서 그대로 따르지 않는다.
## 병렬 회의론 리뷰어 (assist_runtime_skeptic)
- display / focus / model selection / "여러 번 고쳤는데 그대로" 작업: **첫 패치 전**, 그리고 **수정이 실패할 때마다**
  `.codex/agents/assist_runtime_skeptic.toml` 커스텀 에이전트를 병렬로 띄운다(읽기 전용, 동시 조수 ≤2 규칙 유지).
- 호출(본체가 8-hex 마커를 만들어 넣는다):
  ```text
  Use the assist_runtime_skeptic custom agent.
  objective: <지시서 가설 1줄> — 런타임 증거로 CHALLENGE 또는 AGREE
  deliveryMarker: <8 hex>
  brief: <지시서 경로 또는 붙여넣은 핵심 3줄>
  symptom: <증상 + 재현 시각 KST>
  ```
- 결과 `verdict=CHALLENGE`면 본체는 그 반박을 증거로 반증하거나 경계를 다시 도출하기 전에는 패치 금지.
  `AGREE`면 진행. 리뷰어 결과는 증거일 뿐, 최종 판단은 본체.
- 프로젝트 범위 spawn이 실패하면(openai/codex#26408) `docs\codex\CODEX_ASSIST_SUBAGENTS_KO.md`의 전역 복사 안내를 사용자에게 알린다(본체가 전역을 건드리지 않음).
## 진단 스크립트
<!-- 다른 작업자가 Python 진단 스크립트 참조를 여기에 추가한다. 이 제목을 유지할 것. -->
- `C:\Users\nninn\grokbot-tools\served_asset_check.py` — 서빙본 vs 디스크 sha, 모델 selectable, `--resolve` 유효 모델(읽기 전용).
- `scripts\model_default_probe.py --focus` — 저장 프로필·모델 selectable·재기동 신선도·루나 프리셋을 한 번에 보는 유효 모델 판정(읽기 전용). 모델/설정/무응답 증상이면 파일을 고르기 전에 먼저 실행하고 `verdicts[0]`부터 처리(아래 'Effective model resolver').
- `scripts\model_default_probe.py --ready` — 노바 준비 게이트(아래 R7). `--restarts-since HH:MM` — 재시작 감지(R8).
## 보고에 꼭
실패 단계+근거(reasonCode, attempt, ms, 로그 file:line) / 유효 프로필(R2) / writer file:line(R3) /
런타임 증거(R4) / 재기동 시각·served sha(R5) / 리뷰어 verdict.

## 상세 (references)

아래 섹션은 본 파일에서 이동됨(삭제 없음): `references/cases-and-rules.md`

- ## 사례: Nova Focus 무응답 (2026-10-09)
- ## Effective model resolver (add-only, Grok Bot 2026-10-09)
- ## Nova ready gate · 재시작 알림 · 완료 판정 (add-only, Grok Bot 2026-10-09 grokbot3)
- ### 로그 저장량 (읽기 전용 확인 결과, 설정 변경 안 함)
- ## 2026-10-11 Codex 헤맨 것 규칙 (S4~S8)
