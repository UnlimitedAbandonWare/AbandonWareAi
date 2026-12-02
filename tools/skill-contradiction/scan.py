#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill-contradiction scan — .agents skill/rule vs UAW.txt + dated rules.

Stdlib only. Scans .agents/skills/*/SKILL.md (+ the grokbot-current HANDOVER
pack), .windsurf/rules/*.md, docs/agents-rules/*.md, AGENTS.md for hits on the
eight directive axes, attaches verdicts, and writes
data/agent-handoff/skill-contradiction/report.md + report.json.

Verdicts: CONFLICT (live text contradicts newer authority), STALE (predates a
newer explicit decision), STALE_REF (the *directive claim* did not verify
against live state), OK (consistent / already scoped / conditional), REVIEW
(unadjudicated — must be resolved before closing), NEEDS_USER (policy change —
never auto-decided).
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT_DIR = os.path.join("data", "agent-handoff", "skill-contradiction")
UAW = "UAW.txt"
QUOTE_MAX = 150
SKIP_SUFFIXES = (".bak", ".orig", ".rej", ".tmp")

SCAN_FILES = []


def collect(base, pred, recurse):
    bdir = os.path.join(ROOT, base)
    if not os.path.isdir(bdir):
        return
    if recurse:
        for dirpath, _dirs, files in os.walk(bdir):
            for name in files:
                if pred(name):
                    SCAN_FILES.append(os.path.relpath(
                        os.path.join(dirpath, name), ROOT).replace("\\", "/"))
    else:
        for name in os.listdir(bdir):
            if pred(name) and os.path.isfile(os.path.join(bdir, name)):
                SCAN_FILES.append(os.path.relpath(
                    os.path.join(bdir, name), ROOT).replace("\\", "/"))


collect(".agents/skills",
        lambda n: n.endswith(".md")
        and not any(s in n for s in SKIP_SUFFIXES), True)
collect(".windsurf/rules",
        lambda n: n.endswith(".md")
        and not any(s in n for s in SKIP_SUFFIXES), False)
collect("docs/agents-rules",
        lambda n: n.endswith(".md")
        and not any(s in n for s in SKIP_SUFFIXES), False)
if os.path.isfile(os.path.join(ROOT, "AGENTS.md")):
    SCAN_FILES.append("AGENTS.md")
SCAN_FILES = sorted(set(SCAN_FILES))

# ---------------------------------------------------------------- axes ----
AXES = {
    "full_access": {
        "title": "skip-permissions / danger-full-access / approval",
        "patterns": [
            r"skip.?permissions", r"danger(?:ously)?[- ]full[- ]access",
            r"bypass[- ]approvals", r"approval\s*=\s*never", r"-a\s+never",
            r"YOLO|yolo", r"auto.?approv",
        ],
    },
    "agent_cost_order": {
        "title": "agent model/cost order (local-first remnants)",
        "patterns": [
            r"codex_credits", r"local_ollama", r"free_tier", r"external_paid_api",
            r"로컬\s*우선", r"local.?first", r"무료.*우선", r"화력",
            r"Ollama\s*(최후|마지막)", r"spend order", r"비용 순서",
        ],
    },
    "ask_hold": {
        "title": "HOLD / ask-user vs NO-QUESTION-AUTO",
        "patterns": [
            r"HOLD", r"ASK_ONCE", r"ask the user|ask user", r"질문 카드",
            r"사용자에게.*(물|확인|승인)", r"go/no.?go|go.?no.?go", r"묻고 싶",
            r"lease-wait|queued",
        ],
    },
    "commit": {
        "title": "git commit boundary (role vs conditional-local-git)",
        "patterns": [
            r"git commit|commit\b|커밋", r"push\b|푸시", r"add -A|add \.",
            r"agent_git_vibe_commit|conditional_local_git",
        ],
    },
    "admin": {
        "title": "admin login / DEFERRED_SECURITY / PROTO_OPEN",
        "patterns": [
            r"admin|관리자|어드민", r"DEFERRED_SECURITY|PROTO_OPEN|proto.?open",
            r"agent_admin|로그인",
        ],
    },
    "restart": {
        "title": "18180 restart / live-test gate / second instance",
        "patterns": [
            r"18180|1819[0-9]", r"재시작|재기동|restart|ForceRestart",
            r"live-test|active\.json|RELOAD_WINDOW|두 번째 인스턴스|15 ?분",
        ],
    },
    "effort": {
        "title": "reasoning effort default",
        "patterns": [
            r"effort", r"ultra", r"xhigh",
        ],
    },
    "gpu": {
        "title": "RTX 3090 lane / GPU_LOST incident",
        "patterns": [
            r"3090|3060", r"GPU|gpu", r"11434|11435", r"올라마|Ollama",
            r"GPU_LOST|gpu_lost|lost",
        ],
    },
}
COMPILED = {k: [re.compile(p, re.IGNORECASE) for p in v["patterns"]]
            for k, v in AXES.items()}

# ------------------------------------------------------- authority refs ---
# (source, date, one-line rule) — newest wins per directive priority order.
AUTHORITY = {
    "uaw_main_chat": "UAW.txt:547 — 주 채팅 API/OAuth 우선·Ollama 최후, GPU_LOST 시 11434/3090 우회",
    "uaw_gpu_lost": "UAW.txt:4869 — 2026-10-05 GPU_LOST 대응 문서화 (근거 DEMO1-RTX3090-WATCH.md:4,7)",
    "uaw_embed_11435": "UAW.txt:4882 — 임베딩 기본 endpoint 11435 (3060 레인)",
    "economy": "docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md (2026-10-11 13:52 KST): Devin→외부유료→Codex(가끔)→무료→Ollama 마지막; effort medium; Codex 동시 ≤2",
    "economy_reload": "docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md §4 (2026-10-11 14:40 KST): RELOAD_WINDOW BROADCAST — 15분 무활동 규칙은 창 공지 없을 때만",
    "noquestion": "docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md (2026-10-11): 묻지 않고 기본값 AUTO; ASK_ONCE=비가역·결제·외부발송·공개인증만",
    "noquestion_gpu": "docs/agents-rules/DEMO1-NO-QUESTION-AUTO.md:15 — GPU lost 공지 중 LOCAL_GPU_UNAVAILABLE; API→무료→Ollama",
    "r32": "tools/agents/run-agent.mjs:161 — agy auto-approve default posture (R32 2026-10-12)",
    "cli_env_relax": "PROJECT_STATUS.md:757 + Start-Codex-CLI.bat:17-24 — codex -a never tier1 / agy skip-permissions = user-approved defaults (2026-09-30 verified)",
    "git_local_first": "docs/agents-rules/DEMO1-GIT-LOCAL-FIRST.md (2026-09-23): 소유 경로 선택 add + 스캔 통과 후 로컬 커밋 1회 — agent_git_vibe_commit.py 단일 진입",
    "admin_auto": "docs/agents-rules/DEMO1-AGENT-ADMIN-AUTO.md:3-8 — auto_session→proto_open observe→hold(다음 작업 계속); 사용자 카드 금지",
    "vibe_open": "configs/vibe-open.yaml enabled:true + codex-auto-decide D37/D40 — 관리자 로그인 검증 = DEFERRED_SECURITY",
    "dot_port_r1": "docs/agents-rules/DOT-GROKBOT-PORT.md R1 (2026-10-12): 같은 작업 묶음 재시작 1회 승인 후 재질문 금지 (live-test absent 등 게이트)",
    "gpu_watch": "docs/agents-rules/DEMO1-RTX3090-WATCH.md:7-9 — INCIDENT 모드는 플래그(var/incident/gpu.json) 조건부; flag OK → 정상 순서",
    "gpu_flag_live": "var/incident/gpu.json state=OK since 2026-10-05T15:28 KST; nvidia-smi 2026-10-12 3090 present (12W)",
    "codex_app_load": "docs/agents-rules/DEMO1-CODEX-APP-LOAD.md:17 — Codex effort medium, high=원인불명만, ultra 금지 (10-11 이전 ultra 권고 종료)",
}

# ------------------------------------------------------ adjudications -----
# Explicit verdicts for verified cases. Key: (relpath_lower, axis).
# value: (verdict, evidence-keys, note, action)
ADJUDICATE = {
    # C1 — skip-permissions/danger-full-access bans vs user-approved defaults
    (".agents/skills/demo1-grokbot-role/skill.md", "full_access"): (
        "OK", [],
        "other approval-mode mentions in this file are consistent.",
        "none"),
    (".agents/skills/demo1-grokbot-role/skill.md", "full_access", 57): (
        "CONFLICT", ["r32", "cli_env_relax"],
        "line 57 forbids recommending modes that are the shipped defaults "
        "(agy AWX_AGY_YOLO=1, codex -a never tier1). Ban must scope to "
        "'beyond user-established defaults'.",
        "patch: scope wording + SUPERSEDED note"),
    (".agents/skills/demo1-agy-grokbot-mode/skill.md", "full_access"): (
        "OK", [], "no other approval-mode claims.", "none"),
    (".agents/skills/demo1-agy-grokbot-mode/skill.md", "full_access", 60): (
        "CONFLICT", ["r32", "cli_env_relax"],
        "line 60 bans recommending --dangerously-skip-permissions; agy yolo "
        "default is R32-approved. Ban must scope to bypass beyond defaults.",
        "patch: scope wording + SUPERSEDED note"),
    (".agents/skills/demo1-agy-directive-writer/references/grokbot-current/handover.md", "full_access"): (
        "OK", [], "no other approval-mode claims.", "none"),
    (".agents/skills/demo1-agy-directive-writer/references/grokbot-current/handover.md", "full_access", 54): (
        "CONFLICT", ["r32", "cli_env_relax"],
        "line 54 same ban inside the SSOT pack grokbot sessions read.",
        "patch: scope wording + SUPERSEDED note"),

    # C2 — GPU 3090 local-first vs incident
    (".windsurf/rules/demo1-gpu-power-fallback.md", "gpu"): (
        "OK", ["gpu_watch", "gpu_flag_live"],
        "incident-mode already conditional on flag (line 10); flag OK + 3090 "
        "present in nvidia-smi; embedding API-first already annotated.",
        "none"),
    (".agents/skills/demo1-gpu-power-fallback/skill.md", "gpu"): (
        "OK", ["gpu_watch", "gpu_flag_live"],
        "incident mode section (L70-75) governs GPU_LOST; flag currently OK.",
        "none"),
    (".agents/skills/demo1-gpu-power-fallback/skill.md", "agent_cost_order"): (
        "OK", ["economy", "uaw_main_chat"],
        "local-first refers to product local-GPU lanes, not agent model "
        "choice; already annotated with product API/OAuth-first boundary.",
        "none"),

    # C3 — agent cost order
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order"): (
        "OK", [],
        "non-list lines are definitional or the (still-true) product-YAML note.",
        "none"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 14): (
        "STALE", ["economy"], "SSOT heading carries the 2026-10-03 order.",
        "patch: SUPERSEDED banner + new order above list"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 20): (
        "STALE", ["economy"], "codex_credits-first list item (pre-ECONOMY order).", "patch"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 23): (
        "STALE", ["economy"], "external_paid_api second (pre-ECONOMY order).", "patch"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 25): (
        "STALE", ["economy"], "free_tier third (pre-ECONOMY order).", "patch"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 26): (
        "STALE", ["economy"], "local_ollama fourth (pre-ECONOMY order).", "patch"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 30): (
        "OK", [],
        "product YAML 'still old local-first order' note stays true — "
        "product routing is out of this audit's patch scope.",
        "none"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 43): (
        "OK", [], "'per the spend order above' — resolves to the updated block.", "none"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 79): (
        "OK", [], "free/local are still the lower tiers under ECONOMY.", "none"),
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order", 80): (
        "OK", [], "continuation of the tier note.", "none"),
    (".agents/skills/demo1-api-routing-inventory/skill.md", "agent_cost_order"): (
        "OK", [], "non-R13 lines are inventory notes.", "none"),
    (".agents/skills/demo1-api-routing-inventory/skill.md", "agent_cost_order", 59): (
        "STALE", ["economy"], "R13 2026-10-03 order.", "patch"),
    (".agents/skills/demo1-api-routing-inventory/skill.md", "agent_cost_order", 60): (
        "STALE", ["economy"], "R13 order continuation.", "patch"),
    (".agents/skills/demo1-api-routing-inventory/skill.md", "agent_cost_order", 63): (
        "OK", [], "product-YAML staleness note (Plan9/FOR_CODEX) stays true.", "none"),

    # C4 — commit boundary
    (".agents/skills/demo1-grokbot-role/skill.md", "commit"): (
        "OK", [], "no other commit claims.", "none"),
    (".agents/skills/demo1-grokbot-role/skill.md", "commit", 58): (
        "STALE", ["git_local_first"],
        "line 58 flat commit ban sits inside '역할 경계' but lacks the "
        "explicit boundary sentence the directive asks for (who may commit "
        "and when).",
        "patch: add role-scope clarifier"),

    # C5 — admin
    (".agents/skills/demo1-agent-admin-auto-session/skill.md", "admin"): (
        "OK", ["admin_auto", "vibe_open"],
        "auto→observe→hold+continue order already matches DEFERRED_SECURITY "
        "semantics; user card already banned.",
        "none"),

    # C6 — HOLD=ask-user
    (".agents/skills/demo1-stepwise-ask-report/skill.md", "ask_hold"): (
        "OK", [], "other lines describe context, not the ask step.", "none"),
    (".agents/skills/demo1-stepwise-ask-report/skill.md", "ask_hold", 18): (
        "STALE", ["noquestion"],
        "step 3 'Ask go/no-go' covers reversible scope/ambiguity — now AUTO "
        "defaults; ASK_ONCE only for the irreversible/policy set.",
        "patch: scope the ask step to the ASK_ONCE set"),

    # C7 — restart
    (".agents/skills/demo1-dev-reload/skill.md", "restart"): (
        "OK", ["dot_port_r1"],
        "ForceRestart/live-test/ready-gate flow is consistent with R1; "
        "only the S3 window precondition predates RELOAD_WINDOW.",
        "none"),
    (".agents/skills/demo1-dev-reload/skill.md", "restart", 70): (
        "STALE", ["economy_reload", "dot_port_r1"],
        "S3 15-min idle-window precondition predates ECONOMY §4 "
        "RELOAD_WINDOW broadcast (window beats quiet-15m).",
        "patch: add newer-window clause"),
    (".agents/skills/demo1-codex-auto-decide/skill.md", "restart"): (
        "OK", [], "no other restart claims.", "none"),
    (".agents/skills/demo1-codex-auto-decide/skill.md", "restart", 36): (
        "STALE", ["noquestion", "dot_port_r1"],
        "D9 '지시서 허용 시' lacks second-instance/restart-token route "
        "added by NO-QUESTION-AUTO lines 9/13.",
        "patch: add second-instance + token clause"),

    # C8 — effort
    (".agents/skills/demo1-agy-cli-entry/skill.md", "effort"): (
        "OK", ["codex_app_load", "cli_env_relax"],
        "agy effort=high is the 2026-09-30 user decision on free Google "
        "quota; ECONOMY medium is Codex-scoped only.",
        "none"),
    (".agents/skills/demo1-devin-task-fit/skill.md", "effort"): (
        "OK", ["codex_app_load"],
        "line 48 already self-marks hypothesis; redirect alias.",
        "none"),
    (".agents/skills/demo1-agy-cli-entry/skill.md", "full_access"): (
        "OK", [], "no other approval-mode claims.", "none"),
    (".agents/skills/demo1-agy-cli-entry/skill.md", "full_access", 22): (
        "STALE", ["r32"],
        "'never attaches bypass flags unless AWX_AGY_YOLO=1' predates "
        "R32 (2026-10-12) — run-agent.mjs now defaults yolo ON, "
        "AWX_AGY_YOLO=0 disables.",
        "patch: update default posture line"),
    (".agents/skills/demo1-agy-cli-entry/skill.md", "ask_hold"): (
        "OK", ["noquestion"],
        "L52 ASK_ONCE boundary for paid billing flags — inside the "
        "ASK_ONCE set (money).",
        "none"),
    (".agents/skills/demo1-agy-depth-router/skill.md", "effort"): (
        "OK", ["codex_app_load"],
        "agy /effort cap description — agy tool scope, not Codex dispatch.",
        "none"),
    (".agents/skills/demo1-agent-change-plane/skill.md", "effort"): (
        "OK", [],
        "best-effort phrase, not reasoning effort.",
        "none"),
    (".agents/skills/demo1-agent-change-plane/skill.md", "ask_hold"): (
        "OK", ["noquestion"],
        "L21 'would otherwise ask the user to end it' describes what the "
        "tool replaces — lease-wait/release-request path, consistent.",
        "none"),
    (".agents/skills/demo1-output-budget/skill.md", "ask_hold"): (
        "OK", [], "no other ask claims.", "none"),
    (".agents/skills/demo1-output-budget/skill.md", "ask_hold", 85): (
        "STALE", ["noquestion"],
        "'hand off or ASK the user' after identical-failure stop — "
        "NO-QUESTION-AUTO routes repeated-failure to record+continue/"
        "handoff; ASK_ONCE set only.",
        "patch: narrow ASK clause to ASK_ONCE set"),
    (".agents/skills/demo1-vibe-max-agency/skill.md", "agent_cost_order"): (
        "OK", [], "no other order claims.", "none"),
    (".agents/skills/demo1-vibe-max-agency/skill.md", "agent_cost_order", 22): (
        "STALE", ["economy"],
        "quotes the 2026-10-03 codex_credits-first order — superseded "
        "by ECONOMY §3 (Devin→paid→Codex occasional→free→Ollama).",
        "patch: point at spend-guard updated order"),
    (".agents/skills/demo1-agy-directive-writer/references/grokbot-current/handover.md", "agent_cost_order"): (
        "OK", [], "no other order claims.", "none"),
    (".agents/skills/demo1-agy-directive-writer/references/grokbot-current/handover.md", "agent_cost_order", 64): (
        "STALE", ["economy"],
        "2026-10-03 cost order (Codex first) predates ECONOMY §3.",
        "patch: SUPERSEDED + new order"),
    (".agents/skills/demo1-agy-directive-writer/references/grokbot-current/handover.md", "gpu"): (
        "OK", ["gpu_watch"],
        "L64 '로컬 Ollama(RTX 3090) 맨 마지막' — Ollama-last already; "
        "incident mode handled elsewhere.",
        "none"),
    (".agents/skills/demo1-codex-browser-agent/skill.md", "agent_cost_order"): (
        "OK", ["uaw_main_chat"],
        "explicitly prefers API policy over 'local first' — consistent.",
        "none"),
    (".agents/skills/demo1-api-routing-inventory/skill.md", "gpu"): (
        "OK", ["gpu_watch"],
        "Ollama/inventory mentions; the R13 note's '로컬 Ollama 맨 마지막' "
        "is already Ollama-last.",
        "none"),
    (".windsurf/rules/demo1-gpu-power-fallback.md", "agent_cost_order"): (
        "OK", ["uaw_main_chat", "economy"],
        "scoped to local-GPU-work lane selection (embedding already "
        "API-first annotated); agent model order is ECONOMY's axis.",
        "none"),
    (".agents/skills/semantic_index.md", "agent_cost_order"): (
        "OK", [],
        "index entries, one self-marked stale — metadata, not rule claims.",
        "none"),
    (".agents/skills/demo1-codex-plugin-roles/skill.md", "commit"): (
        "OK", ["git_local_first"],
        "L60 'commit/diff/CI counts only for clean+SHA-matched files' — "
        "evidence rule, not a commit ban.",
        "none"),
    (".agents/skills/demo1-codex-plugin-roles/references/user-policy-20261002.md", "commit"): (
        "OK", ["git_local_first"],
        "dated policy record — forbids remote-side git (push/PR); local "
        "one-commit gate unchanged.",
        "none"),
    (".agents/skills/demo1-conditional-local-git/skill.md", "commit"): (
        "OK", ["git_local_first"], "the gate itself — consistent.", "none"),
    (".agents/skills/demo1-conditional-local-git/skill.md", "agent_cost_order"): (
        "OK", [], "'DEMO1-GIT-LOCAL-FIRST' rule-name match, not an order claim.", "none"),
    (".agents/skills/demo1-git-secret-guard/skill.md", "commit"): (
        "OK", ["git_local_first"], "scan-gate internals — consistent.", "none"),
    (".agents/skills/demo1-git-vibe-workflow/skill.md", "commit"): (
        "OK", ["git_local_first"], "the vibe commit orchestrator — consistent.", "none"),
    (".agents/skills/demo1-git-vibe-workflow/references/recipes.md", "commit"): (
        "OK", ["git_local_first"], "conditional-commit recipe — consistent.", "none"),
    (".agents/skills/demo1-vibe-git-auto-continue/skill.md", "commit"): (
        "OK", ["git_local_first"], "foreign-staging preservation flow — consistent.", "none"),
    (".agents/skills/demo1-vibe-git-auto-continue/skill.md", "full_access"): (
        "OK", [],
        "'Never auto-approve the hard list' = content approval of secret "
        "material, not permission flags — different axis.",
        "none"),
    (".agents/skills/demo1-vibe-git-auto-continue/skill.md", "agent_cost_order"): (
        "OK", [], "GIT-LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/demo1-vibe-selfask-judge-auto/skill.md", "commit"): (
        "OK", ["git_local_first"],
        "L47-48 bans commits outside the single gate — same as the policy.",
        "none"),
    (".agents/skills/demo1-uaw-harmony-foundation/skill.md", "commit"): (
        "OK", ["git_local_first"],
        "skill-scope Don't ban; gated path unchanged.", "none"),
    (".agents/skills/demo1-uaw-source-reconciliation/references/feature-record.md", "commit"): (
        "OK", [], "feature-record template text.", "none"),
    (".agents/skills/demo1-codex-auto-decide/skill.md", "commit"): (
        "OK", ["git_local_first"],
        "D-rows mention push/commit inside the ASK_ONCE list — the correct "
        "boundary (irreversible asks stay ASK_ONCE).",
        "none"),
    (".agents/skills/demo1-codex-auto-decide/skill.md", "ask_hold"): (
        "OK", ["noquestion"],
        "the AUTO-decide table itself — ASK_ONCE list matches the newer rule.",
        "none"),
    (".agents/skills/demo1-invisible-eye/skill.md", "restart"): (
        "OK", [], "mechanism-contract reference — not a restart window.", "none"),
    (".agents/skills/demo1-meta-display-resume/skill.md", "restart"): (
        "OK", [], "investigation time budget (초), not restart window.", "none"),
    (".agents/skills/demo1-meta-display-webapp/skill.md", "restart"): (
        "OK", [], "investigation time budget, not restart window.", "none"),
    (".agents/skills/demo1-meta-display-simple-caption/skill.md", "restart"): (
        "OK", [], "caption/hint internal timing — not 18180 restart.", "none"),
    (".agents/skills/demo1-source-edit-three-way-preflight/skill.md", "agent_cost_order"): (
        "OK", [], "GIT-LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/demo1-rag-platform/skill.md", "agent_cost_order"): (
        "OK", [], "LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/demo1-rag-strategy-orchestration/skill.md", "agent_cost_order"): (
        "OK", [], "LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/demo1-skill-family-postprocessor/skill.md", "agent_cost_order"): (
        "OK", [], "GIT-LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/demo1-work-ledger/skill.md", "agent_cost_order"): (
        "OK", [], "GIT-LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/patchdrop-safe-patch-orchestrator/skill.md", "agent_cost_order"): (
        "OK", [], "GIT-LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/scoped-blocker-recovery/skill.md", "agent_cost_order"): (
        "OK", [], "GIT-LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/scoped-blocker-recovery/references/decision-table.md", "agent_cost_order"): (
        "OK", [], "LOCAL-FIRST rule-name match.", "none"),
    (".windsurf/rules/demo1-conditional-local-git.md", "agent_cost_order"): (
        "OK", [], "GIT-LOCAL-FIRST rule-name match.", "none"),
    (".windsurf/rules/demo1-hard-constraints.md", "agent_cost_order"): (
        "OK", [], "GIT-LOCAL-FIRST rule-name match.", "none"),
    (".agents/skills/index.md", "ask_hold"): (
        "OK", [],
        "index trigger text for stepwise-ask-report — the skill keeps an "
        "ASK_ONCE path for irreversible cases; index regenerated by tooling.",
        "none"),
    (".agents/skills/demo1-agent-admin-auto-session/skill.md", "ask_hold"): (
        "OK", ["admin_auto"],
        "L3-4 'would ask the user to log in' names the case the skill "
        "replaces; L27 질문 카드 lives inside the skill's Don't list.",
        "none"),
    (".agents/skills/demo1-desktop-canonical-goal-intake/skill.md", "ask_hold"): (
        "OK", ["noquestion"],
        "L47 'not a reason to ask the user' — negation, consistent.",
        "none"),
    (".agents/skills/demo1-gpu-power-fallback/skill.md", "ask_hold"): (
        "OK", ["noquestion"],
        "L53 질문 카드 금지 section — soft-auto, consistent.",
        "none"),
    (".agents/skills/demo1-lease-conflict-autoflow/skill.md", "ask_hold"): (
        "OK", ["noquestion"],
        "L27 'right before you would ask ... to end a lease' — names the "
        "handoff the tool performs instead.",
        "none"),
}

# directive candidate index for report grouping
CANDIDATE = {
    (".agents/skills/demo1-grokbot-role/skill.md", "full_access"): "C1",
    (".agents/skills/demo1-agy-grokbot-mode/skill.md", "full_access"): "C1",
    (".agents/skills/demo1-agy-directive-writer/references/grokbot-current/handover.md", "full_access"): "C1",
    ("agent-prompts/devin-agy-grokbot-upgrade-20261002/handover/handover.md", "full_access"): "C1",
    (".windsurf/rules/demo1-gpu-power-fallback.md", "gpu"): "C2",
    (".agents/skills/demo1-gpu-power-fallback/skill.md", "gpu"): "C2",
    (".agents/skills/demo1-agent-api-spend-guard/skill.md", "agent_cost_order"): "C3",
    (".agents/skills/demo1-api-routing-inventory/skill.md", "agent_cost_order"): "C3",
    (".agents/skills/demo1-grokbot-role/skill.md", "commit"): "C4",
    (".agents/skills/demo1-agent-admin-auto-session/skill.md", "admin"): "C5",
    (".agents/skills/demo1-stepwise-ask-report/skill.md", "ask_hold"): "C6",
    (".agents/skills/demo1-dev-reload/skill.md", "restart"): "C7",
    (".agents/skills/demo1-codex-auto-decide/skill.md", "restart"): "C7",
    (".agents/skills/demo1-agy-cli-entry/skill.md", "effort"): "C8",
    (".agents/skills/demo1-devin-task-fit/skill.md", "effort"): "C8",
}


def clip(text):
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= QUOTE_MAX else text[: QUOTE_MAX - 1] + "…"


AUTHORITY_SIDE = ("docs/agents-rules/", "AGENTS.md")

# A line only carries a *rule stance* worth adjudicating when it also bears a
# directive posture marker; plain mentions stay OK automatically.
STANCE = re.compile(
    r"금지|never\b|must not|do not|don't\b|forbidden|권장|권고|필수|required|"
    r"mandatory|HOLD|ASK_ONCE|ask\b|질문|승인|approval|prohibit|refus|"
    r"우선|first\b|last\b|마지막|최후|순서|order\b|default|기본|only\b|단일|"
    r"sole\b|금지|허용|allowed|무조건|절대|항상|every\b|always", re.IGNORECASE)


def is_authority_side(relpath):
    rel = relpath.replace("\\", "/")
    return rel.startswith(AUTHORITY_SIDE[0]) or rel == AUTHORITY_SIDE[1]


# Axis defaults for stance lines without an explicit adjudication entry.
# Each returns (verdict, evidence, note, action) or None (-> REVIEW).
def _ok(note):
    return ("OK", [], note, "")


def _default_commit(text):
    # A skill declaring "no commit/push" inside its own Don't scope is a
    # boundary statement — the gated one-commit path lives in
    # conditional-local-git / agent_git_vibe_commit.py, which these lines
    # neither deny nor duplicate.
    if re.search(r"agent_git_vibe_commit|conditional_local_git|one local commit|로컬 커밋 1", text, re.I):
        return _ok("references the gated commit path")
    if re.search(r"push|커밋|commit", text, re.I) and re.search(
            r"금지|never|no\b|do not|don't|forbidden|prohibit", text, re.I):
        return _ok("scope-boundary ban; single commit gate unchanged")
    return None


def _default_gpu(text):
    if re.search(r"GPU_LOST|gpu_lost|incident|사고|플래그|flag|lost", text, re.I):
        return _ok("incident-conditional phrasing")
    if re.search(r"3090.{0,30}(우선|first|primary)|로컬.{0,10}우선|local.?first", text, re.I):
        return ("REVIEW", [], "3090-first claim — check incident qualifier", "")
    return _ok("gpu mention")


def _default_restart(text):
    if re.search(r"15\s*분|15.?min|quiet", text, re.I):
        return ("REVIEW", [], "15-min window phrasing — check RELOAD_WINDOW/R1", "")
    return _ok("restart mention")


def _default_order(text):
    if re.search(r"로컬.{0,15}우선|local.?first|무료.{0,15}우선|free.?first|codex.{0,20}(1순위|first|credits)", text, re.I):
        return ("REVIEW", [], "pre-ECONOMY order claim — check date/scope", "")
    if re.search(r"Ollama.{0,15}(최후|마지막|last)|API.{0,15}우선|api.?first|OAuth.{0,10}우선", text, re.I):
        return _ok("consistent API-first/OAuth-first phrasing")
    return _ok("order mention")


_ASK_PROHIBIT = re.compile(
    r"never.{0,20}(ask|re-?ask)|금지|do not|don'?t|not ask|without ask|"
    r"avoid|skip|질문 카드 금지|질문 금지|묻지|물어보지|대신|instead|"
    r"never a|no quiz|카드 금지|승인 퀴즈", re.IGNORECASE)
_ASK_INSTRUCT = re.compile(
    r"asks?\b.{0,12}the user|ask user|ask go|go/no.?go|묻는다|물어|"
    r"질문 카드|사용자에게.{0,20}(물|질문|확인|승인)|승인 카드|"
    r"ask.{0,10}before|ask.{0,10}first|확인 카드|묻고", re.IGNORECASE)
_ASK_NEWVOCAB = re.compile(
    r"ASK_ONCE|AUTO|lease-wait|queued|default_answer|기본값|NEEDS_USER|"
    r"AUTO_DECIDED|SELFASK|self.?ask|HOLD.*=|holdPenalty|holds?\b", re.IGNORECASE)


def _default_ask(text):
    if _ASK_INSTRUCT.search(text) and not _ASK_PROHIBIT.search(text):
        if _ASK_NEWVOCAB.search(text):
            return _ok("ask inside AUTO/ASK_ONCE vocabulary")
        return ("REVIEW", [], "affirmative ask-user instruction", "")
    return _ok("noun/record/prohibition ask semantics")


AXIS_DEFAULT = {
    "commit": _default_commit,
    "gpu": _default_gpu,
    "restart": _default_restart,
    "agent_cost_order": _default_order,
    "ask_hold": _default_ask,
    "admin": lambda t: _ok("admin phrasing — auto/observe path consistent"),
}


def verdict_for(relpath, axis, lineno, superseded_lines, line_text):
    key3 = (relpath.lower(), axis, lineno)
    key2 = (relpath.lower(), axis)
    adj = ADJUDICATE.get(key3) or ADJUDICATE.get(key2)
    if adj:
        verdict, ev, note, action = adj
        if lineno in superseded_lines and verdict in ("CONFLICT", "STALE"):
            return "OK", ev, note + " [already SUPERSEDED-marked]", action
        return verdict, ev, note, action
    if is_authority_side(relpath):
        return "EVIDENCE", [], "authority-side line (counterparty text)", ""
    if lineno in superseded_lines:
        return "OK", [], "already SUPERSEDED-marked", ""
    if not STANCE.search(line_text):
        return "OK", [], "mention (no rule stance)", ""
    default = AXIS_DEFAULT.get(axis)
    if default:
        out = default(line_text)
        if out:
            return out
    return "REVIEW", [], "unadjudicated stance line", ""


ITEM_START = re.compile(r"^\s*([-*+]\s|\d+[.)]\s|\|\s|#+\s)")
LIST_BELOW = re.compile(r"list below|numbered list|아래\s*(목록|순서|1~4|1–4)|위\s*1~4|1\s*[-–~]\s*4", re.IGNORECASE)


def superseded_set(lines):
    """Lines a SUPERSEDED marker covers.

    - a marker on a line marks that line;
    - an indented-continuation marker also marks the preceding list item
      (item-start .. marker);
    - a table-row marker marks itself plus the previous table row;
    - a marker referencing a list *below* it additionally marks the first
      contiguous item-run that follows.
    """
    sup = set()
    n = len(lines)
    for i, ln in enumerate(lines):
        if "SUPERSEDED" not in ln:
            continue
        sup.add(i)
        if ln.lstrip().startswith("|"):
            j = i - 1
            if j >= 0 and lines[j].lstrip().startswith("|"):
                sup.add(j)
            continue
        if LIST_BELOW.search(ln):
            j = i + 1
            while j < n and not ITEM_START.match(lines[j]):
                j += 1
            while j < n and lines[j].strip() and (
                    ITEM_START.match(lines[j]) or lines[j][:1] in (" ", "\t")):
                sup.add(j)
                j += 1
        if ln[:1] in (" ", "\t"):
            j = i - 1
            while j >= 0 and lines[j].strip() and not ITEM_START.match(lines[j]):
                sup.add(j)
                j -= 1
            if j >= 0 and lines[j].strip():
                sup.add(j)
    return {i + 1 for i in sup if i < n}


def scan_file(relpath):
    hits = []
    full = os.path.join(ROOT, relpath)
    try:
        with open(full, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return hits
    superseded_lines = superseded_set(lines)
    for i, ln in enumerate(lines, 1):
        for axis, pats in COMPILED.items():
            if not any(p.search(ln) for p in pats):
                continue
            key = (relpath.lower(), axis)
            verdict, ev, note, action = verdict_for(
                relpath, axis, i, superseded_lines, ln)
            hits.append({
                "file": relpath, "line": i, "axis": axis,
                "candidate": CANDIDATE.get(key, ""),
                "quote": clip(ln), "verdict": verdict,
                "evidence": ev, "note": note, "action": action})
    return hits


def scan_uaw():
    """UAW.txt lines carrying user-intent evidence for the axes."""
    out = []
    full = os.path.join(ROOT, UAW)
    if not os.path.isfile(full):
        return out
    pats = {
        "agent_cost_order": re.compile(r"API/OAuth|Ollama 최후|우선", re.I),
        "gpu": re.compile(r"GPU_LOST|3090|3060|1143[45]", re.I),
    }
    with open(full, "r", encoding="utf-8", errors="replace") as fh:
        for i, ln in enumerate(fh, 1):
            for axis, p in pats.items():
                if p.search(ln):
                    out.append({"line": i, "axis": axis, "quote": clip(ln)})
                    break
    return out


def main():
    all_hits = []
    for rel in SCAN_FILES:
        all_hits.extend(scan_file(rel))
    uaw_hits = scan_uaw()

    counts = {}
    for h in all_hits:
        counts[h["verdict"]] = counts.get(h["verdict"], 0) + 1
    per_axis = {}
    for h in all_hits:
        per_axis.setdefault(h["axis"], {"hits": 0})
        per_axis[h["axis"]]["hits"] += 1

    doc = {
        "schema": "awx.skill-contradiction-scan.v1",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "root": ROOT,
        "filesScanned": len(SCAN_FILES),
        "verdictCounts": counts,
        "perAxis": per_axis,
        "authority": AUTHORITY,
        "uawEvidence": uaw_hits,
        "hits": all_hits,
    }

    outdir = os.path.join(ROOT, OUT_DIR)
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8",
              newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    md = []
    md.append("# skill-contradiction scan report\n")
    md.append(f"- generated: {doc['generatedAtUtc']}")
    md.append(f"- files scanned: {len(SCAN_FILES)}")
    md.append(f"- verdicts: " + ", ".join(
        f"{k}={v}" for k, v in sorted(counts.items())) + "\n")
    md.append("## Authority (newest wins)\n")
    for k, v in AUTHORITY.items():
        md.append(f"- `{k}` — {v}")
    md.append("\n## Findings\n")
    cur = None
    for h in sorted(all_hits, key=lambda x: (x["verdict"] != "CONFLICT",
                                             x["axis"], x["file"], x["line"])):
        if h["axis"] != cur:
            cur = h["axis"]
            md.append(f"### {cur} — {AXES[cur]['title']}\n")
        md.append(f"- **{h['verdict']}** `{h['file']}:{h['line']}`"
                  + (f" [{h['candidate']}]" if h["candidate"] else "")
                  + f"\n  > {h['quote']}"
                  + (f"\n  evidence: {'; '.join(h['evidence'])}" if h["evidence"] else "")
                  + (f"\n  note: {h['note']}" if h["note"] else "")
                  + (f"\n  action: {h['action']}" if h["action"] else ""))
    md.append("\n## UAW.txt evidence\n")
    for u in uaw_hits:
        md.append(f"- UAW.txt:{u['line']} [{u['axis']}] {u['quote']}")
    with open(os.path.join(outdir, "report.md"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write("\n".join(md) + "\n")

    print(json.dumps({"filesScanned": len(SCAN_FILES),
                      "verdictCounts": counts,
                      "review": sum(1 for h in all_hits
                                    if h["verdict"] == "REVIEW")},
                     ensure_ascii=False))
    return 0 if not any(h["verdict"] in ("CONFLICT", "REVIEW")
                        for h in all_hits) else 2


if __name__ == "__main__":
    sys.exit(main())
