# Group A-4 — session friction / false DONE audit

## 결론 (3 lines)
1. 개별 run의 false DONE은 exact-ID acceptance·synthetic skip·censored telemetry·final-ok-gated refresh로 상당히 완화됐지만, raw telemetry에는 fleet final provenance가 없어 후보/운영 학습 분리(DECOUPLE)가 남는다.
2. 오래된 세션 메모리 위험은 확인됐다: Grok 114/114 세션이 base가 아니고 332~882커밋 뒤처지며, prompt/assistant excerpt가 모두 비어 있다.
3. 과잉 guardrail의 답변 축소 인과는 미확정이다. 중복 CitationGate/Retriever는 구조 위험이지만 부분답변 복구·lineage 가시성은 살아 있다.

## 범위와 입력 한계
- 분석 전용. 제품/스크립트 수정 없음, Gradle·서버 재시작·유료 API·`.env`/secret 접근·git write 없음.
- Directive 원문 §3.3은 체크아웃에서 찾지 못해 원문 대조는 NOT_RUN이다. 아래 10문항은 `docs/ops/adaptive-arch-20261206/sol/resume-fe33.md:31`-`40`의 재구성 질문을 사용했다.
- `codex_friction_7d.json`은 UTF-16LE+BOM, eligible 1744개 중 selected/opened 24개, bytesRead 15,656,339, tailCutFiles 4다(`var/adaptive-arch-20261206/session-audit/codex_friction_7d.json:1`).
- `agy_patterns_30d.json`은 UTF-16LE+BOM, registered 54개 중 selected 24개, read 23개/readErrors 1개/filesCut 13개다(`var/adaptive-arch-20261206/session-audit/agy_patterns_30d.json:1`).
- `sessions_index.json`은 2026-11-27 생성, totalSessions 114, promptsIndexed 25, observations 0이다(`data/agent-handoff/grokbot/sessions_index.json:3`,`4`,`6`,`7`).
- baseline의 내장 preview는 UTF-16을 잘못 문자열화해 NUL이 각 749개 포함됐다(`var/adaptive-arch-20261206/baseline/history_and_session_baseline.json:96`,`97`). 이 preview mechanism은 REPLACE다.

## 측정된 세션 사실
- Codex 7일: toolObserved 381, succeeded 324, failed 57, repeatExtraCalls 0. rg는 118회 중 29회 실패했고 그중 20회가 `other`다. MCP projection은 0건이다(`codex_friction_7d.json:1`; 분류 fallback `scripts/codex_session_friction.py:828`,`856`).
- AGY 30일: userSteps 15, plannerTurns 2503, observedTurnsPerUserStep 166.87, multiToolTurnShare 0.4846, maxCallsInTurn 141. toolUnresolved 395, exact 반복은 read_file 36회·run_command 20회다(`agy_patterns_30d.json:1`).
- AGY matcher는 positional transcript step binding이므로 confirmedDoneOverDeclaredRate 0.9076은 사용자-visible DONE의 진리값이 아니다(`scripts/agy_desktop_session_patterns.py:224`,`230`,`367`,`372`).
- Grok index의 114개 세션은 22개 unique head_commit에 있고 base `d325a1e2`에는 0개다. commit-distance 추출은 332~882, session-weighted 평균 535.56/unique-commit 평균 530.09였다(`git cat-file/merge-base/rev-list extraction -> exit 0`).
- 모든 Grok 세션의 first_prompt/last_user_prompt/last_assistant_resp가 비어 있고, completionish 세션 12개도 prompt 없이 PASS/green 류 summary만 남는다(`data/agent-handoff/grokbot/sessions_index.json:29`-`31`,`1208`,`1215`,`1820`,`1827`,`1982`,`1989`).

