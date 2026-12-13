# D12 — 6단계 Git/런타임 검증 경계 명령 지도

## 결론 (3줄)
1. 6단계는 로컬 바이트, staged index, local commit, remote push, live runtime/checkout apply, 사용자 수락의 서로 다른 증거이며 앞 단계 PASS가 뒤 단계를 대신하지 못한다.
2. 이 저장소의 concrete command 축은 `codex_git_inspect` → `conditional_local_git`/`agent_git_vibe_commit` → `git_publish_review`/`git_conditional_push` → `chat_patch_verify_cycle`/`manage.py` → `coop_verify`/`common_verifier`+독립 검토자다.
3. 이번 실행은 분석 전용이라 commit/push/Gradle/서버 재시작/live provider/실제 사용자 수락은 NOT_RUN이며, 읽기 전용 명령 10건 exit 0과 file:line 정적 근거만 확보했다.

## 단계별 명령과 경계

1. **Local edit — 소유 바이트가 바뀌었나**
   - 사전 소유 확인: `python -B scripts/agent_scope_lease.py check --path <repo-rel>` (읽기 동작도 `var/agent-leases/trace.jsonl`에 추적을 남기므로 analysis-only strict-write lane에서는 실행하지 않는다: `scripts/agent_scope_lease.py:28-31`).
   - preimage/postimage: `python -B scripts/codex_git_inspect.py file-hash <repo-rel> --json`; focused diff: `python -B scripts/codex_git_inspect.py diff-stat --base HEAD --path <repo-rel> --json`.
   - checkout freshness가 필요하면 `python -B scripts/task_context.py relay --task <taskId> --path <tracked-repo-rel>`. `capture_checkout`는 HEAD/branch/파일 해시를 묶고 불일치를 `checkout-STALE`로 거절한다: `scripts/task_context.py:218-248`, `:251-258`.

2. **Staged index — 선택한 owned path만 index 후보인가**
   - read-only preflight: `python -B scripts/conditional_local_git.py preflight --repo . --files <owned-path>...` (no git mutation 명시: `scripts/conditional_local_git.py:1007-1012`).
   - strict staged-set scan: `python -B scripts/conditional_local_git.py scan --repo . --path <owned-path>`; scoped shared-index 확인: `python -B scripts/codex_git_inspect.py diff-names --cached --path <owned-path> --json`.
   - preserve-foreign 모드에서는 stage-only 공개 명령이 없고 `agent_git_vibe_commit --dry-run` 계획과 커밋 결과의 `foreignStagingPreserved`/`selectedPathCount`로 분리 증명한다: `scripts/agent_git_vibe_commit.py:381-461`, `scripts/conditional_local_git.py:827-868`.

3. **Local commit — 승인된 selective commit이 만들어졌나**
   - 계획: `python -B scripts/agent_git_vibe_commit.py --repo . --path <owned-path> --message-file <msg> --dry-run`.
   - 실행(별도 커밋 승인 시): `python -B scripts/agent_git_vibe_commit.py --repo . --path <owned-path> --message-file <msg> --task-id <taskId> --agent <role> --acceptance <summary> --pattern <reusable> --failed-approach <pitfall> --follow-up <next>`.
   - 사후 확인: `python -B scripts/codex_git_inspect.py head-rev --json`와 `python -B scripts/codex_git_inspect.py commit-experience --grep <taskId> --limit 10 --json`. 커밋 helper는 push하지 않고 foreign path를 unstage하지 않는다: `scripts/agent_git_vibe_commit.py:20-27`.

