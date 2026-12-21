#!/usr/bin/env python3
"""tool_capability_registry.py — single live-probing capability registry for demo-1.

Exports ``probe_all()``, ``resolve(capability, scope=None)`` and
``select_best(capability, scope=None)``. Every candidate is a dict with the
exact keys: id, transport, operations, allowed_scope, configured,
probe_status, observed_at, expires_at, reason_code, evidence_ref,
est_latency_ms, est_token_overhead.

Static config presence (binary on PATH, env var present, file exists) is
tracked separately from live execution probes (``--probe``): without a live
probe ``probe_status`` stays ``not_probed`` while ``configured`` still reports
the static finding. Live results are cached for ``ttl_seconds``.

probe_status is one of: available, not_configured, not_probed, unavailable,
auth_failed, rate_limited.

Secret hygiene: credential and kill-switch env vars are checked only via
``os.environ.__contains__``; values are never read, stored, or printed.
Negative live probes can use a spec-local ``failure_cooldown_seconds`` cache
floor so rate-limit/auth/unavailable outcomes are not retried inside the
cooldown window.

CLI:
  python -B scripts/tool_capability_registry.py [--probe] [--json]
      [--ttl N] [--capability NAME] [--scope S] [--select-best]
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request

SCHEMA = "awx.tool-capability-registry.v1"
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TTL_SECONDS = 300
PROBE_TIMEOUT_SECONDS = 10
HTTP_TIMEOUT_SECONDS = 2
HEALTH_URL = "http://127.0.0.1:18181/actuator/health"
ALLOWLIST_PATH = Path.home() / ".gemini" / "antigravity" / "browserAllowlist.txt"
CODEX_CONFIG = Path.home() / ".codex" / "config.toml"
GLM_KEY_ENV = "AI_GATEWAY_API_KEY"
GLM_READINESS_FLAGS = ("AGENT_SUBAGENT_GLM_ENABLED", "GLM_EXTERNAL_READY")
OLLAMA_VERSION_URLS = (
    "http://127.0.0.1:11434/api/version",
    "http://127.0.0.1:11435/api/version",
)
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

PROBE_STATUSES = ("available", "not_configured", "not_probed",
                  "unavailable", "auth_failed", "rate_limited")

_ACCESS_TOKENS = {"read-only", "read", "readonly", "edit", "write"}
_LOCAL_TOKENS = {"localhost", "local", "loopback", "127.0.0.1", "::1"}
_PUBLIC_TOKENS = {"public", "public-domain", "internet"}
_STATUS_RANK = {"available": 0, "not_probed": 1, "unavailable": 2,
                "rate_limited": 3, "auth_failed": 4, "not_configured": 5}

# Candidate specs: static declarations only; probes fill the rest.
_SPECS = [
    {"id": "git", "capabilities": ("vcs",), "transport": "cli",
     "operations": ["status", "diff", "log", "show"],
     "allowed_scope": ["read-only", "edit"], "est_latency_ms": 50,
     "est_token_overhead": 60, "probe": {"kind": "cli_version", "binary": "git"}},
    {"id": "gh", "capabilities": ("github", "vcs"), "transport": "cli",
     "operations": ["pr", "issue", "repo", "auth"],
     "allowed_scope": ["read-only", "edit"], "est_latency_ms": 120,
     "est_token_overhead": 100, "probe": {"kind": "gh_auth", "binary": "gh"}},
    {"id": "rg", "capabilities": ("search_local",), "transport": "cli",
     "operations": ["search", "files"],
     "allowed_scope": ["read-only"], "est_latency_ms": 60,
     "est_token_overhead": 90, "probe": {"kind": "cli_version", "binary": "rg"}},
    {"id": "node", "capabilities": ("script_exec", "browser_verify"), "transport": "cli",
     "operations": ["exec", "run-script"],
     "allowed_scope": ["edit"], "est_latency_ms": 140,
     "est_token_overhead": 110, "probe": {"kind": "cli_version", "binary": "node"}},
    {"id": "npm", "capabilities": ("package_ops",), "transport": "cli",
     "operations": ["install", "run", "exec"],
     "allowed_scope": ["edit"], "est_latency_ms": 300,
     "est_token_overhead": 150, "probe": {"kind": "cli_version", "binary": "npm"}},
    {"id": "python", "capabilities": ("script_exec", "search_local"), "transport": "cli",
     "operations": ["exec", "test", "lint"],
     "allowed_scope": ["edit"], "est_latency_ms": 90,
     "est_token_overhead": 80, "probe": {"kind": "cli_version", "binary": "python"}},
    {"id": "powershell", "capabilities": ("script_exec",), "transport": "cli",
     "operations": ["exec", "script"],
     "allowed_scope": ["edit"], "est_latency_ms": 360,
     "est_token_overhead": 220,
     "probe": {"kind": "cli_version", "binary": "powershell",
               "args": ["-NoProfile", "-NonInteractive", "-Command",
                        "$PSVersionTable.PSVersion.ToString()"]}},
    {"id": "codex", "capabilities": ("agent_cli",), "transport": "cli",
     "operations": ["exec", "chat"],
     "allowed_scope": ["edit"], "est_latency_ms": 500,
     "est_token_overhead": 200, "probe": {"kind": "cli_version", "binary": "codex"}},
    {"id": "gpt-6.2-sol", "capabilities": ("architecture_judge", "read_audit"),
     "transport": "cli",
     "operations": ["judge", "review", "exec"],
     "allowed_scope": ["edit"], "est_latency_ms": 90000,
     "est_token_overhead": 1800,
     "probe": {"kind": "cli_version", "binary": "codex",
               "extra_files": ["$HOME/.codex/config.toml"]}},
    {"id": "grok", "capabilities": ("agent_cli", "read_audit", "code_edit", "grok_cli"),
     "transport": "cli",
     "operations": ["exec", "review", "edit"],
     "allowed_scope": ["read-only", "edit"], "est_latency_ms": 30000,
     "est_token_overhead": 700, "failure_cooldown_seconds": 120,
     "probe": {"kind": "cli_version", "binary": "grok"}},
    {"id": "codex_sol", "capabilities": ("architecture_judge", "read_audit", "code_edit"),
     "transport": "mcp",
     "operations": ["sol_review", "sol_review_batch", "sol_fix",
                    "sol_status", "sol_wait", "sol_wait_all"],
     "allowed_scope": ["read-only", "edit"], "est_latency_ms": 120000,
     "est_token_overhead": 1600, "failure_cooldown_seconds": 300,
     "probe": {"kind": "codex_sol_mcp", "needle": "codex_sol"}},
    {"id": "glm_agent", "capabilities": ("architecture_judge", "read_audit"),
     "transport": "mcp",
     "operations": ["glm_delegate_task", "glm_review_change",
                    "glm_consensus_check", "glm_agent_status"],
     "allowed_scope": ["read-only"], "est_latency_ms": 8000,
     "est_token_overhead": 900, "failure_cooldown_seconds": 600,
     "probe": {"kind": "glm_agent_mcp", "needle": "glm_agent"}},
    {"id": "ollama", "capabilities": ("local_llm", "read_audit", "ollama_local"),
     "transport": "cli",
     "operations": ["generate", "embed", "version"],
     "allowed_scope": ["read-only"], "est_latency_ms": 2500,
     "est_token_overhead": 250, "failure_cooldown_seconds": 120,
     "probe": {"kind": "ollama_local", "binary": "ollama",
               "urls": list(OLLAMA_VERSION_URLS)}},
    {"id": "devin", "capabilities": ("agent_cli",), "transport": "cli",
     "operations": ["exec", "dispatch"],
     "allowed_scope": ["edit"], "est_latency_ms": 500,
     "est_token_overhead": 200, "probe": {"kind": "cli_version", "binary": "devin"}},
    {"id": "swe-2-1-max", "capabilities": ("code_edit", "read_audit", "architecture_judge", "web_research"),
     "transport": "cli",
     "operations": ["edit", "review", "research"],
     "allowed_scope": ["edit"], "est_latency_ms": 300000,
     "est_token_overhead": 2400, "probe": {"kind": "cli_version", "binary": "devin"}},
    {"id": "swe-2-max", "capabilities": ("code_edit", "read_audit", "architecture_judge"),
     "transport": "cli",
     "operations": ["edit", "review"],
     "allowed_scope": ["edit"], "est_latency_ms": 320000,
     "est_token_overhead": 2400, "probe": {"kind": "cli_version", "binary": "devin"}},
    {"id": "swe-2-flash-max", "capabilities": ("code_edit", "read_audit"),
     "transport": "cli",
     "operations": ["edit", "review"],
     "allowed_scope": ["edit"], "est_latency_ms": 180000,
     "est_token_overhead": 1200, "probe": {"kind": "cli_version", "binary": "devin"}},
    {"id": "exa_api", "capabilities": ("search_web", "search_docs"), "transport": "env",
     "operations": ["web-search"],
     "allowed_scope": ["read-only"], "est_latency_ms": 1300,
     "est_token_overhead": 450, "probe": {"kind": "env_presence", "env": "EXA_API_KEY"}},
    {"id": "exa_mcp", "capabilities": ("search_web", "search_docs"), "transport": "mcp",
     "operations": ["web-search", "fetch"],
     "allowed_scope": ["read-only"], "est_latency_ms": 1000,
     "est_token_overhead": 420, "probe": {"kind": "mcp_named", "needle": "exa"}},
    {"id": "gemini_google_search", "capabilities": ("search_web",), "transport": "env",
     "operations": ["google-search"],
     "allowed_scope": ["read-only"], "est_latency_ms": 1200,
     "est_token_overhead": 380,
     "probe": {"kind": "env_presence", "env": "GEMINI_API_KEY"}},
    {"id": "openaiDeveloperDocs", "capabilities": ("search_docs", "search_web"),
     "transport": "mcp",
     "operations": ["docs-search", "docs-fetch"],
     "allowed_scope": ["read-only"], "est_latency_ms": 650,
     "est_token_overhead": 260,
     "probe": {"kind": "mcp_named", "needle": "openai"}},
    {"id": "deepwiki", "capabilities": ("search_docs",), "transport": "mcp",
     "operations": ["repo-wiki", "ask"],
     "allowed_scope": ["read-only"], "est_latency_ms": 800,
     "est_token_overhead": 320, "probe": {"kind": "mcp_named", "needle": "deepwiki"}},
    {"id": "codex_safe_search", "capabilities": ("search_local",), "transport": "file",
     "operations": ["repo-search", "slice"],
     "allowed_scope": ["read-only"], "est_latency_ms": 80,
     "est_token_overhead": 120,
     "probe": {"kind": "file_present", "relpath": "scripts/codex_safe_search.py"}},
    {"id": "codex_git_inspect", "capabilities": ("search_local",), "transport": "file",
     "operations": ["git-inspect"],
     "allowed_scope": ["read-only"], "est_latency_ms": 120,
     "est_token_overhead": 140,
     "probe": {"kind": "file_present", "relpath": "scripts/codex_git_inspect.py"}},
    {"id": "playwright", "capabilities": ("browser_verify", "ui_inspect"),
     "transport": "file",
     "operations": ["open", "click", "screenshot", "dom"],
     "allowed_scope": ["read-only", "localhost", "public-domain"],
     "est_latency_ms": 2200, "est_token_overhead": 350,
     "probe": {"kind": "playwright"}},
    {"id": "antigravity_browser", "capabilities": ("browser_verify", "ui_inspect"),
     "transport": "file",
     "operations": ["open", "click", "screenshot"],
     "allowed_scope": ["read-only", "localhost"],
     "est_latency_ms": 4500, "est_token_overhead": 700,
     "probe": {"kind": "allowlist_browser"}},
    {"id": "computer_use", "capabilities": ("browser_verify", "ui_inspect"),
     "transport": "desktop",
     "operations": ["desktop-automation"],
     "allowed_scope": ["edit"], "est_latency_ms": 7000,
     "est_token_overhead": 1400, "probe": {"kind": "computer_use"}},
    {"id": "local_actuator_health", "capabilities": ("health_check",),
     "transport": "http",
     "operations": ["health"],
     "allowed_scope": ["read-only", "localhost"], "est_latency_ms": 30,
     "est_token_overhead": 20,
     "probe": {"kind": "http_health", "url": HEALTH_URL}},
]


def _iso(epoch: float) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _default_deps() -> dict:
    return {
        "which": shutil.which,
        "environ": os.environ,
        "root": REPO_ROOT,
        "home": Path.home(),
        "runner": subprocess.run,
        "fetch": _http_get_status,
        "localappdata": os.environ.get("LOCALAPPDATA"),
        "platform": sys.platform,
        "clock": time.time,
    }


def _run_cli(deps: dict, argv: list, timeout: int = PROBE_TIMEOUT_SECONDS):
    """Run argv with a bounded timeout; return (returncode, None) or (None, reason)."""
    try:
        proc = deps["runner"](
            argv, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0)
        return proc.returncode, None
    except subprocess.TimeoutExpired:
        return None, "deadline"
    except FileNotFoundError:
        return None, "binary_missing"
    except (OSError, TypeError, ValueError):
        return None, "launch_failed"


def _cli_argv(which_path: str, args: list) -> list:
    """Build an executable argv for a ``which()`` hit, routing .ps1/.cmd shims."""
    suffix = Path(which_path).suffix.lower()
    if suffix == ".ps1":
        return ["powershell", "-NoProfile", "-NonInteractive", "-File",
                which_path] + list(args)
    if suffix in (".cmd", ".bat"):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", which_path] + list(args)
    return [which_path] + list(args)


def _expand(path_template: str, deps: dict) -> Path:
    p = str(path_template)
    if p.startswith("$HOME"):
        return Path(deps["home"]) / p[5:].lstrip("/\\")
    return Path(deps["root"]) / p


def _http_get_status(url: str, timeout: float):
    """GET a URL without proxies; return (http_status|None, reason|None)."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, method="GET")
        with opener.open(req, timeout=timeout) as resp:
            resp.read(65536)
            return int(resp.status), None
    except urllib.error.HTTPError as err:
        code = int(err.code)
        err.close()
        return code, None
    except urllib.error.URLError as err:
        reason = getattr(err, "reason", None)
        return None, "deadline" if isinstance(
            reason, (TimeoutError, socket.timeout)) else "connection_failed"
    except (TimeoutError, socket.timeout):
        return None, "deadline"
    except OSError:
        return None, "connection_failed"


