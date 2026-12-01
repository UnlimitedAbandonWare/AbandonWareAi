import json
import subprocess
from runner_fixture import ROOT, RunnerCase


class CodexContractTests(RunnerCase):
    def test_supported_effort_is_forwarded_exactly(self):
        for effort in ("low", "medium", "high", "xhigh", "max", "ultra"):
            with self.subTest(effort=effort):
                result, _, meta = self.invoke(effort, ("--model", "gpt-6.1-sol", "--effort", effort))
                self.assertEqual(result.returncode, 0)
                args = meta["args"]
                overrides = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-c", "--config")]
                self.assertEqual(overrides, [f'model_reasoning_effort="{effort}"'])
                self.assertEqual(meta["requestedEffort"], effort)
                self.assertEqual(meta["forwardedEffort"], effort)
                self.assertIsNone(meta["observedEffort"])
                self.assertEqual(meta["requestedModel"], "gpt-6.1-sol")
                self.assertEqual(meta["forwardedModel"], "gpt-6.1-sol")
                self.assertIsNone(meta["observedModel"])

    def test_unsupported_effort_is_not_claimed_or_substituted(self):
        result = subprocess.run(self.command(extra=("--model", "gpt-6.1-sol", "--effort", "turbo")),
            cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bad --effort", result.stderr)
        self.assertFalse((self.base / "run artifacts").exists(), "no CLI invocation on invalid effort")

    def test_missing_effort_is_not_invented_as_observed(self):
        result, _, meta = self.invoke()
        self.assertEqual(result.returncode, 0)
        self.assertIsNone(meta["requestedEffort"])
        self.assertIsNone(meta["forwardedEffort"])
        self.assertIsNone(meta["observedEffort"])
        self.assertFalse(any("model_reasoning_effort" in a for a in meta["args"]))

    def resume_call(self, target="11111111-1111-4111-8111-111111111111", scenario=None, extra=()):
        return self.invoke(extra=("--conversation", target, "--continue", *extra), threadId=target,
                           **({"scenario": scenario} if scenario else {}))

    def test_resume_uses_explicit_target_and_preserves_identity(self):
        for digit in "123":
            target = f"{digit * 8}-{digit * 4}-4{digit * 3}-8{digit * 3}-{digit * 12}"
            with self.subTest(target=target):
                result, _, meta = self.resume_call(target)
                self.assertEqual(result.returncode, 0)
                self.assertIn("resume", meta["args"], "explicit target must reach the resume subcommand")
                i = meta["args"].index("resume")
                self.assertEqual(meta["args"][i:], ["resume", target, "-"])
                self.assertNotIn("--last", meta["args"])
                self.assertEqual(meta["requestedThreadId"], target)
                self.assertTrue(meta["resumeRequested"])
                self.assertTrue(meta["resumeAttempted"])
                self.assertEqual(meta["observedThreadId"], target)
                self.assertEqual(meta["turnStatus"], "completed")
                self.assertTrue(meta["resumeConfirmed"])
                self.assertTrue(meta["resume"])
        # An explicit conversation alone is also an exact-target resume intent.
        result, _, meta = self.invoke(extra=("--conversation", target), threadId=target)
        self.assertEqual(result.returncode, 0)
        self.assertTrue(meta["resumeConfirmed"])

    def test_continue_without_target_never_selects_last(self):
        for extra in (("--continue",), ("--conversation", "--last", "--continue")):
            with self.subTest(extra=extra):
                result = subprocess.run(self.command(extra=extra), cwd=ROOT, env=self.env,
                                        capture_output=True, text=True, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.base / "run artifacts").exists())

    def test_jsonl_receipt_requires_matching_thread_event(self):
        for scenario, confirmed, reason in ((None, True, "completed"), ("mismatch", False, "thread-mismatch"),
                ("empty", False, "missing-thread-event"), ("malformed", False, "invalid-jsonl"),
                ("missing", False, "missing-thread-event"),
                ("incomplete-last-turn", False, "missing-turn-completion"),
                ("reverse-events", False, "invalid-event-order")):
            with self.subTest(scenario=scenario):
                result, directory, meta = self.resume_call(scenario=scenario)
                self.assertEqual(result.returncode, 0 if confirmed else 1)
                self.assertEqual(meta['runnerExit'], result.returncode)
                self.assertEqual(meta['exit'], 0)
                self.assertIn("resumeConfirmed", meta, "request metadata alone must not imply confirmation")
                self.assertEqual(meta["resumeConfirmed"], confirmed)
                self.assertEqual(meta["resume"], confirmed)
                self.assertEqual(meta["receiptReason"], reason)
                raw = (directory / meta["stdoutFile"]).read_text()
                if scenario == "malformed":
                    self.assertTrue(raw.startswith("not-json\n"))
                elif scenario == "reverse-events":
                    self.assertEqual(len(raw.splitlines()), 2)
                elif scenario != "empty":
                    self.assertGreaterEqual(len(raw.splitlines()), 3)

    def test_timeout_failure_or_missing_event_is_not_success(self):
        for scenario, reason in (("timeout", "timeout"), ("failed", "turn-failed"),
                ("nonzero", "nonzero-exit"), ("missing", "missing-thread-event"),
                ("spawn-error", "resume-capability-unverified")):
            with self.subTest(scenario=scenario):
                if scenario == "spawn-error":
                    self.env["CODEX_EXE"] = str(self.base / "missing.exe")
                result, _, meta = self.resume_call(scenario=scenario,
                    # Let local help finish so this case still exercises the
                    # generation timeout, separately from a help timeout.
                    extra=("--timeout", "500ms") if scenario == "timeout" else ())
                self.assertIn("resumeConfirmed", meta, "failures need an explicit confirmation verdict")
                self.assertFalse(meta["resumeConfirmed"])
                self.assertFalse(meta["resume"])
                self.assertEqual(meta["receiptReason"], reason)
                if scenario == "spawn-error":
                    self.assertEqual(meta["resolvedExe"], self.env["CODEX_EXE"])
                    self.assertIsNone(meta["forwardedEffort"])
                    self.assertFalse(meta["resumeAttempted"])
                    self.assertIsNone(meta["exit"])
                    self.assertEqual(meta["exitKind"], "capability-error")
                    self.assertEqual(meta["resumeCapability"]["reasonCode"], "version-unavailable")
                if scenario == "timeout":
                    self.assertTrue(meta["resumeAttempted"])
                    self.assertEqual(meta["resumeCapability"]["status"], "supported")
                self.assertNotEqual(meta["turnStatus"], "completed" if scenario in ("timeout", "failed", "spawn-error") else "impossible")
                self.assertNotEqual(result.returncode, 0)
