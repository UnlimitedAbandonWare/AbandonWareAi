"""Shared state/config helpers for the agent relay collector (stdlib only).

Entry point: ``python -B -m scripts.relay <ingest|triage|brief|status|close>``.
State lives under ``<root>/data/agent-relay`` (inbox.jsonl, queue.jsonl,
closes.jsonl, BOARD.md, briefs/). Config: ``configs/relay/agents.yaml`` —
JSON-compatible YAML parsed with stdlib ``json``. Swapping which agent owns a
role is a config-only edit; no code change.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
KST = dt.timezone(dt.timedelta(hours=9))

STATE_DIR = "data/agent-relay"
CONFIG_PATH = "configs/relay/agents.yaml"
QUEUE_MD = "data/agent-queue/devin.md"
BROADCAST_MD = "data/agent-queue/BROADCAST.md"
INBOX = "inbox.jsonl"
QUEUE = "queue.jsonl"
CLOSES = "closes.jsonl"
BOARD = "BOARD.md"
BRIEFS = "briefs"

ITEM_TYPES = ("finding", "fix", "blocker", "question")
SEVERITIES = ("low", "medium", "high")

# scripts/ holds sibling tools we reuse by import (never re-implemented here).
_SCRIPTS = str(ROOT / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

try:  # reuse existing secret-value patterns (brief_lint.py uses the same source)
    from validate_goal_directive_packets import _SECRET_VALUE_RES as _SECRET_RES
except Exception:  # pragma: no cover - fallback keeps relay usable standalone
    _SECRET_RES = (
        re.compile(r"(?:sk|pk|xox[baprs]|ghp|AIza|ya29)[-_A-Za-z0-9]{8,}"),
        re.compile(r"(?i)(api[_-]?key|token|secret|password|authorization|bearer)\s*[:=]\s*\S+"),
    )

DEFAULT_CONFIG = {
    "schema": "awx.relay-agents.v1",
    "stale_hours": 6,
    "partial_escalation_threshold": 3,
    "roles": {"precise-patch": "codex", "live-verify": "grok-cli", "doc": "grokbot"},
    "routing": {
        "fix": "precise-patch",
        "blocker": "precise-patch",
        "finding": "live-verify",
        "question": "doc",
    },
    "hot_files": {},
    "adapters": {},
}


def kst_now() -> str:
    return dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def epoch_now() -> float:
    return dt.datetime.now(dt.timezone.utc).timestamp()


def kst_parse(value: str):
    """Parse 'YYYY-MM-DD HH:MM:SS KST' back to an aware datetime (KST)."""
    try:
        return dt.datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S KST").replace(tzinfo=KST)
    except (ValueError, AttributeError):
        return None


def load_config(root: Path, config_path: str | None = None) -> dict:
    """Read agents.yaml (JSON-compatible) merged over DEFAULT_CONFIG."""
    path = Path(config_path) if config_path else Path(root) / CONFIG_PATH
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        user = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        user = {}
    if isinstance(user, dict):
        for key, value in user.items():
            if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                cfg[key].update(value)
            else:
                cfg[key] = value
    cfg["_path"] = str(path)
    return cfg


def mask(text: str) -> str:
    """Mask secret-shaped values before anything is persisted."""
    if not isinstance(text, str):
        return text
    for pattern in _SECRET_RES:
        text = pattern.sub("<masked>", text)
    return text


def norm_claim(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def dedup_key(files_touched, claim: str) -> str:
    """sha256(sorted files + normalized claim)[:16] — stable across runs."""
    payload = {
        "claim": norm_claim(claim),
        "files": sorted({str(f).replace("\\", "/").lower() for f in files_touched or []}),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def goal_key(files_touched, claim: str) -> str:
    """Coarser key for 'same goal' PARTIAL counting: first 8 claim words."""
    head = " ".join(norm_claim(claim).split()[:8])
    payload = {"g": head, "files": sorted({str(f).lower() for f in files_touched or []})}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def sha12(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]


def rel_to_root(root: Path, path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(path)


def state_dir(root: Path) -> Path:
    return Path(root) / STATE_DIR


def read_jsonl(path: Path):
    rows = []
    path = Path(path)
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def write_jsonl(path: Path, rows) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    path.write_text(text, encoding="utf-8")


def append_jsonl(path: Path, row) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def emit(result: dict, code: int = 0) -> int:
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()
    return code
