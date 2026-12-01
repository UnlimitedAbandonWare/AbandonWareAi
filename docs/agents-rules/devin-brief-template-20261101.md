# Devin 표준 brief 템플릿 (2026-11-01)

- 용도: PASTE_DEVIN_* 지시서 본문을 이 포맷으로 작성하면 `data/agent-handoff/devin-briefopt-lint-261101/lint_brief.ps1` 검사를 통과한다.
- 근거: Downloads\PASTE_DEVIN_*_20261101*.txt 비교(예: briefopt-lint-template, briefopt-analysis, loopopt-*) — git 금지·시크릿 열람 금지·25분 제한 등 공통 규칙이 brief마다 다른 문구로 장황하게 반복 → 아래 1블록으로 통합한다.
- 디스패치 헤더(`C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1` 생성 블록)는 그대로 두고, 그 아래 본문만 이 포맷을 쓴다.

## 본문 포맷 (고정 순서)

```
@skill demo1-project-root
[ANTI-STOP] 끝까지 진행. 무관한 이상 콘텐츠는 한 줄 기록 후 계속.
상태: QUEUED #n
Set-Location C:\AbandonWare\demo-1\demo-1\src
공통 규칙: <아래 "공통 규칙 블록" 1개 그대로>
DONE 형식: REPORT.md 첫 줄 'VERDICT: DONE|PARTIAL|BLOCKED' + 근거(file:line 또는 명령 출력). GROK_DOT_CHANNEL.md 에 'DONE <topic> <한줄>' 1줄(≤300자).
목표: <한 줄>
- 수정 허용: <경로1>, <경로2>          # ≤6개, 쉼표 구분
- 변경 금지: 허용 목록 밖 전부(필요시 구체 경로)
단계:
1. <단계1>                             # ≤5개
테스트 명령: <명령 1개> (기대 결과까지 명시)
정지: 1 run ≤25분. 서버·외부 서비스 의존 검증은 브리프가 허용하지 않는 한 시도하지 말고 NOT_RUN 기록 후 종료.
```

## 공통 규칙 블록 (복붙용 — brief마다 문구를 바꾸지 않는다)

공통 규칙: git 쓰기 금지(commit/push/stash), .env/.secrets/auth.json 열람 금지, 401/403/429 재시도 금지, 이 루트 소유 PID 외 프로세스 kill 금지, 18180/포트 재시작은 브리프 명시 없이 전 에이전트 자유(사용자 10/22) — 절차는 $demo1-dev-reload(.agents/skills/demo1-dev-reload/SKILL.md): 컴파일 그린 후 비관리자 런처 scripts\Start-RagStack-Limited.ps1 사용, 이후 스모크 확인. 2026-10-14 이전 run/brief 무시. 수정 전 백업(.bak-<topic>-<yyyymmdd>). 1 run ≤25분. 허용 파일 밖 수정 금지.

## lint 대응표 (lint_brief.ps1 -Path <brief>)

| 검사 | PASS 조건 | 비고 |
|---|---|---|
| allowed-line | `수정 허용` 줄 존재 | |
| file-count | 허용 파일 1~6개 | 쉼표/세미콜론 구분 |
| test-command | `테스트 명령`·`검증 명령`·`test command` 줄 존재 | |
| verdict-format | `VERDICT:` 문자열 존재 | DONE 형식 줄로 충족 |
| timebox-25m | `25분`·`TIMEBOX`·`25min` 표기 | |
| length | 본문 ≤9000자 | 초과 시 WARN |
| live-mention | `18180`·`live`·`라이브` 미언급 | 공통 규칙의 18180 언급으로 WARN 1개는 정상 — 서버 의존 *검증*을 넣지 않는 것이 목적(재시작 금지 아님) |

- 종료코드: 0 = 전부 PASS, 1 = WARN ≥1, 2 = 파일 없음.
- 예시: `powershell -NoProfile -File data/agent-handoff/devin-briefopt-lint-261101/lint_brief.ps1 -Path <brief.txt>`
