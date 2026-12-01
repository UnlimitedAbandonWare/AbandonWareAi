#!/usr/bin/env python3
"""devin_uaw_priority_harmony.py - Devin SWE-2 × UAW.txt Priority Harmony Orchestrator.

Implements the 5 prioritized harmony mechanisms from UAW.txt:
- P1: Anti-Fragile Circuit Breaker & Silent Failure Shield (No-op diff & fake pass blocker)
- P2: Anchor-Based Context Compression (Scope narrowing to 1-3 files)
- P3: Dynamic Gear Arbiter (Standard, Brave, Hypernova, Safe)
- P4: Boltzmann Softmax Annealing Task Scheduler (THE ONE priority calculation)
- P5: Role Harmony (Devin = API/Server, Local = Harness, Codex = SOL 6.1, 30s auto-approve)

Task ranking also applies the UAW.txt [uaw:core-priority-and-device-adapters]
band order P0 (/chat core) -> P1 (device adapters) -> P2 (central verify
cycle) -> P3 (aux surfaces) as the primary precedence; duplicate queued task
ids collapse to a single entry.

Usage:
  python -B scripts/devin_uaw_priority_harmony.py --status
  python -B scripts/devin_uaw_priority_harmony.py --rank-tasks [--queue data/agent-queue/devin.md]
  python -B scripts/devin_uaw_priority_harmony.py --dispatch "18180 재기동 및 Caddy 엔드포인트 검증" [--dry-run]
  python -B scripts/devin_uaw_priority_harmony.py --verify <red_green_receipt_dir>
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import socket
import sys
from pathlib import Path

if __package__:
    from . import run_verified_command as evidence
else:
    import run_verified_command as evidence

# Safe stdout encoding for Windows cp949 console
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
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

# P2 Domain Anchor Map (Anchor-Based Context Compression, UAW §38, §4409)
DOMAIN_ANCHORS = {
    "server": {
        "keywords": ["서버", "18180", "18190", "재기동", "start-rag", "포트", "port", "restart"],
        "anchors": ["Start-RAG.bat", "docs/PRIMARY_SURFACE.md"],
        "gear": "Hypernova",
    },
    "caddy": {
        "keywords": ["caddy", "https", "ssl", "tls", "인증서", "리버스 프록시", "443"],
        "anchors": ["docs/agents-rules/DEMO1-CADDY-AUTO-TLS.md", "docs/PRIMARY_SURFACE.md"],
        "gear": "Hypernova",
    },
    "api": {
        "keywords": ["api", "gemini", "openai", "soniox", "grounding", "검색", "외부", "호출", "토큰"],
        "anchors": ["main/java/com/example/lms/service/ChatWorkflow.java"],
        "gear": "Brave",
    },
    "display": {
        "keywords": ["디스플레이", "렌즈", "lens", "meta", "안경", "caption", "캡션"],
        "anchors": ["main/resources/static/assets/display/meta/receiver.js", "docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md"],
        "gear": "Standard",
    },
    "awx_lens": {
        "keywords": ["awx lens", "awx 렌즈"],
        "anchors": ["main/resources/static/assets/display/receiver.js", "main/resources/static/assets/display/receiver.html"],
        "gear": "Standard",
    },
    "g2": {
        "keywords": ["g2", "even realities", "even hub", "이븐"],
        "anchors": ["main/resources/static/assets/g2-connect/app.js", "docs/kb/even-g2-agent-mechanism-core.md"],
        "gear": "Standard",
    },
    "timeout": {
        "keywords": ["타임아웃", "timeout", "지연", "latency", "응답", "워크플로우", "workflow"],
        "anchors": ["main/java/com/example/lms/service/ChatWorkflow.java"],
        "gear": "Standard",
    },
}


# UAW.txt [uaw:core-priority-and-device-adapters] (2026-11-26): strict work
# priority P0 (/chat web chat·RAG·memory·answer quality·tool calls) ->
# P1 (com.example.lms.device.* adapters) -> P2 (chat_patch_verify_cycle.py
# central build/restart/verify/rollback) -> P3 (/interview aux surfaces).
UAW_PRIORITY_BANDS = ("P0", "P1", "P2", "P3")

# Keyword signals per band. ASCII keywords match on [A-Za-z0-9_] boundaries so
# "chat" cannot hit "chat_patch_verify_cycle" and "rag" cannot hit "fragment";
# non-ASCII keywords match as plain substrings.
UAW_BAND_KEYWORDS = {
    "P0": (
        "chat", "채팅", "웹 채팅", "웹채팅", "chatui", "chat-ui", "chat_ui",
        "chatworkflow", "chatservice", "chatapi",
        "rag", "ragorchestrator", "ragpipeline",
        "검색", "search", "web search", "websearch",
        "메모리", "memory", "답변", "answer", "답변 품질", "answer quality",
        "정확도",
        "도구 호출", "tool call", "toolcall", "tool 호출",
        "grounding", "그라운딩",
        "프롬프트", "prompt", "promptbuilder",
        "rerank", "재랭킹", "리랭킹", "hybridretriever",
        "18180", "18190", "caddy", "abandonwareai", "kro.kr",
        "llm", "model", "모델", "api", "provider", "프로바이더",
        "서버", "server", "재기동", "restart", "헬스체크", "health check",
        "health",
        "스트리밍", "streaming", "스트림", "sse",
    ),
    "P1": (
        "com.example.lms.device", "devicesurface", "device surface",
        "device-surface", "deviceregistry", "devicegateway",
        "devicesurfacegateway", "deviceadapter",
        "device", "디바이스", "기기", "외부 기기", "외부기기", "모듈형",
        "meta-rayban-display", "rayban", "메타 디스플레이", "meta display",
        "smartphone-dabark", "dabark", "스마트폰", "smartphone",
        "even-g2", "even g2", "even realities", "even hub", "evenhub",
        "이븐", "g2", "g2-connect", "g2connect",
        "wearable", "웨어러블",
        "web-chat", "webchat",
        "디스플레이", "display", "렌즈", "lens", "lenses",
        "lens_visual_check",
        "안경", "글래스", "glasses", "캡션", "caption", "captions",
        "conversate", "receiver.js", "assets/display", "display/receiver",
    ),
    "P2": (
        "chat_patch_verify_cycle", "chatpatchverifycycle",
        "patch_verify_cycle", "chat-patch-verify", "deploy-verify",
        "deployverify", "chatdeployverify",
        "verify cycle", "verification cycle", "verify-cycle",
        "central_exec_coordinator", "enqueue-verify", "enqueue_verify",
        "resolve-verify",
        "safe restart", "safe-restart", "안전 재시작", "안전재시작",
        "롤백", "rollback", "auto-rollback", "자동 롤백",
        "중앙 검증", "중앙 빌드", "중앙 배포", "중앙 포트", "중앙 재시작",
        "중앙 실행",
        "central verify", "central build", "central deploy",
        "central restart", "central pipeline",
        "deploy", "배포", "deployment",
    ),
    "P3": (
        "interview", "인터뷰",
        "보조 표면", "보조 페이지", "auxiliary surface", "auxiliary page",
        "debug-only", "디버그 전용", "디버그 페이지", "debug page",
    ),
}

_UAW_TEXT_KEYS = (
    "desc", "description", "text", "title", "prompt", "goal", "task",
    "brief", "id", "name", "task_id", "label", "summary",
    "files", "targets", "keywords",
)


def _band_regex(keyword: str) -> re.Pattern:
    escaped = re.escape(keyword)
    left = r"(?<![A-Za-z0-9_])" if keyword[0].isalnum() or keyword[0] == "_" else ""
    right = r"(?![A-Za-z0-9_])" if keyword[-1].isalnum() or keyword[-1] == "_" else ""
    return re.compile(left + escaped + right, re.IGNORECASE)


_UAW_BAND_RES = {
    band: tuple(_band_regex(kw) for kw in keywords)
    for band, keywords in UAW_BAND_KEYWORDS.items()
}


def classify_uaw_band(*texts) -> str | None:
    """UAW band for free text; None when no band signal matches.

    Each band counts distinct keyword hits over the joined text; the band with
    the most hits wins and ties resolve to the earlier (higher-priority) band,
    matching the P0 -> P3 precedence declared in UAW.txt.
    """
    blob = "\n".join(str(t) for t in texts if t)
    if not blob.strip():
        return None
    best_band, best_hits = None, 0
    for band in UAW_PRIORITY_BANDS:
        hits = sum(1 for rx in _UAW_BAND_RES[band] if rx.search(blob))
        if hits > best_hits:
            best_band, best_hits = band, hits
    return best_band


def _task_texts(task: dict):
    for key in _UAW_TEXT_KEYS:
        value = task.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            yield value
        elif isinstance(value, (list, tuple)):
            yield " ".join(str(v) for v in value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            yield str(value)


def task_uaw_band(task: dict) -> str | None:
    """UAW band for one queued task: an explicit valid field wins, else the
    band is classified from the task's text fields."""
    for key in ("uaw_band", "band", "priority_band"):
        value = task.get(key)
        if isinstance(value, str) and value.strip().upper() in UAW_PRIORITY_BANDS:
            return value.strip().upper()
    return classify_uaw_band(*_task_texts(task))


