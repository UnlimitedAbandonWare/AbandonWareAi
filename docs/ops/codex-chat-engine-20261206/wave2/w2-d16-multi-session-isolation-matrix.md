# W2-D16 — Multi-Session, Concurrent-Tab & Cross-User Isolation Matrix

- **상태 / Status:** 정적 감사 완료 · static audit complete
- **기준 / Base:** `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (`git rev-parse HEAD` -> exit 0)
- **기계 판독 산출물 / Machine-readable companion:** `var/codex-chat-poc/wave2/w2-d16-multi-session-isolation-matrix/findings.json` (`python -B -c ... json.load` -> exit 0; `findings=5 matrix=13 controls=10 sources=16`)
- **가드레일:** 제품 Java/JS/HTML/CSS 수정 0 · 비밀 열람 0 · 외부 API 0 · git write 0 · Gradle 0
- **미실행 / NOT_RUN:** Spring 다중 사용자 브라우저 런타임, 다중 노드 클러스터 런타임, Gradle/Java 테스트. 본 산출물은 감사 보고서이며 제품 소스를 바꾸지 않았다.

## 1. 결론 요약 (한국어)

현재 코드의 **기본 격리 방향은 정확하다.** 세션 소유권은 관리자 사용자명 또는 게스트 `ownerKey`의 정확한 일치로 판정하고 (`ChatSessionAccessGuard.java:49-55`), 실행 능력(run capability)은 세션 ID와 무관하게 추측 가능한 공유 식별자가 아니라 랜덤 UUID `runId`로 발급한다 (`ChatRunRegistry.java:196-199`, `ChatRunExecutionContext.java:976-979`). 레지스트리는 토큰으로 찾은 뒤 요청된 `sessionId`와 다시 대조하므로 (`ChatRunRegistry.java:2218-2224`), 한 세션의 토큰을 다른 세션 ID와 결합해도 attach/state/cancel/ack 대상이 되지 않는다.

동시 실행 제어도 서버가 최종 권한이다. `beginOrJoin`은 세션당 하나의 비종료 run만 원자적으로 설치하고 (`ChatRunRegistry.java:534-575`), 컨트롤러는 비소유 동시 생성 요청을 dispatch 전에 `run_active` 계열로 거절한다 (`ChatApiController.java:3068-3085`, `ChatApiController.java:5137-5148`). 따라서 같은 소유자의 두 탭이 같은 세션에 동시에 질문을 보내도 서버는 두 번째 생성을 조인하거나 교체하지 않는다. 서로 다른 세션은 별도 `sessionId`/토큰 쌍으로 독립된다.

브라우저 저장소 역시 방어적으로 분리되어 있다. 활성 run 토큰과 현재 세션 ID는 `sessionStorage`에만 기록되고 (`chat.js:297-299`, `chat.js:977-984`, `chat.js:1034-1049`), `localStorage`에 능력 토큰을 쓰는 코드는 정적 검색에서 발견되지 않았다 (`rg ... localStorage ... runToken` -> exit 1). 이는 탭 간 능력 공유를 막지만, 동시에 **두 번째 탭은 진행 중 run을 자연 복구할 수 없다**는 가용성 제한을 만든다.

클러스터 피어 경로는 Wave 2 개선으로 `afterSeq`를 HMAC v2 입력에 포함하고 (`ChatRunCluster.java:113-126`), 시간창·상수시간 비교·단일 사용 nonce를 검증한다 (`ChatRunCluster.java:129-145`). 피어 명령은 exact owner가 수신 노드의 instance/boot에 로컬하고 가용할 때만 통과한다 (`ChatRunCluster.java:146-147`, `ChatRunOwnerDirectory.java:85`). 현재 통합 테스트 소스는 `afterSeq` 변조가 403으로 실패함과 세션 프레임 보존 증분 재생을 명시한다 (`CodexExecutionEngineIntegrationTest.java:394-419`).

잔여 문제는 세 가지 축이다. 첫째, **세션 row가 없는데 exact replay가 남아 있는 비정상 상태**에서는 attach/cancel이 명확한 소유권 확인 없이 exact-token 능력만으로 진행될 수 있다(`W2D16-G1`). 정상 삭제는 run fence 후 row 삭제이므로 (`ChatApiController.java:7932-7944`) 도달 조건은 좁지만, replay 경계의 fail-closed 일관성은 아직 없다. 둘째, 게스트 fallback(`ipua:`/`system:`) 거부 정책이 엔드포인트별로 동일하지 않다(`W2D16-G2`). 정상 부트스트랩은 UUID 쿠키를 먼저 부여하므로 조건부 저위험이다. 셋째, superseded terminal run의 자동 복구/역사 replay 구분은 여전히 저위험 귀속 위험으로 남는다(`W2D16-G5`).

## 1E. Executive summary (English)

The dominant isolation architecture is sound. Session ownership is exact username-or-ownerKey matching, run capabilities are random per-run UUIDs, and every exact-run operation resolves the token and then re-checks the requested session pair. Concurrent generation in one session is fenced server-side by the atomic one-active-run registry, while distinct sessions remain independent. Browser state uses tab-scoped `sessionStorage` for the active run token and current session id; no localStorage run-capability write was found.

The clustered peer relay now authenticates incremental cursors: `afterSeq` is part of the v2 HMAC input, timestamps are windowed, digest comparison is constant-time, and nonces are single-use on the receiving node. Peer commands are additionally constrained by exact owner locality, boot identity, and lease/replay availability.

Residual issues are narrow but real. A missing durable session row is still treated as permission to continue in shared authorization logic, so an exact replay/control path can rely on token possession if the deletion invariant is ever broken. Shared guest fallback identities are rejected inconsistently across endpoints. Cross-tab active-run recovery is fail-closed but limited because the exact token is deliberately not shared or disclosed. Finally, explicit replay of a superseded terminal run is same-owner/token-gated, yet automatic restoration should more clearly distinguish historical replay from current-turn output.

## 2. 재사용한 Wave 1/2 근거 · Reused evidence

- Wave 1 `d04`는 세션/recovery 격리, missing-row attach, guest fallback 불일치, superseded-run 귀속 위험을 이미 식별했다 (`d04-session-recovery-isolation-audit.md:55-85`). 본 감사는 그 결론을 현재 파일 라인으로 재확인하고 다중 세션/동시 탭/클러스터 nonce 축으로 확장했다.
- Wave 1 라이브 종합은 타 소유자 세션 조회에서 `RESET_SESSION` 및 유출 0을 보고했으나 (`FINAL_CAMPAIGN_REPORT.md:114-118`) 본 보고서는 이를 런타임 재실행 없이 인용만 한다.
- Wave 2 종합은 클러스터 HMAC v2 `afterSeq` 결합과 위변조 403 검증을 완료로 보고했다 (`WAVE2_FINAL_REPORT.md:30-33`, `WAVE2_FINAL_REPORT.md:68`). 본 감사는 해당 구현의 현재 정적 경계와 남은 hardening gap을 분리한다.

## 3. 격리 매트릭스 · Isolation matrix

| ID | Scenario | Static verdict | Evidence-anchored judgment |
|---|---|---|---|
| MS-01 | Distinct authenticated owners read/control each other's session | **PASS_STATIC** | Exact username ownership (`ChatSessionAccessGuard.java:49-53`); foreign detail is 403/reset (`ChatApiController.java:7997-8006`); foreign restore unit fixture is neutral (`ChatApiMobileRestoreAndSearchFlagTest.java:158-170`). Real-admin read is deliberate and ambient `proto-open`/`prototype` names are excluded (`ChatApiController.java:5063-5079`). |
| MS-02 | Distinct guest browsers/owner cookies | **PASS_STATIC** | Normal bootstrap assigns random UUID ownerKey and HttpOnly/SameSite=Lax cookie (`OwnerKeyBootstrapFilter.java:68-86`); guest detail requires equality (`ChatApiController.java:7997-8000`); match/mismatch unit fixtures exist (`ChatApiMobileRestoreAndSearchFlagTest.java:187-218`). |
| MS-03 | Two concurrent sessions for the same owner | **PASS_STATIC** | Runs are keyed per session and exact token lookup revalidates sessionId (`ChatRunRegistry.java:534-575`, `ChatRunRegistry.java:2218-2224`); guest sessions persist the pre-resolved ownerKey (`ChatHistoryServiceImpl.java:1368-1405`). |
| MS-04 | Two concurrent tabs submit generation in the same session | **PASS_STATIC** | Atomic registry admits one nonterminal run (`ChatRunRegistry.java:540-575`); non-owner generation is rejected before dispatch (`ChatApiController.java:3071-3082`, `ChatApiController.java:5137-5148`). Browser one-slot queue is only UX; server remains authoritative (`chat.js:8737-8777`). |
| MS-05 | Second tab opens same session during first tab's active run | **FAIL_CLOSED_WITH_RECOVERY_LIMITATION** | Capability is stored in per-tab sessionStorage (`chat.js:977-984`) and reload recovery requires it (`chat.js:2206-2218`); `/state` does not ordinarily return a token except receipt recovery (`ChatApiController.java:2566-2570`), and session detail exposes state without token (`ChatApiController.java:8019-8037`). Isolation is strong; cross-tab continuation is limited. |
| MS-06 | Same tab reloads during its exact active run | **PASS_STATIC** | Stored exact pair is validated through `/state` before read-only attach (`chat.js:2206-2291`); exact state becomes neutral on mismatch (`ChatApiController.java:2477-2489`); attach never starts generation (`ChatApiController.java:3039-3051`). |
| MS-07 | Token copied with a different session id | **PASS_STATIC** | Token lookup then exact session equality (`ChatRunRegistry.java:2218-2224`); wrong exact pair returns neutral state or `run_not_found_or_replaced` (`ChatApiController.java:2487-2489`, `ChatApiController.java:3049-3051`). |
| MS-08 | Owner/account changes while tab-local state remains | **PASS_STATIC** | Server ACL is independent of browser storage (`ChatApiController.java:3032-3036`, `ChatApiController.java:7997-8006`); forbidden/missing restore clears local session and run identity (`chat.js:2080-2084`). |
| MS-09 | Same-node cluster peer nonce replay | **PASS_STATIC** | Valid HMAC/time window first, then synchronized nonce cache rejects duplicate/full cache (`ChatRunCluster.java:129-145`); afterSeq tamper fixture expects 403 (`CodexExecutionEngineIntegrationTest.java:394-405`). |
| MS-10 | Cross-node cluster peer replay | **PASS_WITH_LOW_HARDENING_GAP** | MAC does not name target instance (`ChatRunCluster.java:113-118`), but exact owner must be local to receiving instance/boot and available (`ChatRunCluster.java:146-147`, `ChatRunOwnerDirectory.java:85`). No exploit confirmed; explicit audience binding would strengthen it. |
| MS-11 | Session row absent while exact replay survives | **RESIDUAL_MEDIUM_GAP** | `authorize` treats missing row as allowed (`ChatSessionAccessGuard.java:24-29`); attach/cancel can proceed on exact token (`ChatApiController.java:3032-3051`, `ChatApiController.java:2381-2385`). Normal deletion fences first (`ChatApiController.java:7932-7944`), so this is conditional but fail-open at the invariant boundary. |
| MS-12 | Shared guest fallback identity (`ipua:`/`system:`) | **RESIDUAL_LOW_CONDITIONAL_GAP** | `canAccessSession` rejects shared fallbacks (`ChatApiController.java:4992-5009`), while `ChatSessionAccessGuard` and session detail use direct equality (`ChatSessionAccessGuard.java:49-55`, `ChatApiController.java:7997-8000`). Bootstrap normally prevents fallback (`OwnerKeyBootstrapFilter.java:68-74`). |
| MS-13 | Explicit replay of superseded terminal run | **RESIDUAL_LOW_ATTRIBUTION_RISK** | Terminal exact runs remain attachable by design (`ChatRunRegistry.java:836-840`); state exposes `currentRun` separately (`ChatApiController.java:2564-2568`); nonpersisted browser replay does not require it (`chat.js:2248-2254`). Cross-user impact remains ACL/token constrained. |

## 4. Positive architecture to preserve · 유지해야 할 구조

1. **Run token is a capability, not an ownership proof.** The public controller performs session ACL before attach (`ChatApiController.java:3032-3051`), and exact token lookup only selects the run after that boundary. This separation should remain explicit.
2. **Owner writer authority is object-capability based.** `isOwner` compares the context's commit lease object, so a stale owner cannot complete a replacement merely by knowing session/run strings (`ChatRunRegistry.java:2183-2185`, `ChatRunRegistry.java:2203-2209`).
3. **Request receipt recovery is owner-bound.** Receipt binding validates 64-hex owner/key hashes, refuses owner changes, and fails closed on ambiguity (`ChatRunRegistry.java:658-685`); admin/anonymous identities are namespaced before hashing (`AttachmentOwnerIdentity.java:19-34`).
4. **Cluster owner directory contains routing metadata only.** Schema comments explicitly exclude prompts, responses, credentials and subscriber identifiers (`V20260912_05__chat_run_owners.sql:1-17`). Expired ACTIVE owners are uncertainty tombstones, not takeover candidates (`ChatRunOwnerDirectory.java:186-189`).
5. **Browser stale-context fences are layered.** Active-run generation checks (`chat.js:1013-1032`), session-detail validation (`chat.js:1402-1439`), selection generation checks (`chat.js:1495-1529`) and restore-time 403/404 cleanup (`chat.js:2080-2084`) independently reduce stale UI application.
6. **Settings localStorage is not run authority.** Settings cache snapshots carry an ownerScopeId hash and are re-read/reconciled with the server (`chat-settings-bridge.js:118-164`, `chat-settings-bridge.js:426-493`); cross-tab storage events only trigger revalidation (`chat-settings-bridge.js:597-605`).

## 5. Confirmed residual findings · 확인된 잔여 발견

### W2D16-G1 — MEDIUM: missing session row는 attach/cancel에서 fail-open 경계다

`ChatSessionAccessGuard.authorize`는 `session == null`이거나 접근 가능하면 거절하지 않는다 (`ChatSessionAccessGuard.java:24-29`). 생성 경로에는 새 세션을 허용하는 의도가 있지만, exact attach도 같은 guard를 사용한 뒤 registry pair만 확인한다 (`ChatApiController.java:3032-3051`). `/cancel` 승인 역시 session이 없으면 `true`를 반환한다 (`ChatApiController.java:2381-2385`). 정상 삭제는 registry fence/cancel 후 row를 삭제하므로 (`ChatApiController.java:7932-7944`) 실제 도달은 삭제 불변식 실패나 직접 DB 손상에 의존한다. 그럼에도 replay/control은 “소유권을 증명할 수 없음”을 허용으로 해석하면 안 된다.

**Required:** exact replay/control에서는 row 존재 + owner 일치 또는 명시적 deletion tombstone 소유 증명을 요구한다. 생성 전용 null 허용语义를 attach/cancel과 분리한다.

### W2D16-G2 — LOW: 게스트 fallback identity 거부가 endpoint별로 불일치한다

`canAccessSession`은 `ipua:`/`system:` fallback을 거부하고 (`ChatApiController.java:4992-5009`), session list도 fallback이면 빈 목록을 반환한다 (`ChatApiController.java:7879-7885`). 그러나 stream attach의 `ChatSessionAccessGuard`와 session detail의 `traceOwner`는 단순 equality다 (`ChatSessionAccessGuard.java:49-55`, `ChatApiController.java:7997-8000`). 정상 요청에서는 bootstrap이 random UUID ownerKey를 request attribute/cookie로 제공해 (`OwnerKeyBootstrapFilter.java:68-86`) resolver fallback에 도달하지 않는다. 따라서 이것은 confirmed production exploit가 아니라 conditional policy inconsistency다.

**Required:** 하나의 guest-owner predicate를 attach/detail/state/ack/cancel/list/delete에 공통 적용하고, fallback 저장/조회를 fail-closed로 검증하는 단위 테스트를 추가한다.

### W2D16-G3 — INFO: 동시 탭 격리는 강하지만 active-run continuation은 제한된다

`chat.activeRun`은 sessionStorage에만 기록되고 (`chat.js:977-984`), 복구도 그 저장값이 있을 때만 시작한다 (`chat.js:2206-2218`). `/state`는 idempotency receipt recovery에서만 토큰을 반환하고 (`ChatApiController.java:2464-2476`, `ChatApiController.java:2569`) session detail의 latest run state에는 토큰이 없다 (`ChatApiController.java:8019-8037`). 따라서 두 번째 탭은 첫 탭의 run capability를 자연 상속하지 않는다. 이는 cross-tab token leakage 방지에 유리하지만, 사용자가 같은 계정/같은 브라우저의 다른 탭에서 진행 중 답변을 이어 보지 못하는 가용성 제한이다.

**Design note:** 공유 localStorage로 토큰을 옮기지 말고, 세션 ACL 통과 후 서버가 short-lived owner-bound resume capability를 발급하는 방식만 검토해야 한다.

### W2D16-G4 — LOW: cluster HMAC에는 명시적 target/protocol audience가 없다

현재 v2 payload는 `action/sessionId/runToken/afterSeq/time/nonce`를 포함하지만 (`ChatRunCluster.java:113-118`) 수신 대상 instance와 protocol version audience는 없다. nonce cache는 수신 노드 로컬이고 (`ChatRunCluster.java:48`, `ChatRunCluster.java:140-145`), 비 owner 노드는 exact owner locality/boot 검사에서 실패한다 (`ChatRunCluster.java:146-147`, `ChatRunOwnerDirectory.java:85`). 따라서 cross-node replay의 cross-user 영향은 확인되지 않았지만, 이 안전성은 디렉터리 검사에 의존한다.

**Required:** 다음 protocol revision에서는 target instance와 protocol version을 canonical input에 포함하고, positive cursor가 v1/full replay로 강등되지 않음을 계속 테스트한다.

### W2D16-G5 — LOW: superseded terminal replay의 current-turn 귀속은 아직 약하다

Registry는 terminal exact run을 token으로 replayable하게 유지하고 (`ChatRunRegistry.java:836-840`), `/state`는 `currentRun`을 별도로 노출한다 (`ChatApiController.java:2564-2568`). persisted answer restore는 `currentRun`을 요구하지만 (`chat.js:2232-2246`), nonpersisted replay는 `attachable`과 status만으로 진행한다 (`chat.js:2248-2254`). exact token possession + same-owner ACL이 cross-user 확산을 막지만, 같은 세션의 오래된 output이 current transcript와 구분되지 않을 위험이 남는다.

**Required:** automatic recovery는 `currentRun`을 요구하고, historical replay를 허용한다면 UI에서 명확한 과거 replay 라벨/분리 영역으로 렌더한다.

## 6. 수행한 검증 · Validation performed

| Command / evidence action | Exit / result |
|---|---|
| `git rev-parse HEAD` | exit 0; `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` |
| targeted reads of Java/JS/SQL/test files listed in findings.json | completed; source SHA-256/line counts recorded in `findings.json` |
| `rg -n "localStorage.*(chat\.activeRun|chat\.currentSessionId|runToken)|(chat\.activeRun|chat\.currentSessionId|runToken).*localStorage" main/resources/static/js` | exit 1 (no matches) |
| `rg -n "sessionStorage\.setItem\(ACTIVE_RUN_STORAGE_KEY|sessionStorage\?\.setItem\(ACTIVE_RUN_STORAGE_KEY|localStorage\.setItem\(ACTIVE_RUN_STORAGE_KEY" main/resources/static/js/chat.js` | exit 0; matched `chat.js:978` |
| `python -B -c "import json; ... findings.json ..."` | exit 0; `json_ok findings=5 matrix=13 controls=10 sources=16` |
| Gradle/JUnit/browser/multi-node runtime | NOT_RUN — audit-only dispatch; no product source changed |

## 7. Non-goals and boundaries · 범위 경계

이 문서는 제품 소스 수정, 새 인증 모델, 클러스터 배포, 브라우저 실측 또는 Gradle 검증을 수행하지 않는다. 기존 Wave 1/2의 런타임 주장은 재실행하지 않고 문서 근거로만 인용했다. 모든 현재 코드 판정은 위에 기록한 파일 SHA-256과 라인 앵커 기준이다.
