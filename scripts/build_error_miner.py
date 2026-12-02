#!/usr/bin/env python3
"""scripts/build_error_miner.py — Deterministic Gradle/javac/Kotlin build error classifier.

Extracts:
1. Primary failure class: COMPILE_ERROR, TEST_FAILURE, GRADLE_DAEMON_ERROR, DEPENDENCY_MISSING, ACCESS_DENIED.
2. File, line number, and offending symbol/FQCN.
3. Sanitized root cause summary without dumping megabytes of log traces.

Stdlib only.
"""

import argparse
import importlib.util as _importlib_util
import json
import os
import re
import sys
from pathlib import Path

# Shared cp949/long-path helpers stay a soft dependency: importing this module
# must never mutate sys.stdout/sys.stderr (pytest capture teardown crashes on
# the old io.TextIOWrapper rebind). UTF-8 setup runs inside main() only.
try:
    _scripts_dir = str(Path(__file__).resolve().parent)
    if _scripts_dir not in sys.path:
        sys.path.append(_scripts_dir)
    import cp949_encoding_guard as _cp949_guard
except Exception:
    _cp949_guard = None

# Backward-compatibility exports for codex_work_checkpoint, coop_verify, safe_apply_patch, etc.
try:
    _tools_dir = Path(__file__).resolve().parents[1] / "tools"
    _tools_bem_path = _tools_dir / "build_error_miner.py"
    if _tools_bem_path.is_file():
        if str(_tools_dir) not in sys.path:
            sys.path.insert(0, str(_tools_dir))
        _spec = _importlib_util.spec_from_file_location("tools_build_error_miner", _tools_bem_path)
        if _spec and _spec.loader:
            _mod = _importlib_util.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
            PATTERNS = getattr(_mod, "PATTERNS", [])
            SECRET_FRAGMENT_RE = getattr(_mod, "SECRET_FRAGMENT_RE", re.compile(r""))
        else:
            PATTERNS = []
            SECRET_FRAGMENT_RE = re.compile(r"")
    else:
        PATTERNS = []
        SECRET_FRAGMENT_RE = re.compile(r"")
except Exception:
    PATTERNS = []
    SECRET_FRAGMENT_RE = re.compile(r"")

JAVAC_ERROR_RE = re.compile(r"^(.*?):(\d+):\s*error:\s*(.*)$", re.M)
GRADLE_TASK_FAIL_RE = re.compile(r"> Task (:\S+) FAILED", re.M)
TEST_FAIL_RE = re.compile(r"(\S+) > (\S+) FAILED", re.M)
ZIPFS_DENIED_RE = re.compile(r"ZipFS toRealPath AccessDeniedException|AccessDeniedException", re.I)


def classify_build_log(log_text: str) -> dict:
    classes = {}
    errors = []

    # Check for Access Denied / Jar lock
    if ZIPFS_DENIED_RE.search(log_text):
        classes["ACCESS_DENIED_ZIPFS"] = classes.get("ACCESS_DENIED_ZIPFS", 0) + 1

    # Check for javac errors
    javac_matches = JAVAC_ERROR_RE.findall(log_text)
    if javac_matches:
        classes["COMPILE_ERROR"] = len(javac_matches)
        for path, line_no, msg in javac_matches[:10]:
            errors.append({
                "type": "javac",
                "file": path.strip(),
                "line": int(line_no),
                "message": msg.strip(),
            })

    # Check for test failures
    test_matches = TEST_FAIL_RE.findall(log_text)
    if test_matches:
        classes["TEST_FAILURE"] = len(test_matches)
        for cls_name, test_name in test_matches[:10]:
            errors.append({
                "type": "test",
                "class": cls_name.strip(),
                "test": test_name.strip(),
            })

    # Check failed gradle tasks
    failed_tasks = GRADLE_TASK_FAIL_RE.findall(log_text)
    if failed_tasks:
        classes["TASK_FAILED"] = len(failed_tasks)

    # Determine primary class
    if "ACCESS_DENIED_ZIPFS" in classes:
        primary = "ACCESS_DENIED_ZIPFS"
    elif "COMPILE_ERROR" in classes:
        primary = "COMPILE_ERROR"
    elif "TEST_FAILURE" in classes:
        primary = "TEST_FAILURE"
    elif failed_tasks:
        primary = "GRADLE_TASK_FAILED"
    elif not log_text.strip():
        primary = "EMPTY_LOG"
    else:
        primary = "UNKNOWN_OR_SUCCESS"

    return {
        "ok": primary != "COMPILE_ERROR" and primary != "TEST_FAILURE" and primary != "ACCESS_DENIED_ZIPFS",
        "primary_class": primary,
        "class_counts": classes,
        "error_count": len(errors),
        "failed_tasks": failed_tasks,
        "sample_errors": errors[:5],
    }


def main(argv=None) -> int:
    if _cp949_guard is not None:
        _cp949_guard.ensure_utf8_streams()
    parser = argparse.ArgumentParser(description="Deterministic Build Error Miner")
    parser.add_argument("--log", help="Path to build log file")
    parser.add_argument("--text", help="Raw log text string")
    parser.add_argument("--json", action="store_true", help="Output compact JSON")
    args = parser.parse_args(argv)

    if args.log:
        p = Path(args.log)
        if not p.is_file():
            print(f"[ERROR] Log file not found: {args.log}", file=sys.stderr)
            return 1
        log_text = p.read_text(encoding="utf-8", errors="replace")
    elif args.text:
        log_text = args.text
    else:
        # Check standard location
        candidate = Path("build/reports/tests/test/index.html")
        candidate_log = Path("build/build.log")
        if candidate_log.is_file():
            log_text = candidate_log.read_text(encoding="utf-8", errors="replace")
        else:
            log_text = ""

    result = classify_build_log(log_text)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"=== Build Error Miner ===")
        print(f"Primary Class: {result['primary_class']}")
        print(f"Counts: {result['class_counts']}")
        if result['failed_tasks']:
            print(f"Failed Tasks: {result['failed_tasks']}")
        for err in result['sample_errors']:
            print(f" - [{err.get('type')}] {err.get('file', err.get('class'))}:{err.get('line', err.get('test'))} -> {err.get('message', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
