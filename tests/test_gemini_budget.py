"""tests.test_gemini_budget — Gemini 지출 거버너 단위 테스트 (RED→GREEN).

커버: 원장 합산(일/월), 티어 경계(<70/70~90/>=90/>=100), KST 자정 롤오버,
일·월 중 더 빡빡한 한도 선택, check --est nonzero exit, 가격 추정.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import gemini_budget  # noqa: E402
import gemini_spend_ledger as ledger  # noqa: E402

KST = timezone(timedelta(hours=9))


def _write_config(root: Path, daily=5000, monthly=20000, usd_krw=1000):
    cfg_dir = root / "configs"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "gemini-budget.yaml").write_text(
        "version: test\n"
        "caps:\n"
        f"  daily_cap_krw: {daily}\n"
        f"  monthly_cap_krw: {monthly}\n"
        '  timezone: "Asia/Seoul"\n'
        "fx:\n"
        f"  usd_krw: {usd_krw}\n"
        "tiers:\n"
        "  warn_at: 0.70\n"
        "  mock_only_at: 0.90\n"
        "  block_at: 1.00\n"
        '  downgrade_model: "gemini-2.5-flash-lite"\n'
        "pricing:\n"
        "  per_1m_usd:\n"
        "    gemini-2.5-flash: {input: 0.30, output: 2.50}\n"
        "    gemini-2.5-flash-lite: {input: 0.10, output: 0.40}\n"
        "  unknown_model: {input: 2.00, output: 12.00}\n"
        "ledger:\n"
        '  dir: "var/api-spend"\n'
        '  file_pattern: "gemini-{yyyymmdd}.jsonl"\n'
        "flags:\n"
        "  product_precheck: false\n",
        encoding="utf-8")


class LedgerSumTest(unittest.TestCase):
    """원장 합산: est_usd/est_krw 계산과 일·월 합계."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_config(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pricing_estimate(self):
        cfg = ledger.load_config(self.root)
        # 2.5-flash: 1M in *0.30 + 1M out *2.50 = 2.80 USD -> *1000 = 2800 KRW
        usd, krw = ledger.estimate_cost(cfg, "gemini-2.5-flash", 1_000_000, 1_000_000)
        self.assertAlmostEqual(usd, 2.80, places=6)
        self.assertAlmostEqual(krw, 2800.0, places=3)
        # flash-lite prefix 매칭
        usd, _ = ledger.estimate_cost(cfg, "gemini-2.5-flash-lite-001", 1_000_000, 0)
        self.assertAlmostEqual(usd, 0.10, places=6)
        # 미지 모델 = 보수적 최고가
        usd, _ = ledger.estimate_cost(cfg, "gemini-9-unknown", 1_000_000, 1_000_000)
        self.assertAlmostEqual(usd, 14.00, places=6)

    def test_append_and_day_month_sum(self):
        at = datetime(2026, 10, 14, 10, 0, tzinfo=KST)
        ledger.append_record(self.root, model="gemini-2.5-flash",
                             input_tokens=1_000_000, output_tokens=1_000_000,
                             caller="test", at=at)
        ledger.append_record(self.root, model="gemini-2.5-flash-lite",
                             input_tokens=1_000_000, output_tokens=0,
                             caller="test", at=at)
        cfg = ledger.load_config(self.root)
        day_krw, month_krw = ledger.spend_for_period(self.root, cfg, at=at)
        # 2800 (flash 2.8 USD) + 100 (lite 0.1 USD) = 2900 KRW
        self.assertAlmostEqual(day_krw, 2900.0, places=3)
        self.assertAlmostEqual(month_krw, 2900.0, places=3)


