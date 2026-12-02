"""Read-only assist for the Codex answer/search/export/lineage contract.

Scanner: scripts/pair_brief_assist.py (pin / cover / diff-forbid via spec.json).
Extra commands: scope, hypothesis, product-gate, verify-plan, hold,
mojibake-scan, session-hash, audit-levels.
Stdlib only. No network, Gradle, server, or product writes.
Exit 0 is a clean scan. It is not a product PASS.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pair_brief_assist as engine

SCHEMA = "awx.answer-search-export-lineage-assist.v1"
PACK = "var/devin-assist-answer-search-export-lineage-20261010"
DEFAULT_SPEC = PACK + "/spec.json"
HYPO_REL = PACK + "/hypothesis.json"
RED_REL = PACK + "/red-boundary.json"
HOLD_REL = PACK + "/hold.json"
JOURNAL_ROOT = "data/agent-handoff/codex-autonomy"

BOUNDARIES = (
    "wp1-broken-literals",
    "wp1-duplicate-heading-merge",
    "wp2-decision-vs-execution",
    "wp3-session-hash-binding",
    "wp3-commit-before-capture",
    "wp4-observation-levels",
    "not-reproduced",
)

PRODUCT = (
    # WP1 free-idea header
    "main/java/com/example/lms/service/rag/ProjectionMergeService.java",
    "main/java/com/example/lms/service/ChatWorkflow.java",
    # WP2 search decision/execution/evidence
    "main/java/com/example/lms/dto/ChatRequestDto.java",
    "main/java/com/example/lms/api/ChatRequestSettingsMerger.java",
    "main/java/com/example/lms/api/ChatApiController.java",
    "main/java/com/example/lms/gptsearch/dto/SearchMode.java",
    "main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java",
    "main/java/com/example/lms/service/rag/WebSearchRetriever.java",
    "main/java/com/example/lms/search/provider/HybridWebSearchProvider.java",
    "main/java/com/example/lms/service/web/BraveSearchService.java",
    "main/java/com/example/lms/service/NaverSearchService.java",
    "main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java",
    "main/java/com/example/lms/service/guard/CitationGate.java",
    "main/java/com/example/lms/service/rag/SelfAskSearchBudget.java",
    "main/java/com/example/lms/service/ChatWorkflowRequestTraceEnvelope.java",
    "main/resources/static/js/chat.js",
    # WP3 export fence + diagnostic ring binding
    "main/java/com/example/lms/api/ChatConversationExportSupport.java",
    "main/java/com/example/lms/api/ChatTraceSnapshotPointerPersister.java",
    "main/java/com/example/lms/trace/TraceSnapshotStore.java",
    "main/java/com/example/lms/trace/SafeRedactor.java",
    "main/java/com/example/lms/debug/DebugEventStore.java",
    "main/java/com/example/lms/service/ChatHistoryServiceImpl.java",
    "main/java/com/example/lms/service/understanding/UnderstandingCommitService.java",
    "main/java/com/example/lms/service/chat/ChatRunRegistry.java",
    "main/resources/static/js/chat-conversation-export.js",
    # WP4 lineage audit observation levels
    "main/java/com/example/lms/cfvm/DecisionTraceAspect.java",
    "main/java/com/example/lms/cfvm/DecisionEvidenceReconstructionValidator.java",
    "main/java/com/example/lms/llm/ModelRuntimeHealthTracker.java",
    "main/java/com/example/lms/search/TraceStore.java",
    "main/java/com/example/lms/trace/TraceContext.java",
)

SEAMS = (
    # WP1
    "src/test/java/com/example/lms/service/rag/ProjectionMergeServiceTest.java",
    "src/test/java/com/example/lms/service/ChatWorkflowProjectionMergeConfigTest.java",
    "src/test/java/com/example/lms/service/ChatWorkflowProjectionFinalFieldsTest.java",
    "src/test/java/com/example/lms/service/postprocess/FinalAnswerPostprocessIntegrityContractTest.java",
    # WP2
    "src/test/java/com/example/lms/api/ChatApiControllerAutoSearchDecisionTest.java",
    "src/test/java/com/example/lms/gptsearch/decision/SearchDecisionServiceTest.java",
    "src/test/java/com/example/lms/gptsearch/decision/SearchDecisionServiceArithmeticTest.java",
    "src/test/java/com/example/lms/api/ChatRequestSettingsMergerTest.java",
    "src/test/java/com/example/lms/service/NaverChatEvidenceChainTest.java",
    "src/test/java/com/example/lms/service/rag/WebSearchRetrieverTraceStandardizationTest.java",
    "src/test/java/com/example/lms/integration/handlers/AdaptiveWebSearchHandlerProviderTraceTest.java",
    "src/test/java/com/example/lms/service/ChatWorkflowFinalVerificationReleaseGateTest.java",
    "src/test/java/com/example/lms/service/rag/RagEvidenceAttributionServiceTest.java",
    "src/test/java/com/example/lms/service/guard/CitationGateTest.java",
    "src/test/java/com/example/lms/search/provider/HybridWebSearchProviderFailureClassContractTest.java",
    "src/test/java/com/example/lms/search/provider/HybridWebSearchProviderBoundedFallbackTest.java",
    "src/test/java/com/example/lms/search/provider/HybridWebSearchProviderAwaitEventRedactionTest.java",
    "src/test/java/com/example/lms/service/rag/SelfAskSearchBudgetTest.java",
    # WP3
    "src/chatUiTest/java/com/example/lms/api/ChatConversationExportContractTest.java",
    "src/test/js/chat-conversation-export.test.cjs",
    "src/test/java/com/example/lms/api/ChatTraceSnapshotPointerPersisterTest.java",
    "src/test/java/com/example/lms/api/ChatTraceMetaMessageRestorerTest.java",
    "src/test/java/com/example/lms/debug/DebugEventStoreCorrelationHashTest.java",
    "src/test/java/com/example/lms/service/chat/ChatRunRegistryTerminalIsolationTest.java",
    # WP4
    "src/test/java/com/example/lms/cfvm/DecisionEvidenceReconstructionValidatorTest.java",
    "src/test/java/com/example/lms/cfvm/DecisionTraceAspectRedactionContractTest.java",
    "src/test/java/com/example/lms/llm/ModelRuntimeRequestTimelineTest.java",
    "src/test/java/com/example/lms/llm/ModelRuntimeRequestTimelineWiringTest.java",
    "src/test/java/com/example/lms/trace/TraceContextConcurrencyTest.java",
)

FOREIGN = (
    "main/resources/static/assets",
    "main/resources/templates",
    "main/resources/plans",
    "main/resources/application",
    "main/java/com/example/lms/assist",
    ".agents",
    ".windsurf",
    ".grok",
    ".codeium",
    "scripts",
    "docs",
    "configs",
    "__patch_drop__",
    "var",
    "data",
    "app",
    "archives",
    "agent-prompts",
    "agents.md",
)

HOT = tuple(path.casefold() for path in PRODUCT + SEAMS)
PRODUCT_FOLDED = tuple(path.casefold() for path in PRODUCT)
SEAM_FOLDED = tuple(path.casefold() for path in SEAMS)

# Suspicious runs produced by UTF-8 source read under a wrong codepage:
# U+FFFD, .??. runs, .?. embedded inside a Hangul word, or Han ideographs
# spliced into Hangul text. A single trailing .?. on Korean prose is normal
# and intentionally not flagged.
MOJIBAKE = re.compile(
    "�|\\?{2}|[가-힯]\\?[가-힯]|[\u4e00-\u9fff][가-힯]|[가-힯][\u4e00-\u9fff]"
)

AUDIT_MARKERS = (
    "provider_response_without_attempt",
    "provider_attempt_missing",
    "final_response_missing",
    "decision_evidence_lineage_disagreement",
    "request_hash_mismatch",
    "options_hash_mismatch",
    "decision_lineage_missing",
    "no_decisions",
    "lineageMismatch",
    "SEARCH_TRACE",
    "final-response",
    "retrievalExecution",
    "responseObserved",
)
AUDIT_COUNTS = re.compile(
    r"checked(\d+)/attempts(\d+)/responses(\d+)/linked(\d+)/lineageMismatch(\d+)"
)
AUDIT_MAX_ROWS = 400
AUDIT_MAX_BYTES = 8_000_000


def base(command: str, status: str):
    return {
        "schemaVersion": SCHEMA,
        "command": command,
        "status": status,
        "productPass": False,
        "gradleRan": False,
        "networkUsed": False,
        "reclaim": False,
        "forceRelease": False,
    }


def emit(report):
    print(json.dumps(report, ensure_ascii=False, indent=2))


def norm(path: str) -> str:
    return str(path).replace("\\", "/").lstrip("./").casefold()


def path_hit(entry: str, hot: str) -> bool:
    ent = norm(entry)
    if ent == hot or ent.endswith("/" + hot):
        return True
    last = ent.rsplit("/", 1)[-1]
    if "." not in last and (hot == ent or hot.startswith(ent + "/")):
        return True
    return False


def read_json(path: Path):
    try:
        if path.is_symlink():
            raise engine.AssistError("symlink-refused")
        return json.loads(path.read_text(encoding="utf-8"))
    except engine.AssistError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise engine.AssistError("json-unreadable") from exc


def load_card(root: Path, rel: str):
    data = read_json(engine.under_root(root, rel))
    if not isinstance(data, dict) or data.get("schemaVersion") != SCHEMA:
        raise engine.AssistError("spec-schema")
    return data


def surface_kind(path: str):
    folded = norm(path)
    name = folded.rsplit("/", 1)[-1]
    if name in ("build.gradle.kts", "settings.gradle", "settings.gradle.kts",
                "build.gradle", "gradlew", "gradlew.bat"):
        return "gradle"
    for foreign in FOREIGN:
        if path_hit(folded, foreign) or folded.startswith(foreign + "/"):
            return "surface"
    return None


def cmd_scope(root: Path):
    overlaps = []
    journals = []
    foreign = []
    lock_root = root / "__patch_drop__" / "source-edit-locks"
    if lock_root.is_dir() and not lock_root.is_symlink():
        for child in sorted(lock_root.iterdir()):
            if not child.is_dir() or child.name == "waiters" or child.is_symlink():
                continue
            lease_path = child / "lease.json"
            if not lease_path.is_file() or lease_path.is_symlink():
                continue
            data = read_json(lease_path)
            if not isinstance(data, dict):
                raise engine.AssistError("json-unreadable")
            raw_paths = data.get("targetPaths") or []
            if not isinstance(raw_paths, list):
                raise engine.AssistError("json-unreadable")
            hits = []
            foreign_hits = []
            for item in raw_paths:
                if not isinstance(item, str):
                    continue
                hits.extend(hot for hot in HOT if path_hit(item, hot) and hot not in hits)
                foreign_hits.extend(
                    item_hot for item_hot in FOREIGN
                    if path_hit(item, item_hot) and item_hot not in foreign_hits
                )
            row = {
                "kind": "lease",
                "topic": data.get("topic"),
                "ownerId": data.get("ownerId"),
                "expiresAtUtc": data.get("expiresAtUtc"),
            }
            if hits:
                overlaps.append({**row, "paths": hits})
            if foreign_hits:
                foreign.append({**row, "paths": foreign_hits})
    journal_root = root / JOURNAL_ROOT
    if journal_root.is_dir() and not journal_root.is_symlink():
        for journal_path in sorted(journal_root.glob("*/journal.json")):
            if journal_path.is_symlink():
                continue
            try:
                if journal_path.stat().st_size > 2_000_000:
                    continue
                data = json.loads(journal_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict) or data.get("status") != "in_progress":
                continue
            scope = data.get("plannedScope")
            if not isinstance(scope, list) or not scope:
                continue
            hits = []
            foreign_hits = []
            for item in scope:
                if not isinstance(item, str):
                    continue
                hits.extend(hot for hot in HOT if path_hit(item, hot) and hot not in hits)
                foreign_hits.extend(
                    item_hot for item_hot in FOREIGN
                    if path_hit(item, item_hot) and item_hot not in foreign_hits
                )
            row = {"kind": "journal", "taskId": data.get("taskId"), "agent": data.get("agent")}
            if hits:
                journals.append({**row, "paths": hits})
            if foreign_hits:
                foreign.append({**row, "paths": foreign_hits})
    blocked = []
    for row in overlaps + journals:
        for item in row["paths"]:
            if item not in blocked:
                blocked.append(item)
    free = [item for item in HOT if item not in blocked]
    if overlaps or journals:
        status, code = "OVERLAP", 7
    else:
        status, code = "CLEAR", 0
    report = base("scope", status)
    report["leaseOverlaps"] = overlaps
    report["journalOverlaps"] = journals
    report["foreignSurfaces"] = foreign
    report["blockedPaths"] = blocked
    report["freePaths"] = free
    report["note"] = (
        "OVERLAP lists leased paths and in_progress plannedScope hits. "
        "OVERLAP means wait unless this session is that ownerId; do not force-release. "
        "foreignSurfaces are outside the brief. expiresAtUtc is the stored value. "
        "This command does not reclaim."
    )
    return report, code


def cmd_hypothesis(root: Path, rel: str):
    data = load_card(root, rel)
    items = data.get("items")
    if not isinstance(items, list):
        raise engine.AssistError("spec-shape")
    found = {}
    for item in items:
        if not isinstance(item, dict):
            raise engine.AssistError("spec-shape")
        item_id = item.get("id")
        status = item.get("status")
        if item_id not in BOUNDARIES or status not in ("PENDING", "ACTIVE", "CLOSED"):
            raise engine.AssistError("spec-shape")
        if item_id in found:
            raise engine.AssistError("spec-shape")
        found[item_id] = status
    if set(found) != set(BOUNDARIES):
        raise engine.AssistError("spec-shape")
    active = [item_id for item_id, status in found.items() if status == "ACTIVE"]
    if len(active) > 1:
        status, code = "HYPOTHESIS_SPREAD", 3
    elif len(active) == 1:
        status, code = "ONE_ACTIVE", 0
    else:
        status, code = "NONE", 0
    report = base("hypothesis", status)
    report["active"] = active
    report["note"] = (
        "At most one boundary hypothesis may be ACTIVE. "
        "not-reproduced means stop without a product patch. PENDING is not a failure."
    )
    return report, code


def red_pin(root: Path):
    path = root / RED_REL
    if not path.is_file():
        return None
    data = read_json(path)
    if not isinstance(data, dict) or data.get("schemaVersion") != SCHEMA:
        return None
    if data.get("status") != "RED_PINNED":
        return None
    boundary = data.get("boundary")
    allow = data.get("allowPaths")
    if boundary not in BOUNDARIES or not isinstance(allow, list) or not 1 <= len(allow) <= 4:
        return None
    cleaned = []
    for item in allow:
        if not isinstance(item, str):
            return None
        folded = norm(item)
        if folded not in PRODUCT_FOLDED:
            return None
        if folded in cleaned:
            return None
        cleaned.append(folded)
    return {"boundary": boundary, "allowPaths": cleaned}


def cmd_product_gate(root: Path, diff_text: str):
    kinds = []
    for _index, path, _text in engine.added_lines(diff_text):
        if not path:
            continue
        folded = norm(path)
        kind = surface_kind(folded)
        if kind is None and folded in SEAM_FOLDED:
            kind = "seam"
        elif kind is None and folded in PRODUCT_FOLDED:
            kind = "product"
        elif kind is None and (folded.startswith("src/test/") or folded.startswith("src/chatuitest/")):
            kind = "extra-test"
        elif kind is None and folded.startswith("main/"):
            kind = "extra-product"
        elif kind is None:
            kind = "other"
        kinds.append((kind, folded))
    pinned = red_pin(root)
    labels = {kind for kind, _path in kinds}
    product = [path for kind, path in kinds if kind == "product"]
    if "surface" in labels:
        status, code = "FORBIDDEN_SURFACE", 3
    elif "gradle" in labels:
        status, code = "GRADLE_LOCK", 3
    elif "extra-test" in labels:
        status, code = "EXTRA_TEST", 3
    elif "extra-product" in labels:
        status, code = "EXTRA_PRODUCT", 3
    elif product:
        if pinned is None:
            status, code = "PRODUCT_BEFORE_RED", 3
        elif pinned["boundary"] == "not-reproduced":
            status, code = "NO_PATCH", 3
        elif any(path not in pinned["allowPaths"] for path in product):
            status, code = "BOUNDARY_SPREAD", 3
        else:
            status, code = "PRODUCT_SCOPED", 0
    elif "seam" in labels:
        status, code = "SEAM_ONLY", 0
    elif kinds:
        status, code = "ASSIST_ONLY", 0
    else:
        status, code = "EMPTY", 2
    report = base("product-gate", status)
    report["productPaths"] = product
    report["red"] = {
        "pinned": pinned is not None,
        "boundary": None if pinned is None else pinned["boundary"],
    }
    report["note"] = (
        "SEAM_ONLY is the state before one failing fixture. "
        "RED_PINNED names one boundary and one to four product allowPaths. "
        "not-reproduced does not unlock a product edit. "
        "Product edit set is the WP manifest files only; anything outside is "
        "EXTRA_PRODUCT and means re-scope before touching it."
    )
    return report, code


def load_spec(root: Path, rel: str):
    data = read_json(engine.under_root(root, rel))
    if not isinstance(data, dict) or data.get("schemaVersion") != SCHEMA:
        raise engine.AssistError("spec-schema")
    return data


def cmd_verify_plan(root: Path, rel: str, contract: str | None):
    spec = load_spec(root, rel)
    contracts = spec.get("contracts")
    if not isinstance(contracts, dict) or not contracts:
        raise engine.AssistError("spec-shape")
    plan = []
    for name, body in contracts.items():
        if contract and name != contract:
            continue
        if not isinstance(body, dict):
            raise engine.AssistError("spec-shape")
        steps = body.get("acceptance")
        if not isinstance(steps, list):
            continue
        for step in steps:
            if not isinstance(step, dict):
                raise engine.AssistError("spec-shape")
            step_id = step.get("id")
            command = step.get("command")
            if not isinstance(step_id, str) or not isinstance(command, str):
                raise engine.AssistError("spec-shape")
            plan.append({
                "contract": name,
                "id": step_id,
                "command": command,
                "manual": step.get("manual") is True,
            })
    if contract and contract not in contracts:
        raise engine.AssistError("contract-unknown")
    status, code = ("PLAN", 0) if plan else ("EMPTY", 2)
    report = base("verify-plan", status)
    report["steps"] = plan
    report["note"] = (
        "Ordered acceptance commands from the brief. Run them stepwise from the "
        "project root and record exit codes and real test counts. Zero tests is not PASS. "
        "manual:true steps are human/browser checks, not shell commands. "
        "This command does not execute them."
    )
    return report, code


def cmd_hold(root: Path, rel: str):
    data = load_card(root, rel)
    items = data.get("items")
    if not isinstance(items, list):
        raise engine.AssistError("spec-shape")
    allowed_status = {"OPEN", "RESOLVED", "WAIVED"}
    rows = []
    open_ids = []
    for item in items:
        if not isinstance(item, dict):
            raise engine.AssistError("spec-shape")
        item_id = item.get("id")
        status = item.get("status")
        if not isinstance(item_id, str) or status not in allowed_status:
            raise engine.AssistError("spec-shape")
        rows.append({"id": item_id, "status": status})
        if status == "OPEN":
            open_ids.append(item_id)
    status, code = ("OPEN", 4) if open_ids else ("CLEAN", 0)
    report = base("hold", status)
    report["items"] = rows
    report["openIds"] = open_ids
    report["note"] = (
        "OPEN hold items block a DONE claim, not independent mock/read checks. "
        "Record real resolutions only."
    )
    return report, code


def resolve_scan_path(root: Path, rel: str) -> Path:
    raw = Path(rel)
    if raw.is_absolute():
        engine.reject_name(raw.name)
        if raw.is_symlink():
            raise engine.AssistError("symlink-refused")
        return raw
    return engine.under_root(root, rel)


def cmd_mojibake_scan(root: Path, rel: str):
    path = resolve_scan_path(root, rel)
    data = engine.read_text(path)
    if data is None:
        raise engine.AssistError("file-missing")
    text = data.decode("utf-8", errors="replace")
    rows = []
    for index, line in enumerate(text.splitlines(), start=1):
        hits = MOJIBAKE.findall(line)
        if hits:
            rows.append({
                "line": index,
                "hits": len(hits),
                "sha12": engine.sha12_of(line.encode("utf-8", errors="replace")),
            })
    status, code = ("MOJIBAKE_FOUND", 3) if rows else ("CLEAN", 0)
    report = base("mojibake-scan", status)
    report["path"] = rel.replace("\\", "/")
    report["suspiciousLines"] = rows
    report["lineCount"] = len(rows)
    report["note"] = (
        "Line numbers + per-line sha12 only; literal content is never copied. "
        "A hit is a review signal for corrupted prompt literals/comments, "
        "not proof the runtime branch executed. Legitimate Korean text is "
        "expected to stay CLEAN. Remove only lines confirmed inside a RED path."
    )
    return report, code


def cmd_session_hash(sids):
    rows = []
    for sid in sids:
        if not isinstance(sid, str) or not sid or len(sid) > 200:
            raise engine.AssistError("bad-sid")
        rows.append({
            "sid": sid,
            "sha12": hashlib.sha256(sid.encode("utf-8")).hexdigest()[:12],
        })
    distinct = {row["sha12"] for row in rows}
    status, code = ("DISTINCT_BINDINGS", 3) if len(distinct) > 1 else ("SAME_BINDING", 0)
    report = base("session-hash", status)
    report["rows"] = rows
    report["note"] = (
        "SafeRedactor.hashValue contract = SHA-256 over UTF-8 bytes, first 12 hex. "
        "Confirmed offline: '622' -> fc47b34e36f4, 'chat-622' -> 84924260b868. "
        "Two representations of one session producing DISTINCT bindings is the "
        "WP3 ring defect; the fix is one canonical binding, not a hash edit."
    )
    return report, code


def cmd_audit_levels(root: Path, rel: str):
    path = resolve_scan_path(root, rel)
    if not path.is_file():
        raise engine.AssistError("log-missing")
    if path.stat().st_size > AUDIT_MAX_BYTES:
        raise engine.AssistError("file-too-large")
    text = path.read_text(encoding="utf-8", errors="replace")
    rows = []
    counts = []
    for index, line in enumerate(text.splitlines(), start=1):
        if len(rows) >= AUDIT_MAX_ROWS:
            break
        hits = [marker for marker in AUDIT_MARKERS if marker in line]
        if not hits:
            continue
        warn = [m for m in hits if m.endswith("_missing") or "without_attempt"
                in m or "mismatch" in m or "disagreement" in m or m == "no_decisions"]
        if "SEARCH_TRACE" in hits:
            level = "search-trace"
        elif "final-response" in hits:
            level = "pipeline-final"
        elif warn:
            level = "audit-warn"
        else:
            level = "audit-info"
        rows.append({"line": index, "level": level, "markers": hits})
        m = AUDIT_COUNTS.search(line)
        if m:
            counts.append({
                "line": index,
                "checked": int(m.group(1)),
                "attempts": int(m.group(2)),
                "responses": int(m.group(3)),
                "linked": int(m.group(4)),
                "lineageMismatch": int(m.group(5)),
            })
    status, code = ("OBSERVED", 0) if rows else ("NO_MARKERS", 4)
    report = base("audit-levels", status)
    report["path"] = rel.replace("\\", "/")
    report["rows"] = rows
    report["lineageCounts"] = counts
    report["note"] = (
        "Marker names + bounded counts only; raw request/prompt text is never "
        "printed. responses>0 with attempts==0 is the WP4 observation-level "
        "signature (application/client observed, provider receipt not_observed) - "
        "a semantic mismatch in the auditor, not proof of a broken trace."
    )
    return report, code


def read_diff(path: Path) -> str:
    engine.reject_name(path.name)
    if path.is_symlink() or not path.is_file():
        raise engine.AssistError("diff-missing")
    if path.stat().st_size > engine.MAX_BYTES:
        raise engine.AssistError("file-too-large")
    return path.read_text(encoding="utf-8", errors="replace")


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        emit({"schemaVersion": SCHEMA, "status": "error", "reason": "usage", "productPass": False})
        return 2
    cmd = args[0]
    if cmd in ("pin", "cover", "diff-forbid"):
        engine.SCHEMA = SCHEMA
        if "--spec" not in args:
            args = [cmd, "--spec", DEFAULT_SPEC, *args[1:]]
        return engine.main(args)
    parser = argparse.ArgumentParser(
        description="Codex answer/search/export/lineage contract assist")
    sub = parser.add_subparsers(dest="cmd")

    def add_root(command):
        command.add_argument("--root", default=".")
        return command

    add_root(sub.add_parser("scope"))
    hypo = add_root(sub.add_parser("hypothesis"))
    hypo.add_argument("--file", default=HYPO_REL)
    gate = add_root(sub.add_parser("product-gate"))
    gate.add_argument("--diff", required=True)
    plan = add_root(sub.add_parser("verify-plan"))
    plan.add_argument("--spec", default=DEFAULT_SPEC)
    plan.add_argument("--contract", default=None)
    hold = add_root(sub.add_parser("hold"))
    hold.add_argument("--file", default=HOLD_REL)
    moji = add_root(sub.add_parser("mojibake-scan"))
    moji.add_argument("--file", default="main/java/com/example/lms/service/ChatWorkflow.java")
    shash = sub.add_parser("session-hash")
    shash.add_argument("--sid", action="append", required=True)
    audit = add_root(sub.add_parser("audit-levels"))
    audit.add_argument("--log", required=True)
    parsed = parser.parse_args(args)
    known = ("scope", "hypothesis", "product-gate", "verify-plan", "hold",
             "mojibake-scan", "session-hash", "audit-levels")
    if parsed.cmd not in known:
        emit({"schemaVersion": SCHEMA, "status": "error", "reason": "usage", "productPass": False})
        return 2
    try:
        root = Path(getattr(parsed, "root", ".")).resolve()
        if parsed.cmd == "scope":
            report, code = cmd_scope(root)
        elif parsed.cmd == "hypothesis":
            report, code = cmd_hypothesis(root, parsed.file)
        elif parsed.cmd == "verify-plan":
            report, code = cmd_verify_plan(root, parsed.spec, parsed.contract)
        elif parsed.cmd == "hold":
            report, code = cmd_hold(root, parsed.file)
        elif parsed.cmd == "mojibake-scan":
            report, code = cmd_mojibake_scan(root, parsed.file)
        elif parsed.cmd == "session-hash":
            report, code = cmd_session_hash(parsed.sid)
        elif parsed.cmd == "audit-levels":
            report, code = cmd_audit_levels(root, parsed.log)
        else:
            report, code = cmd_product_gate(root, read_diff(Path(parsed.diff)))
        emit(report)
        return code
    except engine.AssistError as exc:
        emit({
            "schemaVersion": SCHEMA,
            "status": "error",
            "reason": exc.reason,
            "productPass": False,
            "reclaim": False,
            "forceRelease": False,
        })
        return 2


if __name__ == "__main__":
    sys.exit(main())
