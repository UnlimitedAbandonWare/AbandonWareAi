#!/usr/bin/env python3
"""Deterministic edit-impact classifier for demo-1 RAG verification flows.

The classifier is intentionally path-only and offline.  It separates edits that
can affect the runtime, build, deploy control plane, or active gate tests from
known non-blocking agent/documentation work.  Anything unknown fails closed as
blocking; for interface stability that conservative fallback is reported under
IMPACTS_RUNTIME_BUILD with an ``unknown-fail-closed`` reason in detailed rows.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import posixpath
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "awx.rag-edit-impact-classifier.v1"

IMPACTS_RUNTIME_BUILD = "IMPACTS_RUNTIME_BUILD"
IMPACTS_GATE_TEST = "IMPACTS_GATE_TEST"
IMPACTS_DEPLOY_CONTROL = "IMPACTS_DEPLOY_CONTROL"
UNRELATED_NON_BLOCKING = "UNRELATED_NON_BLOCKING"
BLOCKING_CATEGORIES = frozenset({
    IMPACTS_RUNTIME_BUILD,
    IMPACTS_GATE_TEST,
    IMPACTS_DEPLOY_CONTROL,
})

GATE_TESTS = (
    "com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest",
    "com.example.lms.service.FinalVerifierRuntimeContractTest",
    "com.example.lms.api.ChatApiMobileRestoreAndSearchFlagTest",
)
_GATE_TEST_FQCNS = frozenset(item.casefold() for item in GATE_TESTS)

DEPLOY_CONTROL_FILES = frozenset({
    "start-rag.bat",
    "close-rag.bat",
    "forcerestart-rag.bat",
    "port-aware-reload.bat",
    "scripts/chat_patch_verify_cycle.py",
    "scripts/vibe_chat_autorefresh.py",
    "scripts/start_rag_stack.ps1",
    "scripts/stop_rag_stack.ps1",
})

RUN_G2_RUNTIME_PREFIX = "run/g2-runtime"
RAG_SCRIPT_RE = re.compile(r"^scripts/rag_[^/]*\.py$")
JAVA_TEST_PATH_RE = re.compile(r"^src/[^/]*test/java/(.+)\.java$")
UNRELATED_SCRIPT_RE = re.compile(
    r"^scripts/(?:post_boot_[^/]*|git_ship[^/]*|gptpro_[^/]*)$"
)
WINDOWS_ABS_RE = re.compile(r"^[a-z]:/", re.IGNORECASE)
SELECTOR_PREFIX_RE = re.compile(r"^--tests(?:=|\s+)", re.IGNORECASE)

_ROOT_POSIX = posixpath.normpath(str(ROOT).replace("\\", "/"))
_ROOT_POSIX_CASEFOLD = _ROOT_POSIX.casefold().rstrip("/")


def normalize_path(path: object) -> str:
    """Return a lowercase repo-relative POSIX path without touching the disk.

    Absolute paths beneath this repository are relativized.  Paths outside the
    repository, parent traversals, empty values, and otherwise unrecognized
    shapes remain distinct enough to fail closed in the classifier.
    """
    raw = str(path or "").strip().strip("\"'").replace("\\", "/")
    if not raw:
        return ""
    raw = re.sub(r"/+", "/", raw)
    norm = posixpath.normpath(raw)
    if norm == ".":
        return ""

    is_absolute = norm.startswith("/") or bool(WINDOWS_ABS_RE.match(norm))
    if is_absolute:
        folded = norm.casefold()
        root_prefix = _ROOT_POSIX_CASEFOLD + "/"
        if folded == _ROOT_POSIX_CASEFOLD:
            return ""
        if folded.startswith(root_prefix):
            norm = norm[len(root_prefix):]
    while norm.startswith("./"):
        norm = norm[2:]
    if norm != "/":
        norm = norm.rstrip("/")
    return norm.casefold()


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def _is_runtime_build_path(path: str) -> bool:
    if _under(path, "main/java") or _under(path, "main/resources"):
        return True
    parts = path.split("/")
    if len(parts) == 1:
        base = parts[0]
        if base.startswith("build.gradle") or base.startswith("settings.gradle"):
            return True
        if base in {"gradle.properties", "gradle.lockfile"}:
            return True
    if path in {"gradle/libs.versions.toml", "gradle/spring-reliability.gradle.kts"}:
        return True
    return len(parts) == 2 and parts[0] == "app" and parts[1].startswith("build.gradle")


def _is_deploy_control_path(path: str) -> bool:
    if _under(path, RUN_G2_RUNTIME_PREFIX):
        return True
    if path in DEPLOY_CONTROL_FILES:
        return True
    return bool(RAG_SCRIPT_RE.fullmatch(path))


def java_test_fqcn(normalized_path: str) -> str:
    """Return the lowercase FQCN for a recognized Java test-source path."""
    match = JAVA_TEST_PATH_RE.fullmatch(normalized_path)
    if not match:
        return ""
    return match.group(1).replace("/", ".")


def _iter_selector_values(active_selectors: object) -> tuple[str, ...]:
    if active_selectors is None:
        return ()
    if isinstance(active_selectors, (str, bytes)):
        values = (active_selectors,)
    else:
        try:
            values = tuple(active_selectors)  # type: ignore[arg-type]
        except TypeError:
            values = (active_selectors,)
    return tuple(str(value) for value in values if str(value or "").strip())


def _clean_selector(selector: object) -> str:
    value = str(selector or "").strip().strip("\"'").replace("\\", "/")
    value = SELECTOR_PREFIX_RE.sub("", value).strip()
    return value.casefold()


def _selector_matches_java_test(path: str, selector: object) -> bool:
    fqcn = java_test_fqcn(path)
    if not fqcn:
        return False
    raw = _clean_selector(selector)
    if not raw:
        return False

    candidate = raw
    if "/" in raw or raw.endswith(".java"):
        selector_path = normalize_path(raw)
        if selector_path:
            if selector_path == path or fnmatch.fnmatchcase(path, selector_path):
                return True
            selector_fqcn = java_test_fqcn(selector_path)
            if selector_fqcn:
                candidate = selector_fqcn
    candidate = candidate.replace("/", ".")
    if candidate.endswith(".java"):
        candidate = candidate[:-len(".java")]

    simple = fqcn.rsplit(".", 1)[-1]
    if candidate in {fqcn, simple}:
        return True
    if fnmatch.fnmatchcase(fqcn, candidate) or fnmatch.fnmatchcase(simple, candidate):
        return True
    return (
        candidate.startswith(fqcn + ".")
        or candidate.startswith(fqcn + "#")
        or candidate.startswith(simple + ".")
        or candidate.startswith(simple + "#")
    )


def _is_gate_test_path(path: str, active_selectors: object = None) -> bool:
    fqcn = java_test_fqcn(path)
    if not fqcn:
        return False
    if fqcn in _GATE_TEST_FQCNS:
        return True
    return any(
        _selector_matches_java_test(path, selector)
        for selector in _iter_selector_values(active_selectors)
    )


RUNTIME_VAR_PREFIXES = (
    "var/meta-display-db",
    "var/central-coord",
    "var/chat-vibe-refresh",
    "var/rag-launcher",
    "var/agent-port-lease",
)


def _is_unrelated_nonblocking_path(path: str) -> bool:
    if any(_under(path, prefix) for prefix in RUNTIME_VAR_PREFIXES):
        return False
    if (
        _under(path, "docs")
        or _under(path, "data")
        or _under(path, "logs")
        or (_under(path, "run") and not _under(path, "run/g2-runtime"))
        or _under(path, ".agents")
        or _under(path, ".agent")
        or _under(path, "tools")
        or _under(path, "rule-breaker")
        or _under(path, "var")
    ):
        return True
    if _under(path, "src/test/js"):
        return True
    if UNRELATED_SCRIPT_RE.fullmatch(path):
        return True
    # The brief explicitly makes ordinary src/test/java edits non-blocking
    # unless they are one of the fixed gate tests or an active selector.  That
    # exception is intentionally narrower than arbitrary test source sets.
    return _under(path, "src/test/java")


def _classify_one(path: object, active_selectors: object = None) -> tuple[str, str, str]:
    normalized = normalize_path(path)
    if not normalized:
        return normalized, IMPACTS_RUNTIME_BUILD, "empty-fail-closed"
    if _is_runtime_build_path(normalized):
        return normalized, IMPACTS_RUNTIME_BUILD, "runtime-build-rule"
    if _is_deploy_control_path(normalized):
        return normalized, IMPACTS_DEPLOY_CONTROL, "deploy-control-rule"
    if _is_gate_test_path(normalized, active_selectors):
        return normalized, IMPACTS_GATE_TEST, "gate-or-active-test-rule"
    if _is_unrelated_nonblocking_path(normalized):
        return normalized, UNRELATED_NON_BLOCKING, "explicit-nonblocking-rule"
    return normalized, IMPACTS_RUNTIME_BUILD, "unknown-fail-closed"


def classify_path(path: object, active_selectors: object = None) -> str:
    """Classify one repository path into one of the four public categories."""
    return _classify_one(path, active_selectors)[1]


def _iter_paths(paths: object) -> list[object]:
    if paths is None:
        return []
    if isinstance(paths, (str, bytes)) or isinstance(paths, Path):
        return [paths]
    try:
        return list(paths)  # type: ignore[arg-type]
    except TypeError:
        return [paths]


def classify_path_detail(path: object, active_selectors: object = None) -> dict:
    """Return the machine-readable classification row for one path."""
    normalized, category, reason = _classify_one(path, active_selectors)
    return {
        "path": str(path or ""),
        "normalizedPath": normalized,
        "category": category,
        "blocking": category in BLOCKING_CATEGORIES,
        "reason": reason,
    }


def classify_scope(paths: object, active_selectors: object = None) -> str:
    """Classify a whole edit scope.

    A scope is non-blocking only when every path is explicitly non-blocking.
    Empty scopes and unknown paths fail closed as blocking.  Mixed blocking
    scopes report the strongest category in runtime/build, deploy-control,
    gate-test precedence order.
    """
    rows = [_classify_one(path, active_selectors) for path in _iter_paths(paths)]
    if not rows:
        return IMPACTS_RUNTIME_BUILD
    categories = {row[1] for row in rows}
    if categories == {UNRELATED_NON_BLOCKING}:
        return UNRELATED_NON_BLOCKING
    for category in (IMPACTS_RUNTIME_BUILD, IMPACTS_DEPLOY_CONTROL, IMPACTS_GATE_TEST):
        if category in categories:
            return category
    return IMPACTS_RUNTIME_BUILD


def _writer_paths(writer: object) -> list[object]:
    if isinstance(writer, (str, bytes)) or isinstance(writer, Path):
        return [writer]
    if isinstance(writer, (list, tuple, set)):
        return list(writer)
    if not isinstance(writer, Mapping):
        return []
    for key in ("changedPaths", "paths", "targetPaths", "plannedScope", "scope"):
        value = writer.get(key)
        if value is None:
            continue
        if isinstance(value, (str, bytes)) or isinstance(value, Path):
            return [value]
        try:
            return list(value)  # type: ignore[arg-type]
        except TypeError:
            return [value]
    return []


def partition_writers(writers: object, active_selectors: object = None) -> tuple[list[object], list[object]]:
    """Split writer records into ``(blocking, non_blocking)`` lists.

    ``writers`` may be an iterable of writer records or a mapping such as
    coop_verify's ``writers.all``; mapping values are partitioned while their
    input order is preserved.  A writer record can expose paths through
    ``changedPaths``, ``paths``, ``targetPaths``, ``plannedScope``, or ``scope``.
    Records without a usable non-empty path list fail closed as blocking.
    """
    if writers is None:
        return [], []
    if isinstance(writers, Mapping):
        items = list(writers.values())
    elif isinstance(writers, (str, bytes)) or isinstance(writers, Path):
        items = [writers]
    else:
        try:
            items = list(writers)  # type: ignore[arg-type]
        except TypeError:
            items = [writers]

    blocking: list[object] = []
    non_blocking: list[object] = []
    for writer in items:
        paths = _writer_paths(writer)
        category = classify_scope(paths, active_selectors)
        if category == UNRELATED_NON_BLOCKING:
            non_blocking.append(writer)
        else:
            blocking.append(writer)
    return blocking, non_blocking


def build_report(paths: object, active_selectors: object = None) -> dict:
    selectors = list(_iter_selector_values(active_selectors))
    rows = [classify_path_detail(path, selectors) for path in _iter_paths(paths)]
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["category"]] = counts.get(row["category"], 0) + 1
    scope = classify_scope([row["path"] for row in rows], selectors) if rows else IMPACTS_RUNTIME_BUILD
    return {
        "schemaVersion": SCHEMA,
        "scope": scope,
        "blocking": scope in BLOCKING_CATEGORIES,
        "failClosed": not rows or any(row["reason"].endswith("fail-closed") for row in rows),
        "counts": counts,
        "activeSelectors": selectors,
        "paths": rows,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Classify demo-1 edit paths by RAG verification impact.")
    parser.add_argument("--paths", nargs="*", default=[], help="repo-relative or repo-local absolute paths")
    parser.add_argument(
        "--active-selector",
        dest="active_selectors",
        action="append",
        default=[],
        help="active Gradle test selector; repeat for multiple selectors",
    )
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)

    report = build_report(args.paths, args.active_selectors)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        for row in report["paths"]:
            state = "blocking" if row["blocking"] else "non-blocking"
            print(f"{row['category']} {state} {row['normalizedPath'] or '<empty>'} {row['reason']}")
        print(f"scope={report['scope']} blocking={str(report['blocking']).lower()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
