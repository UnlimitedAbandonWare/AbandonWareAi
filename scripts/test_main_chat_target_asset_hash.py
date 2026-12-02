"""Offline tests for main_chat_target_probe --asset-hash: sha256 identity of a
target's /js/chat.js as MATCH or PUBLIC_STALE. Synthetic fixtures and a mocked
urlopen only — no network, and no request may touch /api/chat or use POST."""
import hashlib
import io
import json
import sys
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main_chat_target_probe as mctp

CHAT_JS_BODY = b"/* ct03 candidate chat.js fixture */\nconsole.log('candidate');\n"
EXPECTED_SHA = hashlib.sha256(CHAT_JS_BODY).hexdigest()


class FakeResponse:
    def __init__(self, body, status=200, url="https://example.invalid/js/chat.js"):
        self._body = body
        self.status = status
        self._url = url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, _limit=-1):
        return self._body

    def geturl(self):
        return self._url


def patched_urlopen(calls, body=CHAT_JS_BODY, status=200):
    """Patch urlopen so every GET is captured and answered from a fixture."""
    def fake(request, timeout=None):
        calls.append(request)
        return FakeResponse(body, status=status, url=request.full_url)
    return mock.patch.object(mctp.urllib.request, "urlopen", fake)


def run_main(argv, calls, body=CHAT_JS_BODY):
    out = io.StringIO()
    with patched_urlopen(calls, body=body), redirect_stdout(out):
        code = mctp.main(argv)
    rows = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    return code, rows


class Sha256HexTest(unittest.TestCase):
    def test_hashes_str_and_bytes_identically(self):
        self.assertEqual(EXPECTED_SHA, mctp.sha256_hex(CHAT_JS_BODY))
        self.assertEqual(EXPECTED_SHA, mctp.sha256_hex(CHAT_JS_BODY.decode("utf-8")))


class ClassifyAssetHashTest(unittest.TestCase):
    def test_match(self):
        row = mctp.classify_asset_hash(CHAT_JS_BODY, EXPECTED_SHA)
        self.assertEqual("MATCH", row["verdict"])
        self.assertEqual(EXPECTED_SHA, row["assetSha256"])
        self.assertEqual(EXPECTED_SHA, row["expectedSha256"])

    def test_stale_on_different_body(self):
        other = b"// older public build\n"
        row = mctp.classify_asset_hash(other, EXPECTED_SHA)
        self.assertEqual("PUBLIC_STALE", row["verdict"])
        self.assertEqual(hashlib.sha256(other).hexdigest(), row["assetSha256"])

    def test_expected_sha_is_case_insensitive(self):
        self.assertEqual("MATCH", mctp.classify_asset_hash(
            CHAT_JS_BODY, EXPECTED_SHA.upper())["verdict"])

    def test_missing_expected_is_stale(self):
        self.assertEqual("PUBLIC_STALE", mctp.classify_asset_hash(
            CHAT_JS_BODY, "")["verdict"])
        self.assertEqual("PUBLIC_STALE", mctp.classify_asset_hash(
            CHAT_JS_BODY, None)["verdict"])

    def test_empty_body_matches_empty_sha(self):
        empty_sha = hashlib.sha256(b"").hexdigest()
        self.assertEqual("MATCH", mctp.classify_asset_hash("", empty_sha)["verdict"])


class ProbeAssetTest(unittest.TestCase):
    def test_fetches_chat_js_next_to_chat_url_via_get(self):
        calls = []
        with patched_urlopen(calls):
            row = mctp.probe_asset("public", mctp.PUBLIC_URL, EXPECTED_SHA)
        self.assertEqual(1, len(calls))
        self.assertEqual("GET", calls[0].get_method())
        self.assertEqual("https://abandonwareai.kro.kr/js/chat.js",
                         calls[0].full_url)
        self.assertEqual("MATCH", row["verdict"])
        self.assertEqual(200, row["httpStatus"])
        self.assertEqual(EXPECTED_SHA, row["assetSha256"])

    def test_stale_body(self):
        with patched_urlopen([], body=b"// stale"):
            row = mctp.probe_asset("local", mctp.LOCAL_URL, EXPECTED_SHA)
        self.assertEqual("PUBLIC_STALE", row["verdict"])

    def test_unreachable_is_not_match(self):
        with mock.patch.object(mctp.urllib.request, "urlopen",
                               side_effect=urllib.error.URLError("down")):
            row = mctp.probe_asset("local", mctp.LOCAL_URL, EXPECTED_SHA)
        self.assertEqual("UNREACHABLE", row["verdict"])
        self.assertIsNone(row["httpStatus"])


class AssetHashCliTest(unittest.TestCase):
    def test_match_exits_0_and_never_posts_or_calls_api(self):
        calls = []
        code, rows = run_main(["--asset-hash", EXPECTED_SHA], calls)
        self.assertEqual(0, code)
        self.assertEqual(["MATCH"], [r["verdict"] for r in rows])
        self.assertEqual("https://abandonwareai.kro.kr/js/chat.js", rows[0]["url"])
        for request in calls:
            self.assertEqual("GET", request.get_method())
            self.assertNotIn("/api/chat", request.full_url)

    def test_stale_exits_1(self):
        code, rows = run_main(["--asset-hash", EXPECTED_SHA], [], body=b"old")
        self.assertEqual(1, code)
        self.assertEqual("PUBLIC_STALE", rows[0]["verdict"])

    def test_both_targets_each_get_asset_row(self):
        code, rows = run_main(["--both", "--asset-hash", EXPECTED_SHA], [])
        self.assertEqual(0, code)
        self.assertEqual(["public", "local"], [r["target"] for r in rows])
        self.assertEqual(["MATCH", "MATCH"], [r["verdict"] for r in rows])
        self.assertTrue(rows[1]["url"].endswith("/js/chat.js"))

    def test_model_purpose_is_forced_no_send(self):
        seen = {}

        def fake_step(target, origin, purpose, **kwargs):
            seen["send"] = kwargs.get("send")
            return {"verdict": "RESOLVE_ONLY"}

        calls = []
        with mock.patch.object(mctp, "model_policy_step", fake_step):
            code, _ = run_main(
                ["--asset-hash", EXPECTED_SHA, "--model-purpose", "smoke"], calls)
        self.assertEqual(0, code)
        self.assertIs(False, seen["send"])
        for request in calls:
            self.assertNotIn("/api/chat", request.full_url)


class ExistingProbeBehaviorTest(unittest.TestCase):
    PAGE = ('<html><head><title>chat</title></head><body>'
            '<div id="chatWindow"></div><form id="chatForm"'
            ' data-testid="chat-composer"></form>'
            '<script src="/js/chat.js"></script></body></html>')

    def test_page_classify_unchanged(self):
        self.assertEqual("MAIN_OK", mctp.classify(200, self.PAGE)["verdict"])
        self.assertEqual("UNREACHABLE", mctp.classify(None, "")["verdict"])

    def test_default_mode_still_probes_chat_page(self):
        calls = []
        code, rows = run_main(["--local"], calls, body=self.PAGE.encode())
        self.assertEqual(0, code)
        self.assertEqual("MAIN_OK", rows[0]["verdict"])
        self.assertEqual("http://127.0.0.1:18180/chat", calls[0].full_url)


if __name__ == "__main__":
    unittest.main(verbosity=2)
