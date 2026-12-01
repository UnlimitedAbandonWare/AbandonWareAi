#!/usr/bin/env python3
"""input_device_doc_watch 단위 테스트 — 네트워크는 전부 가짜 fetcher로 주입."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "input_device_doc_watch",
    Path(__file__).resolve().parent / "input_device_doc_watch.py")
w = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(w)

HUB_PAGE = ("<html>CLICK_EVENT = 0, SCROLL_TOP_EVENT = 1, SCROLL_BOTTOM_EVENT = 2,"
            " DOUBLE_CLICK_EVENT = 3, LONG_PRESS_EVENT = 9, LONG_PRESS_RELEASE_EVENT = 10</html>")
R1_KT = """// r1 controller
val x = 0x03; val y = 0x04; val z = 0x05; val t = 0x80
val svc = "bae80001-4f05-4503-8e65-3af1f7329d1f"; val init = 0xFC; val rd = 0x11
"""
META_PAGE = "<html><body>Ray-Ban Meta smart glasses help</body></html>"


def make_root(tmp):
    """최소 로컬 기준 파일 세트를 임시 루트에 만든다."""
    root = Path(tmp)
    disp = root / "main" / "resources" / "static" / "assets" / "display"
    disp.mkdir(parents=True)
    (disp / "display-input-arbiter.js").write_text(
        "var HUB_EVENT_ACTION = { 0: 'SELECT', 1: 'SCROLL_UP', 2: 'SCROLL_DOWN', "
        "3: 'BACK', 9: 'LONG_ACTION', 10: null };", encoding="utf-8")
    (disp / "display-remote-r1.js").write_text(
        "var SERVICE='bae80001-4f05-4503-8e65-3af1f7329d1f';", encoding="utf-8")
    doc = root / "docs" / "wiki"
    doc.mkdir(parents=True)
    (doc / "even-r1-input-protocol.md").write_text(
        "even_hub_sdk 0.0.15 README", encoding="utf-8")
    return root


def fetcher(pages):
    def f(url):
        for key, body in pages.items():
            if key in url:
                return body
        raise OSError("no fake for " + url)
    return f


GOOD_PAGES = {
    "hub.evenrealities.com": HUB_PAGE,
    "registry.npmjs.org": json.dumps({"dist-tags": {"latest": "0.0.15"}}),
    "raw.githubusercontent.com": R1_KT,
    "meta.com": META_PAGE,
}


class DocWatchTest(unittest.TestCase):
    def test_no_change_exit0_and_state_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            rc = w.run(fetcher=fetcher(GOOD_PAGES), root=root, quiet=True)
            self.assertEqual(rc, 0)
            self.assertTrue(w.state_file(root).exists())
            self.assertFalse(w.drift_file(root).exists())

    def test_sdk_version_change_exit3_and_drift_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            pages = dict(GOOD_PAGES)
            pages["registry.npmjs.org"] = json.dumps({"dist-tags": {"latest": "0.0.16"}})
            rc = w.run(fetcher=fetcher(pages), root=root, quiet=True)
            self.assertEqual(rc, 3)
            text = w.drift_file(root).read_text(encoding="utf-8")
            self.assertIn("npm-even-hub-sdk", text)
            self.assertIn("0.0.16", text)

    def test_missing_r1_tokens_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            pages = dict(GOOD_PAGES)
            pages["raw.githubusercontent.com"] = "// rewritten R1.kt, no gesture bytes"
            rc = w.run(fetcher=fetcher(pages), root=root, quiet=True)
            self.assertEqual(rc, 3)

    def test_network_failure_exit2(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            def bad(url):
                raise TimeoutError("offline")
            rc = w.run(fetcher=bad, root=root, quiet=True)
            self.assertEqual(rc, 2)
            self.assertFalse(w.drift_file(root).exists())

    def test_content_hash_change_second_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            rc = w.run(fetcher=fetcher(GOOD_PAGES), root=root, quiet=True)
            self.assertEqual(rc, 0)
            pages = dict(GOOD_PAGES)
            pages["meta.com"] = META_PAGE + "<!--changed-->"
            rc = w.run(fetcher=fetcher(pages), root=root, quiet=True)
            self.assertEqual(rc, 3)

    def test_hub_event_value_change_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            pages = dict(GOOD_PAGES)
            pages["hub.evenrealities.com"] = HUB_PAGE.replace(
                "LONG_PRESS_EVENT = 9", "LONG_PRESS_EVENT = 8")
            rc = w.run(fetcher=fetcher(pages), root=root, quiet=True)
            self.assertEqual(rc, 3)


if __name__ == "__main__":
    unittest.main()
