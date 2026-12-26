"""Count patterns in recent, locally registered Antigravity Desktop transcripts."""

from __future__ import annotations

import argparse
from collections import deque
import hashlib
import heapq
import io
import json
import os
from pathlib import Path
import re
import stat
import time

try:
    from .session_evidence_cache import AnalysisCache, CACHE_DIR, merge_counts, tool_outcomes
except ImportError:
    from session_evidence_cache import AnalysisCache, CACHE_DIR, merge_counts, tool_outcomes


DEFAULT_MARKS = Path.home() / "grokbot-tools/toolkit-targeter/state/agy-desktop-workspaces"
BRAIN_PATH = Path(".gemini", "antigravity", "brain")
TRANSCRIPT_PATH = Path(".system_generated", "logs", "transcript.jsonl")
UUID_NAME = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
MARK_NAME = re.compile(rf"({UUID_NAME})(?:\.json|\.mark)?", re.I)
TURN_TICKET_NAME = re.compile(rf"{UUID_NAME}(?:\.\d+)?\.turn", re.I)
UUID_DIR_NAME = re.compile(UUID_NAME, re.I)
USER_REQUEST = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
TOOL_NAMES = (
    "ask_question", "browser_subagent", "call_mcp_tool", "define_subagent", "edit_file",
    "enter_plan_mode", "exit_plan_mode", "find_by_name", "finish", "grep_search",
    "invoke_subagent", "list_dir", "list_plugin_accounts", "list_resources",
    "manage_subagents", "manage_task", "read_file", "read_resource",
    "read_url_content", "replace_file_content", "run_command", "run_workflow",
    "schedule", "search_marketplace", "search_web", "send_message", "swarm",
    "update_focus", "update_steps", "view_file", "webview_browser", "write_file",
    "write_to_file",
)
COMMAND_FAMILIES = ("agy", "codex", "devin", "get-childitem", "git", "gradle", "gradlew", "node",
                    "powershell", "pwsh", "pytest", "python", "rg")
COMMAND_MENTION = re.compile(
    rf"(?<![\w.-])({'|'.join(COMMAND_FAMILIES)})(?:\.(?:exe|bat|cmd))?(?![\w.-])", re.I
)
REPEATED_TOOLS = ("read_file", "run_command")
USAGE_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens")
# Categories are independent: a request may count in more than one.
CATEGORIES = {
    "source_test": re.compile(r"\b(code|source|patch|bug|build|tests?|debug|refactor)\b|코드|소스|수정|테스트|빌드|디버깅", re.I),
    "documents_design": re.compile(r"\b(docs?|documents?|design|spec|proposal|readme)\b|문서|설계|지시서|초안", re.I),
    "fresh_web": re.compile(r"\b(latest|current|today|web|search|look up|release date)\b|최신|오늘|웹\s*검색|검색", re.I),
    "account_continuation": re.compile(r"\b(accounts?|sign[ -]?in|login|resume|continue|handoff|sessions?)\b|계정|로그인|세션|이어|재개|인계", re.I),
}
COUNTERS = (
    "marks_unavailable", "brain_unavailable", "registered", "transcripts_unavailable",
    "eligible", "selected", "read", "read_errors", "bytes_read", "files_cut",
    "cut_records", "invalid_records", "user_steps",
    "checkpoint_records", "system_message_records", "system_message_bytes",
    "ephemeral_message_records", "hook_contradiction_records",
)
HOOK_YIELD_CONTRADICTION_RE = re.compile(r"\byield\s+to\s+Codex\b|\bhandoff_only\s*=\s*true\b", re.I)
ORCHESTRATOR_INTENT_RE = re.compile(
    r"Antigravity.{0,120}(?:지휘|오케스트레이터|직접\s*연구)|SOL\s*6\.[12].{0,80}(?:Devin|데빈)", re.I,
)


class PrivateParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse normally echoes the supplied argument (which can be a path).
        self.exit(2, "Invalid arguments. Use --help.\n")


def directory(path: Path) -> Path:
    """Check each path component without resolving links or junctions."""
    path = Path(os.path.abspath(path))
    for part in (*reversed(path.parents), path):
        if not stat.S_ISDIR(plain_stat(part).st_mode):
            raise OSError
    return path


