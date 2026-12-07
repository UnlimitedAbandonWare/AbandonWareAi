# AbandonWareAi UAW 연결 시너지·에이전트 중심 아키텍처·목표 전환 고도화 최종 보고서

```text
RESULT: PARTIAL - 로컬 소스·문서·집중 회귀 287/287 PASS(VERIFIED_PENDING_APPROVAL) 및 PC·모바일 브라우저 실측 PASS 완료; 운영 18180 무재시작 원칙에 따라 신규 Java 클래스는 PENDING_SERVER_REFLECTION, 실물 웨어러블 하드웨어는 NOT_RUN
EVIDENCE: python -B scripts/common_verifier.py verify --spec var/uaw-agent-synergy-20261207/common_verifier_spec.json --root . -> code=0 (VERIFIED_PENDING_APPROVAL, testCount=287, skipped=0, failures=0, digestMatches=true)
```

- **작성일**: 2026-12-07 KST
- **지휘 환경 / 주력 모델**: Antigravity Desktop / Carbon High
- **실행 함대**: `SOL 6.2` (`gpt-6.2-sol`) × 5 + `Devin` (`swe-2-1-max` Free) × 20 (`20/20 DONE/PASS`)
- **대상 브랜치 / 로컬 HEAD / 웹 사전 분석 커밋**: `codex/owned-runtime-browser-restart` / 로컬 `HEAD` `8d8b2c8f91f3e9b47c6be57139b2250cf0717b96` / GitHub `5ea6032a717ea81eeaefd5269619f1589c741fed` (`Source-Commit: 8d8b2c8f...` 일치 확인)
- **작업대장 / 캠페인 ID**: `uaw-agent-synergy-20261207-de4f52c8` / `uaw-agent-synergy-20261207`
- **가드레일 준수 영수증**: `Git 커밋·푸시·add -A 0건`, `비밀값·토큰 열람/출력 0건`, `신규 유료 API 지출 0건`, `운영 18180·caddy.exe 재시작 0건`, `종료 시 소유 편집 리스 0건`

---

## 1. 최상위 목적 정렬 결과 (`P0 ~ P3` 에이전트 중심 재정립)

기존 `UAW.txt:68-73` 및 `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md`가 P0를 RAG·검색·백엔드 파이프라인 품질 중심으로 서술하던 구조를 지시서 §1·§5에 맞춰 **통합 에이전트 플랫폼 및 홈페이지(`/chat`) 즉시 사용성** 중심으로 재정립했습니다(`doc_tier_check.py`: `ERROR=0 WARN=0`).

- **P0 — 통합 에이전트 플랫폼 목적 달성 및 홈페이지(`/chat`) 사용성**: 사용자 의도 이해 → 작업 계획 수립 → 적합한 모델·도구·전략 선택(단순 요청은 직접 응답 허용) → 안전한 실패 복구 → 결과 검증·전달 → 후속 컨텍스트 연결. 개발자·면접관·일반 사용자가 웨어러블 페어링이나 토큰 설정 없이 `/chat`에 즉시 진입해 대화 가능함을 고정.
- **P1 — 에이전트 목적 달성을 지원하는 공통 역량**: RAG·GraphRAG, 웹 검색, 영속 메모리, 관계 그래프, MCP·도구 호출, 코드 분석·실행, 근거 검증, Self-Ask, 멀티 에이전트 협업. 외부 웹 검색 금지와 내부 RAG/GraphRAG·에이전트 실행 여부를 개념·코드 모두에서 분리.
- **P2 — 선택적 외부 기기 및 특수 입출력 어댑터 (`com.example.lms.device.*`)**: `DeviceSurfaceRegistry` 기반 `even-g2`, `meta-rayban-display`, `smartphone-dabark`, `wearable-generic`, Fold6 컴패니언. 기기 전용 제약·시각 게이트(`DEMO1-MRBD-VISUAL-GATE`, `DEMO1-LENS-VISUAL-VERIFY`, `DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD`)는 해당 기기 경로 또는 공용 경계가 기기 출력에 영향을 줄 때만 조건부 활성화.
- **P3 — 실험적 기능 및 특수 목적 보조 계층 (`/interview` 등)**.
- **공통 승격 게이트**: `scripts/chat_patch_verify_cycle.py --target main`은 P0~P2 변경의 안전한 중앙 빌드·검증·롤백 관문으로 보존.

---

## 2. 2026년 5~10월 메커니즘과 12월 현재 코드 선행 대조표 (7종 상태 분류)

커밋·파일 이력(`D01~D05` 및 `SOL-01~03` 독립 대조) 결과, 5~6월 이력은 `2026-06-26`(`c90a5d2c`/`bb2424c5`) 정제 스냅샷에서 출발하며, 7~8월(`ee67ce66`, `c2fe749d`, `4044170b`) 코어 폴백·소유권 설계, 9월(`7fdef505..a37f5047`, `Abandon_X.txt`) 디스플레이/sourceSet 경계, 10월(`1c57582e` `selfask_triad.py`, `6a8d0cd2` `demo1_goal_switch_barrier.py`), 12월(`ff26b05b` 5계층 동적 RAG, `159c7bf1` `DeviceSurfaceRegistry`, 12/6 홈페이지·UAW 패치)로 이어집니다.

