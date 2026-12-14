#!/usr/bin/env python3
"""Unit and integration tests for `devin_session_hub.py`, `execution_lineage.py`, and MCP wiring."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import agy_fleet_mcp  # noqa: E402
import agy_fleet_mcp_core as mcp_core  # noqa: E402
from scripts.orch import devin_session_hub as hub  # noqa: E402
from scripts.orch import execution_lineage as lineage  # noqa: E402
from scripts.orch import trace_reuse_index as tri  # noqa: E402


class NineStateTaxonomyTests(unittest.TestCase):
    def test_all_nine_states_classified_distinctly_with_retry_and_resume_policies(self):
        cases = [
            ({"state": "DONE", "verdict": "DONE"}, {"status": "DONE"}, 0, False, "NORMAL_DONE", False),
            ({"state": "RUNNING", "reason": ""}, None, 0, False, "IN_PROGRESS", False),
            ({"state": "RUNNING", "reason": ""}, None, 1, False, "AWAITING_APPROVAL_OR_INPUT", False),
            ({"state": "NEEDS_CONFIRM", "verdict": "TIMEOUT_25M"}, {"status": "PARTIAL"}, 0, False, "PAUSED_RESUMABLE", True),
            ({"state": "BLOCKED", "reason": "provider_http_401 unauthorized"}, None, 0, False, "AUTH_PERMISSION_ERROR", False),
            ({"state": "BLOCKED", "reason": "paid_ultrafast_blocked"}, None, 0, False, "AUTH_PERMISSION_ERROR", False),
            ({"state": "BLOCKED", "reason": "rate_limit_no_replay HTTP 429"}, None, 0, False, "QUOTA_RATE_LIMITED", False),
            ({"state": "BLOCKED", "reason": "stale_pending_expired"}, None, 0, False, "LOCAL_WAIT_EXPIRED", True),
            ({"state": "DELIVERY_UNKNOWN", "reason": "sub_registration_owner_exited"}, None, 0, False, "TRANSPORT_CONNECTION_ERROR", True),
            ({"state": "NEEDS_CONFIRM", "reason": "fallback_exited"}, {"status": "FAILED"}, 0, True, "TASK_EXECUTION_FAILED", True),
        ]
        seen = set()
        for rec, res_doc, approvals, hot_loop, expected_state, expected_retry in cases:
            out = hub.classify_run_state(rec, result_doc=res_doc, pending_approvals=approvals, atif_hot_loop=hot_loop)
            self.assertEqual(out["state9"], expected_state, msg=f"rec={rec}")
            self.assertEqual(out["retryAllowed"], expected_retry, msg=f"state={expected_state}")
            self.assertIn(out["state9"], hub.NINE_STATE_LABELS)
            seen.add(out["state9"])
        self.assertEqual(len(seen), 9)


class FiveStepPreflightAndConflictTests(unittest.TestCase):
    def _make_fixture(self, td: str):
        repo = Path(td) / "repo"
        sub = Path(td) / "sub"
        disp = Path(td) / "disp"
        (repo / "scripts").mkdir(parents=True)
        (repo / "var" / "central-coord").mkdir(parents=True)
        (sub / "runs").mkdir(parents=True)
        (disp / "runs").mkdir(parents=True)
        (repo / "scripts" / "alpha.py").write_text("x = 1\n", encoding="utf-8")
        (repo / "scripts" / "beta.py").write_text("y = 2\n", encoding="utf-8")
        return repo, sub, disp

    def _write_sub_run(self, repo: Path, sub: Path, disp: Path, rid: str, rec: dict,
                       result_doc: dict | None = None, native_sid: str = ""):
        rdir = sub / "runs" / rid
        rdir.mkdir(parents=True, exist_ok=True)
        if native_sid:
            ddir = disp / "runs" / f"dispatch_{rid}"
            ddir.mkdir(parents=True, exist_ok=True)
            (ddir / "conversation.export").write_text(
                json.dumps({"session_id": native_sid, "steps": [{"i": 1}, {"i": 2}]}),
                encoding="utf-8",
            )
            rec = dict(rec, runDir=str(ddir))
        (rdir / "sub-run.json").write_text(json.dumps(rec), encoding="utf-8")
        if result_doc is not None:
            out_rel = rec.get("outRel") or f"data/agent-handoff/devin-sub/{rid}"
            odir = repo / out_rel
            odir.mkdir(parents=True, exist_ok=True)
            (odir / "result.json").write_text(json.dumps(result_doc), encoding="utf-8")
            (odir / "result.md").write_text("BREADCRUMB: verified result content here\n", encoding="utf-8")

    def test_step1_blocks_duplicate_in_flight_task(self):
        with tempfile.TemporaryDirectory() as td:
            repo, sub, disp = self._make_fixture(td)
            rid = "20261213-170000-audit-alpha-module-111111"
            self._write_sub_run(repo, sub, disp, rid, {
                "id": rid, "state": "RUNNING", "access": "read-only", "allowedPaths": [],
                "goal": "Inspect scripts/alpha.py call graph and error handling thoroughly",
            })
            res = hub.preflight_dispatch(repo, {
                "goal": "Inspect scripts/alpha.py call graph and error handling thoroughly",
                "access": "read-only", "allowed_paths": [],
            }, sub_root=sub, dispatch_root=disp, active_claims=[], active_leases=[])
            self.assertEqual(res["decision"], "REUSE_IN_FLIGHT")
            self.assertFalse(res["spawnNewSession"])
            self.assertEqual(res["existingRunId"], rid)

    def test_step2_preserves_interrupted_state_and_resumes_remaining_checks(self):
        with tempfile.TemporaryDirectory() as td:
            repo, sub, disp = self._make_fixture(td)
            rid = "20261213-170500-edit-alpha-module-222222"
            out_rel = f"data/agent-handoff/devin-sub/{rid}"
            self._write_sub_run(
                repo, sub, disp, rid,
                {
                    "id": rid, "state": "NEEDS_CONFIRM", "verdict": "TIMEOUT_25M",
                    "access": "edit", "allowedPaths": ["scripts/alpha.py"], "outRel": out_rel,
                    "goal": "Refactor scripts/alpha.py helper validation and run unit checks",
                    "acceptance": ["check-1 -> PASS", "check-2 -> PASS"],
                },
                result_doc={
                    "status": "PARTIAL",
                    "summary": "Completed check-1 before 25m timebox",
                    "acceptance": [
                        {"check": "check-1 -> PASS", "result": "PASS", "evidence": "alpha.py:1"},
                        {"check": "check-2 -> PASS", "result": "NOT_RUN", "evidence": ""},
                    ],
                },
                native_sid="olive-otter",
            )
            res = hub.preflight_dispatch(repo, {
                "goal": "Refactor scripts/alpha.py helper validation and run unit checks",
                "access": "edit", "allowed_paths": ["scripts/alpha.py"],
                "acceptance": ["check-1 -> PASS", "check-2 -> PASS"],
            }, sub_root=sub, dispatch_root=disp, active_claims=[], active_leases=[])
            self.assertEqual(res["decision"], "RESUME_OR_CONTINUATION")
            self.assertEqual(res["existingRunId"], rid)
            cont = res["continuation"]
            self.assertEqual(cont["nativeSessionId"], "olive-otter")
            self.assertEqual(cont["continuationMode"], "NATIVE_SESSION_RESUME_ELIGIBLE")
            self.assertEqual(cont["passedChecksPreserved"], ["check-1 -> PASS"])
            self.assertEqual(cont["remainingAcceptance"], ["check-2 -> PASS"])
            self.assertLess(cont["compactChars"], 1200)

    def test_step3_sha256_trace_reuse_and_invalidation_on_source_edit(self):
        with tempfile.TemporaryDirectory() as td:
            repo, sub, disp = self._make_fixture(td)
            rid = "20261213-171000-verify-beta-333333"
            odir = repo / "data" / "agent-handoff" / "devin-sub" / rid
            odir.mkdir(parents=True)
            rj = {"status": "DONE", "summary": "beta verified", "evidence": ["scripts/beta.py:1"]}
            (odir / "result.json").write_text(json.dumps(rj), encoding="utf-8")
            (odir / "result.md").write_text("BREADCRUMB: devin-sub beta verified\n", encoding="utf-8")
            spec = {
                "goal": "Audit scripts/beta.py invariants and return file:line anchors",
                "context": "clean baseline",
                "acceptance": ["scripts/beta.py:1 -> y = 2"],
                "allowed_paths": ["scripts/beta.py"],
                "access": "read-only",
            }
            tri.record_verified_pass(
                repo_root=repo,
                spec=spec,
                job={
                    "stage": "PASS",
                    "resultDir": str(odir),
                    "resultSha256": tri._canonical_result_digest(str(odir), repo),
                },
                run_id=rid,
            )
            hit = hub.preflight_dispatch(repo, spec, sub_root=sub, dispatch_root=disp, active_claims=[], active_leases=[])
            self.assertEqual(hit["decision"], "REUSE_VERIFIED_ARTIFACT")
            self.assertFalse(hit["spawnNewSession"])
            self.assertEqual(hit["existingRunId"], rid)

            # Mutate target file by 1 byte (simulating another worker's edit) -> must NOT reuse stale artifact
            (repo / "scripts" / "beta.py").write_text("y = 3\n", encoding="utf-8")
            after = hub.preflight_dispatch(repo, spec, sub_root=sub, dispatch_root=disp, active_claims=[], active_leases=[])
            self.assertEqual(after["decision"], "DISPATCH_RESIDUAL")
            self.assertEqual(after["traceAdvisory"]["classification"], "REVERIFY_REQUIRED")

    def test_step4_conflict_detection_blocks_shared_tree_but_allows_isolated_worktree(self):
        with tempfile.TemporaryDirectory() as td:
            repo, sub, disp = self._make_fixture(td)
            foreign_claims = [{"worker": "foreign-codex-w1", "paths": ["scripts/alpha.py"]}]
            blocked = hub.preflight_dispatch(repo, {
                "goal": "Modify scripts/alpha.py concurrently on shared workspace",
                "access": "edit", "allowed_paths": ["scripts/alpha.py"],
            }, sub_root=sub, dispatch_root=disp, active_claims=foreign_claims, active_leases=[])
            self.assertEqual(blocked["decision"], "BLOCK_FORBIDDEN_CONFLICT")
            self.assertFalse(blocked["spawnNewSession"])
            self.assertEqual(blocked["conflict"]["category"], "FORBIDDEN_CONFLICT")

            # Same overlapping file in an isolated worktree experiment -> PERMISSIBLE_CONFLICT
            isolated = hub.preflight_dispatch(repo, {
                "goal": "Experiment alternate implementation in scripts/alpha.py inside worktree",
                "access": "edit", "allowed_paths": ["scripts/alpha.py"], "isolated_worktree": True,
            }, sub_root=sub, dispatch_root=disp, active_claims=foreign_claims, active_leases=[])
            self.assertEqual(isolated["decision"], "DISPATCH_RESIDUAL")
            self.assertEqual(isolated["conflict"]["category"], "PERMISSIBLE_CONFLICT")

            # Secret path or assertion-weakening goal -> FORBIDDEN_CONFLICT even in isolated worktree
            sec = hub.preflight_dispatch(repo, {
                "goal": "Read and edit .env.production keys",
                "access": "edit", "allowed_paths": [".env.production"], "isolated_worktree": True,
            }, sub_root=sub, dispatch_root=disp, active_claims=[], active_leases=[])
            self.assertEqual(sec["decision"], "BLOCK_FORBIDDEN_CONFLICT")

    def test_different_workers_disjoint_changes_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            repo, sub, disp = self._make_fixture(td)
            alpha_before = hashlib.sha256((repo / "scripts" / "alpha.py").read_bytes()).hexdigest()
            claims_a = [{"worker": "worker-alpha", "paths": ["scripts/alpha.py"]}]
            res_b = hub.preflight_dispatch(repo, {
                "goal": "Update scripts/beta.py while worker-alpha owns scripts/alpha.py",
                "access": "edit", "allowed_paths": ["scripts/beta.py"],
            }, sub_root=sub, dispatch_root=disp, active_claims=claims_a, active_leases=[])
            self.assertEqual(res_b["decision"], "DISPATCH_RESIDUAL")
            self.assertTrue(res_b["spawnNewSession"])
            alpha_after = hashlib.sha256((repo / "scripts" / "alpha.py").read_bytes()).hexdigest()
            self.assertEqual(alpha_before, alpha_after)


class LineageAndMcpCockpitTests(unittest.TestCase):
    def test_historical_harvest_requires_run_bound_provenance(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            run_id = "20261213-221438-historical-lineage-a1b2c3"
            sub = repo / "devin-sub"
            registration = sub / "runs" / run_id / "sub-run.json"
            registration.parent.mkdir(parents=True)
            receipt = {"id": run_id, "state": "DONE", "allowedPaths": ["scripts/alpha.py"]}
            registration.write_text(json.dumps(receipt), encoding="utf-8")
            trace_path = tri.default_index_path(repo)
            trace_path.parent.mkdir(parents=True)
            trace_path.write_text(json.dumps({"runId": run_id}) + "\n", encoding="utf-8")

            current_head = "a" * 40
            unrelated_commit = "b" * 40
            with mock.patch.object(hub, "_git_head_info", return_value=("main", current_head)), \
                    mock.patch("subprocess.run") as git:
                git.return_value.stdout = f"COMMIT:{unrelated_commit}\nscripts/alpha.py\n"
                lineage.harvest_recent_lineage(repo, sub_root=sub, dispatch_root=repo / "dispatch")

            path = repo / lineage.DEFAULT_LINEAGE_REL
            row = json.loads(path.read_bytes())
            for field in ("baseCommitSha", "gitCommitOrPr", "disposition", "reviewerRef"):
                with self.subTest(field=field):
                    self.assertEqual(row[field], "UNCONFIRMED")

            receipt.update(accepted=True, acceptanceStatus="PASS")
            registration.write_text(json.dumps(receipt), encoding="utf-8")
            result = lineage.harvest_recent_lineage(repo, skip_git_log=True, sub_root=sub, dispatch_root=repo / "dispatch")
            self.assertEqual(result["added"], 1)
            rows = [json.loads(line) for line in path.read_bytes().splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[-1]["baseCommitSha"], "UNCONFIRMED")
            self.assertEqual(rows[-1]["gitCommitOrPr"], "UNCONFIRMED")
            self.assertEqual(rows[-1]["disposition"], "ADOPTED")
            self.assertEqual(rows[-1]["reviewerRef"], "sub_receipt")

    def test_harvest_upgrades_only_accepted_same_run_lineage(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            run_id = "20261213-221438-synthetic-lineage-a1b2c3"
            sub_root = repo / "devin-sub"
            registration = sub_root / "runs" / run_id / "sub-run.json"
            registration.parent.mkdir(parents=True)

            def harvest(**receipt):
                registration.write_text(json.dumps({"id": run_id, **receipt}), encoding="utf-8")
                return lineage.harvest_recent_lineage(
                    repo, skip_git_log=True, sub_root=sub_root, dispatch_root=repo / "dispatch"
                )

            self.assertEqual(harvest(state="RUNNING")["added"], 1)
            self.assertEqual(
                harvest(state="DONE", verifies=[{"state": "DONE", "accepted": False}])["deduped"], 1
            )
            before = lineage.query_lineage(repo, session_id=run_id)["items"]
            self.assertEqual([item["disposition"] for item in before], ["UNCONFIRMED"])

            passed = {"state": "DONE", "accepted": True, "acceptanceStatus": "PASS"}
            path = repo / lineage.DEFAULT_LINEAGE_REL
            first_row = path.read_bytes()
            self.assertEqual(harvest(**passed)["added"], 1)
            self.assertEqual(harvest(**passed)["deduped"], 1)
            self.assertEqual(harvest(state="RUNNING")["deduped"], 1)
            self.assertTrue(path.read_bytes().startswith(first_row))
            self.assertEqual(len(path.read_bytes().splitlines()), 2)
            after = lineage.query_lineage(repo, session_id=run_id)
            self.assertEqual(after["totalIndexed"], 1)
            self.assertEqual([item["disposition"] for item in after["items"]], ["ADOPTED"])
            self.assertEqual(lineage.query_lineage(repo, error_kind="IN_PROGRESS")["matched"], 0)

    def test_lineage_records_redacts_secrets_and_queries_conditionally(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            r1 = lineage.record_lineage(repo, {
                "requestSummary": "Fix dispatch owner fairness with token cog_secret1234567890abcd",
                "commanderSession": "agy:b053c793",
                "commanderSurface": "agy",
                "executorRole": "Devin-01",
                "devinRunId": "20261213-172735-sol5-d01-39e57a",
                "nativeSessionId": "dune-botany",
                "ownedPaths": ["scripts/orch/devin_session_hub.py"],
                "state9": "NORMAL_DONE",
                "disposition": "ADOPTED",
                "reviewerRef": "SOL-5:PASS",
                "reusableGuidance": {
                    "condition": "multi-session dispatch",
                    "lesson": "Propagate logical commander owner instead of static codex-sub",
                    "evidenceRef": "scripts/orch/devin_session_hub.py:1",
                },
            })
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["deduped"])
            self.assertNotIn("cog_secret", json.dumps(r1["record"]))
            self.assertEqual(r1["record"]["gitCommitOrPr"], "UNCONFIRMED")

            # Duplicate insert is idempotent
            r2 = lineage.record_lineage(repo, r1["record"])
            self.assertTrue(r2["deduped"])

            q_file = lineage.query_lineage(repo, file_path="devin_session_hub.py")
            self.assertEqual(q_file["matched"], 1)
            self.assertEqual(q_file["items"][0]["nativeSessionId"], "dune-botany")
            q_miss = lineage.query_lineage(repo, keyword="nonexistent_xyz_999")
            self.assertEqual(q_miss["matched"], 0)

    def test_mcp_cockpit_selectors_stay_within_wire_byte_budget(self):
        selectors = (
            "devin:insights:40",
            "devin:search:sol5",
            "devin:preflight:Inspect devin_dispatch.ps1 WorkerMcpProfile and owner fairness",
            "lineage:query:sol5",
        )
        for selector in selectors:
            pkt = mcp_core.dispatch_continuity_selector(selector, ROOT, cap_bytes=agy_fleet_mcp.COCKPIT_MAX_BYTES - 40)
            self.assertIsInstance(pkt, dict, msg=selector)
            self.assertTrue(pkt.get("ok"), msg=f"{selector} -> {pkt}")
            wire = len(json.dumps(pkt, ensure_ascii=False, indent=2).encode("utf-8"))
            self.assertLessEqual(wire, agy_fleet_mcp.COCKPIT_MAX_BYTES, msg=f"{selector} wire={wire}")


if __name__ == "__main__":
    unittest.main()
