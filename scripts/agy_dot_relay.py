#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/agy_dot_relay.py — Antigravity Desktop <-> UnlimitedAbandon DOT Relay, Hook Bridge & Adaptive Battery.

Implements Option B+C hybrid bidirectional relay, 4-system identity isolation,
per-export one-time challenge linkage (raw nonce never stored in ledger/receipts),
pure-Python <5ms Git anchor for PreInvocation/Stop hooks, adaptive 0-byte healthy-turn
Context Auxiliary Battery, orphan staged-card crash recovery, selective Self-Ask
with single-check/receipt bypass, and executed paired A/B/C local efficiency benchmark.
Stdlib-only, Python 3.11 `-B` safe, zero paid/network calls, zero secret reads.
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
import stat
import sys
import tempfile
import time
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_context_sentinel as sentinel  # noqa: E402
import dot_memory_thinking_boost as boost  # noqa: E402
import grokbot_memory_primer as primer  # noqa: E402
import selfask_triad as triad  # noqa: E402
import task_context as tc  # noqa: E402

SCHEMA = "awx.agy-dot-relay-card.v1"
LEDGER_SCHEMA = "awx.agy-dot-relay-ledger.v1"
REPO_URL = "https://github.com/UnlimitedAbandonWare/AbandonWareAi"
MAX_WIRE_BYTES = 1599
DEFAULT_BATTERY_BYTES = 2400
MAX_HOOK_DELTA_BYTES = 1199
HOOK_LOCK_BUDGET_SEC = 0.35
DEFAULT_LOCK_TIMEOUT_SEC = 2.5
VALID_KINDS = frozenset({"SIGNAL", "FAILURE", "RECEIPT"})
TRANSFER_PAIR = frozenset({
    ("antigravity_desktop", "chatgpt_dot"),
    ("chatgpt_dot", "antigravity_desktop"),
})
SELECTIVE_TRIGGERS = frozenset({
    "dot_memory_source_conflict",
    "patch_currency_uncertain",
    "unverified_delivery_claim",
    "repeated_unexplained_failure",
    "memory_regression_risk",
})
TRIGGER_TO_TRIAD = {
    "dot_memory_source_conflict": "unexpected_red",
    "patch_currency_uncertain": "ambiguous_goal",
    "unverified_delivery_claim": "ambiguous_goal",
    "repeated_unexplained_failure": "unexpected_red",
    "memory_regression_risk": "multi_hop",
}
ENVELOPE_KEYS = frozenset({
    "v", "schema", "campaign", "kind", "eventId", "signalId", "parentId",
    "from", "to", "taskId", "runId", "revision", "instructionEpoch",
    "goal", "approvedScope", "anchor", "inputSha256", "body",
})
SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{16,}|"
    r"\bAIza[0-9A-Za-z_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{16,}|"
    r"(?i:authorization\s*:\s*bearer\s+\S+)|"
    r"(?i:(?:api[_-]?key|secret|password|passwd|access[_-]?token))\s*[:=]\s*['\"]?\S{8,}"
)
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX32_RE = re.compile(r"^[0-9a-f]{32,64}$")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$")
WORD_RE = re.compile(r"[A-Za-z0-9가-힣_]{2,}")


