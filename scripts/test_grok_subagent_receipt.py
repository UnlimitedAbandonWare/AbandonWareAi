"""Offline unit tests for scripts/grok_subagent_receipt.py."""
from __future__ import annotations

import json
from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_subagent_interface import ErrorClass  # noqa: E402
import grok_subagent_receipt as gr  # noqa: E402


def test_parse_json_and_streaming_json():
    single = json.dumps({
        "type": "result",
        "text": "OK",
        "sessionId": "01a234bf-4adf-72a0-ae9b-c9679f5d215d",
        "requestId": "req-1",
        "stopReason": "end_turn",
        "num_turns": 1,
        "usage": {"total_tokens": 100},
        "modelUsage": {"grok-4.7-build": {"modelCalls": 1}},
        "total_cost_usd": 0.01,
    })
    parsed = gr.parse_grok_output(single)
    assert parsed["parsed"] is True
    assert parsed["text"] == "OK"
    assert parsed["sessionId"] == "01a234bf-4adf-72a0-ae9b-c9679f5d215d"
    assert parsed["models"] == ["grok-4.7-build"]

    stream = "\n".join([
        json.dumps({"type": "delta", "text": "par"}),
        json.dumps({"sessionId": "s-2", "requestId": "r-2", "stopReason": "end_turn", "text": "final", "modelUsage": {"grok-4.7": {}}}),
    ])
    parsed2 = gr.parse_grok_output(stream)
    assert parsed2["text"] == "final"
    assert parsed2["sessionId"] == "s-2"


def test_classify_failures_distinguishes_all_required_classes():
    c, code, retry, _ = gr.classify_grok_failure(exit_code=401, stderr="HTTP 401 Unauthorized")
    assert c == ErrorClass.AUTH_ERROR and code == 401 and retry is False

    c, code, retry, _ = gr.classify_grok_failure(exit_code=1, stderr="HTTP 429 rate limit exceeded")
    assert c == ErrorClass.RATE_LIMIT and code == 429 and retry is False

    c, _, retry, _ = gr.classify_grok_failure(exit_code=None, timed_out=True, exit_confirmed=True)
    assert c == ErrorClass.LOCAL_WAIT_TIMEOUT and retry is True

    c, _, retry, _ = gr.classify_grok_failure(exit_code=None, timed_out=False, exit_confirmed=False)
    assert c == ErrorClass.REMOTE_STATE_UNKNOWN and retry is False

    # Exit 0 non-error prose mentioning 429 must NOT trigger false-positive RATE_LIMIT
    c_ok, code_ok, _, reason_ok = gr.classify_grok_failure(
        exit_code=0,
        stdout=json.dumps({"text": "RATE_LIMIT handles HTTP 429 rate limits", "stopReason": "end_turn"}),
        stderr="",
        exit_confirmed=True,
        is_error=False,
    )
    assert c_ok == ErrorClass.NONE and code_ok is None and reason_ok == ""


def test_evidence_packet_under_2400_bytes_and_compaction_under_1200_chars():
    pkt = gr.build_sol_evidence_packet(
        run_id="r-1",
        commander="antigravity",
        provider="grok",
        status="DONE",
        summary="x" * 1500,
        changed_files=[{"path": f"scripts/f{i}.py", "sha256": "a" * 64} for i in range(6)],
        models=["grok-4.7"],
    )
    encoded = json.dumps(pkt, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(encoded) <= 2400

    ctx = gr.compress_handoff_context(
        old_run_id="devin-run-999",
        goal="Complete implementation",
        reason="rate_limit_cooldown",
        verified_facts=["f1=ok", "f2=ok"],
        remaining_acceptance=["pytest passes"],
        preimages={"scripts/a.py": "b" * 64},
    )
    assert len(ctx) <= 1200
    assert "replaces=devin-run-999" in ctx
