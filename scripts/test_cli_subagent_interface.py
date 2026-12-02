"""Offline unit tests for scripts/cli_subagent_interface.py."""
from __future__ import annotations

from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_subagent_interface import (  # noqa: E402
    ErrorClass,
    GenericCliSubagentAdapter,
    NON_RETRYABLE_ERRORS,
    ProviderHealthSnapshot,
    ProviderRegistry,
    SubagentRunReceipt,
    SubagentTaskSpec,
    detect_groq_api_attempt,
)


def test_task_spec_normalizes_read_only_and_work_identity():
    spec = SubagentTaskSpec(
        goal="Inspect scripts/foo.py",
        access="read-only",
        allowed_paths=["scripts\\foo.py"],
        acceptance=["check"],
    )
    assert spec.allowed_paths == []
    id1 = spec.work_identity()
    spec2 = SubagentTaskSpec(goal="Inspect scripts/foo.py", access="read-only", acceptance=["check"])
    assert id1 == spec2.work_identity()


def test_error_class_and_groq_detection():
    assert ErrorClass.AUTH_ERROR in NON_RETRYABLE_ERRORS
    assert ErrorClass.RATE_LIMIT in NON_RETRYABLE_ERRORS
    assert ErrorClass.GROQ_API_FORBIDDEN in NON_RETRYABLE_ERRORS
    assert ErrorClass.LOCAL_WAIT_TIMEOUT not in NON_RETRYABLE_ERRORS
    assert ErrorClass.REMOTE_STATE_UNKNOWN not in NON_RETRYABLE_ERRORS

    assert detect_groq_api_attempt(model="groq/llama-3.3-70b") == "groq_api_forbidden_model"
    assert detect_groq_api_attempt(text="Call https://api.groq.com/openai/v1") == "groq_api_forbidden_reference"
    assert detect_groq_api_attempt(env={"GROQ_API_KEY": "gsk_123"}) == "groq_api_forbidden_env"
    assert detect_groq_api_attempt(model="grok-4.7", text="Inspect UAW.txt", env={}) is None


def test_provider_registry_supports_new_cli_agents_and_blocks_groq():
    reg = ProviderRegistry()
    future_cli = GenericCliSubagentAdapter(
        "custom-cli",
        supports_edit=True,
        health_fn=lambda root: ProviderHealthSnapshot(
            provider="custom-cli", available=True, healthy=True, supports_edit=True, limit=2
        ),
        run_fn=lambda spec, root: SubagentRunReceipt(
            ok=True, provider="custom-cli", run_id="c-1", state="DONE", exit_code=0, exit_confirmed=True
        ),
    )
    reg.register(future_cli)
    assert reg.list_providers() == ["custom-cli"]
    snaps = reg.probe_all(SCRIPTS_DIR.parent)
    assert snaps["custom-cli"].headroom == 2

    try:
        reg.register(GenericCliSubagentAdapter("groq-api", health_fn=lambda r: snaps["custom-cli"], run_fn=lambda s, r: None))  # type: ignore[arg-type]
        raise AssertionError("groq provider registration must fail")
    except ValueError:
        pass
