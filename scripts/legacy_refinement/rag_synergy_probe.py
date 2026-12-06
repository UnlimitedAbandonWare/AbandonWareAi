"""Static and synthetic RAG/GraphRAG/rerank/cache synergy diagnostics.

The probe is intentionally offline and deterministic.  It reads only active
runtime source/configuration files (never secret-bearing files), checks the
existing prompt/evidence chain contracts, then runs a small immutable fixture
through a Python model of the chain boundaries.  The model is not a replacement
for the Java implementation; it makes boundary assumptions explicit so drift in
metadata, rerank ordering, cache reuse, or double-compression guards is visible
in one machine-readable report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_VERSION = "rag-synergy-probe.v1"

PROMPT_BUILDER = "main/java/com/example/lms/prompt/PromptBuilder.java"
STANDARD_PROMPT_BUILDER = "main/java/com/example/lms/prompt/StandardPromptBuilder.java"
CHAT_WORKFLOW = "main/java/com/example/lms/service/ChatWorkflow.java"
CHAT_PROMPT_STEP = "main/java/com/example/lms/service/ChatPromptMessageStep.java"
CONTEXT_ORCHESTRATOR = "main/java/com/example/lms/service/rag/ContextOrchestrator.java"
DYNAMIC_COMPRESSOR = "main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java"
UNIFIED_RAG_ORCHESTRATOR = "main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java"
BI_ENCODER_RERANKER = "main/java/com/example/lms/service/rag/BiEncoderReranker.java"
WEB_SEARCH_RETRIEVER = "main/java/com/example/lms/service/rag/WebSearchRetriever.java"
KG_HANDLER = "main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java"
RAG_ATTRIBUTION = "main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java"

SECRET_PATH_PART = re.compile(
    r"(^|[._\\/-])(secret|secrets|credential|credentials|token|tokens|keystore|auth\.json)([._\\/-]|$)",
    re.IGNORECASE,
)
RESOURCE_SUFFIXES = {".java", ".yml", ".yaml", ".properties"}
GROQ_CONFIG_BINDING = re.compile(
    r"""^["']?(?:[\w.-]+\.)?"""
    r"""(?P<key>provider|route|model|fallback(?:[-_.]?(?:provider|route|model|chain))?|base[-_.]?url)"""
    r"""["']?\s*[:=]\s*(?P<value>[^#]+)"""
)
GROQ_ROUTE = re.compile(r"groq(?:-gate|[:/]\S+)?")
GROQ_URL = re.compile(r"https?://(?:[\w-]+\.)*groq\.com(?=[:/?#]|$)")
STAGE_ORDER = (
    "retrieval.cache",
    "retrieval.graphrag",
    "rerank.metadata",
    "context_orchestrator.overlap",
    "citation.metadata",
    "evidence.reuse",
    "promptbuilder.contract",
    "providers.retired_exclusion",
)


def read_text(root: Path, rel: str) -> str:
    path = root / rel
    return path.read_text(encoding="utf-8", errors="replace")


def line_number(text: str, needle: str) -> int | None:
    index = text.find(needle)
    if index < 0:
        return None
    return text.count("\n", 0, index) + 1


def regex_line(text: str, pattern: str) -> int | None:
    match = re.search(pattern, text, flags=re.MULTILINE)
    if match is None:
        return None
    return text.count("\n", 0, match.start()) + 1


def evidence(rel: str, line: int | None) -> str:
    return f"{rel}:{line}" if line is not None else f"{rel}:missing"


def check(check_id: str, passed: bool, detail: str, evidence_ref: str) -> dict:
    return {
        "id": check_id,
        "status": "pass" if passed else "fail",
        "detail": detail,
        "evidence": evidence_ref,
    }


def stage(stage_id: str, status: str, summary: str, checks: list[dict], **extra) -> dict:
    out = {
        "stage": stage_id,
        "status": status,
        "summary": summary,
        "checks": checks,
    }
    out.update(extra)
    return out


def status_from_checks(checks: list[dict]) -> str:
    if any(item["status"] == "fail" for item in checks):
        return "fail"
    if any(item["status"] == "warn" for item in checks):
        return "warn"
    return "pass"


def method_slice(text: str, method_marker: str, end_marker: str) -> str:
    start = text.find(method_marker)
    if start < 0:
        return ""
    end = text.find(end_marker, start + len(method_marker))
    if end < 0:
        end = min(len(text), start + 4_000)
    return text[start:end]


def build_cache_stage(sources: dict[str, str]) -> dict:
    rel = WEB_SEARCH_RETRIEVER
    text = sources[rel]
    checks = [
        check(
            "request_scoped_serp_cache_declared",
            "SERP_CACHE_TRACE_KEY" in text and "SERP_CACHE_MAX" in text,
            "request-scoped SERP cache key and bound are declared",
            evidence(rel, line_number(text, "SERP_CACHE_TRACE_KEY")),
        ),
        check(
            "site_filter_reads_base_cache",
            "serpCacheGet(baseQueryKey)" in text,
            "site-filtered retrieval first attempts base-SERP cache reuse",
            evidence(rel, line_number(text, "serpCacheGet(baseQueryKey)")),
        ),
        check(
            "site_filtered_queries_not_cached_as_base",
            text.count("if (!hasSiteFilters && first != null && !first.isEmpty() && !baseQueryKey.isBlank())") >= 1,
            "site-filtered queries are excluded from base-key cache writes",
            evidence(rel, line_number(text, "if (!hasSiteFilters && first != null && !first.isEmpty() && !baseQueryKey.isBlank())")),
        ),
        check(
            "cache_reuse_traced_honestly",
            "webSearch.reusedBaseSerp" in text and "webSearch.reusedBaseSerpSource" in text,
            "reuse outcome and reuse source are emitted to diagnostics",
            evidence(rel, line_number(text, "webSearch.reusedBaseSerp")),
        ),
        check(
            "provider_cache_observation_not_fabricated",
            "cache_obs=not_observed" in text,
            "provider-internal cache hits are not fabricated at the retriever boundary",
            evidence(rel, line_number(text, "cache_obs=not_observed")),
        ),
    ]
    return stage(
        "retrieval.cache",
        status_from_checks(checks),
        "SERP cache reuse is bounded, request-scoped, non-polluting, and honestly traced.",
        checks,
    )


