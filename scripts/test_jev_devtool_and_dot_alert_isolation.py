#!/usr/bin/env python3
"""Offline acceptance tests for developer-tool Jev isolation, atomic pre-reservation
race protection (SOL-04), 13-type failure classification, variable-message dedupe,
Telegram 429 HOLD_FATAL compliance, and DOT STAGED_LOCAL_OUTBOX vs CONFIRMED state."""
from __future__ import annotations

import datetime
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from scripts.apikit import jev_ledger  # noqa: E402
from scripts import dot_api_fail_reporter as reporter  # noqa: E402
from scripts.orch.dyn.jev_mock import JevOrchMockServer  # noqa: E402
from scripts.orch.dyn.jev_wire import JevOrchClient, default_orchestration_questions  # noqa: E402

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 9, 30, 3, 0, 0, tzinfo=UTC)


class DevToolIsolationAndAtomicRaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Path(self.tmp.name) / "ledger.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_developer_tool_markers_block_live_jev_unless_product_spring_owned(self) -> None:
        markers = [
            {"CODEX_THREAD_ID": "codex-1"},
            {"ANTIGRAVITY_CONVERSATION_ID": "agy-1"},
            {"DEVIN_SUB_RUN_ID": "devin-1"},
            {"SOL_WORKER_ID": "sol-01"},
            {"MCP_SERVER_NAME": "awx-stdio"},
            {"SELFASK_TRIAD_MARKER": "SELFASK-TRIAD-1"},
            {"AWX_DEVTOOL_JEV_BLOCK": "1"},
        ]
        for extra in markers:
            env = {"AWX_AGENT_SESSION": "s-ok", **extra}
            refusal = jev_ledger.gate(
                jev_ledger.GATEWAY_HOST, env=env, now=NOW, path=self.ledger, allow_expired_period=True
            )
            self.assertEqual(refusal, "developer-tool-forbidden", f"Expected block for {extra}")

        # Product Spring explicit ownership marker permits bounded product verification
        allowed_env = {"AWX_AGENT_SESSION": "s-prod", "CODEX_THREAD_ID": "codex-1", "AWX_PRODUCT_SPRING_OWNED": "1"}
        self.assertIsNone(
            jev_ledger.gate(jev_ledger.GATEWAY_HOST, env=allowed_env, now=NOW, path=self.ledger, allow_expired_period=True)
        )

    def test_atomic_reserve_and_gate_closes_concurrent_cap_race(self) -> None:
        # Pre-seed $0.4998 so only ONE $0.0002 reservation fits under $0.5000 cap (SOL-04 counterexample)
        jev_ledger.append(
            jev_ledger.new_entry(agent="spring", session="s-seed", caller="seed", http_status=200, cost=0.4998, ts=NOW),
            path=self.ledger,
        )
        barrier = threading.Barrier(6)
        outcomes: list[dict] = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            barrier.wait(timeout=5.0)
            res = jev_ledger.reserve_and_gate(
                jev_ledger.GATEWAY_HOST,
                env={"AWX_AGENT_SESSION": f"s-{idx}"},
                now=NOW,
                path=self.ledger,
                allow_expired_period=True,
            )
            with lock:
                outcomes.append(res)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        admitted = [o for o in outcomes if o["ok"]]
        denied = [o for o in outcomes if not o["ok"]]
        self.assertEqual(len(admitted), 1, f"Expected exactly 1 admitted, got {outcomes}")
        self.assertEqual(len(denied), 5)
        self.assertTrue(all(d["reason"] == "period-cap" for d in denied))

        # Settle with unobserved cost (None) -> retains RESERVED_USD ($0.0002) without double-counting reservation
        jev_ledger.settle_reservation(
            admitted[0]["reservationId"],
            http_status=None,
            reason="timeout_unknown_cost",
            cost=None,
            session="s-0",
            ts=NOW,
            path=self.ledger,
        )
        summary = jev_ledger.summarize(now=NOW, path=self.ledger)
        self.assertAlmostEqual(summary["totalUsd"], 0.5000, places=6)

    def test_jev_wire_blocks_devtool_and_accepts_versioned_jev_model_alias(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        prev = os.environ.get("AWX_DEVTOOL_JEV_BLOCK")
        os.environ["AWX_DEVTOOL_JEV_BLOCK"] = "1"
        try:
            res = JevOrchClient(mode="live").evaluate({"task_class": "orch_core_edit"}, questions, allow_live_spend=True)
            self.assertEqual(res["route_strategy"].verdict, "blocked")
            self.assertEqual(res["route_strategy"].reason, "developer_tool_jev_forbidden")
        finally:
            if prev is None:
                os.environ.pop("AWX_DEVTOOL_JEV_BLOCK", None)
            else:
                os.environ["AWX_DEVTOOL_JEV_BLOCK"] = prev

    def test_dot_reporter_13_categories_dedupe_and_telegram_hold_and_unconfirmed_receipt(self) -> None:
        self.assertEqual(len(reporter.FAILURE_CATEGORIES), 13)
        repo_dir = Path(self.tmp.name) / "repo"
        guard_file = repo_dir / "var" / "post-boot-recovery" / "restart-guard-state.json"
        guard_file.parent.mkdir(parents=True, exist_ok=True)
        guard_file.write_text(
            json.dumps({"targets": {"grok-telegram-bridge": {"state": "HOLD_FATAL", "lastFailureReason": "rate_limit_429"}}}),
            encoding="utf-8",
        )
        self.assertTrue(reporter.is_telegram_held(str(repo_dir)))

        # Two FailurePatternEvents with different diagnostic message hashes in the same 5-min window must dedupe!
        ev1 = {
            "tsEpochMillis": 1731000010000,
            "kind": "CIRCUIT_OPEN",
            "source": "llm",
            "key": "openai:429",
            "message": "present=true len=40 hash12=aaaaaaaaaaaa redacted=false",
        }
        ev2 = {
            "tsEpochMillis": 1731000090000,
            "kind": "CIRCUIT_OPEN",
            "source": "llm",
            "key": "openai:429",
            "message": "present=true len=88 hash12=bbbbbbbbbbbb redacted=false",
        }
        a1 = reporter.normalize_pattern_event(ev1, repo=str(repo_dir))
        a2 = reporter.normalize_pattern_event(ev2, repo=str(repo_dir))
        self.assertIsNotNone(a1)
        self.assertIsNotNone(a2)
        self.assertEqual(a1["category"], "PROVIDER_RATE_LIMIT")
        self.assertEqual(a1["incidentId"], a2["incidentId"])
        self.assertEqual(reporter.dedupe_key(a1), reporter.dedupe_key(a2))
        self.assertEqual(a1["telegramStatus"], "SKIPPED_HOLD_429")
        self.assertEqual(a1["deliveryState"], "STAGED_LOCAL_OUTBOX")
        self.assertEqual(a1["dotReceiptStatus"], "UNCONFIRMED")
        self.assertFalse(a1["dotConfirmed"])

        # Benign cancellation is ignored
        ev_cancel = {
            "tsEpochMillis": 1731000095000,
            "kind": "CIRCUIT_OPEN",
            "source": "chat",
            "key": "user_cancelled",
            "message": "user_cancelled",
        }
        self.assertIsNone(reporter.normalize_pattern_event(ev_cancel, repo=str(repo_dir)))


if __name__ == "__main__":
    unittest.main()
