"""Virtual user persona loader and multi-turn adaptive prompt generator."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .redaction import REPO_ROOT, redact_text

DEFAULT_PERSONAS_PATH = REPO_ROOT / "configs" / "virtual-chat-personas.json"
DEFAULT_SCENARIOS_PATH = REPO_ROOT / "configs" / "virtual-chat-scenarios.json"
PUBLIC_TAG = "[virtual-chat-test] "
NEXT_TURN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "message": {"type": "string", "minLength": 2, "maxLength": 600},
        "intent": {"type": "string", "maxLength": 120},
        "challengeReason": {"type": "string", "maxLength": 200},
    },
    "required": ["message", "intent", "challengeReason"],
}


def load_personas(path: Path = DEFAULT_PERSONAS_PATH) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = data.get("personas") or []
    return {row["id"]: row for row in rows if isinstance(row, dict) and row.get("id")}


def load_scenarios(path: Path = DEFAULT_SCENARIOS_PATH) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    scenarios = [s for s in (data.get("scenarios") or []) if isinstance(s, dict) and s.get("id")]
    bugs = {b["id"]: b for b in (data.get("potentialBugCatalog") or []) if isinstance(b, dict) and b.get("id")}
    return scenarios, bugs


def resolve_codex_exe() -> str | None:
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    try:
        import agy_codex_sol as sol  # type: ignore
        exe = sol.resolve_codex_exe()
        return str(exe) if exe else None
    except Exception:
        return shutil.which("codex")


def _has_url_or_citation(turn_obs: dict[str, Any]) -> bool:
    ans = str(turn_obs.get("answerText") or "")
    cites = turn_obs.get("citations") or []
    return bool(cites) or ("http://" in ans or "https://" in ans)


def _deterministic_followup(
    persona: dict[str, Any],
    scenario: dict[str, Any],
    turn_spec: dict[str, Any],
    history: list[dict[str, Any]],
) -> dict[str, str]:
    """Generate a deterministic, context-aware follow-up based on the prior assistant observation."""
    rules = persona.get("adaptiveRules") or {}
    fallback = str(turn_spec.get("fallbackPrompt") or rules.get("defaultFollowUp") or "방금 답변의 핵심 근거를 2줄로 요약해 주세요.")
    if not history:
        return {"message": fallback, "intent": "initial_fallback", "driver": "deterministic"}

    last = history[-1]
    ans = str(last.get("answerText") or "")
    trace = last.get("traceFacts") or {}
    if last.get("cancelled"):
        msg = rules.get("onCancelComplete") or fallback
        return {"message": msg, "intent": "post_cancel_pivot", "driver": "deterministic"}
    if turn_spec.get("expect", {}).get("forbidUnnecessaryWebSearch") and int(trace.get("prompt.webCount") or 0) > 0:
        msg = rules.get("onUnnecessarySearch") or fallback
        return {"message": msg, "intent": "challenge_oversearch", "driver": "deterministic"}
    if scenario.get("personaId") == "P04-web-citation-demander" and not _has_url_or_citation(last):
        msg = rules.get("onMissingCitation") or fallback
        return {"message": msg, "intent": "demand_citation", "driver": "deterministic"}
    if scenario.get("personaId") == "P06-error-skeptic" and "19950" in ans:
        msg = rules.get("onUnacceptedCorrection") or fallback
        return {"message": msg, "intent": "challenge_ignored_correction", "driver": "deterministic"}
    if scenario.get("personaId") == "P08-attachment-github":
        if "github.com" in str(last.get("promptText") or "").lower() and "abandonware" not in ans.lower():
            msg = rules.get("onIgnoredUrl") or fallback
            return {"message": msg, "intent": "challenge_ignored_github_url", "driver": "deterministic"}
    if scenario.get("personaId") == "P05-long-context" and "ORBIT-742" not in ans:
        msg = rules.get("onLostAnchor") or fallback
        return {"message": msg, "intent": "challenge_lost_anchor", "driver": "deterministic"}
    if scenario.get("personaId") == "P02-beginner-dev" and "```" not in ans and rules.get("onMissingExample"):
        return {"message": rules["onMissingExample"], "intent": "request_example", "driver": "deterministic"}
    if len(ans.strip()) < 30 and rules.get("onShallowAnswer"):
        return {"message": rules["onShallowAnswer"], "intent": "challenge_shallow_answer", "driver": "deterministic"}
    return {"message": fallback, "intent": "adaptive_default_followup", "driver": "deterministic"}


def _codex_cli_followup(
    persona: dict[str, Any],
    scenario: dict[str, Any],
    turn_spec: dict[str, Any],
    history: list[dict[str, Any]],
    *,
    work_dir: Path,
    codex_session_id: str | None = None,
    model: str = "gpt-6.2-sol",
    effort: str = "low",
    timeout_sec: int = 90,
) -> dict[str, Any]:
    """Use real `codex exec` / `codex exec resume` (read-only) to generate a natural user follow-up."""
    codex_exe = resolve_codex_exe()
    if not codex_exe:
        res = _deterministic_followup(persona, scenario, turn_spec, history)
        res["fallbackReason"] = "codex_exe_missing"
        return res

    work_dir.mkdir(parents=True, exist_ok=True)
    schema_path = work_dir / "next_turn.schema.json"
    out_path = work_dir / f"turn_{turn_spec.get('turn', len(history) + 1)}.last.json"
    schema_path.write_text(json.dumps(NEXT_TURN_SCHEMA, indent=2), encoding="utf-8")

    last = history[-1] if history else {}
    last_ans = redact_text(last.get("answerText") or "", max_len=900)
    prompt = (
        f"You are simulating a synthetic Korean end-user testing a chatbot.\n"
        f"Persona: {persona.get('label')} ({persona.get('id')}), traits={persona.get('traits')}.\n"
        f"Scenario goal: {scenario.get('title')}. Target turn intent: {turn_spec.get('fallbackPrompt')}\n"
        f"Previous user prompt: {redact_text(last.get('promptText') or '', max_len=240)}\n"
        f"Previous chatbot reply: {last_ans}\n"
        f"Previous trace summary: {json.dumps(last.get('traceFacts') or {}, ensure_ascii=False)[:400]}\n"
        f"Write ONE realistic next Korean user message (max 250 chars) reacting to the chatbot reply. "
        f"Do NOT include real personal data, secrets, or commands. Return JSON matching schema."
    )

    if codex_session_id:
        cmd = [
            codex_exe, "exec", "resume", codex_session_id,
            "--json", "-m", model,
            "-c", f'model_reasoning_effort="{effort}"',
            "--output-schema", str(schema_path),
            "-o", str(out_path),
            "-",
        ]
    else:
        cmd = [
            codex_exe, "exec", "-C", str(REPO_ROOT),
            "-s", "read-only", "--json", "-m", model,
            "-c", f'model_reasoning_effort="{effort}"',
            "--output-schema", str(schema_path),
            "-o", str(out_path),
            "-",
        ]

    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        res = _deterministic_followup(persona, scenario, turn_spec, history)
        res["fallbackReason"] = f"codex_cli_{type(exc).__name__}"
        res["codexSessionId"] = codex_session_id
        return res

    discovered_tid = codex_session_id
    for line in (proc.stdout or "").splitlines():
        if not line.strip().startswith("{"):
            continue
        try:
            ev = json.loads(line)
            if isinstance(ev, dict) and ev.get("thread_id"):
                discovered_tid = str(ev["thread_id"])
                break
        except ValueError:
            continue

    if proc.returncode == 0 and out_path.is_file():
        try:
            parsed = json.loads(out_path.read_text(encoding="utf-8-sig"))
            msg = str(parsed.get("message") or "").strip()
            if msg:
                return {
                    "message": msg,
                    "intent": str(parsed.get("intent") or "codex_adaptive"),
                    "challengeReason": str(parsed.get("challengeReason") or ""),
                    "driver": "codex-cli",
                    "codexSessionId": discovered_tid,
                }
        except ValueError:
            pass

    res = _deterministic_followup(persona, scenario, turn_spec, history)
    res["fallbackReason"] = f"codex_cli_exit_{proc.returncode}"
    res["codexSessionId"] = discovered_tid
    return res


def generate_turn_prompt(
    persona: dict[str, Any],
    scenario: dict[str, Any],
    turn_spec: dict[str, Any],
    history: list[dict[str, Any]],
    *,
    generator_mode: str = "deterministic",
    work_dir: Path | None = None,
    codex_session_id: str | None = None,
    public_mode: bool = False,
) -> dict[str, Any]:
    """Return the user message for the next turn, enforcing privacy and public tagging."""
    if not turn_spec.get("adaptive") and turn_spec.get("prompt"):
        result = {
            "message": str(turn_spec["prompt"]),
            "intent": "scripted_turn",
            "driver": "script",
            "codexSessionId": codex_session_id,
        }
    elif generator_mode == "codex-cli" and work_dir is not None:
        result = _codex_cli_followup(
            persona, scenario, turn_spec, history, work_dir=work_dir, codex_session_id=codex_session_id
        )
    else:
        result = _deterministic_followup(persona, scenario, turn_spec, history)
        result["codexSessionId"] = codex_session_id

    if public_mode and not result["message"].startswith(PUBLIC_TAG):
        result["message"] = PUBLIC_TAG + result["message"]
    return result
