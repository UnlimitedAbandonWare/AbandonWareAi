#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_chat_sse_plan_only -- chat_sse_single_send --plan-only 오프라인 경로만 검증.

소켓을 열면 실패한다(urlopen을 boom으로 교체). 전송 경로는 여기서 다루지 않는다.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chat_sse_single_send as tool

PHRASES = ("자세히 말해봐", "자세히 말해줘봐")
FIELDS = ("topicCarry", "priorEvidenceReused",
          "verificationStatus", "releaseStatus")


def _run_plan_only() -> tuple[int, dict]:
    def _boom(*_a, **_k):
        raise AssertionError("socket opened during --plan-only")

    orig = urllib.request.urlopen
    urllib.request.urlopen = _boom
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = tool.main(["--plan-only"])
    finally:
        urllib.request.urlopen = orig
    return rc, json.loads(buf.getvalue())


def main() -> int:
    rc, plan = _run_plan_only()
    assert rc == 0, f"rc={rc}"
    assert plan["requestCount"] == 0, plan["requestCount"]
    assert plan["socketOpened"] is False
    by_phrase = {p["phrase"]: p for p in plan["phrases"]}
    for phrase in PHRASES:
        assert phrase in by_phrase, phrase
        for field in FIELDS:
            assert field in by_phrase[phrase]["traceFields"], (phrase, field)
    print("PASS test_chat_sse_plan_only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
