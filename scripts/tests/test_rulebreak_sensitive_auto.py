"""Static contract checks for RuleBreak sensitive/unauthorized auto-activation.

Verifies (offline, no build):
- RuleBreakEvaluator.java declares evaluateAutoActivation + autoActivationReason
  and detects the declared attributes, headers and 401/403 error-status names.
- Auto path applies RuleBreakPolicy.SAFE_EXPLORE and records
  traceDecision("auto_activated", ...) only — no raw header/secret values.
- RuleBreakEvaluatorTest.java contains the new auto-activation tests.
- docs/agents-rules/DEMO1-RULEBREAK-SENSITIVE-UNAUTHORIZED-AUTO.md documents the
  ensemble (Sol 6.1 / Exaone), the local RTX 3090 judge node, and secret hygiene.

Run: python -B scripts/tests/test_rulebreak_sensitive_auto.py
Exit 0 = all checks passed; 1 = a check disagreed.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "main/java/com/example/lms/guard/rulebreak/RuleBreakEvaluator.java"
TEST = ROOT / "src/test/java/com/example/lms/guard/rulebreak/RuleBreakEvaluatorTest.java"
DOC = ROOT / "docs/agents-rules/DEMO1-RULEBREAK-SENSITIVE-UNAUTHORIZED-AUTO.md"

results = []


def check(label, ok, detail=""):
    results.append(ok)
    print(("PASS" if ok else "FAIL"), label, "" if ok else "(%s)" % detail)
    return ok


def read(p):
    return p.read_text(encoding="utf-8") if p.exists() else ""


src = read(EVAL)
tst = read(TEST)
doc = read(DOC)

check("evaluator file exists", EVAL.exists(), str(EVAL))
check("test file exists", TEST.exists(), str(TEST))
check("policy doc exists", DOC.exists(), str(DOC))

# --- evaluator contract ----------------------------------------------------
check("declares evaluateAutoActivation(HttpServletRequest)",
      re.search(r"public\s+RuleBreakContext\s+evaluateAutoActivation\s*\(\s*HttpServletRequest", src) is not None)
check("declares autoActivationReason(HttpServletRequest)",
      re.search(r"public\s+String\s+autoActivationReason\s*\(\s*HttpServletRequest", src) is not None)

for attr in ("rulebreak.sensitive", "rulebreak.unauthorized", "security.sensitive_context"):
    check("detects attribute %r" % attr, attr in src)
for hdr in ("X-RuleBreak-Sensitive", "X-Sensitive-Context", "X-RuleBreak-Unauthorized"):
    check("detects header %r" % hdr, hdr in src)
for st in ("jakarta.servlet.error.status_code", "javax.servlet.error.status_code"):
    check("reads error status attribute %r" % st, st in src)

check("401 auto_unauthorized_access", "auto_unauthorized_access" in src and "401" in src)
check("403 auto_unauthorized_access", "403" in src)
check("reason auto_sensitive_key_operation", "auto_sensitive_key_operation" in src)
check("decision auto_activated", '"auto_activated"' in src)
check("auto path policy SAFE_EXPLORE",
      re.search(r"evaluateAutoActivation[\s\S]*?RuleBreakPolicy\.SAFE_EXPLORE", src) is not None)
check("auto path records traceDecision",
      re.search(r'evaluateAutoActivation[\s\S]*?traceDecision\(\s*"auto_activated"', src) is not None)
check("wired into evaluateFromHeaders",
      re.search(r"evaluateFromHeaders[\s\S]*?evaluateAutoActivation", src) is not None)
check("token path still gated by isMissing", "ConfigValueGuards.isMissing(requestToken)" in src)
check("SHA-256 hash retained", "SHA-256" in src)
check("SafeRedactor used for trace",
      "SafeRedactor.hash12" in src and "SafeRedactor.traceLabelOrFallback" in src)

# --- no raw secret plumbing -------------------------------------------------
check("auto activation passes no requestToken",
      re.search(r'evaluateAutoActivation[\s\S]*?traceDecision\([^;]*null\s*\)', src) is not None
      or re.search(r'traceDecision\("auto_activated",\s*reason,\s*policy,\s*requestId,\s*sessionId,\s*null\)', src) is not None)
check("no getHeader value piped into TraceStore.put",
      re.search(r"TraceStore\.put\([^)]*getHeader", src) is None)

# --- test file contract -----------------------------------------------------
for m in ("sensitiveAndUnauthorizedKeySignalsAutoActivate",
          "unauthorized401And403AutoActivate",
          "autoActivationNeverRecordsRawSignalOrSecretValues"):
    check("test method %s" % m, m in tst)
check("test asserts auto_activated decision", '"auto_activated"' in tst)
check("test asserts auto_sensitive_key_operation", '"auto_sensitive_key_operation"' in tst)
check("test asserts auto_unauthorized_access", '"auto_unauthorized_access"' in tst)
check("test asserts SAFE_EXPLORE policy", "RuleBreakPolicy.SAFE_EXPLORE" in tst)

# --- doc contract -----------------------------------------------------------
for needle in ("SAFE_EXPLORE", "auto_sensitive_key_operation", "auto_unauthorized_access",
               "401", "403", "Sol 6.1", "Exaone", "RTX 3090", "11434",
               "SHA-256", "hash12"):
    check("doc mentions %r" % needle, needle in doc)

print("---")
failed = results.count(False)
print("total=%d pass=%d fail=%d" % (len(results), len(results) - failed, failed))
sys.exit(1 if failed else 0)
