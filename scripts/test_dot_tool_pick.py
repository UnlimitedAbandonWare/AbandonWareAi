import json
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from contextlib import redirect_stdout, redirect_stderr

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dot_tool_pick.py"
sys.path.insert(0, str(SCRIPT.parent))
import dot_tool_pick as picker


class SkillEvidenceRouteTest(unittest.TestCase):
    def test_skydive_entry_precedes_commands_and_never_echoes_payload(self):
        import vibe_preflight
        for text, skill in (
            ("[SD접수] 상태 조회 | 데빈 결과 조회 어디까지 했어?", "demo1-skydive-intake"),
            ("[SD접수] 문안 작성 | 커밋해 줘라고 쓰는 문안을 작성해 줘.", "demo1-skydive-intake"),
            ("$demo1-skydive-intake [SD접수] 연결 확인 | 작은새", "demo1-skydive-intake"),
            ("[SD개발] | 인증 API의 토큰 만료 처리 수정해 줘", "demo1-skydive-develop"),
            ("로그: [SD개발] 서버 재시작해 줘", None),
            ("화면: 데모원 워커를 재시작해 줘", None),
            ("“데모원 워커를 재시작해 줘”", None),
            ("> 데모원 워커를 재시작해 줘", None),
            ("[SD개발] | 로그: 오류 처리 수정해 줘.", None),
            ("[SD개발] 파일 수정해 줘. 아니, 그만.", None),
            ("[SD모름] 커밋해 줘", None),
        ):
            with self.subTest(text=text):
                result = picker.pick(ROOT, text)
                self.assertEqual(vibe_preflight.tool_pick_route(result)["skill"], skill)
                self.assertEqual(result["executionStatus"], "NOT_RUN")
                self.assertFalse(result["primaryCommand"])
                self.assertFalse(result["preflight"].get("nextCommand"))
                self.assertNotIn(text, json.dumps(result, ensure_ascii=False))

    def test_partial_cache_is_ignored_without_refresh(self):
        scored = [(-1, i, {"id": n}) for i, n in enumerate(("a", "b"))]
        with mock.patch("uaw_dynamic_skill_bridge.load_fresh_cache",
                        return_value={"errors": ["scan-failed"]}), \
                mock.patch("uaw_dynamic_skill_bridge.rank_skills") as rank:
            self.assertEqual(picker._uaw_reweight(ROOT, scored, cached_only=True), (scored, None))
            self.assertIsNone(picker._uaw_field(ROOT, ["a", "b"], cached_only=True))
            rank.assert_not_called()

    def test_korean_primary_and_browser_guard(self):
        audit, browser = "demo1-session-friction-audit", "demo1-browser-quality"
        mixed = "가상 브라우저로 에이전트 스킬의 성능 계량 안정성을 로그에서 확인해 줘"
        cases = [(mixed, audit, browser), ("스킬 추천 실패 분석", audit, None),
                 ("에이전트 계량을 확인해줘", audit, None),
                 ("채팅 오류와 취소를 가상 브라우저에서 확인해 줘", browser, None),
                 ("에이전트 스킬 실패 로그 분석, 브라우저 열지 마", audit, None),
                 ("에이전트 성능 로그 분석 브라우저 열지 마", audit, None),
                 ("스킬 랭킹은 제외하고 에이전트 로그 분석", audit, None),
                 ("에이전트 실패 로그 분석. 채팅 오류만 분류", audit, None),
                 ("채팅 오류와 취소 확인. 브라우저는 열지 마", None, None),
                 ("세션 마찰 분석은 하지 않아", None, None),
                 ("브라우저 열지 말고 에이전트 로그 분석", audit, None),
                 ("세션 효율", audit, None), ("세션 마찰 로그 분석", audit, None),
                 ("에이전트 로그인 장애", None, None), ("게임 스킬 성능 로그 분석", None, None),
                 ("에이전트 로그 분석하지 마", None, None),
                 ("에이전트 스킬 성능 로그 분석 지시서만 작성", None, None)]
        with mock.patch("uaw_dynamic_skill_bridge.load_fresh_cache", return_value=None), \
                mock.patch.object(picker, "_load_positive_stats", return_value={}):
            for ask, primary, guard in cases:
                with self.subTest(ask=ask):
                    picked = picker.pick(ROOT, ask)
                    fallback = picker._vibe_router_fallback(ROOT, ask, "", "test")
                    self.assertEqual(picked["executionStatus"], "NOT_RUN")
                    self.assertEqual(fallback["executionStatus"], "NOT_RUN")
                    self.assertEqual(fallback["status"], "resolved")
                    for name in ((picked.get("skill") or {}).get("name"), fallback.get("primary")):
                        if primary:
                            self.assertEqual(name, primary)
                        else:
                            self.assertNotIn(name, (audit, browser))
                    if primary != browser:
                        self.assertEqual(browser in picked.get("skillLoadout", []), bool(guard))
                        self.assertEqual(fallback.get("optional") == browser, bool(guard))
            rank = picker.pick(ROOT, "스킬 랭킹")
            self.assertEqual((rank["intent"], rank["executionStatus"]), ("uaw-bridge", "NOT_RUN"))
            for text in ("게임 스킬 랭킹", "스킬 랭킹은 하지 마", "스킬 랭킹 지시서만 작성"):
                self.assertNotEqual(picker.pick(ROOT, text)["intent"], "uaw-bridge")


class ScopedReportRouteTest(unittest.TestCase):
    def test_result_workflow_design_does_not_request_ids_or_start_work(self):
        for ask in ("Devin 결과 회수와 독립 검증 스킬 개선",
                    "Devin 배정·결과 회수·독립 검증 연계를 위한 기존 스킬을 개량해 줘",
                    "Improve the skill workflow for Devin results and verification"):
            with self.subTest(ask=ask):
                result = picker.pick(ROOT, ask)
                self.assertEqual(result["preflight"]["status"], "no-tool-needed")
                self.assertFalse(result["primaryCommand"])
                self.assertFalse(result["fallbacks"])

    def test_result_lookup_still_requires_an_id_even_in_workflow_discussion(self):
        for ask in ("Devin 결과 조회", "스킬 개선 전에 Devin 결과 확인",
                    "show Devin results for workflow design",
                    "Improve the workflow after you retrieve Devin results",
                    "Improve the workflow for Devin results, then fetch them",
                    "Fetch them first and improve the workflow for Devin results",
                    "Devin 결과 회수와 독립 검증 스킬 개선, 그 전에 가져와",
                    "Devin 결과를 회수한 뒤 스킬 개선해 줘",
                    "Devin 결과부터 회수. 그다음 스킬 개선해 줘",
                    "Devin 결과 회수를 마친 다음 스킬을 개선해 줘",
                    "Devin 결과 회수와 독립 검증 스킬 개선, 그 전에 결과 가져와",
                    "스킬 개선과 Devin 결과 회수해 줘",
                    "스킬 개선 전에 Devin 결과를 가져와"):
            result = picker.pick(ROOT, ask)
            self.assertEqual(result["intent"], "devin-result")
            self.assertEqual(result["preflight"]["status"], "held")
            self.assertFalse(result["primaryCommand"])

    def test_report_path_keeps_one_format_check(self):
        report = "data/agent-handoff/devin-fixture/report.md"
        result = picker.pick(ROOT, f"handoff report check for {report} only")
        self.assertIn(f'--report "{report}"', result["primaryCommand"])
        self.assertEqual(result["fallbacks"], [])

    def test_managed_result_uses_exact_run_id(self):
        result = picker.pick(ROOT, "handoff report for devin result run-id example-run only")
        self.assertEqual(result["intent"], "devin-result")
        self.assertEqual(result["primaryCommand"], "python -B scripts/devin_runner.py result example-run")

# [WHY 2026-11-25] Hermetic speed: every pick() consults
# uaw_dynamic_skill_bridge.rank_skills, which on a cold cache rescans up to
# 60 rollout files under ~/.codex/sessions (~5s; FallbackPreflightTest's
# tempdir roots can never hit the real cache => ~35s of suite time).
# UAW_SESSIONS_DIR is the bridge's documented isolation knob — an empty dir
# fails soft to neutral weights, which is all the routing contract needs.
os.environ["UAW_SESSIONS_DIR"] = str(
    ROOT / "data/agent-handoff/devin-sub/"
         "20261125-153359-devin20-w11-skill-router-and-too-204c0f"
         "/empty-sessions")


# [WHY 2026-11-25] Suite speed: ~200 run() calls each spawned a fresh
# interpreter (~0.35s each => ~89s suite). picker.main(argv) exercises the
# same argparse -> JSON/text contract in-process; the real argv/env
# subprocess boundary stays covered by _run_cv06 (cp949/UTF-8) and
# FallbackPreflightTest.test_text_cli_discloses_unavailable_and_not_run.
def run(*args):
    buf, err = io.StringIO(), io.StringIO()
    code = 0
    try:
        with redirect_stdout(buf), redirect_stderr(err):
            code = picker.main([*map(str, args), "--root", str(ROOT)])
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
    return code, buf.getvalue().strip()


def pick(ask):
    code, out = run(ask)
    return code, json.loads(out) if out else {}


class DotToolPickTest(unittest.TestCase):
    """트리거 표가 ask -> 정답 도구+스킬+정확한 CLI로 매핑되는지 고정."""

    def _expect(self, ask, intent, cmd_part, skill=None):
        code, out = pick(ask)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["intent"], intent, out)
        self.assertIn(cmd_part, out["primaryCommand"])
        for key in ("intent", "skill", "primaryCommand", "fallbacks",
                    "verifiedExisting", "syntaxHint"):
            self.assertIn(key, out)
        if skill:
            self.assertEqual(out["skill"]["name"], skill)
            self.assertTrue(out["skill"]["exists"], out)
            self.assertTrue(out["skill"]["frontmatterOk"], out)
        self.assertTrue(out["verifiedExisting"], out)
        self.assertEqual(out["executionStatus"], "NOT_RUN")
        return out

    def test_db_check(self):
        self._expect("check db tables and rows in lmsdb", "db-check",
                     "db_agent.py", skill="demo1-db-agent-cli")

    def test_channel(self):
        self._expect("post DONE ack to the channel", "channel-io",
                     "chan.py")

    def test_devin_dispatch(self):
        self._expect("queue a devin offload PASTE_DEVIN brief",
                     "devin-dispatch", "devin_runner.py dispatch")

    def test_meta_display_restart(self):
        out = self._expect("restart meta display 18180 and verify",
                           "meta-display-restart",
                           "python -B scripts/chat_patch_verify_cycle.py --target main --skip-build-if-unchanged")
        self.assertTrue(any("safe_service_port_ctl.py" in f
                            for f in out["fallbacks"]))

    def test_focus_smoke(self):
        self._expect("run focus gemini live smoke", "focus-live-smoke",
                     "DEMO1-NOVA-FOCUS.md")

    def test_lease(self):
        out = self._expect("claim a file scope lease", "lease-scope",
                           "agent_scope_lease.py")
        self.assertIn("claim", out["syntaxHint"])

    def test_coop_verify(self):
        out = self._expect("coop verify writer flow", "coop-verify",
                           "coop_verify.py",
                           skill="awx-cooperative-verification")
        self.assertIn("run-once", out["syntaxHint"])

    def test_checkpoint(self):
        self._expect("checkpoint preimage before edit", "work-checkpoint",
                     "codex_work_checkpoint.py begin",
                     skill="demo1-work-ledger")

    def test_mrbd_visual(self):
        out = self._expect("mrbd 600x600 lens visual gate", "mrbd-visual-gate",
                           "mrbd_visual_gate.py")
        self.assertTrue(any("lens_visual_check" in f
                            for f in out["fallbacks"]))

    def test_memory_drift(self):
        self._expect("drift check standing decisions memory pack",
                     "memory-drift", "DOT_MEMORY_PACK.md")

    def test_notepad_pipeline(self):
        out = self._expect("notepad pipeline guide for agent queue",
                           "notepad-db-pipeline", "db_agent.py tables")
        self.assertTrue(any("chan.py" in f for f in out["fallbacks"]))
        self.assertIn("메모장", out["syntaxHint"])

    def test_no_match_falls_back_to_router(self):
        code, out = pick("zzzq unmapped frobnicate")
        self.assertEqual(code, 0, out)
        self.assertIsNone(out["intent"])
        self.assertIn("demo1_vibe_skill_router.py resolve",
                      out["primaryCommand"])

    def test_verify_all_mapped_paths_exist(self):
        code, out = run("--verify")
        doc = json.loads(out)
        self.assertTrue(doc["allOk"], out)
        self.assertEqual(code, 0, out)

    def test_table_prints_markdown(self):
        code, out = run("--table")
        self.assertEqual(code, 0, out)
        self.assertIn("db_agent.py", out)
        self.assertIn("chan.py", out)
        self.assertIn("devin_runner.py", out)
        self.assertIn("dot_bat_run.py", out)
        self.assertIn("DEMO1-NOVA-FOCUS.md", out)

    def test_text_mode_one_line(self):
        code, out = run("check db tables", "--text")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIn("intent=db-check", out)


