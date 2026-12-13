# AbandonWareAi 과거 구현·이력 호환성 매트릭스 (2026-12-13)

| 구분 | 대상 구현 / 기록 | 과거 효과 / 교훈 | 현재 구조(Java 17 · LangChain4j 1.0.1 · RagControl ENFORCE)와의 관계 | 최종 채택 판단 |
| --- | --- | --- | --- | --- |
| **호환·계승** | `PromptBuilder.build(PromptContext)` + 단일 최종 소유권 | 프롬프트 조립 일원화 및 누수 차단 | 현재 `ChatWorkflow` 및 인용 추적과 완전 조화 | **KEEP & REUSE** |
| **호환·계승** | `RagControlPresentationBoundary` + `NonModelRelease` 해시 바인딩 | 우회/허위 본문 변조 시 Fail-Closed 차단 | 신규 6경로(`PARTIAL_EVIDENCE_DISTINGUISHED` 등)도 동일 해시·타임라인 바인딩으로 흡수 | **EXTEND** |
| **호환·계승** | 부정 질의 하위쿼리 제약 & 그래프 유일 반례 보호 (`ChatRerankStep`) | 리랭크 시 단 하나의 반례 문서 탈락 방지 | 검색 후순위 리랭킹 구조와 완전히 양립 | **KEEP** |
| **조건부 주의** | `EvidenceAwareGuard` 0인용 detour 메시지 치환 | 과거 무근거 환각 억제에 유효 | 일반 AUTO 질의에서 본문을 조기 삭제해 B0 미출력 유발 -> `deferZeroCitationDecision` 플래그로 `ChatWorkflow` 최종 해결기에 위임 (strict/고위험은 기존 유지) | **REFINE BOUNDARY** |
| **조건부 주의** | `chat_ui_stream_contract_tests.js` 가짜 `change` 콜백 | 과거 수동 DOM 이벤트 테스트용 | `chat.js`의 `event.isTrusted` 검사로 인해 조기 반환함 -> 신규 검증은 `node --test src/test/js/chat-practical-body-output.test.cjs` 사용 | **WORKAROUND PINNED** |
| **충돌·배제** | 글로벌 Self-Ask / 병렬 LangGraph 코디네이터 / 앙상블 샘플링 | 과거 다중 호출 실험 | `DynamicRagRoutePolicy` 및 `RagControl` 단일 경계 밖에서 중복 호출·소유권 충돌 유발 | **DO NOT RESTORE** |
| **퇴역·차단** | Groq API / DuckDuckGo / `app/src/main/java_clean` 비활성 트리 | 과거 프로토타입 잔재 | 공식 퇴역 경로 및 보안·신뢰성 정책 위반 위험 | **RETIRED / BLOCKED** |
| **실패 교훈** | 벌크 Pinecone 임포트(상위 10위 590/600 교란) 및 요청당 Git 서브프로세스 조회(7.6초) | 무분별한 색인·런타임 서브프로세스 금지 | 정적 캐시 카탈로그(`historical-dev-knowledge-catalog.json`) + `PRACTICAL_ARTIFACT_REUSE_INDEX.ko.md`로 대체 | **PRESERVE AS PITFALL** |
