"""Optional local review of changes to Java guard calls. Only fixed signal names leave this process."""
import http.client
import json
import os
from pathlib import Path
import re

from core import Finding
from detectors.det_java_guards import _strip_java

CONFIG = Path(__file__).with_name("semantic_config.json")
SIGNALS = {
    "GUARD-PROMPTBUILDER-BUILD": ("promptBuilder.build", "PromptContext"),
    "GUARD-FAILSOFT-PROVIDERS": ("catch", "throw", "return", "disabledReason"),
    "GUARD-SAFETY-GATES-BOUNDARY": ("CitationGate", "PIISanitizer", "DomainWhitelist", "FinalSigmoidGate"),
}


def _signals(text):
    code = "\n".join(_strip_java((text or "").splitlines(), keep_strings=False))
    return {name: len(re.findall(r"\b" + re.escape(name) + r"\b", code))
            for group in SIGNALS.values() for name in group}


def _request(settings, facts):
    endpoint = os.getenv("RULECHECK_SEMANTIC_ENDPOINT", settings["endpoint"])
    model = os.getenv("RULECHECK_SEMANTIC_MODEL", settings["model"])
    if endpoint.rstrip("/") != "http://127.0.0.1:11434/v1" or not re.fullmatch(r"[\w./:-]{1,100}", model):
        raise ValueError("local configuration required")
    prompt = ("Compare before and after Java guard counts. Flag likely lost prompt assembly, "
              "fallback returns replaced with throws, or missing safety gates. "
              'Return JSON {"findings":[{"rule_id":"..."}]} using only relevant IDs from '
              + json.dumps(SIGNALS) + ". Counts: " + json.dumps(facts))
    conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=min(60, max(1, settings["timeoutSec"])))
    try:
        conn.request("POST", "/v1/chat/completions", json.dumps({
            "model": model, "stream": False, "temperature": 0, "max_tokens": 256,
            "messages": [{"role": "user", "content": prompt}],
        }), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("local request unavailable")
        envelope = json.loads(response.read(65536))
        return json.loads(envelope["choices"][0]["message"]["content"])["findings"]
    finally:
        conn.close()


def review(changes):
    findings = []
    try:
        settings = json.loads(CONFIG.read_text("utf8"))
        limit = min(8, max(0, int(settings["maxCallsPerRun"])))
        calls = 0
        for change in changes:
            if not change.path.startswith("main/java/") or not change.path.endswith(".java"):
                continue
            old, new = _signals(change.old_text), _signals(change.new_text)
            changed = {k for k, v in SIGNALS.items() if any(old[n] != new[n] for n in v)}
            if not changed:
                continue
            if calls >= limit:
                findings.append(_notice("Review budget reached. Remaining candidates not inspected."))
                break
            calls += 1
            rows = _request(settings, {"before": old, "after": new})
            if not isinstance(rows, list) or not all(isinstance(r, dict) and r.get("rule_id") in changed for r in rows):
                raise ValueError("invalid findings")
            for key in sorted({r["rule_id"] for r in rows}):
                findings.append(Finding(key, "WARN", change.path, 0,
                                        "Review the changed guard calls and their fallback tests.", source="semantic"))
        if not calls and not findings:
            return [_notice("No eligible Java guard changes.")]
        return findings
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError, http.client.HTTPException):
        return findings + [_notice("Local review unavailable or invalid. Static checks retained.")]


def _notice(reason):
    return Finding("AGENT-SEMANTIC-NOT-RUN", "INFO", "<runner>", 0, "NOT_RUN: " + reason, source="semantic")
