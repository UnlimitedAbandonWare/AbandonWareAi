#!/usr/bin/env python3
"""demo-1 durable ChatGPT OAuth harness: 'Sign in with ChatGPT' -> /v1/responses SSE.

Subcommands:
  login        loopback listener + PKCE S256 + dynamic client registration;
               stores tokens in .secrets/chatgpt_oauth_credentials.json.
               --manual-url <callback-url> completes a pending login without a
               listener: paste the browser address-bar
               "http://127.0.0.1:1455/auth/callback?code=...&state=..." after a
               timed-out/unreachable listener run; the pending PKCE state kept
               in .secrets/chatgpt_oauth_pending.json makes it single-use.
  status       masked token/expiry/scope/models summary (no raw secrets)
  refresh      refresh_token grant; rewrites credentials.json
  get-token    prints one raw access_token line on stdout (auto-refresh when the
               token expires within the buffer); sole raw-token channel, meant
               for Java/tooling consumption
  watch-token  background token watchdog: checks credentials.json every
               --interval seconds and silently refresh_token-renews when the
               token expires within --lead seconds (default 600, so Java readers
               always see a fresh file); --once for a single check
  sync-models  GET /v1/models -> data/agent-handoff/chatgpt-oauth/models.json
  test-smoke   POST /v1/responses (store:false, stream:true), consume SSE until
               response.completed; writes smoke_evidence.json

Mechanics verified by %USERPROFILE%/chatgpt-oauth-probe/probe.py +
chatgpt_oauth_probe_report.json (2026-09-30): dynamic_agent_client registration
inside the authorize request, urn:uuid: ext_agent_host_id, PKCE S256,
models[] (not data[]) on the OAuth path, store:false + stream:true + SSE
response.completed terminal detection.

Token values are masked in every output channel except get-token's single
stdout line. Exit codes: 0 ok, 2 no/expired credentials, 3 refresh failed,
4 terminal SSE failure, 5 transport/usage error.
"""
import argparse
import base64
import contextlib
import errno
import hashlib
import http.server as httpd
import json
import math
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

UA = {"User-Agent": "demo1-chatgpt-oauth/1.0"}
TIMEOUT = 20
SYNC_MODELS_TIMEOUT_SECONDS = 10
LOGIN_WAIT_SECONDS = 300
LOGIN_PENDING_TTL_SECONDS = 600

AUTHORIZE_URL = "https://auth.openai.com/api/accounts/authorize"
TOKEN_ENDPOINT = "https://auth.openai.com/api/accounts/oauth/token"
OPENAI_ISSUER = "https://auth.openai.com"
OPENAI_JWKS = OPENAI_ISSUER + "/.well-known/jwks.json"
API_BASE = "https://api.openai.com/v1"
SCOPE = ("openid profile email offline_access resource.invoke "
         "chatgpt.tokens.use.direct")
RESOURCE = "https://api.openai.com/v1"
DYNAMIC_CLIENT_ID = "dynamic_agent_client"
AGENT_NAME_HINT = "demo1-chatgpt-oauth"
CALLBACK_PATH = "/auth/callback"
DEFAULT_PORT = 1455
REFRESH_BUFFER_SECONDS = 300

# Cloudflare bot rules drop plain-urllib UAs on authorize; browser headers
# reached the real OAuth app in the probe (400 param error / 302 login).
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9"}

KST = timezone(timedelta(hours=9))
SECRET_KEYS = ("access_token", "refresh_token", "id_token", "code",
               "client_secret", "code_verifier")


class FlowError(Exception):
    def __init__(self, message, code=5, *, http_status=None,
                 reason_code=None, retryable=True):
        super().__init__(scrub(str(message)))
        self.code = code
        self.http_status = http_status if type(http_status) is int else None
        self.reason_code = reason_code if reason_code in {
            "invalid_grant", "invalid_client", "unauthorized", "forbidden",
            "rate_limited", "provider_error", "storage_blocked", "refresh_busy", "login_timeout"
        } else "unknown"
        self.retryable = bool(retryable)


_CONNECTION_ENUMS = {
    "credentialState": {"present", "missing", "unreadable", "invalid", "unknown"},
    "accessState": {"fresh", "refresh_due", "expired", "unknown"},
    "directScopeState": {"granted", "missing", "unknown"},
    "ownerState": {"matched", "mismatch", "unknown"},
    "catalogState": {"ready", "missing", "empty", "account_mismatch", "unreadable", "invalid", "unknown"},
    "requestedModelState": {"available", "unavailable", "unselected", "unknown"},
    "lastProviderOutcome": {"success", "callback_received", "invalid_grant", "invalid_client",
                            "unauthorized", "forbidden", "rate_limited", "transient_error", "unknown"},
}


def recovery_advice(snapshot):
    """Project allowlisted guidance; never start authentication or a provider call."""
    reasons = snapshot.get("reasonCodes", [])
    for reason, action in (
        ("owner_mismatch", "review_owner"), ("scope_missing", "review_permissions"),
        ("invalid_client", "review_client_configuration"),
        ("forbidden", "review_access"), ("unauthorized", "review_access"),
        ("rate_limited", "wait"), ("invalid_grant", "open_connection_management"),
        ("credential_missing", "open_connection_management"),
        ("credential_invalid", "check_status"), ("credential_unreadable", "check_status"),
        ("access_expired", "check_status"), ("access_refresh_due", "check_status"),
        ("catalog_account_mismatch", "refresh_catalog"), ("catalog_missing", "refresh_catalog"),
        ("catalog_empty", "refresh_catalog"), ("catalog_invalid", "refresh_catalog"),
        ("catalog_unreadable", "check_status"),
        ("model_unavailable", "choose_model"), ("model_unselected", "choose_model"),
        ("transient_error", "retry_later"), ("metadata_unknown", "check_status"),
    ):
        if reason in reasons:
            return {"action": action, "reasonCode": reason, "automatic": False}
    return {"action": "none" if snapshot.get("readiness") == "ready" else "check_status",
            "reasonCode": "none" if snapshot.get("readiness") == "ready" else "metadata_unknown",
            "automatic": False}


def build_connection_status(observations):
    """Pure metadata projection, not Java admission or proof of generation.

    Inputs/outputs are enums and a count. Missing owner evidence stays unknown;
    no token, raw scope, identity, path, URL or unrecognized key is reflected.
    """
    observations = observations if isinstance(observations, dict) else {}
    states = {}
    for key, allowed in _CONNECTION_ENUMS.items():
        value = observations.get(key)
        states[key] = value if isinstance(value, str) and value in allowed else "unknown"
    count = observations.get("catalogCount")
    count = count if type(count) is int and count >= 0 else None
    failures = []
    for key, mappings in (
        ("credentialState", {"missing": "credential_missing", "unreadable": "credential_unreadable", "invalid": "credential_invalid"}),
        ("accessState", {"refresh_due": "access_refresh_due", "expired": "access_expired"}),
        ("directScopeState", {"missing": "scope_missing"}),
        ("ownerState", {"mismatch": "owner_mismatch"}),
        ("catalogState", {"missing": "catalog_missing", "empty": "catalog_empty", "account_mismatch": "catalog_account_mismatch", "unreadable": "catalog_unreadable", "invalid": "catalog_invalid"}),
        ("requestedModelState", {"unavailable": "model_unavailable", "unselected": "model_unselected"}),
    ):
        if states[key] in mappings:
            failures.append(mappings[states[key]])
    if count == 0 and "catalog_empty" not in failures:
        failures.append("catalog_empty")
    outcome = states["lastProviderOutcome"]
    failed_outcomes = {"invalid_grant", "invalid_client", "unauthorized", "forbidden", "rate_limited", "transient_error"}
    if outcome in failed_outcomes:
        failures.append(outcome)
    unknown = any(states[key] == "unknown" for key in _CONNECTION_ENUMS
                  if key != "lastProviderOutcome") or count is None
    result = dict(schemaVersion="awx.chatgpt-oauth.connection-status.v1", **states,
        catalogCount=count, readiness="not_ready" if failures else "unknown" if unknown else "ready",
        reasonCodes=failures + (["metadata_unknown"] if unknown else []),
        generationState="observed_success" if outcome == "success" else
            "observed_failure" if outcome in failed_outcomes else "unverified",
        proofKind="metadata_only")
    result["recoveryAdvice"] = recovery_advice(result)
    return result


