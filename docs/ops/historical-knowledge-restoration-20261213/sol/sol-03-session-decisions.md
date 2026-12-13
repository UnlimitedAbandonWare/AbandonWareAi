[CODEX GPT-6.2-SOL SUCCESS] Session: C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261213-081559-exec-t9plux1v

--- Output ---
# SOL 6.2 #3 · Development sessions and undocumented decisions

**The December 13 snapshot contains 2,046 `verified` journals, of which 14 carry a recorded commit link.** There are **21 commit-linked journals across all statuses**, including 2 `partial` journals. The difference is a gap in recorded provenance. A missing link alone cannot distinguish a read-only task, an uncommitted change, or a commit that the journal failed to record. [Corpus snapshot](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/corpus_snapshot.json:3247>) · [Snapshot extractor](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/mine_historical_corpus.py:245>)

## 1. Journal reconciliation

| Journal status | Total | With recorded commit link | Without recorded commit link |
|---|---:|---:|---:|
| `verified` | 2,046 | 14 · 0.68% | 2,032 |
| `partial` | 1,978 | 2 · 0.10% | 1,976 |
| All other statuses | 584 | 5 | 579 |
| **All parsed journals** | **4,608** | **21 · 0.46%** | **4,587** |

The extractor reads the journal’s stored `result` and detects a link through `AUTO:committed=<sha>` or an event’s `commits` list. It counts journals with at least one link. A link establishes that the journal names a commit. Git object existence, branch reachability, test acceptance, and deployment each require their own evidence. The two `partial` journals with links are a concrete example of why a commit link cannot stand in for acceptance. [Snapshot extractor](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/mine_historical_corpus.py:245>)

The December 6 report counted **4,449 parsed journals**, including **1,938 `verified`** and **1,951 `partial`**. The later snapshot has 159 more parsed records, 108 more `verified`, and 27 more `partial`. The aggregates do not identify individual status transitions. The snapshot’s separate Git rationale ledger has **597 records, 511 inferred, 86 explicit, and 273 commit-linked**. The 273 belong to that ledger’s own population. [December 6 report](<C:/AbandonWare/demo-1/demo-1/src/docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:14>) · [Rationale ledger snapshot](<C:/AbandonWare/demo-1/demo-1/src/var/hist-know-restore-20261213/corpus_snapshot.json:2860>)

## 2. Catalog-ready records

The JSON below is ready for review and merge into `historical-dev-knowledge-catalog.json`. I used a proposed record shape with repository-relative source anchors. I supplemented the six requested inputs with the repository’s decision records where those inputs supplied only a partial account. The review was read-only, so the payload is provided inline.

