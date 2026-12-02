"""scripts.g2_proofread_eval 단위 테스트. 오프라인 결정적, 네트워크 0."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

try:
    from scripts import g2_proofread_eval as ev
except ImportError:  # 직접 실행 대비: python scripts/test_g2_proofread_eval.py
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import g2_proofread_eval as ev

ROOT = Path(__file__).resolve().parents[1]
REPO_CASES = ROOT / "data" / "eval" / "g2-proofread" / "cases.jsonl"


def _case(**kw):
    base = {"id": "t-1", "input": "a b", "expected": "a b", "category": "no_change", "must_keep": []}
    base.update(kw)
    return base


def _d(*cases):
    return {c["id"]: c for c in cases}


class NormTests(unittest.TestCase):
    def test_norm_collapses_whitespace(self):
        self.assertEqual(ev.norm("a\n b\t  c"), "a b c")
        self.assertEqual(ev.norm("  앞 뒤  "), "앞 뒤")


class ScoreTests(unittest.TestCase):
    def test_exact_and_norm_match(self):
        cases = _d(_case(id="a", expected="정답 문장"))
        preds = {"a": "정답 문장"}
        out = ev.score(cases, preds)
        row = out["per_case"][0]
        self.assertTrue(row["exact"])
        self.assertTrue(row["norm_match"])

    def test_norm_match_only_when_whitespace_differs(self):
        cases = _d(_case(id="a", input="x\ny", expected="x y", category="linebreak"))
        preds = {"a": "x  y\n"}
        row = ev.score(cases, preds)["per_case"][0]
        self.assertFalse(row["exact"])
        self.assertTrue(row["norm_match"])

    def test_must_keep_partial(self):
        cases = _d(_case(must_keep=["원신", "스타레일"], expected="원신"))
        preds = {"t-1": "원신 만 나옴"}
        row = ev.score(cases, preds)["per_case"][0]
        self.assertEqual(row["must_keep_hit"], 1)
        self.assertEqual(row["must_keep_total"], 2)

    def test_overcorrection_counted_on_no_change(self):
        cases = _d(
            _case(id="a", category="no_change", input="그대로", expected="그대로"),
            _case(id="b", category="no_change", input="유지", expected="유지"),
        )
        preds = {"a": "바꿈", "b": "유지"}
        out = ev.score(cases, preds)
        self.assertEqual(out["overcorrection"]["total"], 2)
        self.assertEqual(out["overcorrection"]["changed"], 1)

    def test_missing_prediction_is_miss(self):
        cases = _d(_case(id="gone", expected="x"))
        out = ev.score(cases, {})
        row = out["per_case"][0]
        self.assertTrue(row["missing"])
        self.assertFalse(row["exact"])
        self.assertEqual(out["missing_predictions"], 1)


class LoadTests(unittest.TestCase):
    def _write(self, dirpath, name, lines):
        p = Path(dirpath) / name
        p.write_text("".join(lines), encoding="utf-8")
        return p

    def test_load_cases_rejects_missing_field(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, "c.jsonl", [json.dumps({"id": "x", "input": "a"}, ensure_ascii=False) + "\n"])
            with self.assertRaises(SystemExit) as cm:
                ev.load_cases(p)
            self.assertEqual(cm.exception.code, 2)

    def test_load_cases_rejects_duplicate_id(self):
        with tempfile.TemporaryDirectory() as d:
            line = json.dumps(_case(id="dup"), ensure_ascii=False) + "\n"
            p = self._write(d, "c.jsonl", [line, line])
            with self.assertRaises(SystemExit) as cm:
                ev.load_cases(p)
            self.assertEqual(cm.exception.code, 2)

    def test_load_pred_accepts_output_pred_text_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, "p.jsonl", [
                json.dumps({"id": "a", "output": "1"}) + "\n",
                json.dumps({"id": "b", "pred": "2"}) + "\n",
                json.dumps({"id": "c", "text": "3"}) + "\n",
            ])
            preds = ev.load_pred(p)
            self.assertEqual(preds, {"a": "1", "b": "2", "c": "3"})


class CliTests(unittest.TestCase):
    def test_main_end_to_end_prints_table(self):
        with tempfile.TemporaryDirectory() as d:
            cp = Path(d) / "cases.jsonl"
            pp = Path(d) / "pred.jsonl"
            cp.write_text(json.dumps(_case(id="k", expected="참값"), ensure_ascii=False) + "\n", encoding="utf-8")
            pp.write_text(json.dumps({"id": "k", "output": "참값"}) + "\n", encoding="utf-8")
            buf = io.StringIO()
            old = sys.stdout
            sys.stdout = buf
            try:
                rc = ev.main(["--cases", str(cp), "--pred", str(pp)])
            finally:
                sys.stdout = old
            self.assertEqual(rc, 0)
            self.assertIn("no_change", buf.getvalue())


class RepoCorpusTests(unittest.TestCase):
    def test_repo_cases_load_and_count(self):
        if not REPO_CASES.exists():
            self.skipTest("repo cases.jsonl 없음")
        cases = ev.load_cases(REPO_CASES)
        self.assertEqual(len(cases), 120)
        counts = {}
        for c in cases.values():
            counts[c["category"]] = counts.get(c["category"], 0) + 1
        self.assertEqual(counts, {
            "spacing": 30, "linebreak": 20, "proper_noun": 20,
            "number_unit": 15, "markdown_emoji": 15, "no_change": 20,
        })

    def test_repo_cases_expected_differs_except_no_change(self):
        if not REPO_CASES.exists():
            self.skipTest("repo cases.jsonl 없음")
        for c in ev.load_cases(REPO_CASES).values():
            if c["category"] == "no_change":
                self.assertEqual(c["input"], c["expected"], c["id"])
            else:
                self.assertNotEqual(c["input"], c["expected"], c["id"])


if __name__ == "__main__":
    unittest.main()
