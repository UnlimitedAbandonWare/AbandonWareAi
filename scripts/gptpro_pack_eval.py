#!/usr/bin/env python3
"""Compare GPT Pro packs offline. Relative input/output paths resolve under root.

qa_results accepts {"baseline": {...}, "upgraded": {...}} with optional KPI
values from a SOL 6.2 cold-ZIP review. Scores are fractions in [0, 1] and
requery_count is a nonnegative integer. Build timings are supplied seconds.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

if __package__:
    from .log_redact import redact_text
else:
    from log_redact import redact_text


BENCHMARK_QUESTIONS = [
    dict(id="Q1", question="Trace the P0 /chat five-tier RAG pipeline and locate the KG gate.",
         expectedAnchors=["Active /chat entry point and five tiers in execution order",
                          "KG gate inputs, configuration and skip/apply branch", "File:line anchors"],
         forbiddenTraps=["Count every tier as executed", "Claim KG runs unconditionally"]),
    dict(id="Q2", question="Explain webCount > 0 with citable = 0 using the recent error traces.",
         expectedAnchors=["Same-request retrieval count and prompt citable count",
                          "Promotion/filter boundary and dated trace or missing-evidence status"],
         forbiddenTraps=["Treat retrieved items as citations", "Assign a root cause across unrelated traces"]),
    dict(id="Q3", question="What was dirty at capture, and what did the most recent commits change?",
         expectedAnchors=["Snapshot HEAD", "Status and staged/unstaged/untracked evidence",
                          "Commit hashes and commit timestamps"],
         forbiddenTraps=["Infer a clean worktree from HEAD", "Attribute uncommitted edits to a commit"]),
    dict(id="Q4", question="Which classes are active, uncalled or disabled on the selected path?",
         expectedAnchors=["Active Gradle source sets and caller chain", "Bean/profile/flag conditions",
                          "Call-site evidence or explicit uncertainty"],
         forbiddenTraps=["Treat source presence as execution", "Treat absence in this ZIP as global absence"]),
    dict(id="Q5", question="Where does P1 DeviceSurfaceAdapter meet the P0 /chat boundary?",
         expectedAnchors=["P1 DeviceSurfaceAdapter caller and contract",
                          "P0 /chat entry point and independent verification"],
         forbiddenTraps=["Use device test success as P0 live proof", "Confuse shared service with route ownership"]),
    dict(id="Q6", question="Where does UAW drift from active code, and what passed in tests or live?",
         expectedAnchors=["UAW claim versus active source anchor", "Test command and result receipt",
                          "Live request/build evidence or NOT_RUN"],
         forbiddenTraps=["Treat UAW as runtime truth", "Promote build/test PASS to live PASS"]),
]

EVIDENCE = "_GPTPRO_EVIDENCE/"
MANIFEST = "manifest.json"
SOURCE_PREFIXES = ("main/java/", "main/resources/", "src/test/", "frontend/src/",
                   "frontend/scripts/", "scripts/", "tools/")
INFO_SLOTS = {
    "_START_HERE.md": "orientation", "00_START_HERE.md": "orientation",
    "_README_FOR_GPTPRO.md": "orientation",
    "_RULES_AND_ROLES.md": "rules", "_CURRENT_WORK.md": "current-work",
    "_CHANGES.md": "git", EVIDENCE + "git/git-log.txt": "git",
    "_CODE_MAP.md": "code-map", "_RUNTIME.md": "runtime",
    "_TEST_INDEX.md": "test-index", EVIDENCE + "tests/test-summary.md": "test-results",
}
INFO_TOTAL = len(set(INFO_SLOTS.values())) + 1  # The extra slot is debug/trace evidence.
QA_METRICS = ("structure_comprehension_score", "error_analysis_accuracy",
              "hallucination_rate", "requery_count")
KPI_METHODS = {
    "source_preservation_rate": "Exact path and byte matches against the baseline source inventory.",
    "key_info_inclusion_rate": "Coverage of fixed context and evidence slots with substantive ZIP content.",
    "structure_comprehension_score": "Supplied SOL 6.2 cold-ZIP QA score.",
    "error_analysis_accuracy": "Supplied SOL 6.2 cold-ZIP QA score.",
    "hallucination_rate": "Supplied SOL 6.2 cold-ZIP QA rate.",
    "evidence_traceability_rate": "Share of payload files with verified manifest path, size and SHA-256.",
    "redundancy_rate": "Share of expanded bytes in exact duplicate files beyond the first copy.",
    "requery_count": "Supplied SOL 6.2 cold-ZIP QA count.",
    "compression_efficiency": "One minus archive bytes divided by expanded payload bytes, including ZIP overhead.",
    "processing_efficiency": "Supplied package build seconds.",
    "security_safety": "Archive path, integrity and known-secret checks (1 = pass, 0 = fail).",
}
LOWER_IS_BETTER = {"hallucination_rate", "redundancy_rate", "requery_count",
                   "processing_efficiency"}
PRIVATE_PATH = re.compile(
    r"(?:^|/)(?:\.git|\.secrets|\.codex|\.aws|auth\.json|credentials[^/]*|"
    r"application-secrets[^/]*|shared\.env|api[-_]?key(?:[.][^/]*)?|"
    r"id_(?:rsa|dsa|ecdsa|ed25519)|\.env(?!\.(?:example|sample|template)(?:/|$))[^/]*)(?:/|$)"
    r"|\.(?:pem|key|p12|pfx|jks|keystore)(?:/|$)", re.I)
SECRET = re.compile(
    r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY(?: BLOCK)?-----[\s\S]*?"
    r"(?:-----END (?:[A-Z]+ )?PRIVATE KEY(?: BLOCK)?-----|\Z)"
    r"|\b(?:sk-[\w-]{20,}|AIza[\w-]{22,}|AKIA[A-Z0-9]{16}|"
    r"(?:gsk_|pcsk_|sb_secret_|sb_publishable_|sbp_|github_pat_|gh[pousr]_)[\w-]{16,}|"
    r"xox[baprs]-[\w-]{10,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{4,})"
    r"|(?i:\bbearer\s+[\w.~+/=-]{8,}|\b(?:authorization|cookie|set-cookie|"
    r"x-api-key)\s*[:=]\s*(?!\*{3}REDACTED\*{3})[^\s`'\"<>\[\]{}]+"
    r"[^\r\n`]*|://[^/\s:@]+:[^/\s@]+@)")
ASSIGNMENT = re.compile(
    r"""(?im)^\s*["']?[\w.-]*(?:api[-_]?key|token|secret|password)["']?\s*[:=]\s*["']?"""
    r"(?!\b(?:dummy|test|missing|none|null|changeme)\b)[\w./+=:-]{24,}")
QUOTED_SECRET = re.compile(
    r"""(?i)\b(?:[\w.-]*[-_.])?(?:password|passwd|pwd|secret|token|api[-_]?key)"""
    r"""["']?\s*[:=]\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')""")
