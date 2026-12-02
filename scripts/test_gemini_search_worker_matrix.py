#!/usr/bin/env python3
"""test_gemini_search_worker_matrix.py — gemini_search_worker 실패 유형 mock 매트릭스.

대상: scripts/gemini_search_worker.py (uaw-07, 2026-11-12)
네트워크 0: _http_json + urllib.request.urlopen 을 monkeypatch 한다.
repo 쓰기 0: spend_log 를 no-op 처리하고 state_dir 는 임시 디렉터리만 쓴다.

실행: python -B -m unittest scripts.test_gemini_search_worker_matrix -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scripts.gemini_search_worker as w  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FAKE_KEY = "AIza" + "x" * 32  # 실제 키 아님 — scrub 테스트용 더미

GROUNDED_PAYLOAD = {
    "candidates": [{
        "content": {"parts": [{"text": "공식 문서 기준 답변."}]},
        "finishReason": "STOP",
        "groundingMetadata": {
            "webSearchQueries": ["official docs"],
            "groundingChunks": [
                {"web": {"uri": "https://example.dev/docs", "title": "Official"}},
                {"web": {"uri": "https://example.io/spec", "title": "Spec"}},
            ],
        },
    }],
    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 20,
                      "totalTokenCount": 30},
    "responseId": "rid-1",
}


def _args(**kw):
    base = dict(model="gemini-2.5-flash", allow_preview=False, timeout=5,
                domains="", dry_run=False, brief_id="", brief_cap=10,
                max_chars=3000, text="질문", depth="L1", card_file=None)
    base.update(kw)
    return SimpleNamespace(**base)


class MatrixBase(unittest.TestCase):
    """모든 테스트에 네트워크·지출 장부 차단을 깐다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name) / "state"
        self.root = Path(self._tmp.name) / "root"
        self.addCleanup(self._tmp.cleanup)
        # D1: 어떤 경로로든 진짜 소켓이 열리면 즉시 실패시킨다.
        urlopen_p = mock.patch.object(
            urllib.request, "urlopen",
            side_effect=AssertionError("network forbidden in tests"))
        urlopen_p.start()
        self.addCleanup(urlopen_p.stop)
        spend_p = mock.patch.object(w, "spend_log", lambda *a, **k: None)
        spend_p.start()
        self.addCleanup(spend_p.stop)
        synth_p = mock.patch.object(w, "_load_probe_synthesize",
                                    lambda: None)
        synth_p.start()
        self.addCleanup(synth_p.stop)
        self.http_p = mock.patch.object(w, "_http_json")
        self.http = self.http_p.start()
        self.addCleanup(self.http_p.stop)

    def run_search(self, **kw):
        return w.run_search(_args(**kw), FAKE_KEY, self.state_dir, self.root)


