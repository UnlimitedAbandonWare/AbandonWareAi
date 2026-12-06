# W2-D11 Seeded GraphRAG Multi-Hop Attribution & Lineage Audit

Base: `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`.  
Mode: read-only static source audit. No product source, provider, database, browser, or Gradle execution was performed. Machine-readable companion: `var/codex-chat-poc/wave2/w2-d11-graphrag-seeded-lineage/findings.json`.

## 한국어 요약

**판정: 인가되지 않은 private 노드가 최종 공개 근거(`finalPublicEvidence`)로 새어 나가는 정적 경로는 발견하지 못했다.** 그러나 승인된 seeded multi-hop 문서가 최종 공개 근거에 도달하더라도 `graphPath`, hop 수, path source 목록, chunk id가 공개 근거 객체에 보존되지 않는다. 따라서 현재 구현은 privacy 쪽으로는 fail-closed에 가깝지만, multi-hop attribution/lineage 설명 가능성은 불완전하다.

핵심 근거:

1. `GeneralGraphScope`는 persisted owner와 requester hash가 같을 때만 생성된다 (`main/java/com/example/lms/service/rag/graph/GeneralGraphScope.java:29-41`). 컨트롤러는 검증된 owner를 먼저 묶고 scope를 bind하며 (`main/java/com/example/lms/api/ChatApiController.java:4055-4056`, `ChatApiController.java:7591-7599`), workflow는 session이 일치할 때만 retrieval metadata에 넣는다 (`main/java/com/example/lms/service/ChatWorkflow.java:2748-2752`). `QueryUtils`도 실제 scope object와 session 일치만 인정한다 (`main/java/com/example/lms/service/rag/QueryUtils.java:140-146`).
2. Neo4j seeded traversal은 모든 chunk/entity/relation에 같은 `scopeKey`를 요구하고 seed는 exact `sourceId`+`sourceRevision`으로 시작한다 (`main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java:105-158`, `Neo4jKnowledgeGraphClient.java:190-199`).
3. `KnowledgeGraphHandler.expandSeeded`는 seed ref, BM25 보조 seed ref, 모든 relation `pathSources` ref, target hit source를 모두 `GeneralGraphSourceAuthority`로 재확인한다 (`main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java:98-103`, `KnowledgeGraphHandler.java:119-121`, `KnowledgeGraphHandler.java:151-156`). attachment는 owner/session/channel + consentEpoch + revision + unitsJson이 모두 현재값과 같아야 한다 (`main/java/com/example/lms/service/AttachmentSourceStore.java:196-205`). legacy unscoped fallback은 명시적으로 제외된다 (`KnowledgeGraphHandler.java:298-321`).
4. promotion은 graph metadata를 `KG` kind로 인식하지만 (`main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:754-755`, `RagEvidenceAttributionService.java:1373-1375`) 여전히 citable locator와 evidence/citation gate를 요구한다 (`RagEvidenceAttributionService.java:1215-1221`, `RagEvidenceAttributionService.java:1447-1505`, `RagEvidenceAttributionService.java:555-570`).
5. prompt에서 공개 인용 권한은 `CITABLE EVIDENCE METADATA` 블록만 부여한다. 승격되지 않은 graph passage는 `[KG BACKGROUND - do not cite]`로 렌더링된다 (`main/java/com/example/lms/prompt/StandardPromptBuilder.java:240-247`, `StandardPromptBuilder.java:282-304`, `StandardPromptBuilder.java:581-630`).
6. 최종 공개 근거는 release 후 `visibleEvidenceMetadata`에서 나오고 (`ChatWorkflow.java:6301-6303`, `ChatWorkflow.java:6536-6546`), controller가 body 누락/presentation hold/semantic mismatch/restore encoding 실패 시 전부 철회한다 (`main/java/com/example/lms/api/ChatApiController.java:7105-7121`).

## English summary

**Verdict: no static path was found that leaks unauthorized private graph nodes into `finalPublicEvidence`.** The authorization fence is consistently owner/session/consent-epoch/revision based. The larger defect is attribution loss: even when an authorized seeded graph-hop document survives retrieval and citation promotion, the terminal public evidence DTO cannot represent the multi-hop path that produced it.

The chain is fail-closed for private non-attachment content because quoted session evidence has no public locator. It is partially explainable for attachments because attachment provenance can be public to the owning user, but it still lacks hop/path lineage. Several release paths also keep only WEB citations, so KG evidence can be dropped late even when it was validly promoted.

## End-to-end trace

### 1. Scope admission / 범위 승인

