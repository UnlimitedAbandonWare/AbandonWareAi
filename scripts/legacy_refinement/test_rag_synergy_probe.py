import json
import os
from pathlib import Path
import subprocess
import sys

import rag_synergy_probe as probe


def test_cli_reports_deterministic_stage_diagnostics():
    script = Path(probe.__file__).resolve()

    def run(seed):
        return subprocess.run(
            [sys.executable, "-B", str(script), "--json"],
            env={**os.environ, "PYTHONHASHSEED": str(seed)},
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout

    first = run(1)
    assert first == run(2)
    report = json.loads(first)
    assert report["schemaVersion"] == "rag-synergy-probe.v1"
    assert report["mode"] == "static+synthetic"
    expected_order = [
        "retrieval.cache",
        "retrieval.graphrag",
        "rerank.metadata",
        "context_orchestrator.overlap",
        "citation.metadata",
        "evidence.reuse",
        "promptbuilder.contract",
        "providers.retired_exclusion",
    ]
    assert report["stageOrder"] == expected_order
    assert [stage["stage"] for stage in report["stages"]] == expected_order
    assert report["summary"]["stageCount"] == len(expected_order)
    assert all(stage["checks"] for stage in report["stages"])


def test_synthetic_rerank_and_compression_preserve_citation_metadata():
    synthetic = probe.run_synthetic_chain()
    chain = {stage["stage"]: stage for stage in synthetic["chain"]}
    assert chain["fusion_dedupe"]["droppedIds"] == ["web-duplicate"]
    assert chain["fusion_dedupe"]["ids"] != chain["rerank"]["ids"]
    assert chain["rerank"]["ids"] == ["web-official", "kg-relation", "vector-runbook", "web-uncited"]
    for previous, current in zip(synthetic["chain"], synthetic["chain"][1:]):
        assert previous["outputCount"] == current["inputCount"]

    metadata = synthetic["citationMetadata"]
    assert metadata["web-official"]["urlPreserved"] is True
    assert metadata["web-official"]["sourcePreserved"] is True
    assert metadata["kg-relation"]["sourcePreserved"] is True
    assert metadata["kg-relation"]["graphPathPreserved"] is True
    assert metadata["kg-relation"]["citationLocator"] is None
    assert chain["citation_promotion_prompt_projection"]["ids"] == ["web-official", "vector-runbook"]
    assert chain["citation_promotion_prompt_projection"]["backgroundIds"] == ["kg-relation"]
    assert metadata["vector-runbook"]["compressedPassDone"] is True
    assert metadata["vector-runbook"]["novaCompressed"] is False
    assert synthetic["overlapSimulation"]["orchestratorWouldReenterCompression"] is True


def test_synthetic_cache_and_prior_evidence_reuse():
    synthetic = probe.run_synthetic_chain()
    cache = synthetic["webCache"]
    assert cache["freshBaseSearchCalls"] == 1
    assert cache["freshSiteFilterSearchCalls"] == 0
    assert cache["reusedRows"] == 1
    assert cache["siteQueryPollutedBaseCache"] is False

    reuse = synthetic["evidenceReuse"]
    assert reuse["distinctPublicLocatorCount"] == 2
    assert reuse["reuseDecision"] is True
    assert reuse["freshSearchFallbackCalls"] == 0

    docs = probe.synthetic_documents()
    duplicate_locators = probe.simulate_evidence_reuse(docs[:2])
    assert duplicate_locators["distinctPublicLocatorCount"] == 1
    assert duplicate_locators["reuseDecision"] is False
    assert duplicate_locators["freshSearchFallbackCalls"] == 1


def test_current_candidates_do_not_count_as_prior_evidence(monkeypatch):
    docs = probe.synthetic_documents()
    docs[0]["metadata"].update(
        url="https://current.example.org/evidence",
        source="https://current.example.org/evidence",
    )
    monkeypatch.setattr(probe, "synthetic_documents", lambda: docs)

    reuse = probe.run_synthetic_chain()["evidenceReuse"]
    assert reuse["distinctPublicLocatorCount"] == 2


def test_provider_scan_detects_registrations_and_skips_secret_file(tmp_path, monkeypatch):
    sources = {
        "main/java/Use.java": 'registerSearch("duckduckgo");\nregisterProvider("groq");\n',
        "main/java/Guard.java": 'if (isRetiredGroq(route, provider, url)) return;\n',
        "main/resources/application-test.yml": (
            "provider: groq\nfallback: [openai, groq]\n# provider: groq\n"
        ),
        "main/resources/application-test.properties": "llm.provider=groq\n",
        "main/resources/application-secrets.yml": "synthetic fixture\n",
        "app/src/main/resources/application.yml": "provider: groq\n",
    }
    for relative_path, source in sources.items():
        file = tmp_path / relative_path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source, encoding="utf-8")

    read_text = Path.read_text

    def guarded_read(path, *args, **kwargs):
        assert path.name != "application-secrets.yml"
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded_read)
    result = probe.scan_retired_providers(tmp_path)
    scan = result["scan"]
    assert result["status"] == "fail"
    assert scan["duckduckgoHits"] == ["main/java/Use.java:1"]
    assert scan["groqActiveViolations"] == [
        "main/java/Use.java:2",
        "main/resources/application-test.properties:1",
        "main/resources/application-test.yml:1",
        "main/resources/application-test.yml:2",
    ]
    assert scan["groqStaleCommentReferences"] == ["main/resources/application-test.yml:3"]
    assert scan["groqDefensiveReferenceCount"] == 1
    assert scan["secretishFilesSkipped"] == 1
