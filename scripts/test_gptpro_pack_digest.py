import json
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.gptpro_pack_digest import build_evidence_digest


class EvidenceDigestTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.scanned = []

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content),
                        encoding="utf-8")
        return path

    def scan(self, path, line):
        self.assertNotRegex(line, r"[\r\n]")
        self.scanned.append((path, line))
        return [(1, "fixture-secret")] if "SCANNER_MARKER" in line else []

    def digest(self, stamp="2026-12-01T16:00:00+09:00"):
        return build_evidence_digest(
            self.root, ["not-opened.txt"], ["not-opened.txt"], self.scan,
            kst_now=stamp, deterministic=True,
        )

    def junit(self, run, stamp, cases):
        definitions = [
            f'<testcase classname="Demo" name="{name}">{outcome}</testcase>'
            for name, outcome in cases.items()
        ]
        self.write(f"build/{run}/test-results/task/TEST-Demo.xml",
                   f'<testsuite name="Demo" timestamp="{stamp}">'
                   + "".join(definitions) + "</testsuite>")

    def test_current_evidence_and_explicit_live_boundary(self):
        self.write("var/rag-launcher/one/result.json", {
            "status": "failed", "stage": "compile",
            "firstErrorExcerpt": ["error: token=fixture-value-9", "SCANNER_MARKER"],
        })
        self.write("var/debug/dev-local-verify.json", {
            "status": "PASS", "url": "http://127.0.0.1:18180/chat",
            "checks": [{"name": "browser", "status": "pass", "text": "PRIVATE_CHAT"}],
        })
        self.write("var/debug/chat-session-traces/export/latest.json", {
            "schema": "awx.chat-session-trace-latest.v2", "queryHash": "abcdef012345",
            "queryForm": "hash", "exportedAtUtc": "2026-12-01T06:00:00Z", "recordCount": 2,
            "exportDir": ".secrets/credentials.json", "prompt": "PRIVATE_CHAT",
        })
        self.write("logs/application.log", "ERROR build failed\nERROR build failed\n")
        markdown, meta = self.digest()
        self.assertEqual(meta["current"]["launchers"][0]["stage"], "compile")
        self.assertEqual(meta["current"]["tracePointer"]["recordCount"], 2)
        self.assertEqual(meta["current"]["logs"]["matchingLines"], 2)
        self.assertEqual(sum(meta["current"]["logs"]["signatures"].values()), 2)
        self.assertEqual(len(meta["verification"]["VERIFIED_LIVE"]), 1)
        self.assertIn("| VERIFIED_LIVE |", markdown)
        self.assertIn("| UNIT_ONLY |", markdown)
        self.assertIn("| NOT_RUN |", markdown)
        self.assertIn("***REDACTED***", markdown)
        self.assertTrue(any("***REDACTED***" in line for _, line in self.scanned))
        disclosure = markdown + json.dumps(meta) + repr(self.scanned)
        for absent in ("fixture-value-9", "PRIVATE_CHAT", ".secrets/credentials.json"):
            self.assertNotIn(absent, disclosure)
        self.assertNotIn("SCANNER_MARKER", markdown + json.dumps(meta))

    def test_junit_history_uses_latest_executed_outcome_and_requires_order(self):
        failure = "<failure>PRIVATE_XML_BODY</failure>"
        self.junit("z-first", "2026-11-29T00:00:00Z", {
            "fixed": failure, "relapse": failure, "skipped": failure})
        self.junit("a-second", "2026-11-30T00:00:00Z", {
            "fixed": "", "relapse": "", "skipped": "<skipped/>", "tie": failure})
        self.junit("b-second", "2026-11-30T00:00:00Z", {"tie": ""})
        self.junit("c-last", "2026-12-01T00:00:00Z", {"relapse": failure})
        markdown, meta = self.digest()
        self.assertEqual(meta["issues"]["tests"]["redToGreen"], ["Demo.fixed"])
        self.assertEqual(meta["issues"]["tests"]["unrecoveredRed"],
                         ["Demo.relapse", "Demo.skipped", "Demo.tie"])
        self.assertEqual(len(meta["verification"]["UNIT_ONLY"]), 4)
        self.assertEqual(meta["verification"]["VERIFIED_LIVE"], [])
        self.assertIn("18180 /chat", markdown)
        self.assertNotIn("PRIVATE_XML_BODY", markdown + repr(self.scanned))

    def test_journals_fleets_leases_and_uaw_scope(self):
        for name, status, result in [
            ("fixed", "closed", "verified"), ("active", "in_progress", None),
            ("limited", "closed", "partial"), ("wait", "hold", None),
        ]:
            self.write(f"data/agent-handoff/codex-autonomy/{name}/journal.json", {
                "status": status, "result": result, "plannedScope": ["scripts/active.py"],
                "events": [{"text": "PRIVATE_EVENT"}],
            })
        self.write("data/agent-handoff/devin-fleet/a.fleet-progress.json", {
            "jobs": {"one": {"stage": "ACTIVE", "state": "RUNNING", "context": "PRIVATE_JOB"},
                     "two": {"stage": "PASS", "state": "DONE"}},
        })
        self.write("var/agent-scope-leases/new.lock/lease.json", {
            "targetPaths": ["scripts/owned.py", ".env.local"],
            "expiresAtUtc": "2026-12-01T08:00:00Z",
        })
        self.write("var/agent-scope-leases/expired.json", {
            "targetPaths": ["scripts/expired.py"], "expiresAtUtc": "2026-12-01T06:00:00Z",
        })
        self.write("UAW.txt", "before\n[uaw:changes-and-open] title\n- Keep this open\n"
                   "[uaw:validation] next\n- Keep this outside\n")
        markdown, meta = self.digest()
        self.assertEqual(meta["issues"]["journalCounts"],
                         {"verified": 1, "in_progress": 1, "partial": 1, "hold": 1})
        self.assertEqual(meta["handoff"]["fleets"][0]["counts"]["running"], 1)
        self.assertEqual(meta["handoff"]["fleets"][0]["counts"]["done"], 1)
        self.assertEqual(meta["handoff"]["scope"]["activeCount"], 1)
        self.assertEqual(meta["handoff"]["scope"]["targets"], ["scripts/owned.py"])
        self.assertIn("Keep this open", markdown)
        self.assertNotRegex(markdown + repr(meta) + repr(self.scanned),
                            r"Keep this outside|PRIVATE_|\.env\.local")

    def test_blocked_files_and_trace_target_are_never_opened(self):
        blocked = {
            self.write(f"logs/{name}", "ERROR PRIVATE_BODY")
            for name in (".env.log", ".secrets/a.log", "auth.json", "providers.json",
                         "credentials.log", "cert.pem", "private.key", "raw-prompts.log")
        }
        blocked.add(self.write("var/debug/chat-session-traces/export/payload/records.json", "[]"))
        self.write("var/debug/chat-session-traces/export/latest.json",
                   {"exportDir": "payload", "text": "PRIVATE_BODY"})
        self.write("logs/safe.log", "ERROR user prompt: PRIVATE_BODY\n")
        alias = self.root / "logs" / "alias.log"
        try:
            os.link(self.root / "logs" / ".env.log", alias)
            blocked.add(alias)
        except OSError:
            pass
        open_path = Path.open

        def guard(path, *args, **kwargs):
            self.assertNotIn(path, blocked)
            return open_path(path, *args, **kwargs)

        with patch.object(Path, "open", guard):
            markdown, meta = self.digest()
        self.assertNotIn("PRIVATE_BODY", markdown + repr(meta) + repr(self.scanned))

    def test_partial_inputs_and_deterministic_result_without_clock(self):
        self.write("var/debug/dev-compile-verify.json", {
            "status": "pass", "url": "http://127.0.0.1:18180/health",
            "text": "http://127.0.0.1:18180/chat",
        })
        self.write("var/debug/dev-failed-verify.json", {
            "status": "failed", "url": "http://localhost:18180/chat",
            "checks": [{"status": "pass", "url": "http://localhost:18180/chat"}],
        })
        self.write("var/rag-launcher/bad/result.json", "{invalid json")
        self.write("data/agent-handoff/codex-autonomy/fallback/journal.json",
                   {"status": "in_progress", "plannedScope": ["scripts/fallback.py"]})
        first = self.digest("")
        self.assertEqual(first, self.digest(""))
        self.assertEqual(first[1]["verification"]["VERIFIED_LIVE"], [])
        self.assertEqual(first[1]["current"]["launchers"][0]["status"], "unavailable")
        self.assertEqual(first[1]["handoff"]["scope"]["source"], "active_journals")
        self.assertEqual(first[1]["handoff"]["scope"]["targets"], ["scripts/fallback.py"])

    def test_structured_failure_signatures_and_reconstructed_pointer(self):
        digest = "abcdef012345"
        self.write("var/debug/chat-session-traces/export/latest.json", {
            "schema": "awx.chat-session-trace-latest.v2", "queryHash": digest,
            "queryForm": "PRIVATE_MISLABELED_FIELD", "exportDir": "PRIVATE_POINTER",
        })
        events = [{"kind": "NAVER_TRACE_TIMEOUT", "message": "PRIVATE_DIAGNOSTIC"},
                  {"kind": "SEARCH_AFTER_FILTER_STARVATION", "prompt": "PRIVATE_PROMPT"}]
        self.write("logs/failure-pattern.jsonl", "\n".join(map(json.dumps, events)))
        markdown, meta = self.digest()
        pointer = meta["current"]["tracePointer"]
        export_id = hashlib.sha256(digest.encode("ascii")).hexdigest()[:16]
        self.assertTrue(pointer["exportDir"].endswith("/export-" + export_id))
        self.assertEqual(meta["current"]["logs"]["signatures"], {
            "NAVER_TRACE_TIMEOUT": 1, "SEARCH_AFTER_FILTER_STARVATION": 1,
        })
        self.assertNotIn("PRIVATE_", markdown + repr(meta) + repr(self.scanned))
