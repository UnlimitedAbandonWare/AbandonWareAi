#!/usr/bin/env python3
"""Headless Python port of devin_pre_edit_guard.ps1 for fast PreToolUse checks.

Mirrors the exact exit codes (0=allow, 1=error, 2=block) and JSON contract
(`{"decision":"block","reason":...}`) of scripts/devin_pre_edit_guard.ps1 without
PowerShell cold-start overhead. Also supports `--file-path <path>` CLI checks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import lease_lifetime  # type: ignore
except ImportError:
    from scripts import lease_lifetime  # type: ignore

MAX_STDIN_BYTES = 65536
PATCH_DIRECTIVE_RE = re.compile(
    r"^\*\*\*\s+(Add File|Update File|Delete File|Move to):\s*(.+?)\s*$", re.MULTILINE
)
_WINDOWS_RESERVED_RE = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.I)


def _canonical_target(path: str) -> str:
    parts = [p for p in path.replace("\\", "/").split("/") if p != "."]
    if not parts:
        return ""
    for part in parts:
        if not part or part in ("..", ".git") or part.endswith((".", " ")) or _WINDOWS_RESERVED_RE.match(part):
            return ""
    return "/".join(parts).lower()


def _paths_overlap(left: str, right: str) -> bool:
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def _isolation_env() -> dict[str, Path | None]:
    """Return resolved isolation paths when an isolated worktree context is configured."""
    raw_writable = (os.environ.get("AWX_WRITABLE_ROOT") or "").strip()
    raw_canonical = (os.environ.get("AWX_CANONICAL_ROOT") or "").strip()
    raw_result = (os.environ.get("AWX_RESULT_DIR") or "").strip()
    writable = Path(raw_writable).resolve() if raw_writable and Path(raw_writable).exists() else None
    canonical = Path(raw_canonical).resolve() if raw_canonical and Path(raw_canonical).exists() else None
    result_dir = Path(raw_result).resolve() if raw_result else None
    active = bool(
        writable is not None
        and canonical is not None
        and writable != canonical
        and not writable.is_relative_to(canonical)
    )
    return {
        "active": active,
        "writable": writable,
        "canonical": canonical,
        "result_dir": result_dir,
    }


def _project_root() -> Path:
    iso = _isolation_env()
    if iso["active"] and iso["writable"] is not None:
        return iso["writable"]
    env_dir = (os.environ.get("DEVIN_PROJECT_DIR") or "").strip()
    if env_dir:
        cand = Path(env_dir)
        if cand.exists():
            return cand.resolve()
    return Path(__file__).resolve().parents[1].resolve()


def _resolve_under_root(root: Path, raw_path: str) -> tuple[Path | None, str]:
    cleaned = raw_path.strip().strip('"').strip("'")
    if not cleaned:
        return (None, "")
    candidate = Path(cleaned)
    full = candidate if candidate.is_absolute() else (root / candidate)
    try:
        resolved = full.resolve(strict=False)
        rel = resolved.relative_to(root)
    except (OSError, ValueError):
        return (None, "")
    rel_posix = rel.as_posix()
    return (resolved, rel_posix)


def _lease_targets(locks_dir: Path, doc: dict) -> set[str]:
    targets: set[str] = set()
    for item in doc.get("targetPaths") or []:
        if isinstance(item, str):
            canon = _canonical_target(item)
            if canon:
                targets.add(canon)
    digest = doc.get("targetManifestHash")
    if not targets and isinstance(digest, str) and re.fullmatch(r"[a-fA-F0-9]{64}", digest):
        scope_file = locks_dir.parent / "source-edit-scopes" / f"{digest.lower()}.json"
        if scope_file.is_file():
            try:
                mdoc = json.loads(scope_file.read_text(encoding="utf-8-sig"))
                for item in mdoc.get("targets") or []:
                    if isinstance(item, dict) and isinstance(item.get("path"), str):
                        canon = _canonical_target(item["path"])
                        if canon:
                            targets.add(canon)
                for item in mdoc.get("reservePaths") or []:
                    if isinstance(item, str):
                        canon = _canonical_target(item)
                        if canon:
                            targets.add(canon)
            except (OSError, ValueError, TypeError):
                pass
    return targets


def _desktop_receipt(thread: str, fingerprint: str) -> Path:
    key = hashlib.sha256((thread.lower() + ":" + fingerprint).encode()).hexdigest()
    return Path(tempfile.gettempdir()) / ("awx-verified-" + key + ".json")


def _verified_desktop(root: Path, topic: str, identity: str, fingerprint: str, manifest: str) -> int:
    # Only the caller holding the original acquisition can attest a verified generation.
    acquisition = sys.stdin.readline().strip()
    if not re.fullmatch("[0-9a-f]{32}", acquisition):
        return 2
    thread = os.environ.get("CODEX_THREAD_ID", "")
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", thread) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", topic):
        return 2
    lock = root / "__patch_drop__" / "source-edit-locks" / (topic + ".lock") / "lease.json"
    if lock.resolve() != lock or hashlib.sha256(lock.read_bytes()).hexdigest() != fingerprint:
        return 2
    doc = json.loads(lock.read_bytes())
    if hashlib.sha256(acquisition.encode()).hexdigest() != doc.get("guardedAcquisitionHash"):
        return 2
    raw = Path(manifest).read_bytes()
    if (doc.get("leaseId") != identity or doc.get("role") != "desktop"
            or not doc.get("guardedAcquisitionHash") or doc.get("mutationAllowed") is not True
            or hashlib.sha256(raw).hexdigest() != doc.get("targetManifestHash")):
        return 2
    targets = {_canonical_target(t["path"]): t.get("sha256") for t in json.loads(raw)["targets"]}
    receipt = _desktop_receipt(thread, fingerprint)
    with tempfile.NamedTemporaryFile(dir=receipt.parent, mode="w", delete=False) as out:
        json.dump({"id": identity, "targets": targets, "verified": time.time()}, out)
    os.replace(out.name, receipt)
    return 0


def _desktop_owns(lock: Path, doc: dict, thread: str, target: str) -> bool:
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", thread) or not doc.get("guardedAcquisitionHash"):
        return False
    try:
        raw = (lock / "lease.json").read_bytes()
        if json.loads(raw) != doc or doc.get("role") != "desktop" or doc.get("mutationAllowed") is not True:
            return False
        receipt = _desktop_receipt(thread, hashlib.sha256(raw).hexdigest())
        proof = json.loads(receipt.read_bytes())
        if (not doc.get("leaseId") or proof["id"] != doc["leaseId"] or target not in proof["targets"]
                or not 0 <= time.time() - proof["verified"] <= 30):
            return False
        path = lock.parents[2] / target
        if path.resolve() != path:
            return False
        expected = proof["targets"][target]
        return not path.exists() if expected is None else hashlib.sha256(path.read_bytes()).hexdigest() == expected
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _find_foreign_lease_conflict(root: Path, rel_canon: str, thread: str = "") -> str | None:
    try:
        import risk_tier_oracle
    except ImportError:
        from scripts import risk_tier_oracle  # type: ignore
    own_topic = os.environ.get("AWX_SOURCE_LEASE_TOPIC") or ""
    own_id = os.environ.get("AWX_LEASE_ID") or ""
    return risk_tier_oracle.find_foreign_lease_conflict(
        root, rel_canon, own_topic=own_topic, own_id=own_id,
        verified_owner=(lambda lock, doc: _desktop_owns(lock, doc, thread, rel_canon))
        if thread and not (own_topic or own_id) else None,
    )


def _extract_targets(event: dict) -> list[tuple[str, str]]:
    tool = str(event.get("tool_name") or event.get("toolName") or "").strip().lower()
    inp = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else (
        event.get("toolInput") if isinstance(event.get("toolInput"), dict) else {}
    )
    if "apply_patch" in tool:
        patch_text = str(inp.get("command") or inp.get("patch") or inp.get("input") or inp.get("content") or "")
        items: list[tuple[str, str]] = []
        for match in PATCH_DIRECTIVE_RE.finditer(patch_text):
            verb, raw_path = match.group(1), match.group(2)
            op = "add" if verb == "Add File" else ("create" if verb == "Move to" else "modify")
            items.append((op, verb, raw_path))
        return items
    raw_path = inp.get("file_path") or inp.get("path") or inp.get("notebook_path")
    if isinstance(raw_path, str) and raw_path.strip():
        op = "create" if tool == "write" else "modify"
        label = tool or "edit"
        return [(op, label, raw_path)]
    return []


def _block(reason: str) -> int:
    payload = json.dumps({"decision": "block", "reason": reason}, separators=(",", ":"))
    sys.stdout.write(payload)
    sys.stderr.write(reason)
    return 2


def evaluate_targets(root: Path, targets: list[tuple[str, str, str]], thread: str = "") -> str | None:
    """Return block reason string if any target fails path, secret, preimage, create, or lease checks."""
    try:
        import risk_tier_oracle
    except ImportError:
        from scripts import risk_tier_oracle  # type: ignore
    iso = _isolation_env()
    for op, label, raw_path in targets:
        if iso["active"] and iso["writable"] is not None:
            cleaned = raw_path.strip().strip('"').strip("'")
            cand = Path(cleaned) if cleaned else None
            resolved_abs = (cand if (cand is not None and cand.is_absolute()) else (root / cand)).resolve(strict=False) if cand is not None else None
            if resolved_abs is not None and iso["result_dir"] is not None:
                try:
                    rel_res = resolved_abs.relative_to(iso["result_dir"])
                except ValueError:
                    rel_res = None
                if rel_res is not None and len(rel_res.parts) == 1 and rel_res.name.lower() in ("result.md", "result.json"):
                    exists = resolved_abs.exists()
                    if op == "add" and exists:
                        return (
                            f"source-edit guard: create-on-existing - '{label}' targets existing [{raw_path}]; "
                            "the patch would fail a context check"
                        )
                    if op == "modify" and not exists:
                        win_display = raw_path.replace("/", "\\")
                        return (
                            f"source-edit guard: preimage-missing - '{label}' targets absent file [{win_display}]; "
                            "create it first or list the real path"
                        )
                    continue
            if resolved_abs is not None and iso["canonical"] is not None:
                if resolved_abs == iso["canonical"] or resolved_abs.is_relative_to(iso["canonical"]):
                    return (
                        f"source-edit guard: isolated-canonical-write-blocked on [{raw_path}] - "
                        f"isolated worker may write only under {iso['writable']} or "
                        f"{iso['result_dir'] or 'assigned result dir'}"
                    )
        resolved, rel_posix = _resolve_under_root(root, raw_path)
        if resolved is None:
            return (
                f"source-edit guard: edit-outside-cwd on [{raw_path}] - "
                f"write target resolves outside project root; keep edits under {root}"
            )
        risk = risk_tier_oracle.classify_path_risk(root, rel_posix)
        if risk.get("reason") == "protected-secret-or-auth":
            return (
                f"source-edit guard: protected-secret-path on [{rel_posix}] - "
                "editing .env/.secrets/auth credentials is forbidden"
            )
        exists = resolved.exists()
        if op == "add" and exists:
            return (
                f"source-edit guard: create-on-existing - '{label}' targets existing [{raw_path}]; "
                "the patch would fail a context check"
            )
        if op == "modify" and not exists:
            win_display = raw_path.replace("/", "\\")
            return (
                f"source-edit guard: preimage-missing - '{label}' targets absent file [{win_display}]; "
                "create it first or list the real path"
            )
        rel_canon = _canonical_target(rel_posix)
        if rel_canon:
            lease_root = iso["canonical"] if (iso["active"] and iso["canonical"] is not None) else root
            conflict = _find_foreign_lease_conflict(lease_root, rel_canon, "" if iso["active"] else thread)
            if conflict:
                return conflict
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--file-path", dest="file_path", default=None)
    parser.add_argument("--verified-desktop", nargs=4)
    parser.add_argument("--release-desktop")
    parser.add_argument("--action", dest="action", default="edit", choices=("edit", "write", "add", "delete"))
    args, _unknown = parser.parse_known_args(argv)
    root = _project_root()
    if args.release_desktop:
        thread = os.environ.get("CODEX_THREAD_ID", "")
        if thread and re.fullmatch("[a-f0-9]{64}", args.release_desktop):
            _desktop_receipt(thread, args.release_desktop).unlink(missing_ok=True)
        return 0
    if args.verified_desktop:
        return _verified_desktop(root, *args.verified_desktop)
    thread = ""

    if args.file_path is not None:
        op = "add" if args.action == "add" else ("create" if args.action == "write" else "modify")
        targets = [(op, args.action, args.file_path)]
    else:
        raw = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
        if len(raw) > MAX_STDIN_BYTES or not raw.strip():
            return 0
        try:
            event = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError, TypeError) as exc:
            sys.stderr.write(f"devin-pre-edit-guard-error: {exc}")
            return 1
        if not isinstance(event, dict):
            sys.stderr.write("devin-pre-edit-guard-error: hook payload must be a JSON object")
            return 1
        targets = _extract_targets(event)
        if str(event.get("tool_name") or event.get("toolName") or "").split(".")[-1] == "apply_patch":
            thread = str(event.get("session_id") or os.environ.get("CODEX_THREAD_ID") or "")

    reason = evaluate_targets(root, targets, thread)
    return _block(reason) if reason else 0


if __name__ == "__main__":
    raise SystemExit(main())
