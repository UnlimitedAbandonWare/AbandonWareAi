#!/usr/bin/env python3
"""Generate _ARCHITECTURE_AND_FLOW.md with verified file:line citations for GPT Pro."""
from __future__ import annotations
import argparse
import re
from pathlib import Path, PurePosixPath
BOOT_RE = re.compile(r'org\.springframework\.boot["\)\s]*version\s*"([\d.]+)"')
JAVA_RE = re.compile(r"JavaLanguageVersion\.of\((\d+)\)|VERSION_(\d+)|sourceCompatibility\s*=\s*(\d+)")
LC4J_RE = re.compile(r"dev\.langchain4j:langchain4j(?:-[\w.-]+)?:([\d][\w.]*)")
GRADLE_RE = re.compile(r"gradle-([\d.]+)-")
TYPE_DECL_RE = re.compile(r"\b(?:class|interface|enum|record)\s+([A-Z]\w*)")
MAPPING_RE = re.compile(r"@(RequestMapping|GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping)\s*(?:\(([\s\S]*?)\))?")
QUOTE_RE = re.compile(r'"([^"]+)"')
CITE_RE = re.compile(r"`([^\s`]+?\.(?:java|js|jsx|ts|tsx|mjs|cjs|html|yml|yaml|properties|py|kts|md)):(\d+)`")
JAVA_LEX_RE = re.compile(r"//[^\r\n]*|/\*[\s\S]*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'")
FIELD_RE = re.compile(r"^\s*(?:@[\w.]+(?:\s*\([^;{}]*\))?\s*)*(?:private|protected)\s+(?!static\b)(?:final\s+)?((?:[a-z][\w$]*\.)*[A-Z][\w$]*)(?:\s*<[^;{}]*>)?\s+[a-z_$][\w$]*\s*(?:=[^;]*)?;\s*$")
API_CALL_RE = re.compile(r"(?:\bfetch|\bEventSource|\baxios\.\w+|\brelayToBackend)\s*\(\s*(?:[A-Za-z_$][\w$]*\s*,\s*)?[`'\"]((?:https?://[^/`'\"\s]+)?/api/[^`'\"?\s]*)")
RELAY_RE = re.compile(r"\brelayToBackend\s*\(\s*[A-Za-z_$][\w$]*\s*,\s*[`'\"]((?:https?://[^/`'\"\s]+)?/api/[^`'\"?\s]*)")
FLOW_ANCHORS = [
    ("01", "P0 /chat page", "main/java/com/example/lms/web/PageController.java", r"chatUi\s*\(", "chat-ui HTML route"), ("02", "Browser SSE client", "main/resources/static/js/chat.js", r"/api/chat/stream", "POST /api/chat/stream"),
    ("03", "ChatApiController", "main/java/com/example/lms/api/ChatApiController.java", r"@PostMapping[^\n]*/stream|streamChat\s*\(", "SSE/stream API entry"), ("04", "ChatService", "main/java/com/example/lms/service/ChatService.java", r"continueChat\s*\(", "service facade"),
    ("05", "ChatWorkflow", "main/java/com/example/lms/service/ChatWorkflow.java", r"continueChat\s*\(|promptBuilder\.build", "workflow orchestration"), ("06", "DynamicRagRoutePolicy", "main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java", r"enum\s+DynamicRagRoute", "5-tier route policy"),
    ("07", "SearchDecisionService", "main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java", r"SearchDecision\s+decide\s*\(", "mode/provider decision"), ("08", "HybridWebSearchProvider", "main/java/com/example/lms/search/provider/HybridWebSearchProvider.java", r"class\s+HybridWebSearchProvider", "web provider aggregation"),
    ("09", "NovaAnalyzeWebSearchRetriever", "main/java/ai/abandonware/nova/orch/adapters/NovaAnalyzeWebSearchRetriever.java", r"class\s+NovaAnalyzeWebSearchRetriever", "analysis-aware web retrieval"), ("10", "HybridRetriever", "main/java/com/example/lms/service/rag/HybridRetriever.java", r"class\s+HybridRetriever", "hybrid retrieval"),
    ("11", "DynamicRetrievalHandlerChain", "main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java", r"class\s+DynamicRetrievalHandlerChain", "dynamic handler chain"), ("12", "KnowledgeGraphHandler", "main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java", r"class\s+KnowledgeGraphHandler", "graph evidence handler"),
    ("13", "DynamicContextCompressor", "main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java", r"composeForPrompt\s*\(", "context compression"), ("14", "StandardPromptBuilder", "main/java/com/example/lms/prompt/StandardPromptBuilder.java", r"public\s+String\s+build\s*\(", "prompt construction"),
    ("15", "FactVerifierService", "main/java/com/example/lms/service/FactVerifierService.java", r"class\s+FactVerifierService", "answer verification/repair"), ("16", "AnswerExecutionTrace", "main/java/com/example/lms/dto/AnswerExecutionTrace.java", r"record\s+AnswerExecutionTrace", "execution trace DTO"),
    ("17", "DeviceSurfaceAdapter", "main/java/com/example/lms/device/DeviceSurfaceAdapter.java", r"interface\s+DeviceSurfaceAdapter", "P1 device adapter contract"), ("18", "DeviceSurfaceRegistry", "main/java/com/example/lms/device/DeviceSurfaceRegistry.java", r"class\s+DeviceSurfaceRegistry", "P1 device registry"),
]
SUPPORT_ANCHORS = [
    ("S1", "QueryTypeHeuristics", "main/java/com/example/lms/util/QueryTypeHeuristics.java", r"class\s+QueryTypeHeuristics"), ("S2", "SearchPolicyEngine", "main/java/com/example/lms/search/policy/SearchPolicyEngine.java", r"decide\s*\("),
    ("S3", "ChatWebRetrievalStep", "main/java/com/example/lms/service/ChatWebRetrievalStep.java", r"class\s+ChatWebRetrievalStep"), ("S4", "RetrieverChainConfig", "main/java/com/example/lms/config/RetrieverChainConfig.java", r"retrieval\.chain\.mode|class\s+RetrieverChainConfig"),
    ("S5", "ChatRerankStep", "main/java/com/example/lms/service/ChatRerankStep.java", r"class\s+ChatRerankStep"), ("S6", "RagEvidenceAttributionService", "main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java", r"promoteForPromptDetailed"),
    ("S7", "FollowUpTopicCarryoverHelper", "main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java", r"isFollowUpQuery\s*\("), ("S8", "ChatConversationContext", "main/java/com/example/lms/service/ChatConversationContext.java", r"record\s+ChatConversationContext"),
    ("S9", "PolicyBasedModelRouter", "main/java/com/example/lms/service/routing/PolicyBasedModelRouter.java", r"routeMain\s*\("),
]
READING_ORDER = [
    ("1", "_START_HERE.md", "pack map, byte/token budget, and reading order"), ("2", "_ARCHITECTURE_AND_FLOW.md", "verified P0 /chat flow, RAG tiers, DI edges, and API wiring"),
    ("3", "_ACTIVE_VS_LEGACY.md", "active implementation vs inactive or legacy source trees"), ("4", "_EVIDENCE_DIGEST.md", "recent operational evidence and verification boundaries"),
    ("5", "docs/PRIMARY_SURFACE.md & UAW.txt", "surface priorities and current source map"), ("6", "build.gradle.kts", "active sourceSets and dependency/version pins"),
    ("7", "main/java/com/example/lms/api/ChatApiController.java", "start of the verified backend chat path"),
]
ROUTE_ORDER = ["DIRECT_ANSWER", "LITE_RAG", "WEB_SEARCH_RAG", "GRAPH_RAG", "HYBRID_AGENTIC_RAG"]
def _rel(value: str) -> str:
    path = PurePosixPath(str(value).replace("\\", "/"))
    bad = not path.parts or path.is_absolute() or ".." in path.parts or ":" in path.parts[0]
    return "" if bad else path.as_posix()
