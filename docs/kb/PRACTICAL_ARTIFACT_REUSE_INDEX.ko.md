# AbandonWareAi 개발 아티팩트 재사용 인덱스 (2026-12-13)

- **정본 기준**: `C:\AbandonWare\demo-1\demo-1\src` · Branch `codex/owned-runtime-browser-restart` · Base `7491f893ca8c`
- **기계 가독 카탈로그**: [artifact-reuse-catalog-20261213.json](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/artifact-reuse-catalog-20261213.json)
- **과거 이력 호환성 매트릭스**: [HISTORICAL_COMPATIBILITY_MATRIX.ko.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/ops/chat-practical-output-20261213/HISTORICAL_COMPATIBILITY_MATRIX.ko.md)
- **검증 테스트**: [test_practical_artifact_reuse_index.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_practical_artifact_reuse_index.py)

## 1. 빠른 탐색 맵 (Codex / Antigravity 공용)

| 분류 | 핵심 산출물 | 상태 | 용도 |
| --- | --- | --- | --- |
| 성능 측정·기준선 | [baseline_B0.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/chat-harmony-20261213/w0/d03/baseline_B0.json), [q20_queries.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/chat-harmony-20261213/w0/d03/q20_queries.json) | `valid_baseline` | 2026-12-13 개선 전 Q01–Q20 루프백 실측 기준선 (Q02 44.4s HOLD, Q06 61.3s REJECT, Q09 32.6s REJECT) |
| 6경로 실용 출력 아키텍처 | [PracticalAnswerReleaseResolver.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/PracticalAnswerReleaseResolver.java), [ChatWorkflow.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java), [RagControlRuntimeAdapter.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/orchestration/control/RagControlRuntimeAdapter.java) | `active_new` | 근거 충분 / 부분 구분 / 신뢰도 조건부 / 일반 지식 참고 / 공급자 장애 대체 / 제한 안내 6경로 + ENFORCE 해시 바인딩 |
| 부분 근거 보존 & 가드 유예 | [RagEvidenceAttributionService.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java), [EvidenceAwareGuard.java](file:///C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/guard/EvidenceAwareGuard.java) | `active_new` | `PromotionResult.verifiedPartialEvidence` 및 0인용 초안 유예 (`deferZeroCitationDecision`) |
| 10대 실사용 회귀 테스트 | [ChatPracticalSixPathReleaseTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/ChatPracticalSixPathReleaseTest.java), [ChatRetrievalStarvationFallbackTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/ChatRetrievalStarvationFallbackTest.java), [ChatHallucinatedCitationAndProviderDegradeTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/service/ChatHallucinatedCitationAndProviderDegradeTest.java), [RagControlSixPathPresentationTest.java](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/java/com/example/lms/orchestration/control/RagControlSixPathPresentationTest.java), [chat-practical-body-output.test.cjs](file:///C:/AbandonWare/demo-1/demo-1/src/src/test/js/chat-practical-body-output.test.cjs) | `active_new` | 10가지 홈페이지 조건(0건, 리랭크 0건, 부분 장애, SSE 재연결, 허위 인용 차단, ENFORCE 변조 차단) 검증 |
| 재사용 도구·스크립트 | [chat_patch_verify_cycle.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/chat_patch_verify_cycle.py), [common_verifier.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/common_verifier.py), [agent_scope_lease.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agent_scope_lease.py), [work_journal.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/work_journal.py), [agy_codex_sol.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_codex_sol.py), [dot_tool_pick.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/dot_tool_pick.py) | `active_canonical` | 배포·검증·리스·저널·SOL 6.2 호출 표준 CLI |
| 과거 지식·실패 교훈 정본 | [HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md), [historical-dev-knowledge-catalog.json](file:///C:/AbandonWare/demo-1/demo-1/src/docs/kb/historical-dev-knowledge-catalog.json) | `active_canonical` | 라우터/게이트 분리 결함, 벌크 임베딩 오염, `event.isTrusted` 함정 등 실패 사례 보존 |

## 2. 기술 면접 및 포트폴리오 핵심 근거 요약

1. **근거 부족(Citation Shortfall) vs 답변 불가능(Unanswerable) 상태 분리**: 인용 2건 미만 또는 검증기 `insufficient`만으로 유용한 설명 자체를 삭제하지 않고, 엄격(`STRICT`/`FACT`)/고위험/첨부범위/사실모순 요청만 흡수적 `HOLD`로 유지한 채 일반 요청은 6경로(`AnswerOutputPath`) 중 적절한 공개·불확실성 고지 경로로 전환했습니다.
2. **이중 보안·프레젠테이션 일관성(ENFORCE 바인딩)**: `ChatWorkflow`와 `RagControlRuntimeAdapter`가 동일한 `NonModelRelease` 사유·본문 SHA-256·요청 타임라인 ID·최종 공개 인용 수를 검증하여, 미등록 우회 문구나 허위 `[W#](https://...)` 링크가 포함된 비모델 대체 답변이 ENFORCE 경계를 통과하지 못하도록 Fail-Closed로 묶었습니다.
3. **비생산적 재생성 루프 단축**: 인용 적격 로케이터가 0건인 일반 AUTO 질의에서 실패가 확정된 엔티티 재생성 호출을 반복하지 않고 즉시 일반 지식/조건부 경로로 전환하도록 설계하여, B0에서 관측된 32~61초(4~5회 LLM 호출) 지연의 근본 원인을 제거했습니다.