# devin.md-style queue lines: ``- [ ] <brief> | <id> | <P0..P3> | <agent> | <state>``
QUEUE_TASK_RE = re.compile(r"^\s*-\s*\[\s\]\s*(?P<body>.*\S)\s*$")
QUEUE_HEADER_RE = re.compile(r"^\s*#{1,6}\s+(?P<title>.*\S)\s*$")
QUEUE_PRIORITY_RE = re.compile(r"^P[0-3]$", re.IGNORECASE)
QUEUE_PRIORITY_PENALTY = {"P0": 4.0, "P1": 3.0, "P2": 2.0, "P3": 1.0}


def load_queue_tasks(path) -> list[dict]:
    """Read open ``- [ ]`` lines from a devin.md-style work queue (read-only).

    The brief filename is the task identity: later pipe fields vary by era
    (``| id | P0 | agent | open``, ``| P1 | lane | QUEUED ... |``, batch tags),
    so the first ``P[0-3]`` token anywhere after the brief supplies the
    user-priority penalty (P0=4.0 .. P3=1.0, otherwise 1.0). Each task keeps
    the nearest ``##`` section header plus the brief name as classification
    text. The queue's own P-label is a user-priority axis; the UAW band is
    classified separately.
    """
    tasks = []
    header = ""
    try:
        lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return tasks
    for raw in lines:
        header_match = QUEUE_HEADER_RE.match(raw)
        if header_match:
            header = header_match.group("title").strip()
            continue
        task_match = QUEUE_TASK_RE.match(raw)
        if not task_match:
            continue
        fields = [f.strip() for f in task_match.group("body").split("|")]
        brief = fields[0] if fields else ""
        if not brief:
            continue
        qpri = ""
        for field in fields[1:]:
            if QUEUE_PRIORITY_RE.match(field or ""):
                qpri = field
                break
        penalty = QUEUE_PRIORITY_PENALTY.get(qpri.upper(), 1.0)
        desc = " ".join(part for part in (header, brief) if part)
        tasks.append({
            "id": brief,
            "desc": desc,
            "brief": brief,
            "queue_ref": fields[1] if len(fields) > 1 else None,
            "queue_priority": qpri or None,
            "penalty": penalty,
        })
    return tasks