def _read_text(root: Path, rel: str, source_texts: dict[str, str] | None = None) -> str | None:
    rel = _rel(rel)
    if not rel: return None
    if source_texts is not None and rel in source_texts: return source_texts[rel]
    try: data = (root / rel).read_bytes()
    except OSError: return None
    if b"\x00" in data[:8192]: return None
    return data.decode("utf-8", "replace").removeprefix("\ufeff")
def _line_at(text: str, offset: int) -> int:
    return text.count("\n", 0, max(0, offset)) + 1
def _find_line(text: str, pattern: str) -> int | None:
    rx = re.compile(pattern)
    return next((idx for idx, line in enumerate(text.splitlines(), 1) if rx.search(line)), None)
def _anchor_line(text: str, rel: str, pattern: str) -> int | None:
    found = _find_line(text, pattern)
    stem = re.escape(Path(rel).stem)
    return found or _find_line(text, rf"\b(?:class|interface|enum|record)\s+{stem}\b")
def _braced_block(text: str, name: str) -> str:
    match = re.search(rf"\b{re.escape(name)}\s*\{{", text)
    if not match:
        return ""
    depth, start = 0, match.end() - 1
    for pos in range(start, len(text)):
        if text[pos] == "{":
            depth += 1
        elif text[pos] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:pos]
    return ""
