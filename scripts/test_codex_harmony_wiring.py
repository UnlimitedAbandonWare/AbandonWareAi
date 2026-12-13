"""Focused regression tests for WP2/WP4 conditional rationale wiring and hook containment."""
from __future__ import annotations

from argparse import Namespace
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
HOOKS_DIR = ROOT / "tools" / "skill_absorb" / "hooks"
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.append(str(SCRIPTS))
if str(HOOKS_DIR) not in sys.path:
    sys.path.append(str(HOOKS_DIR))

import post_edit_lint as pel  # noqa: E402
from orch import know  # noqa: E402
import git_experience_recall as ger  # noqa: E402
import selfask_triad as triad  # noqa: E402
import agy_continuous_engine as ace  # noqa: E402
import awx_auto_trigger_engine as ate  # noqa: E402
import ecosystem_synergy_quantifier as esq  # noqa: E402
import uaw_dynamic_skill_bridge as uaw  # noqa: E402


def _canon_sha(doc: dict) -> str:
    payload = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _write_temp_registry(root: Path, doc: dict | str) -> None:
    cfg = root / "configs"
    cfg.mkdir(parents=True, exist_ok=True)
    text = doc if isinstance(doc, str) else json.dumps(doc, ensure_ascii=False)
    (cfg / "decision-rationale-registry.json").write_text(text, encoding="utf-8")


