---
name: demo1-dot-auto-continue
description: "Use when dot/Codex is about to stop and ask approval on routine demo-1 work - whitelisted reversible actions proceed, only the HOLD list asks · 자동 진행"
---

# demo1-dot-auto-continue

목적: `approval_policy=never` + `danger-full-access` 상태에서도 dot/Codex 가
행동 수준에서 멈춰 묻는 '질문 후 대기' 를 줄인다 (승인 카드 자체는 이미 구조적으로
거의 안 뜬다 — 마찰은 규칙 문구가 유발하는 ask/go-no-go 대기다). 이 스킬은
묻지 않는 범위만 넓힐 뿐 hard constraint 는 약하게 만들지 않는다.

## When

- dot/Codex 세션이 되돌릴 수 있는 로컬 단계 앞에서 "진행할까요 / go-no-go" 류
  질문·대기를 하려 할 때
- brief/goal 안의 기계적 단계(읽기·검색·컴파일·로컬 검증·ledger 기록)를
  사용자 재승인 없이 이어가야 할 때

## AUTO (묻지 않고 진행 — 전부 가역·로컬)

아래 행동은 질문·go-no-go 없이 바로 실행한다. 조건 열을 만족할 때만 AUTO.

| 행동 | 조건 |
|---|---|
| 파일·로그·문서 읽기 | 비밀 파일 제외 (.env/.env.shared/.secrets/auth.json 절대 금지) |
| rg/findstr/glob 검색 | 출력은 요약·개수 위주 |
| 컴파일·테스트 | 단일 task/suite 지정만 — blanket `:test` 금지는 그대로 |
| localhost curl | 127.0.0.1/localhost 의 18180·18181·1819x(18190–18199), GET/HEAD 자유, 쓰기성 호출은 brief 가 이름 댄 검증 경로면 1회 |
| Start-RAG/reload 재시작 | 이 root 소유 PID 만 종료(PID+커맨드라인+경로 확인 후 단일 PID) — java 일괄 kill 금지, 타인 세션·타 프로세스 불가 |
| ledger/journal/handoff 쓰기 | `data/agent-handoff`·`var` 아래 본인 task 폴더만 |
| 범위 내 소스 수정 | 백업 우선 + brief/lease 가 이름 댄 파일만 + 최소 diff + 기존 preflight/lease 게이트 통과 시 |
| UTF-8 래퍼 사용 | `data/agent-handoff/devin-utf8-pwsh-wrapper-261101r/tools` (예정 — 폴더만 있고 도구 미착륙) 가 있으면 cp949 방지용으로 우선 |

AUTO 로 진행한 판단은 보고에 `AUTO_DECISION: <규칙> | <선택>` 한 줄로 남긴다
(`$demo1-codex-auto-decide` 의 기록 형식·classifier 를 그대로 재사용한다).

## ASK_ONCE (여기만 묻는다 — 한 번에 하나)

- 비밀·크리덴셜 필요, 비밀 파일 접근
- git 쓰기 (push/pull/commit/merge/reset/checkout/stash/clean, `add -A`/`add .`)
  — 별도 승인된 conditional-local-git 절차는 DEMO1-GIT-LOCAL-FIRST 를 따르며
  이 스킬이 자동 허용하지 않는다
- 비가역 삭제 (데이터·DB·사용자 파일), 결제·유료 호출 상한 초과
- 외부 발송 (메일·게시·원격 API 쓰기·cloudflared 공개 배포)
- 관리자 상승·ExecutionPolicy(LocalMachine)·전역 설정 변경
- 대규모 변경·아키텍처 재작성·되돌리기 어려운 작업 — 기존 ask-step-search 의
  go/no-go 는 이 항목에만 해당한다

질문 형식: 한 번에 하나, 기본값(가역 쪽)을 표시하고 "(무응답이면 이쪽으로 진행)"
을 단다. 카드를 띄워도 그 질문에 묶이지 않은 다음 항목은 계속한다 — 카드로
턴을 끝내지 않는다.

## BLOCKED → NOT_RUN, 멈춤 아님

- AUTO 표도 ASK_ONCE 목록도 아닌 항목이 막히면 그 항목만
  `NOT_RUN: <항목> | <사유> | <재개 조건>` 한 줄 남기고 다음 항목으로 간다.
  전체 턴을 멈추지 않는다.
- 같은 실패 2회 반복이면 `$demo1-goal-blocked-loop-breaker` /
  `$scoped-blocker-recovery` 절차(증거 한 줄 + lane 유지)를 따른다.
- 무관한 이상 콘텐츠(이상한 파일·이름·미디어)는 한 줄 기록하고 건너뛴다.

## 판정 순서 (질문이 떠오를 때마다)

1. AUTO 표 매치 → 실행 + `AUTO_DECISION:` 기록.
2. ASK_ONCE 목록 매치 → 질문 1개(기본값 표기) + 나머지 계속.
3. 둘 다 아님 → `python -B scripts/codex_question_classifier.py --text "<질문>" [--options "<옵션1|옵션2>"]`
   · AUTO → 1번 · ASK_ONCE → 2번 · HOLD → NOT_RUN 기록 후 다음 항목.
4. 그래도 불안하면 가장 보수적인 **가역** 선택을 고른다. 적용+checkpoint 가
   보수적 기본값이다 — '아무것도 안 함' 은 목표 미달이라 기본값이 아니다.

## Anti-patterns

- AUTO 표 행동 앞에서 "해도 될까요" — 금지, 이 스킬이 없애는 대상
- ASK_ONCE 항목을 AUTO 로 처리 — 금지 (양방향 모두 위반)
- 카드/질문을 띄우고 턴 종료 — 금지, 묶이지 않은 작업 계속
- lease·secret-scan·blanket test 금지 등 hard constraint 를 AUTO 근거로 회피 — 금지
- NOT_RUN 을 PASS 로 보고 — 금지 (실제 실행한 하위집합만 PASS)

## Related

- 기본 답 표·classifier·NO-WAIT 절차: `$demo1-codex-auto-decide` (D1~D38)
- 묻는 절차의 상위 정책: `docs/agents-rules/DEMO1-ASK-STEP-SEARCH.md`,
  `~/.codex/rules/demo1-ask-step-search.md` — 충돌 지점 표는
  `data/agent-handoff/devin-dot-auto-continue-skill-261101r/REPORT.md` 참조
- 목표 완료 종료: `$demo1-goal-complete-stop` · 반복 차단: `$demo1-goal-blocked-loop-breaker`