4. **Remote push — 원격 반영은 별도 승인·별도 증거인가**
   - push 전 read-only review: `python -B scripts/git_publish_review.py --root . --candidate HEAD --base <remoteOid> --remote origin --allow-target github.com/unlimitedabandonware/abandonwareai --allow-ref refs/heads/<branch> --json` (`never fetches/pushes`: `scripts/git_publish_review.py:2-9`).
   - plan: `python -B scripts/git_conditional_push.py --repo . --json`. apply는 명시 승인(`AWX_PUBLISH_APPROVED=1`)과 승인 branch/config가 있을 때만 `--apply`를 사용한다: `scripts/git_conditional_push.py:510-515`, `:653-664`.
   - apply 후 검증은 script가 remote OID를 다시 읽어 candidate와 비교하고(`remote-postimage-mismatch`), 선택하면 `--verify-remote-api --verify-path <path>`로 commit/tree/blob을 대조한다: `scripts/git_conditional_push.py:616-632`, `:641-650`.

5. **Live runtime / checkout apply — 실행 프로세스가 새 바이트를 serving하나**
   - 경량 계획: `python -B scripts/codex_triage_cli.py spring cycle-dry-run --paths <changed> --port 18190 --json`; 통합 계획: `python -B scripts/chat_patch_verify_cycle.py --target dev --dry-run`.
   - 실제 dev 반영: `python -B scripts/chat_patch_verify_cycle.py --target dev`; main은 `--prepare-only` 후 승인된 cycle만 `--promote-prepared`로 진행한다: `scripts/chat_patch_verify_cycle.py:1297-1326`.
   - 런타임 증거: `python -B run/g2-runtime/manage.py status`, `python -B run/g2-runtime/manage.py verify-browser --role dev`, main은 `python -B run/g2-runtime/manage.py attest-main`. 장기 JVM/MCP는 재기동 전 옛 메모리 코드를 유지하므로 disk/commit과 분리한다: `.agents/skills/adapt-antigravity-development/SKILL.md:41-42`; 통합 cycle는 build→candidate→rollout→health→browser를 한 receipt에 둔다: `scripts/chat_patch_verify_cycle.py:2-8`, `:972-998`, `:1000-1038`.

6. **사용자 수락 — 검증과 승인을 혼동하지 않았나**
   - shared-worktree gate: `python -B scripts/coop_verify.py status --agent <me>`, ticket 생성은 `request`, 실제 검증은 `run-once`; `run-once` exit 0만 그 ticket의 `VERIFIED_PASS`다: `.agents/skills/awx-cooperative-verification/SKILL.md:32-50`, `scripts/coop_verify.py:1525-1555`.
   - 독립 adjudicator: `python -B scripts/common_verifier.py verify --spec <spec.json> --root .`, 재판정은 `adjudicate --result <result.json>`; exit 0이라도 verdict는 `VERIFIED_PENDING_APPROVAL`이며 tool은 approve하지 않는다: `scripts/common_verifier.py:15-24`, `:38-40`.
   - 따라서 최종 사용자 수락은 independent reviewer(예: SOL-5) 또는 사용자의 명시 승인 기록이며, 구현자의 PASS/main merge/live 200과 분리한다. 캠페인 선례는 common verifier와 SOL-E receipt를 나란히 기록했다: `docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:8-10`.

## 검증된 근거와 실측

- `python -B scripts/codex_git_inspect.py --root . head-rev --json` -> exit 0, branch `codex/owned-runtime-browser-restart`, HEAD `877b779f93aa5cf890aa97a87127e5dc834c1c67`.
- `python -B scripts/codex_git_inspect.py --root . file-hash .agents/skills/adapt-antigravity-development/SKILL.md --json` -> exit 0, worktree SHA-256 `9a7ee1c6b21743079dbf457261b533de3d7c26968d62343d9d905604b8ef4206`.
- scoped cached diff probe -> exit 0, `cached=true count=0`; `conditional_local_git.py preflight` -> exit 0, `PREFLIGHT_OK targets=1 foreign_staged=0 lock=free`.
- `--help` 표면 probe: `agent_git_vibe_commit.py`, `git_publish_review.py`, `git_conditional_push.py`, `common_verifier.py`, `task_context.py` 모두 exit 0.
- `python -B scripts/chat_patch_verify_cycle.py --target dev --dry-run` -> exit 0, `dryRun=true target=dev selectors=3 steps=10 helpersMissing=[]`.
- 정적 count: six-stage section bullet 6개(`.agents/skills/adapt-antigravity-development/SKILL.md:38-43`), `codex_git_inspect` 문서화 read-only command 7개(`scripts/codex_git_inspect.py:13-23`), `conditional_local_git` subcommand 6개(`scripts/conditional_local_git.py:1058-1102`), `manage.py` action 14개(`run/g2-runtime/manage.py:1663-1683`), common verifier blocking rule 5개(`scripts/common_verifier.py:6-18`), coop verify terminal exit class 7종(`.agents/skills/awx-cooperative-verification/SKILL.md:46-50`).

