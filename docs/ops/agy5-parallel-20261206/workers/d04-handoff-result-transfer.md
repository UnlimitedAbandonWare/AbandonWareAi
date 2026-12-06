# d04 — inter-agent result transfer 분석

## 결론 (3줄)
한 Antigravity 세션의 결과는 다른 세션에서 재사용될 수 있지만, 현재는 exact run/task/signal ID 또는 exact work identity를 이미 알고 있을 때뿐이다.
scope sha/preimage만으로 완료 결과를 검색해 자동 재사용하는 공용 인덱스는 없다.
강한 reuse는 `agy_continuous_engine` 내부의 HEAD+postimage exact-match와 verified Codex ticket absorption에만 존재한다.

## 입력과 한계
- 분석 전용: 제품/스크립트 소스 수정 없음, Gradle 없음, 서버 재시작 없음, live provider 호출 없음.
- devin-sub 표본은 전체 14,771 run dir 중 최신 1,000개와 ledger만 읽은 bounded scan이다: `var/agy5-parallel-poc/d04-handoff-result-transfer/devin_sub_scan.json:19-25`.
- repo result 표본도 전체 14,287개 중 최신 1,000개다: `var/agy5-parallel-poc/d04-handoff-result-transfer/devin_sub_scan.json:96-104`.
- 비정상/부적절 파일은 관찰하지 않았다.