| 메커니즘 / 컴포넌트 | 도입·주요 변경 시점 | 수정 전 상태 분류 (7종) | 코드·호출 근거 및 이번 조치 |
|---|---|---|---|
| 코어 `ChatService`·`PromptBuilder`·`HybridRetriever`·5계층 `DynamicRagRoutePolicy` | 2026-06-26 기반 → 2026-12-01 `ff26b05b` | **1. 현재 활성화되어 정상 연결됨** | `/api/chat/stream` 및 `/api/chat/sync` 메인 경로에서 정상 작동. 중복 라우터 생성 없이 유지 |
| 외부 웹 검색 금지 + 내부 RAG/GraphRAG 필수 결합 (`ConstraintRoutingResolver` → `SearchDecisionService`·`ChatWorkflow`) | 2026-10-07 → 2026-12-06 | **5. 중복 구현으로 인해 정책이 충돌함** | `ConstraintRoutingResolver:554`는 `web=FORBIDDEN, rag=REQUIRED, graph=REQUIRED`를 반환하나 `SearchDecisionService:548`·`ChatWorkflow:1793,2509`가 일괄 `DIRECT_ANSWER`/`useRag=false`로 덮어씀 → **WP1 최소 패치로 해결** |
| `DeviceSurfaceRegistry` 동적 프로필 분기 (특히 `SmartphoneDabarkSurfaceAdapter` vs `G2ConversationManager`) | 2026-12-01 `159c7bf1` | **2. 구현은 존재하지만 실제 호출자가 끊어짐** | `G2ConversationManager` `@Component`가 항상 먼저 진입해 `registry.resolve`를 우회하고 Dabark까지 G2 600자·10줄·0-URL 포매터로 강제 → **WP2 최소 패치로 연결 복구** |
| `DeviceSurfaceSupport.formatForProfile` 비-G2 무URL 어댑터 포매팅 | 2026-12-01 `159c7bf1` | **5. 중복 구현으로 인해 정책이 충돌함** | MRBD(8줄)·Generic Wearable(12줄)이 `G2CitationFormatter`를 공유해 10줄 상한·코드블록 삭제·점(`.`) 식별자 삭제가 누수 → **WP2에서 G2 전용 격리** |
| `MetaRaybanDisplaySurfaceAdapter.matches` vs 라이브 `/api/assist/display/*` | 2026-09~10 → 2026-12-01 | **3. 기존 구현 대체 후 소비자가 갱신되지 않음** | 라이브 컨트롤러(`DisplayConversateController:601`)는 `/api/assist/display/*`를 쓰나 어댑터는 `/api/display`만 매칭 → **WP2에서 `/api/assist/display` 추가** |
| `G2AgentAnswerPipeline.shouldSearch` 명시적 웹 검색 금지(`C05`) | 2026-11-10 → 2026-12 | **4. 일부 환경에서만 정상 작동함** | 공개 `/chat`은 `"Do not use the web... official..."`을 차단하나 네이티브 파이프라인 정규식은 누락 → **WP2에서 공용 `isExplicitAutoSearchOptOut` 연결** |
| `/api/chat/sync` 세션 트레이스 `surface="display"` 고정 (`ChatApiController:2733`) | 2026-09~10 Display 초기 설계 | **6. 과거 목적에는 적합하지만 현재 목적에는 부적합(누수)** | 일반/브라우저 `/api/chat/sync`까지 `surface="display"` 및 `metaDisplayDbExport`로 기록 → **WP3에서 `traceSurface` 분리 + `display-core.js` 헤더 명시** |
| `demo1_goal_switch_barrier.py` 읽기 전용 `check` & `agent_preflight.py` 호출 | 2026-10-09 `6a8d0cd2` → 11월 `auto-reap` 추가 | **5. 중복 구현으로 인해 정책이 충돌함** | 초기 10/9 구현은 순수 읽기 전용이었으나 `auto-reap` 추가 후 `agent_preflight.py:325`가 `--no-auto-reap` 없이 호출해 읽기 전용 프로브가 24h 저널을 디스크에서 닫고 31m 유휴 활성 intent 형제를 미보호 처리 → **WP4에서 해결** |
| `selfask_triad.py` 중립 심판(`decide`) 서로 다른 앵커 T2 반례 판정 | 2026-10-07 `1c57582e` | **5. 중복 구현(가중 합산 다수결)으로 정책 충돌** | `SUPPORT(+3)×2` 대 별도 앵커 `OPPOSE(-3)×1`이 `score=+3`으로 `AUTO` 통과 → **WP5에서 `HOLD`(`counterexample-opposition`)로 차단** |
| `demo1_vibe_skill_router.py` 전환·전파 금지 문장 스킬 추천 | 2026-10~11월 | **6. 과거 단일 목적 매칭으로 전환 시 오염** | `"Switch from MRBD to homepage..."`·`"Meta Display 제약이 전파되지 않게..."`에서 기기 키워드가 잔류 → **WP6에서 출발점·배제절 분리** |
| `OverdriveGuard` 신규 트레이스 키(`D05` F1), 레거시 `CitationGate`(`D05` F4), `DeviceSurfaceGatewayService.dispatchViaCoreChat`(`D06`) | 2026-11~12월 | **3. 대체 후 일부 소비자 미갱신 / 2. 호출자 미연결** | 코어 `/chat` 공개 게이트 외 보조·레거시 경로 드리프트로 확인. 범위 외 과잉 수정을 피해 잔여 후속 항목(§11)으로 명확히 기록 |
| 실물 Even G2 BLE·실물 Meta Ray-Ban Display 안경·실기기 장애 주입 | 2026-09~12월 | **7. 현재 로컬 소프트웨어 근거만으로는 판정 불가(`NOT_RUN`)** | 소프트웨어 어댑터·계약·브라우저 허브는 검증 완료, 실물 웨어러블 장착 검증은 `NOT_RUN`으로 정직하게 분리 |