class TierTest(unittest.TestCase):
    """티어 경계: <70 normal, 70~90 downgrade, >=90 mock/free, >=100 block."""

    def test_boundaries(self):
        self.assertEqual(gemini_budget.tier_for(0.0, {}), "normal")
        self.assertEqual(gemini_budget.tier_for(0.6999, {}), "normal")
        self.assertEqual(gemini_budget.tier_for(0.70, {}), "downgrade_flash")
        self.assertEqual(gemini_budget.tier_for(0.8999, {}), "downgrade_flash")
        self.assertEqual(gemini_budget.tier_for(0.90, {}), "mock_free_only")
        self.assertEqual(gemini_budget.tier_for(0.9999, {}), "mock_free_only")
        self.assertEqual(gemini_budget.tier_for(1.00, {}), "block")
        self.assertEqual(gemini_budget.tier_for(1.50, {}), "block")

    def test_downgrade_model_surface(self):
        # 합성 cap 5000 고정 — 신 기본값 2000과 무관하게 티어 표면만 검사.
        cfg = {"tiers": {"downgrade_model": "gemini-2.5-flash-lite"},
               "caps": {"daily_cap_krw": 5000, "monthly_cap_krw": 20000}}
        d = gemini_budget.decision(cfg, day_krw=3500, month_krw=0)
        self.assertEqual(d["tier"], "downgrade_flash")
        self.assertEqual(d["suggestedModel"], "gemini-2.5-flash-lite")


