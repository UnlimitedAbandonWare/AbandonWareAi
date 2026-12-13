# D06 · origin/main vs local HEAD vs shared-context artifact delta

관측 시점: 2026-12-13 08:49–08:52 KST. 본 작업은 읽기 전용 Git 비교와 작업트리 관찰만 수행했다. Git 쓰기·커밋·푸시·시크릿 열람 0.

## 1. 결론 요약

1. **공개 `origin/main`은 local HEAD의 커밋된 검증 문서를 빠뜨리지 않았다.** 검증 아티팩트 루트(`docs/ops`, `docs/portfolio`, `docs/kb`, `docs/architecture`, `docs/adr`, `docs/reports`, `.ai-context`)에 대해 `git diff --name-status origin/main HEAD -- ...`는 `exit=0, lines=0`이다. 즉 HEAD와 public main의 해당 트리 내용은 동일하다.
2. **전체 커밋 트리에서는 차이가 4경로뿐이다.** `origin/main -> HEAD` diff 기준 `M .github/workflows/build-error-miner.yml`, `M README.md`, `D portfolio/README.md`, `D portfolio/RECOVERY.md`이다. `A`가 없으므로 HEAD에만 있는 커밋 파일은 없다. 반대로 public main에는 `portfolio/README.md`와 `portfolio/RECOVERY.md`가 있고 HEAD에는 없다. public README가 더 상세한 포트폴리오 문서를 가리키므로, 복원 시 public-only 자산을 덮어쓰지 않아야 한다.
3. **`codex/git-shared-context-20261130`은 2026-11-30의 오래된 검증 브랜치다.** shared -> HEAD diff에서 HEAD의 `docs/ops` 362건, `docs/kb` 154건, `docs/portfolio` 1건, `docs/adr` 1건이 전부 shared에 없다. `docs/reports`도 HEAD 기준 77건이 shared에 없다. 이 브랜치를 최신 지식 스냅샷처럼 사용하면 안 된다.
4. **가장 큰 공백은 세 커밋 어디에도 없는 미추적 검증 산출물이다.** 카탈로그 provenance의 25개 고유 report ref 중 7개가 HEAD/public/shared에 모두 없고 작업트리에만 있다. 이 7개는 51개 report link 중 24개 link, 22개 distinct catalog entry를 지지한다. 대표적으로 `EVIDENCE_INDEX.ko.md`, `AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md`, `QUANT_METRICS_LEDGER.ko.md`, SOL-01..04 보고서다.
5. **shared-context 생성기 범위도 아직 부족하다.** 커밋된 HEAD/public 기준 `git_shared_context.py`는 scope v3이며 `docs/kb/`, `docs/adr/`, `docs/architecture/`, `docs/portfolio/`를 포함하지 않는다. 현재 작업트리에는 이를 v4로 고치는 미커밋 패치가 있지만, 그 패치조차 `docs/ops/`, `docs/reports/`, `.agents/rules/`, `docs/security/`는 포함하지 않는다.
6. **원시 측정 JSON은 의도적으로 Git 밖이다.** `.gitignore:301-305`가 `/var/`와 `/data/agent-handoff/`를 무시하므로 `var/hist-know-restore-20261213/*`의 원시 corpus/telemetry는 어떤 Git 스냅샷에도 들어갈 수 없다. 공개 가능한 값은 distilled ledger/report로 승격해야 한다.

## 2. 비교 기준과 방법

| ref | commit | tree | 관측 |
|---|---|---|---|
| local HEAD | `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` | `63cb02236c7e2b50ecfdf638c8bb09a79a71e9ee` | 작업 기준 |
| `origin/main` | `1dc7f554accc275affe8a57f676e832f5fb0a7eb` | `c9d765743b3c25c10363a40a4f87a055182add65` | public main |
| `codex/git-shared-context-20261130` | `de57f551540ef4f64d7482b590b304096c8697fb` | `e8c40702de0d45c72ff9187eb5e6f11a70733ade` | 2026-11-30 shared-context validation |

