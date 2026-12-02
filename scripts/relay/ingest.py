"""relay ingest — read enabled adapters' output_globs, normalize to items,
dedup into data/agent-relay/inbox.jsonl.

Normalized item:
  {id, source_agent, type: finding|fix|blocker|question, claim,
   files_touched[], evidence[], severity, ts_kst, raw_ref}
Dedup key = sha256(sorted files_touched + normalized claim)[:16]; a repeat
merges evidence only.
"""
from __future__ import annotations

import glob
import json
import os
from pathlib import Path
import re

from . import core

REPO_PATH_RE = re.compile(
    r"(?<![\w./\\-])((?:scripts|main|docs|configs|data|var|static|frontend|tools|"
    r"__patch_drop__|\.agents|\.windsurf)[/\\][\w./\\-]+?\.(?:py|ps1|md|java|js|cjs|mjs|"
    r"yml|yaml|json|bat|txt))\b"
)
STATUS_LINE_RE = re.compile(r"^\s*(?:#+\s*)?(상태|state|status|결과|result|verdict)\s*[:：]?\s*(.+)$", re.I)
VERDICT_RE = re.compile(r"\b(FAIL|BLOCKED|HOLD|PARTIAL|NOT_RUN|DONE|PASS|VERIFIED|IMPLEMENTED)\b")
FILES_TOUCHED_RE = re.compile(r"^\s*#{0,3}\s*FILES_TOUCHED\s*[:：]?\s*$", re.I)
BULLET_PATH_RE = re.compile(r"^\s*[-*]\s+(\S+)")
EVIDENCE_RE = re.compile(
    r"(exit\s*=?\s*\d+|\b\d+\s*/\s*\d+\b|sha12|HTTP\s*\d{3}|\b[45]\d{2}\b\s*(PASS|FAIL)|PASS|FAIL)",
    re.I,
)
QUESTION_RE = re.compile(r"[?？]|\b(how|why|which|확인\s*필요|질문)\b", re.I)
AGY_FAIL_RE = re.compile(r"(not logged into|PreInvocation.{0,80}fail|Invalid rule trigger)", re.I)

MAX_FILES = 16
MAX_EVIDENCE = 6
MAX_CLAIM = 300


def _clip(text: str, n: int = MAX_CLAIM) -> str:
    return core.mask(re.sub(r"\s+", " ", (text or "").strip())[:n])


def _extract_files(text: str):
    found = []
    for m in REPO_PATH_RE.finditer(text or ""):
        found.append(m.group(1).replace("\\", "/"))
    # FILES_TOUCHED block bullets (may hold bare filenames too)
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        if FILES_TOUCHED_RE.match(line):
            for nxt in lines[i + 1 : i + 40]:
                if not nxt.strip():
                    break
                m = BULLET_PATH_RE.match(nxt)
                if not m:
                    if re.match(r"^\s*[^\s*\-]", nxt):
                        break
                    continue
                cand = m.group(1).strip("`*,")
                if re.search(r"\.\w{1,5}$", cand) or "/" in cand or "\\" in cand:
                    found.append(cand.replace("\\", "/"))
    return sorted({f for f in found if len(f) < 200})[:MAX_FILES]


def _extract_evidence(text: str):
    out = []
    for line in (text or "").splitlines():
        if EVIDENCE_RE.search(line):
            out.append(_clip(line, 200))
        if len(out) >= MAX_EVIDENCE:
            break
    return out


def _classify(text: str):
    """Return (type, severity) from verdict vocabulary."""
    verdicts = set(VERDICT_RE.findall(text or ""))
    if verdicts & {"FAIL", "BLOCKED", "HOLD"}:
        return "blocker", "high"
    if "PARTIAL" in verdicts or "NOT_RUN" in verdicts:
        return "finding", "medium"
    if verdicts & {"DONE", "PASS", "VERIFIED", "IMPLEMENTED"}:
        return "fix", "low"
    if QUESTION_RE.search(text or ""):
        return "question", "low"
    return "finding", "low"


