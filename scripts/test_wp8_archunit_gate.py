"""Synthetic selection contracts, using the real local runner and JUnit parser.

The local Python child writes synthetic XML/class bytes; this is not an ArchUnit
execution. The WP8 evidence harness separately runs the unchanged Java suite.
"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

import run_verified_command as runner
import wp8_archunit_gate as gate


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def contract(task, argv, sources, tests):
    return {"schemaVersion": "awx.request-contract.v1", "taskId": task,
        "revision": 1, "instructionRef": "user:wp8-offline-selection",
        "goal": "Bind one focused architecture check to selected bytes",
        "knowledge": [{"id": "K1", "kind": "fact", "summary": "Offline fixture",
                       "sourceRef": "user:wp8"}],
        "stages": [{"id": "archunit-components", "dependsOn": [], "requiredKnowledge": ["K1"],
            "inputs": [{"name": "selectedBytes", "type": "files", "knowledgeRef": "K1"}],
            "outputs": [{"name": "focusedReceipt", "type": "JUnit", "knowledgeRef": "K1"}],
            "api": {"applicable": False, "reason": "offline local check", "knowledgeRef": "K1"},
            "errors": [], "successTests": [{"id": "focused", "commandId": "archunit-focused",
                "expectation": "five tests pass", "knowledgeRef": "K1",
                "argvSha256": hashlib.sha256(json.dumps(argv).encode()).hexdigest(),
                "expectedSuites": [gate.SUITE]}], "steps": ["run local focused suite"],
            "sourceFiles": sources, "testFiles": tests}]}


class SelectionGateTest(unittest.TestCase):
    def setUp(self):
        # These original 21 contracts exercise bound-selection policy with synthetic
        # XML/class bytes. Native origin is a separate unmocked seven-test oracle.
        # Keep every existing assertion; this double is never read from a receipt.
        origin = mock.patch.object(gate, "_verify_execution_origin",
            return_value={"scope": "synthetic-policy-unit-double"}, create=True)
        origin.start()
        self.addCleanup(origin.stop)
        self.tmp = tempfile.TemporaryDirectory(prefix="wp8-gate-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.classroot = "owned/checked"
        entries = [p + "/" + c + ".class" for p, c in zip(gate.PACKAGES,
                   ["UnifiedRagOrchestrator", "RagOrchestratorFacade"])]
        self.sources = {}
        self.classes = {}
        for entry in entries:
            source = "main/java/" + entry.replace(".class", ".java")
            p = self.root / source; p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("// synthetic source " + entry, encoding="utf-8")
            self.sources[source] = sha(p)
            p = self.root / self.classroot / entry; p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"synthetic-class:" + entry.encode())
            self.classes[entry] = sha(p)
        self.test = "src/test/java/com/example/lms/toolbelt/RagComponentApiBoundaryTest.java"
        p = self.root / self.test; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("// synthetic rule fixture, not executed Java", encoding="utf-8")
        self.testclass = "owned/testclasses/" + gate.SUITE.replace(".", "/") + ".class"
        p = self.root / self.testclass; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"synthetic-rule-class")
        self.candidate = {"schema": "demo1.rag-llm.integrated-source-build.v2",
            "sourceFiles": [{"path": p, "currentSha256": h} for p, h in self.sources.items()],
            "freshProductClasses": self.classes}
        dump(self.root / "owned/candidate.json", self.candidate)
        self.inputs = {"schema": "demo1.wp8.archunit-input.v1", "classRoot": self.classroot,
            "classes": self.classes, "sources": self.sources, "artifactRoot": self.classroot,
            "testSource": {"path": self.test, "sha256": sha(self.root / self.test)},
            "testClasses": {self.testclass: sha(self.root / self.testclass)},
            "candidate": self.ref("owned/candidate.json")}
        dump(self.root / "owned/inputs.json", self.inputs)
        self.command = [str(Path(sys.executable).resolve()), "emit.py"]
        self.names = ["owned/inputs.json", "owned/candidate.json"] + sorted(self.sources) + [
            self.classroot + "/" + e for e in sorted(self.classes)] + [self.testclass]
        self.make_receipt()

    def ref(self, name):
        return {"path": name, "sha256": sha(self.root / name)}

    def make_receipt(self, *, failure=False, empty=False, omit=None, skipped=False, indent=False):
        from xml.etree.ElementTree import Element, SubElement, tostring
        names = sorted(gate.TESTS - ({omit} if omit else set()))
        suite = Element("testsuite", name=gate.SUITE, tests=str(len(names)),
                        failures=str(int(failure)), errors="0", skipped=str(int(skipped)))
        for n, name in enumerate(names):
            case = SubElement(suite, "testcase", name=name, classname=gate.SUITE)
            if failure and n == 0: SubElement(case, "failure", message="synthetic API dependency")
            if skipped and n == 1: SubElement(case, "skipped")
        xml = tostring(suite, encoding="unicode")
        scope = "RAG_COMPONENT_SCOPE importedClasses=2 components=" + ("0 names=[]" if empty else
            "2 names=[" + ", ".join(sorted(gate.REQUIRED_COMPONENTS)) + "]")
        if indent: scope = "    " + scope
        script = "from pathlib import Path\nPath('xml').mkdir(exist_ok=True)\n" + \
            "Path('xml/TEST-" + gate.SUITE + ".xml').write_text(" + repr(xml) + ", encoding='utf-8')\n" + \
            "print(" + repr(scope) + ")\nraise SystemExit(" + str(int(failure)) + ")\n"
        (self.root / "emit.py").write_text(script, encoding="utf-8")
        doc = contract("synthetic-wp8", self.command, self.names, [self.test, "emit.py"])
        dump(self.root / "owned/contract.json", doc)
        out = self.root / ("run-" + str(len(list(self.root.glob('run-*')))))
        self.report = runner.run(self.command, self.root, out, suites=[gate.SUITE],
            xml_dir=self.root / "xml", sources=self.names + [self.test, "emit.py"],
            contract="owned/contract.json", stage="archunit-components", phase="GREEN",
            command_id="archunit-focused")
        self.out = out
        self.selection = {"schema": "demo1.wp8.archunit-selection.v1",
            "candidate": self.ref("owned/candidate.json"), "inputs": self.ref("owned/inputs.json"),
            "receipt": dict(self.ref(out.name + "/run.json"), runId=self.report["runId"])}

    def choose(self, **kwargs):
        return gate.select(self.root, self.selection, **kwargs)

    def blocked(self, **kwargs):
        result = self.choose(**kwargs)
        self.assertEqual("BLOCKED", result["status"], result)
        self.assertTrue(result["diagnostics"])

    def test_valid_fresh_selection(self):
        self.assertEqual("SELECTED", self.choose()["status"])

    def test_accepts_gradle_indented_scope(self):
        self.make_receipt(indent=True)
        self.assertEqual("SELECTED", self.choose()["status"])

    def test_rejects_structural_violation(self):
        self.make_receipt(failure=True)
        self.blocked()

    def test_rejects_old_receipt(self):
        end = datetime.fromisoformat(self.report["endedAt"])
        self.blocked(now=end + timedelta(hours=2))

    def test_rejects_source_changed(self):
        (self.root / sorted(self.sources)[0]).write_text("changed source", encoding="utf-8")
        self.blocked()

    def test_rejects_class_changed(self):
        (self.root / self.classroot / sorted(self.classes)[0]).write_bytes(b"changed class")
        self.blocked()

    def test_rejects_receipt_hash_changed(self):
        self.selection["receipt"]["sha256"] = "0" * 64
        self.blocked()

    def test_rejects_wrong_run_id(self):
        self.selection["receipt"]["runId"] = "00000000-0000-0000-0000-000000000000"
        self.blocked()

    def test_rejects_missing_gate(self):
        del self.selection["receipt"]
        self.blocked()

    def test_rejects_missing_required_test(self):
        self.make_receipt(omit="activeRagComponentsDoNotDependOnApiOrControllerPackages")
        self.blocked()

    def test_rejects_skipped_required_test(self):
        self.make_receipt(skipped=True)
        self.blocked()

    def test_rejects_zero_components(self):
        self.make_receipt(empty=True)
        self.blocked()

    def test_rejects_extra_unchecked_class(self):
        p = self.root / self.classroot / gate.PACKAGES[0] / "Extra.class"
        p.write_bytes(b"extra class")
        self.blocked()

    def test_rejects_test_source_changed(self):
        (self.root / self.test).write_text("changed rule", encoding="utf-8")
        self.blocked()

    def test_rejects_candidate_changed(self):
        p = self.root / "owned/candidate.json"
        p.write_text(p.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.blocked()

    def test_rejects_xml_changed(self):
        p = self.out / ("TEST-" + gate.SUITE + ".xml")
        p.write_text(p.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.blocked()

    def test_rejects_inputs_unbound_to_run(self):
        self.inputs["classes"] = {**self.classes, gate.PACKAGES[0] + "/Extra.class": "0" * 64}
        dump(self.root / "owned/inputs.json", self.inputs)
        self.selection["inputs"] = self.ref("owned/inputs.json")
        self.blocked()

    def test_rejects_candidate_class_not_tested(self):
        extra = gate.PACKAGES[0] + "/Other.class"
        self.candidate["freshProductClasses"][extra] = "0" * 64
        dump(self.root / "owned/candidate.json", self.candidate)
        self.blocked()

    def test_rejects_rule_bytecode_changed(self):
        (self.root / self.testclass).write_bytes(b"different rule class")
        self.blocked()

    def test_rejects_missing_rule_bytecode(self):
        self.inputs["testClasses"] = {}
        dump(self.root / "owned/inputs.json", self.inputs)
        self.make_receipt()
        self.blocked()

    def test_rejects_unchecked_inner_rule_class(self):
        (self.root / self.testclass).with_name("RagComponentApiBoundaryTest$Unchecked.class").write_bytes(b"extra rule")
        self.blocked()


if __name__ == "__main__":
    unittest.main()
