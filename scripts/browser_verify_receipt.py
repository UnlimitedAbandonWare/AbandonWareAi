#!/usr/bin/env python3
"""Record observed browser checks and validate contract-bound browser receipts."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import SplitResult, unquote, urlsplit
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_V1 = "awx.browser-verify-receipt.v1"
SCHEMA = "awx.browser-verify-receipt.v2"
RECEIPTS = Path("var/browser-verify-receipts")
PROFILES = Path("var/vibe-browser-profiles")
SURFACE_CONFIG = ROOT / "configs" / "browser-developer-surfaces.json"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
ALLOWED_ORIGINS = {"https://abandonwareai.kro.kr"}
CLIENTS = (
    "codex-desktop", "antigravity-desktop", "playwright-persistent", "codex-chrome",
    "playwright-cdp", "vibe-browser-session",
)
AUTH_MODES = (
    "REUSE_VALID", "REAUTH_REQUIRED", "ANONYMOUS_LOOPBACK", "PROTO_OPEN_OBSERVE",
    "SESSION_UNVERIFIED", "AUTH_HOLD",
)
EXPLICIT_SESSION_MODES = ("persistent-profile", "storage-state", "cdp")
SESSION_MODES = (*EXPLICIT_SESSION_MODES, "anonymous")
DESKTOP_AGENTS = {"codex-desktop": "codex", "antigravity-desktop": "agy"}
BLOCKERS = (
    "extension_unavailable", "origin_not_in_allowlist", "iab_auth_missing",
    "profile_locked", "browser_unavailable",
)
SAFE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}\Z")
DEVICE_NAME = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])\Z", re.I)
CHECK_LABEL = re.compile(r"[\w][\w .-]{0,119}\Z")
CREDENTIAL_KEY = re.compile(
    r"(?i)^(?:.*(?:token|password|passwd|secret|cookie|credential|api[-_]?key|signature)"
    r"|auth(?:orization)?|session(?:[-_]?id)?|sig|key|code)$"
)
CREDENTIAL_VALUE = re.compile(
    r"(?i)\b(?:bearer|basic)\s+|\b(?:sk-|gh[pousr]_|github_pat_)[\w-]+"
    r"|\beyJ[\w-]+\.[\w-]+\.[\w-]+|\b[A-Za-z0-9_-]{32,}\b"
)
REDACTED = "[redacted]"


def safe_name(value: str) -> str:
    if (not SAFE_NAME.fullmatch(value) or DEVICE_NAME.fullmatch(value)
            or CREDENTIAL_VALUE.search(value)):
        raise ValueError("invalid-identifier")
    return value


def parse_browser_url(value: str, *, loopback_only: bool = False) -> SplitResult:
    if any(char.isspace() or ord(char) < 32 or char == "\\" for char in value):
        raise ValueError("invalid-url")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError("invalid-url") from None
    if (url.scheme not in ("http", "https") or not url.hostname
            or url.username is not None or url.password is not None or port == 0):
        raise ValueError("invalid-or-credential-bearing-url")
    if url.hostname not in LOOPBACK and (loopback_only or url_origin(url) not in ALLOWED_ORIGINS):
        raise ValueError("origin-not-allowed")
    return url


def url_origin(url: SplitResult) -> str:
    host = "[::1]" if url.hostname == "::1" else url.hostname
    default_port = 443 if url.scheme == "https" else 80
    suffix = f":{url.port}" if url.port not in (None, default_port) else ""
    return f"{url.scheme}://{host}{suffix}"


def credential_path(path: str) -> bool:
    return any(
        CREDENTIAL_KEY.fullmatch(part.split("=", 1)[0]) or CREDENTIAL_VALUE.search(part)
        for part in unquote(path).split("/")
    )


def receipt_url(url: SplitResult) -> str:
    path = url.path or "/"
    if credential_path(path):
        path = "/[redacted]"
    return url_origin(url) + path


def local_smoke_url(value: str) -> str:
    url = parse_browser_url(value, loopback_only=True)
    query_keys = re.split(r"[&;]", unquote(url.query))
    if (credential_path(url.path) or credential_path(url.fragment)
            or CREDENTIAL_VALUE.search(unquote(url.query))
            or any(CREDENTIAL_KEY.fullmatch(item.split("=", 1)[0]) for item in query_keys)):
        raise ValueError("credential-bearing-url")
    return value


def check_label(label: str) -> str:
    if (not CHECK_LABEL.fullmatch(label) or CREDENTIAL_VALUE.search(label)):
        return REDACTED
    return label


def _workspace_file_metadata(root: Path, name: str, *, suffixes: tuple[str, ...], label: str) -> dict:
    try:
        path = (root / name).resolve(strict=True)
        relative = path.relative_to(root.resolve())
    except (OSError, ValueError, RuntimeError):
        raise ValueError("invalid-" + label + "-path") from None
    if (path.suffix.lower() not in suffixes
            or not all(CHECK_LABEL.fullmatch(piece) for piece in relative.parts)
            or credential_path(relative.as_posix()) or not path.is_file()):
        raise ValueError("invalid-" + label + "-path")
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    return {"path": relative.as_posix(), "sha256": digest}


def screenshot_metadata(root: Path, name: str) -> dict:
    return _workspace_file_metadata(root, name, suffixes=(".png", ".jpg", ".jpeg", ".webp"), label="screenshot")


def artifact_metadata(root: Path, name: str) -> dict:
    return _workspace_file_metadata(root, name, suffixes=(".json",), label="artifact")


def surface_contract_version() -> int:
    try:
        data = json.loads(SURFACE_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 1
    return data.get("contractVersion") if type(data.get("contractVersion")) is int else 1


def surface_contracts() -> dict:
    try:
        data = json.loads(SURFACE_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = data.get("surfaces")
    return rows if isinstance(rows, dict) else {}


def surface_for_path(path: str) -> str | None:
    matches = []
    for surface_id, row in surface_contracts().items():
        if path in (row.get("paths") or []):
            matches.append(surface_id)
    return matches[0] if len(matches) == 1 else None


def receipt_directory(root: Path) -> Path:
    directory = root.resolve() / RECEIPTS
    if directory.resolve() != directory:
        raise ValueError("invalid-receipt-directory")
    return directory


def write_receipt(root: Path, row: dict) -> Path:
    directory = receipt_directory(root)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (safe_name(row["runId"]) + ".json")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory, suffix=".tmp", delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(row, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return RECEIPTS / path.name


def record(root: Path, args: argparse.Namespace) -> dict:
    url = parse_browser_url(args.url)
    run_id = safe_name(args.run_id) if args.run_id else "browser-" + uuid4().hex[:16]
    final_path = args.final_path or url.path or "/"
    if args.surface is not None:
        validate_surface = safe_name(args.surface)
        if validate_surface not in surface_contracts():
            raise ValueError("surface-unknown")
    contract_version = args.contract_version
    if contract_version is None and args.surface is not None:
        contract_version = surface_contract_version()
    row = {
        "schema": SCHEMA,
        "runId": run_id,
        "recordedUtc": datetime.now(timezone.utc).isoformat(),
        "url": receipt_url(url),
        "client": args.client,
        "authMode": args.auth_mode,
        "elevated": False,
        "checks": [check_label(label) for label in args.check],
        "httpStatus": args.http_status,
        "consoleErrors": args.console_errors,
        "pageErrors": args.page_errors,
        "restartPersistenceVerified": args.restart_persistence_verified,
        "surface": args.surface,
        "contractVersion": contract_version,
        "sessionMode": args.session_mode,
        "channel": args.channel,
        "profileReused": bool(args.profile_reused),
        "finalPath": final_path,
        "originMatched": bool(args.origin_matched),
    }
    if args.artifact is not None:
        row["artifact"] = artifact_metadata(root, args.artifact)
    if args.screenshot is not None:
        row["screenshot"] = screenshot_metadata(root, args.screenshot)
    path = write_receipt(root, row)
    return {"verdict": "RECORDED", "runId": run_id, "receipt": path.as_posix()}


def missing_checks(row: dict, url: SplitResult) -> list[str]:
    checks = row.get("checks")
    reasons = []
    if type(row.get("httpStatus")) is not int or row["httpStatus"] != 200:
        reasons.append("http-status-not-200")
    if any(type(row.get(field)) is not int or row[field] != 0
           for field in ("consoleErrors", "pageErrors")):
        reasons.append("browser-errors-or-counts-missing")
    if not isinstance(checks, list) or not any(
        isinstance(label, str) and check_label(label) != REDACTED for label in checks
    ):
        reasons.append("functional-check-missing")
    if row.get("authMode") == "ANONYMOUS_LOOPBACK" and url.hostname not in LOOPBACK:
        reasons.append("anonymous-outside-loopback")
    return reasons


def _validate_v1(root: Path, row: dict, path: Path, expected: str | None, *,
                 strict_contract: bool) -> dict:
    try:
        url = parse_browser_url(row["url"])
        if row["url"] != receipt_url(url) or (expected and row["url"] != expected):
            return {"verdict": "FAIL", "reasons": ["receipt-url-mismatch"], "schemaVersion": "v1"}
        if "screenshot" in row and row["screenshot"] != screenshot_metadata(
            root, row["screenshot"]["path"]
        ):
            return {"verdict": "FAIL", "reasons": ["screenshot-mismatch"], "schemaVersion": "v1"}
    except (KeyError, TypeError, ValueError, OSError):
        return {"verdict": "FAIL", "reasons": ["invalid-receipt"], "schemaVersion": "v1"}
    if strict_contract:
        return {"verdict": "FAIL", "runId": path.stem,
                "reasons": ["v1-receipt-contract-unverifiable"], "schemaVersion": "v1"}
    if row["authMode"] == "REAUTH_REQUIRED":
        return {"verdict": "REAUTH_REQUIRED", "runId": path.stem,
                "reasons": ["authentication-expired"], "schemaVersion": "v1"}
    reasons = missing_checks(row, url)
    return {"verdict": "FAIL" if reasons else "PASS", "runId": path.stem,
            "reasons": reasons, "schemaVersion": "v1"}


def _parse_receipt_time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _validate_v2_contract(root: Path, row: dict, url: SplitResult, *,
                          expected_surface: str | None, max_age_sec: float | None,
                          require_restart_persistence: bool,
                          allow_channels: list[str] | None) -> list[str]:
    reasons: list[str] = []
    contracts = surface_contracts()
    surface = row.get("surface")
    contract = contracts.get(surface) if isinstance(surface, str) else None
    if not isinstance(surface, str) or not surface:
        reasons.append("surface-missing")
    elif contract is None:
        reasons.append("surface-unknown")
    if expected_surface and surface != expected_surface:
        reasons.append("surface-mismatch")

    if type(row.get("contractVersion")) is not int or row.get("contractVersion") < 1:
        reasons.append("contract-version-missing")
    if row.get("sessionMode") not in SESSION_MODES:
        reasons.append("session-mode-invalid")
    if row.get("channel") not in ("chrome", "msedge"):
        reasons.append("channel-missing")
    elif row.get("channel") != "chrome" and row.get("channel") not in (allow_channels or []):
        reasons.append("channel-not-chrome")
    if type(row.get("profileReused")) is not bool:
        reasons.append("profile-reused-missing")
    if row.get("originMatched") is not True:
        reasons.append("origin-mismatch")
    if type(row.get("finalPath")) is not str or not row.get("finalPath", "").startswith("/"):
        reasons.append("final-path-missing")

    if contract is not None:
        paths = contract.get("paths") or []
        if row.get("finalPath") not in paths:
            reasons.append("final-path-mismatch")
        if (url.path or "/") not in paths:
            reasons.append("receipt-url-surface-mismatch")
        auth = contract.get("auth") or {}
        auth_required = bool(auth.get("required"))
        if row.get("authMode") == "REUSE_VALID":
            if row.get("sessionMode") not in EXPLICIT_SESSION_MODES or row.get("profileReused") is not True:
                reasons.append("reuse-valid-profile-proof-missing")
        elif row.get("authMode") == "PROTO_OPEN_OBSERVE":
            if url.hostname not in LOOPBACK or not auth.get("protoOpenObserveAllowed"):
                reasons.append("proto-open-not-allowed")
        elif auth_required or row.get("authMode") != "ANONYMOUS_LOOPBACK":
            reasons.append("auth-mode-insufficient")
        if auth_required and row.get("authMode") not in ("REUSE_VALID", "PROTO_OPEN_OBSERVE"):
            reasons.append("protected-surface-auth-missing")

    artifact = row.get("artifact")
    if not isinstance(artifact, dict) or not isinstance(artifact.get("path"), str):
        reasons.append("artifact-missing")
    else:
        try:
            if artifact != artifact_metadata(root, artifact["path"]):
                reasons.append("artifact-mismatch")
        except (KeyError, TypeError, ValueError, OSError):
            reasons.append("artifact-mismatch")

    if max_age_sec is not None:
        observed = _parse_receipt_time(row.get("recordedUtc"))
        if observed is None:
            reasons.append("receipt-age-unverified")
        else:
            age = (datetime.now(timezone.utc) - observed).total_seconds()
            if age < -5 or age > max_age_sec:
                reasons.append("receipt-stale")
    if require_restart_persistence and row.get("restartPersistenceVerified") is not True:
        reasons.append("restart-persistence-missing")
    return reasons


def validate(root: Path, run_id: str | None = None, expected_url: str | None = None, *,
             expected_surface: str | None = None, max_age_sec: float | None = None,
             require_restart_persistence: bool = False,
             allow_channels: list[str] | None = None) -> dict:
    directory = receipt_directory(root)
    expected = receipt_url(parse_browser_url(expected_url)) if expected_url else None
    if run_id is not None:
        path = directory / (safe_name(run_id) + ".json")
    else:
        candidates = (p for p in directory.glob("*.json") if not p.is_symlink() and p.is_file())
        path = max(candidates, key=lambda p: (p.stat().st_mtime_ns, p.name), default=None)
    if path is None or not path.exists():
        return {"verdict": "BROWSER_VERIFY_MISSING", "reasons": ["receipt-missing"]}
    if path.resolve() != path or not SAFE_NAME.fullmatch(path.stem):
        return {"verdict": "FAIL", "reasons": ["invalid-receipt-path"]}
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(row, dict) or row.get("runId") != safe_name(path.stem):
            raise ValueError("invalid-receipt")
        if row.get("schema") == SCHEMA_V1:
            if (row.get("client") not in CLIENTS or row.get("authMode") not in AUTH_MODES
                    or row.get("elevated") is not False
                    or type(row.get("restartPersistenceVerified")) is not bool):
                raise ValueError("invalid-receipt")
            strict = bool(expected_surface or max_age_sec is not None or require_restart_persistence)
            return _validate_v1(root, row, path, expected, strict_contract=strict)
        if row.get("schema") != SCHEMA:
            raise ValueError("invalid-receipt")
        if (row.get("client") not in CLIENTS or row.get("authMode") not in AUTH_MODES
                or row.get("elevated") is not False
                or type(row.get("restartPersistenceVerified")) is not bool):
            raise ValueError("invalid-receipt")
        url = parse_browser_url(row["url"])
        if row["url"] != receipt_url(url) or (expected and row["url"] != expected):
            return {"verdict": "FAIL", "reasons": ["receipt-url-mismatch"], "schemaVersion": "v2"}
        if "screenshot" in row and row["screenshot"] != screenshot_metadata(
            root, row["screenshot"]["path"]
        ):
            return {"verdict": "FAIL", "reasons": ["screenshot-mismatch"], "schemaVersion": "v2"}
    except (KeyError, TypeError, ValueError, OSError):
        return {"verdict": "FAIL", "reasons": ["invalid-receipt"]}
    if row["authMode"] == "REAUTH_REQUIRED":
        return {"verdict": "REAUTH_REQUIRED", "runId": path.stem, "reasons": ["authentication-expired"]}
    reasons = missing_checks(row, url)
    reasons.extend(_validate_v2_contract(
        root, row, url,
        expected_surface=expected_surface,
        max_age_sec=max_age_sec,
        require_restart_persistence=require_restart_persistence,
        allow_channels=allow_channels,
    ))
    return {"verdict": "FAIL" if reasons else "PASS", "runId": path.stem,
            "reasons": reasons, "schemaVersion": "v2"}


def handoff_plan(args: argparse.Namespace) -> dict:
    url = parse_browser_url(args.url)
    if credential_path(url.path):
        raise ValueError("credential-bearing-url")
    target = receipt_url(url)
    surface = args.surface or surface_for_path(url.path or "/")
    profile = safe_name(args.profile)
    profile_path = (PROFILES / profile).as_posix()
    sender = DESKTOP_AGENTS[args.from_client]
    recipient = "agy" if sender == "codex" else "codex"
    shot = Path("var") / "browser-verify" / ((surface or profile) + ".png")
    run_id = safe_name(args.task_id) + "-verify"
    command = [
        "python", "-B", "scripts/vibe_browser_session.py", "verify-session",
        "--url", target,
        "--profile", profile,
        "--screenshot", shot.as_posix(),
        "--receipt-run-id", run_id,
        "--verify-persistence",
    ]
    if surface:
        command.extend(["--surface", surface])
    checklist = [
        "Match the task ID, revision, changed files, and last verification evidence.",
        "Use an eligible signed-in browser profile with normal user privileges.",
        "Resolve real reauthentication, new access, or sensitive actions in the official user interface.",
        "Check HTTP 200, surface readiness, console/page error counts, artifact hashes, and restart persistence; validate a fresh v2 receipt.",
    ]
    return {
        "verdict": "PLANNED",
        "fromClient": args.from_client,
        "toClient": next(client for client, agent in DESKTOP_AGENTS.items() if agent == recipient),
        "reason": args.reason,
        "requiresAdmin": False,
        "surface": surface,
        "fallback": {
            "statusCommand": ["python", "-B", "scripts/vibe_browser_session.py", "status"],
            "command": command,
            "profile": profile_path,
            "requiresExistingAuthorization": True,
        },
        "continuation": {
            "signalCommand": [
                "python", "-B", "scripts/orchestra_signal.py", "new", "--continuation",
                "--from", sender, "--to", recipient, "--from-task", safe_name(args.task_id),
                "--kind", "verify-finding",
                "--summary", f"Resume browser verification for {target}",
                "--notes", f"Browser blocker: {args.reason}. Resume in the official Desktop session.",
            ],
            "pasteCommand": ["python", "-B", "scripts/orchestra_paste.py", "--continuation",
                             "--id", "<signal-id>", "--agent", recipient],
            "manualOpen": True,
            "checklist": checklist,
        },
    }


class SafeParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, '{"verdict":"FAIL","reasons":["invalid-arguments"]}\n')


def make_parser() -> argparse.ArgumentParser:
    parser = SafeParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    rec = commands.add_parser("record")
    rec.add_argument("--run-id")
    rec.add_argument("--url", required=True)
    rec.add_argument("--client", choices=CLIENTS, required=True)
    rec.add_argument("--auth-mode", choices=AUTH_MODES, required=True)
    rec.add_argument("--check", action="append", default=[], help="public label for an observed passed check")
    rec.add_argument("--http-status", required=True, type=int, choices=range(100, 600),
                     metavar="100..599")
    rec.add_argument("--console-errors", required=True, type=int)
    rec.add_argument("--page-errors", required=True, type=int)
    rec.add_argument("--screenshot", help="sanitized screenshot inside the workspace")
    rec.add_argument("--artifact", help="browser report JSON inside the workspace")
    rec.add_argument("--surface", help="surface id from configs/browser-developer-surfaces.json")
    rec.add_argument("--contract-version", type=int, default=None)
    rec.add_argument("--session-mode", choices=SESSION_MODES, default=None)
    rec.add_argument("--channel", choices=("chrome", "msedge"), default=None)
    rec.add_argument("--profile-reused", action="store_true")
    rec.add_argument("--final-path")
    rec.add_argument("--origin-matched", action="store_true")
    rec.add_argument("--restart-persistence-verified", action="store_true")
    verify = commands.add_parser("validate")
    verify.add_argument("--run-id")
    verify.add_argument("--url", help="expected origin and route for this receipt")
    verify.add_argument("--surface", help="expected surface id")
    verify.add_argument("--max-age-sec", type=float)
    verify.add_argument("--require-restart-persistence", action="store_true")
    verify.add_argument("--allow-channel", action="append", default=[],
                        choices=("chrome", "msedge"), help="explicitly permitted non-default channel")
    plan = commands.add_parser("handoff-plan")
    plan.add_argument("--from-client", choices=tuple(DESKTOP_AGENTS), required=True)
    plan.add_argument("--reason", choices=BLOCKERS, required=True)
    plan.add_argument("--url", required=True)
    plan.add_argument("--task-id", required=True)
    plan.add_argument("--profile", default="local-dev")
    plan.add_argument("--surface")
    return parser


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    args = make_parser().parse_args(argv)
    try:
        if args.command == "record":
            if min(args.console_errors, args.page_errors) < 0:
                raise ValueError("negative-error-count")
            result = record(root, args)
        elif args.command == "validate":
            result = validate(
                root, args.run_id, args.url,
                expected_surface=args.surface,
                max_age_sec=args.max_age_sec,
                require_restart_persistence=args.require_restart_persistence,
                allow_channels=args.allow_channel,
            )
        else:
            result = handoff_plan(args)
    except ValueError as exc:
        result = {"verdict": "FAIL", "reasons": [str(exc)]}
    except OSError:
        result = {"verdict": "FAIL", "reasons": ["receipt-io-error"]}
    print(json.dumps(result, ensure_ascii=False))
    return {"RECORDED": 0, "PLANNED": 0, "PASS": 0, "BROWSER_VERIFY_MISSING": 1,
            "REAUTH_REQUIRED": 1}.get(result["verdict"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