---

## 3. 최초 단절 지점(First Disconnection) 및 최소 수정 내역 (`WP1 ~ WP6`)

1. **WP1 — 외부 웹 검색 금지와 내부 RAG/GraphRAG 분리**
   - **최초 단절**: `SearchDecisionService.java:543-557`이 `explicitTextOptOut` 시 `ragConstraint == REQUIRED` 여부를 확인하지 않고 무조건 `DIRECT_ANSWER`로 접었으며, `ChatWorkflow.java:1793, 2509-2512`가 `explicitNoAdditionalSearch`일 때 `decideForPublicChatSurface` 진입을 막고 `useRag = false`로 먼저 덮어씀.
   - **최소 패치**: 개인정보/민감주제(`privacyBlocked`) 최우선 차단을 유지한 채, `webSearchConstraint == FORBIDDEN && ragConstraint == REQUIRED`이면 `shouldSearch = false`(외부 웹 호출 0회)와 `GRAPH_RAG`(관계 필수 시) 또는 `LITE_RAG`를 보존하고 `ChatWorkflow`가 `useWeb = false, useRag = true`를 유지하도록 최소 수정. `isExplicitAutoSearchOptOut`을 `public`으로 열어 WP2가 재사용.
2. **WP2 — 기기별 표면 프로필 격리 및 네이티브 검색 금지(`C05`) 통일**
   - **최초 단절**: (a) `DeviceSurfaceSupport.java:52-55`가 모든 무URL 프로필에 `G2CitationFormatter`(10줄 상한, 코드블록·점 식별자 삭제, G2 단안 줄폭 래핑)를 강제, (b) `NativeSyncChatRepresentation.java:210, 257`이 대소문자를 구분하고 `G2ConversationManager` 존재 시 Dabark(1600자·32줄·URL 허용)를 G2 경로로 흡수, (c) `G2AgentAnswerPipeline.java:274, 378`이 영문 금지문(`"Do not use the web..."`)을 놓치고 스마트폰 표면에도 안경용 금지 프롬프트를 주입.
   - **최소 패치**: `DeviceSurfaceSupport`는 `EVEN_G2`에만 `G2CitationFormatter`를 유지하고 비-G2 무URL 표면(`META_RAYBAN_DISPLAY` 8줄, `WEARABLE_GENERIC` 12줄)은 코드·식별자를 보존한 채 URL/TLD 도메인/인용번호만 제거 후 각 프로필 예산으로 클램프. `NativeSyncChatRepresentation`·`G2ConversationManager`·`ApiPipelineBackend`·`G2AgentAnswerPipeline`에 인증된 Dabark 프로필과 스마트폰용 지시문을 연결하고, 비-Dabark G2 토큰의 `X-Awx-Surface: web-chat` 스푸핑 승격을 차단하며, `SearchDecisionService.isExplicitAutoSearchOptOut`을 네이티브 검색 판단 최상단에 연결. `MetaRaybanDisplaySurfaceAdapter`에 `/api/assist/display` 경로 매칭 추가.
3. **WP3 — `/api/chat/sync` 세션 트레이스 귀속 분리**
   - **최초 단절**: `ChatApiController.java:2733`의 `"display"` 상수가 `acceptedSyncDelivery` 전달과 `emitChatSessionTrace:7092` 트레이스 기록 양쪽에 쓰여 일반/브라우저 sync까지 `surface="display"` + `metaDisplayDbExport`로 오분류.
   - **최소 패치**: 기존 sync 전달(`surface="display"`)은 무회귀로 보존하고 `resolveSyncTraceSurface(request)`로 트레이스용 `traceSurface`만 분리(공개 `/chat` 브라우저·일반 sync는 `"chat"`, 명시적 `X-Awx-Surface: meta-rayban-display` 또는 `/display` Referer는 `"display"`). `display-core.js:120` 발신 헤더에 `'X-Awx-Surface': 'meta-rayban-display'` 추가.