## 핵심 앵커
- devin-sub `specHash`/`workIdentity`는 goal, allowed paths, acceptance, access 등의 **내용 해시**다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:375-388`.
- `workBinding`은 `contextSha256`과 path별 `scopePreimages`를 묶는다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:391-410`.
- 같은 workIdentity가 ledger에 있으면 기존 run을 찾지만, binding이 다르면 `work_binding_conflict` HOLD다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:2802-2846`.
- 등록 시 ledger에는 spec hash와 identity가 run id로 기록되고 deduped 응답은 기존 `result_dir`을 가리킨다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:2910-2928`.
- 그러나 상태/결과 조회 API는 exact registration ID를 읽는다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:3547-3625`, `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:3659-3695`.

## producer → store → consumer reuse matrix

| 경로 | keying / reuse | 발견 가능성 | 중복 발생 지점 | 근거 |
| --- | --- | --- | --- | --- |
| devin-sub spec → ledger/run/result dir → exact-ID reader | specHash/workIdentity exact match; binding exact match 요구 | exact identity로 등록 중복은 세션 간 발견됨. 완료 결과를 scope로 검색하지는 못함 | goal/acceptance 문구가 조금만 달라도 새 hash. preimage drift는 reuse가 아니라 HOLD | `devin_sub.py:375-410`, `devin_sub.py:2802-2846` |
| devin-sub result → agy_fleet MCP evidence/sol_packet → SOL/agy reviewer | exact run id/direct dir만 입력. batch `resumeHash`는 state rows fingerprint | run id를 아는 세션만 증거 재사용. scope discovery 없음 | 요청마다 packet 재생성; live 파일 drift가 fingerprint/verification을 바꿀 수 있음 | `scripts/agy_fleet_mcp.py:576-635`, `scripts/agy_fleet_mcp.py:699-744` |
| result.json → evidence packet → reviewer | changedFiles 현재 sha/anchor/receipt와 fingerprint 계산 | persistent packet index 없음 | 같은 run도 반복 계산되고, 파일이 바뀌면 packet이 달라짐 | `scripts/devin_sol_evidence_packet.py:80-87`, `scripts/devin_sol_evidence_packet.py:287-319` |
| agent/user → orchestra signal store → 다음 agent | content hash 12hex + parent lineage; exact duplicate만 dedupe | 사용자가 signal line/id를 수동 전달해야 함 | summary/files/parent/notes가 조금만 달라도 새 signal | `scripts/orchestra_signal.py:7-17`, `scripts/orchestra_signal.py:94-108`, `scripts/orchestra_signal.py:403-444` |
| orchestra continuation → freeze/check receipt → receiver | signal pair+sourceCommit+tools+source preimages exact equality | id들과 receipt sha를 알면 강하게 검증 가능 | 새 revision은 재사용이 아니라 새 freeze 필요; discovery 없음 | `scripts/orchestra_resume.py:86-146` |
| shared-vision update → checkpoint/resume packet → 다음 세션 | resumeHash는 task/files/planned/deps/base/completion 해시 | checkpoint는 taskId path 또는 agent latest 조회뿐 | 새 taskId면 같은 scope checkpoint를 찾지 못함 | `scripts/shared_vision_hub.py:1688-1812` |
| commander v1 claim/handoff → commanders JSON → 다른 commander | handoff는 head+postimage exact 검증 | active scope conflict는 막지만 completed scope는 제외 | 완료된 task와 같은 scope 재claim 가능 | `scripts/shared_vision_commanders.py:313-345`, `scripts/shared_vision_commanders.py:426-455` |
| commander v2 signal → protocol.sqlite3 → commander/verifier | `scope_sha256` 저장. active `taskKey` duplicate guard | terminal task는 duplicate 검사에서 skip; scope sha query consumer 없음 | scope sha column이 있어도 완료 결과 검색에 사용되지 않음 | `scripts/orch/commander_state.py:181`, `scripts/orch/commander_state.py:701-714`, `scripts/orch/commander_state.py:825-877` |
| Codex completed edit → central verifyQueue → agy absorb | claim preimage+completion binding+exact postimage | verified ticket exact-match absorption은 가능 | same worker/binding/postimage만 dedupe. 다른 worker의 같은 patch는 별도 ticket 가능 | `scripts/central_exec_coordinator.py:675-722` |
| agy campaign task/checkpoint → continuous engine 다음 tick | baseCommit==HEAD and postimage==live hash일 때 PASS check reuse | 같은 campaign continuity에서는 재사용됨 | comment-only drift나 acceptance 문구 변경도 재검증 유발 | `scripts/agy_continuous_engine.py:733-769` |
| agy subdealer brief → Codex patch → absorbed result | brief는 baseCommit/fileSha256 전달, resolution은 all-path verified exact postimage | 한 direction의 surgical patch absorption은 강함 | verified ticket가 없거나 1byte라도 다르면 completion 아님 | `scripts/agy_continuous_engine.py:1003-1108`, `scripts/agy_continuous_engine.py:1111-1164` |

## 관측값
- ledger는 16,191 entries / 14,134 distinct run ids였고 alias가 있는 run도 있다: `var/agy5-parallel-poc/d04-handoff-result-transfer/devin_sub_scan.json:5-18`.
- 최신 1,000 run 표본에서 exact workIdentity duplicate group은 1개였고 cross-session group은 0개였다. 다만 이것은 bounded sample이며 세션 attribution이 대부분 `unattributed`라 실제 historical duplicate rate가 아니다: `var/agy5-parallel-poc/d04-handoff-result-transfer/devin_sub_scan.json:26-94`.
- 최신 1,000 result 표본에서 `result.json`은 898개 있었고 상태는 DONE 629, PARTIAL 27, NEEDS_CONFIRM 242였다. 그러나 `workIdentity`, `workBinding`, `scopePreimages`, `baseCommit`, `taskKey` key는 하나도 없었다: `var/agy5-parallel-poc/d04-handoff-result-transfer/devin_sub_scan.json:96-112`.
- repo-wide search에서 `scope_sha256|scopeSha256`는 `commander_state.py`의 스키마/insert/update 6곳에만 나타났다: `rg -n "scope_sha256|scopeSha256" scripts --glob "*.py" -> exit 0`.
- `resumeHash` search도 producer/response/test equality 위주였고 reverse lookup consumer는 보이지 않았다: `rg -n "resumeHash" scripts --glob "*.py" -> exit 0`; 생산/반환 위치는 `scripts/shared_vision_hub.py:1737-1751`, `scripts/shared_vision_hub.py:1802`.

## gap list
1. **G1 scope reverse index 부재** — scope sha/preimage로 accepted result를 찾는 read path가 없다. `scope_sha256`은 저장되지만 query되지 않는다.
2. **G2 result artifact metadata 부재** — devin-sub result dir의 `result.json`만으로는 원래 workIdentity/binding을 알 수 없다.
3. **G3 exact natural-language content key** — 의미는 같은데 goal/acceptance/summary 표현이 다르면 새 run/signal이 생긴다.
4. **G4 preimage drift 승계 부재** — 같은 spec이라도 binding mismatch면 기존 PASS를 재검증 승계하지 않고 HOLD가 된다.
5. **G5 terminal scope duplicate** — COMPLETED/RELEASED/terminal task는 active conflict guard에서 빠지므로 같은 scope 재실행이 가능하다.
6. **G6 attribution 부족** — cross-session duplicate incidence는 최근 표본에서도 세션 키가 부족해 확정하지 못했다.

## 권고: patch (기존 mechanism은 keep)
**keep**:
- devin-sub exact workIdentity/workBinding dedupe와 binding mismatch fail-closed.
- orchestra exact-content dedupe, cycle 방지, link rollback: `scripts/orchestra_signal.py:454-526`.
- central coordinator exact postimage verification 및 continuous engine hash-gated reuse.

**patch**:
1. devin-sub completion 시 `workIdentity`, `specHash`, `workBinding.scopePreimages`, `baseCommit`, accepted state, result dir, verification receipt를 canonical append-only result index에 기록한다.
2. `agy_fleet` MCP에 read-only scope lookup을 추가한다. 입력은 normalized paths+preimages(+선택 acceptanceSha/baseCommit)이고 unique accepted result만 반환하며 ambiguous면 HOLD로 실패한다.
3. `commander_state`의 `scope_sha256`/`acceptance_sha256`를 실제 query에 사용해 새 REQUEST 전에 terminal VERIFIED/ACCEPTED task를 먼저 찾는다.
4. shared-vision checkpoint lookup에 resumeHash 또는 scope/preimage reverse lookup을 추가하되 exact match만 재사용하고 drift는 `needs-evidence`로 분류한다.
5. result.json이 계속 worker-facing 간소 schema를 유지해야 한다면 sidecar라도 non-secret bounded identity metadata를 남긴다.

**needs-evidence**:
- 전체 14k run에 대한 duplicate incidence와 unattributed session 비율.
- scope lookup key에 acceptanceSha를 포함할지 여부.
- preimage drift 후 재검증 비용과 false-reuse 위험의 운영 tradeoff.

## 산출물
- machine summary: `var/agy5-parallel-poc/d04-handoff-result-transfer/summary.json`
- bounded scan: `var/agy5-parallel-poc/d04-handoff-result-transfer/devin_sub_scan.json`
- 이 보고서: `docs/ops/agy5-parallel-20261206/workers/d04-handoff-result-transfer.md`
