"""Unit tests for codex_turn_start_cli - one-call session-startup cockpit."""
from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_turn_start_cli as cli  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _args(*extra):
    return cli.build_parser().parse_args(list(extra))


def _run_main(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli.main(argv)
    return rc, buf.getvalue()


class EmbeddedPreflightTest(unittest.TestCase):
    def test_scoped_recall_has_one_owner(self):
        with patch.object(cli, "_mod") as load:
            collect = load.return_value.collect
            collect.return_value = {"checks": {}}
            cli.check_preflight(ROOT, ROOT, "prior fix", "codex", False, 1)
        self.assertEqual(collect.call_count, 1)
        self.assertEqual(collect.call_args.kwargs["tool_pick"], "prior fix")
        self.assertEqual(collect.call_args.kwargs.get("historical_knowledge"), "")


class TurnStartReportTest(unittest.TestCase):
    """One shared live collect keeps the suite fast; checks are fail-soft."""

    @classmethod
    def setUpClass(cls):
        cls.report = cli.collect_report(_args("--ask", "chat verify"))

    def test_report_shape(self):
        self.assertEqual("demo1.turn-start.v1",
                         self.report["schemaVersion"])
        for name in ("preflight", "scopeLease", "cockpit", "memsync",
                     "checkpoint"):
            self.assertIn(name, self.report["checks"])
        self.assertIsInstance(self.report["elapsedMs"], float)

    def test_every_check_is_failsoft(self):
        for name, row in self.report["checks"].items():
            self.assertIn(row.get("status"), ("ok", "warn", "skip"), name)

    def test_tool_pick_ran_in_process(self):
        tp = self.report["checks"]["preflight"].get("toolPick") or {}
        self.assertIn(tp.get("status"), ("ok", "warn"))
        self.assertIn("primaryCommand", tp)

    def test_scope_lease_counts(self):
        sl = self.report["checks"]["scopeLease"]
        for key in ("active", "expired", "blocking", "openClaims",
                    "activeJournals"):
            self.assertIsInstance(sl.get(key), int, key)

    def test_cockpit_devin_models_and_hints(self):
        cp = self.report["checks"]["cockpit"]
        dm = cp.get("devinModels") or {}
        self.assertIn(dm.get("status"), ("ok", "warn", "skip"))
        if dm.get("status") != "skip":
            self.assertIsInstance(dm.get("models"), dict)
            for name, row in (dm.get("models") or {}).items():
                self.assertIsInstance(row.get("active"), bool, name)
        hints = cp.get("tokenDietHints")
        self.assertIsInstance(hints, list)
        self.assertTrue(any("codex_batch_exec" in h for h in hints))
        ctx = cp.get("ctxPack") or {}
        self.assertIn(ctx.get("check"),
                      ("FRESH", "STALE", "MISSING", "unknown"))


def test_turn_start_cockpit_collect_disables_queue_index():
    with patch.object(cli, "_mod") as load_module:
        cockpit = load_module.return_value
        cockpit.paths_default.return_value = {"dispatch": ROOT}
        cockpit.collect.return_value = {}
        cli.check_cockpit(ROOT, ROOT)

    cockpit.collect.assert_called_once_with({"dispatch": ROOT}, queue_index=False)


class TurnStartDevinModelsTest(unittest.TestCase):
    """Fail-soft ratelimit-cooldown.json parsing + hint derivation."""

    def _write_cooldown(self, doc):
        td = tempfile.TemporaryDirectory()
        path = Path(td.name) / "ratelimit-cooldown.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.addCleanup(td.cleanup)
        return path

    def test_absent_cooldown_file_is_skip(self):
        dm = cli._devin_models(
            Path("N:/no-such-dir/ratelimit-cooldown.json"))
        self.assertEqual("skip", dm["status"])
        self.assertEqual("cooldown-file-absent", dm["reason"])

    def test_parses_dual_model_map(self):
        path = self._write_cooldown({
            "checkedAtUtc": "2026-11-26T00:00:00Z",
            "model": "swe-2-flash-max",
            "globalActive": True,
            "models": {
                "swe-2-max": {"hitsInLookback": 3, "active": True,
                              "cooldownUntilUtc": "2026-11-26T01:00:00Z"},
                "swe-2-flash-max": {"hitsInLookback": 0, "active": False,
                                    "cooldownUntilUtc": None}}})
        dm = cli._devin_models(path, policy_window={"model": "swe-2-1-max", "billingStatus": "FREE_PROMO_ACTIVE", "freeUntilKst": "2026-12-09T17:00:00+09:00"})
        self.assertEqual("warn", dm["status"])
        self.assertEqual("swe-2-1-max", dm["selectedModel"])
        self.assertEqual("swe-2-1-max", dm["picked"])
        self.assertEqual("swe-2-flash-max", dm["scanTargetModel"])
        self.assertEqual("unknown", dm["observedExecution"])
        self.assertEqual("verifiedFree", dm["entitlement"]["state"])
        self.assertTrue(dm["models"]["swe-2-max"]["active"])
        self.assertFalse(dm["models"]["swe-2-flash-max"]["active"])
        self.assertEqual(3, dm["models"]["swe-2-max"]["hitsInLookback"])

    def test_cooldown_cannot_override_policy_and_missing_policy_fails_closed(self):
        path = self._write_cooldown({
            "checkedAtUtc": "2026-11-27T00:00:00Z",
            "model": "swe-2-max",
            "globalActive": False,
            "models": {
                "swe-2-max": {"hitsInLookback": 0, "active": False, "cooldownUntilUtc": None},
                "swe-2-1-max": {"hitsInLookback": 4, "active": True, "cooldownUntilUtc": "2026-11-27T01:00:00Z"},
            },
        })
        dm = cli._devin_models(path, policy_window={"model": "swe-2-1-max", "billingStatus": "FREE_PROMO_ACTIVE", "freeUntilKst": "2026-12-09T17:00:00+09:00"})
        self.assertEqual("swe-2-1-max", dm["selectedModel"])
        self.assertEqual("swe-2-1-max", dm["picked"])
        self.assertTrue(dm["cooldown"]["selected"])

        dm_exp = cli._devin_models(path, policy_window={"model": "swe-2-1-max", "expired": True, "billingStatus": "EXPIRED_RECHECK"})
        self.assertIsNone(dm_exp["selectedModel"])
        self.assertIsNone(dm_exp["picked"])
        self.assertEqual("managed-policy-expired", dm_exp["selectionReason"])
        self.assertEqual("expired", dm_exp["entitlement"]["state"])

    def test_all_idle_models_is_ok(self):
        path = self._write_cooldown({
            "checkedAtUtc": "2026-11-26T00:00:00Z",
            "model": "swe-2-max", "globalActive": False,
            "models": {
                "swe-2-max": {"hitsInLookback": 0, "active": False,
                              "cooldownUntilUtc": None},
                "swe-2-flash-max": {"hitsInLookback": 0, "active": False,
                                    "cooldownUntilUtc": None}}})
        dm = cli._devin_models(path, policy_window={"model": "swe-2-1-max", "billingStatus": "FREE_PROMO_ACTIVE"})
        self.assertEqual("ok", dm["status"])
        self.assertFalse(dm["globalActive"])

    def test_bad_json_is_warn(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        path = Path(td.name) / "ratelimit-cooldown.json"
        path.write_text("{not json", encoding="utf-8")
        dm = cli._devin_models(path)
        self.assertEqual("warn", dm["status"])
        self.assertEqual("cooldown-file-bad-json", dm["reason"])

    def test_token_diet_hints_full(self):
        cp = {
            "devinModels": {
                "selectedModel": "swe-2-1-max",
                "picked": "swe-2-1-max",
                "models": {
                    "swe-2-max": {"active": True,
                                  "cooldownUntilUtc": "2026-11-26T01:00:00Z"},
                    "swe-2-flash-max": {"active": False},
                },
            },
            "queue": {"states": {"RUNNING": 2}},
            "ctxPack": {"stale": True}}
        hints = " ".join(cli._token_diet_hints(cp))
        self.assertIn("keep managed policy swe-2-1-max", hints)
        self.assertNotIn("prefer swe-2-flash-max", hints)
        self.assertIn("devin_sub_wait(run_ids=", hints)
        self.assertIn("build_codex_context_pack.py --refresh-if-stale", hints)
        self.assertIn("codex_batch_exec.py", hints)

    def test_token_diet_hints_idle(self):
        hints = cli._token_diet_hints(
            {"devinModels": {"models": {}}, "queue": {"states": {}},
             "ctxPack": {"stale": False}})
        self.assertEqual(
            ["codex_batch_exec.py --slice/--max-bytes for "
             "multi-file reads"], hints)


class TurnStartCliFlagsTest(unittest.TestCase):
    def test_compact_exit0_and_line_cap(self):
        rc, out = _run_main(["--ask", "chat verify", "--compact"])
        self.assertEqual(0, rc)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertLessEqual(len(lines), 25)
        self.assertTrue(lines[0].startswith("turn-start "), lines[0])

    def test_json_output_shape(self):
        rc, out = _run_main(["--ask", "chat verify", "--json",
                             "--skip-memsync"])
        self.assertEqual(0, rc)
        doc = json.loads(out)
        self.assertEqual("demo1.turn-start.v1", doc["schemaVersion"])
        self.assertEqual("skip", doc["checks"]["memsync"]["status"])
        self.assertEqual("--skip-memsync",
                         doc["checks"]["memsync"]["reason"])

    def test_target_decision_field(self):
        rc, out = _run_main(
            ["--ask", "chat verify", "--json", "--skip-memsync",
             "--target", "main/java,scripts/x.py"])
        self.assertEqual(0, rc)
        td = json.loads(out)["checks"]["scopeLease"]["targetDecision"]
        self.assertIsInstance(td.get("allowed"), bool)
        self.assertIsInstance(td.get("conflictingLeaseCount"), int)

    def test_utf8_ask_and_no_args(self):
        rc, out = _run_main(["--ask", "한글 질문", "--compact",
                             "--skip-memsync"])
        self.assertEqual(0, rc)
        self.assertIn("tool-pick", out)
        rc, out = _run_main(["--compact", "--skip-memsync"])
        self.assertEqual(0, rc)

    def test_target_split_and_clip_helpers(self):
        self.assertEqual(["a", "b", "c"],
                         cli._split_targets(["a,b", " c ", ""]))
        self.assertIsNone(cli._split_targets(None) or None)
        self.assertLessEqual(len(cli._clip("x" * 500, cap=10)), 10)

    def test_hook_artifact_hints_stay_in_wire_budget(self):
        for state, hint in (("FRESH", "reuse CONTEXT_PACK.md"),
                            ("STALE", "refresh-if-stale")):
            snap = {"pack": {"check": state, "staleTop": ["한글" * 200]}}
            raw = cli.render_hook_payload("session-start", snap)
            self.assertIn(hint, raw)
            self.assertLessEqual(len((raw + "\r\n").encode("utf-8")),
                                 cli.HOOK_STDOUT_MAX_BYTES)

    def test_hook_without_mode_defaults_to_session_start(self):
        args = cli.build_parser().parse_args(["--hook"])
        self.assertEqual("session-start", args.hook)

    def test_hook_full_telemetry_stays_in_wire_budget(self):
        snap = {
            "policy": {
                "selectedModel": "swe-2-1-max",
                "policyRevision": "rev-" + "한" * 80,
                "entitlement": {"state": "verifiedFree"},
                "cooldown": {"selected": True, "globalActive": True},
            },
            "pack": {
                "check": "STALE", "generation": "g" * 64, "ageMin": 9999.9,
                "payloadSha256": "p" * 64,
                "staleTop": ["한글" * 80, "x/" * 80],
            },
            "scopeLease": {
                "blocking": 99, "expired": 99,
                "targetDecision": {"allowed": False, "conflictingLeaseCount": 99},
            },
            "memsync": {"ageSec": 999999, "grokFlag": True},
            "env": {"state": "degraded"},
            "route": {
                "intent": "intent-" + "한" * 60,
                "skill": "skill-" + "글" * 60,
                "routeSource": "router-fallback",
            },
        }
        for mode in ("session-start", "user-prompt"):
            raw = cli.render_hook_payload(mode, snap)
            self.assertLessEqual(len((raw + "\r\n").encode("utf-8")),
                                 cli.HOOK_STDOUT_MAX_BYTES)
            ctx = json.loads(raw)["hookSpecificOutput"]["additionalContext"]
            self.assertLessEqual(len(ctx.encode("utf-8")), cli.HOOK_CONTEXT_MAX_BYTES)
            self.assertIn("Pre-ask: self-investigate first", ctx)

    def test_for_codemode_under_900_bytes(self):
        rc, out = _run_main(["--ask", "chat verify", "--for-codemode", "--skip-memsync"])
        self.assertEqual(0, rc)
        self.assertTrue(out.startswith("cm-start "), out)
        self.assertLessEqual(len(out.encode("utf-8")), 900)

    def test_project_checkpoint_hint_is_bounded_and_private(self):
        import os
        import memsync
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
                "MEMSYNC_REPO": temp, "MEMSYNC_HOME": temp, "MEMSYNC_TEMP": temp,
                "MEMSYNC_NO_CHANNEL": "1", "MEMSYNC_ACTIVITY_SIGNAL": "0"}):
            cmd = [sys.executable, "-B", memsync.__file__, "progress", "--agent", "codex",
                   "--session", "private-writer", "--checkpoint", "--if-version", "0",
                   "--text", "private-payload", "--task"]
            def create(task):
                res = subprocess.run(cmd + [task], capture_output=True)
                self.assertEqual(res.returncode, 0, res.stderr)
                return json.loads(res.stdout)["receipt"]["id"]
            def render(mode, prompt="", cwd=temp):
                data = json.dumps({"cwd": cwd, "prompt": prompt})
                with patch.object(cli.sys, "stdin", io.StringIO(data)):
                    rc, out = _run_main(["--hook", mode, "--root", temp])
                self.assertEqual(rc, 0)
                ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
                self.assertLessEqual(len(out.encode()), cli.HOOK_STDOUT_MAX_BYTES)
                self.assertLessEqual(len(ctx.encode()), cli.HOOK_CONTEXT_MAX_BYTES)
                self.assertNotIn("private-", out)
                return ctx
            one = create("private-a")
            db = Path(memsync.P().journal)
            before = db.read_bytes()
            self.assertIn("--receipt " + one, render("session-start"))
            self.assertIn("--receipt " + one, render("user-prompt", "이어서 진행해 주세요"))
            self.assertNotIn(one, render("user-prompt", "계속", str(ROOT)))
            self.assertEqual(db.read_bytes(), before)
            two = create("private-b")
            self.assertNotIn("--receipt", render("user-prompt", "continue"))
            self.assertNotIn("--receipt", render("user-prompt", "private-a private-b"))
            self.assertIn(one, render("user-prompt", "private-a 이어서"))
            self.assertIn(two, render("user-prompt", "private-b 계속"))
            db.write_bytes(before)
            self.assertIn("HOLD", render("session-start"))
            self.assertNotIn(one, render("user-prompt", "private-a"))

    def test_hook_session_start_and_user_prompt_under_byte_cap_without_prompt_leak(self):
        import io
        from unittest.mock import patch
        secret_prompt = "PRIVATE_CANARY_TOKEN_999 check chat verify 한글"
        payload = json.dumps({"hookEventName": "UserPromptSubmit", "prompt": secret_prompt}, ensure_ascii=False)
        with patch.object(cli, "check_cockpit", side_effect=AssertionError("hook must not call check_cockpit")):
            for mode, expected_evt in (("session-start", "SessionStart"), ("user-prompt", "UserPromptSubmit")):
                with patch.object(cli.sys, "stdin", io.StringIO(payload)):
                    rc, out = _run_main(["--hook", mode])
                self.assertEqual(0, rc)
                self.assertLessEqual(len(out.encode("utf-8")), cli.HOOK_STDOUT_MAX_BYTES)
                doc = json.loads(out)
                hso = doc["hookSpecificOutput"]
                self.assertEqual(hso["hookEventName"], expected_evt)
                ctx = hso["additionalContext"]
                self.assertLessEqual(len(ctx.encode("utf-8")), cli.HOOK_CONTEXT_MAX_BYTES)
                self.assertIn("AWX fixed-core v1", ctx)
                self.assertIn("Pre-ask: self-investigate first", ctx)
                self.assertIn("no request_user_input_async before local lookup/alternatives", ctx)
                self.assertIn("hold only blocked external lanes", ctx)
                self.assertIn("continue independent work", ctx)
                self.assertNotIn("PRIVATE_CANARY_TOKEN_999", ctx)
                if mode == "user-prompt":
                    self.assertIn("route:", ctx)
                else:
                    self.assertNotIn("route:", ctx)

    def test_hook_user_prompt_router_fallback_route_source_and_no_prompt_leak(self):
        from unittest.mock import patch
        import dot_tool_pick
        secret_prompt = "PRIVATE_CANARY_TOKEN_999 asset preservation inventory"
        pick_doc = {
            "intent": None,
            "skill": None,
            "routerFallback": {
                "status": "resolved",
                "intent": "goal-asset-preservation",
                "primary": "demo1-goal-asset-preservation",
            },
        }
        with patch.object(dot_tool_pick, "pick", return_value=pick_doc):
            snap = cli.collect_hook_snapshot(
                ROOT, Path.home() / ".codex", [], "user-prompt",
                ask=secret_prompt)
        route = snap["route"]
        self.assertEqual(route["intent"], "goal-asset-preservation")
        self.assertEqual(route["skill"], "demo1-goal-asset-preservation")
        self.assertEqual(route["routeSource"], "router-fallback")
        self.assertNotIn(secret_prompt, json.dumps(route, ensure_ascii=False))

        raw = cli.render_hook_payload("user-prompt", snap)
        self.assertLessEqual(len(raw.encode("utf-8")), cli.HOOK_STDOUT_MAX_BYTES)
        ctx = json.loads(raw)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("route:", ctx)
        self.assertIn("skill=demo1-goal-asset-preservation", ctx)
        self.assertIn("src=router-fallback", ctx)
        self.assertNotIn(secret_prompt, ctx)

    def test_hook_user_prompt_static_skill_is_name_and_source_static(self):
        from unittest.mock import patch
        import dot_tool_pick
        pick_doc = {
            "intent": "db-check",
            "skill": {"name": "demo1-db-agent-cli"},
        }
        with patch.object(dot_tool_pick, "pick", return_value=pick_doc):
            snap = cli.collect_hook_snapshot(
                ROOT, Path.home() / ".codex", [], "user-prompt", ask="lmsdb")
        self.assertEqual(snap["route"]["skill"], "demo1-db-agent-cli")
        self.assertEqual(snap["route"]["routeSource"], "static")

    def test_for_codemode_router_fallback_skill_under_900_bytes(self):
        rc, out = _run_main([
            "--ask", "asset preservation inventory", "--for-codemode",
            "--skip-memsync"])
        self.assertEqual(0, rc)
        self.assertIn("pick skill=demo1-goal-asset-preservation", out)
        self.assertIn("src=router-fallback", out)
        self.assertLessEqual(len(out.encode("utf-8")), 900)

    def test_clip_utf8_lines_handles_multibyte_boundaries(self):
        long_kr = "한글테스트_" * 100
        clipped = cli._clip_utf8_lines([long_kr, "second"], 120)
        self.assertLessEqual(len(clipped.encode("utf-8")), 120)
        clipped.encode("utf-8").decode("utf-8")