class TestFailureMatrix(MatrixBase):
    def test_01_key_missing_via_main(self):
        env = {"GEMINI_API_KEY": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            import io
            buf = io.StringIO()
            old = sys.stdout
            sys.stdout = buf
            try:
                code = w.main(["search", "hello"])
            finally:
                sys.stdout = old
        card = json.loads(buf.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(card["verdict"], "KEY_MISSING")
        self.http.assert_not_called()

    def test_02_model_unresolved(self):
        with mock.patch.object(w, "list_models",
                               return_value=(None, "models-list-http-500")), \
             mock.patch.object(w, "_product_ssot_model", return_value=None):
            card, code = self.run_search(model="")
        self.assertEqual(code, 2)
        self.assertEqual(card["verdict"], "MODEL_UNRESOLVED")

    def test_03_preview_model_blocked(self):
        card, code = self.run_search(model="gemini-2.5-flash-preview-05-20")
        self.assertEqual(code, 2)
        self.assertEqual(card["verdict"], "MODEL_PREVIEW_BLOCKED")
        self.http.assert_not_called()

    def test_04_rate_limited_no_retry(self):
        self.http.return_value = (429, {"error": {"message": "quota"}})
        card, code = self.run_search()
        self.assertEqual(code, 0)
        self.assertEqual(card["verdict"], "RATE_LIMITED")
        self.assertEqual(card["callsUsed"], 1)
        self.assertEqual(self.http.call_count, 1)  # A2: 재시도 0회

    def test_05_auth_401_no_retry(self):
        self.http.return_value = (401, {"error": {"message": "bad key"}})
        card, _ = self.run_search()
        self.assertEqual(card["verdict"], "AUTH_FAIL")
        self.assertEqual(card["callsUsed"], 1)
        self.assertEqual(self.http.call_count, 1)

    def test_06_auth_403_no_retry(self):
        self.http.return_value = (403, {"error": {"message": "forbidden"}})
        card, _ = self.run_search()
        self.assertEqual(card["verdict"], "AUTH_FAIL")
        self.assertEqual(card["callsUsed"], 1)
        self.assertEqual(self.http.call_count, 1)

    def test_07_5xx_retried_once(self):
        self.http.side_effect = [(503, {"error": {"message": "busy"}}),
                                 (502, {"error": {"message": "bad gw"}})]
        card, _ = self.run_search()
        self.assertEqual(card["verdict"], "HTTP_ERROR")
        self.assertEqual(card["callsUsed"], 2)  # 5xx = 최대 1회 재시도
        self.assertEqual(self.http.call_count, 2)

    def test_08_5xx_then_200(self):
        self.http.side_effect = [(500, {}), (200, dict(GROUNDED_PAYLOAD))]
        card, _ = self.run_search()
        self.assertEqual(card["verdict"], "GROUNDED_OK")
        self.assertEqual(card["callsUsed"], 2)

    def test_09_network_error_retried_once(self):
        self.http.side_effect = urllib.error.URLError("boom")
        card, _ = self.run_search()
        self.assertEqual(card["verdict"], "NET_FAIL")
        self.assertEqual(card["callsUsed"], 2)
        self.assertEqual(self.http.call_count, 2)

    def test_10_empty_response(self):
        self.http.return_value = (200, {"candidates": []})
        card, _ = self.run_search()
        self.assertEqual(card["verdict"], "EMPTY_RESPONSE")

    def test_11_no_grounding(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "근거 없는 답"}]},
            "finishReason": "STOP"}]}
        self.http.return_value = (200, payload)
        card, _ = self.run_search()
        self.assertEqual(card["verdict"], "NO_GROUNDING")

    def test_12_blocked_safety(self):
        self.http.return_value = (200, {
            "promptFeedback": {"blockReason": "SAFETY"}})
        card, _ = self.run_search()
        self.assertEqual(card["verdict"], "BLOCKED_SAFETY")

    def test_13_grounded_ok_cached_second_call(self):
        self.http.return_value = (200, dict(GROUNDED_PAYLOAD))
        card1, _ = self.run_search()
        self.assertEqual(card1["verdict"], "GROUNDED_OK")
        self.assertFalse(card1["cacheHit"])
        self.assertEqual(len(card1["sources"]), 2)
        # 두 번째 호출은 24h 성공 캐시에서 온다 — HTTP 0회 추가.
        self.http.reset_mock()
        card2, _ = self.run_search()
        self.assertTrue(card2["cacheHit"])
        self.assertEqual(card2["callsUsed"], 0)
        self.http.assert_not_called()

    def test_14_search_cache_ttl_expired(self):
        ckey = w._cache_key("질문", [], "L1", "gemini-2.5-flash")
        stale = {"savedEpoch": w.utc_now().timestamp() - w.CACHE_TTL_S - 60,
                 "card": {"verdict": "GROUNDED_OK"}}
        cdir = self.state_dir / "cache"
        cdir.mkdir(parents=True)
        (cdir / f"{ckey}.json").write_text(
            json.dumps(stale), encoding="utf-8")
        self.assertIsNone(w.cache_read(self.state_dir, ckey))

    def test_15_models_cache_ttl(self):
        models = [{"name": "models/gemini-2.5-flash",
                   "supportedGenerationMethods": ["generateContent"]}]
        cdir = self.state_dir / "cache"
        cdir.mkdir(parents=True)
        (cdir / "models-list.json").write_text(json.dumps(
            {"fetchedEpoch": w.utc_now().timestamp(), "models": models}),
            encoding="utf-8")
        got, src = w.list_models(FAKE_KEY, self.state_dir, 5)
        self.assertEqual(src, "models-list-cache")
        self.assertEqual(got, models)
        self.http.assert_not_called()  # 1시간 TTL 내면 목록 호출 없음

    def test_16_models_cache_expired_refetches(self):
        cdir = self.state_dir / "cache"
        cdir.mkdir(parents=True)
        (cdir / "models-list.json").write_text(json.dumps(
            {"fetchedEpoch": w.utc_now().timestamp()
             - w.MODELS_CACHE_TTL_S - 60, "models": []}), encoding="utf-8")
        self.http.return_value = (200, {"models": [
            {"name": "models/gemini-2.5-flash",
             "supportedGenerationMethods": ["generateContent"]}]})
        got, src = w.list_models(FAKE_KEY, self.state_dir, 5)
        self.assertEqual(src, "models-list")
        self.assertEqual(len(got), 1)
        self.assertEqual(self.http.call_count, 1)

    def test_17_pick_stable_flash_skips_preview(self):
        models = [
            {"name": "models/gemini-2.5-flash",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-9.9-flash-preview",
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-9.9-pro",
             "supportedGenerationMethods": ["generateContent"]},
        ]
        self.assertEqual(w.pick_stable_flash(models), "gemini-2.5-flash")
        self.assertEqual(w.pick_stable_flash(models, allow_preview=True),
                         "gemini-9.9-flash-preview")

    def test_18_brief_cap_exceeded(self):
        usage = self.state_dir / "usage-209901.jsonl"
        self.state_dir.mkdir(parents=True)
        usage.write_text(
            json.dumps({"briefId": "b1"}) + "\n", encoding="utf-8")
        card, code = self.run_search(brief_id="b1", brief_cap=1)
        self.assertEqual(code, 2)
        self.assertEqual(card["verdict"], "BRIEF_CAP_EXCEEDED")
        self.http.assert_not_called()

    def test_19_dry_run_no_http(self):
        card, code = self.run_search(dry_run=True)
        self.assertEqual(code, 0)
        self.assertEqual(card["verdict"], "DRY_RUN")
        self.http.assert_not_called()

    def test_20_scrub_removes_key_shape(self):
        out = w.scrub(f"err {FAKE_KEY} api_key={FAKE_KEY}")
        self.assertNotIn(FAKE_KEY, out)
        self.assertIn("<SECRET>", out)


if __name__ == "__main__":
    unittest.main()
