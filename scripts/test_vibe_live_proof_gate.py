#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for scripts/vibe_live_proof_gate.py
"""

import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, MagicMock

import vibe_live_proof_gate as gate


class TestVibeLiveProofGate(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.source_path = os.path.join(self.tmp_dir.name, "SampleService.java")
        with open(self.source_path, "w", encoding="utf-8") as f:
            f.write("// Original source code\npublic class SampleService {}\n")

        self.artifact_path = os.path.join(self.tmp_dir.name, "SampleService.class")
        with open(self.artifact_path, "wb") as f:
            f.write(b"\xca\xfe\xba\xbe")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_tier1_source_not_found(self):
        rep = gate.evaluate_gate(source="non_existent_file.java")
        self.assertEqual(rep["status"], "FAIL")
        self.assertEqual(rep["reasonCode"], "SOURCE_FILE_NOT_FOUND")

    def test_tier2_build_stale(self):
        # Make artifact older than source
        past_time = time.time() - 100
        now_time = time.time()
        os.utime(self.artifact_path, (past_time, past_time))
        os.utime(self.source_path, (now_time, now_time))

        rep = gate.evaluate_gate(
            source=self.source_path,
            artifact=self.artifact_path,
            port=None,
            url=None
        )
        self.assertEqual(rep["status"], "FAIL")
        self.assertEqual(rep["reasonCode"], "BUILD_STALE_VERSUS_SOURCE")

    def test_tier3_process_pending_restart(self):
        # Artifact updated now
        now_time = time.time()
        os.utime(self.source_path, (now_time, now_time))
        os.utime(self.artifact_path, (now_time, now_time))

        # Mock process started 1 hour ago
        mock_p_info = {
            "pid": 99999,
            "startTimeIso": "2026-11-09T01:00:00Z",
            "timestamp": now_time - 3600
        }

        with patch("vibe_live_proof_gate.find_listening_pid", return_value=99999):
            with patch("vibe_live_proof_gate.get_process_start_time", return_value=mock_p_info):
                rep = gate.evaluate_gate(
                    source=self.source_path,
                    artifact=self.artifact_path,
                    port=18180,
                    url=None
                )
                self.assertEqual(rep["status"], "FAIL")
                self.assertEqual(rep["reasonCode"], "RUNTIME_PENDING_RESTART")

    def test_tier4_http_forbidden_fallback(self):
        now_time = time.time()
        os.utime(self.source_path, (now_time - 10, now_time - 10))
        os.utime(self.artifact_path, (now_time - 5, now_time - 5))

        mock_p_info = {
            "pid": 99999,
            "startTimeIso": "2026-11-09T05:00:00Z",
            "timestamp": now_time + 10
        }

        mock_http_fail = {
            "url": "http://127.0.0.1:18180/chat",
            "ok": False,
            "statusCode": 200,
            "reason": "Forbidden fallback strings found: spend_guard",
            "bodyLength": 500,
            "expectMatched": True,
            "forbiddenFound": ["spend_guard"]
        }

        with patch("vibe_live_proof_gate.find_listening_pid", return_value=99999):
            with patch("vibe_live_proof_gate.get_process_start_time", return_value=mock_p_info):
                with patch("vibe_live_proof_gate.check_live_http", return_value=mock_http_fail):
                    rep = gate.evaluate_gate(
                        source=self.source_path,
                        artifact=self.artifact_path,
                        port=18180,
                        url="http://127.0.0.1:18180/chat",
                        forbid_substrs=["spend_guard"]
                    )
                    self.assertEqual(rep["status"], "FAIL")
                    self.assertEqual(rep["reasonCode"], "UNEXPECTED_FALLBACK")

    def test_all_tiers_pass_green(self):
        now_time = time.time()
        os.utime(self.source_path, (now_time - 20, now_time - 20))
        os.utime(self.artifact_path, (now_time - 10, now_time - 10))

        mock_p_info = {
            "pid": 99999,
            "startTimeIso": "2026-11-09T05:00:00Z",
            "timestamp": now_time  # Started after build
        }

        mock_http_pass = {
            "url": "http://127.0.0.1:18180/chat",
            "ok": True,
            "statusCode": 200,
            "reason": None,
            "bodyLength": 12000,
            "expectMatched": True,
            "forbiddenFound": []
        }

        with patch("vibe_live_proof_gate.find_listening_pid", return_value=99999):
            with patch("vibe_live_proof_gate.get_process_start_time", return_value=mock_p_info):
                with patch("vibe_live_proof_gate.check_live_http", return_value=mock_http_pass):
                    rep = gate.evaluate_gate(
                        source=self.source_path,
                        artifact=self.artifact_path,
                        port=18180,
                        url="http://127.0.0.1:18180/chat",
                        expect_substr="ChatUI"
                    )
                    self.assertEqual(rep["status"], "PASS")
                    self.assertEqual(rep["reasonCode"], "LIVE_VERIFIED_GREEN")


if __name__ == "__main__":
    unittest.main()
