"""Test native development preferences through the decision, hook and manual signal."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from functools import partial
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import agy_fleet_hook
from agy_native_policy import capture_current_observation, evaluate_native_policy, native_model_excluded
from orchestra_paste import check_native_scope
from scripts.orch.contracts import TelemetryObservation
from scripts.orch.dyn.bridges import _load_profiles_map, emit_capability_prescriptions, enhance_fleet_validation
from scripts.orch.dyn.capability import CapabilityStore


NOW = datetime(2026, 12, 7, 2, 30, tzinfo=timezone.utc)


def observation(**changes):
    return {
        "source": "official-usage",
        "observedAtUtc": "2026-12-07T02:00:00Z",
        "validUntilUtc": "2026-12-07T05:00:00Z",
        **changes,
    }


class NativePolicyTests(unittest.TestCase):
    def test_default_carbon_and_scoped_hydrogen(self):
        default = evaluate_native_policy(now=NOW)
        self.assertEqual(default["recommendedCommander"], "agy")
        self.assertEqual(default["requestedModel"], "gemini-4-carbon")
        self.assertIsNone(default["remainingPct"])
        scoped = evaluate_native_policy(now=NOW, bounded_work=True)
        self.assertEqual(scoped["requestedModel"], "gemini-4-hydrogen")

    def test_minimum_observed_window_and_exact_boundary(self):
        for five_hour, weekly, owner in [(80, 29.9, "codex"), (29, 85, "codex"), (30, 81, "agy")]:
            with self.subTest(five_hour=five_hour, weekly=weekly):
                policy = evaluate_native_policy(
                    observation(fiveHourRemainingPct=five_hour, weeklyRemainingPct=weekly), now=NOW
                )
                self.assertEqual(policy["remainingPct"], min(five_hour, weekly))
                self.assertEqual(policy["recommendedCommander"], owner)

    def test_invalid_or_stale_observations_leave_quota_unknown(self):
        invalid = (
            observation(source="prompt", weeklyRemainingPct=0),
            observation(validUntilUtc="2026-12-07T02:30:00Z", weeklyRemainingPct=0),
            observation(observedAtUtc="2026-12-07T03:00:00Z", weeklyRemainingPct=0),
            observation(validUntilUtc="2026-12-07T05:00:00", weeklyRemainingPct=0),
            observation(weeklyRemainingPct="5", fiveHourRemainingPct=False),
            observation(weeklyRemainingPct=float("nan"), fiveHourRemainingPct=101),
        )
        for row in invalid:
            with self.subTest(row=row):
                policy = evaluate_native_policy(row, now=NOW)
                self.assertIsNone(policy["remainingPct"])
                self.assertEqual(policy["recommendedCommander"], "agy")

    def test_unavailable_carbon_and_shared_quota(self):
        support = evaluate_native_policy(
            observation(source="official-picker", carbonAvailable=False, hydrogenAvailable=True),
            bounded_work=True, now=NOW,
        )
        self.assertEqual(support["recommendedCommander"], "codex")
        self.assertEqual(support["requestedModel"], "gemini-4-hydrogen")
        for row in [observation(sharedGeminiExhausted=True), observation(weeklyRemainingPct=0)]:
            policy = evaluate_native_policy(row, bounded_work=True, now=NOW)
            self.assertEqual(policy["recommendedCommander"], "codex")
            self.assertFalse(policy["hydrogenAllowed"])
            self.assertEqual(policy["requestedModel"], "gpt-6.2-sol")
        self.assertIsNone(evaluate_native_policy(observation(sharedGeminiExhausted=True), now=NOW)["remainingPct"])

    def test_expiry_less_capture_only_applies_in_observing_invocation(self):
        seen = capture_current_observation({"source": "official-usage", "weeklyRemainingPct": 20}, now=NOW)
        self.assertIsNone(evaluate_native_policy(seen, now=NOW)["remainingPct"])
        self.assertEqual(evaluate_native_policy(seen, now=NOW, observed_now=True)["remainingPct"], 20)
        self.assertIsNone(evaluate_native_policy(
            seen, now=NOW + timedelta(microseconds=1), observed_now=True
        )["remainingPct"])
        with self.assertRaises(ValueError):
            capture_current_observation(seen, now=NOW)

    def test_recovery_requires_observation_and_safe_boundary(self):
        recovered = observation(weeklyRemainingPct=30, carbonAvailable=True)
        self.assertEqual(evaluate_native_policy(
            recovered, current_commander="codex", now=NOW
        )["recommendedCommander"], "codex")
        self.assertEqual(evaluate_native_policy(
            recovered, current_commander="codex", safe_boundary=True, now=NOW
        )["reason"], "quota_recovered_safe_boundary")
        self.assertEqual(evaluate_native_policy(
            current_commander="codex", safe_boundary=True, now=NOW
        )["recommendedCommander"], "codex")


class NativeEntryPointTests(unittest.TestCase):
    def test_existing_hook_uses_native_preference_for_in_scope_work(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            event = {"workspacePaths": [str(root)], "conversationId": "synthetic-selection", "invocationNum": 0}
            high = agy_fleet_hook.managed_pre(root, {**event, "lastUserInput": "Design an architecture"})
            scoped = agy_fleet_hook.managed_pre(root, {**event, "lastUserInput": "Check local MCP connection"})
        unbounded = high["injectSteps"][0]["ephemeralMessage"]
        self.assertIn("Carbon owns new-work coordination", unbounded)
        self.assertIn("execution_owner=agy", unbounded)
        self.assertNotIn("handoff_only=true", unbounded)
        self.assertNotIn("Codex owns assignments", unbounded)
        self.assertIn("quota unknown", unbounded)
        self.assertIn("Hydrogen", scoped["injectSteps"][0]["ephemeralMessage"])

    def test_input_length_advisory_keeps_commander(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            event = {
                "workspacePaths": [str(root)], "conversationId": "synthetic-long-native",
                "lastUserInput": "Design the architecture. " + "가" * agy_fleet_hook.PROMPT_BUDGET_BYTES,
                "invocationNum": 0,
            }
            note = agy_fleet_hook.managed_pre(root, event)["injectSteps"][0]["ephemeralMessage"]
            self.assertIn("Keep the Antigravity commander", note)
            self.assertIn("next check", note)
            self.assertNotIn("yield", note)
            self.assertEqual(agy_fleet_hook.managed_pre(root, {**event, "invocationNum": 3}), {})

    def test_hook_pauses_hydrogen_when_picker_reports_unavailable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            event = {
                "workspacePaths": [str(root)], "conversationId": "synthetic-unavailable-hydrogen",
                "lastUserInput": "Design the architecture.", "invocationNum": 0,
                "nativeUsageObservation": observation(source="official-picker", hydrogenAvailable=False),
            }
            with patch.object(agy_fleet_hook, "evaluate_native_policy", partial(evaluate_native_policy, now=NOW)):
                note = agy_fleet_hook.managed_pre(root, event)["injectSteps"][0]["ephemeralMessage"]
        self.assertIn("Carbon owns new-work coordination", note)
        self.assertNotIn("Use Hydrogen", note)
        self.assertIn("Pause new Hydrogen work", note)

    def test_existing_codex_manifest_is_respected_by_ultra_advisory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            event = {
                "workspacePaths": [str(root)], "conversationId": "synthetic-codex-bound",
                "lastUserInput": "Antigravity Desktop Carbon commander with SOL 6.2 x5 + Devin x20",
                "invocationNum": 0, "tier": "ultra",
            }
            _, key = agy_fleet_hook.agy_key(root, event)
            manifest = root / "data/agent-handoff/devin-fleet" / f"agy-{key[:24]}.fleet-progress.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text('{"executionOwner": "codex"}', encoding="utf-8")
            note = agy_fleet_hook.managed_pre(root, event)["injectSteps"][0]["ephemeralMessage"]
        self.assertIn("Codex owns assignments", note)
        self.assertNotIn("Antigravity Main Orchestrator", note)

    def test_hook_observed_low_quota_preempts_launch_advice(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            event = {
                "workspacePaths": [str(root)], "conversationId": "synthetic-selection", "invocationNum": 0,
                "lastUserInput": "Antigravity Desktop Carbon commander with SOL 6.2 x5 + Devin x20",
                "nativeUsageObservation": observation(source="local-receipt", weeklyRemainingPct=0),
            }
            with patch.object(agy_fleet_hook, "evaluate_native_policy", partial(evaluate_native_policy, now=NOW)):
                note = agy_fleet_hook.managed_pre(root, event)["injectSteps"][0]["ephemeralMessage"]
        self.assertIn("Codex Desktop", note)
        self.assertIn("existing", note)
        self.assertIn("Pause new Hydrogen work", note)
        self.assertNotIn("agy_fleet_launch", note)

    def test_signal_defaults_include_no_observed_model(self):
        signal = Path(__file__).with_name("orchestra_signal.py")
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "scripts" / "agy_fleet_hook.py"
            fixture.parent.mkdir()
            fixture.write_text("# synthetic scope", encoding="utf-8")
            for role, mode, model in (
                ("coordinate", "orchestrator", "gemini-4-carbon"),
                ("main-orchestrator", "orchestrator", "gemini-4-carbon"),
                ("measure", "standalone", "gemini-4-hydrogen"),
                ("sub-dealer", "surgical-subdealer", "gemini-4-hydrogen"),
            ):
                receipt = subprocess.run(
                    [sys.executable, "-B", str(signal), "new", "--store", tmp, "--continuation",
                     "--from", "codex", "--to", "agy", "--from-task", f"synthetic-native-{role}",
                     "--kind", "codex-brief", "--summary", "Native fixture", "--notes", "Verify receipt",
                     "--files", "scripts/agy_fleet_hook.py", "--native-role", role, "--native-mode", mode],
                    capture_output=True, encoding="utf-8", check=True,
                )
                rendered = json.loads(receipt.stdout)
                saved = json.loads(Path(rendered["path"]).read_text(encoding="utf-8"))
                self.assertEqual(saved["nativeProfile"]["requestedModel"], model)
                self.assertNotIn("observedModel", saved["nativeProfile"])
                if mode == "orchestrator":
                    self.assertEqual(saved["nativeProfile"]["requestedExecutorModel"], "gemini-4-hydrogen")
                    self.assertEqual(saved["nativeProfile"]["requestedPlannerEffort"], "high")
                    paste = signal.with_name("orchestra_paste.py")
                    rendered = subprocess.run(
                        [sys.executable, "-B", str(paste), "--id", saved["id"], "--agent", "agy",
                         "--store", tmp, "--outdir", tmp, "--root", tmp, "--continuation"],
                        capture_output=True, encoding="utf-8", check=True,
                    )
                    paste_receipt = json.loads(rendered.stdout)
                    body = Path(paste_receipt["pasteFile"]).read_text(encoding="utf-8")
                    self.assertIn("gemini-4-hydrogen", body)
                    self.assertIsNone(paste_receipt["observedModel"])
                if role == "sub-dealer":
                    paste = signal.with_name("orchestra_paste.py")
                    args = (sys.executable, "-B", str(paste), "--agent", "agy", "--store", tmp,
                            "--outdir", tmp, "--root", tmp, "--continuation")
                    first = subprocess.run([*args, "--id", saved["id"]], capture_output=True, encoding="utf-8")
                    self.assertEqual(first.returncode, 0, first.stdout)
                    direct = subprocess.run(
                        [sys.executable, "-B", str(signal), "new", "--store", tmp, "--continuation",
                         "--from", "codex", "--to", "agy", "--from-task", "synthetic-direct-overlap",
                         "--kind", "codex-brief", "--summary", "Overlapping native fixture",
                         "--notes", "Verify scope before starting", "--files", "scripts/agy_fleet_hook.py",
                         "--native-role", "direct", "--native-mode", "standalone"],
                        capture_output=True, encoding="utf-8", check=True,
                    )
                    second = subprocess.run(
                        [*args, "--id", json.loads(direct.stdout)["id"], "--check-current"],
                        capture_output=True, encoding="utf-8",
                    )
                    self.assertEqual(second.returncode, 2)
                    self.assertEqual(json.loads(second.stdout)["reason"], "native-continuation-scope-busy")

    def test_short_excluded_model_aliases_cannot_render_as_planner_or_executor(self):
        for alias in ("Neon", "Neon High", "Neon Extra", "Neon (Extra)", "Gemini 4 Neon (Extra)"):
            for field in ("requestedModel", "requestedExecutorModel"):
                with self.subTest(alias=alias, field=field):
                    profile = {"role": "coordinate", "requestedModel": "gemini-4-carbon", field: alias}
                    signal = {"from": "codex", "nativeProfile": profile, "files": []}
                    with self.assertRaisesRegex(ValueError, "native-model-policy-excluded"):
                        check_native_scope(Path.cwd(), ".", signal)
        self.assertFalse(native_model_excluded("agy:neon-postgres"))
        self.assertFalse(native_model_excluded("agy:hydrogen-high"))

    def test_new_native_signal_holds_on_observed_shared_exhaustion(self):
        signal = Path(__file__).with_name("orchestra_signal.py")
        usage = json.dumps({"source": "official-usage", "sharedGeminiExhausted": True})
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run(
                [sys.executable, "-B", str(signal), "new", "--store", temp, "--continuation",
                 "--from", "codex", "--to", "agy", "--from-task", "exhaustion-fixture",
                 "--kind", "codex-brief", "--summary", "Native fixture", "--notes", "Verify receipt",
                 "--files", "scripts/agy_fleet_hook.py", "--native-role", "measure", "--native-mode", "standalone",
                 "--native-usage-json", usage, "--native-observed-now"],
                capture_output=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)["reason"], "native-gemini-policy-hold:shared_gemini_exhausted")
            self.assertFalse(list(Path(temp).rglob("*.json")))

    def test_new_native_signal_holds_on_picker_denial_for_hydrogen_effort_variant(self):
        signal = Path(__file__).with_name("orchestra_signal.py")
        usage = json.dumps({"source": "official-picker", "hydrogenAvailable": False})
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run(
                [sys.executable, "-B", str(signal), "new", "--store", temp, "--continuation",
                 "--from", "codex", "--to", "agy", "--from-task", "hydrogen-unavailable",
                 "--kind", "codex-brief", "--summary", "Native fixture", "--notes", "Verify receipt",
                 "--files", "scripts/agy_fleet_hook.py", "--native-role", "measure", "--native-mode", "standalone",
                 "--native-model", "gemini-4-hydrogen-high", "--native-usage-json", usage, "--native-observed-now"],
                capture_output=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)["reason"], "native-gemini-policy-hold:hydrogen_unavailable")
            self.assertFalse(list(Path(temp).rglob("*.json")))

    def test_historical_neon_signal_retained_but_does_not_issue_active_brief(self):
        signal = Path(__file__).with_name("orchestra_signal.py")
        with tempfile.TemporaryDirectory() as temp:
            args = ("--store", temp)
            created = subprocess.run(
                [sys.executable, "-B", str(signal), "new", *args, "--continuation",
                 "--from", "codex", "--to", "agy", "--from-task", "historical-neon",
                 "--kind", "codex-brief", "--summary", "Historical fixture", "--notes", "Read evidence",
                 "--files", "scripts/agy_fleet_hook.py", "--native-role", "coordinate",
                 "--native-mode", "orchestrator", "--native-model", "gemini-4-neon"],
                capture_output=True, encoding="utf-8", check=True,
            )
            receipt = json.loads(created.stdout)
            old_path = Path(receipt["path"])
            preimage = old_path.read_bytes()
            rendered = subprocess.run(
                [sys.executable, "-B", str(signal.with_name("orchestra_paste.py")),
                 "--id", receipt["id"], "--agent", "agy", *args,
                 "--outdir", temp, "--continuation"],
                capture_output=True, encoding="utf-8",
            )
            self.assertEqual(rendered.returncode, 2)
            self.assertEqual(json.loads(rendered.stdout)["reason"], "native-model-policy-excluded")
            self.assertEqual(old_path.read_bytes(), preimage)
            self.assertFalse(list(Path(temp).glob("PASTE_*.txt")))


class HistoricalCapabilityTests(unittest.TestCase):
    def test_excluded_models_removed_only_from_active_recommendations(self):
        now = datetime.now(timezone.utc).isoformat()
        by_id = TelemetryObservation(
            source_kind="agy", agent_id="agy:gemini-4-neon-extra-high", model="gemini-4-carbon",
            task_class="analysis_readonly", access="read-only", state="DONE",
            accepted=True, exec_sec=1, total_tokens=1, observed_at_utc=now,
        )
        by_model = TelemetryObservation(
            source_kind="agy", agent_id="agy:historic-alias", model="Gemini 4 Neon (High)",
            task_class="analysis_readonly", access="read-only", state="DONE",
            accepted=True, exec_sec=1, total_tokens=1, observed_at_utc=now,
        )
        addable = TelemetryObservation(
            source_kind="codex", agent_id="codex:postgres-adapter", model="neon-postgres",
            task_class="analysis_readonly", access="read-only", state="DONE",
            accepted=True, exec_sec=300, total_tokens=100, observed_at_utc=now,
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "capability.json"
            store = CapabilityStore(path)
            for _ in range(10):
                for row in (by_id, by_model, addable):
                    store.record_outcome(row, save=False)
            store.save()
            preimage = path.read_bytes()
            profiles = _load_profiles_map(path, "swe-2-1-max")
            self.assertIn("agy:gemini-4-carbon-high", profiles)
            self.assertIn("agy:gemini-4-hydrogen-xhigh", profiles)
            self.assertIn(addable.agent_id, profiles)
            self.assertNotIn(by_id.agent_id, profiles)
            self.assertNotIn(by_model.agent_id, profiles)
            stages = enhance_fleet_validation(
                [{"worker": "fixture", "access": "read-only"}], store_path=path
            )["party_plans"]
            self.assertNotIn(by_id.agent_id, json.dumps(stages))
            self.assertNotIn(by_model.agent_id, json.dumps(stages))
            self.assertEqual(path.read_bytes(), preimage)
        history = [by_id, by_model, by_id, addable, addable, addable]
        note = next(p for p in emit_capability_prescriptions(history) if p["kind"] == "shared_memory_note")
        self.assertEqual(note["proposal"]["topAgent"], addable.agent_id)
        self.assertNotIn(by_id.agent_id, json.dumps(note))
        self.assertFalse(any(
            p["kind"] == "shared_memory_note" for p in emit_capability_prescriptions([by_id] * 3)
        ))


if __name__ == "__main__":
    unittest.main()
