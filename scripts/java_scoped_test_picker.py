#!/usr/bin/env python3
"""Map active demo-1 Java/resource changes to focused Gradle test commands.

The picker deliberately uses only deterministic local evidence: path shape,
Java package/class names, static references in test sources, and the custom
test source-set lists in build.gradle.kts. It never emits a bare ``:test`` or
``:chatUiTest`` invocation; every command carries at least one ``--tests``
selector. GATE_TESTS are not inferred as ordinary matches. They are prepended
in their canonical order only when ``target == 'main'``.

Exit codes: 0 = at least one focused command emitted, 2 = usage/input error,
4 = no applicable test selector found.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "awx.java-scoped-test-picker.v1"

GATE_TESTS = (
    "com.example.lms.service.ChatWorkflowFinalVerificationReleaseGateTest",
    "com.example.lms.service.FinalVerifierRuntimeContractTest",
    "com.example.lms.api.ChatApiMobileRestoreAndSearchFlagTest",
)

MAIN_JAVA_PREFIX = "main/java/com/example/lms/"
MAIN_RESOURCES_PREFIX = "main/resources/"
TEST_SOURCE_ROOTS = (
    ("src/test/java", ":test", "test"),
    ("src/chatUiTest/java", ":chatUiTest", "chatUiTest"),
)
CUSTOM_SOURCESET_LISTS = {
    "gatewaySecurityTestSources": ":gatewaySecurityTest",
    "crossSubsystemContractTestSources": ":crossSubsystemContractTest",
}
TASK_ORDER = (
    ":test",
    ":gatewaySecurityTest",
    ":crossSubsystemContractTest",
    ":chatUiTest",
)
HOST_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z0-9_.]+)\s*;", re.MULTILINE)
IMPORT_RE = re.compile(
    r"^\s*import\s+(?:static\s+)?([A-Za-z0-9_.]+)(?:\.\*)?\s*;",
    re.MULTILINE,
)
SENSITIVE_MARKERS = (
    ".env",
    "auth.json",
    "credential",
    "keystore",
    "secret",
    "token",
)
GENERIC_RESOURCE_STEMS = {
    "application",
    "application-dev",
    "application-example",
    "application-prod",
    "application-test",
}


@dataclass(frozen=True)
class ChangedInput:
    original: str
    path: str
    kind: str
    status: str
    reason: str = ""
    package: str = ""
    stem: str = ""
    fqcn: str = ""
    resource_path: str = ""


@dataclass(frozen=True)
class TestEntry:
    path: str
    root_label: str
    default_task: str
    package: str
    stem: str
    fqcn: str
    text: str
    imports: frozenset
    task: str


@dataclass(frozen=True)
class Match:
    entry: TestEntry
    score: int
    reasons: tuple
    input_path: str


@dataclass
class SelectedTest:
    fqcn: str
    path: str
    task: str
    score: int = 0
    reasons: set = field(default_factory=set)
    inputs: set = field(default_factory=set)


def sensitive_path(path: str) -> bool:
    lowered = path.replace("\\", "/").lower()
    parts = [part for part in lowered.split("/") if part]
    return any(marker in part for part in parts for marker in SENSITIVE_MARKERS)


def normalize_changed_path(raw: str, root: Path) -> str:
    value = str(raw or "").strip().strip('"').strip("'")
    if not value:
        return ""
    value = value.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", value) or value.startswith("//"):
        try:
            value = Path(value).resolve().relative_to(root.resolve()).as_posix()
        except (OSError, ValueError):
            return value
    while value.startswith("./"):
        value = value[2:]
    value = posixpath.normpath(value)
    if value == ".":
        return ""
    if value.startswith("src/main/java/") or value.startswith("src/main/resources/"):
        value = value[4:]
    return value


def describe_changed_path(raw: str, root: Path) -> ChangedInput:
    rel = normalize_changed_path(raw, root)
    if not rel:
        return ChangedInput(str(raw), rel, "invalid", "ignored", "empty-path")
    if rel.startswith("../") or rel == "..":
        return ChangedInput(str(raw), rel, "invalid", "ignored", "outside-root")
    lower = rel.lower()
    if lower.startswith(MAIN_JAVA_PREFIX):
        if not lower.endswith(".java"):
            return ChangedInput(str(raw), rel, "java", "ignored", "not-a-java-file")
        parts = rel.split("/")
        stem = parts[-1][:-5]
        if stem in {"package-info", "module-info"}:
            return ChangedInput(str(raw), rel, "java", "ignored", "non-compilation-unit")
        package = ".".join(parts[2:-1])
        fqcn = package + "." + stem if package else stem
        return ChangedInput(
            str(raw), rel, "java", "in-scope", "",
            package=package, stem=stem, fqcn=fqcn,
        )
    if lower.startswith(MAIN_RESOURCES_PREFIX):
        resource_path = rel[len(MAIN_RESOURCES_PREFIX):]
        if not resource_path or resource_path.endswith("/"):
            return ChangedInput(str(raw), rel, "resource", "ignored", "resource-directory")
        return ChangedInput(
            str(raw), rel, "resource", "in-scope", "",
            resource_path=resource_path,
        )
    if lower.startswith("main/java/"):
        return ChangedInput(str(raw), rel, "java", "ignored", "outside-com-example-lms")
    return ChangedInput(str(raw), rel, "unknown", "ignored", "outside-picker-scope")


def read_text_lossy(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def parse_isolated_test_tasks(root: Path) -> dict:
    build_file = root / "build.gradle.kts"
    if not build_file.is_file():
        return {}
    try:
        text = read_text_lossy(build_file)
    except OSError:
        return {}
    mapping = {}
    for variable, task in CUSTOM_SOURCESET_LISTS.items():
        match = re.search(
            r"val\s+" + re.escape(variable) + r"\s*=\s*listOf\((.*?)\)",
            text,
            re.DOTALL,
        )
        if not match:
            continue
        for source_path in re.findall(r"[\"']([^\"']+\.java)[\"']", match.group(1)):
            posix = source_path.replace("\\", "/")
            fqcn = posix[:-len(".java")].replace("/", ".")
            mapping[posix] = task
            mapping[fqcn] = task
    return mapping


def package_from_text(text: str, root_prefix: str, rel_path: str) -> str:
    match = PACKAGE_RE.search(text)
    if match:
        return match.group(1)
    parent = posixpath.dirname(rel_path)
    if parent.startswith(root_prefix + "/"):
        parent = parent[len(root_prefix) + 1:]
        return parent.replace("/", ".")
    return ""


def load_test_index(root: Path) -> list:
    custom_tasks = parse_isolated_test_tasks(root)
    entries = []
    for root_prefix, default_task, label in TEST_SOURCE_ROOTS:
        base = root / root_prefix
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.java")):
            rel = path.relative_to(root).as_posix()
            if sensitive_path(rel) or not path.name.endswith(("Test.java", "Tests.java")):
                continue
            try:
                text = read_text_lossy(path)
            except OSError:
                continue
            package = package_from_text(text, root_prefix, rel)
            stem = path.name[:-len(".java")]
            fqcn = package + "." + stem if package else stem
            test_rel_to_source_root = rel[len(root_prefix):].lstrip("/")
            task = custom_tasks.get(test_rel_to_source_root) or custom_tasks.get(fqcn) or default_task
            entries.append(TestEntry(
                path=rel,
                root_label=label,
                default_task=default_task,
                package=package,
                stem=stem,
                fqcn=fqcn,
                text=text,
                imports=frozenset(IMPORT_RE.findall(text)),
                task=task,
            ))
    return entries


def word_pattern(term: str) -> re.Pattern:
    return re.compile(r"(?<![A-Za-z0-9_$])" + re.escape(term) + r"(?![A-Za-z0-9_$])")


def java_match_score(descriptor: ChangedInput, entry: TestEntry, simple_re: re.Pattern) -> tuple:
    test_stem = entry.stem.lower()
    source_stem = descriptor.stem.lower()
    exact = test_stem == source_stem + "test"
    prefix = not exact and bool(source_stem) and test_stem.startswith(source_stem)
    contains = not exact and not prefix and len(source_stem) >= 5 and source_stem in test_stem
    imported = any(
        item == descriptor.fqcn or item.startswith(descriptor.fqcn + ".")
        for item in entry.imports
    )
    references = len(simple_re.findall(entry.text))
    source_path_hit = descriptor.path in entry.text
    same_package = entry.package == descriptor.package

    include = bool(
        exact or prefix or contains or imported or source_path_hit
        or (same_package and references)
        or references >= 2
    )
    if not include:
        return 0, ()

    score = 0
    reasons = []
    if exact:
        score += 1000
        reasons.append("exact-test-name")
    elif prefix:
        score += 820
        reasons.append("test-name-prefix")
    elif contains:
        score += 640
        reasons.append("test-name-contains")
    if source_path_hit:
        score += 360
        reasons.append("source-path-reference")
    if imported:
        score += 430
        reasons.append("fqcn-import")
    if references:
        score += min(references, 5) * 8
        if same_package:
            score += 280
            reasons.append("same-package-reference")
            # A package-local test can construct the subject without importing it.
            # Keep that direct use ahead of unrelated tests that only import/mock it.
            if re.search(r"\bnew\s+" + re.escape(descriptor.stem) + r"\s*\(", entry.text):
                score += 300
                reasons.append("same-package-construction")
        elif references >= 2:
            score += 150
            reasons.append("simple-name-references")
        elif imported:
            reasons.append("simple-name-reference")
    if same_package:
        score += 60
    elif entry.package and descriptor.package and (
        entry.package.startswith(descriptor.package + ".")
        or descriptor.package.startswith(entry.package + ".")
    ):
        score += 20
    return score, tuple(reasons)


def resource_keys(resource_path: str) -> dict:
    posix = resource_path.replace("\\", "/")
    name = posixpath.basename(posix)
    stem = name.rsplit(".", 1)[0] if "." in name else name
    variants = {posix, "/" + posix}
    if posix.startswith("static/"):
        without_static = posix[len("static/"):]
        variants.update({without_static, "/" + without_static})
    if posix.startswith("templates/"):
        without_templates = posix[len("templates/"):]
        variants.update({without_templates, "/" + without_templates})
    profile = ""
    profile_match = re.match(r"application-([A-Za-z0-9_-]+)\.(?:ya?ml|properties)$", name)
    if profile_match:
        profile = profile_match.group(1)
    return {
        "variants": sorted(variants, key=lambda item: (-len(item), item)),
        "name": name,
        "stem": stem,
        "profile": profile,
    }


def resource_match_score(descriptor: ChangedInput, entry: TestEntry) -> tuple:
    keys = resource_keys(descriptor.resource_path)
    lowered = entry.text.lower()
    score = 0
    reasons = []
    for variant in keys["variants"]:
        if variant and variant.lower() in lowered:
            score += 720
            reasons.append("resource-path-reference")
            break
    name = keys["name"]
    name_hit = bool(name and name.lower() in lowered)
    if name_hit:
        score += 420
        reasons.append("resource-file-name-reference")
    independent_text = lowered.replace(name.lower(), " ") if name_hit else lowered
    profile = keys["profile"]
    if profile and profile.lower() in independent_text:
        score += 260
        reasons.append("resource-profile-reference")
    stem = keys["stem"]
    if (
        stem
        and stem not in GENERIC_RESOURCE_STEMS
        and len(stem) >= 8
        and stem.lower() in independent_text
    ):
        score += 180
        reasons.append("resource-stem-reference")
    if not score:
        return 0, ()
    return score, tuple(dict.fromkeys(reasons))


def input_matches(descriptor: ChangedInput, entries: Iterable[TestEntry], max_per_input: int) -> list:
    if descriptor.status != "in-scope":
        return []
    scored = []
    simple_re = word_pattern(descriptor.stem) if descriptor.kind == "java" else None
    for entry in entries:
        if entry.fqcn in GATE_TESTS:
            continue
        if descriptor.kind == "java":
            score, reasons = java_match_score(descriptor, entry, simple_re)
        elif descriptor.kind == "resource":
            score, reasons = resource_match_score(descriptor, entry)
        else:
            score, reasons = 0, ()
        if score:
            scored.append(Match(entry, score, reasons, descriptor.path))
    scored.sort(key=lambda item: (-item.score, item.entry.fqcn, item.entry.path))
    if max_per_input > 0:
        return scored[:max_per_input]
    return scored


def stable_build_host_id(target: str, paths: Sequence[str]) -> str:
    digest = hashlib.sha256()
    digest.update(target.encode("utf-8"))
    digest.update(b"\0")
    for path in sorted(dict.fromkeys(paths)):
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
    return "scoped-" + digest.hexdigest()[:12]


def quote_command(argv: Sequence[str]) -> str:
    shell_argv = [str(part) for part in argv]
    if shell_argv and shell_argv[0] == "gradlew.bat":
        shell_argv[0] = r".\gradlew.bat"
    return subprocess.list2cmdline(shell_argv)


def command_for_task(task: str, selectors: Sequence[str], build_host_id: str,
                     project_cache_dir: str = "", build_root_dir: str = "") -> dict:
    argv = [
        "gradlew.bat",
        "--offline",
        "--no-daemon",
        "--max-workers=2",
        "-Pawx.splitBuildOutputs=true",
        "-Pawx.buildHostId=" + build_host_id,
    ]
    if build_root_dir:
        argv.append("-Pawx.buildRootDir=" + build_root_dir)
    if project_cache_dir:
        argv.extend(["--project-cache-dir", project_cache_dir])
    argv.append(task)
    for selector in selectors:
        argv.extend(["--tests", selector])
    return {
        "task": task,
        "selectors": list(selectors),
        "argv": argv,
        "commandLine": quote_command(argv),
    }


def sorted_task_names(tasks: Iterable[str]) -> list:
    present = set(tasks)
    ordered = [task for task in TASK_ORDER if task in present]
    ordered.extend(sorted(present - set(ordered)))
    return ordered


def build_plan(root: Path, changed_paths: Sequence[str], target: str = "dev",
               build_host_id: str = "", project_cache_dir: str = "",
               max_per_input: int = 12, task_id: str = "", build_root_dir: str = "") -> dict:
    root = Path(root).resolve()
    if target not in {"dev", "main"}:
        raise ValueError("target must be 'dev' or 'main'")
    if max_per_input < 0:
        raise ValueError("max_per_input must be >= 0")

    descriptors = [describe_changed_path(raw, root) for raw in changed_paths]
    normalized_paths = [item.path for item in descriptors if item.path]
    host_id = build_host_id or stable_build_host_id(target, normalized_paths)
    if task_id:
        if not task_id.strip() or build_host_id or project_cache_dir:
            raise ValueError("use a nonempty task ID without manual host/cache overrides")
        # The same task reuses its build root across selector changes and packaging.
        identity = str(root) + "\0" + task_id.strip()
        host_id = "scoped-" + hashlib.sha256(identity.encode()).hexdigest()[:16]
        out = (root / (build_root_dir or os.environ.get("AWX_BUILD_ROOT_DIR") or "build")).resolve()
        build_root_dir = str(out)
        project_cache_dir = str(out / host_id / "project-cache")
    elif build_root_dir:
        raise ValueError("--build-root-dir requires a task ID")
    if not HOST_ID_RE.fullmatch(host_id):
        raise ValueError("build_host_id must match [A-Za-z0-9._-]+")

    entries = load_test_index(root)
    selected = {}

    def add_match(match: Match) -> None:
        current = selected.get(match.entry.fqcn)
        if current is None:
            current = SelectedTest(
                fqcn=match.entry.fqcn,
                path=match.entry.path,
                task=match.entry.task,
            )
            selected[match.entry.fqcn] = current
        current.score = max(current.score, match.score)
        current.reasons.update(match.reasons)
        current.inputs.add(match.input_path)

    for descriptor in descriptors:
        for match in input_matches(descriptor, entries, max_per_input):
            add_match(match)

    entry_by_fqcn = {entry.fqcn: entry for entry in entries}
    gate_rows = []
    if target == "main":
        for fqcn in GATE_TESTS:
            entry = entry_by_fqcn.get(fqcn)
            row = selected.get(fqcn)
            if row is None:
                row = SelectedTest(
                    fqcn=fqcn,
                    path=entry.path if entry else "",
                    task=entry.task if entry else ":test",
                )
            row.reasons.add("main-release-gate")
            gate_rows.append(row)

    inferred_rows = sorted(
        (row for fqcn, row in selected.items() if fqcn not in GATE_TESTS),
        key=lambda row: (row.task, row.fqcn),
    )
    selected_rows = gate_rows + inferred_rows

    selectors_by_task = {}
    for row in selected_rows:
        selectors_by_task.setdefault(row.task, []).append(row.fqcn)
    commands = [
        command_for_task(task, selectors_by_task[task], host_id, project_cache_dir, build_root_dir)
        for task in sorted_task_names(selectors_by_task)
    ]

    return {
        "schema": SCHEMA,
        "target": target,
        "buildHostId": host_id,
        **({"buildDir": str(out / host_id / "root")} if task_id else {}),
        "inputs": [
            {
                "input": item.original,
                "path": item.path,
                "kind": item.kind,
                "status": item.status,
                "reason": item.reason,
                **({"fqcn": item.fqcn} if item.fqcn else {}),
                **({"resourcePath": item.resource_path} if item.resource_path else {}),
            }
            for item in descriptors
        ],
        "selectedTests": [
            {
                "fqcn": row.fqcn,
                "path": row.path,
                "task": row.task,
                "score": row.score,
                "reasons": sorted(row.reasons),
                "inputs": sorted(row.inputs),
            }
            for row in selected_rows
        ],
        "commands": commands,
        "counts": {
            "inputs": len(descriptors),
            "inScopeInputs": sum(item.status == "in-scope" for item in descriptors),
            "testIndexEntries": len(entries),
            "selectedTests": len(selected_rows),
            "commands": len(commands),
        },
    }


def read_path_file(path: str) -> list:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError("cannot read path file: " + str(exc)) from exc
    return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Emit focused gradlew.bat test commands for active demo-1 Java/resource changes.",
    )
    parser.add_argument("paths", nargs="*", help="changed repo-relative paths")
    parser.add_argument("--path-file", action="append", default=[],
                        help="UTF-8 newline-delimited changed-path file; repeatable")
    parser.add_argument("--target", choices=("dev", "main"), default="dev")
    parser.add_argument("--root", default=str(ROOT), help="project root; defaults to this script's repo root")
    parser.add_argument("--task-id", default="",
                        help="task label for a fresh plan. Reuse that plan's argv for sequential steps only.")
    parser.add_argument("--build-root-dir", default="",
                        help="task output base (defaults to AWX_BUILD_ROOT_DIR or project build)")
    parser.add_argument("--build-host-id", default="",
                        help="unsupported for CLI plans; use --task-id and --build-root-dir")
    parser.add_argument("--project-cache-dir", default="",
                        help="unsupported for CLI plans; a private project cache is automatic")
    parser.add_argument("--max-per-input", type=int, default=12,
                        help="maximum inferred tests per changed input; 0 means unlimited")
    parser.add_argument("--format", choices=("json", "commands"), default="json",
                        help="json emits the full plan; commands emits one ready-to-run line per test task")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    paths = list(args.paths)
    try:
        for path_file in args.path_file:
            paths.extend(read_path_file(path_file))
        # Sibling processes can inherit the same thread and task. Allocate once per
        # CLI plan so all commands in it share a host but separate plans never depend
        # on the parent supplying a unique label. A fixed CLI path defeats isolation.
        if args.build_host_id or args.project_cache_dir:
            raise ValueError("fixed host/cache not supported; use --task-id and --build-root-dir")
        task = (args.task_id or os.environ.get("CODEX_THREAD_ID", "")).strip() + ":" + uuid.uuid4().hex
        plan = build_plan(
            Path(args.root),
            paths,
            target=args.target,
            task_id=task,
            build_root_dir=args.build_root_dir,
            max_per_input=args.max_per_input,
        )
    except ValueError as exc:
        print("java_scoped_test_picker: " + str(exc), file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        for command in plan["commands"]:
            print(command["commandLine"])
    return 0 if plan["commands"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
