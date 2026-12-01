#!/usr/bin/env python3
"""gemini_spend_ledger.py — Gemini 호출 로컬 JSONL 지출 원장 (읽기/쓰기 공용).

모든 Gemini 호출을 var/api-spend/gemini-YYYYMMDD.jsonl (파일명 날짜 = KST)에
{ts, model, input_tokens, output_tokens, est_usd, est_krw, caller} 로 append 한다
(선택 필드: thoughts_tokens·total_tokens·usageResidual — tokens_from_usage 결과).
가격표·환율은 configs/gemini-budget.yaml 변수(상수 하드코딩 금지).
키 값·민감값은 절대 기록하지 않는다.

CLI:
    record --model M --input-tokens N --output-tokens N --caller C [--est-usd X]
    sum [--at ISO8601]          # KST 일/월 합계 출력
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
DEFAULT_CONFIG = "configs/gemini-budget.yaml"


def script_root() -> Path:
    return Path(__file__).resolve().parent.parent


def day_key_kst(at: datetime) -> str:
    return at.astimezone(KST).strftime("%Y%m%d")


def month_key_kst(at: datetime) -> str:
    return at.astimezone(KST).strftime("%Y%m")


def _mini_yaml_scalar(text: str):
    t = text.strip()
    if len(t) >= 2 and t[0] in "\"'" and t[-1] == t[0]:
        return t[1:-1]
    low = t.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "~", ""):
        return None
    try:
        return int(t)
    except ValueError:
        pass
    try:
        return float(t)
    except ValueError:
        pass
    return t


def _mini_yaml(text: str) -> dict:
    """이 repo의 gemini-budget.yaml이 쓰는 YAML 부분집합만 읽는 stdlib 파서.

    지원: `# 주석`, `key: scalar`, 들여쓰기 2칸 중첩 맵, `{k: v, ...}` 플로우 맵.
    PyYAML이 있으면 그쪽을 쓰고, 없을 때만 여기로 온다.
    """
    root: dict = {}
    stack: list[tuple[int, dict]] = [(-1, root)]
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(raw) - len(raw.lstrip())
        key, sep, val = line.strip().partition(":")
        if not sep:
            continue
        key = key.strip().strip("\"'")
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1] if stack else root
        val = val.strip()
        if not val:
            node: dict = {}
            parent[key] = node
            stack.append((indent, node))
        elif val.startswith("{") and val.endswith("}"):
            node = {}
            for pair in val[1:-1].split(","):
                pk, _, pv = pair.partition(":")
                node[pk.strip()] = _mini_yaml_scalar(pv)
            parent[key] = node
        else:
            parent[key] = _mini_yaml_scalar(val)
    return root


def load_config(root: Path, config_path: str | None = None) -> dict:
    """gemini-budget.yaml 로드. 없으면 빈 dict(원장 append는 스킵 정책)."""
    path = Path(config_path) if config_path else Path(root) / DEFAULT_CONFIG
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    try:
        import yaml
        data = yaml.safe_load(text)
    except ImportError:
        data = _mini_yaml(text)
    return data if isinstance(data, dict) else {}


def _price_entry(cfg: dict, model: str) -> dict | None:
    """정확 일치 → 접두사(prefix + '-') 매칭 → unknown_model 순."""
    table = ((cfg.get("pricing") or {}).get("per_1m_usd") or {})
    model = (model or "").strip()
    if model in table:
        return table[model]
    prefix_hits = [k for k in table if model.startswith(k + "-")]
    if prefix_hits:
        return table[max(prefix_hits, key=len)]
    return (cfg.get("pricing") or {}).get("unknown_model")


def tokens_from_usage(usage: dict | None) -> dict:
    """usageMetadata → 원장 토큰 필드 (순수 함수, 부작용 없음).

    input  = promptTokenCount + toolUsePromptTokenCount
    output = candidatesTokenCount + thoughtsTokenCount (+ total 잔차)
    합계가 totalTokenCount보다 작으면(미지 키 등) 잔차를 output에 보수적으로
    더하고 usageResidual로 남긴다 — 과소계상 금지. total 부재/0이면 잔차 검사 생략.
    """
    u = usage or {}
    input_tokens = (int(u.get("promptTokenCount") or 0)
                    + int(u.get("toolUsePromptTokenCount") or 0))
    output_tokens = (int(u.get("candidatesTokenCount") or 0)
                     + int(u.get("thoughtsTokenCount") or 0))
    total = int(u.get("totalTokenCount") or 0)
    out = {"input_tokens": input_tokens,
           "output_tokens": output_tokens,
           "thoughts_tokens": int(u.get("thoughtsTokenCount") or 0),
           "total_tokens": total}
    if total > 0:
        residual = total - (input_tokens + output_tokens)
        if residual > 0:
            out["output_tokens"] = output_tokens + residual
            out["usageResidual"] = residual
        elif residual < 0:
            out["usageResidual"] = residual
    return out


def estimate_cost(cfg: dict, model: str, input_tokens: int,
                  output_tokens: int) -> tuple[float, float]:
    """(est_usd, est_krw). 가격표 없으면 unknown_model 보수가로 계상."""
    price = _price_entry(cfg, model) or {"input": 0, "output": 0}
    usd = (input_tokens or 0) / 1_000_000 * float(price.get("input") or 0)
    usd += (output_tokens or 0) / 1_000_000 * float(price.get("output") or 0)
    krw = usd * float((cfg.get("fx") or {}).get("usd_krw") or 0)
    return usd, krw


def ledger_dir(root: Path, cfg: dict) -> Path:
    rel = (cfg.get("ledger") or {}).get("dir") or "var/api-spend"
    return Path(root) / rel


def ledger_path(root: Path, cfg: dict, at: datetime | None = None) -> Path:
    at = at or datetime.now(timezone.utc)
    pattern = (cfg.get("ledger") or {}).get("file_pattern") or "gemini-{yyyymmdd}.jsonl"
    name = pattern.replace("{yyyymmdd}", day_key_kst(at))
    return ledger_dir(root, cfg) / name


def append_record(root: Path, *, model: str, input_tokens: int,
                  output_tokens: int, caller: str, est_usd=None,
                  est_krw=None, at: datetime | None = None,
                  extra: dict | None = None,
                  config_path: str | None = None) -> Path | None:
    """원장 1줄 append. config 부재 시 None(기록 생략). 절대 예외로 죽지 않는다."""
    try:
        cfg = load_config(root, config_path)
        if not cfg:
            return None
        at = at or datetime.now(timezone.utc)
        if est_usd is None or est_krw is None:
            c_usd, c_krw = estimate_cost(cfg, model, input_tokens, output_tokens)
            if est_usd is None:
                est_usd = c_usd
            if est_krw is None:
                est_krw = c_krw
        rec = {
            "ts": at.astimezone(KST).isoformat(timespec="seconds"),
            "model": str(model or "unknown"),
            "input_tokens": int(input_tokens or 0),
            "output_tokens": int(output_tokens or 0),
            "est_usd": round(float(est_usd), 8),
            "est_krw": round(float(est_krw), 4),
            "caller": str(caller or "unknown"),
        }
        if extra:
            rec.update({k: v for k, v in extra.items() if k not in rec})
        path = ledger_path(root, cfg, at)
        path.parent.mkdir(parents=True, exist_ok=True)
        # 끝줄 개행이 빠진 장부에도 레코드가 붙지 않게 한다.
        prefix = ""
        if path.exists() and path.stat().st_size > 0:
            with path.open("rb") as fh:
                fh.seek(-1, 2)
                if fh.read(1) != b"\n":
                    prefix = "\n"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(prefix + json.dumps(rec, ensure_ascii=False) + "\n")
        return path
    except Exception:
        return None


def iter_records(root: Path, cfg: dict):
    """모든 원장 파일을 (KST 일자키, record) 로 yield."""
    base = ledger_dir(root, cfg)
    if not base.is_dir():
        return
    for path in sorted(base.glob("gemini-*.jsonl")):
        day_key = path.stem.replace("gemini-", "")
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    yield day_key, json.loads(line)
                except ValueError:
                    continue
        except OSError:
            continue


def spend_for_period(root: Path, cfg: dict, at: datetime | None = None) -> tuple[float, float]:
    """(오늘 KST 합계 KRW, 이번 달 KST 합계 KRW)."""
    at = at or datetime.now(timezone.utc)
    day_key = day_key_kst(at)
    month_key = month_key_kst(at)
    day_sum = month_sum = 0.0
    for fday, rec in iter_records(root, cfg) or ():
        krw = float(rec.get("est_krw") or 0)
        if fday == day_key:
            day_sum += krw
        if fday.startswith(month_key):
            month_sum += krw
    return day_sum, month_sum


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS)
    common.add_argument("--config", default=argparse.SUPPRESS)
    common.add_argument("--at", default=argparse.SUPPRESS,
                        help="ISO8601 기준 시각 (기본 now)")
    ap = argparse.ArgumentParser(prog="gemini_spend_ledger", parents=[common])
    ap.set_defaults(root=str(script_root()), config=None, at=None)
    sub = ap.add_subparsers(dest="action")

    p = sub.add_parser("record", parents=[common])
    p.add_argument("--model", required=True)
    p.add_argument("--input-tokens", type=int, default=0)
    p.add_argument("--output-tokens", type=int, default=0)
    p.add_argument("--caller", default="cli")
    p.add_argument("--est-usd", type=float, default=None)
    p.add_argument("--est-krw", type=float, default=None)
    p.add_argument("--extra", default=None, help="추가 JSON 객체 (키 충돌 시 기본 필드 우선)")

    sub.add_parser("sum", parents=[common])

    args = ap.parse_args(argv)
    root = Path(args.root)
    at = None
    if getattr(args, "at", None):
        at = datetime.fromisoformat(args.at)
        if at.tzinfo is None:
            at = at.replace(tzinfo=KST)

    if args.action == "record":
        path = append_record(root, model=args.model,
                             input_tokens=args.input_tokens,
                             output_tokens=args.output_tokens,
                             caller=args.caller, est_usd=args.est_usd,
                             est_krw=args.est_krw, at=at,
                             extra=json.loads(args.extra) if args.extra else None,
                             config_path=args.config)
        print(json.dumps({"recorded": path is not None,
                          "path": str(path) if path else None},
                         ensure_ascii=False))
        return 0 if path is not None else 3
    if args.action == "sum":
        cfg = load_config(root, args.config)
        day_krw, month_krw = spend_for_period(root, cfg, at=at)
        print(json.dumps({"dayKrw": round(day_krw, 4),
                          "monthKrw": round(month_krw, 4)},
                         ensure_ascii=False))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
