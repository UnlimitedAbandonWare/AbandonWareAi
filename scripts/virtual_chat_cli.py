#!/usr/bin/env python3
"""Unified CLI for AbandonWareAi Virtual User Conversation Testing & Codex Handoff.

Subcommands:
  env-check          Check Codex CLI, Devin CLI, Playwright, live /chat, leases, model policy
  list-scenarios     List configured virtual user personas and multi-turn scenarios
  run                Run scenarios via real Playwright browser (or loopback mock/sync)
  resume             Resume an interrupted run checkpoint (optionally --only-failed)
  repro              Reproduce a saved bundle or Codex defect handoff JSON
  handoff            Generate 15-field redacted Codex defect handoff pack (+ optional Orchestra signal)
  regression-save    Save verified PASS scenarios as golden regression baseline
  regression-check   Compare candidate run against a saved golden baseline
  mock-server        Run the isolated Stage-1 mock /chat server for manual/CLI experiments
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from virtual_chat.codex_handoff_builder import build_defect_handoff  # noqa: E402
from virtual_chat.env_check import check_git_and_leases, check_model_policy, run_env_check  # noqa: E402
from virtual_chat.mock_chat_server import start_mock_server  # noqa: E402
from virtual_chat.persona_engine import generate_turn_prompt, load_personas, load_scenarios  # noqa: E402
from virtual_chat.quality_evaluator import evaluate_scenario_bundle  # noqa: E402
from virtual_chat.recovery_manager import RecoveryCheckpoint, wait_for_target_reconnect  # noqa: E402
from virtual_chat.redaction import atomic_write_json, hash12, redact_obj, safe_var_path  # noqa: E402
from virtual_chat.regression_gate import compare_against_baseline, save_baseline  # noqa: E402
from virtual_chat.reproducer import reproduce_from_file  # noqa: E402
from virtual_chat.session_manager import SessionTracker, verify_cross_session_isolation  # noqa: E402
from virtual_chat.trace_collector import extract_trace_facts, save_scenario_bundle, to_dynamic_rag_row  # noqa: E402

RUNS_ROOT = REPO_ROOT / "var" / "virtual-chat-runs"
BROWSER_DRIVER = SCRIPT_DIR / "virtual_chat_browser_driver.mjs"
DEV_BASE = "http://127.0.0.1:18190"
MOCK_MODEL = "chatgpt-oauth:gpt-6.2-sol"
PUBLIC_HOST = "abandonwareai.kro.kr"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
MANAGED_TARGETS = {18180: "MAIN", 18190: "DEV", 25080: "PREVIEW", 25082: "PREVIEW_CANDIDATE"}


def validated_test_base(raw_url: str, allow_public: bool) -> str:
    target = urlsplit(raw_url)
    if target.username or target.password or target.path not in {"", "/", "/chat", "/chat/"} or target.query or target.fragment:
        raise ValueError("invalid_test_base")
    if target.hostname in LOOPBACK_HOSTS and target.scheme == "http":
        if target.port in {18180, 18181} and not allow_public:
            raise ValueError("main_requires_public_flag")
    elif not (allow_public and target.scheme == "https" and target.hostname == PUBLIC_HOST and target.port in {None, 443}):
        raise ValueError("target_requires_approved_origin")
    return f"{target.scheme}://{target.netloc}"


def observed_test_build(base_url: str, mock: bool) -> dict[str, Any]:
    if mock:
        return {"role": "MOCK", "buildId": "synthetic"}
    target = urlsplit(base_url)
    role = MANAGED_TARGETS.get(target.port) if target.hostname in LOOPBACK_HOSTS else None
    url = f"http://127.0.0.1:{target.port + 1}/actuator/info" if role else None
    field = "awx"
    if target.hostname == PUBLIC_HOST:
        role, url, field = "MAIN", f"{base_url}/api/chat/ui-heartbeat", "runtimeRelease"
    elif role is None and target.hostname in LOOPBACK_HOSTS and target.scheme == "http":
        role, url, field = "LOOPBACK", f"{base_url}/api/chat/ui-heartbeat", "runtimeRelease"
    if role is None:
        return {"role": "LOOPBACK", "buildId": None}
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=4) as response:
            build = json.loads(response.read(96 * 1024)).get(field, {}).get("buildId")
        return {"role": role, "buildId": build if isinstance(build, str) and build != "unknown" else None}
    except (OSError, ValueError, AttributeError):
        return {"role": role, "buildId": None}


class BrowserRpcClient:
    """Thin line-JSON client over scripts/virtual_chat_browser_driver.mjs."""

    def __init__(self, *, url: str, allow_public: bool = False, profile_dir: str | None = None, headful: bool = False, browser_channel: str | None = None, visitor_default: bool = False) -> None:
        node = shutil.which("node")
        if not node:
            raise RuntimeError("node_unavailable")
        cmd = [node, str(BROWSER_DRIVER), "--rpc", "--url", url]
        if allow_public:
            cmd.append("--public")
        if visitor_default:
            cmd.append("--visitor-default")
        if profile_dir:
            cmd.extend(["--user-data-dir", profile_dir])
        if headful:
            cmd.append("--headful")
        if browser_channel:
            cmd.extend(["--browser-channel", browser_channel])
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(REPO_ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        init_res = self.call("init")
        if not init_res.get("ok"):
            self.close()
            raise RuntimeError(f"browser_init_failed:{init_res.get('error')}")

    def call(self, cmd: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps({"cmd": cmd, "params": params or {}}, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = (self.proc.stderr.read() if self.proc.stderr else "")[:240]
            return {"ok": False, "error": f"browser_eof:{err}"}
        return json.loads(line)

    def close(self) -> None:
        try:
            if self.proc.poll() is None and self.proc.stdin:
                self.call("close")
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
            self.proc.wait(timeout=3)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                if stream:
                    stream.close()
            except Exception:
                pass


def _sync_api_turn(base_url: str, session_id: str | None, prompt: str, model: str | None) -> dict[str, Any]:
    """Diagnostic loopback /api/chat/sync fallback (never substitutes for browser PASS)."""
    req_body = json.dumps({
        "message": prompt, "question": prompt, "sessionId": session_id,
        "model": model or "chatgpt-oauth:gpt-6.2-sol",
    }).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/chat/sync",
        data=req_body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            status = resp.status
    except urllib.error.HTTPError as exc:
        if exc.code not in (401, 403, 429):
            raise
        exc.close()
        return {"ok": False, "httpStatus": exc.code, "completed": False,
                "totalMs": int((time.monotonic() - t0) * 1000)}
    elapsed = int((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "promptText": prompt,
        "answerText": raw.get("answer") or raw.get("data") or "",
        "chatSessionId": str(raw.get("sessionId")) if raw.get("sessionId") is not None else session_id,
        "traceTurnId": raw.get("traceTurnId"),
        "httpStatus": status,
        "requestedModel": model,
        "observedModel": raw.get("observedModel"),
        "observedProvider": raw.get("observedProvider"),
        "citations": raw.get("citations") or [],
        "traceFacts": extract_trace_facts(raw.get("executionTrace")),
        "traceVisibleInUi": False,
        "completed": True,
        "cancelled": False,
        "totalMs": elapsed,
    }


def _reserve_public_send(run_dir: Path) -> bool:
    """Claim a slot before sending. Resume and interruptions share this limit."""
    for number in range(1, 4):
        try:
            (run_dir / f"public-send-{number}").touch(exist_ok=False)
            return True
        except FileExistsError:
            continue
    return False


def _pseudonymize_ids(row: dict[str, Any]) -> None:
    for key, value in row.items():
        if isinstance(value, dict):
            _pseudonymize_ids(value)
        elif isinstance(value, list):
            for child in value:
                if isinstance(child, dict):
                    _pseudonymize_ids(child)
        elif key in {"chatSessionId", "sessionId", "sessionAId", "sessionBId", "isolatedChatSessionId",
                     "codexSessionId", "requestId", "traceTurnId"} and value is not None:
            row[key] = hash12(str(value))


def execute_scenario(
    scenario: dict[str, Any],
    persona: dict[str, Any],
    *,
    base_url: str,
    run_id: str,
    run_dir: Path,
    driver_mode: str = "browser",
    generator_mode: str = "deterministic",
    allow_public: bool = False,
    explicit_model: str | None = None,
    profile_dir: str | None = None,
    headful: bool = False,
    browser_channel: str | None = None,
    target_build: dict[str, Any] | None = None,
    visitor_default: bool = False,
    git_head: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Execute one multi-turn adaptive scenario and evaluate its quality & defect signals."""
    selected_model = explicit_model
    if visitor_default and (driver_mode != "browser" or explicit_model or profile_dir):
        raise ValueError("visitor_default_requires_fresh_unconfigured_browser")
    if not visitor_default and not selected_model and driver_mode == "browser":
        pol = check_model_policy(base_url, purpose=scenario.get("modelPurpose", "quality"))
        if pol.get("verdict") == "RESOLVED":
            selected_model = pol.get("selected")

    chat_url = base_url.rstrip("/") + "/chat"
    rpc: BrowserRpcClient | None = None
    stopped = run_dir / "provider-stopped"
    blocked = stopped.exists() or (allow_public and (run_dir / "public-send-3").exists())
    if driver_mode == "browser" and (selected_model or visitor_default) and not blocked:
        rpc = BrowserRpcClient(url=chat_url, allow_public=allow_public, profile_dir=profile_dir, headful=headful,
                               browser_channel=browser_channel, visitor_default=visitor_default)

    turns_obs: list[dict[str, Any]] = []
    codex_session_id: str | None = None
    chat_session_id: str | None = None
    isolated_session_id: str | None = None
    reload_verified: bool | None = None
    deleted_after: bool | None = None
    canary_token = "ISOLATION_CANARY_ALPHA_7731"

    try:
        scenario_turns = scenario.get("turns") or []
        if blocked:
            scenario_turns = []
        if driver_mode == "browser" and not selected_model and not visitor_default:
            turns_obs.append({"turn": 1, "streamError": "MODEL_SELECTION_UNAVAILABLE"})
            scenario_turns = []
        if rpc:
            rpc.call("new-chat")
            configured = rpc.call("configure", {
                "model": selected_model,
                "selectionMode": scenario.get("selectionMode", "preferred"),
                "executionMode": scenario.get("executionMode", "AUTO"),
                "useRag": scenario.get("useRag", True),
            })
            if not configured.get("ok"):
                turns_obs.append({"turn": 1, "expectedModel": selected_model, "streamError": "MODEL_SELECTION_UNAVAILABLE"})
                scenario_turns = []
            if scenario_turns and scenario.get("attachments"):
                rpc.call("upload", {
                    "attachments": scenario["attachments"],
                    "graphConsent": bool(scenario.get("attachmentGraphConsent")),
                })

        for idx, tspec in enumerate(scenario_turns, start=1):
            if tspec.get("newSessionIsolationCheck") and rpc:
                rpc.call("new-chat")
            gen = generate_turn_prompt(
                persona, scenario, tspec, turns_obs,
                generator_mode=generator_mode,
                work_dir=run_dir / "codex-gen" / scenario["id"],
                codex_session_id=codex_session_id,
                public_mode=allow_public,
            )
            codex_session_id = gen.get("codexSessionId") or codex_session_id

            if stopped.exists() or (allow_public and not _reserve_public_send(run_dir)):
                break
            if rpc:
                obs = rpc.call("send-turn", {
                    "turn": int(tspec.get("turn") or idx),
                    "prompt": gen["message"],
                    "requestedModel": selected_model,
                    "searchMode": None if visitor_default else scenario.get("searchMode"),
                    "cancelMidStreamAfterMs": int(tspec.get("cancelMidStreamAfterMs") or 0),
                })
            else:
                obs = _sync_api_turn(base_url, None if tspec.get("newSessionIsolationCheck") else chat_session_id, gen["message"], selected_model)
                obs["turn"] = int(tspec.get("turn") or idx)

            obs["generatorDriver"] = gen.get("driver")
            obs["generatorIntent"] = gen.get("intent")
            if tspec.get("newSessionIsolationCheck"):
                isolated_session_id = obs.get("chatSessionId")
                iso = verify_cross_session_isolation(canary_token, obs.get("answerText", ""))
                if chat_session_id is not None:
                    iso["sessionAId"] = str(chat_session_id)
                if isolated_session_id is not None:
                    iso["sessionBId"] = str(isolated_session_id)
                obs["isolationCheck"] = iso
            elif obs.get("chatSessionId"):
                chat_session_id = obs.get("chatSessionId")

            turns_obs.append(obs)
            if obs.get("httpStatus") in (401, 403, 429) or obs.get("streamError") == "chatgpt_oauth_not_configured":
                stopped.touch()
                break
            if rpc and scenario.get("reloadAfterTurn") == obs.get("turn"):
                reload_info = rpc.call("reload-verify", {"chatSessionId": chat_session_id})
                obs["reloadCheck"] = reload_info
                reload_verified = reload_info.get("citationsPreserved")

        if rpc and not allow_public and not stopped.exists() and scenario.get("deleteProbeSessionAfter") and chat_session_id:
            del_res = rpc.call("delete-session", {"chatSessionId": chat_session_id})
            deleted_after = bool(del_res.get("deleted"))
            if isolated_session_id and str(isolated_session_id) != str(chat_session_id):
                rpc.call("delete-session", {"chatSessionId": isolated_session_id})
    finally:
        if rpc:
            rpc.close()

    bundle = {
        "schema": "awx.virtual-chat-bundle.v1",
        "virtualRunId": run_id,
        "scenarioId": scenario["id"],
        "personaId": scenario.get("personaId"),
        "targetUrl": chat_url,
        "targetBuild": target_build,
        "gitHead": git_head,
        "driver": driver_mode,
        "generatorMode": generator_mode,
        "selectedModel": selected_model,
        "visitorDefault": visitor_default,
        "codexSessionId": codex_session_id,
        "chatSessionId": chat_session_id,
        "isolatedChatSessionId": isolated_session_id,
        "turns": turns_obs,
        "benchmarkRows": [to_dynamic_rag_row(scenario["id"], t) for t in turns_obs],
    }
    eval_result = evaluate_scenario_bundle(bundle, scenario)
    bundle["bugsDetected"] = eval_result.get("bugsDetected") or []
    _pseudonymize_ids(bundle)
    _pseudonymize_ids(eval_result)
    bundle_path = save_scenario_bundle(run_dir, scenario["id"], bundle)
    bundle["bundlePath"] = str(bundle_path)

    tracker = SessionTracker(run_dir, target_url=chat_url, git_head=git_head)
    tracker.record_session(
        virtual_run_id=run_id,
        scenario_id=scenario["id"],
        persona_id=scenario.get("personaId", ""),
        chat_session_id=bundle["chatSessionId"],
        codex_session_id=bundle["codexSessionId"],
        request_ids=[str(t.get("requestId")) for t in turns_obs if t.get("requestId")],
        isolated_session_id=bundle["isolatedChatSessionId"],
        reload_verified=reload_verified,
        deleted_after_test=deleted_after,
    )
    return bundle, eval_result