4. **WP4 — 읽기 전용 프리플라이트 무변경 보장 및 활성 형제 세션 보호 (`C02, C03`)**
   - **최초 단절**: `scripts/agent_preflight.py:325`가 `--no-auto-reap` 없이 `demo1_goal_switch_barrier.py check`를 호출해 읽기 전용 점검이 24h 경과 저널을 수정했고, `demo1_goal_switch_barrier.py:303`가 `data/agent-intents/*.json`의 신선한 `ACTIVE` 형제 세션을 인식하지 못함.
   - **최소 패치**: `agent_preflight.py`에 `--no-auto-reap`(오프라인 읽기 전용 시 `--skip-lease-scan` 포함) 상시 전달, `demo1_goal_switch_barrier.py check`에 `--read-only` 플래그 추가 및 신선한 `ACTIVE/WAITING` 세션 intent 연결 형제 저널 보호(`active-intent`)·자동 reap 보류 추가.
5. **WP5 — Self-Ask 삼중 질의 중립 판정의 T2 반례 다수결 통과 차단 (`C01`)**
   - **최초 단절**: `scripts/selfask_triad.py:307-366`에서 별도 `file:line` 앵커를 인용한 검증된 `T2 OPPOSE` 반례 1건(`-3`)이 `T2 SUPPORT` 2건(`+6`)에 합산 점수(`+3`)로 밀려 `AUTO`가 반환되고, `run_roles:732`가 반례 기각을 일반 `no_corroborated_answer`로 뭉갬.
   - **최소 패치**: 동료 리스(`carbon-hydrogen-dec07-triad-0536e50d`) 정상 해제 확인 후 별도 리스(`uaw-agent-synergy-20261207-wp5`) 하에 `AUTO` 분기 직전 검증된 `T1/T2 OPPOSE` 존재 시 `HOLD`(`counterexample-opposition`)를 반환하고 `run_roles`가 `counterexample_opposed` 사유를 구분 기록하도록 수정.
6. **WP6 — 스킬 라우터 목표 전환 출발점·전파 금지 문구 제거 (`C04`)**
   - **최초 단절**: `scripts/demo1_vibe_skill_router.py:517` `_recommendation_text`에 `"Switch from MRBD ... to homepage..."`의 출발 기기명과 `"Meta Display 제약이 홈페이지 /chat에 전파되지 않게..."`의 배제 기기명이 남아 기기 스킬이 오선택됨.
   - **최소 패치**: 전환 출발절(`switch from X to`, `X에서 Y로 전환`), 보존 양보절(`X 보존하되`), 전파 금지 주어절(`X 제약이 Y에 전파되지 않게` / `prevent X constraints from propagating into`)을 점수 산정 뷰에서만 분리하고 명시적 기기 요청(`S2`, `S3` 등 기존 14건 케이스)은 100% 유지.

---

## 4. 에이전트 중심 구조와 선택적 RAG 연결 결과 (§6 질문별 코드·테스트 근거)

- **RAG 불필요 시 도구·직접 응답 선택**: 자기완결 Java 17 표준 라이브러리 코드 예시(`red2`), 인사·사칙연산·번역은 `DIRECT_ANSWER`(`shouldSearch=false, useRag=false`)로 즉시 응답하며 불필요한 외부 검색이 0회임을 `UawConnectionQualityRegressionTest` 60/60 및 라이브 브라우저(`sessionId=2822`)에서 확인했습니다.
- **검색 금지 요청의 범위 분리**: 인라인 발췌 요약(`rag=OPTIONAL`)은 외부·내부 검색을 모두 생략하고(`DIRECT_ANSWER`), `"외부 검색 없이 내부 자료만 사용해서 연결 관계를 설명해 줘"`(`web=FORBIDDEN, rag=REQUIRED, graph=REQUIRED`)는 외부 웹 검색만 차단(`shouldSearch=false, useWeb=false`)하면서 `GRAPH_RAG`/`LITE_RAG`와 `useRag=true`를 유지합니다(`UawAgentSynergyBoundaryTest.wp1`).
- **GraphRAG 관계 탐색 전달 및 검색 부족 시 일반 설명 복구**: `ChatWorkflow:3186` `ragOnlyRequest`가 `useRag && !useWeb` 경로에서도 스코프 검증된 KG/벡터 체인을 실행하며, 복합 일반 설명+최신 수치 질문(`C09`, `red7`)은 확인 가능한 일반 설명만 공개하고 미확인 최신 수치는 분리 고지합니다.

---

## 5. 기기 격리 및 보존 검증 결과 (`Even G2` · `Meta Ray-Ban Display` · `Dabark` · `Generic Wearable`)