- 관계: HEAD는 `origin/main` 기준 ahead 456 / behind 349, shared 기준 ahead 456 / behind 3이다. merge-base는 두 비교 모두 `43848544624907800827477d9ec9875b8b2fc217`이다.
- 로컬 refs에 `ai-context` ref는 0건이다(`git show-ref` 분석, exit 0). 따라서 생성된 shared snapshot 자체가 아니라 validation 브랜치와 generator coverage를 대조했다.
- 커밋된 아티팩트 동등성은 blob OID와 `git diff`로 비교했다. 미추적 파일은 `git ls-files --others --exclude-standard`와 SHA-256으로만 관찰했다.

## 3. 커밋 트리 비교 결과

### 3.1 public main vs local HEAD

아티팩트 루트에는 차이가 없다. 아래 커밋된 검증 자산은 HEAD와 public main에서 blob이 같고 shared에만 없다.

| artifact | HEAD / origin blob | 검증 내용 |
|---|---|---|
| `docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md` | `40f95a98b4` | 독립 검수 PASS, JUnit 93 / pytest 104, Combined 12/12 (`FINAL_REPORT.md:8,35-41`) |
| `docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md` | `c465c4c400` | 127 passed + 1 skipped, verifier 114 tests, dry-run secretTotal 0 (`FINAL_REPORT.md:79-87`) |
| `docs/kb/ORCHESTRA_STORAGE_DECISION.md` | `7477b59661` | SQLite vs JSON p95와 board 32-lease 개선 수치 (`ORCHESTRA_STORAGE_DECISION.md:21-32,40-46`) |
| `docs/ops/randomness-refinement-20261205/01-historical-randomness-causality.md` | `8e24c12118` | 만료 제한 잔존 인시던트 |
| `docs/ops/randomness-refinement-20261205/04-seven-tier-disposition-matrix.md` | `7ca333022f` | 계층 disposition matrix |
| `docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md` | `466c338bdd` | 규칙 supersede SSOT |
| `docs/kb/api/API_ROUTING.md` | `13c85cff2e` | 검색/API 라우팅 정책 |

### 3.2 shared validation branch vs local HEAD

`git diff --name-status codex/git-shared-context-20261130 HEAD -- <root>`의 상태 집계(exit 0):

| root | HEAD에 있고 shared에 없음(`A`) | 내용 다름(`M`) | shared에만 있음(`D`) | 해석 |
|---|---:|---:|---:|---|
| `docs/ops` | 362 | 0 | 0 | 모든 ops 지식/검증 보고서가 shared에 없음 |
| `docs/kb` | 154 | 0 | 0 | 모든 KB가 shared에 없음 |
| `docs/portfolio` | 1 | 0 | 0 | 커밋된 portfolio 1건이 shared에 없음; 미추적 portfolio는 별도 |
| `docs/architecture` | 3 | 3 | 0 | 절반은 부재, 절반은 stale |
| `docs/adr` | 1 | 0 | 0 | ADR-004 부재 |
| `docs/reports` | 77 | 0 | 221 | HEAD의 77건이 shared에 없음; 221건은 reverse delta라 복원 대상 아님 |
| `.ai-context` | 0 | 2 | 0 | INDEX/OPERATIONS가 stale |

## 4. 카탈로그 provenance 기준 누락 분석

`docs/kb/historical-dev-knowledge-catalog.json`은 `awx.dev-knowledge-catalog.v1`, baseCommit `7491f893`, 38개 entry, 그중 24개가 기존 미로드다(`HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md:3-5`). 로컬 JSON 파싱 결과 reliabilityTier는 `commit-verified` 17, `artifact-verified` 18, `test-verified` 3이고 15개 entry가 quantitativeMetrics를 가진다.

25개 unique report ref, 총 51개 report link의 snapshot 상태:

| 상태 | unique paths | report links | distinct entries | 판정 |
|---|---:|---:|---:|---|
| HEAD+origin에 있고 shared에 없음 | 12 | 14 | 12 | public에는 있으나 shared-context가 오래돼 누락 |
| HEAD+origin+shared에 모두 없고 작업트리에만 있음 | 7 | 24 | 22 | 최우선 복원/게시 후보 |
| 세 ref에 모두 있음 | 4 | 11 | 10 | 이미 공유 가능 |
| 세 ref와 작업트리에 모두 없음 | 1 | 1 | 1 | broken provenance |
| 세 ref에는 있으나 작업트리에 없음 | 1 | 1 | 1 | 작업트리 drift, 복원 시 확인 |

### 4.1 세 ref 모두에 없고 작업트리에만 있는 7개 provenance

