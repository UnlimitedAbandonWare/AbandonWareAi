#!/usr/bin/env python3
# scripts/test_grokbot_trace_thumb.py
"""grokbot_trace_thumb.py 유닛테스트 (stdlib unittest, 네트워크 0).

(a) Base32 긴 파일명 + \\?\ 경로 왕복 검증
(b) 화이트리스트 외 키 open() 미호출 하드 스킵
(c) 가짜 앱 캐시 썸네일·계정 마스킹·hasReplica 추출
(d) --no-app-cache 시 Tier 2 4대 흔적 폴백
(e) devin-pack 3-Pack 구조 + ≤20줄
(f) 비밀 토큰(sk-...) 자동 마스킹
"""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grokbot_trace_thumb as g  # noqa: E402

FAKE_ACCT = "user_01M2CQPAZAC8XGZAWHY3B77KNG"
FAKE_KEY_PREFIX = "sand.client.slice.account.grok%7C" + FAKE_ACCT + "."
RID = "11f6c177-e772-48ee-b9ba-aabbccddeeff"
DID = "45b6dba0-c853-409d-b1fe-d3aef491f987"


def blob_name(key: str) -> str:
    return base64.b32encode(key.encode()).decode().lower().rstrip("=") + ".blob"


def write_blob(dirpath: str, key: str, obj) -> str:
    path = os.path.join(dirpath, blob_name(key))
    with open(g.win_long(path), "wb") as f:
        f.write(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
    return path


class ThumbTests(unittest.TestCase):
    def test_a_base32_longpath_roundtrip(self):
        # Base32 왕복 + 실제 길이 키의 깊은 경로(전체 >260)에서만 \\?\ 로 열기
        key = FAKE_KEY_PREFIX + "transcript.replicas." + RID
        name = blob_name(key)
        self.assertEqual(g.decode_blob_key(name), key)
        self.assertIsNone(g.decode_blob_key("not-a-blob.txt"))
        self.assertIsNone(g.decode_blob_key("@@@.blob"))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            deep = os.path.join(td, "d" * 120, "e" * 120)
            os.makedirs(g.win_long(deep))
            path = os.path.join(deep, name)
            self.assertGreater(len(path), 260)
            write_blob(deep, key, {"schemaVersion": 1, "value": {
                "entries": [{"kind": "message", "role": "user",
                             "content": "깊은 경로 질문",
                             "timestampMs": 1791623881223, "seq": 1}]}})
            stats = g._stats_default()
            recs = g.scan_app_cache(deep, stats)
            self.assertEqual(len(recs), 1)
            self.assertEqual(recs[0]["kind"], "replica")
            self.assertIn("깊은 경로", recs[0]["thumb"])
            import shutil
            shutil.rmtree(g.win_long(td), ignore_errors=True)

    def test_b_non_allowlist_never_opened(self):
        with tempfile.TemporaryDirectory() as td:
            good = FAKE_KEY_PREFIX + "composer-drafts." + DID
            bad = "sand.client.slice.account.grok%7Cuser_zzzz.secret-store.tokens"
            good_p = write_blob(td, good, {"schemaVersion": 1, "value": {
                "draft": {"prompt": "메모"}}})
            bad_p = write_blob(td, bad, {"value": {"token": "x" * 900}})
            secret_p = os.path.join(td, "sand-secrets.json")
            with open(secret_p, "w", encoding="utf-8") as f:
                f.write("{}")
            opened = []
            real_open = open

            def spy(*a, **kw):
                opened.append(os.path.abspath(str(a[0])))
                return real_open(*a, **kw)

            stats = g._stats_default()
            with mock.patch("builtins.open", side_effect=spy):
                recs = g.scan_app_cache(td, stats)
            self.assertEqual(len(recs), 1)
            for p in (bad_p, secret_p):
                self.assertNotIn(os.path.abspath(p), opened)
            self.assertGreaterEqual(stats["skippedNonAllowlist"], 1)

    def test_c_roster_replica_masking(self):
        with tempfile.TemporaryDirectory() as td:
            write_blob(td, FAKE_KEY_PREFIX + "roster.last-roster", {
                "schemaVersion": 1, "value": {"rows": [
                    {"id": RID, "name": "테스트방", "updatedAt": 1791701461274,
                     "awaitingUserResponse": True,
                     "lastEntry": {"kind": "text",
                                   "text": "마지막 메시지 썸네일"}}]}})
            write_blob(td, FAKE_KEY_PREFIX + "transcript.replicas." + RID, {
                "schemaVersion": 1, "value": {"entries": [
                    {"kind": "message", "role": "user", "content": "질문",
                     "timestampMs": 1791623881223, "seq": 1}]}})
            stats = g._stats_default()
            recs = g.scan_app_cache(td, stats)
            roster = [r for r in recs if r["kind"] == "roster"]
            self.assertEqual(len(roster), 1)
            self.assertEqual(roster[0]["account"], "user_01M2***7KNG")
            self.assertTrue(roster[0]["extra"]["hasReplica"])
            self.assertTrue(roster[0]["extra"]["awaitingUserResponse"])
            line = g.fmt_line(roster[0])
            self.assertIn("user_01M2***7KNG", g.redact(line))
            self.assertNotIn(FAKE_ACCT, line)
            self.assertIn("마지막 메시지", line)

    def test_d_tier2_fallback_no_app_cache(self):
        with tempfile.TemporaryDirectory() as td:
            roots = {
                "app_cache": None,
                "briefs_jsonl": os.path.join(td, "briefs.jsonl"),
                "episodes_jsonl": os.path.join(td, "episodes.jsonl"),
                "memory_log": os.path.join(td, "MEMORY_LOG.md"),
                "cli_index": os.path.join(td, "sessions_index.json"),
                "workspace_dir": os.path.join(td, "ws"),
                "export_dir": os.path.join(td, "export-none"),
                "downloads": None,
                "grokbot_tools": None,
            }
            with open(roots["briefs_jsonl"], "w", encoding="utf-8") as f:
                f.write(json.dumps({"atKst": "2026-10-12T10:00:00+09:00",
                                    "agent": "DEVIN", "topic": "t1",
                                    "sha12": "aa11bb22cc33",
                                    "summaryKo": "요약"}) + "\n")
            with open(roots["episodes_jsonl"], "w", encoding="utf-8") as f:
                f.write(json.dumps({"date": "2026-10-12", "kst": "09:00",
                                    "file": "PASTE_X_t_20261012.txt",
                                    "sha12": "dd44ee55ff66",
                                    "summary": "에피소드"}) + "\n")
            with open(roots["cli_index"], "w", encoding="utf-8") as f:
                json.dump({"sessions": [
                    {"id": "s1", "title": "세션1",
                     "updated_at": "2026-10-12T10:00:00Z",
                     "first_prompt": "첫 질문"}]}, f)
            with open(roots["memory_log"], "w", encoding="utf-8") as f:
                f.write("# MEMORY_LOG\n")
            os.makedirs(os.path.join(roots["workspace_dir"], "box1"))
            stats = g._stats_default()
            recs = g.collect(roots, source="all", no_app_cache=True,
                             stats=stats)
            self.assertTrue(recs)
            self.assertTrue(all(r["source"] in g.SOURCES_T2 for r in recs))
            self.assertEqual({r["source"] for r in recs},
                             {"briefs", "episodes", "cli", "workspace"})

    def test_e_devin_pack_structure_and_cap(self):
        picked = [g.rec("cli", "cli-session", "s" + str(i),
                        f"세션{i}", "썸네일", when="2026-10-12 10:00",
                        when_sort=i, ref="ref")
                  for i in range(30)]
        pack = g.build_pack("devin", picked, 40, g._stats_default())
        non_empty = [l for l in pack.splitlines() if l.strip()]
        self.assertLessEqual(len(non_empty), 20)
        for header in ("## 결론", "## 근거", "## 실행 방향"):
            self.assertIn(header, pack)
        self.assertNotIn("sk-", pack)

    def test_f_secret_token_masked(self):
        r = g.rec("app", "draft", DID, "draft",
                  "call sk-abc1234567890defgh now", when="2026-10-12 10:00")
        line = g.redact(g.fmt_line(r))
        self.assertIn("***REDACTED***", line)
        self.assertNotIn("sk-abc1234567890defgh", line)

    def test_g_trace_fingerprint_dedup(self):
        # 경로·라인·16진 주소가 달라도 같은 에러면 동일 핑거프린트
        t1 = ('Traceback (most recent call last): File "C:\\app\\run.py", '
              'line 42, in <module> ValueError: bad id 0x1af3')
        t2 = ('Traceback (most recent call last): File "D:\\x\\run.py", '
              'line 99, in <module> ValueError: bad id 0x77cc')
        t3 = "TypeError: totally different failure"
        self.assertRegex(g.trace_fingerprint(t1), r"^[0-9a-f]{12}$")
        self.assertEqual(g.trace_fingerprint(t1), g.trace_fingerprint(t2))
        self.assertNotEqual(g.trace_fingerprint(t1), g.trace_fingerprint(t3))
        groups = g.compress_errors([t1, t2, t3, t2])
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["count"], 3)
        self.assertEqual(groups[0]["fingerprint"], g.trace_fingerprint(t1))

    def test_h_is_errorish_and_record_group(self):
        ok = g.rec("cli", "cli-session", "s1", "정상 세션", "썸네일")
        bad = g.rec("cli", "cli-session", "s2", "세션",
                    "Traceback: ValueError at foo.py line 9")
        self.assertFalse(g.is_errorish(ok))
        self.assertTrue(g.is_errorish(bad))
        groups = g.compress_errors(
            [bad, bad], key=lambda r: r["title"] + " | " + r["thumb"])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["count"], 2)


if __name__ == "__main__":
    unittest.main()
