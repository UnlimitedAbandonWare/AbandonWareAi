#!/usr/bin/env python3
"""Fixture-only contract tests for scripts/test_model_policy.py and the two
runner --model-purpose options. Zero live server calls; catalogs come from
JSON fixtures written under a temp dir.

Run: python -B scripts/test_test_model_policy.py
Exit 0 when every case passes.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "test_model_policy.py"
PROBE = ROOT / "scripts" / "main_chat_target_probe.py"
PHASE2 = ROOT / "scripts" / "phase2_full_app_browser_tests.js"

PRE = "2026-10-02T12:00:00+09:00"      # before the 2026-12-30 KST cutoff
EDGE_IN = "2026-12-30T23:59:00+09:00"  # still api-first
POST = "2026-12-31T00:00:00+09:00"    # dynamic mode


def entry(mid, provider, status, selectable, model_id=None, reason=""):
    return {
        "id": mid,
        "provider": provider,
        "endpointId": "local-default" if provider == "Ollama" else mid.split(":")[0],
        "modelId": model_id or mid.split(":")[-1],
        "status": status,
        "selectable": selectable,
        "reason": reason,
        "release": "unknown",
        "evidence": "fixture",
    }


def catalog(*, astra_ok=True, sol_ok=True, oauth_ok=True, api3_ok=True, local_ok=True):
    rows = []
    if local_ok:
        rows += [
            entry("gemma4:26b", "Ollama", "installed", True),
            entry("qwen3.5:9b", "Ollama", "installed", True),
        ]
    rows.append(entry("llmrouter.api3", "groq",
                      "configured" if api3_ok else "unavailable",
                      api3_ok, model_id="openai/gpt-oss-120b",
                      reason="" if api3_ok else "remote_selection_disabled"))
    for mid in ("gpt-6-astra", "gpt-reserve", "gpt-6.2-sol", "gpt-5.6-sol", "gpt-5.6-terra",
                "gpt-5.6-luna", "gpt-5.5", "codex-auto-review"):
        ok = oauth_ok and (mid != "gpt-6-astra" or astra_ok) and (mid != "gpt-6.2-sol" or sol_ok)
        rows.append(entry(f"chatgpt-oauth:{mid}", "chatgpt_oauth",
                          "configured" if ok else "unavailable", ok,
                          model_id=mid, reason="" if ok else "provider_error"))
    return rows


class Cli:
    """Subprocess wrapper: one JSON object on stdout; exit code captured."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.catalog_path = tmp / "catalog.json"
        self.usage = tmp / "usage.jsonl"

    def write_catalog(self, rows):
        self.catalog_path.write_text(json.dumps(rows), encoding="utf-8")
        return self.catalog_path

    def run(self, *args, now=PRE, use_catalog=True):
        cmd = [sys.executable, "-B", str(TOOL), *args,
               "--usage-log", str(self.usage)]
        if use_catalog:
            cmd += ["--catalog", str(self.catalog_path)]
        if now is not None and args[0] in ("resolve", "check", "plan"):
            cmd += ["--now", now]
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        out = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT,
                             encoding="utf-8", errors="replace", env=env)
        line = out.stdout.strip().splitlines()
        payload = json.loads(line[-1]) if line else {}
        return out.returncode, payload, out