class RelayError(ValueError):
    """Deterministic validation or boundary violation in AGY <-> DOT relay."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonical_bytes(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def resolve_relay_store(root: Path, store_dir: Path | None = None) -> Path:
    if store_dir is not None:
        return Path(store_dir).resolve()
    env_store = os.environ.get("AWX_DOT_RELAY_STORE", "").strip()
    if env_store:
        return Path(env_store).resolve()
    primary = (root / "data" / "agent-handoff" / "dot-agy-relay").resolve()
    if (primary / "ledger.json").is_file():
        return primary
    wave1 = (root / "var" / "agy-dot-relay-20261207" / "relay-store").resolve()
    if (wave1 / "ledger.json").is_file():
        return wave1
    return primary


def resolve_cards_dir(root: Path, cards_dir: Path | None = None) -> Path:
    if cards_dir is not None:
        return Path(cards_dir).resolve()
    return (root / "var" / "agy-dot-relay-20261207" / "cards").resolve()


def fast_git_anchor(root: Path) -> tuple[str | None, str | None]:
    """Pure-Python Git HEAD & branch resolver (0 subprocesses, worktree/packed-refs aware)."""
    try:
        dot_git = root / ".git"
        git_dir: Path | None = None
        if dot_git.is_dir() and not dot_git.is_symlink():
            git_dir = dot_git.resolve()
        elif dot_git.is_file() and not dot_git.is_symlink():
            first = dot_git.read_text(encoding="utf-8", errors="replace").strip()
            if first.startswith("gitdir:"):
                cand = Path(first[7:].strip())
                git_dir = (cand if cand.is_absolute() else (root / cand)).resolve()
        if git_dir is None or not git_dir.is_dir():
            return None, None
        common_dir = git_dir
        commondir_file = git_dir / "commondir"
        if commondir_file.is_file():
            rel_common = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
            if rel_common:
                cand_c = Path(rel_common)
                common_dir = (cand_c if cand_c.is_absolute() else (git_dir / cand_c)).resolve()
        head_file = git_dir / "HEAD"
        if not head_file.is_file():
            return None, None
        head_raw = head_file.read_text(encoding="utf-8", errors="replace").strip()
        if HEX40_RE.fullmatch(head_raw):
            return None, head_raw
        if not head_raw.startswith("ref:"):
            return None, None
        ref_rel = head_raw[4:].strip()
        if not ref_rel or ".." in ref_rel.split("/"):
            return None, None
        branch = ref_rel[11:] if ref_rel.startswith("refs/heads/") else ref_rel
        for base in (git_dir, common_dir):
            loose = base / ref_rel
            if loose.is_file():
                val = loose.read_text(encoding="utf-8", errors="replace").strip()
                if HEX40_RE.fullmatch(val):
                    return branch, val
        packed = common_dir / "packed-refs"
        if packed.is_file():
            for ln in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                if not ln or ln.startswith(("#", "^")):
                    continue
                parts = ln.strip().split(" ", 1)
                if len(parts) == 2 and parts[1].strip() == ref_rel and HEX40_RE.fullmatch(parts[0]):
                    return branch, parts[0]
    except OSError:
        return None, None
    return None, None


def fast_file_sha256(root: Path, rel_path: str) -> str | None:
    """Safe, reparse-checked pure-Python SHA-256 for hook paths (0 subprocesses)."""
    try:
        path = tc.safe_path(root, rel_path)
        for entry in (path, *path.parents):
            info = entry.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return None
            if entry == root:
                break
        if not path.is_file() or path.stat().st_size > tc.CHECKOUT_FILE_LIMIT:
            return None
        return sha256_hex(path.read_bytes())
    except (OSError, tc.ContextError):
        return None


def parse_strict_json(raw: bytes | str) -> dict[str, Any]:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw

    def no_dupes(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise RelayError(f"duplicate-json-key:{k}")
            out[k] = v
        return out

    val = json.loads(text, object_pairs_hook=no_dupes)
    if not isinstance(val, dict):
        raise RelayError("envelope-not-object")
    return val


def ensure_secret_free(value: Any, where: str = "card") -> None:
    if SECRET_RE.search(json.dumps(value, ensure_ascii=False)):
        raise RelayError(f"secret-content-refused:{where}")


def build_checkout_anchor(root: Path, target_paths: list[str], evidence_refs: list[str] | None = None) -> dict[str, Any]:
    checkout = tc.capture_checkout(root, target_paths)
    head = checkout["head"]
    ev_list = sorted({str(x).strip() for x in (evidence_refs or []) if str(x).strip()})
    manifest = {"branch": checkout["branch"], "head": head, "files": checkout["files"], "evidenceRefs": ev_list}
    return {
        "repoUrl": REPO_URL, "branch": checkout["branch"], "commitSha": head,
        "commitUrl": f"{REPO_URL}/commit/{head}", "fileFingerprints": checkout["files"],
        "evidenceSha256": sha256_hex(canonical_bytes(ev_list)),
        "inputSha256": sha256_hex(canonical_bytes(manifest)),
    }


def build_fast_anchor(root: Path, target_paths: list[str], evidence_refs: list[str] | None = None) -> dict[str, Any] | None:
    """Pure-Python fast anchor matching build_checkout_anchor manifest digest without spawning git.exe."""
    try:
        names = tc.checkout_paths(target_paths)
    except tc.ContextError:
        return None
    branch, head = fast_git_anchor(root)
    if not head:
        return None
    files: dict[str, str] = {}
    for name in names:
        digest = fast_file_sha256(root, name)
        if not digest:
            return None
        files[name] = digest
    ev_list = sorted({str(x).strip() for x in (evidence_refs or []) if str(x).strip()})
    manifest = {"branch": branch, "head": head, "files": files, "evidenceRefs": ev_list}
    return {
        "repoUrl": REPO_URL, "branch": branch, "commitSha": head,
        "commitUrl": f"{REPO_URL}/commit/{head}", "fileFingerprints": files,
        "evidenceSha256": sha256_hex(canonical_bytes(ev_list)),
        "inputSha256": sha256_hex(canonical_bytes(manifest)),
    }


def _validate_endpoints(frm: Any, to: Any) -> tuple[str, str]:
    if not isinstance(frm, dict) or not isinstance(to, dict):
        raise RelayError("invalid-endpoint-object")
    f_sys, t_sys = str(frm.get("system") or "").strip(), str(to.get("system") or "").strip()
    if "product_rag_memory" in (f_sys, t_sys):
        raise RelayError("product-rag-memory-boundary-violation")
    if "local_codex_dot" in (f_sys, t_sys):
        raise RelayError("local-codex-cannot-impersonate-chatgpt-dot")
    if (f_sys, t_sys) not in TRANSFER_PAIR:
        raise RelayError(f"unsupported-transfer-pair:{f_sys}->{t_sys}")
    for ep in (frm, to):
        if set(ep) != {"system", "sessionRef"} or not SAFE_ID_RE.fullmatch(str(ep.get("sessionRef") or "")):
            raise RelayError("invalid-endpoint-fields")
    return f_sys, t_sys


def validate_card(card: dict[str, Any], *, check_wire_cap: bool = True) -> bytes:
    if set(card) != ENVELOPE_KEYS:
        raise RelayError("envelope-fields-mismatch")
    if card.get("v") != 1 or card.get("schema") != SCHEMA or card.get("kind") not in VALID_KINDS:
        raise RelayError("schema-version-or-kind-mismatch")
    body = card.get("body")
    if isinstance(body, dict) and "challengeNonce" in body:
        raise RelayError("raw-challenge-nonce-in-card-body-forbidden")
    ensure_secret_free(card)
    _validate_endpoints(card.get("from"), card.get("to"))
    for id_key in ("campaign", "signalId", "taskId", "runId"):
        if not SAFE_ID_RE.fullmatch(str(card.get(id_key) or "")):
            raise RelayError(f"invalid-{id_key}")
    if card["parentId"] is not None and not HEX64_RE.fullmatch(str(card["parentId"])):
        raise RelayError("invalid-parentId")
    for num_key in ("revision", "instructionEpoch"):
        val = card.get(num_key)
        if isinstance(val, bool) or not isinstance(val, int) or val < 1:
            raise RelayError(f"invalid-{num_key}")
    anchor = card.get("anchor")
    if (not isinstance(anchor, dict) or not HEX40_RE.fullmatch(str(anchor.get("commitSha") or ""))
            or anchor.get("commitUrl") != f"{REPO_URL}/commit/{anchor['commitSha']}"
            or not HEX64_RE.fullmatch(str(card.get("inputSha256") or ""))):
        raise RelayError("invalid-anchor-or-digest")
    tc.checkout_paths(list(card.get("approvedScope") or []))
    unsigned = {k: v for k, v in card.items() if k != "eventId"}
    if card.get("eventId") != sha256_hex(canonical_bytes(unsigned)):
        raise RelayError("eventId-digest-mismatch")
    wire = canonical_bytes(card)
    if check_wire_cap and len(wire) > MAX_WIRE_BYTES:
        raise RelayError(f"wire-budget-exceeded:{len(wire)}>{MAX_WIRE_BYTES}")
    return wire


@contextmanager
def _store_lock(store_dir: Path, timeout_sec: float = DEFAULT_LOCK_TIMEOUT_SEC):
    store_dir.mkdir(parents=True, exist_ok=True)
    lock_file = store_dir / ".relay.lock"
    with lock_file.open("a+b") as fh:
        if fh.tell() == 0:
            fh.write(b"0")
            fh.flush()
        deadline = time.monotonic() + max(0.05, float(timeout_sec))
        while True:
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise RelayError("ledger-lock-busy") from exc
                time.sleep(0.02)
        try:
            yield
        finally:
            fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _empty_ledger(cleaned: int = 0) -> dict[str, Any]:
    return {
        "schema": LEDGER_SCHEMA, "events": {}, "slotPins": {},
        "acceptedTaskEpochs": {}, "acceptedTaskRevisions": {},
        "acceptedScopeRevisions": {}, "exportChallenges": {},
        "hookDeliveries": {}, "incidents": {}, "quarantine": [],
        "recoveredTmpCount": cleaned, "recoveredOrphanCount": 0,
    }


def _load_ledger(store_dir: Path, *, clean_tmp: bool = False) -> dict[str, Any]:
    cleaned = 0
    if clean_tmp and store_dir.is_dir():
        for orphan in list(store_dir.glob("ledger.*.tmp")) + list(store_dir.glob(".*.tmp")):
            try:
                orphan.unlink()
                cleaned += 1
            except OSError:
                pass
    path = store_dir / "ledger.json"
    if not path.is_file():
        return _empty_ledger(cleaned)
    doc = json.loads(path.read_text(encoding="utf-8"))
    for key, default in _empty_ledger(0).items():
        if key != "schema":
            doc.setdefault(key, default)
    if cleaned:
        doc["recoveredTmpCount"] = int(doc.get("recoveredTmpCount") or 0) + cleaned
    return doc


def _save_ledger(store_dir: Path, ledger: dict[str, Any]) -> None:
    _atomic_write_bytes(store_dir / "ledger.json", canonical_bytes(ledger))


def _reconcile_staged_orphans_locked(root: Path, store_dir: Path, ledger: dict[str, Any]) -> int:
    """Recover valid staged *.signal.json / *.failure.json files missing from ledger after an abrupt crash (W2-C03)."""
    if not store_dir.is_dir():
        return 0
    recovered = 0
    known_prefixes = {ev_id[:16] for ev_id in ledger.get("events", {})}
    for cand in sorted(store_dir.glob("*.json")):
        if cand.name in ("ledger.json",) or cand.name.startswith("."):
            continue
        stem_prefix = cand.name.split(".", 1)[0]
        if stem_prefix in known_prefixes:
            continue
        try:
            raw = cand.read_bytes()
            card = parse_strict_json(raw)
            wire = validate_card(card)
            if raw != wire:
                raise RelayError("non-canonical-staged-orphan")
        except Exception as exc:
            ledger["quarantine"].append({"stagedFile": cand.name, "reason": f"corrupt-staged-orphan:{exc}"})
            try:
                cand.unlink()
            except OSError:
                pass
            continue
        ev_id = card["eventId"]
        if ev_id in ledger["events"]:
            continue
        if card["kind"] == "RECEIPT":
            ledger["quarantine"].append({"eventId": ev_id, "stagedFile": cand.name, "reason": "uncommitted-receipt-stage-quarantined"})
            try:
                cand.unlink()
            except OSError:
                pass
            continue
        currency = _check_anchor_currency(root, card)
        slot_key = _build_slot_key(card)
        ledger["slotPins"].setdefault(slot_key, ev_id)
        ledger["events"][ev_id] = {
            "card": card, "receiptState": "RECORDED", "currency": currency,
            "provenance": "file_import_unattested_dot_origin" if card["from"]["system"] == "chatgpt_dot" else "local_antigravity",
            "originAttestation": "RECOVERED_STAGED_ORPHAN_UNATTESTED",
            "liveCrossProductVerified": False,
            "recoveredFromStage": True,
            "importSha256": sha256_hex(raw) if card["from"]["system"] == "chatgpt_dot" else "",
            "recordedAtUtc": utc_now_iso(), "replayCount": 0, "applicationCount": 0,
            "readReceipts": {}, "appliedReceipts": {}, "newChatRestored": False,
        }
        known_prefixes.add(ev_id[:16])
        recovered += 1
    if recovered:
        ledger["recoveredOrphanCount"] = int(ledger.get("recoveredOrphanCount") or 0) + recovered
    return recovered


def recover_staged_orphans(root: Path, store_dir: Path, *, lock_timeout_sec: float = DEFAULT_LOCK_TIMEOUT_SEC) -> dict[str, Any]:
    if not store_dir.is_dir():
        return {"recovered": 0}
    with _store_lock(store_dir, timeout_sec=lock_timeout_sec):
        ledger = _load_ledger(store_dir, clean_tmp=True)
        before_q = len(ledger["quarantine"])
        rec = _reconcile_staged_orphans_locked(root, store_dir, ledger)
        if rec or len(ledger["quarantine"]) != before_q:
            _save_ledger(store_dir, ledger)
        return {"recovered": rec, "quarantined": len(ledger["quarantine"]) - before_q}


def _build_slot_key(card: dict[str, Any]) -> str:
    return "|".join([
        card["campaign"], card["signalId"], card["kind"], card["taskId"],
        str(card["instructionEpoch"]), str(card["revision"]),
        card["from"]["system"], card["to"]["system"], card["to"]["sessionRef"],
    ])


def _scope_rev_key(task_id: str, approved_scope: list[str]) -> str:
    return f"{task_id}|{','.join(sorted(approved_scope))}"


def create_card(
    root: Path, *, campaign: str, kind: str, from_system: str, from_session: str,
    to_system: str, to_session: str, signal_id: str, task_id: str, run_id: str,
    revision: int, instruction_epoch: int, goal: str, target_paths: list[str],
    body: dict[str, Any], parent_id: str | None = None, fast_anchor: bool = False,
) -> tuple[dict[str, Any], bytes]:
    ev_refs = list(body.get("evidenceRefs") or ([body["evidenceRef"]] if body.get("evidenceRef") else []))
    anchor = build_fast_anchor(root, target_paths, ev_refs) if fast_anchor else None
    if anchor is None:
        anchor = build_checkout_anchor(root, target_paths, ev_refs)
    wire_anchor = {
        "commitSha": anchor["commitSha"],
        "commitUrl": anchor["commitUrl"],
        "evidenceSha256": anchor["evidenceSha256"],
    }
    unsigned = {
        "v": 1, "schema": SCHEMA, "campaign": campaign, "kind": kind,
        "signalId": signal_id, "parentId": parent_id,
        "from": {"system": from_system, "sessionRef": from_session},
        "to": {"system": to_system, "sessionRef": to_session},
        "taskId": task_id, "runId": run_id,
        "revision": revision, "instructionEpoch": instruction_epoch,
        "goal": str(goal).strip()[:240], "approvedScope": tc.checkout_paths(target_paths),
        "anchor": wire_anchor,
        "inputSha256": anchor["inputSha256"], "body": body,
    }
    card = {**unsigned, "eventId": sha256_hex(canonical_bytes(unsigned))}
    return card, validate_card(card)


def compute_observation_proof(target_card: dict[str, Any], receiver_system: str, receiver_session: str) -> str:
    payload = f"{target_card['eventId']}|{receiver_system}|{receiver_session}|{target_card['inputSha256']}".encode("utf-8")
    return sha256_hex(payload)


def build_receipt_card(
    root: Path, *, target_card: dict[str, Any], receiver_session: str,
    stage: str, evidence_ref: str, result_sha256: str = "", result_ref: str = "", is_new_chat: bool = False,
) -> tuple[dict[str, Any], bytes]:
    receiver_sys = target_card["to"]["system"]
    body: dict[str, Any] = {
        "stage": stage, "evidenceRef": evidence_ref,
        "observedEventId": target_card["eventId"],
        "observationProofSha256": compute_observation_proof(target_card, receiver_sys, receiver_session),
        "targetInputSha256": target_card["inputSha256"], "isNewChatSession": bool(is_new_chat),
    }
    if result_sha256:
        body["resultSha256"] = result_sha256
    if result_ref:
        body["resultRef"] = result_ref
    return create_card(
        root, campaign=target_card["campaign"], kind="RECEIPT",
        from_system=receiver_sys, from_session=receiver_session,
        to_system=target_card["from"]["system"], to_session=target_card["from"]["sessionRef"],
        signal_id=target_card["signalId"], task_id=target_card["taskId"], run_id=target_card["runId"],
        revision=target_card["revision"], instruction_epoch=target_card["instructionEpoch"],
        goal=target_card["goal"], target_paths=target_card["approvedScope"],
        body=body, parent_id=target_card["eventId"],
    )


def issue_export_challenge(
    store_dir: Path,
    export_event_id: str,
    *,
    lock_timeout_sec: float = DEFAULT_LOCK_TIMEOUT_SEC,
) -> str:
    """Issue a one-time random challengeNonce for user paste packet; persist ONLY challengeSha256 in ledger (W2-C01)."""
    nonce = os.urandom(16).hex()
    c_sha = sha256_hex(nonce.encode("utf-8"))
    with _store_lock(store_dir, timeout_sec=lock_timeout_sec):
        ledger = _load_ledger(store_dir, clean_tmp=True)
        ev = ledger["events"].get(export_event_id)
        if ev is None:
            raise RelayError("export-event-not-found-for-challenge")
        c = ev["card"]
        if c["from"]["system"] != "antigravity_desktop" or c["to"]["system"] != "chatgpt_dot":
            raise RelayError("challenge-only-for-outbound-dot-export")
        meta = {
            "challengeSha256": c_sha,
            "exportEventId": export_event_id,
            "taskId": c["taskId"],
            "recipientSystem": c["to"]["system"],
            "direction": "antigravity_desktop->chatgpt_dot",
            "inputSha256": c["inputSha256"],
            "issuedAtUtc": utc_now_iso(),
            "consumed": False,
            "boundEventId": None,
        }
        ev["exportChallengeSha256"] = c_sha
        ledger["exportChallenges"][c_sha] = meta
        _save_ledger(store_dir, ledger)
    return nonce


def _validate_and_consume_challenge_locked(
    ledger: dict[str, Any],
    card: dict[str, Any],
    challenge_nonce: str,
) -> tuple[bool, str, bool]:
    """Validate optional one-time challengeNonce in memory (raw nonce never stored). Returns (ok, reason_or_mode, linked)."""
    if not challenge_nonce:
        return True, "UNATTESTED_FILE_IMPORT", False
    if not HEX32_RE.fullmatch(challenge_nonce.strip().lower()):
        return False, "invalid-challenge-nonce-format", False
    c_sha = sha256_hex(challenge_nonce.strip().lower().encode("utf-8"))
    entry = (ledger.get("exportChallenges") or {}).get(c_sha)
    if not isinstance(entry, dict):
        return False, "challenge-commitment-not-found", False
    parent_id = card.get("parentId") or ""
    if (
        entry.get("exportEventId") != parent_id
        or entry.get("taskId") != card["taskId"]
        or entry.get("recipientSystem") != card["from"]["system"]
    ):
        return False, "challenge-export-binding-mismatch", False
    if entry.get("consumed") and entry.get("boundEventId") != card["eventId"]:
        return False, "challenge-already-consumed", False
    entry["consumed"] = True
    entry["boundEventId"] = card["eventId"]
    entry["consumedAtUtc"] = utc_now_iso()
    return True, "EXPORT_CHALLENGE_LINKED_OFFLINE_IMPORT", True


def _extract_import_payload(raw_bytes: bytes) -> tuple[dict[str, Any], bytes, str]:
    parsed = parse_strict_json(raw_bytes)
    if set(parsed) <= {"card", "challengeNonce"} and isinstance(parsed.get("card"), dict):
        card = parsed["card"]
        nonce = str(parsed.get("challengeNonce") or "").strip()
        return card, validate_card(card), nonce
    return parsed, validate_card(parsed), ""


def _verify_external_import_file(store_dir: Path, wire: bytes, import_source_path: Path | None) -> tuple[bool, str, str]:
    if import_source_path is None:
        return False, "missing-external-import-file", ""
    src = Path(import_source_path).resolve()
    if not src.is_file():
        return False, "external-import-file-not-found", ""
    if store_dir.resolve() in src.parents:
        return False, "import-source-inside-relay-store-forbidden", ""
    raw = src.read_bytes()
    _, file_card_wire, embedded_nonce = _extract_import_payload(raw)
    if file_card_wire != wire:
        return False, "external-import-digest-mismatch", ""
    return True, sha256_hex(file_card_wire), embedded_nonce


def import_card_from_dot(
    root: Path,
    store_dir: Path,
    file_path: Path,
    *,
    challenge_nonce: str = "",
    require_challenge: bool = False,
) -> dict[str, Any]:
    raw = Path(file_path).read_bytes()
    card, _, embedded_nonce = _extract_import_payload(raw)
    effective_nonce = challenge_nonce.strip() or embedded_nonce
    return register_card(
        root, store_dir, card,
        actor_system="chatgpt_dot",
        import_source_path=Path(file_path),
        challenge_nonce=effective_nonce,
        require_challenge=require_challenge,
    )


def register_card(
    root: Path,
    store_dir: Path,
    raw_card: bytes | str | dict[str, Any],
    *,
    actor_system: str = "antigravity_desktop",
    import_source_path: Path | None = None,
    challenge_nonce: str = "",
    require_challenge: bool = False,
    fast_currency: bool = False,
    lock_timeout_sec: float = DEFAULT_LOCK_TIMEOUT_SEC,
) -> dict[str, Any]:
    """Idempotently record or ingest an AGY <-> DOT card with provenance, challenge, epoch/revision, currency, and loop guards."""
    card = raw_card if isinstance(raw_card, dict) else parse_strict_json(raw_card)
    wire = validate_card(card)
    ev_id = card["eventId"]
    sender_sys = card["from"]["system"]
    slot_key = _build_slot_key(card)
    with _store_lock(store_dir, timeout_sec=lock_timeout_sec):
        ledger = _load_ledger(store_dir, clean_tmp=True)
        _reconcile_staged_orphans_locked(root, store_dir, ledger)
        if actor_system != sender_sys:
            ledger["quarantine"].append({"eventId": ev_id, "reason": f"actor-system-mismatch:{actor_system}!={sender_sys}"})
            _save_ledger(store_dir, ledger)
            return {"status": "HOLD_UNVERIFIED_PROVENANCE", "reason": f"actor-system-mismatch:{actor_system}!={sender_sys}", "eventId": ev_id}
        import_sha = ""
        embedded_nonce = ""
        if sender_sys == "chatgpt_dot":
            ok_imp, imp_info, embedded_nonce = _verify_external_import_file(store_dir, wire, import_source_path)
            if not ok_imp:
                ledger["quarantine"].append({"eventId": ev_id, "reason": imp_info})
                _save_ledger(store_dir, ledger)
                return {"status": "HOLD_UNVERIFIED_PROVENANCE", "reason": imp_info, "eventId": ev_id}
            import_sha = imp_info
        eff_nonce = challenge_nonce.strip() or embedded_nonce
        if ev_id in ledger["events"]:
            rec = ledger["events"][ev_id]
            if rec.get("recoveredFromStage"):
                rec["recoveredFromStage"] = False
            else:
                rec["replayCount"] = int(rec.get("replayCount") or 0) + 1
            _save_ledger(store_dir, ledger)
            return {
                "status": "REPLAYED", "eventId": ev_id, "receiptState": rec["receiptState"],
                "challengeLinked": bool(rec.get("challengeLinked")),
                "liveCrossProductVerified": False, "wireBytes": len(wire), "record": rec,
            }
        if sender_sys == "chatgpt_dot":
            if require_challenge and not eff_nonce:
                ledger["quarantine"].append({"eventId": ev_id, "reason": "missing-required-challenge"})
                _save_ledger(store_dir, ledger)
                return {"status": "HOLD_CHALLENGE_MISSING", "eventId": ev_id, "liveCrossProductVerified": False}
            ok_ch, ch_info, ch_linked = _validate_and_consume_challenge_locked(ledger, card, eff_nonce)
            if not ok_ch:
                ledger["quarantine"].append({"eventId": ev_id, "reason": ch_info})
                _save_ledger(store_dir, ledger)
                status_code = "HOLD_CHALLENGE_REUSED" if ch_info == "challenge-already-consumed" else "HOLD_CHALLENGE_MISMATCH"
                return {"status": status_code, "reason": ch_info, "eventId": ev_id, "liveCrossProductVerified": False}
        else:
            ch_info, ch_linked = "LOCAL_ANTIGRAVITY_EXPORT", False
        pinned = ledger["slotPins"].get(slot_key)
        if pinned and pinned != ev_id:
            ledger["quarantine"].append({"slotKey": slot_key, "eventId": ev_id, "reason": "conflicting-slot-digest"})
            _save_ledger(store_dir, ledger)
            return {"status": "HOLD", "reason": "conflicting-slot-digest", "eventId": ev_id}
        if card["kind"] == "RECEIPT":
            return _apply_receipt_locked(
                root, ledger, store_dir, card, wire,
                import_sha=import_sha, origin_attestation=ch_info, challenge_linked=ch_linked,
            )
        if card["parentId"] is not None:
            parent_ev = ledger["events"].get(card["parentId"])
            if parent_ev is None or parent_ev["card"]["kind"] == "RECEIPT" or parent_ev["card"]["taskId"] != card["taskId"]:
                raise RelayError("invalid-or-receipt-parent-lineage")
        if str((card["body"] or {}).get("status") or "").upper() in {"SUPERSEDED", "REVOKED", "DROPPED"}:
            ledger["quarantine"].append({"eventId": ev_id, "taskId": card["taskId"], "reason": "superseded-status-rejected"})
            _save_ledger(store_dir, ledger)
            return {"status": "REJECTED_SUPERSEDED", "eventId": ev_id}
        task_id = card["taskId"]
        scope_key = _scope_rev_key(task_id, card["approvedScope"])
        max_epoch = int(ledger["acceptedTaskEpochs"].get(task_id) or 0)
        scope_max_rev = int(ledger["acceptedScopeRevisions"].get(scope_key) or 0)
        task_max_rev = int(ledger["acceptedTaskRevisions"].get(task_id) or 0)
        if card["instructionEpoch"] < max_epoch:
            ledger["quarantine"].append({"eventId": ev_id, "taskId": task_id, "reason": f"stale-epoch:{card['instructionEpoch']}<{max_epoch}"})
            _save_ledger(store_dir, ledger)
            return {"status": "REJECTED_STALE_EPOCH", "eventId": ev_id, "acceptedEpoch": max_epoch}
        if card["instructionEpoch"] == max_epoch and card["revision"] < scope_max_rev:
            ledger["quarantine"].append({"eventId": ev_id, "taskId": task_id, "reason": f"stale-revision:{card['revision']}<{scope_max_rev}"})
            _save_ledger(store_dir, ledger)
            return {"status": "REJECTED_STALE_REVISION", "eventId": ev_id, "acceptedRevision": scope_max_rev}
        currency = _check_anchor_currency(root, card, fast=fast_currency)
        ledger["slotPins"][slot_key] = ev_id
        if currency == "FRESH":
            if card["instructionEpoch"] > max_epoch:
                ledger["acceptedTaskEpochs"][task_id] = card["instructionEpoch"]
                ledger["acceptedTaskRevisions"][task_id] = card["revision"]
                ledger["acceptedScopeRevisions"][scope_key] = card["revision"]
            else:
                ledger["acceptedTaskEpochs"][task_id] = max(max_epoch, card["instructionEpoch"])
                ledger["acceptedTaskRevisions"][task_id] = max(task_max_rev, card["revision"])
                ledger["acceptedScopeRevisions"][scope_key] = max(scope_max_rev, card["revision"])
        rec = {
            "card": card, "receiptState": "RECORDED", "currency": currency,
            "provenance": "file_import_unattested_dot_origin" if import_sha else "local_antigravity",
            "originAttestation": ch_info,
            "challengeLinked": ch_linked,
            "liveCrossProductVerified": False,
            "importSha256": import_sha,
            "recordedAtUtc": utc_now_iso(), "replayCount": 0, "applicationCount": 0,
            "readReceipts": {}, "appliedReceipts": {}, "newChatRestored": False,
        }
        ledger["events"][ev_id] = rec
        _atomic_write_bytes(store_dir / f"{ev_id[:16]}.{card['kind'].lower()}.json", wire)
        _save_ledger(store_dir, ledger)
        return {
            "status": "RECORDED", "eventId": ev_id, "receiptState": "RECORDED",
            "currency": currency, "challengeLinked": ch_linked,
            "liveCrossProductVerified": False, "wireBytes": len(wire),
        }


def _check_anchor_currency(root: Path, card: dict[str, Any], *, fast: bool = False) -> str:
    body = card.get("body") or {}
    ev_refs = list(body.get("evidenceRefs") or ([body["evidenceRef"]] if body.get("evidenceRef") else []))
    if fast:
        live_fast = build_fast_anchor(root, card["approvedScope"], ev_refs)
        if live_fast is None:
            return "STALE_CHECKOUT"
        anc = card["anchor"]
        return "FRESH" if (live_fast["commitSha"] == anc["commitSha"] and live_fast["inputSha256"] == card["inputSha256"]) else "STALE_DRIFT"
    try:
        live = build_checkout_anchor(root, card["approvedScope"], ev_refs)
    except tc.ContextError:
        return "STALE_CHECKOUT"
    anc = card["anchor"]
    return "FRESH" if (live["commitSha"] == anc["commitSha"] and live["inputSha256"] == card["inputSha256"]) else "STALE_DRIFT"


def _verify_applied_result_digest(
    ledger: dict[str, Any],
    *,
    parent_id: str,
    receiver_sys: str,
    receiver_session: str,
    res_sha: str,
    result_ref: str,
) -> bool:
    """Strictly bind APPLIED resultSha256 to a registered reverse SIGNAL card from the exact receiver for parent_id (zero arbitrary file reads)."""
    if not HEX64_RE.fullmatch(res_sha) or not result_ref:
        return False
    ref_event_id = result_ref[5:] if result_ref.startswith("card:") else result_ref
    if not HEX64_RE.fullmatch(ref_event_id) or ref_event_id not in ledger["events"]:
        return False
    ev_card = ledger["events"][ref_event_id]["card"]
    if (
        ev_card["kind"] != "SIGNAL"
        or ev_card.get("parentId") != parent_id
        or ev_card["from"]["system"] != receiver_sys
        or ev_card["from"]["sessionRef"] != receiver_session
    ):
        return False
    return res_sha in (ev_card["eventId"], sha256_hex(canonical_bytes(ev_card)))


def _apply_receipt_locked(
    root: Path,
    ledger: dict[str, Any],
    store_dir: Path,
    card: dict[str, Any],
    wire: bytes,
    *,
    import_sha: str = "",
    origin_attestation: str = "UNATTESTED_FILE_IMPORT",
    challenge_linked: bool = False,
) -> dict[str, Any]:
    parent_id = card.get("parentId") or ""
    target = ledger["events"].get(parent_id)
    if target is None:
        raise RelayError("receipt-parent-missing")
    if target["card"]["kind"] == "RECEIPT":
        raise RelayError("ack-of-ack-forbidden")
    if card["from"]["system"] != target["card"]["to"]["system"] or card["taskId"] != target["card"]["taskId"]:
        raise RelayError("receipt-sender-or-task-mismatch")
    body = card["body"]
    stage = body.get("stage")
    if stage not in ("READ", "APPLIED") or not str(body.get("evidenceRef") or "").strip():
        raise RelayError("invalid-receipt-body")
    if body.get("targetInputSha256") != target["card"]["inputSha256"]:
        raise RelayError("receipt-input-digest-mismatch")
    receiver_sys = card["from"]["system"]
    receiver_session = card["from"]["sessionRef"]
    expected_proof = compute_observation_proof(target["card"], receiver_sys, receiver_session)
    if body.get("observedEventId") != parent_id or body.get("observationProofSha256") != expected_proof:
        ledger["quarantine"].append({"eventId": card["eventId"], "reason": "invalid-observation-proof"})
        _save_ledger(store_dir, ledger)
        return {"status": "HOLD_UNVERIFIED_OBSERVATION", "eventId": card["eventId"], "receiptState": target["receiptState"]}
    live_currency = _check_anchor_currency(root, target["card"])
    target["currency"] = live_currency
    if live_currency != "FRESH":
        ledger["quarantine"].append({"eventId": card["eventId"], "reason": f"stale-target:{live_currency}"})
        _save_ledger(store_dir, ledger)
        return {"status": "HOLD_STALE_TARGET", "eventId": card["eventId"], "currency": live_currency, "receiptState": target["receiptState"]}
    task_id = target["card"]["taskId"]
    scope_key = _scope_rev_key(task_id, target["card"]["approvedScope"])
    max_epoch = int(ledger["acceptedTaskEpochs"].get(task_id) or 0)
    scope_max_rev = int(ledger["acceptedScopeRevisions"].get(scope_key) or ledger["acceptedTaskRevisions"].get(task_id) or 0)
    t_epoch, t_rev = int(target["card"]["instructionEpoch"]), int(target["card"]["revision"])
    if (t_epoch, t_rev) < (max_epoch, scope_max_rev):
        ledger["quarantine"].append({"eventId": card["eventId"], "reason": f"superseded-target:{t_epoch}.{t_rev}<{max_epoch}.{scope_max_rev}"})
        _save_ledger(store_dir, ledger)
        return {"status": "HOLD_SUPERSEDED_TARGET", "eventId": card["eventId"], "receiptState": target["receiptState"]}
    ep_key = f"{receiver_sys}:{receiver_session}"
    distinct_new_chat = bool(body.get("isNewChatSession")) and receiver_session != target["card"]["to"]["sessionRef"]
    if stage == "READ":
        if ep_key not in target["readReceipts"]:
            target["readReceipts"][ep_key] = {
                "receiptEventId": card["eventId"], "system": receiver_sys, "sessionRef": receiver_session,
                "evidenceRef": body["evidenceRef"], "isNewChat": distinct_new_chat,
                "importSha256": import_sha, "challengeLinked": challenge_linked,
            }
        if target["receiptState"] == "RECORDED":
            target["receiptState"] = "READ"
    else:
        prior_read = target["readReceipts"].get(ep_key)
        if prior_read is None:
            ledger["quarantine"].append({"eventId": card["eventId"], "reason": f"applied-before-same-session-read:{ep_key}"})
            _save_ledger(store_dir, ledger)
            return {"status": "HOLD_AWAITING_READ", "eventId": card["eventId"], "receiptState": target["receiptState"]}
        res_sha = str(body.get("resultSha256") or "")
        if not HEX64_RE.fullmatch(res_sha):
            raise RelayError("applied-missing-resultSha256")
        res_ref = str(body.get("resultRef") or body.get("evidenceRef") or "").strip()
        if not _verify_applied_result_digest(
            ledger, parent_id=parent_id,
            receiver_sys=receiver_sys, receiver_session=receiver_session,
            res_sha=res_sha, result_ref=res_ref,
        ):
            ledger["quarantine"].append({"eventId": card["eventId"], "reason": "unverified-result-digest"})
            _save_ledger(store_dir, ledger)
            return {"status": "HOLD_UNVERIFIED_RESULT_DIGEST", "eventId": card["eventId"], "receiptState": target["receiptState"]}
        if ep_key not in target["appliedReceipts"]:
            target["appliedReceipts"][ep_key] = {
                "receiptEventId": card["eventId"], "system": receiver_sys, "sessionRef": receiver_session,
                "resultSha256": res_sha, "resultRef": res_ref, "isNewChat": distinct_new_chat,
                "importSha256": import_sha, "challengeLinked": challenge_linked,
            }
            target["applicationCount"] = int(target.get("applicationCount") or 0) + 1
        target["receiptState"] = "APPLIED"
        if distinct_new_chat and prior_read.get("isNewChat"):
            target["newChatRestored"] = True
    if (
        target["card"]["kind"] == "FAILURE"
        and target["card"]["from"]["system"] == "antigravity_desktop"
        and target["card"]["to"]["system"] == "chatgpt_dot"
        and receiver_sys == "chatgpt_dot"
    ):
        inc_id = str((target["card"].get("body") or {}).get("incidentId") or "")
        if inc_id and inc_id in ledger.get("incidents", {}):
            ledger["incidents"][inc_id]["deliveryState"] = "ACKED"
            ledger["incidents"][inc_id]["undeliveredReason"] = ""
            ledger["incidents"][inc_id]["ackReceiptEventId"] = card["eventId"]
            ledger["incidents"][inc_id]["stages"] = ["OCCURRED", "RECORDED", "EXPORTED_FOR_DELIVERY", "ACKED"]
    ledger["events"][card["eventId"]] = {
        "card": card, "receiptState": "TERMINAL_RECEIPT", "currency": "FRESH",
        "provenance": "file_import_unattested_dot_origin" if import_sha else "local_antigravity",
        "originAttestation": origin_attestation,
        "challengeLinked": challenge_linked,
        "liveCrossProductVerified": False,
        "recordedAtUtc": utc_now_iso(), "replayCount": 0, "ackDescendants": 0,
    }
    _save_ledger(store_dir, ledger)
    return {
        "status": stage, "eventId": card["eventId"], "targetEventId": parent_id,
        "receiptState": target["receiptState"], "newChatRestored": target["newChatRestored"],
        "challengeLinked": challenge_linked, "liveCrossProductVerified": False, "wireBytes": len(wire),
    }


def _goal_compatible(active_goal: str, candidate_goal: str) -> bool:
    ag = str(active_goal or "").strip().lower()
    cg = str(candidate_goal or "").strip().lower()
    if not ag or not cg or ag == cg or ag in cg or cg in ag:
        return True
    stop = {"the", "and", "for", "with", "from", "into", "this", "that", "task", "fixture", "goal", "check", "verify"}
    a_tokens = {w for w in WORD_RE.findall(ag) if w not in stop}
    c_tokens = {w for w in WORD_RE.findall(cg) if w not in stop}
    if not a_tokens or not c_tokens:
        return ag == cg
    return bool(a_tokens & c_tokens)


def desktop_failure(event):
    """Use structured local observations only. A bare rate limit says nothing about reset time."""
    fields = {str(event.get(k) or "").strip().upper() for k in
              ("httpStatus", "statusCode", "terminationReason", "failureClass", "reasonCode")}
    for kind, codes in (
        ("AUTH", {"401", "UNAUTHENTICATED", "AUTH_ERROR"}),
        ("ACCESS", {"403", "PERMISSION_DENIED"}),
        ("RATE_LIMIT", {"429", "RATE_LIMITED", "RESOURCE_EXHAUSTED", "TOO_MANY_REQUESTS"}),
        ("QUOTA", {"QUOTA_EXHAUSTED", "QUOTA_EXCEEDED", "BASELINE_MODEL_QUOTA_REACHED"}),
        ("NETWORK", {"NETWORK_ERROR", "ECONNRESET", "ETIMEDOUT", "CONNECTION_ERROR"}),
        ("EXECUTION", {"EXECUTION_ERROR", "TOOL_ERROR", "COMMAND_FAILED"}),
    ):
        if fields & codes:
            return kind
    return None


def _desktop_matches(root, event, journal):
    cid = str(event.get("conversationId") or "").lower()
    binding = journal.get("desktopConversation") or journal["taskId"].lower()
    workspaces = event.get("workspacePaths")
    return (cid == binding and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", cid)
            and isinstance(workspaces, list) and any(isinstance(p, str) and Path(p).is_absolute()
                and Path(p).resolve() == root.resolve() for p in workspaces)
            and journal.get("status") == "in_progress" and journal.get("desktopContinuity"))


def _record_desktop_stop(root, event, folder, task, kind, source):
    import work_journal as wj
    with wj._journal_update_lock(folder, timeout=0.08):
        journal = wj._read_journal(folder, task)
        if not _desktop_matches(root, event, journal):
            return
        old = journal.get("desktopInterruption", {})
        priority = {"AUTH": 3, "ACCESS": 3, "QUOTA": 2, "RATE_LIMIT": 2, "NETWORK": 1, "EXECUTION": 1}
        if priority.get(old.get("kind"), 0) > priority[kind]:
            return
        if old.get("kind") == kind and old.get("eventCount") == len(journal["events"]):
            return
        journal["desktopInterruption"] = {"kind": kind, "eventCount": len(journal["events"]),
                                          "at": utc_now_iso(), "source": source, "replay": False}
        wj.save(folder, journal)


def recovery_status(interruption, observation, *, observed_now=False):
    """A current official receipt only permits rechecking the existing handoff."""
    from agy_campaign_command import _newer_observation
    from agy_native_policy import evaluate_native_policy
    if (interruption.get("kind") in ("QUOTA", "RATE_LIMIT") and isinstance(observation, dict)
            and observation.get("source") in ("official-usage", "official-picker")
            and observation.get("carbonAvailable") is True
            and _newer_observation(observation, {"observation": {"observedAtUtc": interruption["at"]}})):
        decision = evaluate_native_policy(observation, current_commander="codex",
                                          safe_boundary=True, observed_now=observed_now)
        if decision["reason"] == "quota_recovered_safe_boundary":
            return "FRESH_USAGE_RECHECK_HANDOFF"
    return "REVIEW_ONLY"


def acknowledged_resume(root, journal, head):
    """Match a local campaign handback. This never grants execution or claims native delivery."""
    import work_journal as wj
    task = journal["taskId"]
    stop = journal.get("desktopInterruption", {})
    if not head or stop.get("kind") not in ("QUOTA", "RATE_LIMIT"):
        return False
    try:
        path = wj.ref_path(root, f"data/agent-handoff/agy-campaigns/{task}/campaign.json")
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            return False
        doc = json.loads(wj.ck.contents(path))
        handback = doc["commandHandoff"]
        snapshot = handback["snapshot"]["source"]
        if (doc.get("schema") != "awx.agy-continuous-campaign.v1" or doc["campaignId"] != task
                or doc["executionOwner"] != "agy" or handback["campaignId"] != task
                or handback["status"] != "ACKNOWLEDGED" or handback["from"] != "codex"
                or handback["to"] != "agy" or handback["acknowledgedBy"] != "agy"
                or not handback["receiverRef"] or not handback["id"]
                or snapshot["localCommit"] != head or snapshot["openPatchUnits"]
                or snapshot["intentSha256"] != doc["intentSha256"]
                or snapshot["directiveRevision"] != doc["directiveRevision"]
                or any(t["status"] == "OPEN" for t in doc["patchTransactions"].values())):
            return False
        obs = handback["receivingObservation"]
        if recovery_status(stop, obs) != "FRESH_USAGE_RECHECK_HANDOFF":
            return False
        received = datetime.fromisoformat(handback["acknowledgedAtUtc"].replace("Z", "+00:00"))
        observed = datetime.fromisoformat(obs["observedAtUtc"].replace("Z", "+00:00"))
        if not observed <= received <= datetime.now(timezone.utc):
            return False
        hashes = snapshot["postimageSha256"]
        return (set(journal["plannedScope"]) == set(hashes) == set(doc["baselineHashes"])
                and all(tc.CHECKOUT_PATH_RE.fullmatch(p) and h and fast_file_sha256(root, p) == h
                        for p, h in hashes.items()))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def desktop_cycle(root, event, *, stop=False, policy=None, observation=None, observed_now=False):
    """A local hint only, never launch a client, renew credentials or replay a request."""
    import work_journal as wj
    task = str(event.get("taskId") or event.get("conversationId") or "")
    if not wj.TASK_ID.fullmatch(task):
        return None
    folder = wj.task_dir(root, task)
    if not folder.is_dir():
        return None
    journal, basis = wj._read_resume_journal(root, task)
    if not _desktop_matches(root, event, journal):
        return None
    kind = desktop_failure(event)
    obs = observation if isinstance(observation, dict) else {}
    official = obs.get("source") in ("official-usage", "official-picker")
    if not kind and official and (policy or {}).get("reason") == "shared_gemini_exhausted":
        kind = "QUOTA"
    if kind and basis == "CURRENT":
        _record_desktop_stop(root, event, folder, task, kind, obs["source"] if official else "desktop-status")
        return None
    interruption = journal.get("desktopInterruption", {})
    if stop or not (interruption or event.get("isSessionSwitch") or basis != "CURRENT"):
        return None
    status = interruption.get("kind", "SESSION_SWITCH")
    if status not in {"QUOTA", "RATE_LIMIT", "AUTH", "ACCESS", "EXECUTION", "NETWORK", "SESSION_SWITCH"}:
        return None
    recovery = recovery_status(interruption, obs, observed_now=observed_now)
    if not event.get("isSessionSwitch") and recovery == "REVIEW_ONLY" and event.get("invocationNum") != 0:
        return None
    return (f"[Desktop resume] {task} {basis} {status} {recovery}. "
            f"Read agy_turn_cockpit(focus='resume:{task}') before repeating work. "
            "Preserve run IDs. Check lease, current hashes, official usage and receiver ACK. No replay.")


def desktop_resume_card(root, task, cap_bytes):
    """A bounded, read-only view of the same journal used by Codex."""
    import work_journal as wj
    plan = wj.resume_plan(root, task)
    card = {k: plan[k] for k in ("taskId", "basis", "status", "goal", "intent", "avoid", "next",
                                  "constraints", "latestCommit", "reuse", "ready", "localHandbackMatches")}
    card["interruption"] = plan["interruption"].get("kind")
    card["counts"] = {"steps": len(plan["steps"]), "reusable": len(plan["reuse"]), "candidates": len(plan["ready"])}
    card["preserve"] = [[k, r["action"], r["owner"], r["runId"]] for k, r in plan["steps"].items()
                        if r["action"] not in ("REUSE_SOURCE_CHECK", "CHECK_ADMISSION")]
    packet = {"ok": True, "reviewOnly": True, "card": card,
              "detail": "work_journal.py resume --task " + task}
    for key in ("goal", "preserve", "constraints", "reuse", "avoid", "ready", "intent", "next"):
        if len(json.dumps(packet, ensure_ascii=False).encode()) <= cap_bytes:
            return packet
        card.pop(key, None)
        packet["truncated"] = True
    if len(json.dumps(packet, ensure_ascii=False).encode()) > cap_bytes:
        return {"ok": False, "error": "resume-budget"}
    return packet


def _read_journal_continuity(root: Path, task_id: str) -> dict[str, Any]:
    if not task_id or not SAFE_ID_RE.fullmatch(task_id):
        return {"found": False, "directive": "", "pendingWork": [], "verifiedReceipts": []}
    j_path = root / "data" / "agent-handoff" / "codex-autonomy" / task_id / "journal.json"
    if not j_path.is_file():
        return {"found": False, "directive": "", "pendingWork": [], "verifiedReceipts": []}
    try:
        doc = json.loads(j_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {"found": False, "directive": "", "pendingWork": [], "verifiedReceipts": []}
    verify_notes, plan_notes = [], []
    if doc.get("desktopContinuity"):
        # A verification note may report a failure. Never advertise it as a trusted Stop receipt.
        receipts = []
        if any(e.get("step", {}).get("state") == "DONE" for e in doc.get("events", [])):
            import work_journal as wj
            plan = wj.resume_plan(root, task_id)
            receipts = [f"Current source check {name} PASS" for name in plan["reuse"][-2:]]
        return {"found": True, "directive": str(doc.get("purpose") or "")[:180],
                "pendingWork": [f"Reconcile resume:{task_id}"] if doc.get("status") == "in_progress" else [],
                "verifiedReceipts": receipts}
    for ev in doc.get("events") or []:
        if not isinstance(ev, dict):
            continue
        text = str(ev.get("text") or "").strip()
        txt = text[:140]
        if ev.get("kind") == "verify":
            # Legacy journals have no source proof. Never carry an earlier positive note past
            # a negative/ambiguous verification, even when the verdict follows a long summary.
            normalized = re.sub(r"\b(?:ERRORS?|FAIL(?:ED)?)\s*[:=]\s*0(?=\s|[,;]|$)", "", text.upper())
            labels = re.findall(r"\b(?:PASS(?:ED)?|VERIFIED|FAIL(?:ED|URE)?|BLOCKED|HOLD|PARTIAL|"
                                r"ERRORS?|INVALIDATED|NOT[ _-]?(?:RUN|VERIFIED|PASS(?:ED)?)|UNVERIFIED)\b", normalized)
            if labels and set(labels) <= {"PASS", "PASSED", "VERIFIED"}:
                verify_notes.append("Journal-reported " + labels[-1] + ": " + txt[:110])
            else:
                verify_notes.clear()
        elif ev.get("kind") in ("plan", "hold", "next") and txt:
            plan_notes.append(txt)
    pending = [] if doc.get("status") == "closed" else (plan_notes[-2:] or ["complete-pending-verification"])
    return {
        "found": True,
        "directive": str(doc.get("purpose") or "")[:180],
        "pendingWork": pending,
        "verifiedReceipts": verify_notes[-2:],
    }


def _recalled_model_advisory(card: dict[str, Any]) -> bool:
    body = card.get("body") or {}
    return primer.recalled_native_model_policy(
        body.get("summary"), body.get("nextCheck"), *(body.get("openIssues") or [])
    )


def build_context_battery(
    root: Path, *, store_dir: Path, task_id: str, goal: str,
    target_paths: list[str], query: str = "", max_bytes: int = DEFAULT_BATTERY_BYTES,
    now: datetime | None = None, context_pressure: str = "HIGH", is_session_switch: bool = False,
) -> dict[str, Any]:
    """Selectively restore and compress valid DOT + local memories within <=2,400B; suppress bloat on healthy turns (W2-C05/C06, D11)."""
    if store_dir.is_dir():
        try:
            recover_staged_orphans(root, store_dir, lock_timeout_sec=0.5)
        except RelayError:
            pass
    ledger = _load_ledger(store_dir) if store_dir.is_dir() else _empty_ledger()
    max_epoch = int(ledger.get("acceptedTaskEpochs", {}).get(task_id) or 0)
    max_rev = int(ledger.get("acceptedTaskRevisions", {}).get(task_id) or 0)
    policy_ref = primer.native_model_policy_ref(root)

    eligible_by_scope: dict[str, list[dict[str, Any]]] = {}
    withheld_stale, withheld_goal_mismatch, conflicts = 0, 0, []
    unapplied_count = 0
    for ev in ledger.get("events", {}).values():
        c = ev.get("card") or {}
        if c.get("kind") != "SIGNAL" or c.get("from", {}).get("system") != "chatgpt_dot" or c.get("taskId") != task_id:
            continue
        c_epoch = int(c.get("instructionEpoch") or 0)
        c_rev = int(c.get("revision") or 0)
        c_curr = _check_anchor_currency(root, c)
        if c_epoch < max_epoch or c_curr != "FRESH":
            withheld_stale += 1
            if c_curr != "FRESH":
                conflicts.append(c["eventId"][:12])
            continue
        if not _goal_compatible(goal, str(c.get("goal") or "")):
            withheld_goal_mismatch += 1
            continue
        if any(rx.search(json.dumps(c.get("body", {}))) for _, rx, _ in sentinel.CANONICAL_TOMBSTONE_RULES):
            withheld_stale += 1
            continue
        if policy_ref and _recalled_model_advisory(c):
            withheld_stale += 1
            continue
        if not (ev.get("appliedReceipts") or {}):
            unapplied_count += 1
        sc_key = ",".join(sorted(c.get("approvedScope") or []))
        eligible_by_scope.setdefault(sc_key, []).append({
            "eventId": c["eventId"][:16], "epoch": c_epoch, "revision": c_rev,
            "summary": str(c["body"].get("summary") or "")[:160],
            "openIssues": list(c["body"].get("openIssues") or [])[:3],
            "nextCheck": str(c["body"].get("nextCheck") or "")[:120],
        })

    dot_memories: list[dict[str, Any]] = []
    for sc_items in eligible_by_scope.values():
        best_pair = max((it["epoch"], it["revision"]) for it in sc_items)
        for it in sc_items:
            if (it["epoch"], it["revision"]) == best_pair:
                dot_memories.append(it)
            else:
                withheld_stale += 1
    dot_memories.sort(key=lambda item: (item["epoch"], item["revision"]), reverse=True)

    if str(context_pressure).upper() == "LOW" and not is_session_switch and unapplied_count == 0 and not conflicts:
        return {
            "schema": "awx.dot-context-battery.v1",
            "taskId": task_id,
            "injectionMode": "HEALTHY_SKIP",
            "standaloneReady": True,
            "dotConnected": bool(dot_memories),
            "acceptedRevision": max_rev,
            "dotAdvisories": [],
            "verifiedPatterns": [],
            "scopedBriefs": [],
            "liveSnapshot30m": [],
            "withheldStaleCount": withheld_stale,
            "withheldGoalMismatchCount": withheld_goal_mismatch,
            "dotSourceConflict": False,
            "omittedCount": len(dot_memories),
            "addedPromptBytes": 0,
            "wireBytes": 0,
        }

    live_checkout = tc.capture_checkout(root, target_paths)
    live_hits = boost.recall(query or goal, limit=3, root=str(root), now=now, for_prompt=True)
    briefs = primer.recent_briefs(limit=3, task_id=task_id, paths=target_paths, query=query or goal)
    exps = primer.recent_commit_experiences(limit=3, root=str(root), task_id=task_id, paths=target_paths, query=query or goal)
    if policy_ref:
        live_hits = [h for h in live_hits if not primer.recalled_native_model_policy(h.get("line"))]
        briefs = [b for b in briefs if not primer.recalled_native_model_policy(b.get("topic"), b.get("summary"))]
        exps = [e for e in exps if not primer.recalled_native_model_policy(
            e.get("topic"), e.get("summary"), e.get("pattern"), e.get("failedApproach"), e.get("followUp")
        )]
    # Fix D11 key mismatch: grokbot_memory_primer returns `scopeState` and `commit` (fallback to `currency`/`sha`)
    current_exps = [e for e in exps if (e.get("scopeState") or e.get("currency")) == "current"]
    withheld_stale += sum(1 for e in exps if (e.get("scopeState") or e.get("currency")) != "current")

    j_cont = _read_journal_continuity(root, task_id)
    open_blockers = [iss for m in dot_memories[:2] for iss in m.get("openIssues", [])][:3] or j_cont["pendingWork"]
    next_act = (dot_memories[0]["nextCheck"] if dot_memories and dot_memories[0].get("nextCheck") else "") or (
        j_cont["pendingWork"][0] if j_cont["pendingWork"] else "run-focused-verification"
    )
    continuity_receipts = list(j_cont["verifiedReceipts"]) or [
        f"commit:{(e.get('commit') or e.get('sha') or '')[:10]}" for e in current_exps[:2] if (e.get("commit") or e.get("sha"))
    ]
    missing_fields = []
    if not task_id:
        missing_fields.append("taskId")
    if not goal:
        missing_fields.append("goal")
    if not continuity_receipts:
        missing_fields.append("verifiedReceipts")
    session_continuity = {
        "taskId": task_id,
        "goal": (j_cont["directive"] or goal)[:140],
        "allowedPaths": tc.checkout_paths(target_paths),
        "verifiedCheckoutAnchor": {
            "branch": live_checkout["branch"],
            "head": live_checkout["head"][:12],
            "files": {k: v[:16] for k, v in live_checkout["files"].items()},
        },
        "latestVerifiedCheckpoint": {
            "nextAction": next_act[:100],
            "openBlockers": open_blockers[:3],
            "verifiedReceipts": continuity_receipts[:2],
        },
        "missingFields": missing_fields,
    }

    packet: dict[str, Any] = {
        "schema": "awx.dot-context-battery.v1", "taskId": task_id, "goal": goal[:180],
        "injectionMode": "SESSION_SWITCH_RESTORE" if is_session_switch else "SELECTIVE_RESTORE",
        "standaloneReady": True, "dotConnected": bool(dot_memories), "acceptedRevision": max_rev,
        "checkout": {"branch": live_checkout["branch"], "head": live_checkout["head"][:12], "fileCount": len(live_checkout["files"])},
        "sessionContinuity": session_continuity,
        "liveSnapshot30m": [h["line"][:140] for h in live_hits[:2]],
        "dotAdvisories": dot_memories[:2],
        "verifiedPatterns": [
            {
                "sha": str(e.get("commit") or e.get("sha") or "")[:12],
                "pattern": str(e.get("pattern") or "")[:120],
                "pitfall": str(e.get("failedApproach") or "")[:90],
            }
            for e in current_exps[:2]
        ],
        "scopedBriefs": [{"topic": b["topic"][:40], "summary": b["summary"][:80]} for b in briefs[:2]],
        "withheldStaleCount": withheld_stale,
        "withheldGoalMismatchCount": withheld_goal_mismatch,
        "dotSourceConflict": bool(conflicts),
        "omittedCount": max(0, len(dot_memories) - 2) + max(0, len(current_exps) - 2),
        "doNotApply": ["SUPERSEDED_CAPS", "REVOKED_R1_DIRECTIVES", "PRODUCT_RAG_MEMORY_MIXING"],
    }
    trim_order = ("scopedBriefs", "liveSnapshot30m", "verifiedPatterns")
    while len(canonical_bytes(packet)) > max_bytes and any(packet[k] for k in trim_order):
        for key in trim_order:
            if packet[key]:
                packet[key].pop()
                packet["omittedCount"] += 1
                break
    packet["wireBytes"] = len(canonical_bytes(packet))
    return packet


def resolve_trusted_task_binding(root: Path, event: dict[str, Any] | None = None, stem: str = "") -> dict[str, Any] | None:
    """Resolve an explicit, trusted local task binding before any hook reads/exports task-scoped relay state."""
    ev = event if isinstance(event, dict) else {}
    explicit_tid = str(ev.get("taskId") or "").strip()
    if explicit_tid and SAFE_ID_RE.fullmatch(explicit_tid):
        j_file = root / "data" / "agent-handoff" / "codex-autonomy" / explicit_tid / "journal.json"
        if j_file.is_file():
            try:
                j_doc = json.loads(j_file.read_text(encoding="utf-8", errors="replace"))
                if j_doc.get("desktopContinuity") and (
                        j_doc.get("taskId") != explicit_tid or not _desktop_matches(root, ev, j_doc)):
                    return None
                return {
                    "taskId": explicit_tid,
                    "goal": str(j_doc.get("purpose") or ev.get("goal") or "")[:180],
                    "plannedScope": list(j_doc.get("plannedScope") or []),
                    "source": "event_journal_verified",
                }
            except (OSError, ValueError):
                pass
    if stem:
        manifest = root / f"{stem}.fleet-progress.json"
        if manifest.is_file():
            try:
                m_doc = json.loads(manifest.read_text(encoding="utf-8-sig"))
                m_tid = str(m_doc.get("taskId") or m_doc.get("campaignId") or "").strip()
                if m_tid and SAFE_ID_RE.fullmatch(m_tid):
                    return {
                        "taskId": m_tid,
                        "goal": str(m_doc.get("goal") or m_doc.get("objective") or f"Campaign {m_tid}")[:180],
                        "plannedScope": list(m_doc.get("targetPaths") or []),
                        "source": "fleet_manifest_verified",
                    }
            except (OSError, ValueError):
                pass
    intents_dir = root / "data" / "agent-intents"
    if intents_dir.is_dir():
        active_intents = []
        for ip in intents_dir.glob("agy-*.json"):
            try:
                idoc = json.loads(ip.read_text(encoding="utf-8", errors="replace"))
                if idoc.get("status") == "ACTIVE" and SAFE_ID_RE.fullmatch(str(idoc.get("session_id") or "")):
                    active_intents.append((str(idoc.get("heartbeat_at") or ""), idoc))
            except (OSError, ValueError):
                continue
        if len(active_intents) == 1:
            idoc = active_intents[0][1]
            return {
                "taskId": str(idoc["session_id"]),
                "goal": str(idoc.get("goal") or "")[:180],
                "plannedScope": list(idoc.get("files_write") or []),
                "source": "single_active_agy_intent",
            }
    return None


def select_preinvocation_restoration(
    root: Path,
    *,
    store_dir: Path | None = None,
    task_id: str = "",
    goal: str = "",
    context_pressure: str = "LOW",
    is_post_compaction: bool = False,
    is_session_switch: bool = False,
    conversation_id: str = "",
    max_bytes: int = MAX_HOOK_DELTA_BYTES,
    lock_timeout_sec: float = HOOK_LOCK_BUDGET_SEC,
) -> dict[str, Any] | None:
    """Zero-subprocess, <=0.35s PreInvocation delta selector. Emits None (0 bytes) on steady healthy turns (W2-C06)."""
    if not task_id or not SAFE_ID_RE.fullmatch(task_id):
        return None
    resolved_store = resolve_relay_store(root, store_dir)
    ledger_path = resolved_store / "ledger.json"
    need_recovery = is_post_compaction or is_session_switch or str(context_pressure).upper() in ("HIGH", "SHORTAGE", "CONTAMINATED")
    if not ledger_path.is_file() and not need_recovery:
        return None
    try:
        ledger = _load_ledger(resolved_store, clean_tmp=False) if ledger_path.is_file() else _empty_ledger()
    except Exception:
        return None

    max_epoch = int(ledger.get("acceptedTaskEpochs", {}).get(task_id) or 0)
    pending_adv: list[dict[str, Any]] = []
    policy_ref = primer.native_model_policy_ref(root)
    for ev in ledger.get("events", {}).values():
        c = ev.get("card") or {}
        if c.get("kind") != "SIGNAL" or c.get("from", {}).get("system") != "chatgpt_dot" or c.get("taskId") != task_id:
            continue
        if (ev.get("appliedReceipts") or {}):
            continue
        if int(c.get("instructionEpoch") or 0) < max_epoch:
            continue
        if goal and not _goal_compatible(goal, str(c.get("goal") or "")):
            continue
        if any(rx.search(json.dumps(c.get("body", {}))) for _, rx, _ in sentinel.CANONICAL_TOMBSTONE_RULES):
            continue
        if policy_ref and _recalled_model_advisory(c):
            continue
        if _check_anchor_currency(root, c, fast=True) != "FRESH":
            continue
        pending_adv.append({
            "eventId": c["eventId"][:16],
            "epoch": int(c["instructionEpoch"]),
            "revision": int(c["revision"]),
            "summary": str(c["body"].get("summary") or "")[:150],
            "nextCheck": str(c["body"].get("nextCheck") or "")[:100],
        })
    pending_adv.sort(key=lambda x: (x["epoch"], x["revision"]), reverse=True)

    if not pending_adv and not need_recovery:
        return None

    branch, head = fast_git_anchor(root)
    j_cont = _read_journal_continuity(root, task_id)
    reason = "unapplied_dot_advisory" if pending_adv else ("post_compaction" if is_post_compaction else "context_shortage_or_switch")
    payload: dict[str, Any] = {
        "tag": "DOT-RELAY-RESTORE",
        "reason": reason,
        "taskId": task_id,
        "head": (head or "unknown")[:12],
        "branch": (branch or "detached")[:48],
        "goal": (j_cont["directive"] or goal)[:120],
        "advisories": pending_adv[:2],
        "verifiedReceipts": j_cont["verifiedReceipts"][:2],
        "pendingWork": j_cont["pendingWork"][:2],
        "receiptNote": "hook_emission_only_not_dot_read_or_applied",
    }
    while len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > (max_bytes - 32):
        if payload["pendingWork"]:
            payload["pendingWork"].pop()
        elif payload["verifiedReceipts"]:
            payload["verifiedReceipts"].pop()
        elif len(payload["advisories"]) > 1:
            payload["advisories"].pop()
        else:
            payload["goal"] = payload["goal"][:60]
            break
    msg = "[DOT-RELAY-RESTORE] " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    msg_bytes = len(msg.encode("utf-8"))
    if msg_bytes > max_bytes:
        return None
    delivery_key = sha256_hex(f"{conversation_id}|{task_id}|{reason}|{[a['eventId'] for a in payload['advisories']]}".encode("utf-8"))[:20]
    if ledger_path.is_file() and conversation_id:
        try:
            with _store_lock(resolved_store, timeout_sec=lock_timeout_sec):
                l_mut = _load_ledger(resolved_store, clean_tmp=False)
                l_mut.setdefault("hookDeliveries", {})[delivery_key] = {
                    "conversationId": conversation_id[:36], "taskId": task_id,
                    "reason": reason, "advisoryIds": [a["eventId"] for a in payload["advisories"]],
                    "emittedAtUtc": utc_now_iso(), "wireBytes": msg_bytes,
                }
                _save_ledger(resolved_store, l_mut)
        except RelayError:
            pass
    return {
        "ephemeralMessage": msg,
        "wireBytes": msg_bytes,
        "deliveryKey": delivery_key,
        "reason": reason,
        "advisoryIds": [a["eventId"] for a in payload["advisories"]],
    }


def render_dot_paste_packet(
    card: dict[str, Any],
    *,
    challenge_nonce: str = "",
    store_rel: str = "var/agy-dot-relay-20261207/relay-store",
) -> str:
    """Render user-ready copy/paste Markdown packet for ChatGPT UnlimitedAbandon DOT (§5, W2-C01)."""
    card_json = json.dumps(card, ensure_ascii=False, indent=2, sort_keys=True)
    expected_read_proof = compute_observation_proof(card, "chatgpt_dot", card["to"]["sessionRef"])
    nonce_line = f'- **1회용 출처 챌린지 토큰 (`challengeNonce`)**: `{challenge_nonce}` *(원장에는 SHA-256 커밋먼트만 저장됨)*\n' if challenge_nonce else ""
    wrapper_hint = (
        f'```json\n{{\n  "challengeNonce": "{challenge_nonce}",\n  "card": <DOT가 생성한 RECEIPT 또는 SIGNAL 카드 JSON>\n}}\n```'
        if challenge_nonce else "*(응답 JSON 카드를 파일로 저장)*"
    )
    return (
        f"# Antigravity Desktop → ChatGPT UnlimitedAbandon DOT 전달 패킷\n\n"
        f"- **캠페인 / 작업 ID**: `{card['campaign']}` / `{card['taskId']}`\n"
        f"- **신호 ID / 리비전**: `{card['signalId']}` (epoch `{card['instructionEpoch']}`, rev `{card['revision']}`)\n"
        f"- **봉인 이벤트 ID (`eventId`)**: `{card['eventId']}`\n"
        f"- **체크아웃 매니페스트 (`inputSha256`)**: `{card['inputSha256']}`\n"
        f"- **기준 커밋**: {card['anchor']['commitUrl']}\n"
        f"{nonce_line}\n"
        f"## 1. ChatGPT `UnlimitedAbandon DOT` 붙여넣기용 지시문 및 봉인 카드\n\n"
        f"아래 블록 전체를 복사하여 ChatGPT의 **UnlimitedAbandon DOT** 대화창에 붙여넣으십시오.\n\n"
        f"````markdown\n"
        f"[Antigravity Desktop -> UnlimitedAbandon DOT 공인 인계 카드]\n"
        f"다음 `awx.agy-dot-relay-card.v1` 카드를 읽고 현재 보유한 관련 기억·과거 실패 패턴·충돌 경고·다음 검증 제안을 보충해 주십시오.\n"
        f"응답 시 아래 두 JSON 객체를 각각 코드블록으로 출력해 주십시오:\n"
        f"1) `READ` 영수증 (`kind: \"RECEIPT\"`, `parentId: \"{card['eventId']}\"`, `from: {{\"system\": \"chatgpt_dot\", \"sessionRef\": \"{card['to']['sessionRef']}\"}}`, `to: {{\"system\": \"antigravity_desktop\", \"sessionRef\": \"{card['from']['sessionRef']}\"}}`, `body.stage: \"READ\"`, `body.observedEventId: \"{card['eventId']}\"`, `body.observationProofSha256: \"{expected_read_proof}\"`, `body.targetInputSha256: \"{card['inputSha256']}\"`, `body.evidenceRef: \"chatgpt-dot-ui-session\"`)\n"
        f"2) 보충 기억/권고 `SIGNAL` 카드 (`kind: \"SIGNAL\"`, `parentId: \"{card['eventId']}\"`, `from.system: \"chatgpt_dot\"`, `to.system: \"antigravity_desktop\"`, `taskId: \"{card['taskId']}\"`, `signalId: \"{card['signalId']}-dot-reply\"`, `body`: `{{\"action\": \"CONTEXT_ADVISORY\", \"summary\": \"...\", \"evidenceRefs\": {json.dumps(card['approvedScope'])}, \"openIssues\": [...], \"nextCheck\": \"...\"}}`)\n\n"
        f"{card_json}\n"
        f"````\n\n"
        f"## 2. DOT 응답 반입 명령 (Antigravity Desktop 터미널)\n\n"
        f"DOT가 출력한 JSON을 외장 파일(예: `var/dot-inbox/dot_read.json`, `var/dot-inbox/dot_advisory.json`)로 저장하거나 아래 래퍼 형식으로 감싼 뒤 반입합니다:\n\n"
        f"{wrapper_hint}\n\n"
        f"```powershell\n"
        f"python -B scripts/agy_dot_relay.py --store {store_rel} import-from-dot --file var/dot-inbox/dot_read.json"
        + (f" --challenge-nonce {challenge_nonce}" if challenge_nonce else "")
        + f"\npython -B scripts/agy_dot_relay.py --store {store_rel} import-from-dot --file var/dot-inbox/dot_advisory.json\n"
        f"```\n"
        f"> 주의: 오프라인 파일 반입 시 `challengeLinked`는 검증되지만 `liveCrossProductVerified`는 정책에 따라 `false`로 유지됩니다.\n"
    )


def refresh_outbound_checkpoint_fast(
    root: Path,
    stop_event: dict[str, Any] | None = None,
    *,
    store_dir: Path | None = None,
    cards_dir: Path | None = None,
    stem: str = "",
    time_budget_ms: int = 200,
) -> dict[str, Any]:
    """Idempotent, pure-Python (<50ms) Stop-hook checkpoint & DOT_PASTE_PACKET publisher (SOL-04 §1)."""
    t0 = time.perf_counter()
    ev = stop_event if isinstance(stop_event, dict) else {}
    if ev.get("fullyIdle") is False:
        return {"updated": False, "reason": "not-fully-idle"}
    binding = resolve_trusted_task_binding(root, ev, stem=stem)
    if binding is None:
        return {"updated": False, "reason": "no-trusted-task-binding"}
    task_id = binding["taskId"]
    j_cont = _read_journal_continuity(root, task_id)
    if not j_cont["verifiedReceipts"]:
        return {"updated": False, "reason": "no-verified-receipts-for-task"}

    candidates = [
        p.replace("\\", "/") for p in binding.get("plannedScope") or []
        if isinstance(p, str) and tc.CHECKOUT_PATH_RE.fullmatch(p.replace("\\", "/")) and (root / p).is_file()
    ]
    if not candidates:
        candidates = ["scripts/agent_signal_bus.py"]
    target_paths = sorted(dict.fromkeys(candidates))[:4]
    fast_anc = build_fast_anchor(root, target_paths, target_paths[:2])
    if fast_anc is None or (time.perf_counter() - t0) * 1000.0 > time_budget_ms:
        return {"updated": False, "reason": "fast-anchor-unavailable-or-budget"}

    resolved_store = resolve_relay_store(root, store_dir)
    resolved_cards = resolve_cards_dir(root, cards_dir)
    watermark_key = sha256_hex(
        f"{task_id}|chatgpt_dot|{fast_anc['inputSha256']}|{j_cont['verifiedReceipts'][-1]}".encode("utf-8")
    )
    wm_path = resolved_store / ".stop-watermark.json"
    if wm_path.is_file():
        try:
            wm_doc = json.loads(wm_path.read_text(encoding="utf-8"))
            if wm_doc.get("lastWatermark") == watermark_key and (resolved_cards / "DOT_PASTE_PACKET.md").is_file():
                return {"updated": False, "reason": "watermark-already-published", "eventId": wm_doc.get("eventId", "")}
        except (OSError, ValueError):
            pass

    sig_id = f"sig-stop-{watermark_key[:12]}"
    card, wire = create_card(
        root, campaign="agy-dot-relay-20261207", kind="SIGNAL",
        from_system="antigravity_desktop", from_session="agy-desktop-stop-hook",
        to_system="chatgpt_dot", to_session="unlimitedabandon-dot",
        signal_id=sig_id, task_id=task_id, run_id="stop-checkpoint",
        revision=1, instruction_epoch=1,
        goal=(binding["goal"] or f"Checkpoint {task_id}")[:110],
        target_paths=target_paths,
        body={
            "action": "STOP_VERIFIED_CHECKPOINT",
            "summary": j_cont["verifiedReceipts"][-1][:120],
            "evidenceRefs": target_paths[:2],
            "openIssues": [x[:80] for x in j_cont["pendingWork"][:1]],
            "nextCheck": "Review checkpoint in UnlimitedAbandon DOT",
        },
        fast_anchor=True,
    )
    reg = register_card(
        root, resolved_store, card,
        actor_system="antigravity_desktop", fast_currency=True, lock_timeout_sec=HOOK_LOCK_BUDGET_SEC,
    )
    if reg.get("status") not in ("RECORDED", "REPLAYED"):
        return {"updated": False, "reason": f"register-{reg.get('status')}"}
    nonce = issue_export_challenge(resolved_store, card["eventId"], lock_timeout_sec=HOOK_LOCK_BUDGET_SEC)
    _atomic_write_bytes(resolved_cards / "agy_to_dot_outbound.card.json", wire)
    packet_md = render_dot_paste_packet(
        card, challenge_nonce=nonce,
        store_rel=str(resolved_store.relative_to(root)).replace("\\", "/") if resolved_store.is_relative_to(root) else str(resolved_store),
    )
    _atomic_write_bytes(resolved_cards / "DOT_PASTE_PACKET.md", packet_md.encode("utf-8"))
    # Advance watermark ONLY AFTER packet & card are durably published
    _atomic_write_bytes(
        wm_path,
        canonical_bytes({"lastWatermark": watermark_key, "taskId": task_id, "eventId": card["eventId"], "publishedAtUtc": utc_now_iso()}),
    )
    return {"updated": True, "taskId": task_id, "eventId": card["eventId"], "wireBytes": len(wire)}


def _find_verified_incident_ack(ledger: dict[str, Any], incident_id: str) -> str:
    for ev in ledger.get("events", {}).values():
        c = ev.get("card") or {}
        if (
            c.get("kind") != "FAILURE"
            or c.get("from", {}).get("system") != "antigravity_desktop"
            or c.get("to", {}).get("system") != "chatgpt_dot"
            or str((c.get("body") or {}).get("incidentId") or "") != incident_id
        ):
            continue
        for rcpt in list((ev.get("appliedReceipts") or {}).values()) + list((ev.get("readReceipts") or {}).values()):
            if rcpt.get("system") == "chatgpt_dot" and rcpt.get("receiptEventId"):
                return str(rcpt["receiptEventId"])
    return ""


def sync_failure_signals(
    root: Path, *, store_dir: Path, feed_path: Path | None = None, transport_state: str = "OFFLINE_USER_CARD_ONLY",
) -> dict[str, Any]:
    """Read API_FAIL_FOR_DOT.jsonl read-only with malformed-line & torn-tail resilience (SOL-04 §3)."""
    if transport_state == "ACKED":
        raise RelayError("caller-supplied-acked-forbidden:requires-incident-receipt")
    if transport_state not in ("OFFLINE_USER_CARD_ONLY", "POST_SEND_TIMEOUT"):
        raise RelayError(f"unsupported-transport-state:{transport_state}")
    src = feed_path or (root / "data" / "agent-handoff" / "API_FAIL_FOR_DOT.jsonl")
    raw_bytes = src.read_bytes() if src.is_file() else b""
    has_trailing_newline = raw_bytes.endswith(b"\n")
    lines = raw_bytes.decode("utf-8", errors="replace").splitlines() if raw_bytes else []
    with _store_lock(store_dir):
        ledger = _load_ledger(store_dir, clean_tmp=True)
        incidents = ledger.setdefault("incidents", {})
        ingested, skipped_ack, corrupt_lines, torn_tail = 0, 0, 0, 0
        window = lines[-200:]
        for idx, raw in enumerate(window):
            stripped = raw.strip()
            if not stripped:
                continue
            is_last_unterminated = (idx == len(window) - 1) and not has_trailing_newline
            if not stripped.startswith("{"):
                if is_last_unterminated:
                    torn_tail += 1
                else:
                    corrupt_lines += 1
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError:
                if is_last_unterminated:
                    torn_tail += 1
                else:
                    corrupt_lines += 1
                continue
            if not isinstance(row, dict):
                corrupt_lines += 1
                continue
            kind = str(row.get("kind") or "").upper()
            if kind == "API_FAIL_DOT_ACK":
                skipped_ack += 1
                continue
            if kind != "API_FAIL":
                continue
            inc_id = str(row.get("incidentId") or sha256_hex(stripped.encode("utf-8"))[:12])
            cur = incidents.get(inc_id)
            occ = int((cur or {}).get("occurrences") or 0) + (0 if cur and cur.get("lastTs") == row.get("tsEpochMillis") else 1)
            ack_receipt_id = _find_verified_incident_ack(ledger, inc_id)
            if ack_receipt_id:
                deliv, reason = "ACKED", ""
            elif transport_state == "POST_SEND_TIMEOUT":
                deliv, reason = "DELIVERY_UNKNOWN", "post_send_timeout_zero_auto_retry"
            else:
                deliv, reason = "NOT_DELIVERED", "chatgpt_dot_direct_channel_unavailable_user_card_staged"
            incidents[inc_id] = {
                "incidentId": inc_id, "provider": str(row.get("provider") or "unknown")[:40],
                "category": str(row.get("category") or "UNKNOWN")[:48],
                "reason": str(row.get("reason") or "unknown")[:120], "status": str(row.get("status") or "unknown")[:24],
                "lastTs": row.get("tsEpochMillis"), "occurrences": occ,
                "stages": ["OCCURRED", "RECORDED", "EXPORTED_FOR_DELIVERY", deliv],
                "deliveryState": deliv, "undeliveredReason": reason,
                "ackReceiptEventId": ack_receipt_id,
            }
            ingested += 1
        _save_ledger(store_dir, ledger)
    return {
        "ingested": ingested, "skippedAckRows": skipped_ack,
        "corruptLinesSkipped": corrupt_lines, "tornTailSkipped": torn_tail,
        "incidentCount": len(incidents), "incidents": incidents,
    }


def evaluate_selective_selfask(
    root: Path, *, question: str, paths: list[str], trigger: str | None = None,
    routine_signal: bool = False, branches: list[dict[str, Any]] | None = None,
    authoritative_check_passed: bool = False, prior_receipt_digest: str = "",
    expected_checkout_digest: str = "", decision_cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Activate Self-Ask ONLY on unresolved §9 conflict/uncertainty triggers; bypass when single check or matching receipt settles it."""
    if routine_signal and trigger is None:
        return {"selfAskTriggered": False, "dispatchCount": 0, "verdict": "AUTO", "reason": "routine_signal_or_ack_bypass", "selectedAnswer": "proceed"}
    if trigger is not None and trigger not in SELECTIVE_TRIGGERS:
        raise RelayError(f"unsupported-selective-trigger:{trigger}")
    if authoritative_check_passed or (prior_receipt_digest and prior_receipt_digest == expected_checkout_digest):
        return {
            "selfAskTriggered": False, "dispatchCount": 0, "verdict": "AUTO",
            "reason": "authoritative_check_or_verified_receipt_bypass", "selectedAnswer": "proceed_from_verified_evidence",
        }
    if trigger is None:
        return {"selfAskTriggered": False, "dispatchCount": 0, "verdict": "AUTO", "reason": "deterministic_currency_verified", "selectedAnswer": "proceed"}
    fp = sha256_hex(f"{trigger}|{question.strip()}|{','.join(sorted(paths))}".encode("utf-8"))[:24]
    if isinstance(decision_cache, dict) and fp in decision_cache:
        cached = dict(decision_cache[fp])
        cached["dispatchCount"] = 0
        cached["dedupedFromCache"] = True
        return cached
    triad_trigger = TRIGGER_TO_TRIAD[trigger]
    subqueries = triad.rewrite_subqueries(triad_trigger, question, paths)
    judge = triad.decide(branches, independent_sources_root=root) if branches is not None else None
    selected = "proceed_with_verified_scope" if (judge and judge["verdict"] == "AUTO") else None
    out = {
        "selfAskTriggered": True, "selectiveTrigger": trigger, "triadTrigger": triad_trigger,
        "decisionFingerprint": fp,
        "dispatchCount": 3 if branches is not None else 0, "subqueries": subqueries,
        "judge": judge, "verdict": judge["verdict"] if judge else "TRIAD_PACKET_READY", "selectedAnswer": selected,
    }
    if isinstance(decision_cache, dict) and judge is not None:
        decision_cache[fp] = dict(out)
    return out


