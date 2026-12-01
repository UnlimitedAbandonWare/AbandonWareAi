#!/usr/bin/env python3
"""agent_gpu_lane_check.py — Agent pre-flight GPU lane safeguard (RTX 3090).

Blocks local LLM calls to models larger than 14B parameters before they can
trigger VRAM OOM or PSU/DPC power-spike crashes (Bug Check 0xB8) on
DESKTOP-M5NOV6K (RTX 3060 + RTX 3090 24GB). Agents are OAuth/API-first
(docs/agents-rules/DEMO1-RTX3090-WATCH.md); local Ollama is the last resort
and must pass this check first.

Exit codes:
  check   : 0 = model within safe envelope; 1 = blocked (>14B);
            4 = size unknown (unsafe by default; --allow-unknown overrides)
  status  : 0 = all observed active models safe; 1 = active model >14B;
            2 = nothing observable -> inconclusive
  recommend: always 0; prints fix-up commands.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

try:
    from hermes_model_switch import (
        CONFIG_PATH as HERMES_CONFIG_PATH,
        get_current_model as hermes_current_model,
    )
except ImportError:  # pragma: no cover - direct execution always resolves
    HERMES_CONFIG_PATH = Path(r"C:\Users\nninn\AppData\Local\hermes\config.yaml")

    def hermes_current_model() -> str:
        return "UNKNOWN (helper unavailable)"

SAFE_PARAM_LIMIT_B = 14.0
RECOMMENDED_MODEL = "hermes4:14b-q5"
RECOMMENDED_PRESET = "hermes4-14b"

# 모델 태그의 파라미터 수 파싱: "14b"/"4B"/"8x7b"(MoE는 총 가중치 = n*m)
_MOE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*b", re.I)
_PARAM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*b(?=[\W_]|$)", re.I)

EXIT_BY_VERDICT = {"OK": 0, "BLOCKED": 1, "UNKNOWN": 4}


def parse_param_b(model_name: str):
    """'hermes4:14b-q5' -> 14.0, 'mixtral:8x7b' -> 56.0, 'gemma3' -> None."""
    if not model_name:
        return None
    moe = _MOE_RE.search(model_name)
    if moe:
        return float(moe.group(1)) * float(moe.group(2))
    sizes = [float(x) for x in _PARAM_RE.findall(model_name)]
    return max(sizes) if sizes else None


def classify_model(model_name: str, limit_b: float = SAFE_PARAM_LIMIT_B) -> dict:
    """모델명 -> 판정 dict. 판정은 모델명만으로 결정(외부 호출 없음)."""
    name = (model_name or "").strip()
    param_b = parse_param_b(name)
    result = {
        "model": name,
        "paramB": param_b,
        "limitB": limit_b,
        "recommendedModel": RECOMMENDED_MODEL,
    }
    if not name:
        result.update(verdict="UNKNOWN", reason="empty_model_name")
    elif param_b is None:
        result.update(
            verdict="UNKNOWN",
            reason="param_size_not_in_name",
            note="unproven size is unsafe by default; use API-first or --allow-unknown",
        )
    elif param_b > limit_b:
        result.update(
            verdict="BLOCKED",
            reason=f"exceeds_{limit_b:g}B_limit",
            note="local call would risk RTX 3090 OOM / 0xB8 crash; route API-first",
        )
    else:
        result.update(verdict="OK", reason="within_safe_envelope")
    return result


def parse_ollama_ps(text: str) -> list:
    """'ollama ps' 출력 첫 열(NAME)만 추출."""
    models = []
    for line in (text or "").splitlines()[1:]:
        cols = line.split()
        if cols:
            models.append(cols[0])
    return models


def ollama_ps_models(timeout: int = 8):
    """(models, error). ollama 없음/타임아웃은 error 문자열로만 보고."""
    try:
        res = subprocess.run(
            ["ollama", "ps"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return [], f"ollama_ps_unavailable:{type(e).__name__}"
    if res.returncode != 0:
        return [], f"ollama_ps_exit_{res.returncode}"
    return parse_ollama_ps(res.stdout), None


def collect_status() -> dict:
    """관측 가능한 활성 모델(ollama ps + Hermes default)을 모두 판정."""
    ollama_models, ollama_err = ollama_ps_models()
    hermes_model = hermes_current_model()
    hermes_seen = bool(hermes_model) and not hermes_model.startswith("UNKNOWN")

    report = {
        "limitB": SAFE_PARAM_LIMIT_B,
        "recommendedModel": RECOMMENDED_MODEL,
        "sources": {
            "ollama_ps": {"error": ollama_err, "models": ollama_models},
            "hermes_config": {
                "path": str(HERMES_CONFIG_PATH),
                "default": hermes_model if hermes_seen else None,
            },
        },
        "checks": [],
        "observed": 0,
        "verdict": "INCONCLUSIVE",
    }
    for source, name in [("ollama_ps", m) for m in ollama_models] + (
        [("hermes_config", hermes_model)] if hermes_seen else []
    ):
        entry = classify_model(name)
        entry["source"] = source
        report["checks"].append(entry)
    report["observed"] = len(report["checks"])
    if report["checks"]:
        verdicts = {c["verdict"] for c in report["checks"]}
        report["verdict"] = "BLOCKED" if "BLOCKED" in verdicts else (
            "UNKNOWN" if verdicts == {"UNKNOWN"} else "OK"
        )
    return report


def print_recommendations():
    print(f"[RECOMMEND] Safe local model: {RECOMMENDED_MODEL} "
          f"(14B, ~10GB, verified-stable envelope on RTX 3090)")
    print(f"  Hermes agent : python -B scripts/hermes_model_switch.py switch "
          f"{RECOMMENDED_PRESET}")
    print(f"  Ollama pull  : ollama pull {RECOMMENDED_MODEL}")
    print("  Priority     : OAuth (chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth)"
          " -> paid API -> Gemini API key -> local Ollama (last)")


def cmd_check(args) -> int:
    result = classify_model(args.model, args.limit)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        tag = {"OK": "[OK]", "BLOCKED": "[BLOCK]", "UNKNOWN": "[UNKNOWN]"}[
            result["verdict"]
        ]
        size = f"{result['paramB']:g}B" if result["paramB"] is not None else "size?"
        print(f"{tag} {result['model']} ({size}) -> {result['reason']}")
        if result["verdict"] != "OK":
            print_recommendations()
    if result["verdict"] == "UNKNOWN" and args.allow_unknown:
        return 0
    return EXIT_BY_VERDICT[result["verdict"]]


def cmd_status(args) -> int:
    report = collect_status()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("=" * 60)
        print("Agent GPU Lane Status (RTX 3090 safeguard, limit "
              f"{SAFE_PARAM_LIMIT_B:g}B)")
        print("=" * 60)
        ps = report["sources"]["ollama_ps"]
        print(f"ollama ps      : {ps['models'] or ps['error'] or 'no loaded models'}")
        print(f"Hermes default : "
              f"{report['sources']['hermes_config']['default'] or 'not observed'}")
        for c in report["checks"]:
            size = f"{c['paramB']:g}B" if c["paramB"] is not None else "size?"
            print(f"  [{c['verdict']}] {c['source']}: {c['model']} ({size}) "
                  f"{c['reason']}")
        print(f">> verdict: {report['verdict']} "
              f"({report['observed']} active model(s) observed)")
        if report["verdict"] == "BLOCKED":
            print_recommendations()
    return {"OK": 0, "BLOCKED": 1, "UNKNOWN": 4, "INCONCLUSIVE": 2}[
        report["verdict"]
    ]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Agent GPU lane safeguard: block >14B local model calls "
                    "before they OOM/0xB8 the RTX 3090 box.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser(
        "check", help="Classify one candidate model name before a local call")
    p_check.add_argument("model", help="model name/tag, e.g. hermes4:14b-q5")
    p_check.add_argument("--limit", type=float, default=SAFE_PARAM_LIMIT_B,
                         help="param-B limit (default 14)")
    p_check.add_argument("--allow-unknown", action="store_true",
                         help="exit 0 for unparseable sizes (still not recommended)")
    p_check.add_argument("--json", action="store_true")

    p_status = sub.add_parser(
        "status", help="Classify all observed active models (ollama ps + Hermes)")
    p_status.add_argument("--json", action="store_true")

    sub.add_parser("recommend",
                   help="Print the safe-model fix-up commands")

    args = parser.parse_args()
    if args.command == "check":
        return cmd_check(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "recommend":
        print_recommendations()
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