class StartupTest(unittest.TestCase):
    def test_import_defers_network_and_cli_modules(self):
        code = (
            "import importlib.util, sys\n"
            "before = set(sys.modules)\n"
            f"spec = importlib.util.spec_from_file_location('startup_policy', {str(TOOL)!r})\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "eager = (set(sys.modules) - before) & {'urllib.request', 'socket', 'argparse'}\n"
            "assert not eager, sorted(eager)\n"
        )
        proc = subprocess.run([sys.executable, "-B", "-c", code],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_fixture_resolve_never_loads_network_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli = Cli(Path(tmp))
            cli.write_catalog(catalog())
            argv = ["resolve", "--purpose", "quality", "--catalog",
                    str(cli.catalog_path), "--usage-log", str(cli.usage),
                    "--now", PRE]
            code = (
                "import runpy, sys\n"
                f"sys.argv = [{str(TOOL)!r}]\n"
                f"module = runpy.run_path({str(TOOL)!r})\n"
                f"assert module['main']({argv!r}) == 0\n"
                "assert 'urllib.request' not in sys.modules\n"
            )
            proc = subprocess.run([sys.executable, "-B", "-c", code],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cli = Cli(Path(self._td.name))

    def tearDown(self):
        self._td.cleanup()

    # 1. quality before cutoff -> strongest oauth model
    def test_01_quality_first_rank(self):
        self.cli.write_catalog(catalog())
        rc, out, _ = self.cli.run("resolve", "--purpose", "quality")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["verdict"], "RESOLVED")
        self.assertEqual(out["mode"], "api_first")
        self.assertEqual(out["selected"], "chatgpt-oauth:gpt-6.2-sol")

    # 2. first rank not selectable -> next rank
    def test_02_primary_sol_unavailable_falls_to_astra(self):
        self.cli.write_catalog(catalog(sol_ok=False))
        rc, out, _ = self.cli.run("resolve", "--purpose", "quality")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["selected"], "chatgpt-oauth:gpt-6-astra")

    # 3. no API candidate before cutoff -> BLOCKED_API, never a local pick
    def test_03_all_api_down_blocked_not_local(self):
        self.cli.write_catalog(catalog(oauth_ok=False, api3_ok=False))
        rc, out, _ = self.cli.run("resolve", "--purpose", "quality")
        self.assertEqual(rc, 6, out)
        self.assertEqual(out["verdict"], "BLOCKED_API")
        self.assertIsNone(out["selected"])
        chosen_lanes = [c["lane"] for c in out["candidates"] if c.get("chosen")]
        self.assertNotIn("local", chosen_lanes)

    # 4. cutoff edge inclusive
    def test_04_edge_still_api_first(self):
        self.cli.write_catalog(catalog())
        rc, out, _ = self.cli.run("resolve", "--purpose", "smoke", now=EDGE_IN)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["mode"], "api_first")
        self.assertTrue(out["selected"].startswith("chatgpt-oauth:"))

    # 5. after cutoff -> dynamic, local lane becomes legal
    def test_05_after_cutoff_dynamic_allows_local(self):
        self.cli.write_catalog(catalog(oauth_ok=False, api3_ok=False))
        rc, out, _ = self.cli.run("resolve", "--purpose", "quality", now=POST)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["mode"], "dynamic")
        self.assertEqual(out["selected"], "gemma4:26b")

    # 6. explicit local_fallback purpose -> local allowed even before cutoff
    def test_06_local_fallback_before_cutoff(self):
        self.cli.write_catalog(catalog())
        rc, out, _ = self.cli.run("resolve", "--purpose", "local_fallback")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["selected"], "gemma4:26b")


class RetiredProviderTest(unittest.TestCase):
    def test_stale_routes_cannot_be_selected_even_if_catalog_marks_them_ready(self):
        spec = importlib.util.spec_from_file_location("retired_route_policy", TOOL)
        policy_tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(policy_tool)
        config = policy_tool.load_policy()
        config["purposes"]["quality"]["prefer"][:0] = ["llmrouter.api3", "llmrouter.stale-relay"]
        rows = catalog() + [entry("llmrouter.stale-relay", "groq", "configured", True)]
        with tempfile.TemporaryDirectory() as tmp:
            result = policy_tool.resolve("quality", catalog=rows, policy=config,
                                         now=policy_tool.parse_now(PRE), usage_log=Path(tmp) / "usage.jsonl")
        self.assertEqual(result["selected"], "chatgpt-oauth:gpt-6.2-sol")
        self.assertEqual([row["excluded"] for row in result["candidates"][:2]], ["provider_retired"] * 2)
        self.assertFalse(any(row["available"] for row in result["candidates"][:2]))


class CheckTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cli = Cli(Path(self._td.name))
        self.cli.write_catalog(catalog())

    def tearDown(self):
        self._td.cleanup()

    # 7. selected==observed OK; mismatch SILENT_FALLBACK; pre-cutoff local LOCAL_BEFORE_CUTOFF
    def test_07_check_verdicts(self):
        rc, out, _ = self.cli.run("check", "--selected", "chatgpt-oauth:gpt-5.6-luna",
                                  "--observed", "chatgpt-oauth:gpt-5.6-luna")
        self.assertEqual((rc, out["verdict"]), (0, "OK"))
        rc, out, _ = self.cli.run("check", "--selected", "chatgpt-oauth:gpt-5.6-luna",
                                  "--observed", "gpt-5.6-luna")
        self.assertEqual((rc, out["verdict"]), (0, "OK"))
        rc, out, _ = self.cli.run("check", "--selected", "chatgpt-oauth:gpt-5.6-luna",
                                  "--observed", "chatgpt-oauth:gpt-5.5")
        self.assertEqual((rc, out["verdict"]), (1, "SILENT_FALLBACK"))
        rc, out, _ = self.cli.run("check", "--selected", "chatgpt-oauth:gpt-5.6-luna",
                                  "--observed", "gemma4:26b")
        self.assertEqual((rc, out["verdict"]), (1, "LOCAL_BEFORE_CUTOFF"))

    # 7b. no model answered (e.g. send failed) is UNOBSERVED, not a fallback
    def test_07b_unobserved(self):
        for empty in ("", "null", "none", "null"):
            rc, out, _ = self.cli.run("check", "--selected",
                                      "chatgpt-oauth:gpt-5.6-luna",
                                      "--observed", empty)
            self.assertEqual((rc, out["verdict"]), (1, "UNOBSERVED"), empty)

    # 7c. a bare api modelId observed is still the api lane (mismatch =
    #     SILENT_FALLBACK, never LOCAL_BEFORE_CUTOFF)
    def test_07c_bare_api_observed(self):
        rc, out, _ = self.cli.run("check", "--selected",
                                  "chatgpt-oauth:gpt-5.6-luna",
                                  "--observed", "gpt-5.5")
        self.assertEqual((rc, out["verdict"]), (1, "SILENT_FALLBACK"))

    # 7d. live-probe regression (devin-chat-live-probe-20261019): UI/server
    #     report a bare modelId + provider without the route prefix — never
    #     LOCAL_BEFORE_CUTOFF; with catalog+provider it resolves to the route.
    def test_07d_bare_modelid_provider_not_local(self):
        rc, out, _ = self.cli.run("check", "--selected", "llmrouter.api3",
                                  "--observed", "openai/gpt-oss-120b",
                                  "--provider", "groq")
        self.assertEqual((rc, out["verdict"]), (0, "OK"))
        rc, out, _ = self.cli.run("check", "--selected", "llmrouter.api3",
                                  "--observed", "openai/gpt-oss-120b",
                                  "--provider", "groq", use_catalog=False)
        self.assertEqual(out["verdict"], "SILENT_FALLBACK")

    # 7e. real local ids still flagged, provider absent or a local provider
    def test_07e_local_ids_still_flagged(self):
        for extra in ([], ["--provider", "Ollama"]):
            for observed in ("qwen3.5:9b", "gemma4:26b", "ollama:qwen3.5:9b"):
                rc, out, _ = self.cli.run("check", "--selected", "llmrouter.api3",
                                          "--observed", observed, *extra)
                self.assertEqual((rc, out["verdict"]),
                                 (1, "LOCAL_BEFORE_CUTOFF"),
                                 (observed, extra, out))


class UsageAndBudgetTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cli = Cli(Path(self._td.name))
        self.cli.write_catalog(catalog())

    def tearDown(self):
        self._td.cleanup()

    # 8. a recorded 429 excludes that model on the next resolve (same purpose)
    def test_08_429_record_excludes_next_resolve(self):
        rc, _, _ = self.cli.run("record", "--agent", "devin", "--purpose", "quality",
                                "--model", "chatgpt-oauth:gpt-6.2-sol", "--code", "429",
                                "--run", "t1")
        self.assertEqual(rc, 0)
        rc, out, _ = self.cli.run("resolve", "--purpose", "quality")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["selected"], "chatgpt-oauth:gpt-6-astra")
        rc, out, _ = self.cli.run("resolve", "--purpose", "smoke")
        self.assertEqual(out["selected"], "chatgpt-oauth:gpt-6.2-sol")
        self.assertNotIn("chatgpt-oauth:gpt-5.6-luna", out["alternates"])

    # 9. record schema carries no prompt/answer/question text fields
    def test_09_record_schema_minimal(self):
        rc, _, _ = self.cli.run("record", "--agent", "devin", "--purpose", "smoke",
                                "--model", "chatgpt-oauth:gpt-5.6-luna", "--code", "200",
                                "--run", "t9")
        self.assertEqual(rc, 0)
        line = self.cli.usage.read_text(encoding="utf-8").strip()
        row = json.loads(line)
        allowed = {"ts", "agent", "purpose", "model", "code", "run", "kind", "tool"}
        self.assertTrue(set(row).issubset(allowed), set(row) - allowed)
        for banned in ("prompt", "question", "answer", "message", "text", "token", "key"):
            self.assertNotIn(banned, row)

    # 10. budget cap 25/run
    def test_10_budget_cap(self):
        for i in range(25):
            self.cli.run("record", "--agent", "devin", "--purpose", "regression",
                         "--model", "chatgpt-oauth:gpt-5.6-terra", "--code", "200",
                         "--run", "t10")
        rc, out, _ = self.cli.run("budget", "--run", "t10")
        self.assertEqual(out["verdict"], "BUDGET_EXCEEDED")
        self.assertEqual(out["used"], 25)
        rc, out, _ = self.cli.run("budget", "--run", "other")
        self.assertEqual(out["verdict"], "OK")


