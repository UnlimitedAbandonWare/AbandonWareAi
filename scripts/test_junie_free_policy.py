"""Offline tests for Junie Lite admission and CLI result handling."""

import json
import unittest
from datetime import datetime, timezone

if __package__:
    from . import junie_free_policy as policy
else:
    import junie_free_policy as policy


BEFORE_RECHECK = datetime(2026, 12, 1, tzinfo=timezone.utc)


class FreeTierPolicyTests(unittest.TestCase):
    def check(self, **kwargs):
        return policy.check_free_tier_policy(**{"env": {}, "now": BEFORE_RECHECK, **kwargs})

    def test_default_admission_resolves_to_explicit_lite_without_model_claim(self):
        result = self.check()
        self.assertTrue(result["ok"])
        self.assertEqual(result["tier"], "junie-lite")
        self.assertEqual(result["modelArg"], "junie-lite")
        self.assertIsNone(result["observedModel"])
        self.assertIs(result["paidFallbackBlocked"], True)
        self.assertEqual(result["policyRecheckKst"], "2026-12-31T23:59:59+09:00")

    def test_all_non_lite_model_ids_are_denied(self):
        for model in ("gpt-luna", "gpt-6.1-terra", "mix.lite", "future-model", "junie-lite "):
            with self.subTest(model=model):
                self.assertFalse(self.check(model_arg=model)["ok"])
                self.assertFalse(self.check(requested_tier=model)["ok"])

    def test_environment_detection_and_sanitization_are_case_insensitive(self):
        env = {
            "Path": "fixture-bin",
            "junie_api_key": "fixture-auth",
            "JUNIE_OPENAI_API_KEY": "fixture-byok",
            "JUNIE_LITELLM_URL": "fixture-endpoint",
            "Junie_Model": "gpt-6.1-terra",
            "JUNIE_CONFIG_LOCATION": "fixture-config",
            "JUNIE_EFFORT": "max",
        }
        self.assertFalse(self.check(env=env)["ok"])
        clean = policy.sanitized_junie_env(env)
        self.assertEqual(clean, {"Path": "fixture-bin", "JUNIE_EFFORT": "max"})
        self.assertTrue(self.check(env=clean)["ok"])
        self.assertEqual(env["junie_api_key"], "fixture-auth")
        self.assertEqual(policy.sanitized_junie_env({}), {})

    def test_blocked_args_cannot_add_auth_or_override_the_lite_model(self):
        cases = (
            ("--auth", "fixture-auth"), ("--AUTH=fixture-auth",), ("-a", "fixture-auth"),
            ("-a=fixture-auth",), ("-afixture-auth",), ("--auth-license=fixture-auth",),
            ("--provider=litellm",), ("--openrouter-api-key=fixture-byok",),
            ("--litellm-url", "fixture-endpoint"), ("--config-location=fixture-config",),
            ("--model-location=fixture-model-directory",), ("--agent=fixture-custom-agent",),
            ("--trust-project",), ("--model-default-locations=true",),
            ("--agent-default-location=true",), ("--config-default-locations=true",),
            ("--project=C:/other",), ("-p", "C:/other"),
            ("--model", "gpt-luna"), ("--model=junie-lite", "--model=sonnet"),
            ("--model",), ("--model=",), ("--",),
        )
        for args in cases:
            with self.subTest(args=args):
                result = self.check(extra_args=args)
                self.assertFalse(result["ok"])
                self.assertNotIn("fixture-", json.dumps(result))

    def test_lite_override_and_unrelated_args_are_allowed(self):
        self.assertTrue(self.check(extra_args=("--model", "junie-lite"))["ok"])
        self.assertTrue(self.check(extra_args=("--model=junie-lite",))["ok"])
        self.assertTrue(self.check(extra_args=("--output-format", "json", "--skip-update-check"))["ok"])

    def test_check_does_not_echo_rejected_input(self):
        result = self.check(requested_tier="fixture-sensitive-tier", model_arg="fixture-sensitive-model")
        self.assertFalse(result["ok"])
        self.assertNotIn("fixture-sensitive-", json.dumps(result))

    def test_end_of_window_uses_offset_and_override_only_skips_the_date_gate(self):
        last_second = datetime(2026, 12, 31, 14, 59, 59, tzinfo=timezone.utc)
        next_day = datetime(2026, 12, 31, 15, 0, 0, tzinfo=timezone.utc)
        self.assertTrue(self.check(now=last_second)["ok"])
        self.assertFalse(self.check(now=next_day)["ok"])
        self.assertTrue(self.check(now=next_day, allow_after_expiry=True)["ok"])
        self.assertFalse(self.check(now=next_day, allow_after_expiry=True, model_arg="sonnet")["ok"])
        self.assertFalse(self.check(now=last_second.replace(tzinfo=None))["ok"])


