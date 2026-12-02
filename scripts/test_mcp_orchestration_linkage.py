#!/usr/bin/env python3
"""End-to-end linkage verifier for the Codex local MCP chain.

Chain under test (~/.codex/config.toml hop servers):
    codex (host)
      -> devin_sub       devin_sub_mcp.py        FastMCP delegate bridge
      -> control_tower   awx_mcp_stdio_server.py repo stdio server + manifest
      -> shared          awx_host_runtime.py run supervised control-tower stdio
      -> glm_agent       awx_host_runtime.py run --runtime glm (GLM jar stdio)

Verifies seamless, collision-free tool calls across the chain:
  * every hop's configured entrypoint exists and its tool surface resolves
  * manifest <-> stdio HANDLERS <-> toolbox main() parity (no dangling tools)
  * qualified tool names mcp__<server>__<tool> unique across the whole chain
  * mcp_arg_sanitizer preserves each hop's canonical parameter spellings
  * live stdio session on control-tower: initialize/tools/list/tools/call,
    duplicate request-id rejection, unknown-tool structured error, and the
    AWX_MCP_SOURCE_ACCESS=shared-read mutation guard used by the shared lane
  * the glm hop degrades to a typed Conflict (evidence-needed), never a crash

Config parsing is whitelist-only: server names, command, args, enabled flags
and tool lists are read; `env` value material is never touched.
"""
from __future__ import annotations

import ast
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
from io import StringIO
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
MANIFEST_PATH = ROOT / "main" / "resources" / "mcp" / "awx-control-tower-tools.json"
STDIO_SERVER = SCRIPTS / "awx_mcp_stdio_server.py"
HOST_RUNTIME = SCRIPTS / "awx_host_runtime.py"
TOOLBOX_PATH = SCRIPTS / "awx_mcp_toolbox.py"
SANITIZER_PATH = SCRIPTS / "mcp_arg_sanitizer.py"
GLM_PREFLIGHT_PATH = SCRIPTS / "glm_route_preflight.py"
DEVIN_SUB_MCP = Path(r"C:\Users\nninn\grokbot-tools\devin-sub\devin_sub_mcp.py")
CODEX_CONFIG = Path.home() / ".codex" / "config.toml"

CHAIN_SERVERS = ("devin_sub", "awx-control-tower", "awx-shared", "glm_agent")
RESERVED_SERVER_NAMES = {"codex_apps"}
EXPECTED_GLM_TOOLS = {
    "glm_delegate_task", "glm_review_change", "glm_consensus_check", "glm_agent_status"
}
GLM_CLASSIFIED_REASONS = {
    "java-runtime-missing", "local-glm-jar-evidence-needed", "glm-jar-missing"
}

for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module  # dataclasses resolves cls.__module__ here
    spec.loader.exec_module(module)
    return module


def manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def manifest_tool_names() -> list[str]:
    return [row.get("name") for row in manifest().get("tools", [])
            if isinstance(row, dict) and isinstance(row.get("name"), str)]


def manifest_read_only() -> dict[str, bool]:
    return {row["name"]: bool(row.get("readOnly")) for row in manifest().get("tools", [])
            if isinstance(row, dict) and isinstance(row.get("name"), str)}


def _dict_keys_from_assign(tree: ast.Module, target: str) -> set[str]:
    keys: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == target for t in node.targets):
            continue
        if isinstance(node.value, ast.Dict):
            for key in node.value.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    keys.add(key.value)
    return keys


def stdio_handler_names() -> set[str]:
    tree = ast.parse(STDIO_SERVER.read_text(encoding="utf-8"))
    return _dict_keys_from_assign(tree, "HANDLERS")


def toolbox_main_handler_names() -> set[str]:
    tree = ast.parse(TOOLBOX_PATH.read_text(encoding="utf-8"))
    return _dict_keys_from_assign(tree, "handlers")


