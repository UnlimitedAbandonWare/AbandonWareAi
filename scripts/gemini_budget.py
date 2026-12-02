#!/usr/bin/env python3
"""gemini_budget.py — Gemini 지출 거버너 (KST 일 KRW 2,000 / 월 KRW 20,000).

사용률 = max(일 비율, 월 비율) — 더 빡빡한 한도가 이긴다.
티어: <70% normal / 70~90% 저렴 Flash 강등 / >=90% mock·free만 / >=100% block.

Subcommands:
    status               오늘 KST 지출 vs 일 cap, 이번 달 vs 월 cap, 현재 티어
    check --est N        예상 KRW N 추가 시 티어 계산; >=100%면 exit 2
    reconcile            Cloud Billing export 구성이 있으면 읽기 전용 대조,
                         없으면 NOT_CONFIGURED (새 자격증명 생성 금지)

옵션: --root, --config, --at ISO8601(테스트용 시각 고정), --json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gemini_spend_ledger as ledger  # noqa: E402

KST = timezone(timedelta(hours=9))
SCHEMA = "awx.gemini-budget.v1"


def _tier_bounds(cfg: dict) -> tuple[float, float, float]:
    t = cfg.get("tiers") or {}
    return (float(t.get("warn_at", 0.70)),
            float(t.get("mock_only_at", 0.90)),
            float(t.get("block_at", 1.00)))


def tier_for(usage: float, cfg: dict) -> str:
    warn, mock, block = _tier_bounds(cfg)
    if usage >= block:
        return "block"
    if usage >= mock:
        return "mock_free_only"
    if usage >= warn:
        return "downgrade_flash"
    return "normal"


def decision(cfg: dict, day_krw: float, month_krw: float,
             est_krw: float = 0.0) -> dict:
    caps = cfg.get("caps") or {}
    day_cap = float(caps.get("daily_cap_krw", 2000))
    month_cap = float(caps.get("monthly_cap_krw", 20000))
    day_ratio = (day_krw + est_krw) / day_cap if day_cap > 0 else 1.0
    month_ratio = (month_krw + est_krw) / month_cap if month_cap > 0 else 1.0
    usage = max(day_ratio, month_ratio)
    tier = tier_for(usage, cfg)
    return {
        "schemaVersion": SCHEMA,
        "dayKrw": round(day_krw, 4), "dayCapKrw": day_cap,
        "dayRatio": round(day_ratio, 6),
        "monthKrw": round(month_krw, 4), "monthCapKrw": month_cap,
        "monthRatio": round(month_ratio, 6),
        "estKrw": round(est_krw, 4),
        "usage": round(usage, 6),
        "binding": "daily" if day_ratio >= month_ratio else "monthly",
        "tier": tier,
        "suggestedModel": (cfg.get("tiers") or {}).get("downgrade_model")
            if tier == "downgrade_flash" else None,
        "blocked": tier == "block",
        "productPrecheck": bool((cfg.get("flags") or {}).get("product_precheck", False)),
    }


def reconcile_status(cfg: dict) -> dict:
    """W4: Billing export/API가 이미 구성돼 있으면 읽기 전용 경로를 보고한다.
    없으면 NOT_CONFIGURED. 새 자격증명 생성·스크래핑 금지."""
    rec = cfg.get("reconcile") or {}
    bq = rec.get("bigquery") or {}
    if bq.get("dataset") and bq.get("table"):
        return {"status": "CONFIGURED", "mode": "bigquery-export",
                "dataset": bq["dataset"], "table": bq["table"],
                "note": "read-only reconcile path declared; run via owner tooling"}
    if os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or \
            os.environ.get("CLOUD_BILLING_BQ_EXPORT") or \
            shutil.which("gcloud"):
        return {"status": "NOT_CONFIGURED",
                "reason": "gcloud/credentials env present but no billing export binding in config",
                "note": "billing export binding absent; credentials left untouched"}
    return {"status": "NOT_CONFIGURED",
            "reason": "no-billing-export-config",
            "note": "Cloud Billing BigQuery export/API not configured; no credentials created"}


def _human(d: dict) -> str:
    return (f"[gemini-budget] day {d['dayKrw']:,.0f}/{d['dayCapKrw']:,.0f} KRW "
            f"({d['dayRatio'] * 100:.1f}%) | month {d['monthKrw']:,.0f}/"
            f"{d['monthCapKrw']:,.0f} KRW ({d['monthRatio'] * 100:.1f}%) | "
            f"usage {d['usage'] * 100:.1f}% ({d['binding']}) | tier={d['tier']}"
            + (f" suggested={d['suggestedModel']}" if d.get("suggestedModel") else ""))


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS)
    common.add_argument("--config", default=argparse.SUPPRESS)
    common.add_argument("--at", default=argparse.SUPPRESS,
                        help="ISO8601 기준 시각 (기본 now)")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="JSON만 출력")
    ap = argparse.ArgumentParser(prog="gemini_budget", parents=[common])
    ap.set_defaults(root=str(ledger.script_root()), config=None, at=None,
                    json=False)
    sub = ap.add_subparsers(dest="action")
    sub.add_parser("status", parents=[common])
    p = sub.add_parser("check", parents=[common])
    p.add_argument("--est", type=float, default=0.0, help="예상 지출 KRW")
    p.add_argument("--est-usd", type=float, default=None)
    sub.add_parser("reconcile", parents=[common])
    args = ap.parse_args(argv)

    root = Path(args.root)
    at = None
    if args.at:
        at = datetime.fromisoformat(args.at)
        if at.tzinfo is None:
            at = at.replace(tzinfo=KST)
    cfg = ledger.load_config(root, args.config)
    if not cfg:
        print("[gemini-budget] config missing: configs/gemini-budget.yaml",
              file=sys.stderr)
        return 3

    if args.action == "reconcile":
        out = reconcile_status(cfg)
        print(json.dumps(out, ensure_ascii=False))
        return 0

    day_krw, month_krw = ledger.spend_for_period(root, cfg, at=at)

    if args.action == "check":
        est = args.est
        if args.est_usd is not None:
            est += args.est_usd * float((cfg.get("fx") or {}).get("usd_krw") or 0)
        d = decision(cfg, day_krw, month_krw, est_krw=est)
        d["action"] = "check"
        print(json.dumps(d, ensure_ascii=False) if args.json else _human(d))
        return 2 if d["blocked"] else 0

    # default / status
    d = decision(cfg, day_krw, month_krw)
    d["action"] = "status"
    d["reconcile"] = reconcile_status(cfg)["status"]
    if args.json:
        print(json.dumps(d, ensure_ascii=False))
    else:
        print(_human(d))
        print(json.dumps(d, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