def _claim_from_text(text: str, fallback: str) -> str:
    for line in (text or "").splitlines():
        m = STATUS_LINE_RE.match(line)
        if m and m.group(2).strip():
            return _clip(m.group(2))
    for line in (text or "").splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            return _clip(s)
    return _clip(fallback)


def item_from_report(text: str, agent: str, rel: str, ts_kst: str) -> dict:
    itype, severity = _classify(text)
    return {
        "id": "",
        "source_agent": agent,
        "type": itype,
        "claim": _claim_from_text(text, Path(rel).name),
        "files_touched": _extract_files(text),
        "evidence": _extract_evidence(text),
        "severity": severity,
        "ts_kst": ts_kst,
        "raw_ref": rel,
    }


def item_from_summary(obj: dict, agent: str, rel: str, ts_kst: str) -> dict:
    exit_code = obj.get("exit")
    turn_failed = obj.get("turnFailed")
    errors = obj.get("eventErrors") or []
    warnings = obj.get("eventWarnings") or []
    brief = obj.get("brief") or Path(rel).parent.name
    claim = f"codex run {brief}: exit={exit_code}, errors={len(errors)}, warnings={len(warnings)}"
    if turn_failed:
        claim += f", turnFailed={_clip(str(turn_failed), 120)}"
    itype = "blocker" if (exit_code not in (0, None) or errors or turn_failed) else "finding"
    severity = "high" if itype == "blocker" else "low"
    ev = [_clip(str(e), 200) for e in (errors + warnings)[:MAX_EVIDENCE]]
    if obj.get("durationMs") is not None:
        ev.append(f"durationMs={obj.get('durationMs')}")
    return {
        "id": "",
        "source_agent": agent,
        "type": itype,
        "claim": _clip(claim),
        "files_touched": [],
        "evidence": ev,
        "severity": severity,
        "ts_kst": ts_kst,
        "raw_ref": rel,
    }


def item_from_jsonl_record(obj: dict, agent: str, rel: str, ts_kst: str) -> dict | None:
    summary = obj.get("summary") or obj.get("text") or obj.get("message") or ""
    if not summary:
        return None
    stamp = f"{obj.get('date', '')} {obj.get('kst', '')}".strip()
    item = {
        "id": "",
        "source_agent": agent,
        "type": "finding",
        "claim": _clip(f"{obj.get('file', '')}: {summary}"),
        "files_touched": _extract_files(str(summary)),
        "evidence": [_clip(f"{rel}: sha12={obj.get('sha12')}", 200)] if obj.get("sha12") else [],
        "severity": "low",
        "ts_kst": stamp if stamp else ts_kst,
        "raw_ref": rel,
    }
    itype, sev = _classify(str(summary))
    if itype != "finding":
        item["type"], item["severity"] = itype, sev
    return item


def item_from_line(line: str, agent: str, rel: str, ts_kst: str) -> dict | None:
    text = _clip(line)
    if len(text) < 12:
        return None
    itype, severity = _classify(line)
    if itype == "fix":  # queue lines are reports/ideas, never applied fixes
        itype = "finding"
    return {
        "id": "",
        "source_agent": agent,
        "type": itype,
        "claim": text,
        "files_touched": _extract_files(line),
        "evidence": _extract_evidence(line)[:2],
        "severity": severity,
        "ts_kst": ts_kst,
        "raw_ref": rel,
    }


def item_from_log(path: Path, agent: str, rel: str, ts_kst: str) -> dict | None:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
    except OSError:
        return None
    fails = [l for l in lines if AGY_FAIL_RE.search(l)]
    claim = f"agy cli log {path.name}: {len(fails)} failure-signature lines in tail"
    return {
        "id": "",
        "source_agent": agent,
        "type": "blocker" if fails else "finding",
        "claim": _clip(claim),
        "files_touched": [],
        "evidence": [_clip(l, 200) for l in fails[:MAX_EVIDENCE]],
        "severity": "high" if fails else "low",
        "ts_kst": ts_kst,
        "raw_ref": rel,
    }


