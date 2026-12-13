# d18 — 기존 회귀 스위트 감사 (`d18-regression-suite-verification`)

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

## 결론 (3줄 이내)

- 6개 스위트는 91개 testdef / 134개 pytest 확장 케이스 / 278개 assert를 가지며, 원격 기준 대비 삭제·약화된 assert는 0건이다.
- 그러나 `test_grokbot_memory_kit` 24건 중 5실패+1오류, `test_skill_harmony_contract` 8건 중 1실패가 현재 RED이고, 둘은 machine verification spec에서 빠져 있다.
- 우선 조치는 assert 삭제가 아니라 비결정 fixture·과도하게 정확한 문자열 assertion을 보수하고 두 스위트를 검증 경로에 복귀시키는 것이다.

## 검증된 근거 (명령 + exit)

| 확인 | 결과 | 근거 |
|---|---|---|
| 6개 pytest 수집 | exit 0, **134 tests collected** | `data/agent-handoff/devin-sub/20261206-211021-devin-18-audit-existing-test-sui-856839/pytest_collect_all_six.log:139` |
| assertion 보존 AST+read-only git 비교 | removedTests=0; 5개 파일 동일, `test_git_experience_recall`만 43→46 assert·13→15 testdef 증가 | `data/agent-handoff/devin-sub/20261206-211021-devin-18-audit-existing-test-sui-856839/assertion_preservation_scan.json` |
| memory kit 실행 | exit 1, Ran 24 / failures=5 / errors=1 | `data/agent-handoff/devin-sub/20261206-211021-devin-18-audit-existing-test-sui-856839/test_grokbot_memory_kit.log:139-141` |
| frontmatter lint 실행 | exit 0, Ran 8 / OK | `data/agent-handoff/devin-sub/20261206-211021-devin-18-audit-existing-test-sui-856839/test_skill_frontmatter_lint.log:7-10` |
| harmony contract 실행 | exit 1, Ran 8 / failures=1 | `data/agent-handoff/devin-sub/20261206-211021-devin-18-audit-existing-test-sui-856839/test_skill_harmony_contract.log:8-18` |
| task context 실행 | exit 0, Ran 23 / OK | `data/agent-handoff/devin-sub/20261206-211021-devin-18-audit-existing-test-sui-856839/test_task_context.log:7-10` |
| git experience 2개 파일 수집 | exit 0, 71 tests collected | `data/agent-handoff/devin-sub/20261206-211021-devin-18-audit-existing-test-sui-856839/pytest_collect_git_experience.log:76` |

## assertion preservation 판정

- 원격 비교 기준 `d9e2de28...` 대비 removed test는 6개 파일 모두 0건이다. `test_grokbot_memory_kit` 62→62, `test_skill_frontmatter_lint` 11→11, `test_skill_harmony_contract` 48→48, `test_task_context` 56→56, `test_agent_git_vibe_commit_experience` 55→55개로 assert 수가 유지됐다.
- `test_git_experience_recall`은 43→46 assert, 13→15 testdef로 증가했고 removed=0이다. 추가된 테스트는 `test_negated_pass_phrases_never_mark_rows_verified`, `test_dedupe_provenance_collapses_same_commit_summaries_and_ranks_verified_first`다.
- brief 로컬 기준 `5480d61e...` 대비로는 6개 파일 모두 lines/testdefs/cases/assertions가 동일하다. 따라서 이번 감사에서 발견한 위험은 assert 삭제가 아니라 **stale/overfit assertion + machine verification exclusion**이다.

## positive / limit / counterexample 요약

### 1. `test_grokbot_memory_kit.py` — 24 def / 62 assert / 현재 RED