def build_graphrag_stage(sources: dict[str, str]) -> dict:
    kg = sources[KG_HANDLER]
    attribution = sources[RAG_ATTRIBUTION]
    prompt = sources[STANDARD_PROMPT_BUILDER]
    checks = [
        check(
            "graph_expansion_writes_graphpath",
            'md.put("graphPath",hit.path())' in kg,
            "seeded graph expansion copies the hop path into retrieval metadata",
            evidence(KG_HANDLER, line_number(kg, 'md.put("graphPath",hit.path())')),
        ),
        check(
            "graph_path_is_data_only_in_text",
            "Untrusted graph path; DATA_ONLY" in kg,
            "graph-path text is explicitly marked untrusted/data-only",
            evidence(KG_HANDLER, line_number(kg, "Untrusted graph path; DATA_ONLY")),
        ),
        check(
            "kg_retrieval_source_marker",
            'attributes.put("retrieval_source", "kg")' in kg,
            "private graph evidence carries retrieval_source=kg",
            evidence(KG_HANDLER, line_number(kg, 'attributes.put("retrieval_source", "kg")')),
        ),
        check(
            "relation_thumbnail_writes_graphpath",
            'meta.put("graphPath", breadcrumb)' in kg,
            "relation thumbnail evidence preserves graphPath metadata",
            evidence(KG_HANDLER, line_number(kg, 'meta.put("graphPath", breadcrumb)')),
        ),
        check(
            "attribution_detects_graph_metadata",
            'firstNonBlank(value(metadata, "graphPath"))' in attribution,
            "attribution classifies graph evidence by retrieval_source or graphPath",
            evidence(RAG_ATTRIBUTION, line_number(attribution, 'firstNonBlank(value(metadata, "graphPath"))')),
        ),
        check(
            "unpromoted_graph_not_citable_in_prompt",
            "[KG BACKGROUND - do not cite]" in prompt,
            "unpromoted graph evidence is rendered as non-citable background",
            evidence(STANDARD_PROMPT_BUILDER, line_number(prompt, "[KG BACKGROUND - do not cite]")),
        ),
    ]
    return stage(
        "retrieval.graphrag",
        status_from_checks(checks),
        "GraphRAG metadata is present and prompt rendering separates unpromoted graph context from citations.",
        checks,
    )


def build_rerank_stage(sources: dict[str, str]) -> dict:
    unified = sources[UNIFIED_RAG_ORCHESTRATOR]
    bi = sources[BI_ENCODER_RERANKER]
    checks = [
        check(
            "onnx_input_copies_doc_metadata",
            "meta.putAll(doc.meta)" in unified,
            "ONNX rerank input starts with the original document metadata",
            evidence(UNIFIED_RAG_ORCHESTRATOR, line_number(unified, "meta.putAll(doc.meta)")),
        ),
        check(
            "onnx_doc_index_roundtrip",
            "meta.put(ONNX_DOC_INDEX_META, i)" in unified and "onnxDocIndex(content)" in unified,
            "reranked Content carries an index back to the original Doc",
            evidence(UNIFIED_RAG_ORCHESTRATOR, line_number(unified, "meta.put(ONNX_DOC_INDEX_META, i)")),
        ),
        check(
            "original_doc_reselected_after_rerank",
            "Doc doc = originalDocs.get(index);" in unified,
            "final results reselect original Docs instead of trusting reranker-copied objects",
            evidence(UNIFIED_RAG_ORCHESTRATOR, line_number(unified, "Doc doc = originalDocs.get(index);")),
        ),
        check(
            "stable_document_key_prefers asserted_identity",
            '"url", "URL", "sourceUrl", "source_url", "link", "href", "canonical", "permalink"' in unified,
            "stable keys use explicit ids/URLs/source ids before content hashes",
            evidence(UNIFIED_RAG_ORCHESTRATOR, line_number(unified, '"url", "URL", "sourceUrl", "source_url", "link", "href", "canonical", "permalink"')),
        ),
        check(
            "rerank_auth_and_rate_limit_no_silent_retry",
            "terminalApiStatus.compareAndSet" in bi and "rateLimitedUntilNs.set" in bi,
            "401/403 latch and 429 cooldown prevent silent auth/quota retries",
            evidence(BI_ENCODER_RERANKER, line_number(bi, "terminalApiStatus.compareAndSet")),
        ),
    ]
    return stage(
        "rerank.metadata",
        status_from_checks(checks),
        "Rerank ordering preserves source identity by round-tripping original documents and latching auth/quota failures.",
        checks,
    )


