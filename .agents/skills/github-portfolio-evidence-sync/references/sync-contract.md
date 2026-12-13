# GitHub Portfolio Evidence Sync Contract

Reference contract for `.agents/skills/github-portfolio-evidence-sync/SKILL.md`.

## 1. Reader Tiers & Primary Ownership

| Reader Tier | Target Read Time | Canonical Entrypoint | Core Content Ownership |
|---|---|---|---|
| Recruiter | ~30 sec | Root `README.md` | Identity (conditional LLM/RAG chat + evidence provenance; NOT LLM-wiki), core stack, implemented vs experimental boundary, live `/chat` & walkthrough links, 3m/10m pointers |
| Technical Interviewer | 3–5 min | `portfolio/README.md` (main) / `docs/portfolio/citation-demo.ko.md` | System Mermaid architecture, 6 canonical request flows, comparison vs fixed RAG, resilience (`NightmareBreaker`, `TimeBudgetPivotPolicy`, `sameRouteRetries=0`, SSE attach/cancel), verified demo + honest limitations |
| Deep Developer / Senior Interviewer | 10–30 min | `docs/architecture/feature-status.md`, `portfolio/TECHNICAL_ARCHITECTURE.md`, `docs/development/README.md` | Fixed-SHA `file:line` call chains, exact `@ConditionalOnProperty` / default-off flags, WRRF/TWPM/ONNX & GraphRAG constraints, evidence-loss boundaries, reproducible credential-free commands, known failures (`SOURCE_ISSUES.ko.md`) |

## 2. Eight-State Disposition Matrix

| State | Action |
|---|---|
| `구현·검증·공개 완료` | Reuse public link and existing SHA receipt; do not rewrite unnecessarily. |
| `구현·검증 완료, 미공개` | Include in candidate patch/docs after running `git_secret_guard.ps1` and Self-Ask review. |
| `구현 완료, 검증 미완료` | Run the narrowest focused check if within scope; otherwise disclose exact unverified boundary. |
| `실험 또는 부분 구현` | Document opt-in property/profile flags and incomplete acceptance explicitly. |
| `중복 또는 폐기된 구현` | Exclude from new candidate; deduplicate against `owned-source/` and `docs/portfolio/`. |
| `개인정보·비밀·내부 운영 자료` | **Strict exclude**: `.env*`, `.secrets`, `auth.json`, OAuth tokens, raw rollout JSONL, local `C:/Users/...` paths, subscription/quota metrics, `04`/`05` local-preimage patches, raw `GPT-PRO-PACKET`/`FOLLOWUP` bundles. |
| `다른 에이전트 진행 중` | Keep live lease/journal ownership untouched; emit candidate diff in isolated staging directory (`var/` or campaign folder). |
| `접근 불가` | Record honestly as unverified/unknown; never extrapolate. |

## 3. Existing Skills, Templates & Rules Composed

- Lifecycle ledger & preimage/lease guard: `.agents/skills/demo1-work-ledger/SKILL.md` (`work_journal.py`, `agent_scope_lease.py`)
- Live RAG / Graph / citation trace inspection: `.agents/skills/rag-evidence-tracer/SKILL.md`
- Read-only Git & hash checks: `scripts/codex_git_inspect.py` (`.agents/skills/demo1-git-readonly-safe/SKILL.md`)
- Secret & publish readiness: `scripts/git_secret_guard.ps1`, `scripts/git_publish_review.py` (`.agents/skills/demo1-git-secret-guard/SKILL.md`)
- Architecture Decision Record template: `docs/architecture/decisions/TEMPLATE.md`
- Doc hierarchy check & frontmatter lint: `scripts/doc_tier_check.py`, `scripts/skill_frontmatter_lint.py`
- Orchestra redaction contract: `scripts/orchestra_git_memory.py` (`PRIVATE` regex + `experience_secret`, <= 500 chars/bullet)
- Approved publishing pipeline: `docs/kb/github-publication-schedule.md` + `portfolio/RECOVERY.md`
- Continuous 7-stage loop: **개발(`work-ledger`) → 검증(focused tests/`rag-evidence-tracer`) → 공개 가치 평가(Materiality+Role Gate, 8-state, Self-Ask) → GitHub 문서 갱신(isolated patch + secret/publish check) → 기술 학습 · 면접 준비 · 이력서 개선(`GPT Pro`/`DOT` compact delta)**
- Native Codex discovery relies automatically on `.agents/skills/github-portfolio-evidence-sync/SKILL.md`; keep optional routing entries in `DEMO1-ROUTING-TABLE.md` / `.agents/skills-intent-index.yaml` opt-in so foreign concurrent edits to those shared files are never overwritten.