class TurnStartSubprocessTest(unittest.TestCase):
    """Proves the file stays runnable standalone with `python -B`."""

    def test_standalone_compact(self):
        proc = subprocess.run(
            [sys.executable, "-B",
             str(ROOT / "scripts" / "codex_turn_start_cli.py"),
             "--ask", "chat verify", "--compact", "--skip-memsync"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60, cwd=str(ROOT))
        self.assertEqual(0, proc.returncode, proc.stderr[:400])
        self.assertLessEqual(
            len([ln for ln in proc.stdout.splitlines() if ln.strip()]),
            25)


class TurnStartCockpitDietAndProbeTest(unittest.TestCase):
    def test_ctx_pack_stale_and_unknown_diet_hints(self):
        with patch.object(cli, "_mod", return_value=None):
            stale, check, top = cli._ctx_pack_stale(ROOT, ROOT, {"ok": True, "age_min": 1})
        self.assertEqual((True, "UNKNOWN", []), (stale, check, top))
        unknown_hints = cli._token_diet_hints({"ctxPack": {"check": "UNKNOWN", "stale": True}})
        self.assertTrue(any("--digest" in h for h in unknown_hints), unknown_hints)
        missing_hints = cli._token_diet_hints({"ctxPack": {"check": "MISSING", "stale": True}})
        self.assertTrue(any("--refresh-if-stale" in h for h in missing_hints), missing_hints)

    def test_collect_report_skips_cockpit_http_get_when_probe_chat_false(self):
        with patch.object(cli, "_mod") as load_mod:
            cockpit = load_mod.return_value
            cockpit.paths_default.return_value = {"dispatch": ROOT}
            cockpit.collect.return_value = {"chat": {"status": "not-run"}}
            row = cli.check_cockpit(ROOT, ROOT, probe_chat=False)
        cockpit.collect.assert_called_once_with({"dispatch": ROOT}, queue_index=False, probe_chat=False)
        self.assertEqual("ok", row["status"])
        self.assertEqual({"status": "not-run"}, row["chat"])

    def test_render_for_codemode_shows_not_run_without_check_live(self):
        rc, out = _run_main(["--ask", "chat verify", "--for-codemode", "--skip-memsync"])
        self.assertEqual(0, rc)
        self.assertIn("chat=not-run", out)

    def test_check_live_performs_single_http_probe_without_cockpit_duplicate(self):
        import vibe_cockpit
        import vibe_preflight

        with patch.object(vibe_preflight, "check_live",
                          return_value={"status": "ok", "up": True, "code": 200, "ms": 7}) as pre_live, \
                patch.object(vibe_cockpit, "sec_http",
                             side_effect=AssertionError("duplicate cockpit HTTP GET")) as cp_http, \
                patch.object(cli, "check_env_session", return_value={"status": "ok", "state": "ok"}):
            rep = cli.collect_report(_args("--ask", "chat verify", "--check-live", "--skip-memsync"))
        pre_live.assert_called_once()
        cp_http.assert_not_called()
        self.assertEqual({"ok": True, "code": 200, "ms": 7}, rep["checks"]["cockpit"]["chat"])

    def test_json_and_for_codemode_flags_are_mutually_exclusive(self):
        with patch.object(cli, "collect_report", side_effect=AssertionError("must reject before collect")):
            for argv in (["--json", "--for-codemode"], ["--for-codemode", "--json"]):
                buf = io.StringIO()
                err = io.StringIO()
                with redirect_stdout(buf), patch.object(cli.sys, "stderr", err):
                    with self.assertRaises(SystemExit) as cm:
                        cli.main(argv)
                self.assertEqual(2, cm.exception.code)
                self.assertEqual("", buf.getvalue())

    def test_json_output_enforces_report_byte_cap(self):
        rc, out = _run_main([
            "--ask", "A" * 4000,
            "--target", ",".join(f"scripts/file_{i}.py" for i in range(40)),
            "--json", "--skip-memsync",
        ])
        self.assertEqual(0, rc)
        self.assertLessEqual(len(out.encode("utf-8")), cli.JSON_MAX_BYTES)
        doc = json.loads(out)
        self.assertEqual("demo1.turn-start.v1", doc["schemaVersion"])
        self.assertLessEqual(len(doc["ask"]), cli.CAP)

        oversized = {
            "schemaVersion": "demo1.turn-start.v1",
            "generatedAt": "2026-12-05 00:00:00 KST",
            "ask": "B" * 4000,
            "targets": [f"scripts/path_{i}.py" for i in range(100)],
            "checks": {"preflight": {"status": "warn", "detail": "C" * 12000}},
            "warnChecks": ["preflight"],
        }
        bounded = cli.render_json(oversized)
        self.assertLessEqual(len(bounded.encode("utf-8")), cli.JSON_MAX_BYTES)
        parsed = json.loads(bounded)
        self.assertTrue(parsed.get("jsonTruncated"))

        edge = {"schemaVersion": "demo1.turn-start.v1", "pad": ""}
        base_len = len(json.dumps(edge, ensure_ascii=False, indent=1).encode("utf-8"))
        edge["pad"] = "x" * (cli.JSON_MAX_BYTES - base_len)
        self.assertEqual(len(json.dumps(edge, ensure_ascii=False, indent=1).encode("utf-8")), cli.JSON_MAX_BYTES)
        raw_out = cli.render_json(edge)
        wire_crlf = (raw_out + "\n").replace("\n", "\r\n").encode("utf-8")
        self.assertLessEqual(len(wire_crlf), cli.JSON_MAX_BYTES)

    def test_read_hook_stdin_skips_when_windows_pipe_empty(self):
        with patch.object(cli, "_stdin_has_data_windows", return_value=False):
            self.assertEqual({}, cli._read_hook_stdin())

    def test_hook_peer_campaign_line_fits_wire_budget(self):
        snap = {
            "pack": {"check": "FRESH", "staleTop": []},
            "peer": {"campaign": "eco-synergy-20261213", "stage": "ANALYZE_STATE", "claims": 1},
        }
        raw = cli.render_hook_payload("session-start", snap)
        self.assertLessEqual(len((raw + "\r\n").encode("utf-8")), cli.HOOK_STDOUT_MAX_BYTES)
        ctx = json.loads(raw)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("peer: agy_camp=eco-synergy-20261213:ANALYZE_STATE claims=1", ctx)


if __name__ == "__main__":
    unittest.main()