def _source_dirs(block: str) -> list[str]:
    dirs: list[str] = []
    for match in re.finditer(r"\bsrcDirs\s*\(([^)]*)\)|\bsrcDir\s*\(([^)]*)\)", block):
        dirs.extend(QUOTE_RE.findall(match.group(1) or match.group(2) or ""))
    for match in re.finditer(r"setSrcDirs\s*\(\s*listOf\s*\(([^)]*)\)", block):
        dirs.extend(QUOTE_RE.findall(match.group(1)))
    return sorted(dict.fromkeys(dirs))
def _parse_gradle_facts(root: Path, source_texts: dict[str, str] | None) -> dict:
    facts = {"springBoot": "?", "java": "?", "gradle": "?", "langchain4j": "?",
             "sourceSets": [], "mainSourceSets": [], "testSourceSets": [], "appEmpty": False}
    build = _read_text(root, "build.gradle.kts", source_texts) or ""
    for key, rx in (("springBoot", BOOT_RE), ("langchain4j", LC4J_RE)):
        match = rx.search(build)
        if match:
            facts[key] = match.group(1)
    match = JAVA_RE.search(build)
    if match:
        facts["java"] = next(group for group in match.groups() if group)
    outer = _braced_block(build, "sourceSets")
    main_block = _braced_block(outer, "main") if outer else ""
    test_block = _braced_block(outer, "test") if outer else ""
    facts["mainSourceSets"] = _source_dirs(main_block)
    facts["testSourceSets"] = _source_dirs(test_block)
    fallback = _source_dirs(outer or build)
    facts["sourceSets"] = sorted(dict.fromkeys(facts["mainSourceSets"] + facts["testSourceSets"] + fallback))
    wrapper = _read_text(root, "gradle/wrapper/gradle-wrapper.properties", source_texts) or ""
    match = GRADLE_RE.search(wrapper)
    if match:
        facts["gradle"] = match.group(1)
    app = _read_text(root, "app/build.gradle.kts", source_texts) or ""
    facts["appEmpty"] = "setSrcDirs(emptyList" in app or "emptyList<String>()" in app
    return facts
def _mask_java(text: str, *, keep_strings: bool = False) -> str:
    def repl(match: re.Match) -> str:
        lexeme = match.group(0)
        return lexeme if keep_strings and lexeme[0] in "\"'" else re.sub(r"[^\r\n]", " ", lexeme)
    return JAVA_LEX_RE.sub(repl, text)
def _line_depths(masked: str) -> list[int]:
    depth, result = 0, []
    for line in masked.splitlines():
        result.append(max(0, depth)); depth += line.count("{") - line.count("}")
    return result
def _strip_generics(text: str) -> str:
    out, depth = [], 0
    for char in text:
        if char == "<": depth += 1
        elif char == ">" and depth: depth -= 1
        elif depth == 0: out.append(char)
    return "".join(out)