def _parse_codex_mcp_servers(deps: dict):
    """Return a sanitized [mcp_servers] table from ~/.codex/config.toml.

    Only server names, ``enabled`` flags, and the two non-secret GLM readiness
    booleans are retained. Command, url, key, token, and other env values are
    never copied into the returned structure or emitted in evidence.
    """
    path = Path(deps["home"]) / ".codex" / "config.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    raw_servers = data.get("mcp_servers", data.get("mcpServers", {}))
    if not isinstance(raw_servers, dict):
        return {}
    servers = {}
    for name, raw_spec in raw_servers.items():
        spec = raw_spec if isinstance(raw_spec, dict) else {}
        clean = {}
        if "enabled" in spec:
            clean["enabled"] = spec.get("enabled")
        raw_env = spec.get("env") if isinstance(spec.get("env"), dict) else {}
        env = {flag: raw_env.get(flag) for flag in GLM_READINESS_FLAGS
               if flag in raw_env}
        if env:
            clean["env"] = env
        servers[str(name)] = clean
    return servers


def _parse_codex_mcp_names(deps: dict):
    """Return sorted [mcp_servers] names from ~/.codex/config.toml, or None."""
    servers = _parse_codex_mcp_servers(deps)
    if servers is None:
        return None
    return sorted(str(k) for k in servers)