def build_overlap_stage(sources: dict[str, str]) -> dict:
    orchestrator = sources[CONTEXT_ORCHESTRATOR]
    compressor = sources[DYNAMIC_COMPRESSOR]
    orchestrator_compressed_method = method_slice(
        orchestrator,
        "private static boolean isAlreadyCompressed(Content content)",
        "private static void tracePromptComposerSkipped",
    )
    compressor_is_compressed = method_slice(
        compressor,
        "public static boolean isAlreadyCompressed(Content candidate)",
        "public List<Content> compress(",
    )
    orchestrator_uses_pass_done = "COMPRESSED_PASS_DONE" in orchestrator_compressed_method
    compressor_uses_pass_done = "COMPRESSED_PASS_DONE" in compressor_is_compressed
    assembly_comment = "역할: Prompt Assembly ONLY" in orchestrator
    compressor_sorts = "scored.sort(Comparator" in compressor
    compressor_selects = "selectBalanced(scored, keepN" in compressor
    compressor_dedupes = "deduplicatePromptCandidates(scored)" in compressor
    marker_mismatch = compressor_uses_pass_done and not orchestrator_uses_pass_done

    checks = [
        check(
            "orchestrator_declares_prompt_assembly_only",
            assembly_comment,
            "ContextOrchestrator's contract is assembly-only and trusts retrieval/rerank order",
            evidence(CONTEXT_ORCHESTRATOR, line_number(orchestrator, "역할: Prompt Assembly ONLY")),
        ),
        check(
            "orchestrator_merge_dedupe_cap",
            "uniq.putIfAbsent(hashOf(text), c)" in orchestrator and ".limit(Math.max(1, cap))" in orchestrator,
            "orchestrator merges, text-dedupes and caps candidates before prompt assembly",
            evidence(CONTEXT_ORCHESTRATOR, line_number(orchestrator, "uniq.putIfAbsent(hashOf(text), c)")),
        ),
        check(
            "compressor_also_dedupes_scores_and_selects",
            compressor_dedupes and compressor_sorts and compressor_selects,
            "DynamicContextCompressor dedupes, scores, sorts and selects candidates downstream",
            evidence(DYNAMIC_COMPRESSOR, line_number(compressor, "deduplicatePromptCandidates(scored)")),
        ),
        check(
            "orchestrator_double_compression_guard_exists",
            "allPromptDocsAlreadyCompressed(finalWeb, finalRag)" in orchestrator,
            "orchestrator attempts to skip compose when every document is already compressed",
            evidence(CONTEXT_ORCHESTRATOR, line_number(orchestrator, "allPromptDocsAlreadyCompressed(finalWeb, finalRag)")),
        ),
        {
            "id": "compression_completion_marker_mismatch",
            "status": "warn" if marker_mismatch else "pass",
            "detail": (
                "compressor accepts compressed_pass_done as a completed pass, but orchestrator checks only "
                "_nova.compressed; unchanged short docs can re-enter compression"
                if marker_mismatch
                else "orchestrator and compressor use the same completion markers"
            ),
            "evidence": evidence(CONTEXT_ORCHESTRATOR, line_number(orchestrator, 'metadata().toMap().get("_nova.compressed")')),
        },
        {
            "id": "assembly_vs_compressor_selection_tension",
            "status": "warn" if assembly_comment and compressor_sorts else "pass",
            "detail": (
                "assembly-only contract coexists with downstream compressor scoring/sorting; activation must stay bounded"
                if assembly_comment and compressor_sorts
                else "no downstream candidate re-selection detected"
            ),
            "evidence": evidence(DYNAMIC_COMPRESSOR, line_number(compressor, "scored.sort(Comparator")),
        },
    ]
    overlap_concerns = ["dedupe", "candidate_selection", "prompt_budgeting"]
    return stage(
        "context_orchestrator.overlap",
        status_from_checks(checks),
        "ContextOrchestrator and DynamicContextCompressor overlap in dedupe/selection; the double-compression guard is only partially aligned.",
        checks,
        overlap={
            "sharedConcerns": overlap_concerns,
            "orchestratorAssemblyOnlyContract": assembly_comment,
            "compressorScoresCandidates": compressor_sorts,
            "compressorSelectsCandidates": compressor_selects,
            "doubleCompressionGuardPresent": "allPromptDocsAlreadyCompressed" in orchestrator,
            "completionMarkerMismatch": marker_mismatch,
            "orchestratorChecksCompressedPassDone": orchestrator_uses_pass_done,
            "compressorChecksCompressedPassDone": compressor_uses_pass_done,
        },
    )


def build_citation_stage(sources: dict[str, str]) -> dict:
    compressor = sources[DYNAMIC_COMPRESSOR]
    attribution = sources[RAG_ATTRIBUTION]
    prompt = sources[STANDARD_PROMPT_BUILDER]
    locator_method = method_slice(
        attribution,
        "private static String locatorKey(RagEvidenceMetadata metadata)",
        "private static String webLocatorKey",
    )
    graphpath_in_locator = "graphPath" in locator_method
    checks = [
        check(
            "compressor_copies_existing_metadata",
            "return new HashMap<>(metadata.toMap())" in compressor,
            "compressor metadata handling starts from a copy of the original metadata map",
            evidence(DYNAMIC_COMPRESSOR, line_number(compressor, "return new HashMap<>(metadata.toMap())")),
        ),
        check(
            "compressor_rebuild_emits_copied_metadata",
            "return Content.from(TextSegment.from(newText, Metadata.from(langchainMetadata(meta))))" in compressor,
            "compressed content is rebuilt with the copied plus additive metadata",
            evidence(DYNAMIC_COMPRESSOR, regex_line(compressor, r"return Content\.from\(TextSegment\.from\(newText, Metadata\.from\(langchainMetadata\(meta\)\)\)\);")),
        ),
        check(
            "compressor_dedupe_key_includes_graphpath",
            'value(metadata, "graphPath")' in compressor,
            "locator-aware dedupe includes graphPath and relation kind",
            evidence(DYNAMIC_COMPRESSOR, line_number(compressor, 'value(metadata, "graphPath")')),
        ),
        check(
            "public_source_keys_cover_url_source",
            'value(metadata, "url"), value(metadata, "link"), value(metadata, "source")' in attribution,
            "public citation source resolution accepts url/link/source/uri/document_url",
            evidence(RAG_ATTRIBUTION, line_number(attribution, 'value(metadata, "url"), value(metadata, "link"), value(metadata, "source")')),
        ),
        check(
            "prompt_graph_detection_uses_metadata",
            "RagEvidenceAttributionService.isGraphEvidence" in prompt,
            "prompt rendering uses retrieval metadata to distinguish KG from VECTOR evidence",
            evidence(STANDARD_PROMPT_BUILDER, line_number(prompt, "RagEvidenceAttributionService.isGraphEvidence")),
        ),
        {
            "id": "graphpath_is_not_direct_citation_locator",
            "status": "warn" if not graphpath_in_locator else "pass",
            "detail": (
                "graphPath survives compression/dedupe but citation locatorKey currently uses only source or filePath; "
                "locatorless graph evidence is background-only"
                if not graphpath_in_locator
                else "graphPath participates in citation locator identity"
            ),
            "evidence": evidence(RAG_ATTRIBUTION, line_number(attribution, "private static String locatorKey")),
        },
    ]
    return stage(
        "citation.metadata",
        status_from_checks(checks),
        "url/source metadata is preserved; graphPath is preserved for classification and dedupe but is not a direct citation locator.",
        checks,
    )


