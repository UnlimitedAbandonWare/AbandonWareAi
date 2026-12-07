"""Emit bounded Antigravity fleet instructions at startup and managed turns."""
from __future__ import annotations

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
from agy_native_policy import CARBON, HYDROGEN, evaluate_native_policy  # noqa: E402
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
    r"fleet|delegate|dispatch)\b|\b(?:rewrite|refactor|rebuild)\b.{0,25}\b(?:all|every|entire|multiple)\b|"
    r"\b(?:main[\\/](?:java|resources)|src[\\/]test[\\/]java)[\\/]|"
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
    r"\bAntigravity\s+Desktop.{0,180}(?:지휘서|지시서|Carbon\s*(?:지휘|중심)|주력\s*지휘\s*모델|직접\s*(?:연구|설계|적용|검증|지휘))|"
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
    "carbon-commander", "agy-carbon",
    "agy-main", "agy-01", "agy-02", "agy-03", "agy-04", "agy-05",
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
    return dedupe_hook_fire(root, "agy-cli-pre", conv, f"{inv}:{p_hash}", ttl_sec=ttl_sec, now_fn=now_fn)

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
    t_path = Path(t_raw) if t_raw else (Path.home() / ".gemini" / "antigravity" / "brain" / conv_id.lower() / ".system_generated" / "logs" / "transcript.jsonl")
    if not _plain_regular_or_dir(t_path, False):
        return False
    once_dir = root / "var" / "agy-hook-dedupe" / "session-once"
    lock_store = coord.Store(once_dir / ".lock")
    rec_path = once_dir / f"{conv_id.lower()}.json"
    token = f"{slot}:{prompt_hash}"
    try:
        with lock_store.mutex():
            doc = json.loads(rec_path.read_text(encoding="utf-8")) if rec_path.is_file() else {"seen": []}
            seen = list(doc.get("seen") or []) if isinstance(doc, dict) else []
            if token in seen:
                return True
            seen.append(token)
            rec_path.parent.mkdir(parents=True, exist_ok=True)
            rec_path.write_text(json.dumps({"seen": seen[-64:]}, ensure_ascii=True), encoding="utf-8")
            return False
    except Exception:
        return False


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


