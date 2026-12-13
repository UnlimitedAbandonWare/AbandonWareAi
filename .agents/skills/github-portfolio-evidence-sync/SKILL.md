---
name: github-portfolio-evidence-sync
description: "Use when a completed AbandonWareAi Codex Desktop task merits syncing verified architecture, search/evidence improvements, bug fixes, or interview evidence to public GitHub portfolio docs without slowing routine development · 포트폴리오 근거 동기화"
---

# GitHub Portfolio Evidence Sync (`github-portfolio-evidence-sync`)

Synchronizes **verified, publicly safe** engineering progress from Codex Desktop sessions into `AbandonWareAi` GitHub portfolio docs, interview prep, and resume evidence — connecting **개발 → 검증 → 공개 가치 평가 → GitHub 문서 갱신 → 기술 학습 → 면접 준비 → 이력서 개선** through existing repo skills/scripts without heavyweight boilerplate, parallel trackers, foreign overwrites, or unapproved publishing.

## 1. Selective Materiality & Role-Relevance Gate

Do **not** promote every bugfix to GitHub, study notes, or resume bullets. Run only after verified completion when at least one technical materiality gate **AND** role/interview value passes:
1. **Core Architecture Change**: Modified request pipeline, SSE/cancellation, runtime topology, or primary adapter boundaries.
2. **New Technical Problem Solved**: Closed a structural defect (e.g., OAuth constructor mismatch, provenance loss, cancellation race).
3. **Meaningful Retrieval / Verification Improvement**: Verified improvement or newly isolated bug/counterexample in RAG, Self-Ask, GraphRAG, fusion/rerank, or evaluation gates.
4. **Incident / Stability Fix with Repro**: Reproducible bug root-caused and regression-tested (Node/Python/Java/Playwright).
5. **Doc-vs-Source Mismatch Discovered**: Public `main` or dev-branch `README.md`, `portfolio/`, or `docs/` contradicts live source, test status, or runnable commands.
6. **Interview & Resume Value Check**: Evidence is reproducible without live-only secrets, strengthens backend/AI-systems engineering credibility, and does not overclaim unverified production metrics.

**Fast Skip Rule**: Formatting, harness/rules tweaks (`scripts/agy_*`, `docs/agents-rules/*`), speculative prototypes without isolated verification, or work duplicating `owned-source/` → emit `PORTFOLIO_SYNC: SKIP (<reason>)` and stop.

## 2. Guardrails (Never Violate)

- **Never fabricate or extrapolate**: Never convert mock/synthetic PASS results into live production/real-LLM/real-Neo4j claims. Never mark deleted or skipped tests as fixed. Keep separate suites and denominators distinct (`node --test`, `python -m unittest`, isolated `:test`, `:compileJava`).
- **Preserve existing SSOT files & foreign work**: Reuse `README.md`, `portfolio/README.md`, `portfolio/RECOVERY.md`, `docs/architecture/feature-status.md`, `docs/development/README.md`, `docs/portfolio/EVIDENCE_INDEX.ko.md`, and `docs/portfolio/SOURCE_ISSUES.ko.md`. Check `scripts/agent_scope_lease.py who` and `scripts/work_journal.py list --active` before touching repo docs; if foreign journals overlap, output candidate patches under `var/` or the campaign directory instead of overwriting.
- **No unapproved git publish / deploy**: Never run `git push`, `merge main`, `commit -a`, `add -A`, or prod restarts to publish docs. Hand off reviewed candidate patches into the approval flow in `docs/kb/github-publication-schedule.md`.
- **Zero secret or internal-ops leakage**: Never include `.env*`, `.secrets/*`, `auth.json`, API/OAuth tokens, raw Codex/Devin rollout JSONL, local user filesystem paths (`C:/Users/...`), internal quota/subscription metadata, raw user prompts/conversations, or unverified third-party code.

## 3. Seven-Stage End-to-End Composition (No Parallel Harness)

Compose existing skills and scripts rather than adding a new tracker:
- **Stages 1–2 (개발 · 검증)**: Delegate implementation & focused checks to normal workflow (`demo1-work-ledger` journal/lease, `rag-evidence-tracer` for `/chat` trace checks). At task start, selectively load prior decisions/metrics via `python -B scripts/dev_knowledge_catalog.py query --ask "<topic>" --json` (and record verified new findings back via `dev_knowledge_catalog.py record` + `--decision`/`--report-ref`/`--metric-delta` trailers with `git_auto_commit_orchestrator.py --require-materiality`). Read existing `agent_scope_lease.py who` and `work_journal.py list --active` first.
- **Stage 3 (공개 가치 평가)**:
  1. **Scope & Branch Check (Read-Only, `demo1-git-readonly-safe`)**:
   ```powershell
   python -B scripts/codex_git_inspect.py head-rev
   python -B scripts/codex_git_inspect.py diff-names --untracked
   git --no-optional-locks diff --name-status origin/main...HEAD -- README.md portfolio docs/architecture docs/development docs/portfolio
   ```
   Verify live GitHub refs for `main` and the development branch with a read-only GitHub lookup or `git ls-remote`. Compare their tree and selected blobs to local `HEAD`, staging and working bytes independently. If a public tree cannot be read, keep its status unknown. Base public entrypoint patches on the tree that owns those files.