class OutcomeTests(unittest.TestCase):
    def assert_outcome(self, expected, *args, retry_safe=False, billing_risk=False, **kwargs):
        result = policy.classify_junie_outcome(*args, **kwargs)
        self.assertEqual(result["outcome"], expected)
        self.assertIs(result["retrySafe"], retry_safe)
        self.assertIs(result["billingRisk"], billing_risk)
        self.assertTrue(result["summaryReason"])
        return result

    def test_exit_zero_with_structured_auth_error_is_a_hard_stop(self):
        error = json.dumps({"errors": ["Cannot find authorization"]})
        self.assert_outcome("AUTH_REQUIRED", 0, error, "")

    def test_structured_document_and_stderr_both_contribute(self):
        for code, outcome in ((401, "AUTH_FAILED_401"), (403, "ACCESS_DENIED_403"),
                              (429, "RATE_LIMITED_429")):
            with self.subTest(code=code):
                self.assert_outcome(outcome, 0, "", "", {"errors": [{"statusCode": code}]})
                self.assert_outcome(outcome, 1, "", f"HTTP status {code}")
        self.assert_outcome("RATE_LIMITED_429", 0, "", "HTTP 429", {"errors": []})

    def test_secondary_json_document_cannot_hide_stdout_errors(self):
        error = json.dumps({"errors": ["Cannot find authorization"]})
        self.assert_outcome("AUTH_REQUIRED", 0, error, "", {"errors": []})

    def test_capacity_and_headless_auth_failures_stop_without_retry(self):
        self.assert_outcome("CAPACITY_EXHAUSTED", 0, '{"errors":["model capacity limit reached"]}', "")
        self.assert_outcome("CAPACITY_EXHAUSTED", 1, "", "HTTP 429: Junie Lite capacity exhausted")
        self.assert_outcome(
            "HEADLESS_FREE_AUTH_UNSUPPORTED", 1, "", "JetBrains account auth is not supported in headless mode"
        )
        self.assert_outcome("HEADLESS_FREE_AUTH_UNSUPPORTED", 1, "", "Headless mode requires a Junie API key")
        self.assert_outcome("HEADLESS_FREE_AUTH_UNSUPPORTED", 0, "", "",
                            {"errorCode": "HEADLESS_FREE_AUTH_UNSUPPORTED"})

    def test_timeout_is_distinct_but_never_overrides_a_hard_stop(self):
        self.assert_outcome("TIMEOUT", None, "", "", retry_safe=True)
        self.assert_outcome("TIMEOUT", 1, "", "Operation timed out", retry_safe=True)
        self.assert_outcome("ACCESS_DENIED_403", 124, "", "HTTP 403 Forbidden")

    def test_unknown_errors_fail_and_summary_omits_raw_diagnostics(self):
        result = self.assert_outcome("EXECUTION_FAILED", 0, "", "", {"errors": ["fixture-private-message"]})
        self.assertNotIn("fixture-private-message", json.dumps(result))
        self.assert_outcome("EXECUTION_FAILED", 2, "", "")

    def test_billing_evidence_fails_a_nominal_success(self):
        self.assert_outcome("EXECUTION_FAILED", 0, "", "", {"cost": 0.01}, billing_risk=True)
        self.assert_outcome("EXECUTION_FAILED", 0, "", "", {"paidFallback": True}, billing_risk=True)

    def test_success_payload_text_does_not_become_a_transport_error(self):
        document = {"errors": [], "result": "Document HTTP 429 and auth failures", "usage": {"cost": 0}}
        self.assert_outcome("OK", 0, json.dumps(document), "")