```json
[
  {
    "id": "HIST-20261213-AUTONOMY-JOURNAL-PROVENANCE",
    "kind": "measurement",
    "status": "observed_snapshot",
    "observedAtUtc": "2026-12-12T23:12:30.758638+00:00",
    "parsedJournals": 4608,
    "verified": 2046,
    "verifiedWithCommit": 14,
    "verifiedWithoutRecordedCommit": 2032,
    "partial": 1978,
    "partialWithCommit": 2,
    "journalsWithCommitLink": 21,
    "lesson": "Store journal result, commit metadata and acceptance evidence as separate fields. A link detected from an event is a provenance pointer.",
    "sources": [
      "var/hist-know-restore-20261213/corpus_snapshot.json:3247-3268",
      "var/hist-know-restore-20261213/mine_historical_corpus.py:245-278"
    ]
  },
  {
    "id": "HIST-SEARCH-DUCKDUCKGO-RETIREMENT",
    "kind": "architecture_decision",
    "status": "retired",
    "adopted": "Use reviewed structured search APIs. Quarantine retired-provider material in reusable experience.",
    "rejected": "DuckDuckGo direct adapters, explicit selection, fallback routes and metasearch engine registration.",
    "sources": [
      "AGENTS.md:112",
      "docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:19-21"
    ]
  },
  {
    "id": "HIST-GROQ-API-RETIREMENT",
    "kind": "architecture_decision",
    "status": "retired",
    "adopted": "Keep Groq API classified as retired. Preserve the separately supported xAI Grok CLI path and defensive handling of stale configuration.",
    "rejected": "Restore Groq models, credentials, endpoints, routes or fallbacks from historical artifacts.",
    "sources": [
      "docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md:101-105",
      "AGENTS.md:109",
      "docs/kb/api/API_ROUTING.md:16",
      "docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:21"
    ]
  },
  {
    "id": "HIST-JEV-EVALUATION-BOUNDARY",
    "kind": "architecture_decision",
    "status": "body_generation_rejected",
    "adopted": "Keep Jev within its optional evaluation and candidate-selection contract, with baseline pass-through on failure. The December 5 disposition isolates C15 residue to bounded post-search rerank mocks or offline work.",
    "rejected": "Jev answer-body generation, uncalibrated confidence aliases and eager Jev initialization while its mode is off.",
    "evidenceLimit": "The Jev v2 journal highlights commit 4150b2822f2c for red-team tests and handoff documentation. It does not establish product activation.",
    "sources": [
      "docs/agents-rules/DEMO1-JEV-RERANK-BOUNDARY.md:4-17",
      "docs/ops/randomness-refinement-20261205/04-seven-tier-disposition-matrix.md:22",
      "docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md:107-110",
      "var/hist-know-restore-20261213/corpus_snapshot.json:3280-3288"
    ]
  },
  {
    "id": "HIST-ORCHESTRA-JSON-STORAGE",
    "kind": "architecture_decision",
    "status": "json_retained",
    "adopted": "Keep inspectable and transferable per-signal JSON with same-directory atomic replacement. Preserve lease collision checks and manual recovery.",
    "alternative": "SQLite WAL was faster in every measured operation. At 2,020 records, full-scan p95 was 10.317 ms for SQLite and 350.130 ms for JSON. The team kept JSON for operational recovery and handoff.",
    "evidenceLimit": "Single-host synthetic benchmark. File replacement covers one record. Storage migration remains conditional on workload and recovery evidence.",
    "sources": [
      "docs/kb/ORCHESTRA_STORAGE_DECISION.md:5-11",
      "docs/kb/ORCHESTRA_STORAGE_DECISION.md:19-32",
      "docs/kb/ORCHESTRA_STORAGE_DECISION.md:52-58"
    ]
  },
  {
    "id": "HIST-ANTIGRAVITY-NEON-EXCLUSION",
    "kind": "architecture_decision",
    "status": "adopted_policy",
    "adopted": "Carbon leads development, Hydrogen assists within scope, and Codex Desktop takes command below 30% observed Gemini quota or when Carbon is unavailable. Preserve historical receipts and explicit model comparisons.",
    "rejected": "Automatic Neon selection for primary, auxiliary, switching, failure fallback or high-difficulty escalation.",
    "scope": "Antigravity model routing. Preserve unrelated Neon Postgres identifiers.",
    "sources": [
      "docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md:112-121",
      "docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md:156-160",
      "docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md:215-223"
    ]
  },
  {
    "id": "HIST-20261212-KB-60-SECTION-RETRACTION",
    "kind": "architecture_decision",
    "status": "retracted",
    "runId": "rag-kb-autonomous-20261212-95ff51f4",
    "rejected": "Bulk-add 60 sections from 10 approved documents to the existing shared retrieval pool.",
    "observed": "The new material reached top five on 28 of 38 dedicated queries. All existing top-ten results disappeared on 52 of 60 regression queries, and only 3 of 60 retained the old first result. Deleting the 60 trial IDs left zero trial IDs on readback and restored baseline order on all 60 regression queries.",
    "adopted": "Keep autonomous ingest default-off, preserve the 10 approved originals and receipts, and require ranking-preservation evidence before operational re-registration.",
    "evidenceLimit": "The report records a live index rollback and a retrieval regression. Matched public answer-quality acceptance remained blocked.",
    "sources": [
      "docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:3-5",
      "docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:100-114",
      "docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:118-136",
      "docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md:183-189"
    ]
  },
  {
    "id": "HIST-20261206-UAW-EXPERIENCE-GATING",
    "kind": "automation_lesson",
    "status": "offline_candidate_verified",
    "adopted": "Use distilled, source-bound experience behind route gates. Deduplicate provenance, quarantine unsupported completion claims, respect explicit topic corrections, and distinguish terminal provider receipts from empty successful results.",
    "rejected": "Cold Git or subprocess recall on each request, experience-only correction, and follow-on search after terminal 401/403/429 receipts.",
    "observed": "Cold recall increased reported latency from 201 ms to 7,672 ms. The four-arm offline comparison scored baseline 2/12, context-only 9/12, experience-only 2/12, and combined 12/12 with 6/6 held-out cases. Live 18180 and browser OAuth verification were held.",
    "sources": [
      "docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:14-21",
      "docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:27-45"
    ]
  },
  {
    "id": "HIST-20261206-SKILL-MEMORY-OWNERSHIP",
    "kind": "automation_lesson",
    "status": "local_candidate_verified",
    "adopted": "Keep durable guards in the always-on rule and move episodes to on-demand recall. Rank the full eligible pool by task, path and query before limiting it. Compress by structure and keep Self-Ask under one owner with a thin Desktop adapter.",
    "observed": "The always-on rule shrank from 3,077 B to 1,176 B. Scoped recall recovered the relevant older record hidden by a latest-three cutoff. Structural compression preserved guards at 450- and 650-character budgets.",
    "evidenceLimit": "The report confirms local verification. New-conversation discovery of the new adapter and remote publication were NOT_RUN.",
    "sources": [
      "docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:29-43",
      "docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:68-77",
      "docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:91-99",
      "docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:120-127"
    ]
  },
  {
    "id": "HIST-20261206-GIT-EXPERIENCE-FINGERPRINTS",
    "kind": "automation_lesson",
    "status": "local_candidate_verified",
    "adopted": "Use bounded work_journal recall without a git log subprocess. Bind each fingerprint to its commit and source document. Preserve current, drifted and unverified_fingerprint states.",
    "rejected": "File existence as freshness proof, mixing checkpoint and journal commit metadata, or allowing a later experience event to move the latest-commit pointer backward.",
    "observed": "The report records 32/32 independent checks and a selective-commit dry run. The campaign did not execute the actual commit.",
    "sources": [
      "docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:38-40",
      "docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:77-86",
      "docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:120-127"
    ]
  },
  {
    "id": "HIST-EXPIRE-INCIDENT-RESTRICTIONS",
    "kind": "automation_lesson",
    "status": "superseded_rules_documented",
    "adopted": "Preserve superseded text with a dated successor. Resolve runtime ownership and fleet admission from their owning rules and current state.",
    "observed": "Stale 18180 restrictions in briefs and templates were associated with a 92-minute recovery block on October 23. The exact triggering thread text remained unverified.",
    "scope": "Owned local runtime restarts and fleet-controlled port promotion have distinct ownership rules.",
    "sources": [
      "docs/ops/randomness-refinement-20261205/01-historical-randomness-causality.md:11-20",
      "docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md:35-51",
      "docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md:101-110"
    ]
  },
  {
    "id": "HIST-20261213-CODEX-AUDIT-SAMPLING",
    "kind": "measurement",
    "status": "sampled_observation",
    "observed": "The 90-day audit matched 685 files and selected 60. The scanner observed 62 files across its procedures, with 25 clipped. It recorded 1,750 commands, 195 failures, 103 truncation events and 122 repeated document reads. Estimated waste was 1,241,390 tokens.",
    "lesson": "Keep the audit denominator and clipping metadata with any reuse claim. The historical rules and the UAW campaign both support bounded, incremental reads over repeated full-document retrieval.",
    "sources": [
      "var/hist-know-restore-20261213/codex_efficiency_90d.json#/window",
      "var/hist-know-restore-20261213/codex_efficiency_90d.json#/coverage",
      "var/hist-know-restore-20261213/codex_efficiency_90d.json#/totals",
      "var/hist-know-restore-20261213/codex_efficiency_90d.json#/tokenWaste",
      "var/hist-know-restore-20261213/codex_efficiency_90d.json#/experienceReuseSignals",
      "docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md:29-33",
      "docs/ops/exp-absorb-uaw-20261206/FINAL_REPORT.md:34"
    ]
  }
]
```

I parsed both snapshot JSON files as UTF-8, reconciled the journal totals and link counts, and checked the decision anchors against repository documents. Test, benchmark, and live rollback results above retain the scope of their originating reports.

LOOP_CHECKS: 3/3
