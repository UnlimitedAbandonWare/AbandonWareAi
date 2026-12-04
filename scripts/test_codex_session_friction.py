#!/usr/bin/env python3
"""codex_session_friction.py scriptCalls 지표 단위 테스트 (stdlib only).

item_completed/CommandExecution 기반 스크립트별 호출·실패·연속반복·
대화형 대기·인코딩 오류·missing-script 집계와 --since/--json 확장의
회귀를 고정한다. 기존 보고서 키(days/truncated_output 등)는 유지한다."""
import collections
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_friction as friction


def _exec_event(turn, cmd, status="completed", exit_code=0,
                stdout="", stderr="", secs=1):
    return {"type": "event_msg",
            "payload": {"type": "item_completed", "turn_id": turn,
                        "item": {"type": "CommandExecution",
                                 "command": ["pwsh.exe", "-Command", cmd],
                                 "status": status, "exit_code": exit_code,
                                 "stdout": stdout, "stderr": stderr,
                                 "duration": {"secs": secs, "nanos": 0}}}}


def _fresh_out():
    return {"script_calls": {"commands": 0, "failed": 0, "repeat_runs": 0,
                             "repeat_extra_calls": 0, "interactive_waits": 0,
                             "encoding_errors": 0, "interactive_samples": [],
                             "long_runs": [],
                             "by_script": collections.defaultdict(
                                 friction._new_script_row)},
            "errors": []}


def _fresh_session():
    return {"exec_calls": 0, "exec_failed": 0, "run_len": 0,
            "last_call": None, "last_row": None, "_file": "s.jsonl"}


class ParseSinceTest(unittest.TestCase):
    def test_iso_date(self):
        self.assertEqual(friction.parse_since("2026-10-09"),
                         date(2026, 10, 9))

    def test_integer_days(self):
        self.assertEqual(friction.parse_since("2"), date.today() - timedelta(days=1))
        self.assertEqual(friction.parse_since("1"), date.today())

    def test_none_and_invalid(self):
        self.assertIsNone(friction.parse_since(None))
        self.assertIsNone(friction.parse_since(""))
        self.assertIsNone(friction.parse_since("abc"))
        self.assertIsNone(friction.parse_since("2026-13-99"))


class ScriptNamesTest(unittest.TestCase):
    def test_extract_dedup_lowercase(self):
        names = friction.script_names(
            "python -B scripts\\codex_work_checkpoint.py begin; "
            "python -B scripts/codex_work_checkpoint.py seal; .\\Verify-RAG.bat")
        self.assertEqual(names, ["scripts\\codex_work_checkpoint.py",
                                 "verify-rag.bat"])

    def test_patch_drop(self):
        names = friction.script_names(
            "powershell -File __patch_drop__\\source_edit_session.ps1 -Action begin")
        self.assertEqual(names, ["__patch_drop__\\source_edit_session.ps1"])

    def test_modern_deploy_reflection_and_path_qualified_manager_names(self):
        names = friction.script_names(
            "python -B scripts/chat_patch_verify_cycle.py --target main; "
            "python -B scripts/vibe_chat_refresh.py; "
            "python -B scripts/vibe_chat_autorefresh.py tick; "
            "python -B run/g2-runtime/manage.py status; "
            "python -B scripts/rag_reflect_orchestrator.py run; "
            "python -B scripts/rag_reflection_queue.py status; "
            "python -B scripts/rag_reflection_verifier.py --json out.json; "
            "python -B scripts/browser_verify_receipt.py validate --receipt r.json")
        self.assertEqual(names, [
            "scripts\\chat_patch_verify_cycle.py",
            "scripts\\vibe_chat_refresh.py",
            "scripts\\vibe_chat_autorefresh.py",
            "run\\g2-runtime\\manage.py",
            "scripts\\rag_reflect_orchestrator.py",
            "scripts\\rag_reflection_queue.py",
            "scripts\\rag_reflection_verifier.py",
            "scripts\\browser_verify_receipt.py",
        ])

    def test_arbitrary_nested_manage_py_is_not_extracted(self):
        self.assertEqual(friction.script_names("python tools/manage.py status"), [])
        self.assertEqual(friction.script_names("python scripts/nested/manage.py status"), [])
        self.assertEqual(friction.script_names("python tools/run/g2-runtime/manage.py status"), [])
        self.assertEqual(friction.script_names("python ./run/g2-runtime/manage.py status"),
                         [r"run\g2-runtime\manage.py"])


