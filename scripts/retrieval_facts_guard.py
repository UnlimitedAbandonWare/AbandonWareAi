"""Read-only sparse/BM25 fact guard. Stdlib only. Network calls: none.

Checks seven anchored facts (F1-F7) about the sparse retrieval / BM25
posture against live sources and rule docs; findings are DRIFT (code or
doc contradicts the fact) or STALE (outdated phrasing in docs).

Usage: python -B scripts/retrieval_facts_guard.py --root . --json

Conditional preflight mode: ``--preflight-check --target-files a,b,c`` runs
F1-F7 only when at least one comma-separated repo-relative target file is
RAG/search/embedding related (anchor path, scanned rule/skill doc, or a
retrieval keyword in the path); otherwise the guard reports verdict SKIP.

Exit 0: PASS, PENDING_CODEX only, or preflight SKIP.
Exit 2: at least one DRIFT or STALE finding.
Exit 1: the tool itself failed.
Output: JSON report also written to var/codex-assist-sparse-facts-guard/last.json.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SCHEMA = "awx.retrieval-facts-guard.v1"
BM25_PROPS = "main/java/com/abandonware/ai/agent/config/Bm25Props.java"
PINECONE = "main/java/com/example/lms/service/vector/PineconeVectorStoreAdapter.java"
BM25_CONFIG = "main/java/com/example/lms/config/Bm25Config.java"
STATUS_DOC = "docs/RAG_SPARSE_STATUS.md"
PROPERTIES = "main/resources/application.properties"
MAIN_CHAIN = (
    "main/java/com/example/lms/service/ChatWorkflow.java",
    "main/java/com/example/lms/service/rag/HybridRetriever.java",
    "main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java",
    "main/java/com/example/lms/config/RetrieverChainConfig.java",
)
SCAN_DIRS = (
    ".grok/rules",
    ".agents/skills",
    ".devin/rules",
    "docs/agents-rules",
)
SCAN_FILES = ("AGENTS.md",)
TEXT_SUFFIXES = {".md", ".yml", ".yaml", ".txt", ".mdc"}
SPRING_ANN = ("@Component", "@Configuration", "@ConfigurationProperties")
OFF_TOKEN = re.compile(
    r"(?i)(?<![.\w])bm25(?![\w.]).{0,32}(?:기본값|기본|default).{0,16}"
    r"(?:\boff\b|꺼짐|꺼져|disabled)"
)
OFF_SHORT = re.compile(r"(?i)(?<![.\w])bm25\s*기본\s*(?:off|꺼)")
VALUE_DEFAULT = re.compile(r'@Value\(\s*"\$\{bm25\.enabled:([^}"]+)\}"\s*\)')
COSINE = re.compile(r'"cosine"\s*\.equals\s*\(\s*index\.path\(\s*"metric"\s*\)')
DENSE = re.compile(r'"dense"\s*\.equals\s*\(\s*index\.path\(\s*"vector_type"\s*\)')
NEGATED_MAIN = re.compile(
    r"메인\s*스위치\s*아님|메인이\s*아님|가짜\s*스위치|not\s+the\s+main\s+switch",
    re.I,
)
CALLS_MAIN = re.compile(r"메인|main\s+switch", re.I)
TURNS_ON = re.compile(r"켜면|켜라|켜서|켜기|turn(?:\s+it)?\s+on", re.I)
PROHIBITION = re.compile(r"켜기\s*제안\s*금지|켜지\s*마|켜면\s*안|제안\s*금지|금지|do\s+not", re.I)
BM25_WORD = re.compile(r"(?i)bm25")

RETRIEVAL_ANCHORS = {
    BM25_PROPS.lower(),
    PINECONE.lower(),
    BM25_CONFIG.lower(),
    STATUS_DOC.lower(),
    PROPERTIES.lower(),
    "scripts/retrieval_facts_guard.py",
    "scripts/test_retrieval_facts_guard.py",
} | {rel.lower() for rel in MAIN_CHAIN} | {rel.lower() for rel in SCAN_FILES}
RETRIEVAL_DOC_DIRS = tuple(rel.lower().rstrip("/") + "/" for rel in SCAN_DIRS)
RETRIEVAL_KEYWORD = re.compile(
    r"(?i)retriev|embed|vector|bm25|sparse|pinecone|lucene|hybrid|rerank|search|chunk"
)
RAG_SEGMENT = re.compile(r"(?i)^rag|(?<=[._\-])rag(?=[._\-]|$)")


def under(root: Path, rel: str) -> Path:
    """Resolve ``rel`` under ``root``; raise on path escape."""
    path = (root / rel).resolve()
    base = root.resolve()
    if path != base and base not in path.parents:
        raise RuntimeError("path-escape:" + rel)
    return path


def read_text(path: Path) -> str:
    """Read ``path`` as UTF-8 text, replacing undecodable bytes."""
    return path.read_bytes().decode("utf-8", errors="replace")


def rel_posix(root: Path, path: Path) -> str:
    """Return ``path`` relative to ``root`` in POSIX form."""
    return path.resolve().relative_to(root.resolve()).as_posix()


def check_f1(root: Path) -> dict:
    """F1: ``bm25.enabled`` must keep ``@Value`` default ``true`` in Bm25Props.java."""
    path = under(root, BM25_PROPS)
    if not path.is_file():
        return {"id": "F1", "status": "DRIFT", "path": BM25_PROPS, "line": None,
                "detail": "Bm25Props missing"}
    text = read_text(path)
    match = VALUE_DEFAULT.search(text)
    if match is None:
        return {"id": "F1", "status": "DRIFT", "path": BM25_PROPS, "line": None,
                "detail": "bm25.enabled @Value default missing"}
    line = text[: match.start()].count("\n") + 1
    default = match.group(1).strip()
    if default != "true":
        return {"id": "F1", "status": "DRIFT", "path": BM25_PROPS, "line": line,
                "detail": "bm25.enabled default is " + default}
    return {"id": "F1", "status": "PASS", "path": BM25_PROPS, "line": line,
            "detail": "bm25.enabled default true"}


def check_f2(root: Path) -> dict:
    """F2: PineconeVectorStoreAdapter must keep cosine-metric and dense vector_type checks."""
    path = under(root, PINECONE)
    if not path.is_file():
        return {"id": "F2", "status": "DRIFT", "path": PINECONE, "line": None,
                "detail": "PineconeVectorStoreAdapter missing"}
    text = read_text(path)
    cosine = COSINE.search(text)
    dense = DENSE.search(text)
    if cosine is None or dense is None:
        return {"id": "F2", "status": "DRIFT", "path": PINECONE, "line": None,
                "detail": "cosine/dense index check missing"}
    line = text[: cosine.start()].count("\n") + 1
    return {"id": "F2", "status": "PASS", "path": PINECONE, "line": line,
            "detail": "cosine and dense checks present"}


def check_f3(root: Path) -> dict:
    """F3: main retrieval chain files must exist and contain zero ``bm25`` word references."""
    counts = []
    missing = []
    total = 0
    for rel in MAIN_CHAIN:
        path = under(root, rel)
        if not path.is_file():
            missing.append(rel)
            continue
        text = read_text(path)
        count = len(BM25_WORD.findall(text))
        total += count
        counts.append({"path": rel, "count": count})
    if missing or total != 0:
        return {"id": "F3", "status": "DRIFT", "path": MAIN_CHAIN[0], "line": None,
                "detail": "사실 갱신 필요", "counts": counts, "missing": missing, "total": total}
    return {"id": "F3", "status": "PASS", "path": MAIN_CHAIN[0], "line": None,
            "detail": "main chain BM25 refs 0", "counts": counts, "total": 0}


def check_f4(root: Path) -> dict:
    """F4: Bm25Config.java must carry no Spring component/config annotations (comments stripped)."""
    path = under(root, BM25_CONFIG)
    if not path.is_file():
        return {"id": "F4", "status": "DRIFT", "path": BM25_CONFIG, "line": None,
                "detail": "Bm25Config missing"}
    text = read_text(path)
    stripped = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    for index, line in enumerate(stripped.splitlines(), start=1):
        code = line.split("//", 1)[0]
        for ann in SPRING_ANN:
            if re.search(r"(?<![\w])" + re.escape(ann) + r"\b", code):
                return {"id": "F4", "status": "DRIFT", "path": BM25_CONFIG, "line": index,
                        "detail": ann + " present"}
    return {"id": "F4", "status": "PASS", "path": BM25_CONFIG, "line": None,
            "detail": "no Component/Configuration/ConfigurationProperties"}


def line_is_stale(line: str) -> bool:
    """Return True when a doc line asserts an outdated sparse/BM25 fact.

    Flags "BM25 off by default", "main switch" claims, and unguarded
    "turn it on" suggestions; ``facts-guard:allow`` on the line opts out.
    """
    if "facts-guard:allow" in line:
        return False
    lowered = line.lower()
    if "bm25" not in lowered:
        return False
    if OFF_TOKEN.search(line) or OFF_SHORT.search(line):
        return True
    if "retrieval.bm25.enabled" not in lowered:
        return False
    negated = NEGATED_MAIN.search(line) is not None
    if CALLS_MAIN.search(line) and not negated:
        return True
    if TURNS_ON.search(line) and PROHIBITION.search(line) is None and not negated:
        return True
    return False


def iter_scan_files(root: Path):
    """Yield ``AGENTS.md`` plus every text file under the rule/skill scan dirs."""
    for rel in SCAN_FILES:
        path = under(root, rel)
        if path.is_file():
            yield path
    for rel in SCAN_DIRS:
        directory = under(root, rel)
        if not directory.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(directory):
            dirnames[:] = [name for name in dirnames if name not in {".git"}]
            for name in filenames:
                path = Path(dirpath) / name
                if path.suffix.lower() in TEXT_SUFFIXES and path.is_file():
                    yield path


def check_f5(root: Path) -> dict:
    """F5: scan rule/skill docs for stale sparse/BM25 phrasing; each hit is a STALE finding."""
    findings = []
    base = root.resolve()
    for path in iter_scan_files(root):
        blob = path.read_bytes()
        if b"bm25" not in blob.lower():
            continue
        text = blob.decode("utf-8", errors="replace")
        rel = path.resolve().relative_to(base).as_posix()
        for index, line in enumerate(text.splitlines(), start=1):
            if line_is_stale(line):
                findings.append({
                    "id": "F5",
                    "status": "STALE",
                    "path": rel,
                    "line": index,
                    "detail": "wrong sparse/BM25 phrase",
                })
    if findings:
        return {"id": "F5", "status": "STALE", "path": findings[0]["path"],
                "line": findings[0]["line"], "detail": "wrong phrase count " + str(len(findings)),
                "hits": findings}
    return {"id": "F5", "status": "PASS", "path": SCAN_DIRS[0], "line": None,
            "detail": "no wrong phrase", "hits": []}


def check_f6(root: Path) -> dict:
    """F6: ``docs/RAG_SPARSE_STATUS.md`` must exist; absence is PENDING_CODEX, not DRIFT."""
    path = under(root, STATUS_DOC)
    if path.is_file():
        return {"id": "F6", "status": "PASS", "path": STATUS_DOC, "line": None,
                "detail": "status doc present"}
    if path.exists():
        return {"id": "F6", "status": "DRIFT", "path": STATUS_DOC, "line": None,
                "detail": "status path is not a file"}
    return {"id": "F6", "status": "PENDING_CODEX", "path": STATUS_DOC, "line": None,
            "detail": "docs/RAG_SPARSE_STATUS.md absent"}


def _file_has_weight_token(path: Path) -> bool:
    """Return True when ``path`` bytes mention ``rag.hybrid.weight``."""
    return b"rag.hybrid.weight" in path.read_bytes()


def check_f7(root: Path) -> dict:
    """F7: INFO-only census of ``rag.hybrid.weight`` occurrences in properties and Java consumers."""
    path = under(root, PROPERTIES)
    present = False
    occurrences = 0
    if path.is_file():
        blob = path.read_bytes()
        occurrences = blob.count(b"rag.hybrid.weight")
        present = occurrences > 0
    consumers = []
    java_root = under(root, "main/java")
    if java_root.is_dir():
        candidates = []
        for dirpath, dirnames, filenames in os.walk(java_root):
            dirnames[:] = [name for name in dirnames if name not in {".git"}]
            for name in filenames:
                if name.endswith(".java"):
                    candidates.append(Path(dirpath) / name)
        if candidates:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(32, len(candidates))) as pool:
                hits = list(pool.map(_file_has_weight_token, candidates))
            consumers = [rel_posix(root, p) for p, hit in zip(candidates, hits) if hit]
    info = {
        "weightPresent": present,
        "occurrences": occurrences,
        "javaConsumerCount": len(consumers),
        "javaConsumerPaths": consumers,
    }
    return {"id": "F7", "status": "INFO", "path": PROPERTIES, "line": None,
            "detail": "rag.hybrid.weight info", "info": info}


def verdict_of(checks: list) -> tuple:
    """Fold F1-F7 results into ``(verdict, exit_code)``; DRIFT/STALE exit 2, PENDING_CODEX exits 0."""
    if any(item["status"] == "DRIFT" for item in checks):
        return "DRIFT", 2
    if any(item["status"] == "STALE" for item in checks):
        return "STALE", 2
    if any(item["status"] == "PENDING_CODEX" for item in checks):
        return "PENDING_CODEX", 0
    return "PASS", 0


def evaluate(root: Path) -> dict:
    """Run all F1-F7 checks and assemble the report payload (verdict, checks, findings, info)."""
    checks = [
        check_f1(root),
        check_f2(root),
        check_f3(root),
        check_f4(root),
        check_f5(root),
        check_f6(root),
        check_f7(root),
    ]
    verdict, code = verdict_of(checks)
    findings = []
    for item in checks:
        if item["status"] in {"DRIFT", "STALE", "PENDING_CODEX"}:
            if item["id"] == "F5" and item.get("hits"):
                findings.extend(item["hits"])
            else:
                findings.append({
                    "id": item["id"],
                    "status": item["status"],
                    "path": item.get("path"),
                    "line": item.get("line"),
                    "detail": item.get("detail"),
                })
    f7 = checks[-1].get("info", {})
    return {
        "schemaVersion": SCHEMA,
        "verdict": verdict,
        "exitCode": code,
        "checks": checks,
        "findings": findings,
        "info": {"f7": f7},
    }


def normalize_target(root: Path, target: str) -> str:
    """Normalize one ``--target-files`` entry to lowercase POSIX repo-relative form."""
    raw = target.strip().replace("\\", "/")
    if raw.startswith("./"):
        raw = raw[2:]
    candidate = Path(target.strip())
    if candidate.is_absolute():
        try:
            raw = candidate.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    return raw.lower()


def parse_target_files(raw: str) -> list:
    """Split a comma-separated ``--target-files`` value into normalized entries."""
    if not raw:
        return []
    return [item for item in (part.strip() for part in raw.split(",")) if item]


def is_retrieval_related(root: Path, target: str) -> bool:
    """Return True when a target file is RAG/search/embedding related.

    Counts the guard's own anchor paths, every file under the F5-scanned
    rule/skill doc dirs, and any path segment carrying a retrieval keyword.
    """
    rel = normalize_target(root, target)
    if not rel:
        return False
    if rel in RETRIEVAL_ANCHORS:
        return True
    if rel.startswith(RETRIEVAL_DOC_DIRS):
        return True
    for segment in rel.split("/"):
        if RETRIEVAL_KEYWORD.search(segment) or RAG_SEGMENT.search(segment):
            return True
    return False


def preflight_skip_payload(targets: list) -> dict:
    """Assemble the SKIP report emitted when no target is retrieval related."""
    return {
        "schemaVersion": SCHEMA,
        "verdict": "SKIP",
        "exitCode": 0,
        "checks": [],
        "findings": [],
        "preflight": {"targetFiles": targets, "matched": []},
    }


def emit(payload: dict, root: Path) -> None:
    """Write the report to ``var/codex-assist-sparse-facts-guard/last.json`` and stdout."""
    text = json.dumps(payload, ensure_ascii=True, indent=2)
    out_dir = under(root, "var/codex-assist-sparse-facts-guard")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "last.json"
    out_path.write_text(text + "\n", encoding="utf-8", newline="\n")
    sys.stdout.write(text + "\n")


def main(argv=None) -> int:
    """Parse args, run the guard (or the preflight gate), emit, return its exit code."""
    parser = argparse.ArgumentParser(prog="retrieval_facts_guard.py")
    parser.add_argument("--root", default=".")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--preflight-check", action="store_true",
                        help="run F1-F7 only when a target file is retrieval related")
    parser.add_argument("--target-files", default=None,
                        help="comma-separated repo-relative paths for --preflight-check")
    try:
        args, unknown = parser.parse_known_args(argv)
    except SystemExit:
        return 1
    if unknown:
        error = {"schemaVersion": SCHEMA, "verdict": "ERROR", "exitCode": 1,
                 "error": "unknown-args"}
        sys.stdout.write(json.dumps(error, ensure_ascii=True) + "\n")
        return 1
    try:
        root = Path(args.root).resolve()
        if not root.is_dir():
            raise RuntimeError("root-not-dir")
        targets = parse_target_files(args.target_files)
        if args.preflight_check:
            matched = [t for t in targets if is_retrieval_related(root, t)]
            if not matched:
                payload = preflight_skip_payload(targets)
                emit(payload, root)
                return 0
            payload = evaluate(root)
            payload["preflight"] = {"targetFiles": targets, "matched": matched}
        else:
            payload = evaluate(root)
        emit(payload, root)
        return int(payload["exitCode"])
    except Exception as exc:  # tool failure, not a fact verdict
        error = {"schemaVersion": SCHEMA, "verdict": "ERROR", "exitCode": 1,
                 "error": exc.__class__.__name__}
        try:
            sys.stdout.write(json.dumps(error, ensure_ascii=True) + "\n")
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
