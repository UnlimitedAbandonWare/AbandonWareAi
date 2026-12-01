#!/usr/bin/env python3
"""test_bounded_output_filter.py — Unit tests for scripts.bounded_output_filter."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

import scripts.bounded_output_filter as bof

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "bounded_output_filter.py"


def _json_lines(n, fill=120):
    for i in range(n):
        yield json.dumps({"i": i, "pad": "x" * fill}).encode("utf-8") + b"\n"


class TestBoundedOutputFilter(unittest.TestCase):
    def test_passthrough_within_limits(self):
        data = [b"alpha\n", b"beta\n", b"gamma\n"]
        out = bof.filter_lines(iter(data), max_lines=300, max_bytes=32768)
        self.assertEqual(out, b"".join(data))

    def test_line_overflow_head_notice_tail(self):
        data = [f"line-{i:05d}\n".encode() for i in range(1000)]
        out = bof.filter_lines(iter(data), max_lines=300, max_bytes=1 << 20)
        emitted = out.split(b"\n")
        self.assertEqual(emitted[0], b"line-00000")
        self.assertIn(b"line-00099", out)
        self.assertIn(b"line-00900", out)
        self.assertNotIn(b"line-00500", out)
        notice = [line for line in emitted if b"TRUNCATED" in line]
        self.assertEqual(len(notice), 1)
        self.assertIn(b"1000 lines", notice[0])
        self.assertIn(b"omitted 800 lines", notice[0])
        self.assertEqual(emitted[-2], b"line-00999")

    def test_byte_overflow_stays_under_ceiling(self):
        data = [b"y" * 5000 + b"\n" for _ in range(20)]
        out = bof.filter_lines(iter(data), max_lines=300, max_bytes=32768)
        self.assertLessEqual(len(out), 32768)
        self.assertIn(b"TRUNCATED", out)

    def test_ten_mb_stream_bounded_under_35kb_json_integrity(self):
        payload = list(_json_lines(80_000))
        self.assertGreater(sum(len(line) for line in payload), 10 * 1024 * 1024)
        out = bof.filter_lines(iter(payload), max_lines=300, max_bytes=32768)
        self.assertLess(len(out), 35 * 1024)
        marker_count = 0
        for line in out.split(b"\n"):
            if not line:
                continue
            if line.startswith(b"[bounded_output_filter]") or line.startswith(b"..."):
                marker_count += 1
                continue
            json.loads(line.decode("utf-8"))
        self.assertGreaterEqual(marker_count, 1)

    def test_command_mode_exit_code(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--",
             sys.executable, "-c",
             "import sys\nfor i in range(500): print('row', i)\nsys.exit(3)"],
            capture_output=True, cwd=str(ROOT))
        self.assertEqual(proc.returncode, 3)
        self.assertIn(b"TRUNCATED", proc.stdout)
        self.assertIn(b"row 499", proc.stdout)

    def test_stdin_mode_respects_limits(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--max-lines", "10", "--max-bytes", "4096"],
            input=b"x\n" * 500, capture_output=True, cwd=str(ROOT))
        self.assertEqual(proc.returncode, 0)
        self.assertIn(b"TRUNCATED", proc.stdout)
        self.assertLessEqual(len(proc.stdout), 4096)


if __name__ == "__main__":
    unittest.main()
