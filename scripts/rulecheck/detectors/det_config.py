"""Detect explicit ProviderGuard/RuleBreak weakening and production cap increases.

Pure ChangedFile inspection; no config loading, evaluation, writes, or network.
"""
from __future__ import annotations

import re

from core import Finding


def _severity(rule_id: str, default="BLOCK") -> str:
    try:
        import catalog
        rule = catalog.get(rule_id)
        return rule.severity if rule and rule.severity in ("BLOCK", "WARN", "INFO") else default
    except (ImportError, OSError, ValueError, TypeError, AttributeError):
        return default


def _yaml_fields(text: str):
    """Track YAML section names without constructing arbitrary YAML objects."""
    parents = []
    for number, raw in enumerate(text.splitlines(), 1):
        match = re.match(r"^(\s*)([\w.-]+)\s*:\s*(.*?)\s*(?:#.*)?$", raw)
        if not match:
            continue
        indent, key, value = len(match[1]), match[2].lower().replace("_", "-"), match[3]
        while parents and parents[-1][0] >= indent:
            parents.pop()
        full = ".".join([p[1] for p in parents] + [key])
        yield number, full, value.strip()
        if not value:
            parents.append((indent, key))


def detect(changes):
    findings = []
    for cf in changes:
        path = cf.path.replace("\\", "/")
        if path.startswith(("src/test/", "scripts/rulecheck/tests/")):
            continue
        old, new = cf.old_text or "", cf.new_text or ""
        if path.endswith("ProviderGuardConfig.java"):
            if cf.old_text is not None and cf.new_text is None:
                findings.append(Finding("CONF-PROVIDER-GUARD-CONFIG", _severity("CONF-PROVIDER-GUARD-CONFIG"),
                                        path, 0, "Provider guard configuration was removed."))
            for line, text in cf.added_lines.items():
                if re.search(r"\b(?:enabled|validateToken|validationEnabled)\s*=\s*false\b", text):
                    findings.append(Finding("CONF-PROVIDER-GUARD-DISABLED", "BLOCK",
                                            path, line, "Provider guard was explicitly disabled."))
        if not path.lower().endswith((".yaml", ".yml", ".properties")):
            continue
        fields = list(_yaml_fields(new))
        if path.endswith(".properties"):
            fields = [(n, m[1].lower().replace("_", "-"), m[2].strip())
                      for n, text in enumerate(new.splitlines(), 1)
                      if (m := re.match(r"^\s*([\w.-]+)\s*=\s*(.*)", text))]
        previous = {key: value for _, key, value in _yaml_fields(old)}
        if path.endswith(".properties"):
            previous = {m[1].lower().replace("_", "-"): m[2].strip()
                        for text in old.splitlines() if (m := re.match(r"^\s*([\w.-]+)\s*=\s*(.*)", text))}
        for line, key, value in fields:
            if line not in cf.added_lines:
                continue
            if "rulebreak" in key or "rule-break" in key:
                if key.endswith((".token", "-token")) and value.strip("\"'") and "${" not in value:
                    rule = "CONF-RULEBREAK-TOKEN-VALIDATE"
                    findings.append(Finding(rule, _severity(rule), path, line,
                                            "RuleBreak token must use the existing secret flow; value omitted."))
                if "ttl" in key and re.fullmatch(r"-?\d+", value) and int(value) <= 0:
                    rule = "CONF-RULEBREAK-TTL"
                    findings.append(Finding(rule, _severity(rule), path, line,
                                            "RuleBreak expiry must remain finite and positive."))
            cap = re.search(r"(?:^|[.-])(?:top-k|max-docs|max-results|max-tokens)$", key)
            if ("prod" in path.lower() and cap and key in previous and
                    re.fullmatch(r"\d+", value) and re.fullmatch(r"\d+", previous[key]) and
                    int(value) > int(previous[key])):
                findings.append(Finding("CONF-PROD-CAP-INCREASE", "BLOCK", path, line,
                                        "Production retrieval cap increased; preserve the existing bound."))
    return findings