1. `docs/ops/historical-knowledge-restoration-20261213/QUANT_METRICS_LEDGER.ko.md`
2. `docs/ops/historical-knowledge-restoration-20261213/sol/sol-01-architecture.md`
3. `docs/ops/historical-knowledge-restoration-20261213/sol/sol-02-github-history.md` — 9개 catalog entry가 참조
4. `docs/ops/historical-knowledge-restoration-20261213/sol/sol-03-session-decisions.md`
5. `docs/ops/historical-knowledge-restoration-20261213/sol/sol-04-quant-metrics.md`
6. `docs/portfolio/EVIDENCE_INDEX.ko.md`
7. `docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md`

이 7개가 없으면 22개 catalog entry의 근거 링크가 끊긴다. 특히 대량 업서트 철회, 콜드 Git 회상 38배 지연, 저널-커밋 링크 0.68%, portfolio 실행 수치의 원본 근거가 사라진다.

### 4.2 broken / drift provenance

- `docs/benchmarks/desktop-ollama-model-benchmark-oracle.json`은 HEAD/public/shared와 현재 작업트리에 모두 없다. `HK-202608-DESKTOP-LOCAL-MODEL-BENCH`의 수치 원본이 현재 확인 불가이므로 `NEEDS_VERIFICATION`을 유지해야 한다.
- `docs/security/VIBE_OPEN.md`는 세 ref에 있지만 현재 작업트리에 없다. 카탈로그 인용 전 작업트리 drift인지 의도된 삭제인지 확인이 필요하다.

## 5. 미추적 고가치 산출물 인벤토리

아래 파일은 HEAD, `origin/main`, shared에 모두 없다. SHA-256은 이번 관측의 작업트리 postimage prefix다.

| artifact | SHA-256 prefix / bytes | evidence 또는 역할 |
|---|---|---|
| `docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md` | `3DF63B30226A51F9` / 7,560 | 카탈로그 38건·미로드 24건·선택 조회 계약 요약 (`:3-5`) |
| `docs/kb/historical-dev-knowledge-catalog.json` | `3B84BF8573ADCCF3` / 82,275 | 38 entries, 15개 metrics-bearing entries |
| `scripts/dev_knowledge_catalog.py` | `8231054E5459C288` / 37,304 | 선택 조회 CLI. `query --ask "bulk upsert retrieval dilution" --json`은 exit 0, `HK-202612-KB-60-BULK-UPSERT-RETRACTION`과 Jaccard/P95 메트릭 반환 |
| `scripts/test_dev_knowledge_catalog.py` | `C19289E29216B700` / 11,957 | 카탈로그 회귀 테스트 후보 |
| `docs/ops/historical-knowledge-restoration-20261213/QUANT_METRICS_LEDGER.ko.md` | `D0D1CA29D338B16E` / 13,684 | 카탈로그 콜드 17.85ms·웜 1.45ms, Git subprocess 0 (`:37`); telemetry/저널 메트릭 (`:48-53`) |
| `docs/portfolio/EVIDENCE_INDEX.ko.md` | `7F7D508BFAFF33EC` / 24,395 | 공개 Java RED/대조 GREEN, Node 27/27, BFF 22/22, G2 7/7, cost 4/4 (`:34-41`) |
| `docs/portfolio/GITHUB_GAP_ANALYSIS.ko.md` | `5C47AD2ECA4E2AE3` / 7,012 | public/local tree 및 네 경로 차이 분석 (`:7-20`) |
| `docs/portfolio/GITHUB_CONTEXT.ko.md` | `BEE0E8FCBABB83DC` / 5,607 | portfolio 기술 분석 목차 |
| `docs/portfolio/GITHUB_ROADMAP.ko.md` | `0EB64BF6A4F10495` / 4,063 | 공개 순서 |
| `docs/portfolio/INTERVIEW_POINTS.ko.md` | `3616EF8D3F70834D` / 6,304 | 인터뷰 증거 요약 |
| `docs/portfolio/SOURCE_ISSUES.ko.md` | `1CDE00DA9B484004` / 11,581 | 공개 소스 issue 정리 |
| `docs/portfolio/TECHNICAL_ASSETS.ko.md` | `76448A440152D86A` / 12,248 | 기술 자산 목록 |
| `docs/portfolio/CODEX_HANDOFF.ko.md` | `F7093EFA22210815` / 32,422 | 인계 패킷 |
| `docs/portfolio/citation-demo.ko.md` | `78DAF366F42BDD6E` / 3,588 | 인용 시연 문서 |
| `docs/portfolio/citation-history-walkthrough.gif` | `09FAB8D1BB8D7995` / 245,198 | 인용 복원 시연 GIF |
| `docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md` | `D7CEFC0BB8BE2712` / 28,396 | 60섹션 적재/철회, Recall·Jaccard·P95 표 (`:16-23,122-136`) |
| `docs/kb/rag-kb/README.ko.md` | `310EFD29655EDA9F` / 9,293 | 공개 KB 작성 규격 |
| `docs/kb/rag-kb/TEMPLATE.md` | `8FB1B949F911B86F` / 2,783 | KB 문서 템플릿 |
| `docs/kb/rag-kb/kb-reciprocal-rank-fusion.md` | `1C18332FCBDF7DAC` / 5,890 | RRF 공개 지식 문서 |
| `src/test/java/com/example/lms/api/ChatStreamTerminalLifecycleTest.java` | `E0D40221F3EA9B1D` / 9,001 | 공개/로컬 고정 트리에 없는 종료 lifecycle 테스트 후보 |