def plain_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise OSError
    return info


def registrations(marks: Path, coverage: dict | None = None):
    seen = set()
    with os.scandir(directory(marks)) as entries:
        for entry in entries:
            match = MARK_NAME.fullmatch(entry.name)
            turn_ticket = TURN_TICKET_NAME.fullmatch(entry.name)
            if not match and not turn_ticket:
                continue
            try:
                if not stat.S_ISREG(plain_stat(Path(entry.path)).st_mode):
                    continue
            except OSError:
                continue
            if turn_ticket:
                if coverage is not None:
                    coverage["turnTicketFiles"] += 1
                continue
            if coverage is not None:
                coverage["markFiles"] += 1
            conversation = match[1].lower()
            if conversation not in seen:
                seen.add(conversation)
                yield conversation


def transcript_stat(brain: Path, conversation: str) -> tuple[Path, os.stat_result]:
    path = brain / conversation / TRANSCRIPT_PATH
    directory(path.parent)
    info = plain_stat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError
    return path, info


def empty_coverage() -> dict:
    return {
        "brainUuidDirs": 0,
        "brainDirsWithTranscript": 0,
        "brainRecentTranscripts": 0,
        "markFiles": 0,
        "turnTicketFiles": 0,
    }


def brain_coverage(brain: Path | None, cutoff_ns: int) -> dict:
    coverage = empty_coverage()
    if brain is None:
        return coverage
    try:
        with os.scandir(directory(brain)) as entries:
            for entry in entries:
                if not UUID_DIR_NAME.fullmatch(entry.name):
                    continue
                try:
                    if not stat.S_ISDIR(plain_stat(Path(entry.path)).st_mode):
                        continue
                except OSError:
                    continue
                coverage["brainUuidDirs"] += 1
                try:
                    _path, info = transcript_stat(brain, entry.name)
                except OSError:
                    continue
                coverage["brainDirsWithTranscript"] += 1
                if info.st_mtime_ns >= cutoff_ns:
                    coverage["brainRecentTranscripts"] += 1
    except OSError:
        pass
    return coverage


def eligible_files(marks: Path, brain: Path | None, cutoff_ns: int, counts: dict, coverage: dict | None = None):
    try:
        for conversation in registrations(marks, coverage):
            counts["registered"] += 1
            if brain is None:
                continue
            try:
                path, info = transcript_stat(brain, conversation)
            except OSError:
                counts["transcripts_unavailable"] += 1
                continue
            if info.st_mtime_ns >= cutoff_ns:
                counts["eligible"] += 1
                yield info.st_mtime_ns, conversation, path, info
    except OSError:
        counts["marks_unavailable"] = 1