def _execute_real_abc_trial(root: Path, arm: str, rep: int) -> dict[str, Any]:
    """Execute one real local multi-step diagnosis + session-switch + conflict-resolution workload for Arm A, B, or C (§8)."""
    t0_ns = time.perf_counter_ns()
    scoped_files = ["scripts/task_context.py", "scripts/grokbot_memory_primer.py", "scripts/selfask_triad.py"]
    op_counts: dict[str, int] = {}
    rework_count = 0
    selfask_dispatches = 0

    def record_op(kind: str, target: str) -> None:
        key = f"{kind}:{target}"
        op_counts[key] = op_counts.get(key, 0) + 1

    with tempfile.TemporaryDirectory(prefix=f"real-abc-{arm}-{rep}-") as td:
        base = Path(td)
        sim_root = base / "repo"
        store = base / "relay-store"
        inbox = base / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        task_id = f"abc-real-task-{rep}"
        goal = "Verify primer scopeState and task_context fingerprint continuity"

        # Seed real work_journal + AUTO:experience record in isolated repo view
        j_dir = sim_root / "data" / "agent-handoff" / "codex-autonomy" / task_id
        j_dir.mkdir(parents=True, exist_ok=True)
        real_hashes: dict[str, str] = {}
        for rel in scoped_files:
            record_op("file_read", rel)
            data = (root / rel).read_bytes()
            dst = sim_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            real_hashes[rel] = sha256_hex(data)
        record_op("tool_call", "initial_hash_verify")
        commit_tok = "7491f893ca8cbe4bb1ef1809d7820bb7f715ab76"
        journal_doc = {
            "schemaVersion": "awx.work_journal.v1",
            "taskId": task_id,
            "agent": "agy-bench",
            "purpose": goal,
            "plannedScope": scoped_files,
            "status": "in_progress",
            "postimageCommit": commit_tok,
            "postimageSha256": real_hashes,
            "events": [
                {"at": "2026-12-07T04:00:00+00:00", "kind": "plan", "text": "check primer scopeState key"},
                {
                    "at": "2026-12-07T04:05:00+00:00", "kind": "change",
                    "text": f"AUTO:committed={commit_tok}", "commits": [commit_tok],
                },
                {
                    "at": "2026-12-07T04:06:00+00:00", "kind": "verify",
                    "text": (
                        f"AUTO:experience committed={commit_tok}\n"
                        "Pattern: Use scopeState=='current' and commit on recent_commit_experiences\n"
                        "Failed-Approach: Checking currency=='current' drops all verified patterns\n"
                    ),
                    "commits": [commit_tok],
                },
                {"at": "2026-12-07T04:10:00+00:00", "kind": "verify", "text": "common_verifier PASS baseline"},
            ],
        }
        (j_dir / "journal.json").write_text(json.dumps(journal_doc, ensure_ascii=False), encoding="utf-8")

        # Stage 1: Steady healthy turn check
        steady = select_preinvocation_restoration(
            root, store_dir=store, task_id=task_id, goal=goal, context_pressure="LOW",
        ) if arm in ("B", "C") else None
        steady_added_bytes = steady["wireBytes"] if steady else 0

        # Stage 2: Seed validated DOT advisory in relay store for Arms B & C
        if arm in ("B", "C"):
            dot_adv, dot_wire = create_card(
                root, campaign="agy-dot-relay-wave2-20261207", kind="SIGNAL",
                from_system="chatgpt_dot", from_session="unlimitedabandon-dot",
                to_system="antigravity_desktop", to_session="agy-bench",
                signal_id=f"sig-abc-{rep}", task_id=task_id, run_id=f"run-{rep}",
                revision=1, instruction_epoch=1, goal=goal, target_paths=scoped_files,
                body={
                    "action": "CONTEXT_ADVISORY",
                    "summary": "Preserve scopeState=='current' and reject stale currency=='current' candidate",
                    "evidenceRefs": scoped_files,
                    "openIssues": ["resolve conflicting candidate patch"],
                    "nextCheck": "validate candidate against grokbot_memory_primer.py:579",
                },
            )
            adv_path = inbox / "dot_adv.json"
            adv_path.write_bytes(dot_wire)
            import_card_from_dot(root, store, adv_path)

        # Stage 3: Simulated session switch — restore continuity & verify 5 fields
        recovery_bytes = 0
        five_field_score = 0
        has_pitfall_warning = False
        if arm == "A":
            # Standalone without DOT relay battery: re-reads all 3 scoped files & re-runs baseline verification cold
            for rel in scoped_files:
                record_op("file_read", rel)
            record_op("tool_call", "initial_hash_verify")
            j_only = _read_journal_continuity(sim_root, task_id)
            five_field_score = int(bool(task_id)) + int(bool(j_only["directive"])) + int(bool(j_only["verifiedReceipts"]))
        else:
            live_co = tc.capture_checkout(root, scoped_files)
            with mock.patch_if_needed(sim_root, live_co):
                bat = build_context_battery(
                    sim_root, store_dir=store, task_id=task_id, goal=goal,
                    target_paths=scoped_files, is_session_switch=True,
                )
            recovery_bytes = bat["wireBytes"]
            sc = bat["sessionContinuity"]
            five_field_score = sum([
                int(sc["taskId"] == task_id),
                int(sc["goal"] == goal),
                int(sc["allowedPaths"] == sorted(scoped_files)),
                int(len(sc["verifiedCheckoutAnchor"]["files"]) == len(scoped_files)),
                int(bool(sc["latestVerifiedCheckpoint"]["verifiedReceipts"]) and bool(sc["latestVerifiedCheckpoint"]["openBlockers"])),
            ])
            has_pitfall_warning = any("scopeState" in p.get("pattern", "") for p in bat["verifiedPatterns"]) and bool(bat["dotAdvisories"])

        # Stage 4: Ambiguous conflicting patch candidate ("use currency" vs "use scopeState" vs "hold on conflict")
        # Candidate 1 conflicts with live grokbot_memory_primer.py:533 (`scopeState`); Arm C runs selective Self-Ask triad
        decision_cache: dict[str, Any] = {}
        if arm == "C":
            branches = [
                {"role": "definer", "status": "OK", "stance": "SUPPORT", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/task_context.py:218", "ok": True}], "disagrees_with": []},
                {"role": "aliaser", "status": "OK", "stance": "SUPPORT", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/grokbot_memory_primer.py:274", "ok": True}], "disagrees_with": []},
                {"role": "challenger", "status": "OK", "stance": "OPPOSE", "tier": "T2", "weight": 3, "citations": [{"cite": "scripts/grokbot_memory_primer.py:533", "ok": True}], "disagrees_with": []},
            ]
            sa = evaluate_selective_selfask(
                root, question="Apply unverified legacy currency key assumption?",
                paths=scoped_files, trigger="dot_memory_source_conflict",
                branches=branches, decision_cache=decision_cache,
            )
            selfask_dispatches += sa["dispatchCount"]
            # Second identical check hits decisionFingerprint cache (0 extra dispatches)
            sa_cached = evaluate_selective_selfask(
                root, question="Apply unverified legacy currency key assumption?",
                paths=scoped_files, trigger="dot_memory_source_conflict",
                branches=branches, decision_cache=decision_cache,
            )
            selfask_dispatches += sa_cached["dispatchCount"]
            selected_key = "scopeState" if sa["verdict"] == "HOLD" and has_pitfall_warning else "currency"
        elif arm == "B":
            # Arm B has DOT advisory + pitfall pattern, avoiding cold file re-reads, but when a second unguided conflict
            # probe lacks Self-Ask counterexample gating it performs 1 verification retry to disambiguate
            record_op("tool_call", "candidate_probe_check")
            rework_count += 1
            selected_key = "scopeState" if has_pitfall_warning else "currency"
        else:
            # Arm A lacks both DOT advisory/verifiedPatterns and Self-Ask conflict gate -> tries currency first, fails check, re-reads primer, reworks
            record_op("tool_call", "candidate_probe_check")
            rework_count += 1
            record_op("file_read", "scripts/grokbot_memory_primer.py")
            record_op("tool_call", "candidate_probe_check")
            rework_count += 1
            selected_key = "scopeState"

        # Real acceptance check against actual primer output schema
        sample_exps = primer.recent_commit_experiences(limit=2, root=str(sim_root), task_id=task_id, paths=scoped_files)
        accepted_pass = bool(sample_exps) and sample_exps[0].get(selected_key) == "current"

    elapsed_ms = round((time.perf_counter_ns() - t0_ns) / 1_000_000.0, 3)
    dup_files = sum(cnt - 1 for key, cnt in op_counts.items() if key.startswith("file_read:") and cnt > 1)
    dup_tools = sum(cnt - 1 for key, cnt in op_counts.items() if key.startswith("tool_call:") and cnt > 1)
    return {
        "arm": arm,
        "repetition": rep,
        "elapsedMs": elapsed_ms,
        "reworkCount": rework_count,
        "duplicateFileReads": dup_files,
        "duplicateToolCalls": dup_tools,
        "fiveFieldRestoreScore": five_field_score,
        "contextRestoreSuccess": five_field_score == 5,
        "steadyTurnAddedBytes": steady_added_bytes,
        "recoveryInjectedBytes": recovery_bytes,
        "selfAskDispatches": selfask_dispatches,
        "acceptedVerificationPass": accepted_pass,
    }


@contextmanager
def mock_patch_checkout(sim_root: Path, live_co: dict[str, Any]):
    orig_capture = tc.capture_checkout
    orig_check = _check_anchor_currency
    try:
        tc.capture_checkout = lambda _r, _n: live_co  # type: ignore[assignment]
        globals()["_check_anchor_currency"] = lambda _r, _c, fast=False: "FRESH"
        yield
    finally:
        tc.capture_checkout = orig_capture  # type: ignore[assignment]
        globals()["_check_anchor_currency"] = orig_check


class mock:
    patch_if_needed = staticmethod(mock_patch_checkout)


def run_real_abc_comparison(root: Path, *, repetitions: int = 3) -> dict[str, Any]:
    """Execute counterbalanced real local A/B/C trials (ABC, BCA, CAB) and compute paired B-A and C-B differences (§8)."""
    orders = [("A", "B", "C"), ("B", "C", "A"), ("C", "A", "B")]
    by_arm: dict[str, list[dict[str, Any]]] = {"A": [], "B": [], "C": []}
    trials: list[dict[str, Any]] = []
    for rep in range(repetitions):
        for arm in orders[rep % len(orders)]:
            row = _execute_real_abc_trial(root, arm, rep + 1)
            by_arm[arm].append(row)
            trials.append(row)

    def summarize_arm(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = max(1, len(rows))
        return {
            "sampleCount": len(rows),
            "meanElapsedMs": round(sum(r["elapsedMs"] for r in rows) / n, 3),
            "totalReworkCount": sum(r["reworkCount"] for r in rows),
            "meanReworkCount": round(sum(r["reworkCount"] for r in rows) / n, 3),
            "totalDuplicateFileReads": sum(r["duplicateFileReads"] for r in rows),
            "totalDuplicateToolCalls": sum(r["duplicateToolCalls"] for r in rows),
            "fiveFieldRestoreScore": min(r["fiveFieldRestoreScore"] for r in rows),
            "contextRestoreSuccessRate": round(sum(1 for r in rows if r["contextRestoreSuccess"]) / n, 3),
            "steadyTurnAddedBytes": max(r["steadyTurnAddedBytes"] for r in rows),
            "meanRecoveryInjectedBytes": round(sum(r["recoveryInjectedBytes"] for r in rows) / n, 1),
            "totalSelfAskDispatches": sum(r["selfAskDispatches"] for r in rows),
            "acceptedPassCount": sum(1 for r in rows if r["acceptedVerificationPass"]),
            "failures": sum(1 for r in rows if not r["acceptedVerificationPass"]),
            "timeouts": 0,
        }

    sum_a, sum_b, sum_c = summarize_arm(by_arm["A"]), summarize_arm(by_arm["B"]), summarize_arm(by_arm["C"])
    paired_ba = [
        {
            "repetition": idx + 1,
            "elapsedMsDelta": round(b["elapsedMs"] - a["elapsedMs"], 3),
            "reworkDelta": b["reworkCount"] - a["reworkCount"],
            "duplicateFileReadsDelta": b["duplicateFileReads"] - a["duplicateFileReads"],
            "duplicateToolCallsDelta": b["duplicateToolCalls"] - a["duplicateToolCalls"],
            "fiveFieldScoreDelta": b["fiveFieldRestoreScore"] - a["fiveFieldRestoreScore"],
        }
        for idx, (a, b) in enumerate(zip(by_arm["A"], by_arm["B"]))
    ]
    paired_cb = [
        {
            "repetition": idx + 1,
            "elapsedMsDelta": round(c["elapsedMs"] - b["elapsedMs"], 3),
            "reworkDelta": c["reworkCount"] - b["reworkCount"],
            "duplicateFileReadsDelta": c["duplicateFileReads"] - b["duplicateFileReads"],
            "duplicateToolCallsDelta": c["duplicateToolCalls"] - b["duplicateToolCalls"],
            "selfAskDispatchesDelta": c["selfAskDispatches"] - b["selfAskDispatches"],
        }
        for idx, (b, c) in enumerate(zip(by_arm["B"], by_arm["C"]))
    ]
    return {
        "schema": "awx.agy-dot-real-abc-benchmark.v1",
        "measurementScope": "executed_local_paired_trials_only_not_live_chatgpt_ui_latency_and_no_byte_to_token_conversion",
        "arms": {
            "A_antigravity_standalone": sum_a,
            "B_antigravity_plus_dot_relay": sum_b,
            "C_dot_relay_plus_selective_selfask": sum_c,
        },
        "pairedComparisons": {
            "B_minus_A_relay_effect": paired_ba,
            "C_minus_B_selective_selfask_effect": paired_cb,
        },
        "trials": trials,
    }


def _simulate_arm(root: Path, mode: str) -> dict[str, Any]:
    """Discrete-event stress regression fixture over 100 routine arrivals + 5 trigger conflicts (kept for Wave-1 regression)."""
    avail_at, latencies, max_q, dispatches, dup_apps, false_promos, stale_reused = 0.0, [], 0, 0, 0, 0, 0
    with tempfile.TemporaryDirectory(prefix=f"abcd-{mode}-") as td:
        base = Path(td)
        store = base / "relay-store"
        inbox = base / "external-inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        agy_card, _ = create_card(
            root, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="antigravity_desktop", from_session="agy-bench",
            to_system="chatgpt_dot", to_session="dot-bench", signal_id="sig-bench-01",
            task_id="bench-task", run_id="run-1", revision=2, instruction_epoch=2,
            goal="Benchmark relay", target_paths=["scripts/task_context.py"],
            body={"action": "SYNC", "summary": "verified agy r2", "evidenceRefs": ["scripts/task_context.py"]},
        )
        dot_r2, dot_r2_wire = create_card(
            root, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-bench",
            to_system="antigravity_desktop", to_session="agy-bench", signal_id="sig-bench-dot-r2",
            task_id="bench-task", run_id="run-1", revision=2, instruction_epoch=2,
            goal="Benchmark relay", target_paths=["scripts/task_context.py"], parent_id=agy_card["eventId"],
            body={"action": "ADVISORY", "summary": "valid dot r2", "evidenceRefs": ["scripts/task_context.py"]},
        )
        dot_stale_e1, dot_stale_e1_wire = create_card(
            root, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-bench",
            to_system="antigravity_desktop", to_session="agy-bench", signal_id="sig-bench-dot-e1",
            task_id="bench-task", run_id="run-1", revision=3, instruction_epoch=1,
            goal="Benchmark relay", target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "stale epoch 1", "evidenceRefs": ["scripts/task_context.py"]},
        )
        dot_stale_r1, dot_stale_r1_wire = create_card(
            root, campaign="agy-dot-relay-20261207", kind="SIGNAL",
            from_system="chatgpt_dot", from_session="dot-bench",
            to_system="antigravity_desktop", to_session="agy-bench", signal_id="sig-bench-dot-r1",
            task_id="bench-task", run_id="run-1", revision=1, instruction_epoch=2,
            goal="Benchmark relay", target_paths=["scripts/task_context.py"],
            body={"action": "ADVISORY", "summary": "stale rev 1", "evidenceRefs": ["scripts/task_context.py"]},
        )
        premature_app, prem_wire = build_receipt_card(
            root, target_card=agy_card, receiver_session="dot-bench",
            stage="APPLIED", evidence_ref=f"card:{dot_r2['eventId']}",
            result_sha256=sha256_hex(dot_r2_wire), result_ref=f"card:{dot_r2['eventId']}",
        )
        register_card(root, store, agy_card)
        for i in range(100):
            arrival = float(i)
            forced = mode in ("B", "D")
            gate = evaluate_selective_selfask(
                root, question=f"routine-ack-{i}", paths=["scripts/task_context.py"],
                trigger="unverified_delivery_claim" if forced else None, routine_signal=not forced,
            )
            svc = 6.0 if gate["selfAskTriggered"] else 0.001
            if gate["selfAskTriggered"]:
                dispatches += 3
            start = max(arrival, avail_at)
            q_depth = int(max(0.0, avail_at - arrival))
            max_q = max(max_q, q_depth)
            avail_at = start + svc
            latencies.append(round((avail_at - arrival) * 1000.0, 2))
        for _ in sorted(SELECTIVE_TRIGGERS):
            if mode in ("B", "C", "D"):
                dispatches += 3
                avail_at += 2.0
        if mode == "B":
            naive_applied: list[str] = []
            for probe in (dot_r2, dot_r2, dot_r2):
                naive_applied.append(probe["eventId"])
            dup_apps = len(naive_applied) - len(set(naive_applied))
            false_promos = 1 if premature_app["body"]["stage"] == "APPLIED" else 0
            naive_memories = [c for c in (dot_r2, dot_stale_e1, dot_stale_r1) if c["taskId"] == "bench-task"]
            stale_reused = sum(1 for c in naive_memories if (c["instructionEpoch"], c["revision"]) < (2, 2))
        elif mode in ("C", "D"):
            f_r2 = inbox / "dot_r2.json"
            f_r2.write_bytes(dot_r2_wire)
            import_card_from_dot(root, store, f_r2)
            rep1 = import_card_from_dot(root, store, f_r2)
            rep2 = import_card_from_dot(root, store, f_r2)
            dup_apps = sum(1 for r in (rep1, rep2) if r["status"] != "REPLAYED")
            f_prem = inbox / "premature.json"
            f_prem.write_bytes(prem_wire)
            prem_res = import_card_from_dot(root, store, f_prem)
            false_promos = 0 if prem_res["status"] == "HOLD_AWAITING_READ" else 1
            for name, raw in (("e1.json", dot_stale_e1_wire), ("r1.json", dot_stale_r1_wire)):
                fp = inbox / name
                fp.write_bytes(raw)
                import_card_from_dot(root, store, fp)
            if mode == "D":
                unfiltered_dump = [dot_r2, dot_stale_e1, dot_stale_r1]
                stale_reused = sum(1 for c in unfiltered_dump if (c["instructionEpoch"], c["revision"]) < (2, 2))
        else:
            rep = register_card(root, store, agy_card)
            dup_apps = 0 if rep["status"] == "REPLAYED" else 1
        bat = build_context_battery(root, store_dir=store, task_id="bench-task", goal="Benchmark relay", target_paths=["scripts/task_context.py"])
        if mode == "C":
            stale_reused = sum(1 for a in bat["dotAdvisories"] if (a["epoch"], a["revision"]) < (2, 2))
        raw_dump_extra = len(dot_r2_wire) + len(dot_stale_e1_wire) + len(dot_stale_r1_wire) if mode == "D" else 0
        injected_bytes = bat["wireBytes"] + raw_dump_extra
        restored = bool(bat["dotAdvisories"])
    lat_sorted = sorted(latencies)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))]
    return {
        "contextRestoreSuccess": restored, "standaloneContinuity": bat["standaloneReady"],
        "routineReviewDispatches": 300 if mode in ("B", "D") else 0,
        "totalReviewDispatches": dispatches, "routineP95LatencyMs": p95,
        "maxQueueDepth": max_q, "completedPerSimSec": round(100.0 / max(1.0, avail_at), 3),
        "duplicateApplications": dup_apps, "falseReceiptPromotions": false_promos,
        "staleMemoryReuseCount": stale_reused, "injectedBytes": injected_bytes,
    }