## 재구성된 §3.3 10문항 판정
| # | 판정 | 분류 | 검증된 답과 근거 |
|---|---|---|---|
| 1 | 혼합 | REFINE | 제품 lineage는 `PROMOTION_EVIDENCE_GAP`, firstBrokenStage `PROMOTION`, promptEvidenceCount 3/promptCitableCount 0을 드러내 증상을 숨기지 않았다(`live-w2-dev-receipt.json:71`,`77`,`80`,`84`,`85`). 반면 Codex rg 실패 20/29는 `other`로 남아 세션 도구 원인 분해는 부족하고(`codex_friction_7d.json:1`; `scripts/codex_session_friction.py:856`), prompt.citableEvidenceCount 부재 시 promptEvidenceCount fallback은 별도 보정이 필요하다(`ChatApiController.java:7239`). |
| 2 | 중복 확인, 인과 미확정 | CONSOLIDATE | CitationGate 파일 5종 중 abandonware gates/integrations 2종은 deprecated unused로 표기됐다(`com/abandonware/ai/gates/CitationGate.java:10`,`11`; `integrations/guard/CitationGate.java:8`,`9`). 실질 소비/bean은 canonical service, legacy ensemble, Nova protocol이다(`service/guard/CitationGate.java:25`; `lms/guard/CitationGate.java:13`,`14`; `DiverseSamplingOrchestrator.java:104`; `NovaProtocolConfig.java:47`,`50`). canonical service는 logOnly=false 경로에서 0개 근거를 WARN/pass로 두고 1개 이상 부족 근거를 DEGRADE/false로 처리하는 inversion이 있다(`service/guard/CitationGate.java:50`,`55`,`74`,`77`; blocked 매핑 `RagEvidenceAttributionService.java:529`,`530`). `application-patch.properties:11`은 log-only=true를 선언하지만 patch profile 활성은 NOT_RUN이고, W2 공개 0의 최종 인과 게이트도 미확정이다. |
| 3 | false-DONE 위험, 특정 주장 미확정 | RETIRE_CANDIDATE | 활성 ChatService는 ChatWorkflow로 위임하고 workflow는 주입된 DynamicContextCompressor를 사용한다(`ChatService.java:60`,`62`; `ChatWorkflow.java:397`,`3537`). legacy orchestrator/patch는 `matchIfMissing=false` 조건부이고 resources 활성 property를 찾지 못했다(`ChatOrchestrator.java:153`,`154`; `ChatOrchestratorPatch.java:155`,`156`; inventory command -> exit 0). 다만 RagCompressionAspect plan-enabled overdrive는 별도 존재다(`RagCompressionAspect.java:196`,`202`). |
| 4 | 아니다, 활성 | KEEP | QueryTransformerAnchorTailAspect와 AnchorTailQueryCompressor가 AnchorNarrower.pick을 쓰고 DynamicContextCompressor가 AnchorProbeHandler.select를 쓰고 query-transformer aspect는 matchIfMissing=true 기본 활성이다(`NovaOrchestrationAutoConfiguration.java:720`,`726`; `QueryTransformerAnchorTailAspect.java:53`,`54`; `AnchorTailQueryCompressor.java:217`,`220`; `DynamicContextCompressor.java:327`,`328`). |
| 5 | 이중 lane 확인, 퇴행 미확정 | CONSOLIDATE | 주 /chat는 canonical retriever를 쓰고(`ChatWorkflow.java:3097`), agent tool은 integrations retriever를 쓴다(`RagRetrieveTool.java:3`,`67`). canonical provenance fusion과 RRF rank term은 살아 있다(`HybridRetriever.java:2772`,`2778`; `ReciprocalRankFuser.java:75`). 같은 질의 품질 퇴행은 측정하지 못했다. |
| 6 | 부분 복구 존재, 과차단은 측정 필요 | REFINE | FactVerifierService는 verified/attributed subset recovery와 ordinary subset 검증을 둔다(`FactVerifierService.java:540`,`543`,`544`,`1104`,`1105`). release eligibility는 여러 조건 분기다(`RagControlRuntimeAdapter.java:722`,`731`). 따라서 “전량 폐기”는 아니지만 W2 finalPublicCount=0의 첫 거절 사유를 더 좁혀야 한다. |
| 7 | 사용자-visible 중복 확인, 실행중복 미확정 | CONSOLIDATE | W2는 SEARCH_STARTED와 같은 narration을 두 번 보인다(`live-w2-dev-receipt.json:51`,`54`,`55`,`61`,`63`,`66`). 발행 지점은 retrieval:rag와 retrieval:graph_rag로 다르다(`ChatApiController.java:5810`; `ChatRelationEvidenceStep.java:114`). 실제 재검색 횟수는 start/complete 짝 없이 판정 불가다. |
| 8 | GraphRAG 0 확인, 퇴행 미확정 | REFINE | W2는 graphRetrievedCount 0, graphDeliveredCount 0, graphDropped false, firstBrokenStage PROMOTION이다(`live-w2-dev-receipt.json:75`,`79`,`82`,`83`,`85`). baseline 양수 영수증이 없어 퇴행 기점은 확인되지 않았다. |
| 9 | stale memory 확인, 재작업 인과 부분 | REPLACE / RETIRE_CANDIDATE | Grok index는 base 대비 332~882커밋 뒤처지고 excerpt가 비어 있으며 completionish summary만 남는다. legacy registry는 두 orchestrator를 superseded/deprecated로 표시하지만 launch/dispatch 함수가 남아 있다(`configs/orchestration-legacy-registry.json:140`-`149`; `scripts/devin_4x_orchestrator.py:379`; `scripts/devin_fleet_sol62_orchestrator.py:331`). AGY exact 반복 56회는 확인됐지만 특정 재수정의 인과는 aggregate 한계로 미확정이다. |
| 10 | per-run gate 강함, provenance 분리 필요 | DECOUPLE | exact_rows duplicate 제외와 receipt_outcome의 DONE+accepted+PASS+모든 acceptance evidence+checklist equality는 강하다(`scripts/devin_fleet_progress.py:590`,`596`,`599`,`776`,`784`,`786`,`788`). edit release/runtime review와 postimage 검증도 있다(`scripts/devin_fleet_progress.py:988`,`993`,`1000`; `scripts/central_exec_coordinator.py:699`,`705`,`710`). bridge는 missing/`progress-` run_id를 synthetic으로 skip하고(`scripts/orch/dyn/bridges.py:454`-`457`; test `scripts/test_adaptive_policy_isolation.py:38`,`61`-`63`), 미확정 DONE은 censor한다(`scripts/orch/dyn/bridges.py:346`,`347`; `scripts/orch/dyn/telemetry.py:153`,`154`). live refresh는 `bool(ok)`로 gated다(`scripts/devin_fleet_supervisor_helper.py:750`,`755`,`758`,`760`,`761`; no-mutation test `scripts/test_adaptive_policy_isolation.py:66`,`94`,`97`,`98`). 그러나 raw telemetry는 all_terminal이면 ok=false여도 store에 누적되고 schema에 fleet final ok/receipt hash가 없으며(`scripts/orch/contracts.py:114`,`123`,`139`), 이후 strategy는 전체 store에서 derive된다(`scripts/orch/dyn/adaptive_allocator.py:440`-`442`). 따라서 후보/운영 학습 provenance 분리는 남는다. |

