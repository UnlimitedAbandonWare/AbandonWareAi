# DOT 역할 보호 · 비덮어쓰기 및 Grok → DOT 공식 위험 신호 전달 규약

- **작성일**: `2026-12-07 KST`
- **참조 정본**: `docs/agents-rules/DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md` (§5~§6), `docs/ops/dot-risk-2h-20261207/SIGNAL_RISK_CONTRACT.md` (`awx.dot-risk-signal-contract.v1`), `scripts/agy_dot_risk_guard.py`, `scripts/agy_dot_relay.py`

---

## 1. 5대 시스템·역할 분리 (상호 침범 및 덮어쓰기 절대 금지)

각 AI에 동일한 역할을 중복 부여하지 않고 서로의 사각지대를 보완하도록 아래 5개 평면을 엄격히 분리합니다:

| 시스템 식별자 / 표면 | 전담 역할 | 사각지대 및 상호 보완 주체 | 쓰기 금지 보호 경계 |
|---|---|---|---|
| **`grok_advisor`** (Grok 웹 프로젝트 / 전용 자문 Grok Bot) | AbandonWareAi 홈페이지(`/chat`)·검색·RAG·라우팅·UI 독립 기술 자문, 신규 기능 ROI 평가, GPT Pro 초안에 대한 제품·구조 반례 제시 | 로컬 실시간 파일 해시·프로세스 상태 직접 조회 불가 → Antigravity/Codex/SOL이 로컬 검증으로 보완 | 제품 소스, `DOT_MEMORY_PACK.md`, `DOT_OUTBOX.md`, `GROK_INBOX_FOR_DOT.md`, `agy_dot_relay` 원장, `.agents/skills-intent-index.yaml` 수정 금지 |
| **`chatgpt_dot`** (ChatGPT `UnlimitedAbandon DOT`) | 외부 보조 기억 배터리, 과거 결정·실패 패턴 회상, 검증된 인계 카드(`awx.agy-dot-relay-card.v1`) 기반 컨텍스트 보충 | 과거 기억이 최신 커밋 대비 오래될 수 있음 → `antigravity_desktop` / `local_codex_dot`가 지문(`inputSha256`)으로 현재성 검증 | 홈페이지 전담 기술 자문 역할을 DOT에 추가 금지 (기억 중계·위험 추적 집중 유지) |
| **`agy_dot_risk_guard`** + **`local_codex_dot`** | 2시간 증분 위험 신호 감지, `riskTier × evidenceGrade` 분리 판정, `riskId` N:1 중복 억제, 로컬 체크아웃·하네스 검증 및 사용자 보고 | 외부 클라우드 UI(`grok.com`, `chatgpt.com`) 직접 조회 불가(`INACCESSIBLE`) → 공식 패킷 반입·사용자 확인으로 보완 | 미검증 자문 의견을 `DIRECT_VERIFIED` `P0/P1` 경보로 자동 승격 금지 |
| **`gptpro_web`** (GPT Pro 웹 오프라인 ZIP) | 업로드된 ZIP 스냅샷 기반 다중 파일 심층 설계·패치 초안 도출 | ZIP 생성 이후 변경(`STALE_REF`) 및 라이브 런타임 사각지대 → **`grok_advisor`가 독립 반례로 견제**, SOL이 소스 검증 | `chatgpt_dot` 수신 영수증으로 출처 위장 금지 |
| **`product_rag_memory`** (`/chat` 제품 H2·벡터 메모리) | AbandonWareAi 실제 서비스 사용자의 대화 이력·첨부 그래프 기억 | 개발 에이전트 신호와 완전 무관 | 에이전트 신호·기억 평면과 절대 혼합 금지 (`agent_signal_bus.py:107-108`) |