관측 시점 전체 미추적 아티팩트 후보는 `docs/ops` 169, `docs/portfolio` 10, `docs/kb` 6, `docs/reports` 1로 총 186건이다(`git ls-files --others --exclude-standard`, exit 0). 이 수치는 bulk inventory이며 모두 validated라는 뜻은 아니다. validated 판단은 위의 개별 evidence가 있는 파일에만 적용한다.

## 6. shared-context snapshot coverage

### 6.1 커밋된 scope v2/v3의 공백

커밋된 HEAD/public의 `scripts/git_shared_context.py` blob은 같고(`a18be7e62783`) `SCOPE_VERSION = 3`이다. validation branch의 blob은 `214453dae381`이고 `SCOPE_VERSION = 2`다. 두 커밋 모두 `PREFIXES`에 `docs/kb/`, `docs/adr/`, `docs/architecture/`, `docs/portfolio/`가 없다. SOL-01도 같은 공백을 지적한다(`sol-01-architecture.md:11`). SOL-01의 권고는 네 접두사 추가다(`sol-01-architecture.md:46`).

### 6.2 현재 작업트리의 미커밋 scope v4 패치

현재 작업트리에는 다른 작업자의 미커밋 패치가 관찰된다. 본 D06은 이 파일을 수정하지 않았다.

- `scripts/git_shared_context.py` SHA-256 prefix `AD3000E8AE55674B`: `SCOPE_VERSION = 4` (`:26`), 네 접두사 추가 (`:40-44`), INDEX에 Historical Knowledge Index/Catalog 링크 추가 (`:445-450`).
- `scripts/test_git_shared_context.py` SHA-256 prefix `32DC48A719593389`: 비밀 경로 제외와 다섯 문서 경로의 snapshot 포함을 검사하는 테스트 추가 (`:422-441`).
- `git diff --stat HEAD -- scripts/git_shared_context.py scripts/test_git_shared_context.py`: 2 files, 29 insertions, 1 deletion, exit 0.

이 패치는 HEAD/public/shared 어느 커밋에도 없으므로 기존 snapshot을 아직 repair하지 않는다. 테스트를 이 run에서 실행하지 않았으므로 패치의 PASS는 주장하지 않는다.

### 6.3 v4 패치 후에도 남는 coverage 공백

카탈로그 provenance 25개 + catalog/index/query implementation 3개, 총 28개 기준:

| generator scope | covered | omitted | omitted 핵심 |
|---|---:|---:|---|
| committed scope v3 | 10/28 | 18/28 | KB catalog/index, architecture, portfolio, ops/reports 증거 대부분 |
| worktree patch scope v4 | 16/28 | 12/28 | `docs/ops/*`, `docs/reports/AUTONOMOUS...`, `.agents/rules/subagent-resilience...`, `docs/security/VIBE_OPEN.md`, missing benchmark oracle |

즉 네 접두사 추가는 필요하지만 충분하지 않다. `docs/ops`와 `docs/reports`에는 내부 운영 증거가 섞여 있으므로 raw prefix 전체를 무조건 public/shared에 넣기보다, 공개 가능한 ledger/report만 선별해 게시하거나 별도 curated index를 만들어야 한다.

