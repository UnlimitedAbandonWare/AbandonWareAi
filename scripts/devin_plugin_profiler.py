#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Devin Plugin & Skill Dynamic Profiler
데빈(Devin) 디스패치 및 하위 작업 실행 시 맥락과 실제 가용 능력 레지스트리에 따라
최적의 검증된 도구·플러그인·스킬 번들을 자동 매핑하는 유틸리티.

매트릭스 SSOT: docs/agents-rules/DEMO1-DEVIN-PLUGIN-MATRIX.md

Usage:
  python -B scripts/devin_plugin_profiler.py --purpose "benchmark and refactor source"
  python -B scripts/devin_plugin_profiler.py --brief <brief-file> [--json] [--verify]
  python -B scripts/devin_plugin_profiler.py --list-modes
"""

import argparse
import json
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent

# Legacy 18-tag brief header preset required by upstream brief generators
BASE_18_PRESETS = [
    "@objective-executor",
    "@demo1-devin-source-orchestrator",
    "@demo1-vibe-max-agency",
    "@demo1-core-request-router",
    "@meta-rayban-display",
    "@demo1-meta-display-simple-caption",
    "@demo1-meta-display-resume",
    "@frontend-display-debug",
    "@demo1-conversate-hint-context",
    "@demo1-evidence-debugging",
    "@demo1-repairing-from-live-evidence",
    "@rag-search-diagnosis",
    "@search-zero-result-recovery",
    "@safe-source-edit",
    "@compile-verify-smoke",
    "@start-rag-reload",
    "@positive-negative-neutral-judge",
    "@SKILL.md",
]

# Legacy brief-preset tags mapped to actually installed .agents/skills dirs (or None if historical alias)
LEGACY_SKILL_TO_INSTALLED = {
    "@objective-executor": None,
    "@demo1-devin-source-orchestrator": "demo1-devin-source-orchestrator",
    "@demo1-vibe-max-agency": "demo1-vibe-selfask-judge-auto",
    "@demo1-core-request-router": "demo1-core-request-router",
    "@meta-rayban-display": "demo1-meta-display-webapp",
    "@demo1-meta-display-simple-caption": "demo1-meta-display-verification",
    "@demo1-meta-display-resume": "demo1-meta-display-verification",
    "@frontend-display-debug": "demo1-browser-quality",
    "@demo1-conversate-hint-context": "demo1-evidence-debugging",
    "@demo1-evidence-debugging": "demo1-evidence-debugging",
    "@demo1-repairing-from-live-evidence": "demo1-evidence-debugging",
    "@rag-search-diagnosis": "demo1-safe-search-triage",
    "@search-zero-result-recovery": "demo1-safe-search-triage",
    "@safe-source-edit": "demo1-source-edit-three-way-preflight",
    "@compile-verify-smoke": "demo1-chat-deploy-verify",
    "@start-rag-reload": "demo1-chat-deploy-verify",
    "@positive-negative-neutral-judge": "demo1-vibe-selfask-judge-auto",
    "@SKILL.md": None,
}

# Real registry capability IDs recognized by demo-1 (no fictional plugins)
KNOWN_REAL_TOOLS = frozenset({
    "codex_sol",
    "devin_swe_max",
    "devin_swe_flash_max",
    "agy_fleet",
    "devin_sub",
    "awx_shared",
    "exa",
    "gemini_grounding",
    "openaiDeveloperDocs",
    "deepwiki",
    "browser",
    "computer-use",
    "playwright_chromium",
    "chat_public_browser_verify",
    "chat_patch_verify_cycle",
    "central_exec_coordinator",
    "codex_safe_search",
    "codex_batch_exec",
    "codex_git_inspect",
    "codex_security",
    "superpowers",
    "safe_edit",
    "doc_tier_check",
    "work_journal",
    "db_agent",
})

# Specialized modules — DEMO1-DEVIN-PLUGIN-MATRIX.md [Specialized Modules]
# resolution order on score tie = dict order (Mode-A first: 소스 변경이 가장 게이트가 무겁다)
SPECIALIZED_MODES = {
    "MODE_A": {
        "name": "source_modification",
        "description": "Mode-A Source Modification — 소스 코드 수정·리팩토링·벤치마크 후 패치 적용",
        "key_skills": [
            "@demo1-source-edit-three-way-preflight",
            "@demo1-chat-deploy-verify",
            "@demo1-core-request-router",
        ],
        "recommended_plugins": ["codex_safe_search", "central_exec_coordinator", "chat_patch_verify_cycle"],
        "keywords": [
            "source", "refactor", "patch", "fix", "edit", "compile", "java", "code",
            "소스", "수정", "리팩토링", "패치", "버그", "구현",
        ],
    },
    "MODE_B": {
        "name": "concurrency_signal",
        "description": "Mode-B Concurrency & Signals — 다중 에이전트 동시성·lease·신호 검증",
        "key_skills": [
            "@demo1-evidence-debugging",
            "@demo1-devin-source-orchestrator",
            "@awx-cooperative-verification",
        ],
        "recommended_plugins": ["central_exec_coordinator", "agy_fleet", "devin_sub"],
        "keywords": [
            "signal", "concurrency", "concurrent", "atomic", "lease", "parallel", "race",
            "동시성", "신호", "병렬", "검증", "리스",
        ],
    },
    "MODE_C": {
        "name": "architecture_context",
        "description": "Mode-C Architecture & Context — 아키텍처 문서화·ADR·맥락 정리",
        "key_skills": [
            "@agy-light-work",
            "@demo1-long-think-goal-composer",
            "@demo1-agy-report-review",
        ],
        "recommended_plugins": ["doc_tier_check", "codex_sol", "deepwiki"],
        "keywords": [
            "adr", "doc", "docs", "readme", "architecture", "design", "문서", "아키텍처",
            "설계", "면접", "철학", "정리",
        ],
    },
    "MODE_D": {
        "name": "high_throughput_vibe",
        "description": "Mode-D High-Throughput Vibe — 자율 루프·Zero-Approval 가드레일·대량 처리",
        "key_skills": [
            "@demo1-devin-offload-orchestrator",
            "@demo1-vibe-selfask-judge-auto",
            "@demo1-core-request-router",
        ],
        "recommended_plugins": ["agy_fleet", "devin_swe_flash_max", "codex_batch_exec"],
        "guardrails": [
            "DEMO1-TIMEOUT-AUTO-APPROVE (30s auto-approve)",
            "DEMO1-NO-QUESTION-AUTO (default table decide-and-record)",
            "HOLD list unchanged (.env/secrets/git-writes/no-retry-401-403-429)",
        ],
        "keywords": [
            "benchmark", "bench", "throughput", "performance", "perf", "autonomous", "vibe",
            "batch", "bulk", "sweep", "벤치마크", "성능", "자율", "대량", "측정",
        ],
    },
    # 호환 유지(구 ledger_maintenance): 매트릭스 Aux — Mode A~D 외 유지보수 레인
    "MODE_E": {
        "name": "ledger_maintenance",
        "description": "Aux Mode-E Ledger Maintenance — 작업대장·stale lock 정리",
        "key_skills": [
            "@demo1-work-ledger",
            "@demo1-lease-conflict-autoflow",
        ],
        "recommended_plugins": ["central_exec_coordinator", "work_journal", "safe_edit"],
        "keywords": [
            "ledger", "lock", "stale", "barrier", "journal", "checkpoint",
            "대장", "저널", "잠금", "정리",
        ],
        "aux": True,
    },
}

# --brief 파일에서 목적 텍스트 추출 시 우선 인식할 헤더
OBJECTIVE_MARKERS = (
    "# OBJECTIVE", "OBJECTIVE:", "objective:", "# objective",
    "## OBJECTIVE", "목적:", "# 목적",
)


def _installed_skill_names(skills_root: Path | None = None) -> set[str]:
    root = skills_root or (REPO_ROOT / ".agents" / "skills")
    if not root.is_dir():
        return set()
    return {p.name for p in root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()}


def _probe_live_registry(tool_ids: list[str]) -> dict[str, dict]:
    """Query tool_capability_registry if available; otherwise return configured_unprobed rows."""
    try:
        if str(SCRIPT_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR))
        import tool_capability_registry as reg  # type: ignore

        resolved = {}
        for tid in tool_ids:
            row = reg.resolve(tid)
            if isinstance(row, list) and row:
                resolved[tid] = row[0]
            elif isinstance(row, dict):
                resolved[tid] = row
        return resolved
    except Exception:
        return {
            tid: {
                "id": tid,
                "configured": tid in KNOWN_REAL_TOOLS,
                "probe_status": "not_probed" if tid in KNOWN_REAL_TOOLS else "unavailable",
                "reason_code": "registry_unavailable_static_fallback" if tid in KNOWN_REAL_TOOLS else "unknown_tool_id",
            }
            for tid in tool_ids
        }


def extract_purpose_from_brief(brief_path: str):
    """브리프 파일에서 목적 텍스트를 추출한다. OBJECTIVE 헤더가 있으면 그 블록,
    없으면 파일 전체(상한 20000자)를 반환한다."""
    p = Path(brief_path)
    if not p.is_file():
        return None
    text = p.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if any(m in line for m in OBJECTIVE_MARKERS):
            block = [line]
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    if len(block) > 1:
                        break
                    continue
                if nxt.lstrip().startswith("#") and len(block) > 1:
                    break
                block.append(nxt)
            return "\n".join(block)[:4000]
    return text[:20000]


def score_modes(purpose_text: str):
    """모드별 키워드 히트 점수와 매칭 키워드를 반환한다."""
    p_lower = purpose_text.lower()
    scores = {}
    for mode_id, info in SPECIALIZED_MODES.items():
        hits = [k for k in info["keywords"] if k in p_lower]
        scores[mode_id] = {"score": len(hits), "hits": hits}
    return scores


def select_mode(purpose_text: str):
    """최고 점수 모드를 고른다. 동점이면 SPECIALIZED_MODES 선언 순(Mode-A 우선),
    전부 0점이면 Mode-A(소스 수정) 기본값."""
    scores = score_modes(purpose_text)
    best = "MODE_A"
    best_score = -1
    for mode_id in SPECIALIZED_MODES:
        s = scores[mode_id]["score"]
        if s > best_score:
            best, best_score = mode_id, s
    return best, scores


def profile_purpose(purpose_text: str, skills_root: Path | None = None):
    selected, scores = select_mode(purpose_text)
    info = SPECIALIZED_MODES[selected]
    installed = _installed_skill_names(skills_root)

    full_tags = list(BASE_18_PRESETS)
    for tag in info["key_skills"]:
        if tag not in full_tags:
            full_tags.append(tag)

    resolved_tools = _probe_live_registry(info["recommended_plugins"])
    legacy_uninstalled = [
        tag for tag in BASE_18_PRESETS
        if LEGACY_SKILL_TO_INSTALLED.get(tag) is None
        or (LEGACY_SKILL_TO_INSTALLED.get(tag) not in installed and tag.lstrip("@") not in installed)
    ]

    return {
        "purpose": purpose_text,
        "selected_profile": selected,
        "mode_name": info["name"],
        "profile_description": info["description"],
        "matched_keywords": scores[selected]["hits"],
        "mode_scores": {m: s["score"] for m, s in scores.items()},
        "base_preset_count": len(BASE_18_PRESETS),
        "priority_skills": info["key_skills"],
        "recommended_plugins": info["recommended_plugins"],
        "tool_capabilities": resolved_tools,
        "legacy_uninstalled_tags": legacy_uninstalled,
        "guardrails": info.get("guardrails", []),
        "full_directive_header": " ".join(full_tags),
    }


def verify_matrix(result, skills_root: Path | None = None, known_tools: set[str] | frozenset[str] | None = None):
    """매트릭스 정합성 자체 검증. 가짜 도구 ID·누락 스킬 파일·프리셋 불일치 시 FAIL 리스트 반환."""
    problems = []
    if len(BASE_18_PRESETS) != 18:
        problems.append(f"base presets != 18 ({len(BASE_18_PRESETS)})")
    if len(set(BASE_18_PRESETS)) != len(BASE_18_PRESETS):
        problems.append("duplicate base preset")

    installed = _installed_skill_names(skills_root)
    valid_tools = set(known_tools) if known_tools is not None else set(KNOWN_REAL_TOOLS)

    for mode_id, info in SPECIALIZED_MODES.items():
        if not info["key_skills"]:
            problems.append(f"{mode_id}: empty key_skills")
        else:
            for tag in info["key_skills"]:
                name = tag.lstrip("@")
                if name not in installed:
                    problems.append(f"{mode_id}: missing skill dir .agents/skills/{name}")
        if not info["keywords"]:
            problems.append(f"{mode_id}: empty keywords")
        if not info["recommended_plugins"]:
            problems.append(f"{mode_id}: empty recommended_plugins")
        else:
            for tid in info["recommended_plugins"]:
                if tid not in valid_tools:
                    problems.append(f"{mode_id}: unknown tool id '{tid}'")

    required = {"MODE_A", "MODE_B", "MODE_C", "MODE_D"}
    missing = required - set(SPECIALIZED_MODES)
    if missing:
        problems.append(f"missing modes: {sorted(missing)}")
    if result.get("selected_profile") not in SPECIALIZED_MODES:
        problems.append("selected_profile not a known mode")
    return problems


def list_modes():
    for mode_id, info in SPECIALIZED_MODES.items():
        aux = " (aux)" if info.get("aux") else ""
        print(f"{mode_id}{aux}: {info['description']}")
        print(f"  skills:  {', '.join(info['key_skills'])}")
        print(f"  tools:   {', '.join(info['recommended_plugins'])}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Devin Plugin & Skill Dynamic Profiler")
    parser.add_argument("--purpose", type=str, default="", help="Purpose string to profile")
    parser.add_argument("--brief", type=str, default="", help="Brief file path to extract purpose from")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    parser.add_argument("--verify", action="store_true", help="Exit nonzero when matrix verification fails")
    parser.add_argument("--list-modes", action="store_true", help="List specialized modes and exit")
    args = parser.parse_args()

    if args.list_modes:
        list_modes()
        return 0

    purpose = args.purpose
    if args.brief:
        extracted = extract_purpose_from_brief(args.brief)
        if extracted is None:
            print(f"[Devin Profiler] ERROR: brief file not found: {args.brief}", file=sys.stderr)
            return 2
        purpose = extracted if not purpose else purpose + "\n" + extracted

    if not purpose.strip():
        print("[Devin Profiler] ERROR: --purpose or --brief required", file=sys.stderr)
        return 2

    res = profile_purpose(purpose)
    problems = verify_matrix(res)
    res["verify"] = "PASS" if not problems else "FAIL"
    res["verify_problems"] = problems

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"[Devin Profiler] Mode: {res['selected_profile']} ({res['profile_description']})")
        print(f"[Devin Profiler] Matched: {', '.join(res['matched_keywords']) or '(none -> default Mode-A)'}")
        print(f"[Devin Profiler] Scores: {res['mode_scores']}")
        print(f"[Devin Profiler] Priority Skills: {', '.join(res['priority_skills'])}")
        print(f"[Devin Profiler] Recommended Tools: {', '.join(res['recommended_plugins'])}")
        if res["guardrails"]:
            print(f"[Devin Profiler] Guardrails: {'; '.join(res['guardrails'])}")
        print(f"[Devin Profiler] Base Presets: {res['base_preset_count']} active ({len(res['legacy_uninstalled_tags'])} legacy header aliases)")
        print(f"[Devin Profiler] VERIFY: {res['verify']}")
        if problems:
            print(f"[Devin Profiler] Problems: {'; '.join(problems)}", file=sys.stderr)

    if args.verify and problems:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
