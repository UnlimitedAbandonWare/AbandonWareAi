#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/awx_hyperconnect_relay.py — Four-surface signal, postprocess & memory relay.

Connects GPT Pro Web, Antigravity Desktop, Codex Desktop, and UnlimitedAbandon DOT
by composing existing Orchestra, task_context, and sentinel primitives.
Stdlib-first, Python -B safe, zero git writes, zero network/paid calls, zero secret reads.

수동 인계는 intake에 --task-id, --directive-id, --bridge-file, --bridge-at,
--author-surface를 지정해 먼저 확인한다. 같은 입력에 --delivered와
--expect-sha256 <미리보기의 directiveSha256>을 추가해야 로컬 수신을 기록한다.
이때 출처는 사용자가 지정한 값이며 다른 앱의 인증이나 수신을 증명하지 않는다.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

SCHEMA = "awx.hyperconnect-signal.v1"
LEDGER_SCHEMA = "awx.hyperconnect-ledger.v1"
CONTEXT_SCHEMA = "awx.hyperconnect-golden-context.v1"
REPO_URL = "https://github.com/UnlimitedAbandonWare/AbandonWareAi"
SURFACES = ("gptpro_web", "antigravity_desktop", "codex_desktop", "chatgpt_dot", "local_codex_dot")
COMPLETION_STATES = ("COMPLETED", "PARTIAL", "FAILED", "UNVERIFIED")
APPROVAL_MODES = ("read-only", "verify-only", "bounded-local-edit")
ACK_STAGE_RANK = {"READ": 1, "APPLIED": 2, "USER_REACHED": 3}
SIGNAL_STATE_RANK = {"GENERATED": 0, "VERIFIED": 1, "PUBLISHED": 2, "ACKNOWLEDGED": 3, "APPLIED": 4, "USER_REACHED": 5}
MAX_HOPS = 4
HEX12_RE = re.compile(r"^[0-9a-f]{12}$")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$")
CTRL_RE = re.compile(r"[\x00-\x1f]+")
SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{16,}|"
    r"\bAIza[0-9A-Za-z_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{16,}|\bxox[baprs]-[A-Za-z0-9-]{10,}|"
    r"(?i:authorization\s*:\s*bearer\s+\S+)|"
    r"(?i:(?:api[_-]?key|secret[_-]?key|password|passwd|access[_-]?token|refresh[_-]?token))\s*[:=]\s*['\"]?\S{8,}"
)
WIN_PATH_RE = re.compile(r"(?i)\b[a-z]:[\\/][^\s\"'`]+")
GIT_MEMORY_PRIVATE_RE = re.compile(
    r"(?i)(?:\b[a-z]:[\\/]|\\\\|\b(?:session|thread|run)[_-]?id\s*[:=]|"
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|https?://[^\s/@]+:[^\s/@]+@)"
)
EXTENDED_TOMBSTONE_RES = (
    ("retired_neon_model", re.compile(r"(?i)\bgemini[-_ ]?4[-_ ]?neon\b|\bneon\s+(?:primary|commander|fallback|extra\s+high)\b")),
    ("retired_groq_api", re.compile(r"(?i)\bapi\.groq\.com\b|\bgroq_api_key\b|\bgroq\s+(?:provider|route|fallback)\b")),
    ("retired_duckduckgo", re.compile(r"(?i)\bduckduckgo\b|\bddg[-_ ]?(?:search|adapter|fallback)\b")),
    ("cancelled_live_jev", re.compile(r"(?i)\bjev_mode\s*[:=]\s*['\"]?live\b|\benable\s+live\s+jev\b")),
    ("retired_agy_headless", re.compile(r"(?i)\bAgyAutoTriggerTick\b|\bheadless\s+antigravity\b")),
    ("forbidden_devin_paid_tier", re.compile(r"(?i)\bswe-2-1-[a-z0-9-]*lightning\b|--cloud\b")),
    ("superseded_cap_numbers", re.compile(
        r"(?i)\b(?:devin\s*(?:cap|max|limit|=)\s*(?:1|2|3|5|6|10|12|15|40|60|999)|"
        r"devinMin\s*=\s*(?:3|15)|codex\s*(?:cap|max|=)\s*(?:2|3|5|10|20|24))\b"
    )),
)
SIGNAL_ONLY_PREFIXES = (
    "data/agent-handoff/", "var/awx-hyperconnect/", ".ai-context/",
    "LATEST.md", "CHECKPOINT.json", "DELTA.json", "SOURCE_MAP.json", "SIGNAL.json", "LATEST_HANDOFF.md",
)