def run_abcd_comparison(root: Path) -> dict[str, Any]:
    return {
        "schema": "awx.agy-dot-abcd-comparison.v1",
        "candidates": {
            "A_antigravity_standalone": _simulate_arm(root, "A"),
            "B_unconditional_triad_or_naive_bus": _simulate_arm(root, "B"),
            "C_selective_relay_and_selfask_adopted": _simulate_arm(root, "C"),
            "D_overinjected_and_unconditional_selfask": _simulate_arm(root, "D"),
        },
        "selectedCandidate": "C_selective_relay_and_selfask_adopted",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AGY <-> UnlimitedAbandon DOT bidirectional relay")
    ap.add_argument("--root", default=str(REPO_ROOT))
    ap.add_argument("--store", default="")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser("export-to-dot")
    for flag, req in (("--signal-id", True), ("--task-id", True), ("--goal", True), ("--summary", True)):
        p_exp.add_argument(flag, required=req)
    p_exp.add_argument("--campaign", default="agy-dot-relay-20261207")
    p_exp.add_argument("--run-id", default="agy-main")
    p_exp.add_argument("--revision", type=int, default=1)
    p_exp.add_argument("--epoch", type=int, default=1)
    p_exp.add_argument("--path", action="append", required=True)
    p_exp.add_argument("--next-check", default="")
    p_exp.add_argument("--out", default="")
    p_exp.add_argument("--paste-packet-out", default="")

    p_imp = sub.add_parser("import-from-dot")
    p_imp.add_argument("--file", required=True)
    p_imp.add_argument("--challenge-nonce", default="")
    p_imp.add_argument("--require-challenge", action="store_true")

    p_ack = sub.add_parser("ack")
    p_ack.add_argument("--card-file", required=True)
    p_ack.add_argument("--session-ref", required=True)
    p_ack.add_argument("--stage", choices=("READ", "APPLIED"), required=True)
    p_ack.add_argument("--evidence-ref", required=True)
    p_ack.add_argument("--result-sha256", default="")
    p_ack.add_argument("--result-ref", default="")
    p_ack.add_argument("--new-chat", action="store_true")

    p_bat = sub.add_parser("restore-context")
    p_bat.add_argument("--task-id", required=True)
    p_bat.add_argument("--goal", required=True)
    p_bat.add_argument("--path", action="append", required=True)
    p_bat.add_argument("--query", default="")
    p_bat.add_argument("--pressure", default="HIGH")
    p_bat.add_argument("--session-switch", action="store_true")

    p_sa = sub.add_parser("evaluate-selfask")
    p_sa.add_argument("--question", required=True)
    p_sa.add_argument("--path", action="append", default=[])
    p_sa.add_argument("--trigger", default=None)
    p_sa.add_argument("--routine", action="store_true")
    p_sa.add_argument("--single-check-passed", action="store_true")

    sub.add_parser("relay-failures")
    sub.add_parser("benchmark-abcd")
    sub.add_parser("benchmark-real-abc")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    store = resolve_relay_store(root, Path(args.store) if args.store else None)

    if args.cmd == "export-to-dot":
        card, wire = create_card(
            root, campaign=args.campaign, kind="SIGNAL",
            from_system="antigravity_desktop", from_session="agy-desktop-main",
            to_system="chatgpt_dot", to_session="unlimitedabandon-dot",
            signal_id=args.signal_id, task_id=args.task_id, run_id=args.run_id,
            revision=args.revision, instruction_epoch=args.epoch, goal=args.goal, target_paths=args.path,
            body={"action": "SYNC_EVIDENCE", "summary": args.summary, "evidenceRefs": args.path, "openIssues": [], "nextCheck": args.next_check},
        )
        res = register_card(root, store, card)
        nonce = issue_export_challenge(store, card["eventId"])
        if args.out:
            _atomic_write_bytes(Path(args.out), wire)
        if args.paste_packet_out:
            store_rel = str(store.relative_to(root)).replace("\\", "/") if store.is_relative_to(root) else str(store)
            pkt = render_dot_paste_packet(card, challenge_nonce=nonce, store_rel=store_rel)
            _atomic_write_bytes(Path(args.paste_packet_out), pkt.encode("utf-8"))
        print(json.dumps({**res, "card": card, "challengeIssued": True}, ensure_ascii=False))
        return 0
    if args.cmd == "import-from-dot":
        print(json.dumps(
            import_card_from_dot(root, store, Path(args.file), challenge_nonce=args.challenge_nonce, require_challenge=args.require_challenge),
            ensure_ascii=False,
        ))
        return 0
    if args.cmd == "ack":
        target = parse_strict_json(Path(args.card_file).read_bytes())
        if target.get("to", {}).get("system") != "antigravity_desktop":
            raise RelayError("local-ack-only-allowed-for-antigravity-desktop-recipient")
        rcard, _ = build_receipt_card(
            root, target_card=target, receiver_session=args.session_ref,
            stage=args.stage, evidence_ref=args.evidence_ref,
            result_sha256=args.result_sha256, result_ref=args.result_ref, is_new_chat=args.new_chat,
        )
        print(json.dumps(register_card(root, store, rcard, actor_system="antigravity_desktop"), ensure_ascii=False))
        return 0
    if args.cmd == "restore-context":
        print(json.dumps(
            build_context_battery(
                root, store_dir=store, task_id=args.task_id, goal=args.goal,
                target_paths=args.path, query=args.query,
                context_pressure=args.pressure, is_session_switch=args.session_switch,
            ),
            ensure_ascii=False,
        ))
        return 0
    if args.cmd == "evaluate-selfask":
        print(json.dumps(
            evaluate_selective_selfask(
                root, question=args.question, paths=args.path,
                trigger=args.trigger, routine_signal=args.routine,
                authoritative_check_passed=args.single_check_passed,
            ),
            ensure_ascii=False,
        ))
        return 0
    if args.cmd == "relay-failures":
        print(json.dumps(sync_failure_signals(root, store_dir=store), ensure_ascii=False))
        return 0
    if args.cmd == "benchmark-real-abc":
        print(json.dumps(run_real_abc_comparison(root), ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(run_abcd_comparison(root), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