def default_root():
    env = os.environ.get("CHATGPT_OAUTH_ROOT")
    return Path(env).resolve() if env else Path(__file__).resolve().parents[1]


def secrets_dir(root):
    return Path(root) / ".secrets"


def cred_file(root):
    return secrets_dir(root) / "chatgpt_oauth_credentials.json"


def hostid_file(root):
    return secrets_dir(root) / "chatgpt_oauth_hostid.txt"


def pending_file(root):
    """Pending authorize-request state (state + PKCE verifier) so a callback URL
    pasted via `login --manual-url` can complete after the listener exited.
    Holds a code_verifier: .secrets-only, owner-restricted, single-use."""
    return secrets_dir(root) / "chatgpt_oauth_pending.json"


def handoff_dir(root):
    return Path(root) / "data" / "agent-handoff" / "chatgpt-oauth"


def models_file(root):
    return handoff_dir(root) / "models.json"


def smoke_file(root):
    return handoff_dir(root) / "smoke_evidence.json"


def mask(value):
    if not isinstance(value, str) or not value:
        return "***"
    return (value[:8] + "...***") if len(value) > 14 else "***"


def scrub(obj, keys=SECRET_KEYS, secret_values=()):
    """Build a diagnostic view, separating request secrets from error metadata.

    Opaque known echoes and labelled credentials are redacted. Schema names,
    ordinary error codes and typed diagnostic metadata retain their meaning.
    Short/common body values in free prose remain ambiguous; this is not a
    universal credential detector. The input/transport object is not modified.
    """
    import re
    try:
        from log_redact import REDACTIONS, redact_text
    except ModuleNotFoundError:
        from scripts.log_redact import REDACTIONS, redact_text

    def normalized(key):
        return re.sub(r"[^a-z0-9]", "", str(key).lower())

    def scalar(value):
        # Match the existing form encoder's representation, including numbers.
        return str(value) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else None

    request_known = {scalar(v) for v in secret_values if scalar(v)}
    known = set(request_known)
    sensitive = {normalized(k) for k in (*keys, "authorization",
        "proxy_authorization", "cookie", "set_cookie", "password", "passwd",
        "pwd", "api_key", "x_api_key", "x_auth_token", "state", "nonce",
        "token", "secret", "private_key", "_csrf", "xsrf", "x_csrf_token", "x_xsrf_token")}
    counts = {"attempt", "attempts", "retrycount", "retryafter", "retryafterseconds"}
    statuses = {"httpstatus", "httpstatuscode", "statuscode", "status"}
    reasons = {"invalid_request", "invalid_client", "invalid_grant", "invalid_scope",
        "invalid_token", "access_denied", "unauthorized_client", "unsupported_grant_type",
        "server_error", "temporarily_unavailable", "insufficient_scope", "expired_token",
        "authorization_pending", "slow_down", "timeout", "not_found", "permission_denied"}
    schema = sensitive | counts | statuses | {"error", "errordescription", "message",
        "detail", "details", "reason", "type", "requestid", "traceid", "correlationid"}

    def diagnostic_code(value):
        text = scalar(value)
        return text is not None and (text in reasons or
            re.fullmatch(r"-?\d{1,3}", text) is not None or
            re.fullmatch(r"[a-z]+(?:_[a-z]+)+", text) is not None)

    def credential_field(key, value):
        name = normalized(key)
        if name == "code":
            return scalar(value) in request_known or not diagnostic_code(value)
        return name in sensitive

    def remember(value):
        if isinstance(value, dict):
            for item in value.values():
                remember(item)
        elif isinstance(value, list):
            for item in value:
                remember(item)
        elif scalar(value):
            known.add(scalar(value))

    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if credential_field(key, item):
                    remember(item)
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(obj)

    def opaque(value):
        # Avoid treating a common schema word or a short decimal as a substring
        # credential. Exact value echoes still redact outside safe metadata.
        return normalized(value) not in schema and value not in reasons and len(value) >= 8 and (
            any(c.isdigit() for c in value) or len(value) >= 24 or
            (len(value) >= 16 and not value.isalpha()))

    labels = (r"access[_-]?token|refresh[_-]?token|id[_-]?token|client[_-]?secret|"
              r"code[_-]?verifier|code|state|nonce|password|passwd|pwd|secret|"
              r"token|api[_-]?key|private[_-]?key|authorization|cookie|_csrf|xsrf")
    assignment = re.compile(
        r"(?i)(\b(" + labels + r")[\"']?\s*[=:]\s*)"
        r"(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s&;,<>{}\]\)]+)")

    def text(value, is_key=False):
        if is_key and normalized(value) in schema:
            return value
        for secret in sorted(known, key=len, reverse=True):
            if opaque(secret):
                value = value.replace(secret, "***")
            elif not is_key and value == secret:
                value = "***"
            elif not is_key and secret in request_known:
                value = re.sub(r"(?<!\w)" + re.escape(secret) + r"(?!\w)", "***", value)
        if is_key:
            for name, pattern in REDACTIONS:
                if name != "kv_secret":
                    value = pattern.sub(lambda m: redact_text(m[0])[0], value)
            return value
        value = re.sub(r"(?i)\b((?:proxy-)?authorization|(?:set-)?cookie)"
                       r"(\s*[:=]\s*)[^\r\n]+",
                       lambda m: m[1] + m[2] + "***", value)

        def labelled(match):
            raw = match[3]
            plain = raw[1:-1] if raw[0] in "\"'" else raw
            callback = match.start() > 0 and value[match.start() - 1] in "?&"
            if normalized(match[2]) == "code" and not callback and plain not in request_known and diagnostic_code(plain):
                return match[0]
            return match[1] + (raw[0] + "***" + raw[0] if raw[0] in "\"'" else "***")

        value = assignment.sub(labelled, value)
        for name, pattern in REDACTIONS:
            if name != "kv_secret":
                value = pattern.sub(lambda m: redact_text(m[0])[0], value)
        return value

    def safe_metadata(key, value):
        name = normalized(key)
        if scalar(value) in known and opaque(scalar(value)):
            return False
        if name in counts:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e9
        if name in statuses:
            return (isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599) or (
                isinstance(value, str) and value.isdigit() and 100 <= int(value) <= 599)
        return name in {"code", "error", "reason", "type"} and diagnostic_code(value)

    def view(value, field=None):
        if field is not None and safe_metadata(field, value):
            return value
        if isinstance(value, dict):
            result = {}
            for index, (key, item) in enumerate(value.items()):
                name = text(key, is_key=True) if isinstance(key, str) else key
                if name in result:
                    name = f"{name} [redacted key {index}]"
                    while name in result:
                        name += "_"
                result[name] = "***" if credential_field(key, item) else view(item, key)
            return result
        if isinstance(value, list):
            return [view(item) for item in value]
        if scalar(value) in known:
            return "***"
        return text(value) if isinstance(value, str) else value

    return view(obj)


