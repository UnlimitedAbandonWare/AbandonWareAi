<!-- BEGIN DEMO1-DEVIN-7ROLE-STABLE-CYCLE -->
# DEMO1-DEVIN-7ROLE-STABLE-CYCLE (T1 SSOT)
> 기준일시: 2026-11-17 14:35 KST / SSOT: docs/orchestration/DEVIN_7ROLE_HARMONY_BLUEPRINT.md

## 1. Devin 7역할 완전 비겹침 편제 원칙
Devin을 7개 인스턴스로 동시 구동할 때 각 작업자는 서로 겹치지 않는 독립 파일 집합과 도구 책임을 배정받아 충돌 타점을 원천 배제한다.
이 편제는 dependency-ready disjoint work가 있을 때 적용하는 최대 역할 분할이다. 고정 7기 상시 포화 목표가 아니며, 실제 동시 인스턴스 수는 `LIVE_STATE.md` admission, 호스트 CPU/RAM, 공급자 쿨다운, 준비된 비겹침 작업 수에 따라 0~7 범위에서 동적 조정한다.
- **Worker 1 (Core Backend & API Runtime)**: `main/java/com/abandonware/ai/...`, `main/java/com/example/lms/api/...`, `Start-RAG.bat`, `agent_run.cmd`
- **Worker 2 (RAG Strategy & Retrieval)**: `main/java/com/example/lms/service/rag/...`, Vector Store, LangChain4j 1.0.1 핀, `PromptBuilder`
- **Worker 3 (Display Surface & UI Stream)**: `main/resources/static/assets/display/**`, `chat.js`, `chat-trace-ui.js`, MRBD 600x600 레이아웃
- **Worker 4 (Dynamic DB State & LMSDB)**: `scripts/db_agent.py`, `data/lms.db`, SQLite WAL 모드 유지, 프리셋 쿼리 최적화
- **Worker 5 (Test Harness & Verification Runner)**: `src/test/java/**`, `src/test/js/**`, mock 하네스, 스모크 러너
- **Worker 6 (Lease, Lock & Queue Janitor)**: `scripts/agent_scope_lease.py`, `scripts/chan.py`, 만료 락 자동 회수, 큐 동기화
- **Worker 7 (AutoLearn & Documentation Harmonizer)**: `docs/wiki/**`, `scripts/wiki_refresh.py`, `DOT_MEMORY_PACK.md`, T0~T4 정합성

## 2. 빈출 도구 개량 및 침범 방지 강제 규칙
1. **Ripgrep 검색 격리**: 모든 에이전트는 검색 시 반드시 `--glob '!data/agent-handoff' --glob '!proc-toolkit' --glob '!.git' --glob '!var/backup'`를 포함하여 `permission_denied` 오류를 원천 차단한다.
2. **타임아웃 캡(범위 한정)**: 외부 CLI·탐침·짧은 watchdog처럼 hang-sensitive한 명령에는 도구/브리프가 허용하는 경우 기본 `--timeout 30`을 명시할 수 있다. completion-controlled 빌드·테스트·서버·dispatch 실행에는 이 값을 고정 상한으로 강제하지 않으며 완료 조건과 owned cancellation을 우선한다.
3. **API 무재시도 원칙**: TTS/외부 LLM 호출 실패(401/403/429) 시 재시도하지 않고 即時 소프트 폴백(텍스트 모드/캐시)으로 전환하며 API Fail-Loud 규격으로 기록한다.
4. **락 수명주기 및 격리**: 락 획득 실패 시 전체 작업을 중단하지 않고 독립 가역 파일부터 진행하며, 만료된 외래 락은 `agent_scope_lease.py reclaim` 또는 Janitor를 통해 격리한다.
5. **서버 기동·진단 분리**: `DEMO1-SPLIT-EXEC`에 따라 서버 기동과 URL 헬스체크는 별도 명령으로 수행하며, 포트 18180 재시동은 100% 무료이다.

## 3. 코덱스 자동 수신 및 5대 축 조화
- **성능·안정성·개량성·유지성·조화성**: Devin(물량/실행)과 Codex SOL 6.2(검수/최종판정)은 `data/agent-handoff/DEVIN_7ROLE_CURRENT_SPEC.json` 및 메모리 팩을 통해 작업 상태를 공유한다.
- Codex는 세션 진입 시 상기 7개 역할의 소유권을 검증하고, 산출물 해시 대조를 통해 채택/기각을 판정한다.
<!-- END DEMO1-DEVIN-7ROLE-STABLE-CYCLE -->
