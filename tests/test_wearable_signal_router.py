"""tests.test_wearable_signal_router — 웨어러블 신호 라우터 단위 테스트.

커버: 디바이스 감지(MRBD/G2/모호/미상), 시그널 감지(재시작/캡션/비주얼/인덱스),
--verify 전수 존재 확인, --list 동작, JSON 스키마·NOT_RUN 계약, 인덱스 문서 존재.
Repo 파일은 읽기 전용 — 네트워크·서버·디바이스 호출 없음.
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import wearable_signal_router as wsr  # noqa: E402

INDEX_DOC = ROOT / "docs" / "display" / "WEARABLE_DISPLAY_SIGNAL_INDEX.md"


def _run_cli(*cli_args):
    return subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "wearable_signal_router.py"),
         *cli_args],
        capture_output=True, text=True, encoding="utf-8", errors="replace")


class DeviceDetectTests(unittest.TestCase):
    """신호 텍스트 → 디바이스 레인 감지."""

    def test_mrbd_keywords_route_to_mrbd(self):
        for ask in ["mrbd 재시작", "Meta Display 안 떠", "레이벤 600x600 렌즈",
                    "receiver.js 수정"]:
            dev, score, _ = wsr.detect_device(ask)
            self.assertEqual("mrbd", dev, ask)
            self.assertGreater(score, 0)

    def test_g2_keywords_route_to_g2(self):
        for ask in ["g2 재시작", "even realities 검증", "이븐 576x288",
                    "even hub simulator"]:
            dev, score, _ = wsr.detect_device(ask)
            self.assertEqual("g2", dev, ask)
            self.assertGreater(score, 0)

    def test_no_device_keyword_returns_none(self):
        dev, score, _ = wsr.detect_device("서버 로그 확인해줘")
        self.assertIsNone(dev)
        self.assertEqual(0, score)

    def test_tied_keywords_are_ambiguous_not_guessed(self):
        dev, _, scores = wsr.detect_device("mrbd와 g2 둘 다 재시작")
        self.assertIsNone(dev)
        self.assertEqual(scores["mrbd"], scores["g2"])


class SignalDetectTests(unittest.TestCase):
    """신호 텍스트 → 시그널(intent) 감지."""

    def test_restart_signal(self):
        self.assertEqual("restart-verify", wsr.detect_signal("g2 재시작"))

    def test_caption_signal(self):
        self.assertEqual("lens-caption", wsr.detect_signal("렌즈 캡션 문구"))

    def test_visual_signal(self):
        self.assertEqual("visual-gate", wsr.detect_signal("600x600 실화면 게이트"))

    def test_default_signal_is_docs_index(self):
        self.assertEqual("docs-index", wsr.detect_signal("아무 말"))


class RouteTests(unittest.TestCase):
    """route() 계약: 추천만 하고 실행 상태는 항상 NOT_RUN."""

    def test_g2_restart_route_fields(self):
        out = wsr.route(ROOT, "g2 재시작")
        self.assertEqual("g2", out["device"])
        self.assertEqual("restart-verify", out["signal"])
        self.assertEqual("576x288", out["deviceSpec"]["resolution"])
        self.assertEqual("Green Mono", out["deviceSpec"]["color"])
        self.assertIn("Start-G2-Display.bat", out["primary"])
        self.assertEqual("NOT_RUN", out["executionStatus"])
        self.assertTrue(out["verifiedExisting"], out.get("missingPaths"))

    def test_mrbd_visual_gate_route(self):
        out = wsr.route(ROOT, "mrbd 600x600 실화면")
        self.assertEqual("mrbd", out["device"])
        self.assertEqual("visual-gate", out["signal"])
        self.assertIn("mrbd_visual_gate.py", out["primary"])
        self.assertEqual("NOT_RUN", out["executionStatus"])
        self.assertTrue(out["verifiedExisting"], out.get("missingPaths"))

    def test_device_forced_by_flag(self):
        out = wsr.route(ROOT, "캡션", device="g2")
        self.assertEqual("g2", out["device"])
        self.assertEqual("lens-caption", out["signal"])

    def test_unknown_device_returns_both_lanes(self):
        out = wsr.route(ROOT, "디스플레이 도와줘")
        self.assertIsNone(out["device"])
        self.assertIn("mrbd", out["lanes"])
        self.assertIn("g2", out["lanes"])
        self.assertEqual("NOT_RUN", out["executionStatus"])

    def test_non_string_ask_does_not_crash(self):
        out = wsr.route(ROOT, None)
        self.assertEqual("NOT_RUN", out["executionStatus"])


class DocAndCliTests(unittest.TestCase):
    """인덱스 문서 존재 + CLI 엔트리 동작."""

    def test_index_doc_exists_and_separates_devices(self):
        self.assertTrue(INDEX_DOC.is_file(), "WEARABLE_DISPLAY_SIGNAL_INDEX.md missing")
        text = INDEX_DOC.read_text(encoding="utf-8")
        self.assertIn("600x600", text)
        self.assertIn("576x288", text)

    def test_cli_verify_exit_zero(self):
        proc = _run_cli("--verify")
        self.assertEqual(0, proc.returncode, proc.stdout[-2000:])

    def test_cli_list_exit_zero(self):
        proc = _run_cli("--list")
        self.assertEqual(0, proc.returncode, proc.stdout[-2000:])
        self.assertIn("restart-verify", proc.stdout)

    def test_cli_route_json_not_run(self):
        proc = _run_cli("g2 렌즈 캡션")
        self.assertEqual(0, proc.returncode, proc.stdout[-2000:])
        self.assertIn('"device": "g2"', proc.stdout)
        self.assertIn('"executionStatus": "NOT_RUN"', proc.stdout)


if __name__ == "__main__":
    unittest.main()
