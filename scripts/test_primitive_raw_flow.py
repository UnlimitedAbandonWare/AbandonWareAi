#!/usr/bin/env python3
"""test_primitive_raw_flow.py - primitive_raw_flow.py 단위 테스트."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# scripts 경로 추가
sys.path.insert(0, str(Path(__file__).resolve().parent))
import primitive_raw_flow


class TestPrimitiveRawFlow(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_primitive_raw_flow_")
        self.base_dir = Path(self.tmpdir)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_lifecycle_push_claim_complete(self):
        # 1. Push
        push_args = primitive_raw_flow.argparse.Namespace(
            base_dir=str(self.base_dir),
            name="unit_test_task",
            content="sample raw task content",
            file=None,
            json_payload=None,
        )
        rc = primitive_raw_flow.cmd_push(push_args)
        self.assertEqual(rc, 0)

        queue_files = list((self.base_dir / "queue").glob("*.txt"))
        self.assertEqual(len(queue_files), 1)
        task_id = queue_files[0].stem

        # 2. Claim
        claim_args = primitive_raw_flow.argparse.Namespace(
            base_dir=str(self.base_dir),
            worker="test_worker_1",
            quiet=False,
        )
        rc = primitive_raw_flow.cmd_claim(claim_args)
        self.assertEqual(rc, 0)
        self.assertEqual(len(list((self.base_dir / "queue").glob("*.txt"))), 0)
        running_files = list((self.base_dir / "running").glob("*.txt"))
        self.assertEqual(len(running_files), 1)
        self.assertEqual(running_files[0].stem, task_id)

        # 3. Complete
        complete_args = primitive_raw_flow.argparse.Namespace(
            base_dir=str(self.base_dir),
            task_id=task_id,
            notes="completed successfully",
        )
        rc = primitive_raw_flow.cmd_complete(complete_args)
        self.assertEqual(rc, 0)
        self.assertEqual(len(list((self.base_dir / "running").glob("*.txt"))), 0)
        done_files = list((self.base_dir / "done").glob("*.txt"))
        self.assertEqual(len(done_files), 1)
        self.assertEqual(done_files[0].stem, task_id)

        # Journal 확인
        journal_path = self.base_dir / "journal.jsonl"
        self.assertTrue(journal_path.exists())
        lines = journal_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 3)  # PUSHED, CLAIMED, COMPLETED

    def test_lifecycle_fail(self):
        push_args = primitive_raw_flow.argparse.Namespace(
            base_dir=str(self.base_dir),
            name="fail_task",
            content="failing content",
            file=None,
            json_payload=None,
        )
        primitive_raw_flow.cmd_push(push_args)

        claim_args = primitive_raw_flow.argparse.Namespace(
            base_dir=str(self.base_dir),
            worker="test_worker_2",
            quiet=True,
        )
        primitive_raw_flow.cmd_claim(claim_args)

        running_files = list((self.base_dir / "running").glob("*.txt"))
        task_id = running_files[0].stem

        fail_args = primitive_raw_flow.argparse.Namespace(
            base_dir=str(self.base_dir),
            task_id=task_id,
            reason="simulated failure",
        )
        rc = primitive_raw_flow.cmd_fail(fail_args)
        self.assertEqual(rc, 0)
        failed_files = list((self.base_dir / "failed").glob(f"{task_id}.txt"))
        self.assertEqual(len(failed_files), 1)
        err_files = list((self.base_dir / "failed").glob(f"{task_id}.err.txt"))
        self.assertEqual(len(err_files), 1)
        self.assertIn("simulated failure", err_files[0].read_text(encoding="utf-8"))

    def test_compact_wal_rotation(self):
        journal_path = self.base_dir / "journal.jsonl"
        journal_path.write_text('{"event": "dummy1"}\n{"event": "dummy2"}\n', encoding="utf-8")

        compact_args = primitive_raw_flow.argparse.Namespace(base_dir=str(self.base_dir))
        rc = primitive_raw_flow.cmd_compact(compact_args)
        self.assertEqual(rc, 0)

        archive_files = list((self.base_dir / "archive").glob("journal_snapshot_*.jsonl"))
        self.assertEqual(len(archive_files), 1)

        # 현재 저널은 축약 엔트리 1개만 남음
        current_lines = journal_path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(current_lines), 1)
        self.assertIn("SNAPSHOT_COMPACTED", current_lines[0])

    def test_status_output(self):
        status_args = primitive_raw_flow.argparse.Namespace(base_dir=str(self.base_dir))
        rc = primitive_raw_flow.cmd_status(status_args)
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
