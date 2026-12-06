실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

# W2-D02 Baseline Source / BootJar / Runtime Drift Verification

- Task: `devin-sub/20261206-094509-devin-02-baseline-source-bootjar-84edc7` / Wave 2 `w2-d02`
- Machine findings: `var/codex-chat-poc/wave2/w2-d02-baseline-artifact-drift/findings.json` (`sha256: f54c6f3079ce5a5546d22e395fb565342b362bee714ccbe0b07631493c3c8845`, `findings.json:2`)
- Non-atomic working-tree snapshot: `2026-12-06T10:15:22.236392+09:00` / UTC `2026-12-06T01:15:22.236392Z`; per-file `observedAtUtc` is authoritative because a live writer was present (`findings.json:4-5`, `:157-162`).

## 1. 결론 / Executive conclusion

**한국어:** `boot-29b082c83c6e728a762b`는 main incumbent `boot-b1f6f15f5a2c64757bac`보다 Wave 1 실행 이벤트 구현이 들어간 후보이지만, **현재 작업트리를 해시 정합으로 대표하지 않습니다**. 검증 중 활성 lease `agy-codex-chat-w2`가 15개 중 11개 경로와 겹쳤고(`__patch_drop__/source-edit-locks/agy-codex-chat-w2-47cbf9b0.lock/lease.json:1`, 만료 `2026-12-06T02:27:55.8594358+00:00`), 11개 파일이 첫 스냅샷 이후 변경됐습니다. 따라서 승격 전 lease 종료/해제, 연속 해시 안정화, 새 `prepare-only` 빌드가 필요합니다.

**English:** `boot-29b082c83c6e728a762b` proves the Wave 1 delta relative to the older main artifact, but it is **not hash-faithful to the current working tree**. Do not promote it as-is: clear/quiesce the overlapping writer, re-pin hashes, rebuild, and use pinned `promote-prepared` evidence.

## 2. Compared runtime artifacts

| role | point-in-time runtime JSON | release / jar SHA-256 | provenance |
|---|---|---|---|
| dev candidate `18190` | snapshot `290947717a2c`, ready `True`, verified `2026-12-06T01:01:13.503312+00:00` (`run/g2-runtime/dev.json:15-20`; copy `findings.json:45-56`) | `boot-29b082c83c6e728a762b` / `29b082c83c6e728a762bfc84a3f0078a78e1137f50075de9d3d203e444ba6dc9`; jar file bytes match (`findings.json:91-118`) | commit `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`, build `d325a1e2-dirty-20261206-090034` (`findings.json:95-110`; `build/agy-codex-verify/generated/awx-buildinfo/git.properties:1-7`) |
| main incumbent `18180` | snapshot `e384dd174464`, ready `True`, verified `2026-12-06T00:57:17.555458+00:00` (`run/g2-runtime/main.json:15-20`; copy `findings.json:75-86`) | `boot-b1f6f15f5a2c64757bac` / `b1f6f15f5a2c64757bac23cea2946d2f2e4cb9c70952c96c589bd99367ab17e2`; jar file bytes match (`findings.json:122-149`) | commit `10c49d72fd2f97d4b49db69bac68a1a276ace27d`, build `10c49d72-dirty-20261205-144350` (`findings.json:126-141`) |

`dev.json`/`main.json` are live mutable runtime files. `/chat` HTML hash is rendered/volatile, not artifact identity; use `/js/chat.js` or `public:/js/chat.js` proof (`run/g2-runtime/manage.py:874-938`, `:961-966`; caveat `findings.json:159`).

## 3. Method and aggregate result

- File scope came from Wave 1 `FINAL_CAMPAIGN_REPORT.md:59-78`; no product file was edited.
- Working-tree hash = SHA-256 of exact file bytes. Resources compare byte-for-byte with decompressed `BOOT-INF/classes` entries.
- Java source hashes cannot byte-compare to `.class` hashes; the comparison uses deterministic class-set digests, marker/class-entry presence, class-output mtime ordering, and archived build-output equality. Final promotion must use fresh build/source fingerprint and `archive_source_proof` (`scripts/chat_patch_verify_cycle.py:119-145`, `:492-511`).
- Counts: resource exact dev match **1/4**; resource main mismatch **4/4**; archived Java artifact-set delta **8/9**; archived no-delta **1/9**; tests absent from jars **2/2**; Java source drifted after dev build **6**; resource drifted after dev build **3**; files changed during verification **11/15** (`findings.json:164-171`).

