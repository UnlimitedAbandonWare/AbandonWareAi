#!/usr/bin/env python3
"""Comprehensive unit, integration, and fault-drill test suite for Codex+Antigravity Synergy Amplification."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
for p in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agy_desktop_session_patterns as agy_pat  # noqa: E402
import agy_fleet_hook  # noqa: E402
import awx_auto_trigger_engine as ate  # noqa: E402
import ecosystem_synergy_quantifier as esq  # noqa: E402
import pc_power_boot_doctor as boot_doc  # noqa: E402
import task_completion_gate as tcg  # noqa: E402


def _load_tool_recovery():
    spec = importlib.util.spec_from_file_location(
        "codex_tool_recovery_hook", REPO_ROOT / ".codex" / "hooks" / "tool_recovery.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class AutoTriggerEngineTests(unittest.TestCase):
    def test_all_nine_priority_scenarios_and_budget_caps(self):
        # 1 & 8: Source edit + focused verification test selection
        r1 = ate.evaluate_trigger(
            "Fix bug in main/java/com/example/lms/service/ChatService.java and verify",
            root=REPO_ROOT,
            client="codex",
        )
        self.assertTrue(r1["triggered"])
        self.assertIn("source_edit_and_verify", r1["scenarios"])
        self.assertTrue(any("ChatService" in c for c in r1["focusedVerification"]))
        self.assertEqual(r1["agentAllocation"]["owner"], "codex-subdealer")
        self.assertLessEqual(len(r1["hookHint"].encode("utf-8")), ate.MAX_HOOK_BYTES)

        # 2: Server fault recovery
        r2 = ate.evaluate_trigger("로컬 18180 서버가 내려갔어 복구해줘", root=REPO_ROOT, client="agy")
        self.assertIn("server_fault_recovery", r2["scenarios"])
        self.assertTrue(any("pc_power_boot_doctor.py" in c for c in r2["recommendedCommands"]))

        # 3: RAG / GraphRAG trace
        r3 = ate.evaluate_trigger("GraphRAG hybrid retrieval citation missing 오류 추적", root=REPO_ROOT, client="codex")
        self.assertIn("rag_graphrag_trace", r3["scenarios"])

        # 4: Port conflict
        r4 = ate.evaluate_trigger("BindException: Address already in use on port 18190", root=REPO_ROOT, client="codex")
        self.assertIn("port_conflict", r4["scenarios"])
        self.assertTrue(any("who-owns 18190" in c for c in r4["recommendedCommands"]))

        # 5: Provider 401/403/429 zero-retry fence & agent failure rebalance
        r5a = ate.evaluate_trigger("Devin worker returned HTTP 429 rate limited", root=REPO_ROOT, client="agy")
        self.assertEqual(r5a["scenario"], "provider_denial_fence")
        self.assertIn("STOP_NO_RETRY", r5a["hookHint"])

        r5b = ate.evaluate_trigger("Devin 워커 context_pollution 무한 루프 멈춤 재배정", root=REPO_ROOT, client="agy")
        self.assertIn("agent_failure_rebalance", r5b["scenarios"])

        # 7: Multi-wave campaign allocation
        r7 = ate.evaluate_trigger("데빈 20개와 아키텍처 근본 원인 분석으로 전체 생태계 개량", root=REPO_ROOT, client="agy")
        self.assertEqual(r7["agentAllocation"]["owner"], "agy-main-orchestrator")

        # 9: Session continuity
        r9 = ate.evaluate_trigger("장기 작업 세션 종료 후 이어서 해줘 체크포인트 인계", root=REPO_ROOT, client="agy")
        self.assertIn("session_continuity_handoff", r9["scenarios"])

    def test_verified_receipt_reuse_and_stale_invalidation(self):
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            f = troot / "scripts" / "sample_mod.py"
            f.parent.mkdir(parents=True)
            f.write_text("x = 1\n", encoding="utf-8")
            sha = hashlib.sha256(f.read_bytes()).hexdigest()
            coord_dir = troot / "var" / "central-coord"
            coord_dir.mkdir(parents=True)
            (coord_dir / "state.json").write_text(
                json.dumps({
                    "verifyQueue": [{
                        "id": "vq-test-1",
                        "state": "verified",
                        "cycleId": "cycle-1",
                        "paths": ["scripts/sample_mod.py"],
                        "postimages": {"scripts/sample_mod.py": sha},
                        "note": "Unit verified",
                    }]
                }),
                encoding="utf-8",
            )
            res_hit = ate.evaluate_trigger("Update scripts/sample_mod.py", root=troot, client="agy")
            self.assertIsNotNone(res_hit["verifiedReceiptReuse"])
            self.assertEqual(res_hit["verifiedReceiptReuse"]["ticketId"], "vq-test-1")

            # Mutate file -> postimage diverges -> must NOT reuse stale receipt!
            f.write_text("x = 2\n", encoding="utf-8")
            res_stale = ate.evaluate_trigger("Update scripts/sample_mod.py", root=troot, client="agy")
            self.assertIsNone(res_stale["verifiedReceiptReuse"])

            # SOL-5 counterexamples: reject hashless receipt (postimages={}) and reject partial path coverage
            f2 = troot / "scripts" / "other_mod.py"
            f2.write_text("y = 1\n", encoding="utf-8")
            sha_f1_new = hashlib.sha256(f.read_bytes()).hexdigest()
            (coord_dir / "state.json").write_text(
                json.dumps({
                    "verifyQueue": [
                        {"id": "vq-hashless", "state": "verified", "paths": ["scripts/other_mod.py"], "postimages": {}},
                        {"id": "vq-partial", "state": "verified", "paths": ["scripts/sample_mod.py"], "postimages": {"scripts/sample_mod.py": sha_f1_new}},
                    ]
                }),
                encoding="utf-8",
            )
            res_hashless = ate.evaluate_trigger("Update scripts/other_mod.py", root=troot, client="agy")
            self.assertIsNone(res_hashless["verifiedReceiptReuse"])
            res_partial = ate.evaluate_trigger("Update scripts/sample_mod.py and scripts/other_mod.py", root=troot, client="agy")
            self.assertIsNone(res_partial["verifiedReceiptReuse"])

    def test_child_worker_and_secret_guards(self):
        child = ate.evaluate_trigger(
            "patch scripts/foo.py",
            root=REPO_ROOT,
            env={"AWX_AGY_WORKER_ORIGIN": "devin"},
        )
        self.assertFalse(child["triggered"])
        self.assertIn("child_worker", child["reason"])

        fake_secret = "sk-" + "A" * 24
        sec = ate.evaluate_trigger(f"Use api_key={fake_secret} in scripts/foo.py", root=REPO_ROOT)
        self.assertEqual(sec["scenario"], "credential_guard")
        self.assertNotIn(fake_secret, sec["hookHint"])

        # SOL-5 counterexamples: JSON-quoted token & JSON-structured status:429 + build_error_miner gem
        json_tok = '{"token":"abcdefghijklmnop1234"}'
        sec_json = ate.evaluate_trigger(f"Payload {json_tok}", root=REPO_ROOT)
        self.assertEqual(sec_json["scenario"], "credential_guard")
        self.assertNotIn("abcdefghijklmnop1234", sec_json["hookHint"])

        json_429 = ate.evaluate_trigger('Provider failed with {"status":429}', root=REPO_ROOT)
        self.assertEqual(json_429["scenario"], "provider_denial_fence")
        self.assertEqual(json_429["httpCode"], "429")

        fenced_429 = ate.evaluate_trigger("Error log:\n```\nHTTP 429 Too Many Requests\n```", root=REPO_ROOT)
        self.assertEqual(fenced_429["scenario"], "provider_denial_fence")

        stdin_proc = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "awx_auto_trigger_engine.py"), "--stdin"],
            input='{"status":429}',
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(stdin_proc.returncode, 0)
        self.assertEqual(json.loads(stdin_proc.stdout)["scenario"], "provider_denial_fence")

        bld = ate.evaluate_trigger("Gradle compileJava FAILED cannot find symbol", root=REPO_ROOT)
        self.assertIn("build_error_triage", bld["scenarios"])
        self.assertTrue(any("build_error_miner.py" in c for c in bld["recommendedCommands"]))


class HookDedupeAndMarkReconcileTests(unittest.TestCase):
    def test_task_completion_gate_intake_dedupe_blocks_double_fire(self):
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            event = {
                "workspacePaths": [str(troot)],
                "conversationId": "11111111-2222-3333-4444-555555555555",
                "lastUserInput": "Implement feature X",
                "invocationNum": 0,
            }
            self.assertFalse(tcg._intake_prehook_duplicate(troot, event))
            self.assertTrue(tcg._intake_prehook_duplicate(troot, event))
            # Next user prompt in new turn must NOT be suppressed
            event2 = dict(event, lastUserInput="Implement feature Y")
            self.assertFalse(tcg._intake_prehook_duplicate(troot, event2))

            # SOL-5 counterexample: non-ASCII conversationId + concurrent 8-thread race -> exactly 1 winner
            non_ascii_ev = dict(event, conversationId="세션-한글-id", lastUserInput="Concurrent test")
            outcomes = []
            bar = threading.Barrier(8)

            def _worker():
                bar.wait()
                outcomes.append(tcg._intake_prehook_duplicate(troot, non_ascii_ev))

            threads = [threading.Thread(target=_worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(outcomes.count(False), 1)
            self.assertEqual(outcomes.count(True), 7)

            # SOL-5 counterexample: integer boundary straddle (t=2.999s vs t=3.001s with ttl=3.0s -> still suppressed!)
            boundary_ev = dict(event, lastUserInput="Boundary straddle test")
            self.assertFalse(tcg._intake_prehook_duplicate(troot, boundary_ev, ttl_sec=3.0, now_fn=lambda: 2.999))
            self.assertTrue(tcg._intake_prehook_duplicate(troot, boundary_ev, ttl_sec=3.0, now_fn=lambda: 3.001))
            self.assertFalse(tcg._intake_prehook_duplicate(troot, boundary_ev, ttl_sec=3.0, now_fn=lambda: 6.050))

            # SOL-5 counterexample: clock sampled strictly inside mutex (monotonic step counter never inverts under contention)
            clock_calls = []
            step_ev = dict(event, lastUserInput="Lock-ordered clock test")
            seq = iter([10.000, 10.002, 10.004, 10.006])

            def _ordered_clock():
                val = next(seq)
                clock_calls.append(val)
                return val

            r_a = tcg._intake_prehook_duplicate(troot, step_ev, ttl_sec=3.0, now_fn=_ordered_clock)
            r_b = tcg._intake_prehook_duplicate(troot, step_ev, ttl_sec=3.0, now_fn=_ordered_clock)
            self.assertFalse(r_a)
            self.assertTrue(r_b)
            self.assertEqual(clock_calls, [10.000, 10.002])

    def test_agy_uuid_turn_attaches_bounded_auto_trigger_while_synthetic_keeps_single_step(self):
        synth = {
            "workspacePaths": [str(REPO_ROOT)],
            "conversationId": "synthetic-compat",
            "lastUserInput": "Fix bug in main/java/com/example/lms/service/ChatService.java",
            "invocationNum": 0,
        }
        out_synth = agy_fleet_hook.managed_pre(REPO_ROOT, synth)
        self.assertEqual(len(out_synth["injectSteps"]), 1)

        real_uuid = dict(synth, conversationId="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
        out_uuid = agy_fleet_hook.managed_pre(REPO_ROOT, real_uuid)
        self.assertEqual(len(out_uuid["injectSteps"]), 2)
        sys_msg = out_uuid["injectSteps"][1]["systemMessage"]["systemMessage"]
        self.assertIn("AUTO_TRIGGER", sys_msg)
        self.assertLess(len(json.dumps(out_uuid["injectSteps"][1]).encode("utf-8")), 499)

    def test_reconcile_demo1_marks_registers_only_verified_workspace_transcripts(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            fake_repo = base / "demo-1-root"
            fake_repo.mkdir()
            marks = base / "marks"
            brain = base / "brain"
            u_match = "12345678-1234-4234-8234-123456789abc"
            u_other = "87654321-4321-4321-8321-cba987654321"
            for uid, content in (
                (u_match, f'{{"workspace":"{fake_repo.as_posix()}"}}\n'),
                (u_other, '{"workspace":"C:/OtherProject/foo"}\n'),
            ):
                log_dir = brain / uid / ".system_generated" / "logs"
                log_dir.mkdir(parents=True)
                (log_dir / "transcript.jsonl").write_text(content, encoding="utf-8")

            res = agy_pat.reconcile_demo1_marks(marks, brain, cutoff_ns=0, repo_root=fake_repo)
            self.assertEqual(res["scanned"], 2)
            self.assertEqual(res["newlyRegistered"], 1)
            self.assertTrue((marks / f"{u_match}.mark").is_file())
            self.assertEqual((marks / f"{u_match}.mark").stat().st_size, 0)
            self.assertFalse((marks / f"{u_other}.mark").exists())

    def test_codex_tool_recovery_port_and_rag_hints(self):
        tr = _load_tool_recovery()
        ev_port = {
            "tool_input": {"command": "java -jar app.jar"},
            "tool_response": {"exit_code": 1, "stderr": "java.net.BindException: Address already in use"},
        }
        self.assertIn("who-owns", tr.post_tool_use_hint(ev_port) or "")

        ev_rag = {
            "tool_input": {"command": "pytest"},
            "tool_response": {"exit_code": 1, "stderr": "RagEvidenceAttribution citation missing in turn"},
        }
        self.assertIn("rag-evidence-tracer", tr.post_tool_use_hint(ev_rag) or "")


class BootDoctorFaultDrillsAndQuantifierTests(unittest.TestCase):
    def test_boot_doctor_7states_and_port_11438_collision_detection(self):
        rep = boot_doc.run_doctor(root=REPO_ROOT, quick=True, live_os=False)
        self.assertEqual(len(rep["sevenStates"]), 7)
        dropins = rep["dropinManifestAudit"]
        self.assertTrue(dropins["accountProtectionCompliant"])
        self.assertIn("11438", dropins["portCollisions"])

    def test_ephemeral_socket_fault_and_recovery_drill(self):
        # Fault drill: down -> start ephemeral listener -> healthy TCP probe
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.close()

        # Confirm down
        with self.assertRaises(OSError):
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                pass

        # Recover listener
        srv2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv2.bind(("127.0.0.1", port))
        srv2.listen(1)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                recovered = True
            self.assertTrue(recovered)
        finally:
            srv2.close()

    def test_quantifier_100pt_and_agy_stop_receipt_bridge(self):
        rep = esq.generate_quantification_report(REPO_ROOT)
        self.assertEqual(rep["schema"], esq.SCHEMA)
        self.assertGreaterEqual(len(rep["toolScores100Pt"]), 10)
        for row in rep["toolScores100Pt"]:
            self.assertLessEqual(row["totalScore"], 100)
            self.assertIn(row["disposition"], esq.DISPOSITION_TIERS)

        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            res = esq.record_agy_stop_receipt(
                troot, b'{"conversationId":"cc1439c1-f735-4378-aea8-1c0fdbfd25de","invocationNum":4}'
            )
            self.assertTrue(res["ok"])
            lines = (troot / "var" / "selfimprove" / "agy-stop-receipts.jsonl").read_text("utf-8").splitlines()
            self.assertEqual(len(lines), 1)


if __name__ == "__main__":
    unittest.main()