class KstRolloverTest(unittest.TestCase):
    """KST 자정 롤오버: 23:59 KST와 00:01 KST는 다른 일자 파일."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_config(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_midnight_boundary(self):
        before = datetime(2026, 10, 14, 23, 59, tzinfo=KST)
        after = datetime(2026, 10, 15, 0, 1, tzinfo=KST)
        ledger.append_record(self.root, model="gemini-2.5-flash-lite",
                             input_tokens=0, output_tokens=0, caller="t",
                             est_krw=100, at=before)
        ledger.append_record(self.root, model="gemini-2.5-flash-lite",
                             input_tokens=0, output_tokens=0, caller="t",
                             est_krw=100, at=after)
        cfg = ledger.load_config(self.root)
        day_before, month = ledger.spend_for_period(self.root, cfg, at=before)
        day_after, month_after = ledger.spend_for_period(self.root, cfg, at=after)
        self.assertAlmostEqual(day_before, 100.0, places=3)
        self.assertAlmostEqual(day_after, 100.0, places=3)   # 새 날짜는 자기 것만
        self.assertAlmostEqual(month, 200.0, places=3)        # 같은 달 합산
        # UTC 자정은 KST 오전 9시 — 같은 KST 일자로 묶인다
        utc_late = datetime(2026, 10, 14, 20, 0, tzinfo=timezone.utc)  # = KST 10-15 05:00
        self.assertEqual(ledger.day_key_kst(utc_late), "20261015")


class TighterCapTest(unittest.TestCase):
    """일/월 중 더 빡빡한 한도가 usage·check 결과를 결정."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_config(self.root, daily=5000, monthly=20000)
        self.cfg = ledger.load_config(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_month_tighter(self):
        # 일 500/5000=10%, 월 19000/20000=95% -> usage 95% -> mock_free_only
        d = gemini_budget.decision(self.cfg, day_krw=500, month_krw=19000)
        self.assertAlmostEqual(d["usage"], 0.95, places=6)
        self.assertEqual(d["tier"], "mock_free_only")
        self.assertEqual(d["binding"], "monthly")

    def test_day_tighter(self):
        d = gemini_budget.decision(self.cfg, day_krw=4900, month_krw=3000)
        self.assertAlmostEqual(d["usage"], 0.98, places=6)
        self.assertEqual(d["binding"], "daily")

    def test_check_exit_codes(self):
        at = datetime(2026, 10, 14, 12, 0, tzinfo=KST)
        ledger.append_record(self.root, model="gemini-2.5-flash-lite",
                             input_tokens=0, output_tokens=0, caller="t",
                             est_krw=4500, at=at)
        # 4500 + 400 = 4900 < 5000 -> exit 0
        self.assertEqual(
            gemini_budget.main(["check", "--est", "400",
                                "--root", str(self.root), "--at",
                                at.isoformat()]), 0)
        # 4500 + 600 = 5100 >= 5000 -> block exit 2
        self.assertEqual(
            gemini_budget.main(["check", "--est", "600",
                                "--root", str(self.root), "--at",
                                at.isoformat()]), 2)

    def test_check_monthly_block(self):
        at = datetime(2026, 10, 31, 12, 0, tzinfo=KST)
        # 월 19900 누적(오늘 0) + est 200 -> 월 20100 >= 20000 block
        ledger.append_record(self.root, model="gemini-2.5-flash-lite",
                             input_tokens=0, output_tokens=0, caller="t",
                             est_krw=19900,
                             at=datetime(2026, 10, 1, 9, 0, tzinfo=KST))
        self.assertEqual(
            gemini_budget.main(["check", "--est", "200",
                                "--root", str(self.root), "--at",
                                at.isoformat()]), 2)


class UsageNormalizationTest(unittest.TestCase):
    """usageMetadata → 원장 토큰 변환: thoughts·toolUse·잔차 (dot 05:28 지적)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _write_config(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _append_usage(self, usage, model="gemini-2.5-flash"):
        norm = ledger.tokens_from_usage(usage)
        extra = {k: norm[k] for k in
                 ("thoughts_tokens", "total_tokens", "usageResidual")
                 if k in norm}
        path = ledger.append_record(self.root, model=model,
                                    input_tokens=norm["input_tokens"],
                                    output_tokens=norm["output_tokens"],
                                    caller="test", extra=extra)
        return json.loads(path.read_text(encoding="utf-8").splitlines()[-1])

    def test_thoughts_counted_as_output(self):
        # 실측 usage 98/1 + thoughts 567 = total 666 → 출력 과금은 candidates+thoughts
        rec = self._append_usage({"promptTokenCount": 98,
                                  "candidatesTokenCount": 1,
                                  "thoughtsTokenCount": 567,
                                  "totalTokenCount": 666})
        self.assertEqual(rec["input_tokens"], 98)
        self.assertEqual(rec["output_tokens"], 568)
        self.assertEqual(rec["thoughts_tokens"], 567)
        self.assertEqual(rec["total_tokens"], 666)
        # gemini-2.5-flash {input 0.30, output 2.50} USD/1M, usd_krw=1000
        expected = round((98 * 0.30 + 568 * 2.50) / 1e6 * 1000, 4)
        self.assertAlmostEqual(rec["est_krw"], expected, places=4)

    def test_tool_use_counted_as_input(self):
        norm = ledger.tokens_from_usage({"promptTokenCount": 100,
                                         "toolUsePromptTokenCount": 50,
                                         "candidatesTokenCount": 10,
                                         "totalTokenCount": 160})
        self.assertEqual(norm["input_tokens"], 150)
        self.assertEqual(norm["output_tokens"], 10)
        self.assertNotIn("usageResidual", norm)

    def test_unknown_fields_residual_to_output(self):
        # 미지 키로 합계가 total보다 작으면 잔차를 출력에 보수적으로 가산.
        norm = ledger.tokens_from_usage({"promptTokenCount": 10,
                                         "candidatesTokenCount": 20,
                                         "someFutureTokenCount": 40,
                                         "totalTokenCount": 100})
        self.assertEqual(norm["input_tokens"], 10)
        self.assertEqual(norm["output_tokens"], 90)
        self.assertEqual(norm["usageResidual"], 70)

    def test_legacy_usage_unchanged(self):
        # thoughts/toolUse 없는 기존 형태는 결과가 동일해야 한다(회귀 0).
        norm = ledger.tokens_from_usage({"promptTokenCount": 10,
                                         "candidatesTokenCount": 20,
                                         "totalTokenCount": 30})
        self.assertEqual(norm["input_tokens"], 10)
        self.assertEqual(norm["output_tokens"], 20)
        self.assertEqual(norm["thoughts_tokens"], 0)
        self.assertNotIn("usageResidual", norm)

    def test_daily_cap_default_2000(self):
        # 사용자 결정 2026-10-14: 일 상한 KRW 2,000 (상한일 뿐 소진 목표 아님).
        d = gemini_budget.decision({}, day_krw=0, month_krw=0)
        self.assertEqual(d["dayCapKrw"], 2000)
        repo_cfg = ledger.load_config(ROOT)
        self.assertEqual(repo_cfg["caps"]["daily_cap_krw"], 2000)


class RecordShapeTest(unittest.TestCase):
    """원장 레코드 필드 계약."""

    def test_fields(self):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        _write_config(root)
        at = datetime(2026, 10, 14, 9, 0, tzinfo=KST)
        path = ledger.append_record(root, model="gemini-2.5-flash",
                                    input_tokens=10, output_tokens=20,
                                    caller="unit", at=at)
        rec = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        for k in ("ts", "model", "input_tokens", "output_tokens",
                  "est_usd", "est_krw", "caller"):
            self.assertIn(k, rec)
        self.assertEqual(path.name, "gemini-20261014.jsonl")
        self.assertTrue(str(path).replace("\\", "/").endswith("var/api-spend/gemini-20261014.jsonl"))
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
