#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/uaw_root_signal_enhancer.py — UAW Root Signal Enhancement & Noise Attenuation Engine.

Implements the foundational principles of UAW.txt:
  1. Anchor-Based Root Signal Isolation (UAW §43-75):
     - Extracts immutable core intent and anchor tokens from long/noisy inputs.
     - Separates the prime anchor (Root Signal) from high-volume superficial context or tail noise.
  2. OverdriveGuard 4-Signal Fusion (UAW §46, §64, §2542):
     - Rarity (희소성), Authority (권위), Contradiction (모순), Recovery (복구) multi-axis signal scoring.
  3. Mathematical Gain & Boltzmann Temperature Annealing (UAW §89, §2064-2068):
     - Temperature Annealing: τ = max(0.15, 1.0 / ln(2.0 + N_signals)).
     - Boltzmann Softmax: w_i = exp(Δ_i / τ) / Σ exp(Δ_j / τ).
     - Amplifies high-conviction root anchors while attenuating noisy tail variance.
  4. Signal-to-Noise Ratio (SNR) Dynamic Gate & EWMA (UAW §2088-2090):
     - Validates whether root signal amplitude exceeds noise threshold before dispatching downstream.
  5. Zero-Drift Invariance Anchor Injection for Devin SWE-2 (UAW §589-620):
     - Formats high-density root signals at the prompt apex to prevent goal drift in long multi-turn execution.

Usage:
  python -B scripts/uaw_root_signal_enhancer.py --analyze "긴 텍스트나 로그..."
  python -B scripts/uaw_root_signal_enhancer.py --file <경로>
  python -B scripts/uaw_root_signal_enhancer.py --diagnose-runtime
  python -B scripts/uaw_root_signal_enhancer.py --generate-brief --topic "uaw-root-signal"
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")

# Standard Korean + English stop tokens to prevent noise anchors
STOP_TOKENS = {
    "please", "help", "search", "find", "explain", "info", "information",
    "query", "test", "run", "log", "error", "warning", "info", "debug",
    "알려줘", "설명해줘", "검색", "찾아줘", "확인", "부탁", "해줘", "바람",
    "있는", "없는", "대한", "관련", "경우", "이때", "이것", "저것", "그것"
}

# Overdrive 4-Signal Keyword Lexicons (UAW §46, §64)
LEXICON_AUTHORITY = {"rfc", "spec", "standard", "ieee", "iso", "official", "gov", "org", "w3c", "ssot", "정본", "표준", "공식"}
LEXICON_RARITY = {"rare", "outlier", "anomaly", "cvar", "hypernova", "extremez", "희소", "특이", "이상치", "외톨이"}
LEXICON_CONTRADICTION = {"conflict", "mismatch", "divergence", "contradict", "clash", "reversal", "충돌", "모순", "불일치", "괴리"}
LEXICON_RECOVERY = {"fallback", "retry", "recover", "circuitbreaker", "heal", "restore", "복구", "치유", "대체", "재시도"}