- **Even Realities G2 보존 (`A09`)**: `EvenG2SurfaceAdapter`(250자·10줄·0 URL), `G2OwnerTokenIngress` 전용 토큰 인증, `EvenCustomAgentVoiceMvcTest`, G2 기본 `G2ConversationManager` 경로(10줄 이하, URL·도메인 0개) 무회귀 통과. 또한 인증된 G2 요청에 `X-Awx-Surface: web-chat` 헤더를 덧붙여도 URL 허용 표면으로 승격되지 않으며 중복 `X-Awx-Surface` 헤더는 `400`으로 차단(`NativeSurfaceIsolationFocusedTest`).
- **Meta Ray-Ban Display 보존 및 격리 (`A10`)**: `MetaRaybanDisplaySurfaceAdapter`(280자·8줄·0 URL, `/api/assist/display` 매칭), `display-core.js` 56개 계약 테스트(`meta_display_webapp_contract_tests.cjs` 100% PASS) 및 명시적 `X-Awx-Surface: meta-rayban-display` 발신 시 `surface="display"` + `metaDisplayDbExport` 트레이스 유지.
- **Smartphone Dabark 및 Generic Wearable 복구**: 대소문자 무관 `X-OpenClaw-Agent-Id: Dabark` 인식, `G2ConversationManager`·`ApiPipelineBackend` 경유 시에도 `1600자·32줄·URL/코드블록 허용` 적용, `GenericWearableSurfaceAdapter`의 Java 점(`.`) 식별자 보존 및 `12줄` 도달 검증 완료(`UawAgentSynergyBoundaryTest.wp2`, `DeviceSurfaceRegistryAndAdapterTest`).
- **PC·모바일 홈페이지 기기 허브 (`A01, A13, A17`)**: PC(`1280×800`) 및 모바일(`390×844`) Playwright 실측에서 초기 진입 시 차단 모달 0건, 허브 11개 링크·5종 어댑터 응답 확인, 실시간 SSE 스트리밍 도중 `Alt+G`로 기기 허브 열기·닫기 시 스트림 중단 0건 및 입력창 후속 초안 보존 확인(`pc_mobile_synergy_report.json`).

---

## 6. 목표 전환·컨텍스트 분리 결과 (`WP4 · WP6`)

- `agent_preflight.py`의 `goal_switch_field`가 항상 `--no-auto-reap`(및 오프라인 시 `--skip-lease-scan`)을 전달하여 읽기 전용 점검이 25시간 경과 저널을 닫거나 수정하지 않음을 단위 테스트로 고정했습니다(`test_agent_preflight.py`, `test_demo1_goal_switch_barrier.py`).
- 동일 에이전트(`agy` 등)의 병렬 세션이 31분 이상 읽기 위주 분석을 수행하더라도 `data/agent-intents/*.json`에 신선한 `ACTIVE` 세션 intent가 살아 있으면 `active-intent`로 보호되어 암묵적 `switch`나 `auto-reap`이 형제 저널을 닫지 않습니다.
- `demo1_vibe_skill_router.py`에서 기기→홈페이지 전환 문장과 기기 제약 전파 금지 문장이 `meta-display` 스킬을 오선택하지 않으며 기존 정본 라우팅 케이스 14/14 및 전체 결과 일치 6/6을 100% 유지했습니다(`test_demo1_vibe_skill_router_cases.py`).

---

## 7. Self-Ask 및 중립 판정 검증 결과 (`WP5`)

- `scripts/selfask_triad.py`의 `decide()`가 동일 앵커 충돌(`ASK_ONCE`), T1 반대(`HOLD`), 독립 파일 해시 기반 출처 수 검증(`distinctSupportingSources`)을 그대로 유지하면서, 서로 다른 `file:line`을 인용한 검증된 `T2 OPPOSE` 반례가 있을 때 `2:1` 다수결(`score=+3`)로 `AUTO` 통과시키지 않고 `HOLD`(`counterexample-opposition`)를 반환합니다.
- `run_roles()`는 전송/파일 무효화 사유 우선순위를 보존한 채 반례 기각 시 `fallbackReason="counterexample_opposed"`를 남기며, 전체 44개 케이스(`44/44 PASS`)를 통과했습니다(`test_selfask_triad.py`).

---

## 8. `SOL 6.2 × 5` 및 `Devin × 20` 실행 내역과 모델 귀속 영수증

모든 `SOL 6.2` 5개 세션은 `observedModel="gpt-6.2-sol"`(암묵적 모델 대체 0건), 모든 `Devin` 20개 워커는 무료 `SWE-2.1 Max`(`swe21_policy.py` 과금 방어 통과, 실패·재시도 0건)로 완주했습니다.