def user_text(content: object) -> str:
    if isinstance(content, dict):
        parts = content.get("parts")
        content = parts if isinstance(parts, list) else [content]
    if isinstance(content, list):
        content = " ".join(
            part["text"] for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    if not isinstance(content, str):
        return ""
    body = USER_REQUEST.search(content)
    return body.group(1) if body else content


def count_tools(calls: object, counts: dict, seen: set[tuple[str, bytes]]) -> list[str]:
    """Count declarations and retain their positional categories for step matching."""
    if not isinstance(calls, list):
        return []
    declared = []
    for call in calls:
        name = (call.get("name") or call.get("function_name") or call.get("tool_name")
                if isinstance(call, dict) else None)
        if not isinstance(name, str) or not name:
            counts["other_tool_calls"]["missing_name"] += 1
            declared.append("missing_name")
            continue
        if name not in TOOL_NAMES:
            category = "mcp_prefixed" if name.startswith("mcp_") else "unclassified"
            counts["other_tool_calls"][category] += 1
            declared.append(category)
            continue
        counts["tool_calls"][name] += 1
        declared.append(name)
        args = call.get("args") or call.get("arguments")
        if name not in REPEATED_TOOLS or not isinstance(args, dict) or not args:
            continue
        command = args.get("CommandLine") or args.get("command")
        if name == "run_command" and isinstance(command, str):
            for family in {match.group(1).lower() for match in COMMAND_MENTION.finditer(command)}:
                counts["command_mentions"][family] += 1
        try:
            digest = hashlib.sha256(json.dumps(args, sort_keys=True).encode("ascii")).digest()
        except RecursionError:
            continue
        signature = name, digest
        if signature in seen:
            counts["repeated_identical_calls"][name] += 1
        seen.add(signature)
    return declared


def count_tool_step(step: dict, counts: dict, pending: deque[tuple[int, str]]) -> None:
    """Bind only contiguous MODEL/GENERIC steps following their planner declaration."""
    if not pending:
        return
    expected_index, name = pending.popleft()
    index = step.get("step_index")
    if (step.get("type") != "GENERIC" or step.get("source") != "MODEL"
            or type(index) is not int or index != expected_index):
        pending.clear()
        return
    if name != "missing_name":
        status = step.get("status")
        outcome = status.lower() if status in ("DONE", "ERROR", "RUNNING") else "unknown"
        tool = counts["tool_step_statuses"].setdefault(name, {})
        tool[outcome] = tool.get(outcome, 0) + 1


def count_record(line: bytes, counts: dict, seen: set[tuple[str, bytes]],
                 pending: deque[tuple[int, str]], *, segment: dict | None = None,
                 session_state: dict | None = None) -> None:
    if not line.strip():
        return
    try:
        step = json.loads(line.decode("utf-8"))
    except (ValueError, RecursionError):
        counts["invalid_records"] += 1
        pending.clear()
        return
    if not isinstance(step, dict):
        counts["invalid_records"] += 1
        pending.clear()
        return
    line_len = len(line)
    if segment is not None:
        segment["total_bytes"] += line_len
    stype = step.get("type")
    if stype == "CHECKPOINT" and step.get("source") == "SYSTEM" and str(step.get("content") or "").lstrip().startswith("# Resuming from a compaction"):
        counts["checkpoint_records"] += 1
    elif stype == "SYSTEM_MESSAGE":
        counts["system_message_records"] += 1
        counts["system_message_bytes"] += line_len
        if segment is not None:
            segment["sys_bytes"] += line_len
        content_txt = str(step.get("content") or "")
        if session_state is not None:
            if "Ultra all-rounder active" in content_txt or "Carbon Active-Dev" in content_txt:
                session_state["ultra_banner"] = True
            if "Hydrogen selected" in content_txt or "Hydrogen Master Orchestrator" in content_txt or "Hydrogen orchestrator" in content_txt:
                session_state["hydrogen_banner"] = True
            if session_state.get("orchestrator_intent") and HOOK_YIELD_CONTRADICTION_RE.search(content_txt):
                counts["hook_contradiction_records"] += 1
    elif stype == "EPHEMERAL_MESSAGE":
        counts["ephemeral_message_records"] += 1
        content_txt = str(step.get("content") or "")
        if session_state is not None:
            if "Ultra all-rounder active" in content_txt or "Carbon Active-Dev" in content_txt:
                session_state["ultra_banner"] = True
            if "Hydrogen selected" in content_txt or "Hydrogen Master Orchestrator" in content_txt or "Hydrogen orchestrator" in content_txt:
                session_state["hydrogen_banner"] = True
            if session_state.get("orchestrator_intent") and HOOK_YIELD_CONTRADICTION_RE.search(content_txt):
                counts["hook_contradiction_records"] += 1
    if stype == "USER_INPUT" and step.get("source", "USER_EXPLICIT") == "USER_EXPLICIT":
        counts["user_steps"] += 1
        request = user_text(step.get("content"))
        if session_state is not None and ORCHESTRATOR_INTENT_RE.search(request):
            session_state["orchestrator_intent"] = True
        matched = False
        for category, terms in CATEGORIES.items():
            if terms.search(request):
                counts["request_categories"][category] += 1
                matched = True
        if not matched:
            counts["request_categories"]["other"] += 1
    if step.get("status") == "ERROR":
        counts["records_with_error_status"] += 1
        if segment is not None:
            segment["errors"] += 1
    if stype == "PLANNER_RESPONSE":
        usage = counts["planner_usage"]
        usage["records"] += 1
        for field in USAGE_FIELDS:
            value = step.get(field)
            if type(value) is int and value >= 0:
                usage[field]["records"] += 1
                usage[field]["sum"] += value
        raw_model = str(step.get("model") or "").strip().lower()
        if raw_model:
            pmodels = counts["planner_models"].setdefault(
                raw_model,
                {"turns": 0, "input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0, "errors": 0},
            )
            pmodels["turns"] += 1
            for field in USAGE_FIELDS:
                val = step.get(field)
                if type(val) is int and val >= 0:
                    pmodels[field] += val
            if step.get("status") == "ERROR":
                pmodels["errors"] += 1
    count_tool_step(step, counts, pending)
    prev_repeats = counts["repeated_identical_calls"]["read_file"] + counts["repeated_identical_calls"]["run_command"]
    declared = count_tools(step.get("tool_calls"), counts, seen)
    new_repeats = (counts["repeated_identical_calls"]["read_file"] + counts["repeated_identical_calls"]["run_command"]) - prev_repeats
    if segment is not None:
        segment["repeats"] += new_repeats
        segment["comparable_calls"] += sum(1 for d in declared if d in REPEATED_TOOLS)
    if stype == "PLANNER_RESPONSE" and step.get("source") == "MODEL":
        if segment is not None:
            segment["turns"] += 1
        tb = counts["turn_batching"]
        tb["planner_turns"] += 1
        if len(declared) >= 2:
            tb["multi_tool_turns"] += 1
        if len(declared) > tb["max_calls_in_turn"]:
            tb["max_calls_in_turn"] = len(declared)
    index = step.get("step_index")
    if stype == "PLANNER_RESPONSE" and step.get("source") == "MODEL" and type(index) is int:
        pending.extend(enumerate(declared, index + 1))


def read_tail(path: Path, expected: os.stat_result, limit: int, counts: dict) -> None:
    try:
        directory(path.parent)
        current_path = plain_stat(path)
        if not os.path.samestat(expected, current_path) or not stat.S_ISREG(current_path.st_mode):
            raise OSError
        with path.open("rb", buffering=0) as transcript:
            current = os.fstat(transcript.fileno())
            if not os.path.samestat(expected, current) or current.st_nlink != 1:
                raise OSError
            amount = min(current.st_size, limit)
            cut = current.st_size > amount
            transcript.seek(current.st_size - amount)
            data = transcript.read(amount)
            counts["bytes_read"] += len(data)
            if len(data) != amount:
                raise OSError
    except OSError:
        counts["read_errors"] += 1
        return

    counts["read"] += 1
    if cut:
        counts["files_cut"] += 1
        # Use the first byte of the budget as the boundary probe. A leading
        # incomplete record never goes to the JSON parser.
        newline = data.find(b"\n")
        if newline != 0:
            counts["cut_records"] += 1
        data = data[newline + 1:] if newline >= 0 else b""
    seen: set[tuple[str, bytes]] = set()
    pending: deque[tuple[int, str]] = deque()
    raw_lines = [ln for ln in io.BytesIO(data) if ln.strip()]
    n_lines = len(raw_lines)
    q1 = max(1, n_lines // 3)
    q2 = max(2, (2 * n_lines) // 3)
    seg_early = counts["segment_drift"]["early"]
    seg_late = counts["segment_drift"]["late"]
    session_state = {"orchestrator_intent": False, "ultra_banner": False, "hydrogen_banner": False}
    for idx, line in enumerate(raw_lines):
        seg = seg_early if idx < q1 else (seg_late if idx >= q2 else None)
        count_record(line, counts, seen, pending, segment=seg, session_state=session_state)
    pmodels = counts["planner_models"]
    has_n = any("neon" in m for m in pmodels)
    has_c = any("carbon" in m for m in pmodels)
    has_h = any("hydrogen" in m for m in pmodels)
    if has_n and has_c:
        bucket_name = "mixed_multi_planner"
    elif has_n and has_h:
        bucket_name = "mixed_neon_hydrogen"
    elif has_n:
        bucket_name = "neon_only"
    elif has_c and has_h:
        bucket_name = "mixed_carbon_hydrogen"
    elif has_c:
        bucket_name = "carbon_only"
    elif has_h:
        bucket_name = "hydrogen_only"
    else:
        bucket_name = "other"
    direct_n = sum(counts["tool_calls"].get(t, 0) for t in ("read_file", "edit_file", "write_file", "run_command"))
    mcp_n = counts["tool_calls"].get("call_mcp_tool", 0) + counts["other_tool_calls"].get("mcp_prefixed", 0)
    rep_n = sum(counts["repeated_identical_calls"].values())
    b_row = counts["session_model_profiles"][bucket_name]
    b_row["sessions"] += 1
    b_row["plannerTurns"] += counts["turn_batching"]["planner_turns"]
    b_row["directToolCalls"] += direct_n
    b_row["mcpCalls"] += mcp_n
    b_row["repeatedIdenticalCalls"] += rep_n
    b_row["inputTokens"] += counts["planner_usage"]["input_tokens"]["sum"]
    b_row["outputTokens"] += counts["planner_usage"]["output_tokens"]["sum"]
    b_row["cacheReadTokens"] += counts["planner_usage"]["cache_read_tokens"]["sum"]
    if session_state["ultra_banner"]:
        b_row["ultraBannerSessions"] += 1
        if bucket_name == "hydrogen_only":
            b_row["policyMisalignmentSessions"] += 1
    if session_state["hydrogen_banner"]:
        b_row["hydrogenBannerSessions"] += 1


def _empty_segment() -> dict:
    return {"turns": 0, "repeats": 0, "comparable_calls": 0, "errors": 0, "sys_bytes": 0, "total_bytes": 0}


def _empty_model_profile_bucket() -> dict:
    return {
        "sessions": 0,
        "plannerTurns": 0,
        "directToolCalls": 0,
        "mcpCalls": 0,
        "repeatedIdenticalCalls": 0,
        "inputTokens": 0,
        "outputTokens": 0,
        "cacheReadTokens": 0,
        "ultraBannerSessions": 0,
        "hydrogenBannerSessions": 0,
        "policyMisalignmentSessions": 0,
    }


def empty_counts() -> dict:
    counts = dict.fromkeys(COUNTERS, 0)
    counts["tool_calls"] = dict.fromkeys(TOOL_NAMES, 0)
    counts["other_tool_calls"] = dict.fromkeys(("mcp_prefixed", "unclassified", "missing_name"), 0)
    counts["tool_step_statuses"] = {}
    counts["repeated_identical_calls"] = dict.fromkeys(REPEATED_TOOLS, 0)
    counts["command_mentions"] = dict.fromkeys(COMMAND_FAMILIES, 0)
    counts["records_with_error_status"] = 0
    counts["planner_usage"] = {"records": 0, **{field: {"sum": 0, "records": 0}
                                               for field in USAGE_FIELDS}}
    counts["turn_batching"] = {"planner_turns": 0, "multi_tool_turns": 0, "max_calls_in_turn": 0}
    counts["request_categories"] = dict.fromkeys((*CATEGORIES, "other"), 0)
    counts["segment_drift"] = {"early": _empty_segment(), "late": _empty_segment()}
    counts["planner_models"] = {}
    counts["session_model_profiles"] = {
        k: _empty_model_profile_bucket()
        for k in (
            "neon_only",
            "mixed_neon_hydrogen",
            "carbon_only",
            "hydrogen_only",
            "mixed_carbon_hydrogen",
            "mixed_multi_planner",
            "other",
        )
    }
    return counts


def _transcript_counts(path, info, max_bytes):
    counts = empty_counts()
    read_tail(path, info, max_bytes, counts)
    return counts if counts["read"] else None


def aggregate(marks: Path, days: int, max_files: int, max_bytes: int, cache_dir=None) -> dict:
    counts = empty_counts()
    revision = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    cache = AnalysisCache(cache_dir, "antigravity", revision, max_bytes, byte_field="bytes_read")
    cutoff_ns = time.time_ns() - days * 86_400_000_000_000
    try:
        brain = directory(Path.home() / BRAIN_PATH)
    except (OSError, RuntimeError):
        brain = None
        counts["brain_unavailable"] = 1
    coverage = brain_coverage(brain, cutoff_ns)
    selected = heapq.nlargest(
        max_files, eligible_files(marks, brain, cutoff_ns, counts, coverage), key=lambda row: row[:2]
    )
    counts["selected"] = len(selected)
    for _, _, path, info in selected:
        row = cache.collect(path, info, lambda file: _transcript_counts(file, info, max_bytes))
        if row is None:
            counts["read_errors"] += 1
        else:
            merge_counts(counts, row)
    declared = sum(counts["tool_calls"].values()) + sum(counts["other_tool_calls"].values())
    statuses = tuple(counts["tool_step_statuses"].values())
    matched = sum(sum(row.values()) for row in statuses)
    done_total = sum(row.get("done", 0) for row in statuses)
    err_total = sum(row.get("error", 0) for row in statuses)
    counts["tool_declarations_without_step"] = declared - matched
    counts["toolOutcomes"] = tool_outcomes(declared, done_total, err_total)
    counts.update(coverage)
    counts["validRegisteredConversations"] = counts["registered"]
    counts["unregisteredRecentTranscriptsUpperBound"] = max(
        0, counts["brainRecentTranscripts"] - counts["eligible"]
    )
    counts["projectRelevantUnregistered"] = "unknown-not-inspected"
    p_in = counts["planner_usage"]["input_tokens"]["sum"]
    p_cache = counts["planner_usage"]["cache_read_tokens"]["sum"]
    p_turns = counts["turn_batching"]["planner_turns"]
    u_steps = counts["user_steps"]
    seg_e = counts["segment_drift"]["early"]
    seg_l = counts["segment_drift"]["late"]
    early_rep = round(seg_e["repeats"] / seg_e["comparable_calls"], 4) if seg_e["comparable_calls"] > 0 else None
    late_rep = round(seg_l["repeats"] / seg_l["comparable_calls"], 4) if seg_l["comparable_calls"] > 0 else None
    early_err = round(seg_e["errors"] / seg_e["turns"], 4) if seg_e["turns"] > 0 else None
    late_err = round(seg_l["errors"] / seg_l["turns"], 4) if seg_l["turns"] > 0 else None
    counts["enduranceKpis"] = {
        "confirmedDoneOverDeclaredRate": round(done_total / declared, 4) if declared > 0 else None,
        "multiToolTurnShare": round(counts["turn_batching"]["multi_tool_turns"] / p_turns, 4) if p_turns > 0 else None,
        "cacheShareOverInputPlusCache": round(p_cache / (p_cache + p_in), 4) if (p_cache + p_in) > 0 else None,
        "observedTurnsPerUserStep": round(p_turns / u_steps, 2) if u_steps > 0 else None,
        "tailCutBiasPresent": counts["files_cut"] > 0,
        "registeredRecentShare": (
            round(counts["eligible"] / counts["brainRecentTranscripts"], 4)
            if counts["brainRecentTranscripts"] > 0 else None
        ),
        "checkpointCompactions": counts["checkpoint_records"],
        "systemMessageByteShare": (
            round(counts["system_message_bytes"] / counts["bytes_read"], 4)
            if counts["bytes_read"] > 0 else None
        ),
        "hookContradictionCount": counts["hook_contradiction_records"],
        "earlyRepeatRate": early_rep,
        "lateRepeatRate": late_rep,
        "repeatDriftRatio": round(late_rep / early_rep, 4) if (early_rep and late_rep is not None and early_rep > 0) else None,
        "earlyErrorRate": early_err,
        "lateErrorRate": late_err,
        "errorDriftRatio": round(late_err / early_err, 4) if (early_err and late_err is not None and early_err > 0) else None,
    }
    counts["window"] = {"days": days, "maxFiles": max_files, "tailBytesPerFile": max_bytes,
                        "selectionBasis": "transcript-mtime"}
    breakdown = {}
    for bucket_name, row in (counts.get("session_model_profiles") or {}).items():
        sess = row.get("sessions", 0)
        direct_n = row.get("directToolCalls", 0)
        mcp_n = row.get("mcpCalls", 0)
        breakdown[bucket_name] = {
            **row,
            "directToMcpRatio": round(direct_n / max(1, mcp_n), 2) if sess > 0 else None,
            "avgDirectPerSession": round(direct_n / sess, 2) if sess > 0 else None,
            "avgMcpPerSession": round(mcp_n / sess, 2) if sess > 0 else None,
            "providerSubscriptionQuotaDeduction": "NOT_OBSERVED",
        }
    counts["modelExecutionBreakdown"] = breakdown
    counts["analysisExecution"] = cache.report()
    return counts


def reconcile_demo1_marks(
    marks: Path,
    brain: Path | None,
    cutoff_ns: int,
    repo_root: Path | None = None,
) -> dict[str, int]:
    """Safely create empty <uuid>.mark files for recent transcripts verified to anchor demo-1 workspace root."""
    out = {"scanned": 0, "newlyRegistered": 0}
    if brain is None:
        return out
    canon_root = (repo_root or Path(__file__).resolve().parents[1]).resolve()
    needle_fwd = canon_root.as_posix().lower().encode("utf-8")
    needle_bak = str(canon_root).lower().replace("\\", "\\\\").encode("utf-8")
    needle_raw = str(canon_root).lower().encode("utf-8")
    try:
        marks_dir = directory(marks)
    except OSError:
        marks.mkdir(parents=True, exist_ok=True)
        marks_dir = directory(marks)
    existing = set(registrations(marks_dir))
    try:
        with os.scandir(directory(brain)) as entries:
            for entry in entries:
                conv = entry.name.lower()
                if not UUID_DIR_NAME.fullmatch(conv) or conv in existing:
                    continue
                try:
                    tpath, info = transcript_stat(brain, conv)
                except OSError:
                    continue
                if info.st_mtime_ns < cutoff_ns:
                    continue
                out["scanned"] += 1
                try:
                    with tpath.open("rb") as fh:
                        head_chunk = fh.read(65536).lower()
                except OSError:
                    continue
                if any(n in head_chunk for n in (needle_fwd, needle_bak, needle_raw)):
                    mark_file = marks_dir / f"{conv}.mark"
                    try:
                        fd = os.open(str(mark_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                        os.close(fd)
                        out["newlyRegistered"] += 1
                    except OSError:
                        continue
    except OSError:
        pass
    return out


def main() -> int:
    parser = PrivateParser(
        prog="agy_desktop_session_patterns.py",
        description="Read only registered Desktop transcripts and emit one JSON object of counts.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--marks-dir", type=Path, default=DEFAULT_MARKS,
        help="demo-1 registration directory (default: managed Desktop intake markers); "
        "one regular marker per conversation, named by its UUID, optionally with .json or .mark",
    )
    parser.add_argument("--days", type=int, default=7, help="age by transcript mtime (1-365 days)")
    parser.add_argument("--max-files", type=int, default=24, help="newest eligible files (1-200)")
    parser.add_argument(
        "--max-bytes-per-file", type=int, default=524288,
        help="tail byte limit per selected file (1-8388608)",
    )
    parser.add_argument(
        "--reconcile-demo1-marks", action="store_true",
        help="register empty .mark files for recent transcripts verified to belong to this demo-1 root",
    )
    cache_options = parser.add_mutually_exclusive_group()
    cache_options.add_argument("--incremental", action="store_true", help="reuse bounded local aggregate cache")
    cache_options.add_argument("--cache-dir", type=Path, help="use a separate aggregate cache directory")
    args = parser.parse_args()
    if not (1 <= args.days <= 365 and 1 <= args.max_files <= 200 and
            1 <= args.max_bytes_per_file <= 8388608):
        parser.error("out of range")
    if args.reconcile_demo1_marks:
        cutoff_ns = time.time_ns() - args.days * 86400 * 1_000_000_000
        reconcile_demo1_marks(args.marks_dir, Path.home() / BRAIN_PATH, cutoff_ns)
    cache_dir = CACHE_DIR if args.incremental else args.cache_dir
    print(json.dumps(aggregate(args.marks_dir, args.days, args.max_files, args.max_bytes_per_file, cache_dir)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