def check_port(host: str, port: int, timeout: float = 0.5) -> bool:
    """Check TCP reachability of a port."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_devin_fleet_status() -> dict:
    """Returns Devin fleet slots and local runtime status."""
    active_runs = 0
    runs_dir = REPO_ROOT / "data" / "agent-handoff" / "devin" / "runs"
    if runs_dir.exists():
        active_runs = len([p for p in runs_dir.glob("*.json") if "running" in p.name.lower()])

    max_slots = 20
    available_slots = max(0, max_slots - active_runs)

    ports = {
        "18180 (Main)": check_port("127.0.0.1", 18180),
        "18190 (Isolated)": check_port("127.0.0.1", 18190),
        "443 (Caddy HTTPS)": check_port("127.0.0.1", 443),
        "11434 (Ollama)": check_port("127.0.0.1", 11434),
    }

    return {
        "target_parallel": 10,
        "max_slots": max_slots,
        "active_runs": active_runs,
        "available_slots": available_slots,
        "ports": ports,
    }


def _task_identity(task: dict) -> str:
    """Dedupe key for a queued task: an explicit id wins, else the canonical
    task body, so re-queued duplicates are emitted exactly once."""
    for key in ("id", "task_id", "name", "key", "brief"):
        value = task.get(key)
        if isinstance(value, str) and value.strip():
            return "id:" + value.strip()
        if value is not None and not isinstance(value, (dict, list, tuple, set)):
            return "id:" + str(value)
    return "body:" + json.dumps(task, sort_keys=True, default=str,
                                ensure_ascii=False)


def compute_boltzmann_ranking(tasks: list[dict]) -> list[dict]:
    """P4 + UAW band precedence: Boltzmann weights over a band-dominated score.

    UAW.txt [uaw:core-priority-and-device-adapters] orders work strictly
    P0 (/chat core) -> P1 (device adapters) -> P2 (central verify cycle) ->
    P3 (aux surfaces). The emitted order is lexicographic on
    (band component, penalty); the Boltzmann weight uses
    score_i = component_i * gap + delta_i with gap wider than the penalty
    spread, so the softmax respects the same precedence whenever the composed
    scores stay finite. Duplicate queued tasks collapse to their first entry.

    tau = max(0.15, 1 / ln(2.0 + N))
    w_i = exp((score_i - max(score)) / tau) / sum(exp((score_j - max(score)) / tau))
    """
    unique, seen = [], set()
    for task in tasks:
        key = _task_identity(task)
        if key not in seen:
            seen.add(key)
            unique.append(task)

    n = len(unique)
    if n == 0:
        return []

    tau = max(0.15, 1.0 / math.log(2.0 + n))
    deltas = [t.get("penalty", 1.0) for t in unique]
    if any(type(delta) not in (int, float) or not math.isfinite(delta) for delta in deltas):
        raise ValueError("task penalties must be finite numbers")

    bands = [task_uaw_band(t) for t in unique]
    band_rank = {band: idx for idx, band in enumerate(UAW_PRIORITY_BANDS)}
    components = [
        len(UAW_PRIORITY_BANDS) - band_rank[band] if band in band_rank else 0
        for band in bands
    ]

    if any(components):
        spread = max(deltas) - min(deltas)
        gap = 2.0 * (spread + 1.0) if math.isfinite(spread) else 2.0e6
        scores = [c * gap + d for c, d in zip(components, deltas)]
        if not all(math.isfinite(s) for s in scores):
            scores = list(deltas)
    else:
        scores = list(deltas)

    max_score = max(scores)
    exp_scores = [math.exp((s - max_score) / tau) for s in scores]
    # The maximum finite score contributes exp(0), so the sum is at least one.
    sum_exp = sum(exp_scores)

    entries = []
    for i, t in enumerate(unique):
        entry = dict(t)
        entry["weight"] = exp_scores[i] / sum_exp
        entry["tau"] = round(tau, 4)
        entry["uaw_band"] = bands[i]
        entries.append(entry)

    # Lexicographic (band, penalty) keeps UAW precedence exact even where the
    # composed softmax score would underflow; ties keep queue order.
    order = sorted(range(n), key=lambda i: (components[i], deltas[i]),
                   reverse=True)
    return [entries[i] for i in order]


def anchor_compress(text: str, custom_files: list[str] | None = None) -> tuple[str, list[str]]:
    """P2: Anchor-Based Context Compression (UAW §38, §4409).

    Extracts core domain anchors and narrows file targets to <= 3 files.
    """
    if custom_files:
        return "Custom", custom_files[:3]

    text_lower = text.lower()
    matched_gear = "Standard"
    target_files = []
    context_files = []
    named_other_display = any(
        keyword in text_lower
        for domain in ("awx_lens", "g2")
        for keyword in DOMAIN_ANCHORS[domain]["keywords"]
    )

    for domain, info in DOMAIN_ANCHORS.items():
        if domain == "display" and named_other_display and "meta" not in text_lower:
            continue
        if any(kw in text_lower for kw in info["keywords"]):
            matched_gear = info["gear"]
            target_files.append(info["anchors"][0])
            context_files.extend(info["anchors"][1:])

    if not target_files:
        target_files = ["docs/PRIMARY_SURFACE.md"]

    # Give each matched domain its primary file before filling with context.
    unique_files = list(dict.fromkeys(target_files + context_files))[:3]
    return matched_gear, unique_files


def synthesize_user_plus(text: str, gear: str) -> str:
    """P5: Synthesize a reversible intelligent PLUS guard (DEMO1-USER-IDEA-PLUS)."""
    if gear == "Hypernova":
        return "18180 포트 바인딩 확인 후 헬스체크 검증 및 Caddy 프록시 응답 헤더 확인 추가"
    elif gear == "Brave":
        return "외부 API 호출 실패 시 fail-soft 모의 응답(Mock Fallback) 방어 로직 추가"
    else:
        return "결과 검증 시 focused smoke test 실행 및 No-op diff 방어 영수증 확인 추가"


def compose_devin_brief(prompt: str, gear: str, files: list[str], plus: str) -> str:
    """Composes a standard Devin SWE-2 directive incorporating P1-P5 harmony."""
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    files_str = "\n".join(f"- `{f}`" for f in files)

    brief = f"""{STANDARD_DEVIN_SKILL_PRESET}