## 7. 원시 metrics와 로컬 전용 evidence

- `.gitignore:301-305`는 `/var/`, `/data/agent-handoff/`, `/verification/`를 무시한다. `var/hist-know-restore-20261213/corpus_snapshot.json`, `codex_efficiency_90d.json`, `agy_session_patterns.txt`, `codex_friction_90d.json`, `e2e_recall_bench.json`은 모두 ignored이며 HEAD/public/shared에 없다.
- 이들은 원시 입력이므로 그대로 공개 대상이 아니라, `QUANT_METRICS_LEDGER.ko.md`와 catalog entry에 distilled 값으로 남겨야 한다. 예: Codex 90일 `commands=1,750`, `failed=195`, `sessionTokens=447,596,760`, 추정 낭비 `1,241,390`, 저널 verified 2,046 중 commit link 14(`0.68%`) (`QUANT_METRICS_LEDGER.ko.md:48-53`).
- `EVIDENCE_INDEX.ko.md`는 새로 실행한 검사 결과를 담지만 그 파일 자체가 미추적이다. 공개 portfolio 링크가 이 파일을 가리키기 전에 커밋/게시 여부와 내부 경로 노출 여부를 검토해야 한다.

## 8. 우선 복원 권고

1. **P0 — provenance 단절 해소**: 카탈로그/index/query implementation/test와 7개 absent-all provenance를 하나의 검토 단위로 묶는다. 특히 `sol-02`는 9개 entry가 참조하므로 누락 시 다수 entry가 근거를 잃는다.
2. **P0 — public-only 자산 보호**: `portfolio/README.md`, `portfolio/RECOVERY.md`, public main의 상세 README를 삭제하거나 짧은 HEAD README로 덮어쓰지 않는다. 복원 patch는 additive여야 한다.
3. **P1 — shared-context v4를 커밋 후보로 승격**: 네 접두사와 INDEX 링크를 추가하는 현재 미커밋 패치를 독립 검증한 뒤 게시 여부를 판단한다. 단, 이것만으로 ops/reports 증가는 해결되지 않는다.
4. **P1 — curated ops/reports index 결정**: `docs/ops`와 `docs/reports`를 raw 포함할지, 공개 가능한 final report/ledger만 발췌할지 결정한다. 비밀·내부 인증·개인 경로가 없는지 별도 secret/privacy scan이 필요하다.
5. **P2 — broken provenance 정리**: `desktop-ollama-model-benchmark-oracle.json` 부재와 `VIBE_OPEN.md` 작업트리 drift를 해결하기 전까지 관련 entry는 검증 보류로 유지한다.
6. **금지**: 읽기 전용 비교를 이유로 기존 public README, portfolio, 운영 규칙, 제품 소스를 되돌리거나 삭제하지 않는다. 이 D06 run은 어떤 파일도 복원/커밋하지 않았다.

## 9. 실행한 핵심 명령과 결과

- `python -B scripts/codex_git_inspect.py head-rev` -> exit 0, `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`
- `git ... rev-parse --verify origin/main / HEAD / codex/git-shared-context-20261130` -> exit 0, 세 SHA 확인
- `git ... diff --name-status origin/main HEAD -- docs/ops docs/portfolio docs/kb docs/architecture docs/adr docs/reports .ai-context` -> exit 0, 0 lines
- `git ... diff --name-status origin/main HEAD` -> exit 0, 4 paths (`M` 2, `D` 2, `A` 0)
- shared -> HEAD root diff 집계 -> exit 0, §3.2 표
- `git ... show-ref` 분석 -> exit 0, `ai-context` matches 0
- catalog JSON parse -> exit 0, entries 38, previously unloaded 24, quantitativeMetrics-bearing entries 15
- catalog report-ref matrix -> exit 0, 25 unique refs / 51 links, §4 표
- `python -B scripts/dev_knowledge_catalog.py query --ask "bulk upsert retrieval dilution" --json` -> exit 0, bulk-upsert 반례와 메트릭 2건 반환
- untracked inventory -> exit 0, 총 186 (`docs/ops` 169, `docs/portfolio` 10, `docs/kb` 6, `docs/reports` 1)