- positive: incremental sync은 temp fixture에서 reuse/change/fallback을 검사한다(`scripts/test_grokbot_memory_kit.py:171-243`). JSON compaction과 masking은 각각 `:33-51`, `:67-77`에 있다.
- limit: catalog는 fixture 주입 없이 live pack/UAW 결과를 그대로 사용한다(`scripts/test_grokbot_memory_kit.py:92-109`; production injection point `scripts/grokbot_skill_catalog.py:190-192`, live weighting `:55-64,221-227`). recall도 live JEV index를 요구한다(`scripts/test_grokbot_memory_kit.py:149-165`) though `recall(..., root=...)`가 있다(`scripts/grok_memory_recall.py:156-166`).
- counterexample: 현재 실패는 은퇴 스킬 부재(`test_grokbot_memory_kit.log:66-78`), live catalog drift(`:81-128`), launcher contiguous-string 과민 assertion(`:131-136`)으로 분리됐다. BAT는 실제로 `python -B ...grok_to_agy_memory_bridge.py sync --incremental`을 호출하므로 `:272`의 exact substring assertion은 거짓 양성을 만든다.

### 2. `test_skill_frontmatter_lint.py` — 8 def / 11 assert / 현재 GREEN

- positive: good/colon/missing/name mismatch/empty description/fix Quote가 `scripts/test_skill_frontmatter_lint.py:40-71`에 있다.
- limit: unclosed/non-mapping/non-string description/IO/BOM/CRLF/stdlib fallback은 없다. 해당 production branch는 `scripts/skill_frontmatter_lint.py:25-56,63-98`다. `fix_quote`도 happy path만 있고 no-op·quote escape·newline preservation은 없다(`scripts/skill_frontmatter_lint.py:102-126`).
- counterexample: colon 테스트는 yaml-error/unquoted-colon 둘 다 허용해 parser-mode 정확성을 고정하지 않는다(`scripts/test_skill_frontmatter_lint.py:44-47`).

### 3. `test_skill_harmony_contract.py` — 8 def / 48 assert / 현재 RED 1건

- positive: 실제 validator로 path routing positive/negative를 검사한다(`scripts/test_skill_harmony_contract.py:120-129`). unittest의 `Ran 0 tests` exit 0 함정을 실제로 보여준다(`:147-162`). S8은 temp에서 save 결과를 byte 비교한다(`:195-223`).
- limit: `test_s1_doc_work_allowed_product_work_denied`는 이름과 달리 product-source negative brief를 실행하지 않고 문서 문자열+docs PASS만 본다(`scripts/test_skill_harmony_contract.py:101-107`).
- counterexample: 현재 실패는 semantic 부재가 아니다. 테스트는 `Do not open ordinary work with `git status``라는 긴 문장을 요구하지만(`scripts/test_skill_harmony_contract.py:117`), 현재 `AGENTS.md:73`은 `don't open with `git status``라는 압축형으로 같은 금지를 유지하고 `DEMO1-GIT-LOCAL-FIRST.md`를 가리킨다. 안정 규칙 원문은 `docs/agents-rules/DEMO1-GIT-LOCAL-FIRST.md:5`에 있다.

### 4. `test_task_context.py` — 23 def / 56 assert / 현재 GREEN

- positive: scope 격리, reported-pass demotion, stale pass, interrupted publish, busy lock, corrupt journal, secret redaction이 `scripts/test_task_context.py:73-173`에 있다. command/scope/exit-code/checkpoint negative도 `:209-265,299-341`에 있다.
- limit: relay/show freshness와 handoff metadata는 이 파일이 아니라 companion `scripts/test_task_context_handoff.py:150-181,418-445`가 커버한다. 그러나 machine spec은 `test_task_context.py`만 포함하고 handoff 파일은 포함하지 않는다(`var/agy-skill-mem-git-20261206/eval/common_verifier_spec.json:18-24,29-35`).

### 5. `test_agent_git_vibe_commit_experience.py` — 13 def / 38 확장 / 55 assert / 실행 NOT_RUN