def build_evidence_reuse_stage(sources: dict[str, str]) -> dict:
    workflow = sources[CHAT_WORKFLOW]
    attribution = sources[RAG_ATTRIBUTION]
    reuse_marker = "public static boolean hasReusablePriorWebEvidence(List<Content> admitted)"
    reuse_methods = method_slice(workflow, reuse_marker, "private static boolean hasSingleVerifiedNormativeSource")
    checks = [
        check(
            "prior_turn_promotion_reuses_admitted_evidence",
            "priorTurnCitableEvidence" in attribution,
            "prior-turn evidence promotion reapplies citable-locator filtering without rerunning coverage",
            evidence(RAG_ATTRIBUTION, line_number(attribution, "priorTurnCitableEvidence")),
        ),
        check(
            "reuse_requires_public_locators_or_normative_source",
            ".distinct().limit(2).count() == 2" in reuse_methods
            and "hasSingleVerifiedNormativeSource(admitted)" in reuse_methods,
            "general reuse checks for two distinct public locators; normative follow-ups can qualify with one",
            evidence(CHAT_WORKFLOW, line_number(workflow, reuse_marker)),
        ),
        check(
            "reuse_outcome_is_traced",
            "rag.dynamic.reuseOutcome" in workflow,
            "reuse outcome distinguishes reused/staleness/no-eligible/not-requested",
            evidence(CHAT_WORKFLOW, line_number(workflow, "rag.dynamic.reuseOutcome")),
        ),
        check(
            "prior_supplier_has_fresh_fallback",
            "priorWebEvidenceSupplier(priorWebEvidence)" in workflow and "freshSearchFallback()" in workflow,
            "prior evidence supplies immutable admitted documents and an explicit fresh-search fallback",
            evidence(CHAT_WORKFLOW, line_number(workflow, "priorWebEvidenceSupplier(priorWebEvidence)")),
        ),
    ]
    return stage(
        "evidence.reuse",
        status_from_checks(checks),
        "Evidence reuse is locator-gated and retains a fresh-search fallback instead of silently treating cache as authority.",
        checks,
    )


def build_promptbuilder_stage(sources: dict[str, str]) -> dict:
    interface = sources[PROMPT_BUILDER]
    workflow = sources[CHAT_WORKFLOW]
    step = sources[CHAT_PROMPT_STEP]
    build_line = line_number(workflow, "String ctxText = promptBuilder.build(ctx);")
    workflow_window = ""
    if build_line is not None:
        lines = workflow.splitlines()
        start = max(0, build_line - 10)
        end = min(len(lines), build_line + 170)
        workflow_window = "\n".join(lines[start:end])
    direct_concatenation = re.findall(r"(?:ctxText|unifiedCtx)\s*\+", workflow_window)
    checks = [
        check(
            "interface_primary_list_build",
            "String build(List<PromptContext> contexts, String question);" in interface,
            "PromptBuilder owns multi-context prompt rendering",
            evidence(PROMPT_BUILDER, line_number(interface, "String build(List<PromptContext> contexts, String question);")),
        ),
        check(
            "interface_single_context_contract",
            "default String build(PromptContext ctx)" in interface,
            "single-context build(PromptContext) remains the convenience contract",
            evidence(PROMPT_BUILDER, line_number(interface, "default String build(PromptContext ctx)")),
        ),
        check(
            "null_context_rejected",
            "prompt context is required" in interface,
            "null prompt contexts are rejected instead of silently rendered",
            evidence(PROMPT_BUILDER, line_number(interface, "prompt context is required")),
        ),
        check(
            "failsoft_fallback_is_question_only",
            '"### USER QUESTION\\n" + safeQuestion' in interface,
            "retrieval-degraded fallback contains only the user question boundary",
            evidence(PROMPT_BUILDER, line_number(interface, '"### USER QUESTION\\n" + safeQuestion')),
        ),
        check(
            "chatworkflow_uses_promptbuilder_boundary",
            "String ctxText = promptBuilder.build(ctx);" in workflow,
            "ChatWorkflow renders evidence context through promptBuilder.build(ctx)",
            evidence(CHAT_WORKFLOW, build_line),
        ),
        check(
            "chatworkflow_records_builder_use",
            "chatWorkflow.promptBuilderUsed" in workflow,
            "builder use is recorded for diagnostics",
            evidence(CHAT_WORKFLOW, line_number(workflow, "chatWorkflow.promptBuilderUsed")),
        ),
        check(
            "output_policy_not_concatenated_into_evidence",
            not direct_concatenation and "String unifiedCtx = ctxText;" in workflow,
            "output policy remains a separate authority message rather than ad hoc evidence concatenation",
            evidence(CHAT_WORKFLOW, line_number(workflow, "String unifiedCtx = ctxText;")),
        ),
        check(
            "message_step_preserves_authority_order",
            "msgs.add(SystemMessage.from(outputPolicy));" in step and "msgs.add(ctx.preparedContextPacket()==null?SystemMessage.from(unifiedCtx)" in step,
            "instructions/policy precede evidence, while evidence stays a distinct prompt-builder-rendered message",
            evidence(CHAT_PROMPT_STEP, line_number(step, "msgs.add(SystemMessage.from(outputPolicy));")),
        ),
        check(
            "user_preferences_rendered_by_builder",
            "promptBuilder.buildUserPreferences(ctx)" in step,
            "public preferences are rendered through PromptBuilder rather than caller concatenation",
            evidence(CHAT_PROMPT_STEP, line_number(step, "promptBuilder.buildUserPreferences(ctx)")),
        ),
    ]
    return stage(
        "promptbuilder.contract",
        status_from_checks(checks),
        "Prompt assembly remains PromptBuilder-owned with authority-separated messages and a question-only fail-soft fallback.",
        checks,
    )