- Scope creation compares the persisted session owner hash with the requester hash; failure returns empty (`GeneralGraphScope.java:29-41`).
- Memory enablement requires positive consent epoch (`GeneralGraphScope.java:43-52`).
- The scope index namespace is `sha256(ownerNamespace:sessionId:GENERAL:consentEpoch)` (`GeneralGraphScope.java:49-52`). Raw owner identity is therefore not the Neo4j key.
- ChatWorkflow copies the scope into `metaHints` only if `matchesSession(sessionIdLong)` succeeds (`ChatWorkflow.java:2748-2752`).
- `QueryUtils.generalGraphScope` accepts only an actual `GeneralGraphScope` instance whose session matches query metadata (`QueryUtils.java:140-146`).

### 2. Seeded graph expansion / 시드 그래프 확장

- HybridRetriever invokes expansion only when graph metadata is enabled, a seeded handler exists, and the query carries a memory-enabled scope (`main/java/com/example/lms/service/rag/HybridRetriever.java:2120-2124`).
- `expandSeeded` first validates original fused candidates as seeds through `sourceAuthority.source(scope, ref)` (`KnowledgeGraphHandler.java:98-103`). BM25-derived candidates are also skipped unless authorized (`KnowledgeGraphHandler.java:119-121`).
- The Neo4j query scope-filters chunks, entities and relations; relation source refs are returned as `pathSources` (`Neo4jKnowledgeGraphClient.java:119-158`).
- `projectSeeded` drops any hit whose score is invalid, whose path is empty, or where **any** relation path source fails authority resolution; it separately requires the target hit source to resolve (`KnowledgeGraphHandler.java:151-156`).
- Accepted content receives `graphPath`, `graphHops`, `graphScore` metadata and an in-text untrusted/DATA_ONLY warning (`KnowledgeGraphHandler.java:156-163`). Original evidence is preserved while deeper graph additions are removed first under the context budget (`KnowledgeGraphHandler.java:166-171`).
- Deadline behavior is bounded: HybridRetriever may accept only an already completed first-hop partial result, otherwise marks deadline/unavailable/saturated status (`HybridRetriever.java:2134-2169`).

### 3. Authority and leakage fence / 인가·유출 방지 fence

- Attachment rows must be live, owner/session/channel matching, memory-enabled, consentEpoch equal, revision equal, and have `unitsJson` (`AttachmentSourceStore.java:196-205`). Tombstoning increments revision and clears consent/units (`AttachmentSourceStore.java:141-146`).
- Chat-message evidence must belong to the same session, be USER or ASSISTANT, and retain the current content revision (`main/java/com/example/lms/service/rag/graph/GeneralGraphSourceAuthority.java:338-354`).
- Attachment payloads are framed as untrusted original documents with `executionAuthority=DATA_ONLY`, bounded to 4000 chars (`GeneralGraphSourceAuthority.java:216-240`).
- Quoted session evidence is explicitly untrusted and not verified user fact (`GeneralGraphSourceAuthority.java:243-263`).

### 4. Citation promotion / 인용 승격

- Graph candidates become `kind=KG` when metadata has `retrieval_source=kg` or `graphPath` (`RagEvidenceAttributionService.java:754-755`, `RagEvidenceAttributionService.java:1373-1375`).
- Non-attachment KG candidates do not fall back to URLs embedded in body text (`RagEvidenceAttributionService.java:766-783`). Private quoted session evidence has no URL/filePath/attachment locator, so it fails `hasCitableLocator` (`RagEvidenceAttributionService.java:1484-1505`) and cannot become a public citation.
- Attachment graph evidence can become citable only because `AttachmentProvenance` validates source id, positive revision, filename, role, and locator (`main/java/com/example/lms/dto/RagEvidenceMetadata.java:31-49`; `RagEvidenceAttributionService.java:756-763`).
- Promotion still requires evidence coverage plus citation gates before any candidate is promoted (`RagEvidenceAttributionService.java:400-533`, `RagEvidenceAttributionService.java:555-570`).

### 5. Prompt boundary / 프롬프트 경계

- `StandardPromptBuilder` labels all retrieval text as untrusted DATA_ONLY (`StandardPromptBuilder.java:240-247`).
- Only metadata present in `CITABLE EVIDENCE METADATA` is public citation permission (`StandardPromptBuilder.java:597-629`).
- Unpromoted graph passages are rendered as `[KG BACKGROUND - do not cite]` (`StandardPromptBuilder.java:294-304`). This prevents citation use but not all model influence; that is authorized background context by design.

### 6. Final public evidence / 최종 공개 근거