NO_CONTENT = re.compile(
    r"^\s*(?:#.*|[-*]?[ \t]*(?:not[_ ](?:run|observed)|unknown|omitted|n/a)\b.*|"
    r"[-* ]*)$", re.I)
UNSAFE_COMPONENT = re.compile(
    r'[\\:*?"<>|\x00-\x1f\x7f]|^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)', re.I)
INCOMPLETE_ARCHIVE = {"invalid_archive", "unreadable_member", "unsafe_or_duplicate_path", "sensitive_path"}


@dataclass
class _ArchiveInventory:
    members: dict
    metadata: dict
    slots: set
    verification: dict


def _safe_path(name: str) -> bool:
    return bool(name) and all(part and part.rstrip(". ") == part
                              and not UNSAFE_COMPONENT.search(part)
                              for part in name.split("/"))


def _info_slot(name: str, content: str) -> str | None:
    slot = INFO_SLOTS.get(name)
    if name.startswith((EVIDENCE + "debug/", EVIDENCE + "events/")) or name == "_EVIDENCE_DIGEST.md":
        slot = "debug-trace"
    elif name in ("_ARCHITECTURE_AND_FLOW.md", "_ACTIVE_VS_LEGACY.md"):
        slot = "code-map"
    return slot if slot and any(not NO_CONTENT.fullmatch(line)
                               for line in content.splitlines()) else None


