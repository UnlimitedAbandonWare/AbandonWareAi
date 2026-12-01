#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
repo_root_anchor.py: Canonical repository root resolution and enforcement.
Prevents CWD drift errors when subagents or commands run from Temp or child paths.
"""

import os
import sys

CANONICAL_DEFAULT = r"C:\AbandonWare\demo-1\demo-1\src"

def resolve_repo_root(start_dir=None):
    """Walks upwards from start_dir to find repo root markers, defaulting to canonical root."""
    if start_dir is None:
        start_dir = os.getcwd()

    cur = os.path.abspath(start_dir)
    while True:
        # Check markers
        if (os.path.exists(os.path.join(cur, "AGENTS.md")) and
            os.path.exists(os.path.join(cur, "settings.gradle"))):
            return cur

        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent

    # Fallback to canonical default if present
    if os.path.exists(CANONICAL_DEFAULT):
        return os.path.abspath(CANONICAL_DEFAULT)

    return os.path.abspath(start_dir)

def ensure_repo_root():
    """Changes current working directory to the resolved repo root."""
    root = resolve_repo_root()
    os.chdir(root)
    return root

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--ensure":
        root = ensure_repo_root()
        print(root)
    else:
        root = resolve_repo_root()
        print(root)
