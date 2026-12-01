# DEVIN-ROLE-INVENTORY (2026-10-12, devin-grok-takeover-kit-2e59a59f)

Grok 이관 준비 키트 WP2 산출물. Devin이 이 체크아웃에서 실제로 수행한 작업 유형의 인벤토리다.
근거: `Downloads\PASTE_DEVIN_*.txt` 09-27~10-12 누적 수십 건(10-11/10-12만 25건+), `data/agent-queue/devin.md`,
`docs/GROKBOT_BOT_RULES.md` F2, `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md` §2.

표기: `사실` = 이 체크아웃에서 확인, `추정` = 간접 근거, `근거 부족` = 미확인.

## 역할 SSOT

- F2(GROKBOT_BOT_RULES): "데빈 = 원인 모르는 상태에서 실서버 돌리며 찾는 자유형 작업·라이브 검증" (사실)
- ECONOMY §2: "Devin: 소스 수정·테스트·라이브 검증의 기본 실행자. Grok Bot이 증폭한 PASTE_DEVIN_* 지시서를 받는다" (사실)

## 작업 유형 표

| # | 유형 | 실제 사례 (근거) | 특성 | 빈도 |
|---|------|------------------|------|------|
| T1 | 자유형 원인 조사 | meta-display-5h-autonomous(memory_tier HTTP500 추적), codex-debug-failures, debug_events_misclassify_fix, soniox-ws-bearer-auth(벤더 SDK 내부 dist/index.mjs 분석) | 원인 미상·범위 열림·다중 도구 | 높음 |
| T2 | 라이브 서버 검증 | leftovers-verify V1~V7(18195 /chat 200, X-Model-Used, ForceRestart 검증), fresh /chat HTTP200·title 판정 | local 18180→두 번째 인스턴스→공개 단일 smoke 순서 | 높음 |
| T3 | .env 키 필요 실행 | leftovers-activate W1: ".env 읽기 제한이라 기동 스크립트는 Devin에 위임"(devin.md 큐, 사실); 임베딩 gateway shadow(EMBED_* env) | Grok Bot은 PermissionDenied로 불가 → Devin 전담 | 중간 |
| T4 | 두 번째 인스턴스 운영 | scripts\start_second_instance.ps1 18190~18199 start/status/stop, H2 스냅샷, 소유 포트 정리(F11) | 상태 변경 검증의 표준 표면 | 높음 |
| T5 | 소스 패치 + focused 회귀 | soniox Java Bearer 전환(soniox-bearer-auth-880f62c5), LangChainConfig gateway 분기+테스트, skill-contradiction-fix | 최소 diff, RED→GREEN, lease 규칙 | 높음 |
| T6 | 브라우저·렌더링 검증 | display/index.html 탭 렌더, [devin-test] 접두사 공개 채팅 ≤3회(U3) | 공개 쓰기 상한 엄수 | 중간 |
| T7 | 플러그인·PC 자동화 보조 | mouse-nudge-keepalive(절전 방지), launcher-mutex-unstick-and-guard(재기동 창 교착) | OS 수준 잡무, 되돌리기 가능 | 낮음 |
| T8 | 문서·규칙·스킬·인덱스 정비 | agents-md-budget-recovery(AGENTS.md 31626→30129B), skills-intent-index intent 추가+router_probe, SKILL.md 작성 | add-only, .bak 백업 | 중간 |
| T9 | 도구·스크립트 제작 | compaction_audit.py·resume_card.py(tools\codex-context), friction_kit 부속, 디스패처 | stdlib 우선, 테스트 동반 | 중간 |
| T10 | 큐 소화·세션 감독·보고 | devin.md 큐 항목 처리, session-supervisor(3 지시서 병렬 판정), work_journal/checkpoint/STATUS | 판정·기록·handoff | 높음 |

## 큐 잔여 시그니처 (data/agent-queue/devin.md, 2026-10-12 확인)

- F5 owned second-instance verification(18197·18199 외부 예약 → 소유자 해제 필요)
- ATTACHMENT-c3630780 full-API latency (E1 후보 승격 후 잔여)
- soniox-node-sdk-ws-bearer-auth(P2, vendor deprecation 전 버전 범프 필요)
- 자주 고치는 파일(ChatWorkflow·LangChainConfig·HybridWebSearchProvider) 동시 소유자 1명 제한 유지

## 이관 시 주의 (추정 포함)

- T3(.env)는 Grok Bot이 구조상 불가 → 어댑터 없이는 이관 불가(WP3 CANNOT).
- T1·T2는 Grok CLI 로컬 에이전트로 커버 가능하나 현재 `grok` 미인증 상태(WP1: CLI FOUND, `grok models` = not authenticated).
- T6 공개 쓰기는 어느 실행자든 동일 상한([devin-test] ≤3) 적용.