def _simple_injected_type(expr: str) -> str | None:
    clean = re.sub(r"@[\w.]+(?:\s*\([^)]*\))?", " ", expr)
    tokens = _strip_generics(clean).replace(" final ", " ").strip().split()
    if len(tokens) < 2: return None
    type_name, var_name = tokens[-2], tokens[-1].rstrip("...")
    simple = type_name.rsplit(".", 1)[-1]
    return simple if re.fullmatch(r"[A-Z][\w$]*", simple) and re.fullmatch(r"[a-z_$][\w$]*", var_name) else None
def _constructor_injections(masked: str, class_name: str) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    pattern = re.compile(rf"(?m)^\s*(?:public|protected)\s+{re.escape(class_name)}\s*\(")
    for match in pattern.finditer(masked):
        open_pos = masked.find("(", match.start())
        depth, end = 0, open_pos
        for pos in range(open_pos, len(masked)):
            depth += masked[pos] == "("
            depth -= masked[pos] == ")"
            if depth == 0:
                end = pos
                break
        line = _line_at(masked, match.start())
        for part in re.split(r",(?![^()]*\))", masked[open_pos + 1:end]):
            simple = _simple_injected_type(part)
            if simple:
                found.append((simple, line))
    return found
def _java_injections(rel: str, text: str) -> list[tuple[str, int]]:
    masked = _mask_java(text)
    class_name = Path(rel).stem
    found = _constructor_injections(masked, class_name)
    depths = _line_depths(masked)
    for idx, line in enumerate(masked.splitlines(), 1):
        if depths[idx - 1] != 1:
            continue
        match = FIELD_RE.match(line)
        if match:
            found.append((match.group(1).rsplit(".", 1)[-1], idx))
    return found
def _scan_java_di_edges(root: Path, included: list[str], source_texts: dict[str, str] | None) -> list[tuple[str, str, str]]:
    texts: dict[str, str] = {}
    classes: dict[str, list[str]] = {}
    for rel in sorted(dict.fromkeys(_rel(p) for p in included)):
        if not rel.startswith("main/java/") or not rel.endswith(".java"):
            continue
        text = _read_text(root, rel, source_texts)
        if text is None:
            continue
        texts[rel] = text
        classes.setdefault(Path(rel).stem, []).append(rel)
    chain_names = {Path(row[2]).stem for row in FLOW_ANCHORS}
    edges, seen = [], set()
    for rel, text in sorted(texts.items()):
        caller = Path(rel).stem
        for callee, line in _java_injections(rel, text):
            if callee != caller and callee in classes and (caller, callee) not in seen:
                seen.add((caller, callee))
                edges.append((caller, callee, f"{rel}:{line}"))
    def rank(edge: tuple[str, str, str]) -> tuple[int, str, str, str]:
        return (0 if edge[0] in chain_names or edge[1] in chain_names else 1, edge[0], edge[1], edge[2])
    return sorted(edges, key=rank)[:60]
def _annotation_path(args: str | None) -> str:
    args = args or ""
    named = re.search(r"(?:value|path)\s*=\s*(?:\{\s*)?\"([^\"]+)\"", args)
    values = QUOTE_RE.findall(args)
    return named.group(1) if named else (values[0] if values else "")
def _join_path(prefix: str, path: str) -> str:
    parts = [part.strip("/") for part in (prefix, path) if part.strip("/")]
    return "/" + "/".join(parts) if parts else ""
def _collect_spring_endpoints(root: Path, included: list[str], source_texts: dict[str, str] | None) -> dict[str, str]:
    endpoints: dict[str, str] = {}
    for rel in sorted(dict.fromkeys(_rel(p) for p in included)):
        if not rel.startswith("main/java/") or not rel.endswith(".java"):
            continue
        text = _read_text(root, rel, source_texts)
        if not text or "Controller" not in text:
            continue
        clean = _mask_java(text, keep_strings=True)
        type_match = TYPE_DECL_RE.search(clean)
        prefix = ""
        for match in MAPPING_RE.finditer(clean):
            kind, path = match.group(1), _annotation_path(match.group(2))
            if kind == "RequestMapping" and type_match and match.start() < type_match.start():
                prefix = path
                continue
            full = _join_path(prefix, path)
            if full.startswith("/api/"):
                endpoints.setdefault(full, f"{rel}:{_line_at(text, match.start())}")
    return endpoints