class RedactionTests(unittest.TestCase):
    def test_junie_cli_secrets_and_token_are_masked(self):
        raw = (
            'junie --auth="fixture one" -a=fixture-two --google-api-key fixture-three '
            '--litellm-url https://fixture-endpoint.example -afixture-four perm-synthetic-example\n'
            'JUNIE_AUTH_LICENSE=fixture-five\nAuthorization: Bearer fixture-six\n'
            'https://fixture-user:fixture-pass@example.test/keep'
        )
        clean = policy.redact_junie_text(raw)
        for marker in ("fixture", "perm-synthetic-example"):
            self.assertNotIn(marker, clean)
        self.assertIn("--google-api-key", clean)
        self.assertIn("example.test/keep", clean)

    def test_json_redaction_preserves_structure_and_diagnostic(self):
        raw = json.dumps({"JUNIE_API_KEY": 'fixture "quoted" value', "token": "fixture-two",
                          "authorization": "Basic fixture-three", "error": "Cannot find authorization"})
        self.assertEqual(
            json.loads(policy.redact_junie_text(raw)),
            {"JUNIE_API_KEY": "[REDACTED]", "token": "[REDACTED]",
             "authorization": "[REDACTED]", "error": "Cannot find authorization"},
        )

    def test_inline_authorization_masks_scheme_and_credential(self):
        for scheme in ("Bearer", "Basic"):
            with self.subTest(scheme=scheme):
                raw = f"request failed (Authorization: {scheme} fixture-inline-header)"
                self.assertEqual(policy.redact_junie_text(raw), "request failed (Authorization: [REDACTED])")

    def test_non_secret_diagnostic_remains_readable(self):
        self.assertEqual(policy.redact_junie_text("HTTP 429: capacity exhausted"), "HTTP 429: capacity exhausted")
        self.assertEqual(policy.redact_junie_text(""), "")