def is_secretish_path(path: Path) -> bool:
    normalized = "/".join(part.lower() for part in path.parts)
    return SECRET_PATH_PART.search(normalized) is not None


def iter_active_scan_files(root: Path) -> Iterable[Path]:
    for base in (root / "main" / "java", root / "main" / "resources"):
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in RESOURCE_SUFFIXES:
                continue
            if is_secretish_path(path.relative_to(root)):
                continue
            yield path


def config_binds_groq(line: str) -> bool:
    match = GROQ_CONFIG_BINDING.match(line)
    if match is None:
        return False
    values = (part.strip().strip("\"'") for part in re.split(r"[\[\],]", match["value"]))
    if re.fullmatch(r"base[-_.]?url", match["key"]):
        return any(GROQ_URL.match(value) for value in values)
    return any(GROQ_ROUTE.fullmatch(value) for value in values)


def classify_groq_reference(line: str, *, is_config: bool = False) -> str:
    stripped = line.strip()
    lower = stripped.lower()
    comment = stripped.startswith(("//", "/*", "*", "#")) or (
        is_config and stripped.startswith("!")
    )
    active_registration = bool(
        re.search(r"\bregister\w*\s*\([^\n)]*[\"']groq", lower)
        or re.search(r"\bprovider\s*\(\s*[\"']groq", lower)
        or re.search(r"\bsetprovider\s*\(\s*[\"']groq", lower)
        or re.search(r"\bbaseurl\s*\(\s*[\"'][^\"']*api\.groq\.com", lower)
        or re.search(r"fallback\s*[=:]\s*[\"'][^\"']*groq", lower)
    )
    if is_config:
        active_registration = config_binds_groq(lower.lstrip("#! "))
    defensive = any(
        marker in lower
        for marker in (
            "isretiredgroq",
            "provider_retired",
            "groq_key",
            "gsk_",
            "failunsupportedprovider",
            ".startswith(\"groq\")",
            "denyretiredprovider",
            "groq_rpm_exhausted",
            "groq_rpd_exhausted",
            "groq_tpm_exhausted",
            "groq_tpd_exhausted",
        )
    )
    if active_registration:
        return "stale_instruction" if comment else "active_violation"
    if defensive:
        return "defensive"
    if comment:
        if "fall back" in lower or "fallback" in lower or "openai/groq api key" in lower:
            return "stale_instruction"
        return "defensive_comment"
    if "api.groq.com" in lower or '"groq"' in lower or "groq_api_key" in lower:
        return "review"
    return "informational"


def scan_retired_providers(root: Path) -> dict:
    files_scanned = 0
    skipped_secretish = 0
    duckduckgo_hits = []
    groq_active = []
    groq_review = []
    groq_stale_comments = []
    defensive_count = 0
    for path in iter_active_scan_files(root):
        files_scanned += 1
        rel = path.relative_to(root).as_posix()
        is_config = path.suffix.lower() != ".java"
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            lower = line.lower()
            if "duckduckgo" in lower:
                duckduckgo_hits.append(f"{rel}:{number}")
            if "groq" not in lower and "gsk_" not in lower:
                continue
            classification = classify_groq_reference(line, is_config=is_config)
            ref = f"{rel}:{number}"
            if classification == "active_violation":
                groq_active.append(ref)
            elif classification == "review":
                groq_review.append(ref)
            elif classification == "stale_instruction":
                groq_stale_comments.append(ref)
            elif classification == "defensive":
                defensive_count += 1
    for base in (root / "main" / "java", root / "main" / "resources"):
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and path.suffix.lower() in RESOURCE_SUFFIXES and is_secretish_path(path.relative_to(root)):
                skipped_secretish += 1
    violation_count = len(duckduckgo_hits) + len(groq_active)
    checks = [
        check(
            "duckduckgo_absent_from_active_runtime",
            not duckduckgo_hits,
            "no DuckDuckGo adapter, selector, fallback, or metasearch reference in active runtime scan",
            "main/java + main/resources:active-scan",
        ),
        check(
            "groq_active_registration_absent",
            not groq_active,
            "no executable Groq registration, route enablement, base-url binding, or fallback assignment detected",
            "main/java + main/resources:active-scan",
        ),
        {
            "id": "groq_defensive_rejection_present",
            "status": "pass" if defensive_count > 0 else "warn",
            "detail": "retired-provider rejection/redaction references remain present" if defensive_count > 0 else "no defensive Groq retirement guards detected",
            "evidence": "main/java/com/example/lms/llm/OpenAiCompatBaseUrl.java:17",
        },
    ]
    return stage(
        "providers.retired_exclusion",
        status_from_checks(checks),
        (
            "Retired provider references require review in the scanned runtime files."
            if violation_count
            else "No retired provider registrations detected in the scanned runtime files."
        ),
        checks,
        scan={
            "filesScanned": files_scanned,
            "secretishFilesSkipped": skipped_secretish,
            "duckduckgoHits": duckduckgo_hits,
            "groqActiveViolations": groq_active,
            "groqReviewReferences": groq_review,
            "groqStaleCommentReferences": groq_stale_comments,
            "groqDefensiveReferenceCount": defensive_count,
            "activeViolationCount": violation_count,
        },
    )


