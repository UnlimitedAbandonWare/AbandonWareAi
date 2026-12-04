"""Exercise shared-vision contracts with temporary stores and synthetic runtime evidence."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import agy_codex_sol as sol
import central_exec_coordinator as central
import coop_verify as coop
import rag_server_coord as rag
import shared_vision_arbiter as arbiter
import shared_vision_hub as hub
import shared_vision_triggers as triggers
from scripts import central_exec_coordinator as intent_central
from scripts.orch.intent import intent


HEAD = "a" * 40
PATH = "main/java/example/Fixture.java"
STAMP = "2025-01-01T00:00:00+00:00"
SECRET = "fixture-secret-value-123456"


class SharedVisionOrchestrationTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.store = central.Store(self.root / "var/central-coord")
        self.vision = hub.Store(self.root / "var/shared-vision")
        self.domains = arbiter.normalize_domain_config({
            "producer": {"pathGlobs": ["scripts/fixture_source.py"], "impactsEdges": ["consumer"]},
            "consumer": {"pathGlobs": ["scripts/fixture_client.py"]},
        })
        self.write_json("configs/shared_vision_domains.json", self.domains)

    def write_bytes(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def write_json(self, relative, row):
        return self.write_bytes(relative, json.dumps(row).encode("utf-8"))

    def cli(self, main, *args, expected=0):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(list(args))
        self.assertEqual(code, expected, stdout.getvalue())
        return json.loads(stdout.getvalue())

    def hub_cli(self, command, *args):
        return self.cli(hub.main, command, "--root", str(self.root),
                        "--store", str(self.vision.dir), "--json", *args)

    def rag_cli(self, command, *args, expected=0):
        return self.cli(rag.main, command, "--root", str(self.root),
                        "--store", str(self.store.dir), "--json", *args, expected=expected)

    def claim(self, *args):
        parsed = central.build_parser().parse_args(
            ["claim-edit", "--store", str(self.store.dir), *args]
        )
        with patch.object(central, "SCRIPT_DIR", self.root / "scripts"):
            return central.cmd_claim_edit(self.store, parsed)

    def decide(self, snapshot, proposal):
        return arbiter.decide_action(snapshot, proposal, domain_config=self.domains, head=HEAD)

    def test_same_file_symbols_distinguish_collision_from_parallel_edits(self):
        owner = {"agent": "devin", "taskId": "writer", "paths": [PATH], "symbols": ["load"]}
        proposal = {"agent": "sol", "taskId": "reader", "paths": [PATH], "symbols": ["load"]}
        collision = self.decide({"agents": [owner]}, proposal)
        self.assertEqual(collision["verdict"], "CONDITIONAL_WAIT")
        self.assertFalse(collision["ok"])
        self.assertEqual(collision["conflicts"][0]["conflictTypes"], ["same-symbol"])
        self.assertEqual(collision["conflicts"][0]["sameSymbols"], [PATH.lower() + "::load"])

        proposal["symbols"] = ["save"]
        for store, expected in (("agents", "PARALLEL_OK"), ("claims", "COORDINATE_NOTIFY")):
            with self.subTest(store=store):
                parallel = self.decide({store: [owner]}, proposal)
                self.assertEqual(parallel["verdict"], expected)
                self.assertTrue(parallel["ok"])
                self.assertEqual(parallel["conflicts"], [])
                self.assertEqual(parallel["notifications"][0]["disjointSymbolFiles"], [PATH.lower()])

    def test_cross_file_logical_conflicts_and_sol_precheck(self):
        producer = "scripts/fixture_source.py"
        consumer = "scripts/fixture_client.py"
        owner = {"agent": "devin", "taskId": "producer-job", "paths": [producer]}
        proposal = {"agent": "sol", "taskId": "consumer-job", "paths": [consumer]}
        vision_dir = central._vision_store_path(self.store)
        self.write_json(vision_dir.relative_to(self.root) / "state.json", {"agents": [owner]})

        with (
            patch.object(sol, "REPO_ROOT", self.root),
            patch.object(arbiter, "DEFAULT_DOMAIN_CONFIG", self.root / "configs/shared_vision_domains.json"),
            patch.object(arbiter, "read_git_head", return_value=HEAD),
        ):
            domain_only = central.shared_vision_decisions([proposal], self.store.dir)[0]
            self.assertEqual(domain_only["verdict"], "REASSIGN_OR_COLLABORATE")
            hit, = domain_only["conflicts"]
            self.assertEqual(hit["domainRelation"], "direct-impact")
            self.assertEqual(hit["exactPaths"], [])
            self.assertEqual(hit["prefixOverlaps"], [])
            self.assertEqual(sol._vision_precheck(proposal), (
                None, "verdict=REASSIGN_OR_COLLABORATE; peers=devin(producer)",
            ))

            self.write_bytes(producer, b"def fetch():\n    return 1\n")
            self.write_bytes(consumer, b"from fixture_source import fetch\n")
            extracted = arbiter.extract_symbols_and_imports(self.root, [consumer])
            self.assertEqual(extracted["errors"], {})
            imports = extracted["imports"][consumer]
            self.assertEqual(imports, ["fixture_source"])
            importing = dict(proposal, imports=imports)
            hit, = self.decide({"agents": [owner]}, importing)["conflicts"]
            self.assertIn("left-imports:fixture_source", hit["importCollision"])
            self.assertEqual(hit["exactPaths"], [])
            self.assertEqual(sol._vision_precheck(importing), ("REASSIGN_OR_COLLABORATE", ""))

            self.write_json(vision_dir.relative_to(self.root) / "state.json", {"agents": [
                dict(owner, paths=["configs/fixture-a.yml"], configKeys=["fixture.timeout"]),
            ]})
            configured = dict(proposal, paths=["configs/fixture-b.yml"], configKeys=["fixture.timeout"])
            hit, = central.shared_vision_decisions([configured], self.store.dir)[0]["conflicts"]
            self.assertEqual(hit["exactPaths"], [])
            self.assertEqual(hit["domainRelation"], "none")
            self.assertEqual(hit["sharedConfigKeys"], ["fixture.timeout"])
            self.assertEqual(sol._vision_precheck(configured), ("REASSIGN_OR_COLLABORATE", ""))

            same_file = dict(proposal, paths=["configs/fixture-a.yml"])
            self.assertEqual(sol._vision_precheck(same_file), ("CONDITIONAL_WAIT", ""))

    def test_pending_build_requests_share_one_ticket(self):
        coop_dir = self.root / "coop"
        build = ["--task", "compile-shared", "--stage", "build", "--scope", PATH,
                 "--command-json", json.dumps(["fixture-build"])]
        first = self.cli(coop.main, "--root", str(self.root), "--store", str(coop_dir),
                         "request", "--agent", "devin", *build)
        second = self.cli(coop.main, "--root", str(self.root), "--store", str(coop_dir),
                          "request", "--agent", "sol", *build)
        self.assertFalse(first["merged"])
        self.assertTrue(second["merged"])
        self.assertEqual(second["ticketId"], first["ticketId"])
        ticket, = coop.load_state(coop_dir)["tickets"].values()
        covered, = ticket["coveredRequests"]
        self.assertEqual(ticket["requester"], "devin")
        self.assertEqual(covered["requester"], "sol")
        self.assertEqual(covered["verifyCommand"], ["fixture-build"])
        self.assertEqual(ticket["requiredStages"], ["build"])

    def test_concurrent_restart_requests_coalesce_while_edit_is_protected(self):
        owner_pid = os.getpid() + 1
        with (
            patch.object(central, "pid_state", return_value=("alive", 10)),
            patch.object(central, "machine_host_hash", return_value="test-host"),
        ):
            result, code = self.claim("--worker", "devin", "--task-id", "editing",
                                      "--pid", str(owner_pid), "--path", PATH)
            self.assertEqual((code, result["status"]), (0, "claimed"))
            deferred = self.rag_cli("preflight-stop", expected=7)
            self.assertEqual(deferred["status"], "DEFER_ACTIVE_AGENT")
            self.assertFalse(deferred["userRequested"])
            override = self.rag_cli("preflight-stop", "--user-requested")
            self.assertEqual(override["status"], "CLEAR_USER_REQUESTED")
            self.assertTrue(override["userRequested"])
            self.assertEqual(deferred["conflictCount"], 1)
            self.assertEqual(override["coordination"], deferred["coordination"])
            conflict, = override["coordination"]["conflicts"]
            self.assertEqual((conflict["kind"], conflict["worker"], conflict["ownerState"]),
                             ("writer", "devin", "live"))

            at_request = Barrier(2, timeout=5)

            def fingerprint(root):
                self.assertEqual(root, self.root)
                at_request.wait()
                return {"sourceMatched": False, "liveSource": {
                    "packagedDigestsSha256": "b" * 64, "sourceSha256": "c" * 64,
                }}

            with (
                patch.object(rag, "verify_source_match", side_effect=fingerprint),
                patch.object(rag, "requester_identity", return_value={"agent": "fixture", "pid": 1}),
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                futures = [pool.submit(rag.enqueue_restart, self.root, self.store.dir, flag)
                           for flag in (False, True)]
                results = [future.result(timeout=10) for future in futures]

            self.assertEqual([code for _, code in results], [0, 0])
            self.assertCountEqual([row["status"] for row, _ in results], ["ENQUEUED", "COALESCED"])
            self.assertEqual({row["classification"] for row, _ in results},
                             {"CONCURRENT_MUTATION_COLLISION"})
            pending, = rag.load_queue(rag.queue_file(self.root))["requests"]
            self.assertEqual({row["request"]["id"] for row, _ in results}, {pending["id"]})
            self.assertEqual((pending["state"], pending["coalescedCount"]), ("pending", 2))
            self.assertTrue(pending["userRequested"])
            self.assertEqual(pending["requesters"], [{"agent": "fixture", "pid": 1}])
            self.assertEqual(self.rag_cli("coalesce-queue")["mergedCount"], 0)

    def test_only_proven_dead_or_reused_owners_are_reclaimed(self):
        owner_states = {
            "dead": ("exited", None), "reused": ("alive", 11),
            "alive": ("alive", 10), "unknown": ("unknown", None),
        }
        owners = [dict(id=state, worker=state, taskId=state, paths=[PATH], pid=pid,
                       pidStart=10, hostHash="remote-host" if state == "remote" else "test-host",
                       expiresAt=STAMP)
                  for pid, state in enumerate([*owner_states, "remote"], start=10)]
        observations = {row["pid"]: owner_states[row["worker"]] for row in owners
                        if row["worker"] in owner_states}
        state_path = self.write_json("var/shared-vision/state.json", {"claims": owners})
        central_path = self.write_json("var/central-coord/state.json", {"claims": owners})
        original_vision = state_path.read_bytes()
        original_central = central_path.read_bytes()

        with (
            patch.object(central, "machine_host_hash", return_value="test-host"),
            patch.object(central, "pid_state", side_effect=observations.__getitem__),
        ):
            checked_at = central.parse_iso("2025-01-02T00:00:00+00:00")
            proposal = {"agent": "sol", "taskId": "replacement", "paths": [PATH]}
            for row in owners:
                with self.subTest(owner=row["worker"]):
                    probe = central._owner_probe(row)
                    self.assertEqual(probe, {
                        "state": row["worker"], "bound": True, "live": row["worker"] == "alive",
                        "dead": row["worker"] in {"dead", "reused"}, "reused": row["worker"] == "reused",
                    })
                    self.assertEqual(central._owner_live(row, checked_at), not probe["dead"])
                    decision = self.decide({"claims": [row]}, proposal)
                    self.assertEqual(decision["verdict"], (
                        "RECLAIM_AND_PROCEED" if probe["dead"] else "CONDITIONAL_WAIT"
                    ))
                    self.assertEqual(decision["ok"], probe["dead"])

            central_doc = self.store.load()
            with patch.object(central, "windows_last_boot_time", return_value=None):
                reaped = central.reap_stale(central_doc, now=checked_at)
            self.assertEqual(reaped, {"claimsReaped": 2, "portAuthReaped": False})
            self.assertEqual({row["id"] for row in central_doc["claims"]}, {"alive", "unknown", "remote"})

            snapshot = arbiter.load_snapshot(self.vision.dir)
            dry = arbiter.reclaim_dead(snapshot)
            self.assertEqual(dry["verdict"], "RECLAIM_AND_PROCEED")
            self.assertEqual({row["ownerState"] for row in dry["candidates"]}, {"dead", "reused"})
            self.assertEqual({row["ownerState"] for row in dry["protected"]}, {"alive", "unknown", "remote"})
            self.assertEqual(dry["appliedCount"], 0)
            self.assertEqual(state_path.read_bytes(), original_vision)
            applied = arbiter.reclaim_dead(snapshot, apply=True, store_dir=self.vision.dir, state_path=state_path)
            self.assertEqual(applied["appliedCount"], 2)
            self.assertIsNone(applied["applyError"])
            after = arbiter.load_snapshot(self.vision.dir)
            self.assertEqual({row["id"] for row in after["reclaims"]}, {"dead", "reused"})
            self.assertEqual({row["id"] for row in arbiter.iter_state_entries(after)}, {"alive", "unknown", "remote"})
            self.assertEqual(central_path.read_bytes(), original_central)
            self.assertEqual(arbiter.reclaim_dead(after)["candidateCount"], 0)

    def test_checkpoint_survives_session_replacement_and_digest_budget(self):
        with (
            patch.object(hub, "pid_state", return_value=("alive", 31)),
            patch.object(hub, "machine_host_hash", return_value="fixture-host"),
            patch.object(hub, "git_snapshot", return_value={"head": HEAD, "dirtyCount": 0}),
        ):
            self.hub_cli("register", "--agent", "sol", "--task-id", "persist", "--pid", "101",
                         "--base-commit", HEAD, "--receipt", "verify-pass-1",
                         "--planned-change", "keep scope", "--path", PATH,
                         *(arg for i in range(4) for arg in ("--path", f"docs/{i}/" + "\uac00" * 90 + ".md")))
            written = self.hub_cli("checkpoint", "--agent", "sol", "--progress", "0.75",
                                   "--data", json.dumps({"session": "original", "apiKey": SECRET}),
                                   "--note", f"Bearer {SECRET}")["checkpoint"]
            self.hub_cli("update", "--agent", "sol", "--pid", "102", "--pid-start", "32")
            packet = self.hub_cli("resume-packet", "--task-id", "persist")
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = hub.main(["digest", "--root", str(self.root), "--store", str(self.vision.dir),
                                 "--json", "--for", "sol", "--max-bytes", "900"])

        self.assertEqual(packet["status"], "ok")
        self.assertEqual(packet["taskId"], "persist")
        self.assertEqual(packet["checkpoint"], written)
        self.assertEqual(packet["resumeHash"], written["resumeHash"])
        self.assertRegex(packet["resumeHash"], r"^[0-9a-f]{64}$")
        self.assertEqual(written["progress"], 0.75)
        self.assertEqual(written["data"], {"session": "original", "apiKey": "<redacted>"})
        self.assertEqual(written["note"], "Bearer <redacted>")
        previous = written["agentEntry"]
        current = packet["currentAgentEntry"]
        self.assertEqual((previous["ownership"]["pid"], current["ownership"]["pid"]), (101, 102))
        self.assertEqual(str(current["ownership"]["pidStart"]), "32")
        self.assertEqual(previous["ownership"]["hostHash"], current["ownership"]["hostHash"])
        self.assertEqual(current["editingFiles"], previous["editingFiles"])
        self.assertIn(PATH, current["editingFiles"])
        self.assertEqual(current["plannedChanges"], ["keep scope"])
        self.assertEqual(current["base"]["commit"], HEAD)
        self.assertEqual(previous["completion"]["verificationReceipt"], "verify-pass-1")
        self.assertEqual(current["completion"]["verificationReceipt"], "verify-pass-1")
        self.assertEqual(current["completion"]["checkpointReceipt"], written["checkpointId"])
        checkpoint_bytes = (self.vision.checkpoints_dir / "persist.json").read_bytes()
        self.assertNotIn(SECRET.encode("utf-8"), checkpoint_bytes)
        self.assertEqual(code, 0)
        payload = stdout.getvalue()
        self.assertLessEqual(len(payload.encode("utf-8")), 900)
        digest = json.loads(payload)
        self.assertEqual((digest["agent"], digest["taskId"], digest["head"]), ("sol", "persist", HEAD[:12]))
        self.assertIn(PATH, digest["files"])
        self.assertEqual(digest["session"]["state"], "alive")
        self.assertTrue(digest["session"]["bound"])
        self.assertEqual(digest["session"]["freshness"], "fresh")
        self.assertIsInstance(digest["session"]["ageSec"], int)

    def test_digest_and_snapshot_expose_unbound_session_freshness_within_budget(self):
        self.hub_cli("register", "--agent", "loose", "--task-id", "unbound-task", "--pid", "0")
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = hub.main(["digest", "--root", str(self.root), "--store", str(self.vision.dir),
                             "--json", "--for", "loose", "--max-bytes", "900"])
        self.assertEqual(code, 0)
        payload = stdout.getvalue()
        self.assertLessEqual(len(payload.encode("utf-8")), 900)
        digest = json.loads(payload)
        self.assertEqual(digest["session"]["state"], "unbound")
        self.assertFalse(digest["session"]["bound"])
        self.assertEqual(digest["session"]["freshness"], "fresh")
        self.assertIsInstance(digest["session"]["ageSec"], int)

        with self.vision.mutex(read_only=True):
            doc = self.vision.load()
        snapshot = hub.build_snapshot(self.root, self.vision, state=doc)
        self.assertEqual(snapshot["agents"]["loose"]["session"]["state"], "unbound")
        self.assertEqual(snapshot["metrics"]["sessionStates"]["unbound"], 1)
        self.assertEqual(snapshot["metrics"]["sessionStates"]["fresh"], 1)

    def test_pre_integration_blocks_stale_commit_and_preimage_independently(self):
        relative = PATH.lower()
        source = self.write_bytes(relative, b"original")
        sha = hashlib.sha256(b"original").hexdigest()
        snapshot = {"tasks": [{"agent": "devin", "taskId": "integrate", "baseCommit": HEAD,
                               "paths": [relative], "preimages": {relative: sha}}]}
        def check(head):
            return arbiter.pre_integration_check(snapshot, "integrate", root=self.root, head=head)

        valid = check(HEAD)
        self.assertEqual(valid["verdict"], "PARALLEL_OK")
        self.assertTrue(valid["integrationReady"])
        self.assertEqual(valid["reasons"], [])
        self.assertEqual(valid["preimagesChecked"], 1)
        stale = check("b" * 40)
        self.assertEqual(stale["verdict"], "BLOCK_STALE_BASE")
        self.assertFalse(stale["integrationReady"])
        self.assertEqual(stale["reasons"], ["base-commit-stale"])
        self.assertEqual(stale["preimageDrift"], [])

        source.write_bytes(b"changed")
        drifted = check(HEAD)
        self.assertEqual(drifted["verdict"], "BLOCK_STALE_BASE")
        self.assertFalse(drifted["integrationReady"])
        self.assertEqual(drifted["reasons"], ["preimage-sha256-drift"])
        self.assertEqual(drifted["preimageDrift"], [{
            "path": relative, "beforeSha256": sha, "beforeExisted": True, "afterExists": True,
            "afterSha256": hashlib.sha256(b"changed").hexdigest(),
        }])

    def test_duplicate_goal_blocks_even_with_disjoint_files(self):
        owner = {"agent": "devin", "taskId": "original", "paths": ["scripts/alpha.py"],
                 "goal": "Normalize synthetic profile receipts", "domains": ["fixture"]}
        proposal = dict(owner, agent="sol", taskId="duplicate", paths=["scripts/beta.py"])
        decision = self.decide({"agents": [owner]}, proposal)
        self.assertEqual(decision["verdict"], "BLOCK_DUPLICATE")
        self.assertFalse(decision["ok"])
        hit, = decision["conflicts"]
        self.assertEqual(hit["conflictTypes"], ["duplicate-goal"])
        self.assertEqual(hit["exactPaths"], [])
        self.assertEqual(hit["goalSimilarity"], 1.0)

    def test_rag_source_match_rejects_packaged_drift_even_when_http_is_healthy(self):
        artifact = "d" * 64
        packaged = "e" * 64
        self.write_json("run/g2-runtime/current.json", {"release": f"boot-{artifact[:12]}"})
        self.write_json("var/chat-vibe-refresh/cycles/build/build.json", {
            "sha256": artifact, "packagedDigestsSha256": packaged,
            "sourceProvenance": {"archiveBuildId": "fixture-build", "archiveCommit": HEAD},
        })
        responses = {
            ("GET", "/actuator/health"): (200, {"status": "UP"}),
            ("GET", "/actuator/info"): (200, {"awx": {"buildId": "fixture-build"},
                                             "git": {"commit": {"id": HEAD[:12]}}}),
            ("GET", "/chat"): (200, {}),
            ("POST", "/api/chat/sync"): (400, {"error": "empty message"}),
        }

        def http(method, url, body=None):
            path = "/" + url.split("/", 3)[3]
            if method == "POST":
                self.assertEqual(json.loads(body), {"message": ""})
            status, doc = responses[(method, path)]
            return {"status": status, "contentType": "application/json", "body": json.dumps(doc)}

        fingerprints = Mock(side_effect=[("f" * 64, "0" * 64), ("f" * 64, packaged)])
        with (
            patch.object(rag, "http_request", side_effect=http) as observed,
            patch.object(rag, "load_source_fingerprints", return_value=fingerprints),
        ):
            drifted = self.rag_cli("verify-source-match")
            matched = self.rag_cli("verify-source-match")

        self.assertEqual(fingerprints.call_args_list, [call(self.root), call(self.root)])
        self.assertEqual(observed.call_args_list, [
            call("GET", "http://127.0.0.1:18181/actuator/health"),
            call("GET", "http://127.0.0.1:18181/actuator/info"),
            call("GET", "http://127.0.0.1:18180/chat"),
            call("POST", "http://127.0.0.1:18180/api/chat/sync", '{"message":""}'),
        ] * 2)
        self.assertEqual(drifted["classification"], "STALE_BUILD_DRIFT")
        self.assertEqual(matched["classification"], "HEALTHY_SOURCE_MATCHED")
        for proof, expected in ((drifted, False), (matched, True)):
            with self.subTest(source_matched=expected):
                verification = proof["verification"]
                self.assertTrue(verification["runtimeOk"])
                self.assertEqual(verification["runtimeReasons"], [])
                self.assertIs(verification["sourceMatched"], expected)
                self.assertEqual(verification["comparisons"], {
                    "packagedDigestMatchesLiveSource": expected,
                    "currentReleaseMatchesLatestArtifact": True,
                    "actuatorBuildMatchesLatestBuild": True,
                    "actuatorGitMatchesLatestBuild": True,
                })
        self.assertEqual(drifted["verification"]["driftReasons"], ["packaged-digest-differs-from-live-source"])
        self.assertEqual(matched["verification"]["driftReasons"], [])

    def test_rag_status_drops_readiness_for_dead_runtime_pid(self):
        self.write_json("run/g2-runtime/main.json", {"pid": 101, "ready": True, "port": 18180})
        self.write_json("run/g2-runtime/dev.json", {"pid": 102, "ready": True, "port": 18190})
        manager = SimpleNamespace(process=Mock(side_effect={101: None, 102: {"pid": 102}}.__getitem__),
                                  same=Mock(side_effect=lambda process, row: process == {"pid": row["pid"]}))
        with patch.object(rag, "load_manager", return_value=manager):
            status = self.rag_cli("status")
        roles = status["runtime"]["roles"]
        self.assertTrue(status["readOnly"])
        self.assertTrue(status["runtime"]["managerAvailable"])
        self.assertEqual(manager.process.call_args_list, [call(101), call(102)])
        self.assertTrue(roles["main"]["storedReady"])
        self.assertFalse(roles["main"]["alive"])
        self.assertFalse(roles["main"]["ready"])
        self.assertTrue(roles["dev"]["alive"])
        self.assertTrue(roles["dev"]["ready"])

    def test_all_trigger_events_are_redacted_persisted_and_deduplicated(self):
        receipt = b"fixture verification receipt"
        self.write_bytes("var/shared-vision/pass.txt", receipt)
        self.write_bytes("var/shared-vision/.env-fixture", SECRET.encode("utf-8"))
        base = {"agent": "sol", "updatedAtUtc": STAMP, "taskId": f"token={SECRET}",
                "goal": SECRET, "verifyCommand": [SECRET]}
        tickets = [
            dict(base, id="overlap", state="DEFERRED", deferReason="writers-active",
                 scope=[PATH], waitingOn=["active"]),
            dict(base, id="busy", state="DEFERRED", deferReason="verifier-busy"),
            dict(base, id="merge", state="DEFERRED", coveredRequests=[{"requester": "sol"}]),
            dict(base, id="released", state="QUIESCING", scope=["scripts/released.py"]),
            dict(base, id="invalid", state="INVALIDATED", receiptPath=".env-fixture"),
            dict(base, id="fail", state="FAILED"),
            dict(base, id="pass", state="VERIFIED_PASS", receiptPath="pass.txt"),
        ]
        writers = [
            {"id": "active", "agent": "devin", "state": "EDITING", "paths": [PATH]},
            {"id": "released", "agent": "devin", "state": "RELEASED", "paths": ["scripts/released.py"]},
            {"id": "orphan", "agent": "sol", "state": "BLOCKED_UNKNOWN_OWNER", "updatedAtUtc": STAMP},
        ]
        self.write_json("var/shared-vision/state.json", {"coop": {"tickets": tickets, "writers": writers}})
        evaluated = self.cli(triggers.main, "evaluate", "--store", str(self.vision.dir))
        expected = {
            ("T1", "overlap", "DEFERRED", "foreign_writer_editing"),
            ("T2", "busy", "DEFERRED", "verifier_busy"),
            ("T3", "merge", "MERGED", "duplicate_request"),
            ("T4", "released", "APPLIED_PENDING_VERIFICATION", "pending_ticket"),
            ("T5", "orphan", "BLOCKED_UNKNOWN_OWNER", "orphan_writer"),
            ("T6", "invalid", "INVALIDATED", "input_changed"),
            ("T7", "fail", "FAILED", "stage_failed"),
            ("T7", "pass", "INTEGRATION_READY", "integration_ready"),
        }
        self.assertEqual(evaluated["emittedCount"], len(expected))
        self.assertEqual(evaluated["invalidSkipped"], 0)
        events = evaluated["events"]
        self.assertEqual({(e["triggerId"], e["ticketId"], e["outcome"], e["reasonCode"]) for e in events}, expected)
        self.assertTrue(all(triggers.validate_event(event) for event in events))
        self.assertTrue(all(event["occurredAtUtc"] == STAMP for event in events))
        self.assertEqual({e["ticketId"]: e["receiptSha256"] for e in events if e["receiptSha256"]},
                         {"pass": hashlib.sha256(receipt).hexdigest()})
        self.assertEqual({e["goalId"] for e in events if e["triggerId"] != "T5"},
                         {"goal-" + hashlib.sha256(base["taskId"].encode()).hexdigest()[:20]})
        for path in (self.vision.events_path, self.vision.inbox_dir / "sol.jsonl"):
            contents = path.read_text(encoding="utf-8")
            self.assertNotIn(SECRET, contents)
            self.assertNotIn(PATH, contents)
            self.assertNotIn("verifyCommand", contents)
        replay = triggers.evaluate(self.vision.dir)
        self.assertEqual((replay["emittedCount"], replay["duplicatesSkipped"]), (0, len(expected)))
        self.assertEqual(triggers.drain_inbox(self.vision.dir, "sol")["events"], events)
        self.assertEqual(triggers.drain_inbox(self.vision.dir, "sol")["count"], 0)
        self.assertEqual(triggers.history(self.vision.dir)["events"], events)

    def test_intent_launch_gate_reads_central_claim_without_mutating_either_store(self):
        result, code = self.claim("--worker", "devin", "--task-id", "claim-task", "--path", PATH)
        self.assertEqual((code, result["status"]), (0, "claimed"))
        before = self.store.state_path.read_bytes()

        def declare(session, path, expected):
            args = intent.parser().parse_args([
                "--root", str(self.root), "declare", "--agent", "sol",
                "--session-id", session, "--goal", "fixture plan", "--write", path,
                "--launch-gate", "--dry-run",
            ])
            result, code = intent.execute(args)
            self.assertEqual(code, expected, result)
            return result

        with patch.object(intent_central, "utc_now", return_value=central.parse_iso(STAMP)):
            blocked = declare("new-task", PATH.lower(), 3)
            disjoint = declare("new-task", "scripts/disjoint.py", 0)
            own = declare("claim-task", PATH.lower(), 0)
        self.assertEqual(blocked["verdict"], "QUEUED_BEHIND claim-task")
        self.assertEqual(blocked["findings"], [{
            "kind": "CONFLICT", "peer": "claim-task", "priority": "claim-task",
            "later": "new-task", "mine_later": True, "files": [PATH.lower()], "source": "central-coord",
        }])
        for allowed in (disjoint, own):
            self.assertEqual(allowed["verdict"], "GO")
            self.assertEqual(allowed["findings"], [])
        self.assertEqual(self.store.state_path.read_bytes(), before)
        self.assertFalse((self.root / "data/agent-intents").exists())

    def test_wave_c_regressions_probe_redaction_glob_stale_base_and_pinned(self):
        # 1. hub.owner_probe classifies missing hostHash and malformed pidStart as unknown
        self.assertEqual(hub.owner_probe({"pid": os.getpid()})["state"], "unknown")
        self.assertEqual(
            hub.owner_probe({"pid": os.getpid(), "hostHash": hub.machine_host_hash(), "pidStart": "bad-ticks"})["state"],
            "unknown",
        )

        # 2. hub.redacted_string & arbiter.SECRET_RE catch AIza / glpat- patterns
        google_pat = "ev_" + "AI" + "zaDemoToken1234567890"
        gitlab_pat = "gl" + "pat-DemoSecretToken123"
        self.assertNotIn("DemoToken1234567890", hub.redacted_string(google_pat))
        self.assertNotIn("DemoSecretToken123", hub.redacted_string(gitlab_pat))
        self.assertRegex(google_pat, arbiter.SECRET_RE)
        self.assertRegex(gitlab_pat, arbiter.SECRET_RE)

        # 3. hub.infer_domains matches **/Chat*Test*.java like arbiter.glob_match
        dmap = {"tests": {"pathGlobs": ["**/Chat*Test*.java"]}}
        sample_java = "src/test/java/ChatFixtureTest.java"
        self.assertEqual(hub.infer_domains([sample_java], dmap), ["tests"])
        self.assertTrue(arbiter.glob_match(sample_java, "**/Chat*Test*.java"))

        # 4. arbiter.decide_action blocks mismatched baseCommit with BLOCK_STALE_BASE
        stale = arbiter.decide_action(
            {"head": HEAD, "agents": {}, "claims": []},
            {"agent": "sol-stale", "taskId": "stale-1", "paths": [PATH], "baseCommit": "b" * 40},
            config=self.domains,
            head=HEAD,
        )
        self.assertEqual(stale["verdict"], "BLOCK_STALE_BASE")
        self.assertFalse(stale["ok"])

        # 5. rag_server_coord.collect_diagnosis surfaces failed pinnedRelease
        self.write_json(
            "var/chat-vibe-refresh/automatic/state.json",
            {"pinnedRelease": {"status": "failed", "reason": "audited-candidate-evidence-invalid", "release": "boot-old"}},
        )
        with patch.object(rag, "runtime_status", return_value={"roles": {}}), \
             patch.object(rag, "verify_source_match", return_value={"runtimeOk": True, "sourceMatched": True}), \
             patch.object(rag, "coordination_status", return_value={"available": True, "conflicts": [], "conflictCount": 0}), \
             patch.object(rag, "queue_summary", return_value={"queued": 0}):
            diag = rag.collect_diagnosis(self.root, self.store.dir)
        self.assertTrue(diag["pinnedRelease"]["failed"])
        self.assertEqual(diag["pinnedRelease"]["reason"], "audited-candidate-evidence-invalid")


if __name__ == "__main__":
    unittest.main()


