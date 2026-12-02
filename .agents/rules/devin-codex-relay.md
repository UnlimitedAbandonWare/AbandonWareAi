# 조건부 지침: Devin→Codex 릴레이 (Grok Bot 2026-10-13)
> 상태: 만료(2026-10-17부터 무시, 아래 '활성 조건') <!-- SECONDBOT-1018 -->. 아래 "이후 Devin 역할은 agy" 문장은 무효: Devin은 2026-11-01까지 주 실행자, 판정/완료 기준은 `docs/agents-rules/DEMO1-ROLE-OPT-20261018.md` R8(REVIEWED→VERIFIED). (SecondBot 2026-10-18)

## 활성 조건 (서브 지침, 메인 아님)
- 아래 둘이 모두 참일 때만 적용: (1) 오늘 KST 날짜 ≤ 2026-10-16, (2) `var\agy\DEVIN_SUCCESSOR_ACTIVE` 파일이 없음.
- 하나라도 거짓이면 이 문서 전체를 무시한다(삭제 대신 비활성). 이후 Devin 역할은 `.agents/rules/agy-devin-successor.md`가 맡는다.
- 정리: 10-17 이후 사람이 원하면 이 파일과 AGENTS-INDEX.md 포인터 줄을 지운다(백업 후).

## 흐름
1. 지시 증폭 — Grok Bot + Antigravity(agy): 사용자 아이디어를 빠르게 지시서/초안으로 만든다(brief_new → brief_lint PASS, Downloads sha MATCH).
2. 소스 수정 — Devin: 지시서대로 빠르게 고친다. 반드시 흔적을 남긴다:
   - ledger `data\agent-handoff\devin-<topic>-<id>\` 에 EVIDENCE.md, STATUS.md, **FOR_CODEX.md**
   - FOR_CODEX.md 필수 항목: 바꾼 파일:줄, 의도 1줄, 돌린 테스트와 결과, 안 돌린 것(NOT_RUN), 의심 지점, 남긴 TODO.
3. 조화·버그 정리 — Codex: 스스로 판단해 처리한다(문서 읽고 알아서 작업하는 방식).
   - 입력: 최근 Devin ledger의 FOR_CODEX.md + 해당 파일 diff(읽기 git, GIT_OPTIONAL_LOCKS=0) + 다른 세션 lease.
   - 할 일: (a) Devin 변경끼리, 또는 다른 에이전트 변경과의 충돌·중복 찾기 (b) 깨진 테스트·컴파일 오류 고치기 (c) 상수 하드코딩을 configs/*.yaml 변수로 옮기기 (d) 사용자가 모를 부작용을 CODEX_RECONCILE.md에 기록.
   - 수정은 focused 테스트 RED→GREEN, 백업 .bak-reconcile-<ts>, 파일당 동시 소유자 1명 유지.
   - Devin이 작업 중인 파일(lease 활성)은 건드리지 않고 다음 차례로 큐잉.

## 충돌 방지
- 같은 파일: Devin lease가 끝난 뒤에만 Codex 수정.
- 자주 고치는 파일(ChatWorkflow, LangChainConfig, HybridWebSearchProvider)은 한 번에 한 명.
- Codex가 Devin 의도와 다르게 고쳐야 하면 고치기 전에 FOR_DEVIN.md에 이유 1줄.
- 기존 금지 그대로: push/commit, 전체 테스트, .env 열람, 18180 재시작, 401/403/429 재시도, LangChain4j 1.0.1 고정.

## 완료 판정
Devin STATUS=DONE + Codex CODEX_RECONCILE.md에 충돌 0 또는 해결 목록 + focused 테스트 exit 0.
