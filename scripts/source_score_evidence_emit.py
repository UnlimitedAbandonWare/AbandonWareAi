#!/usr/bin/env python3
"""Emits real per-check evidence for ScoringRunner --evidence.

Runs each EVIDENCE_SPECS check in
main/java/com/example/lms/tools/ScoringRunner.java, writes
verification/source-score-evidence/<check>.json, then an envelope
{schemaVersion:1, sourceHead, checks:{...}} for `--evidence`.
sourceHead is the runner's source-identity SHA-256 of the current tree;
status reflects the real outcome only - never fabricated.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# Mirror of ScoringRunner.EVIDENCE_SPECS (main/java/.../ScoringRunner.java:125-149).
# (key, commandField, commandOrTest, activeCallPath)
EVIDENCE_SPECS = [
    ("sourceSetVersionPurity", "command",
     "checkSourceSetHygiene+checkLangchain4jVersionPurity", None),
    ("cfvmBehavior", "test",
     "com.example.lms.cfvm.CfvmSnapshotRoundTripTest", None),
    ("artPlateBehavior", "test",
     "com.example.lms.artplate.NineArtPlateGateRolloutTest", None),
    ("hypernovaBehavior", "test",
     "com.nova.protocol.fusion.NovaNextFusionServiceTest", None),
    ("piiRedaction", "test",
     "com.example.lms.service.guard.PIISanitizerTest", None),
    ("citationOwnership", "test",
     "com.example.lms.service.rag.CitationGateEvidenceComposerBoundaryContractTest",
     "ChatApiController->ChatWorkflow->RagEvidenceAttributionService->CitationGate"),
    ("promptBoundary", "test",
     "com.example.lms.prompt.PromptBuilderBoundaryTest",
     "ChatWorkflow->PromptBuilder.build(PromptContext)->TraceStore"),
]

IDENTITY_BUILD_FILES = ("build.gradle.kts", "build.gradle")
IDENTITY_SOURCE_ROOTS = ("main/java", "app/src/main/java_clean", "src/test/java")


def source_identity(root: Path) -> str:
    """Byte-exact port of ScoringRunner.sourceIdentity (lines 769-799)."""
    digest = hashlib.sha256()
    files = []
    for name in IDENTITY_BUILD_FILES:
        candidate = root / name
        if candidate.is_file() and not candidate.is_symlink():
            files.append(candidate)
    for source_root in IDENTITY_SOURCE_ROOTS:
        base = root / source_root
        if not base.is_dir():
            continue
        files.extend(p for p in base.rglob("*.java") if p.is_file())
    files.sort(key=lambda p: p.relative_to(root).as_posix())
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\x00")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(8192), b""):
                digest.update(chunk)
        digest.update(b"\x00")
    return digest.hexdigest()


def run_gradle(root: Path, gradle_args, extra_args, timeout):
    cmd = [str(root / "gradlew.bat"), *gradle_args, *extra_args,
           "--no-daemon", "--console=plain"]
    proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True,
                          timeout=timeout)
    return proc.returncode


def junit_counts(results_dir: Path, fqcn: str):
    xml_path = results_dir / f"TEST-{fqcn}.xml"
    if not xml_path.is_file():
        return None
    suite = ET.parse(xml_path).getroot()
    return (int(suite.get("tests", 0)), int(suite.get("failures", 0)),
            int(suite.get("errors", 0)))


def resolve_results_dir(root: Path, override):
    if override:
        return Path(override)
    env_dir = os.environ.get("AWX_TEST_RESULTS_DIR")
    if env_dir:
        return Path(env_dir)
    default = root / "build" / "test-results" / "test"
    candidates = [default, *root.glob("build/*/test-results/test")]
    existing = [p for p in candidates if p.is_dir()]
    if not existing:
        return default
    return max(existing, key=lambda p: p.stat().st_mtime)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--out", default=None,
                        help="envelope path (default verification/source-score-evidence/envelope.json)")
    parser.add_argument("--test-results-dir", default=None)
    parser.add_argument("--gradle-arg", action="append", default=[],
                        help="extra arg passed to every gradlew invocation")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()

    root = Path(args.root).resolve()
    out_path = Path(args.out) if args.out else (
        root / "verification" / "source-score-evidence" / "envelope.json")
    if not out_path.is_absolute():
        out_path = root / out_path
    artifact_dir = root / "verification" / "source-score-evidence"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    source_head = source_identity(root)

    envelope_checks = {}
    for key, field, spec, call_path in EVIDENCE_SPECS:
        if field == "command":
            tasks = spec.split("+")
            failures = sum(
                1 for task in tasks
                if run_gradle(root, [task], args.gradle_arg, args.timeout) != 0)
            tests, errors = len(tasks), 0
        else:
            rc = run_gradle(root, ["test", "--tests", spec], args.gradle_arg,
                            args.timeout)
            results_dir = resolve_results_dir(root, args.test_results_dir)
            counts = junit_counts(results_dir, spec)
            if counts is None:
                print(f"[evidence] {key}: no JUnit XML at {results_dir} - "
                      f"omitted (rc={rc})", file=sys.stderr)
                continue
            tests, failures, errors = counts
            if rc != 0 and failures + errors == 0:
                failures = 1  # task failed but XML shows none - record honestly
                if tests < 1:
                    tests = 1
        if tests < 1:
            print(f"[evidence] {key}: tests=0 - omitted", file=sys.stderr)
            continue
        status = "PASS" if failures == 0 and errors == 0 else "FAIL"
        artifact = {"schemaVersion": 1, "sourceHead": source_head,
                    "check": key, "status": status, field: spec,
                    "tests": tests, "failures": failures, "errors": errors}
        if call_path:
            artifact["activeCallPath"] = call_path
        artifact_path = artifact_dir / f"{key}.json"
        data = json.dumps(artifact, indent=2) + "\n"
        artifact_path.write_bytes(data.encode("utf-8"))
        entry = {"status": status, field: spec,
                 "artifactSha256": hashlib.sha256(data.encode("utf-8")).hexdigest()}
        if call_path:
            entry["activeCallPath"] = call_path
        envelope_checks[key] = entry
        print(f"[evidence] {key}: {status} tests={tests} "
              f"failures={failures} errors={errors}")

    envelope = {"schemaVersion": 1, "sourceHead": source_head,
                "checks": envelope_checks}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(envelope, indent=2) + "\n",
                        encoding="utf-8")
    print(f"[evidence] envelope -> {out_path} checks={len(envelope_checks)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