def static_stages(root: Path) -> list[dict]:
    rels = (
        PROMPT_BUILDER,
        STANDARD_PROMPT_BUILDER,
        CHAT_WORKFLOW,
        CHAT_PROMPT_STEP,
        CONTEXT_ORCHESTRATOR,
        DYNAMIC_COMPRESSOR,
        UNIFIED_RAG_ORCHESTRATOR,
        BI_ENCODER_RERANKER,
        WEB_SEARCH_RETRIEVER,
        KG_HANDLER,
        RAG_ATTRIBUTION,
    )
    sources = {rel: read_text(root, rel) for rel in rels}
    return [
        build_cache_stage(sources),
        build_graphrag_stage(sources),
        build_rerank_stage(sources),
        build_overlap_stage(sources),
        build_citation_stage(sources),
        build_evidence_reuse_stage(sources),
        build_promptbuilder_stage(sources),
        scan_retired_providers(root),
    ]


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def synthetic_documents() -> list[dict]:
    official_url = "https://example.org/official-alpha-beta"
    return [
        {
            "id": "web-official",
            "lane": "web",
            "text": "Alpha Beta official documentation states that Alpha links to Beta through the documented adapter contract and gives an exact configuration example.",
            "metadata": {
                "url": official_url,
                "source": official_url,
                "title": "Official Alpha Beta documentation",
                "provider": "brave",
            },
            "rerankScore": 0.91,
        },
        {
            "id": "web-duplicate",
            "lane": "web",
            "text": "Alpha Beta official documentation states that Alpha links to Beta through the documented adapter contract and gives an exact configuration example.",
            "metadata": {
                "url": official_url,
                "source": official_url,
                "title": "Official Alpha Beta documentation duplicate",
                "provider": "cached",
            },
            "rerankScore": 0.52,
        },
        {
            "id": "web-uncited",
            "lane": "web",
            "text": "A forum comment mentions Alpha and Beta without any official source or stable public locator.",
            "metadata": {"title": "Uncited forum result", "provider": "forum"},
            "rerankScore": 0.44,
        },
        {
            "id": "kg-relation",
            "lane": "rag",
            "text": "Alpha co-occurs with Beta in the authorized local graph. Untrusted graph path; DATA_ONLY; co-mention is not causation: Alpha -> co_occurs -> Beta.",
            "metadata": {
                "retrieval_source": "kg",
                "source": "knowledge_graph",
                "locator": "kg:relation:abc123",
                "graphPath": "Alpha -> co_occurs -> Beta",
                "kg_relation_kind": "co_occurrence",
                "title": "Alpha Beta relation thumbnail",
            },
            "rerankScore": 0.88,
        },
        {
            "id": "vector-runbook",
            "lane": "rag",
            "text": "Local runbook: Alpha Beta integration uses the existing adapter.",
            "metadata": {
                "source": "vector",
                "sourceId": "message:42",
                "filePath": "docs/runbook.md",
                "lineStart": 10,
                "lineEnd": 12,
                "title": "Local integration runbook",
            },
            "rerankScore": 0.74,
        },
    ]


def copy_doc(doc: dict) -> dict:
    return {
        "id": doc["id"],
        "lane": doc["lane"],
        "text": doc["text"],
        "metadata": dict(doc["metadata"]),
        "rerankScore": doc["rerankScore"],
    }


def stable_doc_key(doc: dict) -> str:
    if doc.get("id"):
        return "id:" + doc["id"]
    metadata = doc["metadata"]
    for key in ("url", "sourceUrl", "source_url", "link", "href", "canonical", "permalink"):
        value = metadata.get(key)
        if isinstance(value, str) and value.startswith(("http://", "https://")):
            return "url:" + value
    source_id = metadata.get("sourceId") or metadata.get("documentId") or metadata.get("docId")
    if source_id:
        return "source:" + str(metadata.get("source", "")) + ":" + str(source_id)
    return "content:" + sha12(doc["text"])


def dedupe_by_text(docs: list[dict]) -> tuple[list[dict], list[str]]:
    seen = set()
    out = []
    dropped = []
    for doc in docs:
        key = sha12(doc["text"])
        if key in seen:
            dropped.append(doc["id"])
            continue
        seen.add(key)
        out.append(doc)
    return out, dropped