def kst(ts):
    return datetime.fromtimestamp(ts, KST).strftime("%Y-%m-%d %H:%M:%S KST")


def _jwt_sub(token):
    """Unverified JWT payload 'sub' (the id_token identity claim). Returns None
    when the value is not a decodable JWT. Local fingerprint source only."""
    try:
        parts = str(token).split(".")
        if len(parts) < 2:
            return None
        pad = "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + pad))
        sub = payload.get("sub")
        return sub if isinstance(sub, str) and sub else None
    except Exception:
        return None


def account_fingerprint(creds):
    """Non-reversible account fingerprint: sha256(identity) first 12 hex chars.
    Identity precedence: id_token 'sub' -> refresh_token -> access_token ->
    client_id. access_token outranks client_id on purpose: hourly rotation is
    a false-mismatch (safe: forces catalog re-attribution), while a shared
    client_id is a false-match (unsafe: account B could reuse A's catalog).
    Token, email and raw account ids are never emitted anywhere."""
    if not isinstance(creds, dict):
        return None
    source = (_jwt_sub(creds.get("id_token"))
              or creds.get("refresh_token") or creds.get("access_token")
              or creds.get("client_id"))
    if not source:
        return None
    return hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:12]


def pkce_pair():
    verifier = secrets.token_urlsafe(64)[:64]
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def host_id(root):
    path = hostid_file(root)
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    import uuid
    hid = "urn:uuid:" + str(uuid.uuid4())
    secrets_dir(root).mkdir(parents=True, exist_ok=True)
    path.write_text(hid, encoding="utf-8")
    _restrict(path)
    return hid


def _restrict(path):
    """Best-effort owner-only permissions (0600 on POSIX; Windows applies the
    writable/ACL subset it supports). File also lives under gitignored .secrets/."""
    try:
        import os, stat
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def _storage_stat(path):
    """Reject links/reparse traversal before creating or publishing a file.
    This is a cooperative path check, not a hostile-writer filesystem lock."""
    import stat
    found = None
    for current in (path, *path.parents):
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & 0x400):
            raise PermissionError("OAuth storage link/reparse path refused")
        if current == path:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise PermissionError("OAuth storage requires an unlinked regular file")
            found = info
    return found


def _storage_identity(info):
    if info is None:
        return None
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_mode, info.st_nlink)


def _windows_file_security(path, information=7):
    """Read OWNER/GROUP/DACL only; never modify ACLs or request SACL access."""
    import ctypes
    from ctypes import wintypes
    get = ctypes.WinDLL("advapi32", use_last_error=True).GetFileSecurityW
    get.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID,
                    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    get.restype = wintypes.BOOL
    needed = wintypes.DWORD()
    get(str(path), information, None, 0, ctypes.byref(needed))
    if not needed.value:
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_string_buffer(needed.value)
    if not get(str(path), information, buffer, len(buffer), ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    return buffer.raw[:needed.value]


def _windows_pending_from_elevated_owner(path, store):
    """Recognize inherited protection with an elevated original file owner."""
    import ctypes
    from ctypes import wintypes
    if _storage_stat(store) is None or _save_gate_would_refuse(store):
        return False
    if _windows_file_security(path, 4) != _windows_file_security(store, 4):
        return False
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    get_owner = security.GetSecurityDescriptorOwner
    get_owner.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.BOOL)]
    get_owner.restype = wintypes.BOOL
    is_well_known = security.IsWellKnownSid
    is_well_known.argtypes = [wintypes.LPVOID, ctypes.c_int]
    is_well_known.restype = wintypes.BOOL
    descriptor = ctypes.create_string_buffer(_windows_file_security(path, 1))
    owner, defaulted = wintypes.LPVOID(), wintypes.BOOL()
    if not get_owner(descriptor, ctypes.byref(owner), ctypes.byref(defaulted)):
        raise ctypes.WinError(ctypes.get_last_error())
    win_builtin_administrators_sid = 26
    return bool(owner and is_well_known(owner, win_builtin_administrators_sid))


def _atomic_write_json(path, doc, private=False):
    """Publish a completed same-directory file; preserve the prior file on error.
    Nonmatching protection fails closed rather than replacing a custom ACL.
    This is per-file publication, not multiwriter or credential/catalog locking."""
    import stat
    import tempfile
    text = json.dumps(doc, ensure_ascii=False, indent=1)
    path = Path(path).absolute()
    _storage_stat(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = _storage_stat(path)
    if previous is not None and not previous.st_mode & stat.S_IWUSR:
        raise PermissionError("OAuth storage is read-only")
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    staged = Path(name)
    try:
        if private:
            _restrict(staged)
        elif previous is not None and os.name != "nt":
            os.chmod(staged, stat.S_IMODE(previous.st_mode))
        protection = None
        if previous is not None:
            if os.name == "nt":
                protection = _windows_file_security(path)
                if protection != _windows_file_security(staged):
                    raise PermissionError("OAuth storage protection differs; existing file retained")
            else:
                staged_stat = staged.stat()
                if (previous.st_uid, previous.st_gid) != (staged_stat.st_uid, staged_stat.st_gid):
                    raise PermissionError("OAuth storage owner/group differs")
                if (hasattr(os, "listxattr")
                        and "system.posix_acl_access" in os.listxattr(path)):
                    raise PermissionError("OAuth storage custom ACL requires preservation")
        stream = os.fdopen(fd, "w", encoding="utf-8")
        fd = None
        with stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        current = _storage_stat(path)
        if _storage_identity(current) != _storage_identity(previous):
            raise PermissionError("OAuth storage changed before publication")
        _storage_stat(staged)
        if protection is not None and (protection != _windows_file_security(path)
                                      or protection != _windows_file_security(staged)):
            raise PermissionError("OAuth storage protection changed before publication")
        if previous is None:
            if os.name == "nt":
                os.rename(staged, path)  # Windows refuses a newly appeared target.
            else:
                os.link(staged, path)  # Exclusive publication of a first file.
        else:
            os.replace(staged, path)
    finally:
        if fd is not None:
            os.close(fd)
        staged.unlink(missing_ok=True)
    return path


def save_credentials(root, doc):
    path = cred_file(root)
    _atomic_write_json(path, doc, private=True)
    return path


def load_credentials(root):
    path = cred_file(root)
    if not path.exists():
        raise FlowError(f"no credentials file: {path} (run 'login' once)", code=2)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise FlowError(f"unreadable credentials: {type(e).__name__}", code=2)


def save_pending(root, doc):
    path = pending_file(root)
    secrets_dir(root).mkdir(parents=True, exist_ok=True)
    _atomic_write_json(path, doc, private=True)
    return path


def load_pending(root):
    path = pending_file(root)
    if not path.exists():
        raise FlowError(
            f"no pending login state: {path} (run 'login' first)", code=5)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise FlowError(f"unreadable pending state: {type(e).__name__}", code=5)


def clear_pending(root):
    try:
        pending_file(root).unlink()
    except OSError:
        pass


def _no_redirect():
    class NRD(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    return urllib.request.build_opener(NRD)


def http(method, url, headers=None, form=None, json_body=None,
         timeout=TIMEOUT, follow=True):
    """Real transport: returns (status, headers, parsed-json-or-snippet-dict)."""
    secret_values = [v for k, v in (form or {}).items() if k in SECRET_KEYS]
    secret_values.extend(v[7:] for k, v in (headers or {}).items()
                         if k.lower() == "authorization" and isinstance(v, str)
                         and v.lower().startswith("bearer "))
    h = dict(UA)
    h.update(headers or {})
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif json_body is not None:
        data = json.dumps(json_body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, method=method, headers=h, data=data)
    opener = urllib.request if follow else _no_redirect()
    try:
        r = opener.urlopen(req, timeout=timeout)
        # Full read: the /v1/models catalog exceeds 8KB; a truncated body made
        # _maybe_json fall back to _snippet and sync-models wrote count 0.
        return r.status, dict(r.headers), _maybe_json(r.read(), secret_values)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), _maybe_json(e.read(8192), secret_values)
    except Exception as e:
        return -1, {}, {"_error": scrub(f"{type(e).__name__}: {e}", secret_values=secret_values)}


def _maybe_json(body, secret_values=()):
    txt = body.decode("utf-8", "replace")
    try:
        return json.loads(txt)
    except Exception:
        return {"_snippet": scrub(txt, secret_values=secret_values)[:400]}


def post_stream(url, headers, json_body, timeout=120):
    """SSE POST: returns (status, headers, chunk-iterator)."""
    h = dict(UA)
    h.update(headers or {})
    h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, method="POST", headers=h,
                                 data=json.dumps(json_body).encode())
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return r.status, dict(r.headers), iter(lambda: r.read1(4096), b"")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), iter([e.read(4096)])
    except Exception as e:
        return -1, {}, iter([json.dumps(
            {"_error": scrub(f"{type(e).__name__}: {e}", secret_values=[
                v[7:] for k, v in headers.items() if k.lower() == "authorization"
                and isinstance(v, str) and v.lower().startswith("bearer ")])}).encode()])