# DEVIN WORK DIRECTIVE - UAW PRIORITY HARMONY
- Created: {timestamp}
- Execution Gear (P3): {gear} Gear
- Coordination rules: docs/agents-rules/DEMO1-CODEX-SUPERVISOR-ORCHESTRATOR.md
- Auto-Approve: ENABLED (DEMO1-TIMEOUT-AUTO-APPROVE 30s timeout auto-proceed)

## 1. USER IDEA + SMART PLUS (P5)
- USER IDEA: {prompt}
- AGENT PLUS: {plus}

## 2. ANCHOR-BASED SCOPE (P2 Compression)
Target files (max 3 files):
{files_str}

PROTECTED FILES (NEVER MODIFY):
- `.env*`, `.secrets`, `auth.json`, security credential stores
- Core git tracking files

## 3. ANTI-FRAGILE RECEIPT CONTRACT (P1 Shield)
[ANTI-STOP]
- Do not stop with empty output or silent failures.
- No-op diffs (0 lines changed) are treated as FAIL_SILENT_NOOP.
- An exit code of 0 without running actual tests is treated as FAIL_ZERO_TEST.

[RECEIPT-CHECK]
- Verify actual test execution using focused test runner:
  `powershell -ExecutionPolicy Bypass -File scripts/run-smoke.ps1` or focused Gradle test.