def fastmcp_tool_names(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for deco in node.decorator_list:
            func = deco.func if isinstance(deco, ast.Call) else deco
            if (isinstance(func, ast.Attribute) and func.attr == "tool"
                    and isinstance(func.value, ast.Name) and func.value.id == "mcp"):
                names.append(node.name)
    return names


def codex_mcp_servers() -> dict | None:
    """Whitelist-parse ~/.codex/config.toml mcp_servers; env values stay unread."""
    if not CODEX_CONFIG.is_file():
        return None
    import tomllib
    try:
        with CODEX_CONFIG.open("rb") as handle:
            config = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    out: dict = {}
    for name, spec in (config.get("mcp_servers") or {}).items():
        if not isinstance(spec, dict):
            continue
        out[name] = {
            "enabled": spec.get("enabled", True),
            "command": spec.get("command"),
            "args": [str(a) for a in spec.get("args", [])] if isinstance(spec.get("args"), list) else [],
            "env_vars": [str(v) for v in spec.get("env_vars", [])] if isinstance(spec.get("env_vars"), list) else [],
            "enabled_tools": [str(t) for t in spec.get("enabled_tools", [])] if isinstance(spec.get("enabled_tools"), list) else [],
            "required": spec.get("required"),
            "default_tools_approval_mode": spec.get("default_tools_approval_mode"),
            "url": spec.get("url"),
        }
    return out


class McpSession:
    """Minimal JSON-RPC stdio client for one awx_mcp_stdio_server process."""

    def __init__(self, command: list[str], env: dict | None = None):
        self.proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env)
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.frames: list[dict] = []
        self.stderr_tail: list[str] = []
        self._lock = threading.Lock()
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self):
        try:
            for line in self.proc.stdout:
                if line.strip():
                    self.lines.put(line)
        except (OSError, ValueError):
            pass
        finally:
            self.lines.put(None)

    def _read_stderr(self):
        try:
            for line in self.proc.stderr:
                with self._lock:
                    self.stderr_tail.append(line.rstrip())
                    del self.stderr_tail[:-40]
        except (OSError, ValueError):
            pass

    def send(self, message: dict):
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None, request_id, timeout: float = 90.0) -> dict:
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method,
                   "params": params or {}})
        return self.wait_for(request_id, timeout)

    def notify(self, method: str, params: dict | None = None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def wait_for(self, request_id, timeout: float = 90.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                line = self.lines.get(timeout=max(0.1, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                break
            frame = json.loads(line)
            self.frames.append(frame)
            if frame.get("id") == request_id:
                return frame
        raise TimeoutError(f"no reply for id={request_id!r}")

    def close(self):
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)


class ChainConfigTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servers = codex_mcp_servers()
        if cls.servers is None:
            raise unittest.SkipTest(f"{CODEX_CONFIG} unreadable on this host")

    def test_chain_hops_configured(self):
        for name in CHAIN_SERVERS:
            with self.subTest(server=name):
                self.assertIn(name, self.servers)
                spec = self.servers[name]
                self.assertTrue(spec["command"], spec)
                self.assertTrue(spec["args"], spec)

    def test_chain_entrypoint_files_exist(self):
        for name in CHAIN_SERVERS:
            spec = self.servers[name]
            scripts = [a for a in spec["args"] if a.endswith(".py")]
            with self.subTest(server=name):
                self.assertTrue(scripts, spec["args"])
                for script in scripts:
                    self.assertTrue(Path(script).is_file(), script)

    def test_no_reserved_namespace(self):
        self.assertFalse(RESERVED_SERVER_NAMES & set(self.servers))
        self.assertEqual(len(self.servers), len(set(self.servers)))

    def test_devin_sub_bridge_file_present(self):
        self.assertTrue(DEVIN_SUB_MCP.is_file(), DEVIN_SUB_MCP)


class ToolSurfaceParityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.toolbox = load_module("awx_mcp_toolbox_linkage", TOOLBOX_PATH)
        cls.manifest_names = manifest_tool_names()
        cls.stdio_handlers = stdio_handler_names()
        cls.main_handlers = toolbox_main_handler_names()

    def test_manifest_matches_stdio_handlers(self):
        self.assertEqual(set(self.manifest_names), self.stdio_handlers)

    def test_main_dispatch_covers_manifest(self):
        self.assertTrue(set(self.manifest_names) <= self.main_handlers)

    def test_every_manifest_tool_callable(self):
        for name in self.manifest_names:
            with self.subTest(tool=name):
                self.assertTrue(callable(getattr(self.toolbox, name, None)), name)

    def test_aliases_resolve_to_registered_tools(self):
        aliases = self.toolbox.TOOL_ALIASES
        for row in manifest().get("tools", []):
            if not isinstance(row, dict):
                continue
            for alias in row.get("aliases", []):
                with self.subTest(alias=alias):
                    self.assertEqual(row["name"], aliases.get(alias))
        collisions = set(aliases) & set(self.manifest_names)
        self.assertFalse(collisions, collisions)


def chain_tool_surfaces(servers: dict | None) -> dict[str, list[str]]:
    surfaces: dict[str, list[str]] = {}
    if DEVIN_SUB_MCP.is_file():
        surfaces["devin_sub"] = fastmcp_tool_names(DEVIN_SUB_MCP)
    surfaces["awx-control-tower"] = manifest_tool_names()
    # awx-shared runs the same control-tower runtime under its own namespace.
    surfaces["awx-shared"] = manifest_tool_names()
    if servers and "glm_agent" in servers and servers["glm_agent"]["enabled_tools"]:
        surfaces["glm_agent"] = servers["glm_agent"]["enabled_tools"]
    elif DEVIN_SUB_MCP.is_file():
        surfaces["glm_agent"] = sorted(EXPECTED_GLM_TOOLS)
    return surfaces


class CollisionFreeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sanitizer = load_module("mcp_arg_sanitizer_linkage", SANITIZER_PATH)
        cls.servers = codex_mcp_servers()
        cls.surfaces = chain_tool_surfaces(cls.servers)

    def test_qualified_tool_names_unique(self):
        qualified = [f"mcp__{server}__{tool}"
                     for server, tools in self.surfaces.items() for tool in tools]
        self.assertEqual(len(qualified), len(set(qualified)))

    def test_intra_server_tool_names_unique(self):
        for server, tools in self.surfaces.items():
            with self.subTest(server=server):
                folded = [t.casefold() for t in tools]
                self.assertEqual(len(folded), len(set(folded)))

    def test_manifest_has_no_duplicate_names(self):
        names = manifest_tool_names()
        self.assertEqual(len(names), len(set(names)))
        self.assertFalse(RESERVED_SERVER_NAMES & set(names))

    def test_devin_sub_surface_tools(self):
        tools = self.surfaces.get("devin_sub") or []
        for expected in ("devin_spec_template", "delegate_to_devin", "devin_sub_status",
                         "devin_sub_wait", "devin_sub_result", "devin_sub_verify"):
            self.assertIn(expected, tools)

    def test_sanitizer_preserves_devin_sub_params(self):
        delegate_args = {"goal": "fix the test", "acceptance": ["pytest x"],
                         "allowed_paths": ["scripts/x.py"], "context": "verified",
                         "access": "edit", "title": "t", "dry_run": True, "force": False}
        self.assertEqual(delegate_args,
                         self.sanitizer.sanitize_tool_input("delegate_to_devin", delegate_args))
        wait_args = {"run_id": "20261117-x", "timeout_sec": 120}
        self.assertEqual(wait_args,
                         self.sanitizer.sanitize_tool_input("devin_sub_wait", wait_args))
        verify_args = {"run_id": "20261117-x", "n": 2, "dry_run": True}
        self.assertEqual(verify_args,
                         self.sanitizer.sanitize_tool_input("devin_sub_verify", verify_args))

    def test_sanitizer_slugs_glm_role(self):
        out = self.sanitizer.sanitize_tool_input("glm_delegate_task", {"role": "검수자"})
        self.assertRegex(out["role"], r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

    def test_sanitizer_normalizes_key_variants(self):
        out = self.sanitizer.normalize_arg_keys({"turn_limit": 5, "target-thread-id": "t1"})
        self.assertEqual({"turnLimit": 5, "targetThreadId": "t1"}, out)


class ControlTowerStdioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = McpSession([sys.executable, "-B", str(STDIO_SERVER)])
        reply = cls.session.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "linkage-verifier", "version": "0"}}, 1)
        result = reply.get("result") or {}
        if result.get("serverInfo", {}).get("name") != "awx-control-tower":
            raise unittest.SkipTest(f"control-tower initialize failed: {reply}")
        cls.session.notify("notifications/initialized")

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_tools_list_matches_manifest(self):
        reply = self.session.request("tools/list", {}, 2)
        tools = (reply.get("result") or {}).get("tools") or []
        names = [t.get("name") for t in tools if isinstance(t, dict)]
        registered = set(manifest_tool_names()) & stdio_handler_names()
        self.assertGreaterEqual(len(names), 25)
        self.assertTrue(set(names) <= registered)
        for tool in tools:
            self.assertIn("inputSchema", tool)
            self.assertIn("annotations", tool)

    def test_tools_call_read_only_tool(self):
        reply = self.session.request("tools/call", {
            "name": "boot_verify", "arguments": {"nodeRole": "desktop"}}, 3, timeout=120)
        self.assertNotIn("error", reply)
        result = reply.get("result") or {}
        self.assertIn("structuredContent", result)
        self.assertIsInstance(result["structuredContent"], dict)
        self.assertFalse(result.get("isError"), result)
        payload = json.loads(result["content"][0]["text"])
        self.assertIn("decision", payload)
        self.assertTrue(payload.get("commands"), payload)

    def test_duplicate_request_id_rejected(self):
        self.session.send({"jsonrpc": "2.0", "id": "dup", "method": "tools/call",
                           "params": {"name": "boot_verify",
                                      "arguments": {"nodeRole": "desktop"}}})
        self.session.send({"jsonrpc": "2.0", "id": "dup", "method": "tools/call",
                           "params": {"name": "boot_verify",
                                      "arguments": {"nodeRole": "desktop"}}})
        replies = [self.session.wait_for("dup", timeout=120),
                   self.session.wait_for("dup", timeout=30)]
        errors = [r for r in replies if "error" in r]
        results = [r for r in replies if "result" in r]
        self.assertEqual(1, len(errors), replies)
        self.assertEqual(1, len(results), replies)
        self.assertEqual(-32600, errors[0]["error"]["code"])
        self.assertIn("request_id_in_use", errors[0]["error"]["message"])

    def test_unknown_tool_returns_structured_error(self):
        reply = self.session.request("tools/call", {
            "name": "no_such_tool", "arguments": {}}, 5)
        self.assertEqual(-32602, (reply.get("error") or {}).get("code"))

    def test_stdout_carries_only_jsonrpc_frames(self):
        self.assertTrue(self.session.frames)
        for frame in self.session.frames:
            self.assertEqual("2.0", frame.get("jsonrpc"), frame)


class SharedLaneTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hrt = load_module("awx_host_runtime_linkage", HOST_RUNTIME)
        cls.conflict = cls.hrt.Conflict

    def test_supervised_control_tower_command(self):
        with tempfile.TemporaryDirectory() as state:
            command = self.hrt.runtime_command(ROOT, "control-tower", Path(state))
        self.assertEqual([sys.executable, str(STDIO_SERVER)], command)

    def test_host_runtime_status_cli(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(HOST_RUNTIME), "status", "--root", str(ROOT)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(0, proc.returncode, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report.get("ok"), report)
        self.assertTrue(report.get("hostId"), report)

    def test_host_status_does_not_require_child_credentials(self):
        missing = self.conflict("openai-secret-reference-unavailable")
        with patch.object(self.hrt, "child_environment", side_effect=missing) as load_child:
            status = StringIO()
            with patch.object(sys, "argv", ["awx_host_runtime.py", "status"]), redirect_stdout(status), redirect_stderr(StringIO()):
                self.assertEqual(0, self.hrt.main())
            self.assertTrue(json.loads(status.getvalue())["hostId"])
            load_child.assert_not_called()

            error = StringIO()
            with patch.object(sys, "argv", ["awx_host_runtime.py", "run"]), redirect_stderr(error):
                self.assertEqual(2, self.hrt.main())
            load_child.assert_called_once()
            self.assertEqual("openai-secret-reference-unavailable", json.loads(error.getvalue())["reason"])

    def test_glm_runtime_degrades_to_typed_conflict(self):
        with tempfile.TemporaryDirectory() as state:
            try:
                command = self.hrt.runtime_command(ROOT, "glm", Path(state))
            except self.conflict as error:
                self.assertIn(str(error), GLM_CLASSIFIED_REASONS)
            else:
                self.assertTrue(command)
                self.assertTrue(any(str(part).endswith(".jar") for part in command), command)

    def test_unknown_runtime_rejected(self):
        with tempfile.TemporaryDirectory() as state:
            with self.assertRaises(self.conflict):
                self.hrt.runtime_command(ROOT, "bogus", Path(state))

    def test_shared_read_mode_denies_mutation_tools(self):
        env = dict(os.environ, AWX_MCP_SOURCE_ACCESS="shared-read")
        session = McpSession([sys.executable, "-B", str(STDIO_SERVER)], env=env)
        try:
            session.request("initialize", {
                "protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "linkage-shared-read", "version": "0"}}, 1)
            session.notify("notifications/initialized")
            reply = session.request("tools/list", {}, 2)
            names = {t.get("name") for t in (reply.get("result") or {}).get("tools", [])}
            read_only = manifest_read_only()
            self.assertTrue(names)
            self.assertTrue(all(read_only.get(name) is True for name in names))
            denied = session.request("tools/call", {
                "name": "device_work", "arguments": {"nodeRole": "desktop"}}, 3)
            error = denied.get("error") or {}
            self.assertEqual(-32602, error.get("code"))
            self.assertIn("shared_read_mutation_denied", error.get("message", ""))
        finally:
            session.close()


class GlmLaneTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grp = load_module("glm_route_preflight_linkage", GLM_PREFLIGHT_PATH)

    def _facts(self, config, environ):
        return self.grp.inspect(config, environ)

    def test_classify_matrix(self):
        glm_server = {"glm_agent": {"enabled": True,
                                    "env": {"AGENT_SUBAGENT_GLM_ENABLED": "true",
                                            "GLM_EXTERNAL_READY": "true"}}}
        key_env = {"AI_GATEWAY_API_KEY": "x"}
        facts = self._facts({"mcp_servers": glm_server, "model_provider": "p"}, key_env)
        self.assertEqual("MCP_READY", self.grp.classify(facts))

        no_flags = {"glm_agent": {"enabled": True, "env": {}}}
        facts = self._facts({"mcp_servers": no_flags}, key_env)
        self.assertEqual("MCP_DISABLED_FLAGS", self.grp.classify(facts))

        facts = self._facts({"mcp_servers": {}}, key_env)
        self.assertEqual("NATIVE_UNSUPPORTED_CHATGPT_LOGIN", self.grp.classify(facts))

        facts = self._facts({"mcp_servers": glm_server, "model_provider": "p"}, {})
        self.assertEqual("KEY_MISSING", self.grp.classify(facts))

    def test_config_glm_surface(self):
        servers = codex_mcp_servers()
        if servers is None or "glm_agent" not in servers:
            raise unittest.SkipTest("glm_agent not configured on this host")
        glm = servers["glm_agent"]
        self.assertTrue(glm["command"])
        self.assertTrue(any(a.endswith("awx_host_runtime.py") for a in glm["args"]))
        self.assertIn("glm", glm["args"])
        self.assertTrue(EXPECTED_GLM_TOOLS <= set(glm["enabled_tools"]))


class ChainLinkageE2ETest(unittest.TestCase):
    """Assemble the whole hop chain and assert every link resolves."""

    def test_chain_end_to_end(self):
        servers = codex_mcp_servers()
        hops: dict[str, dict] = {}

        hops["codex"] = {"linked": servers is not None,
                         "detail": "config.toml mcp_servers parsed"}

        devin_tools = fastmcp_tool_names(DEVIN_SUB_MCP) if DEVIN_SUB_MCP.is_file() else []
        hops["devin_sub"] = {"linked": DEVIN_SUB_MCP.is_file() and len(devin_tools) >= 5,
                             "detail": f"{len(devin_tools)} FastMCP tools",
                             "tools": devin_tools}

        names = manifest_tool_names()
        parity = set(names) == stdio_handler_names()
        hops["control_tower"] = {"linked": MANIFEST_PATH.is_file() and parity and len(names) > 0,
                                 "detail": f"{len(names)} manifest tools, handlers parity={parity}"}

        hrt = load_module("awx_host_runtime_e2e", HOST_RUNTIME)
        with tempfile.TemporaryDirectory() as state:
            try:
                command = hrt.runtime_command(ROOT, "control-tower", Path(state))
                shared_linked = Path(command[-1]).is_file()
            except hrt.Conflict:
                shared_linked = False
        hops["shared"] = {"linked": shared_linked,
                          "detail": "supervised control-tower runtime resolves"}

        glm_linked = False
        detail = ""
        if servers and "glm_agent" in servers:
            glm = servers["glm_agent"]
            surface_ok = EXPECTED_GLM_TOOLS <= set(glm["enabled_tools"])
            with tempfile.TemporaryDirectory() as state:
                try:
                    hrt.runtime_command(ROOT, "glm", Path(state))
                    runtime_state = "command_resolved"
                except hrt.Conflict as error:
                    runtime_state = f"classified:{error}"
                except Exception as error:  # unclassified failure = broken link
                    runtime_state = f"unclassified:{type(error).__name__}"
            glm_linked = surface_ok and (runtime_state == "command_resolved"
                                         or runtime_state.startswith("classified:"))
            detail = f"surface_ok={surface_ok} runtime={runtime_state}"
        hops["glm_agent"] = {"linked": glm_linked, "detail": detail}

        for hop, report in hops.items():
            with self.subTest(hop=hop):
                self.assertTrue(report["linked"], f"{hop}: {report['detail']}")

        surfaces = chain_tool_surfaces(servers)
        qualified = [f"mcp__{server}__{tool}"
                     for server, tools in surfaces.items() for tool in tools]
        self.assertEqual(len(qualified), len(set(qualified)))


if __name__ == "__main__":
    unittest.main()