def sse_events(chunks):
    """Parse byte chunks into (event, data) pairs: CRLF + multi-line data +
    comment lines, split UTF-8 safe."""
    buf = b""
    for c in chunks:
        buf += c
        while True:
            idx = buf.find(b"\n\n")
            ln = 2
            if idx < 0:
                idx = buf.find(b"\r\n\r\n")
                ln = 4
            if idx < 0:
                break
            block, buf = buf[:idx], buf[idx + ln:]
            ev, datas = "message", []
            for line in block.replace(b"\r\n", b"\n").split(b"\n"):
                if line.startswith(b":"):
                    continue
                if line.startswith(b"event:"):
                    ev = line[6:].strip().decode()
                elif line.startswith(b"data:"):
                    datas.append(line[5:].lstrip(b" ").decode("utf-8", "replace"))
            if datas:
                yield ev, "\n".join(datas)


def build_authorize_url(root, port, client_id=None, state=None, verifier=None):
    verifier = verifier or pkce_pair()[0]
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = state or secrets.token_urlsafe(16)
    redirect_uri = f"http://127.0.0.1:{port}{CALLBACK_PATH}"
    nonce = secrets.token_urlsafe(16)
    params = {"response_type": "code",
              "client_id": client_id or DYNAMIC_CLIENT_ID,
              "redirect_uri": redirect_uri,
              "scope": SCOPE,
              "state": state,
              "nonce": nonce,
              "code_challenge": challenge,
              "code_challenge_method": "S256",
              "resource": RESOURCE}
    params["ext_agent_host_id"] = host_id(root)
    if not client_id:
        params["agent_name_hint"] = AGENT_NAME_HINT
    return {"url": AUTHORIZE_URL + "?" + urllib.parse.urlencode(params),
            "verifier": verifier, "state": state, "nonce": nonce, "redirect_uri": redirect_uri}


def _exchange(http_fn, form):
    # RFC 8707: the token request repeats the authorize request's resource
    # indicator (official devkit oauth.ts tokenRequest). Omitting it -> 400
    # invalid_grant (observed live 2026-09-30).
    form = dict(form)
    form.setdefault("resource", RESOURCE)
    st, _, body = http_fn("POST", TOKEN_ENDPOINT, form=form)
    if st != 200 or not isinstance(body, dict) or not body.get("access_token"):
        error = body.get("error") if isinstance(body, dict) else None
        error = (error.get("code") or error.get("type")) if isinstance(error, dict) else error
        reason = (error if isinstance(error, str) and error in {"invalid_grant", "invalid_client"}
                  else {401: "unauthorized", 403: "forbidden", 429: "rate_limited"}.get(st, "provider_error"))
        raise FlowError(f"token endpoint HTTP {st}: "
                        f"{scrub(body, secret_values=[v for k, v in form.items() if k in SECRET_KEYS])}", code=3,
                        http_status=st, reason_code=reason,
                        retryable=reason not in {"invalid_grant", "invalid_client", "unauthorized", "forbidden", "rate_limited"})
    return body


def _creds_from_token(tok, client_id, now):
    expires_in = tok.get("expires_in", 3600)
    return {"schemaVersion": "awx.chatgpt-oauth.v1",
            "client_id": client_id,
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token"),
            "id_token": tok.get("id_token"),
            "token_type": tok.get("token_type", "Bearer"),
            "scope": tok.get("scope", ""),
            "obtained_at": now,
            "expires_at": now + int(expires_in)}


def _save_gate_would_refuse(path):
    """Predict _atomic_write_json's Windows owner/protection compare before the
    exchange consumes the refresh token. A staged temp in the same directory
    inherits the process-token owner; under elevation the save gate then fails
    closed AFTER upstream already rotated the grant -- the new refresh_token is
    discarded and the consumed one stays on disk (permanent chain death,
    observed 2026-10-28 burn -> 10-30/11-01 HTTP 400 invalid_grant). Refusing
    before the exchange keeps the stored grant alive for a non-elevated retry."""
    import stat
    import tempfile
    previous = _storage_stat(path)
    if previous is not None and not previous.st_mode & stat.S_IWUSR:
        return True  # Match _atomic_write_json's known read-only refusal.
    if os.name != "nt" or previous is None:
        return False
    fd, name = tempfile.mkstemp(prefix=".savegate-", dir=path.parent)
    try:
        os.close(fd)
        return _windows_file_security(path) != _windows_file_security(Path(name))
    finally:
        Path(name).unlink(missing_ok=True)


@contextlib.contextmanager
def _refresh_lock(root, timeout=TIMEOUT + 5):
    """Cooperative cross-process refresh lock; contains no credential material.

    Keep the empty file after release so waiters always lock the same inode.
    This does not serialize login or protect against non-cooperating writers.
    """
    import stat
    lock_path = cred_file(root).with_name("chatgpt_oauth_refresh.lock")
    try:
        _storage_stat(lock_path)
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_BINARY", 0), 0o600)
    except OSError:
        raise FlowError("refresh lock unavailable", code=3,
                        reason_code="storage_blocked", retryable=False) from None
    locked = False
    try:
        current = _storage_stat(lock_path)
        opened = os.fstat(fd)
        if (current is None or not stat.S_ISREG(opened.st_mode)
                or (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino)):
            raise FlowError("refresh lock identity unavailable", code=3,
                            reason_code="storage_blocked", retryable=False)
        deadline = time.monotonic() + max(0, timeout)
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise FlowError("refresh already in progress", code=3,
                                    reason_code="refresh_busy", retryable=False) from None
                time.sleep(.05)
        _storage_stat(cred_file(root))
        yield
    finally:
        try:
            if locked:
                if os.name == "nt":
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _refresh(root, creds, http_fn, now):
    with _refresh_lock(root):
        # A waiter must use the latest saved replacement, not its pre-lock copy.
        creds = load_credentials(root)
        rt = creds.get("refresh_token")
        if not rt:
            raise FlowError("no refresh_token in credentials (re-run 'login')", code=3)
        if _save_gate_would_refuse(cred_file(root)):
            raise FlowError("credential save-gate would refuse the rotated grant "
                            "(storage protection/writability mismatch); refresh refused before "
                            "exchange to preserve the stored grant", code=3,
                            reason_code="storage_blocked", retryable=False)
        body = _exchange(http_fn, {"grant_type": "refresh_token",
                                   "refresh_token": rt,
                                   "client_id": creds.get("client_id") or DYNAMIC_CLIENT_ID})
        merged = _creds_from_token(body, creds.get("client_id") or DYNAMIC_CLIENT_ID, now)
        if not merged.get("refresh_token"):
            merged["refresh_token"] = rt  # non-rotating servers omit it
        merged["id_token"] = creds.get("id_token") or merged.get("id_token")
        if creds.get("verified_subject"):
            merged["verified_subject"] = creds["verified_subject"]
        save_credentials(root, merged)
        return merged