- Record focused test execution with `run_verified_command.py` and verify the bound RED/GREEN pair.

## 4. REPORT CONTRACT
On completion, provide a concise 4-line summary:
VERDICT: PASS / FAIL
GEAR: {gear} Gear
RECEIPT: 실호출 N, 비밀 열람 0, diff N줄, 테스트 N건 통과, 종료 시 lease 0
NEXT: <한 줄 후속 권장 조치>
"""
    return brief


def verify_recorded_improvement(target: str) -> dict:
    """Verify the same regression before/after a source change, using existing receipts.

    The pair directory contains RED/run.json and GREEN/run.json produced by
    run_verified_command with one request contract. Hashes detect local drift;
    they do not authenticate a worker or prove deployment to a running server.
    """
    failed = {"verdict": "FAIL", "reason": "EVIDENCE_NEEDED",
              "action": "Record bound RED and GREEN runs with run_verified_command"}
    try:
        root = REPO_ROOT.resolve()
        supplied = Path(target)
        supplied = supplied if supplied.is_absolute() else root / supplied
        output = supplied.resolve()
        if not output.is_relative_to(root) or not output.is_dir():
            raise ValueError("receipt-pair-missing-or-outside-root")
        # Check the entire supplied path, including phase directories and run.json,
        # before the validator can read receipt content. Reuse its canonical-file guard.
        relative = supplied.relative_to(root).as_posix()
        for phase in ("RED", "GREEN"):
            evidence.exact_file(root, relative + "/" + phase + "/run.json")
        checked = [evidence.validate_bound_receipt(output / phase,
            expected_phase=phase, expected_root=root) for phase in ("RED", "GREEN")]
        if any(not row["ok"] for row in checked):
            raise ValueError("receipt-pair-unconfirmed")
        red, green = (row["report"] for row in checked)
        bindings = [{k: v for k, v in row["contractBinding"].items() if k != "phase"}
                    for row in (red, green)]
        if bindings[0] != bindings[1] or red["argvSha256"] != green["argvSha256"]:
            raise ValueError("regression-contract-mismatch")
        if (red["runId"] == green["runId"] or
                datetime.datetime.fromisoformat(red["endedAt"]) >
                datetime.datetime.fromisoformat(green["startedAt"])):
            raise ValueError("regression-run-order-invalid")
        identities = [{row["path"]: row["sha256"] for row in report["sourceIdentity"]}
                      for report in (red, green)]
        tests = bindings[0]["testFiles"]
        if any(identities[0][name] != identities[1][name] for name in tests):
            raise ValueError("regression-tests-changed")
        changed = sum(identities[0][name] != identities[1][name]
                      for name in bindings[0]["sourceFiles"])
        if not changed:
            raise ValueError("source-change-unobserved")
        return {"verdict": "PASS", "reason": "BOUND_RED_GREEN_VERIFIED",
                "action": "Review this tested change; runtime deployment remains unverified",
                "red_run_id": red["runId"], "green_run_id": green["runId"],
                "tests_run": green["totals"]["tests"] - green["totals"]["skipped"],
                "changed_sources": changed, "runtime_verified": False}
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        # Do not echo user-controlled paths or raw parser/provider errors.
        return failed


def main():
    parser = argparse.ArgumentParser(description="Devin SWE-2 × UAW Priority Harmony Orchestrator")
    parser.add_argument("--status", action="store_true", help="Check Devin fleet & local runtime ports")
    parser.add_argument("--rank-tasks", action="store_true", help="Calculate Boltzmann task ranking (P4 + UAW P0->P3)")
    parser.add_argument("--queue", type=str, help="Rank open '- [ ]' tasks from a devin.md-style queue file instead of samples")
    parser.add_argument("--dispatch", type=str, help="Compose and save a Devin work brief (P1-P5)")
    parser.add_argument("--files", type=str, help="Comma-separated target files override")
    parser.add_argument("--dry-run", action="store_true", help="Preview brief without writing to Downloads")
    parser.add_argument("--verify", type=str, help="Verify a directory containing bound RED and GREEN receipts")
    parser.add_argument("--json", action="store_true", help="Output JSON format")

    args = parser.parse_args()

    if args.status:
        status = get_devin_fleet_status()
        if args.json:
            print(json.dumps(status, indent=2))
        else:
            print("=== DEVIN SWE-2 × UAW FLEET STATUS ===")
            print(f"Target Parallel : {status['target_parallel']}")
            print(f"Active Runs     : {status['active_runs']} / {status['max_slots']}")
            print(f"Available Slots : {status['available_slots']}")
            print("\n--- Ports Reachability ---")
            for p, state in status["ports"].items():
                mark = "[OK]" if state else "[DOWN]"
                print(f"  {p:<20}: {mark}")
        return 0

    if args.rank_tasks:
        if args.queue:
            candidates = load_queue_tasks(args.queue)
        else:
            # Sample candidate tasks spanning the UAW P0->P3 bands (penalties
            # deliberately inverted to show band precedence dominates).
            candidates = [
                {"id": "TASK-INTERVIEW-SPLIT", "desc": "/interview 보조 페이지 분리", "penalty": 4.6},
                {"id": "TASK-VERIFY-CYCLE", "desc": "chat_patch_verify_cycle 중앙 빌드·검증·롤백", "penalty": 3.9},
                {"id": "TASK-G2-ADAPTER", "desc": "Even G2 안경 디스플레이 어댑터 연결", "penalty": 3.4},
                {"id": "TASK-CHAT-QUALITY", "desc": "/chat 답변 품질·RAG 검색 개선", "penalty": 2.2},
                {"id": "TASK-DOCS-TYPO", "desc": "문서 오타 수정", "penalty": 4.8},
            ]
        ranked = compute_boltzmann_ranking(candidates)
        if not ranked:
            if args.json:
                print("[]")
            else:
                print("=== BOLTZMANN SOFTMAX TASK RANKING (P4 + UAW P0->P3) ===")
                print("(no open tasks)")
            return 0
        if args.json:
            print(json.dumps(ranked, indent=2))
        else:
            print("=== BOLTZMANN SOFTMAX TASK RANKING (P4 + UAW P0->P3) ===")
            for i, t in enumerate(ranked):
                band = t.get("uaw_band") or "UNSCOPED"
                desc = t.get("desc") or t.get("id", "")
                print(f"[{i+1}] {t.get('id', '-')} (band={band}, w={t['weight']:.4f}, penalty={t.get('penalty', 1.0)}) : {desc}")
            print(f"\n=> THE ONE TASK: {ranked[0].get('id', '-')} ({ranked[0].get('desc', '')})")
        return 0

    if args.dispatch:
        custom_files = [f.strip() for f in args.files.split(",")] if args.files else None
        gear, target_files = anchor_compress(args.dispatch, custom_files)
        plus = synthesize_user_plus(args.dispatch, gear)
        brief = compose_devin_brief(args.dispatch, gear, target_files, plus)

        if args.dry_run:
            if args.json:
                print(json.dumps({"gear": gear, "target_files": target_files, "plus": plus, "brief": brief}, indent=2))
            else:
                print(brief)
        else:
            # Write to Downloads
            downloads_dir = Path(os.environ.get("USERPROFILE", "C:/Users/nninn")) / "Downloads"
            today = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            clean_name = re.sub(r"[^a-zA-Z0-9_-]", "_", args.dispatch[:20]).strip("_")
            out_file = downloads_dir / f"PASTE_DEVIN_{clean_name}_{today}.txt"
            out_file.write_text(brief, encoding="utf-8")

            if args.json:
                print(json.dumps({"status": "SAVED", "path": str(out_file), "gear": gear}, indent=2))
            else:
                print("VERDICT: SAVED")
                print(f"GEAR: {gear} Gear")
                print(f"BRIEF: {out_file}")
                print(f"PLUS: {plus}")
        return 0

    if args.verify:
        res = verify_recorded_improvement(args.verify)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"VERDICT: {res['verdict']}")
            print(f"REASON : {res['reason']}")
            print(f"ACTION : {res['action']}")
        return 0 if res["verdict"] == "PASS" else 2

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