class HyperconnectError(ValueError):
    """Deterministic validation, integrity, or loop-guard error."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonical_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_strict_json(raw: bytes | str) -> dict[str, Any]:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw

    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, val in pairs:
            if key in out:
                raise HyperconnectError(f"duplicate-json-key:{key}")
            out[key] = val
        return out

    parsed = json.loads(text, object_pairs_hook=unique_pairs)
    if not isinstance(parsed, dict):
        raise HyperconnectError("json-object-required")
    return parsed


def sanitize_rel_text(text: str, root: Path = REPO_ROOT) -> str:
    cleaned = CTRL_RE.sub(" ", text)
    cleaned = cleaned.replace(str(root.resolve()) + "\\", "").replace(root.resolve().as_posix() + "/", "")
    cleaned = WIN_PATH_RE.sub("<redacted-local-path>", cleaned)
    if SECRET_RE.search(cleaned):
        raise HyperconnectError("secret-pattern-refused")
    return cleaned.strip()


def assert_secret_free(payload: Any, where: str = "payload") -> None:
    if SECRET_RE.search(json.dumps(payload, ensure_ascii=False)):
        raise HyperconnectError(f"secret-pattern-refused:{where}")


def normalize_rel_path(root: Path, rel_path: str) -> str:
    cand = Path(rel_path)
    if cand.is_absolute() or ".." in cand.parts:
        raise HyperconnectError(f"unsafe-path:{rel_path}")
    if any(p.lower() in {".git", ".secrets", ".codex", "auth.json"} or p.lower().startswith(".env") for p in cand.parts):
        raise HyperconnectError(f"protected-path:{rel_path}")
    if not (root / cand).resolve().is_relative_to(root.resolve()):
        raise HyperconnectError(f"path-escape:{rel_path}")
    return cand.as_posix()


def file_sha256(root: Path, rel_path: str) -> str | None:
    target = root / normalize_rel_path(root, rel_path)
    return sha256_hex(target.read_bytes()) if (target.is_file() and not target.is_symlink()) else None


def _binding_matches(root: Path, path: str, expected: object) -> bool:
    actual = file_sha256(root, path)
    return actual is not None and actual == expected


def run_git_ro(root: Path, args: list[str], timeout: int = 15) -> tuple[int, str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"}
    try:
        proc = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
        return proc.returncode, proc.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


@contextmanager
def store_lock(store_dir: Path, timeout_sec: float = 4.0):
    store_dir.mkdir(parents=True, exist_ok=True)
    lock_file = store_dir / ".hyperconnect.lock"
    deadline = time.monotonic() + timeout_sec
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()}:{utc_now()}".encode("utf-8"))
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise HyperconnectError("store-lock-timeout") from None
            try:
                if (datetime.now(timezone.utc).timestamp() - lock_file.stat().st_mtime) > 30.0:
                    lock_file.unlink(missing_ok=True)
            except OSError:
                pass
            time.sleep(0.02)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
        lock_file.unlink(missing_ok=True)


def atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as fh:
            tmp_path = Path(fh.name)
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, dest)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def load_ledger(store_dir: Path) -> dict[str, Any]:
    path = store_dir / "ledger.json"
    if not path.is_file():
        return {"schema": LEDGER_SCHEMA, "directives": {}, "signals": {}, "slotPins": {}, "stopDigests": [], "quarantine": []}
    return parse_strict_json(path.read_bytes())


def save_ledger(store_dir: Path, ledger: dict[str, Any]) -> None:
    atomic_write_bytes(store_dir / "ledger.json", canonical_bytes(ledger))


def probe_prerequisites(root: Path = REPO_ROOT) -> dict[str, Any]:
    rc_br, branch = run_git_ro(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    rc_hd, head = run_git_ro(root, ["rev-parse", "HEAD"])
    b_name = branch if rc_br == 0 and branch else "unknown"
    rc_rm, remote_sha = run_git_ro(root, ["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{b_name}"])
    on_remote = bool(rc_hd == 0 and rc_rm == 0 and head and remote_sha and run_git_ro(root, ["merge-base", "--is-ancestor", head, remote_sha])[0] == 0)
    tg_ok = False
    try:
        import grok_telegram_absorb as tg  # type: ignore
        tg_ok = bool(tg.verify_absorption().get("all_pass"))
    except Exception:
        pass
    daily_dir = root / "var/git-autocommit/daily"
    daily = sorted(p.name for p in daily_dir.glob("*.json"))[-3:] if daily_dir.is_dir() else []
    return {
        "schema": "awx.hyperconnect-prereq-probe.v1", "probedAtUtc": utc_now(),
        "git": {"branch": b_name, "localHead": head if rc_hd == 0 else None, "remoteSha": remote_sha if rc_rm == 0 else None, "localHeadPublishedOnRemote": on_remote, "sharedContextWorkflowPresent": (root / ".github/workflows/shared-context.yml").is_file(), "postCommitHookPresent": (root / ".githooks/post-commit").is_file()},
        "telegramGitPrerequisite": {"grokTelegramSkillsAbsorbed": tg_ok, "telegramGitAutoPushApplied": False, "dailyLocalGitAutoCommitReceipts": daily, "legacyRootSignalFilesPresent": {"LATEST_HANDOFF.md": (root / "LATEST_HANDOFF.md").is_file(), "SIGNAL.json": (root / "SIGNAL.json").is_file()}},
        "surfaces": {
            "antigravityDesktop": {"hooksConfigured": (root / ".agents/hooks.json").is_file()},
            "codexDesktop": {"localWorkspaceAccess": True, "codexConfigPresent": (Path.home() / ".codex/config.toml").is_file(), "orchestraInboxPresent": (root / "data/agent-handoff/orchestra/inbox").is_dir()},
            "localCodexDot": {"memsyncPresent": (root / "scripts/memsync.py").is_file(), "dotOutboxPresent": (root / "data/agent-handoff/DOT_OUTBOX.md").is_file()},
            "openaiCloudDot": {"directLocalApiAvailable": False, "deliveryMode": "COMMIT_LINK_OR_REDACTED_RELAY_CARD", "agyDotRelayPresent": (root / "scripts/agy_dot_relay.py").is_file()},
        },
    }


def resolve_github_links(root: Path, branch: str, source_sha: str, paths: list[str]) -> dict[str, Any]:
    rc_rm, remote_sha = run_git_ro(root, ["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"])
    if rc_rm != 0 or not HEX40_RE.fullmatch(remote_sha):
        return {"remoteSha": None, "commitReachable": False, "links": [], "unpublishedPaths": list(paths)}
    commit_ok = run_git_ro(root, ["merge-base", "--is-ancestor", source_sha, remote_sha])[0] == 0
    links, unpublished, anchor_sha = [], [], (source_sha if commit_ok else remote_sha)
    for rel in paths:
        norm = normalize_rel_path(root, rel)
        rc_ls, line = run_git_ro(root, ["ls-tree", anchor_sha, "--", norm])
        parts = line.split()
        remote_oid = parts[2] if (rc_ls == 0 and len(parts) >= 4 and parts[1] == "blob") else None
        rc_hb, local_oid = run_git_ro(root, ["hash-object", "--no-filters", "--", norm]) if (root / norm).is_file() else (1, "")
        if remote_oid and rc_hb == 0 and remote_oid == local_oid:
            links.append({"path": norm, "blobSha": remote_oid, "url": f"{REPO_URL}/blob/{anchor_sha}/{norm}"})
        else:
            unpublished.append(norm)
    ctx_ref_ok = run_git_ro(root, ["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/ai-context/{branch}"])[0] == 0
    return {
        "remoteSha": remote_sha, "commitReachable": commit_ok,
        "commitUrl": f"{REPO_URL}/commit/{source_sha}" if commit_ok else None,
        "sharedContextCheckpointUrl": f"{REPO_URL}/blob/ai-context/{branch}/CHECKPOINT.json" if ctx_ref_ok else None,
        "links": links, "unpublishedPaths": unpublished,
    }


def is_signal_publication_commit(commit_message: str, changed_paths: list[str]) -> bool:
    msg = (commit_message or "").strip().lower()
    if "[awx-signal-publish]" in msg or msg.startswith("git-memory ") or msg.startswith("chore(ai-context)"):
        return True
    cleaned = [p.strip().replace("\\", "/").lstrip("/") for p in changed_paths if p.strip()]
    return bool(cleaned) and all(any(p == pref.rstrip("/") or p.startswith(pref) for pref in SIGNAL_ONLY_PREFIXES) for p in cleaned)


def _bridge_reference(root: Path, path: Path, at: str) -> dict[str, Any]:
    """명시한 인계 한 건의 위치와 지문만 반환한다. 본문과 전체 경로는 저장하지 않는다."""
    if not re.fullmatch(r"Context-Bridge-[0-9]{8}\.md", path.name) or path.drive.startswith("\\\\"):
        raise HyperconnectError("invalid-bridge-file")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} KST", at):
        raise HyperconnectError("invalid-bridge-time")
    try:
        path = path.absolute()
        if any(part.lower().startswith((".secrets", ".env")) or part.lower() in {".git", ".codex", ".aws"}
               for part in path.parts):
            raise HyperconnectError("protected-bridge-path")
        if any(p.is_symlink() or getattr(p.lstat(), "st_file_attributes", 0) & 0x400
               for p in (*reversed(path.parents), path)) or not path.is_file():
            raise HyperconnectError("unsafe-bridge-path")
        with path.open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise HyperconnectError("bridge-size-limit")
        lines = data.decode("utf-8-sig").replace("\r\n", "\n").splitlines(keepends=True)
    except (OSError, UnicodeError):
        raise HyperconnectError("bridge-read-failed") from None
    headings = [i for i, line in enumerate(lines) if re.match(r"^#{1,6}[ \t]+", line)]
    matches = [i for i in headings if re.match(r"^#{1,6}[ \t]+" + re.escape(at) + r"(?=\s|$)", lines[i])]
    if len(matches) != 1:
        raise HyperconnectError("bridge-section-missing-or-ambiguous")
    start = matches[0]
    end = next((i for i in headings if i > start), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    if end == start + 1:
        raise HyperconnectError("bridge-section-empty")
    br, branch = run_git_ro(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    rc, head = run_git_ro(root, ["rev-parse", "HEAD"])
    if br or rc or branch == "HEAD" or not re.fullmatch(r"[\w./-]+", branch) or not HEX40_RE.fullmatch(head):
        raise HyperconnectError("bridge-local-source-unresolved")
    return {"file": path.name, "atKst": at, "startLine": start + 1, "endLine": end,
            "sectionSha256": sha256_hex("".join(lines[start:end]).encode("utf-8")),
            "localBranch": branch, "localHead": head}


def intake_directive(
    store_dir: Path, *, directive_id: str, task_id: str, directive_text: str,
    author_surface: str = "gptpro_web", target_executor: str = "antigravity_desktop",
    parent_task_id: str | None = None, approval_mode: str = "bounded-local-edit", delivered: bool = False,
    bridge_file: Path | None = None, bridge_at: str = "", expect_sha256: str = "", root: Path = REPO_ROOT,
) -> dict[str, Any]:
    if not all(SAFE_ID_RE.fullmatch(x) for x in (directive_id, task_id)) or (
            parent_task_id is not None and not SAFE_ID_RE.fullmatch(parent_task_id)):
        raise HyperconnectError("invalid-directive-or-task-id")
    if author_surface not in SURFACES or target_executor not in SURFACES or approval_mode not in APPROVAL_MODES:
        raise HyperconnectError("invalid-surface-or-approval-mode")
    identity = {"directiveId": directive_id, "taskId": task_id, "parentTaskId": parent_task_id,
                "authorSurface": author_surface, "targetExecutor": target_executor, "approvalMode": approval_mode}
    if bridge_file is not None:
        if directive_text or author_surface not in ("gptpro_web", "chatgpt_dot"):
            raise HyperconnectError("invalid-bridge-source")
        identity.update(targetExecutor="codex_desktop", approvalMode="read-only",
                        bridgeRef=_bridge_reference(root, bridge_file, bridge_at),
                        localAckOnly=True, liveCrossProductVerified=False)
        assert_secret_free(identity)
        digest = sha256_hex(canonical_bytes(identity))
        # 미리보기만으로는 전달이나 실행을 기록하지 않는다.
        if (delivered or expect_sha256) and expect_sha256 != digest:
            raise HyperconnectError("bridge-preview-digest-mismatch")
        if not delivered:
            return {**identity, "state": "PREVIEW", "directiveSha256": digest}
    else:
        if bridge_at or expect_sha256:
            raise HyperconnectError("bridge-file-required")
        digest = sha256_hex(sanitize_rel_text(directive_text).encode("utf-8"))
    now = utc_now()
    with store_lock(store_dir):
        ledger = load_ledger(store_dir)
        prev = ledger["directives"].get(directive_id)
        if prev and prev["directiveSha256"] != digest:
            raise HyperconnectError("directive-id-digest-conflict")
        if prev and (prev.get("bridgeRef") != identity.get("bridgeRef")
                     or any(prev.get(k) != v for k, v in identity.items())):
            raise HyperconnectError("directive-scope-conflict")
        if prev and (not delivered or prev["deliveredAtUtc"] is not None):
            return dict(prev)
        rec = prev or {**identity, "directiveSha256": digest, "authoredAtUtc": now, "deliveredAtUtc": None,
                       "appliedAtUtc": None, "appliedExecutionId": None, "state": "DIRECTIVE_AUTHORED"}
        if delivered and rec["deliveredAtUtc"] is None:
            rec["deliveredAtUtc"] = now
        if rec["state"] != "APPLIED_BY_EXECUTOR" and delivered:
            rec["state"] = "DELIVERED_TO_EXECUTOR"
        ledger["directives"][directive_id] = rec
        save_ledger(store_dir, ledger)
    return dict(rec)


def _within_task(item: dict[str, Any], task_id: str | None) -> bool:
    # This relay has a task identity only. It cannot authenticate private scopes.
    if any(key in item for key in ("userId", "sessionId", "graphId", "user_id", "session_id", "graph_id")):
        return False
    return all(key not in item or (bool(task_id) and item[key] == task_id)
               for key in ("taskId", "task_id"))


def evaluate_receipts(root: Path, receipts: list[dict[str, Any]], *, task_id: str | None = None) -> tuple[list[dict[str, Any]], bool, str]:
    evaluated: list[dict[str, Any]] = []
    all_fresh_pass = bool(receipts)
    for item in receipts:
        if not _within_task(item, task_id):
            evaluated.append({"command": "", "exitCode": None, "verdict": "SCOPE_MISMATCH",
                              "testsRan": 0, "driftedFiles": [], "boundFileCount": 0})
            all_fresh_pass = False
            continue
        cmd = sanitize_rel_text(str(item.get("command") or ""), root)[:220]
        exit_code, is_summary_only = item.get("exitCode"), bool(item.get("summaryOnly", False))
        bound_files = item.get("boundFiles") if isinstance(item.get("boundFiles"), dict) else {}
        drifted = [p for p, exp in bound_files.items() if not _binding_matches(root, p, exp)]
        valid_int = isinstance(exit_code, int) and not isinstance(exit_code, bool)
        if is_summary_only or not valid_int:
            verdict, all_fresh_pass = ("UNVERIFIED_SUMMARY" if is_summary_only else "NOT_RUN"), False
        elif exit_code != 0:
            verdict, all_fresh_pass = "FAILED", False
        elif drifted:
            verdict, all_fresh_pass = "STALE_PASS", False
        elif not bound_files:
            verdict, all_fresh_pass = "UNBOUND_PASS", False
        else:
            verdict = "VERIFIED_PASS"
        evaluated.append({"command": cmd, "exitCode": exit_code if valid_int else None, "verdict": verdict, "testsRan": int(item.get("testsRan") or 0), "driftedFiles": drifted, "boundFileCount": len(bound_files)})
    return evaluated, all_fresh_pass, sha256_hex(canonical_bytes(evaluated))


def collect_active_sibling_work(root: Path, exclude_task: str = "", fast_only: bool = False) -> dict[str, Any]:
    leases_out: list[dict[str, Any]] = []
    lease_script = root / "scripts/agent_scope_lease.py"
    if not fast_only and lease_script.is_file():
        try:
            proc = subprocess.run([sys.executable, "-B", str(lease_script), "who", "--all", "--no-cache"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3.0)
            if proc.returncode == 0:
                doc = json.loads(proc.stdout)
                for cl in (doc.get("openClaims") or doc.get("claims") or []):
                    if not cl.get("released") and cl.get("taskId") != exclude_task:
                        leases_out.append({"taskId": str(cl.get("taskId"))[:80], "agent": str(cl.get("agent"))[:40], "targets": [str(t) for t in (cl.get("targets") or [])[:6]]})
        except Exception:
            pass
    intents_out: list[dict[str, str]] = []
    board = root / "data/agent-intents/BOARD.md"
    if board.is_file():
        for line in board.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("|") and "---" not in line and "Session | Agent" not in line:
                cols = [c.strip() for c in line.strip("|").split("|")]
                if len(cols) >= 6 and cols[2] in {"ACTIVE", "WAITING"} and cols[0] != exclude_task:
                    intents_out.append({"session": cols[0][:64], "agent": cols[1][:24], "status": cols[2], "paths": cols[5][:140]})
    return {"foreignLeaseCount": len(leases_out), "foreignLeases": leases_out[:8], "activeIntents": intents_out[:10], "leaseScanSkipped": fast_only}


def _normalize_files_and_context(root: Path, task_id: str, modified_files: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str], dict[str, Any] | None]:
    norm_files, rel_paths, tc_card = [], [], None
    for f in modified_files:
        norm_p = normalize_rel_path(root, str(f["path"]))
        rel_paths.append(norm_p)
        norm_files.append({"path": norm_p, "preimageSha256": f.get("preimageSha256"), "postimageSha256": f.get("postimageSha256") or file_sha256(root, norm_p), "summary": sanitize_rel_text(str(f.get("summary") or "updated"), root)[:160]})
    if rel_paths:
        try:
            import task_context as tc  # type: ignore
            tc_card = tc.relay_card(root, task_id, rel_paths)
        except Exception:
            pass
    return norm_files, rel_paths, tc_card


def build_signal_envelope(
    root: Path, *, task_id: str, execution_id: str, revision: int, actor_role: str,
    actor_surface: str, purpose: str, latest_requirements: list[str], modified_files: list[dict[str, Any]],
    completion_state: str, receipts: list[dict[str, Any]], design_deltas: list[str],
    open_issues: list[str], next_action: str, parent_task_id: str | None = None,
    directive_id: str | None = None, publication_sha: str | None = None,
    hop_trail: list[str] | None = None, approval_mode: str = "read-only", fast_stop_mode: bool = False,
    journal_sha256: str | None = None, observation_sha256: str | None = None,
) -> dict[str, Any]:
    if not SAFE_ID_RE.fullmatch(task_id) or not SAFE_ID_RE.fullmatch(execution_id):
        raise HyperconnectError("invalid-task-or-execution-id")
    if completion_state not in COMPLETION_STATES or actor_surface not in SURFACES or approval_mode not in APPROVAL_MODES:
        raise HyperconnectError("invalid-state-surface-or-scope")
    if publication_sha is not None and not HEX40_RE.fullmatch(publication_sha):
        raise HyperconnectError("publication-sha-must-be-40-hex")
    trail = list(hop_trail or [actor_surface])
    if len(trail) > MAX_HOPS or len(set(trail)) != len(trail):
        raise HyperconnectError("signal-hop-cycle-or-cap-exceeded")
    if journal_sha256 is not None and observation_sha256 is not None:
        raise HyperconnectError("ambiguous-local-source")
    local_digest = observation_sha256 if observation_sha256 is not None else journal_sha256
    if local_digest is not None:
        # 대화별 저널에는 다른 작업의 게시판, 원격 참조, 경로를 수집하지 않는다.
        if not HEX64_RE.fullmatch(local_digest) or modified_files or receipts or publication_sha:
            raise HyperconnectError("invalid-local-journal")
        _, branch = run_git_ro(root, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=1)
        _, head = run_git_ro(root, ["rev-parse", "HEAD"], timeout=1)
        branch = branch or "unknown"
        siblings = {"foreignLeaseCount": None, "foreignLeases": [], "activeIntents": [], "leaseScanSkipped": True}
        gh_info = {"remoteSha": None, "commitReachable": False, "links": [], "unpublishedPaths": []}
    else:
        _, branch = run_git_ro(root, ["rev-parse", "--abbrev-ref", "HEAD"])
        _, head = run_git_ro(root, ["rev-parse", "HEAD"])
    source_sha = head if HEX40_RE.fullmatch(head) else "0" * 40
    norm_files, rel_paths, tc_card = _normalize_files_and_context(root, task_id, modified_files)
    eval_recs, verified_ok, ev_sha = evaluate_receipts(root, receipts, task_id=task_id)
    if local_digest is None:
        gh_info = resolve_github_links(root, branch or "codex/owned-runtime-browser-restart", source_sha, rel_paths)
        siblings = collect_active_sibling_work(root, exclude_task=task_id, fast_only=fast_stop_mode)
    now = utc_now()
    pub_reachable = bool(publication_sha and gh_info["remoteSha"] and gh_info["commitReachable"] and run_git_ro(root, ["merge-base", "--is-ancestor", publication_sha, gh_info["remoteSha"]])[0] == 0)
    completed_ts = now if completion_state in {"COMPLETED", "PARTIAL", "FAILED"} else None
    verified_ts, published_ts = (now if verified_ok else None), (now if pub_reachable else None)
    sig_id = sha256_hex(canonical_bytes({"taskId": task_id, "executionId": execution_id, "revision": int(revision), "parentTaskId": parent_task_id, "sourceSha": source_sha, "files": norm_files, "completionState": completion_state, "evidenceSha256": ev_sha}))[:16]
    envelope = {
        "schema": SCHEMA, "signalId": sig_id, "taskId": task_id, "executionId": execution_id, "revision": int(revision),
        "parentTaskId": parent_task_id, "directiveId": directive_id, "branch": branch or "codex/owned-runtime-browser-restart",
        "sourceSha": source_sha, "publicationSha": publication_sha if published_ts else None, "evidenceSha256": ev_sha,
        "signalState": "PUBLISHED" if published_ts else ("VERIFIED" if verified_ts else "GENERATED"), "completionState": completion_state,
        "timestamps": {"createdAtUtc": now, "completedAtUtc": completed_ts, "verifiedAtUtc": verified_ts, "githubPublishedAtUtc": published_ts, "ackAtUtc": None},
        "actor": {"role": sanitize_rel_text(actor_role, root)[:40], "surface": actor_surface},
        "hopTrail": trail, "ack": {"acknowledged": False, "receivers": {}},
        "approvalScope": {"mode": approval_mode, "grantsGitCommit": False, "grantsGitPush": False, "grantsCodeEdit": False, "grantsPaidApi": False},
        "payload": {
            "purpose": sanitize_rel_text(purpose, root)[:240], "latestUserRequirements": [sanitize_rel_text(x, root)[:180] for x in latest_requirements[:6]],
            "modifiedFiles": norm_files, "verificationReceipts": eval_recs, "designVsImplDelta": [sanitize_rel_text(x, root)[:200] for x in design_deltas[:6]],
            "openIssues": [sanitize_rel_text(x, root)[:200] for x in open_issues[:6]], "nextAction": sanitize_rel_text(next_action, root)[:220],
            "activeSiblingWork": siblings,
            "github": gh_info, "taskContextRelay": tc_card,
        },
    }
    if journal_sha256 is not None:
        envelope["payload"]["journalSha256"] = journal_sha256
    if observation_sha256 is not None:
        envelope["payload"]["observationSha256"] = observation_sha256
    assert_secret_free(envelope, "signal-envelope")
    return envelope


def render_latest_handoff_md(envelope: dict[str, Any]) -> str:
    p, ts, gh = envelope["payload"], envelope["timestamps"], envelope["payload"]["github"]
    lines = [
        f"# LATEST_HANDOFF — {envelope['taskId']} (r{envelope['revision']})", "",
        f"- **Signal / Execution**: `{envelope['signalId']}` / `{envelope['executionId']}` (`parent={envelope['parentTaskId'] or 'none'}`)",
        f"- **Actor & State**: `{envelope['actor']['role']}@{envelope['actor']['surface']}` | completion=`{envelope['completionState']}` | signal=`{envelope['signalState']}`",
        f"- **Branch & Source SHA**: `{envelope['branch']}` @ `{envelope['sourceSha']}` (remote=`{gh['remoteSha'] or 'unobserved'}`, reachable=`{gh['commitReachable']}`)",
        f"- **Timestamps**: completed=`{ts['completedAtUtc']}` | verified=`{ts['verifiedAtUtc']}` | published=`{ts['githubPublishedAtUtc']}` | ack=`{ts['ackAtUtc']}`",
        f"- **Approval Scope**: mode=`{envelope['approvalScope']['mode']}` (gitCommit=false, gitPush=false, codeEdit=false, paidApi=false)",
        f"- **Purpose**: {p['purpose']}", "", "## Modified Files & Postimages",
    ]
    for f in p["modifiedFiles"][:8] or [{"path": "(none)", "postimageSha256": "-", "summary": "read-only / no file mutation"}]:
        lines.append(f"- `{f['path']}` (`sha256={(f.get('postimageSha256') or '-')[:16]}`) — {f['summary']}")
    lines.append("\n## Verification Receipts")
    for r in p["verificationReceipts"][:6] or [{"command": "(none)", "verdict": "NOT_RUN", "exitCode": None, "testsRan": 0}]:
        lines.append(f"- `{r['verdict']}` (exit=`{r['exitCode']}`, tests=`{r['testsRan']}`): `{r['command']}`")
    if p["designVsImplDelta"]:
        lines.extend(["\n## Design vs Implementation Delta", *[f"- {d}" for d in p["designVsImplDelta"][:4]]])
    sib = p["activeSiblingWork"]
    lines.extend(["\n## Open Issues & Next Executor Action", *[f"- [Open] {o}" for o in p["openIssues"][:4]], f"- **Next Action**: `{p['nextAction']}`", f"- **Active Sibling Work**: foreignLeases={sib['foreignLeaseCount']}, activeBoardIntents={len(sib['activeIntents'])}"])
    if gh["links"]:
        lines.extend(["\n## Verified GitHub Links", *[f"- [{lk['path']}]({lk['url']})" for lk in gh["links"][:6]]])
    elif gh["unpublishedPaths"]:
        lines.append(f"\n> Note: {len(gh['unpublishedPaths'])} path(s) are LOCAL_ONLY_UNPUBLISHED on `{gh['remoteSha'] or 'origin'}`; use Codex/DOT local relay card.")
    return "\n".join(lines)[:3200] + "\n"


def _latest_task_signal(ledger: dict[str, Any], out_dir: Path, task: str) -> str | None:
    latest = ledger.get("latestByTask", {}).get(task)
    if latest:
        return latest
    # 기존 대장은 전체 최신 신호 또는 작업별 파일로 확인한다.
    last = ledger.get("latestSignalId")
    if ledger["signals"].get(last, {}).get("envelope", {}).get("taskId") == task:
        return last
    path = out_dir / "tasks" / task / "SIGNAL.json"
    return parse_strict_json(path.read_bytes()).get("signalId") if path.is_file() else None


def _write_current_views(ledger: dict[str, Any], out_dir: Path, env: dict[str, Any]) -> None:
    """대장 잠금 안에서 최신 신호의 누락되거나 달라진 파일만 복구한다."""
    task, sid = env["taskId"], env["signalId"]
    folders = [out_dir] if ledger.get("latestSignalId") == sid else []
    if _latest_task_signal(ledger, out_dir, task) == sid:
        folders.append(out_dir / "tasks" / task)
    for folder in folders:
        for name, body in (("SIGNAL.json", canonical_bytes(env)),
                           ("LATEST_HANDOFF.md", render_latest_handoff_md(env).encode("utf-8"))):
            path = folder / name
            if not path.is_file() or path.read_bytes() != body:
                atomic_write_bytes(path, body)


def _same_handoff(old: dict[str, Any], new: dict[str, Any]) -> bool:
    # 신호 ID에는 포함되지 않은 작업 지시, 문제 기록과 다음 조치도 비교한다.
    fields = ("directiveId", "actor", "branch", "approvalScope", "hopTrail", "publicationSha")
    payload = ("purpose", "latestUserRequirements", "designVsImplDelta", "openIssues", "nextAction")
    return (all(old.get(k) == new.get(k) for k in fields)
            and all(old["payload"].get(k) == new["payload"].get(k) for k in payload))


def postprocess_and_store(root: Path, store_dir: Path, out_dir: Path, envelope: dict[str, Any], *, commit_message: str = "", commit_paths: list[str] | None = None) -> dict[str, Any]:
    if (commit_message or commit_paths) and is_signal_publication_commit(commit_message, commit_paths or []):
        return {"status": "SIGNAL_COMMIT_LOOP_SUPPRESSED", "signalId": envelope["signalId"]}
    sig_id, slot_key = envelope["signalId"], f"{envelope['taskId']}|{envelope['executionId']}|r{envelope['revision']}"
    with store_lock(store_dir):
        ledger = load_ledger(store_dir)
        existing = ledger["signals"].get(sig_id)
        pinned = ledger["slotPins"].get(slot_key)
        if existing and _same_handoff(existing["envelope"], envelope):
            existing["duplicateCount"] = int(existing.get("duplicateCount") or 0) + 1
            save_ledger(store_dir, ledger)
            _write_current_views(ledger, out_dir, existing["envelope"])
            return {"status": "DUPLICATE_SUPPRESSED", "signalId": sig_id, "signalState": existing["envelope"]["signalState"]}
        if existing or (pinned and pinned != sig_id):
            ledger["quarantine"].append({"slotKey": slot_key, "signalId": sig_id, "reason": "conflicting-slot-digest"})
            save_ledger(store_dir, ledger)
            return {"status": "HOLD_CONFLICTING_DIGEST", "signalId": sig_id, "pinnedSignalId": pinned}
        current = _latest_task_signal(ledger, out_dir, envelope["taskId"])
        prior = ledger["signals"].get(current, {}).get("envelope", {})
        if prior.get("executionId") == envelope["executionId"] and prior["revision"] > envelope["revision"]:
            raise HyperconnectError("superseded-revision")
        if envelope.get("directiveId"):
            drec = ledger["directives"].get(envelope["directiveId"])
            if (drec is None or drec["taskId"] != envelope["taskId"] or drec.get("deliveredAtUtc") is None
                    or drec.get("parentTaskId") != envelope.get("parentTaskId")
                    or drec["targetExecutor"] != envelope["actor"]["surface"]):
                raise HyperconnectError("directive-undelivered-or-task-mismatch")
            ref = drec.get("bridgeRef")
            if ref:
                if (ref["localHead"] != envelope["sourceSha"] or ref["localBranch"] != envelope["branch"]
                        or envelope["approvalScope"]["mode"] != "read-only"):
                    raise HyperconnectError("bridge-source-or-scope-mismatch")
                # 수동 인계 자료를 읽은 사실은 지시 실행이나 외부 반영의 증거가 아니다.
            else:
                drec.update(state="APPLIED_BY_EXECUTOR", appliedAtUtc=envelope["timestamps"]["completedAtUtc"] or utc_now(), appliedExecutionId=envelope["executionId"])
        ledger["slotPins"][slot_key] = sig_id
        ledger["latestSignalId"] = sig_id
        ledger.setdefault("latestByTask", {})[envelope["taskId"]] = sig_id
        ledger["signals"][sig_id] = {"envelope": envelope, "duplicateCount": 0, "relays": {}}
        save_ledger(store_dir, ledger)
        _write_current_views(ledger, out_dir, envelope)
    return {"status": "RECORDED", "signalId": sig_id, "signalState": envelope["signalState"], "signalPath": (out_dir / "SIGNAL.json").as_posix(), "handoffPath": (out_dir / "LATEST_HANDOFF.md").as_posix(), "evidenceSha256": envelope["evidenceSha256"]}


def _find_parent_orchestra_id(ledger: dict[str, Any], env: dict[str, Any], orchestra_store: Path | None) -> str | None:
    best_rev = -1
    candidates: set[str] = set()
    for srec in ledger.get("signals", {}).values():
        senv = srec.get("envelope") or {}
        if (senv.get("signalId") == env["signalId"]
                or senv.get("taskId") != env["taskId"]
                or senv.get("executionId") != env["executionId"]):
            continue
        rev = int(senv.get("revision") or 0)
        oid = str(((srec.get("relays") or {}).get("codex_desktop") or {}).get("orchestraSignalId") or "")
        if rev >= int(env["revision"]) or not HEX12_RE.fullmatch(oid):
            continue
        if orchestra_store is not None and not list(orchestra_store.rglob(f"{oid}.json")):
            continue
        if rev > best_rev:
            best_rev, candidates = rev, {oid}
        elif rev == best_rev:
            candidates.add(oid)
    if len(candidates) > 1:
        raise HyperconnectError("ambiguous-parent-orchestra-signal")
    return next(iter(candidates)) if candidates else None


def relay_to_targets(root: Path, store_dir: Path, out_dir: Path, signal_id: str, targets: list[str], *, orchestra_store: Path | None = None) -> dict[str, Any]:
    with store_lock(store_dir):
        ledger = load_ledger(store_dir)
        rec = ledger["signals"].get(signal_id)
        if rec is None:
            raise HyperconnectError(f"unknown-signal:{signal_id}")
        env, results = rec["envelope"], {}
        if _latest_task_signal(ledger, out_dir, env["taskId"]) != signal_id:
            raise HyperconnectError("superseded-or-unconfirmed-task-signal")
        prior_relays = rec.setdefault("relays", {})
        for target in targets:
            if target not in SURFACES:
                raise HyperconnectError(f"invalid-target-surface:{target}")
            prev_target = prior_relays.get(target) or {}
            if target in env["hopTrail"] or len(env["hopTrail"]) >= MAX_HOPS:
                results[target] = {"status": "CYCLE_BLOCKED", "hopTrail": env["hopTrail"]}
            elif target == "codex_desktop":
                existing_oid = str(prev_target.get("orchestraSignalId") or "")
                parent_oid = _find_parent_orchestra_id(ledger, env, orchestra_store)
                results[target] = _stage_codex_relay(
                    root, out_dir, env, orchestra_store,
                    parent_orch_id=parent_oid,
                    existing_orch_id=existing_oid if HEX12_RE.fullmatch(existing_oid) else None,
                )
            elif target in {"chatgpt_dot", "local_codex_dot"}:
                directive = ledger["directives"].get(env.get("directiveId"), {})
                results[target] = _stage_dot_relay(out_dir, env, target, directive.get("bridgeRef"))
            elif target == "gptpro_web":
                results[target] = _stage_gptpro_git_memory_draft(root, out_dir, env)
            else:
                results[target] = {"status": "STAGED_LOCAL_CARD", "acknowledged": False}
            if prev_target.get("acknowledged") is True:
                results[target]["acknowledged"] = True
                results[target]["status"] = prev_target.get("status", results[target]["status"])
            prior_relays[target] = results[target]
        save_ledger(store_dir, ledger)
    return {"signalId": signal_id, "relays": results}


def _stage_codex_relay(
    root: Path, out_dir: Path, env: dict[str, Any], orchestra_store: Path | None,
    *, parent_orch_id: str | None = None, existing_orch_id: str | None = None,
) -> dict[str, Any]:
    card_path = out_dir / "tasks" / env["taskId"] / "CODEX_RELAY_CARD.json"
    packet = {"schema": "awx.hyperconnect-codex-relay.v1", "signalId": env["signalId"], "taskId": env["taskId"], "executionId": env["executionId"], "revision": env["revision"], "branch": env["branch"], "sourceSha": env["sourceSha"], "evidenceSha256": env["evidenceSha256"], "hopTrail": [*env["hopTrail"], "codex_desktop"], "modifiedFiles": env["payload"]["modifiedFiles"], "verificationReceipts": env["payload"]["verificationReceipts"], "openIssues": env["payload"]["openIssues"], "nextAction": env["payload"]["nextAction"], "parentOrchestraSignalId": parent_orch_id, "deliveryState": "STAGED_AWAITING_CODEX_ACK"}
    atomic_write_bytes(card_path, canonical_bytes(packet))
    orch_id, orch_script = existing_orch_id, root / "scripts/orchestra_signal.py"
    if orch_id is None and orchestra_store is not None and orch_script.is_file():
        cmd = [sys.executable, "-B", str(orch_script), "new", "--store", str(orchestra_store), "--continuation", "--from", "agy", "--to", "codex", "--kind", "verify-finding", "--from-task", env["taskId"], "--summary", f"[hyperconnect:{env['signalId']}] {env['payload']['purpose'][:90]}", "--notes", f"signal={env['signalId']} sha={env['sourceSha'][:12]} next={env['payload']['nextAction'][:120]}"]
        if parent_orch_id:
            cmd.extend(["--parent", parent_orch_id])
        proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
            cand = str(json.loads(proc.stdout).get("id") or "")
            if HEX12_RE.fullmatch(cand):
                orch_id = cand
                if parent_orch_id and orch_id != parent_orch_id:
                    link_cmd = [sys.executable, "-B", str(orch_script), "link", "--store", str(orchestra_store), "--parent", parent_orch_id, "--child", orch_id]
                    subprocess.run(link_cmd, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
    return {"status": "STAGED_AWAITING_ACK", "cardPath": card_path.as_posix(), "orchestraSignalId": orch_id, "parentOrchestraSignalId": parent_orch_id, "acknowledged": False}


def _stage_dot_relay(out_dir: Path, env: dict[str, Any], target: str,
                     bridge_ref: dict[str, Any] | None = None) -> dict[str, Any]:
    dot_path, gh = out_dir / "tasks" / env["taskId"] / f"DOT_RELAY_{target}.md", env["payload"]["github"]
    checks = sorted({r["verdict"] for r in env["payload"]["verificationReceipts"]})
    issues = len(env["payload"]["openIssues"])
    lines = [
        f"# DOT RELAY CARD ({target}) — {env['taskId']} r{env['revision']}",
        f"- signalId: `{env['signalId']}` | sourceSha: `{env['sourceSha']}` | evidenceSha256: `{env['evidenceSha256']}`",
        f"- branch: `{env['branch']}` | directiveId: `{env.get('directiveId') or 'none'}`",
        f"- checks={','.join(checks) or 'NOT_RUN'} | openIssues={issues} | localOnly=true | liveCrossProductVerified=false",
        f"- state: `{env['completionState']}` (`verifiedAt={env['timestamps']['verifiedAtUtc']}`)",
        f"- remoteSha: `{gh['remoteSha'] or 'unobserved'}` (local tracking ref, `commitReachable={gh['commitReachable']}`)",
    ]
    if env["payload"].get("journalSha256"):
        lines.extend([
            f"- journal SHA-256 {env['payload']['journalSha256']}",
            "- 로컬 저널의 보고값. 웹 전달·수신과 실제 반영은 미확인.",
        ])
    elif env["payload"].get("observationSha256"):
        lines.extend([
            f"- observation SHA-256 {env['payload']['observationSha256']}",
            "- 로컬 실패 신호. 해결·외부 수신 미확인.",
        ])
    elif bridge_ref:
        lines.extend([
            f"- 수동 인계 `{bridge_ref['file']}` {bridge_ref['atKst']} ({bridge_ref['startLine']}–{bridge_ref['endLine']}행)",
            f"- 단락 SHA-256 `{bridge_ref['sectionSha256']}`",
            f"- 로컬 추적 참조에서 확인되지 않은 파일 {len(gh['unpublishedPaths'])}개. 웹 수신 및 자동 동기화 미확인.",
        ])
    else:
        lines.append(f"- ackCmd: `python -B scripts/awx_hyperconnect_relay.py ack --signal-id {env['signalId']} --receiver {target} --session-ref <dot-session> --stage READ --evidence-sha256 {env['evidenceSha256']}`")
    body = ("\n".join(lines) + "\n").encode("utf-8")
    if len(body) > 1599:
        raise HyperconnectError("dot-card-metadata-too-large")
    for key in ("nextAction", "purpose"):
        text = GIT_MEMORY_PRIVATE_RE.sub("ref", env["payload"][key])
        line = f"- {key}: {text}\n".encode("utf-8")
        if len(body) + len(line) > 1599:
            line = line[:max(0, 1599 - len(body) - 4)].decode("utf-8", "ignore").encode("utf-8")
            body += line + b"...\n" if line else b""
            break
        body += line
    atomic_write_bytes(dot_path, body)
    result = {"status": "STAGED_AWAITING_ACK", "cardPath": dot_path.as_posix(), "wireBytes": len(body), "acknowledged": False}
    if env["payload"].get("journalSha256") or env["payload"].get("observationSha256"):
        result["cardSha256"] = sha256_hex(body)
    return result


def _stage_gptpro_git_memory_draft(root: Path, out_dir: Path, env: dict[str, Any]) -> dict[str, Any]:
    clean_blobs: dict[str, str] = {}
    for item in env["payload"]["modifiedFiles"]:
        rel = item["path"]
        if (not rel.lower().startswith(("data/", "var/", "scratch/"))
                and _binding_matches(root, rel, item.get("postimageSha256"))):
            rc, line = run_git_ro(root, ["ls-tree", env["sourceSha"], "--", rel])
            parts = line.split()
            rc_blob, working = run_git_ro(root, ["hash-object", "--no-filters", "--", rel])
            if (rc == rc_blob == 0 and len(parts) >= 4 and parts[1] == "blob"
                    and HEX40_RE.fullmatch(working) and parts[2] == working):
                clean_blobs[rel] = parts[2]
    # 일부 파일만 일치하는 변경 묶음을 커밋 전체의 근거로 사용하지 않는다.
    if len(clean_blobs) != len(env["payload"]["modifiedFiles"]):
        clean_blobs.clear()
    safe_role = GIT_MEMORY_PRIVATE_RE.sub("ref", env["actor"]["role"])[:40] or "Carbon"
    draft = {
        "phase": "handoff", "sender": "codex", "recipient": "gptpro", "baseCommit": env["sourceSha"], "sourceCommit": env["sourceSha"], "files": clean_blobs,
        "next": GIT_MEMORY_PRIVATE_RE.sub("ref", env["payload"]["nextAction"])[:240] or "Run focused verification check",
        "changes": [GIT_MEMORY_PRIVATE_RE.sub("ref", f"{m['path']}: {m['summary']}")[:200] for m in env["payload"]["modifiedFiles"][:8]],
        "checks": [GIT_MEMORY_PRIVATE_RE.sub("ref", f"{r['verdict']}: {r['command']}")[:200] for r in env["payload"]["verificationReceipts"][:6]],
        "openItems": [GIT_MEMORY_PRIVATE_RE.sub("ref", x)[:200] for x in env["payload"]["openIssues"][:6]],
        "owners": [f"origin-surface:{env['actor']['surface']}", f"role:{safe_role}"],
    }
    draft_path = out_dir / "tasks" / env["taskId"] / "GPTPRO_GIT_MEMORY_DRAFT.json"
    atomic_write_bytes(draft_path, canonical_bytes(draft))
    return {"status": "DRAFT_READY_FOR_APPROVED_PUBLISH" if clean_blobs else "LOCAL_UNCOMMITTED_FALLBACK_ONLY", "draftPath": draft_path.as_posix(), "committedBlobCount": len(clean_blobs), "acknowledged": False}


def _aggregate_ack_signal_state(current_state: str, receivers: dict[str, Any]) -> str:
    stage_to_state = {"READ": "ACKNOWLEDGED", "APPLIED": "APPLIED", "USER_REACHED": "USER_REACHED"}
    best = current_state if current_state in SIGNAL_STATE_RANK else "GENERATED"
    for rinfo in receivers.values():
        cand = stage_to_state.get(str(rinfo.get("stage") or ""), "")
        if cand and SIGNAL_STATE_RANK[cand] > SIGNAL_STATE_RANK[best]:
            best = cand
    return best


def record_ack(store_dir: Path, out_dir: Path, *, signal_id: str, receiver: str, session_ref: str, stage: str, evidence_sha256: str, result_sha256: str = "") -> dict[str, Any]:
    if receiver not in SURFACES or stage not in ACK_STAGE_RANK:
        raise HyperconnectError("invalid-ack-receiver-or-stage")
    clean_session = (session_ref or "").strip()
    if not SAFE_ID_RE.fullmatch(clean_session):
        raise HyperconnectError("invalid-ack-session-ref")
    session_hash = sha256_hex(clean_session.encode("utf-8"))[:16]
    empty_hash = sha256_hex(b"")[:16]
    with store_lock(store_dir):
        ledger = load_ledger(store_dir)
        rec = ledger["signals"].get(signal_id)
        if rec is None:
            raise HyperconnectError(f"unknown-signal:{signal_id}")
        env = rec["envelope"]
        if receiver == env["actor"]["surface"] or receiver not in rec.get("relays", {}) or rec["relays"][receiver].get("status") == "CYCLE_BLOCKED":
            raise HyperconnectError("self-or-unrelayed-ack-forbidden")
        if evidence_sha256 != env["evidenceSha256"]:
            raise HyperconnectError("ack-evidence-digest-mismatch")
        receivers = env["ack"]["receivers"]
        cur = receivers.get(receiver, {})
        if cur:
            if not cur.get("sessionRefHash") or cur.get("sessionRefHash") == empty_hash or cur.get("sessionRefHash") != session_hash:
                raise HyperconnectError("ack-session-mismatch")
            cur_stage = str(cur.get("stage") or "")
            if cur_stage == stage:
                expected_digest = cur.get("userReachReceiptSha256") if stage == "USER_REACHED" else (cur.get("resultSha256") if stage == "APPLIED" else "")
                if expected_digest and result_sha256 != expected_digest:
                    raise HyperconnectError("ack-conflicting-stage-digest")
                _write_current_views(ledger, out_dir, env)
                return {"status": stage, "signalId": signal_id, "receiver": receiver, "ackAtUtc": cur["ackAtUtc"], "signalState": env["signalState"], "idempotentReplay": True}
            if ACK_STAGE_RANK[stage] < ACK_STAGE_RANK.get(cur_stage, 0):
                raise HyperconnectError("ack-stage-regression-forbidden")
        if stage == "APPLIED" and (cur.get("stage") != "READ" or not HEX64_RE.fullmatch(result_sha256)):
            raise HyperconnectError("applied-ack-requires-prior-read-and-64hex-result")
        if stage == "USER_REACHED" and (cur.get("stage") not in {"READ", "APPLIED"} or not HEX64_RE.fullmatch(result_sha256)):
            raise HyperconnectError("user-reached-ack-requires-prior-read-and-64hex-receipt")
        now = utc_now()
        entry = {
            "stage": stage, "ackAtUtc": now, "sessionRefHash": session_hash,
            "resultSha256": result_sha256 if stage == "APPLIED" else cur.get("resultSha256"),
            "userReachReceiptSha256": result_sha256 if stage == "USER_REACHED" else cur.get("userReachReceiptSha256"),
            "localAckOnly": True, "liveCrossProductVerified": False,
        }
        receivers[receiver] = entry
        env["ack"]["acknowledged"], env["timestamps"]["ackAtUtc"] = True, now
        if stage == "USER_REACHED":
            env["timestamps"]["userReachedAtUtc"] = now
        env["signalState"] = _aggregate_ack_signal_state(str(env.get("signalState") or "GENERATED"), receivers)
        rec["relays"][receiver].update(acknowledged=True, status=stage)
        save_ledger(store_dir, ledger)
        _write_current_views(ledger, out_dir, env)
    return {"status": stage, "signalId": signal_id, "receiver": receiver, "ackAtUtc": now, "signalState": env["signalState"]}


def _matches_tombstone(text: str) -> str | None:
    for name, rx in EXTENDED_TOMBSTONE_RES:
        if rx.search(text):
            return name
    try:
        import agy_context_sentinel as sentinel  # type: ignore
        hits = sentinel.scan_tombstone_violations(text)
        return str(hits[0]) if hits else None
    except Exception:
        return None


def _clip_list(items: list[str], budget_bytes: int) -> list[str]:
    out, used = [], 2
    for raw in items:
        item = raw[:260]
        cost = len(item.encode("utf-8")) + 4
        if used + cost > budget_bytes and out:
            break
        out.append(item)
        used += cost
    return out


def compose_golden_context(
    root: Path, *, task_id: str, goal: str, user_corrections: list[str],
    approval_mode: str, target_paths: list[str], receipts: list[dict[str, Any]],
    candidate_memories: list[dict[str, Any]], counterexamples: list[str],
    max_bytes: int = 3600, ratios: tuple[float, float, float, float] = (0.40, 0.30, 0.20, 0.10),
) -> dict[str, Any]:
    if abs(sum(ratios) - 1.0) > 0.01 or any(r < 0 for r in ratios):
        raise HyperconnectError("ratios-must-sum-to-1")
    t0 = {"latestUserCorrections": [sanitize_rel_text(c, root)[:200] for c in user_corrections[:5]], "approvalScope": approval_mode, "standingModelPolicy": "Carbon=primary, Hydrogen=parallel-scoped, SOL-6.2=architect+independent-verifier, Devin=swe-2-1-max-Free<=20, Neon=excluded, transferToCodex=<30%-observed-only"}
    eval_recs, _, _ = evaluate_receipts(root, receipts, task_id=task_id)
    live_files = {normalize_rel_path(root, p): file_sha256(root, p) for p in target_paths}
    valid_memories, quarantined = [], []
    for mem in candidate_memories:
        if not _within_task(mem, task_id):
            quarantined.append({"id": "redacted", "reason": "scope_mismatch"})
            continue
        text = sanitize_rel_text(str(mem.get("text") or mem.get("pattern") or ""), root)
        tomb = _matches_tombstone(text)
        raw_cur = mem.get("scopeState") or mem.get("currency")
        currency = str(raw_cur or "unanchored")
        unverified = bool(mem.get("unverifiedGuess", False)) or bool(mem.get("superseded", False))
        bound = mem.get("boundFiles") if isinstance(mem.get("boundFiles"), dict) else {}
        anchored = bool(bound) or raw_cur == "current" or mem.get("verified") is True
        drift = any(not _binding_matches(root, k, v) for k, v in bound.items())
        mid = str(mem.get("id") or mem.get("commit") or mem.get("sha") or "mem")[:24]
        if tomb or unverified or drift or not anchored or currency in {"drifted", "missing_target", "STALE_DRIFT"}:
            quarantined.append({"id": mid, "reason": tomb or ("bound_file_drift" if drift else ("unverified_or_superseded" if unverified else ("unanchored_memory" if not anchored else currency)))})
        else:
            valid_memories.append({"id": mid, "age": str(mem.get("age") or "historical"), "text": text[:220]})
    rem = max(600, max_bytes - len(canonical_bytes(t0)) - 380)
    b_req, b_ev, b_mem, b_cx = (int(rem * r) for r in ratios)
    packet = {
        "schema": CONTEXT_SCHEMA, "taskId": task_id, "t0PriorityOverrides": t0,
        "configuredRatios": {"requirementsAndSource": ratios[0], "executionAndEvidence": ratios[1], "validatedMemory": ratios[2], "counterexamplesAndDocs": ratios[3]},
        "sections": {
            "requirementsAndSource40": _clip_list([f"goal: {sanitize_rel_text(goal, root)}", *[f"{k}:{v or 'absent'}" for k, v in live_files.items()]], b_req),
            "executionAndEvidence30": _clip_list([f"{r['verdict']}|exit={r['exitCode']}|{r['command']}" for r in eval_recs], b_ev),
            "validatedLongTermMemory20": _clip_list([f"[{m['id']}|{m['age']}] {m['text']}" for m in valid_memories], b_mem),
            "counterexamplesAndOfficialDocs10": _clip_list([sanitize_rel_text(cx, root) for cx in counterexamples], b_cx),
        },
        "quarantinedMemories": quarantined[:12], "quarantinedCount": len(quarantined),
    }
    packet["wireBytes"] = len(canonical_bytes(packet))
    return packet


def handle_agy_stop_hook(root: Path, store_dir: Path, out_dir: Path, raw_stdin: bytes) -> dict[str, Any]:
    if not raw_stdin or len(raw_stdin) > 1024 * 1024:
        return {}
    try:
        ev = json.loads(raw_stdin.decode("utf-8", errors="replace"))
    except ValueError:
        return {}
    term = str(ev.get("terminationReason") or "") if isinstance(ev, dict) else ""
    if not isinstance(ev, dict) or ev.get("fullyIdle") is not True or term not in {"NO_TOOL_CALL", "model_stop", "MAX_INVOCATIONS"}:
        return {}
    conv_hash = sha256_hex(str(ev.get("conversationId") or "agy-session").encode("utf-8"))[:12]
    turn_idx = ev.get("invocationNum") if ev.get("invocationNum") is not None else ev.get("executionNum", 0)
    prompt_hint = sanitize_rel_text(str(ev.get("lastUserInput") or "Antigravity turn completed"), root)[:160]
    _, head = run_git_ro(root, ["rev-parse", "HEAD"])
    dedupe_digest = sha256_hex(f"{conv_hash}|{head}|{term}|{turn_idx}|{prompt_hint}".encode("utf-8"))[:20]
    with store_lock(store_dir):
        ledger = load_ledger(store_dir)
        seen = list(ledger.get("stopDigests") or [])
        if dedupe_digest in seen:
            return {}
        ledger["stopDigests"] = [*seen, dedupe_digest][-128:]
        save_ledger(store_dir, ledger)
    envelope = build_signal_envelope(
        root, task_id=f"agy-stop-{conv_hash}", execution_id=f"exec-{dedupe_digest[:12]}", revision=int(turn_idx or 0) + 1,
        actor_role="Carbon", actor_surface="antigravity_desktop", purpose=prompt_hint or "Antigravity Desktop turn post-processed",
        latest_requirements=[prompt_hint] if prompt_hint else [], modified_files=[],
        completion_state="PARTIAL" if term == "MAX_INVOCATIONS" else "UNVERIFIED", receipts=[], design_deltas=[],
        open_issues=["Attach focused test receipt via awx_hyperconnect_relay.py postprocess to promote UNVERIFIED -> VERIFIED"],
        next_action="Inspect data/agent-handoff/hyperconnect/LATEST_HANDOFF.md or relay to Codex/DOT", fast_stop_mode=True,
    )
    postprocess_and_store(root, store_dir, out_dir, envelope)
    return {}


def _build_cli() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for flag, default in (("--root", REPO_ROOT), ("--store-dir", None), ("--out-dir", None)):
        p.add_argument(flag, type=Path, default=default)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe")
    s_in = sub.add_parser("intake", description=__doc__.split("\n\n")[-1])
    for flag in ("--directive-id", "--task-id"):
        s_in.add_argument(flag, required=True)
    source = s_in.add_mutually_exclusive_group(required=True)
    source.add_argument("--text")
    source.add_argument("--bridge-file", type=Path, help="로컬 Context-Bridge 파일에서 한 단락의 위치와 지문만 미리 봅니다.")
    s_in.add_argument("--bridge-at", default="", help="인계 제목의 YYYY-MM-DD HH:MM KST")
    s_in.add_argument("--author-surface", choices=("chatgpt_dot", "gptpro_web"), help="직접 확인한 수동 인계 출처")
    s_in.add_argument("--expect-sha256", default="", help="--delivered로 로컬에 기록할 때 확인한 미리보기 directiveSha256")
    s_in.add_argument("--parent-task-id", default=None)
    s_in.add_argument("--delivered", action="store_true")
    sub.add_parser("postprocess").add_argument("--spec-json", type=Path, required=True)
    s_rl = sub.add_parser("relay")
    s_rl.add_argument("--signal-id", required=True)
    s_rl.add_argument("--target", action="append", required=True)
    s_rl.add_argument("--orchestra-store", type=Path, default=None)
    s_ak = sub.add_parser("ack")
    for flag in ("--signal-id", "--receiver", "--session-ref", "--evidence-sha256"):
        s_ak.add_argument(flag, required=True)
    s_ak.add_argument("--stage", choices=("READ", "APPLIED", "USER_REACHED"), required=True)
    s_ak.add_argument("--result-sha256", default="")
    sub.add_parser("compose-context").add_argument("--spec-json", type=Path, required=True)
    s_lp = sub.add_parser("check-commit-loop")
    s_lp.add_argument("--message", required=True)
    s_lp.add_argument("--path", action="append", default=[])
    sub.add_parser("agy-stop-hook")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_cli().parse_args(argv)
    root = args.root.resolve()
    store_dir = (args.store_dir or (root / "var/awx-hyperconnect")).resolve()
    out_dir = (args.out_dir or (root / "data/agent-handoff/hyperconnect")).resolve()
    if args.cmd == "agy-stop-hook":
        raw = sys.stdin.buffer.read(1024 * 1024 + 1) if not sys.stdin.isatty() else b""
        try:
            res = handle_agy_stop_hook(root, store_dir, out_dir, raw)
        except Exception:
            res = {}
        sys.stdout.write(json.dumps(res, ensure_ascii=True))
        return 0
    if args.cmd == "probe":
        out = probe_prerequisites(root)
    elif args.cmd == "intake":
        if bool(args.bridge_file) != bool(args.author_surface):
            raise HyperconnectError("bridge-file-and-author-required-together")
        out = intake_directive(store_dir, directive_id=args.directive_id, task_id=args.task_id,
                               directive_text=args.text or "", parent_task_id=args.parent_task_id,
                               author_surface=args.author_surface or "gptpro_web", delivered=args.delivered,
                               bridge_file=args.bridge_file, bridge_at=args.bridge_at,
                               expect_sha256=args.expect_sha256, root=root)
    elif args.cmd == "postprocess":
        spec = parse_strict_json(args.spec_json.read_bytes())
        out = postprocess_and_store(root, store_dir, out_dir, build_signal_envelope(root, **spec["envelope"]), commit_message=str(spec.get("commitMessage") or ""), commit_paths=list(spec.get("commitPaths") or []))
    elif args.cmd == "relay":
        out = relay_to_targets(root, store_dir, out_dir, args.signal_id, args.target, orchestra_store=args.orchestra_store or (root / "data/agent-handoff/orchestra"))
    elif args.cmd == "ack":
        out = record_ack(store_dir, out_dir, signal_id=args.signal_id, receiver=args.receiver, session_ref=args.session_ref, stage=args.stage, evidence_sha256=args.evidence_sha256, result_sha256=args.result_sha256)
    elif args.cmd == "compose-context":
        out = compose_golden_context(root, **parse_strict_json(args.spec_json.read_bytes()))
    else:
        out = {"signalPublicationCommit": is_signal_publication_commit(args.message, args.path)}
    sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