def _classify_surface(rel: str) -> str:
    if rel.startswith("frontend/src/app/api/"):
        return "Next.js BFF relay"
    if "templates/chat-ui.html" in rel or "static/js/chat" in rel:
        return "P0 /chat"
    if "static/assets/display" in rel or "g2" in rel.lower():
        return "P1 Display/G2"
    if rel.startswith("frontend/"):
        return "Optional Next.js BFF"
    return "P3/Auxiliary"
def _api_only(raw: str) -> str:
    match = re.search(r"(/api/[^\s`'\"]*)", raw)
    return match.group(1).rstrip("/") if match else raw.rstrip("/")
def _canonical_api(path: str) -> str:
    return re.sub(r"\$\{[^}]*\}", "{}", _api_only(path))
def _segments_match(pattern: str, actual: str) -> bool:
    left, right = pattern.strip("/").split("/"), actual.strip("/").split("/")
    if len(left) != len(right):
        return False
    return all(a == b or (a.startswith("{") and a.endswith("}") and bool(b))
               for a, b in zip(left, right))
def _endpoint_lookup(api: str, endpoints: dict[str, str]) -> tuple[str, str]:
    canonical = _canonical_api(api)
    if api in endpoints:
        return api, endpoints[api]
    if canonical in endpoints:
        return canonical, endpoints[canonical]
    for endpoint, location in sorted(endpoints.items()):
        if _segments_match(endpoint, canonical):
            return endpoint, location
    return canonical, "(dynamic/unmatched)"
def _next_public_path(rel: str) -> str:
    prefix = "frontend/src/app/api/"
    if not rel.startswith(prefix) or not rel.endswith("/route.js"):
        return ""
    parts = rel[len(prefix):-len("/route.js")].split("/")
    parts = ["{" + part[1:-1] + "}" if part.startswith("[") and part.endswith("]") else part for part in parts]
    return "/api/" + "/".join(parts)
def _bff_relays(files: dict[str, str]) -> dict[str, str]:
    relays: dict[str, str] = {}
    for rel, text in sorted(files.items()):
        public = _next_public_path(rel)
        match = RELAY_RE.search(text or "")
        if public and match:
            relays[public] = _api_only(match.group(1))
    return relays
def _lookup_bff(api: str, relays: dict[str, str]) -> str:
    canonical = _canonical_api(api)
    if canonical in relays:
        return relays[canonical]
    for public, backend in sorted(relays.items()):
        if _segments_match(public, canonical):
            return backend
    return api
def _scan_frontend_wiring(root: Path, included: list[str], endpoints: dict[str, str],
                          source_texts: dict[str, str] | None) -> list[tuple[str, str, str, str]]:
    files: dict[str, str] = {}
    for rel in sorted(dict.fromkeys(_rel(p) for p in included)):
        if not rel.endswith((".js", ".jsx", ".ts", ".tsx", ".html")):
            continue
        if not rel.startswith(("main/resources/static/", "main/resources/templates/", "frontend/src/")):
            continue
        text = _read_text(root, rel, source_texts)
        if text is not None:
            files[rel] = text
    relays = _bff_relays(files)
    rows, seen = [], set()
    for rel, text in sorted(files.items()):
        surface = _classify_surface(rel)
        for match in API_CALL_RE.finditer(text):
            api = _api_only(match.group(1))
            if (rel, api) in seen:
                continue
            seen.add((rel, api))
            backend = _lookup_bff(api, relays)
            resolved, target = _endpoint_lookup(backend, endpoints)
            shown = api if backend == api else f"{api} ⇒ {backend}"
            rows.append((surface, f"{rel}:{_line_at(text, match.start())}", shown if resolved == backend else f"{shown} ⇒ {resolved}", target))
    order = {"P0 /chat": 0, "Next.js BFF relay": 1, "Optional Next.js BFF": 2, "P1 Display/G2": 3}
    return sorted(rows, key=lambda row: (order.get(row[0], 9), row[1], row[2]))[:45]
