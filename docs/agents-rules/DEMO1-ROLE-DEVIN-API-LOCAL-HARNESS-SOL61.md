# DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61 (T0/T1 SSOT)
> 확정: 2026-11-10 사용자 결정 SSOT, 2026-11-16 관리형 큐 단일화, 2026-11-19 SOL 6.2 승격(와전 교정)

## 1. 3대 에이전트 핵심 역할 분담
1. **Devin (`swe-2-1-max` · legacy `swe-2-max`/`swe-2-flash-max` switchable preserved)**:
   - **모델 및 과금 방어**: 무료 프로모션 기간(`2026-12-09 17:00 KST`까지) 기본 하위 모델은 `swe-2-1-max` (`reasoningEffort: "max"`). Ultrafast(`*-lightning`)·유료 Cloud(`--cloud`)·유료 모델 자동 폴백은 차단하며, 만료 24시간 전 알림 및 만료 시 공식 정책 재확인(`swe21_policy.py`)을 거친다.
   - **담당**: 대규모 소스 탐색·웹검색·디버깅·패치·테스트·보고서 작성, 외부 API 파이프라인 연동, 서버 운용 (Start-RAG, 18180, 18190, Caddy 프록시).
   - **동시성**: 풀 목표 `standingTargetDevin=20`. `configuredCeiling`은 `LIVE_STATE.md` §1의 디스패처 설정을 따르며 `admission`은 CPU·여유 RAM·공급자 쿨다운·비겹침 범위로 판단한다.
   - **원칙**: `LIVE_STATE.md`의 신규 실행 RAM 기준과 파일 비겹침을 준수하고, rate-limit 발생 시 쿨다운을 따르고 429를 재시도하지 않는다.
2. **로컬 하네스 (Local Test Harness)**:
   - **담당**: 단위 테스트 실행, 목(Mock) 서버 점검, `run-smoke.ps1`, 린트 및 로컬 규약 검증.
   - **원칙**: 최소 격리 환경에서 빠른 피드백 제공, 외부 유료 API 직접 호출 최소화.
3. **Codex SOL 6.2 (`gpt-6.2-sol` ultra)**:
   - **담당**: 핵심 아키텍처 설계, 고난도 소스 결함 수복, 산출물 통합 검수 및 최종 판정.
   - **동시성**: 동시 최대 2개 검수 레인 집중 운용 (상위 총괄 관제 레인).

## 2. 모델 및 호출 비용 우선순위 (Cost & Auth Hierarchy)
1. **1순위 AUTH (OAuth)**:
   - `chatgpt-oauth:*`, `gpt-6.2-sol`, `gpt-5.6-luna`, Codex CLI OAuth 등 로그인 세션 우선 활용.
2. **2순위 API (Paid/Remote API)**:
   - 원격 유료 API (OpenAI, Anthropic, Gemini) 호출.
3. **3순위 Local / Free Fallback**:
   - 하네스 및 로컬 검증기 위주, Ollama 등 로컬 모델은 최후 보조 수단으로만 사용.

- **일반 브라우저 `/chat` OAuth 전용 정책**. 답변과 해당 요청의 보조 LLM 생성에는 기존 ChatGPT/Codex OAuth 로그인 세션만 사용한다. 대체 경로는 기존 계정 소유권과 사용 권한 범위에서 이용 가능한 ChatGPT/Codex OAuth 세션 및 모델로 한정하며, 모든 API 키 기반 폴백을 금지한다. 비채팅 제공자에는 위 일반 우선순위를 적용한다.

## 3. 운영 연계 규약
- 요청 분류 및 대기열 안내: Grok Bot 또는 Antigravity가 담당하며 실행 디스패치는 `devin_dispatch.ps1` 단일 대기열로 인계한다.
- 동일한 작업 요청은 대기열에 한 번만 등록한다.
- 판정 SLA: 작업 완료 후 60분 이내 근거 검수 및 최종 판정을 완료한다.
