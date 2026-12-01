#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""build_error_mitigator.py

Small, idempotent helper that applies known *build-error* mitigations based on
patterns matched in a Gradle build log.

Current scope (by design):
  - Gradle build file patching (e.g., add Lombok/FindBugs annotations) when a
    known pattern is detected.

Usage:
  python3 src/scripts/build_error_mitigator.py src/.internal/build_error_patterns/patterns.json build.log
  python -B scripts/build_error_mitigator.py --diagnose [--log-file build.log] [--exit-code 1] [--json]
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import sys
from typing import Any, Dict, List


AUTH_STATUS = re.compile(
    r'\b(?:http(?:/\d+(?:\.\d+)?|error|status|[ _-](?:status|error))?|'
    r'(?:terminal|debug_terminal_health)_http|status(?:[ _-]?code)?|response(?:[ _-]code)?)'
    r"[\s\"':=_(-]+(?:401|403|429)\b|"
    r"\b(?:401\s+Unauthorized|403\s+Forbidden|429\s+Too Many Requests)\b",
    re.IGNORECASE,
)
SPRING_FAILURE_RULES = (
    (
        "gradle_lock_busy",
        r"timeout waiting to lock|(?:could not|cannot|failed to) (?:acquire|lock)[^\r\n]{0,100}"
        r"(?:\block\b|\bcache\b)|gradle[_ -]lock[_ -]busy",
        "Confirm the Gradle lock owner has finished, then retry the build once.",
        r".\gradlew.bat --status",
        None,
    ),
    (
        "port_in_use",
        r"bindexception|address already in use|port \d+ (?:is|was) already in use|"
        r"port[_ -](?:in[_ -]use|conflict)|eaddrinuse|winerror 10048|debug_port_refused",
        "Use a fresh, owned isolated port before retrying once.",
        "Get-NetTCPConnection -State Listen",
        None,
    ),
    (
        "stale_jar_mismatch",
        r"stale[_ -](?:artifact|jar|build[_ -]id)|"
        r"(?:build[_ .-]*id|jar[_ -](?:hash|sha256))[^\r\n]{0,60}(?:mismatch|differs)|"
        r"runtime_binding_(?:changed_before_launch|jar_mismatch)",
        "Resolve the artifact identity mismatch and verify the intended JAR before starting it.",
        "python -B scripts/build_freshness_probe.py --json",
        "The selected artifact must change before retrying.",
    ),
    (
        "compile_error",
        r"compilation failed|execution failed for task [^\r\n]*:compile\w*|"
        r"error:\s*(?:cannot find symbol|package .* does not exist|incompatible types)|"
        r"\.(?:java|kt):\d+(?::\d+)?:?\s*error:|compile_(?:error|fail)",
        "Fix the first compiler error before compiling again.",
        r".\gradlew.bat compileJava --stacktrace",
        "The compiler reported an error that requires a fix.",
    ),
    (
        "jvm_startup_crash",
        r"could not create the java virtual machine|a fatal error has been detected by the java runtime|"
        r"error occurred during initialization of vm|(?:invalid|unrecognized) (?:maximum heap size|vm option)|"
        r"application_exited_before_ready|debug_application_exit|jvm_startup_crash|"
        r"unable to access jarfile|invalid or corrupt jarfile",
        "Inspect the first JVM startup error in the owned application log.",
        None,
        "Resolve the JVM startup error before restarting.",
    ),
    (
        "health_timeout",
        r"application_startup_timeout|debug_health_timeout|boot_timeout|"
        r"\b(?:health|readiness)[ _-]+(?:check[ _-]+)?(?:timed[ _-]+out|timeout)\b|"
        r"timed out[^\r\n]{0,80}(?:/actuator/health|readiness)",
        "Check the owned JVM and its readiness log before rerunning smoke.",
        None,
        "A timeout alone does not establish a transient failure.",
    ),
)


def _diagnosis(failure_class, action, command, no_retry_reason):
    return {
        "failureClass": failure_class,
        "retryable": no_retry_reason is None,
        "maxRetries": 1 if no_retry_reason is None else 0,
        "recommendedAction": action,
        "recommendedCommand": command,
        "doNotRetryReason": no_retry_reason,
    }


def classify_spring_cycle_failure(log_text, exit_code=None):
    """Classify an observed failure without performing mitigation."""
    if exit_code in (401, 403, 429) or AUTH_STATUS.search(log_text):
        return _diagnosis(
            "auth_rate_limit_no_retry", "Check authorization or provider limits before a new request.",
            None, "HTTP 401, 403 and 429 must not be retried.",
        )
    for failure_class, pattern, action, command, no_retry_reason in SPRING_FAILURE_RULES:
        if re.search(pattern, log_text, re.IGNORECASE):
            return _diagnosis(failure_class, action, command, no_retry_reason)
    return _diagnosis(
        "unknown", "Inspect the first failing stage and its log.",
        None, "No known retryable failure was identified.",
    )