> **명칭 충돌 주의 (`P0~P3` 3중 네임스페이스 구분)**:
> - **제품 표면 우선순위**: `P0 = 홈페이지 /chat`, `P1 = 공통 RAG/에이전트 역량`, `P2 = 외부 기기 어댑터`, `P3 = 보조 디버그(/interview)` (`UAW.txt:69`).
> - **DOT 위험 등급 (`riskTier`)**: `P0 = 데이터/소스 손실·다중 에이전트 오염 전파`, `P1 = 핵심 실패·허위 완료·중대 귀속 오류`, `P2 = 반복 비효율`, `P3 = 내부 원장 전용`, `UNCONFIRMED = 미확인` (`SIGNAL_RISK_CONTRACT.md:50-55`).
> - Grok 자문 시 두 체계를 섞어 쓰지 않고 반드시 `"제품 우선순위 P0(/chat)"` 또는 `"DOT 위험 등급 후보"`로 구분해 적는다.

---

## 2. 공식 전달 지원 여부 및 4관문 조건부 전달 경로

### 공식 지원 여부 확인 결과
- **`grok.com` → `chatgpt_dot` 직접 자동 클라우드 전송**: **공식 미지원 (`INACCESSIBLE`, `liveCrossProductVerified=false`)**. 비공식 브라우저 자동화·쿠키 복제·인증 우회 연결은 보안 정책상 금지한다 (`DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md:103-114`, `AGENTS.md` 계정 보호 규칙).
- **공식 지원되는 안전 전달 경로**: Grok이 중대한 설계 충돌을 발견했을 때 **사용자 또는 공식 Antigravity Desktop 세션이 로컬 소스로 실증한 뒤 기존 공식 가드·릴레이 도구를 통해 DOT에 전달**하는 2단 검증 경로를 사용한다.

### 중대 위험 신호 승격 4관문 (하나라도 미충족 시 DOT 승격 차단)

단순 의견, 미검증 가설, 중복 지적의 무분별한 승격을 막기 위해 아래 4관문을 모두 통과한 항목만 DOT 전달 패킷으로 내보냅니다:

1. **관문 1 — 출처·앵커 특정**: 제보 원천(`grok_advisor` 자문)과 로컬 검토자(`antigravity_desktop`)를 분리 기록하고, 구체적인 대상 경로(`normalizedTarget`), 원인 키(`causeKey`), 예상 피해(`impactCandidates`)가 특정되어야 한다. 단순 기술 선호나 일반 개선 아이디어는 즉시 제외한다.
2. **관문 2 — 로컬 소스·실행 실증 (`evidenceGrade` 검증)**: Grok의 원문 발언 자체는 `PEER_REPORTED_UNVERIFIED` 또는 `INDIRECT_INFERRED`일 뿐이다. 공식 Antigravity/로컬 세션에서 실제 `file:line` 해시·재현 명령·원장 레코드로 직접 확인한 경우에만 `DIRECT_VERIFIED`를 부여한다 (`agy_dot_risk_guard.py:196,249`는 입력 등급을 신뢰하므로 검토자의 사전 실증이 필수).
3. **관문 3 — 위험 등급 및 사용자 조치 필요성 (`riskTier`)**:
   - 확정 전달: `evidenceGrade == DIRECT_VERIFIED` 이면서 `riskTier in {P0, P1}` 인 중대 충돌만 승격한다.
   - 미확인 조건부 전달: 로컬에서 즉시 단정할 수 없으나 `conditionalTier in {P0, P1}` 이고 사용자 확인이 반드시 필요한 경우에만 `UNCONFIRMED`(미확인 명시 + 단일 확인 행동 1개)로 전달한다. `P2/P3` 및 일반 자문은 승격하지 않는다.
4. **관문 4 — `riskId` N:1 중복 억제 및 비덮어쓰기**:
   - `python -B scripts/agy_dot_risk_guard.py tick --signals-file <검증된_후보.json>`을 통과해 기존 `riskId`와 중복되지 않음을 확인한 뒤, `python -B scripts/agy_dot_relay.py export-to-dot`으로 공식 `DOT_PASTE_PACKET.md`(`from.system="antigravity_desktop"`, `to.system="chatgpt_dot"`)를 갱신한다.
   - 이 과정에서도 `data/agent-handoff/DOT_MEMORY_PACK.md` 및 기존 DOT/Codex 스킬 파일은 **단 1바이트도 덮어쓰지 않는다**.