def valid_token(root, http_fn, now, buffer_seconds=REFRESH_BUFFER_SECONDS):
    creds = load_credentials(root)
    remaining = creds.get("expires_at", 0) - now
    if remaining <= buffer_seconds:
        creds = _refresh(root, creds, http_fn, now)
    return creds


# ---------- subcommands (all injectable for offline tests) ----------

def _require_login_validation():
    try:
        import jwt
        if not hasattr(jwt, "PyJWKSet") or not jwt.algorithms.has_crypto:
            raise ImportError
        return jwt
    except ImportError:
        raise FlowError("OAuth identity verification is unavailable", code=7) from None


def _login_prior(root):
    if _storage_stat(cred_file(root)) is None:
        return None
    prior = load_credentials(root)
    if not isinstance(prior, dict) or not _issued_client(prior.get("client_id")):
        raise FlowError("existing OAuth identity cannot be verified", code=5)
    if not prior.get("verified_subject") and not prior.get("id_token"):
        raise FlowError("existing OAuth identity cannot be verified", code=5)
    return prior


def _issued_client(value):
    return (isinstance(value, str) and 0 < len(value) <= 256 and value != DYNAMIC_CLIENT_ID
            and all(ch.isascii() and (ch.isalnum() or ch in "-._") for ch in value))


def _callback_fields(url, pending, *, absolute=False):
    parsed = urllib.parse.urlsplit(url)
    if parsed.fragment or parsed.path != CALLBACK_PATH:
        raise ValueError("callback path")
    if absolute:
        if parsed._replace(query="").geturl() != pending["redirect_uri"]:
            raise ValueError("callback origin")
    elif parsed.scheme or parsed.netloc:
        raise ValueError("callback origin")
    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, max_num_fields=20)
    fields = {}
    for key in ("code", "state", "error", "client_id"):
        values = query.get(key, [])
        if len(values) > 1 or (values and not values[0]):
            raise ValueError("callback field")
        fields[key] = values[0] if values else None
    if (not fields["state"] or not secrets.compare_digest(fields["state"].encode(), pending["state"].encode())
            or bool(fields["code"]) == bool(fields["error"])):
        raise ValueError("callback binding")
    return fields


def _verified_subject(jwt, keys, encoded, client_id, nonce=None):
    header = jwt.get_unverified_header(encoded)
    matches = [key for key in keys if key.key_id and key.key_id == header.get("kid")]
    if len(matches) != 1 or matches[0].algorithm_name != "RS256":
        raise ValueError("ID token signing key")
    claims = jwt.decode(encoded, matches[0].key, algorithms=["RS256"], audience=client_id,
                        issuer=OPENAI_ISSUER,
                        options={"require": ["iss", "aud", "sub", "exp"], "verify_exp": nonce is not None})
    if not isinstance(claims["sub"], str) or not claims["sub"] or (nonce is not None and claims.get("nonce") != nonce):
        raise ValueError("ID token binding")
    if isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and claims.get("azp") != client_id:
        raise ValueError("ID token authorized party")
    return claims["sub"]


def _validate_login_token(jwt, tok, client_id, nonce, prior, http_fn):
    scopes = tok.get("scope")
    if (not isinstance(scopes, str) or not {"resource.invoke", "chatgpt.tokens.use.direct"} <= set(scopes.split())
            or str(tok.get("token_type", "")).lower() != "bearer"):
        raise FlowError("required ChatGPT plan permission or renewal grant is missing", code=5)
    expires = tok.get("expires_in")
    if type(expires) is not int or not 0 < expires <= 86400 or any(
            not isinstance(tok.get(key), str) or not tok[key].strip() or len(tok[key]) > 32768
            for key in ("access_token", "refresh_token", "id_token")):
        raise FlowError("required ChatGPT plan permission or renewal grant is missing", code=5)
    status, _, payload = http_fn("GET", OPENAI_JWKS)
    if status != 200 or not isinstance(payload, dict):
        raise FlowError("OAuth identity verification keys are unavailable", code=5)
    try:
        keys = jwt.PyJWKSet.from_dict(payload).keys
        subject = _verified_subject(jwt, keys, tok.get("id_token"), client_id, nonce)
        if prior is not None:
            # An earlier validated login has already bound this private record.
            prior_subject = prior.get("verified_subject") or _verified_subject(jwt, keys, prior["id_token"], client_id)
            if subject != prior_subject:
                raise ValueError("existing account mismatch")
        return subject
    except (jwt.PyJWTError, KeyError, ValueError, TypeError, AttributeError):
        raise FlowError("OAuth account identity verification failed", code=5) from None


def _complete_login(root, args, pending, callback, prior, jwt, http_fn, out, now):
    expected = pending["client_id"]
    client_id = callback["client_id"] if expected == DYNAMIC_CLIENT_ID else expected
    if not callback["error"] and (not _issued_client(client_id) or callback["client_id"] not in (None, client_id)):
        raise FlowError("OAuth client registration did not match", code=5)
    if not callback["error"] and prior is not None and prior["client_id"] != client_id:
        raise FlowError("existing client registration did not match", code=5)
    if not isinstance(pending.get("nonce"), str) or not pending["nonce"]:
        raise FlowError("OAuth transaction cannot be validated", code=5)
    with contextlib.nullcontext() if getattr(args, "managed", False) else _refresh_lock(root):
        if not getattr(args, "managed", False):
            if load_pending(root) != pending:
                raise FlowError("pending OAuth transaction changed", code=5)
            pending_file(root).unlink()
        if callback["error"]:
            raise FlowError("ChatGPT authorization did not complete", code=5)
        if _login_prior(root) != prior:
            raise FlowError("OAuth credentials changed during sign-in", code=5)
        if _save_gate_would_refuse(cred_file(root)):
            raise FlowError("OAuth credentials could not be saved securely", code=5)
        tok = _exchange(http_fn, {"grant_type": "authorization_code", "code": callback["code"],
                                  "redirect_uri": pending["redirect_uri"], "client_id": client_id,
                                  "code_verifier": pending["code_verifier"]})
        subject = _validate_login_token(jwt, tok, client_id, pending["nonce"], prior, http_fn)
        creds = _creds_from_token(tok, client_id, now)
        creds["verified_subject"] = subject
        save_credentials(root, creds)
        if getattr(args, "sync_models", False):
            try:
                _sync_model_catalog(root, creds, http_fn, out)
            except (FlowError, OSError):
                out("model catalog sync unavailable")
    out("login OK: credentials stored")
    return 0


def _manual_exchange(args, http_fn, out, now):
    root = Path(args.root)
    pending = load_pending(root)
    url = str(args.manual_url).strip().strip('"').strip("'")
    try:
        callback = _callback_fields(url, pending, absolute=True)
    except (ValueError, KeyError, AttributeError):
        raise FlowError("callback did not match the pending OAuth transaction", code=5) from None
    issued_at = pending.get("issued_at")
    if type(issued_at) not in (int, float) or not 0 <= now - issued_at <= LOGIN_PENDING_TTL_SECONDS:
        raise FlowError("pending OAuth transaction has expired", code=5)
    return _complete_login(root, args, pending, callback, _login_prior(root),
                           _require_login_validation(), http_fn, out, now)


