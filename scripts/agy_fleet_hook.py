"""Emit bounded Antigravity fleet instructions at startup and managed turns."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import central_exec_coordinator as coord  # noqa: E402
from demo1_vibe_skill_router import credential_intake_context  # noqa: E402
from task_completion_gate import agy_intake_event, agy_key  # noqa: E402

try:
    import env_session_ensure  # noqa: E402
except Exception:  # pragma: no cover - banner must remain fail-soft
    env_session_ensure = None


OPT_OUT = re.compile(r"\[(?:no-auto|no-devin)\]|\b(?:no|without)\s+(?:devin|delegation)\b|"
                     r"(?:데빈|devin).{0,10}(?:쓰지|실행하지|없이|금지)|위임하지\s*(?:마|말)|"
                     r"\b(?:do\s+not|don't|never)\s+(?:delegate|dispatch|use\s+devin)\b", re.I)
PROMPT_BUDGET_BYTES = 12 * 1024
YIELD_INVOCATION = 3
LOW_ADVISORY_YIELD_INVOCATION = 5
MAX_ADVISORY_YIELD_INVOCATION = 8
LOW_ADVISORY_OPT_IN = re.compile(
    r"\[(?:low[- ]risk|low[- ]advisory|bounded[- ]advisory|advisory(?:[- ]only)?)[^\]]*\]|"
    r"\b(?:low[- ]risk(?:\s+bounded)?\s+advisory|low\s+advisory|bounded\s+advisory|"
    r"advisory[- ]only|read[- ]only\s+advisory|opt[- ]in\s+advisory)\b", re.I)
ADVISORY_BUDGET = re.compile(
    r"\b(?:advisory[- ]budget|invocation[- ]budget)\s*[:=]?\s*(\d+)\b|"
    r"\b(?:up\s+to|within)\s+invocation\s*(\d+)\b", re.I)
HIGH_RISK_ACTION = re.compile(
    r"\b(?:implement(?:ation)?|patch|edits?|writes?|modify|delete|remove|deploy|restart|production|"
    r"secret|credential|token|auth|security|payment|migrate|database|db)\b", re.I)


def _negated_action(text: str, start: int) -> bool:
    prefix = text[max(0, start - 28):start].lower()
    return re.search(r"(?:\bno|\bnot|without|do\s+not|don't|never)\W*$", prefix) is not None


def _positive_high_risk(text: str) -> bool:
    return any(not _negated_action(text, match.start()) for match in HIGH_RISK_ACTION.finditer(text))


def _budget_value(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return min(MAX_ADVISORY_YIELD_INVOCATION, max(LOW_ADVISORY_YIELD_INVOCATION, value))
    if isinstance(value, str) and value.strip().isdigit():
        return min(MAX_ADVISORY_YIELD_INVOCATION, max(LOW_ADVISORY_YIELD_INVOCATION, int(value.strip())))
    return None


def _low_advisory_opt_in(text: str, event: dict) -> bool:
    risk = str(event.get("riskTier") or event.get("risk") or "").strip().lower()
    if risk in {"high", "medium", "default"}:
        return False
    metadata_opt_in = (risk in {"low", "low-risk", "low_risk", "advisory", "read-only", "readonly"}
                       or event.get("boundedAdvisory") is True or event.get("advisoryOptIn") is True)
    access = str(event.get("access") or event.get("authority") or "").strip().lower()
    if access in {"edit", "write", "admin", "production"}:
        return False
    return ((metadata_opt_in or LOW_ADVISORY_OPT_IN.search(text) is not None)
            and not _positive_high_risk(text))


def _risk_yield_invocation(text: str, event: dict) -> int:
    if not _low_advisory_opt_in(text, event):
        return YIELD_INVOCATION
    for field in ("advisoryBudget", "invocationBudget", "riskBudget"):
        budget = _budget_value(event.get(field))
        if budget is not None:
            return budget
    match = ADVISORY_BUDGET.search(text)
    if match:
        budget = next((_budget_value(group) for group in match.groups() if group), None)
        if budget is not None:
            return budget
    return LOW_ADVISORY_YIELD_INVOCATION


def _yield_message(stem: str) -> str:
    return (f"Managed work checkpoint: keep existing {stem}.fleet-progress.json without duplicate binding. "
            "Continue ready work with agy_fleet_launch(handoff_only=false), poll dynamically at 60-120s "
            "until terminal + SOL 6.2 verification + finalize; yield to Codex with handoff_only=true only "
            "under quota/context pressure after confirming a detached RUNNING supervisor receipt.")


def _low_advisory_message(stem: str, yield_invocation: int) -> str:
    return (f"Explicit LOW advisory: prepare one bounded read-only {stem}.plan.json. "
            f"Use agy_fleet_launch at most once with {stem}.fleet-progress.json; never rebind an existing run_id. "
            f"Continue only while scope and authority stay unchanged and prompt bytes stay below "
            f"{PROMPT_BUDGET_BYTES}; yield at invocation {yield_invocation}.")


def managed_pre(root: Path, event: dict) -> dict:
    if os.environ.get("AWX_AGY_WORKER_ORIGIN") == "devin":
        return {}
    valid = agy_intake_event(root, event)
    invocation = event.get("invocationNum")
    if valid is None or type(invocation) is not int or invocation < 0:
        return {}
    _, text = valid
    message = credential_intake_context(text)
    if message:
        return {"injectSteps": [{"ephemeralMessage": message}]} if invocation in {0, YIELD_INVOCATION} else {}
    key = agy_key(root, event)
    if key is None or OPT_OUT.search(text):
        return {}
    stem = f"data/agent-handoff/devin-fleet/agy-{key[1][:24]}"
    yield_invocation = _risk_yield_invocation(text, event)
    forced = (len(text.encode("utf-8")) >= PROMPT_BUDGET_BYTES
              or event.get("scopeChanged") is True or event.get("authorityMismatch") is True
              or event.get("progressLost") is True)
    if forced or invocation == yield_invocation:
        message = _yield_message(stem)
    elif invocation == 0:
        if yield_invocation == YIELD_INVOCATION:
            message = (f"For tasks needing execution, prepare one scoped {stem}.plan.json. "
                       f"Start execution with agy_fleet_launch(handoff_only=false) using {stem}.fleet-progress.json. "
                       "Run dynamic 60-120s status/pulse checks, auto-advance downstream DAG waves, and complete "
                       "SOL 6.2 dual verification before finishing; use handoff_only=true only on quota/context "
                       "pressure. Handle simple questions directly.")
        else:
            message = _low_advisory_message(stem, yield_invocation)
    else:
        return {}
    return {"injectSteps": [{"ephemeralMessage": message}]}


def build_session_banner(root: Path = ROOT) -> str:
    parts: list[str] = ["[AGY-FLEET] Low-token conductor active: use MCP `agy_fleet` + `devin_sub`."]
    coord_dir = root / "var" / "central-coord"
    try:
        store = coord.Store(coord_dir)
        doc = store.load()
        claims = len(doc.get("claims") or []) if isinstance(doc, dict) else 0
        vq = sum(1 for t in (doc.get("verifyQueue") or []) if isinstance(t, dict) and t.get("state") == "pending")
        parts.append(f"coord(claims={claims}, verifyQueue={vq}).")
    except Exception:
        pass

    try:
        if env_session_ensure is not None:
            env = env_session_ensure.ensure_environment(root=root, ensure=False, refresh_meta=False, timeout_sec=0.2)
            counts = env.get("counts") if isinstance(env.get("counts"), dict) else {}
            total = int(counts.get("total") or 0)
            healthy = int(counts.get("healthy") or 0)
            down = [str(name) for name in (env.get("downServices") or [])]
            down_text = ""
            if down:
                shown = ",".join(down[:2])
                down_text = ", down=%s%s" % (shown, "+%d" % (len(down) - 2) if len(down) > 2 else "")
            parts.insert(1, "env=%s(%s/%s ok%s, %sms)." % (
                env.get("status", "ERROR"), healthy, total, down_text, env.get("elapsedMs", "?"),
            ))
    except Exception as exc:
        parts.insert(1, "env=unavailable(%s)." % exc.__class__.__name__)

    fleet_dir = root / "data" / "agent-handoff" / "devin-fleet"
    if fleet_dir.is_dir():
        manifests = sorted(
            [
                p for p in fleet_dir.glob("*.json")
                if not p.name.startswith("plan-")
                and not p.name.endswith("_SOL_DIGEST.json")
                and not p.name.endswith("_ROLLUP.json")
            ],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for latest in manifests:
            try:
                doc = json.loads(latest.read_text(encoding="utf-8"))
                ws = doc.get("workers")
                if isinstance(ws, list) and ws:
                    fid = doc.get("fleetId") or latest.stem
                    done = sum(1 for w in ws if str(w.get("state") or "").upper() == "DONE")
                    parts.append(f"latest_fleet={fid}({done}/{len(ws)} DONE, {latest.relative_to(root)}).")
                    break
            except Exception:
                continue
    parts.append("Quick check: call agy_turn_cockpit or agy_fleet_pulse instead of polling raw files.")
    return " ".join(parts)[:580]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    raw = sys.stdin.buffer.read(1024 * 1024 + 1) if not sys.stdin.isatty() else b""
    if args == ["--managed-pre"]:
        try:
            event = json.loads(raw) if len(raw) <= 1024 * 1024 else None
            result = managed_pre(ROOT, event) if isinstance(event, dict) else {}
        except (OSError, TypeError, ValueError):
            result = {}
        sys.stdout.write(json.dumps(result, ensure_ascii=True))
        return 0
    msg = build_session_banner()
    out = {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
