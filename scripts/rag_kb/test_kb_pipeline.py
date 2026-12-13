"""No provider or production corpus. Run python -B -m unittest discover -s scripts/rag_kb."""
import contextlib
import datetime
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import kb_dense_eval as evaluate
import kb_promote as promote
import kb_validate as validate


class PublicCorpusTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in ("approved", "retracted", "verification", "candidates"):
            (self.root / name).mkdir()
        for obj, key, val in [(promote, "KB", self.root), (validate, "ROOT", self.root),
                              (promote, "ROOT", self.root), (promote, "LEDGER", self.root / "ledger.jsonl")]:
            handle = patch.object(obj, key, val)
            handle.start()
            self.addCleanup(handle.stop)
        self.doc = "kb-public-topic"
        self.md = self.root / "candidates" / (self.doc + ".md")
        self.receipt = self.root / "verification" / (self.doc + ".json")
        date = datetime.date.today().isoformat()
        url = "https://example.org/guide"
        front = dict(doc_id=self.doc, author="writer", sharing="public", doc_kind="technical",
                     title="Public example", topic="search", language="ko", version=1, created=date,
                     last_verified=date, verification_status="candidate", confidence=0,
                     query_hints=["concept", "limit"], sources=[dict(url=url)], license_scope="public-docs-summary")
        promote.write_doc(self.md, front, "\n".join("## " + s + "\nExample." for s in validate.REQUIRED_SECTIONS))
        self.review = dict(doc_id=self.doc, author="writer", verifier="independent", verdict="pass",
                           checked_claims=3, unsupported_claims=[], confidence=0.85, verified_at=date,
                           source_checks=[dict(url=url, supports="concept, scope, limit")],
                           candidate_sha256=hashlib.sha256(self.md.read_bytes()).hexdigest())
        self.receipt.write_text(json.dumps(self.review), encoding="utf8")

    def invoke(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return promote.main([args[0], "--doc-id", self.doc, "--reason", "test", *args[1:]])

    def test_review_is_bound_to_exact_candidate(self):
        self.md.write_bytes(self.md.read_bytes() + b"edited")
        self.assertEqual(self.invoke("promote"), 1)
        self.assertTrue(self.md.exists())

    def test_missing_or_self_review_and_nonfinite_scores(self):
        for changes in (dict(verifier="writer"), dict(confidence=float("nan")), dict(source_checks=[]),
                        dict(unsupported_claims=["uncertain"]), dict(verified_at="")):
            self.receipt.write_text(json.dumps({**self.review, **changes}), encoding="utf8")
            self.assertEqual(self.invoke("promote", "--dry-run"), 1)

    def test_retract_restore_exact_content(self):
        self.assertEqual(self.invoke("promote"), 0)
        public = self.root / "approved" / self.md.name
        version = public.read_bytes()
        self.assertEqual(self.invoke("retract", "--dry-run"), 0)
        self.assertTrue(public.exists())
        self.assertEqual(self.invoke("retract"), 0)
        self.assertFalse(public.exists())
        self.assertEqual(self.invoke("restore"), 0)
        self.assertEqual(public.read_bytes(), version)
        self.assertEqual(self.invoke("retract"), 0)
        (self.root / "retracted" / self.md.name).write_bytes(version + b"changed")
        self.assertEqual(self.invoke("restore", "--dry-run"), 1)
        self.assertEqual(self.invoke("restore"), 1)

    def test_restore_rechecks_original_claim_coverage_and_review_date(self):
        self.assertEqual(self.invoke("promote"), 0)
        self.assertEqual(self.invoke("retract"), 0)
        reviewed = json.loads(self.receipt.read_text(encoding="utf8"))
        for changes in (dict(source_checks=[dict(url="https://example.org/unrelated", supports="other")]),
                        dict(verified_at="2000-01-01"), dict(confidence=.99)):
            self.receipt.write_text(json.dumps({**reviewed, **changes}), encoding="utf8")
            self.assertEqual(self.invoke("restore", "--dry-run"), 1)
        self.assertFalse((self.root / "approved" / self.md.name).exists())

    def test_one_immutable_backup_per_approved_revision_outside_runtime(self):
        self.assertEqual(self.invoke("promote", "--dry-run"), 0)
        root = self.root / "var" / "rag-kb" / "backups" / self.doc
        self.assertFalse(root.exists())
        self.assertEqual(self.invoke("promote"), 0)
        reviewed = json.loads(self.receipt.read_text(encoding="utf8"))
        saved = root / reviewed["approved_sha256"]
        self.assertEqual((saved / self.md.name).read_bytes(), (self.root / "approved" / self.md.name).read_bytes())
        self.assertEqual((saved / self.receipt.name).read_bytes(), self.receipt.read_bytes())
        self.assertEqual(self.invoke("retract"), 0)
        self.assertEqual(self.invoke("restore"), 0)
        self.assertEqual(list(root.iterdir()), [saved])

    def test_unpaired_evaluation_and_filter_change_rejected(self):
        def arm():
            return {"summary": {"embFpFilter": ""}, "heldout": [{"qid": i} for i in range(38)],
                    "regression": [{"qid": i} for i in range(60)]}
        broken = arm()
        broken["regression"].pop()
        with self.assertRaises(ValueError):
            evaluate.validate_pair(arm(), broken)
        changed = arm()
        changed["summary"]["embFpFilter"] = "different"
        with self.assertRaises(ValueError):
            evaluate.validate_pair(changed, arm())

    def test_repeat_chunks_do_not_inflate_gain(self):
        score = evaluate.score([{"docId": "a"}, {"docId": "b"}, {"docId": "b"}], {"b"})
        self.assertEqual(score["rr"], 0.5)
        self.assertAlmostEqual(score["ndcg"], 0.63092975)