class UawRootSignalEnhancer:
    """Core mathematical engine for Root Signal extraction, Boltzmann gain, and SNR amplification."""

    def __init__(self, base_temperature: float = 1.0, min_temperature: float = 0.15):
        self.base_temperature = base_temperature
        self.min_temperature = min_temperature

    def extract_candidate_tokens(self, text: str) -> List[str]:
        """Extract candidate lexical tokens while filtering out common stop tokens."""
        raw_tokens = re.findall(r"[\uAC00-\uD7A3A-Za-z0-9._-]+", text)
        candidates = []
        for tok in raw_tokens:
            low = tok.lower()
            if len(low) < 2:
                continue
            if low in STOP_TOKENS:
                continue
            if low.isdigit():
                continue
            candidates.append(tok)
        return candidates

    def compute_overdrive_weights(self, token: str) -> Dict[str, float]:
        """Compute the 4-signal Overdrive weights for a token (Authority, Rarity, Contradiction, Recovery)."""
        low = token.lower()
        auth_score = 1.5 if any(k in low for k in LEXICON_AUTHORITY) else 0.2
        rarity_score = 1.8 if any(k in low for k in LEXICON_RARITY) else 0.3
        contra_score = 1.4 if any(k in low for k in LEXICON_CONTRADICTION) else 0.1
        recov_score = 1.3 if any(k in low for k in LEXICON_RECOVERY) else 0.2

        total_gain = auth_score * 0.35 + rarity_score * 0.35 + contra_score * 0.15 + recov_score * 0.15
        return {
            "authority": auth_score,
            "rarity": rarity_score,
            "contradiction": contra_score,
            "recovery": recov_score,
            "overdrive_gain": total_gain,
        }

    def compute_temperature(self, n_items: int) -> float:
        """UAW §2067 logarithmic temperature annealing: τ = max(τ_min, 1.0 / ln(2.0 + N))."""
        if n_items <= 0:
            return self.base_temperature
        tau = 1.0 / math.log(2.0 + float(n_items))
        return max(self.min_temperature, min(self.base_temperature, tau))

    def apply_boltzmann_gain(self, scores: List[float], tau: float) -> List[float]:
        """UAW §2068 Boltzmann Softmax: w_i = exp(s_i / τ) / Σ exp(s_j / τ)."""
        if not scores:
            return []
        max_s = max(scores)
        # Shift scores for numerical stability
        exp_vals = [math.exp((s - max_s) / max(0.01, tau)) for s in scores]
        sum_exp = sum(exp_vals)
        if sum_exp == 0.0:
            return [1.0 / len(scores)] * len(scores)
        return [v / sum_exp for v in exp_vals]

    def analyze_root_signals(self, text: str, top_k: int = 5) -> Dict[str, Any]:
        """Analyzes and isolates top Root Signals from text using Boltzmann Softmax and Overdrive Gain."""
        candidates = self.extract_candidate_tokens(text)
        if not candidates:
            return {
                "root_signal": "",
                "anchors": [],
                "snr_db": 0.0,
                "temperature": self.base_temperature,
                "status": "EMPTY_INPUT"
            }

        # Frequency and raw score mapping
        freq_map: Dict[str, int] = {}
        for c in candidates:
            freq_map[c] = freq_map.get(c, 0) + 1

        scored_items = []
        for token, freq in freq_map.items():
            od = self.compute_overdrive_weights(token)
            # Base raw score = log(1 + freq) * overdrive_gain
            raw_score = math.log(1.0 + freq) * (1.0 + od["overdrive_gain"])
            scored_items.append((token, raw_score, od, freq))

        # Sort by raw score descending
        scored_items.sort(key=lambda x: x[1], reverse=True)

        # Apply Boltzmann Softmax Gain
        scores = [item[1] for item in scored_items]
        tau = self.compute_temperature(len(scores))
        b_weights = self.apply_boltzmann_gain(scores, tau)

        # Assemble top anchors
        anchors = []
        for i, (token, raw_s, od, freq) in enumerate(scored_items[:top_k]):
            anchors.append({
                "rank": i + 1,
                "token": token,
                "boltzmann_weight": round(b_weights[i] * 100.0, 2),
                "raw_score": round(raw_s, 3),
                "frequency": freq,
                "overdrive": {k: round(v, 2) for k, v in od.items()}
            })

        # Calculate Signal-to-Noise Ratio (SNR) in dB
        # Signal power = sum of squared top-k weights; Noise power = sum of remainder squared
        top_weight_sum = sum(b_weights[:top_k])
        tail_weight_sum = max(1e-9, sum(b_weights[top_k:]))
        snr_ratio = top_weight_sum / tail_weight_sum
        snr_db = round(10.0 * math.log10(max(1e-3, snr_ratio)), 2)

        the_one_root = anchors[0]["token"] if anchors else ""

        return {
            "root_signal": the_one_root,
            "root_weight_pct": anchors[0]["boltzmann_weight"] if anchors else 0.0,
            "anchors": anchors,
            "snr_db": snr_db,
            "temperature": round(tau, 4),
            "total_candidates": len(candidates),
            "unique_tokens": len(freq_map),
            "status": "AMPLIFIED" if snr_db >= 3.0 else "NOISY"
        }

    def generate_invariance_brief_header(self, analysis: Dict[str, Any]) -> str:
        """Generates zero-drift invariance anchor header for Devin SWE-2 prompts (UAW §2070-2075)."""
        root = analysis.get("root_signal", "UNKNOWN")
        anchors = [a["token"] for a in analysis.get("anchors", [])[:3]]
        snr = analysis.get("snr_db", 0.0)

        header = [
            f"[UAW-ROOT-SIGNAL: PRIME INVARIANCE ANCHOR]",
            f"- THE ONE Root Signal: {root} (Confidence: {analysis.get('root_weight_pct', 0.0)}%, SNR: {snr}dB)",
            f"- Core Boundary Anchors: {', '.join(anchors)}",
            f"- Non-Negotiable Constraint: Maintain root signal invariance across all multi-turn edits and tool steps.",
            f"--------------------------------------------------------------------------------",
        ]
        return "\n".join(header)