## 4. Per-file hash/artifact snapshot

Full 64-hex hashes and per-entry evidence are in the JSON; prefixes below are only for readability.

| # | file | current SHA-256 prefix | archived artifact comparison | classification / evidence |
|---|---|---|---|---|
| 1 | `main/java/com/example/lms/dto/ChatStreamEvent.java` | `a35d8c032add` | class-set dev `409a8501fab8` / main `dd9ef9a33b62` | `DEV_HAS_WAVE1_COMPILED_MARKERS__MAIN_LACKS_THEM` (`findings.json:179`) |
| 2 | `main/java/com/example/lms/service/chat/ChatRunExecutionContext.java` | `5ee1ee2cfda4` | class-set dev `177a6fae558a` / main `35b039efb46f` | `DEV_HAS_WAVE1_COMPILED_MARKERS__MAIN_LACKS_THEM` (`findings.json:453`) |
| 3 | `main/java/com/example/lms/service/chat/ChatRunRegistry.java` | `52a3cc93a618` | class-set dev `4df0941cb33c` / main `2a5511d4d45e` | `CURRENT_SOURCE_DRIFTED_AFTER_DEV_BUILD__DEV_MAIN_ARTIFACT_DELTA_PRESENT` (`findings.json:632`) |
| 4 | `main/java/com/example/lms/dto/AnswerExecutionTrace.java` | `3fd427874f86` | class-set dev `a0101f592307` / main `1965afaa6cf2` | `CURRENT_SOURCE_DRIFTED_AFTER_DEV_BUILD__DEV_MAIN_ARTIFACT_DELTA_PRESENT` (`findings.json:884`) |
| 5 | `main/java/com/example/lms/api/ChatApiController.java` | `8b4067d87725` | class-set dev `e0fc61fb60a1` / main `7ed60b4d638c` | `CURRENT_SOURCE_DRIFTED_AFTER_DEV_BUILD__DEV_MAIN_ARTIFACT_DELTA_PRESENT` (`findings.json:1067`) |
| 6 | `main/java/com/example/lms/service/ChatWorkflow.java` | `f467ced7a573` | class-set dev `cc41adbb6a49` / main `235613dc7283` | `CURRENT_SOURCE_DRIFTED_AFTER_DEV_BUILD__DEV_MAIN_ARTIFACT_DELTA_PRESENT` (`findings.json:1282`) |
| 7 | `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java` | `c0a9b59f69c9` | class-set dev `3d0ca6327c31` / main `3d0ca6327c31` | `CURRENT_SOURCE_DRIFTED_AFTER_DEV_BUILD__NO_DEV_MAIN_ARTIFACT_DELTA` (`findings.json:1609`) |
| 8 | `main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java` | `f5c8e446a892` | class-set dev `fd120ec1f510` / main `4823de55d7a8` | `DEV_HAS_WAVE1_COMPILED_MARKERS__MAIN_LACKS_THEM` (`findings.json:1800`) |
| 9 | `main/java/com/example/lms/agent/roster/MultiAgentRunService.java` | `4c71c6fdaf51` | class-set dev `94e87fe81be0` / main `cb4372d9fa3b` | `CURRENT_SOURCE_DRIFTED_AFTER_DEV_BUILD__DEV_MAIN_ARTIFACT_DELTA_PRESENT` (`findings.json:1988`) |
| 10 | `src/test/java/com/example/lms/api/CodexExecutionEngineIntegrationTest.java` | `3fb7c146cdf3` | not packaged in either bootJar | `TEST_NOT_PACKAGED_IN_BOOTJAR` (`findings.json:2197`) |
| 11 | `main/resources/static/js/chat.js` | `1674a886cf34` | exact dev=`false` / main=`false` | `CURRENT_RESOURCE_DRIFTED_AFTER_DEV_BUILD` (`findings.json:2259`) |
| 12 | `main/resources/static/js/chat-progress-view.js` | `4c34227311be` | exact dev=`false` / main=`false` | `CURRENT_RESOURCE_DRIFTED_AFTER_DEV_BUILD` (`findings.json:2342`) |
| 13 | `main/resources/static/css/chat-orchestration.css` | `ab698fc5bed8` | exact dev=`false` / main=`false` | `CURRENT_RESOURCE_DRIFTED_AFTER_DEV_BUILD` (`findings.json:2432`) |
| 14 | `main/resources/templates/index.html` | `50947e2c2735` | exact dev=`true` / main=`false` | `DEV_EXACT_BYTE_MATCH_CURRENT__MAIN_STALE` (`findings.json:2501`) |
| 15 | `src/test/js/chat-codex-execution-ui.test.cjs` | `88ed6f45e93c` | not packaged in either bootJar | `TEST_NOT_PACKAGED_IN_BOOTJAR` (`findings.json:2570`) |