## 6-way 분류 요약
- KEEP: Codex bounded telemetry collector, AGY repeated-identical detector, exact-ID acceptance/receipt gate, postimage-bound edit completion verifier, AnchorTail/AnchorProbe preservation, selfimprove candidate isolation.
- REFINE: AGY positional matcher, Grok bridge freshness/extraction coverage, FactVerifier subset recovery, evidence/citation lineage, GraphRAG lineage telemetry, Codex shell failure taxonomy, canonical service CitationGate zero-vs-partial boolean adapter.
- CONSOLIDATE: CitationGate family, dual HybridRetriever fusion kernel/provenance, SEARCH_STARTED idempotent event contract.
- DECOUPLE: terminal fleet outcome 기록 → capability store → allocation strategy → recovery ordering의 승격 경계.
- REPLACE: Grok excerpt role/content heuristic, baseline embedded UTF-16 preview, selfimprove matched-pair policy/workload proxy(`scripts/selfimprove/signals.py:598`,`603`,`604`,`664`,`666`,`697`).
- RETIRE_CANDIDATE: deprecated Devin orchestrator launchers와 legacy ContextOrchestrator/Overdrive 전용 branch. 단, plan-enabled RagCompressionAspect 경로는 별도 평가다.

## 설계 비교
| 축 | 현재 설계 | 목표 설계 |
|---|---|---|
| 세션 memory | 오래된 head_commit과 비어 있는 excerpt를 남기고 completionish summary와 원본 대화가 끊긴다. | schema-aware parser, freshness/commit-distance, extraction coverage, verification receipt link를 함께 저장한다. |
| false DONE 방어 | per-run acceptance·synthetic skip·censor·final-ok-gated refresh는 강하지만 raw telemetry가 final ok 없이 store에 누적되고 provenance가 부족하다. | 검증된 원본 영수증 hash와 fleet final ok를 학습 입력에 묶고, 운영 allocation은 승격된 strategy revision만 읽는다. |
| answer guardrail | 중복 게이트와 복잡한 release 분기가 공존하지만 verified subset 복구와 lineage 가시성은 있다. | citation/evidence/fact release를 lineage-aware 단일 계약으로 통합하고 첫 거절 사유와 supported/unsupported 계수를 표준화한다. |
| telemetry | retrieval/citation count와 duplicate event는 보이지만 실행 횟수·graph 미진입/빈결과/탈락이 분리되지 않는다. | turnId/stage/attempt/cause와 branch entered/candidate/compressed/delivered count를 기록한다. |

## NOT_RUN
- Directive §3.3 원문 대조: NOT_RUN — 원문이 checkout에 없음.
- Gradle compile/test: NOT_RUN — 브리프의 분석 전용 제한.
- 서버 재시작 및 live `/chat` 품질 측정: NOT_RUN — 브리프 범위 밖.
- 유료 API 호출: NOT_RUN — 브리프 범위 밖.
- 동일 질의 품질 회귀 벤치: NOT_RUN — 승인된 live run 부재.
- application-patch profile 활성 여부 및 log-only runtime 해석: NOT_RUN — static/read-only audit.
- 반복 호출과 특정 재수정의 직접 인과 판정: NOT_RUN — 입력이 aggregate session summary라 개별 인과 추적 불가.

## Acceptance 증거
- `summary.json`은 10개 structuralQuestions, 22개 findings, 6개 classification을 모두 포함하며 `python -B -c json.load` 검증이 exit 0이었다(`var/adaptive-arch-20261206/workers/d04-session-friction-and-false-done/summary.json:1`).
- 이 문서는 결론 3줄, 검증 evidence, 설계 비교, NOT_RUN을 포함한다(`docs/ops/adaptive-arch-20261206/workers/d04-session-friction-and-false-done.md:4`-`64`).
