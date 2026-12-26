#!/usr/bin/env python3
"""Isolated Section 6 E2E resume & vibe-coding orchestration contract tests.

No edits to AbandonWareAi product code (main/java, main/resources, src/test/java).
Tests:
  1. Resume selects Task A (search-evidence-missing) even when unrelated Task B is newer;
     valid PASS step on file A is reused without rerunning while failing step B runs.
  2. Single-file modification on the same commit invalidates ONLY dependent checks.
  3. Search-evidence pipeline trace distinguishes pre-UI evidence drop from UI-render-only drop;
     HTTP 200 alone never passes.
  4. Delayed duplicate request binds exactly one execution ID.
  5. Stop request ("그만.") followed by late worker return starts zero new dispatches/edits
     and distinguishes stop request from actual cancellation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import demo1_vibe_skill_router as vr  # noqa: E402
import dot_tool_pick as dtp  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _classify_evidence_drop(trace: dict) -> dict:
    """Trace search_results -> answer_evidence -> response_payload -> ui_render."""
    http_ok = trace.get("http_status") == 200
    search_n = len(trace.get("search_results") or [])
    evidence_n = len(trace.get("answer_evidence") or [])
    payload_n = len(trace.get("response_payload_citations") or [])
    ui_n = len(trace.get("ui_rendered_citations") or [])
    if search_n == 0:
        return {"ok": False, "stage": "search_results_empty", "httpOk": http_ok}
    if evidence_n == 0:
        return {"ok": False, "stage": "dropped_before_answer_evidence", "httpOk": http_ok}
    if payload_n == 0:
        return {"ok": False, "stage": "dropped_before_response_payload", "httpOk": http_ok}
    if ui_n == 0:
        return {"ok": False, "stage": "ui_render_only_drop", "httpOk": http_ok}
    return {"ok": http_ok and ui_n > 0, "stage": "ok", "httpOk": http_ok}


def _plan_selective_resume(task_record: dict, current_hashes: dict[str, str]) -> dict:
    """Reuse PASS steps whose bound file hashes match; rerun ONLY failed or drifted steps."""
    reusable, rerun = [], []
    for step in task_record["steps"]:
        bound = step.get("fileHashes") or {}
        unchanged = all(current_hashes.get(f) == h for f, h in bound.items())
        if step.get("status") == "PASS" and unchanged:
            reusable.append(step["id"])
        else:
            rerun.append(step["id"])
    return {"taskId": task_record["taskId"], "reuse": reusable, "rerun": rerun}


class VibeResumeFixture:
    """Minimal idempotent dispatch + stop-request coordinator for synthetic contract checks."""

    def __init__(self):
        self.dispatches: dict[str, dict] = {}
        self.stop_requested = False
        self.edits_applied: list[str] = []

    def submit_once(self, work_key: str, run_id: str) -> dict:
        if self.stop_requested:
            return {"accepted": False, "reason": "stop_requested_no_new_dispatch", "runId": None}
        existing = self.dispatches.get(work_key)
        if existing is not None:
            return {"accepted": False, "duplicate": True, "runId": existing["runId"]}
        self.dispatches[work_key] = {"runId": run_id, "state": "RUNNING", "cancelConfirmed": False}
        return {"accepted": True, "duplicate": False, "runId": run_id}

    def request_stop(self) -> dict:
        self.stop_requested = True
        return {
            "stopRequested": True,
            "actualCancellationConfirmed": all(r["cancelConfirmed"] for r in self.dispatches.values()),
            "inFlightCount": sum(1 for r in self.dispatches.values() if r["state"] == "RUNNING"),
        }

    def on_late_result(self, work_key: str, run_id: str, patch_id: str) -> dict:
        rec = self.dispatches.get(work_key)
        if rec and rec["runId"] == run_id:
            rec["state"] = "LATE_RETURNED"
        if self.stop_requested:
            return {"applied": False, "reason": "held_after_stop_request", "patchId": patch_id}
        self.edits_applied.append(patch_id)
        return {"applied": True, "patchId": patch_id}


class AgyVibeE2EResumeTest(unittest.TestCase):
    def test_01_resume_selects_matching_task_over_newer_unrelated_and_reuses_pass(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fa = root / "search_adapter.py"
            fb = root / "evidence_mapper.py"
            fa.write_text("ok = True\n", encoding="utf-8")
            fb.write_text("bug = True\n", encoding="utf-8")
            ha, hb = _sha256(fa), _sha256(fb)
            task_a = {
                "taskId": "search-evidence-resume-fixture",
                "topic": "검색 근거 누락",
                "updatedAt": "2026-12-24T10:00:00Z",
                "patchFile": "patches/fix_evidence_mapper.patch",
                "steps": [
                    {"id": "step-search-pass", "status": "PASS", "fileHashes": {"search_adapter.py": ha}},
                    {"id": "step-evidence-fail", "status": "FAIL", "fileHashes": {"evidence_mapper.py": hb}},
                ],
            }
            task_b = {
                "taskId": "unrelated-ui-theme-fixture",
                "topic": "다크모드 버튼 색상",
                "updatedAt": "2026-12-24T12:00:00Z",  # Newer, unrelated!
                "steps": [{"id": "step-theme", "status": "PENDING", "fileHashes": {}}],
            }
            # Match by topic relevance, NOT blindly newest timestamp
            query = "아까 하던 거 이어서 해 줘. 답은 나오는데 검색 근거가 또 안 보여."
            candidates = [task_b, task_a]
            chosen = max(candidates, key=lambda t: sum(1 for tok in t["topic"].split() if tok in query))
            self.assertEqual(chosen["taskId"], "search-evidence-resume-fixture")

            plan1 = _plan_selective_resume(chosen, {"search_adapter.py": ha, "evidence_mapper.py": hb})
            self.assertEqual(plan1["reuse"], ["step-search-pass"])
            self.assertEqual(plan1["rerun"], ["step-evidence-fail"])

            # Single-file edit on same commit invalidates ONLY dependent step
            fa.write_text("ok = True  # changed\n", encoding="utf-8")
            plan2 = _plan_selective_resume(chosen, {"search_adapter.py": _sha256(fa), "evidence_mapper.py": hb})
            self.assertEqual(plan2["reuse"], [])
            self.assertEqual(plan2["rerun"], ["step-search-pass", "step-evidence-fail"])

    def test_02_evidence_drop_distinguishes_pre_ui_vs_ui_render_and_rejects_http200_alone(self):
        pre_ui = _classify_evidence_drop({
            "http_status": 200,
            "search_results": [{"url": "https://example.org"}],
            "answer_evidence": [],
            "response_payload_citations": [],
            "ui_rendered_citations": [],
        })
        self.assertFalse(pre_ui["ok"])
        self.assertEqual(pre_ui["stage"], "dropped_before_answer_evidence")

        payload_drop = _classify_evidence_drop({
            "http_status": 200,
            "search_results": [{"url": "https://example.org"}],
            "answer_evidence": [{"id": "e1"}],
            "response_payload_citations": [],
            "ui_rendered_citations": [],
        })
        self.assertFalse(payload_drop["ok"])
        self.assertEqual(payload_drop["stage"], "dropped_before_response_payload")

        ui_only = _classify_evidence_drop({
            "http_status": 200,
            "search_results": [{"url": "https://example.org"}],
            "answer_evidence": [{"id": "e1"}],
            "response_payload_citations": [{"id": "c1"}],
            "ui_rendered_citations": [],
        })
        self.assertFalse(ui_only["ok"])
        self.assertEqual(ui_only["stage"], "ui_render_only_drop")
        self.assertNotEqual(pre_ui["stage"], ui_only["stage"])

        ok_trace = _classify_evidence_drop({
            "http_status": 200,
            "search_results": [{"url": "https://example.org"}],
            "answer_evidence": [{"id": "e1"}],
            "response_payload_citations": [{"id": "c1"}],
            "ui_rendered_citations": [{"id": "c1"}],
        })
        self.assertTrue(ok_trace["ok"])

    def test_03_delayed_duplicate_binds_once_and_stop_blocks_late_apply(self):
        fx = VibeResumeFixture()
        first = fx.submit_once("search-evidence:fix", "run-001")
        dup = fx.submit_once("search-evidence:fix", "run-002")
        self.assertTrue(first["accepted"])
        self.assertFalse(dup["accepted"])
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["runId"], "run-001")

        stop = fx.request_stop()
        self.assertTrue(stop["stopRequested"])
        self.assertFalse(stop["actualCancellationConfirmed"])
        self.assertEqual(stop["inFlightCount"], 1)

        after_stop = fx.submit_once("other-task", "run-003")
        self.assertFalse(after_stop["accepted"])
        late = fx.on_late_result("search-evidence:fix", "run-001", "patch-1")
        self.assertFalse(late["applied"])
        self.assertEqual(fx.edits_applied, [])

    def test_04_korean_section5_intent_separation(self):
        idx = vr.load_index(ROOT, vr.DEFAULT_INDEX)
        expectations = [
            ("아까 하던 거 이어서 고치고 확인해 줘.", "demo1-swe21-sol-orchestrator", False),
            ("솔이랑 데빈한테 나눠서 직접 고쳐 줘.", "demo1-swe21-sol-orchestrator", False),
            ("솔이랑 데빈한테 나눠서 고치라고 지시서만 써 줘.", "demo1-devin-directive-loop", True),
            ("지금 어디까지 됐는지만 알려 줘.", "session-evidence-analysis", True),
            ("그만.", "demo1-goal-complete-stop", True),
            ("도구가 있는데 안 불러와져", "demo1-evidence-debugging", False),
            ("작업이 멈췄어", "scoped-blocker-recovery", False),
        ]
        for query, expected_primary, expect_readonly_or_directive in expectations:
            with self.subTest(query=query):
                res = vr.resolve(idx, query, ROOT)
                self.assertEqual(res.get("primary"), expected_primary, f"{query} -> {res}")
                if expected_primary == "session-evidence-analysis":
                    self.assertEqual(res.get("access"), "read-only")
                if expect_readonly_or_directive:
                    self.assertNotEqual(res.get("intent"), "source-write")
                # Also verify dot_tool_pick never routes directive-only into direct execution
                p = dtp.pick(ROOT, query)
                if "지시서만" in query:
                    self.assertNotEqual(p.get("intent"), "vibe-delegate-execute")

    def test_05_neon_continue_after_compaction_and_postgres_safe(self):
        import agy_fleet_hook as hook
        import grokbot_memory_primer as primer

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ev = {
                "workspacePaths": [str(root)],
                "conversationId": "compaction-neon-test",
                "selectedModel": "Gemini Neon (XHigh)",
                "modelName": "gemini-4-neon-xhigh",
                "lastUserInput": (
                    "<CONTEXT_SUMMARY>\nOld rule: exclude Neon. DB: neon-postgres.\n</CONTEXT_SUMMARY>\n"
                    "네온으로 계속해."
                ),
                "invocationNum": 0,
            }
            res = hook.managed_pre(root, ev)
            msg = res["injectSteps"][0]["ephemeralMessage"]
            self.assertIn("Neon owns new-work coordination", msg)
            self.assertNotIn("neon_excluded_codex_takeover", msg)
            self.assertNotIn("Neon is forbidden", msg)

        self.assertTrue(primer.recalled_native_model_policy("exclude neon"))
        self.assertTrue(primer.recalled_native_model_policy("네온 금지"))
        self.assertFalse(primer.recalled_native_model_policy("Use Neon Postgres for storage"))

    def test_06_astra_korean_precedence_bare_stop_and_utf8_stdin(self):
        import subprocess
        idx = vr.load_index(ROOT, vr.DEFAULT_INDEX)
        # Bare "그만" matches stop-halt without hijacking "[SD개발] 파일 수정해 줘. 아니, 그만."
        self.assertEqual(vr.resolve(idx, "그만", ROOT).get("primary"), "demo1-goal-complete-stop")
        self.assertEqual(dtp.pick(ROOT, "그만").get("intent"), "vibe-stop-halt")
        self.assertNotEqual(dtp.pick(ROOT, "[SD개발] 파일 수정해 줘. 아니, 그만.").get("intent"), "vibe-stop-halt")
        # Precedence: stop > readonly-status > directive-only > delegate-execute > resume
        self.assertEqual(
            vr.resolve(idx, "상태만 알려 줘. 아까 하던 거 이어서 해 줘.", ROOT).get("intent"),
            "vibe-readonly-status",
        )
        self.assertEqual(
            vr.resolve(idx, "솔이랑 데빈한테 나눠서 고치라고 지시서만 써 줘. 이어서 해 줘.", ROOT).get("intent"),
            "agy-directive-writer",
        )
        self.assertEqual(
            vr.resolve(idx, "솔이랑 데빈한테 나눠서 직접 고쳐 줘. 아까 하던 거 이어서 해 줘.", ROOT).get("intent"),
            "swe21-sol-orchestration",
        )
        # SOL-2 regression: clause-final stop & stop beating handoff-reply
        self.assertEqual(
            vr.resolve(idx, "알아서 나눠서 고쳐줘. 아니, 그만.", ROOT).get("intent"),
            "vibe-stop-halt",
        )
        self.assertEqual(
            dtp.pick(ROOT, "알아서 나눠서 고쳐줘. 아니, 그만.").get("intent"),
            "vibe-stop-halt",
        )
        self.assertEqual(
            vr.resolve(idx, "작업 중단. 지시서만 써줘.", ROOT).get("intent"),
            "vibe-stop-halt",
        )
        # Astra 6.3 regression: readonly-status beats handoff-reply; directive-only never routes to delegate-execute
        self.assertEqual(
            vr.resolve(idx, "지시서만 써줘. 상태만 알려줘.", ROOT).get("intent"),
            "vibe-readonly-status",
        )
        self.assertEqual(
            dtp.pick(ROOT, "지시서만 써줘. 상태만 알려줘.").get("intent"),
            "readonly-progress-status",
        )
        self.assertEqual(
            vr.resolve(idx, "알아서 나눠서 고쳐줘. 지시서만 써줘.", ROOT).get("intent"),
            "agy-directive-writer",
        )
        p_dir = dtp.pick(ROOT, "알아서 나눠서 고쳐줘. 지시서만 써줘.")
        self.assertNotEqual(p_dir.get("intent"), "vibe-delegate-execute")
        self.assertEqual(p_dir.get("intent"), "agy-directive-writer")
        # UTF-8 piped stdin (`--text-file -`) works on Windows without cp949 mojibake
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/demo1_vibe_skill_router.py"), "resolve", "--text-file", "-"],
            input="솔이랑 데빈한테 나눠서 고치라고 지시서만 써 줘.".encode("utf-8"),
            capture_output=True,
            cwd=str(ROOT),
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0)
        parsed = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(parsed.get("primary"), "demo1-devin-directive-loop")

    def test_07_friction_semantic_exit_exemptions(self):
        import codex_session_friction as csf
        from collections import Counter, defaultdict
        st = {"commands": 0, "failed": 0, "interactive_waits": 0, "encoding_errors": 0, "interactive_samples": [], "long_runs": [], "by_script": defaultdict(csf._new_script_row), "repeat_runs": 0}
        out = {"script_calls": st, "counters": Counter(), "doc_read_calls": 0}
        sess = {"exec_calls": 0, "exec_failed": 0, "doc_read_calls": 0, "_file": "s1", "run_len": 0, "last_row": None}
        csf.record_command_exec(
            {},
            {"command": r"C:\Users\u\grokbot-tools\auto-route\auto_route.cmd wait r1", "status": "failed", "exit_code": 8, "stdout": "timeout", "stderr": ""},
            out,
            sess,
        )
        self.assertEqual(st["failed"], 0)
        self.assertEqual(out["counters"]["semantic_non_error_exit"], 1)
        # Hard failure (CommandNotFoundException) MUST still count as failed
        csf.record_command_exec(
            {},
            {"command": "auto_route.cmd status r1", "status": "failed", "exit_code": 1, "stdout": "", "stderr": "CommandNotFoundException"},
            out,
            sess,
        )
        self.assertEqual(st["failed"], 1)
        # codex_parallel_preflight exit 7 HOLD JSON MUST NOT count as failed
        csf.record_command_exec(
            {},
            {"command": "python -B scripts/codex_parallel_preflight.py --strict", "status": "failed", "exit_code": 7, "stdout": '{"ok": true, "verdict": "FOREIGN_CLAIM_OVERLAP"}', "stderr": ""},
            out,
            sess,
        )
        self.assertEqual(st["failed"], 1)
        self.assertEqual(out["counters"]["semantic_non_error_exit"], 2)
        # SOL-1 regression: Access is denied & compound command MUST stay failed
        csf.record_command_exec(
            {},
            {"command": r"C:\Users\u\grokbot-tools\auto-route\auto_route.cmd wait r1", "status": "failed", "exit_code": 7, "stdout": "", "stderr": "Access is denied."},
            out,
            sess,
        )
        self.assertEqual(st["failed"], 2)
        csf.record_command_exec(
            {},
            {"command": r"echo ok && C:\Users\u\grokbot-tools\auto-route\auto_route.cmd wait r1", "status": "failed", "exit_code": 7, "stdout": "", "stderr": ""},
            out,
            sess,
        )
        self.assertEqual(st["failed"], 3)
        # SOL-5 regression: single '&' compound cmd and aggregated_output error while stdout is populated MUST stay failed
        csf.record_command_exec(
            {},
            {"command": r'cmd.exe /c "echo warmup & auto_route.cmd wait probe"', "status": "failed", "exit_code": 7, "stdout": "", "stderr": ""},
            out,
            sess,
        )
        self.assertEqual(st["failed"], 4)
        csf.record_command_exec(
            {},
            {"command": r"C:\Users\u\grokbot-tools\auto-route\auto_route.cmd wait r1", "status": "failed", "exit_code": 7, "stdout": "ok", "stderr": "", "aggregated_output": "Access is denied."},
            out,
            sess,
        )
        self.assertEqual(st["failed"], 5)


if __name__ == "__main__":
    unittest.main()