def _iter_spec_files(root: Path, spec):
    """spec: str glob or {glob, mode: file|lines, match: regex}."""
    if isinstance(spec, str):
        yield spec, "file", None
        return
    if isinstance(spec, dict):
        yield spec.get("glob", ""), spec.get("mode", "file"), spec.get("match")


def _expand(root: Path, pattern: str):
    pattern = os.path.expandvars(str(pattern))
    if not pattern:
        return []
    if os.path.isabs(pattern) or re.match(r"^[A-Za-z]:", pattern):
        return sorted(glob.glob(pattern))
    return sorted(glob.glob(str(Path(root) / pattern)))


def collect(root: Path, cfg: dict, agent_filter: str | None = None):
    """Yield (agent_name, item) for every enabled adapter output."""
    adapters = cfg.get("adapters") or {}
    for name, adapter in adapters.items():
        if agent_filter and name != agent_filter:
            continue
        if not isinstance(adapter, dict) or not adapter.get("enabled"):
            continue
        for spec in adapter.get("output_globs") or []:
            for pattern, mode, match in _iter_spec_files(root, spec):
                for fname in _expand(root, pattern):
                    path = Path(fname)
                    if not path.is_file():
                        continue
                    rel = core.rel_to_root(root, path)
                    try:
                        ts = core.dt.datetime.fromtimestamp(
                            path.stat().st_mtime, core.KST
                        ).strftime("%Y-%m-%d %H:%M:%S KST")
                    except OSError:
                        ts = core.kst_now()
                    if mode == "lines":
                        rx = re.compile(match, re.I) if match else None
                        try:
                            lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
                        except OSError:
                            continue
                        for line in lines:
                            if rx and not rx.search(line):
                                continue
                            item = item_from_line(line, name, rel, ts)
                            if item:
                                yield name, item
                    elif path.suffix.lower() == ".json":
                        try:
                            obj = json.loads(path.read_text(encoding="utf-8-sig"))
                        except (OSError, ValueError):
                            continue
                        if isinstance(obj, dict):
                            yield name, item_from_summary(obj, name, rel, ts)
                    elif path.suffix.lower() == ".jsonl":
                        try:
                            lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
                        except OSError:
                            continue
                        for line in lines[-200:]:
                            try:
                                obj = json.loads(line)
                            except ValueError:
                                continue
                            if isinstance(obj, dict):
                                item = item_from_jsonl_record(obj, name, rel, ts)
                                if item:
                                    yield name, item
                    elif path.suffix.lower() == ".log":
                        item = item_from_log(path, name, rel, ts)
                        if item:
                            yield name, item
                    else:
                        try:
                            text = path.read_text(encoding="utf-8-sig", errors="replace")
                        except OSError:
                            continue
                        yield name, item_from_report(text, name, rel, ts)


def cmd_ingest(root: Path, cfg: dict, agent_filter: str | None = None) -> dict:
    inbox_path = core.state_dir(root) / core.INBOX
    existing = {r.get("id"): r for r in core.read_jsonl(inbox_path)}
    added, merged, scanned = 0, 0, 0
    for agent, item in collect(root, cfg, agent_filter):
        scanned += 1
        key = core.dedup_key(item["files_touched"], item["claim"])
        item["id"] = key
        if key in existing:
            row = existing[key]
            known = set(row.get("evidence", []))
            for ev in item.get("evidence", []):
                if ev not in known:
                    row.setdefault("evidence", []).append(ev)
                    known.add(ev)
            row["evidence"] = row["evidence"][:MAX_EVIDENCE]
            row["last_seen_kst"] = core.kst_now()
            merged += 1
        else:
            item["first_seen_kst"] = core.kst_now()
            item["last_seen_kst"] = item["first_seen_kst"]
            item["goal_key"] = core.goal_key(item["files_touched"], item["claim"])
            core.append_jsonl(inbox_path, item)
            existing[key] = item
            added += 1
    if merged:
        core.write_jsonl(inbox_path, list(existing.values()))
    return {
        "schema": "awx.relay-ingest.v1",
        "scanned": scanned,
        "added": added,
        "merged": merged,
        "inbox": str(inbox_path),
        "inbox_total": len(existing),
    }