| 구분 | 세션 / Run ID | 역할 및 범위 | 관측 모델 | 상태 / 산출물 |
|---|---|---|---|---|
| **SOL-01** | `01a24e58-3bfa-7d61-8a16-061e90d922f6` (`20261207-114306-exec-resume-7p9ruoh9`) | 긍정 탐색 (재사용 자산·통합 에이전트 잠재력) | `gpt-6.2-sol` | `DONE` (`var/uaw-agent-synergy-20261207/sol/sol01-report.md`) |
| **SOL-02** | `01a24e58-3cd9-7a63-b335-480800515d54` (`20261207-114311-exec-resume-f8bf0g19`) | 부정 탐색 (구조 결합·기기 제약 누수·단절) | `gpt-6.2-sol` | `DONE` (`var/uaw-agent-synergy-20261207/sol/sol02-report.md`) |
| **SOL-03** | `01a24e58-3bfb-7e81-a13f-425e24625166` (`20261207-114316-exec-resume-z622x8e0`) | 반례 탐색 (`C01~C05` 회귀·오작동 반례 실증) | `gpt-6.2-sol` | `DONE` (`var/uaw-agent-synergy-20261207/sol/sol03-report.md`) |
| **SOL-04** | `20261207-114928-exec-b6q0zbub` | 최소 패치 아키텍처 설계 및 파일 소유권 분배 (`WP1~WP6`) | `gpt-6.2-sol` | `DONE` (`var/uaw-agent-synergy-20261207/sol/sol04-report.md`) |
| **SOL-05** | `20261207-123531-exec-v2syos6x` | 독립 중립 심판 (`sol-verifier`, `read-only` 교차검증) | `gpt-6.2-sol` | `PARTIAL_ACCEPT` (`var/uaw-agent-synergy-20261207/sol/sol05-report.md`) |
| **D01~D05** | `d59cff`, `aa4f8a`, `a1411e`, `22f79f`, `6566ae` | 5~12월 커밋·설계·대체·회귀 이력 조사 | `SWE-2.1 Max` | `5/5 DONE/PASS` (`data/agent-handoff/devin-sub/20261207-113*`) |
| **D06~D10** | `bf6127`, `81104d`, `971bf0`, `35248b`, `065903` | `DeviceSurfaceRegistry`·Gateway·G2·MRBD·세션 격리 조사 | `SWE-2.1 Max` | `5/5 DONE/PASS` (`data/agent-handoff/devin-sub/20261207-113*`) |
| **D11~D15** | `56a1d2`, `82b5ad`, `021c01`, `2083fa`, `b3dc1a` | 에이전트 우선순위·선택적 RAG·보류 정책·Self-Ask·목표 전환 | `SWE-2.1 Max` | `5/5 DONE/PASS` (`data/agent-handoff/devin-sub/20261207-113*`) |
| **D16~D20** | `5ebf6e`, `8438e4`, `57996e`, `fe6068`, `4ead06` | UAW/룰 범위·PC/모바일 UX·장애 격리·회귀 인벤토리·시너지 지표 | `SWE-2.1 Max` | `5/5 DONE/PASS` (`data/agent-handoff/devin-sub/20261207-113*`) |

---

## 9. `A / B / C / D` 비교 수치 및 정량 개선 근거 (§15)

합성·추정 수치를 배제하고 실제 실행된 정적 정책 적합성 테스트(`60건` 기존 + `6건` 신규 단절 반례 = `66건`)와 라이브 브라우저·기존 실측 기준선을 구분해 보고합니다(`var/uaw-agent-synergy-20261207/abcd_synergy_comparison.json`).

| 평가 지표 | 후보 A (기존 기준선) | **후보 B (최소 패치 — 채택)** | 후보 C (B + 경험 회수 가드) | 후보 D (단순 우회 반례) | 근거 및 비고 |
|---|---|---|---|---|---|
| 기존 60건 계층화 정책 적합성 | `38 / 60` (`63.3%`) | **`60 / 60` (`100.0%`)** | `60 / 60` (`100.0%`) | `41 / 60` (반례 실패 `19건`) | `UawConnectionQualityRegressionTest.red8` |
| 신규 6대 단절·반례(`WP1~WP6`) 통과 | `0 / 6` (`0.0%`) | **`6 / 6` (`100.0%`)** | `6 / 6` (`100.0%`) | `0 / 6` (반례 실패 `6건`) | `UawAgentSynergyBoundaryTest` + Python/JS 스위트 |
| 통합 66건 정책·경계 적합성 | `38 / 66` (`57.6%`) | **`66 / 66` (`100.0%`)** | `66 / 66` (`100.0%`) | `41 / 66` (총 실패 `25건`) | B와 C 동률 → 최소 변경 원칙에 따라 **B 채택** |
| 금지 요청 시 불필요 외부 웹 호출 | 기준선 프록시 `3/11` 시나리오 발생 | **`0회`** (`WP1`, `WP2 C05`, `S05_01..04`) | `0회` | 내부 필수 RAG까지 오차단 | 모의 증거 소스 호출 카운터 실측 |
| 목표 전환·읽기 전용 부작용·라우터 누수 | 25h 저널 변경 / 31m 형제 미보호 / MRBD 스킬 누수 | **부작용 `0건` · 누수 `0건` · 정본 라우팅 `14/14`** | 동일 | 미해결 | `test_agent_preflight`, `test_demo1_goal_switch_barrier`, `test_demo1_vibe_skill_router_cases` |
| Self-Ask 별도 앵커 T2 반례 안전성 | `2:1` 다수결 `AUTO` 오통과 | **`HOLD` 차단 (`44/44 PASS`)** | 동일 | 반례 오통과 | `test_selfask_triad.py` |
| 기기 오류 전파율 | `NOT_OBSERVED` | 정적·단위 격리 `PASS` / 실기기 장애 주입 `NOT_OBSERVED` | 동일 | 기기 포매터·트레이스 오염 | 미실행 실물 장애 주입을 `0%`로 허위 표기하지 않음 |
| 소유 스위트 회귀 건수 (`common_verifier.py`) | 기준점 | **`0건` (`287 / 287 PASS`, `skipped=0`)** | `0건` | `25건` | `common_verifier_receipt.json` |