class FallbackPreflightTest(unittest.TestCase):
    ASK = "zzzq unmapped frobnicate"
    PATHS = ("scripts/demo1_vibe_skill_router.py",
             "scripts/demo1_tool_placement_scan.py",
             "scripts/dot_tool_pick.py")

    def make_files(self, root, paths):
        for rel in paths:
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("raise AssertionError('must not execute')\n", encoding="utf-8")

    def test_missing_fallbacks_are_not_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            out = picker.pick(Path(directory), self.ASK)
        self.assertFalse(out["verifiedExisting"], out)
        self.assertEqual(out["missingPaths"], list(self.PATHS))
        self.assertEqual(out["executionStatus"], "NOT_RUN")
        self.assertEqual(out["preflight"]["status"], "unavailable")
        self.assertEqual(out["preflight"]["nextAction"], "report-unavailable")
        self.assertIsNone(out["preflight"]["nextCommand"])

    def test_missing_primary_selects_present_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_files(root, self.PATHS[1:])
            out = picker.pick(root, self.ASK)
        self.assertFalse(out["verifiedExisting"], out)
        self.assertEqual(out["preflight"]["reason"], "primary-missing")
        self.assertEqual(out["preflight"]["nextAction"], "use-available-fallback")
        self.assertEqual(out["preflight"]["nextCommand"], out["fallbacks"][0])

    def test_available_files_do_not_claim_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_files(root, self.PATHS)
            with mock.patch("subprocess.run") as run, \
                    mock.patch.object(Path, "open", side_effect=AssertionError("metadata only")):
                out = picker.pick(root, self.ASK)
            run.assert_not_called()
        self.assertTrue(out["verifiedExisting"], out)
        self.assertEqual(out["executionStatus"], "NOT_RUN")
        self.assertEqual(out["preflight"]["nextCommand"], out["primaryCommand"])
        self.assertEqual(out["preflight"]["nextAction"], "run-primary-command")

    def test_denied_primary_is_not_retried_or_routed_around(self):
        self.assert_probe_failure(PermissionError, "denied", "primary-denied", "stop-denied-path")

    def test_probe_error_is_distinct_from_missing(self):
        self.assert_probe_failure(OSError, "error", "primary-probe-error", "inspect-probe-failure")

    def assert_probe_failure(self, error_type, status, reason, action):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_files(root, self.PATHS)
            original_stat = Path.stat
            denied_calls = []

            def probe(path, *args, **kwargs):
                if path == root / self.PATHS[0]:
                    denied_calls.append(path)
                    raise error_type("synthetic private error detail")
                return original_stat(path, *args, **kwargs)

            with mock.patch.object(Path, "stat", probe):
                out = picker.pick(root, self.ASK)
        self.assertEqual(len(denied_calls), 1)
        self.assertFalse(out["verifiedExisting"], out)
        self.assertEqual(out["preflight"]["status"], status)
        self.assertEqual(out["preflight"]["reason"], reason)
        self.assertEqual(out["preflight"]["nextAction"], action)
        self.assertIsNone(out["preflight"]["nextCommand"])
        self.assertEqual(out["missingPaths"], [])
        self.assertNotIn("synthetic private error detail", json.dumps(out))

    def test_directory_is_not_an_available_script(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / self.PATHS[0]).mkdir(parents=True)
            out = picker.pick(root, self.ASK)
        self.assertFalse(out["verifiedExisting"], out)
        self.assertEqual(out["preflight"]["checks"][0]["reason"], "not-a-file")

    def test_text_cli_discloses_unavailable_and_not_run(self):
        with tempfile.TemporaryDirectory() as directory:
            proc = subprocess.run([sys.executable, "-B", str(SCRIPT), self.ASK,
                                   "--root", directory, "--text"],
                                  capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        self.assertIn("availability=unavailable", proc.stdout)
        self.assertIn("execution=NOT_RUN", proc.stdout)
        self.assertIn("next=report-unavailable", proc.stdout)


class GuidanceBoundaryTest(unittest.TestCase):
    ASK = FallbackPreflightTest.ASK
    PATHS = FallbackPreflightTest.PATHS
    make_files = FallbackPreflightTest.make_files

    def test_missing_primary_text_and_hint_use_present_fallback(self):
        self.check_guidance(self.PATHS[1:], "use-available-fallback", picker.SCAN_FALLBACK)

    def test_all_missing_text_and_hint_do_not_suggest_execution(self):
        self.check_guidance((), "report-unavailable", None)

    def test_denied_text_and_hint_do_not_suggest_execution_or_fallback(self):
        self.check_guidance(self.PATHS, "stop-denied-path", None, PermissionError)

    def test_error_text_and_hint_do_not_suggest_execution_or_fallback(self):
        self.check_guidance(self.PATHS, "inspect-probe-failure", None, OSError)

    def test_available_positive_control_keeps_primary(self):
        self.check_guidance(self.PATHS, "run-primary-command", picker.ROUTER_FALLBACK)

    def check_guidance(self, paths, action, command, error_type=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.make_files(root, paths)
            original_stat = Path.stat
            primary_probes = []

            def probe(path, *args, **kwargs):
                if path == root / self.PATHS[0]:
                    primary_probes.append(path)
                    if error_type:
                        raise error_type("synthetic private error detail")
                return original_stat(path, *args, **kwargs)

            json_output, text_output = io.StringIO(), io.StringIO()
            with mock.patch.object(Path, "stat", probe), \
                    mock.patch.object(Path, "open", side_effect=AssertionError("metadata only")), \
                    mock.patch("subprocess.run") as run:
                with redirect_stdout(json_output):
                    self.assertEqual(picker.main([self.ASK, "--root", directory]), 0)
                with redirect_stdout(text_output):
                    self.assertEqual(picker.main([self.ASK, "--root", directory, "--text"]), 0)
                run.assert_not_called()
            self.assertEqual(len(primary_probes), 2)  # once per independent CLI rendering
        doc, text = json.loads(json_output.getvalue()), text_output.getvalue().strip()
        # [WHY 2026-11-26] e05: emitted commands substitute the real ask for the
        # '<ask>' template token, so expected strings are the resolved forms.
        resolved_command = (picker._resolve_ask_cmd(command, self.ASK)
                            if command else None)
        self.assertEqual(
            doc["primaryCommand"],
            picker._resolve_ask_cmd(picker.ROUTER_FALLBACK, self.ASK))
        self.assertEqual(doc["preflight"]["nextCommand"], resolved_command)
        self.assertEqual(doc["preflight"]["nextAction"], action)
        self.assertEqual(doc["executionStatus"], "NOT_RUN")
        self.assertIn("execution=NOT_RUN", text)
        self.assertIn("next=" + action, text)
        self.assertEqual(len(text.splitlines()), 1)
        self.assertNotIn("synthetic private error detail", json_output.getvalue() + text)
        with self.subTest(boundary="text"):
            if resolved_command:
                self.assertIn("run: " + resolved_command, text)
                if action == "use-available-fallback":
                    self.assertNotIn("demo1_vibe_skill_router.py", text)
            else:
                self.assertIn("action: " + action, text)
                for instruction in ("run:", "python", "resolve", "--table", "fallback"):
                    self.assertNotIn(instruction, text)
        with self.subTest(boundary="json-hint"):
            if action == "run-primary-command":
                self.assertIn("router", doc["syntaxHint"])
            else:
                self.assertEqual(doc["syntaxHint"], resolved_command or action)


class RecipeTest(unittest.TestCase):
    """[WHY 2026-10-25] --recipe <intent> emits the exact copy-paste 1-liner
    for the top-15 dot workflows so flags are never re-derived after
    compaction. Recipes recommend only; executionStatus stays NOT_RUN."""

    CANONICAL = (
        "compile", "deploy-18180", "smoke-focus", "smoke-chat", "git-commit",
        "db-query", "journal-resume", "lease-scan", "mrbd-gate", "lens-gate",
        "verify-cmd", "brief-check", "parallel-preflight", "oauth-sync",
        "channel-tail",
    )
    MARKERS = {
        "compile": "gradlew.bat compileJava",
        "deploy-18180": "chat_patch_verify_cycle.py --target main --skip-build-if-unchanged",
        "smoke-focus": "DEMO1-NOVA-FOCUS.md",
        "smoke-chat": "Verify-Chat-Fast.bat",
        "git-commit": "agent_git_vibe_commit.py",
        "db-query": "db_agent.py preset counts",
        "journal-resume": "work_journal.py list --active",
        "lease-scan": "agent_scope_lease.py who",
        "mrbd-gate": "mrbd_visual_gate.py",
        "lens-gate": "lens_visual_check.cjs",
        "verify-cmd": "run_verified_command.py",
        "brief-check": "devin_brief_lint.py",
        "parallel-preflight": "codex_parallel_preflight.py",
        "oauth-sync": "chatgpt_oauth_flow.py sync-models",
        "channel-tail": "chan.py tail",
    }

    def test_verified_recipe_includes_original_pinned_reference(self):
        code, out = run("--recipe", "verify-cmd", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["executionStatus"], "NOT_RUN")
        self.assertIn(" status ", doc["fallbacks"][0])
        self.assertIn(" reference ", doc["fallbacks"][1])
        self.assertIn("--receipt-sha256", doc["fallbacks"][1])
        self.assertIn("--evidence-context", doc["fallbacks"][1])

    def test_registry_covers_all_canonical_intents(self):
        for rid in self.CANONICAL:
            self.assertIn(rid, picker.RECIPES)
        self.assertGreaterEqual(len(picker.RECIPES), 15)

    def test_each_recipe_emits_one_line_command(self):
        for rid in self.CANONICAL:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid)
                self.assertEqual(code, 0, out)
                self.assertEqual(len(out.splitlines()), 1, out)
                self.assertIn(self.MARKERS[rid], out)

    def test_recipe_json_has_command_and_not_run(self):
        code, out = run("--recipe", "compile", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertEqual(doc["recipe"], "compile")
        self.assertIn("gradlew.bat", doc["command"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")
        self.assertIn("aliases", doc)
        self.assertIn("why", doc)

    def test_recipe_case_and_alias_matching(self):
        code, out = run("--recipe", "BUILD")
        self.assertEqual(code, 0, out)
        self.assertIn("gradlew.bat", out)

    def test_deploy_recipe_aliases_use_main_verification_cycle(self):
        for alias in ("deploy_18180", "deploy", "Restart 18180", "restart-meta",
                      "reload-18180", "meta-restart"):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias, "--json")
                self.assertEqual(code, 0, out)
                recipe = json.loads(out)
                self.assertEqual(recipe["recipe"], "deploy-18180")
                self.assertEqual(
                    recipe["command"],
                    "python -B scripts/chat_patch_verify_cycle.py --target main --skip-build-if-unchanged",
                )
                self.assertEqual(recipe["fallbacks"], [])
                self.assertEqual(recipe["executionStatus"], "NOT_RUN")

    def test_brief_recipe_keeps_verification_scoped_to_the_brief(self):
        code, out = run("--recipe", "brief-check", "--json")
        self.assertEqual(code, 0, out)
        recipe = json.loads(out)
        self.assertIn("devin_brief_lint.py <brief-file>", recipe["command"])
        self.assertEqual(recipe["fallbacks"], [])

    def test_recipe_list_covers_all_ids(self):
        code, out = run("--recipe", "list")
        self.assertEqual(code, 0, out)
        for rid in self.CANONICAL:
            self.assertIn(rid, out)
        self.assertIn("gradlew.bat", out)

    def test_list_recipes_flag_alias(self):
        code, out = run("--list-recipes")
        self.assertEqual(code, 0, out)
        for rid in self.CANONICAL:
            self.assertIn(rid, out)

    def test_recipe_list_json(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertGreaterEqual(doc["count"], 15)
        for rid in self.CANONICAL:
            self.assertIn(rid, doc["recipes"])
            self.assertTrue(doc["recipes"][rid]["command"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_unknown_recipe_exits_2(self):
        code, out = run("--recipe", "no-such-intent-zzz")
        self.assertEqual(code, 2, out)

    def test_unknown_recipe_json_reports_error(self):
        code, out = run("--recipe", "no-such-intent-zzz", "--json")
        self.assertEqual(code, 2, out)
        doc = json.loads(out)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["error"], "unknown-recipe")
        for rid in self.CANONICAL:
            self.assertIn(rid, doc["known"])

    def test_recipe_does_not_break_ask_mode(self):
        code, out = pick("check db tables and rows in lmsdb")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["intent"], "db-check")

    def test_recipe_lookup_normalizes(self):
        rid, entry = picker.recipe_lookup("  Compile ")
        self.assertEqual(rid, "compile")
        self.assertIn("gradlew.bat", entry["command"])
        rid, _ = picker.recipe_lookup("LENS")
        self.assertEqual(rid, "lens-gate")
        rid, entry = picker.recipe_lookup("zzz-no-match")
        self.assertIsNone(rid)
        self.assertIsNone(entry)


class TaskAliasTest(unittest.TestCase):
    """[WHY 2026-10-25] --task 는 positional ask 의 정확한 별칭이다.
    Grok Bot 기억·루틴·dot 지시서가 `--task "<keywords>"` 를 출력하므로
    flag 경로가 positional 과 동일 결과를 내야 하고, 동시 지정·누락은
    usage error(exit 2)로 명확히 실패함을 고정한다."""

    def test_task_flag_matches_positional_result(self):
        ask = "check db tables and rows in lmsdb"
        code_flag, out_flag = run("--task", ask)
        code_pos, out_pos = run(ask)
        self.assertEqual(code_flag, 0, out_flag)
        self.assertEqual(code_pos, 0, out_pos)
        doc = json.loads(out_flag)
        self.assertEqual(doc, json.loads(out_pos))
        self.assertEqual(doc["intent"], "db-check")

    def test_task_flag_text_mode_one_line(self):
        code, out = run("--task", "check db tables", "--text")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIn("intent=db-check", out)

    def test_task_and_positional_together_is_usage_error(self):
        code, out = run("positional ask", "--task", "flag ask")
        self.assertEqual(code, 2, out)

    def test_neither_task_nor_positional_is_usage_error(self):
        code, out = run()
        self.assertEqual(code, 2, out)


class CommitCrosscheckRecipeTest(unittest.TestCase):
    """[WHY 2026-10-25] wave4: `commit`/`crosscheck` 즉시 레시피 — dot가
    UTF-8 no-BOM 메시지 파일 + conditional_local_git commit 라인과
    crosscheck.py 리포트 클레임 검사기를 압축 후에도 재파생하지 않게 한다."""

    def test_recipe_commit_emits_conditional_local_git_line(self):
        code, out = run("--recipe", "commit")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("UTF8Encoding", out)
        self.assertIn("Reason:", out)
        self.assertIn("Verify:", out)
        self.assertIn("Constraint:", out)
        self.assertIn("conditional_local_git.py commit", out)
        self.assertIn("--preserve-foreign-staged", out)

    def test_recipe_commit_shadows_git_commit_alias(self):
        # wave4: bare `commit`은 conditional_local_git 경로로 해소되고,
        # `git-commit`은 자기 id와 나머지 alias를 그대로 유지한다.
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-commit")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])

    def test_recipe_crosscheck_emits_crosscheck_py(self):
        code, out = run("--recipe", "crosscheck")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("crosscheck.py", out)

    def test_recipe_aliases_resolve(self):
        code, out = run("--recipe", "verify-report")
        self.assertEqual(code, 0, out)
        self.assertIn("crosscheck.py", out)
        code, out = run("--recipe", "conditional-commit")
        self.assertEqual(code, 0, out)
        self.assertIn("conditional_local_git.py", out)

    def test_task_flag_commit_resolves_to_conditional_commit(self):
        code, out = run("--task", "commit")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertEqual(doc["intent"], "conditional-commit", doc)
        self.assertIn("conditional_local_git.py", doc["primaryCommand"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_task_flag_verify_report_resolves_to_crosscheck(self):
        code, out = run("--task", "verify report")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertEqual(doc["intent"], "report-crosscheck", doc)
        self.assertIn("crosscheck.py", doc["primaryCommand"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")


class DotTopTwentyCoverageTest(unittest.TestCase):
    """[WHY 2026-10-25] wave6: dot 상위 20 작업이 --task "<keywords>" 하나로
    정답 기존 도구에 라우팅되는지 표 기반으로 고정한다. 새 도구 금지 — 각
    intent 의 primaryCommand 는 in-repo 파일만 가리키고 check 경로는
    --verify 가 존재를 보증한다."""

    CASES = (
        ("build the project after edits", "gradle-build",
         "gradlew.bat compileJava"),
        ("compile java sources", "gradle-build",
         "gradlew.bat compileJava"),
        ("restart server 18180", "meta-display-restart",
         "chat_patch_verify_cycle.py --target main --skip-build-if-unchanged"),
        ("verify live 18180 health", "verify-live",
         "Verify-Meta-Display.bat"),
        ("lease scan before edits", "lease-scan",
         "lease_conflict_autoflow.py"),
        ("commit owned paths", "conditional-commit",
         "conditional_local_git.py"),
        ("crosscheck report claims", "report-crosscheck",
         "crosscheck.py"),
        ("work journal resume", "journal-resume",
         "work_journal.py list --active"),
        ("oauth route check", "oauth-check",
         "chatgpt_oauth_flow.py status"),
        ("rag debug trail", "rag-debug-trail",
         "Read-RAG-Debug.bat"),
        ("chat sse single send", "chat-sse-send",
         "chat_sse_single_send.py"),
        ("gradle truth gate", "gradle-truth-gate",
         "gradle_truth_gate.ps1"),
        ("secret guard staged scan", "secret-guard",
         "git_secret_guard.ps1"),
        ("db_agent query preset", "db-check", "db_agent.py"),
        ("aux battery snapshot", "aux-battery",
         "resume_card.py --battery-pack"),
        ("handoff report gate", "handoff-report",
         "devin_report_gate.py"),
        ("brief check before send", "brief-check",
         "dot_brief_check.py"),
        ("model default probe", "model-probe",
         "model_default_probe.py"),
        ("server trace digest", "trace-digest",
         "server_trace_digest.py"),
        ("memsync tick", "memsync",
         "memsync.py"),
    )

    def test_twenty_tasks_route_to_right_tool(self):
        self.assertEqual(len(self.CASES), 20)
        misses = []
        for ask, intent, marker in self.CASES:
            with self.subTest(ask=ask):
                code, out = run("--task", ask)
                doc = json.loads(out) if out else {}
                if (code != 0 or doc.get("intent") != intent
                        or marker not in doc.get("primaryCommand", "")):
                    misses.append((ask, doc.get("intent"),
                                   doc.get("primaryCommand")))
                    self.fail("ask=%r -> intent=%r primary=%r (want %r/%s)"
                              % (ask, doc.get("intent"),
                                 doc.get("primaryCommand"), intent, marker))
                for key in ("intent", "skill", "primaryCommand", "fallbacks",
                            "verifiedExisting", "syntaxHint"):
                    self.assertIn(key, doc)
                self.assertTrue(doc["verifiedExisting"], doc)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
        self.assertEqual(misses, [])


class Wave9RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-25] wave9-recipes: friction kit unittest, selective
    WHY-message commit, and completion-audit warmup-plan lookup must be
    reachable as 1-line recipes so dot never re-derives them after
    compaction. Recipes recommend only — executionStatus stays NOT_RUN."""

    def test_recipe_friction_test_emits_unittest_line(self):
        code, out = run("--recipe", "friction-test")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m unittest scripts.friction_kit.test_friction",
                      out)

    def test_recipe_friction_test_alias_normalizes(self):
        code, out = run("--recipe", "friction kit")
        self.assertEqual(code, 0, out)
        self.assertIn("friction_kit.test_friction", out)

    def test_recipe_selective_commit_emits_why_message_line(self):
        code, out = run("--recipe", "selective-commit")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("conditional_local_git.py commit", out)
        self.assertIn("--repo .", out)
        self.assertIn("--message-file", out)
        self.assertIn("--path", out)
        self.assertIn("--preserve-foreign-staged", out)
        self.assertIn("Reason:", out)
        self.assertIn("Verify:", out)
        self.assertIn("Constraint:", out)

    def test_recipe_selective_commit_resolves_to_commit_recipe(self):
        rid, entry = picker.recipe_lookup("selective commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("why-commit")
        self.assertEqual(rid, "commit")
        self.assertIn("--preserve-foreign-staged", entry["command"])

    def test_recipe_warmup_plan_emits_plan_path(self):
        code, out = run("--recipe", "warmup-plan")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave10-completion-audit-warmup-plan-261025", out)
        self.assertIn("WARMUP_PLAN.md", out)

    def test_recipe_warmup_plan_alias(self):
        code, out = run("--recipe", "completion-audit-warmup")
        self.assertEqual(code, 0, out)
        self.assertIn("WARMUP_PLAN.md", out)

    def test_recipe_list_json_includes_new_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("friction-test", doc["recipes"])
        self.assertIn("warmup-plan", doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_new_recipe_json_stays_not_run(self):
        for rid in ("friction-test", "warmup-plan"):
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])


class Wave12RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-25] wave12 dot-tool-pick-wave11-recipes: the wave11
    fast-lane test commands (clg/git-vibe pytest, lease-autoflow unittest,
    scope-lease direct run), the stale-assert triage handoff path, and the
    selective-commit message contract are pinned as 1-line recipes so dot
    never re-derives them after compaction. 추천 전용 — NOT_RUN."""

    W12 = ("test-clg", "test-git-vibe", "test-lease-autoflow",
           "test-scope-lease", "stale-assert-triage")

    def test_recipe_test_clg_emits_pytest_line(self):
        code, out = run("--recipe", "test-clg")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest "
                      "scripts/test_conditional_local_git.py", out)
        self.assertIn("-p no:cacheprovider", out)

    def test_recipe_test_git_vibe_emits_pytest_line(self):
        code, out = run("--recipe", "test-git-vibe")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest "
                      "scripts/test_agent_git_vibe_commit.py", out)
        self.assertIn("-p no:cacheprovider", out)

    def test_recipe_test_lease_autoflow_emits_unittest_line(self):
        code, out = run("--recipe", "test-lease-autoflow")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m unittest "
                      "scripts.test_lease_conflict_autoflow", out)

    def test_recipe_test_scope_lease_emits_direct_run_line(self):
        code, out = run("--recipe", "test-scope-lease")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B scripts/test_agent_scope_lease.py", out)

    def test_recipe_stale_assert_triage_points_at_for_grok(self):
        code, out = run("--recipe", "stale-assert-triage")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave11-stale-assert-triage-261025", out)
        self.assertIn("FOR_GROK.md", out)

    def test_wave12_recipe_aliases_normalize(self):
        for alias, marker in (
                ("clg test", "test_conditional_local_git.py"),
                ("git vibe test", "test_agent_git_vibe_commit.py"),
                ("lease autoflow test", "test_lease_conflict_autoflow"),
                ("scope lease test", "test_agent_scope_lease.py"),
                ("stale assert", "FOR_GROK.md")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_selective_commit_full_message_contract(self):
        code, out = run("--recipe", "selective-commit")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        for marker in ("conditional_local_git.py commit",
                       "--preserve-foreign-staged", "--path",
                       "Reason:", "Verify:", "Constraint:",
                       "UTF8Encoding"):
            self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave12_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W12:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave12_recipe_json_stays_not_run(self):
        for rid in self.W12:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])


class Wave13RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-25] wave13 dot-tool-pick-wave12-recipes: the wave12/13
    verify one-liners (git-ship-release-main, scoped-blocker, git-ship
    pytest lanes) and the wave12 FOR_GROK decision-path listing are pinned
    as 1-line recipes so dot never re-derives them after compaction.
    추천 전용 — NOT_RUN."""

    W13 = ("test-git-ship-release-main", "test-scoped-blocker",
           "test-git-ship", "wave12-decisions")

    def test_recipe_test_git_ship_release_main_emits_pytest_line(self):
        code, out = run("--recipe", "test-git-ship-release-main")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest "
                      "scripts/test_git_ship_release_main.py", out)
        self.assertIn("-p no:cacheprovider", out)

    def test_recipe_test_scoped_blocker_emits_pytest_line(self):
        code, out = run("--recipe", "test-scoped-blocker")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest "
                      "scripts/test_scoped_blocker_recovery.py", out)
        self.assertIn("-p no:cacheprovider", out)

    def test_recipe_test_git_ship_emits_pytest_line(self):
        code, out = run("--recipe", "test-git-ship")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest scripts/test_git_ship.py", out)
        self.assertIn("-p no:cacheprovider", out)

    def test_recipe_wave12_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave12-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave12-", out)
        self.assertIn("FOR_GROK.md", out)

    def test_wave13_recipe_aliases_normalize(self):
        for alias, marker in (
                ("git ship release main test",
                 "test_git_ship_release_main.py"),
                ("scoped blocker test", "test_scoped_blocker_recovery.py"),
                ("git ship test", "test_git_ship.py"),
                ("wave12 for grok", "FOR_GROK.md")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave13_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W13:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave13_recipe_json_stays_not_run(self):
        for rid in self.W13:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave13_ids_do_not_shadow_wave12(self):
        for rid in ("test-clg", "test-git-vibe", "test-lease-autoflow",
                    "test-scope-lease", "stale-assert-triage"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("git-ship")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])


class Wave14RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-25] wave14 dot-tool-pick-wave13-recipes: the wave13
    verify one-liners (rag-quant + harmony-evidence pytest lanes), the
    wave13 FOR_GROK decision-path listing, and the conditional_local_git
    commit message contract (Reason:/Verify:/Constraint: — missing means
    exit 2 message-missing-reason-verify-constraint) are pinned as 1-line
    recipes so dot never re-derives them after compaction.
    추천 전용 — NOT_RUN."""

    W14 = ("test-rag-quant", "test-harmony-evidence", "wave13-decisions",
           "git-commit-message-template")

    def test_recipe_test_rag_quant_emits_pytest_line(self):
        code, out = run("--recipe", "test-rag-quant")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest "
                      "scripts/test_dynamic_rag_quant_audit.py", out)
        self.assertIn("scripts/test_source_health_scorecard.py", out)
        self.assertIn("-p no:cacheprovider", out)

    def test_recipe_test_harmony_evidence_emits_pytest_line(self):
        code, out = run("--recipe", "test-harmony-evidence")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest "
                      "scripts/test_harmony_evidence_contract.py", out)
        self.assertIn("-p no:cacheprovider", out)

    def test_recipe_wave13_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave13-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave13-", out)
        self.assertIn("FOR_GROK.md", out)

    def test_recipe_git_commit_message_template_emits_contract(self):
        code, out = run("--recipe", "git-commit-message-template")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        for marker in ("Reason:", "Verify:", "Constraint:",
                       "conditional_local_git.py commit",
                       "--message-file", "--path",
                       "--preserve-foreign-staged"):
            self.assertIn(marker, out)
        code, out = run("--recipe", "git-commit-message-template",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("message-missing-reason-verify-constraint",
                      doc["why"])

    def test_wave14_recipe_aliases_normalize(self):
        for alias, marker in (
                ("rag quant test", "test_dynamic_rag_quant_audit.py"),
                ("harmony evidence test",
                 "test_harmony_evidence_contract.py"),
                ("wave13 for grok", "FOR_GROK.md"),
                ("commit message template", "conditional_local_git.py")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave14_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W14:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave14_recipe_json_stays_not_run(self):
        for rid in self.W14:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave14_ids_do_not_shadow_prior(self):
        for rid in ("test-git-ship-release-main", "test-scoped-blocker",
                    "test-git-ship", "wave12-decisions", "commit",
                    "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-ship")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])


