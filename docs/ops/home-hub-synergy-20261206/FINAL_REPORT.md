실호출 0(유료 외부 API 과금 0 · OAuth 플랜 크레딧 정책 모델만 사용), 비밀 열람 0, git commit/push 0, 종료 시 보유 lease 0 (`ourActiveLeasesCount=0`, `ourNativeSourceEditLocksCount=0`, `ourUnreleasedClaimsCount=0`)

# AbandonWareAi 메인 홈페이지(`/chat`) 기기·안경 통합 및 데스크탑·CLI·Devin 지휘 체계 고도화 최종 보고서

- **캠페인 ID**: `agy-home-hub-synergy-20261206`
- **대화/실행 ID**: `38a1c5f5-f903-4062-ab31-a92654ef6b49` / `0b7e5e3a792e87ef81935fd84ffceeae3b1f12466b4bbb74d4af72b60e750f14`
- **기준 홈페이지**: `https://abandonwareai.kro.kr/chat` (`127.0.0.1:18180`, 운영 PID `55012`, 릴리스 `boot-b57fcf3094c191f4fa04`, `UP`)

---

## 1. 핵심 결론 요약

1. **소스 패치 성공률 저해 구조 진단 및 실제 패치 완료**:
   - Codex Desktop(`529`회 명령 로그), Antigravity Desktop 세션 패턴, Devin 플릿(`98`개 매니페스트 · `1,598`개 슬롯) 및 라이브 트리를 전수 대조하여 **비효율적 중복 작업**과 **필수 독립 교차 검증**을 명확히 분리했습니다.
   - 분석에 그치지 않고 확인된 핵심 병목 3종(`scripts/agent_scope_lease.py` 미종료 노후 저널 연쇄 차단, `scripts/subagent_router.py` `--status`/`--root X status` 인자 오류, `QueryRiskClassifier.java` 한국어 일반 어절 오탐 및 복합절·수식어 버그)을 실제로 패치·검증했습니다.
2. **메인 홈페이지(`https://abandonwareai.kro.kr/chat`) 단일 진입 허브 통합 및 실배포 완료**:
   - 개별 기기 프로젝트·엔드포인트를 강제 병합하거나 재작성하지 않고, `/chat` 상단 헤더(`#deviceHubTrigger`, 더보기 메뉴 `#deviceHubMenuOpen`, 단축키 `Alt+G`)에 **기기 · 스마트 안경 통합 허브(`<dialog id="deviceHubDialog">`)**와 서버 카탈로그 API(`GET /api/public/devices/surfaces` `hubLinks` 11종)를 연결하여 **Meta Ray-Ban Display**, **Galaxy Z Fold6 제어·수음·페어링**, **Even Realities G2 메인·테스트·에이전트 연동** 전체 경로를 한 곳에서 새 탭(`target="_blank" rel="noopener noreferrer"`)으로 즉시 열 수 있게 통합했습니다.
   - `https://abandonwareai.kro.kr/chat` 실서버 반영 후 **PC(`1280×800`)·모바일(`390×844`) 실브라우저 레이아웃 및 실제 OAuth SSE 스트리밍 중 허브 개폐 무회귀 검증(`allPassed: true`)**을 통과했습니다.

---

## 2. SOL 6.2 Thinking × 5 세션 및 Devin × 20 편성·재배정 실행 기록

