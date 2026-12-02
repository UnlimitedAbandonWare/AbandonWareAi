"""Offline tests for scripts/embed_reindex.py (E1 shadow reindex tool)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts import embed_reindex


def _manifest(path: Path, n: int, dim: int = 1536) -> Path:
    rows = []
    for i in range(n):
        rows.append({
            "id": f"doc-{i:03d}",
            "text": f"synthetic sentence {i}",
            "vector": [0.001 * i] * dim,
            "meta": {"emb_provider": "cohere", "emb_model": "embed-v5-pro", "emb_dim": dim},
        })
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return path


class EmbedReindexTest(unittest.TestCase):
    def test_dry_run_plan_never_writes(self):
        with tempfile.TemporaryDirectory() as td:
            manifest = _manifest(Path(td) / "in.jsonl", 5)
            shadow = str(Path(td) / "shadow")
            code = embed_reindex.main([
                "--manifest", str(manifest), "--shadow-dir", shadow,
                "--provider", "cohere", "--model", "embed-v5-pro", "--dim", "1536"])
            self.assertEqual(code, 0)
            self.assertFalse(Path(shadow).exists())

    def test_apply_then_verify_round_trip_100(self):
        with tempfile.TemporaryDirectory() as td:
            manifest = _manifest(Path(td) / "in.jsonl", 100)
            shadow = str(Path(td) / "shadow")
            self.assertEqual(embed_reindex.main([
                "--manifest", str(manifest), "--shadow-dir", shadow,
                "--apply", "--limit", "100",
                "--provider", "cohere", "--model", "embed-v5-pro", "--dim", "1536"]), 0)
            self.assertEqual(embed_reindex.main([
                "--verify", "--shadow-dir", shadow,
                "--expect-fp", "cohere|embed-v5-pro|1536"]), 0)

    def test_verify_flags_dim_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            manifest = _manifest(Path(td) / "in.jsonl", 3)
            shadow = Path(td) / "shadow"
            shadow.mkdir()
            bad = {"id": "bad-1", "textSha256": "x", "vector": [0.1] * 512,
                   "embed": "stored",
                   "meta": {"emb_provider": "cohere", "emb_model": "embed-v5-pro",
                            "emb_dim": 1536, "emb_fp": "cohere|embed-v5-pro|1536"}}
            (shadow / "bad-1.json").write_text(json.dumps(bad), encoding="utf-8")
            self.assertEqual(embed_reindex.main([
                "--verify", "--shadow-dir", str(shadow),
                "--expect-fp", "cohere|embed-v5-pro|1536"]), 1)

    def test_limit_is_capped_at_100(self):
        with tempfile.TemporaryDirectory() as td:
            manifest = _manifest(Path(td) / "in.jsonl", 150)
            shadow = str(Path(td) / "shadow")
            self.assertEqual(embed_reindex.main([
                "--manifest", str(manifest), "--shadow-dir", shadow,
                "--apply", "--limit", "150",
                "--provider", "cohere", "--model", "embed-v5-pro", "--dim", "1536"]), 0)
            applied = len([p for p in Path(shadow).glob("*.json")
                           if p.name != "_manifest.json"])
            self.assertEqual(applied, 100)


if __name__ == "__main__":
    unittest.main()
