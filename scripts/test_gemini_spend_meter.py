"""test_gemini_spend_meter.py — 오프라인 단위 테스트 (네트워크·유료 호출 0).

Run: python -B -m unittest scripts.test_gemini_spend_meter -v
"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from scripts import gemini_spend_meter as m  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CFG = m.load_price_table(ROOT, None)
DAY = "2026-11-12"


def _kv(model="gemini-2.5-flash", prompt=0, comp=0, think=0,
        provider="gemini", ts="2026-11-12 08:00:00"):
    extra = f" thoughtsTokens={think}" if think else ""
    return (f"{ts}  INFO  c.x.Svc  [AWX][api-spend] session=s1 "
            f"provider={provider} model={model} tier=paid why=test "
            f"promptTokens={prompt} completionTokens={comp}{extra} "
            f"httpStatus=200 estCostClass=low")


def _ledger(model="gemini-3.8-flash", inp=0, out=0, think=0,
            ts="2026-11-12T08:00:00+09:00", **kw):
    rec = {"ts": ts, "model": model, "input_tokens": inp,
           "output_tokens": out, "est_usd": 0.0, "est_krw": 0.0,
           "caller": "t"}
    if think:
        rec["thoughts_tokens"] = think
    rec.update(kw)
    return json.dumps(rec, ensure_ascii=False)


def _write(tmp: Path, name: str, lines) -> Path:
    p = tmp / name
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _collect(path: Path, cfg=CFG, day=DAY):
    return m.collect([path], cfg, day)


class ParseCostTests(unittest.TestCase):
    def test_kv_line_cost(self):
        # 1M input * $0.30 + 100k output * $2.50 = $0.55
        p = _write(Path(self._tmp()), "app.log", [_kv(prompt=1_000_000, comp=100_000)])
        r = _collect(p)
        self.assertEqual(r["totals"]["calls"], 1)
        self.assertAlmostEqual(r["totals"]["usd"], 0.55, places=6)

    def test_thinking_tokens_added_as_output(self):
        # thoughtsTokens는 출력으로 계상: +100k * $2.50 = +$0.25 → $0.80
        p = _write(Path(self._tmp()), "app.log",
                   [_kv(prompt=1_000_000, comp=100_000, think=100_000)])
        r = _collect(p)
        self.assertAlmostEqual(r["totals"]["usd"], 0.80, places=6)
        self.assertEqual(r["totals"]["thinking"], 100_000)

    def test_ledger_record_cost(self):
        # gemini-3.8-flash: 98 in * $0.75 + 568 out * $3.75 (per 1M)
        p = _write(Path(self._tmp()), "gemini-20261112.jsonl",
                   [_ledger(inp=98, out=568)])
        r = _collect(p)
        self.assertAlmostEqual(r["totals"]["usd"],
                               98 * 0.75e-6 + 568 * 3.75e-6, places=9)

    def test_ledger_thinking_not_double_counted(self):
        # 원장 output_tokens=567 안에 thoughts 567이 이미 포함 — 재합산 금지
        p = _write(Path(self._tmp()), "gemini-20261112.jsonl",
                   [_ledger(out=567, think=567)])
        r = _collect(p)
        self.assertAlmostEqual(r["totals"]["usd"], 567 * 3.75e-6, places=9)
        self.assertEqual(r["totals"]["output"], 567)

    def test_kst_date_boundary(self):
        # 11-11T16:00Z = 11-12 01:00 KST(포함), 11-11T14:59Z = 11-11 23:59 KST(제외)
        p = _write(Path(self._tmp()), "gemini-x.jsonl",
                   [_ledger(ts="2026-11-11T16:00:00Z", out=1000),
                    _ledger(ts="2026-11-11T14:59:59Z", out=9_999_999)])
        r = _collect(p)
        self.assertEqual(r["totals"]["calls"], 1)
        self.assertEqual(r["totals"]["output"], 1000)

    def _tmp(self):
        d = tempfile.mkdtemp(prefix="gsm-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        return d


class FilterLevelTests(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.mkdtemp(prefix="gsm-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self._d, ignore_errors=True))

    def test_levels_70_90_100(self):
        self.assertEqual(m.level_of(0.0, CFG), "ok")
        self.assertEqual(m.level_of(0.69, CFG), "ok")
        self.assertEqual(m.level_of(0.70, CFG), "warn")
        self.assertEqual(m.level_of(0.89, CFG), "warn")
        self.assertEqual(m.level_of(0.90, CFG), "mock_only")
        self.assertEqual(m.level_of(0.99, CFG), "mock_only")
        self.assertEqual(m.level_of(1.0, CFG), "block")
        self.assertEqual(m.level_of(1.5, CFG), "block")

    def test_non_gemini_ignored(self):
        p = _write(Path(self._d), "app.log",
                   [_kv(provider="brave", model=""),
                    _kv(provider="openai", model="gpt-5.5"),
                    '{"model":"gpt-5.5","input_tokens":9,"output_tokens":9,"ts":"2026-11-12T08:00:00+09:00"}'])
        r = _collect(p)
        self.assertEqual(r["totals"]["calls"], 0)
        self.assertEqual(r["skipped"]["non_gemini"], 3)

    def test_grounding_meter_line_skipped(self):
        line = ("2026-11-12 08:00:00 INFO [AWX][api-spend] "
                "purpose=gemini-grounding month=2026-11 observedQueries=3 "
                "requestQueries=1 monthlyAllowance=5000 meter=local_observed")
        p = _write(Path(self._d), "app.log", [line])
        r = _collect(p)
        self.assertEqual(r["totals"]["calls"], 0)
        self.assertEqual(r["skipped"]["grounding_meter"], 1)

    def test_malformed_and_missing(self):
        p = _write(Path(self._d), "x.jsonl", ["{not json", "{[1,2]}"])
        r = _collect(p)
        self.assertEqual(r["skipped"]["malformed"], 2)
        r2 = m.collect([Path(self._d) / "nope.log"], CFG, DAY)
        self.assertEqual(r2["missing"], [str(Path(self._d) / "nope.log")])

    def test_prefix_and_unknown_model(self):
        # gemini-2.5-flash-001 → flash 단가, gemini-9.9-x → unknown 보수가
        e1 = m.price_entry(CFG, "gemini-2.5-flash-001")
        self.assertEqual(float(e1["input"]), 0.30)
        e2 = m.price_entry(CFG, "gemini-9.9-x")
        self.assertEqual(float(e2["output"]), 12.00)

    def test_main_cli_end_to_end(self):
        log = _write(Path(self._d), "gemini-20261112.jsonl",
                     [_ledger(inp=1_000_000, out=100_000)])  # $0.75+$0.375=$1.125
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = m.main(["--root", str(ROOT), "--log", str(log),
                         "--date", DAY, "--cap-krw", "2000"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["date"], DAY)
        self.assertEqual(out["calls"], 1)
        self.assertAlmostEqual(out["usd"], 1.125, places=6)
        self.assertAlmostEqual(out["krw"], 1.125 * 1340, places=2)
        self.assertGreater(out["pct"], 70.0)
        self.assertEqual(out["level"], "warn")
        self.assertEqual(out["capKrw"], 2000.0)


if __name__ == "__main__":
    unittest.main()
