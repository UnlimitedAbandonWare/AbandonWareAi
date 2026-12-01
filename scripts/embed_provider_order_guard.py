#!/usr/bin/env python3
"""Read-only guard for the embedding API-first policy.

SSOT: docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md
Machine order: configs/api-routing.yaml -> embedding.order
    [api-primary, api-secondary, ollama-local], dimension_lock: true.

Exit codes: 0 PASS, 1 FAIL, 2 WARN.
--strict escalates the app-defaults WARN (Ollama default still active) to FAIL.
No prompts, no writes, no secrets: only file paths, counts and env var *names*
are reported.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:
    import yaml  # PyYAML is present in this checkout's tooling env
except ImportError:  # pragma: no cover - fallback keeps guard usable
    yaml = None

# Intentional local opt-ins; only exempt while the product local profile stays API-first.
ALLOWED_LOCAL_DEFAULTS = {
    "main/resources/application-llm.yaml",
    "main/resources/application-local-llm.yml",
}

SSOT_REF = "docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md"
ROUTING_YAML = "configs/api-routing.yaml"
NOISE_FILTER = "main/java/ai/abandonware/nova/boot/log/NovaNoiseTurboFilter.java"

LOCAL_DEFAULT_TOKENS = {"ollama", "local", "ollama_local", "ollama-local",
                        "local_ollama", "local-ollama"}
ENV_DEFAULT_RE = re.compile(r"\$\{[^}:]+:([^}]*)\}")
ENV_NODEEFAULT_RE = re.compile(r"^\$\{[^}:]+\}$")

EMBED_TOKEN = re.compile(r"embed|임베딩", re.IGNORECASE)
LOCAL_FIRST_TOKEN = re.compile(
    r"로컬\s*우선|local[\s_-]*first|ollama\s*우선|ollama[\s_-]*first"
    r"|3090[\s_-]*local|로컬\s*기본|stay\s*3090|keep[^\n]{0,20}3090"
    r"|retain[^\n]{0,20}3090|3090[^\n]{0,8}로컬",
    re.IGNORECASE)
ALLOW_MARKER = re.compile(
    r"폐기|retired|obsolete|superseded|no longer|deprecated|do not"
    r"|쓰지\s*않|금지|DEMO1-EMBEDDING-API-FIRST",
    re.IGNORECASE)

WORDING_FILES = [
    "AGENTS.md", "GEMINI.md",
    "docs/API_ROUTING_SPEC.md", "docs/PROJECT_STATUS.md",
    "docs/PROTOTYPE_LIGHT.md", "docs/GROKBOT_BOT_RULES.md",
    "docs/EMBEDDING_FAILOVER_ADVANCED.md",
    ".devin/RULES_SSOT.md",
]
WORDING_GLOBS = [
    "docs/agents-rules/*.md",
    ".agents/skills/**/SKILL.md",
    ".agents/skills/**/skill.md",
    ".agents/skills/**/references/*.md",
    ".windsurf/rules/*.md",
    ".devin/rules/*.md",
    ".grok/rules/*.md",
]

DIM_SURFACES = re.compile(
    r"META_EMB_DIM|EMBED_TRACE|dimension-guard|dimensionGuard|matryoshka",
    re.IGNORECASE)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _resolve_default(raw: str) -> tuple[str, str]:
    """Return (kind, value). kind: literal|env-default|env-nodefault."""
    raw = raw.strip().strip('"').strip("'")
    match = ENV_DEFAULT_RE.search(raw)
    if match:
        return "env-default", match.group(1).strip().strip('"').strip("'")
    if ENV_NODEEFAULT_RE.match(raw):
        return "env-nodefault", ""
    return "literal", raw


def _is_local(value: str) -> bool:
    return value.strip().lower().replace(" ", "") in LOCAL_DEFAULT_TOKENS


def _embedding_provider_defaults_yaml(text: str) -> list[str]:
    """Extract resolved embedding provider defaults from a YAML document."""
    if yaml is None:
        return _embedding_provider_defaults_lines(text)
    try:
        data = yaml.safe_load(text)
    except Exception:
        return _embedding_provider_defaults_lines(text)
    found = []

    def walk(node, embed_ancestor=False):
        if isinstance(node, dict):
            for key, val in node.items():
                key_s = str(key).lower()
                child_embed = embed_ancestor or "embed" in key_s
                if key_s == "provider" and embed_ancestor:
                    kind, default = _resolve_default(str(val))
                    if kind != "env-nodefault":
                        found.append(default)
                else:
                    walk(val, child_embed)
        elif isinstance(node, list):
            for item in node:
                walk(item, embed_ancestor)

    walk(data)
    return found


def _embedding_provider_defaults_lines(text: str) -> list[str]:
    """Line-based fallback for .properties files and unparsable YAML."""
    found = []
    embed_scope = re.compile(r"^\s*([\w.-]*embed[\w.-]*)\s*[:=]", re.IGNORECASE)
    provider_key = re.compile(
        r"^\s*(?:[\w.-]*\.)?provider\s*[:=]\s*(.+?)\s*$", re.IGNORECASE)
    flat_prop = re.compile(
        r"^\s*[\w.-]*embed[\w.-]*\.provider\s*[=:]\s*(.+?)\s*$", re.IGNORECASE)
    in_embed = False
    base_indent = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = flat_prop.match(line)
        if match:
            kind, default = _resolve_default(match.group(1))
            if kind != "env-nodefault":
                found.append(default)
            continue
        indent = len(line) - len(line.lstrip())
        if embed_scope.match(line) and not in_embed:
            in_embed, base_indent = True, indent
            continue
        if in_embed and indent <= base_indent and stripped:
            in_embed = False
        if in_embed:
            match = provider_key.match(line)
            if match:
                kind, default = _resolve_default(match.group(1))
                if kind != "env-nodefault":
                    found.append(default)
    return found


def check_app_defaults(root: Path) -> dict:
    """(1) Active application*.yml embedding provider default == ollama."""
    candidates = []
    for base in (root / "main" / "resources", root / "config"):
        if base.is_dir():
            for pattern in ("application*.yml", "application*.yaml",
                            "application*.properties"):
                candidates.extend(base.glob(pattern))
    flagged, checked, intentional = [], [], []
    product_defaults = _embedding_provider_defaults_yaml(
        _read(root / "main/resources/application-local.yml"))
    product_api_first = bool(product_defaults) and all(
        value.lower() in {"openai", "gateway"} for value in product_defaults)
    for path in sorted(set(candidates)):
        text = _read(path)
        if not text:
            continue
        checked.append(path)
        if path.suffix == ".properties":
            defaults = _embedding_provider_defaults_lines(text)
        else:
            defaults = _embedding_provider_defaults_yaml(text)
        for default in defaults:
            if _is_local(default):
                rel = path.relative_to(root).as_posix()
                finding = f"{rel}(provider default={default})"
                if (rel in ALLOWED_LOCAL_DEFAULTS
                        and [value for value in defaults if _is_local(value)] == ["ollama"]
                        and product_api_first):
                    intentional.append(finding)
                else:
                    flagged.append(finding)
    verdict = "WARN" if flagged else "PASS"
    detail = (f"{len(flagged)} local/Ollama embedding provider default(s) "
              f"across {len(checked)} application config file(s); "
              f"{len(intentional)} intentional local opt-in default(s) "
              "shadowed by the API-first local profile")
    return {"name": "app_defaults", "verdict": verdict, "detail": detail,
            "files": flagged, "intentional_local_defaults": intentional}


def check_stale_wording(root: Path) -> dict:
    """(2) Deprecated local-first embed phrasing without an SSOT pointer."""
    files = set()
    for rel in WORDING_FILES:
        path = root / rel
        if path.is_file():
            files.add(path)
    for pattern in WORDING_GLOBS:
        files.update(root.glob(pattern))
    ssot = (root / SSOT_REF).resolve()
    findings = []
    for path in sorted(files):
        if path.resolve() == ssot:
            continue  # the SSOT legitimately quotes retired phrasing
        lines = _read(path).splitlines()
        for idx, line in enumerate(lines):
            if not (EMBED_TOKEN.search(line) and LOCAL_FIRST_TOKEN.search(line)):
                continue
            window = "\n".join(lines[max(0, idx - 1):idx + 2])
            if ALLOW_MARKER.search(window):
                continue
            findings.append(f"{path.relative_to(root).as_posix()}:L{idx + 1}")
    verdict = "FAIL" if findings else "PASS"
    detail = (f"{len(findings)} stale local-first embed line(s) without "
              f"{SSOT_REF} pointer")
    return {"name": "stale_wording", "verdict": verdict, "detail": detail,
            "files": findings}


def check_api_routing_order(root: Path) -> dict:
    """(3) configs/api-routing.yaml embedding.order first entry != ollama."""
    path = root / ROUTING_YAML
    if not path.is_file():
        return {"name": "api_routing_order", "verdict": "WARN",
                "detail": f"{ROUTING_YAML} missing", "files": []}
    order, dim_lock = None, None
    if yaml is not None:
        try:
            data = yaml.safe_load(_read(path)) or {}
            block = data.get("embedding") if isinstance(data, dict) else None
            if isinstance(block, dict):
                order, dim_lock = block.get("order"), block.get("dimension_lock")
        except Exception:
            order = None
    if order is None:  # line fallback / missing block
        text = _read(path)
        match = re.search(r"(?ms)^embedding:\s*?^\s+order:\s*\[([^\]]+)\]", text)
        if match:
            order = [item.strip().strip('"').strip("'")
                     for item in match.group(1).split(",")]
        dim_match = re.search(r"(?ms)^embedding:.*?^\s+dimension_lock:\s*(\w+)",
                              text)
        if dim_match and dim_lock is None:
            dim_lock = dim_match.group(1).lower() == "true"
    if not order:
        return {"name": "api_routing_order", "verdict": "WARN",
                "detail": "embedding.order missing in "
                          f"{ROUTING_YAML} (SSOT drift)",
                "files": [ROUTING_YAML]}
    first = str(order[0]).strip().lower()
    notes = []
    if dim_lock is not True:
        notes.append("dimension_lock is not true")
    if _is_local(first) or first.startswith("ollama"):
        return {"name": "api_routing_order", "verdict": "FAIL",
                "detail": f"embedding.order first entry is local: {order[0]}"
                          + ("; " + "; ".join(notes) if notes else ""),
                "files": [ROUTING_YAML]}
    if not first.startswith("api"):
        verdict = "WARN"
        notes.insert(0, f"first entry unrecognized: {order[0]}")
    else:
        verdict = "WARN" if notes else "PASS"
        if not notes:
            notes.append(f"order={list(order)} dimension_lock={dim_lock}")
    return {"name": "api_routing_order", "verdict": verdict,
            "detail": "; ".join(notes), "files": [ROUTING_YAML]}


def check_dimension_visibility(root: Path) -> dict:
    """(4) NovaNoiseTurboFilter hides dimension mismatch with no other
    dimension-lock signal -> WARN."""
    filter_path = root / NOISE_FILTER
    filter_text = _read(filter_path)
    suppresses = ("dimension mismatch" in filter_text and "DENY" in filter_text)
    if not suppresses:
        return {"name": "dimension_visibility", "verdict": "PASS",
                "detail": "no dimension-mismatch suppression detected",
                "files": []}
    surfaces = []
    java_root = root / "main" / "java"
    if java_root.is_dir():
        for path in java_root.rglob("*.java"):
            if path == filter_path:
                continue
            if DIM_SURFACES.search(_read(path)):
                surfaces.append(path.relative_to(root).as_posix())
    if surfaces:
        return {"name": "dimension_visibility", "verdict": "PASS",
                "detail": (f"mismatch suppression exists but {len(surfaces)} "
                           "dimension signal surface(s) found"),
                "files": surfaces[:8]}
    return {"name": "dimension_visibility", "verdict": "WARN",
            "detail": ("NovaNoiseTurboFilter suppresses dimension mismatch "
                       "and no alternate dimension-lock signal was found"),
            "files": [NOISE_FILTER]}


CHECKS = (check_app_defaults, check_stale_wording, check_api_routing_order,
          check_dimension_visibility)


def run(root: Path, strict: bool) -> tuple[int, list[dict]]:
    results = [check(root) for check in CHECKS]
    if strict:
        for result in results:
            if result["name"] == "app_defaults" and result["verdict"] == "WARN":
                result["verdict"] = "FAIL"
                result["detail"] += " (--strict)"
    severity = {"PASS": 0, "WARN": 1, "FAIL": 2}
    worst = max(severity[result["verdict"]] for result in results)
    return worst, results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only guard: embedding provider order must be "
                    "API-first (see docs/agents-rules/"
                    "DEMO1-EMBEDDING-API-FIRST.md). Exit 0/1/2 = PASS/FAIL/WARN.")
    parser.add_argument("--root", default=".", help="repository root")
    parser.add_argument("--strict", action="store_true",
                        help="treat active Ollama app defaults as FAIL")
    parser.add_argument("--json", action="store_true",
                        help="emit only the one-line JSON verdict")
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

    root = Path(args.root).resolve()
    rank, results = run(root, args.strict)
    status = {0: "PASS", 1: "WARN", 2: "FAIL"}[rank]
    exit_code = {"PASS": 0, "FAIL": 1, "WARN": 2}[status]
    payload = {"status": status, "exit": exit_code, "strict": args.strict,
               "ssot": SSOT_REF, "checks": results}
    print(json.dumps(payload, ensure_ascii=True))
    if not args.json:
        for result in results:
            print(f"{result['verdict']:>4}  {result['name']}: {result['detail']}")
            for file_ref in result["files"]:
                print(f"      - {file_ref}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
