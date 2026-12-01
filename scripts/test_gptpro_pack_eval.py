"""Contract tests with synthetic ZIP archives and feedback only."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from scripts.gptpro_pack_eval import (
    BENCHMARK_QUESTIONS,
    evaluate_packages,
    record_feedback,
    render_benchmark_markdown,
    verify_zip_archive,
)


SOURCE = "main/java/example/ChatWorkflow.java"
EVIDENCE = "_GPTPRO_EVIDENCE/"
MANIFEST = "manifest.json"
SECRET = "sk-proj-" + "SyntheticAb3" * 4
KPIS = {
    "source_preservation_rate", "key_info_inclusion_rate",
    "structure_comprehension_score", "error_analysis_accuracy",
    "hallucination_rate", "evidence_traceability_rate", "redundancy_rate",
    "requery_count", "compression_efficiency", "processing_efficiency",
    "security_safety",
}


def binding(name, content):
    payload = content.encode("utf-8")
    return {"path": name, "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(), "snapshot": "fixture"}


class PackEvalTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.baseline = self.zip_file("baseline", {
            SOURCE: "class ChatWorkflow {}\n" * 40,
            "main/resources/application.yml": "spring: {}\n",
            "docs/copy.md": "spring: {}\n",
        })
        self.payload = {
            SOURCE: "class ChatWorkflow {}\n" * 40,
            "main/resources/application.yml": "spring: {}\n",
            "_CODE_MAP.md": "# Code map\n" + SOURCE + ":1\n",
            "_CHANGES.md": "# Changes\n## Recent commits\na1b2c3d change\n",
            "_RUNTIME.md": "# Runtime\nhealth: HTTP 200\n",
            EVIDENCE + "debug/example.txt": "webCount=2 citable=0 ERROR\n",
        }
        self.upgraded = self.bound_zip(self.payload)

    def zip_file(self, name, files):
        path = self.root / (name + ".zip")
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            for filename, content in files.items():
                archive.writestr(filename, content.encode("utf-8"))
        return path

    def bound_zip(self, files, *, declared=None, sharded=False, name="upgraded"):
        rows = [binding(path, content) for path, content in (declared or files).items()]
        manifest = {"evidence_schema_version": 2, "snapshot": {"snapshot_id": "fixture"}}
        if sharded:
            page = json.dumps({"payloads": rows}, ensure_ascii=False)
            shard = EVIDENCE + "manifests/m0001.json"
            files = {**files, shard: page}
            manifest["payload_shards"] = [binding(shard, page)]
        else:
            manifest["payloads"] = rows
        return self.zip_file(name, {**files, MANIFEST: json.dumps(manifest)})

    def evaluate(self, **kwargs):
        return evaluate_packages(self.baseline, self.upgraded, self.root, **kwargs)

    def test_benchmark_and_cold_report(self):
        self.assertEqual([q["id"] for q in BENCHMARK_QUESTIONS],
                         [f"Q{i}" for i in range(1, 7)])
        for question in BENCHMARK_QUESTIONS:
            for key in ("question", "expectedAnchors", "forbiddenTraps"):
                self.assertTrue(question[key])
        report = self.evaluate()
        self.assertEqual(report, self.evaluate())
        self.assertEqual(set(report["kpis"]), KPIS)
        self.assertEqual(report["gptProWebLiveVerification"]["status"], "NOT_RUN")
        kpis = report["kpis"]
        for key in ("structure_comprehension_score", "error_analysis_accuracy",
                    "hallucination_rate", "requery_count", "processing_efficiency"):
            self.assertEqual(kpis[key]["status"], "NOT_OBSERVED")
            self.assertIsNone(kpis[key]["upgraded"])
        for key in ("key_info_inclusion_rate", "evidence_traceability_rate", "redundancy_rate"):
            self.assertEqual(kpis[key]["status"], "IMPROVED")
        for key in ("source_preservation_rate", "security_safety"):
            self.assertEqual(kpis[key]["status"], "UNCHANGED")
        self.assertEqual(kpis["source_preservation_rate"]["upgraded"], 1.0)
        archive = report["archiveVerification"]["upgraded"]
        expected_compression = 1 - self.upgraded.stat().st_size / archive["expandedBytesRead"]
        self.assertEqual(kpis["compression_efficiency"]["upgraded"], expected_compression)
        markdown = render_benchmark_markdown(report)
        for name in KPIS:
            self.assertIn(name, markdown)
        self.assertIn("NOT_RUN", markdown)
        self.assertIn("SOL 6.2", markdown)

    def test_supplied_qa_and_measured_build_seconds(self):
        report = self.evaluate(
            qa_results={
                "baseline": {"structure_comprehension_score": 0.6,
                             "hallucination_rate": 0.5, "requery_count": 0},
                "upgraded": {"structure_comprehension_score": 0.5,
                             "hallucination_rate": 0.2, "requery_count": 0,
                             "error_analysis_accuracy": 1.0},
                "gptProWebLiveVerification": {"status": "PASS"},
            },
            baseline_build_sec=3.0, upgraded_build_sec=2.0,
        )
        expected = {"structure_comprehension_score": "REGRESSED",
                    "hallucination_rate": "IMPROVED", "requery_count": "UNCHANGED",
                    "error_analysis_accuracy": "NOT_OBSERVED", "processing_efficiency": "IMPROVED"}
        for key, status in expected.items():
            self.assertEqual(report["kpis"][key]["status"], status)
        self.assertEqual(report["kpis"]["error_analysis_accuracy"]["upgraded"], 1.0)
        self.assertEqual(report["gptProWebLiveVerification"]["status"], "NOT_RUN")
        with self.assertRaises(ValueError):
            self.evaluate(qa_results={"baseline": {"hallucination_rate": float("nan")}})
        with self.assertRaises(ValueError):
            self.evaluate(upgraded_build_sec=float("inf"))

    def test_context_placeholders_do_not_count_as_evidence(self):
        self.upgraded = self.zip_file("placeholders", {
            "_CODE_MAP.md": "# Code map\nNOT_RUN: unavailable\n",
            EVIDENCE + "debug/empty.txt": "# Trace\nnot_observed\n",
        })
        self.assertEqual(self.evaluate()["kpis"]["key_info_inclusion_rate"]["upgraded"], 0.0)

    def test_preservation_and_hash_bindings_check_actual_bytes(self):
        self.upgraded = self.bound_zip(self.payload, sharded=True)
        self.assertEqual(self.evaluate()["kpis"]["evidence_traceability_rate"]["upgraded"], 1.0)
        changed = {**self.payload, SOURCE: "class ChatWorkflow {}\n"}
        self.upgraded = self.bound_zip(changed, declared=self.payload)
        kpis = self.evaluate()["kpis"]
        self.assertEqual(kpis["source_preservation_rate"]["status"], "REGRESSED")
        self.assertEqual(kpis["source_preservation_rate"]["upgraded"], 0.5)
        self.assertLess(kpis["evidence_traceability_rate"]["upgraded"], 1.0)

    def test_unsafe_archives_fail_security_without_echoing_members(self):
        self.upgraded = self.zip_file("unsafe", {
            "../outside.py": "unsafe", ".env": "name=value",
            "main/java/a.java": SECRET, "MAIN/java/A.java": "duplicate",
            "_RUNTIME.md": "Cookie: session=synthetic-cookie",
        })
        report = self.evaluate()
        self.assertEqual(report["kpis"]["security_safety"]["status"], "REGRESSED")
        for private in ("../outside.py", SECRET, "synthetic-cookie"):
            self.assertNotIn(private, json.dumps(report))
        with ZipFile(self.upgraded, "w") as archive:
            link = ZipInfo("link")
            link.create_system = 3
            link.external_attr = 0o120777 << 16
            archive.writestr(link, b"target")
        self.assertFalse(verify_zip_archive(self.upgraded).verification["passed"])
        self.upgraded.write_bytes(b"broken ZIP")
        report = self.evaluate()
        self.assertEqual(report["kpis"]["security_safety"]["upgraded"], 0)
        self.assertIsNone(report["kpis"]["source_preservation_rate"]["upgraded"])

    def test_crc_failure_and_unsafe_windows_names(self):
        crc_path = self.root / "crc.zip"
        marker = b"CRC synthetic payload"
        with ZipFile(crc_path, "w", ZIP_STORED) as archive:
            archive.writestr(SOURCE, marker)
        crc_path.write_bytes(crc_path.read_bytes().replace(marker, b"X" * len(marker)))
        self.assertEqual(verify_zip_archive(crc_path).verification["findings"],
                         {"unreadable_member": 1})
        bad_paths = self.zip_file("windows", {"main/java/COM1.txt": "bad",
                                             "main/resources/file": "regular",
                                             "main/resources/file/child.txt": "collision"})
        self.assertEqual(verify_zip_archive(bad_paths).verification["findings"],
                         {"unsafe_or_duplicate_path": 2})

    def test_feedback_is_appended_and_sanitized(self):
        path = record_feedback(
            self.root, issue_type="missing", summary="누락\nCookie: session=synthetic-cookie",
            missing_paths=[SOURCE, SOURCE, "../escape.txt", ".env", "C:\\Users\\name\\file",
                           "main/" + SECRET + ".txt"],
        )
        self.assertEqual(path.relative_to(self.root).as_posix(),
                         "data/agent-handoff/gptpro-pack-feedback.jsonl")
        self.assertEqual(record_feedback(
            self.root, issue_type="trace",
            summary=f'key {SECRET}; password="synthetic phrase with spaces"', profile="evidence"), path)
        raw = path.read_text(encoding="utf-8")
        first, second = map(json.loads, raw.splitlines())
        self.assertEqual(first["missingPaths"], [SOURCE])
        self.assertEqual(first["profile"], "backup")
        self.assertEqual(second["profile"], "evidence")
        self.assertIn("누락", raw)
        for private in (SECRET, "synthetic-cookie", "escape.txt", ".env", "phrase with spaces"):
            self.assertNotIn(private, raw)

    def test_compare_and_feedback_cli(self):
        script = Path(__file__).with_name("gptpro_pack_eval.py").resolve()
        command = [sys.executable, "-B", str(script)]
        qa = self.root / "qa.json"
        qa.write_text('{"upgraded":{"requery_count":2}}', encoding="utf-8")
        result = subprocess.run(command + [
            "compare", "--baseline", self.baseline.name, "--upgraded", self.upgraded.name,
            "--root", str(self.root), "--out-json", "result.json",
            "--out-md", "result.md", "--qa-json", "qa.json",
        ], capture_output=True, encoding="utf-8", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads((self.root / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(report["kpis"]["requery_count"]["upgraded"], 2)
        self.assertEqual((self.root / "result.md").read_text(encoding="utf-8"),
                         render_benchmark_markdown(report))
        result = subprocess.run(command + [
            "record-feedback", "--root", str(self.root), "--issue-type", "missing",
            "--summary", "Missing code", "--missing-path", SOURCE,
        ], capture_output=True, encoding="utf-8", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "data/agent-handoff/gptpro-pack-feedback.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
