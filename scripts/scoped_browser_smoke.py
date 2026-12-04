#!/usr/bin/env python3
"""Layer-aware scoped browser/health smoke target planner.

The planner maps demo-1 execution lanes to the narrowest read-only verification
surface.  It never starts, stops, kills, or restarts a service; ``--probe``
performs one bounded HTTP GET per selected URL and never retries 401/403/429.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Iterable, Sequence

try:
    from browser_verify_receipt import PROFILES, local_smoke_url, safe_name
except ModuleNotFoundError as exc:
    if exc.name != "browser_verify_receipt":
        raise
    from scripts.browser_verify_receipt import PROFILES, local_smoke_url, safe_name

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
SCHEMA = "awx.scoped-browser-smoke.v1"
REGISTRY_PATH = Path("scripts") / "port_reload" / "port_registry.json"
BROWSER_VERIFIER = "scripts/chat_public_browser_verify.mjs"
VIBE_VERIFIER = "scripts/vibe_browser_session.py"
SURFACE_CONFIG_PATH = Path("configs") / "browser-developer-surfaces.json"
PUBLIC_CHAT_URL = "https://abandonwareai.kro.kr/chat"
DEV_CHAT_URL = "http://127.0.0.1:18190/chat"
PYTHON_WORKER_HEALTH_URL = "http://127.0.0.1:18310/healthz"
NEXT_DEFAULT_PORT = 3000
TARGET_LAYERS = ("spring", "spring-static", "next-dev", "python-worker")
LAYER_CHOICES = TARGET_LAYERS
AUTH_HOLD_HTTP = {401, 403, 429}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
FORBIDDEN_NEXT_PORTS = {18180, 18190}
SECRET_RE = re.compile(
    r"(?i)((?:token|key|sig|signature|auth|secret|password)\s*[:=]\s*|\bBearer\s+)[^\s\"',;<>]+"
)
SENSITIVE_PATH_FILE_RE = re.compile(
    r"(?i)(^\.env(?:\.|$)|\.env(?:\.|$)|auth\.json$|credentials|secret|token|\.(?:pem|key|p12|pfx|jks)$)"
)


def load_scoped_reload_router():
    try:
        import scoped_reload_router as module  # type: ignore
        return module
    except ModuleNotFoundError as exc:
        if exc.name != "scoped_reload_router":
            raise
    spec = importlib.util.spec_from_file_location(
        "scoped_reload_router", HERE / "scoped_reload_router.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


RELOAD_ROUTER = load_scoped_reload_router()


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def mask_sensitive(text: str) -> str:
    return SECRET_RE.sub(r"\1<redacted>", text or "")


def compact(text: str, limit: int = 160) -> str:
    value = " ".join(mask_sensitive(text).split())
    return value[: limit - 3] + "..." if len(value) > limit else value


def load_port_registry(root: Path = ROOT) -> dict:
    path = Path(root) / REGISTRY_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"path": REGISTRY_PATH.as_posix(), "schema": None, "services": {}}
    services = {}
    for row in data.get("services", []):
        if isinstance(row, dict) and row.get("id"):
            services[row["id"]] = {
                "ports": row.get("ports", {}),
                "restartPolicy": row.get("restartPolicy", "UNKNOWN"),
                "verified": row.get("verified", "UNKNOWN"),
            }
    return {
        "path": REGISTRY_PATH.as_posix(),
        "schema": data.get("schema"),
        "services": services,
    }


def registry_service(registry: dict, service_id: str) -> dict | None:
    row = (registry.get("services") or {}).get(service_id)
    if not row:
        return None
    return {"id": service_id, **row}


def validate_layer(layer: str) -> str:
    value = str(layer or "").strip()
    if value not in LAYER_CHOICES:
        raise ValueError("unsupported layer: " + (value or "<empty>"))
    return value


def validate_next_port(port: int) -> int:
    value = int(port)
    if value < 1 or value > 65535:
        raise ValueError("next port out of range")
    if value in FORBIDDEN_NEXT_PORTS:
        raise ValueError("next dev port must not reuse Spring port " + str(value))
    return value


def normalize_explicit_layers(values: Iterable[str]) -> list[str]:
    layers: list[str] = []
    for raw in values:
        for piece in str(raw or "").split(","):
            piece = piece.strip()
            if not piece:
                continue
            layer = validate_layer(piece)
            if layer not in layers:
                layers.append(layer)
    return layers


def split_positional_layers(changed_paths: Sequence[str]) -> tuple[list[str], list[str]]:
    paths: list[str] = []
    layers: list[str] = []
    for raw in changed_paths:
        value = str(raw or "").strip()
        if value in TARGET_LAYERS:
            if value not in layers:
                layers.append(value)
        else:
            paths.append(str(raw))
    return paths, layers


def classify_changed_paths(changed_paths: Sequence[str], root: Path) -> tuple[list[dict], dict[str, list[str]], bool]:
    rows: list[dict] = []
    lane_paths: dict[str, list[str]] = {}
    invalid = False
    for raw in changed_paths:
        row = RELOAD_ROUTER.classify_path(raw, root)
        rows.append({
            "input": row.input,
            "path": row.path,
            "status": row.status,
            "lane": row.lane,
            "impact": row.impact,
            "rule": row.rule,
            "decision": row.decision,
            "reason": row.reason,
        })
        invalid = invalid or row.status == "invalid"
        if row.status == "in-scope" and row.lane in TARGET_LAYERS:
            lane_paths.setdefault(row.lane, [])
            if row.path not in lane_paths[row.lane]:
                lane_paths[row.lane].append(row.path)
    return rows, lane_paths, invalid


def load_surface_registry(root: Path = ROOT) -> dict:
    path = Path(root) / SURFACE_CONFIG_PATH
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if data.get("schema") != "awx.browser-developer-surfaces.v1" or not isinstance(data.get("surfaces"), dict):
        raise ValueError("invalid browser surface registry")
    return data


def surface_row(root: Path, surface: str) -> tuple[str, dict, dict]:
    value = str(surface or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,48}", value):
        raise ValueError("invalid surface id")
    registry = load_surface_registry(root)
    row = registry["surfaces"].get(value)
    if not isinstance(row, dict):
        raise ValueError("unknown surface: " + value)
    return value, row, registry


def surface_base_url(registry: dict, target_name: str) -> str:
    base = str(registry.get("defaultLoopbackBaseUrl") or "http://127.0.0.1:18180").rstrip("/")
    if target_name == "dev" and base.endswith(":18180"):
        base = base[:-5] + "18190"
    return base


def surface_target(surface: str, *, root: Path = ROOT, target_name: str = "main") -> dict:
    surface_id, row, registry = surface_row(root, surface)
    url = surface_base_url(registry, target_name) + (row.get("paths") or ["/"])[0]
    run_id = "scoped-" + safe_name(surface_id)
    profile = row.get("profile") or surface_id
    out = "var/browser-verify/{}-scoped.json".format(safe_name(surface_id))
    shot = "var/browser-verify/{}-scoped.png".format(safe_name(surface_id))
    command = [
        "python", "-B", VIBE_VERIFIER, "verify-session",
        "--url", url,
        "--surface", surface_id,
        "--profile", profile,
        "--out", out,
        "--screenshot", shot,
        "--receipt-run-id", run_id,
        "--verify-persistence",
    ]
    return {
        "id": "developer-surface:{}".format(surface_id),
        "lane": "developer-surface",
        "kind": "browser",
        "url": url,
        "surface": surface_id,
        "contractVersion": registry.get("contractVersion", 1),
        "expectedStatus": 200,
        "serviceId": "meta-display-spring" if target_name == "main" else "spring-dev",
        "registryService": None,
        "verifier": VIBE_VERIFIER,
        "command": command,
        "browserCommand": command,
        "probeEligible": True,
        "browserEligible": True,
        "mutatesPort": False,
        "requiresAdmin": False,
        "selection": "declarative-developer-surface",
        "reason": "Developer surfaces use vibe_browser_session.py with the declarative selector/readiness contract; /chat remains chat_public_browser_verify scoped",
        "alternates": [],
    }


def browser_command(url: str, lane: str, target: str) -> list[str]:
    out = "var/chat-browser-verify/scoped-browser-smoke-{}-{}.json".format(
        lane.replace("_", "-"), target)
    return [
        "node", BROWSER_VERIFIER,
        "--url", url,
        "--out", out,
    ]


def devwatch_alternate() -> dict:
    return {
        "id": "spring-static:devwatch-state",
        "lane": "spring-static",
        "kind": "devwatch-check",
        "owner": "scripts/dev_reload_watch.ps1",
        "statePath": "var/dev-reload/watch.state.json",
        "logPath": "var/dev-reload/dev-reload.log",
        "expected": "active watcher state plus static -> served lane evidence",
        "probeEligible": False,
        "mutatesPort": False,
    }


def spring_static_target(registry: dict, static_mode: str = "auto") -> dict:
    devwatch = devwatch_alternate()
    http_target = {
        "id": "spring-static:dev-chat",
        "lane": "spring-static",
        "kind": "browser",
        "url": DEV_CHAT_URL,
        "expectedStatus": 200,
        "serviceId": "spring-dev",
        "registryService": None,
        "verifier": BROWSER_VERIFIER,
        "command": browser_command(DEV_CHAT_URL, "spring-static", "dev"),
        "probeEligible": True,
        "mutatesPort": False,
        "selection": "dev-chat-primary",
        "reason": "spring-static assets are checked on the isolated dev /chat surface; DevWatch state is the non-HTTP fallback check",
        "alternates": [devwatch],
    }
    if static_mode != "devwatch":
        return http_target
    primary = dict(devwatch)
    primary.update({
        "serviceId": "spring-dev",
        "registryService": None,
        "verifier": "scripts/dev_reload_watch.ps1",
        "command": [],
        "selection": "devwatch-primary",
        "reason": "DevWatch static-sync evidence is the requested primary check; use --static-mode dev-chat for the HTTP probe target",
        "alternates": [{
            "id": http_target["id"],
            "lane": http_target["lane"],
            "kind": http_target["kind"],
            "url": http_target["url"],
            "expectedStatus": http_target["expectedStatus"],
            "probeEligible": True,
            "mutatesPort": False,
        }],
    })
    return primary


def spring_target(registry: dict, target_name: str) -> dict:
    url = PUBLIC_CHAT_URL if target_name == "main" else DEV_CHAT_URL
    service_id = "meta-display-spring" if target_name == "main" else "spring-dev"
    return {
        "id": "spring:{}-chat".format(target_name),
        "lane": "spring",
        "kind": "browser",
        "url": url,
        "expectedStatus": 200,
        "serviceId": service_id,
        "registryService": registry_service(registry, "meta-display-spring") if target_name == "main" else None,
        "verifier": BROWSER_VERIFIER,
        "command": browser_command(url, "spring", target_name),
        "probeEligible": True,
        "mutatesPort": False,
        "selection": "central-chat-public-browser-verify" if target_name == "main" else "dev-chat-public-browser-verify",
        "reason": "Spring changes use the central chat_public_browser_verify.mjs /chat target for the selected runtime",
        "alternates": [],
    }


def is_ops_preview_path(path: str) -> bool:
    folded = path.replace("\\", "/").lower()
    return folded.startswith("frontend/src/app/ops-preview/") or folded == "frontend/src/app/ops-preview"


def choose_next_routes(paths: Sequence[str], override: str) -> list[str]:
    if override in ("chat", "ops-preview"):
        return [override]
    ops = any(is_ops_preview_path(path) for path in paths)
    non_ops = any(not is_ops_preview_path(path) for path in paths)
    routes: list[str] = []
    if non_ops or not ops:
        routes.append("chat")
    if ops:
        routes.append("ops-preview")
    return routes


def next_targets(paths: Sequence[str], port: int, route_override: str) -> list[dict]:
    port = validate_next_port(port)
    rows = []
    for route in choose_next_routes(paths, route_override):
        url = "http://127.0.0.1:{}/{}".format(port, route)
        rows.append({
            "id": "next-dev:{}".format(route),
            "lane": "next-dev",
            "kind": "browser",
            "url": url,
            "expectedStatus": 200,
            "serviceId": "next-dev-frontend",
            "registryService": None,
            "verifier": "frontend/test/hmr-smoke.test.mjs" if route == "ops-preview" else "next-dev-browser",
            "command": [],
            "probeEligible": True,
            "mutatesPort": False,
            "route": "/" + route,
            "selection": "changed-route" if route_override == "auto" else "explicit-route",
            "reason": "Next dev HMR smoke uses the owned loopback Next dev server; Spring is not restarted",
            "alternates": [],
        })
    return rows


def python_worker_target(registry: dict) -> dict:
    return {
        "id": "python-worker:rationale-healthz",
        "lane": "python-worker",
        "kind": "health",
        "url": PYTHON_WORKER_HEALTH_URL,
        "expectedStatus": 200,
        "serviceId": "rationale-hub",
        "registryService": registry_service(registry, "rationale-hub"),
        "verifier": "scripts/python_worker_ctl.py",
        "command": [
            "python", "-B", "scripts/python_worker_ctl.py", "health",
            "--url", PYTHON_WORKER_HEALTH_URL,
        ],
        "probeEligible": True,
        "mutatesPort": False,
        "selection": "worker-healthz",
        "reason": "python-worker changes are verified only through the isolated worker /healthz endpoint",
        "alternates": [],
    }


def local_dev_target(url: str, profile: str) -> dict:
    url = local_smoke_url(url)
    profile_path = (PROFILES / safe_name(profile)).as_posix()
    verifier = "scripts/codex_browser_agent.js"
    return {
        "id": "local-dev:url-smoke",
        "lane": "local-dev",
        "kind": "browser",
        "url": url,
        "expectedStatus": 200,
        "verifier": verifier,
        "command": ["node", verifier, "--url-smoke", url, "--user-data-dir", profile_path],
        "probeEligible": False,
        "mutatesPort": False,
        "requiresAdmin": False,
        "selection": "explicit-dev-url",
        "reason": "Run the browser command and check the changed UI using a dedicated profile",
        "alternates": [],
    }


def select_targets(lane_paths: dict[str, list[str]], explicit_layers: Sequence[str], *,
                   registry: dict, target_name: str, next_port: int,
                   next_route: str, static_mode: str) -> list[dict]:
    lanes: dict[str, list[str]] = {lane: list(paths) for lane, paths in lane_paths.items()}
    for lane in explicit_layers:
        lanes.setdefault(lane, [])
    targets: list[dict] = []
    for lane in TARGET_LAYERS:
        if lane not in lanes:
            continue
        paths = lanes[lane]
        if lane == "spring":
            targets.append(spring_target(registry, target_name))
        elif lane == "spring-static":
            targets.append(spring_static_target(registry, static_mode))
        elif lane == "next-dev":
            targets.extend(next_targets(paths, next_port, next_route))
        elif lane == "python-worker":
            targets.append(python_worker_target(registry))
    return targets


def referenced_registry_services(registry: dict, targets: Sequence[dict]) -> dict:
    referenced = {}
    for target in targets:
        row = target.get("registryService")
        if row and row.get("id"):
            referenced[row["id"]] = {key: value for key, value in row.items() if key != "id"}
    return referenced


def build_plan(changed_paths: Sequence[str] = (), *, layers: Sequence[str] = (),
               target_name: str = "main", root: Path = ROOT, dry_run: bool = True,
               next_port: int = NEXT_DEFAULT_PORT, next_route: str = "auto",
               static_mode: str = "auto", dev_url: str | None = None,
               profile: str | None = None, surface: str | None = None,
               execution_mode: str | None = None) -> dict:
    if target_name not in ("main", "dev"):
        raise ValueError("target_name must be 'main' or 'dev'")
    if next_route not in ("auto", "chat", "ops-preview"):
        raise ValueError("next_route must be auto, chat, or ops-preview")
    if static_mode not in ("auto", "dev-chat", "devwatch"):
        raise ValueError("static_mode must be auto, dev-chat, or devwatch")
    if profile is not None and dev_url is None:
        raise ValueError("--profile requires --dev-url")
    dev_target = None
    if dev_url is not None:
        dev_target = local_dev_target(dev_url, "local-dev" if profile is None else profile)
    root = Path(root).resolve()
    surface_verification_target = None
    if surface is not None:
        surface_verification_target = surface_target(surface, root=root, target_name=target_name)
    registry = load_port_registry(root)
    path_inputs, positional_layers = split_positional_layers(changed_paths)
    explicit_layers = normalize_explicit_layers([*positional_layers, *layers])
    rows, lane_paths, invalid = classify_changed_paths(path_inputs, root)
    if invalid:
        targets = []
        scope_status = "input-path-blocked"
    else:
        targets = select_targets(
            lane_paths, explicit_layers, registry=registry, target_name=target_name,
            next_port=next_port, next_route=next_route, static_mode=static_mode)
        if dev_target is not None:
            targets.append(dev_target)
        if surface_verification_target is not None:
            targets.append(surface_verification_target)
        if changed_paths or explicit_layers or dev_target is not None or surface_verification_target is not None:
            scope_status = "declared" if targets else "no-scoped-target"
        else:
            scope_status = "undeclared"
    lanes = []
    for lane in TARGET_LAYERS:
        if lane in lane_paths or lane in explicit_layers:
            lanes.append(lane)
    if dev_target is not None and not invalid:
        lanes.append(dev_target["lane"])
    if surface_verification_target is not None and not invalid:
        lanes.append(surface_verification_target["lane"])
    return {
        "schema": SCHEMA,
        "generatedUtc": utc_now(),
        "mode": execution_mode or ("dry-run" if dry_run else "probe"),
        "dryRun": bool(dry_run),
        "target": target_name,
        "scopeStatus": scope_status,
        "inputs": {
            "paths": list(path_inputs),
            "layers": list(explicit_layers),
            "positionalLayers": list(positional_layers),
            "nextPort": validate_next_port(next_port),
            "nextRoute": next_route,
            "staticMode": static_mode,
            "surface": surface,
        },
        "classification": rows,
        "lanes": lanes,
        "targets": targets,
        "probeResults": [],
        "verdict": "PLANNED",
        "safety": {
            "readOnly": True,
            "mutatesPorts": False,
            "processControl": "none",
            "neverRestartServiceIds": ["meta-display-spring", "caddy-https"],
            "neverRestartPorts": [18180, 443],
            "authHoldNoRetryStatuses": sorted(AUTH_HOLD_HTTP),
        },
        "portRegistry": {
            "path": registry.get("path"),
            "schema": registry.get("schema"),
            "referencedServices": referenced_registry_services(registry, targets),
        },
        "counts": {
            "inputs": len(rows),
            "invalidInputs": sum(1 for row in rows if row["status"] == "invalid"),
            "lanes": len(lanes),
            "targets": len(targets),
            "httpTargets": sum(1 for row in targets if row.get("probeEligible")),
        },
    }


def response_status(response) -> int:
    return int(getattr(response, "status", response.getcode()))


def probe_http(target: dict, *, timeout: float = 2.5, opener: Callable | None = None) -> dict:
    opener = urllib.request.urlopen if opener is None else opener
    url = str(target.get("url") or "")
    expected = int(target.get("expectedStatus") or 200)
    result = {
        "id": target.get("id"),
        "lane": target.get("lane"),
        "kind": target.get("kind"),
        "url": url,
        "expectedStatus": expected,
        "status": None,
        "ok": False,
        "verdict": "FAIL",
        "attempts": 0,
        "elapsedMs": None,
        "bodyBytes": 0,
        "bodySha256": None,
        "contentType": None,
        "errorKind": None,
        "error": None,
    }
    if not url:
        result["errorKind"] = "missing-url"
        result["error"] = "missing-url"
        return result
    request = urllib.request.Request(url, headers={
        "User-Agent": "scoped-browser-smoke/1.0",
        "Cache-Control": "no-cache",
    })
    started = time.monotonic()
    body = b""
    try:
        result["attempts"] = 1
        with opener(request, timeout=timeout) as response:  # noqa: S310 - planner-fixed URLs
            result["status"] = response_status(response)
            headers = getattr(response, "headers", None)
            if headers is not None:
                result["contentType"] = headers.get("content-type")
            body = response.read(8192)
    except urllib.error.HTTPError as exc:
        result["status"] = int(exc.code)
        try:
            body = exc.read(8192)
        except OSError:
            body = b""
    except (socket.timeout, TimeoutError) as exc:
        result["errorKind"] = "timeout"
        result["error"] = type(exc).__name__
    except ssl.SSLError as exc:
        result["errorKind"] = "tls_error"
        result["error"] = compact(str(exc))
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        reason_text = str(reason).lower()
        if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in reason_text:
            result["errorKind"] = "timeout"
        else:
            result["errorKind"] = "connect_error"
        result["error"] = compact(str(reason))
    except Exception as exc:  # noqa: BLE001 - probe adapter boundary
        result["errorKind"] = "probe_error"
        result["error"] = type(exc).__name__
    result["elapsedMs"] = int((time.monotonic() - started) * 1000)
    result["bodyBytes"] = len(body)
    if body:
        result["bodySha256"] = hashlib.sha256(body).hexdigest()
    if result["status"] == expected:
        result["ok"] = True
        result["verdict"] = "PASS"
    elif result["status"] in AUTH_HOLD_HTTP:
        result["verdict"] = "AUTH_HOLD"
        result["errorKind"] = "auth_hold"
    elif result["errorKind"] is None:
        result["errorKind"] = "http_status"
    return result


def probe_targets(plan: dict, *, timeout: float = 2.5, opener: Callable | None = None) -> list[dict]:
    results = []
    for target in plan.get("targets", []):
        if not target.get("probeEligible"):
            results.append({
                "id": target.get("id"),
                "lane": target.get("lane"),
                "kind": target.get("kind"),
                "verdict": "SKIPPED",
                "reason": "not-an-http-target",
                "attempts": 0,
            })
            continue
        results.append(probe_http(target, timeout=timeout, opener=opener))
    return results


def run_browser_target(target: dict, *, timeout: float = 90.0, runner: Callable | None = None) -> dict:
    result = {
        "id": target.get("id"),
        "lane": target.get("lane"),
        "kind": target.get("kind"),
        "surface": target.get("surface"),
        "verdict": "FAIL",
        "attempts": 0,
        "exitCode": None,
        "errorKind": None,
        "error": None,
    }
    command = list(target.get("browserCommand") or target.get("command") or [])
    if not target.get("browserEligible") or not command:
        result["verdict"] = "SKIPPED"
        result["errorKind"] = "not-a-browser-target"
        return result
    runner = subprocess.run if runner is None else runner
    try:
        result["attempts"] = 1
        proc = runner(command, cwd=str(ROOT), capture_output=True, text=True,
                      encoding="utf-8", errors="replace", timeout=timeout)
        result["exitCode"] = proc.returncode
        lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
        payload = None
        for line in reversed(lines[-3:]):
            try:
                payload = json.loads(line)
                break
            except ValueError:
                continue
        result["authState"] = payload.get("authState") if isinstance(payload, dict) else None
        result["surfaceContract"] = payload.get("surface") if isinstance(payload, dict) else None
        receipt = payload.get("receipt") if isinstance(payload, dict) else None
        receipt_required = "--receipt-run-id" in command
        if isinstance(receipt, dict):
            receipt_ok = (
                (receipt.get("record") or {}).get("verdict") in ("RECORDED", "PASS")
                and (receipt.get("validation") or {}).get("verdict") == "PASS"
            )
        else:
            receipt_ok = not receipt_required
        if proc.returncode == 0 and isinstance(payload, dict) and payload.get("verdict") == "PASS" and receipt_ok:
            result["verdict"] = "PASS"
        elif proc.returncode == 0 and isinstance(payload, dict) and payload.get("verdict") == "PASS" and not receipt_ok:
            result["errorKind"] = "receipt-validation-failed"
            result["error"] = "receipt validation failed or missing"
        else:
            result["errorKind"] = "browser-verifier-failed"
            err = (proc.stderr or "").strip() or (lines[-1] if lines else "")
            result["error"] = compact(err) if err else None
    except subprocess.TimeoutExpired:
        result["errorKind"] = "timeout"
        result["error"] = "TimeoutExpired"
    except (OSError, ValueError) as exc:
        result["errorKind"] = "launch-error"
        result["error"] = type(exc).__name__
    return result


def run_browser_targets(plan: dict, *, timeout: float = 90.0, runner: Callable | None = None) -> list[dict]:
    return [run_browser_target(target, timeout=timeout, runner=runner)
            for target in plan.get("targets", [])]


def apply_browser_results(plan: dict, results: Sequence[dict]) -> dict:
    plan["browserResults"] = list(results)
    browser_results = [row for row in results if row.get("verdict") != "SKIPPED"]
    if not plan.get("targets"):
        plan["verdict"] = "NO_TARGET"
    elif not browser_results:
        plan["verdict"] = "NO_BROWSER_TARGET"
    elif all(row.get("verdict") == "PASS" for row in browser_results):
        plan["verdict"] = "PASS"
    else:
        plan["verdict"] = "FAIL"
    plan["counts"]["browsered"] = len(browser_results)
    plan["counts"]["browserPassed"] = sum(1 for row in browser_results if row.get("verdict") == "PASS")
    return plan


def apply_probe_results(plan: dict, results: Sequence[dict]) -> dict:
    plan["probeResults"] = list(results)
    http_results = [row for row in results if row.get("verdict") != "SKIPPED"]
    if not plan.get("targets"):
        plan["verdict"] = "NO_TARGET"
    elif not http_results:
        plan["verdict"] = "NO_HTTP_TARGET"
    elif all(row.get("ok") is True for row in http_results):
        plan["verdict"] = "PASS"
    else:
        plan["verdict"] = "FAIL"
    plan["counts"]["probed"] = len(http_results)
    plan["counts"]["probePassed"] = sum(1 for row in http_results if row.get("ok") is True)
    plan["counts"]["probeAuthHold"] = sum(1 for row in http_results if row.get("verdict") == "AUTH_HOLD")
    return plan


def read_path_file(path: str) -> list[str]:
    name = Path(path).name
    if SENSITIVE_PATH_FILE_RE.search(name):
        raise ValueError("path-file-disallowed-sensitive-name")
    rows = []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        value = line.strip()
        if value and not value.startswith("#"):
            rows.append(value)
    return rows


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plan or read-only probe the exact scoped browser/health target for changed demo-1 layers.")
    parser.add_argument("paths", nargs="*", help="changed repo-relative paths")
    parser.add_argument("--path-file", action="append", default=[],
                        help="UTF-8 newline-delimited changed-path file; repeatable")
    parser.add_argument("--layer", action="append", default=[],
                        help="explicit layer (%s); comma-separated values accepted" % ",".join(LAYER_CHOICES))
    parser.add_argument("--target", dest="target_name", choices=("main", "dev"), default="main",
                        help="Spring browser verification runtime (default: main)")
    parser.add_argument("--next-port", type=int, default=NEXT_DEFAULT_PORT,
                        help="loopback Next dev port (default: 3000; 18180/18190 rejected)")
    parser.add_argument("--next-route", choices=("auto", "chat", "ops-preview"), default="auto",
                        help="Next route selection (default: auto from changed paths)")
    parser.add_argument("--static-mode", choices=("auto", "dev-chat", "devwatch"), default="auto",
                        help="spring-static primary check selection (devwatch is non-HTTP)")
    parser.add_argument("--dev-url", help="loopback URL for a local homepage or dashboard")
    parser.add_argument("--profile", help="dedicated local profile name (default: local-dev)")
    parser.add_argument("--surface", help="developer surface id from configs/browser-developer-surfaces.json")
    parser.add_argument("--timeout", type=float, default=2.5,
                        help="single HTTP probe timeout seconds (default: 2.5)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="plan only; this is also the default")
    mode.add_argument("--probe", action="store_true", help="perform one safe read-only HTTP GET per target")
    mode.add_argument("--browser", action="store_true", help="execute planned bounded browser verifier commands")
    parser.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.timeout < 0.2 or args.timeout > 30:
        parser.error("--timeout must be between 0.2 and 30 seconds")
    try:
        validate_next_port(args.next_port)
        normalize_explicit_layers(args.layer)
    except ValueError as exc:
        parser.error(str(exc))
    return args


def main(argv: Sequence[str] | None = None, *, opener: Callable | None = None) -> int:
    args = parse_args(argv)
    paths = list(args.paths)
    for path_file in args.path_file:
        try:
            paths.extend(read_path_file(path_file))
        except OSError as exc:
            print(json.dumps({"schema": SCHEMA, "verdict": "ERROR", "error": "path-file-unreadable:" + type(exc).__name__}))
            return 2
        except ValueError as exc:
            print(json.dumps({"schema": SCHEMA, "verdict": "ERROR", "error": str(exc)}))
            return 2
    probe_mode = bool(args.probe)
    browser_mode = bool(args.browser)
    try:
        plan = build_plan(
            paths,
            layers=args.layer,
            target_name=args.target_name,
            root=Path(args.root),
            dry_run=not (probe_mode or browser_mode),
            next_port=args.next_port,
            next_route=args.next_route,
            static_mode=args.static_mode,
            dev_url=args.dev_url,
            profile=args.profile,
            surface=args.surface,
            execution_mode="browser" if browser_mode else ("probe" if probe_mode else "dry-run"),
        )
    except ValueError as exc:
        print(json.dumps({"schema": SCHEMA, "verdict": "ERROR", "error": str(exc)}))
        return 2
    if probe_mode:
        results = probe_targets(plan, timeout=args.timeout, opener=opener)
        plan = apply_probe_results(plan, results)
    if browser_mode:
        results = run_browser_targets(plan)
        plan = apply_browser_results(plan, results)
    print(json.dumps(plan, ensure_ascii=False, indent=1))
    if plan["scopeStatus"] == "input-path-blocked":
        return 2
    if probe_mode or browser_mode:
        return 0 if plan["verdict"] == "PASS" else 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