## 5. Technical interpretation

1. **Main lacks the Wave 1 execution-event runtime.** `ChatStreamEvent$ExecutionEventSignal.class` exists only in the dev archive (`main/java/com/example/lms/dto/ChatStreamEvent.java:351-364`; first machine entry `findings.json:179`). Dev-only compiled markers also cover cursor recovery (`ChatRunRegistry.java:857-876`, `:1031-1159`), tool/file receipts (`AgentToolInvoker.java:160-234`, `:484-507`), validation/planning (`ChatWorkflow.java:11959-12024`), and multi-agent isolation (`MultiAgentRunService.java:119-167`).
2. **But the current tree has moved beyond the dev archive.** Six Java sources and three resources are newer/different than the archived build evidence (`findings.json:2728`). Even a semantic no-op would still require rebuild/reproof under hash pinning.
3. **`ChatRelationEvidenceStep` has no archived dev/main jar delta.** Its class-set digests are identical; do not require a ChatRelation-only archived delta. Its current source nevertheless drifted, so rebuild evidence is still required (`findings.json:1609`, `:1668`; GraphRAG emission evidence is in `ChatWorkflow.java:3492-3514`).
4. **Tests are not jar content.** Both test files are absent from both bootJars (`findings.json:2239`, `:2607`); fresh focused test evidence is mandatory.
5. **Marker-name correction.** The real current reason code is `invalid_attach_cursor` (`ChatApiController.java:3047`; resolver `:5088`), not `invalid_stream_cursor` as summarized in Wave 1 (`FINAL_CAMPAIGN_REPORT.md:66`).
6. **Metadata authority.** `META-INF/build-info.properties` and `BOOT-INF/classes/git.properties` differ in both jars; promotion uses `git.properties` via `archive_source_proof` (`scripts/chat_patch_verify_cycle.py:492-511`), so treat it as authoritative.

## 6. Exact delta checks required for Wave 2 main 18180 promotion