- Post-release `visibleEvidenceMetadata` is the filtered `citableEvidence` (`ChatWorkflow.java:6301-6303`) and is returned in `ChatResult` (`ChatWorkflow.java:6536-6546`).
- The controller emits non-empty evidence as an SSE evidence event (`ChatApiController.java:4140-4148`) and records `finalAnswer.publicEvidenceCount` (`ChatApiController.java:7139-7149`).
- Evidence is withdrawn when the body is missing, presentation is held, semantic/persistable answer differ, or restore encoding fails (`ChatApiController.java:7108-7121`).

## Findings / 발견

| id | verdict | severity | finding |
|---|---|---:|---|
| W2D11-F1 | PASS | high | Cross-owner/stale/revoked/unscoped rows are fenced before projection (`GeneralGraphScope.java:29-41`, `Neo4jKnowledgeGraphClient.java:119-158`, `KnowledgeGraphHandler.java:151-156`, `AttachmentSourceStore.java:196-205`). |
| W2D11-F2 | PASS_WITH_DESIGN_NOTE | medium | Private non-attachment graph evidence is not publicly citable, but authorized unpromoted graph text remains model background (`GeneralGraphSourceAuthority.java:243-263`, `StandardPromptBuilder.java:294-304`). |
| W2D11-F3 | GAP | medium | `finalPublicEvidence` has no machine-readable `graphPath`, hop count, pathSources, relation kinds, or chunk id (`KnowledgeGraphHandler.java:156-163`, `RagEvidenceMetadata.java:13-25`). |
| W2D11-F4 | GAP | medium | Terminal graph-drop detection uses relation-expansion counts/proxy, not `retrieval.kg.seeded.authorizedCount` (`ChatApiController.java:7140-7156`). |
| W2D11-F5 | GAP | low | `rag.dynamic.kgActivated` is written before dependency availability checks and can overstate actual authorized retrieval (`KnowledgeGraphHandler.java:81-90`). |
| W2D11-F6 | RISK_ACCEPTED_FAIL_CLOSED | medium | Some verification release paths retain only WEB citations, dropping valid KG evidence late (`ChatWorkflow.java:5846-5859`, `ChatWorkflow.java:6278-6293`). |
| W2D11-F7 | PASS | low | Controller freeze withdraws evidence on hold/mismatch/non-persistable encoding (`ChatApiController.java:7105-7121`). |

## Privacy leakage assessment / privacy 유출 평가

- **Foreign owner / cross-session:** blocked by owner hash, session match, consent epoch, scopeKey namespace, and relational authority rechecks.
- **Revoked or edited attachment:** blocked because tombstone/update changes revision and/or clears consent; lookup requires exact current revision and consent epoch.
- **Private chat-message graph evidence:** may enter authorized model background, but lacks a public locator and is not citation-promotable.
- **Authorized attachment graph-hop evidence:** may be publicly visible to the same owner as citation provenance. This is not cross-user leakage, but final metadata lacks hop lineage.
- **Graph path string:** inserted only after target and all path sources pass authority checks. No pre-validation leak path was found in `projectSeeded`.

## Gaps and recommended follow-ups / 후속 권고

1. **P1 — add redacted graph lineage metadata.** Add a sidecar or DTO field with terminal source hash, revision-present flag, hops, pathSource count, `pathHash12`, chunk id hash, and seeded authorizedCount. Do not expose raw private text or owner namespace.
2. **P1 — make terminal graph-drop telemetry seeded-aware.** Include `retrieval.kg.seeded.authorizedCount` and seeded status in `graphEvidenceDropped`, separate from relation WEB expansion.
3. **P2 — split attempted vs activated telemetry.** Move `rag.dynamic.kgActivated` after dependency/authority checks or add `kgAttempted`.
4. **P2 — add focused tests.** Cover seeded two-hop attachment promotion through final evidence, revoked consentEpoch, edited sourceRevision, foreign-owner scope, timeout-first-hop admission, and WEB-only release filtering.
5. **P2 — decide background policy explicitly.** If private graph evidence must be citation-only rather than background-only, `StandardPromptBuilder` currently does not implement that stricter policy.

## Verification record / 검증 기록

- `Get-ChildItem docs\ops\codex-chat-engine-20261206` → exit 0; confirmed Wave 1 artifacts and reused D06 rather than duplicating it.
- Static source reads listed above → file:line evidence embedded throughout this report.
- `findings.json` write → completed at `var/codex-chat-poc/wave2/w2-d11-graphrag-seeded-lineage/findings.json`.
- Gradle/tests/live server/browser/Neo4j/provider verification → NOT_RUN, outside this read-only audit brief.