- positive: dry-run 불변성, commit+journal round-trip, 실제 temp-repo journal linkage, JSON 결합, invalid/deferred matrix가 `scripts/test_agent_git_vibe_commit_experience.py:21-154,182-262`에 있다.
- limit: 32KiB experience JSON 경계와 1200자 summary truncation은 없다(`scripts/agent_git_vibe_commit.py:53-55,181-227`). strict/foreign-staged/untrack/stale-lock/noop/deferred와 valid trailer의 상호작용도 없다(`scripts/agent_git_vibe_commit.py:464-548`). 기본 mode 자체는 `scripts/test_agent_git_vibe_commit.py:172-206,243-341,586-729`가 커버하지만 experience 결합은 아니다.
- counterexample: secret은 plan 진입 전 defer되고 index가 byte-identical함을 검사한다(`scripts/test_agent_git_vibe_commit_experience.py:182-191`).

### 6. `test_git_experience_recall.py` — 15 def / 33 확장 / 46 assert / 실행 NOT_RUN

- positive: freshness, UTF-8 budget, compact digest, scoped CLI, redaction, linked freshness, dedupe가 `scripts/test_git_experience_recall.py:36-120,131-176,270-290`에 있다. negated pass counterexamples는 `:236-268`이다.
- limit: limit/max_bytes validation(`scripts/git_experience_recall.py:314-320`), memsync malformed/tail-window/partial-first-line(`:175-206`), Windows separator/ancestor-descendant path overlap(`:209-235`), minimum budget(`:246-276`), distinct-commit dedupe negative(`:279-311`)가 없다.

## actionable findings

1. **P0 — machine verification 복귀**: `test_grokbot_memory_kit.py`와 `test_skill_harmony_contract.py`가 현재 RED인데 `common_verifier_spec.json:18-24,29-35`에서 빠져 있다. assertion을 삭제하지 말고 fixture/semantic anchor를 보수한 뒤 두 파일을 필수 검증 경로에 복귀한다.
2. **P1 — memory-kit hermetic화**: catalog는 `catalog.match(query, catalog=<fixture>)`를, recall은 synthetic `root`를 사용하게 바꾼다. live pack/index 검사는 별도 smoke로 분리한다.
3. **P1 — primer/bridge 신규 계약 명시**: scoped selection, compaction, zero-subprocess commit experience, always-on slimming은 `scripts/test_agy_skill_memory_git_cycle.py:30-292`가 커버하므로, 이 companion을 mandatory로 묶거나 핵심 케이스를 memory kit로 이식한다. atomic write/preserve/diagnostics(`scripts/grok_to_agy_memory_bridge.py:303-323,464-518`)는 추가 codify가 필요하다.
4. **P1 — frontmatter parser mode 고정**: PyYAML 유무 두 mode를 monkeypatch하고 unclosed/non-mapping/BOM/CRLF/no-op/idempotence를 추가한다.
5. **P2 — harmony semantic anchor**: git-status assertion은 `AGENTS.md` 장문 exact match 대신 `docs/agents-rules/DEMO1-GIT-LOCAL-FIRST.md:5` 또는 압축형+확장형을 모두 인정하는 동등 semantic contract로 옮긴다. product-work denied는 실제 negative brief로 검증한다.
6. **P2 — experience/recall 경계값**: JSON 32KiB, summary 1200자, valid-trailer×lock/noop/staging, memsync tail, path normalization, invalid budget/limit, dedupe negative control을 추가한다.
7. **P2 — task-context handoff 포함**: machine acceptance가 relay/handoff freshness를 요구하면 `scripts/test_task_context_handoff.py`를 spec에 포함한다.

## NOT_RUN / 경계

- `test_agent_git_vibe_commit_experience.py`·`test_git_experience_recall.py`의 pytest **실행**은 이번 lane에서 NOT_RUN이다. dispatcher preamble이 git write를 금지하고, 두 파일은 같은 collect 명령으로만 확인했다(`pytest_collect_git_experience.log -> exit 0`).
- full suite, Gradle, 서버 재시작, live `/chat`, browser validation, live paid API: NOT_RUN — analysis/evidence mode.
- 제품 소스·테스트 수정: NOT_RUN — 허용 쓰기 경로 밖.

상세 JSON: `var/agy-skill-mem-git-20261206/workers/d18-regression-suite-verification/summary.json`