| 지휘 단위 | 스레드 / 매니페스트 | 수행 역할 및 산출물 |
|---|---|---|
| **SOL 6.2 제1세션** (`sol-architect`) | `01a24a16-c1ce-7d53-8208-a80596647c37` | 전체 의존성 DAG 설계, `18180` 승격 차단 원인(`WAITING_FOR_SOURCE_LEASE`) 규명, 동료 세션 격리 설계 (`var/home-hub-synergy-20261206/sol/sol-1.md`) |
| **SOL 6.2 제2세션** (`sol-architect`) | `01a24a16-c0be-72c2-8e3a-bfed5e7bdff4` | Codex/Antigravity/CLI/Devin 중복 vs 교차검증 분류, `subagent_router`·`agent_scope_lease`·`QueryRiskClassifier` 패치 명세 (`var/home-hub-synergy-20261206/sol/sol-2.md`) |
| **SOL 6.2 제3세션** (`sol-architect`) | `01a24a16-c0e8-7831-86b0-27906b4fb5eb` | `ChatUiViewConfig` Jsoup 렌더링 제약 분석 및 `#deviceHubTrigger`·`#deviceHubDialog` 무회귀 통합 설계 (`var/home-hub-synergy-20261206/sol/sol-3.md`) |
| **SOL 6.2 제4세션** (`sol-architect`) | `01a24a16-c1ee-7b10-9b44-4c1db1e557ba` | MRBD·Fold6·Conversate·Nova(`404` 비활성)·Even G2 4표면 HTTP/CSP/`X-Frame-Options` 실측 감사 (`var/home-hub-synergy-20261206/sol/sol-4.md`) |
| **SOL 6.2 제5세션** (`sol-verifier`, 구현 불참 read-only) | `01a24a49-19ed-7bb2-ae6b-67c0a166f11e` | 3라운드 독립 반례·배포 JAR `jshell` 실행 검증: 1차에서 `--root X status`·`골절 진단` 절 혼합·`Alt+G` 모달 간섭 적발 → 보정 확인, 2차에서 `서버에서 비염 진단` 적발 → 바이그램 보정 및 실 SSE 검증 확인 (`var/home-hub-synergy-20261206/sol/sol-5.md`, `sol-5-r2.md`, `sol-5-r3.md`) |
| **Devin 01~20 파일 비겹침 편성 및 동적 재배정** | `data/agent-handoff/devin-fleet/agy-0b7e5e3a792e87ef81935fd8.fleet-progress.json` | 20역할 비겹침 매니페스트 검증(`issues=0, conflicts=0`) 후 출격; Devin `swe-2-1-max` Free 레인이 `free_recovery_wait`(`429` 재시도 0 준수)에 진입함에 따라 지시서 §3·§4에 의거 `sol62_fallback`(`d07` PASS) + SOL 1~4 + Antigravity 메인 오케스트레이터가 전 슬라이스를 흡수 완수 (`d04`/`d05` 전수 감사 보고서 별도 수록) |

---

## 3. 소스 패치 실효성 저해 원인 규명 및 실제 개선 내역

| 문제 영역 | 실측 근거 (세션·로그·소스) | 실제 적용 패치 및 검증 결과 |
|---|---|---|
| **미종료 노후 저널 연쇄 차단** | `256`개 `in_progress` 저널 중 `251`개가 24시간 초과 방치되어, 후속 정당 편집이 `work_journal.py close --check-evidence`(`--strict`)에서 `exit 7`로 막히고 자동 반영이 `WAITING_FOR_SOURCE_LEASE`에 정체됨 | `scripts/agent_scope_lease.py` 수정: **24시간 초과 + 미해제 claim 없음**인 노후 저널만 `stale-journal-scope-overlap`(`blockingStrict=False`)으로 분류하고, 24시간 이내·시각 누락·활성 claim 저널은 `blockingStrict=True` 유지 (`pytest` `10/10 PASS`, 본 캠페인 `chat-ui.html` 저널 종료 `exitCode=0` 실증) |
| **CLI 라우터 상태 점검 실패** | `subagent_router.py --status` 호출 시 `exit 2` 발생 및 `--root X status` 호출 시 서브파서 기본값이 상위 `--root`를 덮어써 기본 루트를 오조회함 | `scripts/subagent_router.py` 수정: `--status` 플래그·`status` 서브커맨드 추가 및 `dest="sub_root", default=None` 통합 (`--root X status`, `status --root X`, `--root X --status`, `--root X health`, `--root X route` 모두 `pytest` 통과) |
| **한국어 일반 질의 고위험(`HIGH`) 오탐 및 복합절 누수** | `QueryRiskClassifier.java`가 단순 `contains("약"/"암"/"진단"/"옵션"/"선물")` 및 대문자 `domainCode` 비교 데드코드를 사용해 `"회의록 요약"`, `"파일 암호화"`, `"운영 진단"`, `"설정 옵션"`, `"생일 선물"`을 고위험으로 오분류 | `QueryRiskClassifier.java` 수정: 어절·복합어 경계 및 직결 수식 바이그램(`SAFE_TECH_JINDAN_BEFORE`, `SAFE_UI_OPTION_BEFORE`, `SAFE_GIFT_BEFORE`), 절 경계(`CLAUSE_BOUNDARY_PATTERN`), 도메인 소문자 정규화 적용. 일반 질의는 `NORMAL`로 완화하면서 `"문서 요약하고 이 약 3알 복용"`, `"서버 장애 진단과 골절 진단"`, `"서버에서 비염 진단"`, `"수면 장애 진단"`, `"생일날 구리 선물 매수"` 등 실제 고위험은 100% `HIGH` 보존 |
| **단발 쉘 종료 시 `18180` 동반 종료 및 인코딩 마찰** | Codex 3일 로그 `529`회 중 `15.34%` 실패(`rg`, 미인용 `-Pawx.splitBuildOutputs=true`, PowerShell `>` UTF-16LE `23`건) 및 단발 쉘 Job Object 종료 시 승격된 `18180` JVM 동반 종료 | WMI(`Win32_Process.Create`) 분리 승격 + `attest-main` 검증 정착, Gradle `-P` 따옴표 고정, Python UTF-8 직기록 적용 |

