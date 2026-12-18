# Project Status (demo-1)

> **기준 일시**: 2026-11-16 KST  
> **운영 원칙**: 2026-11-16 전환 체계(Devin 관리형 큐 단일화, Grok Bot 관제, Windows 예약 수집기)
> **2026-12-16 currency header**: 아래 `:43`의 `/chat` 최우선·중앙 배포 체계는 현재 운영 frame으로 유지한다. December 2026 ops evidence (`docs/ops/astra-architecture-20261208/REPORT.ko.md`, `docs/ops/astra-integration-f-20261208/REPORT.ko.md`, `docs/ops/astra-integration-f4-20261208/REPORT.ko.md`)와 `data/agent-handoff/LIVE_STATE.md`의 live admission을 우선 확인한다. Current official terms list Standard SWE-2.1 as Free in Devin Desktop and CLI on Pro, Max, and Teams with no announced end; the December 8 Pacific cutoff applies to trial plans. Confirm the executing plan at launch. 아래 `2026-12-09 17:00 KST` 무료 프로모션 문구는 post-cutoff historical note로 읽는다.

---

## 1. 런타임 및 네트워크 표면 현황
- **Spring Boot 메인 서버**: 포트 `18180` (정상 가동 가능, 재기동 완전 자유)
- **Primary Surface**: `/chat` (`http://127.0.0.1:18180/chat`, `https://abandonwareai.kro.kr/chat`)
- **스마트 안경 보조 표면**: 포트 `18182` Netty / `http://127.0.0.1:18180/assets/display/meta/index.html?preview=1` (MRBD 600×600 단안 HUD, URL 0개 원칙)
- **외부 검색/RAG**: [API 라우팅](kb/api/API_ROUTING.md)의 언어·표면별 검색 정책과 검토된 API 폴백을 적용하고, RAG 프롬프트는 `PromptBuilder`에서 구성

---

## 2. 에이전트 분업 및 디스패치 파이프라인
- **Devin (`swe-2-1-max` · legacy `swe-2-max`/`swe-2-flash-max` switchable)**:
  - [HISTORICAL/POST-CUTOFF 2026-12-16] 무료 프로모션 기간(`2026-12-09 17:00 KST`까지) 당시 기본 하위 모델은 `swe-2-1-max` (`reasoningEffort: "max"`, `standingTargetDevin=20`; 만료 24시간 전 알림 및 만료 시 공식 정책 재확인, Ultrafast·Cloud·유료 폴백 차단)였다. 현재 Free 자격은 상단 currency header와 launch-time 공식 정책 확인을 따른다. 기존 `swe-2-max`/`swe-2-flash-max` 연결 구조 보존.
  - 관리형 대기열 `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1`을 통한 단일 창구 접수.
<!-- LIVESYNC-20261116 (14:47 KST 사용자 승인 확정) dispatch.config.json 및 LIVE_STATE.md §0~1에 따라 Devin 상한은 999 무제한(실질 게이트: 신규 런당 여유 RAM >= 4GB 및 rate-limit 쿨다운)으로 복구 확정됨. -->
  - 독립 작업 동시 실행 지원 (API 연동, 서버 운용, 대규모 코드/문서 수정 전담; `configuredCeiling`은 `LIVE_STATE.md` §1 기준이며 `admission`은 CPU·여유 RAM·공급자 쿨다운·비겹침 범위로 판단). 위 2026-11-16의 Devin 999는 [HISTORICAL]이다.
- **Codex SOL 6.2 (`gpt-6.2-sol`)**:
<!-- LIVESYNC-20261116 pc_codex_gate.ps1 상한 999, 모델 gpt-6.2-sol ultra 기준. 아래 2개 표기는 증거 검수 분업 레인 권장 기준임. -->
  - 소스 품질 보증, 증거 검수 및 최종 판정 레인 (동시 최대 999, 검수 레인 2개 권장).
- **Grok Bot**:
  - 로컬 운영 총괄 관제, 요청 분류, 대기열 상태 모니터링 (`chan.py`, `GROK_DOT_CHANNEL.md`).
- **Antigravity (Agy)**:
  - 사용자 요청 분석, 문서 감사 및 지시서 작성, 디스패치 인계 및 상태 안내.

---

## 3. 문서 거버넌스 및 자동화
- **정기 문서 백업 정리 (`\AWX-DailyDocumentMaintenance`)**:
  - 매일 04:00 KST Windows Task Scheduler 가동 (`scripts/doc_maintenance.py`).
  - 30일 경과 백업 마크다운(`.preimage.md`, `.md.bak`)의 안전 격리 및 복원 지원.
- **문서 공백 수집 루프**:
  - 30분 주기 세션 로그 분석(`scripts/agy_documentation_evidence.py`), 품질/재현성 50% 미만 드래프트 문서 자동 추적.


---

## 4. `/chat` 최우선 집중·외부 기기 어댑터·중앙 배포 체계 (2026-11-26)
- **코어 집중 우선순위**: `https://abandonwareai.kro.kr/chat` (`18180`, 채팅/RAG/메모리/도구 호출) P0 최우선, 외부 기기는 `com.example.lms.device.*`(`DeviceSurfaceAdapter`, `DeviceSurfaceRegistry`, `/api/public/devices/surfaces`) P1 모듈형 어댑터로 통합.
- **중앙 배포·검증 자동화**: `scripts/chat_patch_verify_cycle.py` · `scripts/safe_service_port_ctl.py` · `scripts/central_exec_coordinator.py` · `run/g2-runtime/manage.py` · `scripts/chat_public_browser_verify.mjs` · `scripts/vibe_chat_autorefresh.py` 통합 운용(워커 포트 조작 차단, `graceful shutdown`, `./var/meta-display-db/lmsdb` 유지, 실패 시 자동 롤백 및 `failure-bundle.json` 수집). 상세 규약: `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`.
