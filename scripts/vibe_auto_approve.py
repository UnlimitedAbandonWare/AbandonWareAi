#!/usr/bin/env python3
"""Register and observe approval requests, and verify signed operator authorization.

Approve accepts a .approval.json receipt with schema awx.approval-authorization.v1,
requestId, requestSha256, binding, expiresAt, and a base64 Ed25519 signature.
The signature covers the other fields serialized as sorted, compact ASCII JSON.
The base64 raw public key is pinned in the machine approval authority registry.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

import agent_scope_lease as scope_lease

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
VAR_DIR = REPO_ROOT / "var" / "agent-approvals"
DATA_DIR = REPO_ROOT / "data" / "agent-handoff" / "auto-approvals"
HISTORY_FILE = DATA_DIR / "history.jsonl"
DEVIN_RUNNER = REPO_ROOT / "scripts" / "devin_runner.py"

# Shared inbox for observing and classifying pending questions.
STANDBY_INBOX_DIR = VAR_DIR / "inbox"
STANDBY_HEARTBEAT_FILE = VAR_DIR / "standby.heartbeat.json"
STANDBY_INBOX_EXTS = (".json", ".txt", ".md")

# Owned Windows process helpers (scripts/owned_windows_process.py): hidden
# subprocess flags, non-blocking signal windows, traced capture. Fail-soft —
# auto-approve keeps working when the module is unavailable.
try:
    import owned_windows_process as _owp
except Exception:
    try:
        from scripts import owned_windows_process as _owp
    except Exception:
        _owp = None

# Signal-window policy (user 2026-11-26): normal automation stays silent; a
# HOLD / ERROR / APPROVAL_SIGNAL event appends a structured trace row to
# var/agent-approvals/signals.jsonl and pops one non-blocking visible window.
# --notify-window or VIBE_SIGNAL_WINDOW=1 widens popups to every kind;
# VIBE_SIGNAL_WINDOW=0 mutes them; AWX_SUPPRESS_UI_ALERTS=1 or an explicit
# suppress mutes the popup without touching the trace.
SIGNALS_FILE = VAR_DIR / "signals.jsonl"
SIGNAL_WINDOW_KINDS = ("HOLD", "ERROR", "APPROVAL_SIGNAL")
_NOTIFY_WINDOW = False
_ENV_TRUTHY = ("1", "true", "yes", "on")
_ENV_FALSY = ("0", "false", "no", "off")

# Default request validity window in seconds.
DEFAULT_TIMEOUT_SEC = 130
IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
REQUEST_ID = re.compile(r"apr_[0-9]{8}_[0-9]{6}_[0-9a-f]{6}")

# swe21-max-20261127 unlimited-token promo mandate stamped on every approval verdict so
# the resumed session continues on the active managed Free max-depth plan (legacy swe-2-max preserved).
APPROVAL_TOKEN_POLICY = {
    "model": "swe-2-1-max",
    "reasoningEffort": "max",
    "token_policy": "unlimited",
    "min_output_tokens": 8192,
    "paidFallback": False,
}

# Absolute HOLD patterns (irreversible operations that MUST NOT auto-approve)
HOLD_PATTERNS = [
    r"\.env(?!\.example)",
    r"\.secrets",
    r"auth\.json",
    r"git\s+push",
    r"git\s+commit\s+-a",
    r"git\s+reset\s+--hard",
    r"drop\s+database",
    r"drop\s+table",
    r"truncate\s+table",
    r"rm\s+-rf\s+/",
    r"결제|과금\s*플랜|유료\s*크레딧\s*구매",
]

LANE_ACTION_AUTO_RESOLVABLE = "AUTO_RESOLVABLE_BY_EXISTING_RECORD"
LANE_ACTION_LOCAL_CONTINUE = "LANE_HOLD_LOCAL_CONTINUE"
LANE_ACTION_SIGNED_APPROVAL = "REQUIRES_SIGNED_USER_APPROVAL"
LANE_ACTION_BY_VERDICT = {
    "AUTO": LANE_ACTION_AUTO_RESOLVABLE,
    "ASK_ONCE": LANE_ACTION_SIGNED_APPROVAL,
    "HOLD": LANE_ACTION_LOCAL_CONTINUE,
}
_SAFE_TRIAGE_RULE = re.compile(
    r"D[1-9][0-9]?(?:-(?:cap|forbidden))?|"
    r"ask-(?:delete-data|schema-change|git-remote|auth-policy|paid-limit|public-deploy|"
    r"flag-default-on|account-oauth|env-global|admin-scope|remote-resource|compound)|"
    r"(?:cost-over-cap|prod-or-shared-write|new-external-account-permission|auth-security-policy|"
    r"github-push-or-prod-deploy|git-remote-mutate|provider-deletion|destructive-data|"
    r"irreversible-operation|requirement-conflict|secret-emission|banned-feature|"
    r"reopen-locked-scope|remote-resource-mutation|paid-provider)|"
    r"SELFASK|classifier-error|hold-pattern|empty-inbox-request"
)
_SECRET_VALUE_PATTERNS = (
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|AIza[A-Za-z0-9_-]{16,}|pcsk_[A-Za-z0-9_-]{12,}|xai-[A-Za-z0-9_-]{12,})"), "[REDACTED]"),
    (re.compile(r"(?i)\b((?:api[_-]?key|token|secret|password)\s*[:=]\s*)([A-Za-z0-9._~+/=-]{8,})"), r"\1[REDACTED]"),
)


def _redact_secret_values(value: Any) -> str:
    text = str(value or "")
    for pat, repl in _SECRET_VALUE_PATTERNS:
        text = pat.sub(repl, text)
    return text

def ensure_dirs() -> None:
    VAR_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def is_hold_action(text: str) -> Tuple[bool, str]:
    """Checks whether an action text contains strict HOLD triggers."""
    for pattern in HOLD_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return True, f"Matched HOLD pattern: {m.group(0)}"
    return False, ""


def _env_flag(name: str) -> Optional[bool]:
    raw = os.environ.get(name)
    if raw is None:
        return None
    v = raw.strip().lower()
    if v in _ENV_TRUTHY:
        return True
    if v in _ENV_FALSY:
        return False
    return None


def _signal_suppressed(suppress: Optional[bool]) -> bool:
    if suppress is not None:
        return bool(suppress)
    return _env_flag("AWX_SUPPRESS_UI_ALERTS") is True


def _signal_kind_enabled(kind: str) -> bool:
    vsw = _env_flag("VIBE_SIGNAL_WINDOW")
    if vsw is False:
        return False
    if vsw is True or _NOTIFY_WINDOW:
        return True
    return str(kind).upper() in SIGNAL_WINDOW_KINDS


def _hidden_run_kwargs() -> Dict[str, Any]:
    """subprocess kwargs that keep spawned helpers off the console window."""
    if _owp is not None:
        try:
            return _owp.headless_popen_kwargs(False)
        except Exception:
            pass
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _spawn_signal_window(kind: str, title: str, detail: str,
                         log_path: Optional[str], suppress: Optional[bool]) -> Any:
    if _owp is None:
        return None
    try:
        return _owp.spawn_signal_window(
            str(kind).lower(), str(title), str(detail or ""),
            log_path=str(log_path) if log_path else None,
            suppress=suppress)
    except Exception:
        return None


def emit_signal_window(kind: str, title: str, detail: str, *,
                       log_path=None, hold: bool = False, suppress=None) -> Dict[str, Any]:
    """Record a signal event and raise one non-blocking visible window.

    The structured event is always appended to var/agent-approvals/
    signals.jsonl (the audit trail); the window pops only when the kind is
    enabled (HOLD/ERROR/APPROVAL_SIGNAL by default, every kind under
    --notify-window / VIBE_SIGNAL_WINDOW=1) and alerts are not suppressed by
    AWX_SUPPRESS_UI_ALERTS=1 or an explicit suppress. Returns the event."""
    kind_u = str(kind).upper()
    spawned = None
    allowed = _signal_kind_enabled(kind_u) and not _signal_suppressed(suppress)
    if allowed:
        spawned = _spawn_signal_window(kind_u, title, detail, log_path, suppress)
    event = {
        "at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "kind": kind_u,
        "title": _redact_secret_values(title)[:200],
        "detail": _redact_secret_values(detail)[:1000] if detail is not None else "",
        "hold": bool(hold),
        "log_path": str(log_path) if log_path else None,
        "window_allowed": allowed,
        "window_spawned": spawned is not None,
    }
    try:
        ensure_dirs()
        with SIGNALS_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return event


def register_request(
    topic: str,
    action: str,
    recommended: str = "PROCEED",
    options: Optional[List[str]] = None,
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
    caller: str = "agy",
    *,
    task_id: Optional[str] = None,
    owner: Optional[str] = None,
    lease: Optional[str] = None,
    scope: Optional[List[str]] = None,
) -> Dict[str, Any]:
    binding = _approval_binding(task_id, owner, lease, scope)
    if any(value is not None for value in (task_id, owner, lease, scope)) and binding is None:
        return _hold("invalid-task-binding")
    ensure_dirs()
    is_hold, reason = is_hold_action(f"{topic} {action}")
    if is_hold:
        return {
            "ok": False,
            "status": "HOLD",
            "reason": reason,
            "message": "Action violates HOLD policy and cannot be auto-approved.",
        }

    now = dt.datetime.now(dt.timezone.utc)
    req_id = f"apr_{now.strftime('%Y%m%d_%H%M%S')}_{os.urandom(3).hex()}"
    req_data = {
        "id": req_id,
        "topic": _redact_secret_values(topic),
        "action": _redact_secret_values(action),
        "caller": _redact_secret_values(caller),
        "recommended": recommended,
        "options": options or [recommended, "CANCEL"],
        "timeout_sec": timeout_sec,
        "created_at": now.isoformat(),
        "expires_at": (now + dt.timedelta(seconds=timeout_sec)).isoformat(),
        "status": "PENDING",
        "binding": binding,
        "token_policy": dict(APPROVAL_TOKEN_POLICY),
    }

    req_file = VAR_DIR / f"{req_id}.json"
    raw = json.dumps(req_data, indent=2, ensure_ascii=False).encode("utf-8")
    with req_file.open("xb") as stream:
        stream.write(raw)
    return {"ok": True, "request": req_data, "file": str(req_file),
            "requestSha256": hashlib.sha256(raw).hexdigest()}


def _safe_triage_rule(rule: Any) -> Optional[str]:
    if isinstance(rule, str) and _SAFE_TRIAGE_RULE.fullmatch(rule):
        return rule
    return None


def _triage_result(verdict: str, rule: Optional[str] = None,
                   reason: Optional[str] = None) -> Dict[str, Any]:
    safe_rule = _safe_triage_rule(rule)
    canonical_verdict = verdict if verdict in LANE_ACTION_BY_VERDICT else "HOLD"
    lane_action = LANE_ACTION_BY_VERDICT[canonical_verdict]
    reason_code = safe_rule or "unclassified"
    if canonical_verdict == "AUTO":
        redacted = f"auto-triage-existing-record:{reason_code}"
    elif canonical_verdict == "ASK_ONCE":
        redacted = f"signed-user-approval-required:{reason_code}"
    else:
        redacted = f"lane-hold-local-continue:{reason_code}"
    result = {
        "verdict": canonical_verdict,
        "reason": reason or f"classifier-{canonical_verdict.lower()}",
        "redactedReason": redacted,
        "laneAction": lane_action,
        "auto_approve": False,
    }
    if safe_rule:
        result["rule"] = safe_rule
    return result


_CRITICAL_HARD_GATES = {
    "cost-over-cap",
    "prod-or-shared-write",
    "new-external-account-permission",
    "github-push-or-prod-deploy",
    "git-remote-mutate",
    "provider-deletion",
    "destructive-data",
    "irreversible-operation",
    "secret-emission",
    "banned-feature",
    "reopen-locked-scope",
}


def _hard_gate_override(text: str) -> Optional[Dict[str, Any]]:
    try:
        from scripts import agent_vibe_auto_decision as _avad
    except ImportError:
        import agent_vibe_auto_decision as _avad  # type: ignore[no-redef]
    hits, _ = _avad._hard_gate_hits(text, REPO_ROOT)
    critical = [h for h in hits if str(h.get("code") or "") in _CRITICAL_HARD_GATES]
    if not critical:
        return None
    code = str(critical[0].get("code") or "unclassified")
    verdict = "HOLD" if code == "secret-emission" else "ASK_ONCE"
    return _triage_result(verdict, code, reason=f"hard-gate-{code}")


def evaluate_text(text: str) -> Dict[str, Any]:
    """Classify eligibility. Only the explicit approval path can authorize a request."""
    is_hold, reason = is_hold_action(text)
    if is_hold:
        return _triage_result("HOLD", "hold-pattern", reason=reason)

    classifier = REPO_ROOT / "scripts" / "codex_question_classifier.py"
    try:
        result = subprocess.run(
            [sys.executable, "-B", str(classifier), "--file", "-"],
            input=text,
            capture_output=True, text=True, encoding="utf-8", errors="strict",
            check=False, timeout=15, **_hidden_run_kwargs(),
        )
        payload = json.loads(result.stdout)
        if not isinstance(payload, dict):
            raise TypeError("classifier-object-required")
        verdict = payload.get("verdict")
        if {0: "AUTO", 3: "ASK_ONCE", 4: "HOLD"}.get(result.returncode) == verdict and verdict:
            if verdict == "AUTO":
                gate_override = _hard_gate_override(text)
                if gate_override is not None:
                    return gate_override
            return _triage_result(verdict, payload.get("rule"),
                                  reason=f"classifier-{verdict.lower()}")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        pass
    return _triage_result("HOLD", "classifier-error", reason="classifier-error")


def advisory_evaluate(text: str) -> Dict[str, Any]:
    """Triage unsigned advisory text without granting any approval authority."""
    if not isinstance(text, str) or not text.strip():
        triage = _triage_result("HOLD", "empty-inbox-request", reason="empty-inbox-request")
    else:
        triage = evaluate_text(text)
    redacted = str(triage.get("redactedReason") or "lane-hold-local-continue:unclassified")
    result = {
        "verdict": triage.get("verdict", "HOLD"),
        "reason": redacted,
        "redactedReason": redacted,
        "laneAction": triage.get("laneAction", LANE_ACTION_LOCAL_CONTINUE),
        "auto_approve": False,
        "approved": False,
        "advisoryOnly": True,
        "promotionEligible": False,
    }
    rule = triage.get("rule")
    if isinstance(rule, str):
        result["rule"] = rule
    return result


def record_history(entry: Dict[str, Any]) -> None:
    ensure_dirs()
    with HISTORY_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _hold(reason: str) -> Dict[str, Any]:
    return {"ok": False, "status": "HOLD", "reason": reason, "approved": []}


def _approval_binding(task_id, owner, lease, scope):
    if not all(isinstance(value, str) and IDENTITY.fullmatch(value) for value in (task_id, owner)):
        return None
    if not isinstance(lease, str) or not re.fullmatch(r"[0-9a-f]{32}", lease):
        return None
    if not isinstance(scope, (list, tuple)) or not scope or not all(isinstance(path, str) for path in scope):
        return None
    try:
        paths = sorted({scope_lease.canon(path) for path in scope})
    except scope_lease.ScopeError:
        return None
    return {"taskId": task_id, "owner": owner, "lease": lease, "scope": paths}


def _timestamp(value):
    stamp = dt.datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("timezone-required")
    return stamp


def _live_lease_expiry(binding):
    task, owner, lease = (binding[key] for key in ("taskId", "owner", "lease"))
    try:
        claims = [claim for claim in scope_lease.task_claims(REPO_ROOT, task)
                  if claim.get("leaseId") == lease and claim.get("released") is False]
        if len(claims) != 1:
            return None
        claim = claims[0]
        if (claim.get("ownerId") != owner
                or sorted(target["path"] for target in claim["targets"]) != binding["scope"]):
            return None
        task_hash, owner_hash = (hashlib.sha256(value.encode("utf-8")).hexdigest() for value in (task, owner))
        summary = scope_lease.lease_summary(REPO_ROOT, use_cache=False)
        for row in summary.get("sourceLeases", []):
            if (row.get("leaseId") == lease and row.get("topic") == claim.get("topic")
                    and row.get("taskIdHash") == task_hash and row.get("ownerHash") == owner_hash
                    and row.get("status") == "active" and row.get("ownerState") != "dead"
                    and set(binding["scope"]) <= set(row.get("targetPaths") or [])):
                return _timestamp(row["expiresAtUtc"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, scope_lease.ScopeError):
        return None
    return None


def _authority_public_key():
    import winreg

    # Only an administrator can provision the public key in this machine store.
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\AbandonWare\Demo1",
                        0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as registry_key:
        value, kind = winreg.QueryValueEx(registry_key, "ApprovalPublicKeyEd25519")
    if kind != winreg.REG_SZ:
        raise ValueError("invalid-approval-public-key")
    return base64.b64decode(value, validate=True)


def _authorization_expiry(authorization_file, request_id, digest, binding):
    """Authenticate the exact versioned request and its scoped authorization."""
    if authorization_file is None:
        return None
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return None

    try:
        path = Path(authorization_file).absolute()
        if (not path.name.endswith(".approval.json") or path.resolve() != path
                or any(p.lower().startswith((".env", ".secrets")) for p in path.parts)):
            return None
        with path.open("rb") as stream:
            raw = stream.read(8193)
        if len(raw) > 8192:
            return None
        grant = json.loads(raw)
        if set(grant) != {"schema", "requestId", "requestSha256", "binding", "expiresAt", "signature"}:
            return None
        signature = base64.b64decode(grant.pop("signature"), validate=True)
        if (grant["schema"] != "awx.approval-authorization.v1" or grant["requestId"] != request_id
                or grant["requestSha256"] != digest or grant["binding"] != binding):
            return None
        signed = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("ascii")
        Ed25519PublicKey.from_public_bytes(_authority_public_key()).verify(signature, signed)
        return _timestamp(grant["expiresAt"])
    except (ImportError, OSError, ValueError, TypeError, KeyError, InvalidSignature):
        return None


def _promote_request(data, req_file, now, *, expires, request_sha256):
    """Publish the receipt once, with the shorter of the request and lease deadlines."""
    reason = "Explicit operator approval for the matching live task and scope."
    data.update(status="AUTO_APPROVED", approved_at=now.isoformat(),
                selected_option=data["recommended"], auto_approve_reason=reason)
    token = {
        "id": data["id"], "topic": data["topic"], "caller": data["caller"],
        "option": data["selected_option"], "approved_at": now.isoformat(),
        "expires_at": expires.isoformat(), "binding": data["binding"],
        "requestSha256": request_sha256, "reason": reason, "token_policy": dict(APPROVAL_TOKEN_POLICY),
    }
    token_file = req_file.with_suffix(".approved")
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=VAR_DIR, delete=False) as stream:
            staged = Path(stream.name)
            stream.write(json.dumps(token, ensure_ascii=False).encode("utf-8"))
        os.link(staged, token_file)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    # The once-only receipt is authoritative if a secondary status write fails.
    try:
        with tempfile.NamedTemporaryFile(dir=VAR_DIR, delete=False) as stream:
            staged = Path(stream.name)
            stream.write(json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))
        try:
            os.replace(staged, req_file)
        finally:
            staged.unlink(missing_ok=True)
        record_history(data)
    except OSError:
        data["statusWriteFailed"] = True
    return data


def approve_now(
    request_id: Optional[str] = None, topic: Optional[str] = None,
    action: Optional[str] = None, recommended: str = "PROCEED",
    caller: str = "standby", approve_all: bool = False, *,
    task_id: Optional[str] = None, owner: Optional[str] = None,
    lease: Optional[str] = None, scope: Optional[List[str]] = None,
    request_sha256: Optional[str] = None,
    authorization_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Approve one registered request after verifying signed authorization."""
    if approve_all or topic is not None or action is not None:
        return _hold("bulk-or-inline-approval-disabled")
    binding = _approval_binding(task_id, owner, lease, scope)
    if binding is None or not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        return _hold("exact-task-binding-required")
    if not isinstance(request_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", request_sha256):
        return _hold("request-digest-required")
    req_file = VAR_DIR / f"{request_id}.json"
    try:
        if req_file.resolve() != req_file.absolute() or req_file.with_suffix(".approved").exists():
            return _hold("request-unavailable")
        raw = req_file.read_bytes()
        if hashlib.sha256(raw).hexdigest() != request_sha256:
            return _hold("request-digest-mismatch")
        data = json.loads(raw)
        if data["id"] != request_id or data["status"] != "PENDING" or data["binding"] != binding:
            return _hold("request-binding-mismatch")
        created, expires = (_timestamp(data[key]) for key in ("created_at", "expires_at"))
        if not created <= dt.datetime.now(dt.timezone.utc) < expires:
            return _hold("request-outside-validity")
        decision = evaluate_text(f"{data['topic']} {data['action']}")
        if decision["verdict"] != "AUTO":
            return _hold(decision["reason"])
        authorized_until = _authorization_expiry(authorization_file, request_id, request_sha256, binding)
        if authorized_until is None or authorized_until <= dt.datetime.now(dt.timezone.utc):
            return _hold("valid-signed-authorization-required")
        lease_expires = _live_lease_expiry(binding)
        now = dt.datetime.now(dt.timezone.utc)
        if lease_expires is None or now >= min(expires, lease_expires, authorized_until):
            return _hold("request-authorization-or-lease-outside-validity")
        if req_file.read_bytes() != raw:
            return _hold("request-changed")
        item = _promote_request(data, req_file, now, expires=min(expires, lease_expires, authorized_until),
                                request_sha256=request_sha256)
    except (OSError, ValueError, TypeError, KeyError):
        return _hold("request-unavailable")
    emit_signal_window("APPROVAL_SIGNAL", f"Approval {request_id}", item["auto_approve_reason"])
    return {"ok": True, "status": "AUTO_APPROVED", "approved_count": 1, "approved": [item]}


def tick_approvals() -> Dict[str, Any]:
    """Observe pending and expired requests without issuing or extending approvals."""
    ensure_dirs()
    now = dt.datetime.now(dt.timezone.utc)
    pending, expired = [], 0
    for req_file in sorted(VAR_DIR.glob("apr_*.json")):
        try:
            data = json.loads(req_file.read_bytes())
            if data["status"] != "PENDING" or req_file.with_suffix(".approved").exists():
                continue
            remaining = (_timestamp(data["expires_at"]) - now).total_seconds()
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if remaining <= 0:
            expired += 1
        else:
            pending.append({**data, "remaining_sec": round(remaining, 1)})
    return {"ok": True, "promoted_count": 0, "promoted": [],
            "expired_count": expired, "pending_count": len(pending), "pending": pending}


def watch_loop(interval_sec: float = 5.0, max_iterations: Optional[int] = None) -> None:
    iteration = 0
    while max_iterations is None or iteration < max_iterations:
        tick_approvals()
        iteration += 1
        if max_iterations is None or iteration < max_iterations:
            time.sleep(interval_sec)


def _inbox_text_and_meta(drop):
    raw = drop.read_text(encoding="utf-8", errors="replace")
    if drop.suffix.lower() == ".json":
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("invalid-inbox-object")
        text = " ".join(str(data.get(field) or "") for field in ("topic", "action", "text", "question"))
        return text.strip(), str(data.get("caller") or drop.stem)
    return raw, drop.stem


def scan_standby_inbox() -> Dict[str, Any]:
    """Classify shared inbox drops without approving or emitting answer tokens."""
    ensure_dirs()
    STANDBY_INBOX_DIR.mkdir(parents=True, exist_ok=True)
    answered = []
    for drop in sorted(STANDBY_INBOX_DIR.iterdir()):
        if (not drop.is_file() or drop.is_symlink() or drop.suffix.lower() not in STANDBY_INBOX_EXTS
                or drop.name.endswith((".verdict.json", ".answer.txt"))):
            continue
        verdict_file = drop.with_name(f"{drop.name}.verdict.json")
        if verdict_file.is_file():
            continue
        try:
            text, caller = _inbox_text_and_meta(drop)
            result = advisory_evaluate(text)
            decision = "PENDING_AUTHORIZATION" if result["verdict"] == "AUTO" else result["verdict"]
            verdict = {
                "inbox_file": drop.name, "decided_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "caller": _redact_secret_values(caller), "verdict": decision, "approved": False,
                "reason": result["reason"], "redactedReason": result["redactedReason"],
                "laneAction": result["laneAction"], "auto_approve": False,
                "token_policy": dict(APPROVAL_TOKEN_POLICY),
            }
            with verdict_file.open("x", encoding="utf-8") as stream:
                json.dump(verdict, stream, indent=2, ensure_ascii=False)
        except (OSError, TypeError, ValueError):
            continue
        if decision == "HOLD":
            emit_signal_window("HOLD", f"Standby HOLD: {drop.name}", verdict["reason"], hold=True)
        answered.append(verdict)
    return {"ok": True, "answered_count": len(answered), "answered": answered}


def _write_standby_heartbeat(iteration: int, last_result: Dict[str, Any]) -> None:
    ensure_dirs()
    STANDBY_HEARTBEAT_FILE.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "alive_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "iteration": iteration,
                "inbox_dir": str(STANDBY_INBOX_DIR),
                "promoted_count": last_result.get("promoted_count", 0),
                "pending_count": last_result.get("pending_count", 0),
                "inbox_answered": last_result.get("inbox_answered", 0),
                "token_policy": dict(APPROVAL_TOKEN_POLICY),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def standby_daemonize(interval_sec: float = 5.0, notify_window: bool = False) -> Dict[str, Any]:
    """Launch the standby loop as a hidden, detached daemon with log capture.

    The child runs `vibe_auto_approve.py standby --interval <n>` with no
    console window (CREATE_NO_WINDOW | DETACHED_PROCESS | new process group on
    Windows, start_new_session elsewhere); its stdout/stderr are appended to
    var/agent-approvals/standby.daemon.log so nothing pops and nothing is lost.
    """
    ensure_dirs()
    STANDBY_INBOX_DIR.mkdir(parents=True, exist_ok=True)
    log_path = VAR_DIR / "standby.daemon.log"
    cmd = [sys.executable, "-B", str(Path(__file__).resolve()),
           "standby", "--interval", str(interval_sec)]
    if notify_window or _NOTIFY_WINDOW:
        cmd.append("--notify-window")
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stderr": subprocess.STDOUT,
    }
    if _owp is not None:
        try:
            popen_kwargs.update(_owp.headless_popen_kwargs(detach=True))
        except Exception:
            pass
    if "creationflags" not in popen_kwargs and os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))
    elif os.name != "nt":
        popen_kwargs["start_new_session"] = True
    try:
        with log_path.open("ab") as logf:
            proc = subprocess.Popen(cmd, stdout=logf, **popen_kwargs)
    except Exception as e:
        return {"ok": False, "error": f"daemon-spawn-failed:{type(e).__name__}",
                "log": str(log_path)}
    return {"ok": True, "pid": proc.pid, "log": str(log_path),
            "heartbeat": str(STANDBY_HEARTBEAT_FILE),
            "inbox": str(STANDBY_INBOX_DIR)}