class Wave15RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-25] wave15 dot-tool-pick-wave14-recipes: the wave14
    residual-7 fixture restore lines (robocopy/Copy-Item from the rescue
    verification set), the wave13+wave14 FOR_GROK decision-path listing,
    and the concurrent-source-edit pytest lane are pinned as 1-line
    recipes so dot never re-derives them after compaction.
    추천 전용 — NOT_RUN."""

    W15 = ("restore-rag-quant-fixtures", "wave14-decisions",
           "test-concurrent-source-edit")

    def test_recipe_restore_rag_quant_fixtures_emits_copy_lines(self):
        code, out = run("--recipe", "restore-rag-quant-fixtures")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("cleanup-old-artifacts-apply-9eec93c2", out)
        self.assertIn("robocopy", out)
        self.assertIn("structural-repair-waves", out)
        self.assertIn("structural-repair-closure-journal.jsonl", out)
        self.assertIn("structural-design-debt-ledger.jsonl", out)
        self.assertIn("dynamic-rag-quant-audit-metrics.json", out)
        self.assertIn("structural-design-baseline.json", out)

    def test_recipe_wave14_decisions_emits_for_grok_paths(self):
        code, out = run("--recipe", "wave14-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave13-contract-runspace-candidate-261025",
                      out)
        self.assertIn("devin-wave14-", out)
        self.assertIn("FOR_GROK.md", out)

    def test_recipe_test_concurrent_source_edit_emits_pytest_line(self):
        code, out = run("--recipe", "test-concurrent-source-edit")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest "
                      "scripts/test_concurrent_source_edit.py", out)
        self.assertIn("-p no:cacheprovider", out)

    def test_wave15_recipe_aliases_normalize(self):
        for alias, marker in (
                ("restore rag quant fixtures", "robocopy"),
                ("wave14 for grok", "FOR_GROK.md"),
                ("concurrent source edit test",
                 "test_concurrent_source_edit.py")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave15_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W15:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave15_recipe_json_stays_not_run(self):
        for rid in self.W15:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave15_ids_do_not_shadow_prior(self):
        for rid in ("test-rag-quant", "test-harmony-evidence",
                    "wave13-decisions", "git-commit-message-template",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("rag-quant")
        self.assertEqual(rid, "test-rag-quant")
        self.assertIn("test_dynamic_rag_quant_audit.py", entry["command"])


class Wave16RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-25] wave16 dot-tool-pick-wave15-recipes: the wave15
    FOR_GROK decision-path listing, the rag-quant drift republish plan
    pointer (FOR_GROK path + its verify line), and the wave15 slow-tests
    Part A contract-runspace apply-check verify line are pinned as 1-line
    recipes so dot never re-derives them after compaction.
    추천 전용 — NOT_RUN."""

    W16 = ("wave15-decisions", "rag-quant-republish-plan",
           "contract-runspace-apply-check")

    def test_recipe_wave15_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave15-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave15-", out)
        self.assertIn("FOR_GROK.md", out)

    def test_recipe_rag_quant_republish_plan_emits_path_and_verify(self):
        code, out = run("--recipe", "rag-quant-republish-plan")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave15-rag-quant-drift-reconcile-plan-261025",
                      out)
        self.assertIn("FOR_GROK.md", out)
        self.assertIn("dynamicRagQuantAudit", out)
        self.assertIn("sourceHealthScorecard", out)
        self.assertIn("test_dynamic_rag_quant_audit.py", out)
        self.assertIn("test_source_health_scorecard.py", out)

    def test_recipe_contract_runspace_apply_check_emits_pytest_line(self):
        code, out = run("--recipe", "contract-runspace-apply-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest "
                      "scripts/test_concurrent_source_edit.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "contract-runspace-apply-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("6 passed", doc["why"])

    def test_wave16_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave15 for grok", "FOR_GROK.md"),
                ("rag quant republish plan", "dynamicRagQuantAudit"),
                ("contract runspace apply check",
                 "test_concurrent_source_edit.py")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave16_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W16:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave16_recipe_json_stays_not_run(self):
        for rid in self.W16:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave16_ids_do_not_shadow_prior(self):
        for rid in ("restore-rag-quant-fixtures", "wave14-decisions",
                    "test-concurrent-source-edit", "test-rag-quant",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("rag-quant")
        self.assertEqual(rid, "test-rag-quant")
        self.assertIn("test_dynamic_rag_quant_audit.py", entry["command"])
        rid, entry = picker.recipe_lookup("concurrent-source-edit-test")
        self.assertEqual(rid, "test-concurrent-source-edit")


class Wave17RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-25] wave17 dot-tool-pick-wave16-recipes: the wave16
    FOR_GROK decision-path listing, the change-plane speed candidate
    apply+verify line (touches product agent_change_plane.py — dot
    decides), and the git-ship-easy unittest regression lane (committed
    579a87f8) are pinned as 1-line recipes so dot never re-derives them
    after compaction. 추천 전용 — NOT_RUN."""

    W17 = ("wave16-decisions", "change-plane-speed-apply-check",
           "test-git-ship-easy")

    def test_recipe_wave16_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave16-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave16-", out)
        self.assertIn("FOR_GROK.md", out)

    def test_recipe_change_plane_speed_apply_check_emits_apply_verify(self):
        code, out = run("--recipe", "change-plane-speed-apply-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply", out)
        self.assertIn("devin-wave16-change-plane-speed-candidate-261025",
                      out)
        self.assertIn("candidate.diff", out)
        self.assertIn("scripts/test_agent_change_plane.py", out)
        code, out = run("--recipe", "change-plane-speed-apply-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("13 tests", doc["why"])
        self.assertIn("79.9s", doc["why"])

    def test_recipe_test_git_ship_easy_emits_unittest_line(self):
        code, out = run("--recipe", "test-git-ship-easy")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m unittest "
                      "scripts.test_git_ship_easy", out)
        code, out = run("--recipe", "test-git-ship-easy", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("56", doc["why"])
        self.assertIn("579a87f8", doc["why"])

    def test_wave17_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave16 for grok", "FOR_GROK.md"),
                ("change plane speed apply check",
                 "test_agent_change_plane.py"),
                ("git ship easy test", "test_git_ship_easy")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave17_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W17:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave17_recipe_json_stays_not_run(self):
        for rid in self.W17:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave17_ids_do_not_shadow_prior(self):
        for rid in ("wave15-decisions", "rag-quant-republish-plan",
                    "contract-runspace-apply-check", "test-git-ship",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-ship")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])
        rid, entry = picker.recipe_lookup("contract-runspace-apply-check")
        self.assertEqual(rid, "contract-runspace-apply-check")


class Wave18RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-25] wave18 dot-tool-pick-wave17-recipes: the wave17
    FOR_GROK decision-path listing, the git-ship-easy spawn-cache
    candidate apply-check+verify line (touches product git_ship_easy.py —
    dot decides), and the canonical candidate.diff generation recipe
    pointer (FOR_GROK path + git apply --check gate) are pinned as 1-line
    recipes so dot never re-derives them after compaction.
    추천 전용 — NOT_RUN."""

    W18 = ("wave17-decisions", "git-ship-easy-spawn-cache-apply-check",
           "candidate-diff-recipe")

    def test_recipe_wave17_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave17-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave17-", out)
        self.assertIn("FOR_GROK.md", out)

    def test_recipe_spawn_cache_apply_check_emits_check_apply_verify(self):
        code, out = run("--recipe", "git-ship-easy-spawn-cache-apply-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn(
            "devin-wave17-git-ship-easy-product-spawn-diag-261025", out)
        self.assertIn("candidate.diff", out)
        self.assertIn("scripts.test_git_ship_easy", out)
        code, out = run("--recipe", "git-ship-easy-spawn-cache-apply-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("56", doc["why"])
        self.assertIn("dot", doc["why"])

    def test_recipe_candidate_diff_recipe_emits_path_and_gate(self):
        code, out = run("--recipe", "candidate-diff-recipe")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn(
            "devin-wave17-candidate-diff-apply-hygiene-261025", out)
        self.assertIn("FOR_GROK.md", out)
        self.assertIn("git apply --check", out)

    def test_wave18_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave17 for grok", "FOR_GROK.md"),
                ("git ship easy spawn cache", "test_git_ship_easy"),
                ("candidate diff", "apply-hygiene")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave18_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W18:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave18_recipe_json_stays_not_run(self):
        for rid in self.W18:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave18_ids_do_not_shadow_prior(self):
        for rid in ("wave16-decisions", "change-plane-speed-apply-check",
                    "test-git-ship-easy", "wave15-decisions",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-ship")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-ship-easy")
        self.assertEqual(rid, "test-git-ship-easy")


class Wave19RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave19 dot-tool-pick-wave18-recipes: the wave18
    FOR_GROK decision-path listing, the regenerated wave13
    contract-runspace candidate apply-check+apply+verify line (touches
    the product contract ps1 — dot decides; NEVER the wave15 Part A
    shape, at most one Invoke-Guard rewrite may be applied), and the
    wave18 suite-speed landed unittest lanes (committed d5760da9) are
    pinned as 1-line recipes so dot never re-derives them after
    compaction. 추천 전용 — NOT_RUN."""

    W19 = ("wave18-decisions", "contract-runspace-regen-apply-check",
           "suite-speed-wave18")

    def test_recipe_wave18_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave18-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave18-", out)
        self.assertIn("FOR_GROK.md", out)

    def test_recipe_runspace_regen_emits_gated_apply_verify(self):
        code, out = run("--recipe",
                        "contract-runspace-regen-apply-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn("devin-wave18-regen-broken-candidates-261025", out)
        self.assertIn("wave13-contract-runspace.candidate.diff", out)
        self.assertIn("$LASTEXITCODE", out)
        self.assertIn("scripts/test_concurrent_source_edit.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe",
                        "contract-runspace-regen-apply-check", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("6 passed", doc["why"])
        self.assertIn("dot", doc["why"])
        self.assertIn("wave15", doc["why"])

    def test_recipe_suite_speed_wave18_emits_unittest_lanes(self):
        code, out = run("--recipe", "suite-speed-wave18")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m unittest", out)
        self.assertIn("scripts.test_awx_runtime_toolkit", out)
        self.assertIn("scripts.test_agent_scope_lease", out)
        code, out = run("--recipe", "suite-speed-wave18", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("d5760da9", doc["why"])
        self.assertIn("27", doc["why"])
        self.assertIn("28", doc["why"])
        self.assertIn("skipped=1", doc["why"])

    def test_wave19_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave18 for grok", "FOR_GROK.md"),
                ("contract runspace regen",
                 "wave13-contract-runspace.candidate.diff"),
                ("suite speed wave18", "test_awx_runtime_toolkit")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave19_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W19:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave19_recipe_json_stays_not_run(self):
        for rid in self.W19:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave19_ids_do_not_shadow_prior(self):
        for rid in ("wave17-decisions",
                    "git-ship-easy-spawn-cache-apply-check",
                    "candidate-diff-recipe", "wave16-decisions",
                    "contract-runspace-apply-check", "test-git-ship-easy",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-ship")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])
        rid, entry = picker.recipe_lookup("contract-runspace-apply-check")
        self.assertEqual(rid, "contract-runspace-apply-check")
        rid, entry = picker.recipe_lookup("contract-runspace")
        self.assertEqual(rid, "contract-runspace-apply-check")


class Wave20RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave20 dot-tool-pick-wave19-recipes: the wave19
    FOR_GROK decision-path listing, the wave19 contract-runspace combined
    candidate gated apply-check+apply+verify line (touches the product
    contract ps1 + quant audit test — dot decides; NEVER the wave15
    Part A shape, at most one Invoke-Guard rewrite may be applied), and
    the wave19 slow-tests remap next_top5_speed_targets pointer (citing
    committed f7bf0259 scope_lease 74->33s) are pinned as 1-line recipes
    so dot never re-derives them after compaction. 추천 전용 — NOT_RUN."""

    W20 = ("wave19-decisions", "contract-runspace-combined-apply-check",
           "slow-tests-w19-top5")

    def test_recipe_wave19_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave19-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave19-", out)
        self.assertIn("FOR_GROK.md", out)

    def test_recipe_combined_apply_check_emits_gated_apply_verify(self):
        code, out = run("--recipe",
                        "contract-runspace-combined-apply-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn(
            "devin-wave19-contract-runspace-combined-candidate-261026",
            out)
        self.assertIn("candidate.diff", out)
        self.assertIn("$LASTEXITCODE", out)
        self.assertIn("scripts/test_concurrent_source_edit.py", out)
        self.assertIn("scripts/test_dynamic_rag_quant_audit.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe",
                        "contract-runspace-combined-apply-check", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("6 passed", doc["why"])
        self.assertIn("dot", doc["why"])
        self.assertIn("wave15", doc["why"])

    def test_recipe_slow_tests_w19_top5_emits_json_pointer(self):
        code, out = run("--recipe", "slow-tests-w19-top5")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave19-slow-tests-remap-w19-261026", out)
        self.assertIn("SLOW_TESTS_W19.json", out)
        self.assertIn("next_top5_speed_targets", out)
        code, out = run("--recipe", "slow-tests-w19-top5", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("f7bf0259", doc["why"])
        self.assertIn("74->33", doc["why"])

    def test_wave20_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave19 for grok", "FOR_GROK.md"),
                ("contract runspace combined", "candidate.diff"),
                ("w19 top5", "SLOW_TESTS_W19.json")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave20_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W20:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave20_recipe_json_stays_not_run(self):
        for rid in self.W20:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave20_ids_do_not_shadow_prior(self):
        for rid in ("wave18-decisions",
                    "contract-runspace-regen-apply-check",
                    "suite-speed-wave18", "wave17-decisions",
                    "contract-runspace-apply-check", "commit",
                    "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-ship")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])
        rid, entry = picker.recipe_lookup("contract-runspace-apply-check")
        self.assertEqual(rid, "contract-runspace-apply-check")
        rid, entry = picker.recipe_lookup("contract-runspace-regen")
        self.assertEqual(rid, "contract-runspace-regen-apply-check")


class Wave21RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave21 dot-tool-pick-wave20-recipes: the wave20
    FOR_GROK decision-path listing (open dot decisions = script_standards
    speed candidate + mcp_toolbox subprocess.run memoizer candidate), the
    scoped-blocker persistent-pwsh-host landed verify lane (committed
    65a27075, 78.7->44.6s), and the wave20 mcp-toolbox memoizer candidate
    gated apply-check+apply+verify line (test-only diff — dot decides)
    are pinned as 1-line recipes so dot never re-derives them after
    compaction. 추천 전용 — NOT_RUN."""

    W21 = ("wave20-decisions", "scoped-blocker-verify",
           "mcp-toolbox-cache-apply-check")

    def test_recipe_wave20_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave20-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave20-", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave20-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("script_standards", doc["why"])
        self.assertIn("mcp_toolbox", doc["why"])

    def test_recipe_scoped_blocker_verify_emits_direct_run_line(self):
        code, out = run("--recipe", "scoped-blocker-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B scripts/test_scoped_blocker_recovery.py",
                      out)
        code, out = run("--recipe", "scoped-blocker-verify", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("65a27075", doc["why"])
        self.assertIn("78.7->44.6", doc["why"])
        self.assertIn("47", doc["why"])

    def test_recipe_mcp_toolbox_apply_check_emits_gated_apply_verify(self):
        code, out = run("--recipe", "mcp-toolbox-cache-apply-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn("devin-wave20-mcp-toolbox-speed-diag-261026", out)
        self.assertIn("candidate.diff", out)
        self.assertIn("$LASTEXITCODE", out)
        self.assertIn("git apply", out)
        self.assertIn("scripts/test_awx_mcp_toolbox.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "mcp-toolbox-cache-apply-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("250", doc["why"])
        self.assertIn("dot", doc["why"])

    def test_wave21_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave20 for grok", "FOR_GROK.md"),
                ("scoped blocker pwsh verify",
                 "test_scoped_blocker_recovery.py"),
                ("mcp toolbox cache", "test_awx_mcp_toolbox.py")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave21_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W21:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave21_recipe_json_stays_not_run(self):
        for rid in self.W21:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave21_ids_do_not_shadow_prior(self):
        for rid in ("wave19-decisions",
                    "contract-runspace-combined-apply-check",
                    "slow-tests-w19-top5", "wave18-decisions",
                    "test-scoped-blocker", "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-ship")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])
        rid, entry = picker.recipe_lookup("test-scoped-blocker")
        self.assertEqual(rid, "test-scoped-blocker")
        rid, entry = picker.recipe_lookup("scoped-blocker-verify")
        self.assertEqual(rid, "scoped-blocker-verify")
        rid, entry = picker.recipe_lookup("mcp-toolbox-cache-apply-check")
        self.assertEqual(rid, "mcp-toolbox-cache-apply-check")


class Wave22RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave22 dot-tool-pick-wave21-recipes: the wave21
    FOR_GROK decision-path listing (open dot decisions = mcp_toolbox
    memoizer candidate in devin-wave20-mcp-toolbox-speed-diag-261026 +
    the 2 silent-catch regressions from
    devin-wave21-mcp-toolbox-10fail-triage-261026), the scoped-blocker
    borrowers landed verify lane (committed 0f65959c fixing the 65a27075
    borrow regression, 19 passed + 2 skipped), and the lease-autoflow
    persistent-pwsh-host landed verify lane (committed ecb26fe8,
    58.8->16.9s, 40 OK) are pinned as 1-line recipes so dot never
    re-derives them after compaction. 추천 전용 — NOT_RUN."""

    W22 = ("wave21-decisions", "scoped-blocker-borrowers-verify",
           "lease-autoflow-verify")

    def test_recipe_wave21_decisions_emits_for_grok_glob(self):
        code, out = run("--recipe", "wave21-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave21-", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave21-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("mcp_toolbox", doc["why"])
        self.assertIn("10fail-triage", doc["why"])
        self.assertIn("silent-catch", doc["why"])

    def test_recipe_borrowers_verify_emits_pytest_line(self):
        code, out = run("--recipe", "scoped-blocker-borrowers-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest", out)
        self.assertIn("scripts/test_concurrent_source_edit.py", out)
        self.assertIn("scripts/test_source_lease_lifecycle.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "scoped-blocker-borrowers-verify",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("0f65959c", doc["why"])
        self.assertIn("65a27075", doc["why"])
        self.assertIn("19 passed", doc["why"])
        self.assertIn("2 skipped", doc["why"])

    def test_recipe_lease_autoflow_verify_emits_direct_run_line(self):
        code, out = run("--recipe", "lease-autoflow-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B scripts/test_lease_conflict_autoflow.py",
                      out)
        code, out = run("--recipe", "lease-autoflow-verify", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("ecb26fe8", doc["why"])
        self.assertIn("58.8->16.9", doc["why"])
        self.assertIn("40", doc["why"])

    def test_wave22_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave21 for grok", "FOR_GROK.md"),
                ("scoped blocker borrowers verify",
                 "test_concurrent_source_edit.py"),
                ("lease autoflow verify",
                 "test_lease_conflict_autoflow.py")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave22_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W22:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave22_recipe_json_stays_not_run(self):
        for rid in self.W22:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave22_ids_do_not_shadow_prior(self):
        for rid in ("wave20-decisions", "scoped-blocker-verify",
                    "mcp-toolbox-cache-apply-check", "wave19-decisions",
                    "test-lease-autoflow", "test-scoped-blocker",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("git-ship")
        self.assertEqual(rid, "git-commit")
        self.assertIn("agent_git_vibe_commit.py", entry["command"])
        rid, entry = picker.recipe_lookup("lease-autoflow")
        self.assertEqual(rid, "test-lease-autoflow")
        rid, entry = picker.recipe_lookup("scoped-blocker-verify")
        self.assertEqual(rid, "scoped-blocker-verify")
        rid, entry = picker.recipe_lookup("test-lease-autoflow")
        self.assertEqual(rid, "test-lease-autoflow")


class Wave23RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave23 dot-tool-pick-wave22-recipes: the wave22
    landed-commit verify lanes (e123c3f2 ExistingSourceGuardTest
    _drain_ps/_stop_ps_host borrow fix -> Ran 15 errors=0; c1ec9f92
    scoped-blocker suite-shared env-keyed pwsh host pool -> Ran 47 OK,
    50.2->20.1s), the still-open dot decision paths (wave20 mcp_toolbox
    memoizer candidate + wave21 silent-catch x2, plus the wave22
    FOR_GROK glob), and the pending wave23 borrow-helper-guard lane
    pointer are pinned as 1-line recipes so dot never re-derives them
    after compaction. 추천 전용 — NOT_RUN."""

    W23 = ("wave22-decisions", "device-boundaries-verify",
           "scoped-blocker-shared-host-verify",
           "borrow-helper-guard-lane")

    def test_recipe_wave22_decisions_lists_open_dot_decisions(self):
        code, out = run("--recipe", "wave22-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave22-", out)
        self.assertIn("devin-wave20-mcp-toolbox-speed-diag-261026", out)
        self.assertIn("devin-wave21-mcp-toolbox-10fail-triage-261026",
                      out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave22-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("mcp_toolbox", doc["why"])
        self.assertIn("silent-catch", doc["why"])

    def test_recipe_device_boundaries_verify_emits_run_line(self):
        code, out = run("--recipe", "device-boundaries-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn(
            "python -B scripts/test_awx_device_work_boundaries.py", out)
        code, out = run("--recipe", "device-boundaries-verify", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("e123c3f2", doc["why"])
        self.assertIn("Ran 15", doc["why"])
        self.assertIn("errors=0", doc["why"])

    def test_recipe_shared_host_verify_emits_run_line(self):
        code, out = run("--recipe", "scoped-blocker-shared-host-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B scripts/test_scoped_blocker_recovery.py",
                      out)
        code, out = run("--recipe", "scoped-blocker-shared-host-verify",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("c1ec9f92", doc["why"])
        self.assertIn("47", doc["why"])
        self.assertIn("50.2->20.1", doc["why"])

    def test_recipe_borrow_helper_guard_lane_emits_pointer(self):
        code, out = run("--recipe", "borrow-helper-guard-lane")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave23-borrow-helper-guard-261026", out)
        self.assertIn("Test-Path", out)
        self.assertIn("test_awx_device_work_boundaries.py", out)
        code, out = run("--recipe", "borrow-helper-guard-lane", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("borrow", doc["why"])
        self.assertIn("guard", doc["why"])

    def test_wave23_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave22 for grok", "FOR_GROK.md"),
                ("device boundaries verify",
                 "test_awx_device_work_boundaries.py"),
                ("scoped blocker shared host verify",
                 "test_scoped_blocker_recovery.py"),
                ("borrow helper guard lane",
                 "devin-wave23-borrow-helper-guard-261026")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave23_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W23:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave23_recipe_json_stays_not_run(self):
        for rid in self.W23:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave23_ids_do_not_shadow_prior(self):
        for rid in ("wave21-decisions", "scoped-blocker-verify",
                    "scoped-blocker-borrowers-verify",
                    "lease-autoflow-verify", "wave20-decisions",
                    "mcp-toolbox-cache-apply-check", "commit",
                    "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("scoped-blocker-verify")
        self.assertEqual(rid, "scoped-blocker-verify")
        rid, entry = picker.recipe_lookup("wave22-decisions")
        self.assertEqual(rid, "wave22-decisions")
        rid, entry = picker.recipe_lookup("borrow-helper-guard")
        self.assertEqual(rid, "borrow-helper-guard-lane")


class Wave24RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave24 dot-tool-pick-wave23-recipes: the wave23
    landed-commit verify lanes (09ebbeb5 wave22 recipes -> this file's
    own suite, 146 passed + 129 subtests at landing; 313465f1
    borrow-helper guard -> Ran 2 OK missing=0, the wave23 latent=1
    NotebookLifetimeTests case resolved to latent=0), the still-open
    dot decision paths (wave23 FOR_GROK glob plus the wave20
    mcp_toolbox memoizer candidate and wave21 silent-catch x2), and
    the wave23 mcp-toolbox stale-artifacts regen plan pointer are
    pinned as 1-line recipes so dot never re-derives them after
    compaction. 추천 전용 — NOT_RUN."""

    W24 = ("wave23-decisions", "tool-pick-self-verify",
           "borrow-helper-guard-verify", "mcp-toolbox-regen-plan")

    def test_recipe_wave23_decisions_lists_open_dot_decisions(self):
        code, out = run("--recipe", "wave23-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave23-", out)
        self.assertIn("devin-wave20-mcp-toolbox-speed-diag-261026", out)
        self.assertIn("devin-wave21-mcp-toolbox-10fail-triage-261026",
                      out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave23-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("mcp_toolbox", doc["why"])
        self.assertIn("silent-catch", doc["why"])
        self.assertIn("09ebbeb5", doc["why"])

    def test_recipe_tool_pick_self_verify_emits_pytest_line(self):
        code, out = run("--recipe", "tool-pick-self-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest", out)
        self.assertIn("scripts/test_dot_tool_pick.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "tool-pick-self-verify", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("09ebbeb5", doc["why"])
        self.assertIn("146 passed", doc["why"])
        self.assertIn("129 subtests", doc["why"])

    def test_recipe_borrow_helper_guard_verify_emits_run_line(self):
        code, out = run("--recipe", "borrow-helper-guard-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B scripts/test_borrow_helper_guard.py",
                      out)
        code, out = run("--recipe", "borrow-helper-guard-verify",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("313465f1", doc["why"])
        self.assertIn("Ran 2", doc["why"])
        self.assertIn("latent", doc["why"])

    def test_recipe_mcp_toolbox_regen_plan_emits_pointer(self):
        code, out = run("--recipe", "mcp-toolbox-regen-plan")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave23-mcp-toolbox-stale-artifacts-plan-"
                      "261026", out)
        self.assertIn("Test-Path", out)
        self.assertIn("test_completion_audit_reports", out)
        code, out = run("--recipe", "mcp-toolbox-regen-plan", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("stale", doc["why"])
        self.assertIn("regen", doc["why"])

    def test_wave24_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave23 for grok", "FOR_GROK.md"),
                ("tool pick self verify", "test_dot_tool_pick.py"),
                ("bhg verify", "test_borrow_helper_guard.py"),
                ("mcp toolbox regen plan",
                 "test_completion_audit_reports")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave24_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W24:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave24_recipe_json_stays_not_run(self):
        for rid in self.W24:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave24_ids_do_not_shadow_prior(self):
        for rid in ("wave22-decisions", "device-boundaries-verify",
                    "scoped-blocker-shared-host-verify",
                    "borrow-helper-guard-lane", "wave21-decisions",
                    "lease-autoflow-verify", "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave23-decisions")
        self.assertEqual(rid, "wave23-decisions")
        rid, entry = picker.recipe_lookup("borrow-helper-guard")
        self.assertEqual(rid, "borrow-helper-guard-lane")
        rid, entry = picker.recipe_lookup("bhg verify")
        self.assertEqual(rid, "borrow-helper-guard-verify")


class Wave25RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave25 dot-tool-pick-wave24-recipes: the wave24
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the still-open dot decision paths (wave24
    FOR_GROK glob incl. the goal_next_auto -OutputDir candidate plus
    the wave20 mcp_toolbox memoizer candidate, wave21 silent-catch
    x2 and wave23 stale-assert re-baseline), the notebook lease
    lifecycle regression lane (13 passed + 2 skipped, latent=0),
    and the wave24 candidate.diff apply-check lane.
    추천 전용 — NOT_RUN."""

    W25 = ("wave24-decisions", "notebook-lifetime-verify",
           "goal-next-auto-outputdir-apply-check")

    def test_recipe_wave24_decisions_lists_open_dot_decisions(self):
        code, out = run("--recipe", "wave24-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave24-", out)
        self.assertIn("devin-wave20-mcp-toolbox-speed-diag-261026", out)
        self.assertIn("devin-wave21-mcp-toolbox-10fail-triage-261026",
                      out)
        self.assertIn("devin-wave23-mcp-toolbox-stale-artifacts-plan-"
                      "261026", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave24-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("goal_next_auto", doc["why"])
        self.assertIn("mcp_toolbox", doc["why"])
        self.assertIn("silent-catch", doc["why"])
        self.assertIn("re-baseline", doc["why"])

    def test_recipe_notebook_lifetime_verify_emits_pytest_line(self):
        code, out = run("--recipe", "notebook-lifetime-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest", out)
        self.assertIn("scripts/test_source_lease_lifecycle.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "notebook-lifetime-verify",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("13 passed", doc["why"])
        self.assertIn("2 skipped", doc["why"])
        self.assertIn("latent", doc["why"])

    def test_recipe_goal_next_auto_outputdir_apply_check(self):
        code, out = run("--recipe",
                        "goal-next-auto-outputdir-apply-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn("devin-wave24-goal-next-auto-outputdir-diag-"
                      "261026", out)
        self.assertIn("candidate.diff", out)
        code, out = run("--recipe",
                        "goal-next-auto-outputdir-apply-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("apply-check", doc["why"])
        self.assertIn("exit 0", doc["why"])

    def test_wave25_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave24 for grok", "FOR_GROK.md"),
                ("notebook lifetime verify",
                 "test_source_lease_lifecycle.py"),
                ("goal next auto outputdir apply check",
                 "candidate.diff"),
                ("gna outputdir check", "git apply --check")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave25_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W25:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave25_recipe_json_stays_not_run(self):
        for rid in self.W25:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave25_ids_do_not_shadow_prior(self):
        for rid in ("wave23-decisions", "tool-pick-self-verify",
                    "borrow-helper-guard-verify",
                    "mcp-toolbox-regen-plan", "wave22-decisions",
                    "wave21-decisions", "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave24-decisions")
        self.assertEqual(rid, "wave24-decisions")
        rid, entry = picker.recipe_lookup("notebook lifetime")
        self.assertEqual(rid, "notebook-lifetime-verify")
        rid, entry = picker.recipe_lookup("goal next outputdir")
        self.assertEqual(rid, "goal-next-auto-outputdir-apply-check")


class Wave26RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave26 dot-tool-pick-wave25-recipes: the wave25
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the still-open dot decision paths (wave25
    FOR_GROK glob incl. the scoped-blocker-pool speed candidate plus
    the wave24 slow-tests-remap card), the scoped-blocker-recovery
    regression lane (47 passed + 15 subtests at commit bed7b29d), and
    the wave24->wave25 goal_next_auto candidate.diff stacked
    apply-check lane. 추천 전용 — NOT_RUN."""

    W26 = ("wave25-decisions", "scoped-blocker-pytest-verify",
           "goal-next-auto-stacked-apply-check")

    def test_recipe_wave25_decisions_lists_open_dot_decisions(self):
        code, out = run("--recipe", "wave25-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave25-", out)
        self.assertIn("devin-wave24-slow-tests-remap-w24-261026", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave25-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("scoped-blocker-pool-speed-diag", doc["why"])
        self.assertIn("slow-tests-remap", doc["why"])
        self.assertIn("candidate.diff", doc["why"])

    def test_recipe_scoped_blocker_verify_emits_pytest_line(self):
        code, out = run("--recipe", "scoped-blocker-pytest-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest", out)
        self.assertIn("scripts/test_scoped_blocker_recovery.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "scoped-blocker-pytest-verify",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("47 passed", doc["why"])
        self.assertIn("15 subtests", doc["why"])
        self.assertIn("bed7b29d", doc["why"])

    def test_recipe_goal_next_auto_stacked_apply_check(self):
        code, out = run("--recipe",
                        "goal-next-auto-stacked-apply-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git -C $t apply --check", out)
        self.assertIn("$env:TEMP", out)
        self.assertIn("devin-wave24-goal-next-auto-outputdir-diag-"
                      "261026", out)
        self.assertIn("devin-wave25-goal-next-auto-residual-isolation-"
                      "diag-261026", out)
        self.assertIn("candidate.diff", out)
        code, out = run("--recipe",
                        "goal-next-auto-stacked-apply-check", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("apply-check", doc["why"])
        self.assertIn("exit 0", doc["why"])
        self.assertIn("stacked", doc["why"])

    def test_wave26_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave25 for grok", "FOR_GROK.md"),
                ("scoped blocker verify",
                 "test_scoped_blocker_recovery.py"),
                ("goal next auto stacked apply check",
                 "candidate.diff"),
                ("gna stacked check", "git -C $t apply --check")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave26_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W26:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave26_recipe_json_stays_not_run(self):
        for rid in self.W26:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave26_ids_do_not_shadow_prior(self):
        for rid in ("wave24-decisions", "notebook-lifetime-verify",
                    "goal-next-auto-outputdir-apply-check",
                    "wave23-decisions", "tool-pick-self-verify",
                    "wave22-decisions", "commit", "git-commit",
                    "scoped-blocker-verify"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("scoped blocker verify")
        self.assertEqual(rid, "scoped-blocker-verify")
        self.assertIn("python -B scripts/test_scoped_blocker_recovery.py",
                      entry["command"])
        rid, entry = picker.recipe_lookup("wave25-decisions")
        self.assertEqual(rid, "wave25-decisions")
        rid, entry = picker.recipe_lookup("scoped blocker tests")
        self.assertEqual(rid, "scoped-blocker-pytest-verify")
        rid, entry = picker.recipe_lookup("goal next stacked")
        self.assertEqual(rid, "goal-next-auto-stacked-apply-check")


class Wave27RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave27 dot-tool-pick-wave26-recipes: the wave26
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the still-open wave26 dot decision paths
    (FOR_GROK glob: script-standards shared collect() fixture candidate
    plus the wave20 memoizer compat verdict card and the non-blocking
    tool-pick card), the test_script_standards regression lane (12
    passed, ~72s at commit 3651520e), and the memoizer compat verdict
    card print lane (masked=0, measured ~30s saving). 추천 전용 —
    NOT_RUN."""

    W27 = ("wave26-decisions", "script-standards-verify",
           "mcp-memoizer-compat-evidence")

    def test_recipe_wave26_decisions_lists_open_dot_decisions(self):
        code, out = run("--recipe", "wave26-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave26-", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave26-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("script-standards-speed-diag", doc["why"])
        self.assertIn("memoizer-triage-compat", doc["why"])
        self.assertIn("candidate.diff", doc["why"])

    def test_recipe_script_standards_verify_emits_pytest_line(self):
        code, out = run("--recipe", "script-standards-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest", out)
        self.assertIn("scripts/test_script_standards.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "script-standards-verify",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("12 passed", doc["why"])
        self.assertIn("3651520e", doc["why"])
        self.assertIn("72s", doc["why"])

    def test_recipe_mcp_memoizer_compat_evidence_prints_card(self):
        code, out = run("--recipe", "mcp-memoizer-compat-evidence")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("Get-Content", out)
        self.assertIn("devin-wave26-mcp-toolbox-memoizer-triage-"
                      "compat-261026", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "mcp-memoizer-compat-evidence",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("masked=0", doc["why"])
        self.assertIn("30s", doc["why"])

    def test_wave27_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave26 for grok", "FOR_GROK.md"),
                ("wave26 pending", "devin-wave26-"),
                ("script standards", "test_script_standards.py"),
                ("ssv verify", "python -B -m pytest"),
                ("mcp memoizer compat", "FOR_GROK.md"),
                ("memoizer compat evidence", "Get-Content")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave27_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W27:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave27_recipe_json_stays_not_run(self):
        for rid in self.W27:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave27_ids_do_not_shadow_prior(self):
        for rid in ("wave25-decisions", "scoped-blocker-pytest-verify",
                    "goal-next-auto-stacked-apply-check",
                    "wave24-decisions", "notebook-lifetime-verify",
                    "goal-next-auto-outputdir-apply-check",
                    "wave23-decisions", "tool-pick-self-verify",
                    "commit", "git-commit", "scoped-blocker-verify"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave25 decisions")
        self.assertEqual(rid, "wave25-decisions")
        rid, entry = picker.recipe_lookup("wave26 decisions")
        self.assertEqual(rid, "wave26-decisions")
        rid, entry = picker.recipe_lookup("scoped blocker tests")
        self.assertEqual(rid, "scoped-blocker-pytest-verify")
        rid, entry = picker.recipe_lookup("mcp toolbox cache")
        self.assertEqual(rid, "mcp-toolbox-cache-apply-check")


class Wave28RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave28 dot-tool-pick-wave27-recipes: the wave27
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the still-open wave27 dot decision paths
    (FOR_GROK glob: goal-next-auto stacked single-diff adopt card +
    silent-catch candidate refresh card + the non-blocking tool-pick
    card; slow-tests-remap-w27 has no FOR_GROK), the goal_next_auto
    single candidate.diff adopt-check lane (apply-check exit 0;
    post-apply verify = the diff's own add-only
    test_goal_next_auto_outputdir_evidence_root.ps1, expect 17 PASS),
    and the silent-catch candidate adopt-check lane (apply-check
    exit 0; post-apply verify = the 2 HarmonyBreakStatusTest node ids,
    expect 2 passed). 추천 전용 — NOT_RUN."""

    W28 = ("wave27-decisions",
           "goal-next-auto-single-diff-adopt-check",
           "silent-catch-adopt-check")

    def test_recipe_wave27_decisions_lists_open_dot_decisions(self):
        code, out = run("--recipe", "wave27-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave27-", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave27-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("goal-next-auto-stacked-single-diff",
                      doc["why"])
        self.assertIn("silent-catch-candidate-refresh", doc["why"])
        self.assertIn("candidate.diff", doc["why"])

    def test_recipe_goal_next_auto_single_diff_adopt_check(self):
        code, out = run("--recipe",
                        "goal-next-auto-single-diff-adopt-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn("devin-wave27-goal-next-auto-stacked-single-diff-"
                      "261026", out)
        self.assertIn("candidate.diff", out)
        code, out = run("--recipe",
                        "goal-next-auto-single-diff-adopt-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("exit 0", doc["why"])
        self.assertIn("17 PASS", doc["why"])
        self.assertIn(
            "test_goal_next_auto_outputdir_evidence_root.ps1",
            doc["why"])

    def test_recipe_silent_catch_adopt_check(self):
        code, out = run("--recipe", "silent-catch-adopt-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn("devin-wave27-silent-catch-candidate-refresh-"
                      "261026", out)
        self.assertIn("candidate.diff", out)
        code, out = run("--recipe", "silent-catch-adopt-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("HarmonyBreakStatusTest", doc["why"])
        self.assertIn("2 passed", doc["why"])
        self.assertIn(
            "test_harmony_scan_requires_acme_gateway_helper_failure_"
            "breadcrumbs", doc["why"])
        self.assertIn(
            "test_harmony_scan_requires_attachment_path_resolution_"
            "breadcrumb", doc["why"])

    def test_wave28_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave27 for grok", "FOR_GROK.md"),
                ("wave27 pending", "devin-wave27-"),
                ("goal next single diff", "candidate.diff"),
                ("gna single diff adopt", "git apply --check"),
                ("silent catch adopt", "candidate.diff"),
                ("silent catch verify", "git apply --check")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave28_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W28:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave28_recipe_json_stays_not_run(self):
        for rid in self.W28:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave28_ids_do_not_shadow_prior(self):
        for rid in ("wave26-decisions", "script-standards-verify",
                    "mcp-memoizer-compat-evidence", "wave25-decisions",
                    "goal-next-auto-stacked-apply-check",
                    "goal-next-auto-outputdir-apply-check",
                    "wave24-decisions", "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave26 decisions")
        self.assertEqual(rid, "wave26-decisions")
        rid, entry = picker.recipe_lookup("goal next stacked")
        self.assertEqual(rid, "goal-next-auto-stacked-apply-check")
        rid, entry = picker.recipe_lookup("mcp toolbox cache")
        self.assertEqual(rid, "mcp-toolbox-cache-apply-check")


class Wave29RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave29 dot-tool-pick-wave28-recipes: the wave28
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the still-open wave28 dot decision paths
    (FOR_GROK glob: the 3-candidate adoption-bundle readiness card +
    the non-blocking tool-pick card), the adoption-bundle
    candidate.diff adopt-check lane (apply-check exit 0 on the live
    tree; adopt = regenerate db_gap_scanner output in the same
    sitting, then the FOR_GROK ordered adoption table post-apply
    verifies), and the w27 slow-tests remap verdict card
    (test_awx_mcp_toolbox.py ~597s is #1, Option A+B+C). 추천 전용 —
    NOT_RUN."""

    W29 = ("wave28-decisions", "adoption-bundle-adopt-check",
           "slow-tests-w27-ranking")

    def test_recipe_wave28_decisions_lists_open_dot_decisions(self):
        code, out = run("--recipe", "wave28-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave28-", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave28-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("adoption-bundle-readiness", doc["why"])
        self.assertIn("tool-pick", doc["why"])
        self.assertIn("candidate.diff", doc["why"])

    def test_recipe_adoption_bundle_adopt_check(self):
        code, out = run("--recipe", "adoption-bundle-adopt-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn("devin-wave28-dot-adoption-bundle-readiness-"
                      "261026", out)
        self.assertIn("candidate.diff", out)
        code, out = run("--recipe", "adoption-bundle-adopt-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("exit 0", doc["why"])
        self.assertIn("db_gap_scanner", doc["why"])
        self.assertIn("ordered adoption table", doc["why"])
        self.assertIn("post-apply", doc["why"])

    def test_recipe_slow_tests_w27_ranking(self):
        code, out = run("--recipe", "slow-tests-w27-ranking")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("Get-Content", out)
        self.assertIn("devin-wave27-slow-tests-remap-w27-261026", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "slow-tests-w27-ranking", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("597s", doc["why"])
        self.assertIn("test_awx_mcp_toolbox.py", doc["why"])

    def test_wave29_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave28 for grok", "FOR_GROK.md"),
                ("wave28 pending", "devin-wave28-"),
                ("adoption bundle adopt", "candidate.diff"),
                ("wave28 bundle adopt", "git apply --check"),
                ("slow tests w27", "FOR_GROK.md"),
                ("toolbox 597s", "Get-Content")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave29_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W29:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave29_recipe_json_stays_not_run(self):
        for rid in self.W29:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave29_ids_do_not_shadow_prior(self):
        for rid in ("wave27-decisions",
                    "goal-next-auto-single-diff-adopt-check",
                    "silent-catch-adopt-check", "wave26-decisions",
                    "script-standards-verify",
                    "mcp-memoizer-compat-evidence", "wave25-decisions",
                    "wave24-decisions", "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave27 decisions")
        self.assertEqual(rid, "wave27-decisions")
        rid, entry = picker.recipe_lookup("silent catch adopt")
        self.assertEqual(rid, "silent-catch-adopt-check")
        rid, entry = picker.recipe_lookup("mcp toolbox cache")
        self.assertEqual(rid, "mcp-toolbox-cache-apply-check")


class Wave30RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave30 dot-tool-pick-wave29-recipes: the wave29
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the still-open wave29 dot decision paths
    (FOR_GROK glob: the mcp-toolbox shard/fixture diag candidate card
    + the non-blocking wave28-recipes tool-pick card; the
    change-plane pwsh-host speed card already landed via d8c566d9),
    and the change-plane persistent-pwsh-host post-commit verify lane
    (expect 13 OK ~20s; test_borrow_helper_guard.py must stay
    latent=0). 추천 전용 — NOT_RUN."""

    W30 = ("wave29-decisions", "change-plane-verify")

    def test_recipe_wave29_decisions_lists_open_dot_decisions(self):
        code, out = run("--recipe", "wave29-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("devin-wave29-", out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "wave29-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("mcp-toolbox-shard-fixture-diag", doc["why"])
        self.assertIn("tool-pick", doc["why"])
        self.assertIn("d8c566d9", doc["why"])

    def test_recipe_change_plane_verify(self):
        code, out = run("--recipe", "change-plane-verify")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B scripts/test_agent_change_plane.py",
                      out)
        code, out = run("--recipe", "change-plane-verify", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("13 OK", doc["why"])
        self.assertIn("test_borrow_helper_guard.py", doc["why"])
        self.assertIn("latent=0", doc["why"])
        self.assertIn("d8c566d9", doc["why"])

    def test_wave30_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave29 for grok", "FOR_GROK.md"),
                ("wave29 pending", "devin-wave29-"),
                ("change plane test", "test_agent_change_plane.py"),
                ("change plane 13ok", "python -B"),
                ("test agent change plane", "test_agent_change_plane")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave30_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W30:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave30_recipe_json_stays_not_run(self):
        for rid in self.W30:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave30_ids_do_not_shadow_prior(self):
        for rid in ("wave28-decisions", "adoption-bundle-adopt-check",
                    "slow-tests-w27-ranking", "wave27-decisions",
                    "goal-next-auto-single-diff-adopt-check",
                    "silent-catch-adopt-check", "wave26-decisions",
                    "wave25-decisions", "wave24-decisions",
                    "change-plane-speed-apply-check", "commit",
                    "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave28 decisions")
        self.assertEqual(rid, "wave28-decisions")
        rid, entry = picker.recipe_lookup("wave29 decisions")
        self.assertEqual(rid, "wave29-decisions")
        rid, entry = picker.recipe_lookup("change plane verify")
        self.assertEqual(rid, "change-plane-verify")
        rid, entry = picker.recipe_lookup("change plane speed")
        self.assertEqual(rid, "change-plane-speed-apply-check")


class Wave31RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave31 dot-tool-pick-wave30-recipes: the wave30
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the wave29 mcp-toolbox shard/fixture diag
    candidate's pre-adoption apply-check lane (test-side memoizer
    excluding PYTEST_* env vars; staged subset 16 real spawns -> 3,
    174.7s -> 33.2s, masked=0; full-suite proof pending wave31) and
    the wave30 adoption-bundle recheck card (wave28 one-shot bundle
    STILL_VALID after 924e1079/d8c566d9/9ee6f77f, compileJava
    NOT_RUN). 추천 전용 — NOT_RUN."""

    W31 = ("mcp-toolbox-memoizer-check", "adoption-bundle-still-valid")

    def test_recipe_mcp_toolbox_memoizer_check(self):
        code, out = run("--recipe", "mcp-toolbox-memoizer-check")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("git apply --check", out)
        self.assertIn("devin-wave29-mcp-toolbox-shard-fixture-diag-"
                      "261026", out)
        self.assertIn("candidate.diff", out)
        code, out = run("--recipe", "mcp-toolbox-memoizer-check",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("PYTEST_*", doc["why"])
        self.assertIn("174.7s", doc["why"])
        self.assertIn("33.2s", doc["why"])
        self.assertIn("masked=0", doc["why"])

    def test_recipe_adoption_bundle_still_valid(self):
        code, out = run("--recipe", "adoption-bundle-still-valid")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("Get-Content", out)
        self.assertIn("devin-wave30-adoption-bundle-recheck-261026",
                      out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "adoption-bundle-still-valid",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("STILL_VALID", doc["why"])
        self.assertIn("924e1079", doc["why"])
        self.assertIn("d8c566d9", doc["why"])
        self.assertIn("9ee6f77f", doc["why"])
        self.assertIn("compileJava", doc["why"])
        self.assertIn("NOT_RUN", doc["why"])

    def test_wave31_recipe_aliases_normalize(self):
        for alias, marker in (
                ("mcp toolbox memoizer", "git apply --check"),
                ("wave29 memoizer check", "candidate.diff"),
                ("shard fixture apply check", "devin-wave29-"),
                ("adoption bundle recheck", "Get-Content"),
                ("bundle still valid", "FOR_GROK.md"),
                ("wave30 bundle recheck", "devin-wave30-")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave31_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W31:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave31_recipe_json_stays_not_run(self):
        for rid in self.W31:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave31_ids_do_not_shadow_prior(self):
        for rid in ("wave29-decisions", "change-plane-verify",
                    "wave28-decisions", "adoption-bundle-adopt-check",
                    "slow-tests-w27-ranking", "wave27-decisions",
                    "mcp-toolbox-cache-apply-check",
                    "mcp-memoizer-compat-evidence", "wave26-decisions",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave29 decisions")
        self.assertEqual(rid, "wave29-decisions")
        rid, entry = picker.recipe_lookup("adoption bundle adopt")
        self.assertEqual(rid, "adoption-bundle-adopt-check")
        rid, entry = picker.recipe_lookup("mcp toolbox cache")
        self.assertEqual(rid, "mcp-toolbox-cache-apply-check")
        rid, entry = picker.recipe_lookup("change plane verify")
        self.assertEqual(rid, "change-plane-verify")


class Wave32RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave32 dot-tool-pick-wave31-recipes: the wave31
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the single pickup for open dot decisions after
    73b8c92a (wave28 ONE-SHOT adoption bundle STILL_VALID + wave29 mcp
    memoizer candidate's wave31 full-suite proof in
    devin-wave31-mcp-toolbox-memoizer-fullsuite-261026) and the
    tool-pick self-verify regression lane (201 passed / 193 subtests
    at 73b8c92a, ~33s; w32 suffix avoids the wave23
    tool-pick-self-verify id collision). 추천 전용 — NOT_RUN."""

    W32 = ("wave31-decisions", "tool-pick-self-verify-w32")

    def test_recipe_wave31_decisions(self):
        code, out = run("--recipe", "wave31-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("Get-Content", out)
        self.assertIn("GROK_INBOX_FOR_DOT.md", out)
        self.assertIn("-Tail 4", out)
        code, out = run("--recipe", "wave31-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("73b8c92a", doc["why"])
        self.assertIn("STILL_VALID", doc["why"])
        self.assertIn("devin-wave31-mcp-toolbox-memoizer-fullsuite-"
                      "261026", doc["why"])

    def test_recipe_tool_pick_self_verify_w32(self):
        code, out = run("--recipe", "tool-pick-self-verify-w32")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("python -B -m pytest", out)
        self.assertIn("scripts/test_dot_tool_pick.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "tool-pick-self-verify-w32",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("201 passed", doc["why"])
        self.assertIn("193 subtests", doc["why"])
        self.assertIn("73b8c92a", doc["why"])

    def test_wave32_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave31 for grok", "GROK_INBOX_FOR_DOT.md"),
                ("wave31 decision paths", "-Tail 4"),
                ("for grok wave31", "Get-Content"),
                ("wave31 pending", "GROK_INBOX"),
                ("wave32 tool pick", "pytest"),
                ("tool pick verify w32", "test_dot_tool_pick.py"),
                ("self verify w32", "no:cacheprovider")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave32_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W32:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave32_recipe_json_stays_not_run(self):
        for rid in self.W32:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave32_ids_do_not_shadow_prior(self):
        for rid in ("wave29-decisions", "change-plane-verify",
                    "wave28-decisions", "mcp-toolbox-memoizer-check",
                    "adoption-bundle-still-valid",
                    "tool-pick-self-verify", "wave23-decisions",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave31 decisions")
        self.assertEqual(rid, "wave31-decisions")
        rid, entry = picker.recipe_lookup("tool pick self verify")
        self.assertEqual(rid, "tool-pick-self-verify")
        rid, entry = picker.recipe_lookup("adoption bundle still valid")
        self.assertEqual(rid, "adoption-bundle-still-valid")
        rid, entry = picker.recipe_lookup("mcp toolbox memoizer")
        self.assertEqual(rid, "mcp-toolbox-memoizer-check")


class Wave33RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave33 dot-tool-pick-wave32-recipes: the wave32
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the single pickup for open dot decisions after
    d90681b6 (wave28 ONE-SHOT adoption bundle still git apply
    --check=0, mcp memoizer already applied in b5454392) and the
    wave32 slow-tests serial ranking card (top-8, toolbox excluded:
    test_script_standards 77s first, test_git_ship_easy 69s second).
    The plain slow-tests-ranking alias stays with w27 — w32 suffix
    avoids the collision. 추천 전용 — NOT_RUN."""

    W33 = ("wave32-decisions", "slow-tests-w32-ranking")

    def test_recipe_wave32_decisions(self):
        code, out = run("--recipe", "wave32-decisions")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("Get-Content", out)
        self.assertIn("GROK_INBOX_FOR_DOT.md", out)
        self.assertIn("-Tail 3", out)
        code, out = run("--recipe", "wave32-decisions", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("d90681b6", doc["why"])
        self.assertIn("b5454392", doc["why"])
        self.assertIn("git apply --check=0", doc["why"])

    def test_recipe_slow_tests_w32_ranking(self):
        code, out = run("--recipe", "slow-tests-w32-ranking")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("Get-Content", out)
        self.assertIn("devin-wave32-slow-tests-remap-w32-261026", out)
        self.assertIn("REPORT.md", out)
        code, out = run("--recipe", "slow-tests-w32-ranking", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("top-8", doc["why"])
        self.assertIn("test_script_standards", doc["why"])
        self.assertIn("test_git_ship_easy", doc["why"])

    def test_wave33_recipe_aliases_normalize(self):
        for alias, marker in (
                ("wave32 for grok", "GROK_INBOX_FOR_DOT.md"),
                ("wave32 decision paths", "-Tail 3"),
                ("for grok wave32", "Get-Content"),
                ("wave32 pending", "GROK_INBOX"),
                ("wave32 slow tests", "REPORT.md"),
                ("slow tests w32", "devin-wave32-slow-tests-remap"),
                ("slow tests ranking w32", "REPORT.md"),
                ("w32 slow tests", "Get-Content"),
                ("slow tests remap w32", "remap-w32-261026"),
                ("script standards 77s", "REPORT.md")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave33_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W33:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave33_recipe_json_stays_not_run(self):
        for rid in self.W33:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave33_ids_do_not_shadow_prior(self):
        for rid in ("wave31-decisions", "tool-pick-self-verify-w32",
                    "wave29-decisions", "mcp-toolbox-memoizer-check",
                    "adoption-bundle-still-valid",
                    "slow-tests-w27-ranking", "tool-pick-self-verify",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("wave32 decisions")
        self.assertEqual(rid, "wave32-decisions")
        rid, entry = picker.recipe_lookup("slow tests w32 ranking")
        self.assertEqual(rid, "slow-tests-w32-ranking")
        rid, entry = picker.recipe_lookup("slow tests ranking")
        self.assertEqual(rid, "slow-tests-w27-ranking")
        rid, entry = picker.recipe_lookup("wave31 decisions")
        self.assertEqual(rid, "wave31-decisions")


class Wave34RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave34 dot-tool-pick-wave33-recipes: the wave33
    outcomes are pinned as 1-line recipes so dot never re-derives them
    after compaction — the prepush nonascii regression re-check lane
    (ed2f0270 dropped the strict utf-8 decode on cp949 child stdout,
    the nonascii test was TEST_BUG, file is back to 25/25) and the
    wave33 script-standards diag memoizer PARTIAL card (-20.7%
    77.46s->~62s, 12/12, <=50s unmet with proven CPU floor,
    candidate.diff pending Grok commit). The plain script-standards
    alias stays with w26 and script-standards-77s with w33 — the w33
    suffix avoids the collision. 추천 전용 — NOT_RUN."""

    W34 = ("prepush-nonascii-fixed", "script-standards-partial-w33")

    def test_recipe_prepush_nonascii_fixed(self):
        code, out = run("--recipe", "prepush-nonascii-fixed")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("pytest", out)
        self.assertIn("test_git_secret_guard_prepush.py", out)
        self.assertIn("-k nonascii", out)
        code, out = run("--recipe", "prepush-nonascii-fixed", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("ed2f0270", doc["why"])
        self.assertIn("cp949", doc["why"])
        self.assertIn("25/25", doc["why"])

    def test_recipe_script_standards_partial_w33(self):
        code, out = run("--recipe", "script-standards-partial-w33")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("Get-Content", out)
        self.assertIn("devin-wave33-script-standards-diag-memoizer-261026",
                      out)
        self.assertIn("FOR_GROK.md", out)
        code, out = run("--recipe", "script-standards-partial-w33",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("-20.7%", doc["why"])
        self.assertIn("12/12", doc["why"])
        self.assertIn("CPU floor", doc["why"])

    def test_wave34_recipe_aliases_normalize(self):
        for alias, marker in (
                ("prepush nonascii", "test_git_secret_guard_prepush.py"),
                ("nonascii prepush fixed", "-k nonascii"),
                ("git secret guard nonascii", "pytest"),
                ("cp949 nonascii fix", "-k nonascii"),
                ("prepush nonascii w34", "prepush.py"),
                ("nonascii fixed w34", "pytest"),
                ("script standards diag memoizer", "FOR_GROK.md"),
                ("wave33 script standards", "devin-wave33"),
                ("standards diag memoizer w33", "FOR_GROK.md"),
                ("w33 standards partial", "devin-wave33"),
                ("script standards memoizer w33", "FOR_GROK.md"),
                ("diag memoizer w33", "devin-wave33")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave34_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W34:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave34_recipe_json_stays_not_run(self):
        for rid in self.W34:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave34_ids_do_not_shadow_prior(self):
        for rid in ("wave32-decisions", "slow-tests-w32-ranking",
                    "wave31-decisions", "tool-pick-self-verify-w32",
                    "wave29-decisions", "script-standards-verify",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("commit")
        self.assertEqual(rid, "commit")
        self.assertIn("conditional_local_git.py", entry["command"])
        rid, entry = picker.recipe_lookup("script standards")
        self.assertEqual(rid, "script-standards-verify")
        rid, entry = picker.recipe_lookup("script standards 77s")
        self.assertEqual(rid, "slow-tests-w32-ranking")
        rid, entry = picker.recipe_lookup("prepush nonascii fixed")
        self.assertEqual(rid, "prepush-nonascii-fixed")
        rid, entry = picker.recipe_lookup("script standards partial w33")
        self.assertEqual(rid, "script-standards-partial-w33")


class Wave35RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave35 dot-tool-pick-wave34-recipes: the wave34
    outcomes are pinned as 1-line verify recipes so dot never re-derives
    them after compaction — the git-ship-easy fast regression lane
    (199be638, 56 passed + 7 subtests ~34s, down from the w32 serial
    ranking 69.37s) and the script-standards diag memoizer landed
    regression lane (46c6ed8e, 12 passed ~62s, <=50s unmet with proven
    CPU-bound floor, decision accept as-is). The plain git-ship-easy
    alias stays with w16, script-standards with w26 and
    script-standards-memoizer-w33 with w34 — the w34/w33 suffixes avoid
    the collision. 추천 전용 — NOT_RUN."""

    W35 = ("git-ship-easy-fast-w34", "script-standards-memo-w33")

    def test_recipe_git_ship_easy_fast_w34(self):
        code, out = run("--recipe", "git-ship-easy-fast-w34")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("pytest", out)
        self.assertIn("test_git_ship_easy.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "git-ship-easy-fast-w34", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("199be638", doc["why"])
        self.assertIn("56 passed", doc["why"])
        self.assertIn("34s", doc["why"])

    def test_recipe_script_standards_memo_w33(self):
        code, out = run("--recipe", "script-standards-memo-w33")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("pytest", out)
        self.assertIn("test_script_standards.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "script-standards-memo-w33",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("46c6ed8e", doc["why"])
        self.assertIn("12 passed", doc["why"])
        self.assertIn("CPU", doc["why"])

    def test_wave35_recipe_aliases_normalize(self):
        for alias, marker in (
                ("git ship easy fast", "test_git_ship_easy.py"),
                ("wave34 git ship easy", "pytest"),
                ("ship easy fast w34", "no:cacheprovider"),
                ("git ship easy w34", "test_git_ship_easy.py"),
                ("fast git ship easy", "pytest"),
                ("git ship easy 34s", "no:cacheprovider"),
                ("script standards memo", "test_script_standards.py"),
                ("standards memo w33", "pytest"),
                ("wave33 script standards memo", "test_script_standards.py"),
                ("script standards w33", "no:cacheprovider"),
                ("standards memoizer landed", "test_script_standards.py"),
                ("script standards 62s", "pytest")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave35_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W35:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave35_recipe_json_stays_not_run(self):
        for rid in self.W35:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave35_ids_do_not_shadow_prior(self):
        for rid in ("prepush-nonascii-fixed", "script-standards-partial-w33",
                    "wave32-decisions", "slow-tests-w32-ranking",
                    "test-git-ship-easy", "script-standards-verify",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("git ship easy")
        self.assertEqual(rid, "test-git-ship-easy")
        rid, entry = picker.recipe_lookup("script standards")
        self.assertEqual(rid, "script-standards-verify")
        rid, entry = picker.recipe_lookup("script standards memoizer w33")
        self.assertEqual(rid, "script-standards-partial-w33")
        rid, entry = picker.recipe_lookup("git ship easy fast w34")
        self.assertEqual(rid, "git-ship-easy-fast-w34")
        rid, entry = picker.recipe_lookup("script standards memo w33")
        self.assertEqual(rid, "script-standards-memo-w33")


class Wave36RecipeAdditionTest(unittest.TestCase):
    """[WHY 2026-10-26] wave36 dot-tool-pick-wave35-recipes: the wave35
    outcome is pinned as a 1-line verify recipe so dot never re-derives
    it after compaction — the git-ship-release-main fast regression
    lane (c0e11b6b, 23 passed ~30s, down from 51s; reuses the
    test_git_ship_easy memo helpers; the remote get-url memo assumes
    setUp never changes the remote URL). The git-ship-release-main-test
    alias stays with w13 — the w35 suffix avoids the collision.
    추천 전용 — NOT_RUN."""

    W36 = ("git-ship-release-main-fast-w35",)

    def test_recipe_git_ship_release_main_fast_w35(self):
        code, out = run("--recipe", "git-ship-release-main-fast-w35")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertIn("pytest", out)
        self.assertIn("test_git_ship_release_main.py", out)
        self.assertIn("-p no:cacheprovider", out)
        code, out = run("--recipe", "git-ship-release-main-fast-w35",
                        "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        self.assertIn("c0e11b6b", doc["why"])
        self.assertIn("23 passed", doc["why"])
        self.assertIn("30s", doc["why"])

    def test_wave36_recipe_aliases_normalize(self):
        for alias, marker in (
                ("git ship release main fast",
                 "test_git_ship_release_main.py"),
                ("wave35 git ship rm", "pytest"),
                ("ship release main fast w35", "no:cacheprovider"),
                ("git ship rm fast w35", "test_git_ship_release_main.py"),
                ("fast git ship release main", "pytest"),
                ("git ship release main 30s", "no:cacheprovider")):
            with self.subTest(alias=alias):
                code, out = run("--recipe", alias)
                self.assertEqual(code, 0, out)
                self.assertIn(marker, out)

    def test_recipe_list_json_includes_wave36_ids(self):
        code, out = run("--recipe", "list", "--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)
        for rid in self.W36:
            self.assertIn(rid, doc["recipes"])
        self.assertEqual(doc["executionStatus"], "NOT_RUN")

    def test_wave36_recipe_json_stays_not_run(self):
        for rid in self.W36:
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid, "--json")
                self.assertEqual(code, 0, out)
                doc = json.loads(out)
                self.assertEqual(doc["executionStatus"], "NOT_RUN")
                self.assertTrue(doc["command"])

    def test_wave36_ids_do_not_shadow_prior(self):
        for rid in ("git-ship-easy-fast-w34", "script-standards-memo-w33",
                    "prepush-nonascii-fixed", "script-standards-partial-w33",
                    "test-git-ship-release-main", "script-standards-verify",
                    "commit", "git-commit"):
            self.assertIn(rid, picker.RECIPES)
        rid, entry = picker.recipe_lookup("test git ship release main")
        self.assertEqual(rid, "test-git-ship-release-main")
        rid, entry = picker.recipe_lookup("git ship rm test")
        self.assertEqual(rid, "test-git-ship-release-main")
        rid, entry = picker.recipe_lookup("git ship easy fast w34")
        self.assertEqual(rid, "git-ship-easy-fast-w34")
        rid, entry = picker.recipe_lookup(
            "git ship release main fast w35")
        self.assertEqual(rid, "git-ship-release-main-fast-w35")


def _run_cv06(args, env=None):
    merged = dict(os.environ)
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT)] + list(args),
        cwd=str(ROOT), env=merged,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)


class TestVerifyCv06(unittest.TestCase):
    def test_verify_all_ok_exit0(self):
        cp = _run_cv06(["--verify"])
        self.assertEqual(0, cp.returncode,
                         cp.stderr.decode("utf-8", "replace"))
        out = json.loads(cp.stdout.decode("utf-8"))
        self.assertTrue(out["allOk"])
        missing = [r for r in out["checks"]
                   if r.get("exists") is False and not r.get("retired")]
        self.assertEqual([], missing)

    def test_verify_marks_retired_docopt(self):
        cp = _run_cv06(["--verify"])
        out = json.loads(cp.stdout.decode("utf-8"))
        rows = [r for r in out["checks"]
                if r.get("trigger") == "docopt-inventory"]
        self.assertTrue(rows, "docopt-inventory 행이 없다")
        self.assertTrue(all(r.get("retired") for r in rows))
        self.assertTrue(all("exists" not in r for r in rows))


class TestPickKoreanUtf8Cv06(unittest.TestCase):
    def test_korean_ask_json(self):
        cp = _run_cv06(["메모리 회상"])
        self.assertEqual(0, cp.returncode,
                         cp.stderr.decode("utf-8", "replace"))
        out = json.loads(cp.stdout.decode("utf-8"))
        self.assertEqual("dot-memory-recall", out["intent"])
        self.assertEqual("NOT_RUN", out["executionStatus"])

    def test_korean_ask_text_mode(self):
        cp = _run_cv06(["메모리 회상", "--text"])
        self.assertEqual(0, cp.returncode,
                         cp.stderr.decode("utf-8", "replace"))
        line = cp.stdout.decode("utf-8")
        self.assertIn("intent=dot-memory-recall", line)

    def test_pick_callable_direct(self):
        out = picker.pick(ROOT, "메모리 회상")
        self.assertEqual("dot-memory-recall", out["intent"])

    def test_retired_trigger_not_picked(self):
        cp = _run_cv06(["docopt search sources"])
        self.assertEqual(0, cp.returncode,
                         cp.stderr.decode("utf-8", "replace"))
        out = json.loads(cp.stdout.decode("utf-8"))
        self.assertNotEqual("docopt-inventory", out.get("intent"))
        self.assertNotEqual("docopt-inventory", out.get("triggerId"))

    def test_skill_fields_point_at_live_skills_or_none(self):
        cp = _run_cv06(["lease scan"])
        self.assertEqual(0, cp.returncode,
                         cp.stderr.decode("utf-8", "replace"))
        out = json.loads(cp.stdout.decode("utf-8"))
        self.assertEqual("lease-scan", out["intent"])
        self.assertTrue(out["skill"]["frontmatterOk"])


class TestCp949SafetyCv06(unittest.TestCase):
    CP949_ENV = {"PYTHONIOENCODING": "cp949"}

    def test_table_output_is_utf8_under_cp949_env(self):
        cp = _run_cv06(["--table"], env=dict(self.CP949_ENV))
        self.assertEqual(0, cp.returncode,
                         cp.stderr.decode("utf-8", "replace"))
        text = cp.stdout.decode("utf-8")
        self.assertIn("intent", text)
        self.assertIn("DB 테이블/행 확인", text)
        self.assertIn("(retired)", text)

    def test_text_mode_survives_non_cp949_chars(self):
        cp = _run_cv06(["nova focus", "--text"], env=dict(self.CP949_ENV))
        self.assertEqual(0, cp.returncode,
                         cp.stderr.decode("utf-8", "replace"))
        self.assertNotIn("UnicodeEncodeError",
                         cp.stderr.decode("utf-8", "replace"))
        line = cp.stdout.decode("utf-8")
        self.assertIn("intent=focus-live-smoke", line)
        self.assertIn("—", line)

    def test_verify_json_ascii_safe(self):
        cp = _run_cv06(["--verify"], env=dict(self.CP949_ENV))
        self.assertEqual(0, cp.returncode,
                         cp.stderr.decode("utf-8", "replace"))
        cp.stdout.decode("ascii")


class TestForceUtf8StdioCv06(unittest.TestCase):
    def test_reconfigure_applied_on_import(self):
        enc = (getattr(sys.stdout, "encoding", None) or "").lower()
        if hasattr(sys.stdout, "reconfigure"):
            self.assertIn("utf-8", enc.replace("utf8", "utf-8"))

    def test_stdio_env_defaults_set(self):
        self.assertEqual("1", picker.os.environ.get("PYTHONUTF8"))
        self.assertEqual("utf-8", picker.os.environ.get("PYTHONIOENCODING"))


class SolVerify2RoutingRegressionTest(unittest.TestCase):
    def test_aux_battery_snapshot_never_routes_to_bat_run_when_circuit_open(self):
        from unittest import mock
        import dot_tool_pick as mod
        import uaw_dynamic_skill_bridge as uaw

        def fake_rank(keys, root=None):
            return {
                "temperature": 1.0,
                "gear": "normal",
                "circuitStatus": "open",
                "openSkills": ["aux-battery"],
                "scores": {
                    k: {
                        "p": 0.1 if k == "aux-battery" else 0.9,
                        "circuitOpen": (k == "aux-battery"),
                    }
                    for k in keys
                },
                "rankedSkills": list(keys),
            }

        with mock.patch.object(uaw, "rank_skills", side_effect=fake_rank):
            picked = mod.pick(mod.DEFAULT_ROOT, "aux battery snapshot",
                              uaw_cached_only=False)
        self.assertEqual(picked.get("intent"), "aux-battery")
        self.assertNotEqual(picked.get("intent"), "bat-run")

    def test_grok_memory_beats_dot_memory_even_when_uaw_favors_dot(self):
        from unittest import mock
        import dot_tool_pick as mod
        import uaw_dynamic_skill_bridge as uaw

        def fake_rank(keys, root=None):
            return {
                "temperature": 1.0,
                "gear": "normal",
                "circuitStatus": "closed",
                "openSkills": [],
                "scores": {
                    k: {"p": 0.99 if k == "dot-memory-recall" else 0.01}
                    for k in keys
                },
                "rankedSkills": list(keys),
            }

        with mock.patch.object(uaw, "rank_skills", side_effect=fake_rank):
            for ask in ("그록 메모리", "grok memory"):
                picked = mod.pick(mod.DEFAULT_ROOT, ask,
                                  uaw_cached_only=False)
                self.assertEqual(picked.get("triggerId"), "grok-memory-recall")


class D20NewSkillWireupTest(unittest.TestCase):
    """[WHY 2026-11-25] d20-20-skill-router-tool-pick-wireup: 모듈식 신규
    Codex Desktop 스킬 6종(demo1-chat-deploy-verify,
    demo1-devin-offload-orchestrator, demo1-session-preflight-cockpit,
    demo1-safe-search-triage, demo1-session-friction-audit,
    demo1-git-readonly-safe)과 진입 CLI 가 트리거·레시피·스킬 라우터
    세 경로에서 정답으로 라우팅되는지 고정한다. chat_patch_verify_cycle.py 와
    devin_fleet_orchestrate.py 는 형제 레인 착륙 대기 — primary/레시피는 live
    진입점만 검증한다."""

    CASES = (
        ("/chat 검증+재시작 자동화", "chat-deploy-verify",
         "chat_patch_verify_cycle.py --target main", "demo1-chat-deploy-verify"),
        ("데빈 20기 오케스트레이션", "devin-offload-orchestrate",
         "devin_offload_cli.py", "demo1-devin-offload-orchestrator"),
        ("세션 시작 프리플라이트", "session-preflight-cockpit",
         "codex_turn_start_cli.py", "demo1-session-preflight-cockpit"),
        ("안전 검색", "safe-search-triage",
         "codex_triage_cli.py", "demo1-safe-search-triage"),
        ("세션 마찰 분석", "session-friction-audit",
         "codex_efficiency_audit.py", "demo1-session-friction-audit"),
        ("안전 git 조회", "git-readonly-safe",
         "codex_git_inspect.py", "demo1-git-readonly-safe"),
    )

    def test_new_skill_triggers_route_to_cli_and_skill(self):
        for ask, intent, marker, skill in self.CASES:
            with self.subTest(ask=ask):
                code, out = pick(ask)
                self.assertEqual(code, 0, out)
                self.assertEqual(out["intent"], intent, out)
                self.assertIn(marker, out["primaryCommand"])
                self.assertEqual(out["skill"]["name"], skill)
                self.assertTrue(out["skill"]["exists"], out)
                self.assertTrue(out["skill"]["frontmatterOk"], out)
                self.assertTrue(out["verifiedExisting"], out)
                self.assertEqual(out["executionStatus"], "NOT_RUN")

    def test_korean_asks_reach_new_triggers(self):
        for ask, intent in (
                ("abandonwareai.kro.kr/chat 브라우저 검증과 포트 재시작 자동화",
                 "chat-deploy-verify"),
                ("/chat 검증+재시작", "chat-deploy-verify"),
                ("데빈 20기 오케스트레이션", "devin-offload-orchestrate"),
                ("세션 마찰 분석", "session-friction-audit"),
                ("안전 검색", "safe-search-triage"),
                ("세션 시작 프리플라이트", "session-preflight-cockpit"),
                ("안전 git 조회", "git-readonly-safe")):
            with self.subTest(ask=ask):
                code, out = pick(ask)
                self.assertEqual(code, 0, out)
                self.assertEqual(out["intent"], intent, out)

    def test_new_recipes_emit_live_one_line_clis(self):
        for rid, marker in (
                ("chat-deploy-cycle", "chat_patch_verify_cycle.py"),
                ("devin-offload", "devin_offload_cli.py"),
                ("turn-start", "codex_turn_start_cli.py"),
                ("safe-search", "codex_triage_cli.py"),
                ("friction-audit", "codex_efficiency_audit.py"),
                ("git-inspect", "codex_git_inspect.py")):
            with self.subTest(recipe=rid):
                code, out = run("--recipe", rid)
                self.assertEqual(code, 0, out)
                self.assertEqual(len(out.splitlines()), 1, out)
                self.assertIn(marker, out)
                rid2, entry = picker.recipe_lookup(rid)
                self.assertEqual(rid2, rid)
                self.assertIsNotNone(entry)

    def test_vibe_skill_router_routes_new_skills(self):
        script = ROOT / "scripts" / "demo1_vibe_skill_router.py"
        for ask, expected in (
                ("abandonwareai.kro.kr/chat 브라우저 검증과 포트 재시작 자동화",
                 "demo1-chat-deploy-verify"),
                ("/chat 검증+재시작", "demo1-chat-deploy-verify"),
                ("데빈 20기 오케스트레이션",
                 "demo1-devin-offload-orchestrator"),
                ("세션 마찰 분석", "demo1-session-friction-audit"),
                ("안전 검색", "demo1-safe-search-triage"),
                ("세션 시작 프리플라이트",
                 "demo1-session-preflight-cockpit"),
                ("안전 git 조회", "demo1-git-readonly-safe")):
            with self.subTest(ask=ask):
                cp = subprocess.run(
                    [sys.executable, "-B", str(script), "resolve", ask],
                    cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, timeout=60)
                self.assertEqual(0, cp.returncode,
                                 cp.stderr.decode("utf-8", "replace"))
                doc = json.loads(cp.stdout.decode("utf-8"))
                self.assertEqual(expected, doc.get("primary"), doc)


class E05FallbackSubstRecipeRouteTest(unittest.TestCase):
    """[WHY 2026-11-26] e05-fix-dot-tool-pick-fallback-s: D14 감사로 확인된
    UX/지연 버그 수정을 고정한다 — (1) ROUTER/SCAN_FALLBACK '<ask>' 실치환,
    (2) unknown --recipe difflib 제안, (3) --for agy remap 플레이스홀더 보존
    + web-search 트리거 + routeMode 분류, (4) cockpit cached-only UAW 경로."""

    def test_no_match_emits_resolved_ask_not_literal(self):
        code, out = pick("zzzq unmapped frobnicate")
        self.assertEqual(code, 0, out)
        blob = json.dumps(out, ensure_ascii=True)
        self.assertNotIn("<ask>", blob)
        self.assertIn('resolve "zzzq unmapped frobnicate"',
                      out["primaryCommand"])
        self.assertIn('"zzzq unmapped frobnicate"', out["fallbacks"][0])
        self.assertIn('"zzzq unmapped frobnicate"',
                      out["preflight"]["nextCommand"])

    def test_ask_quotes_and_space_are_sanitized(self):
        cmd = picker._resolve_ask_cmd(picker.ROUTER_FALLBACK,
                                      'a  "quoted"   ask')
        self.assertIn("a 'quoted' ask", cmd)
        self.assertNotIn('"quoted"', cmd.split("resolve", 1)[1])

    def test_empty_ask_keeps_documented_template(self):
        self.assertEqual(picker.ROUTER_FALLBACK,
                         picker._resolve_ask_cmd(picker.ROUTER_FALLBACK, ""))

    def test_unknown_recipe_json_offers_closest_suggestion(self):
        code, out = run("--recipe", "compil", "--json")
        self.assertEqual(code, 2, out)
        doc = json.loads(out)
        self.assertEqual(doc["error"], "unknown-recipe")
        self.assertIn("compile", doc["suggestions"])

    def test_unknown_recipe_text_stderr_hints_closest(self):
        buf, err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf), redirect_stderr(err):
            code = picker.main(["--recipe", "compil", "--root", str(ROOT)])
        self.assertEqual(code, 2)
        self.assertIn("did you mean:", err.getvalue())
        self.assertIn("compile", err.getvalue())

    def test_agy_remap_preserves_placeholder_args(self):
        # mrbd-visual-gate 의 agy 변형이 --label <topic> 인자를 버리면 안 된다.
        out = picker.pick(ROOT, "mrbd gate", for_agent="agy")
        self.assertEqual(out["intent"], "mrbd-visual-gate", out)
        self.assertIn("mrbd_visual_gate.py", out["primaryCommand"])
        self.assertIn("--label <topic>", out["primaryCommand"])

    def test_merge_agent_cmd_keeps_missing_flag_placeholder(self):
        merged = picker._merge_agent_cmd(
            "python -B scripts/mrbd_visual_gate.py",
            "python -B scripts/mrbd_visual_gate.py --label <topic>")
        self.assertIn("--label <topic>", merged)
        # variant 에 이미 있는 플레이스홀더는 중복 추가하지 않는다.
        merged = picker._merge_agent_cmd(
            "python -B scripts/x.py --task <taskId> --dry-run",
            "python -B scripts/x.py --task <taskId> --mode auto")
        self.assertEqual(
            "python -B scripts/x.py --task <taskId> --dry-run", merged)

    def test_web_search_ask_routes_to_web_search_trigger(self):
        code, out = pick("web search for langchain4j maxOutputTokens")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["intent"], "web-search", out)
        self.assertEqual(out["routeMode"], "devin")
        self.assertIn('devin_search_plugin.py research --query "<public question>"',
                      out["primaryCommand"])
        self.assertNotIn("langchain4j maxOutputTokens", out["primaryCommand"])

    def test_antigravity_web_search_keeps_public_query_placeholder(self):
        code, raw = run("web search for langchain4j maxOutputTokens", "--for", "agy")
        out = json.loads(raw)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["intent"], "web-search", out)
        self.assertIn('research --host antigravity --query "<public question>"',
                      out["primaryCommand"])
        self.assertNotIn("langchain4j maxOutputTokens", out["primaryCommand"])

    def test_explicit_web_probe_keeps_local_planner(self):
        code, out = pick("web probe for langchain4j maxOutputTokens")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["intent"], "web-search-probe", out)
        self.assertEqual(out["routeMode"], "web-mcp")
        self.assertIn("web_search_probe_optimizer.py probe",
                      out["primaryCommand"])
        self.assertIn("langchain4j maxOutputTokens", out["primaryCommand"])
        self.assertNotIn("<ask>", out["primaryCommand"])

    def test_routemode_values_and_schema(self):
        code, out = pick("check db tables and rows in lmsdb")
        self.assertEqual(code, 0, out)
        self.assertIn(out["routeMode"], picker.ROUTE_MODES)
        code, out = pick("build the project after edits")
        self.assertEqual(out["routeMode"], "devin")
        code, out = pick("zzzq unmapped frobnicate")
        self.assertEqual(out["routeMode"], "script")

    def _tie_uaw_triggers(self):
        return [
            {"id": "alpha-route", "keywords": ["zztie"],
             "intent": "alpha-route", "skill": None,
             "primary": "python -B scripts/alpha.py", "check": [],
             "fallbacks": [], "syntax": "alpha"},
            {"id": "beta-route", "keywords": ["zztie"],
             "intent": "beta-route", "skill": None,
             "primary": "python -B scripts/beta.py", "check": [],
             "fallbacks": [], "syntax": "beta"},
        ]

    def test_uaw_cached_only_never_scans_sessions(self):
        import uaw_dynamic_skill_bridge as uaw
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(uaw, "observe_sessions",
                                  return_value={"sessions": []}) as observe:
            out = picker.pick(Path(directory), "zzzq unmapped",
                              uaw_cached_only=True)
            self.assertIsNone(out["intent"])
            self.assertNotIn("uawDynamic", out)
        observe.assert_not_called()

    def test_uaw_cached_only_is_default_for_interactive_cli(self):
        import uaw_dynamic_skill_bridge as uaw
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(uaw, "observe_sessions",
                                  return_value={"sessions": []}) as observe:
            buf, err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf), redirect_stderr(err):
                code = picker.main(["zzzq unmapped", "--root", directory])
            self.assertEqual(code, 0, err.getvalue())
            out = json.loads(buf.getvalue())
            self.assertIsNone(out["intent"])
            self.assertNotIn("uawDynamic", out)
        observe.assert_not_called()

    def test_uaw_refresh_opt_in_allows_session_scan(self):
        import uaw_dynamic_skill_bridge as uaw
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(
                    uaw, "observe_sessions",
                    return_value={"files": 0, "sessions": [],
                                  "errors": []}) as observe:
            buf, err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf), redirect_stderr(err):
                code = picker.main(["zzzq unmapped", "--uaw-refresh",
                                    "--root", directory])
            self.assertEqual(code, 0, err.getvalue())
            json.loads(buf.getvalue())
        self.assertTrue(observe.called)

    def test_uaw_missing_or_stale_cache_falls_back_deterministically(self):
        import time
        import uaw_dynamic_skill_bridge as uaw
        triggers = self._tie_uaw_triggers()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.object(picker, "TRIGGERS", triggers), \
                    mock.patch.object(uaw, "observe_sessions",
                                      return_value={"sessions": []}) as observe:
                missing = picker.pick(root, "zztie")
                cache = root / "data" / "agent-handoff" / "uaw_skill_cache.json"
                cache.parent.mkdir(parents=True, exist_ok=True)
                payload = {"schema": uaw.SCHEMA,
                           "generatedEpoch": time.time() - uaw.CACHE_TTL_S - 1,
                           "skills": {}}
                cache.write_text(json.dumps(payload), encoding="utf-8")
                stale = picker.pick(root, "zztie")
            observe.assert_not_called()
        self.assertEqual(missing["intent"], "alpha-route")
        self.assertEqual(stale["intent"], missing["intent"])
        self.assertNotIn("uawDynamic", missing)
        self.assertNotIn("uawDynamic", stale)

    def test_uaw_warm_cache_and_cold_scan_rank_equivalently(self):
        from collections import Counter
        import uaw_dynamic_skill_bridge as uaw
        triggers = self._tie_uaw_triggers()
        obs = {"files": 1,
               "sessions": [{"mentions": Counter({"beta-route": 20,
                                                  "alpha-route": 1}),
                             "friction": 0, "refused": 0, "tokens": 0,
                             "jb": 0, "cb": 0}],
               "errors": [], "namesSource": "explicit"}
        names = ["alpha-route", "beta-route"]
        obs["context"] = uaw._observation_context(skill_names=names)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            agg = uaw.aggregate(obs, skill_names=names)
            uaw._write_cache(root, agg)
            with mock.patch.object(picker, "TRIGGERS", triggers), \
                    mock.patch.object(uaw, "observe_sessions",
                                      return_value=obs) as warm_scan:
                warm = picker.pick(root, "zztie")
            warm_scan.assert_not_called()
            cache = root / "data" / "agent-handoff" / "uaw_skill_cache.json"
            cache.unlink()
            with mock.patch.object(picker, "TRIGGERS", triggers), \
                    mock.patch.object(uaw, "observe_sessions",
                                      return_value=obs) as cold_scan:
                cold = picker.pick(root, "zztie", uaw_cached_only=False)
            self.assertEqual(cold_scan.call_count, 1)
        self.assertEqual(warm["intent"], "beta-route")
        self.assertEqual(cold["intent"], warm["intent"])
        self.assertEqual(cold["uawDynamic"]["scores"],
                         warm["uawDynamic"]["scores"])
        self.assertEqual(cold["uawDynamic"]["rankedSkills"],
                         warm["uawDynamic"]["rankedSkills"])


class RouterFallbackReportingTests(unittest.TestCase):
    def test_atf_fallback_uses_root_first_signature_and_reports_router_metadata(self):
        import agent_tool_find as atf
        ask = "design positive reward and tool-router reuse audit"
        calls = []

        def fake_find(root, query, agent=None):
            calls.append((root, query, agent))
            return {
                "toolId": "fixture-tool", "verifiedExisting": True,
                "command": "python -B scripts/fixture_tool.py", "syntaxHint": "fixture syntax",
            }

        with mock.patch.object(atf, "find", side_effect=fake_find):
            result = picker.pick(ROOT, ask, for_agent="codex")
        self.assertEqual(calls[0][0], ROOT)
        self.assertEqual(calls[0][1], ask)
        self.assertEqual(calls[0][2], "codex")
        self.assertEqual(result["intent"], "orchestration-router-audit")
        self.assertEqual(result["triggerId"], "atf-fixture-tool")
        self.assertEqual(result["skill"]["name"], "session-evidence-analysis")
        self.assertEqual(result["matchStatus"], "static-no-match-atf-hit")
        self.assertEqual(result["routerFallback"]["agentToolFind"]["status"], "hit")
        self.assertIn("orchestration-router-audit", result["routerFallback"].get("intent", ""))
        self.assertEqual(result["routerFallback"]["access"], "read-only")

    def test_atf_error_and_final_no_match_are_unambiguous(self):
        import agent_tool_find as atf
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(atf, "find", side_effect=TypeError("wrong order regression")):
                result = picker.pick(Path(directory), "zzzq no static trigger")
        self.assertIsNone(result["intent"])
        self.assertEqual(result["matchStatus"], "static-and-atf-no-match")
        self.assertEqual(result["routerFallback"]["agentToolFind"]["status"], "error")
        self.assertEqual(result["routerFallback"]["agentToolFind"]["errorType"], "TypeError")
        self.assertEqual(result["routerFallback"]["executionStatus"], "NOT_RUN")

    def test_router_fallback_supplies_pattern_reuse_stats(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            index_dir = root / ".agents"
            index_dir.mkdir(parents=True)
            for skill in ("alpha-skill", "beta-skill"):
                sdir = index_dir / "skills" / skill
                sdir.mkdir(parents=True)
                (sdir / "SKILL.md").write_text("# " + skill + "\n", encoding="utf-8")
            (index_dir / "skills-intent-index.yaml").write_text(json.dumps({
                "schemaVersion": 1,
                "families": {},
                "default_forbid_families": [],
                "intents": [
                    {"intent": "alpha-tie", "match": ["tieprobe"], "primary_skill": "alpha-skill"},
                    {"intent": "beta-tie", "match": ["tieprobe"], "primary_skill": "beta-skill"},
                ],
                "fallback": {"primary_skill": "alpha-skill"},
            }), encoding="utf-8")
            strat_path = root / "data" / "agent-handoff" / "orch-dynamic" / "allocation_strategy.json"
            strat_path.parent.mkdir(parents=True)
            strat_path.write_text(json.dumps({
                "schema": "awx.orch.allocation-strategy.v1",
                "patternReuse": {"skills": {"beta-skill": {"positiveBoost": 8.0, "verifiedWins": 2}}},
            }), encoding="utf-8")
            meta = picker._vibe_router_fallback(root, "tieprobe", "python -B scripts/demo1_vibe_skill_router.py resolve tieprobe", "test")
        self.assertEqual(meta["intent"], "beta-tie")
        self.assertEqual(meta["primary"], "beta-skill")
        self.assertEqual(meta["positiveTieBreak"]["weight"], 8.0)


class RouterFallbackPropagationTests(unittest.TestCase):
    def write_skill(self, root, name):
        skill_dir = root / ".agents" / "skills" / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: %s\ndescription: fixture %s\n---\n" % (name, name),
            encoding="utf-8")

    def write_router_fixture(self, root):
        for name in ("fixture-primary", "fixture-optional",
                     "fixture-guard-one", "fixture-guard-two"):
            self.write_skill(root, name)
        (root / ".agents" / "skills-intent-index.yaml").write_text(json.dumps({
            "schemaVersion": 1,
            "families": {},
            "default_forbid_families": [],
            "auto_promote": {
                "subsystem_names": ["extremez", "overdrive"],
                "tier2_strategic": {"signals": ["multi_subsystem"]},
                "invariant_guards": ["fixture-guard-one", "fixture-guard-two"],
            },
            "intents": [{
                "intent": "fixture-router-intent",
                "match": ["zztie"],
                "primary_skill": "fixture-primary",
                "optional_skill": "fixture-optional",
            }],
            "fallback": {},
        }), encoding="utf-8")
        for rel in FallbackPreflightTest.PATHS:
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# fixture\n", encoding="utf-8")

    def test_no_match_propagates_intent_primary_and_caps_loadout_at_three(self):
        import agent_tool_find as atf
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_router_fixture(root)
            with mock.patch.object(picker, "TRIGGERS", []), \
                    mock.patch.object(atf, "find", return_value=None):
                result = picker.pick(root, "zztie extremez overdrive")
        self.assertEqual(result["matchStatus"], "static-and-atf-no-match")
        self.assertEqual(result["intent"], "fixture-router-intent")
        self.assertEqual(result["skill"]["name"], "fixture-primary")
        self.assertTrue(result["skill"]["exists"], result)
        self.assertTrue(result["skill"]["frontmatterOk"], result)
        self.assertEqual(result["skillLoadout"],
                         ["fixture-primary", "fixture-guard-one", "fixture-guard-two"])
        self.assertLessEqual(len(result["skillLoadout"]), 3)
        self.assertEqual(result["loadoutDropped"], ["fixture-optional"])
        self.assertEqual(result["loadoutSummary"]["droppedSkills"], ["fixture-optional"])
        self.assertTrue(result["verifiedExisting"], result)
        self.assertEqual(result["missingPaths"], [])

    def test_vibe_router_fallback_retains_guards_for_loadout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_router_fixture(root)
            meta = picker._vibe_router_fallback(
                root, "zztie extremez overdrive",
                "python -B scripts/demo1_vibe_skill_router.py resolve zztie", "test")
        self.assertEqual(meta["status"], "resolved")
        self.assertEqual(meta["primary"], "fixture-primary")
        self.assertEqual(meta["optional"], "fixture-optional")
        self.assertEqual(meta["guards"], ["fixture-guard-one", "fixture-guard-two"])

    def test_atf_hit_keeps_tool_bridge_but_promotes_specific_router_route(self):
        import agent_tool_find as atf
        ask = "zzzq atf router propagation"

        def fake_find(root, query, agent=None):
            return {"toolId": "generic-tool", "verifiedExisting": True,
                    "command": "python -B scripts/fixture_tool.py",
                    "syntaxHint": "fixture syntax"}

        fallback = {"status": "resolved", "intent": "specific-router-intent",
                    "primary": "session-evidence-analysis", "executionStatus": "NOT_RUN"}
        with mock.patch.object(atf, "find", side_effect=fake_find), \
                mock.patch.object(picker, "_vibe_router_fallback", return_value=fallback):
            result = picker.pick(ROOT, ask, for_agent="codex")
        self.assertEqual(result["matchStatus"], "static-no-match-atf-hit")
        self.assertEqual(result["intent"], "specific-router-intent")
        self.assertEqual(result["triggerId"], "atf-generic-tool")
        self.assertEqual(result["primaryCommand"], "python -B scripts/fixture_tool.py")
        self.assertEqual(result["skill"]["name"], "session-evidence-analysis")
        self.assertEqual(result["skillLoadout"], ["session-evidence-analysis"])
        self.assertTrue(result["verifiedExisting"], result)

    def test_resolved_primary_without_intent_still_fills_top_level_skill(self):
        import agent_tool_find as atf
        fallback = {"status": "resolved", "primary": "session-evidence-analysis",
                    "executionStatus": "NOT_RUN"}
        with mock.patch.object(atf, "find", return_value=None), \
                mock.patch.object(picker, "_vibe_router_fallback", return_value=fallback):
            result = picker.pick(ROOT, "zzzq no static trigger")
        self.assertIsNone(result["intent"])
        self.assertEqual(result["skill"]["name"], "session-evidence-analysis")
        self.assertEqual(result["skillLoadout"], ["session-evidence-analysis"])

    def test_missing_router_primary_marks_pick_unverified(self):
        import agent_tool_find as atf
        fallback = {"status": "resolved", "intent": "missing-skill-intent",
                    "primary": "definitely-missing-skill", "executionStatus": "NOT_RUN"}
        with mock.patch.object(atf, "find", return_value=None), \
                mock.patch.object(picker, "_vibe_router_fallback", return_value=fallback):
            result = picker.pick(ROOT, "zzzq no static trigger")
        self.assertEqual(result["intent"], "missing-skill-intent")
        self.assertEqual(result["skill"]["name"], "definitely-missing-skill")
        self.assertFalse(result["skill"]["exists"], result)
        self.assertFalse(result["verifiedExisting"], result)
        self.assertIn(".agents/skills/definitely-missing-skill/SKILL.md", result["missingPaths"])

    def test_text_mode_uses_propagated_router_skill(self):
        import agent_tool_find as atf
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_router_fixture(root)
            buf = io.StringIO()
            with mock.patch.object(picker, "TRIGGERS", []), \
                    mock.patch.object(atf, "find", return_value=None), \
                    redirect_stdout(buf):
                code = picker.main(["zztie extremez overdrive", "--root", str(root), "--text"])
        self.assertEqual(code, 0)
        self.assertIn("intent=fixture-router-intent", buf.getvalue())
        self.assertIn("skill=fixture-primary", buf.getvalue())
        self.assertNotIn("skill=none", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