def verify_citations_against_root(root: Path, text: str, source_texts: dict[str, str] | None = None) -> dict:
    """Verify every backticked `path:line` citation exists and is in range."""
    missing, line_cache = [], {}
    for raw_rel, line_text in CITE_RE.findall(text or ""):
        rel, line_no = _rel(raw_rel), int(line_text)
        if rel not in line_cache:
            if source_texts is not None and rel in source_texts:
                line_cache[rel] = len(source_texts[rel].splitlines())
            elif rel and (root / rel).is_file():
                disk = _read_text(root, rel)
                line_cache[rel] = len(disk.splitlines()) if disk is not None else -1
            else:
                line_cache[rel] = -1
        if line_cache[rel] < 0 or line_no < 1 or line_no > line_cache[rel]:
            missing.append(f"{rel}:{line_no}")
    return {"ok": not missing, "totalRefs": len(CITE_RE.findall(text or "")), "missingRefs": missing}
def _route_tiers(root: Path, source_texts: dict[str, str] | None) -> list[tuple[str, int, str]]:
    rel = "main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java"
    text = _read_text(root, rel, source_texts) or ""
    match = re.search(r"enum\s+DynamicRagRoute\s*\{(?P<body>[\s\S]*?)(?:;|\})", text)
    rows = []
    if match:
        base = match.start("body")
        for item in re.finditer(r"\b([A-Z][A-Z0-9_]*)\b\s*(?:\([^)]*\))?\s*(?:,|$)", match.group("body"), re.M):
            rows.append((item.group(1), _line_at(text, base + item.start(1)), f"{rel}:{_line_at(text, base + item.start(1))}"))
    order = {name: idx for idx, name in enumerate(ROUTE_ORDER)}
    return sorted(rows, key=lambda row: (order.get(row[0], 99), row[1]))
def _render_anchor_section(root: Path, source_texts: dict[str, str] | None) -> tuple[list[str], int, int]:
    out = ["## 2. 활성 P0 `/chat` 실행 체인 + P1 기기 표면 (검증 앵커)", "",
           "| 순서 | 단계 | 역할 | 상태 | 검증 좌표 |", "|---:|---|---|---|---|"]
    verified = 0
    for num, label, rel, pattern, role in FLOW_ANCHORS:
        text = _read_text(root, rel, source_texts)
        line = _anchor_line(text, rel, pattern) if text else None
        if line:
            verified += 1
            out.append(f"| {num} | {label} | {role} | VERIFIED | `{rel}:{line}` |")
        else:
            out.append(f"| {num} | {label} | {role} | NOT_IN_SNAPSHOT | `{rel}` |")
    out += ["", "### 보조 RAG/모델 구성요소", "", "| ID | 구성요소 | 상태 | 검증 좌표 |", "|---|---|---|---|"]
    for num, label, rel, pattern in SUPPORT_ANCHORS:
        text = _read_text(root, rel, source_texts)
        line = _anchor_line(text, rel, pattern) if text else None
        if line:
            verified += 1
            out.append(f"| {num} | {label} | VERIFIED | `{rel}:{line}` |")
        else:
            out.append(f"| {num} | {label} | NOT_IN_SNAPSHOT | `{rel}` |")
    total = len(FLOW_ANCHORS) + len(SUPPORT_ANCHORS)
    return out, verified, total
def _render_route_tiers(root: Path, source_texts: dict[str, str] | None) -> list[str]:
    rows = _route_tiers(root, source_texts)
    out = ["", "### DynamicRagRoutePolicy 5-tier route evidence", "", "| tier | route | 검증 좌표 |", "|---:|---|---|"]
    if not rows:
        return out + ["| ? | DynamicRagRoute enum not present in snapshot | |"]
    for idx, (name, _line, cite) in enumerate(rows, 1):
        out.append(f"| {idx - 1} | {name} | `{cite}` |")
    return out + [""]