def _receive_login_callback(srv, args, authz, browser_fn, out, callback):
    if args.no_browser:
        out(f"open this URL manually:\n{authz['url']}")
    else:
        try:
            opened = browser_fn(authz["url"])
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            raise FlowError("ChatGPT authorization browser could not open", code=6)
        out("browser opened for ChatGPT login")
    deadline = time.monotonic() + args.wait
    while not callback and time.monotonic() < deadline:
        srv.handle_request()
    if not callback:
        code = 9 if getattr(args, "managed", False) else 5
        raise FlowError("ChatGPT authorization wait timed out", code=code, reason_code="login_timeout")


def _discard_expired_pending(root, out, now, *, quarantine=False):
    with _refresh_lock(root):
        if _storage_stat(pending_file(root)) is None:
            raise FlowError("no OAuth transaction to discard", code=5)
        pending = load_pending(root)
        issued = pending.get("issued_at")
        verifier = pending.get("code_verifier")
        state = pending.get("state")
        if (pending.get("schemaVersion") != "awx.chatgpt-oauth-pending.v1"
                or type(issued) not in (int, float)
                or not LOGIN_PENDING_TTL_SECONDS < now - issued < float("inf")
                or not isinstance(verifier, str) or not 43 <= len(verifier) <= 128
                or not isinstance(state, str) or not state
                or not (_issued_client(pending.get("client_id")) or pending.get("client_id") == DYNAMIC_CLIENT_ID)):
            raise FlowError("expiry of the owned OAuth transaction is unverified", code=5)
        try:
            redirect = urllib.parse.urlsplit(pending["redirect_uri"])
            if (redirect.scheme != "http" or not redirect.port or redirect.netloc != f"127.0.0.1:{redirect.port}"
                    or redirect.path != CALLBACK_PATH or redirect.query or redirect.fragment):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise FlowError("pending OAuth transaction has an unrecognized callback", code=5) from None
        path = pending_file(root)
        original = _storage_stat(path)
        elevated = quarantine and os.name == "nt" and _windows_pending_from_elevated_owner(path, cred_file(root))
        if _save_gate_would_refuse(path) and not elevated:
            raise FlowError("ownership of the pending OAuth transaction is unverified", code=5)
        # Both legacy and current listeners bind before publishing this file.
        # Keep the exclusive bind until the recognized expired record is removed.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as callback_port:
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    callback_port.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                callback_port.bind(("127.0.0.1", redirect.port))
            except OSError:
                raise FlowError("pending OAuth callback listener may still be active", code=5) from None
            if quarantine:
                import uuid
                if os.name != "nt" or _storage_stat(path) != original:
                    raise FlowError("pending OAuth transaction cannot be quarantined safely", code=5)
                protection = _windows_file_security(path)
                destination = path.with_name(f"{path.stem}.expired-{uuid.uuid4().hex}{path.suffix}")
                path.rename(destination)  # On Windows rename fails if the destination exists.
                moved = _storage_stat(destination)
                if (moved is None or not os.path.samestat(original, moved)
                        or protection != _windows_file_security(destination)):
                    raise FlowError("pending OAuth transaction quarantine could not be verified", code=5)
            else:
                path.unlink()
    out("expired OAuth transaction quarantined" if quarantine else "expired OAuth transaction discarded")
    return 0


def cmd_login(args, http_fn=http, browser_fn=webbrowser.open, out=print, now=None):
    root = Path(args.root)
    managed = getattr(args, "managed", False)
    quarantine = getattr(args, "quarantine_expired_pending", False)
    if getattr(args, "discard_expired_pending", False) or quarantine:
        if managed or getattr(args, "manual_url", None):
            raise FlowError("unsupported pending-discard argument", code=5)
        return _discard_expired_pending(root, out, time.time() if now is None else now, quarantine=quarantine)
    # The writer must acquire the lock itself even when invoked outside Spring.
    if managed:
        with _refresh_lock(root):
            return _run_login(root, args, http_fn, browser_fn, out, now)
    return _run_login(root, args, http_fn, browser_fn, out, now)


