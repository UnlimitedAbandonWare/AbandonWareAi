# -*- coding: utf-8 -*-
"""Pluggable vision/image tool-call stub.

Reads only the NAME of the env var that would hold an API key
(PROCTK_VISION_KEY_ENV, default PROCTK_VISION_API_KEY).
Never prints the key value. Never reads .env / .secrets / auth.json.
Does not call JEV or any paid HTTP API (intentional stub).
"""
from __future__ import annotations

import os
from typing import Any

DEFAULT_KEY_ENV = "PROCTK_VISION_API_KEY"
NAME_ENV = "PROCTK_VISION_KEY_ENV"


def _key_env_name() -> str:
    raw = os.environ.get(NAME_ENV) or DEFAULT_KEY_ENV
    return raw.strip() or DEFAULT_KEY_ENV


def describe_screenshot(image_path: str) -> dict[str, Any]:
    env_name = _key_env_name()
    present = bool(os.environ.get(env_name))
    if not present:
        return {
            "ok": False,
            "error_class": "permission",
            "message": f"vision hook disabled; env {env_name} is not set",
            "provider": None,
            "image_path": image_path,
        }
    return {
        "ok": False,
        "error_class": "timeout",
        "message": "vision hook stub: network call not implemented (no JEV, no paid API)",
        "provider": "stub",
        "image_path": image_path,
    }