class CodexHarmonyWiringTests(unittest.TestCase):
    def test_know_lookup_and_match_rationale_live_repo(self):
        bm25_rows = know.lookup(ROOT, "bm25")
        self.assertTrue(any(r.get("id") == "CDR-01" and r.get("current") for r in bm25_rows))
        codex_rows = know.lookup(ROOT, "codex")
        self.assertTrue(any(r.get("id") == "CDR-09" and r.get("current") for r in codex_rows))

        hit_topic = know.match_rationale(ROOT, topic="bm25")
        self.assertIsNotNone(hit_topic)
        self.assertEqual(hit_topic["id"], "CDR-01")

        hit_path = know.match_rationale(ROOT, paths=["var/rag-fusion-1212-2651/BM25.ko.md"])
        self.assertIsNotNone(hit_path)
        self.assertEqual(hit_path["id"], "CDR-01")

        self.assertIsNone(know.match_rationale(ROOT, topic="bm25", paths=["scripts/orch/trace_reuse_index.py"]))
        self.assertIsNone(know.match_rationale(ROOT))
        # Pin bypass via empty string or bogus hash must fail closed even on REPO_ROOT.
        self.assertEqual(know.list_rationales(ROOT, expected_sha256=""), [])
        self.assertIsNone(know.match_rationale(ROOT, topic="bm25", expected_sha256=""))

    def test_know_fail_closed_on_duplicate_key_drift_and_ambiguity(self):
        with TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "docs" / "a.md"
            src.parent.mkdir(parents=True)
            src.write_bytes(b"hello")
            digest = hashlib.sha256(b"hello").hexdigest()

            _write_temp_registry(
                tmp,
                '{"schema":"awx.decision-rationale-registry.v1","version":1,"version":2,"entries":[]}',
            )
            self.assertEqual(know.list_rationales(tmp), [])

            dup_doc = {
                "schema": "awx.decision-rationale-registry.v1",
                "version": 1,
                "entries": [
                    {"id": "T-1", "topic": "dup", "aliases": [], "summary": "one", "sources": {"docs/a.md": digest}},
                    {"id": "T-2", "topic": "dup", "aliases": [], "summary": "two", "sources": {"docs/a.md": digest}},
                ],
            }
            _write_temp_registry(tmp, dup_doc)
            self.assertIsNone(know.match_rationale(tmp, topic="dup", expected_sha256=_canon_sha(dup_doc)))

            solo_doc = {
                "schema": "awx.decision-rationale-registry.v1",
                "version": 1,
                "entries": [
                    {"id": "T-1", "topic": "solo", "aliases": [], "summary": "one", "sources": {"docs/a.md": digest}}
                ],
            }
            _write_temp_registry(tmp, solo_doc)
            # Unpinned synthetic registry on alternate root must be rejected.
            self.assertEqual(know.list_rationales(tmp), [])
            self.assertIsNone(know.match_rationale(tmp, topic="solo"))
            # Pinned synthetic registry succeeds until source drifts.
            solo_pin = _canon_sha(solo_doc)
            self.assertIsNotNone(know.match_rationale(tmp, topic="solo", expected_sha256=solo_pin))
            src.write_bytes(b"drifted")
            self.assertIsNone(know.match_rationale(tmp, topic="solo", expected_sha256=solo_pin))

    def test_git_experience_recall_conditional_surfacing(self):
        res = ger.recall(
            ROOT,
            ask="BM25 retrieval defaults weighted RRF",
            targets=["var/rag-fusion-1212-2651/BM25.ko.md"],
            limit=5,
            max_bytes=1500,
            dedupe_provenance=True,
        )
        self.assertTrue(any(r.get("source") == "decision-rationale" and r.get("ref") == "CDR-01" for r in res["entries"]))

        unrelated = ger.recall(ROOT, ask="unrelatedxyz999", limit=5, max_bytes=1500)
        self.assertFalse(any(r.get("source") == "decision-rationale" for r in unrelated["entries"]))

    def test_selfask_rewrite_attaches_advisory_rationale(self):
        args = Namespace(
            question="Should we switch BM25 cutoff?",
            paths="var/rag-fusion-1212-2651/BM25.ko.md",
            mode="ON",
            trigger="force",
            infer_trigger=False,
            topic="",
        )
        payload = triad.rewrite_payload(args)
        self.assertEqual(payload["verdict"], "AUTO")
        self.assertEqual((payload.get("decisionRationale") or {}).get("id"), "CDR-01")

    def test_subdealer_brief_wire_cap_and_blocker_tail_preservation(self):
        doc = {
            "campaignId": "test-camp",
            "directiveRevision": 1,
            "baseCommit": "deadbeef",
            "tasks": {
                "t1": {
                    "feature": "bm25",
                    "allowed_paths": ["var/rag-fusion-1212-2651/BM25.ko.md"],
                    "goal": "G " * 140,
                    "blockerReason": "HEAD_" + ("x" * 160) + "_TAIL_TOKEN_42",
                    "acceptance": ["Check recall"],
                }
            },
        }
        out = ace.build_codex_subdealer_brief(doc, "t1", max_bytes=1050, repo_root=ROOT)
        self.assertLessEqual(out["wireBytes"], 1050)
        self.assertIn("_TAIL_TOKEN_42", out["packet"]["observedBlocker"])

        # Long blocker >220 chars must still keep its tail on initial trim.
        long_blocker_doc = {
            "campaignId": "test-camp",
            "directiveRevision": 1,
            "baseCommit": "deadbeef",
            "tasks": {
                "t1": {
                    "feature": "bm25",
                    "allowed_paths": ["var/rag-fusion-1212-2651/BM25.ko.md"],
                    "goal": "Check blocker tail",
                    "blockerReason": "PREFIX_" + ("y" * 350) + "_TAIL_EVIDENCE",
                    "acceptance": ["Check recall"],
                }
            },
        }
        long_out = ace.build_codex_subdealer_brief(long_blocker_doc, "t1", repo_root=ROOT)
        self.assertLessEqual(long_out["wireBytes"], 1600)
        self.assertIn("_TAIL_EVIDENCE", long_out["packet"]["observedBlocker"])

        full_out = ace.build_codex_subdealer_brief(
            {
                "campaignId": "test-camp",
                "directiveRevision": 1,
                "baseCommit": "deadbeef",
                "tasks": {
                    "t1": {
                        "feature": "bm25",
                        "allowed_paths": ["var/rag-fusion-1212-2651/BM25.ko.md"],
                        "goal": "Verify BM25",
                        "blockerReason": "none",
                        "acceptance": ["Check recall"],
                    }
                },
            },
            "t1",
            repo_root=ROOT,
        )
        self.assertLessEqual(full_out["wireBytes"], 1600)
        self.assertEqual((full_out["packet"].get("decisionRationale") or {}).get("id"), "CDR-01")

    def test_auto_trigger_rationale_respects_hook_budget_and_conflicting_selector(self):
        res = ate.evaluate_trigger(
            "Check var/rag-fusion-1212-2651/BM25.ko.md BM25 retrieval defaults",
            client="codex",
            root=ROOT,
        )
        self.assertTrue(res.get("triggered"))
        self.assertLessEqual(len(res["hookHint"].encode("utf-8")), ate.MAX_HOOK_BYTES)
        self.assertEqual((res.get("decisionRationale") or {}).get("id"), "CDR-01")

        # Routed to source-write with BM25 path must NOT match CDR-01.
        conflict = ate.evaluate_trigger(
            "patch fix var/rag-fusion-1212-2651/BM25.ko.md",
            client="codex",
            root=ROOT,
        )
        self.assertEqual(conflict.get("intent"), "source-write")
        self.assertIsNone(conflict.get("decisionRationale"))

    def test_uaw_refresh_single_scan_even_when_cache_write_fails(self):
        with TemporaryDirectory() as td:
            with patch.object(uaw, "_write_cache", return_value=None), \
                 patch.object(uaw, "observe_sessions", wraps=uaw.observe_sessions) as obs_spy:
                rc = uaw.main(["--refresh", "--days", "1", "--root", str(ROOT), "--sessions-dir", td])
            self.assertEqual(rc, 0)
            obs_spy.assert_called_once()
            self.assertEqual(obs_spy.call_args.kwargs.get("days"), 1)

    def test_post_edit_lint_readonly_bash_fast_skip_and_quantifier_clamp(self):
        self.assertEqual(
            pel.candidate_paths({"tool_name": "Bash", "tool_input": {"command": "rg -n BM25 docs/"}}),
            [],
        )
        with TemporaryDirectory() as td:
            tmp = Path(td)
            res = esq.record_agy_stop_receipt(
                tmp,
                json.dumps({"conversationId": "conv-1", "invocationNum": 10**20}).encode("utf-8"),
            )
            self.assertTrue(res["ok"])
            rec = json.loads((tmp / "var" / "selfimprove" / "agy-stop-receipts.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rec["invocationNum"], 1_000_000)


if __name__ == "__main__":
    unittest.main()
