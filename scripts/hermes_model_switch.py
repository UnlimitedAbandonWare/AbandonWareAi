#!/usr/bin/env python3
"""hermes_model_switch.py — Manage Hermes Agent Local GPU Model Safely.

Safely switch the default model in C:\\Users\\nninn\\AppData\\Local\\hermes\\config.yaml
to prevent RTX 3090 OOM and transient power spike crashes (Bug Check 0xB8).

Also supports the free K-EXAONE 2.5 cloud API preset (docs.exaone.ai): the
preset registers a ``providers.exaone`` entry (key_env: EXAONE_API_KEY — the
secret stays env-only) and routes ``model.provider`` to ``custom:exaone``.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

CONFIG_PATH = Path(r"C:\Users\nninn\AppData\Local\hermes\config.yaml")
LOCAL_BASE_URL = "http://127.0.0.1:11434/v1"
SUBPROCESS_HELPER_REL = Path("hermes_cli") / "_subprocess_compat.py"

SAFE_MODELS = {
    "hermes4-14b": {
        "name": "hermes4:14b-q5",
        "size": "10 GB",
        "desc": "Recommended balance of reasoning, coding, and stability on RTX 3090.",
        "provider": "custom",
        "base_url": LOCAL_BASE_URL,
    },
    "hermes3-8b": {
        "name": "hermes3:8b",
        "size": "4.7 GB",
        "desc": "Ultra-lightweight and highly stable. Zero risk of power spike.",
        "provider": "custom",
        "base_url": LOCAL_BASE_URL,
    },
    "qwen3.5-9b": {
        "name": "qwen3.5:9b",
        "size": "6.6 GB",
        "desc": "Lightweight code and general reasoning model.",
        "provider": "custom",
        "base_url": LOCAL_BASE_URL,
    },
    "k-exaone-2.5": {
        "name": "k-exaone_v2.5",
        "size": "cloud API",
        "desc": "Free LG K-EXAONE 2.5 API (docs.exaone.ai) - zero VRAM, agentic. Needs EXAONE_API_KEY env.",
        "provider": "custom:exaone",
        "base_url": "https://api.exaone.ai/v1",
        "provider_key": "exaone",
        "providers_entry": {
            "base_url": "https://api.exaone.ai/v1",
            "key_env": "EXAONE_API_KEY",
            "default_model": "k-exaone_v2.5",
        },
        "requires_env": "EXAONE_API_KEY",
    },
}

_MODEL_BLOCK_RE = re.compile(
    r"(?ms)^model:[ \t]*(?:#[^\n]*)?\n((?:(?:[ \t]+[^\n]*|[ \t]*)(?:\n|$))+)"
)


def _model_block_from(content: str) -> str:
    m = _MODEL_BLOCK_RE.search(content)
    return m.group(1) if m else ""


def _field_in_block(block: str, field: str) -> str:
    m = re.search(rf"^[ \t]+{re.escape(field)}:[ \t]*([^\r\n#]+)", block, re.M)
    return m.group(1).strip() if m else ""


def _read_config() -> str:
    if not CONFIG_PATH.is_file():
        return ""
    return CONFIG_PATH.read_text(encoding="utf-8", errors="replace")


def get_model_field(field: str) -> str:
    return _field_in_block(_model_block_from(_read_config()), field)


def get_current_model() -> str:
    if not CONFIG_PATH.is_file():
        return "UNKNOWN (config not found)"
    return get_model_field("default") or "UNKNOWN"


def env_key_present(var: str) -> bool:
    """Return True when the env var resolves to a non-empty value anywhere
    Hermes could see it (process env, HKCU registry, repo .env). Never prints
    the value."""
    if os.environ.get(var, "").strip():
        return True
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
                val, _ = winreg.QueryValueEx(k, var)
                if str(val).strip():
                    return True
        except Exception:
            pass
    env_file = Path(__file__).resolve().parents[1] / ".env"
    try:
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith(var + "=") and line.split("=", 1)[1].strip():
                    return True
    except Exception:
        pass
    return False


def update_model_fields(content: str, updates: dict) -> tuple:
    """Set ``field: value`` lines inside the ``model:`` block only. Missing
    fields are appended at the end of the block. Returns (content, count)."""
    m = _MODEL_BLOCK_RE.search(content)
    if not m:
        return content, 0
    block = m.group(1)
    changed = 0
    for key, val in updates.items():
        if val is None:
            continue
        new_block, c = re.subn(
            rf"^([ \t]+{re.escape(key)}:[ \t]*)[^\r\n]*",
            rf"\g<1>{val}",
            block,
            count=1,
            flags=re.M,
        )
        if c:
            block = new_block
            changed += c
        else:
            if not block.endswith("\n"):
                block += "\n"
            block += f"  {key}: {val}\n"
            changed += 1
    return content[: m.start(1)] + block + content[m.end(1):], changed


def _find_top_level_block(lines: list, name: str):
    """Locate a top-level ``name:`` mapping; return (start_idx, end_idx) where
    end is the first non-indented line after it (or len(lines))."""
    start = None
    for i, line in enumerate(lines):
        if re.match(rf"^{re.escape(name)}:[ \t]*(?:#.*)?$", line.rstrip("\r\n")):
            start = i
            break
    if start is None:
        return None, None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        l = lines[j]
        if l.strip() and not l.startswith((" ", "\t")):
            end = j
            break
    return start, end


def ensure_providers_entry(content: str, key: str, fields: dict) -> tuple:
    """Idempotently ensure ``providers.<key>`` exists with the given fields.
    Existing fields are corrected, missing fields appended, missing provider
    created, missing ``providers:`` section appended at EOF.
    Returns (content, changed)."""
    lines = content.splitlines(keepends=True)
    start, end = _find_top_level_block(lines, "providers")
    if start is None:
        block = f"providers:\n  {key}:\n" + "".join(
            f"    {k}: {v}\n" for k, v in fields.items()
        )
        if content and not content.endswith("\n"):
            block = "\n" + block
        return content + block, True

    child_idx = None
    for i in range(start + 1, end):
        if re.match(rf"^  {re.escape(key)}:[ \t]*(?:#.*)?$", lines[i].rstrip("\r\n")):
            child_idx = i
            break
    if child_idx is None:
        ins = f"  {key}:\n" + "".join(f"    {k}: {v}\n" for k, v in fields.items())
        lines.insert(end, ins)
        return "".join(lines), True

    sub_end = end
    for i in range(child_idx + 1, end):
        if re.match(r"^  \S", lines[i]):
            sub_end = i
            break
    changed = False
    for fk, fv in fields.items():
        found = False
        for i in range(child_idx + 1, sub_end):
            if re.match(rf"^    {re.escape(fk)}:", lines[i]):
                new_line = f"    {fk}: {fv}\n"
                if lines[i].rstrip("\r\n") != new_line.rstrip("\n"):
                    lines[i] = new_line
                    changed = True
                found = True
                break
        if not found:
            lines.insert(sub_end, f"    {fk}: {fv}\n")
            sub_end += 1
            end += 1
            changed = True
    return "".join(lines), changed


def backup_config() -> Path:
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = CONFIG_PATH.parent / f"config.yaml.bak.{ts}"
    shutil.copy2(CONFIG_PATH, bak)
    return bak


def switch_model(target_model: str, preset: dict = None) -> bool:
    if not CONFIG_PATH.is_file():
        print(f"[ERROR] Config file not found: {CONFIG_PATH}")
        return False

    bak = backup_config()
    print(f"[BACKUP] Created backup: {bak.name}")

    content = _read_config()
    updates = {"default": target_model}
    if preset is not None:
        updates["provider"] = preset.get("provider", "custom")
        updates["base_url"] = preset.get("base_url", LOCAL_BASE_URL)
    else:
        # Raw model names are local Ollama tags — a leftover named-provider
        # route (e.g. custom:exaone) would send them to the wrong endpoint.
        if _field_in_block(_model_block_from(content), "provider").startswith("custom:"):
            updates["provider"] = "custom"
            updates["base_url"] = LOCAL_BASE_URL
            print("[INFO] Named-provider route detected - resetting provider/base_url to local Ollama.")

    new_content, count = update_model_fields(content, updates)
    if count == 0:
        # fallback regex
        new_content, count = re.subn(
            r"^(model:\s*\n\s*default:\s*)[^\n]+",
            rf"\g<1>{target_model}",
            content,
            flags=re.M,
        )
    if count == 0:
        new_content, count = re.subn(
            r"^\s*default:\s*[^\n]+",
            f"  default: {target_model}",
            content,
            count=1,
            flags=re.M,
        )

    provider_ensured = False
    if preset is not None and preset.get("providers_entry"):
        new_content, provider_ensured = ensure_providers_entry(
            new_content, preset["provider_key"], preset["providers_entry"]
        )

    if count > 0:
        CONFIG_PATH.write_text(new_content, encoding="utf-8")
        print(f"[SUCCESS] Switched model to: {target_model}")
        if preset is not None and preset.get("provider"):
            print(f"[SUCCESS] provider: {preset['provider']}  base_url: {preset['base_url']}")
        if provider_ensured:
            print(
                f"[SUCCESS] providers.{preset['provider_key']} entry ensured "
                f"(key_env={preset['providers_entry'].get('key_env', '')})"
            )
        return True
    else:
        print("[ERROR] Failed to locate 'default:' under 'model:' in config.yaml")
        return False


def _hidden_subprocess_kwargs() -> dict:
    """CREATE_NO_WINDOW on Windows so helper spawns never flash a console."""
    if os.name != "nt":
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}


def get_ollama_status(timeout: float = 90.0):
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "ollama ps"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            **_hidden_subprocess_kwargs(),
        )
        return res.stdout.strip()
    except subprocess.TimeoutExpired:
        return f"Could not query ollama ps: timed out after {timeout:.0f}s"
    except Exception as e:
        return f"Could not query ollama ps: {e}"


def _is_local_base_url(base_url: str) -> bool:
    return not base_url or "127.0.0.1" in base_url or "localhost" in base_url


def _top_level_field(content: str, section: str, field: str) -> str:
    """Read ``section.field`` (one indent level) without dumping the file."""
    lines = content.splitlines(keepends=True)
    start, end = _find_top_level_block(lines, section)
    if start is None:
        return ""
    return _field_in_block("".join(lines[start + 1:end]), field)


def _subprocess_compat_candidates() -> list:
    """Likely locations for the Hermes Python subprocess helper."""
    roots = (CONFIG_PATH.parent, Path.home() / ".hermes")
    out = []
    for root in roots:
        out.append(root / "hermes-agent" / SUBPROCESS_HELPER_REL)
        out.append(root / SUBPROCESS_HELPER_REL)
    return out


def find_subprocess_compat(extra_paths=None):
    """Locate hermes_cli/_subprocess_compat.py (centralized Windows headless
    flags). Checks injected/known roots first, then a shallow glob."""
    for path in list(extra_paths or []) + _subprocess_compat_candidates():
        if path.is_file():
            return path
    for root in (CONFIG_PATH.parent, Path.home() / ".hermes"):
        try:
            hits = sorted(root.glob("*/hermes_cli/_subprocess_compat.py"))
        except OSError:
            hits = []
        if hits:
            return hits[0]
    return None


def audit_exec_report(content: str, helper) -> dict:
    """Whitelisted non-secret audit fields only — keys that could carry
    credentials are never read or printed."""
    return {
        "terminal.backend": _top_level_field(content, "terminal", "backend") or "(unset)",
        "streaming.enabled": _top_level_field(content, "streaming", "enabled") or "(unset)",
        "subprocess_compat": str(helper) if helper else "MISSING",
    }


def cmd_audit_exec() -> int:
    content = _read_config()
    helper = find_subprocess_compat()
    rep = audit_exec_report(content, helper)
    print("=" * 60)
    print("Hermes headless-exec audit (audit-exec / --check-headless)")
    print("=" * 60)
    state = "present" if CONFIG_PATH.is_file() else "MISSING"
    print(f"Config Path        : {CONFIG_PATH} ({state})")
    print(f"terminal.backend   : {rep['terminal.backend']}")
    print(f"streaming.enabled  : {rep['streaming.enabled']}")
    print(f"_subprocess_compat : {rep['subprocess_compat']}")
    if helper:
        print(">> [OK] Subprocess compat helper present - Windows headless flags centralized.")
    else:
        print(">> [WARN] _subprocess_compat.py not found - subprocess spawns may pop console windows.")
    print("=" * 60)
    return 0


def cmd_status():
    current = get_current_model()
    provider = get_model_field("provider") or "custom"
    base_url = get_model_field("base_url")
    local_providers = {"custom", "ollama", "auto", ""}
    is_api = provider not in local_providers or not _is_local_base_url(base_url)

    print("=" * 60)
    print("Hermes Agent GPU Model Status")
    print("=" * 60)
    print(f"Config Path   : {CONFIG_PATH}")
    print(f"Current Model : {current}")
    print(f"Provider      : {provider}")
    print(f"Base URL      : {base_url or '(provider default)'}")
    print(f"EXAONE_API_KEY: {'present' if env_key_present('EXAONE_API_KEY') else 'MISSING'}")
    if is_api:
        print(">> [API] Named/cloud provider route - no local VRAM use.")
    elif "30b" in current.lower():
        print(">> [WARNING] Heavy 30B model detected! High risk of GPU overload/reboot.")
    else:
        print(">> [OK] Model is within safe VRAM envelope for RTX 3090.")
    print("\n[Available Safe Models]:")
    for key, info in SAFE_MODELS.items():
        kind = "API" if info.get("provider", "custom").startswith("custom:") else "GPU"
        mark = (
            " (CURRENT)"
            if info["name"] == current and info.get("provider", "custom") == provider
            else ""
        )
        print(f"  - {key:<16} : {info['name']} [{kind}] ({info['size']}) - {info['desc']}{mark}")

    print("\n[Ollama Loaded State]:")
    print(get_ollama_status())
    print("=" * 60)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Hermes Agent Model Switcher")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_status = subparsers.add_parser("status", help="Show current model and safety status")
    p_status.add_argument("--check-headless", action="store_true",
                          help="Append the headless-exec audit (same checks as audit-exec)")

    subparsers.add_parser("audit-exec",
                          help="Headless/subprocess safety audit of config.yaml "
                               "(terminal.backend, streaming.enabled, _subprocess_compat.py) — no secrets")

    p_switch = subparsers.add_parser("switch", help="Switch default model in config.yaml")
    p_switch.add_argument("model", nargs="?", default="hermes4:14b-q5",
                          help="Model name or preset key (e.g. hermes4-14b, hermes3-8b, qwen3.5-9b, k-exaone-2.5, hermes4:14b-q5)")

    args = parser.parse_args(argv)

    if args.command == "status":
        cmd_status()
        if getattr(args, "check_headless", False):
            cmd_audit_exec()
        return 0

    if args.command == "audit-exec":
        return cmd_audit_exec()

    if args.command == "switch":
        target = args.model
        preset = SAFE_MODELS.get(target)
        model_name = preset["name"] if preset else target
        if preset and preset.get("requires_env"):
            var = preset["requires_env"]
            if env_key_present(var):
                print(f"[ENV] {var}: present (hasKey=True)")
            else:
                print(f"[WARN] {var} not found in env/registry/.env - API calls will fail until it is set.")
        success = switch_model(model_name, preset)
        if success:
            cmd_status()
            return 0
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
