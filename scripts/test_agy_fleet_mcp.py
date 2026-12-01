import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_fleet_hook  # noqa: E402
import agy_fleet_mcp  # noqa: E402


class AgyFleetMcpAndHookTests(unittest.TestCase):
    def test_managed_alias_cannot_run_an_antigravity_intake_tick(self):
        root = "data/agent-handoff/devin-fleet"
        with patch.object(agy_fleet_mcp, "_run_script") as run:
            reply = agy_fleet_mcp.agy_fleet_launch(f"{root}/fixture.plan.json",
                manifest_path=f"{root}/alias/../fixture.fleet-progress.json")
        self.assertEqual(reply["reason"], "codex-handoff-plan-scope")
        run.assert_not_called()

    def test_managed_desktop_first_packet_is_bounded_and_later_pressure_yields(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-desktop",
                   "lastUserInput": "Run synthetic independent tests", "invocationNum": 0}
        initial = agy_fleet_hook.managed_pre(ROOT, payload)
        note = initial["injectSteps"][0]["ephemeralMessage"]
        self.assertIn(".fleet-progress.json", note)
        self.assertLessEqual(len(note.encode("utf-8")), 600)
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=1)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=3))
        self.assertIn("Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=4)), {})
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, lastUserInput="[no-auto] Run tests")), {})
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, lastUserInput="Run locally. Do not use Devin.")), {})
        env_request = agy_fleet_hook.managed_pre(ROOT, dict(payload, lastUserInput=
            "Add DEMO_FLAG as a Windows user environment variable"))
        self.assertIn("For a credential", env_request["injectSteps"][0]["ephemeralMessage"])

    def test_default_managed_handoff_keeps_invocation_three_yield(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-default-yield",
                   "lastUserInput": "Run synthetic independent tests", "invocationNum": 0}
        self.assertIn("For tasks needing execution",
                      agy_fleet_hook.managed_pre(ROOT, payload)["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=2)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=3))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=4)), {})

    def test_low_advisory_opt_in_extends_to_invocation_five_once(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-low-advisory",
                   "lastUserInput": "[low-risk advisory] Read-only bounded advisory: compare fixture plan options",
                   "invocationNum": 0}
        initial = agy_fleet_hook.managed_pre(ROOT, payload)
        note = initial["injectSteps"][0]["ephemeralMessage"]
        self.assertIn("invocation 5", note)
        self.assertIn("at most once", note)
        for invocation in (1, 2, 3, 4):
            self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=invocation)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=5))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=6)), {})

    def test_explicit_advisory_budget_can_extend_within_eight(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-advisory-budget",
                   "lastUserInput": "[advisory] advisory budget 7 read-only bounded fixture comparison",
                   "invocationNum": 0}
        self.assertIn("invocation 7", agy_fleet_hook.managed_pre(ROOT, payload)
                      ["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=5)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=7))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=8)), {})

    def test_low_marker_with_high_risk_action_keeps_default_yield(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-high-risk-default",
                   "lastUserInput": "[low-risk advisory] implement a patch for the fixture",
                   "invocationNum": 0}
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=2)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=3))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=5)), {})

    def test_metadata_low_advisory_budget_extends_to_six(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-metadata-advisory",
                   "lastUserInput": "Compare read-only fixture options", "invocationNum": 0,
                   "riskTier": "LOW", "access": "read-only", "advisoryBudget": 6}
        self.assertIn("invocation 6", agy_fleet_hook.managed_pre(ROOT, payload)
                      ["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=5)), {})
        late = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=6))
        self.assertIn("yield to Codex", late["injectSteps"][0]["ephemeralMessage"])

    def test_prompt_budget_hard_cap_overrides_low_advisory_extension(self):
        prefix = "[low-risk advisory] Read-only bounded advisory: "
        text = prefix + "x" * (agy_fleet_hook.PROMPT_BUDGET_BYTES - len(prefix.encode("utf-8")))
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-advisory-cap",
                   "lastUserInput": text, "invocationNum": 0}
        for invocation in (0, 1, 3, 5):
            response = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=invocation))
            self.assertIn("yield to Codex", response["injectSteps"][0]["ephemeralMessage"])

    def test_low_advisory_hook_sequence_has_exactly_one_dispatch_instruction(self):
        payload = {"workspacePaths": [str(ROOT)], "conversationId": "synthetic-advisory-exactly-once",
                   "lastUserInput": "[low-risk advisory] Read-only bounded advisory: compare fixture plan options",
                   "invocationNum": 0}
        notes = []
        for invocation in range(6):
            response = agy_fleet_hook.managed_pre(ROOT, dict(payload, invocationNum=invocation))
            if response:
                notes.append(response["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(sum("Use agy_fleet_launch at most once" in note for note in notes), 1)
        self.assertEqual(sum("yield to Codex" in note for note in notes), 1)

    def test_progress_mutations_transfer_to_codex_without_duplicate_registration(self):
        progress = agy_fleet_mcp.progress
        fleet = SimpleNamespace(MAX_WORKERS=20, DEFAULT_STORE="synthetic-store")
        with tempfile.TemporaryDirectory() as td:
            manifest = Path(td) / "test.fleet-progress.json"
            plan = Path(td) / "plan.json"
            plan.write_text("{}", encoding="utf-8")
            args = SimpleNamespace(plan=str(plan), slots=2, store=None, instruction_ref=None,
                                   sol_review=None, agy_intake=True, handoff_only=False)
            spec = {"worker": "w1", "access": "read-only", "allowed_paths": []}
            specs = ("a" * 64, [("w1", spec)], {"w1": {}}, {})
            run_id = "20261128-000000-synthetic-run-abcdef"

            def submit(_path, state, jobs, *_, **_kwargs):
                if jobs["w1"]["run_id"] is None:
                    jobs["w1"].update(stage="ACTIVE", run_id=run_id)
                return False

            with patch.object(progress, "load_plan", return_value=specs), \
                    patch.object(progress, "recover_registrations", return_value=False), \
                    patch.object(progress, "collect") as collect, \
                    patch.object(progress, "submit", side_effect=submit) as queue:
                first = progress.tick(manifest, args, fleet)
                self.assertEqual(first["executionOwner"], "agy")
                self.assertEqual(first["jobs"]["w1"]["run_id"], run_id)
                original = manifest.read_bytes()
                self.assertEqual(progress.tick(manifest, args, fleet), first)
                self.assertEqual(manifest.read_bytes(), original)
                self.assertEqual(queue.call_count, 2)
                self.assertEqual(collect.call_count, 2)
                args.handoff_only = True
                handed = progress.tick(manifest, args, fleet)
                self.assertEqual(handed["executionOwner"], "codex")
                args.handoff_only = False
                self.assertEqual(progress.tick(manifest, args, fleet)["executionOwner"], "codex")
                args.agy_intake = False
                self.assertEqual(progress.tick(manifest, args, fleet)["jobs"]["w1"]["run_id"], run_id)

    def test_mcp_exposes_low_token_tools(self):
        tools = asyncio.run(agy_fleet_mcp.mcp.list_tools())
        names = {t.name for t in tools}
        expected = {
            "agy_turn_cockpit",
            "agy_batch_slice",
            "agy_fleet_validate",
            "agy_fleet_launch",
            "agy_fleet_pulse",
            "agy_fleet_rebalance",
            "agy_fleet_evidence",
            "agy_fleet_evidence_batch",
            "agy_fleet_sol_packet",
            "agy_fleet_finalize",
        }
        self.assertEqual(names, expected)

    def test_agy_batch_slice_requires_inputs_and_caps_bytes(self):
        err = agy_fleet_mcp.agy_batch_slice()
        self.assertFalse(err["ok"])
        with patch.object(agy_fleet_mcp, "_run_script", return_value={"ok": True, "text": "slice_ok"}) as mock_run:
            res = agy_fleet_mcp.agy_batch_slice(slices=["scripts/agy_fleet_mcp.py:1:20"], max_bytes=99999)
        self.assertTrue(res["ok"])
        args = mock_run.call_args.args[1]
        self.assertIn("12000", args)
        self.assertIn("--slice", args)

    def test_agy_batch_slice_malformed_list_is_a_structured_error(self):
        result = agy_fleet_mcp.agy_batch_slice(slices='["bad"')
        self.assertEqual(result, {"ok": False, "error": "invalid_batch_inputs"})

    def test_evidence_batch_exact_lookup_and_unicode_budget(self):
        ids = ["20261126-153000-fake-run-id-aaaaaa", "20261126-153000-fake-run-id-bbbbbb"]
        with patch.object(agy_fleet_mcp, "ds") as ds, patch.object(agy_fleet_mcp, "_fleet_evidence") as collect:
            ds.batch_status.return_value = {"runs": [{"run_id": ids[0], "state": "DONE", "accepted": True}]}
            collect.side_effect = [
                {"ok": True, "resultAvailable": True, "summary": "한" * 450},
                {"ok": True, "resultAvailable": False},
            ] * 2
            result = agy_fleet_mcp.agy_fleet_evidence_batch(ids, 800)
            ds.batch_status.assert_called_once_with(ids)
            self.assertEqual([p["runId"] for p in result["packets"]], ids)
            self.assertFalse(result["ok"])
            self.assertTrue(result["packets"][0]["evidenceAvailable"])
            self.assertFalse(result["packets"][1]["evidenceAvailable"])
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8")), 800)
            replay = agy_fleet_mcp.agy_fleet_sol_packet(ids, 12000)
            self.assertEqual(result["resumeHash"], replay["resumeHash"])

    def test_agy_fleet_pulse_reuses_the_rebalancer_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            m_path = Path(td) / "fleet.json"
            m_path.write_text(json.dumps({
                "fleetId": "f1",
                "workers": [
                    {"worker": "w1", "run_id": "r1", "state": "DONE", "accepted": True},
                    {"worker": "w2", "run_id": "r2", "state": "DONE", "accepted": False},
                ],
            }), encoding="utf-8")
            with patch.object(agy_fleet_mcp, "_run_script") as extra_process:
                with patch.object(
                    agy_fleet_mcp.rebalancer,
                    "inspect_fleet",
                    return_value={
                        "ok": True,
                        "fleetId": "f1",
                        "counts": {"requested": 2, "accepted": 1},
                        "allTerminal": True,
                        "actionCounts": {"KEEP_ACCEPTED": 1, "VERIFY_UNCONFIRMED_DONE": 1},
                        "items": [
                            {"worker": "w1", "action": "KEEP_ACCEPTED"},
                            {"worker": "w2", "action": "VERIFY_UNCONFIRMED_DONE", "reason": "done_missing_verifier_receipt"},
                        ],
                    },
                ):
                    res = agy_fleet_mcp.agy_fleet_pulse(str(m_path), compact=True)
            extra_process.assert_not_called()
        self.assertTrue(res["ok"])
        self.assertEqual(res["counts"]["accepted"], 1)
        self.assertTrue(res["allTerminal"])
        self.assertEqual(len(res["attentionItems"]), 1)
        self.assertEqual(res["attentionItems"][0]["worker"], "w2")

    def test_agy_fleet_pulse_surfaces_an_unavailable_snapshot(self):
        with patch.object(agy_fleet_mcp.rebalancer, "inspect_fleet", return_value={
            "ok": False, "reason": "status_unavailable", "allTerminal": False,
            "actionCounts": {"HOLD_STATUS_UNOBSERVED": 1},
        }):
            res = agy_fleet_mcp.agy_fleet_pulse("scripts/test_agy_fleet_mcp.py")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "status_unavailable")
        self.assertEqual(res["actionCounts"], {"HOLD_STATUS_UNOBSERVED": 1})

    def test_pending_pulse_keeps_counts_and_drops_routine_worker_rows(self):
        rows = [{"worker": f"w{i:02d}", "state": "PENDING", "action": "WAIT_IN_FLIGHT",
                 "reason": "free_capacity_wait", "run_id": f"20261128-000000-fixture-{i:06x}"}
                for i in range(20)]
        snapshot = {"ok": True, "fleetId": "fixture", "allTerminal": False,
                    "counts": {"requested": 20}, "actionCounts": {"WAIT_IN_FLIGHT": 20}, "items": rows}
        with patch.object(agy_fleet_mcp.rebalancer, "inspect_fleet", return_value=snapshot):
            compact = agy_fleet_mcp.agy_fleet_pulse(__file__)
            full = agy_fleet_mcp.agy_fleet_pulse(__file__, compact=False)
        self.assertEqual(compact["attentionItems"], [])
        self.assertEqual(compact["actionCounts"], full["actionCounts"])
        size = lambda result: len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
        self.assertLess(size(compact), size(full) / 5)

    def test_session_start_hook_outputs_valid_json_under_limit(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "agy_fleet_hook.py")],
            input='{"hookEventName":"SessionStart"}',
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        msg = data["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertLessEqual(len(msg), 600)
        self.assertIn("[AGY-FLEET]", msg)

    def test_stdio_mcp_handshake_lists_tools_and_calls_cockpit(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def _probe():
            params = StdioServerParameters(
                command=sys.executable,
                args=["-B", str(SCRIPTS_DIR / "agy_fleet_mcp.py")],
                cwd=str(ROOT),
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    res = await session.call_tool("agy_turn_cockpit", {"focus": "mcp smoke"})
                    return [t.name for t in listed.tools], res

        names, call_res = asyncio.run(_probe())
        self.assertEqual(len(names), 10)
        self.assertIn("agy_fleet_rebalance", names)
        self.assertIn("agy_fleet_sol_packet", names)
        self.assertFalse(call_res.isError)
        payload = json.loads(call_res.content[0].text)
        self.assertTrue(payload["ok"])
        self.assertIn("coordinator", payload)

    def test_stdio_mcp_handoff_and_codex_resume_share_exact_ids(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plan, manifest, bridge = root / "plan.json", root / "test.fleet-progress.json", root / "bridge.py"
            plan.write_text(json.dumps({"tasks": [
                {"worker": worker, "title": worker, "priority": priority,
                 "goal": f"Perform the isolated {worker} check.", "access": "read-only",
                 "acceptance": ["fixture -> PASS"]}
                for worker, priority in (("later", 8), ("fixture", 0))
            ]}), encoding="utf-8")
            run_id = "20261128-000000-fixture-abcdef"
            bridge.write_text("import json, sys\nfrom pathlib import Path\n"
                              "with Path(__file__).with_suffix('.calls').open('a') as log:\n"
                              "    log.write(sys.argv[1] + '\\n')\n"
                              f"print(json.dumps({{'ok': True, 'state': 'PENDING', 'run_id': {run_id!r}}}))\n",
                              encoding="utf-8")
            params = StdioServerParameters(command=sys.executable,
                args=["-B", str(SCRIPTS_DIR / "agy_fleet_mcp.py")], cwd=str(ROOT),
                env={"DEVIN_SUB_PY": str(bridge)})
            arguments = {"plan_path": str(plan), "manifest_path": str(manifest), "max_workers": 1}

            async def handoff():
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        await session.call_tool("agy_fleet_launch", {**arguments, "handoff_only": True})
                        original = manifest.read_bytes()
                        await session.call_tool("agy_fleet_launch", arguments)
                        await session.call_tool("agy_fleet_finalize", {"manifest_path": str(manifest),
                            "continuation_plan": str(plan)})
                        pulse = await session.call_tool("agy_fleet_pulse", {"manifest_path": str(manifest)})
                        self.assertEqual(manifest.read_bytes(), original)
                        self.assertFalse(bridge.with_suffix(".calls").exists())
                        return json.loads(pulse.content[0].text)

            digest = asyncio.run(handoff())
            self.assertEqual((digest["executionOwner"], digest["registered"]), ("codex", 0))
            argv = [sys.executable, "-B", str(SCRIPTS_DIR / "devin_fleet_orchestrate.py"), "advance",
                    "--plan", str(plan), "--manifest", str(manifest)]
            result = subprocess.check_output(argv, cwd=ROOT, timeout=20,
                                             env={**os.environ, "DEVIN_SUB_PY": str(bridge)})
            jobs = json.loads(result)["jobs"]
            self.assertEqual(jobs["fixture"]["run_id"], run_id)
            self.assertEqual(jobs["later"]["stage"], "READY")
            self.assertEqual(bridge.with_suffix(".calls").read_text().splitlines(), ["delegate"])

    def test_managed_stdio_handoff_completes_without_the_mcp_session(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        parent = ROOT / "data/agent-handoff/devin-fleet"
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=parent) as directory:
            folder = Path(directory)
            plan, manifest = folder / "fixture.plan.json", folder / "fixture.fleet-progress.json"
            bridge, calls = folder / "bridge.py", folder / "calls.txt"
            rid = "20261128-000000-fixture-abcdef"
            plan.write_text(json.dumps({"tasks": [{
                "worker": "fixture", "title": "fixture", "goal": "Examine one scoped synthetic result.",
                "access": "read-only", "acceptance": ["fixture -> PASS"], "existing_run_id": rid
            }]}), encoding="utf-8")
            row = {"run_id": rid, "state": "DONE", "started": True, "terminal": True,
                   "accepted": True, "returned": True, "ok": True, "result_json": {
                       "status": "DONE", "acceptance": [{"check": "fixture -> PASS",
                                                        "result": "PASS", "evidence": "fixture:1"}]}}
            bridge.write_text("import json, sys\nfrom pathlib import Path\n"
                              f"with Path({str(calls)!r}).open('a') as log:\n"
                              "    log.write(sys.argv[1] + '\\n')\n"
                              f"assert sys.argv[1] in ('status','result') and sys.argv[-1] == {rid!r}\n"
                              f"print(json.dumps({{'ok': True, "
                              f"('runs' if sys.argv[1]=='status' else 'results'): [{row!r}]}}))\n",
                              encoding="utf-8")
            server = SCRIPTS_DIR / "agy_fleet_mcp.py"
            if os.name == "nt":
                # WMI starts a fresh process environment, so supply the fake bridge in the test server only.
                server = folder / "fixture_server.py"
                server.write_text("import subprocess, sys\n"
                    f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
                    "import agy_fanout, agy_fleet_mcp\noriginal = agy_fanout.spawn_outside_job\n"
                    "def launch(command, cwd):\n"
                    f"    bridge = {str(bridge)!r}\n"
                    "    import ctypes\n"
                    "    size = ctypes.c_int()\n"
                    "    split = ctypes.windll.shell32.CommandLineToArgvW\n"
                    "    split.restype = ctypes.POINTER(ctypes.c_wchar_p)\n"
                    "    result = split(command, ctypes.byref(size))\n"
                    "    args = list(result[:size.value])\n"
                    "    ctypes.windll.kernel32.LocalFree(ctypes.cast(result, ctypes.c_void_p))\n"
                    "    script = 'import os, runpy, sys; os.environ[\"DEVIN_SUB_PY\"] = ' + repr(bridge)"
                    " + '; sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name=\"__main__\")'\n"
                    "    return original(subprocess.list2cmdline(args[:2] + ['-c', script] + args[2:]), cwd)\n"
                    "agy_fanout.spawn_outside_job = launch\nagy_fleet_mcp.mcp.run()\n", encoding="utf-8")
            params = StdioServerParameters(command=sys.executable,
                args=["-B", str(server)], cwd=str(ROOT),
                env={"DEVIN_SUB_PY": str(bridge)})

            async def run():
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        reply = await session.call_tool("agy_fleet_launch", {
                            "plan_path": str(plan), "manifest_path": str(manifest), "handoff_only": True})
                        self.assertEqual(json.loads(reply.content[0].text)["handoff"], "supervisor-requested")
                receipt = folder / (manifest.name + ".supervisor") / "state.json"
                for _ in range(80):
                    if receipt.is_file():
                        result = json.loads(receipt.read_bytes())
                        if result.get("status") != "RUNNING":
                            return result
                    await asyncio.sleep(0.25)
                self.fail("Detached supervisor did not publish a terminal receipt")

            self.assertEqual(asyncio.run(run())["status"], "READY_FOR_REVIEW")
            job = json.loads(manifest.read_bytes())["jobs"]["fixture"]
            self.assertEqual((job["run_id"], job["stage"]), (rid, "PASS"))
            self.assertEqual(calls.read_text().splitlines(), ["status", "result", "result"])

    def test_agy_fleet_evidence_returns_real_sol_packet_fields(self):
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "run-demo"
            rdir.mkdir()
            (rdir / "result.json").write_text(json.dumps({
                "status": "DONE",
                "summary": "Verified script output",
                "changedFiles": ["scripts/agy_fleet_hook.py"],
                "acceptance": [{"check": "unit test", "result": "PASS", "evidence": "Ran 1 test ok"}],
            }), encoding="utf-8")
            ev = agy_fleet_mcp.agy_fleet_evidence(str(rdir))
        self.assertTrue(ev["ok"])
        self.assertEqual(ev["packetVersion"], "awx.sol-packet.v1")
        self.assertEqual(ev["status"], "DONE")
        self.assertEqual(ev["changedFiles"][0]["path"], "scripts/agy_fleet_hook.py")
        self.assertTrue(ev["verification"]["filesOk"])

    def test_agy_fleet_evidence_resolves_run_id_via_batch_status_runs_key(self):
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "sub-out"
            rdir.mkdir()
            (rdir / "result.json").write_text(json.dumps({
                "status": "DONE",
                "summary": "Resolved from run_id via runs list",
                "changedFiles": ["scripts/agy_fleet_mcp.py"],
                "acceptance": [{"check": "ok", "result": "PASS", "evidence": "ran ok"}],
            }), encoding="utf-8")
            fake_ds = type("FakeDs", (), {
                "batch_status": staticmethod(lambda ids: {"ok": True, "runs": [{"run_id": ids[0], "result_dir": str(rdir)}]})
            })
            with patch.object(agy_fleet_mcp, "ds", fake_ds):
                ev = agy_fleet_mcp.agy_fleet_evidence("20261126-153000-fake-run-id")
        self.assertTrue(ev["ok"], ev)
        self.assertEqual(ev["status"], "DONE")
        self.assertEqual(ev["changedFiles"][0]["path"], "scripts/agy_fleet_mcp.py")

    def test_agy_evidence_uses_exact_archived_export_at_default_cap(self):
        run_id = "20261127-120000-agy-abcdef"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            result_dir, archived_dir = root / "result", root / "archived"
            result_dir.mkdir()
            archived_dir.mkdir()
            (result_dir / "result.json").write_text('{"status":"DONE"}', encoding="utf-8")
            export = archived_dir / "conversation.export"
            export.write_text(json.dumps({"schema_version": "ATIF-v1.7", "steps": [
                {"source": "agent", "metrics": {"prompt_tokens": 3}}
            ]}), encoding="utf-8")
            native = type("Native", (), {
                "batch_status": staticmethod(lambda _: {
                    "runs": [{"run_id": run_id, "result_dir": str(result_dir)}]
                }),
                "load_rec": staticmethod(lambda _: {"id": run_id, "runDir": str(root / "gone")}),
            })
            with patch.object(agy_fleet_mcp, "ds", native):
                with patch.object(agy_fleet_mcp.rebalancer, "_locate_via_devin_sub_ledger", return_value=export) as locate:
                    packet = agy_fleet_mcp.agy_fleet_evidence(run_id)
            locate.assert_called_once_with(run_id)
            self.assertEqual(packet["runId"], run_id)
            self.assertEqual(packet["atif"]["promptTokens"], 3)

    def test_launch_canonical_path_does_not_force_handoff_only_and_reports_hold_on_unavailable_supervisor(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fleet_dir = root / "data" / "agent-handoff" / "devin-fleet"
            fleet_dir.mkdir(parents=True)
            plan = fleet_dir / "agy-test1234.plan.json"
            manifest = fleet_dir / "agy-test1234.fleet-progress.json"
            plan.write_text("{}", encoding="utf-8")
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(agy_fleet_mcp.progress, "handoff_path", return_value=True), \
                    patch.object(agy_fleet_mcp, "_run_script", return_value={"ok": True, "status": "CONTINUE", "jobs": {}}) as run_s, \
                    patch.object(agy_fleet_mcp.progress, "start_handoff", return_value="supervisor-requested"):
                res_active = agy_fleet_mcp.agy_fleet_launch(str(plan), manifest_path=str(manifest), handoff_only=False)
                self.assertNotIn("--handoff-only", run_s.call_args[0][1])
                self.assertEqual(res_active["handoff"], "supervisor-requested")
            with patch.object(agy_fleet_mcp, "ROOT", root), \
                    patch.object(agy_fleet_mcp.progress, "handoff_path", return_value=True), \
                    patch.object(agy_fleet_mcp, "_run_script", return_value={"ok": True, "status": "CONTINUE", "jobs": {}}) as run_s2, \
                    patch.object(agy_fleet_mcp.progress, "start_handoff", side_effect=OSError("no-proc")):
                res_hold = agy_fleet_mcp.agy_fleet_launch(str(plan), manifest_path=str(manifest), handoff_only=True)
                self.assertIn("--handoff-only", run_s2.call_args[0][1])
                self.assertFalse(res_hold["ok"])
                self.assertEqual(res_hold["status"], "HOLD")
                self.assertEqual(res_hold["reason"], "supervisor-start-unavailable")

    def test_pulse_preserves_review_detail_and_rejects_unsupported_schema(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "weird.json"
            bad.write_text(json.dumps({"unexpectedKeyOnly": True}), encoding="utf-8")
            self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(str(bad))["reason"], "unsupported-manifest-schema")
            mf = Path(td) / "demo.fleet-progress.json"
            mf.write_text(json.dumps({
                "schema": agy_fleet_mcp.progress.SCHEMA, "slots": 2, "executionOwner": "agy",
                "recoveryStatus": "active", "reviewReceiptGaps": ["gap1"], "solReview": {"stage": "ACTIVE"},
                "jobs": {"j1": {"stage": "ACTIVE", "state": "RUNNING", "run_id": "r-1"}},
            }), encoding="utf-8")
            pul = agy_fleet_mcp.agy_fleet_pulse(str(mf))
            self.assertTrue(pul["ok"])
            self.assertEqual(pul["reviewReceiptGaps"], ["gap1"])
            self.assertEqual(pul["solReview"], {"stage": "ACTIVE"})
            self.assertIn("detailedCounts", pul)
            bad_json = Path(td) / "corrupt.json"
            bad_json.write_text("{corrupt", encoding="utf-8")
            self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(str(bad_json))["reason"], "manifest-unreadable")
            foreign = Path(td) / "foreign.json"
            foreign.write_text(json.dumps({"schema": "other/v1", "jobs": {"j1": {}}, "workers": []}), encoding="utf-8")
            self.assertEqual(agy_fleet_mcp.agy_fleet_pulse(str(foreign))["reason"], "unsupported-manifest-schema")


if __name__ == "__main__":
    unittest.main()