---

## 10. 변경 파일·테스트 명령·산출물 경로·해시 및 반영 상태 분리

> **문서·소스·테스트 로컬 검증 상태 vs 운영 `18180` 런타임 반영 상태 분리**:
> 아래 16개 소스/문서 파일과 10개 테스트 파일은 로컬 작업 트리에서 컴파일 및 `common_verifier.py` 독립 검증(`287/287 PASS`, `VERIFIED_PENDING_APPROVAL`)을 완료했습니다. 단, 지시서 §16의 **운영 서버(`18180`) 임의 재시작 금지** 원칙을 엄수하여 현재 실행 중인 운영 JVM(`PID 45528`, 빌드 `8d8b2c8f-dirty-20261207-111345`)을 재기동하지 않았으므로, 이번에 수정한 Java 클래스 변경분은 운영 서버 기준 **`PENDING_SERVER_REFLECTION`** 상태입니다(승인된 배포 창에서 `python -B scripts/chat_patch_verify_cycle.py --target main`으로 무중단 검증 승격 가능).

### A. 변경된 제품 소스·스크립트·문서 파일 (16개, `common_verifier_receipt.json` 고정 SHA-256)
- `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java` — `371de49a7095048c35d302a705574aa80f0bcafe095bf5b3d8c201e265754579` (`PENDING_SERVER_REFLECTION`)
- `main/java/com/example/lms/service/ChatWorkflow.java` — `6cabad69ed8f732cb109f2c9552b8d5f83198afb3805d3b2cf22dcf9750f5927` (`PENDING_SERVER_REFLECTION`)
- `main/java/com/example/lms/device/DeviceSurfaceSupport.java` — `1bddfec35ec543c9226227715593756f4b98a78d16a70df10ca19d14b94727f6` (`PENDING_SERVER_REFLECTION`)
- `main/java/com/example/lms/device/MetaRaybanDisplaySurfaceAdapter.java` — `cf396dfad55dc3af541d0713b5e16ba26a1d1c8f0e59f3f4ab2a6c768b550b00` (`PENDING_SERVER_REFLECTION`)
- `main/java/com/example/lms/api/NativeSyncChatRepresentation.java` — `46b7837e6888e463d3cf04a0e56a28670a4e65307a3bd35253972d8dbc9fb140` (`PENDING_SERVER_REFLECTION`)
- `main/java/com/example/lms/g2/agent/cli/G2ConversationManager.java` — `7b1c508886f13b6340cb3a0d8708bc03d36c6256b068ffc2e75c0cf9b86f8c24` (`PENDING_SERVER_REFLECTION`)
- `main/java/com/example/lms/g2/agent/cli/ApiPipelineBackend.java` — `ef66126d64be6f5ab15ebe4c83ee7d81df718f75a5d01b7dc4353b9384b12eb9` (`PENDING_SERVER_REFLECTION`)
- `main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java` — `9949818a558c846db917a0e85a2811dc433fb58fc2cdd30f247d7284d3701574` (`PENDING_SERVER_REFLECTION`)
- `main/java/com/example/lms/api/ChatApiController.java` — `70bd4ff4c62d5b793cbb0fdad2fe85e553842367b36d972fcbcdd2716bbc317f` (`PENDING_SERVER_REFLECTION`)
- `main/resources/static/assets/display/display-core.js` — `58e3b080ac97e51cc17e954f287bc3ca9745384d85ebba845911bd31aa5aa426` (`PENDING_SERVER_REFLECTION`)
- `scripts/agent_preflight.py` — `d9af11e1269426fd496a7d844dea44ebdc457b518f87793f282414231f298495` (로컬 CLI 즉시 반영 `ACTIVE`)
- `scripts/demo1_goal_switch_barrier.py` — `f13ddc21ef9491e5e4fad985e62c0fa2be32ebbfb1c2c34d6fade65dc35a8e1f` (로컬 CLI 즉시 반영 `ACTIVE`)
- `scripts/selfask_triad.py` — `debb3430b7670eef91f3e880413fe7a2923826236bee172cdc2d70fd6da74b1c` (로컬 CLI 즉시 반영 `ACTIVE`)
- `scripts/demo1_vibe_skill_router.py` — `27ea60c08feb7b63fbae032a64502d0a2a02ef1f8cb10a2b741856c4cc4f1910` (로컬 CLI 즉시 반영 `ACTIVE`)
- `UAW.txt` — `c15ed04129914b129e99788ff5b9c92cda53c514bdd882b125357e2a538b2028` (문서 정본 반영 `ACTIVE`)
- `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md` — `429c34b3a4f6f6157a3247cf09650e8affea48e7875efc2912c1d117f65a12ea` (T1 append-only 검증 `ERROR=0`)

