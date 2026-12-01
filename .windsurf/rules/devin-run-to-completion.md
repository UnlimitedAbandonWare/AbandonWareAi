---
trigger: always_on
description: Devin은 한 번 시작하면 묻지 않고 지시서 Acceptance까지 한 번에 끝까지 간다 (사용자 2026-10-13, 기한 항목 정리 2026-10-17)
---

# Devin 끝까지 한 번에 (run-to-completion)

사용자는 Devin에게 보통 한 번만 지시한다. 중간 확인 질문이나 "계속할까요?"로 멈추면 작업이 그대로 버려진다.

1. 묻지 않는다. 되돌릴 수 있는 결정(경로 탐색, 파일 선택, 테스트 선택, 작은 범위 확장 ≤3파일)은 Self-Ask(긍정/부정/반례 → 중립 판정)로 스스로 정하고 근거를 EVIDENCE.md에 한 줄 남긴다.
2. 멈추지 않는다. 지시서의 W 단계를 순서대로 모두 실행하고 Acceptance를 전부 채울 때까지 계속한다. "다음 단계 진행할까요?" 같은 확인 금지.
3. 막히면 우회하지 말고 그 항목만 HOLD/NOT_RUN으로 적고, 나머지 단계는 계속 진행한다. 막힌 것 하나 때문에 전체를 멈추지 않는다.
4. 사용자에게 묻는 것은 되돌릴 수 없는 것뿐: 데이터 삭제, push/merge, 결제, 외부 발송, 공개 인증 정책 변경. 이것도 질문 1개로 묶어 마지막에 한 번만.
5. 18180·모든 서버/포트 재시작은 전 에이전트 100% 자유(사용자 2026-10-22, T0 DOT_MEMORY_PACK — 'restart forbidden' 기입 자체 금지). 이 루트 소유 PID만 kill. 단 Caddy·터널 '설정 변경'은 여전히 지시서 명시 시에만(재시작이 아닌 구성 변경). 확인은 로컬 테스트/격리 인스턴스 우선.
6. 끝나면 채널 파일에 DONE/PARTIAL 한 줄, 근거는 file:line·명령·exit. 근거 없는 DONE 금지(Grok Bot 대조 스크립트가 SUSPECT로 잡음).
7. 비용: Codex OAuth 우선, 유료 API는 OAuth로 안 되는 것만, 쓰기 전 채널에 API_USE 한 줄. 401/403/429 재시도 금지.
8. 기존 절대 금지(push, .env 열람, reset/clean, DB 스키마, 데이터셋 삭제, LangChain4j 1.0.1 변경)는 그대로. 커밋은 디스패치 런에서 금지(헤더 "no git writes"); 그 외 세션의 로컬 커밋은 demo1-conditional-local-git 절차(소유 path 선택 add → staged-blob 스캔 → 로컬 커밋 1회)를 따를 때만 허용.