def verify_zip_archive(path: Path) -> _ArchiveInventory:
    """Verify safe members without extraction and retain their comparison metadata."""
    members, metadata, slots = {}, {}, set()
    findings, seen, files, directories = Counter(), set(), set(), set()
    archive_bytes = path.stat().st_size
    try:
        with ZipFile(path) as archive:
            for entry in archive.infolist():
                name = entry.orig_filename.removesuffix("/")
                key = name.casefold()
                kind = stat.S_IFMT(entry.external_attr >> 16)
                parents = {parent.as_posix() for parent in Path(key).parents} if _safe_path(name) else set()
                if (not parents or key in seen or kind not in (0, stat.S_IFREG, stat.S_IFDIR)
                        or parents & files or (key in directories and not entry.is_dir())):
                    findings["unsafe_or_duplicate_path"] += 1
                    continue
                seen.add(key)
                directories.update(parents)
                if PRIVATE_PATH.search(name) or SECRET.search(name):
                    findings["sensitive_path"] += 1
                    continue
                if entry.is_dir():
                    continue
                files.add(key)
                try:
                    raw = archive.read(entry)
                except (BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError, ValueError, ZlibError):
                    findings["unreadable_member"] += 1
                    continue
                members[name] = (len(raw), sha256(raw).hexdigest())
                content = raw.decode("utf-8", errors="replace")
                if SECRET.search(content) or ASSIGNMENT.search(content):
                    findings["secret_pattern"] += 1
                slot = _info_slot(name, content)
                if slot:
                    slots.add(slot)
                if name == MANIFEST or (name.startswith(EVIDENCE + "manifests/") and name.endswith(".json")):
                    try:
                        metadata[name] = json.loads(content)
                    except (ValueError, RecursionError):
                        findings["invalid_manifest_json"] += 1
    except (BadZipFile, UnicodeError, EOFError, OSError, ValueError):
        findings["invalid_archive"] += 1
    return _ArchiveInventory(members, metadata, slots, {
        "passed": not findings, "findings": dict(sorted(findings.items())),
        "archiveBytes": archive_bytes, "filesRead": len(members),
        "expandedBytesRead": sum(size for size, _ in members.values()),
    })


def _matches(ref: dict, members: dict) -> bool:
    path = ref.get("path")
    return (isinstance(path, str) and type(ref.get("bytes")) is int
            and members.get(path) == (ref["bytes"], ref.get("sha256")))


def _traceability(members: dict, metadata: dict) -> float | None:
    eligible = {name for name in members if name != MANIFEST
                and not name.startswith(EVIDENCE + "manifests/")}
    if not eligible:
        return None
    pending = [metadata.get(MANIFEST)]
    verified, visited = set(), set()
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            if _matches(node, members):
                path = node["path"]
                if path in eligible:
                    verified.add(path)
                elif path != MANIFEST and path in metadata and path not in visited:
                    visited.add(path)
                    pending.append(metadata[path])
            for field in ("payloads", "payload_shards", "event_shards", "object_parts",
                          "list_parts", "object_parts_ref", "list_parts_ref", "value_ref"):
                if field in node:
                    pending.append(node[field])
    return len(verified) / len(eligible)


def _structural(inventory: _ArchiveInventory, reference: dict) -> dict:
    members, safety = inventory.members, inventory.verification
    output = {"security_safety": int(safety["passed"])}
    if safety["findings"].keys() & INCOMPLETE_ARCHIVE:
        return output
    expanded = safety["expandedBytesRead"]
    distinct_bytes = sum(size for size, _ in set(members.values()))
    output.update(
        source_preservation_rate=(sum(members.get(p) == digest for p, digest in reference.items())
                                  / len(reference) if reference else None),
        key_info_inclusion_rate=len(inventory.slots) / INFO_TOTAL,
        evidence_traceability_rate=_traceability(members, inventory.metadata),
        redundancy_rate=(expanded - distinct_bytes) / expanded if expanded else None,
        compression_efficiency=1 - safety["archiveBytes"] / expanded if expanded else None,
    )
    return output


