"""Secret-free preparation contract; no credential or network fixtures."""
import copy
import hashlib
import importlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

NOW = 1800000000


def generation():
    root = Path(__file__).resolve().parents[1]
    return hashlib.sha256((root / "scripts/dot_tool_pick.py").read_bytes()
                          + (root / "scripts/chatgpt_oauth_flow.py").read_bytes()).hexdigest()


def fixture():
    request = {"tool": "oauth-check", "provider": "chatgpt_oauth",
               "account": "a" * 64, "session": "b" * 64,
               "generation": generation(), "scopes": ["resource.invoke"],
               "model": "gpt-6.1-sol", "mode": "chat"}
    proof = {"binding": copy.deepcopy(request), "status": "valid",
             "proofKind": "session_validated", "checkedAt": NOW - 10,
             "expiresAt": NOW + 3600, "httpStatus": None}
    return {"request": request, "evidence": proof}


def route(*_):
    return {"intent": "oauth-check", "verifiedExisting": True,
            "generation": generation(),
            "executionStatus": "NOT_RUN",
            "primaryCommand": "python -B scripts/chatgpt_oauth_flow.py status"}


class PreparationTest(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module("engine_preparation")
        self.item = fixture()

    def run_item(self, item=None):
        return self.module.prepare_many([item or self.item], NOW, route)["decisions"][0]

    def test_fresh_proof_reuses_session_without_auth_action(self):
        got = self.run_item()
        self.assertEqual((got["state"], got["nextAction"]),
                         ("READY", "reuse_existing_session"))
        self.assertFalse(got["executionAuthorized"])
        self.assertEqual(got["executionStatus"], "NOT_RUN")

    def test_missing_evidence_never_becomes_ready_from_installed_files(self):
        self.item["evidence"] = None
        got = self.run_item()
        self.assertEqual((got["state"], got["reason"]), ("UNKNOWN", "proof_missing"))

    def test_every_binding_dimension_must_match(self):
        alternatives = {"tool": "devin-dispatch", "provider": "other_provider",
                        "account": "d" * 64, "session": "d" * 64,
                        "generation": "d" * 64, "scopes": ["extra.scope"],
                        "model": "qwen3.5:9b", "mode": "rag"}
        for field, value in alternatives.items():
            with self.subTest(field=field):
                item = copy.deepcopy(self.item)
                item["evidence"]["binding"][field] = value
                self.assertEqual(self.run_item(item)["reason"], "binding_mismatch")

    def test_scope_order_is_not_a_different_permission(self):
        self.item["request"]["scopes"] = ["profile", "resource.invoke"]
        self.item["evidence"]["binding"]["scopes"] = ["resource.invoke", "profile"]
        self.assertEqual(self.run_item()["state"], "READY")

    def test_selected_model_without_proof_is_unknown(self):
        self.item["evidence"]["proofKind"] = "selection_only"
        self.assertEqual(self.run_item()["reason"], "proof_not_validated")

    def test_expired_and_soon_expiring_proof_need_authorized_renewal(self):
        for expiry in [NOW - 1, NOW, NOW + 30]:
            with self.subTest(expiry=expiry):
                self.item["evidence"]["expiresAt"] = expiry
                got = self.run_item()
                self.assertEqual(got["state"], "EXPIRED")
                self.assertEqual(got["nextAction"], "await_authorized_renewal")

    def test_stale_future_and_invalid_times_fail_closed(self):
        for checked in [NOW - 301, NOW + 1, True, "yesterday", float("nan")]:
            with self.subTest(checked=checked):
                self.item["evidence"]["checkedAt"] = checked
                self.assertEqual(self.run_item()["state"], "UNKNOWN")

    def test_http_denials_never_retry_even_if_status_is_valid(self):
        for status in [401, 403, 429]:
            with self.subTest(status=status):
                self.item["evidence"]["httpStatus"] = status
                got = self.run_item()
                self.assertEqual((got["state"], got["nextAction"]),
                                 ("BLOCKED", "stop_no_retry"))

    def test_redirect_or_informational_http_is_not_session_success(self):
        for status in [100, 301, 302, 307, 399]:
            with self.subTest(status=status):
                self.item["evidence"]["httpStatus"] = status
                self.assertEqual(self.run_item()["state"], "UNKNOWN")

    def test_explicit_consent_is_a_distinct_state(self):
        self.item["evidence"]["status"] = "needs_consent"
        got = self.run_item()
        self.assertEqual((got["state"], got["nextAction"]),
                         ("NEEDS_CONSENT", "await_explicit_consent"))

    def test_explicit_blocked_unknown_and_expired_remain_nonready(self):
        for status in ["blocked", "unknown", "expired", "invented"]:
            with self.subTest(status=status):
                self.item["evidence"]["status"] = status
                self.assertNotEqual(self.run_item()["state"], "READY")

    def test_unexpected_or_sensitive_fields_are_rejected_without_echo(self):
        marker = "SYNTHETIC_PRIVATE_MARKER"
        for where in ["request", "evidence", "item", "binding"]:
            with self.subTest(where=where):
                item = copy.deepcopy(self.item)
                target = item if where == "item" else (
                    item["evidence"]["binding"] if where == "binding" else item[where])
                target["authorization"] = marker
                got = self.run_item(item)
                self.assertEqual(got["state"], "UNKNOWN")
                self.assertNotIn(marker, json.dumps(got))
                self.assertNotIn("authorization", json.dumps(got))

    def test_exact_batch_duplicates_share_one_preparation(self):
        calls = []
        def counted(*args):
            calls.append(args)
            return route()
        got = self.module.prepare_many([copy.deepcopy(self.item) for _ in range(20)], NOW, counted)
        self.assertEqual(len(calls), 1)
        self.assertEqual(got["evaluationCount"], 1)
        self.assertEqual(got["reusedDecisions"], 19)
        self.assertEqual(len(got["decisions"]), 20)

    def test_different_generation_cannot_hit_duplicate_cache(self):
        other = copy.deepcopy(self.item)
        other["request"]["generation"] = "d" * 64
        got = self.module.prepare_many([self.item, other], NOW, route)
        self.assertEqual(got["evaluationCount"], 2)
        self.assertEqual(got["decisions"][1]["state"], "UNKNOWN")

    def test_unavailable_route_is_blocked(self):
        got = self.module.prepare_many([self.item], NOW,
                                       lambda _: {**route(), "verifiedExisting": False})
        self.assertEqual(got["decisions"][0]["reason"], "route_unavailable")

    def test_changed_source_generation_invalidates_fresh_proof(self):
        got = self.module.prepare_many([self.item], NOW,
                                       lambda _: {**route(), "generation": "e" * 64})
        self.assertEqual(got["decisions"][0]["reason"], "route_generation_mismatch")

    def test_route_read_failure_stays_unknown_without_exception_text(self):
        def unavailable(_):
            raise OSError("SYNTHETIC_PRIVATE_MARKER")
        got = self.module.prepare_many([self.item], NOW, unavailable)
        self.assertEqual(got["decisions"][0]["state"], "UNKNOWN")
        self.assertNotIn("SYNTHETIC_PRIVATE_MARKER", json.dumps(got))

    def test_invalid_nonfinite_item_is_not_counted_as_reuse(self):
        self.item["evidence"]["checkedAt"] = float("nan")
        got = self.module.prepare_many([self.item], NOW, route)
        self.assertEqual((got["evaluationCount"], got["reusedDecisions"]), (1, 0))

    def test_real_selector_adapter_does_not_execute_commands(self):
        with patch("subprocess.run", side_effect=AssertionError("no process calls")), \
             patch("socket.socket", side_effect=AssertionError("no network")):
            got = self.module.prepare_many([self.item], NOW)
        self.assertEqual(got["decisions"][0]["state"], "READY")

    def test_cli_rejects_malformed_input_without_echo(self):
        with patch.object(sys, "stdin", io.StringIO('{"authorization":"SYNTHETIC_PRIVATE_MARKER"}')), \
             patch.object(sys, "stdout", new_callable=io.StringIO) as out:
            exit_code = self.module.main([])
        self.assertEqual(exit_code, 2)
        self.assertNotIn("SYNTHETIC_PRIVATE_MARKER", out.getvalue())

    def test_selector_runtime_error_cli_returns_unknown_without_raw_output(self):
        marker = "SYNTHETIC_ROUTE_ERROR_MARKER"
        with patch.object(self.module.dot_tool_pick, "pick", side_effect=RuntimeError(marker)), \
             patch.object(sys, "stdin", io.StringIO(json.dumps({"items": [self.item]}))), \
             patch.object(sys, "stdout", new_callable=io.StringIO) as out, \
             patch.object(sys, "stderr", new_callable=io.StringIO) as err, \
             patch("socket.socket", side_effect=AssertionError("no network")), \
             patch("subprocess.run", side_effect=AssertionError("no child")):
            exit_code = self.module.main(["--now", str(NOW)])
        self.assertEqual(exit_code, 3)
        decision = json.loads(out.getvalue())["decisions"][0]
        self.assertEqual((decision["state"], decision["reason"]),
                         ("UNKNOWN", "route_metadata_unavailable"))
        self.assertFalse(decision["executionAuthorized"])
        self.assertNotIn(marker, out.getvalue() + err.getvalue())
        self.assertNotIn("Traceback", out.getvalue() + err.getvalue())
        self.assertEqual(err.getvalue(), "")

    def test_selector_runtime_error_real_child_cli_has_no_traceback(self):
        code = '''
import sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import engine_preparation as engine
with patch.object(engine.dot_tool_pick, "pick", side_effect=RuntimeError("SYNTHETIC_ROUTE_ERROR_MARKER")), patch("socket.socket", side_effect=AssertionError("no network")), patch("subprocess.run", side_effect=AssertionError("no engine child")):
    sys.exit(engine.main(["--now", "1800000000"]))
'''
        child = subprocess.run([sys.executable, "-B", "-c", code, str(Path(__file__).parent)],
                               input=json.dumps({"items": [self.item]}),
                               capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertNotIn("SYNTHETIC_ROUTE_ERROR_MARKER", child.stdout + child.stderr)
        self.assertNotIn("Traceback", child.stdout + child.stderr)
        self.assertEqual(child.stderr, "")
        self.assertEqual(child.returncode, 3)
        self.assertEqual(json.loads(child.stdout)["decisions"][0]["state"], "UNKNOWN")

    def test_selector_interrupts_and_system_exit_still_propagate(self):
        for exception in (KeyboardInterrupt, SystemExit):
            with self.subTest(exception=exception.__name__), \
                 patch.object(self.module.dot_tool_pick, "pick", side_effect=exception()), \
                 patch.object(sys, "stdin", io.StringIO(json.dumps({"items": [self.item]}))), \
                 patch.object(sys, "stdout", new_callable=io.StringIO), \
                 patch.object(sys, "stderr", new_callable=io.StringIO), \
                 self.assertRaises(exception):
                self.module.main(["--now", str(NOW)])


if __name__ == "__main__":
    unittest.main()