def _flag_enabled(value) -> bool:
    """TOML enabled flag semantics: absent means enabled."""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def _truthy(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _mcp_server_lookup(deps: dict, needle: str):
    """Return (state, name, spec); never emits endpoint or env values."""
    servers = _parse_codex_mcp_servers(deps)
    if servers is None:
        return "config_missing", None, {}
    wanted = str(needle).lower()
    items = [(str(name), spec if isinstance(spec, dict) else {})
             for name, spec in servers.items()]
    for name, spec in items:
        if name.lower() == wanted:
            return "present", name, spec
    for name, spec in items:
        if wanted in name.lower():
            return "present", name, spec
    return "absent", None, {}


def _codex_sol_bridge_paths(deps: dict):
    home = Path(deps["home"])
    root = Path(deps["root"])
    return (home / "grokbot-tools" / "codex-sol" / "codex_sol_mcp.py",
            root / "scripts" / "agy_codex_sol.py")


def _read_allowlist_entries(path: Path) -> list:
    try:
        lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        s = ln.lstrip("\ufeff").strip()
        if s and not s.startswith("#"):
            out.append(s.lower())
    return out


def _entry_host(entry: str) -> str:
    if "://" in entry:
        try:
            return (urllib.parse.urlsplit(entry).hostname or "").lower()
        except (ValueError, TypeError):
            return ""
    raw = entry.split("/")[0].strip().lower()
    if raw in ("::1", "[::1]") or raw.startswith("[::1]:"):
        return "::1"
    if raw.startswith("[") and "]" in raw:
        return raw[1:raw.index("]")]
    return raw.split(":")[0]


# --- static configuration checks (presence only, never a live probe) ---------

def _configured(spec: dict, deps: dict):
    """Return (configured, reason_code, evidence_ref) for a spec."""
    probe = spec["probe"]
    kind = probe["kind"]
    if kind in ("cli_version", "gh_auth"):
        hit = deps["which"](probe["binary"])
        ok = hit is not None
        if ok and probe.get("extra_files"):
            missing = [p for p in probe["extra_files"]
                       if not _expand(p, deps).is_file()]
            if missing:
                return False, "required_file_missing", \
                    "is_file(%s)=False" % missing[0]
        return ok, ("binary_present" if ok else "binary_missing"), \
            "shutil.which(%s)=%s" % (probe["binary"], hit or "None")
    if kind == "env_presence":
        ok = deps["environ"].__contains__(probe["env"])  # presence only!
        return ok, ("env_present" if ok else "env_absent"), \
            "os.environ.__contains__('%s')=%s" % (probe["env"], ok)
    if kind == "mcp_named":
        names = _parse_codex_mcp_names(deps)
        if names is None:
            return False, "config_toml_missing", \
                "tomllib(%s)=unreadable" % str(CODEX_CONFIG)
        ok = any(probe["needle"] in n.lower() for n in names)
        return ok, ("mcp_server_listed" if ok else "mcp_server_absent"), \
            "mcp_servers~'%s'=%s" % (probe["needle"], ok)
    if kind == "codex_sol_mcp":
        state, _name, spec = _mcp_server_lookup(deps, probe["needle"])
        server_ok = state == "present" and _flag_enabled(spec.get("enabled"))
        bridge, status_script = _codex_sol_bridge_paths(deps)
        bridge_ok = bridge.is_file() and status_script.is_file()
        ok = server_ok or bridge_ok
        if ok:
            reason = "mcp_server_listed" if server_ok else "bridge_present"
        elif state == "present":
            reason = "mcp_server_disabled"
        elif state == "config_missing":
            reason = "config_toml_missing"
        else:
            reason = "mcp_server_absent"
        evidence = ("mcp_servers~'%s'=%s,codexSolBridge=%s,agyStatusScript=%s"
                    % (probe["needle"], server_ok, bridge.is_file(),
                       status_script.is_file()))
        return ok, reason, evidence
    if kind == "glm_agent_mcp":
        state, _name, spec = _mcp_server_lookup(deps, probe["needle"])
        if state == "config_missing":
            return False, "config_toml_missing", \
                "tomllib(%s)=unreadable" % str(CODEX_CONFIG)
        if state != "present":
            return False, "mcp_server_absent", \
                "mcp_servers~'%s'=False" % probe["needle"]
        if not _flag_enabled(spec.get("enabled")):
            return False, "mcp_server_disabled", \
                "mcp_servers~'%s'=disabled" % probe["needle"]
        return True, "mcp_server_listed", \
            "mcp_servers~'%s'=True" % probe["needle"]
    if kind == "ollama_local":
        hit = deps["which"](probe["binary"])
        ok = hit is not None
        return ok, ("binary_present" if ok else "binary_missing"), \
            "shutil.which(%s)=%s" % (probe["binary"], hit or "None")
    if kind == "file_present":
        path = Path(deps["root"]) / probe["relpath"]
        ok = path.is_file()
        return ok, ("file_present" if ok else "file_missing"), \
            "is_file(%s)=%s" % (probe["relpath"], ok)
    if kind == "playwright":
        path = Path(deps["root"]) / "var" / "input-verify" / "node_modules" / "playwright-core"
        ok = path.is_dir()
        return ok, ("module_present" if ok else "module_missing"), \
            "is_dir(var/input-verify/node_modules/playwright-core)=%s" % ok
    if kind == "allowlist_browser":
        path = Path(deps["home"]) / ".gemini" / "antigravity" / "browserAllowlist.txt"
        ok = path.is_file()
        return ok, ("allowlist_present" if ok else "allowlist_missing"), \
            "is_file(browserAllowlist.txt)=%s" % ok
    if kind == "computer_use":
        win = str(deps["platform"]).startswith("win")
        codex = deps["which"]("codex")
        ok = win and codex is not None
        return ok, ("desktop_agent_present" if ok else "desktop_agent_missing"), \
            "platform=%s,which(codex)=%s" % (deps["platform"],
                                           "present" if codex else "absent")
    if kind == "http_health":
        host = (urllib.parse.urlsplit(probe["url"]).hostname or "").lower()
        ok = host in _LOCAL_TOKENS
        return ok, ("loopback_url" if ok else "non_loopback_refused"), \
            "url=%s" % probe["url"]
    return False, "unknown_probe_kind", kind


# --- live execution probes ---------------------------------------------------

def _live_probe(spec: dict, deps: dict, configured: bool):
    """Run the live probe; return (probe_status, reason_code, evidence_ref, extra)."""
    probe = spec["probe"]
    kind = probe["kind"]
    if kind == "cli_version":
        hit = deps["which"](probe["binary"])
        if not hit:
            return "not_configured", "binary_missing", \
                "shutil.which(%s)=None" % probe["binary"], None
        for extra in probe.get("extra_files") or []:
            if not _expand(extra, deps).is_file():
                return "not_configured", "required_file_missing", \
                    "is_file(%s)=False" % extra, None
        args = probe.get("args") or ["--version"]
        rc, err = _run_cli(deps, _cli_argv(hit, args))
        if rc == 0:
            return "available", "version_ok", \
                "%s %s -> exit 0" % (probe["binary"], args[0]), None
        return "unavailable", err or ("exit_%s" % rc), \
            "%s %s -> %s" % (probe["binary"], args[0],
                             err or ("exit %s" % rc)), None
    if kind == "gh_auth":
        hit = deps["which"](probe["binary"])
        if not hit:
            return "not_configured", "binary_missing", \
                "shutil.which(gh)=None", None
        rc, err = _run_cli(deps, _cli_argv(hit, ["auth", "status"]), timeout=15)
        if rc == 0:
            return "available", "auth_ok", "gh auth status -> exit 0", None
        if err:
            return "unavailable", err, "gh auth status -> %s" % err, None
        return "auth_failed", "gh_auth_status_exit_%s" % rc, \
            "gh auth status -> exit %s" % rc, None
    if kind == "env_presence":
        # Presence is the only safe probe: the value is never read or printed,
        # and no outbound call is made just to exercise a secret.
        ok = deps["environ"].__contains__(probe["env"])  # presence only!
        if not ok:
            return "not_configured", "env_absent", \
                "os.environ.__contains__('%s')=False" % probe["env"], None
        return "not_probed", "presence_only_no_billable_probe", \
            "os.environ.__contains__('%s')=True" % probe["env"], None
    if kind == "mcp_named":
        names = _parse_codex_mcp_names(deps)
        if names is None:
            return "not_configured", "config_toml_missing", \
                "tomllib(%s)=unreadable" % str(CODEX_CONFIG), None
        if not any(probe["needle"] in n.lower() for n in names):
            return "not_configured", "mcp_server_absent", \
                "mcp_servers~'%s'=False" % probe["needle"], None
        return "not_probed", "mcp_session_not_proven", \
            "mcp_servers~'%s'=True" % probe["needle"], None
    if kind == "codex_sol_mcp":
        if deps["environ"].__contains__("CODEX_SOL_DISABLE"):  # presence only!
            return "unavailable", "disabled_env_present", \
                "os.environ.__contains__('CODEX_SOL_DISABLE')=True", None
        if not configured:
            _cfg_ok, cfg_reason, cfg_evidence = _configured(spec, deps)
            return "not_configured", cfg_reason, cfg_evidence, None
        _bridge, status_script = _codex_sol_bridge_paths(deps)
        if not status_script.is_file():
            return "not_configured", "status_script_missing", \
                "is_file(scripts/agy_codex_sol.py)=False", None
        rc, err = _run_cli(
            deps, [sys.executable, "-B", str(status_script), "status"], timeout=15)
        if rc == 0:
            return "available", "status_ok", \
                "agy_codex_sol.py status -> exit 0", None
        if err:
            return "unavailable", err, \
                "agy_codex_sol.py status -> %s" % err, None
        return "unavailable", "status_exit_%s" % rc, \
            "agy_codex_sol.py status -> exit %s" % rc, None
    if kind == "glm_agent_mcp":
        state, _name, spec_mcp = _mcp_server_lookup(deps, probe["needle"])
        if state == "config_missing":
            return "not_configured", "config_toml_missing", \
                "tomllib(%s)=unreadable" % str(CODEX_CONFIG), None
        if state != "present":
            return "not_configured", "mcp_server_absent", \
                "mcp_servers~'%s'=False" % probe["needle"], None
        if not _flag_enabled(spec_mcp.get("enabled")):
            return "not_configured", "mcp_server_disabled", \
                "mcp_servers~'%s'=disabled" % probe["needle"], None
        if not deps["environ"].__contains__(GLM_KEY_ENV):  # presence only!
            return "not_configured", "key_missing", \
                "os.environ.__contains__('%s')=False" % GLM_KEY_ENV, None
        glm_env = spec_mcp.get("env") if isinstance(spec_mcp.get("env"), dict) else {}
        missing = []
        for flag in GLM_READINESS_FLAGS:
            # Process env is presence-only; the two named config flags are
            # non-secret booleans and are the only config values inspected.
            if not deps["environ"].__contains__(flag) and not _truthy(glm_env.get(flag)):
                missing.append(flag)
        if missing:
            return "unavailable", "readiness_flags_missing", \
                "glmReadinessFlagsMissing=%d" % len(missing), None
        return "not_probed", "readiness_present_no_provider_call", \
            ("os.environ.__contains__('%s')=True,glmReadinessFlagsReady=%d"
             % (GLM_KEY_ENV, len(GLM_READINESS_FLAGS))), None
    if kind == "ollama_local":
        hit = deps["which"](probe["binary"])
        if not hit:
            return "not_configured", "binary_missing", \
                "shutil.which(%s)=None" % probe["binary"], None
        rc, err = _run_cli(deps, _cli_argv(hit, ["--version"]))
        if rc != 0:
            return "unavailable", err or ("exit_%s" % rc), \
                "ollama --version -> %s" % (err or ("exit %s" % rc)), None
        failures = []
        for url in probe.get("urls") or OLLAMA_VERSION_URLS:
            host = (urllib.parse.urlsplit(url).hostname or "").lower()
            if host not in _LOCAL_TOKENS:
                return "unavailable", "non_loopback_refused", "url=%s" % url, None
            code, fetch_err = deps["fetch"](url, HTTP_TIMEOUT_SECONDS)
            if code is not None and 200 <= code < 300:
                return "available", "http_%d" % code, \
                    "ollama --version -> exit 0; GET %s -> %d" % (url, code), None
            if code in (401, 403):
                return "auth_failed", "http_%d" % code, \
                    "GET %s -> %d" % (url, code), None
            if code == 429:
                return "rate_limited", "http_429", \
                    "GET %s -> 429" % url, None
            failures.append("%s" % (fetch_err or ("http_%s" % code)))
        reason = failures[0] if failures else "no_loopback_url"
        return "unavailable", reason, \
            "ollama api/version probes failed=%d" % max(1, len(failures)), None
    if kind == "file_present":
        path = Path(deps["root"]) / probe["relpath"]
        ok = path.is_file()
        return ("available" if ok else "not_configured"), \
            ("script_present" if ok else "file_missing"), \
            "is_file(%s)=%s" % (probe["relpath"], ok), None
    if kind == "playwright":
        path = Path(deps["root"]) / "var" / "input-verify" / "node_modules" / "playwright-core"
        if not path.is_dir():
            return "not_configured", "module_missing", \
                "is_dir(var/input-verify/node_modules/playwright-core)=False", None
        lad = deps["localappdata"]
        found = []
        if lad:
            cache = Path(lad) / "ms-playwright"
            for pattern in ("chromium-*/chrome-win/chrome.exe",
                            "chromium_headless_shell-*/chrome-win/headless_shell.exe"):
                found.extend(cache.glob(pattern))
        if found:
            return "available", "chromium_present", \
                "ms-playwright chromium=%s" % found[0].parent.parent.name, None
        return "unavailable", "chromium_cache_missing", \
            "glob(%s/ms-playwright/chromium-*/chrome-win/chrome.exe)=0" % (lad or "None"), None
    if kind == "allowlist_browser":
        path = Path(deps["home"]) / ".gemini" / "antigravity" / "browserAllowlist.txt"
        if not path.is_file():
            return "not_configured", "allowlist_missing", \
                "is_file(browserAllowlist.txt)=False", None
        entries = _read_allowlist_entries(path)
        if not entries:
            return "unavailable", "allowlist_empty", \
                "browserAllowlist.txt entries=0", None
        domains = set()
        for entry in entries:
            host = _entry_host(entry)
            domains.add("localhost" if host in _LOCAL_TOKENS or
                        host.endswith(".localhost") else "public-domain")
        scope = ["read-only"] + sorted(domains)
        return "available", "allowlist_entries", \
            "browserAllowlist.txt entries=%d" % len(entries), {"allowed_scope": scope}
    if kind == "computer_use":
        win = str(deps["platform"]).startswith("win")
        ok = win and deps["which"]("codex") is not None
        if not ok:
            return "not_configured", "desktop_agent_missing", \
                "platform=%s" % deps["platform"], None
        return "not_probed", "interactive_desktop_probe_skipped", \
            "desktop automation probe not executed", None
    if kind == "http_health":
        host = (urllib.parse.urlsplit(probe["url"]).hostname or "").lower()
        if host not in _LOCAL_TOKENS:
            return "unavailable", "non_loopback_refused", \
                "url=%s" % probe["url"], None
        code, err = deps["fetch"](probe["url"], HTTP_TIMEOUT_SECONDS)
        if code is None:
            return "unavailable", err or "connection_failed", \
                "GET %s -> %s" % (probe["url"], err), None
        if 200 <= code < 300:
            return "available", "http_%d" % code, \
                "GET %s -> %d" % (probe["url"], code), None
        if code in (401, 403):
            return "auth_failed", "http_%d" % code, \
                "GET %s -> %d" % (probe["url"], code), None
        if code == 429:
            return "rate_limited", "http_429", \
                "GET %s -> %d" % (probe["url"], code), None
        return "unavailable", "http_%d" % code, \
            "GET %s -> %d" % (probe["url"], code), None
    return "unavailable", "unknown_probe_kind", kind, None


# --- public API --------------------------------------------------------------

_PROBE_CACHE: dict = {}
_FAILURE_STATUSES = ("unavailable", "auth_failed", "rate_limited")


def clear_cache() -> None:
    _PROBE_CACHE.clear()


def _cache_ttl_for(spec: dict, status: str, ttl_seconds: int) -> int:
    """TTL plus a failure-only cooldown floor for expensive/unhealthy probes."""
    ttl = max(1, int(ttl_seconds))
    if status in _FAILURE_STATUSES:
        ttl = max(ttl, int(spec.get("failure_cooldown_seconds") or 0))
    return ttl


def _path_version(path: Path):
    """Identify a file version using metadata only."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return (path, None)
    return (path.resolve(), st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _probe_cache_key(spec: dict, deps: dict):
    probe = spec["probe"]
    kind = probe["kind"]
    root = Path(deps["root"]).resolve()
    home = Path(deps["home"]).resolve()
    env = deps["environ"]
    paths = [_expand(path, deps) for path in probe.get("extra_files", ())]
    flags = []
    executable = probe.get("binary")
    if kind == "computer_use":
        executable = "codex"
    if executable:
        hit = deps["which"](executable)
        if hit is not None:
            paths.append(Path(hit))
    if kind in ("mcp_named", "codex_sol_mcp", "glm_agent_mcp"):
        paths.append(home / ".codex" / "config.toml")
    if kind == "codex_sol_mcp":
        paths.extend(_codex_sol_bridge_paths(deps))
        flags.append("CODEX_SOL_DISABLE")
    if kind == "glm_agent_mcp":
        flags.extend((GLM_KEY_ENV, *GLM_READINESS_FLAGS))
    if kind == "env_presence":
        flags.append(probe["env"])
    if kind == "file_present":
        paths.append(root / probe["relpath"])
    if kind == "allowlist_browser":
        paths.append(home / ".gemini" / "antigravity" / "browserAllowlist.txt")
    if kind == "gh_auth":
        if any(name in env for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
                                       "GITHUB_ENTERPRISE_TOKEN", "GH_CONFIG_DIR", "XDG_CONFIG_HOME")):
            return None
        paths.append(home / ".config" / "gh" / "hosts.yml")
    if kind == "playwright":
        # Its runtime can change inside a nested platform-dependent browser cache.
        return None
    session = deps.get("session_generation", 0)
    if type(session) is not int:
        return None
    key = (spec["id"], os.getpid(), root, home, Path.cwd(), deps["platform"],
           tuple(spec["allowed_scope"]), json.dumps(probe, sort_keys=True),
           deps["runner"] if executable or kind == "codex_sol_mcp" else None,
           deps["fetch"] if kind in ("http_health", "ollama_local") else None,
           tuple(_path_version(path) for path in paths), tuple(name in env for name in flags), session)
    hash(key)
    return key


def _record(spec: dict, deps: dict, live: bool, ttl_seconds: int, refresh: bool = False):
    """Build (or fetch from TTL cache) the public dict for one spec."""
    now = float(deps["clock"]())
    try:
        key = _probe_cache_key(spec, deps) if live else None
    except (OSError, RuntimeError, TypeError, ValueError):
        key = None
    if key is not None:
        cached = _PROBE_CACHE.get(key)
        if cached and cached["_at"] <= now < cached["_exp"]:
            if not refresh or now < cached["_refresh_after"]:
                return deepcopy(cached["row"])
    configured, cfg_reason, cfg_evidence = _configured(spec, deps)
    allowed_scope = list(spec["allowed_scope"])
    if live:
        status, reason, evidence, extra = _live_probe(spec, deps, configured)
        if extra and extra.get("allowed_scope"):
            allowed_scope = list(extra["allowed_scope"])
    else:
        status, reason, evidence = "not_probed", "static_only", cfg_evidence
    cache_ttl = _cache_ttl_for(spec, status, ttl_seconds) if live else max(1, int(ttl_seconds))
    row = {
        "id": spec["id"],
        "transport": spec["transport"],
        "operations": list(spec["operations"]),
        "allowed_scope": allowed_scope,
        "configured": bool(configured),
        "probe_status": status,
        "observed_at": _iso(now),
        "expires_at": _iso(now + cache_ttl),
        "reason_code": reason,
        "evidence_ref": evidence,
        "est_latency_ms": spec["est_latency_ms"],
        "est_token_overhead": spec["est_token_overhead"],
    }
    if key is not None:
        cooldown = 0
        if status in ("auth_failed", "rate_limited"):
            cooldown = cache_ttl
        elif status == "unavailable":
            cooldown = int(spec.get("failure_cooldown_seconds") or 0)
        _PROBE_CACHE[key] = {"_at": now, "_exp": now + cache_ttl,
                             "_refresh_after": now + cooldown, "row": deepcopy(row)}
    return row


def probe_all(live: bool = True, ttl_seconds: int = DEFAULT_TTL_SECONDS,
              refresh: bool = False, deps: dict | None = None) -> list:
    """Return per-candidate dicts for every registered spec.

    ``live=False`` runs static config checks only (probe_status stays
    ``not_probed``); ``live=True`` executes the bounded live probes and caches
    results for ``ttl_seconds``. Refresh rechecks all candidates in the current
    environment once their failure cooldown allows it.
    """
    deps = {**_default_deps(), **(deps or {})}
    return [_record(spec, deps, live, ttl_seconds, refresh) for spec in _SPECS]


def _scope_allows(allowed, requested) -> bool:
    """Check a candidate's allowed_scope tokens satisfy the requested scope."""
    if requested is None or str(requested).strip() == "":
        return True
    toks = ({str(t).strip().lower() for t in allowed}
            if isinstance(allowed, (list, tuple))
            else {t.strip().lower() for t in str(allowed).split(",")})
    toks.discard("")
    if toks & {"any", "*"}:
        return True
    req = str(requested).strip().lower()
    if req in _ACCESS_TOKENS:
        if req in toks:
            return True
        if req in ("read-only", "read", "readonly"):
            return bool(toks & {"edit", "write"})
        return bool(toks & {"edit", "write"})
    if req in _LOCAL_TOKENS:
        return bool(toks & (_LOCAL_TOKENS | {"localhost"}))
    if req in _PUBLIC_TOKENS:
        return bool(toks & _PUBLIC_TOKENS)
    return req in toks


def resolve(capability: str, scope: str | None = None, *,
            live: bool = True, ttl_seconds: int = DEFAULT_TTL_SECONDS,
            refresh: bool = False, deps: dict | None = None) -> list:
    """Return per-candidate dicts serving ``capability`` (or tool id) under ``scope`` cleanly."""
    merged_deps = {**_default_deps(), **(deps or {})}
    matching = [s for s in _SPECS if capability == s["id"] or capability in s["capabilities"]]
    rows = [_record(spec, merged_deps, live, ttl_seconds, refresh) for spec in matching]
    return [r for r in rows if _scope_allows(r["allowed_scope"], scope)]


def select_best(capability: str, scope: str | None = None, *,
                live: bool = True, ttl_seconds: int = DEFAULT_TTL_SECONDS,
                refresh: bool = False, deps: dict | None = None) -> dict | None:
    """Return the best candidate for ``capability`` or ``None``.

    Ranking: probe_status (available > not_probed > unavailable >
    rate_limited > auth_failed > not_configured), configured, latency,
    token overhead, id.
    """
    rows = resolve(capability, scope, live=live, ttl_seconds=ttl_seconds,
                   refresh=refresh, deps=deps)
    if not rows:
        return None
    rows.sort(key=lambda r: (_STATUS_RANK.get(r["probe_status"], 9),
                             not r["configured"],
                             r["est_latency_ms"], r["est_token_overhead"],
                             r["id"]))
    return rows[0]


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = argparse.ArgumentParser(
        description="demo-1 live-probing tool capability registry "
                    "(no secret values are ever read or printed)",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--probe", action="store_true",
                        help="run live execution probes (default: static only)")
    parser.add_argument("--json", dest="json_out", action="store_true",
                        help="emit the full JSON document")
    parser.add_argument("--ttl", type=int, default=DEFAULT_TTL_SECONDS,
                        help="probe cache TTL seconds")
    parser.add_argument("--refresh", action="store_true",
                        help="ignore cached probe results")
    parser.add_argument("--capability", default=None,
                        help="only candidates serving this capability")
    parser.add_argument("--scope", default=None,
                        help="requested scope token (read-only|edit|localhost|public-domain)")
    parser.add_argument("--select-best", dest="select_best",
                        action="store_true",
                        help="print only the best candidate for --capability")
    args = parser.parse_args(argv)

    if args.select_best:
        best = select_best(args.capability or "", args.scope,
                           live=args.probe, ttl_seconds=args.ttl,
                           refresh=args.refresh)
        rows = [best] if best else []
    elif args.capability:
        rows = resolve(args.capability, args.scope, live=args.probe,
                       ttl_seconds=args.ttl, refresh=args.refresh)
    else:
        rows = probe_all(live=args.probe, ttl_seconds=args.ttl,
                         refresh=args.refresh)

    if args.json_out:
        print(json.dumps({
            "schema": SCHEMA,
            "generated_at": _iso(time.time()),
            "live": bool(args.probe),
            "ttl_seconds": int(args.ttl),
            "capability": args.capability,
            "scope": args.scope,
            "count": len(rows),
            "candidates": rows,
        }, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            print("%-22s %-14s configured=%-5s %-32s %s"
                  % (r["id"], r["probe_status"], r["configured"],
                     r["reason_code"], r["evidence_ref"]))
        if not rows:
            print("no candidates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
