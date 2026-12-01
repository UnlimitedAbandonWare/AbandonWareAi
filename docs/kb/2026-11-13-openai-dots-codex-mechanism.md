# OpenAI Dots & Codex 연동 메커니즘 아키텍처 정본 (2026-11-13)

> **문서 상태**: SSOT 정본 (Knowledge Base)  
> **적용 대상**: 모든 자율 에이전트 (Devin, Codex SOL 6.1, Antigravity, Grok Bot)  
> **출처 기준**: OpenAI 공식 발표(GPT-6 Astra & Dots), Codex App Server 아키텍처 사양, 최신 웹 리서치

---

## 1. 개요 및 배경지식 공백 (Context Void) 해소

### 1.1 패러다임 전환: Ephemeral Chat → 24/7 Always-On Persistent Agents
기존의 AI 어시스턴트는 사용자가 프롬프트(질문)를 입력하고 창을 켜두는 동안에만 동작하는 **단발성 요청-응답(Ephemeral Request-Response)** 모델이었습니다. 사용자가 창을 닫거나 자리를 비우면 컨텍스트와 실행 흐름이 중단되었습니다.

2026년 11월 공개된 **OpenAI Dots**(기반 플래그십 모델: **GPT-6 Astra**)는 이러한 한계를 완전히 극복한 **24/7 상시 지속형 자율 에이전트(Always-On Persistent Autonomous Agent)** 인프라입니다.
* 사용자가 오프라인이거나 수면 중이어도 백그라운드에서 장기적인 목표(Goal)를 지속 추적·조사·조율합니다.
* 각 Dot은 전용 **클라우드 컴퓨터 샌드박스(MicroVM Linux Userland)**, 헤드리스 브라우저, 터미널 실행 환경을 독립 점유합니다.
* 필요 시 전문 도메인 에이전트(특히 소프트웨어 엔지니어링 전담 **Codex**)를 하위 워커로 동적 스핀업하여 작업을 위임합니다.

---

## 2. 흔한 오해 및 틀린 정보 교정 (Misconceptions Corrected)

| 구분 | 흔한 오해 / 틀린 정보 (❌) | 정정된 공식 아키텍처 사실 (✅) |
| :--- | :--- | :--- |
| **정체 및 성격** | 단순 프롬프트 템플릿이나 기존 ChatGPT의 리브랜딩 수준이다. | **독립 MicroVM 클라우드 컴퓨터**를 점유하고 브라우저/터미널을 직접 제어하며 24시간 자율 가동되는 지속형 에이전트 시스템. |
| **Codex와의 관계** | DOT가 새로 나와서 Codex를 완전히 대체하거나 폐기시켰다. | **상호보완적 역할 분담 (Coordinator ↔ Specialist)**. Dot은 상위 조율자/감독관이며, 심층 코딩/빌드/테스트는 **Codex**에게 스레드를 생성해 위임함. |
| **demo-1 내부 dot과의 혼동** | demo-1 내부의 레거시 로컬 dot(gpt-6.1-sol) 스크립트와 동일한 것이다. | **개념 분리 필수**. demo-1의 dot은 프로젝트 내부의 Codex CLI/SOL 6.1 하네스 명칭이며, OpenAI Dots는 클라우드 기반 24/7 영속 에이전트 플랫폼임. |
| **통신 방식** | 단순 HTTP REST API 단발 폴링으로 통신한다. | **Codex App Server 아키텍처**: 양방향 JSON-RPC 프로토콜(`stdio`/IPC), 영속 세션 프리미티브(Threads & Turns), 실시간 diff 스트리밍. |
| **장기 실행 메모리** | 무한정 프롬프트를 길게 붙여서 컨텍스트 오버플로우가 난다. | **컨텍스트 압축(/responses/compact)** 및 암호화 잠재 표현(`encrypted_content`), OS 상태 체크포인팅/동면(Hibernation) 기술 적용. |

---

## 3. 우선순위 계층별 핵심 메커니즘 (Priority Hierarchy)

```
[P0: 최우선 코어] Dot ↔ Codex 동적 위임 & JSON-RPC 제어 프로토콜
       │
[P1: 런타임/보안] 전용 MicroVM 클라우드 샌드박스 & IPI 격리 방어
       │
[P2: 지속성/최적화] Context Compaction (/responses/compact) & State Hibernation
       │
[P3: 외부 확장] 4,000+ Workplace App 연동 & 무인 비동기 보고 체계
```