1. **PIN-15-SOURCE-HASHES** — Immediately before build/promotion, recompute SHA-256 for all 15 Wave 1 paths and require equality with the latest approved stability snapshot; any mismatch invalidates reuse of boot-29b082c83c6e728a762b evidence and requires rebuild/reverification. (`findings.json:2629`)
2. **RESOLVE-ACTIVE-WORKTREE-DRIFT** — Because a target-scoped active source-edit lease overlaps 11/15 paths and files changed during verification, before any promotion require lease release/expiry, writer quiescence, and two consecutive identical SHA-256 snapshots for all 15 paths; then rebuild. If any source mtime is newer than the compile output or any hash differs from the pinned snapshot, discard reuse of the prior candidate evidence. (`findings.json:2636`)
3. **PIN-HEAD-AND-ARCHIVE-PROVENANCE** — Require HEAD d325a1e2d00e7c45226ed7c455a543ad4feda6a7 and candidate BOOT-INF/classes/git.properties git.commit.id/awx.build.id to match the archived candidate; archive_source_proof must return the jar digest and provenance. Treat META-INF/build-info.properties as non-authoritative because it differs from git.properties in both archives. (`findings.json:2644`)
4. **PIN-JAR-MANIFEST-IDENTITY** — Require sha256(app.jar)=run/g2-runtime/dev.json jarSha256=manifest jarSha256=release directory boot-<sha20>; if any source hash changes, use the new digest instead of boot-29b082c83c6e728a762b. (`findings.json:2652`)
5. **VERIFY-COMPILED-WAVE1-DELTAS** — For the eight Java artifact groups that differ in the archived dev/main comparison, verify the rebuilt candidate contains the dev-side Wave 1 markers recorded in files[].artifactDelta.markerPresence; require ChatStreamEvent$ExecutionEventSignal.class to exist in candidate and be absent from incumbent. Do not require a ChatRelationEvidenceStep archived-jar delta, but do require rebuild evidence because its current source drifted after the dev build. (`findings.json:2661`)
6. **VERIFY-RESOURCE-EXACT-BYTES** — Require exact byte equality between the stabilized current working tree and the rebuilt candidate BOOT-INF/classes entries for static/js/chat.js, static/js/chat-progress-view.js, static/css/chat-orchestration.css, templates/index.html. At this verification snapshot only templates/index.html still matches dev exactly; the other three resources drifted after the dev build, so their current bytes require a fresh package. (`findings.json:2669`)
7. **VERIFY-TEST-EVIDENCE-FRESHNESS** — Because the Java/JS test files are not packaged in either bootJar, do not infer test passage from jar contents; require fresh focused test evidence. Wave 1 claims 18/18 JUnit, 69/69 Node, and 8/8 Chromium; the promotion script additionally enforces its three GATE_TESTS selectors. (`findings.json:2676`)
8. **CHECK-INCUMBENT-AND-WRITER-GATE** — At execution time re-read main runtime state and pin the then-current incumbent SHA-256; do not reuse the point-in-time b1f6... value if main.json changed. Re-run the active-writer/source-lease gate and require the overlapping agy-codex-chat-w2 lease to be released/expired or otherwise cleared by the approved flow. (`findings.json:2684`)
9. **USE-PREPARE-THEN-PINNED-PROMOTE** — Run python -B scripts/chat_patch_verify_cycle.py --target main --prepare-only --cycle-id <cycle>; then promote only the PASS receipt with python -B scripts/chat_patch_verify_cycle.py --target main --promote-prepared <cycle> --expected-jar-sha256 <64hex> --expected-incumbent-sha256 <64hex> --expected-manifest-sha256 <64hex>. The receipt must be mode=prepare-only, verdict=PASS, rollout=null, tests>0, and contain the GATE_TESTS selectors. (`findings.json:2693`)
10. **VERIFY-POST-PROMOTION-RUNTIME-DELTA** — After promotion require main.json releaseId/jarSha256 to equal the candidate and aggregateHealth status UP. For asset proof, require /js/chat.js (or public:/js/chat.js for the public main path) to equal the candidate BOOT-INF/classes/static/js/chat.js SHA-256; treat the live /chat HTML hash only as a diagnostic because it is rendered/volatile, while /assets/g2-connect/index.html is the stable control unless independently intended. (`findings.json:2702`)

### Promotion command template

```powershell
python -B scripts/chat_patch_verify_cycle.py --target main --prepare-only --cycle-id <cycle-id>
# Only after receipt PASS and all three pins are known:
python -B scripts/chat_patch_verify_cycle.py --target main --promote-prepared <cycle-id> `
  --expected-jar-sha256 <candidate-64hex> `
  --expected-incumbent-sha256 <incumbent-at-execution-64hex> `
  --expected-manifest-sha256 <manifest-64hex>
```

Argument contract: `scripts/chat_patch_verify_cycle.py:1321-1325`; validation constraints `:1355-1367`; prepared receipt checks `:672-704`; fixed gate tests `:22-24`. Wave 1 test/browser claims are context only (`FINAL_CAMPAIGN_REPORT.md:107-119`), not re-executed here.

## 7. NOT_RUN

- Gradle compile/tests: NOT_RUN — delegated boundary says Gradle 0.
- main 18180 restart/promotion: NOT_RUN — drift verification only.
- Browser/public live verification and external/API calls: NOT_RUN — external calls 0.
- Secret/config credential inspection: NOT_RUN — forbidden and unnecessary.

## 8. English compact summary

At snapshot `2026-12-06T01:15:22.236392Z`, main 18180 still serves older `boot-b1f6f15f5a2c64757bac`. The dev archive carries the Wave 1 runtime deltas missing from main, but the working tree was unstable under an overlapping lease: 11/15 files changed during verification. Only `templates/index.html` remains an exact current-byte match with the dev resource payload; three other resources and six Java sources require rebuild/reproof. The correct path is lease clearance, stable repeated hashes, fresh prepare-only build, pinned promote-prepared validation, and post-promotion `/js/chat.js` artifact proof.
