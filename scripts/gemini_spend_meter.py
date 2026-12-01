#!/usr/bin/env python3
"""gemini_spend_meter.py — Gemini 하루 비용 미터 (읽기 전용, 오프라인).

[AWX][api-spend] 로그 라인과 var/api-spend JSONL 원장 레코드에서 Gemini 호출
토큰을 KST 일자로 합산하고, configs/gemini-price-table.yaml 단가로 USD→KRW를
계산해 일 상한 대비 70/90/100% 레벨을 낸다. 파일만 읽는다 — 콘솔 스크래핑 아님.

입력 형식:
  A) 앱 로그:  2026-11-12 08:01:23 INFO ... [AWX][api-spend] session=..
     provider=gemini model=<m> promptTokens=N completionTokens=M
     [thoughtsTokens=T|thinkingTokens=T] ...
     completionTokens에 thinking이 빠진 형태라 별도 필드를 출력으로 더한다.
  B) 원장 JSONL: {"ts": ISO, "model": "gemini-..", "input_tokens": n,
     "output_tokens": n(이미 thinking 포함), "thoughts_tokens": t, "est_usd": ..}
     output_tokens에 thinking이 이미 들어 있으므로 thoughts_tokens는 재합산 금지
     (gemini_spend_ledger.tokens_from_usage 계약). 토큰이 전부 0/부재인
     레코드만 est_usd로 폴백한다.

출력 (stdout JSON): {date, krw, usd, capKrw, pct, level, calls, tokens,
sources, missing, skipped}. level = ok|warn|mock_only|block.
--check: level=block이면 exit 2. 그 외 정상 실행은 exit 0.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

if sys.stdout and hasattr(sys.stdout, "buffer"):
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from scripts import gemini_spend_ledger as _ledger
except ImportError:  # 직접 실행(python scripts/gemini_spend_meter.py) 시
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gemini_spend_ledger as _ledger

KST = _ledger.KST
SCHEMA = "awx.gemini-spend-meter.v1"
DEFAULT_PRICE_TABLE = "configs/gemini-price-table.yaml"
DEFAULT_LOG_DIR = "var/api-spend"
LOG_SUFFIXES = {".log", ".jsonl", ".ndjson", ".txt"}
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_FILES_PER_DIR = 500

SPEND_RE = re.compile(r"\[AWX\]\[api-spend\]\s*(?P<kv>.*)")
KV_RE = re.compile(r"(\w+)=([^\s,}]+)")
TS_LINE_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[T\s](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?"
    r"(Z|[+-]\d{2}:?\d{2})?")
DATE_KV_RE = re.compile(r"^(\d{4})-?(\d{2})-?(\d{2})$")
NAME_DATE_RE = re.compile(r"(\d{4})-?(\d{2})-?(\d{2})")


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_price_table(root: Path, path: str | None) -> dict:
    p = Path(path) if path else Path(root) / DEFAULT_PRICE_TABLE
    if not p.is_file():
        return {}
    text = p.read_text(encoding="utf-8")
    try:
        import yaml
        data = yaml.safe_load(text)
    except ImportError:
        data = _ledger._mini_yaml(text)
    return data if isinstance(data, dict) else {}


def price_entry(cfg: dict, model: str) -> dict:
    """정확 일치 → 최장 prefix+'-' → unknown_model → 전부 0."""
    table = ((cfg.get("pricing") or {}).get("per_1m_usd") or {})
    m = (model or "").strip()
    if m in table:
        return table[m]
    hits = [k for k in table if m.startswith(k + "-")]
    if hits:
        return table[max(hits, key=len)]
    unk = (cfg.get("pricing") or {}).get("unknown_model")
    return unk if isinstance(unk, dict) else {"input": 0, "output": 0}


def cost_usd(cfg: dict, model: str, input_toks: int, output_toks: int) -> float:
    """input·output( thinking) 토큰 → USD. thinking은 출력 단가."""
    e = price_entry(cfg, model)
    return (input_toks / 1e6 * float(e.get("input") or 0)
            + output_toks / 1e6 * float(e.get("output") or 0))


def kst_day_key(dt: datetime) -> str:
    return dt.astimezone(KST).strftime("%Y-%m-%d")


def parse_line_ts(line: str) -> str | None:
    """로그 라인 선두 타임스탬프 → KST 일자. naive 시각은 KST 로컬로 간주."""
    m = TS_LINE_RE.search(line[:80])
    if not m:
        return None
    y, mo, d, hh, mm, ss = (int(g) for g in m.groups()[:6])
    tzs = m.group(7)
    tz = KST
    if tzs == "Z":
        tz = timezone.utc
    elif tzs and tzs != "Z":
        sign = 1 if tzs[0] == "+" else -1
        th, tm = tzs[1:].replace(":", "")[:2], tzs[1:].replace(":", "")[2:]
        tz = timezone(sign * timedelta(hours=int(th), minutes=int(tm)))
    try:
        return kst_day_key(datetime(y, mo, d, hh, mm, ss, tzinfo=tz))
    except ValueError:
        return None


def day_from_name(name: str) -> str | None:
    m = NAME_DATE_RE.search(name)
    if not m:
        return None
    try:
        return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _int(kv: dict, *keys: str) -> int:
    for k in keys:
        v = kv.get(k)
        if v is None:
            continue
        try:
            return int(float(str(v)))
        except (TypeError, ValueError):
            continue
    return 0


def iter_spend_lines(path: Path):
    """(kind, day_key|None, model, input_toks, output_toks, thinking_toks)
    kind: 'kv' (앱 로그) | 'ledger' (JSONL 원장). Gemini 외/파손 라인은 skip 카운터로."""
    try:
        fh = path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return
    file_day = day_from_name(path.name)
    with fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            if "[AWX][api-spend]" in line:
                mkv = SPEND_RE.search(line)
                kv = dict(KV_RE.findall(mkv.group("kv"))) if mkv else {}
                provider = str(kv.get("provider") or "").lower()
                model = str(kv.get("model") or "")
                purpose = str(kv.get("purpose") or "")
                if "gemini-grounding" in purpose:
                    yield ("grounding", None, "", 0, 0, 0)
                    continue
                if provider != "gemini" and not model.lower().startswith("gemini"):
                    yield ("non_gemini", None, "", 0, 0, 0)
                    continue
                day = (parse_line_ts(line)
                       or (lambda v: ("%s-%s-%s" % tuple(DATE_KV_RE.match(v).groups())) if v and DATE_KV_RE.match(v) else None)(kv.get("date") or kv.get("day"))
                       or file_day)
                inp = _int(kv, "promptTokens", "inputTokens", "prompt_tokens")
                out = _int(kv, "completionTokens", "outputTokens", "completion_tokens")
                think = _int(kv, "thoughtsTokens", "thinkingTokens",
                             "thoughtTokens", "thoughts_tokens")
                yield ("kv", day, model or "unknown", inp, out + think, think)
                continue
            if line.startswith("{"):
                try:
                    rec = json.loads(line)
                except ValueError:
                    yield ("malformed", None, "", 0, 0, 0)
                    continue
                if not isinstance(rec, dict):
                    yield ("malformed", None, "", 0, 0, 0)
                    continue
                model = str(rec.get("model") or "")
                if not model.lower().startswith("gemini"):
                    yield ("non_gemini", None, "", 0, 0, 0)
                    continue
                day = None
                ts = rec.get("ts") or rec.get("date") or rec.get("at")
                if ts:
                    try:
                        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=KST)
                        day = kst_day_key(dt)
                    except (ValueError, TypeError):
                        dm = DATE_KV_RE.match(str(ts)[:10])
                        if dm:
                            day = "%s-%s-%s" % dm.groups()
                day = day or file_day
                inp = int(rec.get("input_tokens") or 0)
                out = int(rec.get("output_tokens") or 0)
                think = int(rec.get("thoughts_tokens") or 0)
                yield ("ledger", day, model, inp, out, think,
                       float(rec.get("est_usd") or 0))
                continue
            if line.startswith("[AWX]"):
                continue


def collect(paths, cfg: dict, day: str) -> dict:
    tot = {"calls": 0, "input": 0, "output": 0, "thinking": 0,
           "usd": 0.0, "est_usd_fallback": 0}
    skip = {"non_gemini": 0, "grounding_meter": 0, "undated": 0,
            "malformed": 0, "oversized_or_unreadable": 0}
    sources, missing = [], []
    for path in paths:
        if not path.is_file():
            missing.append(str(path))
            continue
        if path.stat().st_size > MAX_FILE_BYTES:
            skip["oversized_or_unreadable"] += 1
            continue
        matched = lines = 0
        for row in iter_spend_lines(path):
            lines += 1
            kind = row[0]
            if kind in ("non_gemini", "grounding", "malformed"):
                skip[{"grounding": "grounding_meter"}.get(kind, kind)] += 1
                continue
            _, rday, model, inp, out, think = row[:6]
            est_usd = row[6] if len(row) > 6 else None
            if rday != day:
                if rday is None:
                    skip["undated"] += 1
                continue
            matched += 1
            tot["calls"] += 1
            tot["input"] += inp
            tot["output"] += out
            tot["thinking"] += think
            if inp or out:
                tot["usd"] += cost_usd(cfg, model, inp, out)
            elif est_usd:
                tot["usd"] += est_usd
                tot["est_usd_fallback"] += 1
        sources.append({"path": str(path), "lines": lines, "matched": matched})
    return {"totals": tot, "skipped": skip, "sources": sources,
            "missing": missing}


def expand_inputs(root: Path, logs, log_dirs) -> list[Path]:
    """--log/--log-dir 인자·기본 디렉터리 → 파일 목록 (정렬·중복 제거)."""
    seeds = [Path(p) for p in (logs or [])] + [Path(p) for p in (log_dirs or [])]
    if not seeds:
        seeds = [Path(root) / DEFAULT_LOG_DIR]
    out, seen = [], set()
    for s in seeds:
        s = s if s.is_absolute() else Path(root) / s
        if s.is_dir():
            files = sorted(p for p in s.rglob("*")
                           if p.is_file() and p.suffix.lower() in LOG_SUFFIXES)
            files = files[:MAX_FILES_PER_DIR]
        else:
            files = [s]
        for f in files:
            key = str(f.resolve())
            if key not in seen:
                seen.add(key)
                out.append(f)
    return out


def level_of(pct: float, cfg: dict) -> str:
    t = cfg.get("tiers") or {}
    if pct >= float(t.get("block_at", 1.0)):
        return "block"
    if pct >= float(t.get("mock_only_at", 0.90)):
        return "mock_only"
    if pct >= float(t.get("warn_at", 0.70)):
        return "warn"
    return "ok"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(repo_root()))
    ap.add_argument("--log", action="append", default=None,
                    help="로그 파일 또는 디렉터리 (반복 가능)")
    ap.add_argument("--log-dir", action="append", default=None,
                    help="로그 디렉터리 (반복 가능)")
    ap.add_argument("--date", default=None,
                    help="KST 일자 YYYY-MM-DD (기본: 오늘 KST)")
    ap.add_argument("--price-table", default=None)
    ap.add_argument("--cap-krw", type=float, default=None)
    ap.add_argument("--check", action="store_true",
                    help="level=block이면 exit 2 (미터 자체는 호출 차단 안 함)")
    a = ap.parse_args(argv)

    root = Path(a.root).resolve()
    cfg = load_price_table(root, a.price_table)
    day = a.date or kst_day_key(datetime.now(timezone.utc))
    cap = a.cap_krw
    if cap is None:
        cap = float((cfg.get("caps") or {}).get("daily_cap_krw") or 2000)

    files = expand_inputs(root, a.log, a.log_dir)
    res = collect(files, cfg, day)
    usd = res["totals"]["usd"]
    krw = usd * float((cfg.get("fx") or {}).get("usd_krw") or 0)
    pct = (krw / cap) if cap > 0 else 0.0
    out = {
        "schema": SCHEMA,
        "date": day,
        "timezone": "Asia/Seoul",
        "krw": round(krw, 4),
        "usd": round(usd, 8),
        "capKrw": cap,
        "pct": round(pct * 100, 2),
        "level": level_of(pct, cfg),
        "calls": res["totals"]["calls"],
        "tokens": {"input": res["totals"]["input"],
                   "output": res["totals"]["output"],
                   "thinking_included": res["totals"]["thinking"]},
        "priceTable": a.price_table or DEFAULT_PRICE_TABLE,
        "sources": res["sources"],
        "missing": res["missing"],
        "skipped": res["skipped"],
        "estUsdFallbackRecords": res["totals"]["est_usd_fallback"],
    }
    print(json.dumps(out, ensure_ascii=False))
    if a.check and out["level"] == "block":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