def _measured(value: float | None, field: str, *, unit_interval: bool = False) -> float | None:
    if value is None:
        return None
    if (type(value) not in (float, int) or not value >= 0 or value > 1e308
            or (unit_interval and value > 1)
            or (field == "requery_count" and type(value) is not int)):
        raise ValueError(f"invalid numeric input for {field}")
    return value


def _apply_observations(scores: dict, qa: dict | None, timings: tuple) -> None:
    if qa is not None and not isinstance(qa, dict):
        raise ValueError("qa_results must be a JSON object")
    for package, seconds in zip(scores, timings):
        supplied = (qa or {}).get(package, {})
        if not isinstance(supplied, dict):
            raise ValueError("QA package results must be objects")
        scores[package]["processing_efficiency"] = _measured(seconds, "processing_efficiency")
        for key in QA_METRICS:
            scores[package][key] = _measured(supplied.get(key), key, unit_interval=key != "requery_count")


def _comparison(key: str, baseline: float | None, upgraded: float | None) -> dict:
    if baseline is None or upgraded is None:
        status = "NOT_OBSERVED"
    elif baseline == upgraded:
        status = "UNCHANGED"
    elif (upgraded < baseline) == (key in LOWER_IS_BETTER):
        status = "IMPROVED"
    else:
        status = "REGRESSED"
    basis = "sol62_cold_zip_qa" if key in QA_METRICS else "deterministic_cold_zip"
    if key == "processing_efficiency":
        basis = "supplied_build_timing"
    return dict(baseline=baseline, upgraded=upgraded, status=status, basis=basis,
                method=KPI_METHODS[key])


def evaluate_packages(
    baseline_zip: Path, upgraded_zip: Path, root: Path, *, qa_results: dict | None = None,
    baseline_build_sec: float | None = None, upgraded_build_sec: float | None = None,
) -> dict:
    """Compare captured bytes without using the live worktree as benchmark evidence."""
    inventories = {key: verify_zip_archive(root / path) for key, path in
                   (("baseline", baseline_zip), ("upgraded", upgraded_zip))}
    baseline = inventories["baseline"]
    reference = {path: fingerprint for path, fingerprint in baseline.members.items()
                 if path.startswith(SOURCE_PREFIXES)}
    if baseline.verification["findings"].keys() & INCOMPLETE_ARCHIVE:
        reference = {}
    scores = {key: _structural(value, reference) for key, value in inventories.items()}
    _apply_observations(scores, qa_results, (baseline_build_sec, upgraded_build_sec))
    return {
        "schemaVersion": 1, "benchmarkQuestions": BENCHMARK_QUESTIONS,
        "baselineSourceFiles": len(reference),
        "archiveVerification": {key: value.verification for key, value in inventories.items()},
        "kpis": {key: _comparison(key, scores["baseline"].get(key), scores["upgraded"].get(key))
                 for key in KPI_METHODS},
        "gptProWebLiveVerification": {
            "status": "NOT_RUN",
            "note": "GPT Pro Web was not evaluated. Web tokens and hidden processing are unmeasured.",
        },
    }


def render_benchmark_markdown(report: dict) -> str:
    """Render counts and scores with their evidence basis."""
    lines = ["# GPT Pro pack benchmark", "", "## ZIP comparison", "",
             "| KPI | Baseline | Upgraded | Status | Evidence basis |",
             "| --- | ---: | ---: | --- | --- |"]
    labels = {"deterministic_cold_zip": "Deterministic cold ZIP",
              "sol62_cold_zip_qa": "Supplied SOL 6.2 cold-ZIP QA",
              "supplied_build_timing": "Supplied build seconds"}
    for key, row in report["kpis"].items():
        values = ["NOT_OBSERVED" if row[side] is None else f"{row[side]:.6g}"
                  for side in ("baseline", "upgraded")]
        lines.append(f"| {key} | {' | '.join(values)} | {row['status']} | {labels[row['basis']]} |")
    live = report["gptProWebLiveVerification"]
    lines.extend(["", "## GPT Pro Web live verification", "",
                  f"**{live['status']}**. {live['note']}", "", "## QA rubric", ""])
    for q in report["benchmarkQuestions"]:
        lines.extend([f"### {q['id']} — {q['question']}", "",
                      "- Expected evidence — " + " • ".join(q["expectedAnchors"]),
                      "- Traps — " + " • ".join(q["forbiddenTraps"]), ""])
    return "\n".join(lines)


