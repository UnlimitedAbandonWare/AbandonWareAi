"""Emit bounded Antigravity fleet instructions at startup and managed turns."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import central_exec_coordinator as coord  # noqa: E402
from agy_native_policy import (  # noqa: E402
    CARBON,
    EXEC_PROFILE_CARBON,
    EXEC_PROFILE_HYDROGEN,
    EXEC_PROFILE_NEON,
    EXEC_PROFILE_UNIDENTIFIED,
    HYDROGEN,
    NEON,
    OBSERVATION_SOURCES,
    capture_current_observation,
    evaluate_native_policy,
    extract_envelope_model_selection,
    extract_transcript_model_signals,
    normalize_native_model_selection,
    resolve_model_execution_policy,
)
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
MAIN_ORCHESTRATOR_PROMPT_BUDGET_BYTES = 128 * 1024
HYDROGEN_SUBDEALER_PROMPT_BUDGET_BYTES = MAIN_ORCHESTRATOR_PROMPT_BUDGET_BYTES // 4
HOOK_DEDUPE_TTL_SEC = 3.0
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
SUPPORT_SCOPE = re.compile(
    r"\bMCP\b|\b(?:local|owned)\s+server\b|\brepo-local\b.{0,40}\b(?:tool|script|harness)\b|"
    r"로컬\s*서버|(?:도구|하네스|실행 환경)\s*(?:연결|개선|제작|점검|복구)", re.I)
SUPPORT_EXCLUSION = re.compile(
    r"\b(?:production|deploy\w*|delet\w*|secret\w*|credential\w*|oauth|auth|security|billing|"
    r"database|migrat\w*|(?:product|application)\s+(?:source|code)|repo-wide|cross-service|"
    r"fleet|delegate|dispatch|change\s*challenger)\b|\b(?:rewrite|refactor|rebuild)\b.{0,25}\b(?:all|every|entire|multiple)\b|"
    r"\b(?:main[\\/](?:java|resources)|src[\\/]test[\\/]java)[\\/]|"
    r"\bSOL\s*6\.[12]\b|(?:Devin|데빈)\s*\d+\s*개?|(?:Neon|네온|Carbon|카본)\s*(?:중심|지휘|총괄)|"
    r"성능\s*증폭|캠페인|오케스트레이터|(?:적재적소에\s*)?배치하고\s*지휘|배정[·,\s]*회수[·,\s]*검증|병렬\s*(?:배치|출격|지휘)|"
    r"운영\s*배포|삭제|비밀|인증|권한\s*확대|(?:제품|애플리케이션)\s*(?:소스|코드)|"
    r"(?:모든|여러).{0,30}(?:재작성|재구현|리팩터링|다시\s*(?:구현|작성))|"
    r"(?:전체|전부)\s*(?:코드|저장소|서비스|재구현|다시\s*(?:구현|작성))|대규모|위임|출격", re.I)
PROVIDER_DENIAL = re.compile(r"\b(?:HTTP|status(?:\s+code)?|error|returned)\s*[:=]?\s*(?:401|403|429)\b", re.I)
STRICT_UUID_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.I)
CONTEXT_SUMMARY_BLOCK = re.compile(r"<CONTEXT_SUMMARY>.*?</CONTEXT_SUMMARY>", re.S | re.I)
NATIVE_COMPACTION_BLOCK = re.compile(r"(?s)^\s*#\s*Resuming from a compaction\b.*")
_QUOTED_OR_CODE_SPAN_RE = re.compile(
    r"`{3,}.*?`{3,}|~{3,}.*?~{3,}|<(?:pre|code)\b.*?</(?:pre|code)>|"
    r"`[^`]+`|\"[^\"]+\"|(?<![A-Za-z0-9])'[^']+'(?![A-Za-z0-9])|"
    r"“[^”]+”|‘[^’]+’|「[^」]+」|『[^』]+』|《[^》]+》|〈[^〉]+〉|(?m:^(?:\s*>|    |\t)[^\n]*$)",
    re.S | re.I,
)
_ULTRA_META_CLAUSE_RE = re.compile(
    r"(?:만들지|작성하지|쓰지|실행하지|배정하지|출격하지|가동하지|호출하지|사용하지|하지)\s*(?:마|말)|"
    r"\b(?:do\s+not|don't|never)\s+(?:create|write|run|launch|dispatch|assign)\b|"
    r"(?:문구|예시|표현|문장|용어)(?:은|는|을|를|만)?\s*(?:설명|번역|검토|해석|인용|요약)|"
    r"(?:을|를)\s*(?:번역|설명만|해석만|인용만)\s*하",
    re.I,
)
_RAW_ULTRA_TEXT_HINT = re.compile(
    r"\bAntigravity\s+Ultra.{0,240}(?:올라운더|all[- ]rounder|상위\s*지휘\s*세션\s*[3-5]개)|"
    r"\bAntigravity\b.{0,160}(?:중심.{0,40})?(?:메인\s*(?:오케스트레이터|딜러|엔진)|총괄\s*지휘|연타형\s*메인|"
    r"(?:5\s*개?\s*세션\s*)?(?:병렬|통합)\s*지휘|"
    r"main\s+(?:orchestrator|dealer|engine)|continuous.{0,30}(?:orchestrator|dealer|engine))|"
    r"\bAntigravity\s+Desktop.{0,180}(?:지휘서|지시서|(?:Neon|Carbon)\s*(?:지휘|중심)|주력\s*지휘\s*모델|직접\s*(?:연구|설계|적용|검증|지휘))|"
    r"(?:(?:주력\s*지휘\s*모델\s*)?Carbon\s*(?:중심(?:으로)?\s*|지휘\s*)?.{0,60})?"
    r"\bSOL(?:\b|(?=[-\s]))"
    r"(?:(?:\s*6\.[12])?(?:[-\s]*\d+\s*개?)?(?:\s*[/,+&·]\s*|\s+[^\n.!?]{0,70}?)(?:Devin|데빈)[-\s]*\d+\s*개?(?!\s*(?:계정|토큰|요금|한도))[^\n.!?]{0,40}?(?:출격|배치|배정|지휘|운용)|"
    r"(?:\s*6\.[12])?[-\s]*(?:x\s*)?\d+\s*[/+&·]\s*(?:Devin|데빈)[-\s]*(?:x\s*)?\d+\b(?!\s*(?:계정|토큰|요금|한도)))|"
    r"\[agy[-_ ](?:main|lead|orchestrator|dealer|carbon)\]",
    re.S | re.I,
)


class _UltraTextHintMatcher:
    """Quote-aware and negation-aware matcher compatible with `re.Pattern.search`."""

    pattern = _RAW_ULTRA_TEXT_HINT.pattern

    def search(self, text: str) -> re.Match[str] | None:
        masked = _QUOTED_OR_CODE_SPAN_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), str(text or ""))
        for clause_m in re.finditer(r"[^.!?\n;]+", masked):
            clause = clause_m.group(0)
            if _ULTRA_META_CLAUSE_RE.search(clause):
                continue
            hit = _RAW_ULTRA_TEXT_HINT.search(clause)
            if hit is not None:
                return hit
        full_hit = _RAW_ULTRA_TEXT_HINT.search(masked)
        if full_hit is not None:
            sent_end = re.search(r"[.!?;]", masked[full_hit.end():])
            end_idx = full_hit.end() + sent_end.start() if sent_end else len(masked)
            window = masked[max(0, full_hit.start() - 24):end_idx]
            if not _ULTRA_META_CLAUSE_RE.search(window):
                return full_hit
        return None


ULTRA_TEXT_HINT = _UltraTextHintMatcher()
DEFAULT_AGY_MARKS = Path.home() / "grokbot-tools" / "toolkit-targeter" / "state" / "agy-desktop-workspaces"
ULTRA_ROLES = frozenset({
    "all-rounder", "commander", "main-orchestrator", "main-dealer",
    "carbon-commander", "agy-carbon", "agy-main",
    *(f"agy-{i:02d}" for i in range(1, 13)),
})
MAIN_ORCHESTRATOR_MODES = frozenset({"main", "agy-main", "continuous", "main-orchestrator", "main-dealer"})


def _plain_regular_or_dir(path: Path, expect_dir: bool = True) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or (getattr(info, "st_file_attributes", 0) & 0x400):
        return False
    return stat.S_ISDIR(info.st_mode) if expect_dir else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def _safe_dir_chain(path: Path) -> bool:
    full = Path(os.path.abspath(path))
    return all(_plain_regular_or_dir(part, True) for part in (*reversed(full.parents), full))


def register_demo1_conversation_mark(
    root: Path,
    event: dict,
    *,
    marks_dir: Path | None = None,
    brain_dir: Path | None = None,
) -> str:
    """Safely record an empty <uuid>.mark for verified demo-1 Desktop sessions (zero prompt/secret bytes)."""
    if os.environ.get("AWX_AGY_WORKER_ORIGIN") == "devin":
        return "worker-skipped"
    conv_id = str(event.get("conversationId") or "").strip().lower()
    if not STRICT_UUID_RE.fullmatch(conv_id):
        return "non-uuid-skipped"
    ws = event.get("workspacePaths")
    if not isinstance(ws, list) or not ws:
        return "no-workspace"
    try:
        canon_root = root.resolve()
        if not any(Path(str(p)).resolve() == canon_root for p in ws if isinstance(p, str) and p.strip()):
            return "foreign-workspace"
    except OSError:
        return "workspace-error"
    brain = brain_dir or (Path.home() / ".gemini" / "antigravity" / "brain")
    transcript = brain / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    if not (_safe_dir_chain(transcript.parent) and _plain_regular_or_dir(transcript, False)):
        return "transcript-unverified"
    target_marks = marks_dir or DEFAULT_AGY_MARKS
    try:
        target_marks.mkdir(parents=True, exist_ok=True)
        if not _safe_dir_chain(target_marks):
            return "marks-dir-unsafe"
        mark_file = target_marks / f"{conv_id}.mark"
        if mark_file.exists():
            return "already-registered" if _plain_regular_or_dir(mark_file, False) else "mark-unsafe"
        fd = os.open(str(mark_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        return "registered"
    except FileExistsError:
        return "already-registered"
    except OSError:
        return "io-skipped"


def _manifest_owned_by_agy(manifest: Path) -> bool:
    if not manifest.is_file():
        return False
    try:
        doc = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return False
    return isinstance(doc, dict) and doc.get("executionOwner") == "agy"


def _ultra_all_rounder_active(root: Path, stem: str, text: str, event: dict) -> bool:
    manifest = root / f"{stem}.fleet-progress.json"
    if _manifest_owned_by_agy(manifest):
        return True
    tier = str(event.get("tier") or event.get("planTier") or os.environ.get("AWX_AGY_PLAN_TIER") or "").strip().lower()
    role = str(event.get("agyRole") or event.get("commanderSlot") or os.environ.get("AWX_AGY_ROLE") or "").strip().lower()
    mode = str(event.get("orchestratorMode") or os.environ.get("AWX_AGY_ORCHESTRATOR_MODE") or "").strip().lower()
    explicit_text = ULTRA_TEXT_HINT.search(text) is not None
    if not (tier == "ultra" or role in ULTRA_ROLES or mode in MAIN_ORCHESTRATOR_MODES
            or event.get("ultraAllRounder") is True or event.get("mainOrchestrator") is True or explicit_text):
        return False
    return not manifest.exists()


def _cli_prehook_duplicate(root: Path, event: dict, *, ttl_sec: float = HOOK_DEDUPE_TTL_SEC, now_fn=None) -> bool:
    """Suppress duplicate CLI PreInvocation hook fires via OS-locked continuous-TTL stamp (zero TOCTOU / zero boundary drift)."""
    conv = str(event.get("conversationId") or "").strip()
    inv = event.get("invocationNum")
    prompt = str(event.get("lastUserInput") or "")
    if not conv or type(inv) is not int:
        return False
    from awx_auto_trigger_engine import dedupe_hook_fire
    p_hash = hashlib.sha256(prompt.encode("utf-8", "ignore")).hexdigest()[:24]
    stamp = f"{inv}:{p_hash}"
    # The client may attach a terminal status to an already observed invocation.
    if any(event.get(k) for k in ("failureClass", "httpStatus", "terminationReason", "statusCode", "reasonCode")):
        try:
            from agy_dot_relay import desktop_failure
            kind = desktop_failure(event)
            if kind:
                stamp += f":{kind}"
        except ImportError:
            pass
    return dedupe_hook_fire(root, "agy-cli-pre", conv, stamp, ttl_sec=ttl_sec, now_fn=now_fn)

SUPPORT_MESSAGE = (
    "Handle the authorized MCP, tool, or owned local-server task directly. "
    "Reuse receipts. Use agy_turn_cockpit for status (eye:server-guard:<port>, check_live=true before restart) "
    "or agy_batch_slice for known file checks. Confirm scope and lease before changes. "
    "If work expands, send Codex the existing task/signal, evidence and next check. "
    "Do not replay 401/403/429."
)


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


def _yield_message(stem: str, *, manifest_exists: bool = True) -> str:
    prefix = f"Keep the existing {stem}.fleet-progress.json" if manifest_exists else f"Bind or reuse {stem}.fleet-progress.json"
    return (f"{prefix} and yield to Codex. "
            "Send only the objective, current receipt, missing check or decision. "
            "Ask Codex to reconcile an unavailable supervisor on the same manifest.")


def _low_advisory_message(stem: str, yield_invocation: int) -> str:
    return (f"Explicit LOW advisory: prepare one bounded read-only {stem}.plan.json. "
            f"Use agy_fleet_launch at most once with {stem}.fleet-progress.json and handoff_only=true. "
            "Reuse an existing run_id. "
            f"Continue only while scope and authority stay unchanged and prompt bytes stay below "
            f"{PROMPT_BUDGET_BYTES}; yield at invocation {yield_invocation}.")


def _strip_compaction_wrappers(text: str) -> str:
    stripped = CONTEXT_SUMMARY_BLOCK.sub("", text).strip()
    if NATIVE_COMPACTION_BLOCK.match(stripped):
        return ""
    return stripped


def _session_once_reserved(root: Path, event: dict, conv_id: str, slot: str, prompt_hash: str) -> bool:
    """Suppress duplicate invocation==0 banners across reactive background-task wakeups for verified Desktop sessions."""
    if not STRICT_UUID_RE.fullmatch(conv_id):
        return False
    # Require an actual transcript file (supplied in `event['transcriptPath']` or verified in `brain/<uuid>`)
    # so synthetic unit tests with fake UUIDs never pollute repo-level `var/agy-hook-dedupe/session-once`.
    t_raw = str(event.get("transcriptPath") or "").strip()
    t_path = Path(t_raw) if t_raw else (_canonical_brain_root() / conv_id.lower() / ".system_generated" / "logs" / "transcript.jsonl")
    if not _plain_regular_or_dir(t_path, False):
        return False
    once_dir = root / "var" / "agy-hook-dedupe" / "session-once"
    lock_store = coord.Store(once_dir / ".lock")
    rec_path = once_dir / f"{conv_id.lower()}.json"
    reservation_key = f"{slot}:{prompt_hash}"
    try:
        with lock_store.mutex():
            doc = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.is_file() else {"seen": []}
            if not isinstance(doc, dict):
                doc = {"seen": []}
            seen = list(doc.get("seen") or [])
            if reservation_key in seen:
                return True
            seen.append(reservation_key)
            doc["seen"] = seen[-64:]
            rec_path.parent.mkdir(parents=True, exist_ok=True)
            rec_path.write_text(json.dumps(doc, ensure_ascii=True), encoding="utf-8")
            return False
    except Exception:
        return False


def _track_model_policy_transition(root: Path, event: dict, conv_id: str, exec_profile: str) -> tuple[bool, str | None]:
    """Detect mid-session model switches so prior model rules never leak across turns."""
    if not STRICT_UUID_RE.fullmatch(conv_id):
        return False, None
    t_raw = str(event.get("transcriptPath") or "").strip()
    t_path = Path(t_raw) if t_raw else (_canonical_brain_root() / conv_id.lower() / ".system_generated" / "logs" / "transcript.jsonl")
    if not _plain_regular_or_dir(t_path, False):
        return False, None
    once_dir = root / "var" / "agy-hook-dedupe" / "session-once"
    lock_store = coord.Store(once_dir / ".lock")
    rec_path = once_dir / f"{conv_id.lower()}.json"
    try:
        with lock_store.mutex():
            doc = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.is_file() else {"seen": []}
            if not isinstance(doc, dict):
                doc = {"seen": []}
            prev = doc.get("lastProfile")
            if prev == exec_profile:
                return False, prev
            doc["lastProfile"] = exec_profile
            rec_path.parent.mkdir(parents=True, exist_ok=True)
            rec_path.write_text(json.dumps(doc, ensure_ascii=True), encoding="utf-8")
            return (isinstance(prev, str) and bool(prev) and prev != exec_profile), prev
    except Exception:
        return False, None


def _try_checkpoint_reanchor(root: Path, event: dict, stem: str) -> dict | None:
    """Detect native Antigravity `CHECKPOINT` (`# Resuming from a compaction`) and emit <=899B re-anchor once."""
    conv_id = str(event.get("conversationId") or "").strip().lower()
    t_raw = str(event.get("transcriptPath") or "").strip()
    if not STRICT_UUID_RE.fullmatch(conv_id) or not t_raw:
        return None
    t_path = Path(t_raw)
    if not _plain_regular_or_dir(t_path, False):
        return None
    try:
        import agy_context_sentinel as acs
        binding_id = Path(stem).name
        s_root = root / "var" / "agy-context-sentinel"
        store = acs.SentinelStore(binding_id, root_dir=s_root)
        if not store.exists():
            # Also check if a sentinel store was bound directly by conversation UUID prefix
            alt_store = acs.SentinelStore(f"agy-{conv_id[:12]}", root_dir=s_root)
            if alt_store.exists():
                store = alt_store
            else:
                manifest = root / f"{stem}.fleet-progress.json"
                if not manifest.is_file():
                    return None
                owner = "agy" if _manifest_owned_by_agy(manifest) else "codex"
                acs.init_sentinel(
                    store,
                    campaign_id=binding_id,
                    goal=f"Managed fleet continuity ({binding_id})",
                    execution_owner=owner,
                )
        res = acs.detect_and_emit_checkpoint_reanchor(
            store, conversation_id=conv_id, transcript_path=t_path, repo_root=root,
        )
        if res.get("triggered") and isinstance(res.get("hookResponse"), dict) and res["hookResponse"]:
            return res["hookResponse"]
    except Exception:
        return None
    return None


def _compose_dot_relay_pre_step(
    root: Path,
    event: dict,
    *,
    stem: str,
    conv_id: str,
    is_post_compaction: bool,
    context_shortage: bool,
    existing_bytes: int = 0,
) -> dict | None:
    """Selectively attach <=1,199B total DOT relay delta on bound turns; returns None (0 added bytes) on steady healthy turns."""
    try:
        import agy_dot_relay as adr
        remaining = adr.MAX_HOOK_DELTA_BYTES - max(0, int(existing_bytes))
        if remaining < 180:
            return None
        store = Path(str(event["dotRelayStore"])) if event.get("dotRelayStore") else None
        pressure = "SHORTAGE" if context_shortage else str(event.get("contextPressure") or "LOW")
        # An empty relay has no advisory on a steady turn. Avoid scanning every intent.
        if (not is_post_compaction and not event.get("isSessionSwitch")
                and pressure.upper() not in ("HIGH", "SHORTAGE", "CONTAMINATED")
                and (store is None or (store.is_absolute() and len(store.drive) <= 2))
                and not (adr.resolve_relay_store(root, store) / "ledger.json").is_file()):
            return None
        binding = adr.resolve_trusted_task_binding(root, event, stem=stem)
        if binding is None:
            return None
        delta = adr.select_preinvocation_restoration(
            root,
            store_dir=store,
            task_id=binding["taskId"],
            goal=binding["goal"],
            context_pressure=pressure,
            is_post_compaction=is_post_compaction,
            is_session_switch=bool(event.get("isSessionSwitch")),
            conversation_id=conv_id,
            max_bytes=remaining,
            lock_timeout_sec=adr.HOOK_LOCK_BUDGET_SEC,
        )
        if not delta or not delta.get("ephemeralMessage"):
            return None
        d_key = str(delta.get("deliveryKey") or "")
        if d_key and STRICT_UUID_RE.fullmatch(conv_id):
            if _session_once_reserved(root, event, conv_id, f"dot-relay:{d_key}", d_key):
                return None
        return {"ephemeralMessage": str(delta["ephemeralMessage"])}
    except Exception:
        return None


def _try_dot_relay_stop_checkpoint(root: Path, stop_ev: dict) -> dict | None:
    """Fail-open (<200ms) Stop-hook checkpoint & DOT_PASTE_PACKET refresh for verified tasks."""
    if os.environ.get("AWX_AGY_WORKER_ORIGIN") == "devin" or os.environ.get("AWX_AUTO_TRIGGER_DISABLE") == "1":
        return None
    if any(str(os.environ.get(k) or "").strip() not in ("", "0") for k in ("AWX_AUTO_ROUTE_DEPTH", "DEVIN_SUB_DEPTH", "CODEX_LOOP_ID")):
        return None
    stop_text = str(stop_ev.get("lastUserInput") or stop_ev.get("prompt") or "")
    if OPT_OUT.search(stop_text):
        return None
    try:
        import agy_dot_relay as adr
        if adr.desktop_failure(stop_ev):
            adr.desktop_cycle(root, stop_ev, stop=True)
            return None
        if PROVIDER_DENIAL.search(stop_text):
            return None
        return adr.refresh_outbound_checkpoint_fast(
            root,
            stop_ev,
            store_dir=Path(str(stop_ev["dotRelayStore"])) if stop_ev.get("dotRelayStore") else None,
            cards_dir=Path(str(stop_ev["dotRelayCardsDir"])) if stop_ev.get("dotRelayCardsDir") else None,
            time_budget_ms=200,
        )
    except Exception:
        return None


def _bounded_support(text: str, event: dict, yield_invocation: int) -> bool:
    return bool(
        yield_invocation == YIELD_INVOCATION and SUPPORT_SCOPE.search(text)
        and not SUPPORT_EXCLUSION.search(text)
        and not {"admin", "production"}.intersection(
            str(event.get(field) or "").strip().lower() for field in ("access", "authority")
        )
        and str(event.get("riskTier") or event.get("risk") or "").strip().lower() != "high"
    )


def _explicit_codex_support(text: str, event: dict) -> bool:
    mode = str(event.get("orchestratorMode") or os.environ.get("AWX_AGY_ORCHESTRATOR_MODE") or "").strip().lower()
    return (mode in ("support", "codex-support")
            or "[agy-support]" in _QUOTED_OR_CODE_SPAN_RE.sub("", text).lower()
            or LOW_ADVISORY_OPT_IN.search(text) is not None
            or _low_advisory_opt_in(text, event))


def _canonical_brain_root() -> Path:
    return (Path.home() / ".gemini" / "antigravity" / "brain").resolve()


def _extract_hook_model_name(event: dict | None) -> str | None:
    """Extract normalized runtime model from official host hook `modelName` stdin field."""
    if not isinstance(event, dict):
        return None
    return normalize_native_model_selection(event.get("modelName"))


def _resolve_session_model_signals(root: Path, event: dict, raw_prompt: str) -> tuple[str | None, str | None]:
    """Resolve non-spoofable selected and observed runtime models from canonical verified Desktop signals."""
    selected: str | None = None
    observed: str | None = None
    conv_id = str(event.get("conversationId") or "").strip().lower()
    t_raw = str(event.get("transcriptPath") or "").strip()
    t_path: Path | None = None
    ws = event.get("workspacePaths")
    try:
        canon_root = root.resolve()
        same_ws = isinstance(ws, list) and any(
            Path(str(p)).resolve() == canon_root for p in ws if isinstance(p, str) and p.strip()
        )
    except OSError:
        same_ws = False
    if STRICT_UUID_RE.fullmatch(conv_id) and same_ws:
        try:
            logs_dir = (_canonical_brain_root() / conv_id / ".system_generated" / "logs").resolve()
            expected_compact = (logs_dir / "transcript.jsonl").resolve()
            expected_full = (logs_dir / "transcript_full.jsonl").resolve()
            cand = Path(t_raw).resolve() if t_raw else (expected_compact if expected_compact.exists() else expected_full)
        except OSError:
            expected_compact = expected_full = cand = None
        if (
            cand is not None
            and cand in (expected_compact, expected_full)
            and _safe_dir_chain(cand.parent)
            and _plain_regular_or_dir(cand, False)
        ):
            t_path = cand
    if t_path is not None:
        tsig = extract_transcript_model_signals(t_path)
        selected = tsig.get("selectedModel")
        observed = tsig.get("observedModel")

    env_sel = normalize_native_model_selection(os.environ.get("AWX_AGY_SELECTED_MODEL"))
    explicit_sel: str | None = env_sel
    if explicit_sel is None:
        for raw_val in (event.get("selectedModel"), event.get("modelSelection")):
            norm = normalize_native_model_selection(raw_val)
            if norm is not None:
                explicit_sel = norm
                break
    explicit_obs: str | None = None
    for raw_obs in (event.get("observedModel"), event.get("runtimeModel")):
        norm_obs = normalize_native_model_selection(raw_obs)
        if norm_obs is not None:
            explicit_obs = norm_obs
            break
    # Canonical Brain transcript signals win over unverified event fields; explicit env override still applies.
    if observed is None and explicit_obs is not None:
        observed = explicit_obs
    if env_sel is not None:
        selected = env_sel
    elif selected is None and explicit_sel is not None:
        selected = explicit_sel
    return selected, observed


def _auto_freeze_active_agy_campaigns(
    root: Path,
    event: dict,
    sel_model: str | None,
    obs_model: str | None,
    conv_id: str,
    *,
    hook_model: str | None = None,
    user_text: str = "",
    manifest: Path | None = None,
    eval_obs: Any = None,
    now: datetime | None = None,
    obs_now: bool = False,
) -> list[str]:
    """Automatically initiate and freeze AWAITING_ACK handoffs to Codex on bound active Antigravity campaigns."""
    try:
        is_live_repo = root.resolve() == ROOT.resolve()
    except OSError:
        return []
    target_cid = str(event.get("campaignId") or "").strip()
    if is_live_repo and not target_cid and not STRICT_UUID_RE.fullmatch(conv_id) and event.get("autoFreezeCampaigns") is not True:
        return []
    campaigns_dir = root / "data" / "agent-handoff" / "agy-campaigns"
    if not _plain_regular_or_dir(campaigns_dir, True):
        return []
    try:
        import agy_campaign_command as campaign_cmd
        import agy_continuous_engine as ace
    except Exception:
        return []
    now_ts = now or datetime.now(timezone.utc)
    is_one_shot = obs_now
    if isinstance(eval_obs, dict) and eval_obs.get("source") in OBSERVATION_SOURCES:
        obs = dict(eval_obs)
        if sel_model and not obs.get("selectedModel"):
            obs["selectedModel"] = sel_model
        if obs_model and not obs.get("observedModel"):
            obs["observedModel"] = obs_model
        if hook_model and not obs.get("selectedModel") and not obs.get("observedModel"):
            obs["observedModel"] = hook_model
        if "observedAtUtc" not in obs and "validUntilUtc" not in obs:
            obs = capture_current_observation(obs, now=now_ts)
            is_one_shot = True
    else:
        picker: dict[str, str] = {"source": "official-picker"}
        if sel_model:
            picker["selectedModel"] = sel_model
        if obs_model:
            picker["observedModel"] = obs_model
        elif hook_model:
            picker["observedModel"] = hook_model
        obs = capture_current_observation(picker, now=now_ts)
        is_one_shot = True

    sentinel_cid = ""
    if STRICT_UUID_RE.fullmatch(conv_id):
        sfile = root / "var" / "agy-context-sentinel" / f"agy-{conv_id.lower()[:12]}" / "sentinel.json"
        if _plain_regular_or_dir(sfile, False):
            try:
                sentinel_cid = str(json.loads(sfile.read_text(encoding="utf-8")).get("campaignId") or "").strip()
            except Exception:
                sentinel_cid = ""
    prompt_cids = set(re.findall(r"\bcampaign:([A-Za-z0-9][A-Za-z0-9_-]{0,39})\b", user_text or ""))
    manifest_resolved = manifest.resolve() if manifest is not None and manifest.exists() else None

    active_candidates: list[tuple[Path, Any, dict]] = []
    bound_candidates: list[tuple[Path, Any, dict]] = []
    raw_dirs = [campaigns_dir / target_cid] if target_cid else sorted(campaigns_dir.iterdir())
    for cdir in raw_dirs:
        if not _plain_regular_or_dir(cdir, True) or not (cdir / "campaign.json").is_file():
            continue
        try:
            store = ace.CampaignStore(cdir.name, campaigns_root=campaigns_dir)
            doc = store.load()
            if doc.get("status") != "ACTIVE" or doc.get("executionOwner") != "agy":
                continue
            active_candidates.append((cdir, store, doc))
            doc_conv = str(doc.get("conversationId") or "").strip().lower()
            wave_match = bool(
                manifest_resolved is not None
                and any(
                    w.get("progressManifest") and Path(str(w["progressManifest"])).resolve() == manifest_resolved
                    for w in (doc.get("waves") or []) if isinstance(w, dict)
                )
            )
            if (
                bool(target_cid and cdir.name == target_cid)
                or cdir.name in prompt_cids
                or (sentinel_cid and cdir.name == sentinel_cid)
                or (conv_id and doc_conv and doc_conv == conv_id.lower())
                or wave_match
            ):
                bound_candidates.append((cdir, store, doc))
        except Exception:
            continue

    if bound_candidates:
        chosen = bound_candidates
    elif not is_live_repo and len(active_candidates) == 1 and not active_candidates[0][2].get("conversationId"):
        chosen = active_candidates
    else:
        return []

    frozen: list[str] = []
    for cdir, store, doc in chosen:
        try:
            commit = str(event.get("remoteCommit") or ace.current_head(root) or doc.get("baseCommit") or "")
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
                continue
            res = campaign_cmd.request_handoff(
                store, obs, repo_root=root, remote_commit=commit, now=now_ts, observed_now=is_one_shot,
            )
            ho = res.get("handoff")
            if isinstance(ho, dict) and ho.get("status") == "AWAITING_ACK":
                frozen.append(f"{cdir.name}:{str(ho.get('id') or '')[:12]}")
        except Exception:
            continue
    return frozen


def _native_policy_hint(policy: dict) -> str:
    model = {NEON: "Neon", CARBON: "Carbon", HYDROGEN: "Hydrogen"}.get(policy["requestedModel"], "Codex Desktop")
    remaining = policy["remainingPct"]
    quota = "unknown" if remaining is None else f"{remaining:g}% observed"
    hydrogen = "" if policy["hydrogenAllowed"] else " Pause new Hydrogen work."
    return f" Native preference: {model} (quota {quota}). Confirm in the official client.{hydrogen}"


def managed_pre(root: Path, event: dict) -> dict:
    if os.environ.get("AWX_AGY_WORKER_ORIGIN") == "devin" or os.environ.get("AWX_AUTO_TRIGGER_DISABLE") == "1":
        return {}
    if any(str(os.environ.get(k) or "").strip() not in ("", "0") for k in ("AWX_AUTO_ROUTE_DEPTH", "DEVIN_SUB_DEPTH", "CODEX_LOOP_ID")):
        return {}
    if isinstance(event, dict):
        register_demo1_conversation_mark(root, event)
    valid = agy_intake_event(root, event)
    invocation = event.get("invocationNum")
    if valid is None or type(invocation) is not int or invocation < 0:
        return {}
    _, text = valid
    message = credential_intake_context(text)
    if message:
        return {"injectSteps": [{"ephemeralMessage": message}]} if invocation in {0, YIELD_INVOCATION} else {}
    key = agy_key(root, event)
    if key is None:
        return {}
    stem = f"data/agent-handoff/devin-fleet/agy-{key[1][:24]}"
    manifest = root / f"{stem}.fleet-progress.json"
    manifest_exists = manifest.is_file()
    user_text = _strip_compaction_wrappers(text)
    conv_id = str(event.get("conversationId") or "").strip()
    prompt_hash = hashlib.sha256((user_text or text).encode("utf-8", "ignore")).hexdigest()[:24]
    yield_invocation = _risk_yield_invocation(user_text or text, event)
    bounded_work = _bounded_support(user_text, event, yield_invocation)
    codex_support = _explicit_codex_support(user_text, event)
    agy_owned = _manifest_owned_by_agy(manifest) if manifest_exists else not codex_support
    current_owner = "agy" if agy_owned else "codex"
    sel_model, obs_model = _resolve_session_model_signals(root, event, text)
    hook_model = _extract_hook_model_name(event)
    preset_kw = getattr(evaluate_native_policy, "keywords", None)
    preset_now = preset_kw.get("now") if isinstance(preset_kw, dict) else None
    now_utc = preset_now or datetime.now(timezone.utc)
    raw_obs_ev = event.get("nativeUsageObservation")
    obs_now = False
    if (
        isinstance(raw_obs_ev, dict)
        and raw_obs_ev.get("source") in OBSERVATION_SOURCES
        and "observedAtUtc" not in raw_obs_ev
        and "validUntilUtc" not in raw_obs_ev
        and event.get("nativeObservedNow") is not False
    ):
        eval_obs = capture_current_observation(raw_obs_ev, now=now_utc)
        obs_now = True
    else:
        eval_obs = raw_obs_ev
    extra_eval_kw = (
        {"observed_now": True, **({} if preset_now is not None else {"now": now_utc})}
        if obs_now else {}
    )
    policy = evaluate_native_policy(
        eval_obs,
        current_commander=current_owner,
        bounded_work=bounded_work,
        selected_model=sel_model,
        observed_model=obs_model,
        hook_model_name=hook_model,
        repo_root=root,
        **extra_eval_kw,
    )
    model_exec = policy.get("modelExecutionPolicy") or resolve_model_execution_policy(
        selected_model=sel_model,
        observed_model=obs_model,
        hook_model_name=hook_model,
        repo_root=root,
    )
    exec_profile = str(model_exec.get("executionProfile") or EXEC_PROFILE_UNIDENTIFIED)
    is_hydrogen_orch = exec_profile == EXEC_PROFILE_HYDROGEN
    is_neon_dev = exec_profile == EXEC_PROFILE_NEON
    is_carbon_dev = exec_profile == EXEC_PROFILE_CARBON
    is_unidentified = exec_profile == EXEC_PROFILE_UNIDENTIFIED
    switched_policy, prev_profile = _track_model_policy_transition(root, event, conv_id, exec_profile)
    transfer = current_owner == "agy" and policy["recommendedCommander"] == "codex"
    pause_hydrogen = policy["reason"] == "shared_gemini_exhausted"
    if PROVIDER_DENIAL.search(text):
        # A quoted status must neither create a stop nor mask a structured one.
        # Use the same bound journal path as Stop, without publishing a card.
        _try_dot_relay_stop_checkpoint(root, {**event, "lastUserInput": text})
        return {"injectSteps": [{"ephemeralMessage":
                "Do not replay 401/403/429. Keep the original receipt and report the blocked connection to Codex."}]} if invocation == 0 else {}
    if OPT_OUT.search(text):
        return {}
    if (pause_hydrogen or invocation == 0 or event.get("isSessionSwitch") or eval_obs or
            any(event.get(k) for k in ("failureClass", "httpStatus", "terminationReason", "statusCode", "reasonCode"))):
        failure = None
        try:
            import agy_dot_relay as adr
            failure = adr.desktop_failure(event)
            notice = adr.desktop_cycle(root, event, policy=policy, observation=eval_obs, observed_now=obs_now)
            if notice and not transfer and not pause_hydrogen:
                key_hash = hashlib.sha256(notice.encode()).hexdigest()[:24]
                if not _session_once_reserved(root, event, conv_id, "desktop-resume", key_hash):
                    return {"injectSteps": [{"ephemeralMessage": notice}]}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError):
            pass  # A damaged local hint cannot interrupt the native policy or campaign handoff.
        if failure in ("AUTH", "ACCESS", "RATE_LIMIT", "QUOTA"):
            return {"injectSteps": [{"ephemeralMessage":
                    f"{failure}: do not replay. Keep original IDs. Continue only independent work."}]} if invocation == 0 else {}
    hydrogen_mode = policy.get("operatingProfile") == "HYDROGEN_SUBDEALER" and policy["recommendedCommander"] == "codex"
    if transfer or pause_hydrogen:
        if invocation != 0 and not STRICT_UUID_RE.fullmatch(conv_id):
            return {}
        frozen = (
            _auto_freeze_active_agy_campaigns(
                root, event, sel_model, obs_model, conv_id,
                hook_model=hook_model, user_text=user_text or text, manifest=manifest,
                eval_obs=eval_obs, now=now_utc, obs_now=obs_now,
            )
            if transfer else []
        )
        if _session_once_reserved(root, event, conv_id, policy["reason"], prompt_hash):
            return {}
        freeze_note = f"Campaign handoff frozen (AWAITING_ACK: {', '.join(frozen)}). " if frozen else ""
        if hydrogen_mode and not pause_hydrogen:
            message = (
                f"Hydrogen selected ({policy['reason']}; soft 0.25x Antigravity budget=32KB, observed usage first): "
                "switch Codex Desktop to main commander and use Hydrogen selectively as auxiliary sub-dealer, or operate "
                "Hydrogen strictly as Master Orchestrator without heavy direct source edits/reads. "
                "Delegate hard analysis/design/conflicts to SOL 6.2 (<=5) and exploration/impl/tests/docs/verify to "
                f"Devin (<=20); read summary packets only (agy_fleet_sol_packet/agy_turn_cockpit). Keep existing runs, IDs and handoff receipts. {freeze_note}"
            )
        else:
            message = (
                f"Codex Desktop recommended ({policy['reason']}). Keep existing runs and their IDs. "
                f"Send the existing campaign handoff and confirm receipt before creating new work. {freeze_note}"
            )
        return {"injectSteps": [{"ephemeralMessage": message + _native_policy_hint(policy).strip()}]}
    reanchor = _try_checkpoint_reanchor(root, event, stem)
    if reanchor is not None:
        if not (PROVIDER_DENIAL.search(text) or OPT_OUT.search(text)):
            used_b = len(json.dumps(reanchor, ensure_ascii=False).encode("utf-8"))
            dot_step = _compose_dot_relay_pre_step(
                root, event, stem=stem, conv_id=conv_id,
                is_post_compaction=True, context_shortage=True, existing_bytes=used_b,
            )
            if dot_step is not None and isinstance(reanchor.get("injectSteps"), list):
                reanchor = {"injectSteps": [*reanchor["injectSteps"], dot_step]}
        return reanchor
    ultra_direct = (
        current_owner == "agy"
        and policy["recommendedCommander"] == "agy"
        and not is_hydrogen_orch
        and _ultra_all_rounder_active(root, stem, text, event)
    )
    native_lead = current_owner == "agy" and policy["recommendedCommander"] == "agy" and not is_hydrogen_orch
    if ultra_direct:
        effective_budget = MAIN_ORCHESTRATOR_PROMPT_BUDGET_BYTES
    elif hydrogen_mode or is_hydrogen_orch:
        effective_budget = HYDROGEN_SUBDEALER_PROMPT_BUDGET_BYTES
    else:
        effective_budget = PROMPT_BUDGET_BYTES
    mid_turn_hold = (event.get("scopeChanged") is True or event.get("authorityMismatch") is True
                     or event.get("progressLost") is True)
    forced = len(user_text.encode("utf-8")) >= effective_budget or mid_turn_hold

    def _dot_only_response(shortage: bool = False) -> dict:
        d_step = _compose_dot_relay_pre_step(
            root, event, stem=stem, conv_id=conv_id,
            is_post_compaction=False, context_shortage=shortage, existing_bytes=0,
        )
        return {"injectSteps": [d_step]} if d_step is not None else {}

    def _switch_step_if_needed() -> list[dict]:
        if invocation > 0 and switched_policy and prev_profile:
            if is_hydrogen_orch:
                note = (
                    f"[MODEL-POLICY-SWITCH] {prev_profile}->{exec_profile}: supersede prior Carbon policy. "
                    "Minimize Hydrogen direct compute/edits; delegate hard analysis/conflicts to SOL 6.2(<=5), "
                    "impl/test/docs/verify to Devin(<=20), summary packets only."
                )
            elif is_neon_dev:
                note = (
                    f"[MODEL-POLICY-SWITCH] {prev_profile}->{exec_profile}: supersede prior policy. "
                    "Use Neon active planning/dev (128KB budget) + parallel SOL 6.2(<=5) & Devin(<=20); avoid redundant calls."
                )
            elif is_carbon_dev:
                note = (
                    f"[MODEL-POLICY-SWITCH] {prev_profile}->{exec_profile}: supersede prior Hydrogen policy. "
                    "Use Carbon active analysis/dev (128KB budget) + parallel SOL 6.2(<=5) & Devin(<=20); avoid redundant calls."
                )
            else:
                note = (
                    f"[MODEL-POLICY-SWITCH] {prev_profile}->{exec_profile}: model changed; do not inherit prior policy."
                )
            return [{"ephemeralMessage": note}]
        return []

    if forced:
        # Cap static prompt-size warnings at MAX_ADVISORY_YIELD_INVOCATION so long sessions never
        # accumulate 200+ duplicate SYSTEM_MESSAGEs (~100KB bloat in d10); mid-turn holds always fire.
        if not mid_turn_hold and invocation > MAX_ADVISORY_YIELD_INVOCATION:
            return _dot_only_response(shortage=True)
        if native_lead and not mid_turn_hold:
            if invocation != 0 or _session_once_reserved(root, event, conv_id, "native-budget", prompt_hash):
                return _dot_only_response(shortage=True)
            message = (
                "Keep the Antigravity commander and existing assignments. Record the latest directive, source hashes, "
                "results and next check in CAMPAIGN.md or the agy_context_sentinel card. Continue within current scope."
            )
        elif native_lead:
            message = (
                "Pause new assignments while scope, authority or progress is reconciled. Keep current ownership "
                "and original run IDs. Request Codex review or confirm receipt through the existing handoff."
            )
        else:
            message = _yield_message(stem, manifest_exists=manifest_exists)
    elif is_hydrogen_orch:
        if invocation == 0:
            if _session_once_reserved(root, event, conv_id, "hydrogen-orch-init", prompt_hash):
                return _dot_only_response()
            pair_note = " (Orchestrator Hydrogen execution turn)" if model_exec.get("isOrchestratorPair") else ""
            message = (
                f"Hydrogen Master Orchestrator active{pair_note} (32KB context budget): minimize Hydrogen direct "
                "reads/edits/compute; delegate hard analysis, design & conflict resolution to SOL 6.2 (<=5) and "
                "exploration/impl/tests/docs/verify to Devin (<=20). Use compact summary packets only (agy_turn_cockpit, "
                "agy_fleet_sol_packet, agy_batch_slice) instead of full logs/sources."
            )
        elif switched_policy and prev_profile:
            return {"injectSteps": _switch_step_if_needed()}
        else:
            return _dot_only_response()
    elif ultra_direct:
        if invocation != 0 or _session_once_reserved(root, event, conv_id, "ultra-init", prompt_hash):
            sw = _switch_step_if_needed()
            return {"injectSteps": sw} if sw else _dot_only_response()
        sol_override = bool(
            event.get("solCampaignOverride")
            or re.search(r"\bsol(?:\s*6\.2)?(?:\s*thinking(?:\s*세션)?)?\s*(?:(?:x|\*)?\s*5\b|5\s*개)|\b5\s*sol\b", user_text or text, re.I)
        )
        sol_alloc = "campaign override: 5 SOL 6.2" if sol_override else "standing default: 2 SOL 6.2 [1 worker + 1 verifier; campaign<=5]"
        lead_label = "Neon" if is_neon_dev else "Carbon"
        message = (f"Antigravity Main Orchestrator / {lead_label} Active-Dev ({sol_alloc} + <=20 Devin within 28-unit cap): "
                   f"leverage {lead_label} deep analysis/design/dev alongside parallel SOL & Devin without artificial truncation; "
                   "avoid redundant duplicate calls; bind/advance fleets via agy_fleet_launch.")
    elif bounded_work:
        if invocation != 0 or _session_once_reserved(root, event, conv_id, "support-init", prompt_hash):
            sw = _switch_step_if_needed()
            return {"injectSteps": sw} if sw else _dot_only_response()
        message = SUPPORT_MESSAGE
    elif native_lead:
        if invocation != 0 or _session_once_reserved(root, event, conv_id, "native-lead", prompt_hash):
            sw = _switch_step_if_needed()
            return {"injectSteps": sw} if sw else _dot_only_response()
        hydrogen = ("Use Hydrogen for bounded independent work in the official client when available. "
                    if policy["hydrogenAllowed"] else "")
        unid_note = (
            " Runtime model unidentified (policy not guessed; set configs/agy-model-policy.json or AWX_AGY_MODEL_POLICY=neon|carbon|hydrogen)."
            if (is_unidentified and (STRICT_UUID_RE.fullmatch(conv_id) or event.get("strictModelDetection") is True))
            else ""
        )
        lead_name = "Neon" if (is_neon_dev or policy.get("requestedModel") == NEON) else "Carbon"
        message = (
            f"{lead_name} owns new-work coordination. {hydrogen}Before registering work, check campaign:<id> for "
            f"an existing owner or pending handoff. Reuse that wave's manifest. For a new {lead_name} campaign use "
            f"execution_owner=agy, disjoint external assignments and an independent SOL reviewer.{unid_note}"
        )
    elif invocation == yield_invocation:
        if _session_once_reserved(root, event, conv_id, "codex-yield", prompt_hash):
            sw = _switch_step_if_needed()
            return {"injectSteps": sw} if sw else _dot_only_response()
        message = _yield_message(stem, manifest_exists=manifest_exists)
    elif invocation == 0:
        if _session_once_reserved(root, event, conv_id, "default-init", prompt_hash):
            return _dot_only_response()
        if yield_invocation == YIELD_INVOCATION:
            message = ("For tasks needing execution across product scopes, send Codex the Orchestra task/signal, "
                       "objective, evidence and next check. Codex owns assignments and acceptance. "
                       "Bind a reviewed plan once using "
                       "agy_fleet_launch(handoff_only=true, auto_sol_fallback=true, max_sol_fallback=1). "
                       f"Reuse {stem}.fleet-progress.json. Handle small authorized support directly.")
        else:
            message = _low_advisory_message(stem, yield_invocation)
    else:
        sw = _switch_step_if_needed()
        return {"injectSteps": sw} if sw else _dot_only_response()
    if invocation == 0:
        message += _native_policy_hint(policy)
    steps: list[dict] = [{"ephemeralMessage": message}]
    if invocation == 0 and STRICT_UUID_RE.fullmatch(str(event.get("conversationId") or "").strip()):
        try:
            import awx_auto_trigger_engine as ate
            trig = ate.evaluate_trigger(
                user_text or text, root=root, client="agy", check_env=False, model_profile=exec_profile,
            )
            hint = str(trig.get("hookHint") or "").strip()
            if hint and trig.get("scenarios"):
                cand = {"systemMessage": {"systemMessage": hint}}
                if len(json.dumps(cand, ensure_ascii=False).encode("utf-8")) < 499:
                    steps.append(cand)
        except Exception:
            pass
    if invocation == 0 and (
        STRICT_UUID_RE.fullmatch(str(event.get("conversationId") or "").strip())
        or event.get("enableGuardrail") is True
    ):
        try:
            import conditional_change_guardrail as ccg
            g_hint = ccg.evaluate_hook_guardrail(user_text or text, root=root, client="agy", max_bytes=420)
            if g_hint:
                g_step = {"systemMessage": {"systemMessage": g_hint}}
                if len(json.dumps(g_step, ensure_ascii=False).encode("utf-8")) < 499:
                    steps.append(g_step)
        except Exception:
            pass
    dot_extra = _compose_dot_relay_pre_step(
        root, event, stem=stem, conv_id=conv_id,
        is_post_compaction=False, context_shortage=forced,
        existing_bytes=len(json.dumps(steps, ensure_ascii=False).encode("utf-8")),
    )
    if dot_extra is not None:
        steps.append(dot_extra)
    return {"injectSteps": steps}


def build_session_banner(root: Path = ROOT, event: dict | None = None) -> str:
    sel_model: str | None = None
    obs_model: str | None = None
    hook_model: str | None = None
    if isinstance(event, dict):
        sel_model, obs_model = _resolve_session_model_signals(root, event, str(event.get("lastUserInput") or ""))
        hook_model = _extract_hook_model_name(event)
    model_exec = resolve_model_execution_policy(
        selected_model=sel_model,
        observed_model=obs_model,
        hook_model_name=hook_model,
        repo_root=root,
    )
    prof = model_exec.get("executionProfile")
    if prof == EXEC_PROFILE_HYDROGEN:
        header = "[AGY-FLEET] Low-token Hydrogen orchestrator active: use MCP `agy_fleet` + `devin_sub`."
        tail = "Hydrogen policy: delegate hard analysis to SOL 6.2(<=5) & work to Devin(<=20); summary packets only."
    elif prof == EXEC_PROFILE_NEON:
        header = "[AGY-FLEET] Neon active-dev orchestrator ready: use MCP `agy_fleet` + `devin_sub`."
        tail = "Neon policy: active planning/dev + parallel SOL 6.2(<=5) & Devin(<=20); avoid redundant calls."
    elif prof == EXEC_PROFILE_CARBON:
        header = "[AGY-FLEET] Carbon active-dev orchestrator ready: use MCP `agy_fleet` + `devin_sub`."
        tail = "Carbon policy: deep analysis/dev active + parallel SOL 6.2(<=5) & Devin(<=20); avoid redundant calls."
    else:
        header = "[AGY-FLEET] Low-token conductor active: use MCP `agy_fleet` + `devin_sub`."
        tail = "Model-aware policy (Neon/Carbon=active-dev, Hydrogen=orchestrator; set configs/agy-model-policy.json if undetected)."

    parts: list[str] = [header]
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

    parts.append(tail)
    return " ".join(parts)[:580]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    raw = sys.stdin.buffer.read(1024 * 1024 + 1) if not sys.stdin.isatty() else b""
    if args == ["--register-stop"]:
        if raw and len(raw) <= 1024 * 1024:
            try:
                stop_ev = json.loads(raw)
                if isinstance(stop_ev, dict):
                    register_demo1_conversation_mark(ROOT, stop_ev)
                    _try_dot_relay_stop_checkpoint(ROOT, stop_ev)
            except (OSError, TypeError, ValueError):
                pass
        sys.stdout.write("{}")
        return 0
    if args == ["--managed-pre"]:
        try:
            event = json.loads(raw) if len(raw) <= 1024 * 1024 else None
            if isinstance(event, dict) and _cli_prehook_duplicate(ROOT, event):
                result = {}
            else:
                result = managed_pre(ROOT, event) if isinstance(event, dict) else {}
        except (OSError, TypeError, ValueError):
            result = {}
        sys.stdout.write(json.dumps(result, ensure_ascii=True))
        return 0
    start_ev: dict | None = None
    if raw and len(raw) <= 1024 * 1024:
        try:
            parsed_ev = json.loads(raw)
            if isinstance(parsed_ev, dict):
                start_ev = parsed_ev
                register_demo1_conversation_mark(ROOT, parsed_ev)
        except (OSError, TypeError, ValueError):
            pass
    msg = build_session_banner(ROOT, event=start_ev)
    out = {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