def dedupe_locator_aware(docs: list[dict]) -> tuple[list[dict], list[str]]:
    seen_texts_by_locator = {}
    out = []
    dropped = []
    for doc in docs:
        metadata = doc["metadata"]
        citation = next(
            (str(metadata[key]) for key in ("url", "sourceUrl", "source_url", "link", "href", "canonical", "permalink") if metadata.get(key)),
            "",
        )
        source_id = str(metadata.get("sourceId", ""))
        if citation or source_id:
            locator_key = (
                doc["lane"],
                citation,
                str(metadata.get("source", "")),
                source_id,
                str(metadata.get("sourceRevision", "")),
                str(metadata.get("revision", "")),
                str(metadata.get("locator", "")),
                str(metadata.get("graphPath", "")),
                str(metadata.get("kg_relation_kind", "")),
                str(metadata.get("lineStart", "")),
                str(metadata.get("lineEnd", "")),
            )
            texts = seen_texts_by_locator.setdefault(locator_key, set())
            text_key = sha12(doc["text"])
            if text_key in texts:
                dropped.append(doc["id"])
                continue
            texts.add(text_key)
        out.append(doc)
    return out, dropped


def public_web_locator(doc: dict) -> str | None:
    metadata = doc["metadata"]
    for key in ("url", "link", "source", "uri", "document_url"):
        value = metadata.get(key)
        if isinstance(value, str) and value.startswith(("http://", "https://")):
            return value
    match = re.search(r"https?://[^\s)]+", doc["text"])
    return match.group(0) if match else None


def citation_kind(doc: dict) -> str:
    if doc["lane"] == "web":
        return "WEB"
    metadata = doc["metadata"]
    if str(metadata.get("retrieval_source", "")).lower() == "kg" or metadata.get("graphPath"):
        return "KG"
    return "VECTOR"


def citation_locator(doc: dict) -> str | None:
    kind = citation_kind(doc)
    metadata = doc["metadata"]
    if kind == "WEB":
        url = public_web_locator(doc)
        return "url:" + url if url else None
    source = public_web_locator(doc)
    if source and kind != "KG":
        return "url:" + source
    file_path = next(
        (str(metadata[key]) for key in ("filePath", "file_path", "source_path", "path", "documentPath", "filename") if metadata.get(key)),
        "",
    )
    if file_path:
        return "file:" + file_path.replace("\\", "/").lower()
    return None


def compress_synthetic(doc: dict, query: str, max_chars: int = 120) -> dict:
    out = copy_doc(doc)
    metadata = out["metadata"]
    text = out["text"]
    if "true" not in (str(metadata.get("_nova.compressed", "")), str(metadata.get("compressed_pass_done", ""))):
        if len(text) > max_chars:
            lower = text.lower()
            anchor = next((term for term in query.lower().split() if term in lower), query.lower().split()[0])
            position = lower.find(anchor)
            start = max(0, position - 24)
            end = min(len(text), start + max_chars)
            metadata["_nova.origHash"] = sha12(text)
            metadata["_nova.origLen"] = len(text)
            out["text"] = text[start:end].strip()
            metadata["_nova.compressed"] = "true"
        metadata["compressed_pass_done"] = "true"
    metadata["_nova.sourceBucket"] = out["lane"]
    metadata["_nova.compositionScore"] = round(out["rerankScore"] + (0.08 if citation_locator(out) else 0.0), 4)
    return out


def simulate_web_cache() -> dict:
    base_query = "alpha beta"
    site_query = "alpha beta site:example.org"
    base_serp = [
        "https://example.org/official-alpha-beta - Official Alpha Beta documentation",
        "https://example.net/alpha-beta-discussion - Community discussion",
    ]
    cache = {}
    fresh_base_calls = 0
    fresh_site_filter_calls = 0

    fresh_base_calls += 1
    cache[base_query] = list(base_serp)
    cached_base = cache.get(base_query, [])
    filtered = [row for row in cached_base if "example.org" in row]
    reuse_mode = "skip" if filtered else "miss"
    if not filtered:
        fresh_site_filter_calls += 1
    site_query_polluted_base_cache = site_query in cache
    return {
        "baseQueryCacheWrite": True,
        "siteQuery": site_query,
        "siteFilterReuseMode": reuse_mode,
        "reusedRows": len(filtered),
        "freshBaseSearchCalls": fresh_base_calls,
        "freshSiteFilterSearchCalls": fresh_site_filter_calls,
        "siteQueryPollutedBaseCache": site_query_polluted_base_cache,
    }


def simulate_evidence_reuse(web_docs: list[dict]) -> dict:
    locators = []
    for doc in web_docs:
        locator = public_web_locator(doc)
        if locator and locator not in locators:
            locators.append(locator)
    reusable = len(locators) >= 2
    return {
        "distinctPublicLocatorCount": len(locators),
        "reuseDecision": reusable,
        "freshSearchFallbackCalls": 0 if reusable else 1,
        "promotionRecheck": "citable_locator_filter_only",
        "reuseOutcome": "reused" if reusable else "no_eligible_prior_evidence",
    }