### 3.1 [P0] 최우선 코어: Dot ↔ Codex 동적 위임 메커니즘
1. **역할 분담 (Role Specialization)**
   * **OpenAI Dots (Coordinator/Supervisor)**: 사용자 목표 인지, 장기 일정/슬랙/이메일 모니터링, 다중 프로젝트 상태 관리, 4,000+ 앱 연계, SWE 작업 발생 판단.
   * **Codex (SWE Specialist Worker)**: Git 워크트리 조작, 소스코드 수정, 컴파일/테스트 하네스 구동, 리그레션 검증, PR/커밋 합성.
2. **위임 라이프사이클 (Delegation Lifecycle)**
   * **[트리거]** Dot이 이슈 트래커(GitHub/Jira) 또는 슬랙에서 버그/기능 요청 포착.
   * **[스레드 기동]** Codex App Server에 JSON-RPC 호출: `threads/create`, `turns/start`를 통해 고립된 코딩 샌드박스 생성.
   * **[실시간 관제]** Dot이 Codex의 실행 상태(`RUNNING`, `AWAITING_APPROVAL`, `STREAMING_DIFF`)를 모니터링.
   * **[검수 및 수렴]** Codex의 테스트 통과 확인 후 PR 생성 승인 및 Dot의 사용자 채널(Slack/Teams) 완료 보고.

### 3.2 [P1] 런타임 및 보안 샌드박스 (Runtime & Isolation)
* **MicroVM 격리**: 각 Dot/Codex 인스턴스는 호스트 OS와 격리된 임시 컨테이너/MicroVM에서 동작하여 파일시스템 및 시스템 권한 오염 방지.
* **간접 프롬프트 인젝션(IPI) 차단**: 웹 브라우징이나 외부 문서 크롤링 시 악성 프롬프트가 주입되더라도 실행 권한을 MicroVM 내부로 봉인.
* **오프라인 무인 가드레일**: 읽기 전용(Read-only) 분석은 완전 자율, 프로덕션 배포/비용 발생 작업은 사전 지정된 사용자 승인 정책(Auto-Approve 범위) 준수.

### 3.3 [P2] 지속성 및 컨텍스트 압축 (State Checkpointing & Compaction)
* **Prompt Caching 최적화**: 정적 시스템 프롬프트 및 도구 정의를 최전방 배치하여 캐시 히트율 극대화.
* **Context Compaction**: 대화 및 작업 턴이 길어지면 `/responses/compact` 엔드포인트가 실행 이력을 암호화된 잠재 벡터(`encrypted_content`)로 압축, 토큰 고갈 방지.
* **State Hibernation**: 유휴(Idle) 상태 전환 시 OS 메모리 diff 및 작업 상태를 직렬화하여 콜드 스토리지에 보관 후, 트리거 발생 시 밀리초 단위로 복원.

### 3.4 [P3] 외부 앱 생태계 및 멀티모달 알림 (Workplace Integration)
* **4,000+ Enterprise Integration**: Slack, Teams, Google Workspace, GitHub 등과 네이티브 양방향 연동.
* **다채널 알림**: 긴급 차단(Blocker) 발생 시 슬랙 멘션, 대시보드 핑, 음성 통화 인터페이스로 사용자 즉각 호출.

---

## 4. demo-1 에이전트 시스템 매핑 및 실무 가이드

| OpenAI 원형 개념 | demo-1 매핑 엔티티 | 실무 권장 역할 및 행동 지침 |
| :--- | :--- | :--- |
| **Dot (Coordinator)** | **Antigravity (agy) & Grok Bot** | 사용자의 1차 요청 수신, 요구사항 분석, 오케스트레이션, Devin/Codex 디스패치 및 종합 보고. |
| **Codex (SWE Specialist)** | **Codex SOL 6.1 (`gpt-6.1-sol`)** | 고난도 자바/아키텍처 소스코드 분석, 단위 테스트 검증, 정밀 코드 리뷰. |
| **Devin (Autonomous Worker)** | **Devin CLI (`swe-2-max`)** | API 파이프라인, 대규모 구현, 서버 운용, 장기 실행 태스크 전담. |
| **JSON-RPC Harness** | **`auto_route.cmd` & `chan.py`** | 에이전트 간 비동기 메시징, 핸드오프, 상태 동기화(`DOT_MEMORY_PACK.md`). |

---

## 5. 결론 및 에이전트 행동 수칙
1. **역할 혼선 금지**: 본체(Dot/agy)는 오케스트레이션과 상태 유지를 맡고, 실무 구현은 전문 하위 에이전트(Codex/Devin)에게 위임한다.
2. **단일 턴 완결성 유지**: 배경지식의 불확실성은 즉각적인 웹서치 및 정본 문서 확인을 통해 해결하고, 사용자에게 불필요한 중간 질문을 던지지 않는다.
3. **규격화된 시그널 활용**: 에이전트 간 핸드오프는 `docs/agents-rules/DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md`에 정의된 기계 가독형 시그널 형식을 준수한다.
