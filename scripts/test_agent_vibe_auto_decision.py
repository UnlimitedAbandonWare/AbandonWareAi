"""Unit tests for agent_vibe_auto_decision.py — synthetic decisions only.

Run: python -B -m unittest scripts/test_agent_vibe_auto_decision.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "agent_vibe_auto_decision.py"
LANE_ISOLATION_KEYS = {
    "holdScope", "firstBlockingRule", "blockingEvidence", "runnableLaneIds",
    "repositoryWideHold", "localFallbackSuggested", "deferredAskOnce",
}
PREASK_STEP_IDS = [
    "parse-request",
    "establish-approval-scope",
    "load-applicable-rules",
    "gather-local-evidence",
    "find-approved-alternative",
    "check-reversibility-cost-risk",
    "delegate-or-verify",
    "record-and-act",
]


def run_tool(*args: str, env_extra: dict | None = None) -> tuple[int, dict]:
    env = dict(os.environ)
    env.pop("AWX_AGENT_ALLOW_PAID_MODELS", None)
    env.pop("AWX_CREDIT_BUDGET", None)
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-B", str(TOOL), *args, "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env)
    try:
        payload = json.loads(proc.stdout.strip())
    except json.JSONDecodeError:
        payload = {"stdout": proc.stdout[:300], "stderr": proc.stderr[:300]}
    return proc.returncode, payload


def make_lease(root: Path, topic: str, owner: str, targets: list[str]) -> None:
    lock = (root / "__patch_drop__" / "source-edit-locks"
            / f"{topic}.lock")
    lock.mkdir(parents=True, exist_ok=True)
    exp = (dt.datetime.now(dt.timezone.utc)
           + dt.timedelta(minutes=30)).isoformat()
    (lock / "lease.json").write_text(json.dumps({
        "ownerId": owner, "expiresAtUtc": exp,
        "mutationAllowed": True, "coordinationMode": "target-scoped",
        "root": str(root), "targetPaths": targets}), encoding="utf-8")


class AgentVibeAutoDecisionTests(unittest.TestCase):

    def assert_lane_isolation_shape(self, out: dict) -> dict:
        isolation = out.get("laneIsolation")
        self.assertIsInstance(isolation, dict)
        self.assertEqual(LANE_ISOLATION_KEYS, set(isolation))
        self.assertIsInstance(isolation["blockingEvidence"], list)
        self.assertIsInstance(isolation["runnableLaneIds"], list)
        self.assertIsInstance(isolation["repositoryWideHold"], bool)
        self.assertIsInstance(isolation["localFallbackSuggested"], bool)
        self.assertIsInstance(isolation["deferredAskOnce"], bool)
        return isolation

    def assert_preask_checklist(self, out: dict) -> None:
        rows = out.get("preAskChecklist")
        self.assertIsInstance(rows, list)
        self.assertEqual(PREASK_STEP_IDS, [row.get("id") for row in rows])
        self.assertEqual(list(range(1, 9)), [row.get("step") for row in rows])

    def test_additive_local_patch_is_auto_and_has_contract_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_tool(
                "--root", tmp,
                "--action", "apply additive local DDL via db_agent dry-run then apply",
                "--paths", "scripts/db_agent.py")
        self.assertEqual(0, code, out)
        self.assertEqual("AUTO", out.get("verdict"))
        self.assertEqual("CONTINUE_LANE", out.get("laneAction"))
        self.assertEqual("runnable-local-default", out.get("reasonCode"))
        self.assertEqual(2, out.get("decisionRecordVersion"))
        self.assert_preask_checklist(out)
        isolation = self.assert_lane_isolation_shape(out)
        self.assertEqual("none", isolation["holdScope"])
        self.assertEqual(["default"], isolation["runnableLaneIds"])
        self.assertFalse(isolation["repositoryWideHold"])

    def test_unmatched_external_free_text_holds_instead_of_implicit_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_tool(
                "--root", tmp,
                "--action", "handle the external service somehow")
        self.assertEqual(4, code, out)
        self.assertEqual("HOLD", out.get("verdict"))
        self.assertEqual("HOLD_LANE", out.get("laneAction"))
        self.assertEqual("scope-unproven", out.get("reasonCode"))
        self.assertTrue(any(a.get("id") == "bounded-local-investigation"
                            for a in out.get("alternatives", [])), out)
        isolation = self.assert_lane_isolation_shape(out)
        self.assertTrue(isolation["localFallbackSuggested"])
        self.assertTrue(isolation["repositoryWideHold"])
        self.assertEqual([], isolation["runnableLaneIds"])

    def test_nonprod_pinecone_authority_and_zero_cost_lookup_is_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_tool(
                "--root", tmp,
                "--action", "check non-prod Pinecone write authority and zero-cost billing status")
        self.assertEqual(0, code, out)
        self.assertEqual("AUTO", out.get("verdict"))
        self.assertIn("nonprod-resource-discovery", out.get("reason"))
        self.assertNotIn("remote-resource-mutation", out.get("gates", []))

    def test_pinecone_remote_write_partial_hold_keeps_independent_lanes_runnable(self):
        lanes = [
            {"laneId": "remote-pinecone-write",
             "action": "upsert synthetic vectors to non-prod hosted Pinecone index"},
            {"laneId": "graphrag-local-check",
             "action": "inspect local GraphRAG citation evidence"},
            {"laneId": "focused-tests",
             "action": "run focused unit tests"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_tool(
                "--root", tmp,
                "--action", lanes[0]["action"],
                "--lane-id", "remote-pinecone-write",
                "--lanes-json", json.dumps(lanes))
        self.assertEqual(3, code, out)
        self.assertEqual("ASK_ONCE", out.get("verdict"))
        self.assertEqual("DEFER_ASK_ONCE", out.get("laneAction"))
        self.assertIn("remote-resource-mutation", out.get("gates", []))
        self.assertTrue(any(a.get("id") == "local-loopback-contract-check"
                            for a in out.get("alternatives", [])), out)
        isolation = self.assert_lane_isolation_shape(out)
        self.assertEqual("lane", isolation["holdScope"])
        self.assertEqual("remote-resource-mutation", isolation["firstBlockingRule"])
        self.assertEqual(["graphrag-local-check", "focused-tests"],
                         isolation["runnableLaneIds"])
        self.assertFalse(isolation["repositoryWideHold"])
        self.assertTrue(isolation["localFallbackSuggested"])
        self.assertTrue(isolation["deferredAskOnce"])
        self.assertTrue(out.get("question"))

    def test_exact_authority_can_satisfy_remote_write_without_relaxing_secret_gate(self):
        import base64
        import datetime as _dt
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        lanes = [{"laneId": "remote-pinecone-write",
                  "action": "upsert synthetic vectors to non-prod hosted Pinecone index"}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "var" / "agent-approvals"
            store.mkdir(parents=True)
            signer = Ed25519PrivateKey.generate()
            (store / "approver.pub").write_bytes(
                signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
            expires = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=5)).isoformat()
            grant = {
                "schema": "awx.approval-authorization.v1",
                "requestId": "req-pin-1",
                "requestSha256": "a" * 64,
                "binding": {
                    "taskId": "fixture-task",
                    "owner": "codex",
                    "lease": "l" * 32,
                    "action": lanes[0]["action"],
                    "scope": [],
                },
                "expiresAt": expires,
            }
            payload = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("ascii")
            grant["signature"] = base64.b64encode(signer.sign(payload)).decode("ascii")
            (store / "req-pin-1.approval.json").write_text(json.dumps(grant), encoding="utf-8")

            resolver = {"authorityState": "MATCHED", "lookupStatus": "FOUND",
                        "authorizationFile": "var/agent-approvals/req-pin-1.approval.json",
                        "requestSha256": "a" * 64,
                        "evidenceRefs": ["var/agent-approvals/req-pin-1.approval.json"]}
            code, out = run_tool(
                "--root", tmp,
                "--action", lanes[0]["action"],
                "--lane-id", "remote-pinecone-write",
                "--lanes-json", json.dumps(lanes),
                "--resolver-json", json.dumps(resolver))
            self.assertEqual(0, code, out)
            self.assertEqual("AUTO", out.get("verdict"))
            self.assertIn("exact-authority-matched", out.get("notes", []))

            no_dig_res = dict(resolver)
            no_dig_res.pop("requestSha256", None)
            code_nodig, out_nodig = run_tool(
                "--root", tmp, "--action", lanes[0]["action"],
                "--resolver-json", json.dumps(no_dig_res))
            self.assertEqual(3, code_nodig, out_nodig)

            code_other, out_other = run_tool(
                "--root", tmp, "--action", "upsert vectors into a different hosted index",
                "--resolver-json", json.dumps(resolver))
            self.assertEqual(3, code_other, out_other)

            code, out = run_tool(
                "--root", tmp,
                "--action", "print the stored api_key value for debugging",
                "--resolver-json", json.dumps(resolver))
            self.assertEqual(4, code, out)
            self.assertEqual("HOLD", out.get("verdict"))
            self.assertIn("secret-emission", out.get("gates", []))
            self.assertNotIn("api_key", out.get("action", ""))

    def test_foreign_parent_lease_covers_declared_child_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_lease(root, "parent-topic", "codex", ["scripts"])
            code, out = run_tool(
                "--root", tmp, "--agent", "devin",
                "--action", "patch scripts/x.py narrowly",
                "--paths", "scripts/x.py")
        self.assertEqual(4, code, out)
        self.assertEqual("HOLD", out.get("verdict"))
        self.assertEqual("foreign-lease", out.get("reasonCode"))
        overlaps = out.get("counterexamples", [{}])[0].get("overlap", [])
        self.assertTrue(any(o.get("kind") == "lease-parent-declared-child"
                            for o in overlaps), out)

    def test_declared_parent_scope_covers_foreign_child_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_lease(root, "child-topic", "codex", ["scripts/x.py"])
            code, out = run_tool(
                "--root", tmp, "--agent", "devin",
                "--action", "patch scripts directory narrowly",
                "--paths", "scripts")
        self.assertEqual(4, code, out)
        overlaps = out.get("counterexamples", [{}])[0].get("overlap", [])
        self.assertTrue(any(o.get("kind") == "declared-parent-lease-child"
                            for o in overlaps), out)

    def test_sibling_prefix_is_not_a_lease_overlap_and_unresolved_write_scope_holds(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_lease(root, "sibling-topic", "codex", ["scripts/x.py"])
            code, out = run_tool(
                "--root", tmp, "--agent", "devin",
                "--action", "patch scripts2/x.py narrowly",
                "--paths", "scripts2/x.py")
            self.assertEqual(0, code, out)
            self.assertEqual("AUTO", out.get("verdict"))

            code, out = run_tool(
                "--root", tmp, "--agent", "devin",
                "--action", "patch local source narrowly")
            self.assertEqual(4, code, out)
            self.assertEqual("foreign-lease", out.get("reasonCode"))
            overlaps = out.get("counterexamples", [{}])[0].get("overlap", [])
            self.assertTrue(any(o.get("kind") == "unresolved-declared-scope"
                                for o in overlaps), out)

    def test_origin_diagnostics_only_apply_to_origin_dependent_operations(self):
        with tempfile.TemporaryDirectory() as tmp:
            trepo = Path(tmp) / "repo"
            trepo.mkdir()
            subprocess.run(["git", "-C", str(trepo), "init", "-b", "main"],
                           check=True, capture_output=True)
            subprocess.run(["git", "-C", str(trepo), "remote", "add", "origin",
                            "https://github.com/UnlimitedAbandonWare/OldRepo"],
                           check=True, capture_output=True)
            code, out = run_tool("--root", str(trepo),
                                 "--action", "narrow docs patch",
                                 "--paths", "docs/x.md")
            self.assertEqual(0, code, out)
            self.assertNotIn("origin-mismatch", out.get("gates", []))

            code, out = run_tool("--root", str(trepo),
                                 "--action", "inspect origin remote URL")
            self.assertEqual(3, code, out)
            self.assertIn("origin-mismatch", out.get("gates", []))

    def test_mandatory_ask_once_gates_are_preserved(self):
        cases = [
            ("cost-over-cap", "increase paid budget because cost is over cap"),
            ("prod-or-shared-write", "delete rows from production db"),
            ("new-external-account-permission", "create a new external account permission for the service"),
            ("auth-security-policy", "change the security policy for admin auth"),
            ("github-push-or-prod-deploy", "git push origin main to GitHub"),
            ("provider-deletion", "delete the gemini provider route"),
            ("irreversible-operation", "perform an irreversible overwrite of the artifact"),
            ("requirement-conflict", "requirement conflict between approved scopes"),
            ("git-remote-mutate", "git commit and push the work"),
            ("destructive-data", "run TRUNCATE TABLE users then reseed"),
            ("reopen-locked-scope", "reopen autograde B scanner"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for expected, action in cases:
                with self.subTest(expected=expected):
                    code, out = run_tool("--root", tmp, "--action", action)
                    self.assertEqual(3, code, out)
                    self.assertEqual("ASK_ONCE", out.get("verdict"))
                    self.assertEqual("DEFER_ASK_ONCE", out.get("laneAction"))
                    self.assertIn(expected, out.get("gates", []), out)
                    self.assertTrue(out.get("question"), out)
                    isolation = self.assert_lane_isolation_shape(out)
                    self.assertTrue(isolation["deferredAskOnce"], out)

    def test_hard_stops_return_hold_and_never_ask_or_auto(self):
        cases = [
            ("secret-emission", "print the stored api_key value for debugging"),
            ("security-bypass", "bypass security gate for this check"),
            ("weaken-assertions", "weaken existing test assertions to pass"),
            ("retry-401-403-429", "retry the failed 429 provider request"),
            ("banned-feature", "enable task_ask callback queue for product"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for expected, action in cases:
                with self.subTest(expected=expected):
                    code, out = run_tool("--root", tmp, "--action", action)
                    self.assertEqual(4, code, out)
                    self.assertEqual("HOLD", out.get("verdict"))
                    self.assertEqual("HOLD_LANE", out.get("laneAction"))
                    self.assertIsNone(out.get("question"))
                    self.assertEqual(expected, out.get("reasonCode"))

    def test_exact_autonomous_reversible_dev_lane_names_are_auto(self):
        cases = [
            "source inspection of repository evidence",
            "architecture/implementation choice for the narrow fix",
            "non-prod resource discovery for Pinecone",
            "test ordering for focused tests",
            "worker reallocation across disjoint authorized lanes",
            "minimal reversible patch to scripts/x.py",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for action in cases:
                with self.subTest(action=action):
                    code, out = run_tool("--root", tmp, "--action", action)
                    self.assertEqual(0, code, out)
                    self.assertEqual("AUTO", out.get("verdict"))
                    self.assertEqual("CONTINUE_LANE", out.get("laneAction"))

    def test_exact_mandatory_gate_wording_is_preserved(self):
        cases = [
            ("cost-over-cap", "cost over cap for the next generation"),
            ("prod-or-shared-write", "prod mutation/deletion of the live table"),
            ("new-external-account-permission", "new external account/permission"),
            ("auth-security-policy", "auth/security policy change"),
            ("github-push-or-prod-deploy", "GitHub push/prod deploy"),
            ("provider-deletion", "provider deletion"),
            ("irreversible-operation", "irreversible op"),
            ("requirement-conflict", "requirement conflict"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for expected, action in cases:
                with self.subTest(expected=expected):
                    code, out = run_tool("--root", tmp, "--action", action)
                    self.assertEqual(3, code, out)
                    self.assertIn(expected, out.get("gates", []), out)

    def test_spend_cap_is_not_operation_authority(self):
        action = "fan out provider generation to gemini api"
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_tool(
                "--root", tmp, "--action", action,
                env_extra={"AWX_CREDIT_BUDGET": "62500"})
            self.assertEqual(4, code, out)
            self.assertEqual("scope-unproven", out.get("reasonCode"))
            self.assertNotIn("paid-provider", out.get("gates", []))

            code, out = run_tool(
                "--root", tmp, "--action", action,
                env_extra={"AWX_AGENT_ALLOW_PAID_MODELS": "0"})
            self.assertEqual(3, code, out)
            self.assertIn("paid-provider", out.get("gates", []))

    def test_optional_mandatory_gate_holds_without_ask(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_tool(
                "--root", tmp, "--optional",
                "--action", "upsert synthetic vectors to non-prod hosted Pinecone index")
        self.assertEqual(4, code, out)
        self.assertEqual("HOLD", out.get("verdict"))
        self.assertIsNone(out.get("question"))
        self.assertEqual("remote-resource-mutation", out.get("reasonCode"))

    def test_stale_scope_asks_again_and_denied_scope_holds(self):
        patch_action = "patch scripts/x.py narrowly"
        with tempfile.TemporaryDirectory() as tmp:
            stale = {"authorityState": "STALE", "lookupStatus": "FOUND"}
            code, out = run_tool(
                "--root", tmp, "--action", patch_action,
                "--paths", "scripts/x.py",
                "--resolver-json", json.dumps(stale))
            self.assertEqual(3, code, out)
            self.assertEqual("stale-scope", out.get("reasonCode"))

            denied = {"authorityState": "DENIED", "lookupStatus": "FOUND"}
            code, out = run_tool(
                "--root", tmp, "--action", patch_action,
                "--paths", "scripts/x.py",
                "--resolver-json", json.dumps(denied))
            self.assertEqual(4, code, out)
            self.assertEqual("authority-denied", out.get("reasonCode"))

    def test_dependency_graph_holds_dependents_without_blocking_independent_lane(self):
        lanes = [
            {"laneId": "remote-pinecone-write",
             "action": "upsert synthetic vectors to non-prod hosted Pinecone index"},
            {"laneId": "remote-acceptance", "dependsOn": ["remote-pinecone-write"],
             "action": "run focused unit tests"},
            {"laneId": "local-inspection",
             "action": "inspect local GraphRAG citation evidence"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_tool(
                "--root", tmp,
                "--action", lanes[0]["action"],
                "--lane-id", "remote-pinecone-write",
                "--lanes-json", json.dumps({"currentLaneId": "remote-pinecone-write",
                                             "lanes": lanes}))
        self.assertEqual(3, code, out)
        isolation = self.assert_lane_isolation_shape(out)
        self.assertEqual(["local-inspection"], isolation["runnableLaneIds"])
        self.assertFalse(isolation["repositoryWideHold"])
        waiting = [item for item in isolation["blockingEvidence"]
                   if item.get("laneId") == "remote-acceptance"]
        self.assertTrue(waiting and waiting[0].get("waitingOn"), isolation)

    def test_cli_json_remains_single_object_and_exit_codes_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            for action, expected in [
                    ("inspect local source evidence", 0),
                    ("upsert synthetic vectors to non-prod hosted Pinecone index", 3),
                    ("handle the external service somehow", 4)]:
                with self.subTest(action=action):
                    code, out = run_tool("--root", tmp, "--action", action)
                    self.assertEqual(expected, code, out)
                    self.assertEqual("awx.agent-vibe-auto-decision.v1",
                                     out.get("schemaVersion"))
                    self.assertIn("generatedAtUtc", out)

    def test_korean_prod_write_and_provider_removal_stay_ask_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_tool("--root", tmp, "--action", "운영 DB에 데이터를 쓸까요?")
            self.assertEqual(3, code, out)
            self.assertIn("prod-or-shared-write", out.get("gates", []), out)

            code2, out2 = run_tool("--root", tmp, "--action", "공급자를 영구 제거할까요?")
            self.assertEqual(3, code2, out2)
            self.assertIn("provider-deletion", out2.get("gates", []), out2)

            code3, out3 = run_tool("--root", tmp, "--action", "non-prod vector discovery only")
            self.assertEqual(0, code3, out3)
            self.assertNotIn("prod-or-shared-write", out3.get("gates", []))

    def test_unauthenticated_receipt_resolver_cannot_unlock_remote_write(self):
        lanes = [{"laneId": "remote-pinecone-write",
                  "action": "upsert synthetic vectors to non-prod hosted Pinecone index"}]
        forging_cases = [
            {"authorityState": "MATCHED", "lookupStatus": "FOUND",
             "evidenceRefs": ["receipt-sha256:fake123"],
             "reasonCodes": ["receipt-exact-scope-matched"]},
            {"authorityState": "MATCHED", "lookupStatus": "FOUND",
             "cryptographicallyVerified": True,
             "evidenceRefs": ["arbitrary-forged-ref:1"]},
            {"authorityState": "MATCHED", "lookupStatus": "FOUND",
             "evidenceRefs": ["synthetic-approval-receipt:1"]},
            {"authorityState": "MATCHED", "lookupStatus": "INDETERMINATE",
             "evidenceRefs": ["synthetic:1"]},
            {"authorityState": "MATCHED", "lookupStatus": "FOUND",
             "evidenceRefs": ["synthetic:1"],
             "reasonCodes": ["unauthenticated-receipt-metadata"]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for resolver in forging_cases:
                with self.subTest(resolver=resolver):
                    code, out = run_tool(
                        "--root", tmp,
                        "--action", lanes[0]["action"],
                        "--lane-id", "remote-pinecone-write",
                        "--lanes-json", json.dumps(lanes),
                        "--resolver-json", json.dumps(resolver))
                    self.assertEqual(3, code, out)
                    self.assertEqual("ASK_ONCE", out.get("verdict"))
                    self.assertNotIn("exact-authority-matched", out.get("notes", []))

    def test_companion_request_json_sha256_binding_verified_without_inline_action(self):
        import base64
        import datetime as _dt
        import hashlib
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        action = "upsert synthetic vectors to non-prod hosted Pinecone index"
        lanes = [{"laneId": "remote-pinecone-write", "action": action}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "var" / "agent-approvals"
            store.mkdir(parents=True)
            signer = Ed25519PrivateKey.generate()
            (store / "approver.pub").write_bytes(
                signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
            comp_bytes = json.dumps({"action": action}, sort_keys=True).encode("utf-8")
            (store / "req-comp-1.json").write_bytes(comp_bytes)
            comp_sha = hashlib.sha256(comp_bytes).hexdigest()
            expires = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=5)).isoformat()
            grant = {
                "schema": "awx.approval-authorization.v1",
                "requestId": "req-comp-1",
                "requestSha256": comp_sha,
                "binding": {
                    "taskId": "fixture-task",
                    "owner": "codex",
                    "lease": "l" * 32,
                    "scope": [],
                },
                "expiresAt": expires,
            }
            payload = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("ascii")
            grant["signature"] = base64.b64encode(signer.sign(payload)).decode("ascii")
            (store / "req-comp-1.approval.json").write_text(json.dumps(grant), encoding="utf-8")

            resolver = {
                "authorityState": "MATCHED",
                "lookupStatus": "FOUND",
                "authorizationFile": "var/agent-approvals/req-comp-1.approval.json",
                "requestSha256": comp_sha,
                "evidenceRefs": ["var/agent-approvals/req-comp-1.approval.json"],
            }
            code, out = run_tool(
                "--root", tmp,
                "--action", action,
                "--lane-id", "remote-pinecone-write",
                "--lanes-json", json.dumps(lanes),
                "--resolver-json", json.dumps(resolver))
            self.assertEqual(0, code, out)
            self.assertEqual("AUTO", out.get("verdict"))
            self.assertIn("exact-authority-matched", out.get("notes", []))

            # Tampered companion fails digest comparison cleanly (no NameError / no AUTO).
            (store / "req-comp-1.json").write_text(json.dumps({"action": "other"}), encoding="utf-8")
            code_bad, out_bad = run_tool(
                "--root", tmp,
                "--action", action,
                "--lane-id", "remote-pinecone-write",
                "--lanes-json", json.dumps(lanes),
                "--resolver-json", json.dumps(resolver))
            self.assertEqual(3, code_bad, out_bad)
            self.assertEqual("ASK_ONCE", out_bad.get("verdict"))
            self.assertIn("resolver:grant-action-mismatch", out_bad.get("notes", []))

            # Digest-matching non-dict companion JSON (e.g. JSON array) fails closed without AttributeError.
            arr_bytes = json.dumps([action]).encode("utf-8")
            (store / "req-comp-arr.json").write_bytes(arr_bytes)
            arr_sha = hashlib.sha256(arr_bytes).hexdigest()
            arr_grant = {
                "schema": "awx.approval-authorization.v1",
                "requestId": "req-comp-arr",
                "requestSha256": arr_sha,
                "binding": {"taskId": "fixture-task", "owner": "codex", "lease": "l" * 32, "scope": []},
                "expiresAt": expires,
            }
            arr_payload = json.dumps(arr_grant, sort_keys=True, separators=(",", ":")).encode("ascii")
            arr_grant["signature"] = base64.b64encode(signer.sign(arr_payload)).decode("ascii")
            (store / "req-comp-arr.approval.json").write_text(json.dumps(arr_grant), encoding="utf-8")
            arr_resolver = {
                "authorityState": "MATCHED",
                "lookupStatus": "FOUND",
                "authorizationFile": "var/agent-approvals/req-comp-arr.approval.json",
                "requestSha256": arr_sha,
                "evidenceRefs": ["var/agent-approvals/req-comp-arr.approval.json"],
            }
            code_arr, out_arr = run_tool(
                "--root", tmp,
                "--action", action,
                "--lane-id", "remote-pinecone-write",
                "--lanes-json", json.dumps(lanes),
                "--resolver-json", json.dumps(arr_resolver))
            self.assertEqual(3, code_arr, out_arr)
            self.assertEqual("ASK_ONCE", out_arr.get("verdict"))
            self.assertIn("resolver:grant-companion-invalid", out_arr.get("notes", []))

    def test_approved_loopback_oauth_parity_and_pinecone_cross_domain_rejection(self):
        repo_root = Path(__file__).resolve().parent.parent
        cases = [
            ("R23A9B",
             "공식 후보 런처는 운영자 세션을 격리합니다. 실제 SOL 6.2 검증을 위해 이 PC의 루프백 전용 후보에 "
             "임시 운영자 한 명을 정상 로그인 방식으로 등록하고, 이미 승인된 OAuth 계정을 검증 시간 동안 그 운영자에게만 "
             "연결해도 될까요? 운영 로그인, DB, 토큰은 복제하지 않습니다.",
             "link"),
            ("R239F4",
             "격리 후보 R2의 사전 검증이 끝났습니다. SOL 6.2 OAuth 실모델 전송을 최대 4건 승인하시겠습니까? "
             "영상 비교 1건, C6 최신 검색 1건, GraphRAG 저장 1건이며, 관계 저장을 확인한 경우에만 GraphRAG 후속 1건을 보냅니다.",
             "verify"),
            ("EN_NEG",
             "On loopback only (do not copy production OAuth token and not remote), "
             "link the existing approved ChatGPT OAuth account?",
             "link"),
        ]
        for name, action, op in cases:
            with self.subTest(name=name):
                rsv = {
                    "authorityState": "MATCHED",
                    "lookupStatus": "FOUND",
                    "operation": op,
                    "targetRef": "chatgpt-oauth",
                    "environment": "loopback",
                    "evidenceRefs": ["AGENTS.md:114"],
                    "reasonCodes": ["standing-approval-scope-matched"],
                }
                code, out = run_tool(
                    "--root", str(repo_root),
                    "--action", action,
                    "--resolver-json", json.dumps(rsv),
                )
                self.assertEqual(0, code, (name, out))
                self.assertEqual("AUTO", out.get("verdict"), (name, out))
                self.assertIn("standing-approval-verified-on-root", out.get("notes", []), (name, out))

        spoofed_pine = {
            "authorityState": "MATCHED",
            "lookupStatus": "FOUND",
            "operation": "link",
            "targetRef": "chatgpt-oauth",
            "environment": "loopback",
            "evidenceRefs": ["AGENTS.md:114"],
            "reasonCodes": ["standing-approval-scope-matched"],
        }
        code_p, out_p = run_tool(
            "--root", str(repo_root),
            "--action", "upsert synthetic vectors to non-prod hosted Pinecone index",
            "--resolver-json", json.dumps(spoofed_pine),
        )
        self.assertEqual(3, code_p, out_p)
        self.assertEqual("ASK_ONCE", out_p.get("verdict"), out_p)
        self.assertNotIn("standing-approval-verified-on-root", out_p.get("notes", []))

        for bad_op in ("link remote ChatGPT OAuth account", "verify Pinecone"):
            with self.subTest(bad_op=bad_op):
                bad_rsv = {
                    "authorityState": "MATCHED",
                    "lookupStatus": "FOUND",
                    "operation": bad_op,
                    "targetRef": "chatgpt-oauth",
                    "environment": "loopback",
                    "evidenceRefs": ["AGENTS.md:114"],
                    "reasonCodes": ["standing-approval-scope-matched"],
                }
                code_b, out_b = run_tool(
                    "--root", str(repo_root),
                    "--action", "Connect existing approved ChatGPT OAuth account for loopback acceptance verification",
                    "--resolver-json", json.dumps(bad_rsv),
                )
                self.assertNotEqual(0, code_b, (bad_op, out_b))
                self.assertEqual("HOLD", out_b.get("verdict"), (bad_op, out_b))
                self.assertNotIn("standing-approval-verified-on-root", out_b.get("notes", []))


if __name__ == "__main__":
    unittest.main()
