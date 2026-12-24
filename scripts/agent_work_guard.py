#!/usr/bin/env python3
"""agent_work_guard.py — in-session brake for explorer read/retry loops.

Shared verdict. Per-agent hook adapters (docs 2026-09-20):
  Grok  stdin toolName/toolInput; deny via decision=deny (exit 2). Fail-open
        on timeout/crash/malformed. https://docs.x.ai/build/features/hooks
  Codex stdin tool_name/tool_input; shell tool_name is Bash even for
        exec_command. Deny via hookSpecificOutput.permissionDecision=deny
        or legacy decision=block or exit 2+stderr.
        https://developers.openai.com/codex/hooks
  Devin stdin tool_name=exec, tool_input.command; decision=block; exit 2.
        .devin/hooks.v1.json has no outer hooks key.
        https://docs.devin.ai/cli/extensibility/hooks/overview

Does not block: file create, search, outside reads (quarantine), or a path
that exists after a previous missing-file streak. Counts only PostToolUse
failures, keyed by agent+actor+path+cause (not session_id alone).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from awx_paths import resolve as _awx_resolve

SCHEMA = "awx.agent-work-guard.v2"
# repo.root is derived from this checkout or AWX_ROOT, not the registry.
CANONICAL = _awx_resolve("repo.root", registry={})
RETRY_LIMIT = 3
INACCESSIBLE_RETRY_LIMIT = 1
LEDGER_TTL_S = 24 * 3600
LEDGER_MAX = 200
SNIP = 160
HOOK_INPUT_LIMIT = 1024 * 1024

FILE_IN_CMD_RE = re.compile(
    r"(?i)(?:^|[\s'\"(=])((?:main|src|scripts|docs|data|agent-prompts|"
    r"__patch_drop__|\.agents|app|frontend)[/\\][^\s\"'`;,)]+\.[A-Za-z0-9]{1,8})"
)
READ_VERBS = frozenset({
    "get-content", "gc", "get-filehash", "get-item", "select-string",
    "type", "cat", "more", "less",
})
SEARCH_VERBS = frozenset({
    "rg", "grep", "findstr", "test-path", "get-childitem", "dir", "ls",
})
CREATE_VERBS = frozenset({
    "new-item", "set-content", "add-content", "out-file", "ni",
    "mkdir", "md", "copy-item", "move-item",
})
PAGER_VERBS = frozenset({"more", "less"})
REDIRECT_RE = re.compile(r"(?:^|\s)[12]?>>?(?!&)")
INACCESSIBLE_CAUSE = "inaccessible"
INACCESSIBLE_RE = re.compile(
    r"(?im)(?:^\s*HTTP(?:/[\d.]+)?\s+(?:401|403|429)\b"
    r"|^\s*(?:401|403|429)\s+(?:Unauthorized|Forbidden|Too Many Requests)\b"
    r"|\bHTTP\s+Error\s+(?:401|403|429)\b"
    r"|\b(?:401|403|429)\s+(?:Unauthorized|Forbidden|Too Many Requests)\b"
    r"|\b(?:401|403|429)\s+(?:Client\s+Error|Server\s+Error)\s*[:\-–—]?\s*"
    r"(?:Unauthorized|Forbidden|Too Many Requests)\b"
    r"|\bstatus(?:\s+code)?\s*[:=]\s*(?:401|403|429)\b"
    r"|\b(?:error|failed|failure|response|returned|receipt|reason)\s*[:=]?\s*HTTP\s+(?:401|403|429)\b"
    r"|\brate[-_ ]?limit(?:ed)?\s+(?:exceeded|error)\b"
    r"|\bexceeded\s+(?:the\s+|your\s+|a\s+)?rate[-_ ]?limit\b)"
)
EVIDENCE_DELTA_VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/+-]{5,127}$")
EVIDENCE_DELTA_TEXT_RE = re.compile(
    r"(?im)^\s*(?:evidenceDeltaHash|evidence_delta_hash|noveltyDeltaHash|"
    r"novelty_delta_hash|noveltyHash|novelty_hash|deltaHash|evidenceHash)"
    r"\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9_.:/+-]{5,127})\s*$"
)
_SEG_SPLIT_RE = re.compile(r"(?:\|\|?|&&|;|\r?\n)+")
_LEAD_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*\s+")
_WRAPPER_CMD_RE = re.compile(
    r"(?i)^(?:powershell(?:\.exe)?|pwsh(?:\.exe)?|bash|sh|cmd(?:\.exe)?)\s+"
    r"(?:[^;|&\r\n]*?\s)?(?:-(?:c|command)|/[ck])\s+(.+)$"
)


def _segment_heads(cmd: str) -> list[tuple[str, str]]:
    """Extract (normalized_verb, trailing_args) pairs at command position."""
    text = (cmd or "").strip()
    m = _WRAPPER_CMD_RE.match(text)
    if m:
        inner = m.group(1).strip()
        if len(inner) >= 2 and inner[0] in "'\"" and inner[-1] == inner[0]:
            inner = inner[1:-1].strip()
        text = inner
    out = []
    for raw in _SEG_SPLIT_RE.split(text):
        seg = raw.strip()
        while seg:
            nxt = _LEAD_ASSIGN_RE.sub("", seg, count=1)
            if nxt == seg:
                break
            seg = nxt.strip()
        if not seg:
            continue
        if seg.startswith("&"):
            seg = seg[1:].strip()
        hm = COMMAND_HEAD.match(seg)
        if not hm:
            continue
        head = next((g for g in hm.groups() if g), "")
        verb = re.split(r"[/\\]", head)[-1].lower()
        verb = re.sub(r"\.(?:exe|cmd)$", "", verb)
        out.append((verb, seg[hm.end():].strip()))
    return out
MARKERS = (
    ("gradlew.bat", True),
    ("AGENTS.md", True),
    ("settings.gradle.kts", True),
    ("main/java", False),
)

# Official shell tool_name each host puts on stdin (matcher must match this).
AGENT_SHELL_TOOL = {
    "grok": "run_terminal_command",
    "codex": "Bash",
    "devin": "exec",
}

COMMAND_FAMILIES = {
    "python": "python", "python3": "python", "pythonw": "python", "py": "python",
    "node": "node", "npm": "node", "npx": "node",
    "powershell": "powershell", "pwsh": "powershell",
}
COMMAND_HEAD = re.compile(r"""^\s*(?:&\s+)?(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\s;&|]+))(?=\s|$)""")


def declared_command_family(cmd: str) -> str | None:
    """Classify only the leading executable; never persist tokens or infer child execution."""
    if cmd.lstrip().startswith(("'", '"')):
        return None  # A bare quoted PowerShell token can be a string expression.
    match = COMMAND_HEAD.match(cmd)
    if not match:
        return None
    head = re.split(r"[/\\]", next(p for p in match.groups() if p))[-1].lower()
    return COMMAND_FAMILIES.get(re.sub(r"\.(?:exe|cmd)$", "", head))


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def norm_rel(p: str) -> str:
    p = (p or "").strip().strip('"').replace("/", "\\")
    while p.endswith("\\"):
        p = p[:-1]
    if p.lower().startswith("\\\\?\\"):
        p = p[4:]
    return p


def rel_under(root: Path, path: Path):
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("/", "\\")
    except (ValueError, OSError):
        return None


def classify_root(root: Path) -> dict:
    resolved = root.resolve()
    markers = {}
    for name, is_file in MARKERS:
        p = resolved.joinpath(*name.split("/"))
        markers[name] = p.is_file() if is_file else p.is_dir()
    marker_ok = sum(1 for v in markers.values() if v) >= 3
    canonical = CANONICAL.resolve() if CANONICAL.exists() else CANONICAL
    matches = resolved == canonical
    src_child = resolved / "src"
    cls = "other"
    if matches:
        cls = "canonical"
    elif marker_ok:
        cls = "project_root_markers"
    elif src_child.is_dir() and (src_child / "AGENTS.md").is_file():
        cls = "parent_of_src"
    return {
        "resolved": str(resolved),
        "canonical": str(canonical),
        "matchesCanonical": matches,
        "class": cls,
        "markers": markers,
        "next": None if matches or marker_ok else
        "cd to the src folder that contains AGENTS.md and main/java",
    }


def classify_path(root: Path, raw: str) -> dict:
    """Facts only. Intent (read/create/search) decides blocking."""
    root = root.resolve()
    text = norm_rel(raw)
    row = {"input": text[:SNIP], "class": "empty", "exists": False,
           "relative": None, "reason": "", "next": ""}
    if not text:
        row["reason"] = "empty-path"
        return row
    low = text.lower()
    try:
        full = Path(text) if Path(text).is_absolute() else (root / text)
        full = full.resolve()
    except (OSError, ValueError):
        row["class"] = "invalid"
        row["reason"] = "path-invalid"
        return row
    rel = rel_under(root, full)
    row["relative"] = rel
    row["exists"] = full.exists()
    parent = root.parent
    under_parent = rel_under(parent, full) if parent != root else None
    wrong_main = (low.startswith("src\\main\\") or "\\src\\src\\main\\" in low
                  or low.startswith("src\\src\\src\\"))
    if (not row["exists"]) and wrong_main:
        row["class"] = "doubled_src"
        row["reason"] = "doubled-src-prefix"
        row["next"] = "read main/java/... — project root is already ...\\src"
        return row
    if rel is None and under_parent:
        row["class"] = "parent_of_root"
        row["reason"] = "outside-project-root"
        row["next"] = "outside reads are allowed; do not write here without a lease"
        return row
    if rel is None:
        row["class"] = "outside"
        row["reason"] = "outside-root"
        return row
    row["class"] = "exists" if row["exists"] else "missing"
    if not row["exists"]:
        row["reason"] = "path-does-not-exist"
        row["next"] = ("if creating: New-Item/Set-Content under the approved path; "
                       "if reading: list the real file, do not mutate the one-liner")
    return row


def cmd_intent(cmd: str) -> str:
    """Classify command by command-position verbs rather than flag substrings."""
    heads = _segment_heads(cmd)
    create = any(v in CREATE_VERBS for v, _ in heads) or bool(REDIRECT_RE.search(cmd or ""))
    search = any(v in SEARCH_VERBS for v, _ in heads)
    # Downstream bare pagers (`rg ... | more`) filter stdout and do not read files.
    read = any(
        v in READ_VERBS and not (search and v in PAGER_VERBS and not args)
        for v, args in heads
    )
    if create and not read:
        return "create"
    if search and not read:
        return "search"
    if read:
        return "read"
    return "other"


def cause_from_output(text: str) -> str:
    s = text or ""
    if "ParserError" in s:
        return "parser"
    if "Cannot find path" in s or "Could not find a part of the path" in s \
            or "No such file" in s or "ItemNotFoundException" in s \
            or "The system cannot find the path" in s \
            or "The system cannot find the file" in s:
        return "missing"
    if "exec_command failed: CreateProcess" in s \
            or re.search(r"(?i)CreateProcess[^\n]{0,40}(reject|error|fail)", s):
        return "createprocess"
    if INACCESSIBLE_RE.search(s):
        return INACCESSIBLE_CAUSE
    if re.search(r"Exit code:\s*[1-9]", s):
        return "nonzero"
    return ""


def envelope_claims_success(event: dict) -> bool:
    """True when the tool envelope reports no failure. A cause found in the
    output of such a call is a hidden (P11-class) failure: the wrapper said
    completed while the text carries an error signature."""
    tr = event_get(event, "toolResult", "tool_result", "tool_response",
                   "toolResponse")
    if isinstance(tr, dict):
        if tr.get("success") is False:
            return False
        code = tr.get("exit_code", tr.get("exitCode"))
        if code not in (None, 0, "0"):
            return False
    return True


def trace_path(root: Path) -> Path:
    return root / "var" / "agent-work-guard" / "hook-trace.jsonl"


def write_trace(root: Path, row: dict) -> bool:
    """One JSONL line: event, tool name/id, decision, exit, elapsed. No cmd/body."""
    try:
        p = trace_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.is_file() and p.stat().st_size > 262144:
            # Preserve historical evidence; a size limit must not erase it.
            archive = p.with_name(f"hook-trace.rotated-{time.time_ns()}-{os.getpid()}.jsonl")
            try:
                p.rename(archive)
            except FileNotFoundError:
                pass  # Another concurrent writer already rotated this file.
        safe = {
            "at": row.get("at") or utcnow(),
            "phase": row.get("phase") or "",
            "event": (row.get("event") or "")[:40],
            "toolName": (row.get("toolName") or "")[:80],
            "toolUseId": (row.get("toolUseId") or "")[:80],
            "decision": (row.get("decision") or "")[:24],
            "exit": row.get("exit"),
            "elapsedMs": row.get("elapsedMs"),
            "stage": "python",
        }
        if row.get("reasonCode") in ("path-does-not-exist", "doubled-src-prefix",
                                   "same-target-retry", "worker-port-restart-guard"):
            safe["reasonCode"] = row["reasonCode"]
        if re.fullmatch(r"[a-f0-9]{64}", str(row.get("commandHash") or "")):
            safe["commandHash"] = row["commandHash"]
        if row.get("agent") in ("codex", "devin") and row.get("declaredCommandFamily") in COMMAND_FAMILIES.values():
            safe["agent"] = row["agent"]
            safe["declaredCommandFamily"] = row["declaredCommandFamily"]
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(safe, ensure_ascii=True) + "\n")
        return True
    except OSError:
        sys.stderr.write("guard-trace-write-failed\n")
        return False


def summarize_trace(rows):
    """Count paired stages, never add PS and Python elapsed or infer false positives."""
    unique, unidentified = {}, 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        call = row.get("toolUseId")
        if not call:
            unidentified += row.get("phase") == "exit"
            continue
        stage = row.get("stage") or ("ps1" if row.get("wrapper") == "ps1" else "python")
        if stage not in ("python", "ps1") or row.get("phase") not in ("enter", "exit"):
            continue
        event = str(row.get("event") or "").removesuffix(":hidden-fail")
        key = (call, event, stage, row["phase"])
        unique.setdefault(key, row)
    stages, blocked = {}, set()
    for stage in ("python", "ps1"):
        exits = [(key, row) for key, row in unique.items() if key[2:] == (stage, "exit")]
        elapsed = sorted(row["elapsedMs"] for _, row in exits
                         if type(row.get("elapsedMs")) is int and row["elapsedMs"] >= 0)
        missing = sum(key[:3] + ("enter",) not in unique for key, _ in exits)
        missing += sum(key[:3] + ("exit",) not in unique for key in unique if key[2:] == (stage, "enter"))
        stages[stage] = {"N": len(elapsed), "elapsedSumMs": sum(elapsed),
                         "p95Ms": elapsed[(95 * len(elapsed) + 99) // 100 - 1] if elapsed else None,
                         "missingPair": missing}
        blocked.update(key[:2] for key, row in exits if row.get("exit") == 2)
    return {"schemaVersion": "awx.guard-trace-summary.v1", "blockedCalls": len(blocked),
            "true_block": 0, "false_positive": 0, "unknown": len(blocked),
            "classificationBasis": "contemporaneous-rule-and-same-request-result-required",
            "stages": stages, "unpairedUnidentifiedRows": unidentified}


def ledger_path(root: Path, override=None) -> Path:
    if override:
        return Path(override)
    env = os.environ.get("AWX_WORK_GUARD_LEDGER")
    if env:
        return Path(env)
    return root / "var" / "agent-work-guard" / "ledger.json"


def load_ledger(path: Path) -> dict:
    if not path.is_file():
        return {"schemaVersion": SCHEMA, "entries": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schemaVersion": SCHEMA, "entries": {}}
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return {"schemaVersion": SCHEMA, "entries": {}}
    now = time.time()
    kept = {}
    for key, row in data["entries"].items():
        if not isinstance(row, dict):
            continue
        at = float(row.get("at") or 0)
        if now - at > LEDGER_TTL_S:
            continue
        kept[key] = row
    return {"schemaVersion": SCHEMA, "entries": kept}


def save_ledger(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = data.get("entries") or {}
    if len(entries) > LEDGER_MAX:
        ordered = sorted(entries.items(), key=lambda kv: float(kv[1].get("at") or 0),
                         reverse=True)[:LEDGER_MAX]
        entries = dict(ordered)
        data["entries"] = entries
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def entry_key(agent: str, actor: str, rel: str, cause: str) -> str:
    return "|".join([
        (agent or "unknown").casefold(),
        (actor or "root").casefold(),
        (rel or "").replace("/", "\\").casefold(),
        (cause or "other").casefold(),
    ])


def clean_evidence_delta_hash(value) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    return text if EVIDENCE_DELTA_VALUE_RE.fullmatch(text) else ""


def evidence_delta_hash_from_event(event: dict, output: str = "") -> str:
    """Extract an explicit novelty/evidence delta token without copying prose."""
    names = (
        "evidenceDeltaHash", "evidence_delta_hash", "noveltyDeltaHash",
        "novelty_delta_hash", "noveltyHash", "novelty_hash", "deltaHash",
        "evidenceHash",
    )

    def walk(obj, depth=0):
        if depth > 3 or not isinstance(obj, dict):
            return ""
        for key in names:
            found = clean_evidence_delta_hash(obj.get(key))
            if found:
                return found
        for value in obj.values():
            if isinstance(value, dict):
                found = walk(value, depth + 1)
                if found:
                    return found
        return ""

    found = walk(event)
    if found:
        return found
    match = EVIDENCE_DELTA_TEXT_RE.search(output or "")
    return clean_evidence_delta_hash(match.group(1)) if match else ""


def inaccessible_target_for_cmd(root: Path, cmd: str) -> str:
    """Stable retry target for auth/quota failures; strips URL query/userinfo."""
    for match in re.finditer(r"(?i)\bhttps?://[^\s\"'`<>]+", cmd or ""):
        raw = match.group(0).rstrip(".,;)]}\"'")
        try:
            parts = urlsplit(raw)
            host = (parts.hostname or "").lower()
            if host:
                try:
                    if parts.port:
                        host += ":%d" % parts.port
                except ValueError:
                    pass
                path = parts.path or "/"
                return ("url:" + host + path)[:SNIP]
        except ValueError:
            continue
    files = files_in_cmd(cmd)
    if files:
        hit = classify_path(root, files[0])
        return (hit.get("relative") or hit.get("input") or files[0])[:SNIP]
    normalized = " ".join((cmd or "").split())
    return "cmdhash:" + hashlib.sha256(normalized.encode("utf-8", errors="replace")).hexdigest()


def reset_retry_on_evidence_delta(root: Path, rel: str, cause: str,
                                  agent="unknown", actor="root", ledger=None,
                                  evidence_delta_hash="") -> bool:
    """Relax one streak when the caller carries a genuinely different delta hash."""
    delta = clean_evidence_delta_hash(evidence_delta_hash)
    if not rel or not delta:
        return False
    path = ledger_path(root, ledger)
    data = load_ledger(path)
    key = entry_key(agent, actor, rel, cause)
    row = data["entries"].get(key)
    if not row:
        return False
    prior = clean_evidence_delta_hash(row.get("evidenceDeltaHash"))
    if prior == delta:
        return False
    row["evidenceDeltaHash"] = delta
    row["fails"] = 0
    row["reset"] = "evidence-delta"
    changed = True
    row["at"] = time.time()
    data["entries"][key] = row
    save_ledger(path, data)
    return changed


def _retry_limit_for(cause: str) -> int:
    return INACCESSIBLE_RETRY_LIMIT if (cause or "") == INACCESSIBLE_CAUSE else RETRY_LIMIT


def record(root: Path, rel: str, result: str, cause: str, ledger=None,
           agent="unknown", actor="root", call_id="", evidence_delta_hash="") -> dict:
    path = ledger_path(root, ledger)
    data = load_ledger(path)
    k = entry_key(agent, actor, rel, cause or "other")
    if not rel:
        return {"recorded": False, "reason": "empty"}
    now = time.time()
    row = data["entries"].get(k) or {"fails": 0, "ok": 0, "at": now, "cause": cause}
    row_cause = row.get("cause") or cause or "other"
    if call_id and row.get("lastCallId") == call_id:
        return {"recorded": False, "reason": "duplicate-call", "fails": row["fails"],
                "blocked": int(row.get("fails") or 0) >= _retry_limit_for(row_cause)}
    delta = clean_evidence_delta_hash(evidence_delta_hash)
    evidence_delta_reset = False
    if delta:
        prior_delta = clean_evidence_delta_hash(row.get("evidenceDeltaHash"))
        if prior_delta != delta:
            row["fails"] = 0
            row["reset"] = "evidence-delta"
            evidence_delta_reset = True
        row["evidenceDeltaHash"] = delta
    if result == "ok":
        row["fails"] = 0
        row["ok"] = int(row.get("ok") or 0) + 1
    else:
        row["fails"] = int(row.get("fails") or 0) + 1
        row["cause"] = (cause or "other")[:80]
    row["at"] = now
    row["rel"] = rel[:SNIP]
    row["agent"] = agent
    row["actor"] = actor
    if call_id:
        row["lastCallId"] = call_id[:80]
    data["entries"][k] = row
    save_ledger(path, data)
    limit = _retry_limit_for(row.get("cause") or cause)
    return {"recorded": True, "relative": rel[:SNIP], "fails": row["fails"],
            "blocked": row["fails"] >= limit, "agent": agent,
            "actor": actor, "cause": row.get("cause"),
            "evidenceDeltaReset": evidence_delta_reset}


def reset_missing_if_exists(root: Path, rel: str, agent: str, actor: str,
                            ledger=None) -> bool:
    h = classify_path(root, rel)
    if not h.get("exists"):
        return False
    path = ledger_path(root, ledger)
    data = load_ledger(path)
    k = entry_key(agent, actor, h.get("relative") or rel, "missing")
    row = data["entries"].get(k)
    if not row:
        return False
    row["fails"] = 0
    row["at"] = time.time()
    row["reset"] = "file-now-exists"
    data["entries"][k] = row
    save_ledger(path, data)
    return True


def check_retry(root: Path, rel: str, ledger=None, agent="unknown",
                actor="root", cause="other") -> dict:
    data = load_ledger(ledger_path(root, ledger))
    k = entry_key(agent, actor, rel, cause)
    row = data["entries"].get(k) or {}
    fails = int(row.get("fails") or 0)
    resolved_cause = row.get("cause") or cause
    return {"relative": rel[:SNIP], "fails": fails,
            "blocked": fails >= _retry_limit_for(resolved_cause),
            "cause": resolved_cause,
            "agent": agent, "actor": actor}


def files_in_cmd(cmd: str) -> list:
    out, seen = [], set()
    for raw in FILE_IN_CMD_RE.findall(cmd or ""):
        fp = norm_rel(raw)
        k = fp.casefold()
        if fp and k not in seen:
            seen.add(k)
            out.append(fp)
    return out


def event_get(event: dict, *names):
    for name in names:
        if name in event and event[name] not in (None, ""):
            return event[name]
    return None


def detect_agent(event: dict) -> str:
    if os.environ.get("AWX_WORK_GUARD_HOST") == "grok":
        return "grok"
    # Event shape wins: this process may inherit GROK_SESSION_ID while
    # simulating Codex/Devin stdin in tests.
    if "toolName" in event or "toolInput" in event or "hookEventName" in event:
        return "grok"
    tool = str(event_get(event, "tool_name", "toolName") or "")
    if tool == "exec":
        return "devin"
    if tool == "Bash" or "tool_use_id" in event:
        return "codex"
    if tool == "run_terminal_command":
        return "grok"
    env = os.environ
    if env.get("GROK_HOOK_EVENT") or env.get("GROK_SESSION_ID"):
        return "grok"
    if env.get("DEVIN_PROJECT_DIR"):
        return "devin"
    return "unknown"


def detect_actor(event: dict) -> str:
    # Codex subagents reuse parent session_id; prefer agent_id when present.
    for key in ("agent_id", "agentId"):
        val = event.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:80]
    return "root"


def detect_call_id(event: dict) -> str:
    for key in ("tool_use_id", "toolUseId", "call_id"):
        val = event.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:80]
    return ""


def extract_cmd(event: dict) -> str:
    tool_input = event_get(event, "tool_input", "toolInput") or {}
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except ValueError:
            return tool_input
    if not isinstance(tool_input, dict):
        return ""
    for key in ("cmd", "command", "script"):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val
    args = tool_input.get("arguments") or tool_input.get("args")
    if isinstance(args, dict):
        for key in ("cmd", "command"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return val
    return ""


def extract_output(event: dict) -> str:
    # Grok PostToolUse: toolResult (tagged object); snake alias tool_response.
    tr = event_get(event, "toolResult", "tool_result")
    if isinstance(tr, str) and tr:
        return tr[:8000]
    if isinstance(tr, dict):
        parts = []
        code = tr.get("exit_code")
        if code not in (None, 0, "0"):
            parts.append("Exit code: %s" % code)
        for key in ("output_for_prompt", "output", "stderr", "error"):
            val = tr.get(key)
            if isinstance(val, str) and val:
                parts.append(val[:4000])
        if parts:
            return "\n".join(parts)[:8000]
    resp = event_get(event, "tool_response", "toolResponse")
    if isinstance(resp, str) and resp:
        return resp[:8000]
    if isinstance(resp, dict):
        parts = [str(resp.get("output") or ""), str(resp.get("error") or "")]
        if resp.get("success") is False and not any(parts):
            parts.append("tool_response.success=false")
        joined = "\n".join(p for p in parts if p)
        if joined:
            return joined[:8000]
    for key in ("tool_output", "toolOutput", "output", "result"):
        val = event.get(key)
        if isinstance(val, str) and val:
            return val[:8000]
        if isinstance(val, dict):
            t = val.get("output") or val.get("text") or ""
            if isinstance(t, str) and t:
                return t[:8000]
    return ""


LOCAL_SEARCH_TOOLS = {"rg", "grep", "findstr", "select-string"}
LOCAL_LIST_TOOLS = {"dir", "ls", "get-childitem"}
LOCAL_READ_TOOLS = {"cat", "type", "get-content", "get-item", "get-filehash", "test-path"}
RECOVERY_STOP = re.compile(
    r"(?i)(?:\.env(?:\b|(?=[_]))|\.secrets\b|\bauth\.json\b|"
    r"(?<![a-z0-9])(?:credentials?|secrets?|tokens?|api[_ -]?keys?|passwords?|authorization|"
    r"authentication|unauthorized|forbidden|leases?|sandbox)\b|"
    r"(?<![\w.])(?:401|403|429)(?![\w.])|rate[- ]limit|too many requests|"
    r"permission|access(?: to [^\r\n]+?)? (?:is )?denied|UnauthorizedAccessException|"
    r"operation not permitted|requires? elevation|blocked by policy|"
    r"(?:os error|winerror) 5\b|\bassertion(?:error|failed)?\b|"
    r"\bassert\b|\bFAILED\b|Traceback \(most recent call last\)|\bFAIL:|"
    r"\bCreateProcess\b|process (?:running|still running)|timed out|interrupted|truncated)"
)


def codex_failure_diagnostic(response) -> str:
    """Read terminal status separately from the diagnostic it encloses."""
    # Unified exec can supply captured output alone, including text that looks like a receipt.
    if not isinstance(response, dict):
        return ""
    if any(response.get(key) is not None for key in ("session_id", "sessionId", "process_id")):
        return ""
    if response.get("status") not in (None, "completed", "failed", "error"):
        return ""
    codes = [str(response[key]) for key in ("exit_code", "exitCode") if key in response]
    success = response.get("success")
    if success is not None and success is not False:
        return ""
    if codes:
        if len(set(codes)) != 1 or not re.fullmatch(r"[1-9]\d{0,9}", codes[0]):
            return ""
    elif success is not False:
        return ""
    return "\n".join(response[key] for key in ("stderr", "error", "output", "stdout")
                     if isinstance(response.get(key), str) and response[key].strip())


def codex_recovery_context(cmd: str, response) -> str | None:
    """Offer one static next step for diagnosed failures of simple local commands."""
    head = COMMAND_HEAD.match(cmd)
    if not head or not head[3]:
        return None
    tool = re.sub(r"\.(?:exe|cmd)$", "", head[3].lower())
    local_tool = tool in LOCAL_SEARCH_TOOLS or tool in LOCAL_LIST_TOOLS or tool in LOCAL_READ_TOOLS
    interpreter = COMMAND_FAMILIES.get(tool) == "python"
    if not (local_tool or interpreter):
        return None
    args = cmd[head.end():]
    if re.search(r"[;|&<>`\r\n$]|\\\\|://|(?:^|\s)(?:--pre(?:=|\s|$)|--hidden\b|"
                 r"--no-ignore\b|--follow\b|-[uL]\w*\b)", args):
        return None
    raw_output = isinstance(response, str)
    diagnostic = response if raw_output else codex_failure_diagnostic(response)
    if not diagnostic or len(diagnostic) > 8192:
        return None
    diagnostic = re.sub(r"\x1b\[[0-9;]*m", "", diagnostic).strip()
    if RECOVERY_STOP.search(cmd) or RECOVERY_STOP.search(diagnostic):
        return None
    hint = local_recovery_hint(tool, cmd, args, diagnostic)
    # Unified exec supplies output alone, which can quote a diagnostic even
    # on success. Require the model to check the host-reported exit first.
    if hint and raw_output:
        return "Only if the original tool receipt confirms failure, follow this advice: " + hint
    return hint


def local_recovery_hint(tool: str, cmd: str, args: str, diagnostic: str) -> str | None:
    tool_prefix = re.escape(tool) + r"(?:\.exe)?\s*:\s*"
    if COMMAND_FAMILIES.get(tool) == "python":
        if (re.match(r"\s+-", args)
                and re.match(r"(?i)(?:unknown option|argument expected for the -*[a-z]+ option)\b", diagnostic)
                and re.search(r"(?im)^usage: .*\[option\].*\[-c cmd \| -m mod \| file \| -\]", diagnostic)):
            return "Use python -h to check the interpreter option for the same invocation."
    elif re.match(r"(?i)(?:ParserError:|(?:bash|sh): (?:line \d+: )?syntax error\b)", diagnostic):
        return "Express the same local read or search as one PowerShell command with native quoting."
    elif re.match(r"(?i)" + tool_prefix + r"(?:unrecognized flag|invalid option|unknown option|"
                  r"a parameter cannot be found)\b", diagnostic):
        return "Rebuild the same local command using the tool's documented options."
    elif re.match(r"(?i)" + tool_prefix + r"[^\r\n]*(?:cannot find (?:path|the (?:file|path))|"
                  r"no such file or directory)\b", diagnostic):
        return "Check the target relative to the tool's working directory with Test-Path -LiteralPath."
    elif re.match(r"(?i)(?:(?:bash|sh): (?:line \d+: )?" + tool_prefix + r"command not found\b|"
                  + tool_prefix + r"the term ['\"]" + re.escape(tool) + r"['\"] is not recognized\b)", diagnostic):
        if tool in LOCAL_LIST_TOOLS or (tool == "rg" and re.search(r"(?:^|\s)--files(?:\s|$)", cmd)):
            return "Use Get-ChildItem to list files in the same approved local paths."
        if tool in {"rg", "grep", "findstr"}:
            return "Use Select-String for the same approved local paths and matching options."
        if tool in {"cat", "type"}:
            return "Use Get-Content -LiteralPath to read the same approved local file."
    return None


# d20-18: a Devin worker session (no AWX_PORT_AUTH_TOKEN) must never restart
# or kill service ports directly; the coordinator owns port authority.
GUARDED_SERVICE_PORTS = (
    "18180", "18181", "18182", "18190", "18191", "18192", "19950")
PORT_GUARD_REASON = "worker-port-restart-guard"
PORT_GUARD_NEXT = (
    "Devin worker sessions cannot restart or kill service ports directly. "
    "Enqueue the restart through the port authority: python -B "
    "scripts/central_exec_coordinator.py enqueue-verify — the coordinator "
    "(AWX_PORT_AUTH_TOKEN) performs the actual restart.")
PORT_GUARD_BAT_RE = re.compile(
    r"(?i)\b(?:start-rag|forcerestart-rag|close-rag|close-meta-display"
    r"|port-aware-reload|start-meta-display|start-g2-display|close-g2-display)"
    r"(?:\.bat)?\b")
PORT_GUARD_MANAGE_RE = re.compile(
    r"(?i)\bmanage\.py\b[^\r\n]*?\b(?:promote|dev|refresh-dev|candidate)(?=[\s;|&'\"]|$)")
PORT_GUARD_BRIDGE_RE = re.compile(
    r"(?i)\brag_bat_controller_bridge\.py['\"]?\s+"
    r"['\"]?(?:start|stop|restart|reflect|manual-stop|clear-manual-stop)['\"]?(?=\s|$)")
PORT_GUARD_KILL_RE = re.compile(r"(?i)\b(?:stop-process|taskkill)\b")
PORT_GUARD_PORT_RE = re.compile(
    r"(?<![\d.])(?:" + "|".join(GUARDED_SERVICE_PORTS) + r")(?![\d.])")


def devin_worker_without_port_auth(env) -> bool:
    """True only for Devin worker sessions lacking the port-authority token."""
    if (env.get("AWX_PORT_AUTH_TOKEN") or "").strip():
        return False
    if (env.get("AWX_EXEC_ROLE") or "").strip().lower() == "worker":
        return True
    if (env.get("AWX_AGY_WORKER_ORIGIN") or "").strip().lower() == "devin":
        return True
    return bool((env.get("DEVIN_RUN_ID") or "").strip())


def port_guard_kind(cmd: str) -> str:
    """Classify a direct service-port restart/kill command; '' when clean."""
    cmd = cmd or ""
    if PORT_GUARD_BAT_RE.search(cmd):
        return "service-restart-script"
    if PORT_GUARD_MANAGE_RE.search(cmd):
        return "manage-promote-dev"
    for _, args in _segment_heads(cmd):
        bridge = PORT_GUARD_BRIDGE_RE.search(args)
        if bridge and "--dry-run" not in args[bridge.end():].split(" -- ", 1)[0].split():
            return "rag-bridge-lifecycle"
    if PORT_GUARD_KILL_RE.search(cmd) and PORT_GUARD_PORT_RE.search(cmd):
        return "service-port-kill"
    return ""


def restart_reflection_guard(root, changed_paths=(), *, target="main", agent="unknown",
                             reflection=None, build_and_test_passed=False, scanner_fn=None):
    """Read-only shared restart policy and completion verdict for all callers."""
    from rag_reflection_verifier import inspect_sources, reflection_decision, server_affecting_paths
    from rag_restart_policy import STATES, decide, invoke
    from rag_restart_scanner import scan_restartability

    root = Path(root).resolve()
    paths = list(changed_paths)
    affected = server_affecting_paths(paths, include_unknown=True)
    result = {"schemaVersion": SCHEMA, "agent": agent, "target": target,
              "reflectionRequired": bool(affected), "ignoredPaths": [path for path in paths if path not in affected]}
    if not affected:
        return {**result, "stage": "NO_RESTART_REQUIRED", "blockerCode": None, "policy": None}
    try:
        scan = invoke(scanner_fn or scan_restartability, repo_root=root, state_root=root / "var",
                      target=target, changed_paths=affected)
    except (OSError, ValueError, RuntimeError):
        scan = {}
    states = {name for name, *_ in STATES}
    if not isinstance(scan, dict) or not (
            any(scan.get(key) in states for key in ("state", "policyState", "recommendedState")
                if isinstance(scan.get(key), str))
            or scan.get("canRestartNow") is True or scan.get("manualStopActive") is True):
        scan = {"state": "TRANSIENT_CONFLICT", "blockerReasons": ["restart-scan-unverified"]}
    policy = decide(scan, target=target)
    images, _, failed = inspect_sources(root, affected)
    stage, blocker = reflection_decision({} if failed else reflection, postimages=images, target=target,
                                         built=build_and_test_passed, pending=not policy["autoRestartAllowed"])
    return {**result, "stage": stage, "blockerCode": blocker, "policy": policy}


def next_for(reason: str, rel: str) -> str:
    if reason in ("path-does-not-exist", "missing"):
        return ("create with New-Item/Set-Content under the approved path, "
                "or list the real file; do not retry a mutated Get-Content")
    if reason == "doubled-src-prefix":
        return "read main/java/... — root is already ...\\src"
    if reason == "same-target-retry":
        return ("same path+cause failed 3 times — fix the file or the cause, "
                "then read once; do not mutate the one-liner")
    if reason in ("inaccessible", "inaccessible-tool-retry"):
        return ("401/403/429 are terminal for this target — preserve the receipt, "
                "do not replay it; use only an approved alternate route or a real evidence delta")
    if reason == "parser":
        return "run a .ps1/.py file via -File; do not retry a broken inline command"
    return "stop retrying this path until the cause changes"


def verdict_for_cmd(root: Path, cmd: str, ledger=None, agent="unknown",
                    actor="root", evidence_delta_hash="") -> dict:
    try:
        import risk_tier_oracle
    except ImportError:
        from scripts import risk_tier_oracle  # type: ignore
    intent = cmd_intent(cmd)
    files = files_in_cmd(cmd)
    hits = [classify_path(root, f) for f in files]
    risk = risk_tier_oracle.classify_cmd_risk(root, cmd, files)
    retry = []
    block = None
    inaccessible_rel = inaccessible_target_for_cmd(root, cmd)
    if evidence_delta_hash:
        reset_retry_on_evidence_delta(root, inaccessible_rel, INACCESSIBLE_CAUSE,
                                      agent, actor, ledger, evidence_delta_hash)
    inaccessible_retry = check_retry(root, inaccessible_rel, ledger, agent, actor,
                                     INACCESSIBLE_CAUSE)
    if inaccessible_retry.get("fails") or inaccessible_retry.get("blocked"):
        retry.append(inaccessible_retry)
    if inaccessible_retry.get("blocked"):
        return {
            "schemaVersion": SCHEMA,
            "decision": "block",
            "intent": intent,
            "riskTier": risk["tier"],
            "fastPath": False,
            "reason": "inaccessible-tool-retry",
            "next": next_for("inaccessible-tool-retry", inaccessible_rel),
            "paths": hits[:8],
            "retries": retry[:8],
            "agent": agent,
            "actor": actor,
        }
    if intent == "create":
        return {"schemaVersion": SCHEMA, "decision": "allow", "intent": intent,
                "riskTier": risk["tier"], "fastPath": risk["fastPath"],
                "reason": "", "next": "", "paths": hits[:8], "retries": []}
    if intent == "search":
        return {"schemaVersion": SCHEMA, "decision": "allow", "intent": intent,
                "riskTier": risk["tier"], "fastPath": True,
                "reason": "", "next": "", "paths": hits[:8], "retries": []}

    for h in hits if not block else ():
        rel = h.get("relative") or h.get("input")
        if h.get("class") == "doubled_src" and intent == "read":
            block = h
            break
        if h.get("class") == "missing" and intent == "read":
            block = dict(h)
            block["next"] = next_for("missing", rel)
            break
        # Dynamic relaxation: LOW-risk existing handoff/docs bypass non-missing parser streak blocks
        if risk["tier"] == "LOW" and h.get("exists"):
            continue
        if rel:
            # Reset missing-streaks once the file exists.
            reset_missing_if_exists(root, rel, agent, actor, ledger)
            if evidence_delta_hash:
                reset_retry_on_evidence_delta(root, rel, "missing", agent, actor,
                                              ledger, evidence_delta_hash)
            r = check_retry(root, rel, ledger, agent, actor, "missing")
            if not r.get("blocked"):
                if evidence_delta_hash:
                    reset_retry_on_evidence_delta(root, rel, "parser", agent, actor,
                                                  ledger, evidence_delta_hash)
                r = check_retry(root, rel, ledger, agent, actor, "parser")
            retry.append(r)
            if not r.get("blocked"):
                if evidence_delta_hash:
                    reset_retry_on_evidence_delta(root, rel, INACCESSIBLE_CAUSE,
                                                  agent, actor, ledger,
                                                  evidence_delta_hash)
                inaccessible_file_retry = check_retry(root, rel, ledger, agent, actor,
                                                      INACCESSIBLE_CAUSE)
                if inaccessible_file_retry.get("fails") or inaccessible_file_retry.get("blocked"):
                    retry.append(inaccessible_file_retry)
                    r = inaccessible_file_retry
            if r.get("blocked") and intent == "read":
                # If missing-streak but file now exists, already reset.
                if r.get("cause") == "missing" and h.get("exists"):
                    continue
                reason = ("inaccessible-tool-retry" if r.get("cause") == INACCESSIBLE_CAUSE
                          else "same-target-retry")
                block = {"class": "retry_loop", "reason": reason,
                         "relative": rel, "next": next_for(reason, rel)}
                break
    return {
        "schemaVersion": SCHEMA,
        "decision": "block" if block else "allow",
        "intent": intent,
        "riskTier": risk["tier"],
        "fastPath": risk["fastPath"] and not block,
        "reason": (block or {}).get("reason") or "",
        "next": (block or {}).get("next") or "",
        "paths": hits[:8],
        "retries": retry[:8],
        "agent": agent,
        "actor": actor,
    }


def emit_payload(agent: str, blocked: bool, reason: str, nxt: str,
                 extra=None):
    """Per-host stdout payload. None means: write nothing (exit 0 = allow).

    Codex strict-parses PreToolUse/PostToolUse output: decision "allow"/
    "approve" is an unsupported field and marks the hook run failed. A Codex
    success is exit 0 with empty stdout, so the allow path returns None; the
    verdict detail still lands in the hook trace file.
    """
    extra = extra or {}
    text = ("work-guard: %s — %s" % (reason, nxt)).strip(" —")
    if agent == "grok":
        payload = {"decision": "deny" if blocked else "allow", "reason": text}
    elif agent == "codex":
        if not blocked:
            return None
        payload = {
            "decision": "block",
            "reason": text,
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": text,
            },
        }
    elif agent == "devin":
        payload = {"decision": "block" if blocked else "approve",
                   "reason": text if blocked else ""}
    else:
        payload = {"decision": "block" if blocked else "allow",
                   "reason": text if blocked else ""}
    if extra:
        payload["verdict"] = extra
    return payload


def successful_plain_rg(event: dict, cmd: str) -> bool:
    """Return True only when an unchained `rg -n -- ...` command explicitly exited 0 with no errors."""
    response = event.get("tool_response")
    if not isinstance(response, dict) or response.get("success") is False:
        return False
    if any(response.get(key) for key in ("error", "stderr")):
        return False
    codes = [str(response[key]) for key in ("exit_code", "exitCode") if key in response]
    return (
        set(codes) == {"0"}
        and re.fullmatch(r"(?i)\s*rg(?:\.exe)?\s+-n\s+--\s+[^;|&<>`$\r\n]+", cmd) is not None
    )


def hook(root: Path, event: dict, ledger=None) -> tuple:
    """Return (payload, exit_code). 2=deny/block, 0=allow, 1=fail-open."""
    started = time.time()
    tool_name = str(event_get(event, "tool_name", "toolName") or "")[:80]
    call_id = detect_call_id(event)
    hook_event = str(event_get(event, "hook_event_name", "hookEventName",
                               "event") or "")
    post = "post" in hook_event.lower()
    write_trace(root, {"phase": "enter", "event": hook_event,
                       "toolName": tool_name, "toolUseId": call_id})
    try:
        agent = detect_agent(event)
        actor = detect_actor(event)
        cmd = extract_cmd(event)
        declared = {"agent": agent, "declaredCommandFamily": declared_command_family(cmd)} if (
            agent in ("codex", "devin") and tool_name == AGENT_SHELL_TOOL[agent]
        ) else {}
        scoped_pre = agent == "grok" and os.environ.get("AWX_WORK_GUARD_STRICT") == "1"
        if scoped_pre:
            from grok_scoped_exec import allowed_hook_call
            if not allowed_hook_call(root, event, cmd):
                payload = emit_payload(agent, True, "scoped-command-denied", "Use a named local action.")
                write_trace(root, {"phase": "exit", "event": hook_event, "toolName": tool_name,
                                  "toolUseId": call_id, "decision": "deny", "exit": 2,
                                  "reasonCode": "scoped-command-denied"})
                return payload, 2
        if not cmd:
            payload = None if agent == "grok" and post else emit_payload(agent, False, "", "")
            write_trace(root, {"phase": "exit", "event": hook_event,
                               "toolName": tool_name, "toolUseId": call_id,
                               "decision": (payload or {}).get("decision"), "exit": 0,
                               "elapsedMs": int((time.time() - started) * 1000)})
            return payload, 0
        if post:
            out = extract_output(event)
            cause = cause_from_output(out)
            # 출력에 오류 예문이 있는 것만으로 작업 기억의 실패 신호를 만들지 않는다.
            if agent == "codex" and tool_name == AGENT_SHELL_TOOL["codex"]:
                diagnostic = codex_failure_diagnostic(event.get("tool_response"))
                if diagnostic:
                    try:
                        from awx_local_work_memory import observe
                        observe(root, event, tool=cause_from_output(diagnostic) or "nonzero")
                    except Exception:
                        sys.stderr.write("local-memory-tool-hold\n")
            if agent == "codex" and cause == INACCESSIBLE_CAUSE and successful_plain_rg(event, cmd):
                cause = ""
            failed = bool(cause)
            hidden = failed and envelope_claims_success(event)
            evidence_delta_hash = evidence_delta_hash_from_event(event, out)
            recorded = []
            recorded_inaccessible = set()
            # Count read-intent failures per path; terminal auth/quota failures
            # additionally get a stable target so non-read API/tool retries are
            # tracked without poisoning free local search/create exploration.
            if cmd_intent(cmd) == "read":
                for f in files_in_cmd(cmd):
                    h = classify_path(root, f)
                    rel = h.get("relative") or h.get("input")
                    if failed:
                        recorded.append(record(root, rel, "fail", cause, ledger,
                                               agent, actor, call_id,
                                               evidence_delta_hash=evidence_delta_hash))
                        if cause == INACCESSIBLE_CAUSE:
                            recorded_inaccessible.add((rel or "").casefold())
                    else:
                        recorded.append(record(root, rel, "ok", cause or "ok",
                                               ledger, agent, actor, call_id,
                                               evidence_delta_hash=evidence_delta_hash))
            if failed and cause == INACCESSIBLE_CAUSE:
                inaccessible_rel = inaccessible_target_for_cmd(root, cmd)
                if inaccessible_rel.casefold() not in recorded_inaccessible:
                    recorded.append(record(root, inaccessible_rel, "fail", cause, ledger,
                                           agent, actor, call_id,
                                           evidence_delta_hash=evidence_delta_hash))
            elif hidden:
                # P11 trap: envelope says completed but the output carries an
                # error signature on a non-read command. No per-path streak is
                # written (the failed path may be unrelated to later reads);
                # a marker row lands in the guard record so the signature is
                # not invisible to the next turn.
                recorded.append(record(root, "__p11__", "fail",
                                       "p11-hidden:" + cause, ledger,
                                       agent, actor, call_id,
                                       evidence_delta_hash=evidence_delta_hash))
            payload = None if agent == "grok" else emit_payload(agent, False, "", "")
            if payload is not None:
                payload["recorded"] = recorded
                payload["result"] = "fail" if failed else "ok"
                if hidden:
                    payload["hiddenFailure"] = {
                        "cause": cause,
                        "advisory": "envelope completed but output has an "
                                    "error signature; verify the target "
                                    "before retrying (next-turn block "
                                    "advisory)"}
            if agent == "codex" and tool_name == "Bash" and hook_event == "PostToolUse":
                context = codex_recovery_context(cmd, event.get("tool_response"))
                if context:
                    payload = {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                      "additionalContext": context}}
            write_trace(root, {"phase": "exit",
                               **declared,
                               "event": hook_event + (":hidden-fail"
                                                      if hidden else ""),
                               "toolName": tool_name, "toolUseId": call_id,
                               "decision": "allow", "exit": 0,
                               "elapsedMs": int((time.time() - started) * 1000)})
            return payload, 0
        if devin_worker_without_port_auth(os.environ):
            port_kind = port_guard_kind(cmd)
            if port_kind:
                verdict = {"schemaVersion": SCHEMA, "decision": "block",
                           "intent": cmd_intent(cmd), "reason": PORT_GUARD_REASON,
                           "next": PORT_GUARD_NEXT, "portGuard": port_kind,
                           "paths": [], "retries": [], "agent": agent,
                           "actor": actor}
                payload = emit_payload(agent, True, PORT_GUARD_REASON,
                                       PORT_GUARD_NEXT, verdict)
                write_trace(root, {"phase": "exit", "event": hook_event,
                                   **declared,
                                   "toolName": tool_name, "toolUseId": call_id,
                                   "decision": (payload or {}).get("decision"),
                                   "exit": 2,
                                   "reasonCode": PORT_GUARD_REASON,
                                   "commandHash": hashlib.sha256(
                                       cmd.encode("utf-8")).hexdigest(),
                                   "elapsedMs": int((time.time() - started) * 1000)})
                return payload, 2
        verdict = verdict_for_cmd(root, cmd, ledger, agent, actor,
                                  evidence_delta_hash=evidence_delta_hash_from_event(event))
        if verdict["decision"] == "block":
            payload = emit_payload(agent, True, verdict["reason"],
                                   verdict["next"], verdict)
            write_trace(root, {"phase": "exit", "event": hook_event,
                               **declared,
                               "toolName": tool_name, "toolUseId": call_id,
                               "decision": (payload or {}).get("decision"), "exit": 2,
                               "reasonCode": verdict["reason"],
                               "commandHash": hashlib.sha256(cmd.encode("utf-8")).hexdigest(),
                               "elapsedMs": int((time.time() - started) * 1000)})
            return payload, 2
        payload = emit_payload(agent, False, "", "", verdict)
        write_trace(root, {"phase": "exit", "event": hook_event,
                           **declared,
                           "toolName": tool_name, "toolUseId": call_id,
                           "decision": (payload or {}).get("decision"), "exit": 0,
                           "commandHash": hashlib.sha256(cmd.encode("utf-8")).hexdigest(),
                           "elapsedMs": int((time.time() - started) * 1000)})
        return payload, 0
    except Exception as exc:
        # Guard errors are environmental, not policy: fail open (exit 0,
        # per-agent allow payload) so a broken ledger cannot storm the host.
        try:
            agent = detect_agent(event)
        except Exception:
            agent = "unknown"
        write_trace(root, {"phase": "exit", "event": hook_event,
                           "toolName": tool_name, "toolUseId": call_id,
                           "decision": "allow", "exit": 0,
                           "error": type(exc).__name__,
                           "elapsedMs": int((time.time() - started) * 1000)})
        sys.stderr.write("work-guard-error:%s\n" % type(exc).__name__)
        if agent == "grok" and os.environ.get("AWX_WORK_GUARD_STRICT") == "1":
            return emit_payload(agent, True, "scoped-hook-unavailable", "Repair the project guard."), 2
        return (None if agent == "grok" and post else emit_payload(agent, False, "", "")), 0


def advise(root: Path, findings: list, ledger=None) -> dict:
    """Classify watch findings. Does not write the live retry ledger —
    historical sessions must not block a recovered live tree."""
    stop, missing, doubled = [], [], []
    for finding in findings or []:
        ev = finding.get("evidence") or {}
        pattern = finding.get("pattern")
        paths = []
        if pattern == "P11":
            paths.extend((ev.get("paths") or {}).keys())
        if pattern == "P12":
            paths.extend((ev.get("files") or {}).keys())
        for raw in paths:
            h = classify_path(root, raw)
            rel = h.get("relative") or h.get("input")
            if h.get("class") == "doubled_src":
                doubled.append(rel)
            if h.get("class") == "missing":
                missing.append(rel)
                stop.append(rel)
            elif pattern == "P12" and not h.get("exists"):
                stop.append(rel)
    def uniq(seq):
        seen, out = set(), []
        for x in seq:
            k = (x or "").casefold()
            if x and k not in seen:
                seen.add(k)
                out.append(x)
        return out[:12]
    return {
        "schemaVersion": SCHEMA,
        "stopRetry": uniq(stop),
        "missing": uniq(missing),
        "doubledSrc": uniq(doubled),
        "recordedToLedger": False,
        "next": "hook uses live PostToolUse failures only; historical P12 does not poison the ledger",
    }


def hook_status(root: Path) -> dict:
    root = root.resolve()
    def read_json(rel):
        p = root / rel
        if not p.is_file():
            return {"present": False, "path": rel}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return {"present": True, "path": rel, "parse": type(exc).__name__}
        return {"present": True, "path": rel, "parse": "ok", "data": data}

    grok_trust = Path(os.environ.get("USERPROFILE") or "") / ".grok" / "trusted_folders.toml"
    trusted = False
    trust_reason = "trust-file-missing"
    if grok_trust.is_file():
        text = grok_trust.read_text(encoding="utf-8", errors="replace")
        key = "folders.'%s'" % str(root)
        alt = 'folders."%s"' % str(root)
        if key in text or alt in text:
            trusted = "trusted = true" in text or "trusted=true" in text
            trust_reason = "trusted" if trusted else "folder-listed-untrusted"
        else:
            trust_reason = "folder-not-listed"
    rows = {
        "grok": read_json(".grok/hooks/work-guard.json"),
        "codex": read_json(".codex/hooks.json"),
        "devin": read_json(".devin/hooks.v1.json"),
    }
    expected = {
        "grok": ("run_terminal_command", "Bash"),
        "codex": ("Bash",),
        "devin": ("exec",),
    }
    for agent, info in rows.items():
        data = info.get("data")
        matchers = []
        if isinstance(data, dict):
            hooks = data.get("hooks") if "hooks" in data else data
            for event in ("PreToolUse", "PostToolUse"):
                for group in (hooks or {}).get(event) or []:
                    if isinstance(group, dict) and group.get("matcher"):
                        matchers.append(group["matcher"])
        info["matchers"] = matchers
        info.pop("data", None)
        want = expected[agent]
        info["matcherCoversShell"] = any(
            any(w in m for w in want) for m in matchers)
        if agent == "grok":
            info["projectTrusted"] = trusted
            info["trustReason"] = trust_reason
            info["liveProof"] = "unverified"
            if not trusted:
                info["liveProof"] = "blocked-untrusted-folder"
        elif agent == "codex":
            info["liveProof"] = "unverified-until-/hooks-trust"
        else:
            info["liveProof"] = "unverified"
    return {
        "schemaVersion": SCHEMA,
        "generatedAt": utcnow(),
        "root": str(root),
        "officialShellToolName": AGENT_SHELL_TOOL,
        "hooks": rows,
        "note": "file presence is not runtime proof; Grok fail-open on timeout; Codex skips untrusted hook hashes",
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("root", "path", "check", "record",
                                      "hook", "advise", "status", "reflection"))
    p.add_argument("--root", default=".")
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--cmd")
    p.add_argument("--result", choices=("ok", "fail"))
    p.add_argument("--reason", default="")
    p.add_argument("--agent", default="unknown")
    p.add_argument("--actor", default="root")
    p.add_argument("--ledger")
    p.add_argument("--evidence-delta-hash", default="")
    p.add_argument("--findings-file")
    p.add_argument("--target", choices=("main", "dev"), default="main")
    p.add_argument("--reflection-evidence", type=Path)
    p.add_argument("--build-and-test-passed", action="store_true")
    a = p.parse_args(argv)
    root = Path(a.root).resolve()
    if a.action == "root":
        print(json.dumps(classify_root(root), ensure_ascii=True))
        return 0
    if a.action == "status":
        print(json.dumps(hook_status(root), ensure_ascii=True))
        return 0
    if a.action == "path":
        print(json.dumps({"paths": [classify_path(root, x) for x in a.path]},
                         ensure_ascii=True))
        return 0
    if a.action == "check":
        verdict = verdict_for_cmd(root, a.cmd or "", a.ledger, a.agent, a.actor,
                                  evidence_delta_hash=a.evidence_delta_hash)
        print(json.dumps(verdict, ensure_ascii=True))
        return 2 if verdict["decision"] == "block" else 0
    if a.action == "reflection":
        from rag_reflection_verifier import read_receipt

        proof = read_receipt(a.reflection_evidence.absolute()) if a.reflection_evidence else None
        verdict = restart_reflection_guard(root, a.path, target=a.target, agent=a.agent,
                                           reflection=proof, build_and_test_passed=a.build_and_test_passed)
        print(json.dumps(verdict, ensure_ascii=True))
        return 0
    if a.action == "record":
        if not a.path or not a.result:
            print(json.dumps({"status": "error", "reason": "path-and-result-required"}))
            return 2
        print(json.dumps(record(root, a.path[0], a.result, a.reason or "other",
                                a.ledger, a.agent, a.actor,
                                evidence_delta_hash=a.evidence_delta_hash), ensure_ascii=True))
        return 0
    if a.action == "advise":
        findings = []
        if a.findings_file:
            findings = json.loads(Path(a.findings_file).read_text(encoding="utf-8"))
        print(json.dumps(advise(root, findings, a.ledger), ensure_ascii=True))
        return 0
    raw = sys.stdin.read(HOOK_INPUT_LIMIT + 1)
    if len(raw) > HOOK_INPUT_LIMIT:
        write_trace(root, {"phase": "oversize", "event": "transport", "exit": 0})
        sys.stderr.write("work-guard: hook-input-oversize\n")
        return 2 if os.environ.get("AWX_WORK_GUARD_STRICT") == "1" else 0
    # A redirected Windows stream can add one UTF-8 signature before JSON.
    raw = raw.removeprefix("\ufeff")
    try:
        event = json.loads(raw) if raw.strip() else {}
    except ValueError:
        # Unreadable event JSON is a transport problem, not a policy decision:
        # soft-fail open on every host (exit 0, empty stdout, reason on stderr).
        sys.stderr.write("work-guard: hook-json-unreadable\n")
        return 2 if os.environ.get("AWX_WORK_GUARD_STRICT") == "1" else 0
    payload, code = hook(root, event, a.ledger)
    if code == 2 and payload:
        sys.stderr.write(payload.get("reason") or "work-guard-block")
    if payload is not None:
        print(json.dumps(payload, ensure_ascii=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
