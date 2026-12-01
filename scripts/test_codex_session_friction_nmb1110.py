#!/usr/bin/env python3
"""nmb1110: codex_session_friction.py 결함 은폐(defect masking) 회귀 테스트.

B 분류 지점(삼킨 예외가 성공/빈 결과로 위장되던 곳)에서 예외를 강제하고
"실패가 위로 보인다"를 단언한다: stderr 의 [NMB] <함수>: <예외타입> 한 줄,
또는 결과 dict 의 counters/errors 집계. stdlib only.
"""
import collections
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_friction as friction


def _out_with_counters():
    return {"script_calls": {"commands": 0, "failed": 0, "repeat_runs": 0,
                             "repeat_extra_calls": 0, "interactive_waits": 0,
                             "encoding_errors": 0, "interactive_samples": [],
                             "long_runs": [],
                             "by_script": collections.defaultdict(
                                 friction._new_script_row)},
            "counters": collections.Counter(), "errors": []}


def _session():
    return {"exec_calls": 0, "exec_failed": 0, "run_len": 0,
            "last_call": None, "last_row": None, "_file": "s.jsonl"}


class MarkerLineJsonDropTest(unittest.TestCase):
    """B: STRUCT_MARKERS 를 가진 줄이 json.loads 실패로 조용히 버려지던 지점."""

    def setUp(self):
        friction._NMB_WARNED.clear()

    def test_broken_marker_line_is_visible(self):
        out = {"counters": collections.Counter()}
        broken = b'{"type":"response_item","payload": BROKEN'
        with contextlib.redirect_stderr(io.StringIO()) as err:
            friction.classify_line(broken, out, 3, {})
        self.assertIn("[NMB] classify_line:", err.getvalue())
        self.assertIn("JSONDecodeError", err.getvalue())
        self.assertGreaterEqual(
            out["counters"]["marker_line_json_parse_fail"], 1)


class SinceAndFilenameTest(unittest.TestCase):
    """B: 잘못된 --since / 잘못된 rollout 파일명 날짜가 조용히 무시되던 지점."""

    def setUp(self):
        friction._NMB_WARNED.clear()

    def test_invalid_since_value_is_visible(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertIsNone(friction.parse_since("2026-13-99"))
        self.assertIn("[NMB] parse_since:", err.getvalue())

    def test_unrecognized_since_value_is_visible(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertIsNone(friction.parse_since("not-a-date"))
        self.assertIn("[NMB] parse_since:", err.getvalue())

    def test_bad_rollout_filename_date_is_visible(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertIsNone(friction.file_date(
                Path("rollout-2026-13-99T00-00-00-x.jsonl")))
        self.assertIn("[NMB] file_date:", err.getvalue())


class MalformedDurationTest(unittest.TestCase):
    """B: CommandExecution duration 파싱 실패가 0초로 조용히 둔갑하던 지점."""

    def setUp(self):
        friction._NMB_WARNED.clear()

    def test_bad_duration_is_visible(self):
        out, sess = _out_with_counters(), _session()
        item = {"type": "CommandExecution",
                "command": ["python", "scripts\\a.py"],
                "status": "completed", "exit_code": 0,
                "duration": {"secs": "not-a-number", "nanos": 0},
                "stdout": "", "stderr": ""}
        with contextlib.redirect_stderr(io.StringIO()) as err:
            friction.record_command_exec({"turn_id": "t"}, item, out, sess)
        self.assertIn("[NMB] record_command_exec:", err.getvalue())
        self.assertGreaterEqual(out["counters"]["duration_parse_fail"], 1)


class IndexRglobOSErrorTest(unittest.TestCase):
    """B: 스크립트 색인 rglob OSError 가 디렉터리째 조용히 삼켜지던 지점."""

    def setUp(self):
        friction._NMB_WARNED.clear()

    def test_rglob_failure_is_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "scripts").mkdir()
            with mock.patch.object(Path, "rglob",
                                   side_effect=OSError("denied")), \
                 contextlib.redirect_stderr(io.StringIO()) as err:
                friction.repo_script_index(tmp)
        self.assertIn("[NMB] repo_script_index:", err.getvalue())
        self.assertIn("OSError", err.getvalue())


if __name__ == "__main__":
    unittest.main()
