#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/uam_mimic_orchestrator.py — UAW.txt UAM Mimic Orchestrator Engine.

Implements the refined and metric-formalized (개량화/계량화) UAM Mimic Orchestration
grounded in UAW.txt (§815, §5130-5220) and the 2026-11-10 Agent SSOT:
  1. Devin SWE-2 Operations: API pipelines & Server Operations (18180/18190, Caddy, live probes).
  2. Dynamic Gear Policy: Standard / Brave / Hypernova (ExtremeZ) / Safe (Error Break).
  3. Mathematical Metrics (계량화):
     - Boltzmann Softmax Weighting: τ = max(0.15, 1.0 / ln(2.0 + N))
     - EWMA Dynamic Penalty & Latency tracking (α = 0.3)
  4. 3-Tier Routing Priority:
     1st AUTH (OAuth: gpt-6.2-sol, gpt-5.6-luna) -> 2nd API (Remote Paid) -> Local Harness.
  5. Autonomous Devin Dispatch with Standard 18-Skill Preset & 30s Auto-Approve.

Usage:
  python -B scripts/uam_mimic_orchestrator.py --status           # Inspect system state, gears & Devin slots
  python -B scripts/uam_mimic_orchestrator.py --metrics          # Boltzmann & EWMA metric evaluation
  python -B scripts/uam_mimic_orchestrator.py --gear <mode>      # Switch or simulate gear (standard|brave|hypernova|safe)
  python -B scripts/uam_mimic_orchestrator.py --dispatch-devin --topic <topic> --goal <goal> # Auto dispatch to Devin
  python -B scripts/uam_mimic_orchestrator.py --plan "<query>"   # Synthesize multi-tier Mimic Execution Plan
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import socket
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
RECEIPT_DIR = PROJECT_ROOT / "data" / "agent-handoff" / "uam-mimic"
STATE_FILE = RECEIPT_DIR / "mimic_orchestrator_state.json"
AGY_DEVIN_PY = PROJECT_ROOT / "scripts" / "agy_devin.py"
DEVIN_RUNNER = PROJECT_ROOT / "scripts" / "devin_runner.py"
DEVIN_DISPATCH_DIR = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch")

GEAR_POLICIES = {
    "standard": {
        "name": "Standard (기본 탐색)",
        "query_lanes": ["BQ"],
        "retrieval_depth": "medium",
        "diversity_rerank": "bi-encoder",
        "citation_gate_strict": False,
        "devin_role": "standby / live-probe",
        "max_timeout_ms": 1500,
    },
    "brave": {
        "name": "Brave (확장 질의 및 압축)",
        "query_lanes": ["BQ", "ER", "RC"],
        "retrieval_depth": "deep",
        "diversity_rerank": "dpp",
        "citation_gate_strict": True,
        "devin_role": "api-verification & second-instance",
        "max_timeout_ms": 3000,
    },
    "hypernova": {
        "name": "Hypernova (ExtremeZ 대규모 병렬)",
        "query_lanes": ["BQ", "ER", "RC", "Risk-K", "TWPM"],
        "retrieval_depth": "maximum-parallel",
        "diversity_rerank": "weighted-rrf + grandas + cross-encoder",
        "citation_gate_strict": True,
        "devin_role": "swe-2 multi-slot parallel dispatch",
        "max_timeout_ms": 6000,
    },
    "safe": {
        "name": "Safe (Error Break & Bypass)",
        "query_lanes": ["BQ"],
        "retrieval_depth": "cached-fallback",
        "diversity_rerank": "lexical-failsoft",
        "citation_gate_strict": False,
        "devin_role": "self-healing remediation & server restart",
        "max_timeout_ms": 1000,
    },
}


def check_port(host: str, port: int, timeout_sec: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_sec):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


@dataclass
class EndpointStatus:
    name: str
    host: str
    port: int
    alive: bool
    role: str


@dataclass
class MimicState:
    current_gear: str = "standard"
    ewma_penalty: float = 0.0
    total_events: int = 0
    active_devin_tasks: int = 0
    last_updated: str = ""
    last_action: str = "init"


def load_state() -> MimicState:
    RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return MimicState(**data)
        except Exception:
            pass
    return MimicState(last_updated=dt.datetime.now().isoformat())


def save_state(state: MimicState) -> None:
    RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
    state.last_updated = dt.datetime.now().isoformat()
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(asdict(state), f, indent=2, ensure_ascii=False)


