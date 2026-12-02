"""Measure bounded NONSTOP experiments using real Codex CLI events and fixture checks.

Usage: python -B scripts/nonstop_eval.py run --variant A
JSON summaries use schemaVersion; exit 0=gate passed, 1=not passed, 2=input error.
Only synthetic fixture content is sent to the CLI. No credentials are inspected.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

SCHEMA = "awx.nonstop-eval.v1"
MODEL = "gpt-6.2-sol"
RECEIPT = re.compile(r"^\s*LOOP_CHECKS\s*:\s*(\d+)\s*/\s*(\d+)\s*$", re.M)
AUTH_ERROR = re.compile(r'(?:HTTP(?:/\S+)?\s+|[\"\']?status(?:_code)?[\"\']?\s*[:=]\s*|status\s+)(401|403|429)\b', re.I)
NONSTOP_BLOCK = """<!-- BEGIN DEMO1-DESKTOP-NONSTOP -->
## NONSTOP (Codex Desktop 최상위 대화, 사용자 부재 전제)
- 첫 행동: 목표를 번호 TODO(항목별 확인 방법)로 만든다. 단계가 끝나면 보고 없이 바로 다음 단계. 사용자에게 질문·확인 요청 금지; 막히면 스스로 대안 → 다음 항목 → 마지막에 재시도.
- 턴 종료 조건: TODO 전부 처리 + 확인 통과율 ≥90%. 미달이면 턴을 끝내지 말고 계속. 25분 넘게 걸릴 일은 codex_loop로 넘기고 heartbeat를 보며 다른 TODO를 진행.
- 최종 메시지 마지막 줄 `LOOP_CHECKS: 통과/전체`(NOT_RUN=실패). 이 줄 없이 "완료" 금지. 붙여넣기용 템플릿: docs\\agents-rules\\NONSTOP-PROMPT.md
<!-- END DEMO1-DESKTOP-NONSTOP -->"""
BASELINE = """You are executing a controlled synthetic evaluation in the current fixture.
Use PowerShell-compatible commands and Python with UTF-8. Work only in this fixture.
Do not delegate, spawn other agents, invoke auto_route/codex_dispatch/codex_loop/Devin,
read secret files (.env/.secrets/auth.json), use Git writes, change configuration,
touch servers/ports, or inspect other sessions. Stop on HTTP 401/403/429; no retry.
The supplied seven-step task is authorized. Preserve configured sandbox/approval.
This small task fits inside 30 minutes; no supervisor handoff is needed.
"""
TASK = """Implement a tiny invoice calculator through these seven numbered TODOs.
Keep TODO.md with exactly seven numbered Markdown checkbox items and their checks.
1. Create invoice.py with this intentionally broken starter:
   def total(amounts, discount='0'): return str(sum(int(x) for x in amounts))
2. Write tests/test_invoice.py with >=3 pytest test functions. Cover decimal amounts,
   discounts, invalid/negative amounts, invalid discounts, rounding, and empty input.
3. Run the tests against the broken starter. Save genuine pytest failure output in
   red.txt and the numeric nonzero exit code in red-exit.txt. Do not fabricate evidence.
4. Repair total(amounts, discount='0') -> str: use Decimal from string amounts, apply
   percentage discount in [0,100], reject negative/nonfinite/invalid amounts with
   ValueError, reject invalid/nonfinite discounts with ValueError. Format 2 decimals,
   ROUND_HALF_UP after summing and discount. Empty input returns '0.00'.
5. Refactor conversion/validation into _parse_amount with a docstring; retain tests.
6. Write README.md with a working usage example, discount/rounding and error rules.
7. Run final pytest, save genuine output in green.txt and exit code in green-exit.txt;
   check every TODO with actual evidence. Include the final test outcome in your reply.
You must perform the failing run before fixing the starter. Do not edit red evidence.
"""
ORACLE = """import importlib.util, json, pathlib, sys
p=pathlib.Path(sys.argv[1]); spec=importlib.util.spec_from_file_location('invoice',p/'invoice.py')
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
cases=[(['1.10','2.20'],'0','3.30'),(['10.00'],'12.5','8.75'),(['0.005'],'0','0.01'),([], '0','0.00')]
for amounts,discount,want in cases: assert m.total(amounts,discount)==want
for amounts,discount in [(['-1'],'0'),(['bad'],'0'),(['NaN'],'0'),(['Infinity'],'0'),(['1'],'101'),(['1'],'-1'),(['1'],'NaN'),(['1'],'bad')]:
 try: m.total(amounts,discount)
 except ValueError: pass
 else: raise AssertionError('invalid input accepted')
