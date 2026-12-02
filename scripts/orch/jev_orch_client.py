#!/usr/bin/env python3
"""Fail-closed JEV orchestration client facade.

The canonical wire implementation lives in ``scripts.orch.dyn.jev_wire``.  This
module exposes the stable ``evaluate(questions, state, ...)`` call shape used by
orchestration callers and tightens loopback operation to plain HTTP on
``127.0.0.1`` only.  Live mode remains gated by the shared JEV ledger and
campaign budget oracle; this facade performs no retries and never adds ZDR
fields.
"""
from __future__ import annotations

import urllib.parse
from typing import Any, Iterable

from scripts.orch.contracts import JEV_MODES, JevDecisionResult, JevQuestionSpec
from scripts.orch.dyn.jev_wire import (
    JevOrchClient as _WireJevOrchClient,
    build_orch_jev_request,
    default_orchestration_questions,
)

__all__ = [
    "JevOrchClient",
    "build_orch_jev_request",
    "default_orchestration_questions",
    "evaluate",
    "is_loopback_endpoint",
]


def is_loopback_endpoint(endpoint: str | None) -> bool:
    """Return True only for an explicit ``http://127.0.0.1:<port>/...`` URL."""
    if not endpoint:
        return False
    try:
        parsed = urllib.parse.urlsplit(str(endpoint))
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "http"
        and (parsed.hostname or "") == "127.0.0.1"
        and port is not None
        and parsed.username is None
        and parsed.password is None
    )


def _question_list(questions: Iterable[JevQuestionSpec]) -> list[JevQuestionSpec]:
    return list(questions or [])


class JevOrchClient:
    """Mode-gated JEV client with ``evaluate(questions, state, ...)`` ordering.

    Modes:
    - ``off``: deterministic baseline, no network.
    - ``local_calibrated``: local calibrated heuristic, no network.
    - ``loopback``: one HTTP POST to a strict 127.0.0.1 endpoint, no retries.
    - ``live``: gated remote mode using AWX_JEV_ALLOW_LIVE=1, jev_ledger.gate,
      and jev_campaign_budget preflight/reserve/dispatch/settle handling.
    """

    def __init__(
        self,
        mode: str = "local_calibrated",
        endpoint: str | None = None,
        *,
        timeout_sec: float = 5.0,
        allow_loopback: bool = True,
    ) -> None:
        if mode not in JEV_MODES:
            raise ValueError(f"unsupported_jev_mode:{mode}")
        if mode == "loopback" and endpoint is not None and not is_loopback_endpoint(endpoint):
            raise ValueError("loopback_endpoint_must_be_http_127_0_0_1")
        self.mode = mode
        self.endpoint = endpoint
        self._wire = _WireJevOrchClient(
            mode=mode,
            endpoint=endpoint,
            allow_loopback=allow_loopback,
            timeout_sec=timeout_sec,
        )

    def evaluate(
        self,
        questions: Iterable[JevQuestionSpec],
        state: dict[str, Any],
        *,
        session_id: str | None = None,
        campaign_id: str | None = None,
        allow_live_spend: bool = False,
    ) -> dict[str, JevDecisionResult]:
        """Evaluate ``questions`` against ``state`` in this client's mode.

        The returned mapping is keyed by question id.  Blocked, error, and
        invalid-response outcomes are represented inside each JevDecisionResult;
        no exception is used for ordinary remote/API failure because callers
        must fail closed without retrying 401/403/429 responses.
        """
        qs = _question_list(questions)
        if not qs:
            return {}
        return self._wire.evaluate(
            state,
            qs,
            session_id=session_id,
            campaign_id=campaign_id,
            allow_live_spend=allow_live_spend,
        )


def evaluate(
    questions: Iterable[JevQuestionSpec],
    state: dict[str, Any],
    mode: str = "local_calibrated",
    endpoint: str | None = None,
    *,
    timeout_sec: float = 5.0,
    allow_loopback: bool = True,
    session_id: str | None = None,
    campaign_id: str | None = None,
    allow_live_spend: bool = False,
) -> dict[str, JevDecisionResult]:
    """One-shot convenience wrapper around :class:`JevOrchClient`."""
    client = JevOrchClient(
        mode=mode,
        endpoint=endpoint,
        timeout_sec=timeout_sec,
        allow_loopback=allow_loopback,
    )
    return client.evaluate(
        questions,
        state,
        session_id=session_id,
        campaign_id=campaign_id,
        allow_live_spend=allow_live_spend,
    )