def _native_policy_hint(policy: dict) -> str:
    model = {CARBON: "Carbon", HYDROGEN: "Hydrogen"}.get(policy["requestedModel"], "Codex Desktop")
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
    policy = evaluate_native_policy(
        event.get("nativeUsageObservation"), current_commander=current_owner, bounded_work=bounded_work,
    )
    transfer = current_owner == "agy" and policy["recommendedCommander"] == "codex"
    pause_hydrogen = policy["reason"] == "shared_gemini_exhausted"
    if (transfer or pause_hydrogen) and not (PROVIDER_DENIAL.search(text) or OPT_OUT.search(text)):
        if invocation != 0 and not STRICT_UUID_RE.fullmatch(conv_id):
            return {}
        if _session_once_reserved(root, event, conv_id, policy["reason"], prompt_hash):
            return {}
        message = (
            f"Codex Desktop recommended ({policy['reason']}). Keep existing runs and their IDs. "
            "Send the existing campaign handoff and confirm receipt before creating new work. "
        )
        return {"injectSteps": [{"ephemeralMessage": message + _native_policy_hint(policy).strip()}]}
    reanchor = _try_checkpoint_reanchor(root, event, stem)
    if reanchor is not None:
        return reanchor
    if PROVIDER_DENIAL.search(text):
        if invocation != 0:
            return {}
        return {"injectSteps": [{"ephemeralMessage":
                "Do not replay 401/403/429. Keep the original receipt and report the blocked connection to Codex."}]}
    if OPT_OUT.search(text):
        return {}
    ultra_direct = current_owner == "agy" and _ultra_all_rounder_active(root, stem, text, event)
    native_lead = current_owner == "agy"
    effective_budget = MAIN_ORCHESTRATOR_PROMPT_BUDGET_BYTES if ultra_direct else PROMPT_BUDGET_BYTES
    mid_turn_hold = (event.get("scopeChanged") is True or event.get("authorityMismatch") is True
                     or event.get("progressLost") is True)
    forced = len(user_text.encode("utf-8")) >= effective_budget or mid_turn_hold
    if forced:
        # Cap static prompt-size warnings at MAX_ADVISORY_YIELD_INVOCATION so long sessions never
        # accumulate 200+ duplicate SYSTEM_MESSAGEs (~100KB bloat in d10); mid-turn holds always fire.
        if not mid_turn_hold and invocation > MAX_ADVISORY_YIELD_INVOCATION:
            return {}
        if native_lead and not mid_turn_hold:
            if invocation != 0 or _session_once_reserved(root, event, conv_id, "native-budget", prompt_hash):
                return {}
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
    elif bounded_work:
        if invocation != 0 or _session_once_reserved(root, event, conv_id, "support-init", prompt_hash):
            return {}
        message = SUPPORT_MESSAGE
    elif ultra_direct:
        if invocation != 0 or _session_once_reserved(root, event, conv_id, "ultra-init", prompt_hash):
            return {}
        message = ("Antigravity Main Orchestrator / Ultra all-rounder active (3 commanders + 5 SOL 6.2 + <=20 Devin within 28-unit cap): "
                   "drive continuous multi-wave patches under scoped lease, absorb Codex sub-dealer deltas, or bind/advance fleets via agy_fleet_launch.")
    elif native_lead:
        if invocation != 0 or _session_once_reserved(root, event, conv_id, "native-lead", prompt_hash):
            return {}
        hydrogen = ("Use Hydrogen for bounded independent work in the official client when available. "
                    if policy["hydrogenAllowed"] else "")
        message = (
            f"Carbon owns new-work coordination. {hydrogen}Before registering work, check campaign:<id> for "
            "an existing owner or pending handoff. Reuse that wave's manifest. For a new Carbon campaign use "
            "execution_owner=agy, disjoint external assignments and an independent SOL reviewer."
        )
    elif invocation == yield_invocation:
        if _session_once_reserved(root, event, conv_id, "codex-yield", prompt_hash):
            return {}
        message = _yield_message(stem, manifest_exists=manifest_exists)
    elif invocation == 0:
        if _session_once_reserved(root, event, conv_id, "default-init", prompt_hash):
            return {}
        if yield_invocation == YIELD_INVOCATION:
            message = ("For tasks needing execution across product scopes, send Codex the Orchestra task/signal, "
                       "objective, evidence and next check. Codex owns assignments and acceptance. "
                       "Bind a reviewed plan once using "
                       "agy_fleet_launch(handoff_only=true, auto_sol_fallback=true, max_sol_fallback=2). "
                       f"Reuse {stem}.fleet-progress.json. Handle small authorized support directly.")
        else:
            message = _low_advisory_message(stem, yield_invocation)
    else:
        return {}
    if invocation == 0:
        message += _native_policy_hint(policy)
    steps: list[dict] = [{"ephemeralMessage": message}]
    if invocation == 0 and STRICT_UUID_RE.fullmatch(str(event.get("conversationId") or "").strip()):
        try:
            import awx_auto_trigger_engine as ate
            trig = ate.evaluate_trigger(user_text or text, root=root, client="agy", check_env=False)
            hint = str(trig.get("hookHint") or "").strip()
            if hint and trig.get("scenarios"):
                cand = {"systemMessage": {"systemMessage": hint}}
                if len(json.dumps(cand, ensure_ascii=False).encode("utf-8")) < 499:
                    steps.append(cand)
        except Exception:
            pass
    return {"injectSteps": steps}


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

    parts.append(
        "Use the project native development policy: Carbon planning, Hydrogen scoped work, Codex Desktop handoff."
    )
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
    if raw and len(raw) <= 1024 * 1024:
        try:
            start_ev = json.loads(raw)
            if isinstance(start_ev, dict):
                register_demo1_conversation_mark(ROOT, start_ev)
        except (OSError, TypeError, ValueError):
            pass
    msg = build_session_banner()
    out = {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