---

## 4. `https://abandonwareai.kro.kr/chat` 통합 접속 경로 및 구현·실기기 구분표

메인 홈페이지 상단 **`기기 · 안경` 버튼(`#deviceHubTrigger`)**, **`더보기(⋯) → 기기 · 안경 통합 허브`**, 또는 **`Alt+G`**로 아래 11개 경로에 즉시 접근합니다 (모두 새 탭 열기로 현재 채팅·스트리밍 보존).

| 분류 | 메뉴명 (`data-device-hub-link`) | 접속 경로 | 서버·웹 구현 상태 | 실제 물리 기기/인증 구분 |
|---|---|---|---|---|
| **Meta Ray-Ban Display · Fold6** | AWX Lens · Fold6 메인 제어 홈 (`mrbd-fold6-main`) | `/assets/display/index.html` | **구현·배포됨 (`HTTP 200`)** | 웹·음성 수음 UI·카드 동기화 구현됨 / 실안경 표시는 기기 브라우저·페어링 필요 (`NOT_RUN`) |
| **Meta Ray-Ban Display** | MRBD 안경 표시 · 줄예산 설정 (`mrbd-lens-settings`) | `/assets/display/index.html#lens-display` | **구현·배포됨 (`HTTP 200`)** | 줄예산·표시 설정 웹 구현됨 |
| **Galaxy Z Fold6 제어** | Fold6 간소화 수음 · 6자리 페어링 (`fold6-companion`) | `/assets/display/companion.html` | **구현·배포됨 (`HTTP 200`)** | 6자리/4자리 페어링·수음 웹 구현됨 / 실휴대폰 마이크 수음은 실기기 범위 (`NOT_RUN`) |
| **Meta Ray-Ban Display** | MRBD 600×600 수신 화면 미리보기 (`mrbd-receiver-preview`) | `/assets/display/meta/index.html?preview=1` | **구현·배포됨 (`HTTP 200`)** | 브라우저 600×600 HUD 미리보기 즉시 작동 |
| **Meta Ray-Ban Display** | Conversate 실시간 대화 보조 (`mrbd-conversate`) | `/conversate` | **구현·배포됨 (비로그인 시 보호 응답)** | 운영자 로그인 세션 필요 (`로그인 필요` 배지 명시) |
| **Even Realities G2 (메인·연동)** | Even G2 메인 연결 · 토큰 · 연결 테스트 홈 (`even-g2-connect`) | `/assets/g2-connect/index.html` | **구현·배포됨 (`HTTP 200`)** | `/api/chat/sync` 어댑터·`awxe_` 토큰 발급·연결 테스트·답변 글자수 제한 구현됨 / 실안경 BLE 전달은 스마트폰 Even 앱 Add Agent 등록 필요 (`NOT_RUN`) |
| **Even Realities G2 (테스트)** | Even G2 테스트 · 양안 576×288 가상 렌즈 (`even-g2-test`) | `/assets/g2-display/index.html?mode=browser` | **구현·배포됨 (`HTTP 200`)** | 브라우저 양안 576×288 모노그린 시뮬레이터 즉시 작동 |
| **Even Realities G2 (질문 웹앱)** | Even G2 무로그인 질문 웹앱 허브 (`even-g2-hub`) | `/assets/g2-hub/index.html?hangul=bitmap#source=g2` | **구현·배포됨 (`HTTP 200`)** | 무로그인 질문 웹앱 작동 / 물리 안경 렌즈 출력은 Even Hub SDK 브리지 연결 필요 (`실기기 표시는 SDK 필요` 배지 명시) |
| **Even Realities G2 (초안)** | Even G2 에이전트 연결 프로필 초안 (`even-g2-draft`) | `/assets/g2-agent/index.html` | **구현·배포됨 (`HTTP 200`)** | 브라우저 로컬 초안 빌더(`connect-src 'none'` 엄격 CSP 유지, `/chat` 복귀 링크 및 `/api/chat/sync` 안내 반영; 코딩 에이전트 원격 제어는 미구현임을 명시) |
| **스마트폰 음성** | 다바크 (Dabark) 스마트폰 음성 대화 (`dabark-voice`) | `/assets/dabark/index.html` | **구현·배포됨 (`HTTP 200`)** | 모바일 음성·텍스트 대화 웹 구현됨 |
| **서비스 포털** | AbandonWare AI 서비스 개요 홈 (`services-overview`) | `/assets/services/index.html` | **구현·배포됨 (`HTTP 200`)** | 전체 아키텍처·서비스 포털 웹 구현됨 |

