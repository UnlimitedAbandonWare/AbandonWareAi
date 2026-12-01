"""Opt-in ArchUnit gate for an unchanged F3 source/build manifest.

Emits a separate selection decision; never changes a common manifest or runs a
command. Reuses run_verified_command's fresh, bound receipt validation. Local
hashes detect drift; they do not authenticate a malicious evidence producer.
The gate covers only the existing two-package Component/API boundary.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import run_verified_command as runner

SUITE = "com.example.lms.toolbelt.RagComponentApiBoundaryTest"
TESTS = {
    "componentApiDependencyMissedByServiceRuleIsRejected",
    "componentControllerDependencyIsRejected",
    "injectedServiceDependencyIsAccepted",
    "emptyComponentSelectionIsRejected",
    "activeRagComponentsDoNotDependOnApiOrControllerPackages",
}
PACKAGES = ("com/example/lms/service/rag/orchestrator", "com/example/lms/service/rag/langgraph")
REQUIRED_COMPONENTS = {
    "com.example.lms.service.rag.orchestrator.UnifiedRagOrchestrator",
    "com.example.lms.service.rag.langgraph.RagOrchestratorFacade",
}
EXECUTION_ANCHOR = ("data/agent-handoff/codex-autonomy/"
    "orchestration-engine-synergy-20261026-sol61/wp8-archunit-gate/"
    "r2-native-origin/CONFIRMED-NATIVE-ORIGINS.json")
EXECUTION_ANCHOR_SHA256 = "8a1e223af452ae09a725fa8385bc05abea15ee59abb891998be2380d8d3e1ed1"


def _runner_sha256():
    return hashlib.sha256(Path(runner.__file__).read_bytes()).hexdigest()


def _verify_execution_origin(root, selection, receipt, inputs):
    """Cross-check source-pinned, observed native runs outside caller declarations.

    New runs require explicit review and a new source pin. Generic GREEN receipts
    cannot register themselves. This bounded local trust anchor is not a general
    executor authentication service or common-consumer integration approval.
    """
    def require(condition, code):
        if not condition:
            raise ValueError(code)

    trusted_root = Path(__file__).resolve().parents[1]
    path = runner.exact_file(trusted_root, EXECUTION_ANCHOR)
    require(hashlib.sha256(path.read_bytes()).hexdigest() == EXECUTION_ANCHOR_SHA256,
            "native-origin-anchor-mismatch")
    anchor = json.loads(path.read_text(encoding="utf-8"))
    require(anchor["schema"] == "demo1.wp8.confirmed-native-origins.v1", "native-origin-schema")
    require(_runner_sha256() == anchor["currentRunnerSha256"], "execution-runner-drift")
    rows = [r for r in anchor["executions"] if r["selection"]["receipt"]["runId"] == receipt["runId"]]
    require(len(rows) == 1, "unconfirmed-native-execution")
    observed = rows[0]
    require(observed["cwd"] == str(root) and observed["selection"] == selection,
            "native-origin-selection-mismatch")
    require(receipt["commandArgv"] == observed["commandArgv"] and
            receipt["resultFiles"] == observed["resultFiles"] and
            receipt["totals"] == observed["totals"] and
            receipt["endedAt"] == observed["endedAt"], "native-origin-execution-mismatch")
    require(inputs["classRoot"] == observed["classRoot"] and
            inputs["artifactRoot"] == observed["artifactRoot"] and
            inputs["testSource"] == observed["testSource"] and
            inputs["testSource"]["sha256"] == anchor["ruleSourceSha256"] and
            inputs["testClasses"] == observed["testClasses"], "native-origin-rule-or-classes-mismatch")
    for ref in observed["nativeEvidence"]:
        current = runner.exact_file(root, ref["path"])
        require(hashlib.sha256(current.read_bytes()).hexdigest() == ref["sha256"],
                "native-origin-evidence-drift")
    return {"anchorSha256": EXECUTION_ANCHOR_SHA256, "observedRunId": receipt["runId"],
            "label": observed["label"], "runnerSha256": anchor["currentRunnerSha256"]}


def select(root, selection, *, now=None, max_age_seconds=3600):
    """Fail closed on absent, stale, failed, incomplete or different-byte proof."""
    result = {"schema": "demo1.wp8.archunit-decision.v1", "status": "BLOCKED",
              "diagnostics": [], "live": "NOT_RUN", "automaticIntegration": False}

    def require(condition, code):
        if not condition:
            raise ValueError(code)

    def read_ref(ref):
        path = runner.exact_file(root, ref["path"])
        require(hashlib.sha256(path.read_bytes()).hexdigest() == ref["sha256"], "reference-sha-mismatch")
        return path, json.loads(path.read_text(encoding="utf-8"))

    try:
        root = Path(root).resolve()
        require(selection["schema"] == "demo1.wp8.archunit-selection.v1", "selection-schema")
        _, candidate = read_ref(selection["candidate"])
        _, inputs = read_ref(selection["inputs"])
        receipt_path, receipt = read_ref(selection["receipt"])
        require(inputs["schema"] == "demo1.wp8.archunit-input.v1", "input-schema")
        require(inputs["candidate"] == selection["candidate"], "candidate-input-mismatch")
        require(candidate["schema"] == "demo1.rag-llm.integrated-source-build.v2", "candidate-schema")
        require(receipt["runId"] == selection["receipt"]["runId"], "receipt-run-id-mismatch")
        checked = runner.validate_bound_receipt(receipt_path.parent, expected_phase="GREEN", expected_root=root)
        require(checked["ok"], "bound-receipt-invalid")
        require(receipt["expectedSuites"] == [SUITE], "required-suite-mismatch")
        bound = receipt["contractBinding"]
        require(bound["stageId"] == "archunit-components" and
                bound["commandId"] == "archunit-focused", "required-command-mismatch")
        now = now or datetime.now(timezone.utc)
        end = datetime.fromisoformat(receipt["endedAt"])
        require(now.tzinfo is not None and type(max_age_seconds) in (int, float) and
                0 < max_age_seconds <= 3600 and 0 <= (now - end).total_seconds() <= max_age_seconds,
                "receipt-stale-or-future")
        identity = {r["path"]: r["sha256"] for r in receipt["sourceIdentity"]}
        expected = {selection[k]["path"]: selection[k]["sha256"] for k in ("candidate", "inputs")}
        sources, classes = inputs["sources"], inputs["classes"]
        require(bool(sources) and bool(classes), "empty-source-or-class-inventory")
        classroot, artifactroot = inputs["classRoot"], inputs["artifactRoot"]
        require(all(any(e.startswith(p + "/") for p in PACKAGES) and e.endswith(".class")
                    for e in classes), "class-outside-rule-scope")
        expected.update(sources)
        expected.update({classroot + "/" + e: h for e, h in classes.items()})
        require(bool(candidate["freshProductClasses"]), "empty-artifact-inventory")
        expected.update({artifactroot + "/" + e: h for e, h in candidate["freshProductClasses"].items()})
        test_source = inputs["testSource"]
        require(test_source["path"] == "src/test/java/com/example/lms/toolbelt/RagComponentApiBoundaryTest.java"
                and test_source["path"] in bound["testFiles"], "required-rule-source-missing")
        expected[test_source["path"]] = test_source["sha256"]
        require(any(p.endswith("/" + SUITE.replace(".", "/") + ".class")
                    for p in inputs["testClasses"]), "required-rule-bytecode-missing")
        expected.update(inputs["testClasses"])
        for row in candidate["sourceFiles"]:
            require(sources.get(row["path"]) == row["currentSha256"], "candidate-source-not-covered")
        artifact_scope = {e: h for e, h in candidate["freshProductClasses"].items()
                          if any(e.startswith(p + "/") for p in PACKAGES)}
        require(bool(artifact_scope), "candidate-missing-architecture-artifacts")
        require(all(classes.get(e) == h for e, h in artifact_scope.items()), "selected-class-not-checked")
        require(all(identity.get(p) == h for p, h in expected.items()), "receipt-inventory-not-bound")
        # Validate each declared path before directory enumeration, using the existing guard.
        for name in expected:
            runner.exact_file(root, name)
        rule_outer = [p for p in inputs["testClasses"]
                      if p.endswith("/" + SUITE.replace(".", "/") + ".class")]
        require(len(rule_outer) == 1, "ambiguous-rule-bytecode")
        actual_rule_classes = {p.relative_to(root).as_posix()
                               for p in (root / rule_outer[0]).parent.glob("RagComponentApiBoundaryTest*.class")}
        require(actual_rule_classes == set(inputs["testClasses"]), "unchecked-rule-bytecode")
        actual_classes = {p.relative_to(root / classroot).as_posix()
                          for pkg in PACKAGES for p in (root / classroot / pkg).rglob("*.class")}
        require(actual_classes == set(classes), "unchecked-class-in-rule-scope")
        actual_sources = {p.relative_to(root).as_posix()
                          for pkg in PACKAGES for p in (root / "main/java" / pkg).rglob("*.java")}
        require(bool(actual_sources) and actual_sources <= set(sources), "unchecked-source-in-rule-scope")
        xml = ET.fromstring(runner.exact_file(receipt_path.parent, receipt["resultFiles"][0]["path"]).read_bytes())
        cases = xml.findall("testcase")
        require(len(cases) == len(TESTS) and {c.get("name").removesuffix("()") for c in cases} == TESTS
                and all(c.get("classname") == SUITE and len(c) == 0 for c in cases), "required-test-coverage")
        log = runner.exact_file(receipt_path.parent, receipt["log"]).read_text(encoding="utf-8")
        scopes = re.findall(r"^[ \t]*RAG_COMPONENT_SCOPE importedClasses=(\d+) components=(\d+) names=\[([^\r\n]*)\]$",
                            log, flags=re.MULTILINE)
        require(len(scopes) == 1, "component-scope-observation-missing")
        count, component_count, names = scopes[0]
        names = {n.strip() for n in names.split(",") if n.strip()}
        require(int(count) == len(classes) and int(component_count) == len(names) and
                0 < len(names) <= len(classes) and REQUIRED_COMPONENTS <= names, "component-scope-incomplete")
        origin = _verify_execution_origin(root, selection, receipt, inputs)
        result.update(status="SELECTED", candidate=selection["candidate"], receipt=selection["receipt"],
                      executionOrigin=origin,
                      ruleSuite=SUITE, executedTests=len(cases), checkedClasses=len(classes),
                      checkedSources=len(sources), selectedComponents=len(names),
                      selectedArtifactClasses=len(candidate["freshProductClasses"]),
                      artifactClassesInRuleScope=len(artifact_scope))
    except (ValueError, OSError, KeyError, TypeError, AttributeError, ET.ParseError) as error:
        # Never publish raw exception paths, record content or test output.
        result["diagnostics"] = [str(error) if type(error) is ValueError else "invalid-evidence:" + type(error).__name__]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--selection", required=True, help="Canonical root-relative WP8 sidecar JSON")
    parser.add_argument("--output", help="New decision file; existing files are never overwritten")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    selection = json.loads(runner.exact_file(root, args.selection).read_text(encoding="utf-8"))
    decision = select(root, selection)
    if args.output:
        with Path(args.output).open("x", encoding="utf-8") as output:
            output.write(json.dumps(decision, indent=2) + "\n")
    print(json.dumps(decision))
    return 0 if decision["status"] == "SELECTED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