## 긍정·제한·반례

- 긍정: 각 단계마다 read-only 또는 dry-run 진입점이 있어, 실제 mutation 전에 계획·스캔·정책 거절을 기록할 수 있다.
- 제한: `chat_patch_verify_cycle --dry-run`은 실행 계획일 뿐 runtime proof가 아니며, `manage.py status` 역시 freshness 대신 alive/release/ready 관측에 가깝다. main freshness는 actuator buildId와 browser heartbeat/JAR 대조가 필요하다.
- 반례 1: local commit helper는 foreign staging을 보존하므로, strict `scan --path`의 exact-match 결과를 preserve-foreign 모드의 유일한 PASS 기준처럼 쓰면 오판한다.
- 반례 2: common verifier의 exit 0은 최종 승인이 아니라 `VERIFIED_PENDING_APPROVAL`이다. 이 값을 user acceptance로 재해석하면 경계가 붕괴한다.
- 반례 3: live `/chat` HTTP 200 또는 PID 변경만으로는 source-built-running 일치를 증명하지 못한다. release/JAR SHA/buildId/browser freshness를 함께 봐야 한다.

## 실행 권고

1. 각 작업 journal에 6개 필드를 분리 기록한다: `editHashes`, `stagedIndex`, `commitSha`, `remoteOid`, `runtimeBuildId/JarSha`, `acceptanceReceipt`.
2. commit 전에는 `--dry-run`과 preflight를 첨부하고, commit 후에는 helper JSON의 `foreignStagingPreserved`/`selectedPathCount`와 `head-rev`를 함께 보존한다.
3. push는 local commit 뒤 자동 연결하지 말고 `git_publish_review CLEAN` + 명시 승인 + postimage remote OID/API 대조를 별도 evidence로 요구한다.
4. runtime은 disk checkout과 분리해 `chat_patch_verify_cycle` receipt 또는 `attest-main`/browser receipt를 요구하고, 못 돌린 표면은 `NOT_RUN`으로 남긴다.
5. 사용자 수락 전에는 상태를 `VERIFIED_PENDING_APPROVAL`/`APPLIED_PENDING_VERIFICATION`으로 유지하고 독립 reviewer 또는 사용자 명시 승인 후에만 ACCEPTED로 바꾼다.

## NOT_RUN

- 실제 `agent_git_vibe_commit` 실행, git add/commit/push, remote network apply: NOT_RUN — 브리프의 no-git-write/remote-write 금지.
- Gradle, `chat_patch_verify_cycle` 실제 rollout, server restart, live `/chat` 또는 paid/provider 호출: NOT_RUN — analysis-only 브리프.
- `coop_verify request/run-once`, `common_verifier verify` 실제 테스트 실행, 독립 SOL-5/user acceptance: NOT_RUN — 이번 산출물은 명령 지도다.
- `.env*`/`.secrets`/`auth.json` 열람: NOT_RUN — 비밀 경계.

상세 JSON: `var/agy-skill-mem-git-20261206/workers/d12-git-stage-commit-push-runtime-split/summary.json`.
