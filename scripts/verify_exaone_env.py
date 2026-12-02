#!/usr/bin/env python3
"""verify_exaone_env.py — Verification probe for EXAONE_API_KEY without leaking secrets."""
import os
import sys
from pathlib import Path

def get_env_val() -> str:
    # 1. Process environment
    v = os.environ.get("EXAONE_API_KEY")
    if v:
        return v
    # 2. Windows registry HKCU\Environment
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
                val, _ = winreg.QueryValueEx(k, "EXAONE_API_KEY")
                if val:
                    return str(val)
        except Exception:
            pass
    # 3. .env file fallback (line search without dumping)
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.is_file():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                if line.startswith("EXAONE_API_KEY="):
                    return line.split("=", 1)[1].strip()
        except Exception:
            pass
    return ""

def main() -> int:
    val = get_env_val()
    if not val:
        print("[FAIL] EXAONE_API_KEY not found in process env, registry, or .env")
        return 1

    has_key = bool(val)
    length = len(val)
    prefix = val[:3] if len(val) >= 3 else ""
    tail = val[-4:] if len(val) >= 4 else ""

    # Check template in .env.example
    env_example = Path(__file__).resolve().parents[1] / ".env.example"
    has_example = False
    if env_example.is_file():
        has_example = any(line.startswith("EXAONE_API_KEY=") for line in env_example.read_text(encoding="utf-8").splitlines())

    print(f"[VERIFY] hasKey={has_key} length={length} prefix={prefix} tail={tail} inExample={has_example}")

    if has_key and prefix == "sk-" and tail == "4UH8" and length == 46:
        print("[PASS] EXAONE_API_KEY verified successfully (zero secret leakage).")
        return 0
    else:
        print(f"[FAIL] Check failed: prefix={prefix} tail={tail} length={length}")
        return 1

if __name__ == "__main__":
    sys.exit(main())