def _run_login(root, args, http_fn, browser_fn, out, now):
    managed = getattr(args, "managed", False)
    started_at = time.time() if now is None else now
    if getattr(args, "manual_url", None):
        if managed:
            raise FlowError("unsupported managed login argument", code=5)
        return _manual_exchange(args, http_fn, out, started_at)
    if managed and args.no_browser:
        raise FlowError("unsupported managed login argument", code=5)
    if not 0 < args.wait <= LOGIN_PENDING_TTL_SECONDS:
        raise FlowError("OAuth listener wait is out of range", code=5)
    if _storage_stat(pending_file(root)) is not None:
        raise FlowError("an existing OAuth transaction needs operator attention", code=5)
    jwt = _require_login_validation()
    prior = _login_prior(root)
    client_id = prior["client_id"] if prior is not None else args.client_id
    if ((client_id is not None and not _issued_client(client_id))
            or (prior is not None and args.client_id not in (None, client_id))):
        raise FlowError("existing client registration did not match", code=5)
    callback = {}

    class Handler(httpd.BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                callback.update(_callback_fields(self.path, pending))
            except ValueError:
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Authorization response received. Return to the application to check the result.")

        def log_message(self, *args):
            pass

    try:
        srv = httpd.HTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        raise FlowError("OAuth loopback listener could not start", code=8) from None
    srv.timeout = 0.5
    saved_pending = False
    keep_pending = False
    try:
        with srv:
            authz = build_authorize_url(root, srv.server_address[1], client_id=client_id)
            pending = {"schemaVersion": "awx.chatgpt-oauth-pending.v1", "state": authz["state"],
                       "code_verifier": authz["verifier"], "nonce": authz["nonce"],
                       "redirect_uri": authz["redirect_uri"], "client_id": client_id or DYNAMIC_CLIENT_ID,
                       "issued_at": started_at}
            # Managed login owns a live child and keeps the transaction in memory.
            # An interrupted child cannot leave a file blocking subsequent requests.
            if not managed:
                with _refresh_lock(root):
                    if _storage_stat(pending_file(root)) is not None:
                        raise FlowError("an existing OAuth transaction needs operator attention", code=5)
                    save_pending(root, pending)
                    saved_pending = True
            try:
                _receive_login_callback(srv, args, authz, browser_fn, out, callback)
            except FlowError as failure:
                keep_pending = failure.reason_code == "login_timeout"
                raise
        return _complete_login(root, args, pending, callback, prior, jwt, http_fn, out, time.time() if now is None else now)
    finally:
        if saved_pending and not keep_pending:
            with _refresh_lock(root):
                try:
                    owned = load_pending(root) == pending
                except FlowError:
                    owned = False
                if owned:
                    clear_pending(root)


def _model_catalog_state(root, creds):
    catalog = models_file(root)
    if not catalog.exists():
        return "missing", None
    try:
        doc = json.loads(catalog.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeError):
        return "invalid", None
    except OSError:
        return "unreadable", None
    if (not isinstance(doc, dict) or doc.get("schemaVersion") != "awx.chatgpt-oauth-models.v1"
            or doc.get("status") != "synced" or not isinstance(doc.get("models"), list)
            or not all(isinstance(row, str) and row for row in doc["models"])):
        return "invalid", None
    count = len(doc["models"])
    fingerprint = account_fingerprint(creds)
    recorded = doc.get("catalog_account_fingerprint")
    state = ("account_mismatch" if fingerprint and recorded and fingerprint != recorded
             else "unknown" if not (fingerprint and recorded)
             else "ready" if doc["models"] else "empty")
    return state, count


def _connection_status_from_files(root, now, buffer_seconds):
    """Local metadata only; cannot assert Java owner or requested-model admission."""
    if not cred_file(root).exists():
        return build_connection_status({"credentialState": "missing"}), 0
    try:
        creds = load_credentials(root)
    except UnicodeError:
        return build_connection_status({"credentialState": "invalid"}), 2
    except FlowError as error:
        return build_connection_status({"credentialState": "unreadable"}), error.code
    if not isinstance(creds, dict):
        return build_connection_status({"credentialState": "invalid"}), 2
    expiry = creds.get("expires_at")
    try:
        numeric_expiry = type(expiry) in (int, float) and math.isfinite(expiry)
    except OverflowError:
        numeric_expiry = False
    valid = (creds.get("schemaVersion") == "awx.chatgpt-oauth.v1"
             and creds.get("token_type") == "Bearer"
             and isinstance(creds.get("access_token"), str) and bool(creds["access_token"])
             and numeric_expiry)
    observation = {"credentialState": "present" if valid else "invalid"}
    if numeric_expiry:
        remaining = expiry - now
        observation["accessState"] = ("fresh" if remaining > buffer_seconds else
                                       "refresh_due" if remaining > 0 else "expired")
    scope = creds.get("scope")
    if isinstance(scope, str):
        observation["directScopeState"] = "granted" if "chatgpt.tokens.use.direct" in scope.split() else "missing"
    catalog_state, catalog_count = _model_catalog_state(root, creds)
    observation["catalogState"] = catalog_state
    if catalog_count is not None:
        observation["catalogCount"] = catalog_count
    return build_connection_status(observation), 0


def cmd_store_stamp(args, out=print):
    """Private launcher IPC. Observe metadata without opening credential contents."""
    try:
        info = _storage_stat(cred_file(Path(args.root)))
    except OSError:
        return 1
    if info is None:
        out("missing")
        return 0
    if info.st_ino <= 0:
        return 1
    encoded = json.dumps(_storage_identity(info), separators=(",", ":")).encode("ascii")
    out("v1:" + hashlib.sha256(encoded).hexdigest())
    return 0


def cmd_status(args, out=print, now=None):
    now = time.time() if now is None else now
    root = Path(args.root)
    if getattr(args, "json_output", False):
        snapshot, code = _connection_status_from_files(root, now, getattr(args, "buffer", REFRESH_BUFFER_SECONDS))
        try:
            _require_login_validation()
            snapshot["loginValidationAvailable"] = True
        except FlowError:
            snapshot["loginValidationAvailable"] = False
        out(json.dumps(snapshot, ensure_ascii=False, sort_keys=True))
        return code
    path = cred_file(root)
    if not path.exists():
        out(f"credentials: absent ({path})")
        out("status: not_configured")
        return 0
    creds = load_credentials(root)
    remaining = int(creds.get("expires_at", 0) - now)
    fingerprint = account_fingerprint(creds)
    models = models_file(root)
    model_count = None
    catalog_fp = catalog_at = None
    if models.exists():
        try:
            mdoc = json.loads(models.read_text(encoding="utf-8"))
            model_count = len(mdoc.get("models", []))
            catalog_fp = mdoc.get("catalog_account_fingerprint")
            catalog_at = mdoc.get("catalog_fetched_at") or mdoc.get("syncedAtUtc")
        except Exception:
            model_count = None
    match = ("unknown" if not (fingerprint and catalog_fp)
             else "yes" if fingerprint == catalog_fp else "no")
    out(f"credentials: present ({path})")
    out(f"  client_id: {creds.get('client_id')}")
    out(f"  access_token: {mask(creds.get('access_token'))}")
    out(f"  refresh_token: {'present' if creds.get('refresh_token') else 'absent'}")
    out(f"  expires_at: {kst(creds.get('expires_at', 0))} (remaining {remaining}s)")
    out(f"  scope: {creds.get('scope')}")
    out(f"  account_fingerprint: {fingerprint or 'unknown'}")
    out(f"  models_cached: {model_count if model_count is not None else 'not_synced'}")
    out(f"  catalog_fetched_at: {catalog_at or 'absent'}")
    out(f"  catalog_account_fingerprint: {catalog_fp or 'absent'}")
    out(f"  catalog_account_match: {match}")
    out(f"status: {'valid' if remaining > 0 else 'expired'}")
    return 0


def cmd_refresh(args, http_fn=http, out=print, now=None):
    now = time.time() if now is None else now
    root = Path(args.root)
    creds = _refresh(root, load_credentials(root), http_fn, now)
    out("refresh OK")
    out(f"  access_token: {mask(creds['access_token'])}")
    out(f"  expires_at: {kst(creds['expires_at'])}")
    return 0


def cmd_get_token(args, http_fn=http, out=print, now=None):
    now = time.time() if now is None else now
    creds = valid_token(Path(args.root), http_fn, now, args.buffer)
    out(creds["access_token"])  # sole raw-token channel (contract for tooling)
    return 0


def cmd_watch_token(args, http_fn=http, out=print, now=None,
                    sleep_fn=time.sleep):
    """Token watchdog: silent pre-expiry renewal so Java's direct file read
    (`expires_at - now > refresh_buffer`) always sees a fresh access_token.
    lead = max(--lead, --buffer): default 600s renews ~10 min before expiry."""
    root = Path(args.root)
    lead = max(int(getattr(args, "lead", 0) or 0), int(args.buffer))
    interval = max(1, int(getattr(args, "interval", 60) or 60))
    max_runs = int(getattr(args, "max_runs", 0) or 0)
    runs, failures = 0, 0
    out(f"watch: lead={lead}s interval={interval}s "
        f"max_runs={max_runs or 'unbounded'} (Ctrl+C to stop)")
    while True:
        runs += 1
        t = time.time() if now is None else now
        try:
            creds = load_credentials(root)
            remaining = int(creds.get("expires_at", 0) - t)
            if remaining <= lead:
                creds = _refresh(root, creds, http_fn, t)
                out(f"watch: refreshed (was {remaining}s) "
                    f"-> expires_at {kst(creds['expires_at'])} "
                    f"access_token={mask(creds['access_token'])}")
            else:
                out(f"watch: ok remaining={remaining}s lead={lead}s")
            failures = 0
        except FlowError as e:
            if e.code == 2:
                raise  # no credentials at all: nothing to watch
            if not e.retryable:
                out(f"watch: refresh stopped reason={e.reason_code}")
                raise
            failures += 1
            out(f"watch: refresh failed ({failures}/3): {scrub(str(e))}")
            if failures >= 3:
                raise FlowError(
                    "watch: 3 consecutive refresh failures", code=3)
        if getattr(args, "once", False) or (max_runs and runs >= max_runs):
            return 0
        try:
            sleep_fn(interval)
        except KeyboardInterrupt:
            out("watch: stopped")
            return 0


def _sync_models_timeout(value):
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        raise FlowError("sync-models timeout is out of range", code=5) from None
    if not math.isfinite(timeout) or timeout <= 0:
        raise FlowError("sync-models timeout is out of range", code=5)
    return timeout


def cmd_sync_models(args, http_fn=http, out=print, now=None):
    now = time.time() if now is None else now
    root = Path(args.root)
    timeout = _sync_models_timeout(getattr(args, "timeout", SYNC_MODELS_TIMEOUT_SECONDS))
    if getattr(args, "if_stale", False):
        try:
            cached_creds = load_credentials(root)
        except (FlowError, UnicodeError):
            cached_creds = None
        if isinstance(cached_creds, dict):
            catalog_state, catalog_count = _model_catalog_state(root, cached_creds)
            if catalog_state == "ready":
                out(f"sync-models SKIP: catalog ready ({catalog_count} models)")
                return 0
    creds = valid_token(root, http_fn, now, args.buffer)
    return _sync_model_catalog(root, creds, http_fn, out, timeout=timeout)


def _sync_model_catalog(root, creds, http_fn, out, timeout=SYNC_MODELS_TIMEOUT_SECONDS):
    timeout = _sync_models_timeout(timeout)
    mf = models_file(root)
    st, _, body = http_fn("GET", f"{API_BASE}/models",
                          headers={"Authorization": f"Bearer {creds['access_token']}"},
                          timeout=timeout)
    if st != 200 or not isinstance(body, dict):
        reason = {401: "unauthorized", 403: "forbidden", 429: "rate_limited"}.get(st, "provider_error")
        raise FlowError(f"GET /v1/models HTTP {st}: "
                        f"{scrub(body, secret_values=[creds.get(k) for k in SECRET_KEYS])}", code=5,
                        http_status=st, reason_code=reason,
                        retryable=reason not in {"unauthorized", "forbidden", "rate_limited"})
    # OAuth path returns models[] (not data[] like the API-key shape).
    rows = body.get("models", body.get("data", []))
    if not isinstance(rows, list):
        raise FlowError("unexpected model catalog shape", code=5)
    slugs = [m.get("slug") or m.get("id") for m in rows if isinstance(m, dict)]
    fetched = datetime.now(timezone.utc).isoformat()
    doc = {"schemaVersion": "awx.chatgpt-oauth-models.v1",
           "status": "synced",
           "syncedAtUtc": fetched,
           "catalog_fetched_at": fetched,
           "catalog_account_fingerprint": account_fingerprint(creds),
           "count": len(slugs),
           "models": slugs}
    _atomic_write_json(mf, doc)
    out(f"sync-models OK: {len(slugs)} models -> {mf}")
    out(f"  first: {slugs[:8]}")
    return 0


def cmd_test_smoke(args, http_fn=http, stream_fn=post_stream, out=print, now=None):
    now = time.time() if now is None else now
    root = Path(args.root)
    creds = valid_token(root, http_fn, now, args.buffer)
    payload = {"model": args.model,
               "input": [{"role": "user",
                          "content": [{"type": "input_text", "text": args.prompt}]}],
               "store": False, "stream": True}
    st, _, chunks = stream_fn(f"{API_BASE}/responses",
                              {"Authorization": f"Bearer {creds['access_token']}",
                               "Accept": "text/event-stream"},
                              payload, timeout=180)
    evs = list(sse_events(chunks))
    types = [e for e, _ in evs]
    text_parts = []
    for e, d in evs:
        if e != "response.output_text.delta":
            continue
        try:
            text_parts.append(json.loads(d).get("delta", ""))
        except Exception:
            pass
    text = "".join(text_parts)
    usage, terminal = {}, types[-1] if types else None
    for e, d in evs:
        if e in ("response.completed", "response.incomplete", "response.failed"):
            try:
                usage = (json.loads(d).get("response") or {}).get("usage") or {}
            except Exception:
                usage = {}
    completed = "response.completed" in types
    doc = {"schemaVersion": "awx.chatgpt-oauth-smoke.v1",
           "status": "pass" if completed else "fail",
           "ranAtUtc": datetime.now(timezone.utc).isoformat(),
           "model": args.model, "httpStatus": st,
           "eventCount": len(evs), "eventTypesSeen": sorted(set(types)),
           "completed": completed, "terminalType": terminal,
           "usage": usage, "outputTextChars": len(text),
           "outputTextPreview": text[:80]}
    sf = smoke_file(root)
    handoff_dir(root).mkdir(parents=True, exist_ok=True)
    sf.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    out(f"test-smoke {'PASS' if completed else 'FAIL'}: HTTP {st} "
        f"events={len(evs)} completed={completed} terminal={terminal}")
    out(f"  usage={usage} text_chars={len(text)} -> {sf}")
    return 0 if completed else 4


def build_parser():
    p = argparse.ArgumentParser(prog="chatgpt_oauth_flow.py")
    p.add_argument("--root", default=str(default_root()),
                   help="project root (default: repo root; env CHATGPT_OAUTH_ROOT)")
    p.add_argument("--buffer", type=int,
                   default=int(os.environ.get(
                       "CHATGPT_OAUTH_REFRESH_BUFFER", REFRESH_BUFFER_SECONDS)),
                   help="refresh when token expires within N seconds")
    sub = p.add_subparsers(dest="cmd", required=True)
    lp = sub.add_parser("login")
    lp.add_argument("--port", type=int,
                    default=int(os.environ.get(
                        "CHATGPT_OAUTH_PORT", DEFAULT_PORT)))
    lp.add_argument("--wait", type=int, default=LOGIN_WAIT_SECONDS)
    lp.add_argument("--client-id", default=None,
                    help="re-use an issued client_id (skips dynamic registration)")
    lp.add_argument("--no-browser", action="store_true")
    lp.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    pending_action = lp.add_mutually_exclusive_group()
    pending_action.add_argument("--discard-expired-pending", action="store_true",
                    help="discard a recognized expired pending login; preserves saved credentials")
    pending_action.add_argument("--quarantine-expired-pending", action="store_true",
                    help="quarantine a recognized expired Windows pending login without changing its ACL")
    lp.add_argument("--sync-models", action="store_true",
                    help="sync the signed-in account's model catalog after browser login")
    lp.add_argument("--manual-url", default=None,
                    help="skip the listener: paste the browser address-bar "
                         "callback URL (code+state) to finish a pending login")
    lp.set_defaults(fn=cmd_login)
    sp = sub.add_parser("status")
    sp.add_argument("--json", action="store_true", dest="json_output",
                    help="allowlisted metadata only; owner/admission remain unknown")
    sp.set_defaults(fn=cmd_status)
    sub.add_parser("store-stamp").set_defaults(fn=cmd_store_stamp)
    sub.add_parser("refresh").set_defaults(fn=cmd_refresh)
    sub.add_parser("get-token").set_defaults(fn=cmd_get_token)
    wp = sub.add_parser("watch-token")
    wp.add_argument("--interval", type=int, default=60,
                    help="seconds between credential checks (default 60)")
    wp.add_argument("--lead", type=int, default=600,
                    help="refresh when remaining <= N seconds (default 600; "
                         "effective value is max(--lead, --buffer))")
    wp.add_argument("--max-runs", type=int, default=0,
                    help="stop after N cycles (0 = run until interrupted)")
    wp.add_argument("--once", action="store_true",
                    help="single check cycle, then exit")
    wp.set_defaults(fn=cmd_watch_token)
    smp = sub.add_parser("sync-models")
    smp.add_argument("--timeout", type=float, default=SYNC_MODELS_TIMEOUT_SECONDS,
                     help="bound each model-catalog HTTP request to N seconds (default 10)")
    smp.add_argument("--if-stale", action="store_true",
                     help="reuse a valid non-empty catalog bound to the same account fingerprint; "
                          "refresh only when it is missing, corrupt or mismatched")
    smp.set_defaults(fn=cmd_sync_models)
    sp = sub.add_parser("test-smoke")
    sp.add_argument("--model", default="gpt-5")
    sp.add_argument("--prompt", default="Reply with the word OK only.")
    sp.set_defaults(fn=cmd_test_smoke)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except FlowError as e:
        print(f"ERROR exit={e.code}: {scrub(str(e))}", file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