def build_architecture_and_flow(root: Path, included: list[str], *, kst_now: str = "",
                                source_texts: dict[str, str] | None = None) -> tuple[str, dict]:
    """Build Markdown and metadata; output is deterministic when kst_now is fixed."""
    root = Path(root)
    included = sorted(dict.fromkeys(_rel(p) for p in included if _rel(p)))
    facts = _parse_gradle_facts(root, source_texts)
    active = facts["mainSourceSets"] or facts["sourceSets"]
    out = ["# _ARCHITECTURE_AND_FLOW — 프로젝트 아키텍처 및 실행 흐름", "",
           f"- generatedKst: {kst_now or 'deterministic'}",
           f"- stack: Java {facts['java']}, Spring Boot {facts['springBoot']}, Gradle {facts['gradle']}, LangChain4j {facts['langchain4j']}",
           f"- activeGradleSourceSets: {', '.join(active) or '확인 필요'}"
           + (" (`:app` sourceSets empty/inactive)" if facts["appEmpty"] else ""),
           "- citationPolicy: every backticked `file:line` reference is checked against the supplied project root.",
           "", "## 1. GPT Pro 우선 읽기 순서 (Recommended Reading Order)", "", "| 순서 | 파일 | 목적 |", "|---:|---|---|"]
    out += [f"| {num} | `{name}` | {desc} |" for num, name, desc in READING_ORDER]
    out.append("")
    anchors, verified, total = _render_anchor_section(root, source_texts)
    out += anchors + _render_route_tiers(root, source_texts)
    edges = _scan_java_di_edges(root, included, source_texts)
    out += ["## 3. 핵심 Java DI/호출 후보 (lexical, Caller → Callee)", "",
            "필드·생성자 주입을 정적으로 읽은 후보이며 reflection/프록시 호출은 범위 밖이다.", "",
            "| Caller | Callee | 선언 위치 |", "|---|---|---|"]
    out += [f"| {caller} | {callee} | `{location}` |" for caller, callee, location in edges] or ["| (추출된 간선 없음) | | |"]
    endpoints = _collect_spring_endpoints(root, included, source_texts)
    wiring = _scan_frontend_wiring(root, included, endpoints, source_texts)
    out += ["", "## 4. JS/HTML/Next.js → Spring API 연결 지도", "", "| 표면 | 프론트엔드 호출 | 엔드포인트/relay | 백엔드 매핑 |", "|---|---|---|---|"]
    out += [f"| {surface} | `{src}` | `{api}` | `{target}` |" for surface, src, api, target in wiring] or ["| (연결 없음) | | | |"]
    md = "\n".join(out) + "\n"
    check = verify_citations_against_root(root, md, source_texts)
    md += f"\n## 5. 인용 무결성 자가검증\n- citationSelfCheck: ok={check['ok']}, totalRefs={check['totalRefs']}, missingRefs={len(check['missingRefs'])}\n"
    meta = {"verifiedAnchors": verified, "totalAnchors": total, "diEdges": len(edges),
            "frontendWiring": len(wiring), "springEndpoints": len(endpoints), "citationCheck": check,
            "gradleFacts": facts}
    return md, meta
def _default_included(root: Path) -> list[str]:
    result = []
    for base in ("main/java", "main/resources/static", "main/resources/templates", "frontend/src"):
        start = root / base
        if start.is_dir():
            result.extend(path.relative_to(root).as_posix() for path in sorted(start.rglob("*"))
                          if path.is_file() and path.suffix.lower() in (".java", ".js", ".jsx", ".ts", ".tsx", ".html"))
    return result
def write_architecture_and_flow(root: Path, out: Path | None = None, *, kst_now: str = "",
                                included: list[str] | None = None) -> tuple[Path, str, dict]:
    root = Path(root).resolve()
    selected = _default_included(root) if included is None else included
    md, meta = build_architecture_and_flow(root, selected, kst_now=kst_now)
    target = Path(out) if out is not None else root / "_ARCHITECTURE_AND_FLOW.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(md)
    return target, md, meta
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--kst-now", default="deterministic")
    args = parser.parse_args(argv)
    try:
        target, _md, meta = write_architecture_and_flow(args.root, args.out, kst_now=args.kst_now)
    except OSError as exc:
        print(f"ERROR: {exc}")
        return 2
    check = meta["citationCheck"]
    print(f"written={target} citationOk={check['ok']} totalRefs={check['totalRefs']} missingRefs={len(check['missingRefs'])}")
    return 0 if check["ok"] else 1
if __name__ == "__main__":
    raise SystemExit(main())