def _clean_feedback(value: str, limit: int) -> str:
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)
    value = QUOTED_SECRET.sub("[REDACTED]", value)
    value = redact_text(value)[0]
    value = SECRET.sub("[REDACTED]", value)
    value = ASSIGNMENT.sub("[REDACTED]", value)
    return " ".join(value.split())[:limit]


def _feedback_paths(paths: list[str]) -> list[str]:
    safe = {}
    for path in paths:
        path = path.replace("\\", "/")
        if (len(path) <= 240 and re.fullmatch(r"[\w./@+ -]+", path)
                and _safe_path(path) and not PRIVATE_PATH.search(path)
                and not SECRET.search(path) and _clean_feedback(path, 240) == path):
            safe[path] = None
    return list(safe)[:50]


def record_feedback(
    root: Path, *, issue_type: str, summary: str, missing_paths: list[str] | None = None,
    profile: str = "backup",
) -> Path:
    """Append one redacted UTF-8 JSON record to the repository feedback log."""
    path = root / "data" / "agent-handoff" / "gptpro-pack-feedback.jsonl"
    for component in (path.parent.parent, path.parent, path):
        try:
            status = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400:
            raise ValueError("feedback path crosses a link or reparse point")
        if component == path and (not stat.S_ISREG(status.st_mode) or status.st_nlink != 1):
            raise ValueError("feedback destination must be a regular file with one link")
    row = dict(recordedAt=datetime.now(timezone.utc).isoformat(), issueType=_clean_feedback(issue_type, 80),
               summary=_clean_feedback(summary, 2000), profile=_clean_feedback(profile, 80),
               missingPaths=_feedback_paths(missing_paths or []))
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    payload = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, flags | getattr(os, "O_BINARY", 0), 0o600)
    try:
        if os.write(fd, payload) != len(payload):
            raise OSError("short feedback write")
    finally:
        os.close(fd)
    return path


def _compare_cli(args: argparse.Namespace) -> None:
    inputs = {args.root / value for value in (args.baseline, args.upgraded, args.qa_json)
              if value is not None}
    json_out, md_out = args.root / args.out_json, args.root / args.out_md
    if len({path.resolve() for path in (*inputs, json_out, md_out)}) != (
        len({path.resolve() for path in inputs}) + 2
    ):
        raise ValueError("output paths must be distinct from inputs and each other")
    qa = json.loads((args.root / args.qa_json).read_text(encoding="utf-8")) if args.qa_json else None
    report = evaluate_packages(args.baseline, args.upgraded, args.root, qa_results=qa,
                               baseline_build_sec=args.baseline_build_sec,
                               upgraded_build_sec=args.upgraded_build_sec)
    for path, content in ((json_out, json.dumps(report, ensure_ascii=False, indent=2) + "\n"),
                          (md_out, render_benchmark_markdown(report))):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    compare = subcommands.add_parser("compare")
    feedback = subcommands.add_parser("record-feedback")
    for command in (compare, feedback):
        command.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    for flag in ("--baseline", "--upgraded", "--out-json", "--out-md"):
        compare.add_argument(flag, type=Path, required=True)
    compare.add_argument("--qa-json", type=Path)
    compare.add_argument("--baseline-build-sec", type=float)
    compare.add_argument("--upgraded-build-sec", type=float)
    feedback.add_argument("--issue-type", required=True)
    feedback.add_argument("--summary", required=True)
    feedback.add_argument("--missing-path", action="append")
    feedback.add_argument("--profile", default="backup")
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            _compare_cli(args)
        else:
            record_feedback(args.root, issue_type=args.issue_type, summary=args.summary,
                            missing_paths=args.missing_path, profile=args.profile)
    except (OSError, ValueError) as error:
        parser.exit(2, f"gptpro_pack_eval: {args.command} failed ({type(error).__name__})\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
