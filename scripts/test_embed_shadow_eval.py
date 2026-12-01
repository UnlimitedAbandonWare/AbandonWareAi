"""Offline tests for scripts/embed_shadow_eval.py (E1 shadow-index validation).

All lanes are fake/jsonl embedders ??zero network, zero key reads.
"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from scripts import embed_shadow_eval as ese


def _write_docs(root: Path, n: int) -> Path:
    ddir = root / "docs"
    ddir.mkdir()
    for i in range(n):
        (ddir / f"doc-{i:03d}.md").write_text(
            f"# doc {i}\ntopic{i:03d} alpha beta shared corpus filler text\n",
            encoding="utf-8")
    return ddir


def _write_queries(root: Path, n: int) -> Path:
    qf = root / "queries.jsonl"
    rows = [{"id": f"q-{i:03d}", "text": f"topic{i:03d} gamma lookup"}
            for i in range(n)]
    qf.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return qf


def _run(argv: list[str]) -> tuple[int, dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = ese.main(argv)
    out = buf.getvalue().strip().splitlines()
    return code, (json.loads(out[-1]) if out else {})


class EmbedShadowEvalTest(unittest.TestCase):
    def test_identical_embedders_pass(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ddir = _write_docs(root, 24)
            qf = _write_queries(root, 8)
            code, rep = _run([
                "--docs-dir", str(ddir), "--queries", str(qf),
                "--baseline", "fake:dim=64,seed=a",
                "--candidate", "fake:dim=64,seed=a",
                "--work-dir", str(root / "w1")])
            self.assertEqual(code, 0)
            self.assertEqual(rep["verdict"], "PASS")
            self.assertAlmostEqual(rep["metrics"]["recall_at_k"], 1.0)
            self.assertAlmostEqual(rep["metrics"]["top1_agree"], 1.0)

    def test_different_seed_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ddir = _write_docs(root, 24)
            qf = _write_queries(root, 8)
            code, rep = _run([
                "--docs-dir", str(ddir), "--queries", str(qf),
                "--baseline", "fake:dim=64,seed=a",
                "--candidate", "fake:dim=64,seed=b",
                "--work-dir", str(root / "w2")])
            self.assertEqual(code, 1)
            self.assertEqual(rep["verdict"], "FAIL")
            self.assertLess(rep["metrics"]["recall_at_k"], 0.8)

    def test_dim_mismatch_refuses(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ddir = _write_docs(root, 24)
            qf = _write_queries(root, 8)
            code, rep = _run([
                "--docs-dir", str(ddir), "--queries", str(qf),
                "--baseline", "fake:dim=64,seed=a",
                "--candidate", "fake:dim=32,seed=a",
                "--work-dir", str(root / "w3")])
            self.assertEqual(code, 2)
            self.assertEqual(rep["verdict"], "REFUSE")
            self.assertIn("dim_mismatch", rep["reasons"][0])

    def test_fingerprint_assert_refuses(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ddir = _write_docs(root, 24)
            qf = _write_queries(root, 8)
            code, rep = _run([
                "--docs-dir", str(ddir), "--queries", str(qf),
                "--baseline", "fake:dim=64,seed=a",
                "--candidate", "fake:dim=64,seed=a",
                "--candidate-fp", "fake|seed-zzz|64",
                "--work-dir", str(root / "w4")])
            self.assertEqual(code, 2)
            self.assertEqual(rep["verdict"], "REFUSE")

    def test_dry_run_prints_plan_without_indexes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ddir = _write_docs(root, 24)
            qf = _write_queries(root, 8)
            wdir = root / "w5"
            code, rep = _run([
                "--docs-dir", str(ddir), "--queries", str(qf),
                "--baseline", "fake:dim=64,seed=a",
                "--candidate", "fake:dim=64,seed=a",
                "--dry-run", "--work-dir", str(wdir)])
            self.assertEqual(code, 0)
            self.assertEqual(rep["mode"], "dry-run")
            self.assertEqual(rep["docs"], 24)
            self.assertEqual(rep["queries"], 8)
            self.assertFalse((wdir / "baseline-docs.json").exists())

    def test_slice_to_shared_dim_passes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ddir = _write_docs(root, 24)
            qf = _write_queries(root, 8)
            code, rep = _run([
                "--docs-dir", str(ddir), "--queries", str(qf),
                "--baseline", "fake:dim=96,seed=a",
                "--candidate", "fake:dim=96,seed=a",
                "--slice", "64",
                "--work-dir", str(root / "w5b")])
            self.assertEqual(code, 0)
            self.assertEqual(rep["baseline"]["dim"], 64)
            self.assertEqual(rep["candidate"]["dim"], 64)

    def test_jsonl_lane_round_trip_pass(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ddir = _write_docs(root, 24)
            qf = _write_queries(root, 8)
            emb = ese.FakeEmbedder(dim=64, seed="a")
            texts = {p.stem: p.read_text(encoding="utf-8") for p in ddir.glob("*.md")}
            texts.update({f"q-{i:03d}": f"topic{i:03d} gamma lookup" for i in range(8)})
            man = root / "vecs.jsonl"
            rows = [{"id": k, "text": t, "vector": emb.embed_one(t),
                     "meta": {"emb_provider": "fake", "emb_model": "seed-a",
                              "emb_dim": 64}} for k, t in texts.items()]
            man.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            code, rep = _run([
                "--docs-dir", str(ddir), "--queries", str(qf),
                "--baseline", f"jsonl:{man}",
                "--candidate", f"jsonl:{man}",
                "--work-dir", str(root / "w6")])
            self.assertEqual(code, 0)
            self.assertEqual(rep["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