def _run_suite(args: argparse.Namespace, *, resume: bool = False) -> int:
    personas = load_personas()
    scenarios, _ = load_scenarios()
    selected_ids = {s.strip() for s in args.scenarios.split(",")} if args.scenarios else None
    targets = [s for s in scenarios if selected_ids is None or s["id"] in selected_ids]
    if not targets:
        print(json.dumps({"ok": False, "error": "no_matching_scenarios"}))
        return 2

    run_id = args.run_id or ("vchat-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    run_dir = safe_var_path(RUNS_ROOT / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    git_head = check_git_and_leases().get("gitHead", "")

    mock_srv = None
    base_url = args.base
    if args.mock:
        faults = {f.strip() for f in (args.mock_faults or "").split(",") if f.strip()}
        mock_srv, _, base_url = start_mock_server(faults=faults)

    start_build = observed_test_build(base_url, args.mock)
    if start_build["role"] != "LOOPBACK" and not start_build["buildId"]:
        print(json.dumps({"ok": False, "status": "TARGET_BUILD_UNAVAILABLE", "baseUrl": base_url, "target": start_build}))
        return 3
    ckpt = RecoveryCheckpoint(run_dir, run_id, base_url.rstrip("/") + "/chat", git_head)
    allow_public = bool(getattr(args, "public", False))
    pending = [s for s in targets if ckpt.should_run(s["id"], resume=resume, only_failed=bool(getattr(args, "only_failed", False)))]
    results: list[dict[str, Any]] = []
    handoffs: list[dict[str, Any]] = []

    try:
        if not args.mock:
            conn = wait_for_target_reconnect(base_url.rstrip("/") + "/chat", retries=2, delay_sec=0.5)
            if not conn.get("reconnected"):
                print(json.dumps({"ok": False, "status": "TARGET_UNREACHABLE", "detail": conn}))
                return 3

        for scen in pending:
            sid = scen["id"]
            persona = personas.get(scen.get("personaId", ""), {})
            bundle, ev = execute_scenario(
                scen, persona,
                base_url=base_url,
                run_id=run_id,
                run_dir=run_dir,
                driver_mode=args.driver,
                generator_mode=args.generator,
                allow_public=allow_public,
                explicit_model=args.model or (MOCK_MODEL if args.mock and not args.visitor_default else None),
                visitor_default=args.visitor_default,
                profile_dir=args.profile_dir,
                headful=bool(args.headful),
                browser_channel=args.browser_channel,
                target_build=start_build,
                git_head=git_head,
            )
            results.append(ev)
            last_turn = len(bundle.get("turns") or [])
            term_class = (ev.get("turnEvaluations") or [{}])[-1].get("terminationClass", "UNCLASSIFIED_FAILURE")
            ckpt.record_scenario(
                sid,
                status=ev["status"],
                last_turn=last_turn,
                termination_class=term_class,
                artifact_path=bundle["bundlePath"],
                chat_session_id=bundle.get("chatSessionId"),
                codex_session_id=bundle.get("codexSessionId"),
            )
            if ev["status"] in {"FAIL", "ERROR"} and args.auto_handoff:
                ho = build_defect_handoff(bundle, ev, out_dir=run_dir / "handoffs")
                handoffs.append({"defectId": ho["defectId"], "jsonPath": ho["jsonPath"], "mdPath": ho["mdPath"]})
            if (ev["status"] == "STOPPED_LIMIT" or (run_dir / "provider-stopped").exists()
                    or (allow_public and (run_dir / "public-send-3").exists())):
                break
        ckpt.mark_finished()
    finally:
        if mock_srv:
            mock_srv.shutdown()
            mock_srv.server_close()

    end_build = {} if (run_dir / "provider-stopped").exists() else observed_test_build(base_url, args.mock)
    build_stable = bool(start_build["buildId"] and start_build == end_build)
    missing = [s["id"] for s in pending[len(results):]]
    summary = {
        "schema": "awx.virtual-chat-run-summary.v1",
        "ok": build_stable and bool(results) and not missing and all(r["status"] == "PASS" for r in results),
        "notRun": missing,
        "visitorDefault": args.visitor_default,
        "publicReservations": sum((run_dir / f"public-send-{n}").exists() for n in range(1, 4)),
        "runId": run_id,
        "runDir": str(run_dir),
        "baseUrl": base_url,
        "targetBuildBefore": start_build,
        "targetBuildAfter": end_build,
        "targetBuildStable": build_stable,
        "driver": args.driver,
        "generator": args.generator,
        "mock": bool(args.mock),
        "totalEvaluated": len(results),
        "passed": sum(1 for r in results if r["status"] == "PASS"),
        "failed": sum(1 for r in results if r["status"] in {"FAIL", "ERROR"}),
        "stoppedLimit": sum(1 for r in results if r["status"] == "STOPPED_LIMIT"),
        "results": results,
        "handoffs": handoffs,
    }
    atomic_write_json(run_dir / "summary.json", redact_obj(summary))
    print(json.dumps(redact_obj(summary), ensure_ascii=False))
    return 0 if summary["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    ec = sub.add_parser("env-check")
    ec.add_argument("--base", default=DEV_BASE)
    ec.add_argument("--public-url", default="https://abandonwareai.kro.kr/chat")
    ec.add_argument("--catalog")
    ec.add_argument("--skip-network", action="store_true")

    sub.add_parser("list-scenarios")

    for name in ("run", "resume"):
        sp = sub.add_parser(name)
        sp.add_argument("--run-id", required=(name == "resume"))
        sp.add_argument("--base", default=DEV_BASE)
        sp.add_argument("--public", action="store_true")
        sp.add_argument("--visitor-default", action="store_true", help="Fresh browser, no model, strategy or RAG override")
        sp.add_argument("--scenarios", help="Comma-separated scenario IDs")
        sp.add_argument("--driver", choices=("browser", "sync"), default="browser")
        sp.add_argument("--generator", choices=("deterministic", "codex-cli"), default="deterministic")
        sp.add_argument("--model")
        sp.add_argument("--profile-dir")
        sp.add_argument("--browser-channel", choices=("chrome", "msedge"), default="chrome")
        sp.add_argument("--headful", action="store_true")
        sp.add_argument("--mock", action="store_true")
        sp.add_argument("--mock-faults", help="Comma-separated BUG-01..BUG-13 or HTTP-429")
        sp.add_argument("--auto-handoff", action="store_true")
        if name == "resume":
            sp.add_argument("--only-failed", action="store_true")

    rp = sub.add_parser("repro")
    rp.add_argument("--bundle", required=True)
    rp.add_argument("--base", default=DEV_BASE)
    rp.add_argument("--driver", choices=("browser", "sync"), default="browser")
    rp.add_argument("--browser-channel", choices=("chrome", "msedge"), default="chrome")
    rp.add_argument("--mock", action="store_true")
    rp.add_argument("--mock-faults", default="")
    rp.add_argument("--out")

    hf = sub.add_parser("handoff")
    hf.add_argument("--bundle", required=True)
    hf.add_argument("--out-dir")
    hf.add_argument("--register-signal", action="store_true")

    rs = sub.add_parser("regression-save")
    rs.add_argument("--summary", required=True)
    rs.add_argument("--name", required=True)

    rc = sub.add_parser("regression-check")
    rc.add_argument("--summary", required=True)
    rc.add_argument("--baseline", required=True)

    ms = sub.add_parser("mock-server")
    ms.add_argument("--port", type=int, default=0)
    ms.add_argument("--faults", default="")
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if getattr(args, "visitor_default", False) and (args.driver != "browser" or args.model or args.profile_dir):
        print(json.dumps({"ok": False, "status": "VISITOR_DEFAULT_CONFLICT"}))
        return 2
    if args.command in {"run", "resume", "repro"} and not args.mock:
        try:
            args.base = validated_test_base(args.base, getattr(args, "public", False))
        except ValueError as error:
            print(json.dumps({"ok": False, "status": "TARGET_DISALLOWED", "reason": str(error)}))
            return 2

    if args.command == "env-check":
        res = run_env_check(base_url=args.base, public_url=args.public_url, catalog_file=args.catalog, skip_network=args.skip_network)
        print(json.dumps(redact_obj(res), ensure_ascii=False))
        return 0 if res["status"] == "READY" else 1

    if args.command == "list-scenarios":
        personas = load_personas()
        scenarios, bugs = load_scenarios()
        print(json.dumps({
            "personas": list(personas.keys()),
            "scenarios": [{"id": s["id"], "personaId": s["personaId"], "bugTargets": s.get("bugTargets", [])} for s in scenarios],
            "bugCatalog": list(bugs.keys()),
        }, ensure_ascii=False))
        return 0

    if args.command == "run":
        return _run_suite(args, resume=False)

    if args.command == "resume":
        return _run_suite(args, resume=True)

    if args.command == "repro":
        personas = load_personas()
        mock_srv = None
        base_url = args.base
        if args.mock:
            faults = {f.strip() for f in (args.mock_faults or "").split(",") if f.strip()}
            mock_srv, _, base_url = start_mock_server(faults=faults)
        start_build = observed_test_build(base_url, args.mock)
        if start_build["role"] != "LOOPBACK" and not start_build["buildId"]:
            print(json.dumps({"ok": False, "status": "TARGET_BUILD_UNAVAILABLE", "baseUrl": base_url, "target": start_build}))
            return 3
        run_id = "repro-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        run_dir = safe_var_path(RUNS_ROOT / run_id)
        try:
            def _exec(scen: dict[str, Any], model: str | None) -> dict[str, Any]:
                b, _ = execute_scenario(
                    scen, personas.get(scen.get("personaId", ""), {}),
                    base_url=base_url, run_id=run_id, run_dir=run_dir,
                    driver_mode=args.driver, explicit_model=model or (MOCK_MODEL if args.mock else None),
                    browser_channel=args.browser_channel,
                    target_build=start_build,
                )
                return b
            path = Path(args.out) if args.out else run_dir / "repro.json"
            rep = reproduce_from_file(Path(args.bundle), _exec)
            end_build = observed_test_build(base_url, args.mock)
            stable = bool(start_build["buildId"] and start_build == end_build)
            rep.update(baseUrl=base_url, targetBuildBefore=start_build, targetBuildAfter=end_build, targetBuildStable=stable)
            atomic_write_json(path, redact_obj(rep))
            print(json.dumps(redact_obj(rep), ensure_ascii=False))
            return 0 if stable and rep["verdict"] in {"FIXED", "REPRODUCED"} else 1
        finally:
            if mock_srv:
                mock_srv.shutdown()
                mock_srv.server_close()

    if args.command == "handoff":
        bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8-sig"))
        scenarios, _ = load_scenarios()
        scen = next(s for s in scenarios if s["id"] == bundle["scenarioId"])
        ev = evaluate_scenario_bundle(bundle, scen)
        ho = build_defect_handoff(
            bundle, ev,
            out_dir=Path(args.out_dir) if args.out_dir else RUNS_ROOT / "handoffs",
            register_signal=bool(args.register_signal),
        )
        print(json.dumps({"defectId": ho["defectId"], "jsonPath": ho["jsonPath"], "mdPath": ho["mdPath"], "signalReceipt": ho["signalReceipt"]}, ensure_ascii=False))
        return 0

    if args.command == "regression-save":
        doc = json.loads(Path(args.summary).read_text(encoding="utf-8-sig"))
        git_head = check_git_and_leases().get("gitHead", "")
        try:
            out = save_baseline(doc.get("results") or [], baseline_name=args.name, git_head=git_head)
        except ValueError as error:
            print(json.dumps({"ok": False, "reason": str(error)}))
            return 1
        print(json.dumps({"ok": True, "baselinePath": str(out)}, ensure_ascii=False))
        return 0

    if args.command == "regression-check":
        doc = json.loads(Path(args.summary).read_text(encoding="utf-8-sig"))
        rep = compare_against_baseline(doc.get("results") or [], Path(args.baseline))
        print(json.dumps(rep, ensure_ascii=False))
        return 0 if rep["verdict"] == "REGRESSION_PASS" else 1

    if args.command == "mock-server":
        faults = {f.strip() for f in (args.faults or "").split(",") if f.strip()}
        srv, _, url = start_mock_server(port=args.port, faults=faults)
        print(json.dumps({"ok": True, "url": url, "faults": sorted(faults)}, ensure_ascii=False), flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            srv.shutdown()
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