def standby_loop(interval_sec: float = 5.0, max_iterations: Optional[int] = None) -> None:
    """Observe requests and inbox drops, then refresh the liveness heartbeat."""
    print(f"[*] Approval observation standby (inbox: {STANDBY_INBOX_DIR}, poll: {interval_sec}s)...")
    iterations = 0
    while True:
        res = tick_approvals()
        inbox_res = scan_standby_inbox()
        res["inbox_answered"] = inbox_res["answered_count"]
        for verdict in inbox_res["answered"]:
            print(f"[STANDBY-{verdict['verdict']}] {verdict['inbox_file']} | caller={verdict['caller']}"
                  + (f" | request={verdict.get('request_id')}" if verdict.get("request_id") else ""))
        iterations += 1
        _write_standby_heartbeat(iterations, res)
        if max_iterations is not None and iterations >= max_iterations:
            break
        time.sleep(interval_sec)


def dispatch_devin_auto(brief_path: str, no_wait: bool = True) -> int:
    """Dispatches Devin autonomously without interactive prompts."""
    brief = Path(brief_path).resolve()
    if not brief.is_file():
        # Check Downloads directory
        inbox_cand = Path(r"C:\Users\nninn\Downloads") / brief_path
        if inbox_cand.is_file():
            brief = inbox_cand
        else:
            print(f"[DISPATCH FAIL] Brief not found: {brief_path}")
            emit_signal_window("ERROR", "Devin dispatch failed",
                               f"Brief not found: {brief_path}")
            return 1

    print(f"[*] Autonomous Vibe Dispatching Devin for: {brief.name}")
    cmd = [
        sys.executable,
        "-B",
        str(DEVIN_RUNNER),
        "auto",
        str(brief),
    ]
    if no_wait:
        cmd.append("--no-wait")

    proc = subprocess.run(cmd, check=False, **_hidden_run_kwargs())
    if proc.returncode:
        emit_signal_window("ERROR", "Devin dispatch failed",
                           f"{brief.name} exited {proc.returncode}")
    return proc.returncode


