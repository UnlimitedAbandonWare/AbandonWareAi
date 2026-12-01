# -*- coding: utf-8 -*-
"""Shared fixtures for rationale-hub tests.

`hub_env` isolates the hub from the real repo and the real var/rationale-hub store:
every RAT_* path env var is pointed at pytest's tmp_path BEFORE rat_core/collect/hub_server
are (re)imported, because those modules bind paths at import time.
"""
import importlib
import sys
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parents[1]


@pytest.fixture()
def hub_env(tmp_path, monkeypatch):
    """(core, collect, hub_server, store, repo) all bound to tmp_path."""
    repo = tmp_path / "repo"
    repo.mkdir()
    store = tmp_path / "store"
    for name, val in {
        "RAT_ROOT": str(repo),
        "RAT_STORE": str(store),
        "RAT_TOOLS": str(tmp_path / "tools"),
        "RAT_DEVIN_RUNS": str(tmp_path / "runs"),
        "RAT_CODEX_RUNS": str(tmp_path / "cruns"),
        "RAT_DEVIN_QUEUE": str(tmp_path / "queue.md"),
        "RAT_DOWNLOADS": str(tmp_path / "dl"),
        "RAT_GIT": "git",
        "RAT_AGENT": "pytest-agent",
        "RAT_SESSION": "pytest",
    }.items():
        monkeypatch.setenv(name, val)
    if str(HUB) not in sys.path:
        sys.path.insert(0, str(HUB))
    for m in ("rat_core", "collect", "hub_server"):
        sys.modules.pop(m, None)
    core = importlib.import_module("rat_core")
    collect = importlib.import_module("collect")
    hs = importlib.import_module("hub_server")
    return core, collect, hs, store, repo
