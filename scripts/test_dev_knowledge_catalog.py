"""Comprehensive unit & integration tests for scripts/dev_knowledge_catalog.py and upgraded Git/auto-load hooks."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import agent_git_vibe_commit as vibe  # noqa: E402
import dev_knowledge_catalog as cat  # noqa: E402
import git_auto_commit_orchestrator as orchestrator  # noqa: E402
import grokbot_memory_primer as primer  # noqa: E402
import vibe_preflight as preflight  # noqa: E402


def test_real_catalog_validates_cleanly_with_all_five_validity_states():
    res = cat.validate_catalog(ROOT)
    assert res["ok"] is True, res["errors"]
    assert res["secretHits"] == 0
    assert res["entryCount"] >= 30
    assert res["previouslyUnloadedCount"] >= 15
    for vcls in cat.VALIDITY_CLASSES:
        assert res["validityCounts"][vcls] >= 1


def test_query_is_fast_and_runs_zero_subprocesses(monkeypatch):
    def fail_subprocess(*_args, **_kwargs):
        raise AssertionError("cold git/subprocess call forbidden in query_catalog")

    monkeypatch.setattr(subprocess, "run", fail_subprocess)
    monkeypatch.setattr(subprocess, "Popen", fail_subprocess)

    cat._CATALOG_CACHE.clear()
    t0 = time.perf_counter()
    res = cat.query_catalog(
        ROOT,
        ask="ChatWorkflow 인용 누락 final rescue",
        targets=["main/java/com/example/lms/service/ChatWorkflow.java"],
        limit=3,
        max_bytes=1400,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res["status"] == "ok"
    assert res["entries"], "expected citation continuity entry"
    assert res["entries"][0]["id"] == "HK-202607-CITATION-CONTINUITY-RESCUE"
    assert res["bytes"] <= 1400
    assert elapsed_ms < 250.0  # comfortably well below multi-second cold-git failure


def test_retired_guardrail_surfaces_warning_and_distinguishes_grok_vs_groq():
    retired_hit = cat.query_catalog(ROOT, ask="duckduckgo groq 검색 폴백 추가", max_bytes=1400)
    warn_ids = {w["id"] for w in retired_hit["warnings"]}
    assert "HK-OBSOLETE-GROQ-API-RETIRED" in warn_ids
    assert "HK-OBSOLETE-DUCKDUCKGO-RETIRED" in warn_ids
    assert retired_hit["entries"] == []

    # Safe xAI Grok CLI ask must not falsely trigger Groq API warning
    grok_safe = cat.query_catalog(ROOT, ask="grokbot_memory_primer 세션 로드", max_bytes=1400)
    assert "HK-OBSOLETE-GROQ-API-RETIRED" not in {w["id"] for w in grok_safe["warnings"]}

    # Exact-ID FAILURE_LESSON_PRESERVE lookup must also surface warning
    fail_hit = cat.query_catalog(ROOT, ask="HK-202612-COLD-GIT-RECALL-38X-FAIL", max_bytes=1400)
    assert any(w["id"] == "HK-202612-COLD-GIT-RECALL-38X-FAIL" for w in fail_hit["warnings"])

    # Tight byte budget (256 / 609) must never be exceeded including OS CRLF/LF newline, plus quoted path & Bearer redaction
    for cap in (256, 609):
        raw_ask = 'duckduckgo groq "C:\\Users\\alice\\My Docs\\secret.txt" Authorization: Bearer tok12345678 sk-' + "A" * 24
        tight = cat.query_catalog(ROOT, ask=raw_ask, max_bytes=cap)
        raw_fn = json.dumps(tight, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        assert len(raw_fn) <= cap
        for leaked in ("alice", "My Docs", "secret.txt", "tok12345678", "AAAA"):
            assert leaked not in tight["ask"]
        missing_tight = cat.query_catalog(ROOT / "__missing__", ask=raw_ask, max_bytes=cap)
        assert len(json.dumps(missing_tight, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= cap
        for leaked in ("alice", "My Docs", "secret.txt", "tok12345678", "AAAA"):
            assert leaked not in missing_tight["ask"]
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "dev_knowledge_catalog.py"),
             "query", "--root", str(ROOT), "--ask", "duckduckgo groq xxxxxxx", "--max-bytes", str(cap), "--json"],
            capture_output=True, check=True,
        )
        assert len(proc.stdout) <= cap


def test_source_freshness_detects_current_drifted_and_deleted(tmp_path):
    src = tmp_path / "main/java/Sample.java"
    src.parent.mkdir(parents=True)
    content = b"public class Sample { void keep() {} }\n"
    src.write_bytes(content)
    sha12 = hashlib.sha256(content).hexdigest()[:12]

    binding = [{"path": "main/java/Sample.java", "symbol": "Sample", "recordedSha256Prefix": sha12}]
    assert cat.evaluate_source_freshness(tmp_path, binding)["state"] == "current"

    src.write_bytes(b"public class Sample { void changed() {} }\n")
    assert cat.evaluate_source_freshness(tmp_path, binding)["state"] == "drifted"

    src.unlink()
    assert cat.evaluate_source_freshness(tmp_path, binding)["state"] == "deleted"


def test_record_dedupes_and_rejects_secrets_or_user_paths(tmp_path):
    cat_path = tmp_path / "docs/kb/historical-dev-knowledge-catalog.json"
    base_entry = {
        "id": "HK-TEST-001",
        "title": "Sample decision",
        "period": "2026-12",
        "domain": "agent-ops",
        "validityClass": "IMMEDIATE_REUSE",
        "reliabilityTier": "test-verified",
        "wasPreviouslyLoaded": False,
        "decision": "adopted",
        "summary": "Verified cache speed.",
        "rationale": "Avoid cold subprocess.",
        "reuseGuidance": "Use in-memory catalog.",
        "keywords": ["cache"],
        "provenance": {"commits": ["abcdef1234"], "branches": ["main"], "reports": [], "journals": [], "rationaleLedgerIds": []},
        "sourceBindings": [],
        "quantitativeMetrics": [],
    }
    r1 = cat.record_entry(tmp_path, base_entry, catalog_path=cat_path)
    assert r1["ok"] and r1["outcome"] == "recorded"

    dup = cat.record_entry(tmp_path, base_entry, catalog_path=cat_path)
    assert dup["ok"] and dup["outcome"] == "duplicate"

    bad_secret = dict(base_entry, id="HK-TEST-SEC", summary="token=sk-" + "A" * 24)
    assert cat.record_entry(tmp_path, bad_secret, catalog_path=cat_path)["outcome"] == "rejected"

    bad_user = dict(base_entry, id="HK-TEST-USR", summary="Path C:\\Users\\alice\\secret.txt")
    assert cat.record_entry(tmp_path, bad_user, catalog_path=cat_path)["outcome"] == "rejected"

    bad_key = dict(base_entry, id="HK-TEST-KEY", provenance={
        **base_entry["provenance"],
        "extraKey": {"C:\\Users\\alice\\nested.txt": "val"},
    })
    assert cat.record_entry(tmp_path, bad_key, catalog_path=cat_path, dry_run=True)["outcome"] == "rejected"

    for bad_field in ("apiKey", "token", "password"):
        bad_nested = dict(base_entry, id=f"HK-TEST-{bad_field}", provenance={
            **base_entry["provenance"],
            "nested": {bad_field: "plain-synthetic-123"},
        })
        assert cat.record_entry(tmp_path, bad_nested, catalog_path=cat_path, dry_run=True)["outcome"] == "rejected"


def test_publication_materiality_gate_blocks_noise_and_allows_verified_evidence():
    noisy = cat.evaluate_publication_materiality({
        "verifiedCheckCount": 0,
        "reliabilityTier": "session-inferred",
        "decision": "",
        "paths": ["var/tmp/debug.log"],
    })
    assert noisy["publishAllowed"] is False
    assert "unverified-work" in noisy["blockedReasons"]

    valuable = cat.evaluate_publication_materiality({
        "verifiedCheckCount": 3,
        "reliabilityTier": "test-verified",
        "decision": "HK-202612-RULE-SLIMMING-CONTEXT-PACK",
        "reportRef": "docs/ops/historical-knowledge-restoration-20261213/FINAL_REPORT.ko.md",
        "metricDelta": "cold_ms 7672 -> 8.25",
        "paths": ["scripts/dev_knowledge_catalog.py"],
    })
    assert valuable["publishAllowed"] is True
    assert valuable["score"] >= 3


def test_six_new_task_e2e_queries_stay_within_utf8_budget():
    prompts = [
        ("ChatWorkflow 인용 누락 final rescue", ["main/java/com/example/lms/service/ChatWorkflow.java"], "HK-202607-CITATION-CONTINUITY-RESCUE"),
        ("Neo4j 그래프 검색 SeededGraphWitness", ["main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java"], "HK-DORMANT-NEO4J-KG-ANCHOR"),
        ("Pinecone KB 대량 적재 Jaccard 회귀", ["docs/reports/AUTONOMOUS_KNOWLEDGE_ACCUMULATION_REPORT.ko.md"], "HK-202612-KB-60-BULK-UPSERT-RETRACTION"),
        ("git_experience_recall CONTEXT_PACK 지연", ["scripts/build_codex_context_pack.py"], "HK-202612-RULE-SLIMMING-CONTEXT-PACK"),
        ("Even G2 MRBD 8초컷", ["main/java/com/example/lms/device/DeviceSurfaceAdapter.java"], "HK-SURFACE-EVEN-G2-8SEC-ADAPTER"),
        ("Orchestra SQLite WAL JSON 저장소", ["docs/kb/ORCHESTRA_STORAGE_DECISION.md"], "HK-202610-ORCHESTRA-JSON-VS-SQLITE"),
    ]
    for ask, targets, expected_id in prompts:
        res = cat.query_catalog(ROOT, ask=ask, targets=targets, limit=3, max_bytes=1400)
        assert res["bytes"] <= 1400
        assert any(e["id"] == expected_id for e in res["entries"]), (ask, res["entries"])


def test_vibe_preflight_and_grokbot_primer_load_catalog_selectively():
    with tempfile.TemporaryDirectory() as td:
        fake_home = Path(td)
        rep = preflight.collect(
            ROOT, fake_home, tool_pick=None,
            historical_knowledge="ChatWorkflow 인용 누락 final rescue",
            knowledge_targets=["main/java/com/example/lms/service/ChatWorkflow.java"],
        )
        hk = rep["checks"]["historicalKnowledge"]
        assert hk["status"] == "ok"
        assert hk["totalMatched"] >= 1
        assert hk["entries"][0]["id"] == "HK-202607-CITATION-CONTINUITY-RESCUE"

    t2 = primer.tier2_episodic(
        query="Orchestra SQLite WAL JSON 저장소",
        paths=["docs/kb/ORCHESTRA_STORAGE_DECISION.md"],
        root=str(ROOT),
    )
    assert any(e.get("catalogId") == "HK-202610-ORCHESTRA-JSON-VS-SQLITE" for e in t2["experience"])


def test_agent_git_vibe_commit_validates_decision_report_ref_and_metric_delta(tmp_path, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([vibe.gate.git_exe(), "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run([vibe.gate.git_exe(), "config", "--local", "demo1.gittest", "fixture"], cwd=repo, check=True)
    (repo / "owned.txt").write_text("v1\n", encoding="utf-8")
    msg = tmp_path / "msg.txt"
    msg.write_text("Record decision\n\nReason: test\nVerify: pytest\nConstraint: local\n", encoding="utf-8")

    # Unsafe Report-Ref rejected
    code_bad = vibe.main([
        "--repo", str(repo), "--path", "owned.txt", "--message-file", str(msg),
        "--dry-run", "--report-ref", "../secret.md",
    ])
    assert code_bad == 2
    assert json.loads(capsys.readouterr().out)["deferred"] == "invalid-experience-trailer"

    # Valid trailers accepted cleanly
    code_ok = vibe.main([
        "--repo", str(repo), "--path", "owned.txt", "--message-file", str(msg),
        "--dry-run", "--task-id", "hist-check", "--agent", "agy",
        "--decision", "adopted static catalog",
        "--report-ref", "docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md",
        "--metric-delta", "cold_ms 7672 -> 8.25",
    ])
    assert code_ok == 0
    plan = json.loads(capsys.readouterr().out)["plan"]
    assert plan["experienceTrailers"]["Decision"] == ["adopted static catalog"]
    assert plan["experienceTrailers"]["Report-Ref"] == ["docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md"]
    assert plan["experienceTrailers"]["Metric-Delta"] == ["cold_ms 7672 -> 8.25"]


def test_orchestrator_passes_agent_and_enforces_require_materiality(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([orchestrator.gate.git_exe(), "init", "-q", "-b", "codex/test-mat"], cwd=repo, check=True)
    for k, v in (("demo1.gittest", "fixture"), ("user.name", "Fixture"), ("user.email", "f@example.invalid"), ("core.hooksPath", ".githooks")):
        subprocess.run([orchestrator.gate.git_exe(), "config", "--local", k, v], cwd=repo, check=True)
    (repo / ".githooks").mkdir()
    hook = repo / ".githooks/pre-commit"
    hook.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
    hook.chmod(0o755)
    (repo / "scripts").mkdir()
    (repo / "scripts/owned.py").write_text("x = 1\n", encoding="utf-8")

    args = orchestrator.argparse.Namespace(
        path=["scripts/owned.py"], unit_plan=None, task_id="mat-test", agent="agy-test",
        purpose="Test materiality gate", verify_cmd=[f'"{sys.executable}" -B -c "raise SystemExit(0)"'],
        auto_verify=False, reuse_verify_receipt=None, experience_json=None,
        decision=None, report_ref=None, metric_delta=None, require_materiality=True,
        push_approved_branch=False, allow_clean_projection=False, verify_remote_api=False,
        allow_verified_deletions=False, dry_run=True, queue_daily=False,
    )
    with pytest.raises(orchestrator.CycleError, match="materiality-threshold-not-met"):
        orchestrator.run_unit(repo, args, {"runId": "mat-run-1", "paths": [], "outcome": None, "verification": []})


def test_bm25_memory_type_upsert_and_synergy_export(tmp_path):
    bm25_res = cat.query_catalog(ROOT, ask="bm25 RRF dense recall 보류 이유", limit=3, max_bytes=1800)
    assert bm25_res["status"] == "ok"
    assert bm25_res["entries"], "expected BM25 entry in live catalog"
    assert bm25_res["entries"][0]["id"] in ("HK-202612-BM25-SPARSE-RRF-DEFER", "CDR-01")
    assert "decision" in bm25_res["entries"][0].get("memoryTypes", [])

    learning_res = cat.query_catalog(ROOT, ask="면접 포트폴리오", memory_type="learning", limit=5, max_bytes=1800)
    assert learning_res["entries"]
    assert all("learning" in e.get("memoryTypes", []) for e in learning_res["entries"])

    cat_path = tmp_path / "docs/kb/historical-dev-knowledge-catalog.json"
    base_entry = {
        "id": "HK-TEST-UPSERT",
        "title": "Upsert condition test",
        "period": "2026-12",
        "domain": "retrieval",
        "validityClass": "NEEDS_VERIFICATION",
        "reliabilityTier": "test-verified",
        "wasPreviouslyLoaded": False,
        "decision": "conditional-off",
        "memoryTypes": ["decision", "quantitative"],
        "summary": "Initial test summary.",
        "rationale": "Initial rationale.",
        "reuseGuidance": "Initial guidance.",
        "validConditions": "condition v1",
        "revalidateWhen": "revalidate v1",
        "lastVerifiedAt": "2026-12-12",
        "keywords": ["upsert"],
        "provenance": {"commits": ["abc12345"], "branches": ["main"], "reports": [], "journals": [], "rationaleLedgerIds": []},
        "sourceBindings": [],
        "quantitativeMetrics": [],
    }
    assert cat.record_entry(tmp_path, base_entry, catalog_path=cat_path)["outcome"] == "recorded"
    updated = dict(base_entry, validityClass="IMMEDIATE_REUSE", validConditions="condition v2", lastVerifiedAt="2026-12-13")
    res_up = cat.record_entry(tmp_path, updated, catalog_path=cat_path, upsert=True)
    assert res_up["ok"] and res_up["outcome"] == "updated"
    q_up = cat.query_catalog(tmp_path, ask="HK-TEST-UPSERT", max_bytes=1800, catalog_path=cat_path)
    assert q_up["entries"][0]["validConditions"] == "condition v2"


def test_case_mismatch_binding_detected_by_freshness_and_validate(tmp_path):
    target_doc = tmp_path / "docs" / "RAG_SPARSE_STATUS.md"
    target_doc.parent.mkdir(parents=True, exist_ok=True)
    target_doc.write_text("Lucene BM25 status", encoding="utf-8")
    digest = hashlib.sha256(target_doc.read_bytes()).hexdigest()[:12]

    fresh = cat.evaluate_source_freshness(
        tmp_path,
        [{"path": "docs/rag_sparse_status.md", "symbol": "Lucene BM25", "recordedSha256Prefix": digest}],
    )
    assert fresh["state"] == "drifted"
    assert "docs/rag_sparse_status.md" in fresh["drifted"]

    cat_file = tmp_path / "docs" / "kb" / "historical-dev-knowledge-catalog.json"
    cat_file.parent.mkdir(parents=True, exist_ok=True)
    bad_doc = {
        "schemaVersion": cat.SCHEMA,
        "entries": [
            {
                "id": f"HK-CASE-{idx}",
                "title": "Case mismatch test",
                "period": "2026-12",
                "domain": "retrieval",
                "validityClass": vc,
                "reliabilityTier": "test-verified",
                "wasPreviouslyLoaded": False,
                "decision": "conditional-off",
                "summary": "Case mismatch test entry",
                "rationale": "Linux case sensitivity",
                "reuseGuidance": "Use exact casing",
                "keywords": ["case"],
                "provenance": {"commits": ["abc12345"], "branches": ["main"], "reports": [], "journals": [], "rationaleLedgerIds": []},
                "sourceBindings": (
                    [{"path": "docs/rag_sparse_status.md", "symbol": "Lucene BM25", "recordedSha256Prefix": digest}]
                    if idx == 0 else []
                ),
                "quantitativeMetrics": [],
            }
            for idx, vc in enumerate(cat.VALIDITY_CLASSES)
        ],
    }
    cat_file.write_text(json.dumps(bad_doc, ensure_ascii=False), encoding="utf-8")
    val = cat.validate_catalog(tmp_path, cat_file)
    assert not val["ok"]
    assert any("sourceBinding-case-mismatch:docs/rag_sparse_status.md!=docs/RAG_SPARSE_STATUS.md" in err for err in val["errors"])


def test_conditional_recall_fast_path_and_git_escalation(monkeypatch):
    called = {"count": 0}

    class FakeGer:
        @staticmethod
        def recall(_root, **kwargs):
            called["count"] += 1
            return {
                "schemaVersion": "awx.git-experience-recall.v1",
                "entries": [
                    {
                        "source": "git-commit",
                        "ref": "deadbeef1234",
                        "summary": f"git fallback for {kwargs.get('ask')}",
                        "sourceFreshness": "current",
                        "verified": True,
                    }
                ],
            }

    monkeypatch.setitem(sys.modules, "git_experience_recall", FakeGer)

    fast = cat.conditional_recall(ROOT, ask="bm25 RRF dense recall 보류 이유", limit=3, max_bytes=1800)
    assert fast["tierUsed"] == "catalog-fast"
    assert fast["gitFallbackTriggered"] is False
    assert fast["escalationReason"] == "none"
    assert fast["gitEntries"] == []
    assert fast["entries"][0]["id"] == "HK-202612-BM25-SPARSE-RRF-DEFER"
    assert called["count"] == 0

    hist = cat.conditional_recall(ROOT, ask="scripts/orch/know.py 커밋 이력 git log 확인", limit=3, max_bytes=1800)
    assert hist["tierUsed"] == "catalog+git-fallback"
    assert hist["gitFallbackTriggered"] is True
    assert hist["escalationReason"] == "explicit-commit-history"
    assert called["count"] == 1
    assert hist["bytes"] <= 1800

    miss = cat.conditional_recall(ROOT, ask="totally_unindexed_zz99_symbol", limit=3, max_bytes=1800)
    assert miss["tierUsed"] == "catalog+git-fallback"
    assert miss["gitFallbackTriggered"] is True
    assert miss["escalationReason"] == "catalog-miss"
    assert called["count"] == 2
    assert miss["gitEntries"] and miss["gitEntries"][0]["ref"] == "deadbeef1234"
    assert miss["bytes"] <= 1800

    syn = cat.export_synergy_markdown(ROOT, surface="gptpro", max_bytes=12000)
    assert syn["ok"] and syn["bytes"] <= 12000
    assert "HK-202612-BM25-SPARSE-RRF-DEFER" in syn["markdown"]

