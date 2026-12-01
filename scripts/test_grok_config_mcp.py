"""Static and stdio verification helpers for the repo-scoped Grok MCP config."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import tomllib
import unittest
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / ".grok" / "config.toml"
OVERLAY_PATH = ROOT / ".grok" / "home-config-overlay.toml"
PYTHON_EXE = "C:/Users/nninn/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe"
SDK_V2_PATH = "C:/Users/nninn/grokbot-tools/mcp-bridge-deps/mcp-2.3.0"
AGY_SCRIPT = "C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py"
DEVIN_SUB_SCRIPT = "C:/Users/nninn/grokbot-tools/devin-sub/devin_sub_mcp.py"
AWX_SCRIPT = "C:/AbandonWare/demo-1/demo-1/src/scripts/awx_mcp_stdio_server.py"

FORBIDDEN_SERVER_KEYS = {"cwd", "env_vars", "default_tools_approval_mode"}
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(api[_-]?key|client[_-]?secret|private[_-]?key|authorization|password|passwd|credential|secret|token)"
)
SENSITIVE_VALUE_RE = re.compile(
    r"(?i)(sk-[A-Za-z0-9_-]{12,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{20,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|bearer\s+[A-Za-z0-9._~+/=-]{10,})"
)
SAFE_ENV_KEYS = (
    "SystemRoot",
    "PATH",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "COMSPEC",
    "PATHEXT",
    "HOMEDRIVE",
    "HOMEPATH",
    "USERNAME",
)


def load_toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _walk_config_values(value: Any, prefix: str = "") -> list[str]:
    findings: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            label = f"{prefix}.{key_text}" if prefix else key_text
            if SENSITIVE_KEY_RE.search(key_text):
                findings.append(f"sensitive-key:{label}")
            findings.extend(_walk_config_values(item, label))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            findings.extend(_walk_config_values(item, f"{prefix}[{index}]"))
    elif isinstance(value, str) and SENSITIVE_VALUE_RE.search(value):
        findings.append(f"sensitive-value:{prefix}")
    return findings


def static_summary() -> dict[str, Any]:
    config = load_toml(CONFIG_PATH)
    overlay = load_toml(OVERLAY_PATH)
    servers = config.get("mcp_servers", {})
    return {
        "configPath": str(CONFIG_PATH),
        "overlayPath": str(OVERLAY_PATH),
        "serverNames": sorted(servers),
        "overlaySections": sorted(overlay),
        "sensitiveFindings": _walk_config_values(config) + _walk_config_values(overlay),
    }


def _pump_stream(stream: Any, kind: str, output: "queue.Queue[tuple[str, str | None]]") -> None:
    try:
        while True:
            line = stream.readline()
            if line == "":
                output.put((kind, None))
                return
            output.put((kind, line))
    except Exception as exc:  # pragma: no cover - diagnostic path only
        output.put((kind, f"__pump_error__:{type(exc).__name__}"))


def _wait_for_response(
    proc: subprocess.Popen[str],
    messages: "queue.Queue[tuple[str, str | None]]",
    request_id: int,
    timeout_sec: float,
    stderr_lines: list[str],
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        remaining = max(0.01, deadline - time.monotonic())
        try:
            kind, line = messages.get(timeout=remaining)
        except queue.Empty as exc:
            raise TimeoutError(f"response-timeout:{request_id}") from exc
        if kind == "stderr":
            if line:
                stderr_lines.append(line.strip()[:240])
            continue
        if line is None:
            raise RuntimeError(f"stdio-eof-before-response:{request_id}")
        stripped = line.strip()
        if not stripped:
            continue
        try:
            message = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if message.get("id") != request_id:
            continue
        if "error" in message:
            error = message["error"]
            raise RuntimeError(f"rpc-error:{error.get('code')}:{str(error.get('message'))[:160]}")
        return message.get("result") or {}
    raise TimeoutError(f"response-timeout:{request_id}")


def _send_json(proc: subprocess.Popen[str], payload: dict[str, Any]) -> None:
    if proc.stdin is None:
        raise RuntimeError("stdio-stdin-unavailable")
    proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
    proc.stdin.flush()


def _minimal_child_env(server_env: dict[str, str]) -> dict[str, str]:
    env = {key: os.environ[key] for key in SAFE_ENV_KEYS if key in os.environ}
    env.update(server_env)
    return env


def run_stdio_handshake(server_name: str, timeout_sec: float | None = None) -> dict[str, Any]:
    config = load_toml(CONFIG_PATH)
    server = config.get("mcp_servers", {}).get(server_name)
    if not isinstance(server, dict):
        raise KeyError(f"missing-server:{server_name}")
    command = server["command"]
    args = list(server.get("args") or [])
    startup_timeout = float(timeout_sec or server.get("startup_timeout_sec") or 30)
    env = _minimal_child_env({str(k): str(v) for k, v in (server.get("env") or {}).items()})
    stderr_lines: list[str] = []
    proc = subprocess.Popen(
        [command, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(ROOT),
        env=env,
        bufsize=1,
    )
    messages: "queue.Queue[tuple[str, str | None]]" = queue.Queue()
    if proc.stdout is not None:
        threading.Thread(target=_pump_stream, args=(proc.stdout, "stdout", messages), daemon=True).start()
    if proc.stderr is not None:
        threading.Thread(target=_pump_stream, args=(proc.stderr, "stderr", messages), daemon=True).start()

    started = time.monotonic()
    try:
        initialize_started = time.monotonic()
        _send_json(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "w11-config-mcp-check", "version": "1.0"},
                },
            },
        )
        initialize = _wait_for_response(proc, messages, 1, startup_timeout, stderr_lines)
        initialize_ms = round((time.monotonic() - initialize_started) * 1000)

        _send_json(proc, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        tools_started = time.monotonic()
        _send_json(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools_result = _wait_for_response(proc, messages, 2, 20, stderr_lines)
        tools_ms = round((time.monotonic() - tools_started) * 1000)
        tool_names = sorted(str(tool.get("name")) for tool in tools_result.get("tools", []) if isinstance(tool, dict))
        server_info = initialize.get("serverInfo") or initialize.get("server_info") or {}
        return {
            "ok": True,
            "server": server_name,
            "protocolVersion": initialize.get("protocolVersion") or initialize.get("protocol_version"),
            "serverInfo": {
                "name": server_info.get("name"),
                "version": server_info.get("version"),
            },
            "toolCount": len(tool_names),
            "toolNames": tool_names,
            "initializeMs": initialize_ms,
            "toolsListMs": tools_ms,
            "elapsedMs": round((time.monotonic() - started) * 1000),
            "stderrLineCount": len(stderr_lines),
        }
    except Exception as exc:
        return {
            "ok": False,
            "server": server_name,
            "errorType": type(exc).__name__,
            "error": str(exc)[:240],
            "stderrTail": stderr_lines[-3:],
            "elapsedMs": round((time.monotonic() - started) * 1000),
        }
    finally:
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass


def handshake_summary() -> dict[str, Any]:
    return {
        "generatedAtEpoch": int(time.time()),
        "protocolVersionOffered": "2025-11-25",
        "servers": {
            "agy_fleet": run_stdio_handshake("agy_fleet"),
            "devin_sub": run_stdio_handshake("devin_sub"),
        },
    }


class GrokConfigMcpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_toml(CONFIG_PATH)
        cls.overlay = load_toml(OVERLAY_PATH)
        cls.servers = cls.config.get("mcp_servers", {})

    def test_project_config_is_valid_toml_with_project_scope_only(self) -> None:
        self.assertIsInstance(self.config, dict)
        self.assertEqual(["mcp_servers"], sorted(self.config))
        self.assertIsInstance(self.servers, dict)

    def test_home_overlay_is_valid_toml_without_privacy(self) -> None:
        self.assertIsInstance(self.overlay, dict)
        self.assertEqual(["features", "memory", "models", "ui"], sorted(self.overlay))
        self.assertNotIn("privacy", self.overlay)

    def test_zero_secret_material(self) -> None:
        findings = _walk_config_values(self.config) + _walk_config_values(self.overlay)
        self.assertEqual([], findings)

    def test_mcp_script_paths_exist(self) -> None:
        self.assertTrue(Path(PYTHON_EXE).is_file(), PYTHON_EXE)
        self.assertTrue(Path(SDK_V2_PATH).is_dir(), SDK_V2_PATH)
        self.assertTrue(Path(AGY_SCRIPT).is_file(), AGY_SCRIPT)
        self.assertTrue(Path(DEVIN_SUB_SCRIPT).is_file(), DEVIN_SUB_SCRIPT)
        self.assertTrue(Path(AWX_SCRIPT).is_file(), AWX_SCRIPT)

    def test_awx_control_tower_preserved(self) -> None:
        server = self.servers.get("awx-control-tower")
        self.assertIsInstance(server, dict)
        self.assertEqual(PYTHON_EXE, server.get("command"))
        self.assertEqual(["-B", AWX_SCRIPT], server.get("args"))
        self.assertIs(server.get("enabled"), True)
        self.assertEqual({"AWX_MCP_SOURCE_ACCESS": "shared-read"}, server.get("env"))

    def test_agy_fleet_registration(self) -> None:
        server = self.servers.get("agy_fleet")
        self.assertIsInstance(server, dict)
        self.assertEqual(PYTHON_EXE, server.get("command"))
        self.assertEqual(["-B", AGY_SCRIPT], server.get("args"))
        self.assertIs(server.get("enabled"), True)
        self.assertEqual({"AWX_MCP_SDK_V2_PATH": SDK_V2_PATH}, server.get("env"))
        self.assertEqual(30, server.get("startup_timeout_sec"))
        self.assertEqual(120, server.get("tool_timeout_sec"))
        self.assertEqual({"agy_fleet_launch": 210, "agy_fleet_finalize": 210}, server.get("tool_timeouts"))
        self.assertTrue(FORBIDDEN_SERVER_KEYS.isdisjoint(server))

    def test_devin_sub_registration(self) -> None:
        server = self.servers.get("devin_sub")
        self.assertIsInstance(server, dict)
        self.assertEqual(PYTHON_EXE, server.get("command"))
        self.assertEqual(["-B", DEVIN_SUB_SCRIPT], server.get("args"))
        self.assertIs(server.get("enabled"), True)
        self.assertEqual({"AWX_MCP_SDK_V2_PATH": SDK_V2_PATH}, server.get("env"))
        self.assertEqual(20, server.get("startup_timeout_sec"))
        self.assertEqual(300, server.get("tool_timeout_sec"))
        self.assertTrue(FORBIDDEN_SERVER_KEYS.isdisjoint(server))

    def test_home_overlay_recommendations(self) -> None:
        features = self.overlay["features"]
        memory = self.overlay["memory"]
        models = self.overlay["models"]
        ui = self.overlay["ui"]
        self.assertIs(features["support_permission"], False)
        self.assertIs(features["telemetry"], False)
        self.assertIs(features["feedback"], False)
        self.assertIs(features["lsp_tools"], False)
        self.assertIs(features["codebase_indexing"], True)
        self.assertIs(memory["enabled"], False)
        self.assertEqual("grok-4.6", models["default"])
        self.assertEqual("grok-4.6", models["web_search"])
        self.assertEqual(120, ui["max_thoughts_width"])
        self.assertEqual("grok-4.6", ui["fork_secondary_model"])
        self.assertIs(ui["yolo"], False)
        self.assertIs(ui["compact_mode"], False)
        self.assertEqual("always-approve", ui["permission_mode"])


if __name__ == "__main__":
    unittest.main()
