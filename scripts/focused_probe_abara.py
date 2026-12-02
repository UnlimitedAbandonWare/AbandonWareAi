#!/usr/bin/env python3
"""focused_probe_abara.py - Focused Probing & ABARA (Anchor-Based Asymmetric Reduction Alignment) Tool.

SSOT: UAW.txt §38, §361, §641, §4696 · demo1-focused-probe-abara
Prevents context bloat, information asymmetry, and stochastic jitter for Devin SWE-2 and local agents.

Usage:
  python -B scripts/focused_probe_abara.py probe "<ask or error>" [--json]
  python -B scripts/focused_probe_abara.py entropy "<text or file>" [--json]
  python -B scripts/focused_probe_abara.py compress "<text or file>" [--json]
  python -B scripts/focused_probe_abara.py brief "<topic>" [--files <file1,file2>] [--save-brief] [--dry-run]
  python -B scripts/focused_probe_abara.py test
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

# Safe stdout/stderr encoding for Windows cp949 console
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent

# Standard 18 skill presets required for Devin briefs
STANDARD_DEVIN_SKILL_PRESET = (
    "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency "
    "@demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption "
    "@demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context "
    "@demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis "
    "@search-zero-result-recovery @safe-source-edit @compile-verify-smoke @start-rag-reload "
    "@positive-negative-neutral-judge @SKILL.md"
)

# Protected files that must never be targeted or leaked
PROTECTED_PATTERNS = [
    r"\.env.*",
    r".*\.secrets.*",
    r".*auth\.json",
    r".*\.pem",
    r".*\.key",
    r".*credentials.*",
]

# Domain Anchor Map (UAW.txt §38, §4409 Anchor Narrower)
DOMAIN_ANCHORS = {
    "server_lifecycle": {
        "keywords": ["서버", "18180", "18190", "재기동", "포트", "port", "restart", "start-rag", "boot"],
        "anchors": [
            "Start-RAG.bat",
            "docs/PRIMARY_SURFACE.md",
        ],
        "symbols": ["ChatServerApplication", "port 18180", "Start-RAG"],
    },
    "caddy_tls": {
        "keywords": ["caddy", "https", "tls", "ssl", "인증서", "443", "도메인", "kro.kr", "abandonwareai"],
        "anchors": [
            "Caddyfile",
            "docs/PRIMARY_SURFACE.md",
        ],
        "symbols": ["abandonwareai.kro.kr", "reverse_proxy", "tls"],
    },
    "rag_pipeline": {
        "keywords": ["rag", "검색", "retrieval", "지식", "iqr", "rerank", "임베딩", "embedding", "context", "압축"],
        "anchors": [
            "main/java/com/example/lms/service/rag/ContextOrchestrator.java",
            "main/java/com/example/lms/service/rag/chain/AttachmentContextHandler.java",
            "main/java/com/example/lms/service/AttachmentService.java",
        ],
        "symbols": ["ContextOrchestrator", "AttachmentContextHandler", "composeForPrompt"],
    },
    "chat_workflow": {
        "keywords": ["chat", "대화", "응답", "스트리밍", "sse", "타임아웃", "workflow", "gemini", "openai", "oauth"],
        "anchors": [
            "main/java/com/example/lms/service/ChatWorkflowService.java",
            "main/java/com/example/lms/service/ChatService.java",
        ],
        "symbols": ["ChatWorkflowService", "processChat", "lcWithTimeout"],
    },
    "display_lens": {
        "keywords": ["디스플레이", "안경", "lens", "rayban", "g2", "even", "meta", "노바", "focus", "display"],
        "anchors": [
            "main/java/com/example/lms/controller/MetaDisplayController.java",
            "docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md",
        ],
        "symbols": ["MetaDisplayController", "receiver.js", "lens_visual_check"],
    },
    "database": {
        "keywords": ["db", "lmsdb", "h2", "테이블", "쿼리", "select", "sql", "db_agent"],
        "anchors": [
            "scripts/db_agent.py",
            "docs/agents-rules/DEMO1-DB-AGENT-SSOT.md",
        ],
        "symbols": ["lmsdb", "db_agent.py", "H2"],
    },
}


def is_protected_path(path_str: str) -> bool:
    """Check if the given path matches any protected/secret patterns."""
    norm = path_str.replace("\\", "/").lower()
    for pat in PROTECTED_PATTERNS:
        if re.search(pat, norm):
            return True
    return False


def calculate_ngram_entropy(text: str, n: int = 3) -> dict:
    """Calculate 3-gram normalized Shannon entropy and diversity index.
    
    SSOT: UAW.txt §630 (min-context-diversity=0.30) & references/abara-architecture.md
    """
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned or len(cleaned) < 10:
        return {
            "entropy": 0.0,
            "normalized_entropy": 0.0,
            "diversity_ratio": 1.0,
            "status": "STABLE",
            "status_ko": "안정 (결정론적 앵커)",
            "risk": "LOW",
        }

    # Word-level 3-grams
    words = cleaned.split()
    if len(words) < n:
        words = list(cleaned)  # Character fallback
        n = min(3, len(words))

    ngrams = [" ".join(words[i:i + n]) for i in range(len(words) - n + 1)]
    total_ngrams = len(ngrams)
    if total_ngrams == 0:
        return {
            "entropy": 0.0,
            "normalized_entropy": 0.0,
            "diversity_ratio": 1.0,
            "status": "STABLE",
            "status_ko": "안정",
            "risk": "LOW",
        }

    freq: dict[str, int] = {}
    for g in ngrams:
        freq[g] = freq.get(g, 0) + 1

    distinct_ngrams = len(freq)
    diversity_ratio = round(distinct_ngrams / total_ngrams, 4)

    # Shannon Entropy H = - sum(p * log2(p))
    entropy = 0.0
    for count in freq.values():
        p = count / total_ngrams
        entropy -= p * math.log2(p)

    max_entropy = math.log2(distinct_ngrams) if distinct_ngrams > 1 else 1.0
    norm_entropy = round(entropy / max_entropy, 4) if max_entropy > 0 else 0.0

    # Risk classification
    if norm_entropy < 0.35:
        status = "STABLE"
        status_ko = "안정 (결정론적 앵커 영역)"
        risk = "LOW"
    elif norm_entropy <= 0.60:
        status = "WARNING"
        status_ko = "주의 (컨텍스트 다소 방대, 1-Pass IQR 권장)"
        risk = "MEDIUM"
    else:
        status = "DIVERGENCE_RISK"
        status_ko = "발산 위험 (무작위성·환각 극대화, 필수 아바라 압축)"
        risk = "HIGH"

    return {
        "entropy": round(entropy, 4),
        "normalized_entropy": norm_entropy,
        "diversity_ratio": diversity_ratio,
        "total_tokens": len(words),
        "distinct_ngrams": distinct_ngrams,
        "status": status,
        "status_ko": status_ko,
        "risk": risk,
    }


def focused_probe(query_or_error: str) -> dict:
    """Pinpoint 1-3 target anchor files, core symbols, and execution boundaries.
    
    SSOT: UAW.txt §38, §641, §4696 Focused Probing.
    """
    lower_q = query_or_error.lower()
    matched_domains: list[str] = []
    selected_anchors: list[str] = []
    matched_symbols: list[str] = []

    for dom, data in DOMAIN_ANCHORS.items():
        score = 0
        for kw in data["keywords"]:
            if kw in lower_q:
                score += 1
        if score > 0:
            matched_domains.append(dom)
            for anc in data["anchors"]:
                if anc not in selected_anchors and not is_protected_path(anc):
                    selected_anchors.append(anc)
            matched_symbols.extend(data["symbols"])

    # Fallback default anchors if no specific domain matched
    if not selected_anchors:
        selected_anchors = ["docs/PRIMARY_SURFACE.md", "Start-RAG.bat"]
        matched_domains.append("general_operations")

    # Scope pinning: max 1-3 files
    pinned_anchors = selected_anchors[:3]

    # Verify actual existence on live tree
    verified_files = []
    for rel_path in pinned_anchors:
        full_path = REPO_ROOT / rel_path
        exists = full_path.exists()
        verified_files.append({
            "relative_path": rel_path,
            "exists": exists,
            "size_bytes": full_path.stat().st_size if exists else 0,
        })

    entropy_diag = calculate_ngram_entropy(query_or_error)

    return {
        "query": query_or_error.strip(),
        "matched_domains": matched_domains,
        "pinned_anchors": pinned_anchors,
        "verified_files": verified_files,
        "core_symbols": list(set(matched_symbols))[:5],
        "entropy_diag": entropy_diag,
        "asymmetry_status": "ALIGNED" if entropy_diag["risk"] == "LOW" else "EQUALIZATION_REQUIRED",
    }


def abara_compress(raw_content: str, max_lines: int = 40) -> dict:
    """Compress verbose context into high-density 3-Pack format via 1-Pass IQR and Shingle filtering.
    
    SSOT: UAW.txt §361, §4704 IQR-1 & WP2 Agent Handoff 3-Pack.
    """
    lines = [line.strip() for line in raw_content.splitlines() if line.strip()]
    total_raw_lines = len(lines)

    # 1. IQR-1: Strip verbose logs, chatter, repetitive stacks
    filtered_lines: list[str] = []
    seen_shingles: set[str] = set()

    for line in lines:
        if is_protected_path(line):
            continue  # Security guard

        # Shingle fingerprint (first 30 chars normalized)
        shingle = re.sub(r"[^a-zA-Z0-9가-힣]", "", line.lower())[:30]
        if shingle and shingle in seen_shingles:
            continue  # DPP Diversity filter: drop redundant repeats
        seen_shingles.add(shingle)

        # Drop common verbose chatter lines
        if re.search(r"^(debug|trace|info|at com\.sun\.|at java\.lang\.)", line, re.I):
            continue
        filtered_lines.append(line)

    # 2. Extract 3-Pack structure
    # A) Conclusion (<=3 lines)
    conclusion_candidates = [
        l for l in filtered_lines
        if re.search(r"(error|failed|exception|blocker|결론|원인|목표|요청)", l, re.I)
    ]
    conclusions = conclusion_candidates[:3] if conclusion_candidates else filtered_lines[:3]

    # B) Evidence file:line candidates
    evidence_lines = []
    for l in filtered_lines:
        match = re.search(r"([a-zA-Z0-9_\-\./\\]+\.(?:java|py|bat|cmd|json|md|yaml|yml|html|css|js)):?(\d+)?", l)
        if match:
            path_part = match.group(1).replace("\\", "/")
            if not is_protected_path(path_part):
                line_no = match.group(2) or "1"
                evidence_lines.append(f"{path_part}:{line_no}")
    evidence_lines = list(dict.fromkeys(evidence_lines))[:5]

    # C) Crucial snippet / constraints (<=10 lines)
    code_or_diff = [
        l for l in filtered_lines
        if re.search(r"^[+\-@\{\}\(\)]|class |def |public |private |override|return", l)
    ][:10]

    compressed_output = {
        "raw_lines": total_raw_lines,
        "compressed_lines": len(conclusions) + len(evidence_lines) + len(code_or_diff),
        "reduction_ratio": round(1.0 - (len(filtered_lines) / max(1, total_raw_lines)), 4),
        "three_pack": {
            "conclusions": conclusions,
            "evidence_file_lines": evidence_lines,
            "crucial_constraints_or_diff": code_or_diff,
        },
    }
    return compressed_output


def generate_devin_brief(topic: str, files: list[str] | None = None, save_brief: bool = False) -> str:
    """Generate high-density Devin brief adhering to 18-skill preset and ABARA anchor contract.
    
    SSOT: DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md & DEMO1-TIMEOUT-AUTO-APPROVE.md
    """
    probe_res = focused_probe(topic)
    target_files = files if files else probe_res["pinned_anchors"]
    # Strip any protected files
    target_files = [f for f in target_files if not is_protected_path(f)][:3]

    today_str = datetime.datetime.now().strftime("%Y%m%d")
    sanitized_topic = re.sub(r"[^a-zA-Z0-9가-힣_\-]", "_", topic)[:30]

    brief_lines = [
        f"SKILLS: {STANDARD_DEVIN_SKILL_PRESET}",
        "",
        f"# DEVIN SWE-2 BRIEF: {topic}",
        f"<!-- GENERATED_BY: focused_probe_abara.py · DATE: {today_str} -->",
        f"<!-- CONTRACT: DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61 · AUTO-APPROVE: 30s -->",
        "",
        "## 1. MISSION & USER IDEA (100% Guaranteed)",
        f"- Objective: {topic}",
        "- Smart Plus (Rollback-ready): Apply UAW ABARA anchor pinning and verify durable test receipt.",
        "",
        "## 2. [ABARA-PROBE-ANCHOR] TARGET SCOPE (Strictly 1~3 Files)",
        "- TARGET_FILES:",
    ]
    for tf in target_files:
        brief_lines.append(f"  - {tf}")

    brief_lines.extend([
        "",
        "## 3. ASYMMETRY ZERO CONTRACT & CONSTRAINTS",
        "- Local generation: forbidden (Model priority: 1) OAuth 2) Paid API; local = test harness only).",
        "- No git commit/push/add -A. No secret reads (.env/.secrets).",
        "- Protected boundaries: Keep Spring Boot & LangChain4j on 1.0.1 exact pin.",
        "- Server operations: 18180/Start-RAG restarts are 100% free and unbanned.",
        "",
        "## 4. ACCEPTANCE & ANTI-FRAGILE RECEIPT (No Fake Pass)",
        "- Verification Command: python -B scripts/common_verifier.py (or focused test)",
        "- Durable Criteria: VectorFlushOutcome.durable() contract, diff > 0 lines, executed_tests > 0.",
        "- Silent Failure Guard: exit=0 with 0 tests or empty diff is REJECTED.",
        "",
        "## 5. AUTO-EXECUTION INSTRUCTION",
        "- [DEMO1-TIMEOUT-AUTO-APPROVE]: Do NOT ask approval quizzes. Proceed autonomously with recommended defaults.",
        "- Finish report summary: '실호출 0, 비밀 열람 0, 제품 소스 diff N, 종료 시 lease 0'.",
    ])

    brief_text = "\n".join(brief_lines)

    if save_brief:
        downloads_dir = Path(os.environ.get("USERPROFILE", "C:/Users/nninn")) / "Downloads"
        if not downloads_dir.exists():
            downloads_dir = REPO_ROOT / "var" / "devin-briefs"
        downloads_dir.mkdir(parents=True, exist_ok=True)
        brief_path = downloads_dir / f"PASTE_DEVIN_{sanitized_topic}_{today_str}.txt"
        brief_path.write_text(brief_text, encoding="utf-8")
        print(f"[SAVED] Devin brief written to: {brief_path}")

    return brief_text


def run_self_test() -> int:
    """Run internal test suite for focused probe and abara algorithms."""
    print("=== [TEST] focused_probe_abara.py Self-Test ===")
    
    # 1. Test Entropy
    low_ent = calculate_ngram_entropy("18180 18180 18180 18180 18180")
    assert low_ent["status"] == "STABLE", f"Expected STABLE, got {low_ent}"
    print("[PASS] calculate_ngram_entropy (low entropy test)")

    high_ent = calculate_ngram_entropy(
        "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Sed do eiusmod tempor incididunt ut labore. "
        "Different words everywhere without repetitive patterns and sudden chaos in tokens."
    )
    assert high_ent["risk"] in ("MEDIUM", "HIGH"), f"Expected MEDIUM/HIGH, got {high_ent}"
    print(f"[PASS] calculate_ngram_entropy (diversity check: {high_ent['diversity_ratio']})")

    # 2. Test Focused Probe
    probe = focused_probe("Caddy HTTPS 인증서 갱신 및 18180 서버 재기동")
    assert "Start-RAG.bat" in probe["pinned_anchors"] or "Caddyfile" in probe["pinned_anchors"]
    assert len(probe["pinned_anchors"]) <= 3
    print(f"[PASS] focused_probe: Anchors pinned -> {probe['pinned_anchors']}")

    # 3. Test Protected File Isolation
    assert is_protected_path(".env")
    assert is_protected_path("config/.secrets.json")
    assert not is_protected_path("Start-RAG.bat")
    print("[PASS] is_protected_path isolation check")

    # 4. Test ABARA Compression
    sample_raw = """
    INFO: Starting server at 18180
    DEBUG: Attempting connection to remote endpoint
    DEBUG: Connection failed: timeout 5000ms
    ERROR: Failed to bind port 18180 at ChatServerApplication.java:45
    DEBUG: Trace stack line 1
    DEBUG: Trace stack line 2
    ERROR: Failed to bind port 18180 at ChatServerApplication.java:45
    """
    comp = abara_compress(sample_raw)
    assert comp["reduction_ratio"] > 0.3, f"Expected reduction, got {comp['reduction_ratio']}"
    assert len(comp["three_pack"]["conclusions"]) > 0
    print(f"[PASS] abara_compress: Raw {comp['raw_lines']} -> Compressed {comp['compressed_lines']} lines")

    # 5. Test Brief Generator
    brief = generate_devin_brief("18180 서버 포트 충돌 복구")
    assert "@objective-executor" in brief
    assert "[ABARA-PROBE-ANCHOR]" in brief
    print("[PASS] generate_devin_brief syntax and 18-skill preset verified")

    print("\nALL 5 SELF-TESTS PASSED (GREEN).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Focused Probing & ABARA Engine for Devin SWE-2 and Local Agents")
    subparsers = parser.add_subparsers(dest="command")

    # probe
    probe_parser = subparsers.add_parser("probe", help="Pinpoint 1-3 target anchor files from query/error")
    probe_parser.add_argument("query", help="Goal, error message, or natural language request")
    probe_parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")

    # entropy
    ent_parser = subparsers.add_parser("entropy", help="Calculate 3-gram Shannon entropy and stochastic risk")
    ent_parser.add_argument("target", help="Text string or path to a file to analyze")
    ent_parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")

    # compress
    comp_parser = subparsers.add_parser("compress", help="Compress verbose context into high-density 3-Pack format")
    comp_parser.add_argument("target", help="Text string or path to a file to compress")
    comp_parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")

    # brief
    brief_parser = subparsers.add_parser("brief", help="Generate Devin SWE-2 brief with ABARA anchors")
    brief_parser.add_argument("topic", help="Brief topic / mission")
    brief_parser.add_argument("--files", help="Comma-separated target files (optional)")
    brief_parser.add_argument("--save-brief", action="store_true", help="Save brief to Downloads folder")
    brief_parser.add_argument("--dry-run", action="store_true", help="Print brief without saving")

    # test
    subparsers.add_parser("test", help="Run internal self-tests")

    args = parser.parse_args()

    if args.command == "test":
        return run_self_test()

    elif args.command == "probe":
        result = focused_probe(args.query)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print("=== [ABARA FOCUSED PROBE] ===")
            print(f"Query: {result['query']}")
            print(f"Matched Domains: {', '.join(result['matched_domains'])}")
            print("Pinned Anchors (Max 1~3):")
            for vf in result["verified_files"]:
                stat_str = f"EXISTS ({vf['size_bytes']} bytes)" if vf["exists"] else "NOT_FOUND"
                print(f"  - {vf['relative_path']} [{stat_str}]")
            print(f"Entropy Status: {result['entropy_diag']['status_ko']} (H_norm={result['entropy_diag']['normalized_entropy']})")
            print(f"Asymmetry Alignment: {result['asymmetry_status']}")
        return 0

    elif args.command == "entropy":
        text_to_eval = args.target
        target_path = Path(args.target)
        if target_path.exists() and target_path.is_file():
            if is_protected_path(args.target):
                print(f"[REJECTED] Cannot read protected file: {args.target}")
                return 1
            text_to_eval = target_path.read_text(encoding="utf-8", errors="replace")
        
        diag = calculate_ngram_entropy(text_to_eval)
        if args.json:
            print(json.dumps(diag, ensure_ascii=False, indent=2))
        else:
            print("=== [ABARA CONTEXT ENTROPY DIAGNOSTIC] ===")
            print(f"Tokens: {diag.get('total_tokens', 0)} | Distinct 3-grams: {diag.get('distinct_ngrams', 0)}")
            print(f"Normalized Entropy (H_norm): {diag['normalized_entropy']} (Threshold: < 0.35)")
            print(f"Diversity Ratio: {diag['diversity_ratio']}")
            print(f"Status: {diag['status_ko']}")
            print(f"Stochastic Jitter Risk: {diag['risk']}")
        return 0

    elif args.command == "compress":
        text_to_comp = args.target
        target_path = Path(args.target)
        if target_path.exists() and target_path.is_file():
            if is_protected_path(args.target):
                print(f"[REJECTED] Cannot read protected file: {args.target}")
                return 1
            text_to_comp = target_path.read_text(encoding="utf-8", errors="replace")

        res = abara_compress(text_to_comp)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print("=== [ABARA 1-PASS IQR & 3-PACK COMPRESSION] ===")
            print(f"Lines: {res['raw_lines']} -> {res['compressed_lines']} (Reduction: {res['reduction_ratio']*100:.1f}%)")
            print("\n[1. 결론 (<=3줄)]")
            for c in res["three_pack"]["conclusions"]:
                print(f"  • {c}")
            print("\n[2. 근거 file:line]")
            for e in res["three_pack"]["evidence_file_lines"]:
                print(f"  • {e}")
            print("\n[3. 핵심 제약 및 diff (<=10줄)]")
            for d in res["three_pack"]["crucial_constraints_or_diff"]:
                print(f"  • {d}")
        return 0

    elif args.command == "brief":
        files_list = [f.strip() for f in args.files.split(",")] if args.files else None
        save_flag = args.save_brief and not args.dry_run
        brief_content = generate_devin_brief(args.topic, files_list, save_brief=save_flag)
        if args.dry_run or not save_flag:
            print(brief_content)
        return 0

    else:
        parser.print_help()
        return 2


if __name__ == "__main__":
    sys.exit(main())