### B. 신규·보강 회귀 테스트 파일 및 실행 명령
- 신규/수정 테스트: `src/test/java/com/example/lms/service/UawAgentSynergyBoundaryTest.java` (`6dfcd3512bd9b4ba...`), `src/test/java/com/example/lms/device/DeviceSurfaceRegistryAndAdapterTest.java` (`c1da9a3dbf0ca537...`), `src/chatUiTest/java/com/example/lms/api/NativeSurfaceIsolationFocusedTest.java` (`86a8ecbe2ac22212...`), `src/test/js/chat-device-hub.test.cjs` (`cb8b2efb621155e3...`), `scripts/meta_display_webapp_contract_tests.cjs` (`4e3fccaa2dea4803...`), `scripts/test_agent_preflight.py` (`c1c364258a94833f...`), `scripts/test_demo1_goal_switch_barrier.py` (`e886361becffc5f9...`), `scripts/test_selfask_triad.py` (`0c1a0bd48c9a54ed...`), `scripts/test_demo1_vibe_skill_router_cases.py` (`69b363db97e8bc85...`).
- 실행 및 검증 영수증:
  1. `python -B scripts/common_verifier.py verify --spec var/uaw-agent-synergy-20261207/common_verifier_spec.json --root .` → `exit=0`, `VERIFIED_PENDING_APPROVAL` (`testCount=287`, Java `95` + Python unittest `88` + Self-Ask `44` + Node `60`, `failures=0`, `skipped=0`, `digestMatches=true`) — `var/uaw-agent-synergy-20261207/common_verifier_receipt.json`
  2. `node var/uaw-agent-synergy-20261207/browser-verify/verify_agent_synergy_pc_mobile.mjs` + `python -B scripts/browser_verify_receipt.py validate --run-id uaw-synergy-de4f52c8 --url http://127.0.0.1:18180/chat --surface chat-basic --allow-channel msedge` → `exit=0`, `PASS` (`sessionId=2822`, `requestId=9e63bd08-38ed-4c91-903d-e9e6c602717f`, `selected=chatgpt-oauth:gpt-6.2-sol`, `observed=gpt-6.2-sol`) — `var/uaw-agent-synergy-20261207/browser-verify/pc_mobile_synergy_report.json`
  3. `python -B scripts/doc_tier_check.py` → `exit=0`, `ERROR=0 WARN=0`
  4. 복구 백업 및 통합 diff: `data/agent-handoff/codex-autonomy/uaw-agent-synergy-20261207-de4f52c8/wave1/` 및 `wave2/`

---

## 11. 미실행 항목(`NOT_RUN`)·보류 사유(`PENDING_SERVER_REFLECTION`)·잔여 위험

1. **신규 Java 패치의 운영 `18180` 반영 (`PENDING_SERVER_REFLECTION`)**: 지시서 §16의 운영 서버 임의 재시작 금지 규약을 준수하여 현재 가동 중인 `18180` JVM을 재시작하지 않았습니다. 병행 세션(`reward-time-budget-20261207-b99e052c` 등)의 작업 트리 변경분과 함께 승인된 배포 창에서 `python -B scripts/chat_patch_verify_cycle.py --target main`을 실행하면 후보 포트(`19950`) 검증 후 안전하게 운영 반영됩니다.
2. **실물 웨어러블 하드웨어 검증 (`NOT_RUN`)**: 실물 Even Realities G2 안경 BLE/음성 입력 및 실물 Meta Ray-Ban Display 안경/Fold6 물리 기기 연동·실기기 장애 주입은 로컬 소프트웨어 환경 특성상 실행하지 않았으며(`NOT_RUN`), 단위·MVC·표면 레지스트리 계약으로만 검증했습니다.
3. **기존 비수정 경로 드리프트 (후속 권고)**:
   - `ChatApiSyncFreshSearchFloorTest.browserSyncKeepsTheOrdinaryConceptDirect` 및 `DynamicRagEndToEndMatrixTest.litePrefetchAndDifferentQueriesUseTheCorrectSeam`: 12/6 기본 경량 검색 정책 변경 이후 남은 기존 테스트 기대치 드리프트(이번 패치 미접촉 영역).
   - `SOL-05` 및 `D05/D16` 지적 사항: `scripts/dot_tool_pick.py`의 별도 보조 추천 가중치, `OverdriveGuard` 신규 트레이스 키 소비자 정렬, `/api/chat/sync`의 `acceptedSyncDelivery("display")` 전달 플래그 세분화는 각 소유 범위의 별도 후속 작업으로 분리 유지하는 것이 안전합니다.