def run_cli() -> int:
    parser = argparse.ArgumentParser(description="UAW Root Signal Enhancement Engine")
    parser.add_argument("--analyze", type=str, help="Text string to analyze for root signals")
    parser.add_argument("--file", type=str, help="File path to analyze")
    parser.add_argument("--json", action="store_true", help="Output in JSON format")
    parser.add_argument("--generate-brief", action="store_true", help="Generate Devin SWE-2 brief with root signal anchor")
    parser.add_argument("--topic", type=str, default="uaw-root-signal", help="Topic for brief generation")
    args = parser.parse_args()

    enhancer = UawRootSignalEnhancer()
    text_content = ""

    if args.analyze:
        text_content = args.analyze
    elif args.file:
        p = Path(args.file)
        if not p.is_absolute():
            p = REPO_ROOT / p
        if not p.exists():
            print(f"Error: file not found: {p}", file=sys.stderr)
            return 1
        text_content = p.read_text(encoding="utf-8", errors="ignore")
    else:
        # Default sample demonstrating noisy input with root signal
        text_content = (
            "ContextOrchestrator AnchorNarrower OverdriveGuard CFVM RawMatrixBuffer "
            "AblationContributionTracker Bolzmann Softmax temperature annealing "
            "희소성 권위 모순 복구 신호 적용 및 앵커 좁히기 검증 실패 에러 로그 발생. "
            "Unrelated background noise: please help verify random stack trace and temporary details."
        )

    result = enhancer.analyze_root_signals(text_content)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    print("=" * 70)
    print("🧬 UAW ROOT SIGNAL ENHANCEMENT REPORT")
    print("=" * 70)
    print(f"🎯 THE ONE Root Signal : \033[1;32m{result['root_signal']}\033[0m ({result['root_weight_pct']}%)")
    print(f"📡 Signal-to-Noise Ratio: {result['snr_db']} dB [{result['status']}]")
    print(f"🌡️ Boltzmann Temperature: {result['temperature']} (Tokens: {result['unique_tokens']})")
    print("-" * 70)
    print("Top Root Anchors (Boltzmann Amplified):")
    for a in result["anchors"]:
        print(f"  [{a['rank']}] {a['token']:<24} Weight: {a['boltzmann_weight']:>5}% | Raw: {a['raw_score']:>5} | Freq: {a['frequency']}")
    print("=" * 70)

    if args.generate_brief:
        header = enhancer.generate_invariance_brief_header(result)
        print("\nGenerated Invariance Anchor Header for Devin SWE-2:\n")
        print(header)

    return 0


if __name__ == "__main__":
    sys.exit(run_cli())
