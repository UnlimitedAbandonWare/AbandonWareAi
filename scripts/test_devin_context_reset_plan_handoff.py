import pytest

import devin_context_reset_plan as plan


def test_fresh_spec_formats_each_handoff_block():
    digest = "a" * 64
    out = plan.decide({
        "reason": "wrong_assumption", "previousRunId": "run-old",
        "baseCommit": "b" * 40, "target": "scripts/fix.py",
        "cause": "Incorrect lease owner", "evidence": ["Receipt says owner-b"],
        "preservedPatches": [{"path": "patches/fix.patch", "sha256": digest}],
        "failedApproaches": ["Retry with the same owner"],
        "remaining": ["Confirm the lease owner"], "nextCheck": "Run focused pytest",
        "acceptance": [{"check": "Compile", "result": "PASS"}, "Tests pass"],
        "unrelated": "PRIVATE_UNRELATED",
    })
    context = out["compressedContext"]
    assert out["action"] == "FRESH_SPEC"
    assert out["replaces"] == "run-old"
    assert context.splitlines()[0] == "replaces=run-old"
    assert "BASE:\n- baseCommit=" + "b" * 40 + "\n- target=scripts/fix.py" in context
    assert "CAUSE:\n- Incorrect lease owner\n- Receipt says owner-b" in context
    assert f"ARTIFACTS:\n- patches/fix.patch sha256={digest}" in context
    assert "DO-NOT-REPEAT:\n- Retry with the same owner" in context
    remaining, acceptance = context.split("REMAINING:\n")[1].split("ACCEPTANCE:\n")
    assert "Confirm the lease owner" in remaining and "Run focused pytest" in remaining
    assert "Compile" not in remaining
    assert "Compile" in acceptance and "Tests pass" in acceptance
    assert "PRIVATE_UNRELATED" not in context


def test_overflow_reserves_every_block_and_keeps_hash_intact():
    digest = "e" * 64
    context = plan.build_compressed_context({
        "previousRunId": "run-overflow", "goal": "Goal " * 500,
        "baseCommit": "f" * 40, "target": "src/target.py",
        "cause": "cause " * 500, "evidence": ["evidence " * 500] * 12,
        "hashes": {"src/target.py": digest},
        "preservedPatches": {"target.patch": digest},
        "failedApproaches": ["retry " * 500] * 20,
        "remaining": ["remaining " * 500] * 20,
        "nextCheck": "Check receipt", "acceptance": ["test " * 500] * 20,
    })
    assert len(context) <= 1200
    assert all(f"\n{label}:\n- " in context for label in (
        "BASE", "CAUSE", "HASHES", "ARTIFACTS", "DO-NOT-REPEAT", "REMAINING", "ACCEPTANCE",
    ))
    assert f"src/target.py sha256={digest}" in context
    assert f"target.patch sha256={digest}" in context
    assert "target=src/target.py" in context
    assert "Check receipt" in context


@pytest.mark.parametrize(("failure", "access", "target", "reason"), [
    ({"httpStatus": 401}, "read-only", "ANTIGRAVITY_READONLY", "http_401"),
    ({"error": {"code": 403}}, "edit", "SOL62_FALLBACK", "http_403"),
    ({"code": 429}, "verify", "SOL62_FALLBACK", "http_429"),
    ({"stopReason": "usage_limit exceeded"}, None, "DEFER_COOLDOWN", "usage_limit"),
])
def test_stop_recommends_an_alternate_route_without_a_retry(failure, access, target, reason):
    out = plan.decide({**failure, "access": access, "reason": "context_pollution"})
    assert out["action"] == "STOP_NO_RETRY"
    assert out["reallocationRecommendation"] == {
        "target": target, "retryAllowed": False, "reason": reason,
    }
    assert "compressedContext" not in out