def load_patterns(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def write_text(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def hash_value(value: Any) -> str:
    raw = "" if value is None else str(value)
    return "hash:" + hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]


def safe_error(error: BaseException) -> Dict[str, Any]:
    message = "" if error is None else str(error)
    return {
        "errorType": error.__class__.__name__ if error is not None else "unknown",
        "errorHash": hash_value(message),
        "errorLength": len(message),
    }


def patch_groovy(txt: str, injects: List[str]) -> str:
    """Inject dependency snippets into a Groovy build.gradle file."""
    if not injects:
        return txt
    missing_injects = [snippet for snippet in dict.fromkeys(injects) if snippet not in txt]
    if not missing_injects:
        return txt

    lines = txt.splitlines()
    dep_idx = None
    for i, line in enumerate(lines):
        if re.match(r"\s*dependencies\s*\{", line):
            dep_idx = i
            break

    snippet = []
    if "// injected by build_error_mitigator.py" not in txt:
        snippet.append("  // injected by build_error_mitigator.py")
    snippet.extend(f"  {dependency}" for dependency in missing_injects)
    if dep_idx is not None:
        lines[dep_idx + 1 : dep_idx + 1] = snippet
    else:
        lines.append("")
        lines.append("dependencies {")
        lines.extend(snippet)
        lines.append("}")

    # keep encoding consistent across environments
    if "tasks.withType(JavaCompile)" not in txt:
        lines.append("")
        lines.append("tasks.withType(JavaCompile).configureEach { options.encoding = 'UTF-8' }")

    return "\n".join(lines) + "\n"


def patch_kts(txt: str, injects: List[str]) -> str:
    """Inject dependency snippets into a Kotlin build.gradle.kts file."""
    if not injects:
        return txt
    missing_injects = [snippet for snippet in dict.fromkeys(injects) if snippet not in txt]
    if not missing_injects:
        return txt

    lines = txt.splitlines()
    dep_idx = None
    for i, line in enumerate(lines):
        if re.match(r"\s*dependencies\s*\{", line):
            dep_idx = i
            break

    snippet = []
    if "// injected by build_error_mitigator.py" not in txt:
        snippet.append("  // injected by build_error_mitigator.py")
    snippet.extend(f"  {dependency}" for dependency in missing_injects)
    if dep_idx is not None:
        lines[dep_idx + 1 : dep_idx + 1] = snippet
    else:
        lines.append("")
        lines.append("dependencies {")
        lines.extend(snippet)
        lines.append("}")

    if "tasks.withType<JavaCompile>()" not in txt:
        lines.append("")
        lines.append('tasks.withType<JavaCompile>().configureEach { options.encoding = "UTF-8" }')

    return "\n".join(lines) + "\n"


def diagnose_cli(argv: List[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Classify a Spring build or smoke failure without applying changes.")
    parser.add_argument("--diagnose", action="store_true", required=True)
    parser.add_argument("--log-file", help="UTF-8 log file. Defaults to stdin.")
    parser.add_argument("--exit-code", type=int)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        log_text = read_text(args.log_file) if args.log_file else sys.stdin.read()
    except OSError:
        parser.error("could not read diagnosis input")
    result = classify_spring_cycle_failure(log_text, args.exit_code)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for field, value in result.items():
            print(f"{field}: {value}")
    return 0


def main(argv: List[str]) -> int:
    if "--diagnose" in argv[1:]:
        return diagnose_cli(argv[1:])
    if len(argv) < 3:
        print("Usage: build_error_mitigator.py <patterns.json> <build.log>", file=sys.stderr)
        return 2

    patterns_json = argv[1]
    build_log = argv[2]

    db = load_patterns(patterns_json)
    log_txt = read_text(build_log)

    applied: List[Dict[str, Any]] = []

    for p in db.get("patterns", []):
        match_any = p.get("match_any", [])
        if not match_any:
            continue

        if not any(re.search(rx, log_txt, re.IGNORECASE | re.MULTILINE) for rx in match_any):
            continue

        for act in p.get("actions", []):
            if act.get("type") != "patch_gradle":
                continue

            targets = act.get("targets", ["**/build.gradle", "**/build.gradle.kts"])
            injects_groovy = act.get("inject", {}).get("groovy", [])
            injects_kts = act.get("inject", {}).get("kts", [])

            paths: List[str] = []
            for t in targets:
                paths.extend(glob.glob(t, recursive=True))

            for path in sorted(set(paths)):
                try:
                    txt = read_text(path)
                    if path.endswith(".kts"):
                        new_txt = patch_kts(txt, injects_kts)
                    else:
                        new_txt = patch_groovy(txt, injects_groovy)

                    if new_txt != txt:
                        write_text(path, new_txt)
                        applied.append({"pattern": p.get("id"), "file": path})
                except Exception as e:
                    applied.append({"pattern": p.get("id"), "file": path, **safe_error(e)})

    out = {
        "applied": applied,
        "patterns_considered": [p.get("id") for p in db.get("patterns", [])],
    }

    # Keep a latest report under src/ for quick inspection (matches README.buildfix.md)
    os.makedirs("src", exist_ok=True)
    with open("src/AUTO_BUILD_FIX_REPORT__latest.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