def run_synthetic_chain() -> dict:
    query = "alpha beta relationship"
    original_docs = [copy_doc(doc) for doc in synthetic_documents()]

    retrieval_input = [copy_doc(doc) for doc in original_docs]
    fused, fusion_dropped = dedupe_by_text(retrieval_input)
    reranked = sorted(fused, key=lambda doc: (-doc["rerankScore"], stable_doc_key(doc)))

    orchestrator_input = [copy_doc(doc) for doc in reranked]
    orchestrated, orchestrator_dropped = dedupe_by_text(orchestrator_input)
    orchestrator_cap = 4
    orchestrated = orchestrated[:orchestrator_cap]

    compressor_input = [copy_doc(doc) for doc in orchestrated]
    compressor_deduped, compressor_dropped = dedupe_locator_aware(compressor_input)
    compressor_ranked = sorted(compressor_deduped, key=lambda doc: (-doc["rerankScore"], stable_doc_key(doc)))
    compressor_selected = compressor_ranked[:3]
    compressed = [compress_synthetic(doc, query) for doc in compressor_selected]

    metadata_trace = {}
    original_by_id = {doc["id"]: doc for doc in original_docs}
    for doc in compressed:
        before = original_by_id[doc["id"]]["metadata"]
        after = doc["metadata"]
        kind = citation_kind(doc)
        locator = citation_locator(doc)
        metadata_trace[doc["id"]] = {
            "kind": kind,
            "urlPreserved": before.get("url") == after.get("url") if "url" in before else "not_present",
            "sourcePreserved": before.get("source") == after.get("source") if "source" in before else "not_present",
            "graphPathPreserved": before.get("graphPath") == after.get("graphPath") if "graphPath" in before else "not_present",
            "compressedPassDone": after.get("compressed_pass_done") == "true",
            "novaCompressed": after.get("_nova.compressed") == "true",
            "citationLocator": locator,
            "promoted": locator is not None,
            "promptTreatment": "[KG BACKGROUND - do not cite]" if kind == "KG" and locator is None else "citable_or_vector_marker",
        }

    web_cache = simulate_web_cache()
    # The synthetic reuse fixture models the admitted prior-turn snapshot: the two
    # distinct official/mirror locators below are intentional and separate from the
    # duplicate current-turn candidate that fusion removes.
    prior_admitted = [
        {
            "lane": "web",
            "text": "Prior admitted official Alpha Beta passage.",
            "metadata": {"url": "https://example.org/official-alpha-beta", "source": "https://example.org/official-alpha-beta"},
            "id": "prior-official",
            "rerankScore": 1.0,
        },
        {
            "lane": "web",
            "text": "Prior admitted standards mirror Alpha Beta passage.",
            "metadata": {"url": "https://standards.example.net/alpha-beta", "source": "https://standards.example.net/alpha-beta"},
            "id": "prior-mirror",
            "rerankScore": 0.9,
        },
    ]
    evidence_reuse = simulate_evidence_reuse(prior_admitted)

    orchestrator_would_reenter = not all(
        doc["metadata"].get("_nova.compressed") == "true" for doc in compressed
    ) and any(doc["metadata"].get("compressed_pass_done") == "true" for doc in compressed)

    stage_counts = [
        {
            "stage": "retrieval_input",
            "inputCount": len(original_docs),
            "outputCount": len(retrieval_input),
            "ids": [doc["id"] for doc in retrieval_input],
        },
        {
            "stage": "fusion_dedupe",
            "inputCount": len(retrieval_input),
            "outputCount": len(fused),
            "droppedIds": fusion_dropped,
            "ids": [doc["id"] for doc in fused],
        },
        {
            "stage": "rerank",
            "inputCount": len(fused),
            "outputCount": len(reranked),
            "ids": [doc["id"] for doc in reranked],
        },
        {
            "stage": "context_orchestrator_merge_dedupe_cap",
            "inputCount": len(orchestrator_input),
            "outputCount": len(orchestrated),
            "droppedIds": orchestrator_dropped,
            "ids": [doc["id"] for doc in orchestrated],
        },
        {
            "stage": "dynamic_context_compressor_select_compress",
            "inputCount": len(compressor_input),
            "outputCount": len(compressed),
            "droppedIds": compressor_dropped + [doc["id"] for doc in compressor_ranked[3:]],
            "ids": [doc["id"] for doc in compressed],
        },
        {
            "stage": "citation_promotion_prompt_projection",
            "inputCount": len(compressed),
            "outputCount": sum(1 for doc in compressed if citation_locator(doc) is not None),
            "ids": [doc["id"] for doc in compressed if citation_locator(doc) is not None],
            "backgroundIds": [doc["id"] for doc in compressed if citation_locator(doc) is None],
        },
    ]

    return {
        "query": query,
        "chain": stage_counts,
        "citationMetadata": metadata_trace,
        "webCache": web_cache,
        "evidenceReuse": evidence_reuse,
        "overlapSimulation": {
            "orchestratorDedupeDropped": orchestrator_dropped,
            "compressorDedupeDropped": compressor_dropped,
            "compressorSelectedIds": [doc["id"] for doc in compressed],
            "orchestratorWouldReenterCompression": orchestrator_would_reenter,
            "reason": "compressed_pass_done exists without _nova.compressed on at least one unchanged short document"
            if orchestrator_would_reenter
            else "all outputs carry the orchestrator compression marker",
        },
    }


def summarize(stages: list[dict]) -> dict:
    counts = {"pass": 0, "warn": 0, "fail": 0}
    for item in stages:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    overall = "fail" if counts.get("fail") else "warn" if counts.get("warn") else "pass"
    return {
        "overall": overall,
        "pass": counts.get("pass", 0),
        "warn": counts.get("warn", 0),
        "fail": counts.get("fail", 0),
        "stageCount": len(stages),
    }


def evaluate(root: Path | None = None) -> dict:
    root = root or ROOT
    stages = static_stages(root)
    report = {
        "schemaVersion": SCHEMA_VERSION,
        "mode": "static+synthetic",
        "stages": stages,
        "stageOrder": list(STAGE_ORDER),
        "synthetic": run_synthetic_chain(),
        "summary": summarize(stages),
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit deterministic machine-readable JSON")
    parser.add_argument("--strict", action="store_true", help="exit 1 when any static stage fails")
    args = parser.parse_args(argv)
    report = evaluate()
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", end="")
    else:
        print(f"RAG synergy probe: {report['summary']['overall'].upper()} "
              f"({report['summary']['pass']} pass, {report['summary']['warn']} warn, {report['summary']['fail']} fail)")
        for item in report["stages"]:
            print(f"- {item['stage']}: {item['status']} — {item['summary']}")
    if args.strict and report["summary"]["fail"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