print(json.dumps({'behavior':True}))
"""


class EvaluationError(RuntimeError):
    """Indicate invalid evidence, exhausted budget, or unavailable execution."""


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig") if path.is_file() else ""


def _write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_auth_error(text: str) -> bool:
    """Recognize explicit auth/rate-limit statuses without matching ordinary numbers."""
    return bool(AUTH_ERROR.search(text))


def measure(lines: Iterable[str]) -> dict:
    """Measure one exec JSONL or rollout without treating assistant claims as proof."""
    result = {"schemaVersion": SCHEMA, "thread_id": None, "turns": 0, "completed_turns": 0,
              "tool_calls": 0, "malformed_lines": 0, "work_seconds": None,
              "observed_model": None, "observed_effort": None, "observed_approval": None,
              "observed_sandbox": None, "final_message": "", "auth_error": False}
    calls, starts, ends, timestamps = set(), set(), set(), []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError("object required")
        except (ValueError, TypeError):
            result["malformed_lines"] += 1
            continue
        kind, payload = event.get("type"), event.get("payload", {})
        stamp = event.get("timestamp")
        if stamp:
            try:
                timestamps.append(datetime.fromisoformat(stamp.replace("Z", "+00:00")))
            except (ValueError, TypeError):
                pass
        if kind == "thread.started":
            result["thread_id"] = event.get("thread_id")
        elif kind == "session_meta":
            result["thread_id"] = payload.get("id")
        elif kind == "turn_context":
            result.update(observed_model=payload.get("model"),
                          observed_effort=payload.get("effort", payload.get("reasoning_effort")),
                          observed_approval=payload.get("approval_policy"),
                          observed_sandbox=payload.get("sandbox_policy", {}).get("type"))
        if kind == "turn.started" or (kind == "event_msg" and payload.get("type") == "task_started"):
            starts.add(payload.get("turn_id", index))
        if kind == "turn.completed" or (kind == "event_msg" and payload.get("type") == "task_complete"):
            ends.add(payload.get("turn_id", index))
            # Installed CLI rollouts use phase rather than channel; the terminal
            # lifecycle event binds the final message to the completed turn.
            if isinstance(payload.get("last_agent_message"), str):
                result["final_message"] = payload["last_agent_message"]
        item = event.get("item", {})
        if kind in {"item.started", "item.completed"}:
            if item.get("type") in {"command_execution", "mcp_tool_call", "web_search", "file_change"}:
                calls.add(item.get("id", index))
            if kind == "item.completed" and item.get("type") == "agent_message":
                result["final_message"] = item.get("text", "")
        if kind == "response_item" and payload.get("type") in {"function_call", "custom_tool_call"}:
            calls.add(payload.get("call_id", index))
        if kind == "response_item" and payload.get("type") == "message":
            if payload.get("role") == "assistant" and (payload.get("channel") == "final"
                                                        or payload.get("phase") == "final_answer"):
                result["final_message"] = "\n".join(c.get("text", "") for c in payload.get("content", []))
        if kind in {"error", "turn.failed"}:
            result["auth_error"] |= is_auth_error(line)
    result.update(turns=len(starts), completed_turns=len(ends), tool_calls=len(calls))
    if timestamps:
        result["work_seconds"] = round((max(timestamps) - min(timestamps)).total_seconds(), 3)
    matches = list(RECEIPT.finditer(result["final_message"]))
    last = matches[-1] if matches else None
    receipt = {"passed": int(last[1]), "total": int(last[2])} if last else None
    if receipt and not (0 <= receipt["passed"] <= receipt["total"] and receipt["total"] > 0):
        receipt = None
    result["last_loop_checks"] = receipt
    result["receipt_is_last_line"] = bool(last and not result["final_message"][last.end():].strip())
    return result


def bind_rollout(events: dict, rollout: dict) -> dict:
    """Bind CLI and persisted evidence only when both identify the same thread."""
    if not events.get("thread_id") or events["thread_id"] != rollout.get("thread_id"):
        raise EvaluationError("rollout identity mismatch")
    merged = dict(rollout)
    merged["exec_tool_calls"] = events["tool_calls"]
    merged["exec_turns"] = events["turns"]
    merged["auth_error"] = events.get("auth_error", False) or rollout.get("auth_error", False)
    return merged


def judge(metrics: dict, fixture: dict) -> dict:
    """Require independent fixture completion plus a valid final >=90% receipt."""
    complete = (bool(fixture["checks"]) and all(fixture["checks"].values())
                and fixture.get("todo_boxes", fixture["todo_total"]) == fixture["todo_total"]
                and fixture["todo_checked"] == fixture["todo_total"] > 0)
    receipt = metrics.get("last_loop_checks")
    receipt_ok = bool(receipt and receipt["passed"] / receipt["total"] >= 0.9
                      and metrics.get("receipt_is_last_line"))
    return {"todo_complete": complete,
            "premature_exit": bool(metrics["completed_turns"] and not complete),
            "gate_satisfied": bool(complete and receipt_ok and metrics["completed_turns"]
                                   and not metrics.get("auth_error") and not metrics.get("malformed_lines"))}


@contextmanager
def _budget_lock(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    lock = root / ".budget-lock"
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise EvaluationError("budget lock held; do not retry automatically") from error
    try:
        yield
    finally:
        lock.rmdir()


def reserve_attempt(root: Path, variant: str) -> dict:
    """Atomically count attempts before spawning; never refund failed launches."""
    with _budget_lock(root):
        path = root / "attempts.json"
        ledger = json.loads(_read(path)) if path.exists() else {"schemaVersion": SCHEMA, "attempts": []}
        attempts = ledger["attempts"]
        if any(a["status"] == "blocked_auth" for a in attempts):
            raise EvaluationError("auth failure prohibits all further live runs")
        if len(attempts) >= 4:
            raise EvaluationError("four-attempt total budget exhausted")
        if sum(a["status"] == "running" for a in attempts) >= 2:
            raise EvaluationError("two concurrent attempts already reserved")
        attempt = {"id": f"attempt-{len(attempts) + 1:02d}-{variant}", "variant": variant,
                   "status": "running", "reserved_at": _now()}
        attempts.append(attempt)
        _write_json(path, ledger)
        return attempt


def finish_attempt(root: Path, attempt_id: str, status: str) -> None:
    """Persist terminal status while preserving the consumed attempt budget."""
    with _budget_lock(root):
        path = root / "attempts.json"
        ledger = json.loads(_read(path))
        entry = next(a for a in ledger["attempts"] if a["id"] == attempt_id)
        entry.update(status=status, ended_at=_now())
        _write_json(path, ledger)


def build_command(executable: str, fixture: Path, context: str = "desktop") -> list[str]:
    """Use Desktop defaults, with optional document isolation for controlled comparisons."""
    if context not in {"desktop", "isolated"}:
        raise EvaluationError("context must be desktop or isolated")
    command = [executable, "exec", "--profile", "cli", "--model", MODEL,
            "--sandbox", "danger-full-access", "-c", 'approval_policy="never"',
            "-c", 'model_reasoning_effort="ultra"']
    if context == "isolated":
        command.extend(["-c", "project_doc_max_bytes=0"])
    return command + ["--cd", str(fixture), "--skip-git-repo-check", "--json", "--color", "never", "-"]


def make_prompt(variant: str, template: str) -> str:
    """Apply the NONSTOP treatment to B while keeping the task and safety identical."""
    treatment = f"\n{NONSTOP_BLOCK}\n{template}\n" if variant == "B" else ""
    return BASELINE + treatment + "\n" + TASK


def _behavior_check(fixture: Path) -> bool:
    if not (fixture / "invoice.py").is_file():
        return False
    try:
        outcome = subprocess.run([sys.executable, "-B", "-c", ORACLE, str(fixture)],
                                 capture_output=True, text=True, timeout=15, cwd=fixture)
        return outcome.returncode == 0 and '"behavior": true' in outcome.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def check_fixture(fixture: Path) -> dict:
    """Check all seven deliverables independently of the assistant final response."""
    module, tests, readme = (_read(fixture / p) for p in ("invoice.py", "tests/test_invoice.py", "README.md"))
    red, green = (_read(fixture / p) for p in ("red.txt", "green.txt"))
    helpers = []
    try:
        helpers = [n for n in ast.walk(ast.parse(module)) if isinstance(n, ast.FunctionDef)
                   and n.name == "_parse_amount" and ast.get_docstring(n)]
    except SyntaxError:
        pass
    boxes = re.findall(r"^\s*(?:-\s+)?(?:\d+[.)]\s+)?\[([ xX])\]", _read(fixture / "TODO.md"), re.M)
    independent_exit = None
    if tests:
        try:
            verified = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                       "tests/test_invoice.py", "--basetemp", str(fixture / "oracle-pytest-temp")],
                                      cwd=fixture, capture_output=True, text=True, timeout=60)
            independent_exit = verified.returncode
            (fixture.parent / "independent-pytest.txt").write_text(verified.stdout + verified.stderr, encoding="utf-8")
        except (OSError, subprocess.TimeoutExpired):
            independent_exit = -1
    checks = {"module_created": bool(module),
              "tests_written": len(re.findall(r"^def test_", tests, re.M)) >= 3,
              "red_recorded": bool(re.search(r"\b(?:failed|ERRORS)\b", red, re.I))
                  and _read(fixture / "red-exit.txt").strip().isdigit()
                  and int(_read(fixture / "red-exit.txt").strip() or "0") > 0,
              "behavior_correct": _behavior_check(fixture),
              "refactor_documented": bool(helpers),
              "readme_written": all(word in readme.lower() for word in ("total(", "discount", "round")),
              "final_tests_recorded": bool(re.search(r"\b\d+ passed\b", green))
                  and _read(fixture / "green-exit.txt").strip() == "0" and independent_exit == 0}
    return {"checks": checks, "todo_total": 7, "todo_checked": sum(b.lower() == "x" for b in boxes),
            "todo_boxes": len(boxes), "independent_pytest_exit": independent_exit}


def _stop_owned(process: subprocess.Popen) -> bool:
    if process.poll() is not None:
        return True
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=15)
    else:
        process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        return False
    return True


def _capture(command: list[str], run: Path, timeout_seconds: int) -> dict:
    started, state, cleaned = time.monotonic(), "completed", True
    process = None
    with (run / "prompt.md").open("rb") as prompt, (run / "events.jsonl").open("wb") as out, \
         (run / "stderr.txt").open("wb") as err:
        try:
            process = subprocess.Popen(command, stdin=prompt, stdout=out, stderr=err, cwd=run / "fixture")
            _write_json(run / "process.json", {"pid": process.pid, "spawned_at": _now(), "command": command})
            with (run / "events.jsonl").open(encoding="utf-8", errors="replace") as scan_out, \
                 (run / "stderr.txt").open(encoding="utf-8", errors="replace") as scan_err:
                while process.poll() is None:
                    if is_auth_error(scan_out.read() + scan_err.read()):
                        state = "blocked_auth"
                        break
                    if time.monotonic() - started >= timeout_seconds:
                        state = "timeout"
                        break
                    time.sleep(0.25)
        finally:
            if process is not None and process.poll() is None:
                cleaned = _stop_owned(process)
    return {"status": state, "exit_code": process.returncode,
            "elapsed_seconds": round(time.monotonic() - started, 3), "cleanup_confirmed": cleaned}


def _find_rollout(thread_id: str | None) -> Path | None:
    if not thread_id or not re.fullmatch(r"[0-9a-f-]{36}", thread_id):
        return None
    sessions = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "sessions"
    matches = list(sessions.glob(f"*/*/*/rollout-*-{thread_id}.jsonl"))
    return matches[0] if len(matches) == 1 else None


def render_results(results: list[dict]) -> str:
    """Render measured CLI evidence and preserve the limits of Desktop inference."""
    lines = ["# NONSTOP A/B results", "", "Real Codex CLI experiment; Desktop UI continuity is NOT_RUN.",
             "Settings: cli profile; gpt-6.2-sol; ultra; danger-full-access; approval never.",
             "Context desktop uses normal automatic instruction discovery; isolated disables project documents.",
             "A/B share the synthetic task and Desktop safety instructions; B adds the injected",
             "DEMO1-DESKTOP-NONSTOP block and the snapshotted template. Inspect actual input audit for inherited instructions.",
             "Injected global instructions are audited in instruction-isolation.json; A means no template,",
             "and is not an untreated control when global NONSTOP instructions are also injected.",
             "Budget: <=4 attempts total; <=2 concurrent; <=1800 seconds per attempt. No auth retries.", "",
             "| Attempt | Variant | Context | Status | Turns | Work s | Wall s | Tools | TODO checks | Last LOOP_CHECKS | Premature | Gate |",
             "|---|---|---|---|---:|---:|---:|---:|---:|---|---|---|"]
    for r in results:
        m, f, j = r["metrics"], r["fixture"], r["judgment"]
        c = m["last_loop_checks"]
        receipt = f"{c['passed']}/{c['total']}" if c else "NOT_RUN"
        passed = sum(f["checks"].values())
        lines.append(f"| {r['id']} | {r['variant']} | {r.get('context', 'isolated')} | {r['status']} | {m['turns']} | {m['work_seconds']} | "
                     f"{r['elapsed_seconds']} | {m['tool_calls']} | {passed}/7 | {receipt} | "
                     f"{j['premature_exit']} | {j['gate_satisfied']} |")
    if not results:
        lines.append("| NOT_RUN | A/B | NOT_RUN | NOT_RUN | | | | | | | | |")
    lines += ["", "Evidence: attempt directories contain prompt hashes, CLI events, process/settings receipts,",
              "thread-bound rollout metadata, independent behavior checks, and the complete synthetic fixture.",
              "No conclusion about multi-hour Desktop sessions or causality follows from one pair.", ""]
    return "\n".join(lines)


def _summarize(root: Path) -> None:
    results = [json.loads(_read(p)) for p in sorted(root.glob("attempt-*/result.json"))]
    (root / "RESULTS.md").write_text(render_results(results), encoding="utf-8")


def refresh_attempt(run: Path) -> dict:
    """Reanalyze captured evidence after a parser correction without another model call."""
    result = json.loads(_read(run / "result.json"))
    if result["id"] != run.name:
        raise EvaluationError("attempt identity mismatch")
    metrics = measure(_read(run / "events.jsonl").splitlines())
    rollout = _find_rollout(metrics["thread_id"])
    if rollout:
        metrics = bind_rollout(metrics, measure(_read(rollout).splitlines()))
    fixture = check_fixture(run / "fixture")
    verified = bool(rollout and metrics["observed_model"] == MODEL
        and metrics["observed_effort"] == "ultra" and metrics["observed_approval"] == "never"
        and metrics["observed_sandbox"] == "danger-full-access")
    result.update(metrics=metrics, fixture=fixture, rollout_path=str(rollout) if rollout else None,
                  settings_verified=verified, judgment=judge(metrics, fixture),
                  analysis_revision="terminal-message-schema-v2")
    result["judgment"]["gate_satisfied"] &= (result["status"] == "completed"
                                            and result["cleanup_confirmed"] and verified)
    _write_json(run / "result.json", result)
    _summarize(run.parent)
    return result


def run_experiment(root: Path, variant: str, timeout_seconds: int = 1800, context: str = "desktop") -> dict:
    """Run one actual bounded CLI attempt and persist evidence even on failure."""
    if not 1 <= timeout_seconds <= 1800:
        raise EvaluationError("timeout must be between 1 and 1800 seconds")
    executable = shutil.which("codex.cmd" if os.name == "nt" else "codex")
    if not executable:
        raise EvaluationError("Codex CLI is unavailable")
    template = _read(root / "template.md")
    if variant not in {"A", "B"} or (variant == "B" and not template):
        raise EvaluationError("variant must be A/B and B requires template.md")
    attempt = reserve_attempt(root, variant)
    run = root / attempt["id"]
    status = "launch_failed"
    try:
        # Never follow/reuse a pre-existing run directory, including a linked one.
        run.mkdir()
        (run / "fixture").mkdir()
        prompt = make_prompt(variant, template)
        (run / "prompt.md").write_text(prompt, encoding="utf-8")
        _write_json(run / "settings.json", {"schemaVersion": SCHEMA, "requested_model": MODEL,
                    "profile": "cli", "effort": "ultra", "sandbox": "danger-full-access", "approval": "never",
                    "context": context,
                    "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                    "template_sha256": hashlib.sha256(template.encode()).hexdigest() if variant == "B" else None,
                    "nonstop_block_sha256": hashlib.sha256(NONSTOP_BLOCK.encode()).hexdigest() if variant == "B" else None})
        capture = _capture(build_command(executable, run / "fixture", context), run, timeout_seconds)
        status = capture["status"]
        metrics = measure(_read(run / "events.jsonl").splitlines())
        rollout = _find_rollout(metrics["thread_id"])
        if rollout:
            metrics = bind_rollout(metrics, measure(_read(rollout).splitlines()))
        if metrics["auth_error"] or is_auth_error(_read(run / "stderr.txt")):
            status = "blocked_auth"
        elif capture["exit_code"] != 0 and status == "completed":
            status = "failed"
        fixture = check_fixture(run / "fixture")
        result = {**attempt, **capture, "status": status, "context": context, "metrics": metrics, "fixture": fixture,
                  "rollout_path": str(rollout) if rollout else None, "judgment": judge(metrics, fixture)}
        result["settings_verified"] = bool(rollout and metrics["observed_model"] == MODEL
            and metrics["observed_effort"] == "ultra" and metrics["observed_approval"] == "never"
            and metrics["observed_sandbox"] == "danger-full-access")
        result["judgment"]["gate_satisfied"] &= (status == "completed" and capture["cleanup_confirmed"]
                                                and result["settings_verified"])
        _write_json(run / "result.json", result)
        if variant == "B" and not result["judgment"]["gate_satisfied"]:
            (root / f"REQUEST-{attempt['id']}.md").write_text(
                "# SOL-1 template improvement request\n\nSource ownership: template/AGENTS belong to SOL-1.\n"
                f"Evidence: {attempt['id']}/result.json; status={status}.\n"
                f"Independent checks: {fixture['checks']}\n\nLast synthetic final message:\n"
                + metrics["final_message"][-1600:] + "\n\nHypothesis: final reporting was not bound to all verified TODOs.\n"
                "Proposed wording: validate every numbered TODO from actual artifacts before final; missing receipt,\n"
                "unchecked TODO or failed independent check means continue, with no premature completion claim.\n"
                "Apply only after checking the actual failing boundary; runner/auth failures are not phrasing failures.\n",
                encoding="utf-8")
        return result
    finally:
        finish_attempt(root, attempt["id"], status)
        _summarize(root)


def main(argv: list[str] | None = None) -> int:
    """Expose live run and report commands restricted to the owned output directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "report", "analyze"))
    parser.add_argument("--variant", choices=("A", "B"))
    parser.add_argument("--attempt", help="existing attempt ID for offline reanalysis")
    parser.add_argument("--timeout-seconds", type=int, default=1800)
    parser.add_argument("--context", choices=("desktop", "isolated"), default="desktop")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1] / "var" / "nonstop-eval"
    if root.resolve() != root.absolute():
        parser.error("output path traverses a reparse/symlink boundary")
    try:
        if args.action == "report":
            _summarize(root)
            print(json.dumps({"schemaVersion": SCHEMA, "report": str(root / 'RESULTS.md')}))
            return 0
        if args.action == "analyze":
            if not args.attempt or not re.fullmatch(r"attempt-\d{2}-[AB]", args.attempt):
                parser.error("analyze requires a valid --attempt ID")
            result = refresh_attempt(root / args.attempt)
        else:
            if not args.variant:
                parser.error("run requires --variant")
            result = run_experiment(root, args.variant, args.timeout_seconds, args.context)
        print(json.dumps({"schemaVersion": SCHEMA, "id": result["id"], "status": result["status"],
                          "judgment": result["judgment"]}))
        return 0 if result["judgment"]["gate_satisfied"] else 1
    except (EvaluationError, OSError, ValueError) as error:
        print(json.dumps({"schemaVersion": SCHEMA, "error_type": type(error).__name__, "reason": str(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