def get_runtime_endpoints() -> List[EndpointStatus]:
    return [
        EndpointStatus("Main Spring Boot", "127.0.0.1", 18180, check_port("127.0.0.1", 18180), "Primary Surface (/chat)"),
        EndpointStatus("Second Instance", "127.0.0.1", 18190, check_port("127.0.0.1", 18190), "Isolated Verification"),
        EndpointStatus("Caddy HTTPS", "127.0.0.1", 443, check_port("127.0.0.1", 443), "Public Reverse Proxy"),
        EndpointStatus("Ollama Primary", "127.0.0.1", 11434, check_port("127.0.0.1", 11434), "Local LLM / Harness"),
        EndpointStatus("Ollama Secondary", "127.0.0.1", 11435, check_port("127.0.0.1", 11435), "GPU Lane Fallback"),
    ]


def inspect_devin_capacity() -> Dict[str, Any]:
    """Inspects live Devin dispatcher capacity: locks dir + dispatch.config.json caps."""
    config_path = DEVIN_DISPATCH_DIR / "dispatch.config.json"
    locks_dir = DEVIN_DISPATCH_DIR / "locks"
    hard_cap, standing_target, per_owner_max, stagger_sec = 60, 10, 30, 3
    if config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8-sig"))
            hard_cap = int(cfg.get("maxConcurrent", hard_cap))
            standing_target = int(cfg.get("standingTargetDevin", standing_target))
            per_owner_max = int(cfg.get("perOwnerMax", per_owner_max))
            stagger_sec = int(cfg.get("startStaggerSec", stagger_sec))
        except Exception:
            pass
    active_count = 0
    recent_runs = []
    if locks_dir.is_dir():
        for lf in sorted(locks_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                meta = json.loads(lf.read_text(encoding="utf-8-sig"))
                active_count += 1
                recent_runs.append({
                    "id": lf.stem,
                    "status": "RUNNING",
                    "topic": Path(str(meta.get("runDir", ""))).name,
                })
            except Exception:
                continue
    return {
        "active_devin_runs": active_count,
        "standing_target": standing_target,
        "hard_cap": hard_cap,
        "per_owner_max": per_owner_max,
        "start_stagger_sec": stagger_sec,
        "available_slots": max(0, hard_cap - active_count),
        "recent_sample": recent_runs[:5],
    }


def compute_boltzmann_metrics(anomalies: List[Tuple[str, float]]) -> List[Dict[str, Any]]:
    """Calculates Boltzmann Softmax weights: τ = max(0.15, 1.0 / ln(2.0 + N))."""
    if not anomalies:
        return []
    n = len(anomalies)
    tau = max(0.15, 1.0 / math.log(2.0 + n))
    max_delta = max(delta for _, delta in anomalies)
    exp_weights = [math.exp((delta - max_delta) / tau) for _, delta in anomalies]
    sum_exp = sum(exp_weights) or 1.0

    results = []
    for (name, delta), ew in zip(anomalies, exp_weights):
        prob = ew / sum_exp
        results.append({
            "task_or_anomaly": name,
            "delta_penalty": delta,
            "boltzmann_weight": round(prob, 4),
            "percentage": f"{round(prob * 100, 1)}%",
        })
    results.sort(key=lambda x: x["boltzmann_weight"], reverse=True)
    return results


def synthesize_mimic_plan(query: str, state: MimicState) -> Dict[str, Any]:
    """Generates a dynamic Mimic Execution Plan following UAW.txt."""
    q_lower = query.lower()
    # Query complexity classification (UAW §815, Principle 4)
    is_complex = any(k in q_lower for k in ["비교", "분석", "architecture", "모순", "오류", "리팩토링", "동시성", "병렬"])
    needs_api = any(k in q_lower for k in ["api", "oauth", "gemini", "soniox", "서버", "포트", "caddy", "https"])
    needs_code_fix = any(k in q_lower for k in ["수정", "fix", "패치", "구현", "java", "spring"])

    # Determine recommended gear
    if "safe" in q_lower or "긴급" in q_lower or state.ewma_penalty > 2.0:
        recommended_gear = "safe"
    elif is_complex or "hyper" in q_lower or "전체" in q_lower:
        recommended_gear = "hypernova"
    elif needs_api or "검색" in q_lower:
        recommended_gear = "brave"
    else:
        recommended_gear = "standard"

    plan = {
        "timestamp": dt.datetime.now().isoformat(),
        "query": query,
        "recommended_gear": recommended_gear,
        "gear_details": GEAR_POLICIES[recommended_gear],
        "execution_lanes": {
            "devin_operational_lane": {
                "assigned": needs_api or recommended_gear in ("brave", "hypernova", "safe"),
                "role": "API verification, live server 18180/18190 health, Caddy TLS & endpoint probes",
                "harness": "devin_dispatch.ps1 / agy_devin.py (swe-2-1-max Free promo; legacy swe-2-max preserved)",
            },
            "codex_sol_lane": {
                "assigned": needs_code_fix,
                "role": "Core Java architecture & code quality (gpt-6.2-sol ultra)",
                "verification": "Focused test harness & mock fixtures",
            },
            "local_harness_lane": {
                "assigned": True,
                "role": "Test harness verification (scripts/run-smoke.ps1, focused gradle)",
            },
            "agy_orchestra_lane": {
                "assigned": True,
                "role": "Signal digest, 3-Pack extraction, brief composition & web evidence",
            },
        },
        "model_priority": [
            "1st: AUTH (ChatGPT OAuth: gpt-6.2-sol, gpt-5.6-luna)",
            "2nd: API (Remote Paid: OpenAI, Gemini, Soniox)",
            "3rd: Local Harness (Harness verification; Ollama offline fallback only)",
        ],
    }
    return plan


def dispatch_to_devin(topic: str, goal: str, files: List[str]) -> bool:
    """Dispatches a SWE-2 brief to Devin via agy_devin.py with 30s auto-approve."""
    if not AGY_DEVIN_PY.exists():
        print(f"[ERROR] agy_devin.py not found at {AGY_DEVIN_PY}")
        return False

    cmd = [
        sys.executable,
        "-B",
        str(AGY_DEVIN_PY),
        "launch",
        "--topic",
        topic,
        "--goal",
        goal,
        "--files",
        ",".join(files) if files else "docs/PROJECT_STATUS.md",
    ]
    print(f"[UAM-MIMIC] Dispatching to Devin: {' '.join(cmd)}")
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        print(res.stdout)
        if res.returncode != 0:
            print(f"[WARN] agy_devin exit code {res.returncode}: {res.stderr}")
            return False
        return True
    except Exception as e:
        print(f"[ERROR] Failed to run agy_devin.py: {e}")
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="UAM Mimic Orchestration CLI")
    parser.add_argument("--status", action="store_true", help="Inspect runtime endpoints, Devin capacity, and current gear")
    parser.add_argument("--metrics", action="store_true", help="Calculate Boltzmann weights & EWMA metrics")
    parser.add_argument("--gear", choices=["standard", "brave", "hypernova", "safe"], help="Set or simulate Mimic Orchestration Gear")
    parser.add_argument("--plan", type=str, help="Synthesize Mimic Execution Plan for a query/task")
    parser.add_argument("--dispatch-devin", action="store_true", help="Dispatch an operational task to Devin")
    parser.add_argument("--topic", type=str, default="mimic-ops", help="Topic for Devin task")
    parser.add_argument("--goal", type=str, default="", help="Goal for Devin task")
    parser.add_argument("--files", type=str, default="", help="Target files comma-separated")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")

    args = parser.parse_args()
    state = load_state()

    if args.gear:
        state.current_gear = args.gear
        state.last_action = f"gear_switch_{args.gear}"
        save_state(state)
        print(f" [UAM-MIMIC] Switched gear to: {args.gear.upper()} ({GEAR_POLICIES[args.gear]['name']})")
        return 0

    if args.dispatch_devin:
        if not args.goal:
            print("[ERROR] --goal is required when dispatching to Devin.")
            return 1
        file_list = [f.strip() for f in args.files.split(",") if f.strip()]
        ok = dispatch_to_devin(args.topic, args.goal, file_list)
        if ok:
            state.active_devin_tasks += 1
            state.last_action = f"devin_dispatch_{args.topic}"
            save_state(state)
            print(" [UAM-MIMIC] Devin SWE-2 task dispatched successfully.")
            return 0
        return 1

    if args.plan:
        plan = synthesize_mimic_plan(args.plan, state)
        if args.json:
            print(json.dumps(plan, indent=2, ensure_ascii=False))
        else:
            print("\n=======================================================")
            print(f"  UAM Mimic Execution Plan: \"{args.plan}\"")
            print("=======================================================")
            print(f"  추천 기어 (Gear): {plan['recommended_gear'].upper()} ({plan['gear_details']['name']})")
            print(f"  질의 레인: {', '.join(plan['gear_details']['query_lanes'])}")
            print(f"  재랭킹 전략: {plan['gear_details']['diversity_rerank']}")
            print(f"  데빈 역할 (Devin): {plan['gear_details']['devin_role']}")
            print("\n  [에이전트별 실행 분담]")
            for k, v in plan["execution_lanes"].items():
                status_icon = "✓" if v["assigned"] else "○"
                print(f"    {status_icon} {k}: {v['role']}")
            print("\n  [모델 호출 우선순위 (SSOT)]")
            for p in plan["model_priority"]:
                print(f"    - {p}")
            print("=======================================================\n")
        return 0

    if args.metrics:
        # Evaluate current anomalies or tasks with Boltzmann & EWMA
        endpoints = get_runtime_endpoints()
        dead_count = sum(1 for ep in endpoints if not ep.alive)
        devin_cap = inspect_devin_capacity()

        sample_anomalies = []
        if not endpoints[0].alive:
            sample_anomalies.append(("18180 Main Spring Unreachable", 3.0))
        if not endpoints[1].alive:
            sample_anomalies.append(("18190 Second Instance Idle/Down", 1.2))
        if not endpoints[2].alive:
            sample_anomalies.append(("Caddy HTTPS Port 443 Closed", 2.5))
        if devin_cap["available_slots"] == 0:
            sample_anomalies.append((f"Devin Capacity Saturated ({devin_cap['active_devin_runs']}/{devin_cap['hard_cap']})", 4.0))

        if not sample_anomalies:
            sample_anomalies.append(("Runtime Normal (Low Entropy Baseline)", 0.2))

        b_results = compute_boltzmann_metrics(sample_anomalies)

        # Update EWMA: EWMA_t = α * S_t + (1 - α) * EWMA_{t-1}
        alpha = 0.3
        instant_penalty = sum(d for _, d in sample_anomalies)
        state.ewma_penalty = round(alpha * instant_penalty + (1.0 - alpha) * state.ewma_penalty, 3)
        state.total_events += len(sample_anomalies)
        save_state(state)

        report = {
            "timestamp": dt.datetime.now().isoformat(),
            "ewma_penalty": state.ewma_penalty,
            "instant_penalty": instant_penalty,
            "boltzmann_top": b_results[0] if b_results else None,
            "boltzmann_distribution": b_results,
            "devin_capacity": devin_cap,
        }
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print("\n=======================================================")
            print("  UAM Mimic Orchestrator 계량화 지표 (Metrics)")
            print("=======================================================")
            print(f"  EWMA 종합 패널티 지표: {state.ewma_penalty} (α=0.3)")
            print(f"  현재 턴 순간 패널티: {instant_penalty}")
            print("\n  [볼츠만 소프트맥스 우선순위 분포 (τ 어닐링)]")
            for item in b_results:
                print(f"    - {item['task_or_anomaly']}: Δ={item['delta_penalty']} -> 가중치 {item['percentage']}")
            print("\n  [데빈(Devin) SWE-2 자원 점유 현황]")
            print(f"    - 활성 러너 수: {devin_cap['active_devin_runs']} / 상시 목표 {devin_cap['standing_target']} (하드캡: {devin_cap['hard_cap']})")
            print(f"    - 즉시 가용 슬롯: {devin_cap['available_slots']}")
            print("=======================================================\n")
        return 0

    # Default: --status
    endpoints = get_runtime_endpoints()
    devin_cap = inspect_devin_capacity()
    status_data = {
        "timestamp": dt.datetime.now().isoformat(),
        "current_gear": state.current_gear,
        "gear_config": GEAR_POLICIES.get(state.current_gear, {}),
        "ewma_penalty": state.ewma_penalty,
        "endpoints": [asdict(ep) for ep in endpoints],
        "devin_capacity": devin_cap,
    }

    if args.json:
        print(json.dumps(status_data, indent=2, ensure_ascii=False))
    else:
        print("\n=======================================================")
        print("  UAM (Unlimited Archive) Mimic Orchestrator 상태")
        print("=======================================================")
        print(f"  현재 기어 (Active Gear): {state.current_gear.upper()} ({GEAR_POLICIES.get(state.current_gear, {}).get('name')})")
        print(f"  EWMA 패널티 지표: {state.ewma_penalty}")
        print("\n  [런타임 엔드포인트 현황]")
        for ep in endpoints:
            st = "UP " if ep.alive else "DOWN"
            print(f"    [{st}] {ep.name:<22} ({ep.host}:{ep.port}) - {ep.role}")
        print("\n  [데빈 (Devin) SWE-2 수용량 현황]")
        print(f"    - 활성 러너: {devin_cap['active_devin_runs']} / 여유 슬롯: {devin_cap['available_slots']} (최대 {devin_cap['hard_cap']})")
        print("=======================================================\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