class RecordExecTest(unittest.TestCase):
    def test_rg_empty_is_counted_separately_from_failures(self):
        out, sess = _fresh_out(), _fresh_session()
        out["tool_summary"] = collections.defaultdict(friction._new_script_row)
        cases = [
            ("rg -n 'missing' scripts; exit $LASTEXITCODE", 1, "", False),
            ("rg -n 'found' scripts", 0, "", False),
            ("rg -n 'missing' no-dir", 2, "rg: no-dir: permission denied", True),
            ("rg -n 'missing' scripts; exit 1", 1, "", True),
            ("rg -q 'required' scripts; exit $LASTEXITCODE", 1, "", True),
            ("rg -n 'missing' scripts; exit $LASTEXITCODE", 1, "unexpected stderr", True),
            ("rg --no-messages 'missing' no-dir", 1, "", True),
        ]
        for command, code, stderr, fails in cases:
            with self.subTest(command=command, code=code):
                item = _exec_event("t1", command, status="failed" if code else "completed",
                                   exit_code=code, stderr=stderr)["payload"]["item"]
                before = sess["exec_failed"]
                friction.record_command_exec({}, item, out, sess)
                self.assertEqual(sess["exec_failed"] - before, int(fails))
        direct = _exec_event("t1", "", status="failed", exit_code=1)["payload"]["item"]
        direct["command"] = [r"C:\tools\rg.exe", "-n", "missing", "scripts"]
        friction.record_command_exec({}, direct, out, sess)
        self.assertEqual(out["tool_summary"]["rg"]["calls"], 8)
        self.assertEqual(out["tool_summary"]["rg"]["failed"], 5)
        self.assertEqual(out["counters"]["rg_match_empty"], 2)

    def test_counts_failure_exitcode_wall(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event("t1", "python scripts\\a.py", status="failed",
                           exit_code=7, stderr="boom", secs=3)["payload"]["item"]
        friction.record_command_exec(
            {"turn_id": "t1"}, item, out, sess)
        row = out["script_calls"]["by_script"]["scripts\\a.py"]
        self.assertEqual(row["calls"], 1)
        self.assertEqual(row["failed"], 1)
        self.assertEqual(row["exit_codes"]["7"], 1)
        self.assertAlmostEqual(row["wall_seconds"], 3.0)
        self.assertEqual(out["script_calls"]["failed"], 1)

    def test_repeat_run_same_turn(self):
        out, sess = _fresh_out(), _fresh_session()
        payload = {"turn_id": "t9"}
        for _ in range(3):
            friction.record_command_exec(
                payload, _exec_event("t9", "python scripts\\b.py")["payload"]["item"],
                out, sess)
        friction._close_repeat_run(sess, out)
        row = out["script_calls"]["by_script"]["scripts\\b.py"]
        self.assertEqual(row["repeat_runs"], 1)
        self.assertEqual(row["repeat_extra_calls"], 2)
        self.assertEqual(out["script_calls"]["repeat_runs"], 1)

    def test_no_repeat_across_turns(self):
        out, sess = _fresh_out(), _fresh_session()
        for turn in ("t1", "t2"):
            friction.record_command_exec(
                {"turn_id": turn},
                _exec_event(turn, "python scripts\\b.py")["payload"]["item"],
                out, sess)
        friction._close_repeat_run(sess, out)
        row = out["script_calls"]["by_script"]["scripts\\b.py"]
        self.assertEqual(row["repeat_runs"], 0)
        self.assertEqual(row["repeat_extra_calls"], 0)

    def test_interactive_and_encoding(self):
        out, sess = _fresh_out(), _fresh_session()
        friction.record_command_exec(
            {"turn_id": "t"},
            _exec_event("t", "Git-Ship-Easy.bat & pause")["payload"]["item"],
            out, sess)
        friction.record_command_exec(
            {"turn_id": "t"},
            _exec_event("t", "python x.py", status="failed", exit_code=1,
                        stderr="UnicodeEncodeError: 'cp949' codec can't encode")[
                "payload"]["item"], out, sess)
        st = out["script_calls"]
        self.assertEqual(st["interactive_waits"], 1)
        self.assertEqual(st["encoding_errors"], 1)
        row = out["script_calls"]["by_script"]["git-ship-easy.bat"]
        self.assertEqual(row["interactive_waits"], 1)
        self.assertEqual(friction.classify_failure(
            "UnicodeEncodeError: 'cp949'", ""), "encoding")

    def test_native_aggregated_failures_without_turn_ids_are_not_repeats(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event("ignored", "python scripts\\b.py", status="failed",
                           exit_code=2)["payload"]["item"]
        item["aggregated_output"] = "error: unrecognized arguments: private-native-output"
        for payload in ({}, {"turn_id": None}):
            friction.record_command_exec(payload, item, out, sess)
        friction._close_repeat_run(sess, out)
        row = out["script_calls"]["by_script"]["scripts\\b.py"]
        self.assertEqual(row["failure_classes"], {"usage-error": 2})
        self.assertNotIn("private-native-output", json.dumps(row["failure_samples"]))
        self.assertEqual(row["repeat_extra_calls"], 0)
        self.assertEqual(row["repeat_runs"], 0)

    def test_secret_redaction_in_samples(self):
        out, sess = _fresh_out(), _fresh_session()
        fake_stderr = "token" + "=abcdef1234567890 leaked"  # 스캐너 회피용 분할, 런타임 동일
        friction.record_command_exec(
            {"turn_id": "t"},
            _exec_event("t", "python scripts\\c.py", status="failed", exit_code=1,
                        stderr=fake_stderr)["payload"]["item"],
            out, sess)
        sample = out["script_calls"]["by_script"]["scripts\\c.py"]["failure_samples"][0]
        self.assertNotIn("abcdef1234567890", sample["text"])


class CompoundAttributionTest(unittest.TestCase):
    """D02/D14 회귀: 복합 명령의 실패 귀속 누수와 rg exit-1 분류.

    언급만 된 스크립트(rg/Get-Content/git 인자)와 성공·미실행 선행
    statement는 batch 실패를 떠안지 않는다."""

    def test_script_mentioned_in_rg_args_is_not_a_call(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event(
            "t", "rg -n 'needle' scripts\\searched.py",
            status="failed", exit_code=2,
            stderr="rg: scripts\\searched.py: os error 5")["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        self.assertNotIn("scripts\\searched.py",
                         out["script_calls"]["by_script"])
        self.assertEqual(out["script_calls"]["failed"], 1)
        self.assertEqual(sess["exec_failed"], 1)

    def test_trailing_failure_blames_only_last_statement(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event(
            "t", "python scripts\\good.py; python scripts\\bad.py",
            status="failed", exit_code=1,
            stderr="Traceback: bad")["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        by = out["script_calls"]["by_script"]
        self.assertEqual(by["scripts\\good.py"]["calls"], 1)
        self.assertEqual(by["scripts\\good.py"]["failed"], 0)
        self.assertEqual(by["scripts\\bad.py"]["calls"], 1)
        self.assertEqual(by["scripts\\bad.py"]["failed"], 1)

    def test_and_chain_attributes_failure_to_trailing_segment(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event(
            "t", "python scripts\\a.py && python scripts\\b.py",
            status="failed", exit_code=1)["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        by = out["script_calls"]["by_script"]
        self.assertEqual(by["scripts\\a.py"]["failed"], 0)
        self.assertEqual(by["scripts\\b.py"]["failed"], 1)

    def test_or_chain_failure_proves_both_operands_failed(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event(
            "t", "python scripts\\a.py || python scripts\\b.py",
            status="failed", exit_code=1)["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        by = out["script_calls"]["by_script"]
        self.assertEqual(by["scripts\\a.py"]["failed"], 1)
        self.assertEqual(by["scripts\\b.py"]["failed"], 1)

    def test_mentioned_only_scripts_escape_trailing_rg_failure(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event(
            "t", "python scripts\\real.py; rg -n 'x' scripts\\mentioned.py",
            status="failed", exit_code=2,
            stderr="rg: scripts\\mentioned.py: os error 123")[
            "payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        by = out["script_calls"]["by_script"]
        self.assertEqual(by["scripts\\real.py"]["calls"], 1)
        self.assertEqual(by["scripts\\real.py"]["failed"], 0)
        self.assertNotIn("scripts\\mentioned.py", by)

    def test_get_content_and_diff_mentions_are_not_invocations(self):
        names = friction.script_names(
            "Get-Content scripts\\doc_target.py -TotalCount 5; "
            "git diff scripts\\other.py")
        self.assertEqual(names, [])

    def test_python_argv_script_is_not_an_invocation(self):
        names = friction.script_names(
            "python scripts\\runner.py scripts\\data_arg.py")
        self.assertEqual(names, ["scripts\\runner.py"])

    def test_powershell_file_flag_invocation(self):
        names = friction.script_names(
            "powershell -File scripts\\tool.ps1 -Action begin")
        self.assertEqual(names, ["scripts\\tool.ps1"])

    def test_rg_exit1_without_last_exitcode_is_match_empty(self):
        out, sess = _fresh_out(), _fresh_session()
        out["tool_summary"] = collections.defaultdict(friction._new_script_row)
        item = _exec_event(
            "t", "rg -n 'missing' scripts", status="failed",
            exit_code=1)["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        self.assertEqual(out["counters"]["rg_match_empty"], 1)
        self.assertEqual(sess["exec_failed"], 0)
        self.assertEqual(out["tool_summary"]["rg"]["failed"], 0)

    def test_rg_real_error_without_forwarding_stays_failed(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event(
            "t", "rg -n 'x' locked-dir", status="failed", exit_code=1,
            stderr="rg: locked-dir: os error 5")["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        self.assertEqual(sess["exec_failed"], 1)

    def test_rg_no_messages_without_forwarding_stays_failed(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event(
            "t", "rg --no-messages 'x' locked-dir", status="failed",
            exit_code=1)["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        self.assertEqual(sess["exec_failed"], 1)
        self.assertFalse(out.get("counters", {}).get("rg_match_empty"))

    def test_readonly_pipeline_rg_exit1_is_neutral_no_match(self):
        out, sess = _fresh_out(), _fresh_session()
        out["tool_summary"] = collections.defaultdict(friction._new_script_row)
        item = _exec_event(
            "t", "rg -n 'missing' scripts | Select-Object -First 3",
            status="failed", exit_code=1)["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        self.assertEqual(sess["exec_failed"], 0)
        self.assertEqual(out["tool_summary"]["rg"]["failed"], 0)
        self.assertEqual(out["counters"]["rg_match_empty"], 1)
        self.assertEqual(out["counters"]["rg_pipeline_no_match"], 1)
        self.assertEqual(out["counters"]["rg_exit1_unverified"], 1)

    def test_write_pipeline_rg_exit1_is_not_neutralized(self):
        out, sess = _fresh_out(), _fresh_session()
        item = _exec_event(
            "t", "rg -n 'missing' scripts | Out-File out.txt",
            status="failed", exit_code=1)["payload"]["item"]
        friction.record_command_exec({}, item, out, sess)
        self.assertEqual(sess["exec_failed"], 1)
        self.assertFalse(out.get("counters", {}).get("rg_match_empty"))

    def test_is_plain_rg_search_forwarding_variants(self):
        self.assertTrue(friction.is_plain_rg_search(
            ["pwsh.exe", "-Command", "rg -n x y"]))
        self.assertTrue(friction.is_plain_rg_search(
            ["pwsh.exe", "-Command", "rg -n x y; exit $LASTEXITCODE"]))
        self.assertFalse(friction.is_plain_rg_search(
            ["pwsh.exe", "-Command", "rg --no-messages x y"]))
        self.assertTrue(friction.is_plain_rg_search(
            ["pwsh.exe", "-Command",
             "rg --no-messages x y; exit $LASTEXITCODE"]))
        self.assertTrue(friction.is_plain_rg_search(
            ["cmd.exe", "/c", "rg --no-messages x y"]))
        self.assertTrue(friction.is_plain_rg_search(
            ["pwsh.exe", "-Command",
             "rg -n x y | Select-Object -First 3"]))
        self.assertTrue(friction.is_plain_rg_search(
            ["pwsh.exe", "-Command",
             "rg -n x y | Where-Object { } | Measure-Object"]))
        self.assertFalse(friction.is_plain_rg_search(
            ["pwsh.exe", "-Command",
             "rg -n x y | Out-File out.txt"]))


class TokenUsageRecordTest(unittest.TestCase):
    """token_usage_record / token_count 형태 분류 — unclassified 사각지대 회귀."""

    def _out(self):
        out = _fresh_out()
        out["counters"] = collections.Counter()
        out["token_usage_shapes"] = collections.Counter()
        return out

    def _record(self, out, sess, rtype, payload):
        friction.classify_record({"type": rtype, "payload": payload}, out, sess)

    def test_threaded_shape_sets_session_tokens(self):
        out, sess = self._out(), _fresh_session()
        usage = {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
        self._record(out, sess, "token_usage_record", {
            "thread_id": "t", "turn_id": "u", "session_id": "s",
            "response_id": "r", "root_turn_id": "u",
            "usage": dict(usage), "turn_token_usage": dict(usage),
            "thread_token_usage": {"input_tokens": 100, "output_tokens": 50,
                                   "total_tokens": 150}})
        self.assertEqual(sess["tokens"], 150)
        self.assertTrue(sess["token_snapshot_observed"])
        self.assertEqual(out["counters"]["token_usage_records"], 1)
        self.assertEqual(out["token_usage_shapes"], {"thread_token_usage": 1})
        self.assertNotIn("token_usage_records_unclassified", out["counters"])

    def test_cumulative_shape_variants(self):
        for payload, shape in (
                ({"task_token_usage": {"total_tokens": 7}}, "task_token_usage"),
                ({"total_token_usage": {"total_tokens": 9}}, "total_token_usage"),
                ({"turn_token_usage": {"total_tokens": 4}}, "turn_token_usage"),
                ({"total_tokens": 11}, "flat_total_tokens")):
            with self.subTest(shape=shape):
                out, sess = self._out(), _fresh_session()
                self._record(out, sess, "token_usage_record", payload)
                self.assertEqual(out["token_usage_shapes"], {shape: 1})
                self.assertEqual(sess["tokens"], next(iter(payload.values()))
                                 if shape == "flat_total_tokens"
                                 else payload[shape]["total_tokens"])
                self.assertTrue(sess["token_snapshot_observed"])
                self.assertNotIn("token_usage_records_unclassified",
                                 out["counters"])

    def test_snapshot_only_shapes_do_not_set_session_tokens(self):
        for payload, shape in (({"usage": {"total_tokens": 3}}, "usage"),
                               ({"last_token_usage": {"total_tokens": 2}},
                                "last_token_usage")):
            with self.subTest(shape=shape):
                out, sess = self._out(), _fresh_session()
                self._record(out, sess, "token_usage_record", payload)
                self.assertEqual(out["token_usage_shapes"], {shape: 1})
                self.assertEqual(out["counters"]["token_usage_records"], 1)
                self.assertEqual(sess.get("tokens", 0), 0)

    def test_unrecognized_payloads_stay_unclassified(self):
        out, sess = self._out(), _fresh_session()
        for payload in ({"unrelated": 1}, "not-a-dict", None):
            self._record(out, sess, "token_usage_record", payload)
        self.assertEqual(out["counters"]["token_usage_records_unclassified"], 3)
        self.assertEqual(out["token_usage_shapes"], {})
        self.assertNotIn("token_usage_records", out["counters"])

    def test_token_count_variants_and_context_window(self):
        out, sess = self._out(), _fresh_session()
        self._record(out, sess, "event_msg", {
            "type": "token_count",
            "info": {"total_token_usage": {"total_tokens": 42},
                     "last_token_usage": {"total_tokens": 5},
                     "last_usage_includes_reasoning": True,
                     "model_context_window": 475000}})
        self.assertEqual(sess["tokens"], 42)
        self.assertEqual(sess["context_window"], 475000)
        self.assertTrue(sess["token_snapshot_observed"])
        self._record(out, sess, "event_msg", {"type": "token_count"})
        self.assertEqual(out["counters"]["token_count_info_missing"], 1)
        self._record(out, sess, "event_msg", {
            "type": "token_count",
            "info": {"last_token_usage": {"total_tokens": 5},
                     "model_context_window": 272000}})
        self.assertEqual(out["counters"]["token_count_last_only"], 1)
        self.assertEqual(sess["context_window"], 272000)
        self._record(out, sess, "event_msg", {
            "type": "token_count", "info": {"unrelated": True}})
        self.assertEqual(out["counters"]["token_count_unclassified"], 1)


class FailureClassificationTest(unittest.TestCase):
    def test_rate_limit_provider_signatures(self):
        cases = (
            "Reached free model rate limit. Reset in 8 minutes (at 00:02 UTC).",
            "Error: Agent error: Reached free model rate limit.",
            "Agent error: provider responded with 429",
            "HTTP/2 429 Too Many Requests",
            "HTTP 429",
            "Error: unexpected status 429 Too Many Requests: retry later",
            "Agent error: API request failed with status 429",
            "status 429",
            "status=429",
            "Provider error: Retry-After budget exhausted",
            "Retry-After exhausted after 3 attempts",
        )
        for output in cases:
            with self.subTest(output=output):
                self.assertEqual(friction.classify_failure(output, ""), "rate-limit")

    def test_rate_limit_typed_receipts(self):
        cases = (
            'account_cooldown_wait',
            'reason=model_cooldown_wait',
            '{"ok": false, "reason": "free_recovery_wait"}',
            '{"state": "NEEDS_CONFIRM", "reason": "rate_limit_no_replay"}',
            '{"error": {"status": 429, "message": "Retry later"}}',
            '{"status_code": "429"}',
        )
        for output in cases:
            with self.subTest(output=output):
                self.assertEqual(friction.classify_failure("", output), "rate-limit")

    def test_rate_limit_documentation_and_unrelated_codes_stay_unclassified(self):
        cases = (
            'Avoid retrying HTTP 429 or status 429; respect Retry-After.',
            'HTTP 429 is documented in the provider policy.',
            'The rules document the reason account_cooldown_wait.',
            '    $reason = "model_cooldown_wait"',
            'file.ps1:526: HTTP 429 Too Many Requests',
            'echo "Reached free model rate limit"',
            '"Reached free model rate limit"',
            '> HTTP 429 Too Many Requests',
            'Do not match `{"reason": "free_recovery_wait"}` in docs.',
            '{"documentation": {"reason": "free_recovery_wait"}}',
            '{"ok": true, "reason": "account_cooldown_wait"}',
            '{"message": "The examples include HTTP 429 and Retry-After exhaustion."}',
            'Example only:\n```text\nHTTP 429 Too Many Requests\n```',
            'Example only:\n~~~json\n{"reason": "account_cooldown_wait"}\n~~~',
            'Retry-After: 120',
            'HTTP 403 Forbidden',
            'status 4290',
        )
        for output in cases:
            with self.subTest(output=output):
                self.assertEqual(friction.classify_failure("", output), "other")

    def test_rate_limit_aggregated_output_is_counted_for_failed_command(self):
        out, session = _fresh_out(), _fresh_session()
        item = _exec_event("t", r"python scripts\devin_runner.py", status="failed",
                           exit_code=2)["payload"]["item"]
        item["aggregated_output"] = "Error: HTTP 429 Too Many Requests"
        friction.record_command_exec({"turn_id": "t"}, item, out, session)
        row = out["script_calls"]["by_script"][r"scripts\devin_runner.py"]
        self.assertEqual(row["failure_classes"], {"rate-limit": 1})

    def test_lease_failure_requires_a_conflict_signal(self):
        cases = {
            "Please retry after timeout": "timeout",
            "Failed to build release artifacts": "other",
            '"targetConflict": {"allowed": true, "reason": ""}': "other",
            '"leaseConflict": {"allowed": true, "reason": null}': "other",
            '"leaseConflict": {"allowed": false, "reason": ""}': "lease-conflict",
            '"targetConflict": {"allowed": false, "reason": ""}': "lease-conflict",
            '"reason": "source-lease-blocked"': "lease-conflict",
            '"reason": "source-target-overlap"': "lease-conflict",
            '"rule": "source-lease-drift"': "lease-conflict",
            "Lease conflict on the requested target": "lease-conflict",
            "[source-edit-session][status] conflictingCount=0 unrelatedCount=1": "other",
            "[source-edit-session][status] conflictingCount=1 unrelatedCount=0": "lease-conflict",
        }
        for output, expected in cases.items():
            with self.subTest(output=output):
                self.assertEqual(friction.classify_failure("", output), expected)


class FailureSamplePrivacyTest(unittest.TestCase):
    def test_headers_and_bearer_values_are_redacted(self):
        marker = "synthetic-credential-example"
        for name in ("Authorization", "Proxy-Authorization", "Cookie", "Set-Cookie"):
            with self.subTest(name=name):
                self.assertNotIn(marker, friction._redact(name + ": " + marker))
        self.assertNotIn(marker, friction._redact("Bearer " + marker))

    def test_hold_free_text_is_redacted(self):
        marker = "synthetic-credential-example"
        raw = json.dumps({"status": "hold", "blockingEvidence": "token=" + marker})
        sample = friction.masked_hold_sample(raw.encode("utf-8"))
        self.assertNotIn(marker, json.dumps(sample))

    def test_mcp_error_sample_is_redacted(self):
        marker = "synthetic-credential-example"
        out = {"mcp_failures": {"by_tool": collections.Counter(), "samples": {}}}
        rec = {"type": "event_msg", "payload": {"type": "item_completed",
               "item": {"type": "McpToolCall", "server": "fixture", "tool": "probe",
                        "status": "failed", "result": {"isError": True,
                        "content": [{"text": "token=" + marker}]}}}}
        friction.classify_line(json.dumps(rec).encode("utf-8"), out, 3, {})
        self.assertNotIn(marker, json.dumps(out))


class MissingScriptTest(unittest.TestCase):
    def test_missing_with_suggestion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            (root / "scripts" / "cleanup_completed_directives.ps1").write_text(
                "# real\n", encoding="utf-8")
            out, sess = _fresh_out(), _fresh_session()
            friction.record_command_exec(
                {"turn_id": "t"},
                _exec_event("t", "powershell -File scripts\\missing_tool.ps1")[
                    "payload"]["item"], out, sess)
            missing = friction.missing_script_report(out, root)
            self.assertIn("scripts/missing_tool.ps1", missing)
            self.assertTrue(
                out["script_calls"]["by_script"]["scripts\\missing_tool.ps1"]
                ["missing_on_disk"])

    def test_missing_counts_use_invocation_path_and_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            external = Path(tmp) / "external tools"
            (repo / "scripts" / "nested").mkdir(parents=True)
            (external / "scripts").mkdir(parents=True)
            (repo / "scripts" / "present.cmd").touch()
            (repo / "present.cmd").touch()
            (external / "scripts" / "same.cmd").touch()
            out, sess = _fresh_out(), _fresh_session()
            cases = [
                (f'& "{external / "scripts" / "same.cmd"}"', str(repo), None),
                ("scripts/same.cmd", str(external), None),
                ("same.cmd", str(repo), None),
                ("scripts/same.cmd", str(repo), None),
                ("./nested/absent.py", None, str(repo / "scripts")),
                (["python", str(repo / "scripts" / "missing script.py")], None, None),
                ("./present.cmd", str(repo / "scripts" / "nested"), None),
                ("./present.cmd", str(repo / "scripts"), None),
                ("../present.cmd", str(repo / "scripts"), None),
                ("./unknown.cmd", None, None),
            ]
            for command, cwd, payload_cwd in cases:
                payload = _exec_event("t", command)["payload"]
                if isinstance(command, list):
                    payload["item"]["command"] = command
                payload["item"]["cwd"] = cwd
                payload["cwd"] = payload_cwd
                friction.record_command_exec(payload, payload["item"], out, sess)

            missing = friction.missing_script_report(out, repo)
            self.assertEqual({name: row["calls"] for name, row in missing.items()}, {
                "scripts/same.cmd": 1,
                "scripts/nested/absent.py": 1,
                "scripts/missing script.py": 1,
                "scripts/nested/present.cmd": 1,
            })
            self.assertEqual(out["script_calls"]["pathScopes"], {
                "repoMissing": 4, "repoPresent": 2, "external": 2, "pathLookup": 1, "unresolved": 1,
            })
            self.assertFalse(
                out["script_calls"]["by_script"]["scripts\\same.cmd"].get("missing_on_disk"))


class EndToEndCliTest(unittest.TestCase):
    def test_decoded_string_tool_output_preserves_reason_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            self._write_session(tmp, f'rollout-{today}T00-00-00-reasons.jsonl', [
                {'type': 'response_item', 'payload': {'type': 'function_call_output',
                    'output': 'Output:\n{"reason":"uaw_brief_gate","firstBlockingRule":"source-lease-drift"}'}},
                {'type': 'response_item', 'payload': {'type': 'function_call_output',
                    'output': '{"reason":"synthetic private customer prose","firstBlockingRule":"private-customer-code"}'}},
            ])
            output = Path(tmp) / 'report.json'
            self.assertEqual(friction.main(['--sessions-dir', tmp, '--repo-root', tmp,
                                            '--json-out', str(output)]), 0)
            result = json.loads(output.read_text(encoding='utf-8'))
            reasons = dict(result['reasons_top'])
            self.assertEqual(reasons['uaw_brief_gate'], 1)
            self.assertEqual(reasons['source-lease-drift'], 1)
            self.assertEqual(reasons['other_reason'], 2)
            self.assertNotIn('private', json.dumps(reasons))

    def _write_session(self, directory, name, lines):
        path = Path(directory) / name
        path.write_text("\n".join(json.dumps(x) for x in lines) + "\n",
                        encoding="utf-8")
        return path

    def test_cli_since_window_and_report(self):
        with tempfile.TemporaryDirectory() as tmp, \
                tempfile.TemporaryDirectory() as repo:
            (Path(repo) / "scripts").mkdir()
            (Path(repo) / "scripts" / "a.py").write_text("#\n", encoding="utf-8")
            events = [_exec_event("t", "python scripts\\a.py"),
                      _exec_event("t", "python scripts\\a.py", status="failed",
                                  exit_code=1)]
            self._write_session(tmp, "rollout-2026-10-10T00-00-00-a.jsonl", events)
            self._write_session(tmp, "rollout-2026-10-01T00-00-00-old.jsonl", events)
            out_file = Path(tmp) / "report.json"
            rc = friction.main(["--sessions-dir", tmp, "--since", "2026-10-09",
                                "--repo-root", repo, "--json-out", str(out_file)])
            self.assertEqual(rc, 0)
            report = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(report["files_matched"], 1)
            self.assertEqual(report["scriptCalls"]["totals"]["commands"], 2)
            self.assertEqual(report["scriptCalls"]["totals"]["failed"], 1)
            self.assertIn("truncated_output", report)  # 기존 키 유지
            self.assertEqual(report["scriptCalls"]["since"], "2026-10-09")
            self.assertEqual(report["window"]["since"], "2026-10-09")
            self.assertEqual(report["window"]["dateSource"], "rollout-filename-date")
            self.assertEqual(report["window"]["openedFiles"], 1)
            self.assertEqual(report["source"]["readMode"], "full-file")
            self.assertEqual(report["scriptCalls"]["pathScopes"], {
                "repoMissing": 0, "repoPresent": 2, "external": 0, "pathLookup": 0, "unresolved": 0,
            })
            self.assertEqual(report["desktopProjection"]["commandRecords"], {
                "recorded": 2, "completed": 1, "failed": 1,
            })

    def test_days_window_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().strftime("%Y-%m-%d")
            self._write_session(tmp, "rollout-%sT00-00-00-a.jsonl" % today,
                                [_exec_event("t", "python scripts\\a.py")])
            rc = friction.main(["--sessions-dir", tmp, "--days", "3"])
            self.assertEqual(rc, 0)

    def test_quoted_failure_is_ignored_and_token_snapshot_is_used_once(self):
        signature = "Failed to find expected lines. Warning: truncated output (original token count: 5000)"
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            path = self._write_session(tmp, f"rollout-{today}T00-00-00-a.jsonl", [
                {"type": "response_item", "payload": {"type": "message", "content": signature}},
                {"type": "response_item", "payload": {"type": "custom_tool_call_output",
                                                       "output": signature}},
                {"type": "event_msg", "payload": {"type": "token_count",
                    "info": {"total_token_usage": {"total_tokens": 100}}}},
                {"type": "event_msg", "payload": {"type": "token_count",
                    "info": {"total_token_usage": {"total_tokens": 250},
                             "model_context_window": 128000}}},
                {"type": "token_usage_record", "payload": {"usage": {"total_tokens": 150}}},
            ])
            with path.open("ab") as file:
                file.write(b'{"partial"')
            output = Path(tmp) / "report.json"
            self.assertEqual(friction.main(["--sessions-dir", tmp, "--repo-root", tmp,
                                            "--json-out", str(output)]), 0)
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["counters"]["applypatch_expected_lines"], 1)
            self.assertEqual(result["truncated_output"]["count"], 1)
            self.assertEqual(result["session_tokens_top"][0]["tokens"], 250)
            self.assertEqual(result["session_tokens_top"][0]["context_window"], 128000)
            self.assertEqual(result["sessions_with_token_snapshot"], 1)
            self.assertEqual(result["sessions_with_context_window"], 1)
            self.assertEqual(result["counters"].get(
                "token_usage_records_unclassified", 0), 0)
            self.assertEqual(result["counters"]["token_usage_records"], 1)
            self.assertEqual(result["token_usage_shapes"], {"usage": 1})
            self.assertEqual(result["counters"]["invalid_records"], 1)

    def test_tool_summary_bounds_io_and_omits_private_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            older = self._write_session(tmp, f"rollout-{today}T00-00-00-old.jsonl",
                                        [_exec_event("t", "git status")])
            event = _exec_event("private-turn", "python scripts\\a.py private-argv",
                                status="failed", exit_code=2)
            event["payload"]["item"]["aggregated_output"] = "error: unrecognized arguments private-output"
            newest = self._write_session(tmp, f"rollout-{today}T01-00-00-private-session.jsonl",
                                         [{"type": "metadata", "payload": "x" * 2000}, event])
            newest.touch()
            import os
            os.utime(older, (1, 1))
            output = Path(tmp) / "report.json"
            self.assertEqual(friction.main([
                "--tool-summary", "--sessions-dir", tmp, "--repo-root", tmp,
                "--max-files", "1", "--tail-kib", "1", "--json-out", str(output),
            ]), 0)
            body = output.read_text(encoding="utf-8")
            result = json.loads(body)
            self.assertEqual(result["window"]["eligibleFiles"], 2)
            self.assertEqual(result["window"]["selectedFiles"], 1)
            self.assertEqual(result["diagnostics"]["tail_cut_files"], 1)
            self.assertEqual(result["window"]["bytesRead"], 1025)
            self.assertEqual(result["commands"], 1)
            self.assertEqual(result["toolFamilies"]["python"]["failureClasses"], {"usage-error": 1})
            self.assertNotIn("private-", body)
            self.assertEqual(result["knownScriptMentions"], {})

    def test_tool_summary_reports_desktop_projection_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            self._write_session(tmp, f"rollout-{today}T00-00-00-mixed.jsonl", [
                _exec_event("t", "git status"),
                {"type": "commandExecution", "status": "completed", "command": "private-command"},
                {"type": "commandExecution", "status": "failed", "aggregatedOutput": "private-output"},
                {"type": "commandExecution", "status": "inProgress"},
                {"type": "mcpToolCall", "status": "failed", "server": "private-server"},
                {"type": "contextCompaction"},
            ])
            self._write_session(tmp, f"rollout-{today}T00-10-00-desktop.jsonl", [
                {"type": "userMessage", "text": "private-message"},
            ])
            self._write_session(tmp, f"rollout-{today}T00-20-00-native.jsonl", [
                {"type": "event_msg", "payload": {"type": "item_completed", "item": {
                    "type": "McpToolCall", "status": "completed", "result": {"isError": True},
                    "server": "private-native-server",
                }}},
            ])
            output = Path(tmp) / "report.json"
            self.assertEqual(friction.main([
                "--tool-summary", "--sessions-dir", tmp, "--repo-root", tmp,
                "--json-out", str(output),
            ]), 0)
            body = output.read_text(encoding="utf-8")
            result = json.loads(body)
            self.assertEqual(result["commands"], 1)
            self.assertEqual(result["window"]["dateSource"], "rollout-filename-date")
            self.assertEqual(result["source"]["readMode"], "bounded-tail")
            projection = result["desktopProjection"]
            self.assertEqual(projection["files"], 3)
            self.assertEqual(projection["commandRecords"], {"recorded": 4, "completed": 2, "failed": 1})
            self.assertEqual(projection["mcpToolRecords"], {"recorded": 2, "completed": 0, "failed": 2})
            self.assertEqual(projection["compactionRecords"], 1)
            sources = projection["sources"]
            self.assertEqual(sources["topLevel"]["files"], 2)
            self.assertEqual(sources["topLevel"]["commandRecords"]["recorded"], 3)
            self.assertEqual(sources["event_msg.item_completed"]["files"], 2)
            self.assertEqual(sources["event_msg.item_completed"]["commandRecords"]["recorded"], 1)
            self.assertNotIn("private-", body)

    def test_tool_summary_counts_completed_mcp_families_without_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()

            def mcp_event(server, status, is_error=False, event="item_completed"):
                return {"type": "event_msg", "payload": {
                    "type": event,
                    "item": {
                        "type": "McpToolCall", "server": server, "tool": "private-tool",
                        "arguments": {"input": "private-input"}, "status": status,
                        "result": {"isError": is_error, "content": ["private-output"]},
                    },
                }}

            self._write_session(tmp, f"rollout-{today}T00-00-00-mcp.jsonl", [
                mcp_event("cua_repl", "completed"),
                mcp_event("cua_repl", "failed"),
                mcp_event("mcp__devin_sub", "completed", is_error=True),
                mcp_event("private-server", "completed"),
                mcp_event("cua_repl", "in_progress", event="item_started"),
                _exec_event("t", "rg fixture"),
            ])
            output = Path(tmp) / "report.json"
            self.assertEqual(friction.main([
                "--tool-summary", "--sessions-dir", tmp, "--repo-root", tmp,
                "--json-out", str(output),
            ]), 0)
            body = output.read_text(encoding="utf-8")
            result = json.loads(body)
            self.assertEqual(result["commands"], 1)
            self.assertEqual(result["mcpToolFamilies"], {
                "browser": {"calls": 2, "failed": 1},
                "delegation": {"calls": 1, "failed": 1},
                "other-mcp": {"calls": 1, "failed": 0},
            })
            self.assertNotIn("private-", body)

    def test_tool_summary_separates_readonly_pipeline_rg_no_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            self._write_session(tmp, f"rollout-{today}T00-00-00-rg.jsonl", [
                _exec_event("t", "rg -n 'missing' scripts | Select-Object -First 3",
                            status="failed", exit_code=1),
            ])
            output = Path(tmp) / "report.json"
            self.assertEqual(friction.main([
                "--tool-summary", "--sessions-dir", tmp, "--repo-root", tmp,
                "--json-out", str(output),
            ]), 0)
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["toolOutcomes"]["neutral"], 1)
            self.assertEqual(result["toolOutcomes"]["failed"], 0)
            self.assertEqual(result["toolFamilies"]["rg"]["failed"], 0)
            self.assertEqual(result["rgNoMatch"], {
                "emptyExit1": 1, "verifiedNative": 0,
                "unverifiedExit1": 1, "readOnlyPipeline": 1,
            })
            self.assertEqual(result["diagnostics"]["rg_pipeline_no_match"], 1)

    def test_tool_summary_preserves_a_complete_first_tail_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            event = _exec_event("t", "rg fixture")
            item = event["payload"]["item"]
            item["padding"] = ""
            item["padding"] = "x" * (1024 - len(json.dumps(event).encode()) - 1)
            today = date.today().isoformat()
            source = Path(tmp) / f"rollout-{today}T00-00-00-boundary.jsonl"
            source.write_bytes(b'{"type":"metadata"}\n' + json.dumps(event).encode() + b"\n")
            output = Path(tmp) / "report.json"
            self.assertEqual(friction.main([
                "--tool-summary", "--sessions-dir", tmp, "--tail-kib", "1", "--json-out", str(output),
            ]), 0)
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["commands"], 1)
            self.assertEqual(result["toolFamilies"]["rg"]["calls"], 1)

    def test_narrower_turn_or_task_record_never_overwrites_thread_total(self):
        out = _fresh_out()
        out["counters"] = collections.Counter()
        out["token_usage_shapes"] = collections.Counter()
        sess = _fresh_session()
        friction.classify_record(
            {"type": "token_usage_record",
             "payload": {"thread_token_usage": {"total_tokens": 1000}}},
            out, sess,
        )
        friction.classify_record(
            {"type": "token_usage_record",
             "payload": {"turn_token_usage": {"total_tokens": 40}}},
            out, sess,
        )
        friction.classify_record(
            {"type": "token_usage_record",
             "payload": {"task_token_usage": {"total_tokens": 60}}},
            out, sess,
        )
        friction.classify_record(
            {"type": "event_msg",
             "payload": {"type": "token_count",
                         "info": {"turn_token_usage": {"total_tokens": 40}}}},
            out, sess,
        )
        self.assertEqual(sess["tokens"], 1000)

    def test_total_token_usage_beats_task_token_usage_in_same_record(self):
        out = _fresh_out()
        out["counters"] = collections.Counter()
        out["token_usage_shapes"] = collections.Counter()
        sess = _fresh_session()
        friction.classify_record(
            {"type": "event_msg",
             "payload": {"type": "token_count",
                         "info": {"task_token_usage": {"total_tokens": 10},
                                  "total_token_usage": {"total_tokens": 150}}}},
            out, sess,
        )
        self.assertEqual(sess["tokens"], 150)
        sess2 = _fresh_session()
        friction.classify_record(
            {"type": "token_usage_record",
             "payload": {"task_token_usage": {"total_tokens": 10},
                         "total_token_usage": {"total_tokens": 150}}},
            out, sess2,
        )
        self.assertEqual(sess2["tokens"], 150)


class SolAmplificationTest(unittest.TestCase):
    """--sol-amplification / solAmplification section metrics."""

    def _write_session(self, directory, name, lines):
        path = Path(directory) / name
        path.write_text("\n".join(json.dumps(x) for x in lines) + "\n",
                        encoding="utf-8")
        return path

    def _mcp_event(self, server, status="completed", tool="delegate_to_devin"):
        return {"type": "event_msg", "payload": {"type": "item_completed",
                "item": {"type": "McpToolCall", "server": server,
                         "tool": tool, "status": status,
                         "result": {"isError": status == "failed",
                                    "content": []}}}}

    def _fc(self, name, args="{}"):
        return {"type": "response_item",
                "payload": {"type": "function_call", "name": name,
                            "arguments": args}}

    def test_parse_ts_and_doc_target_normalization(self):
        delta = (friction._parse_ts("2026-11-25T00:00:10.000Z")
                 - friction._parse_ts("2026-11-25T00:00:00.000Z"))
        self.assertAlmostEqual(delta, 10.0)
        self.assertIsNone(friction._parse_ts("not-a-date"))
        self.assertIsNone(friction._parse_ts(None))
        self.assertEqual(friction._doc_targets("Get-Content docs\\AGENTS.md -TotalCount 5"),
                         {"docs/agents.md"})
        self.assertEqual(friction._doc_targets("git diff src/x.py"), set())

    def test_doc_reread_bytes_count_repeated_reads(self):
        out, sess = _fresh_out(), _fresh_session()
        for stdout in ("x" * 100, "y" * 150, "z" * 60):
            friction.record_command_exec(
                {"turn_id": "t"},
                _exec_event("t", "Get-Content docs\\guide.md", stdout=stdout)[
                    "payload"]["item"], out, sess)
        friction.record_command_exec(
            {"turn_id": "t"},
            _exec_event("t", "python scripts\\a.py", stdout="q" * 999)[
                "payload"]["item"], out, sess)
        self.assertEqual(sess["doc_read_calls"], 3)
        self.assertEqual(out["doc_read_calls"], 3)
        reads = sess["_doc_reads"]["docs/guide.md"]
        self.assertEqual(reads["reads"], 3)
        out["sessions"] = {"s.jsonl": sess}
        amp = friction.sol_amplification(out)
        self.assertEqual(amp["doc_reread_bytes"], 210)  # 150 + 60, 첫 읽기 제외
        self.assertEqual(amp["detail"]["docReread"]["rereadEvents"], 2)

    def test_cli_sol_amplification_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            lines = [
                {"timestamp": "2026-11-25T00:00:00.000Z", "type": "session_meta",
                 "payload": {"id": "s1"}},
                {"timestamp": "2026-11-25T00:00:30.000Z", "type": "event_msg",
                 "payload": {"type": "task_started"}},
                dict(_exec_event("t", "python scripts\\a.py", status="failed",
                                 exit_code=1), timestamp="2026-11-25T00:00:40.000Z"),
                dict(self._mcp_event("devin_sub"),
                     timestamp="2026-11-25T00:00:50.000Z"),
                dict(self._mcp_event("devin_sub", status="failed"),
                     timestamp="2026-11-25T00:00:55.000Z"),
                dict(self._fc("spawn_agent", '{"agent_type": "coder"}'),
                     timestamp="2026-11-25T00:01:00.000Z"),
                dict(self._fc("wait"), timestamp="2026-11-25T00:01:05.000Z"),
                dict(self._fc("sleep"), timestamp="2026-11-25T00:01:06.000Z"),
                dict(_exec_event("t", "Get-Content docs\\guide.md",
                                 stdout="x" * 100),
                     timestamp="2026-11-25T00:01:10.000Z"),
                dict(_exec_event("t", "cat docs/guide.md", stdout="y" * 200),
                     timestamp="2026-11-25T00:01:20.000Z"),
                {"timestamp": "2026-11-25T00:01:30.000Z", "type": "event_msg",
                 "payload": {"type": "token_count",
                             "info": {"total_token_usage": {"total_tokens": 10000},
                                      "last_token_usage": {"total_tokens": 500},
                                      "model_context_window": 475000}}},
                {"timestamp": "2026-11-25T00:01:40.000Z", "type": "event_msg",
                 "payload": {"type": "task_complete"}},
            ]
            self._write_session(tmp, "rollout-%sT00-00-00-amp.jsonl" % today, lines)
            output = Path(tmp) / "amp.json"
            rc = friction.main(["--sol-amplification", "--sessions-dir", tmp,
                                "--repo-root", tmp, "--json-out", str(output)])
            self.assertEqual(rc, 0)
            amp = json.loads(output.read_text(encoding="utf-8"))["solAmplification"]
            self.assertEqual(amp["detail"]["delegation"]["mcpDelegationCalls"], 2)
            self.assertEqual(amp["detail"]["delegation"]["spawnAgentCalls"], 1)
            self.assertEqual(amp["detail"]["delegation"]["delegateCalls"], 3)
            self.assertEqual(amp["detail"]["delegation"]["localCommands"], 3)
            self.assertAlmostEqual(amp["delegation_ratio"], 1.0)
            self.assertEqual(amp["doc_reread_bytes"], 200)
            self.assertEqual(amp["startup_lag_sec"]["measuredSessions"], 1)
            self.assertAlmostEqual(amp["startup_lag_sec"]["total"], 40.0)
            self.assertAlmostEqual(amp["task_success_rate"], 1.0)
            self.assertEqual(amp["detail"]["success"]["commandSuccessRate"], 0.6667)
            self.assertEqual(amp["detail"]["startupPoll"]["pollCalls"], 2)

    def test_collab_wait_and_mcp_coordination_are_not_delegation_actions(self):
        def collab(tool):
            return {"type": "event_msg",
                    "payload": {"type": "item_completed",
                                "item": {"type": "CollabAgentToolCall",
                                         "tool": tool, "status": "completed"}}}

        out, sess = _fresh_out(), _fresh_session()
        for rec in (
                collab("wait"),
                self._mcp_event("devin_sub", tool="devin_sub_status"),
                self._mcp_event("devin_sub", tool="devin_sub_wait_batch"),
                self._mcp_event("devin_sub", tool="delegate_to_devin")):
            friction.classify_record(rec, out, sess)
        out["sessions"] = {"s.jsonl": sess}
        out["truncated_output"] = {"count": 0, "token_counts": []}
        out["spawn_agent"] = {"total": 0, "by_type": {}}
        out["task_started"] = 0
        out["task_complete"] = 0
        amp = friction.sol_amplification(out)
        delegation = amp["detail"]["delegation"]
        self.assertEqual(delegation["delegateCalls"], 1)
        self.assertEqual(delegation["mcpDelegationCalls"], 3)
        self.assertEqual(delegation["mcpDelegationActionCalls"], 1)
        self.assertEqual(delegation["mcpDelegationCoordinationCalls"], 2)
        self.assertEqual(delegation["collabToolCalls"], 1)
        self.assertEqual(delegation["collabDelegationCalls"], 0)
        self.assertEqual(delegation["collabWaitCalls"], 1)
        self.assertEqual(delegation["delegationCoordinationCalls"], 3)

    def test_standard_report_embeds_sol_amplification(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            self._write_session(tmp, "rollout-%sT00-00-00-b.jsonl" % today,
                                [_exec_event("t", "python scripts\\a.py")])
            output = Path(tmp) / "report.json"
            self.assertEqual(friction.main(["--sessions-dir", tmp,
                                            "--repo-root", tmp,
                                            "--json-out", str(output)]), 0)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertIn("solAmplification", report)
            amp = report["solAmplification"]
            self.assertEqual(amp["detail"]["delegation"]["localCommands"], 1)
            self.assertAlmostEqual(amp["delegation_ratio"], 0.0)
            self.assertIsNone(amp["truncated_tokens_pct"])

    def test_empty_sessions_yield_null_rates_not_divzero(self):
        out = _fresh_out()
        out["days"] = 3
        out["sessions"] = {}
        out["truncated_output"] = {"count": 0, "token_counts": []}
        out["spawn_agent"] = {"total": 0, "by_type": {}}
        out["counters"] = collections.Counter()
        out["mcp_calls_by_family"] = collections.Counter()
        out["task_started"] = 0
        out["task_complete"] = 0
        out["wait_calls"] = 0
        amp = friction.sol_amplification(out)
        self.assertIsNone(amp["delegation_ratio"])
        self.assertIsNone(amp["truncated_tokens_pct"])
        self.assertIsNone(amp["task_success_rate"])
        self.assertEqual(amp["doc_reread_bytes"], 0)

    def test_task_success_rate_pairs_unique_keyed_tasks(self):
        def task_event(kind, turn):
            return {"type": "event_msg",
                    "payload": {"type": kind, "turn_id": turn,
                                "root_turn_id": turn}}

        out, sess = _fresh_out(), _fresh_session()
        for rec in (
                task_event("task_complete", "tail-only"),
                task_event("task_started", "done"),
                task_event("task_started", "done"),
                task_event("task_complete", "done"),
                task_event("task_complete", "done"),
                task_event("task_complete", "inverted"),
                task_event("task_started", "inverted"),
                task_event("task_started", "unfinished")):
            friction.classify_record(rec, out, sess)
        out["sessions"] = {"s.jsonl": sess}
        out["truncated_output"] = {"count": 0, "token_counts": []}
        out["spawn_agent"] = {"total": 0, "by_type": {}}
        out["counters"] = collections.Counter()
        out["mcp_calls_by_family"] = collections.Counter()
        out["wait_calls"] = 0
        amp = friction.sol_amplification(out)
        success = amp["detail"]["success"]
        self.assertAlmostEqual(amp["task_success_rate"], 0.6667)
        self.assertGreaterEqual(amp["task_success_rate"], 0.0)
        self.assertLessEqual(amp["task_success_rate"], 1.0)
        self.assertEqual(success["tasksStarted"], 4)
        self.assertEqual(success["tasksCompleted"], 4)
        self.assertEqual(success["uniqueTasksStarted"], 3)
        self.assertEqual(success["uniqueTasksCompleted"], 2)
        self.assertEqual(success["duplicateTaskStarts"], 1)
        self.assertEqual(success["duplicateTaskCompletes"], 1)
        self.assertEqual(success["unpairedTaskCompletions"], 1)

    def test_unpaired_completion_without_any_start_yields_null_rate(self):
        out, sess = _fresh_out(), _fresh_session()
        friction.classify_record(
            {"type": "event_msg",
             "payload": {"type": "task_complete", "turn_id": "tail-only"}},
            out, sess)
        out["sessions"] = {"s.jsonl": sess}
        out["truncated_output"] = {"count": 0, "token_counts": []}
        out["spawn_agent"] = {"total": 0, "by_type": {}}
        out["counters"] = collections.Counter()
        out["mcp_calls_by_family"] = collections.Counter()
        out["wait_calls"] = 0
        amp = friction.sol_amplification(out)
        self.assertIsNone(amp["task_success_rate"])
        self.assertEqual(amp["detail"]["success"]["uniqueTasksStarted"], 0)
        self.assertEqual(amp["detail"]["success"]["unpairedTaskCompletions"], 1)

    def test_keyless_task_events_keep_sequential_pairing(self):
        out, sess = _fresh_out(), _fresh_session()
        for kind in ("task_complete", "task_started", "task_complete"):
            friction.classify_record(
                {"type": "event_msg", "payload": {"type": kind}}, out, sess)
        out["sessions"] = {"s.jsonl": sess}
        out["truncated_output"] = {"count": 0, "token_counts": []}
        out["spawn_agent"] = {"total": 0, "by_type": {}}
        out["counters"] = collections.Counter()
        out["mcp_calls_by_family"] = collections.Counter()
        out["wait_calls"] = 0
        amp = friction.sol_amplification(out)
        self.assertAlmostEqual(amp["task_success_rate"], 1.0)
        self.assertEqual(amp["detail"]["success"]["unpairedTaskCompletions"], 1)


class SpringDevCycleKpiTest(unittest.TestCase):
    def test_tool_summary_adds_bounded_cycle_kpis(self):
        def command(command_line, status="completed"):
            return {"type": "event_msg",
                    "payload": {"type": "item_completed", "turn_id": "t",
                                "item": {"type": "CommandExecution",
                                         "status": status,
                                         "command": command_line,
                                         "aggregated_output": ""}}}

        with tempfile.TemporaryDirectory() as tmp:
            today = date.today().isoformat()
            path = Path(tmp) / f"rollout-{today}T00-00-00-cycle.jsonl"
            rows = [
                command(["gradle", "bootJar"], "failed"),
                command(["gradle", "bootJar"], "failed"),
                command(["gradle", "bootJar"]),
                command(["python", "scripts/agent_port_lease.py", "owner-of"]),
            ]
            path.write_text("\n".join(json.dumps(row) for row in rows) + "\n",
                            encoding="utf-8")
            output = Path(tmp) / "tool-summary.json"
            self.assertEqual(friction.main([
                "--tool-summary", "--sessions-dir", tmp, "--repo-root", tmp,
                "--json-out", str(output)]), 0)
            result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(result["springDevCycle"]["gradle"],
                         {"calls": 3, "failures": 2, "retries": 2})
        kpis = result["springDevCycleKpis"]
        gradle = kpis["byStage"]["gradle"]
        self.assertEqual(gradle["calls"], 3)
        self.assertEqual(gradle["failures"], 2)
        self.assertEqual(gradle["retries"], 2)
        self.assertAlmostEqual(gradle["successRate"], 0.3333)
        self.assertAlmostEqual(gradle["failureRate"], 0.6667)
        self.assertAlmostEqual(gradle["retryRate"], 0.6667)
        self.assertEqual(gradle["retrySuccesses"], 1)
        self.assertAlmostEqual(gradle["retryRecoveryRate"], 0.5)
        self.assertAlmostEqual(gradle["firstPassSuccessRate"], 0.0)
        totals = kpis["totals"]
        self.assertEqual(totals["calls"], 4)
        self.assertEqual(totals["failures"], 2)
        self.assertEqual(totals["retries"], 2)
        self.assertAlmostEqual(totals["successRate"], 0.5)
        self.assertAlmostEqual(totals["retryRate"], 0.5)


if __name__ == "__main__":
    unittest.main()
