"""Offline tests for the redacted Spring-to-Python trace export contract."""
from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = Path(__file__).with_name("java_trace_export_contract.py")
CONTRACT_PATH = ROOT / "data" / "agent-handoff" / "vibe-arch-evo-20261128" / "reports" / "02_java_python_contract.json"


def _load_module():
    spec = importlib.util.spec_from_file_location("java_trace_export_contract", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


contract = _load_module()


def runtime_release() -> dict:
    return {
        "buildId": "37de9511-dirty-20261128-102752",
        "tag": "test-tag",
        "worktree": "main",
        "agent": "devin",
        "classpathKind": "classes-dir",
    }


def source_status(status: str = "partial", reason: str = "safe_typed_projection_only", scope: str = "process_ring") -> dict:
    return {
        "status": status,
        "reason": reason,
        "storageScope": scope,
        "historyComplete": False,
    }


def valid_record() -> dict:
    return {
        "schema": contract.SCHEMA,
        "exportedAt": "2026-11-28T14:00:00Z",
        "capturedAt": "2026-11-28T13:59:59Z",
        "answerCompletedAt": "2026-11-28T13:59:58Z",
        "producer": {
            "service": "spring-chat",
            "runtimeRelease": runtime_release(),
        },
        "correlation": {
            "snapshotId": "snapshot-2eaf7d",
            "assistantMessageIdHash": "hash:0123456789ab",
            "sessionIdHash": "hash:abcdef012345",
            "requestIdHash": "hash:001122334455",
            "traceIdHash": "hash:66778899aabb",
        },
        "execution": {
            "facts": {
                "requestedModel": "gpt-6.2-sol",
                "observedModel": "gpt-6.2-sol",
                "observedProvider": "chatgpt-oauth",
                "ragUsed": True,
                "serverElapsedMs": 1234,
                "prompt.webCount": 2,
                "chatApi.web.prefetch.stream.providerQueryHash": "hash:abcdef012345",
                "chatApi.web.prefetch.stream.providerQueryLength": 24,
            },
            "stages": [
                {
                    "seq": 1,
                    "stage": "retrieval",
                    "step": "web",
                    "component": "rag",
                    "status": "ok",
                    "durationMs": 12,
                    "returnedCount": 3,
                    "queryHash": "hash:abcdef012345",
                    "queryLen": 24,
                }
            ],
            "searches": [
                {
                    "engine": "brave",
                    "provider": "brave",
                    "stage": "web",
                    "outcome": "ok",
                    "waitedMs": 3,
                    "timeoutMs": 1000,
                    "resultCount": 2,
                    "httpStatus": 200,
                    "queryHash": "hash:abcdef012345",
                    "queryLen": 24,
                    "cacheHit": False,
                }
            ],
            "tools": [
                {"tool": "none", "status": "skipped", "durationMs": 0, "reason": "not_needed"}
            ],
            "modelAttempts": [
                {
                    "sequence": 1,
                    "lane": "primary",
                    "outcome": "success",
                    "terminal": "success",
                    "failureClass": "none",
                    "attemptObserved": True,
                    "deliveryObserved": True,
                    "observedAtElapsedMs": 1200,
                }
            ],
        },
        "heartbeat": {
            "statusBand": "OK",
            "reasonCode": "ready",
            "nextAction": "none",
            "ageMs": 0,
            "chatHarmony": {
                "status": "ok",
                "latestReason": "ready",
                "latestDegraded": False,
                "latestAgentVisible": True,
                "latestDebugAction": "none",
                "latestDebugReason": "none",
                "latestTraceRoute": "/api/diagnostics/trace/snapshot-2eaf7d/html",
            },
            "traceMemory": {
                "status": "ok",
                "latestStage": "final",
                "latestPhase": "complete",
                "latestCheckpointHistorySize": 1,
                "latestFingerprintChanged": False,
                "latestTriggered": False,
                "latestRisk": 0.25,
                "latestTraceRoute": "/api/diagnostics/trace/snapshot-2eaf7d/html",
            },
            "optionalLanes": [
                {"lane": "agentDbContext", "status": "ok", "reason": "ready", "nextAction": "none"}
            ],
            "runtimeRelease": runtime_release(),
        },
        "events": [
            {
                "id": "evt-001",
                "ts": "2026-11-28T13:59:58Z",
                "level": "INFO",
                "probe": "CHAT",
                "fingerprint": "fp-001",
                "requestIdHash": "hash:001122334455",
                "traceIdHash": "hash:66778899aabb",
                "messageHash": "hash:8899aabbccdd",
            }
        ],
        "availability": {
            "trace": source_status(),
            "events": source_status("partial", "bounded_current_ring", "process_ring"),
            "evidence": source_status("partial", "retained_public_evidence", "assistant_body"),
            "prompt": source_status("partial", "typed_metadata_only_delivery_unknown", "durable_pointer"),
        },
    }


class JavaTraceExportContractTest(unittest.TestCase):
    def test_valid_record_passes(self) -> None:
        self.assertEqual([], contract.validate_record(valid_record()))

    def test_valid_ndjson_payload_passes(self) -> None:
        row = json.dumps(valid_record(), ensure_ascii=False, separators=(",", ":"))
        report = contract.validate_payload(row + "\n" + row + "\n", source="sample.ndjson")
        self.assertTrue(report.ok, report.errors)
        self.assertEqual(2, report.records)

    def test_secret_values_and_raw_query_keys_are_rejected(self) -> None:
        bad = copy.deepcopy(valid_record())
        bad["execution"]["facts"]["fallbackReason"] = "sk" + "-" + "a" * 30
        bad["execution"]["facts"]["rawQuery"] = "raw sensitive question"
        errors = contract.validate_record(bad)
        joined = "\n".join(errors)
        self.assertIn("secret-shaped value", joined)
        self.assertIn("raw-content-like key", joined)
        self.assertIn("rawQuery", joined)

    def test_hash_type_and_boolean_type_are_enforced(self) -> None:
        bad = copy.deepcopy(valid_record())
        bad["execution"]["facts"]["chatApi.web.prefetch.stream.providerQueryHash"] = "abcdef012345"
        bad["execution"]["facts"]["ragUsed"] = "true"
        errors = contract.validate_record(bad)
        joined = "\n".join(errors)
        self.assertIn("providerQueryHash: expected hash:[0-9a-f]{12}", joined)
        self.assertIn("ragUsed: expected boolean", joined)

    def test_producer_bounds_and_model_attempt_enums_are_enforced(self) -> None:
        bad = copy.deepcopy(valid_record())
        bad["execution"]["stages"] = bad["execution"]["stages"] * (contract.MAX_STAGES + 1)
        bad["execution"]["modelAttempts"][0]["lane"] = "side-channel"
        errors = contract.validate_record(bad)
        joined = "\n".join(errors)
        self.assertIn("array exceeds producer bound", joined)
        self.assertIn("lane: value is outside the producer enum", joined)

    def test_contract_document_matches_validator(self) -> None:
        data = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
        self.assertEqual([], contract.validate_contract(data))
        self.assertIs(True, data["zeroHotPathIpc"])
        self.assertGreaterEqual(len(data["allowlistedFields"]), 5)
        self.assertEqual(sorted(contract.FACT_FIELDS), data["fieldAllowlist"]["facts"])

    def test_cli_validate_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "trace.ndjson"
            artifact.write_text(json.dumps(valid_record(), ensure_ascii=False) + "\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                valid_code = contract.main(["validate", str(artifact)])
            self.assertEqual(0, valid_code)
            artifact.write_text('{"schema":"wrong"}\n', encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                invalid_code = contract.main(["validate", str(artifact)])
            self.assertEqual(1, invalid_code)


if __name__ == "__main__":
    unittest.main()
