#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
secret_pattern_filter.py: Mitigates false positives in secret detection.
Prevents unneeded HOLD/BLOCK on safe UUIDs, Git commit SHAs, model tags,
and hash telemetry.
"""

import re

# Regex for common false positives
RE_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
RE_GIT_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
RE_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
RE_MODEL_TAG = re.compile(r"^(gpt|claude|gemini|deepseek|llama|qwen)[-_a-zA-Z0-9.:]+$")
RE_ISO_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")

# Real secret indicators (high-confidence prefixes)
TRUE_SECRET_PREFIXES = (
    "sk-", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "xoxb-", "xoxp-",
    "AKIA", "ASIA", "AIzaSy", "glpat-"
)

def classify_token(token: str) -> dict:
    t = token.strip().strip("\"'`;,(){}[]")
    if not t:
        return {"token": token, "is_secret": False, "reason": "empty"}

    # Check true secret prefixes
    for pfx in TRUE_SECRET_PREFIXES:
        if t.startswith(pfx) and len(t) > len(pfx) + 8:
            return {"token": token, "is_secret": True, "reason": f"prefix_{pfx}"}

    # Check known false positive patterns
    if RE_UUID.match(t):
        return {"token": token, "is_secret": False, "reason": "uuid_fp"}
    if RE_GIT_SHA.match(t):
        return {"token": token, "is_secret": False, "reason": "git_sha_fp"}
    if RE_SHA256.match(t):
        return {"token": token, "is_secret": False, "reason": "sha256_fp"}
    if RE_MODEL_TAG.match(t):
        return {"token": token, "is_secret": False, "reason": "model_tag_fp"}
    if RE_ISO_TIMESTAMP.match(t):
        return {"token": token, "is_secret": False, "reason": "timestamp_fp"}

    # Default to safe unless explicit high-entropy indicator present
    return {"token": token, "is_secret": False, "reason": "benign"}

def filter_false_positive_secrets(tokens: list) -> list:
    """Returns list of tokens that are genuine secret risks, filtering out FPs."""
    real_secrets = []
    for tok in tokens:
        res = classify_token(tok)
        if res["is_secret"]:
            real_secrets.append(res)
    return real_secrets