def unblock_task(task_dir_path: str, reason: str = "") -> Dict[str, Any]:
    """Keep legacy calls fail-closed without modifying a task directory."""
    return _hold("automatic-task-unblock-disabled")


def get_status() -> Dict[str, Any]:
    ensure_dirs()
    pending_files = list(VAR_DIR.glob("apr_*.json"))
    pending_list = []
    approved_count = 0
    rejected_count = 0

    now = dt.datetime.now(dt.timezone.utc)
    for pf in pending_files:
        try:
            d = json.loads(pf.read_text(encoding="utf-8"))
            st = d.get("status")
            if st == "PENDING":
                created_dt = dt.datetime.fromisoformat(d.get("created_at"))
                elapsed = (now - created_dt).total_seconds()
                t_sec = d.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
                d["elapsed_sec"] = round(elapsed, 1)
                d["remaining_sec"] = max(0.0, round(t_sec - elapsed, 1))
                pending_list.append(d)
            elif st == "AUTO_APPROVED":
                approved_count += 1
            elif st == "REJECTED":
                rejected_count += 1
        except Exception:
            pass

    history_tail = []
    if HISTORY_FILE.is_file():
        lines = HISTORY_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()
        for line in lines[-5:]:
            try:
                history_tail.append(json.loads(line))
            except Exception:
                pass

    standby = None
    if STANDBY_HEARTBEAT_FILE.is_file():
        try:
            standby = json.loads(STANDBY_HEARTBEAT_FILE.read_text(encoding="utf-8"))
        except Exception:
            standby = {"unreadable": True}

    return {
        "pending_count": len(pending_list),
        "pending": pending_list,
        "approved_count": approved_count,
        "rejected_count": rejected_count,
        "recent_history": history_tail,
        "standby": standby,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Scoped Vibe Coding approvals and observation")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Shared --notify-window flag: widen signal popups from the default
    # HOLD/ERROR/APPROVAL_SIGNAL kinds to every emitted signal kind.
    notify_parent = argparse.ArgumentParser(add_help=False)
    notify_parent.add_argument(
        "--notify-window", dest="notify_window", action="store_true",
        help="Raise a non-blocking signal window for every signal kind "
             "(default: HOLD/ERROR/APPROVAL_SIGNAL only)")

    # request
    p_req = subparsers.add_parser("request", parents=[notify_parent],
                                  help="Register a new approval request with timeout")
    p_req.add_argument("--topic", required=True, help="Topic of the action")
    p_req.add_argument("--action", required=True, help="Action description")
    p_req.add_argument("--recommended", default="PROCEED", help="Requested option for explicit approval")
    p_req.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC, help=f"Request validity in seconds (default: {DEFAULT_TIMEOUT_SEC})")
    p_req.add_argument("--caller", default="agy", help="Requesting agent id (grokbot/dot/agy/codex/devin)")

    # tick
    subparsers.add_parser("tick", help="Report pending and expired requests")

    # Explicit, single-request approval
    p_apr = subparsers.add_parser("approve", parents=[notify_parent],
                                  help="Approve one request with signed authorization for the exact live scope")
    p_apr.add_argument("--id", dest="request_id", default=None, help="Approve a single apr_* request id")
    p_apr.add_argument("--all", dest="approve_all", action="store_true", help="Legacy bulk option, refused")
    p_apr.add_argument("--topic", default=None, help="Legacy inline topic, refused")
    p_apr.add_argument("--action", default=None, help="Legacy inline action, refused")
    p_apr.add_argument("--recommended", default="PROCEED", help="Option selected for the new request")
    p_apr.add_argument("--caller", default="standby", help="Requesting agent id")

    p_apr.add_argument("--request-sha256", help="SHA-256 returned by request")
    p_apr.add_argument("--authorization-file", type=Path, help="Signed operator .approval.json receipt")
    for child in (p_req, p_apr):
        child.add_argument("--task-id", help="Exact task ID")
        child.add_argument("--owner", help="Exact lease owner")
        child.add_argument("--lease", help="Exact live lease ID")
        child.add_argument("--scope", action="append", help="Lease file path, repeat for each target")

    # Standby observation
    p_stb = subparsers.add_parser("standby", parents=[notify_parent],
                                  help="Observe inbox drops and pending or expired requests")
    p_stb.add_argument("--interval", type=float, default=5.0, help="Poll interval in seconds (default: 5.0)")
    p_stb.add_argument("--iterations", type=int, default=None, help="Bounded run: stop after N cycles (default: run forever)")
    p_stb.add_argument("--daemon", action="store_true",
                       help="Launch standby hidden+detached (no console window) with "
                            "stdout/stderr captured to var/agent-approvals/standby.daemon.log")

    # watch
    p_watch = subparsers.add_parser("watch", help="Observe request status continuously")
    p_watch.add_argument("--interval", type=float, default=5.0, help="Poll interval in seconds (default: 5.0)")

    # eval
    p_eval = subparsers.add_parser("eval", parents=[notify_parent],
                                   help="Classify an action without approving it")
    p_eval.add_argument("text", help="Action or question text to evaluate")

    # unblock
    p_unblock = subparsers.add_parser("unblock", parents=[notify_parent],
                                      help="Legacy unblock shortcut, refused")
    p_unblock.add_argument("task_dir", help="Path or name of task directory (e.g. var/tool-composition-20261110-01a1c3c4)")
    p_unblock.add_argument("--reason", default="", help="Legacy argument")

    # dispatch
    p_disp = subparsers.add_parser("dispatch", parents=[notify_parent],
                                     help="Autonomously dispatch a Devin brief without prompts")
    p_disp.add_argument("brief", help="Path or filename of PASTE_DEVIN_*.txt")
    p_disp.add_argument("--wait", action="store_true", help="Wait for Devin completion instead of --no-wait")

    # status
    subparsers.add_parser("status", help="Show current auto-approval status and history")

    args = parser.parse_args()

    global _NOTIFY_WINDOW
    if getattr(args, "notify_window", False):
        _NOTIFY_WINDOW = True

    if args.subcommand == "request":
        res = register_request(
            topic=args.topic,
            action=args.action,
            recommended=args.recommended,
            timeout_sec=args.timeout,
            caller=args.caller, task_id=args.task_id, owner=args.owner,
            lease=args.lease, scope=args.scope,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if res.get("status") == "HOLD":
            emit_signal_window("HOLD", f"Request HOLD: {args.topic}",
                               str(res.get("reason", "")), hold=True)
        return 0 if res.get("ok") else 3

    elif args.subcommand == "approve":
        res = approve_now(
            request_id=args.request_id,
            topic=args.topic,
            action=args.action,
            recommended=args.recommended,
            caller=args.caller,
            approve_all=args.approve_all, task_id=args.task_id, owner=args.owner,
            lease=args.lease, scope=args.scope, request_sha256=args.request_sha256,
            authorization_file=args.authorization_file,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if res.get("status") == "HOLD":
            return 3
        return 0 if res.get("ok") else 1

    elif args.subcommand == "standby":
        if getattr(args, "daemon", False):
            res = standby_daemonize(interval_sec=args.interval,
                                    notify_window=getattr(args, "notify_window", False))
            print(json.dumps(res, indent=2, ensure_ascii=False))
            if not res.get("ok"):
                emit_signal_window("ERROR", "Standby daemon launch failed",
                                   str(res.get("error", "")))
            return 0 if res.get("ok") else 1
        try:
            standby_loop(interval_sec=args.interval, max_iterations=args.iterations)
        except KeyboardInterrupt:
            print("\nStandby loop stopped by user.")
        return 0

    elif args.subcommand == "tick":
        res = tick_approvals()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    elif args.subcommand == "watch":
        try:
            watch_loop(interval_sec=args.interval)
        except KeyboardInterrupt:
            print("\nWatch loop stopped by user.")
        return 0

    elif args.subcommand == "eval":
        res = evaluate_text(args.text)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if res["verdict"] == "HOLD":
            emit_signal_window("HOLD", "Evaluation HOLD", res["reason"], hold=True)
        return 0 if res["verdict"] == "AUTO" else 3

    elif args.subcommand == "unblock":
        res = unblock_task(args.task_dir, reason=args.reason)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    elif args.subcommand == "dispatch":
        return dispatch_devin_auto(args.brief, no_wait=not args.wait)

    elif args.subcommand == "status":
        res = get_status()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