class RunnerContractTest(unittest.TestCase):
    """11. without --model-purpose the runners behave exactly as before."""

    def test_11_probe_default_unchanged(self):
        spec = importlib.util.spec_from_file_location("probe", PROBE)
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        calls = []
        probe.probe = lambda name, url: {
            "tool": "main_chat_target_probe", "target": name, "url": url,
            "status": 200, "title": "t", "chatUiMarkersFound": 3,
            "chatJsRef": True, "interviewDemoMarker": False, "verdict": "MAIN_OK"}
        probe.model_policy_step = lambda *a, **k: calls.append((a, k)) or {"purpose": "smoke"}
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = probe.main(["--local"])
        row = json.loads(buf.getvalue().strip())
        self.assertEqual(rc, 0)
        self.assertEqual(row["verdict"], "MAIN_OK")
        self.assertNotIn("modelPolicy", row)
        self.assertEqual(calls, [])

    def test_11b_probe_flag_invokes_step(self):
        spec = importlib.util.spec_from_file_location("probe", PROBE)
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        calls = []
        probe.probe = lambda name, url: {
            "tool": "main_chat_target_probe", "target": name, "url": url,
            "status": 200, "verdict": "MAIN_OK"}
        probe.model_policy_step = lambda *a, **k: calls.append((a, k)) or {"verdict": "RESOLVED"}
        buf = io.StringIO()
        with redirect_stdout(buf):
            probe.main(["--local", "--model-purpose", "smoke", "--no-send"])
        row = json.loads(buf.getvalue().strip())
        self.assertIn("modelPolicy", row)
        self.assertEqual(len(calls), 1)

    def test_11c_phase2_argparse_default(self):
        if shutil.which("node") is None:
            self.skipTest("node not on PATH")
        code = (
            "const m=require(process.argv[1]);"
            "const a=m.parseArgs(['http://127.0.0.1:18180']);"
            "const b=m.parseArgs(['http://127.0.0.1:18180','--model-purpose','smoke']);"
            "process.stdout.write(JSON.stringify([a,b]));")
        out = subprocess.run(["node", "-e", code, str(PHASE2)],
                             capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(out.returncode, 0, out.stderr)
        a, b = json.loads(out.stdout)
        self.assertEqual(a["origin"], "http://127.0.0.1:18180")
        self.assertIsNone(a["modelPurpose"])
        self.assertEqual(b["modelPurpose"], "smoke")


class NeverSelectTest(unittest.TestCase):
    # 12. codex-auto-review is never picked for any purpose
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cli = Cli(Path(self._td.name))

    def tearDown(self):
        self._td.cleanup()

    def test_12_codex_auto_review_never_selected(self):
        rows = catalog(oauth_ok=False)
        rows = [r if r["id"] != "chatgpt-oauth:codex-auto-review" else
                entry("chatgpt-oauth:codex-auto-review", "chatgpt_oauth",
                      "configured", True, model_id="codex-auto-review")
                for r in rows]
        rows = [r for r in rows if r["provider"] != "Ollama" and r["id"] != "llmrouter.api3"]
        self.cli.write_catalog(rows)
        for purpose in ("quality", "regression", "smoke", "cross_provider"):
            rc, out, _ = self.cli.run("resolve", "--purpose", purpose)
            self.assertNotEqual(out.get("selected"), "chatgpt-oauth:codex-auto-review")
            if purpose != "cross_provider":
                self.assertEqual(rc, 6, (purpose, out))
                self.assertEqual(out["verdict"], "BLOCKED_API")


class PracticePolicyTest(unittest.TestCase):
    """13-18. Correction scope: practice_* purposes, auto classification,
    per-question re-resolve with newConversation flags, dynamic mode, and
    the public-URL guard on the practice runner."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cli = Cli(Path(self._td.name))
        self.cli.write_catalog(catalog())

    def tearDown(self):
        self._td.cleanup()

    def _write(self, name, text):
        p = self.cli.tmp / name
        p.write_text(text, encoding="utf-8")
        return p

    # 13. short greeting -> practice_chat -> active SOL route
    def test_13_greeting_practice_chat(self):
        f = self._write("hi.txt", "안녕! 잘 지내?")
        rc, out, _ = self.cli.run("resolve", "--purpose", "auto",
                                  "--prompt-file", str(f))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["classifiedPurpose"], "practice_chat")
        self.assertEqual(out["selected"], "chatgpt-oauth:gpt-6.2-sol")
        self.assertTrue(out["autoReason"].startswith("auto→practice_chat"))

    # 14. code block + long question -> practice_reasoning -> sol
    def test_14_code_long_practice_reasoning(self):
        f = self._write("code.txt", "```python\ndef f(x):\n    return x\n```\n"
                        + "설명해줘 " + "가" * 900)
        rc, out, _ = self.cli.run("resolve", "--purpose", "auto",
                                  "--prompt-file", str(f))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["classifiedPurpose"], "practice_reasoning")
        self.assertEqual(out["selected"], "chatgpt-oauth:gpt-6.2-sol")

    # 15. evidence keywords + attachment -> quality
    def test_15_evidence_attachment_quality(self):
        f = self._write("ev.txt", "첨부한 문서의 근거와 출처를 정리해줘")
        rc, out, _ = self.cli.run("resolve", "--purpose", "auto",
                                  "--prompt-file", str(f), "--has-attachment")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["classifiedPurpose"], "quality")
        self.assertEqual(out["selected"], "chatgpt-oauth:gpt-6.2-sol")

    # 16. per-question re-pick; model change -> newConversation flag
    def test_16_plan_per_question_models(self):
        prompts = [
            {"text": "안녕!", "attachment": False},
            {"text": "오늘 점심 뭐 먹을까?", "attachment": False},
            {"text": "```js\nfunction x(){}\n```\n설명 " + "가" * 900,
             "attachment": False},
            {"text": "이 문서의 출처와 근거", "attachment": True},
        ]
        f = self._write("prompts.json", json.dumps(prompts, ensure_ascii=False))
        rc, out, _ = self.cli.run("plan", "--prompts-file", str(f))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["verdict"], "PLANNED")
        purposes = [i["purpose"] for i in out["items"]]
        self.assertEqual(purposes, ["practice_chat", "practice_chat",
                                    "practice_reasoning", "quality"])
        models = [i["selected"] for i in out["items"]]
        self.assertEqual(models, ["chatgpt-oauth:gpt-6.2-sol"] * 2 +
                         ["chatgpt-oauth:gpt-6.2-sol", "chatgpt-oauth:gpt-6.2-sol"])
        flags = [i["newConversation"] for i in out["items"]]
        self.assertEqual(flags, [True, False, False, False])

        self.cli.run("record", "--agent", "devin", "--purpose", "quality",
                     "--model", "chatgpt-oauth:gpt-6.2-sol", "--code", "429",
                     "--run", "same-model-test")
        rc, changed, _ = self.cli.run("plan", "--prompts-file", str(f))
        self.assertEqual(rc, 0, changed)
        self.assertEqual(changed["items"][-1]["selected"], "chatgpt-oauth:gpt-6-astra")
        self.assertEqual([item["newConversation"] for item in changed["items"]], [True, False, False, True])

    # 17. after cutoff + practice prompt -> dynamic mode, local candidates allowed
    def test_17_practice_dynamic_after_cutoff(self):
        f = self._write("hi.txt", "안녕! 잘 지내?")
        rc, out, _ = self.cli.run("resolve", "--purpose", "auto",
                                  "--prompt-file", str(f), now=POST)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["mode"], "dynamic")
        self.assertEqual(out["classifiedPurpose"], "practice_chat")
        locals_ok = [c for c in out["candidates"]
                     if c["lane"] == "local" and c.get("available")]
        self.assertTrue(locals_ok, out["candidates"])

    # 18. practice runner refuses a non-loopback URL unless --public is given
    def test_18_public_url_requires_flag(self):
        if shutil.which("node") is None:
            self.skipTest("node not on PATH")
        runner = ROOT / "scripts" / "chat_practice_browser.js"
        code = (
            "const m=require(process.argv[1]);"
            "let threw=null;try{m.parseArgs(['--prompts','p.json','--base','https://abandonwareai.kro.kr']);}"
            "catch(e){threw=e.message;}"
            "const ok=m.parseArgs(['--prompts','p.json','--base','https://abandonwareai.kro.kr','--public']);"
            "const loc=m.parseArgs(['--prompts','p.json']);"
            "process.stdout.write(JSON.stringify({threw,pubMax:ok.maxCalls,base:loc.base}));")
        out = subprocess.run(["node", "-e", code, str(runner)],
                             capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(out.returncode, 0, out.stderr)
        res = json.loads(out.stdout)
        self.assertEqual(res["threw"], "PUBLIC_REQUIRES_FLAG")
        self.assertEqual(res["pubMax"], 3)
        self.assertEqual(res["base"], "http://127.0.0.1:18180")


class SpendGateEnvTest(unittest.TestCase):
    """19-21. AWX_AGENT_ALLOW_PAID_MODELS is a kill switch, not an opt-in
    (SSOT configs/agent-api-spend-guard.yaml paid_default_on: true):
    env unset/other -> paid allowed; explicit false values -> blocked."""

    KILL = ROOT / "scripts" / "apikit" / "providers" / "openai.py"
    GUARD = ROOT / "scripts" / "agent_api_spend_guard.ps1"

    def _openai(self):
        apikit_dir = str(self.KILL.parent.parent)
        if apikit_dir not in sys.path:
            sys.path.insert(0, apikit_dir)
        spec = importlib.util.spec_from_file_location("apikit_openai", self.KILL)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _ctx(self):
        return {"secrets": {"OPENAI_API_KEY": "sk-fixture"},
                "scopes": {"Process": {}, "User": {}, "Machine": {}},
                "timeout": 1, "secret_values": (), "paid": True,
                "openai_models": ["gpt-5.6-mini-x"]}

    # 19. env unset -> paid call proceeds to HTTP (stubbed)
    def test_19_env_unset_paid_allowed(self):
        mod = self._openai()
        saved = os.environ.pop("AWX_AGENT_ALLOW_PAID_MODELS", None)
        calls = []
        orig = mod.common.http_request
        try:
            mod.common.http_request = lambda *a, **k: calls.append(a) or {
                "status": 200, "headers": {}, "ms": 1, "error": None,
                "error_kind": None, "text": json.dumps({"id": "r1"})}
            self.assertFalse(mod._paid_kill_switched())
            row = mod.call(self._ctx())[0]
            self.assertTrue(calls, "paid call must reach HTTP when env unset")
            self.assertEqual(row["cls"], mod.common.OK, row["detail"])
        finally:
            mod.common.http_request = orig
            if saved is not None:
                os.environ["AWX_AGENT_ALLOW_PAID_MODELS"] = saved

    # 20. explicit false values -> refused before any HTTP
    def test_20_env_false_values_paid_blocked(self):
        mod = self._openai()
        saved = os.environ.pop("AWX_AGENT_ALLOW_PAID_MODELS", None)
        calls = []
        orig = mod.common.http_request
        try:
            mod.common.http_request = lambda *a, **k: calls.append(a) or {}
            for val in ("0", "false", "no", "off"):
                os.environ["AWX_AGENT_ALLOW_PAID_MODELS"] = val
                self.assertTrue(mod._paid_kill_switched(), val)
                row = mod.call(self._ctx())[0]
                self.assertIn("kill-switch", row["detail"], val)
            self.assertFalse(calls, "kill-switch must refuse before HTTP")
        finally:
            mod.common.http_request = orig
            if saved is None:
                os.environ.pop("AWX_AGENT_ALLOW_PAID_MODELS", None)
            else:
                os.environ["AWX_AGENT_ALLOW_PAID_MODELS"] = saved

    # 21. ps1 guard: unset -> Assert allows paid provider; =0 -> blocked;
    #     =0 + local provider still allowed (kill switch is paid-only)
    def test_21_ps1_guard_kill_switch(self):
        if shutil.which("powershell") is None:
            self.skipTest("powershell not on PATH")

        def run_guard(env_val):
            lines = [
                "$env:AWX_AGENT_HOST='test'",
                ("$env:AWX_AGENT_ALLOW_PAID_MODELS='{0}'".format(env_val)
                 if env_val is not None else
                 "Remove-Item Env:AWX_AGENT_ALLOW_PAID_MODELS -EA SilentlyContinue"),
                ". '{0}'".format(str(self.GUARD).replace("'", "''")),
                ("Assert-AgentSpendAllow -Purpose t -Provider openai "
                 "-Model gpt-5.6-mini-x -Caller t"),
                ("Assert-AgentSpendAllow -Purpose t -Provider ollama "
                 "-Model qwen3 -Caller t -ProbeId local"),
            ]
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-Command", "; ".join(lines)],
                capture_output=True, text=True, cwd=ROOT, timeout=120)
            return proc.stdout

        def verdicts(out):
            return [l.strip() for l in out.splitlines()
                    if l.strip() in ("True", "False")]

        self.assertEqual(["True", "True"], verdicts(run_guard(None)))
        out = run_guard("0")
        self.assertIn("paid_blocked_kill_switch", out)
        self.assertEqual(["False", "True"], verdicts(out))


class WireObservationTest(unittest.TestCase):
    """22-25. model_policy_step prefers providerUsed/modelUsed wire fields
    (sse-provider-field: the final SSE event and the sync body share the
    @JsonUnwrapped GenerationObservation contract), falls back to the
    observedProvider/observedModel aliases and then to the operator flag,
    and reports the harvest source as wire|flag."""

    class _Resp:
        """Minimal urlopen response: status + headers + one JSON body."""

        def __init__(self, payload, headers=None, status=200):
            self.status = status
            self.headers = headers or {}
            self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, _size=-1):
            return self._body

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cli = Cli(Path(self._td.name))
        self.cli.write_catalog(catalog() + [
            entry("llmrouter.gemini-cue", "gemini", "configured", True, model_id="gemini-flash")
        ])
        spec = importlib.util.spec_from_file_location("tmp_tool", TOOL)
        self.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.tool)

    def tearDown(self):
        self._td.cleanup()

    def _step(self, payload, headers=None, **kw):
        orig = self.tool.urllib.request.urlopen
        self.tool.urllib.request.urlopen = \
            lambda req, timeout=None: self._Resp(payload, headers)
        try:
            # The explicit cross-provider fixture selects the Gemini route.
            return self.tool.model_policy_step(
                "local", "http://127.0.0.1:9", "cross_provider",
                catalog_path=str(self.cli.catalog_path),
                usage_log=str(self.cli.usage),
                now=self.tool.parse_now(PRE), **kw)
        finally:
            self.tool.urllib.request.urlopen = orig

    # 22. new-server wire fields win; sources reported as wire
    def test_22_wire_fields_preferred(self):
        out = self._step({"type": "final", "data": "OK",
                          "modelUsed": "gemini-flash",
                          "providerUsed": "gemini"})
        self.assertEqual(out["send"], "sent")
        self.assertEqual(out["observedModel"], "gemini-flash")
        self.assertEqual(out["observedProvider"], "gemini")
        self.assertEqual(out["modelSource"], "wire")
        self.assertEqual(out["providerSource"], "wire")
        self.assertEqual(out["checkVerdict"], "OK")

    # 23. old server without providerUsed: observedProvider alias + header
    #     still count as wire
    def test_23_observed_alias_and_header_still_wire(self):
        out = self._step({"type": "final", "data": "OK",
                          "modelUsed": "gemini-flash",
                          "observedProvider": "gemini"})
        self.assertEqual(out["observedProvider"], "gemini")
        self.assertEqual(out["providerSource"], "wire")
        self.assertEqual(out["checkVerdict"], "OK")
        out = self._step({"type": "final", "data": "OK",
                          "modelUsed": "gemini-flash"},
                         headers={"x-provider-used": "gemini"})
        self.assertEqual(out["observedProvider"], "gemini")
        self.assertEqual(out["providerSource"], "wire")

    # 24. wire silent -> operator flag fallback, reported as flag
    def test_24_operator_flag_fallback(self):
        out = self._step({"type": "final", "data": "OK"},
                         observed="gemini-flash", provider="gemini")
        self.assertEqual(out["observedModel"], "gemini-flash")
        self.assertEqual(out["observedProvider"], "gemini")
        self.assertEqual(out["modelSource"], "flag")
        self.assertEqual(out["providerSource"], "flag")
        self.assertEqual(out["checkVerdict"], "OK")

    # 25. wire beats an operator flag that disagrees
    def test_25_wire_beats_flag(self):
        out = self._step({"type": "final", "data": "OK",
                          "modelUsed": "gemini-flash",
                          "providerUsed": "gemini"},
                         provider="Ollama")
        self.assertEqual(out["observedProvider"], "gemini")
        self.assertEqual(out["providerSource"], "wire")
        self.assertEqual(out["checkVerdict"], "OK")


if __name__ == "__main__":
    unittest.main(verbosity=2)