class LlmUsageTelemetryTests(unittest.TestCase):
    def test_llm_usage_free_tier_succeeds_and_extracts_telemetry(self):
        doc = {
            "sessionId": "session-261202-095236-16j9",
            "result": "READY",
            "changes": [],
            "llmUsage": [{
                "model": "junie-lite/gpt-6-luna",
                "calls": 8,
                "cost": 0.0,
                "inputTokens": 2503,
                "outputTokens": 950,
            }],
        }
        res = policy.classify_junie_outcome(0, json.dumps(doc), "", doc)
        self.assertEqual(res["outcome"], "OK")
        self.assertFalse(res["billingRisk"])
        tel = policy.extract_junie_telemetry(doc)
        self.assertEqual(tel["sessionId"], "session-261202-095236-16j9")
        self.assertEqual(tel["observedModels"], ["junie-lite/gpt-6-luna"])
        self.assertEqual(tel["totalCost"], 0.0)
        self.assertEqual(tel["calls"], 8)
        self.assertEqual(tel["inputTokens"], 2503)
        self.assertEqual(tel["outputTokens"], 950)

    def test_llm_usage_positive_cost_or_non_lite_model_flags_billing_risk(self):
        paid_cost = {"result": "READY", "llmUsage": [{"model": "junie-lite/gpt-6-luna", "cost": 0.02}]}
        res1 = policy.classify_junie_outcome(0, "", "", paid_cost)
        self.assertTrue(res1["billingRisk"])
        self.assertEqual(res1["outcome"], "EXECUTION_FAILED")
        self.assertFalse(res1["retrySafe"])

        paid_model = {"result": "READY", "llmUsage": [{"model": "claude-sonnet-5", "cost": 0.0}]}
        res2 = policy.classify_junie_outcome(0, "", "", paid_model)
        self.assertTrue(res2["billingRisk"])
        self.assertEqual(res2["outcome"], "EXECUTION_FAILED")
        self.assertFalse(res2["retrySafe"])

    def test_clean_json_doc_ignores_prose_forbidden_or_403_in_stdout(self):
        doc = {
            "sessionId": "session-261202-100817-1pqj",
            "result": "Forbidden operations per AGENTS.md listed; no 403 error occurred.",
            "llmUsage": [{"model": "junie-lite/gpt-6-luna", "calls": 20, "cost": 0.0}],
        }
        res = policy.classify_junie_outcome(
            0,
            "Authenticated successfully\n- Forbidden operations: push, pull\n",
            "Junie 26.11.4 (pid=123): log file: C:\\Users\\test\\.junie\\logs\\a.log",
            doc,
        )
        self.assertEqual(res["outcome"], "OK")
        self.assertFalse(res["billingRisk"])

    def test_strict_lite_prefix_and_missing_telemetry_and_byok_config_fail_closed(self):
        import tempfile
        from pathlib import Path

        self.assertTrue(policy.is_allowed_junie_lite_model("junie-lite"))
        self.assertTrue(policy.is_allowed_junie_lite_model("junie-lite/gpt-6-luna"))
        for bad_model in ("junie-lite-unapproved", "junie-lite-pro", "gpt-6.1-terra", ""):
            self.assertFalse(policy.is_allowed_junie_lite_model(bad_model))

        unapproved_usage = {"result": "READY", "llmUsage": [{"model": "junie-lite-unapproved", "cost": 0.0}]}
        r_unapp = policy.classify_junie_outcome(0, "", "", unapproved_usage)
        self.assertTrue(r_unapp["billingRisk"])
        self.assertEqual(r_unapp["outcome"], "EXECUTION_FAILED")
        self.assertFalse(policy.validate_junie_execution_telemetry(unapproved_usage)["ok"])

        top_paid = {"result": "READY", "model": "gpt-6.1-terra", "llmUsage": [{"model": "junie-lite", "cost": 0.0}]}
        self.assertTrue(policy.classify_junie_outcome(0, "", "", top_paid)["billingRisk"])

        missing_usage = {"result": "READY", "sessionId": "s-1"}
        tel_missing = policy.validate_junie_execution_telemetry(missing_usage)
        self.assertFalse(tel_missing["ok"])
        self.assertEqual(tel_missing["reason"], "missing_usage_telemetry")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            (home / ".junie").mkdir(parents=True)
            (root / ".junie").mkdir(parents=True)
            self.assertTrue(policy.check_junie_config_files(project=root, user_home=home)["ok"])
            (home / ".junie/config.json").write_text(json.dumps({"provider": "openai", "apiKey": "sk-test"}), encoding="utf-8")
            bad_cfg = policy.check_junie_config_files(project=root, user_home=home)
            self.assertFalse(bad_cfg["ok"])
            self.assertEqual(bad_cfg["reason"], "blocked_junie_config_byok")

        # Strict per-entry cost & expired project recheck checks (SOL #1 v2 findings).
        for bad_usage_doc in (
            {"result": "READY", "llmUsage": [{"model": "junie-lite"}]},
            {"result": "READY", "llmUsage": [{"model": "junie-lite", "cost": "unknown"}]},
            {"result": "READY", "llmUsage": [{"model": "junie-lite", "cost": "NaN"}]},
            {"result": "READY", "llmUsage": [{"model": "junie-lite", "cost": True}]},
            {"result": "READY", "llmUsage": [{"model": "junie-lite", "cost": 0.0}, {"cost": 0.0}]},
        ):
            with self.subTest(bad_usage_doc=bad_usage_doc):
                res_bad = policy.classify_junie_outcome(0, "", "", bad_usage_doc)
                self.assertTrue(res_bad["billingRisk"])
                self.assertEqual(res_bad["outcome"], "EXECUTION_FAILED")
                tel_bad = policy.validate_junie_execution_telemetry(bad_usage_doc)
                self.assertFalse(tel_bad["ok"])
                self.assertTrue(tel_bad["billingRisk"])

        expired_pol = policy.check_free_tier_policy(
            env={},
            now=BEFORE_RECHECK,
            policy_recheck_kst="2020-01-01T00:00:00+09:00",
        )
        self.assertFalse(expired_pol["ok"])
        self.assertEqual(expired_pol["reason"], "policy_recheck_required")

        # Raw 1e-400 JSON float underflow MUST NOT pass as zero cost!
        raw_tiny = '{"result":"READY","llmUsage":[{"model":"junie-lite","cost":1e-400}]}'
        res_tiny = policy.classify_junie_outcome(0, raw_tiny, "")
        self.assertTrue(res_tiny["billingRisk"])
        self.assertEqual(res_tiny["outcome"], "EXECUTION_FAILED")

        # Duplicate JSON keys, case-variant cost keys, and conflicting JSON stdout MUST fail closed!
        dup_cost = '{"result":"READY","llmUsage":[{"model":"junie-lite","cost":1e-400,"cost":0.0}]}'
        res_dup_cost = policy.classify_junie_outcome(0, dup_cost, "")
        self.assertTrue(res_dup_cost["billingRisk"])
        self.assertEqual(res_dup_cost["outcome"], "EXECUTION_FAILED")

        dup_model = '{"result":"READY","llmUsage":[{"model":"gpt-6.1-terra","model":"junie-lite","cost":0.0}]}'
        res_dup_model = policy.classify_junie_outcome(0, dup_model, "")
        self.assertTrue(res_dup_model["billingRisk"])
        self.assertEqual(res_dup_model["outcome"], "EXECUTION_FAILED")

        case_cost = '{"result":"READY","usage":{"totalcost":1e-400},"llmUsage":[{"model":"junie-lite","cost":0.0}]}'
        res_case_cost = policy.classify_junie_outcome(0, case_cost, "")
        self.assertTrue(res_case_cost["billingRisk"])
        self.assertEqual(res_case_cost["outcome"], "EXECUTION_FAILED")

        clean_doc = {"result": "READY", "llmUsage": [{"model": "junie-lite/gpt-6-luna", "cost": 0.0}]}
        for bad_stdout in (
            '{"usage":{"totalCost":1e-400}}',
            'Status line\n{"usage":{"totalCost":1e-400}}\n',
            "It's ready!\n{\n  \"usage\": {\n    \"totalCost\": 1e-400\n  }\n}\n",
            "{usage:{totalcost:1e-400}}",
        ):
            res_conflict = policy.classify_junie_outcome(0, bad_stdout, "", clean_doc)
            self.assertTrue(res_conflict["billingRisk"])
            self.assertEqual(res_conflict["outcome"], "EXECUTION_FAILED")

        res_is_err = policy.classify_junie_outcome(0, '{"is_error":true}', "", clean_doc)
        self.assertFalse(res_is_err["billingRisk"])
        self.assertEqual(res_is_err["outcome"], "EXECUTION_FAILED")

        res_unclosed_403 = policy.classify_junie_outcome(0, '{"errors":{"cause":{"code":403}}, BROKEN', "", clean_doc)
        self.assertFalse(res_unclosed_403["billingRisk"])
        self.assertEqual(res_unclosed_403["outcome"], "ACCESS_DENIED_403")

        res_unclosed_cost = policy.classify_junie_outcome(0, '{"usage":{"totalCost":{}}, BROKEN', "", clean_doc)
        self.assertTrue(res_unclosed_cost["billingRisk"])
        self.assertEqual(res_unclosed_cost["outcome"], "EXECUTION_FAILED")

        for mal_403 in (
            '{"errors":{"cause":{"code":403}}, BROKEN}',
            '{errors:{cause:{code:403}}}',
        ):
            res_mal_403 = policy.classify_junie_outcome(0, mal_403, "", clean_doc)
            self.assertFalse(res_mal_403["billingRisk"])
            self.assertEqual(res_mal_403["outcome"], "ACCESS_DENIED_403")

        for mal_risk in (
            '{"model":"fixture-paid", BROKEN}',
            '{"model":"junie-lite","model":"junie-lite", BROKEN',
        ):
            res_mal_risk = policy.classify_junie_outcome(0, mal_risk, "", clean_doc)
            self.assertTrue(res_mal_risk["billingRisk"])
            self.assertEqual(res_mal_risk["outcome"], "EXECUTION_FAILED")


if __name__ == "__main__":
    unittest.main()
