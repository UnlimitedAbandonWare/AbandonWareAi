#!/usr/bin/env python3
"""Comprehensive unit, integration, and fault-drill test suite for Codex+Antigravity Synergy Amplification."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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
        r5c = ate.evaluate_trigger("Devin failed, 여부 확인", root=REPO_ROOT, client="agy")
        self.assertIn("agent_failure_rebalance", r5c["scenarios"])
        r5d = ate.evaluate_trigger("Devin failed 여부 확인", root=REPO_ROOT, client="agy")
        self.assertIn("agent_failure_rebalance", r5d["scenarios"])

        # 7: Multi-wave campaign allocation + policy port-phrase non-false-positive + conditional gates
        r7 = ate.evaluate_trigger(
            "SOL 2개와 Devin 20개를 배치하고 외부 프로세스의 포트 점유도 구별하십시오",
            root=REPO_ROOT,
            client="agy",
        )
        self.assertEqual(r7["agentAllocation"]["owner"], "agy-main-orchestrator")
        self.assertNotIn("port_conflict", r7["scenarios"])
        self.assertEqual(r7["scenarios"][0], "multi_wave_campaign")
        self.assertIn("conditionalGates", r7)
        self.assertTrue(
            agy_fleet_hook.ULTRA_TEXT_HINT.search(
                "Antigravity Desktop — 재부팅 복구 지시서. SOL 2개와 Devin 20개를 적재적소에 배치하고 지휘하십시오."
            )
        )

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
    def test_boot_doctor_7states_and_port_11438_shared_declaration(self):
        rep = boot_doc.run_doctor(root=REPO_ROOT, quick=True, live_os=False)
        self.assertEqual(len(rep["sevenStates"]), 7)
        dropins = rep["dropinManifestAudit"]
        self.assertTrue(dropins["accountProtectionCompliant"])
        self.assertNotIn("11438", dropins["portCollisions"])
        self.assertIn("11438", dropins["sharedPortDeclarations"])
        self.assertIn("Ollama-11438", dropins["onDemandDropins"])

    def test_boot_doctor_unrecognized_port_claim_retains_collision(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dropins = root / "configs/post-boot.d"
            dropins.mkdir(parents=True)
            for filename, doc in (
                ("ollama.json", {"tier": "mixed", "endpoints": [
                    {"name": "Ollama-11438", "port": 11438, "tier": "tier3_on_demand"},
                ]}),
                ("rule-breaker.json", {"id": "rule-breaker", "ports": [18290, 11438]}),
            ):
                (dropins / filename).write_text(json.dumps(doc), encoding="utf-8")
            pair = boot_doc.audit_dropin_manifests(root)
            self.assertNotIn("11438", pair["portCollisions"])
            self.assertIn("11438", pair["sharedPortDeclarations"])
            (dropins / "extra.json").write_text('{"id":"extra","ports":[11438]}', encoding="utf-8")
            audit = boot_doc.audit_dropin_manifests(root)
            self.assertEqual(len(audit["portCollisions"]["11438"]), 3)
            self.assertNotIn("11438", audit["sharedPortDeclarations"])

    def test_quantifier_selects_newest_valid_snapshot_by_observation_time(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ev = root / "var/session-evidence"
            ev.mkdir(parents=True)
            old_name = "codex_friction_baseline_20261206.json"
            snapshot_name = "codex_friction_later.json"
            for name, timestamp, selected in (
                (old_name, "2026-12-06T12:00:00Z", 1),
                (snapshot_name, "2026-12-07T12:00:00+00:00", 7),
                ("codex_friction_invalid.json", "2026-12-08T12:00:00Z", False),
            ):
                payload = {"generatedAtUtc": timestamp, "toolOutcomes": {}}
                payload["window"] = {"selectedFiles": selected} if selected else selected
                (ev / name).write_text(json.dumps(payload), encoding="utf-8")
            os.utime(ev / old_name, (1900000000, 1900000000))
            os.utime(ev / snapshot_name, (1000000000, 1000000000))
            report = esq.generate_quantification_report(root)["observedBaselines"]["codexDesktop"]
            self.assertEqual(report["selectedFiles"], 7)
            self.assertEqual(report["readStatus"], "latest_ok:" + snapshot_name)
            self.assertEqual(report["historicalBaselineFile"], old_name)
            (ev / old_name).write_text("{broken", encoding="utf-8")
            self.assertEqual(esq.generate_quantification_report(root)["observedBaselines"]["codexDesktop"],
                             report)

    def test_quantifier_accepts_timestamp_free_legacy_snapshots_by_mtime(self):
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td)
            baseline = "agy_patterns_baseline_20261206.json"
            newer = "agy_patterns_after.json"
            for filename, epoch, selected in ((baseline, 1700000000, 2), (newer, 1700010000, 3)):
                path = ev / filename
                path.write_text(json.dumps({"selected": selected, "toolOutcomes": {}}), encoding="utf-8")
                os.utime(path, (epoch, epoch))
            doc, status = esq._read_latest_session_json(ev, baseline, "agy_patterns*.json")
            self.assertEqual((doc["selected"], status), (3, "latest_ok:" + newer))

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

    def test_concurrent_quantifier_outputs_publish_whole_snapshots(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            output = root / "report.json"
            output.write_text('{"run":"previous"}\n', encoding="utf-8")
            ready = threading.Barrier(3, timeout=5)
            release = threading.Event()
            candidates = []
            original_replace = os.replace

            def pause_publication():
                ready.wait()
                if not release.wait(timeout=5):
                    raise TimeoutError("test publication was not released")

            def observe_replace(source, target):
                if Path(source) not in candidates:
                    candidates.append(Path(source))
                    pause_publication()
                original_replace(source, target)

            def pause_truncated_write(path, content, *, encoding):
                # The previous direct writer opens the public file before writing any JSON.
                with path.open("w", encoding=encoding) as handle:
                    handle.write("{")
                    handle.flush()
                    pause_publication()
                    handle.seek(0)
                    handle.write(content)

            def invoke(name):
                return esq.main(["--root", str(root / name), "--out", str(output)])

            with patch.object(esq, "generate_quantification_report", side_effect=lambda path: {"run": path.name}), patch.object(
                esq.os, "replace", side_effect=observe_replace
            ), patch.object(Path, "write_text", new=pause_truncated_write), ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(invoke, name) for name in ("first", "second")]
                try:
                    ready.wait()
                    self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"run": "previous"})
                finally:
                    release.set()
                self.assertEqual([job.result(timeout=5) for job in jobs], [0, 0])

            self.assertIn(json.loads(output.read_text(encoding="utf-8"))["run"], ("first", "second"))
            self.assertEqual(len(set(candidates)), 2)
            self.assertTrue(all(path.parent == output.parent for path in candidates))
            self.assertEqual(list(root.iterdir()), [output])

    def test_quantifier_failed_replace_preserves_public_output_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / "report.json"
            previous = '{"run":"previous"}\n'
            output.write_text(previous, encoding="utf-8")
            with patch.object(esq, "generate_quantification_report", return_value={"run": "new"}), patch.object(
                esq.os, "replace", side_effect=PermissionError("synthetic replace failure")
            ):
                with self.assertRaises(PermissionError):
                    esq.main(["--out", str(output)])
            self.assertEqual(output.read_text(encoding="utf-8"), previous)
            self.assertEqual(list(output.parent.iterdir()), [output])

    def test_quantifier_retries_one_windows_sharing_collision(self):
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / "report.json"
            original_replace = os.replace
            sharing_collision = PermissionError("synthetic sharing collision")
            sharing_collision.winerror = 32

            def replace_after_collision(source, target):
                if publish.call_count == 1:
                    raise sharing_collision
                original_replace(source, target)

            with patch.object(esq, "generate_quantification_report", return_value={"run": "new"}), patch.object(
                esq.os, "replace", side_effect=replace_after_collision
            ) as publish:
                self.assertEqual(esq.main(["--out", str(output)]), 0)
            self.assertEqual(publish.call_count, 2)
            self.assertEqual(publish.call_args_list[0], publish.call_args_list[1])
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"run": "new"})
            self.assertEqual(list(output.parent.iterdir()), [output])

    def test_sol02_counterexamples_hook_port_model_quantifier_and_envline(self):
        import agy_continuous_engine as ace
        import codex_turn_start_cli as ctsc

        # 1) Explicit model validation: preserve gpt-6.2-sol / gpt-6.1-sol, reject typos & non-string false/0
        self.assertEqual(
            ace._normalize_task_entry(
                {"id": "t1", "goal": "g", "acceptance": ["ok"], "model": "gpt-6.2-sol"}, "w1", REPO_ROOT
            )["model"],
            "gpt-6.2-sol",
        )
        self.assertEqual(
            ace._normalize_task_entry(
                {"id": "t2", "goal": "g", "acceptance": ["ok"], "model": "gpt-6.1-sol"}, "w1", REPO_ROOT
            )["model"],
            "gpt-6.1-sol",
        )
        for bad_model in ("gpt-6.2-slo", False, 0):
            with self.assertRaises(ValueError) as ctx_err:
                ace._normalize_task_entry(
                    {"id": "bad", "goal": "g", "acceptance": ["ok"], "model": bad_model}, "w1", REPO_ROOT
                )
            self.assertRegex(str(ctx_err.exception), r"unsupported-explicit-model|invalid-model-type")

        # 2) ULTRA_TEXT_HINT positive & negative counterexamples
        for pos in (
            "Antigravity Desktop 지휘서",
            "SOL 6.2 Devin 20개 배정",
            "Carbon 중심으로 SOL-5 Devin-20 배정",
            "SOL-5 / Devin-20",
        ):
            self.assertIsNotNone(agy_fleet_hook.ULTRA_TEXT_HINT.search(pos), pos)
        for neg in (
            "Antigravity Desktop 지시서는 만들지 마십시오",
            '"Antigravity Desktop 지시서"를 번역하십시오',
            '"Antigravity Desktop 메인 오케스트레이터"를 번역하십시오',
            '"SOL-5 / Devin-20"을 설명하십시오',
            '"예시: SOL-5 / Devin-20" 문장을 검토하십시오',
            '"예시:\n' + ("설명 " * 100) + '\nSOL-5 / Devin-20" 문장을 검토하십시오',
            "~~~\nSOL-5 / Devin-20\n~~~\n코드블록입니다",
            "SOL-5 / Devin-20 계정 한도 확인",
            "CONSOLE 로그를 확인하고 Devin 20개 배정 문구를 설명만 하세요",
            "SOL 도움말에서 Devin 20개 계정을 읽었습니다",
        ):
            self.assertIsNone(agy_fleet_hook.ULTRA_TEXT_HINT.search(neg), neg)

        # 3) Port conflict clause isolation & benign status suppression
        for must_fire in (
            "EADDRINUSE",
            "포트 18180 충돌 없음. 다른 서비스에서 EADDRINUSE 발생",
            "포트 18180 충돌 없음, 포트 18190 충돌",
            "포트 18180 열려 있지 않고 포트 18190 충돌",
            "포트 18190 충돌 포트 18180 열려 있지 않음",
            "no EADDRINUSE observed on 18180 while EADDRINUSE occurred on 18190",
            "EADDRINUSE. 중복 실행하거나 재시작하지 마십시오",
        ):
            r_fire = ate.evaluate_trigger(must_fire, root=REPO_ROOT, client="codex")
            self.assertIn("port_conflict", r_fire.get("scenarios", []), must_fire)
        r_but = ate.evaluate_trigger("No logs but conflict confirmed.", root=REPO_ROOT, client="codex")
        if r_but.get("conditionalGates"):
            self.assertEqual(r_but["conditionalGates"]["selfAskMode"], "CONDITIONAL_TRIAD")
        for mixed_18190 in (
            "no EADDRINUSE observed on 18180 while EADDRINUSE occurred on 18190",
            "포트 18180 열려 있지 않고 포트 18190 충돌",
            "포트 18190 충돌 포트 18180 열려 있지 않음",
        ):
            r_mix = ate.evaluate_trigger(mixed_18190, root=REPO_ROOT, client="codex")
            self.assertTrue(any("who-owns 18190" in c for c in r_mix.get("recommendedCommands", [])), mixed_18190)
        r_comma = ate.evaluate_trigger("포트 18180 충돌 없음, 포트 18190 충돌", root=REPO_ROOT, client="codex")
        self.assertTrue(any("who-owns 18190" in c for c in r_comma.get("recommendedCommands", [])))
        for must_skip in (
            "18180 포트 충돌 없음, health HTTP 200",
            "포트 18180 충돌하지 않음",
            "port 18180 does not conflict",
            "포트 18180 정상 사용 중",
            "포트 18180 이미 열려 있고 health HTTP 200",
            "포트 18180 열려 있지 않음",
            "port 18180 conflict: none",
            "EADDRINUSE 없음",
            "no EADDRINUSE observed",
            "No clear evidence of a conflict. Print version.",
        ):
            r_skip = ate.evaluate_trigger(must_skip, root=REPO_ROOT, client="codex")
            self.assertNotIn("port_conflict", r_skip.get("scenarios", []), must_skip)
            self.assertIsNone(
                ate.HIGH_CONFLICT_RISK_RE.search(ate.NEGATED_RISK_PHRASE_RE.sub(" ", must_skip)),
                must_skip,
            )
            gates = r_skip.get("conditionalGates") or {}
            if gates:
                self.assertNotEqual(gates.get("selfAskMode"), "CONDITIONAL_TRIAD", must_skip)

        # 4) Quantifier strict UTF-8/UTF-16 decoding, bool/corrupt/overflow/bad-nested rejection
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td) / "var" / "session-evidence"
            ev.mkdir(parents=True, exist_ok=True)
            corrupt = ev / "codex_friction_baseline_20261206.json"
            corrupt.write_bytes(b'{"window":{"selectedFiles":1},"note":"\xff","toolOutcomes":{"successRate":0.5}}')
            decoy = ev / "codex_friction_other.json"
            decoy.write_text('{"unrelated": true, "toolOutcomes": {"successRate": 0.99}}', encoding="utf-8")
            doc, status = esq._read_latest_session_json(
                ev, "codex_friction_baseline_20261206.json", "codex_friction*.json"
            )
            self.assertEqual(doc, {})
            self.assertEqual(status, "preferred_corrupt_encoding")

            corrupt.write_text('{"window": true, "toolOutcomes": {}}', encoding="utf-8")
            si_dir = Path(td) / "var" / "selfimprove"
            si_dir.mkdir(parents=True, exist_ok=True)
            (si_dir / "measure_signals.json").write_text("[1]", encoding="utf-8")
            doc_bad, status_bad = esq._read_latest_session_json(
                ev, "codex_friction_baseline_20261206.json", "codex_friction*.json"
            )
            self.assertEqual(doc_bad, {})
            self.assertEqual(status_bad, "preferred_invalid_schema")
            rep_safe = esq.generate_quantification_report(Path(td))
            self.assertIsNone(rep_safe["observedBaselines"]["codexDesktop"]["selectedFiles"])
            self.assertEqual(rep_safe["observedBaselines"]["selfimproveCohortStatus"], "INSUFFICIENT_COVERAGE")

            self.assertIsNone(esq._valid_rate(10**400))
            bool_sr_scores = esq.score_tool_catalog({"toolOutcomes": {"successRate": False}}, {}, {})
            triage_row = next(r for r in bool_sr_scores if "codex_triage_cli.py" in r["name"])
            self.assertIn("NOT_OBSERVED", triage_row["evidence"])

        # 5) env_line shows heldServices even alongside downServices
        line_both = ctsc.env_line({"state": "degraded", "downServices": ["B"], "heldServices": ["A"]})
        self.assertIn("down=B", line_both)
        self.assertIn("held=A(no-retry)", line_both)

    def test_multiwave_hypothetical_clause_client_continuity_and_knowledge_fallback(self):
        # Hypothetical planning phrasing must not trigger false agent_failure_rebalance or codex compaction on AGY
        r_agy = ate.evaluate_trigger(
            "SOL 6.2 5개와 Devin 20개를 유동적으로 재배정하라. 도구 실패 이후 연결되지 않는 경우, 세션 종료 이후 인계를 조사하라.",
            root=REPO_ROOT,
            client="agy",
        )
        self.assertEqual(r_agy["primarySkill"], "demo1-agy-fleet-commander")
        self.assertNotIn("agent_failure_rebalance", r_agy["scenarios"])
        self.assertIn("agy_turn_cockpit", r_agy["recommendedCommands"][0])
        self.assertLessEqual(len(r_agy["hookHint"].encode("utf-8")), ate.MAX_HOOK_BYTES)

        r_codex = ate.evaluate_trigger(
            "SOL 6.2 5개와 Devin 20개를 유동적으로 재배정하라. 세션 종료 후 이어서 확인하라.",
            root=REPO_ROOT,
            client="codex",
        )
        self.assertEqual(r_codex["primarySkill"], "demo1-swe21-sol-orchestrator")
        self.assertNotIn("agent_failure_rebalance", r_codex["scenarios"])

        # Client-aware continuity routing without multi-wave
        r_cont_agy = ate.evaluate_trigger("장기 작업 세션 인계 및 컨텍스트 최적화 이어서 해줘", root=REPO_ROOT, client="agy")
        self.assertEqual(r_cont_agy["primarySkill"], "demo1-swe21-sol-orchestrator")
        r_cont_codex = ate.evaluate_trigger("컨텍스트 압축 이후 체크포인트 인계 절차", root=REPO_ROOT, client="codex")
        self.assertEqual(r_cont_codex["primarySkill"], "demo1-codex-context-compaction")

        # Knowledge catalog fallback surfaces current lessons & drifted reverify tags when rationale registry has no match
        r_know_cur = ate.evaluate_trigger(
            "scripts/check_vector_checkpoint_receipt.py 벡터 적재 영수증 durable checkpoint 점검",
            root=REPO_ROOT,
            client="agy",
        )
        self.assertIsNotNone(r_know_cur.get("knowledgeHit"))
        self.assertEqual(r_know_cur["knowledgeHit"]["source"], "dev-knowledge")
        self.assertIn("know=", r_know_cur["hookHint"])
        self.assertLessEqual(len(r_know_cur["hookHint"].encode("utf-8")), ate.MAX_HOOK_BYTES)

        r_know = ate.evaluate_trigger(
            "main/java/com/example/lms/service/rag/HybridRetriever.java 검색 성능 개선",
            root=REPO_ROOT,
            client="agy",
        )
        self.assertIsNotNone(r_know.get("knowledgeHit"))
        self.assertIn("know=", r_know["hookHint"])
        self.assertLessEqual(len(r_know["hookHint"].encode("utf-8")), ate.MAX_HOOK_BYTES)

        # V2.1 ULTRA_ROLES recognizes agy-06..agy-12
        self.assertIn("agy-06", agy_fleet_hook.ULTRA_ROLES)
        self.assertIn("agy-12", agy_fleet_hook.ULTRA_ROLES)

        # AGY 2.0 native tool names recognized without breaking unclassified accounting
        self.assertIn("enter_plan_mode", agy_pat.TOOL_NAMES)
        self.assertIn("exit_plan_mode", agy_pat.TOOL_NAMES)
        self.assertIn("webview_browser", agy_pat.TOOL_NAMES)


if __name__ == "__main__":
    unittest.main()