2. **Classify Delta into the 8 Portfolio States**:
   Deduplicate by the public path and evidence claim before drafting docs (details in [sync-contract.md](references/sync-contract.md)):
   `구현·검증·공개 완료` (reuse) · `구현·검증 완료, 미공개` (prepare candidate) · `구현 완료, 검증 미완료` (run focused verify or mark unverified) · `실험 또는 부분 구현` (label conditional/off defaults explicitly) · `중복 또는 폐기된 구현` (exclude) · `개인정보·비밀·내부 운영 자료` (strictly exclude) · `다른 에이전트 진행 중` (respect ownership) · `접근 불가` (mark unknown).

3. **Apply Self-Ask 4-Node Suitability Check**:
   For each candidate feature or claim, record:
   - **Positive**: Engineering capability demonstrated.
   - **Negative**: Over-engineering, default-off flags, duplicate naming, or sparse live proof risks.
   - **Counterexample**: Actual failing test, edge case, or property gate in source.
   - **Neutral Verdict**: `공개 권장` | `설명 보완 후 공개` | `추가 검증 후 공개` | `내부 자료로만 유지` | `중복 또는 가치 부족으로 제외`.

4. **Collect Source & Test Provenance**:
   - Bind explanations to **fixed commit SHAs** (`https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/<sha>/<path>#L<start>-L<end>`), verification commands, exit codes, and `mock/synthetic` vs `live` scope.
   - Read exact property names (`retrieval.kg.neo4j.enabled=false`, `selfask.enabled=false`, `nova.orch.extremez.enabled` / `ExtremeZProps.enabled=false`, `ChatFallbackPolicy.sameRouteRetries()=0` overriding `api-routing.yaml:31`), bean conditions, and call-site precedence (`PlannerNexus` inert helper vs `SmartQueryPlanner`). Record live execution only with request-bound evidence.
   - Capture one reusable entry per material result: problem, choice reason, condition/I/O, difference vs baseline, check command/outcome, limitations & alternative (or one `docs/architecture/decisions/` note via `TEMPLATE.md` when an architectural decision changed).
   - **Stages 4–7 (GitHub 문서 갱신 · 학습 · 면접 · 이력서 연계)**:
     - **Min Update & Validation (`demo1-git-secret-guard`)**: Update only the affected tier (`README.md`, `portfolio/`, `docs/architecture/`, `docs/portfolio/SOURCE_ISSUES.ko.md`), validate patched isolated checkouts, and queue approval via `docs/kb/github-publication-schedule.md`.
   - Update only the affected reader path (30s `README.md`, 3-5m `portfolio/README.md`, 10-30m `docs/architecture/` + `docs/development/README.md` + `docs/portfolio/SOURCE_ISSUES.ko.md`).
   - Check the selected patch against the intended public base in an isolated copy. Verify added links, exact path scope and secret matches without printing matching material. Use the commit-based checks below when an approved local candidate commit is available.
     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File scripts\git_secret_guard.ps1 -Mode manual
     python -B scripts/git_publish_review.py --root . --candidate <candidate-oid> --base <remote-oid> --remote origin --json
     python -B scripts/doc_tier_check.py
     ```
   - Never rely on `Build Error Miner` CI passing as proof that Java compiles (`build-error-miner.yml` only runs Git guard tests and scans uploaded logs).

6. **Emit Study, Interview & Resume Delta (`GPT Pro` / `UnlimitedAbandon DOT`)**:
   - Package sanitized diff + fixed-SHA anchors + exact falsifier into a compact JSON/Markdown delta following the campaign linkage format (`GPT-PRO-AND-DOT-STUDY-LINKAGE.md`) — never raw rollout logs or secrets.
   - Generate/refresh only what changed: (a) 30s/3m/counterexample explanation hook for **understanding**, (b) one concrete rebuttal/tradeoff Q&A for **interview defense**, and (c) evidence-bounded **resume bullet candidates** strictly proportional to verified contribution and job-role relevance (leaving unverified claims marked HOLD).