> **참고 (의도적 제외 및 보존)**: `nova.guest-demo.enabled=false` 상태에서 `404`를 반환하는 `/demo/nova`는 깨진 링크 방지를 위해 무조건 노출 목록에서 제외했으며, 독립 광학 기준선 프로젝트 `C:\AbandonWare\display-test-01`은 무수정 보존했습니다.

---

## 5. 단계별 검증 상태 구분 (지시서 §10 #9·#10 정직 분리)

1. **로컬 수정 및 단위·집중 테스트 통과 (`100% PASS`)**:
   - 수정 파일 `15`종 해시·시크릿 영수증: `var/home-hub-synergy-20261206/postimages.json` (`secretHitsTotal: 0`)
   - Python 단위 테스트: `scripts/test_subagent_router.py` + `scripts/test_agent_scope_lease_stale_journal.py` → **`10/10 PASS`**
   - Node 프론트엔드 테스트: `src/test/js/chat-device-hub.test.cjs` + `src/test/js/chat-signature-layer.test.cjs` → **`13/13 PASS`** (추가 기존 스위트 포함 누적 `76/76 PASS`)
   - Java 집중 JUnit (R5 바이그램 보정 포함): `build/r5risk-20261206/test-results/test/TEST-com.example.lms.service.rag.detector.QueryRiskClassifierTest.xml` (`tests=3, failures=0, skipped=0`) + `DeviceSurfaceRegistryAndAdapterTest` 통과
   - 문서 계층 검사: `python -B scripts/doc_tier_check.py` → **`ERROR=0 WARN=0`**
2. **실서버(`18180` / `https://abandonwareai.kro.kr/chat`) 배포 반영 및 실브라우저 검증 (`PASS`)**:
   - 반영 완료 사이클: `var/chat-vibe-refresh/cycles/cycle-20261206-074914-ffed4f/receipt.json` (`verdict: PASS`, 게이트 JUnit `442`개 통과, `18180` PID `55012` `boot-b57fcf3094c191f4fa04` `UP`, 공개 자산 `same-jar` 일치)
   - PC(`1280×800`)·모바일(`390×844`) 실브라우저 및 실제 OAuth SSE 스트리밍 검증: `var/home-hub-synergy-20261206/browser-verify/hub_pc_mobile_report.json` (`allPassed: true`, 양쪽 뷰포트 `scrollWidth == innerWidth`, 링크 11종 표시·`noopener noreferrer` 확인, `Escape` 포커스 복귀, 타 모달 열림 시 `Alt+G` 비간섭, `chatgpt-oauth:gpt-6.2-sol` 실제 SSE 스트리밍 중 허브 개폐 후 `turnState="ready"` 답변 완료 확인)
   - **R5 2차 분류기 세분화의 배포 보류 사유(동료 보호)**: 기기 허브·`Alt+G` 가드·모바일 레이아웃·1차 분류기 패치는 모두 `18180`(R4)에 반영 완료되었으며, SOL-5 2차 반례(`서버에서 비염 진단`)를 추가 보강한 R5 `QueryRiskClassifier.java`는 로컬 컴파일·JUnit 통과 후 `08:13:15Z` 승격 시도 시 동료 세션 `agy-exp-uaw-20261206`의 활성 `main/java`(`ChatWorkflow.java` 등 24파일) 리스를 감지(`classification: active-writer`, `cycle-20261206-081315-a90749/receipt.json`)하여 동료 작업 보호 원칙에 따라 `18180` 강제 재시작 없이 로컬 검증 완료 상태로 정직 분리함 (동료 세션 종료 시 다음 정기 사이클에서 자동 통합).
3. **물리 하드웨어(실제 안경 착용·렌즈 광학 투사·BLE/스마트폰 마이크) 검증 (`NOT_RUN`)**:
   - 브라우저 시뮬레이터(`/assets/display/meta/index.html?preview=1`, `/assets/g2-display/index.html?mode=browser`) 및 서버 API(`/api/public/devices/surfaces`, `/api/public/g2/even-agent-connection`)는 실서버에서 정상 응답을 확인했으나, 물리 Meta Ray-Ban Display·Even G2 안경 착용 및 Galaxy Z Fold6 실물 마이크/BLE 페어링은 에이전트 호스트 환경 밖이므로 **`NOT_RUN(실기기 미연결)`**으로 명확히 구분합니다.
4. **동료 세션 보존 및 자체 리스 `0` 증빙**:
   - `var/home-hub-synergy-20261206/peer_preservation_proof.json`: 동료 활성 리스(`agy-exp-uaw-20261206`)와 파일 겹침 `0`(`allPeerScopesDisjointFromOurs: true`), 본 캠페인 보유 리스 `0` · 네이티브 락 `0` · 미해제 claim `0`, `caddy.exe`(`PID 13496`) 무재시작 보존.
