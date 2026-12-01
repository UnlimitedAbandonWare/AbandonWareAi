#!/usr/bin/env python3
"""Offline unit tests for scripts.orch.devin_telemetry_extract."""
from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.devin_telemetry_extract import (  # noqa: E402
    classify_censor_kind,
    decay_weight,
    extract_devin_telemetry,
    half_life_weight,
    parse_timestamp_utc,
)


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def fake_secret(marker: str) -> str:
    return "sk-" + marker + "1234567890"


def write_atif(path: Path, prompt: int = 1000, completion: int = 200, cached: int = 800) -> None:
    write_json(path, {
        "schema_version": "atif-v1.7",
        "session_id": "offline-test",
        "agent": {"model_name": "SWE-2.1 Max", "version": "test"},
        "steps": [{
            "step_id": 1,
            "source": "agent",
            "timestamp": "2026-11-28T00:03:00Z",
            "metrics": {"prompt_tokens": prompt, "completion_tokens": completion, "cached_tokens": cached},
            "tool_calls": [{"function_name": "exec", "arguments": {"command": "echo " + fake_secret("SECRET_ABC")}}],
        }],
        "final_metrics": {
            "total_prompt_tokens": prompt,
            "total_completion_tokens": completion,
            "total_cached_tokens": cached,
        },
    })


def write_dispatch(run_dir: Path, sub_id: str = "", verdict: str = "DONE", status: str = "passed") -> None:
    brief = f"C:\\Users\\fake\\devin-sub\\runs\\{sub_id}\\PASTE_DEVIN.txt" if sub_id else ""
    write_json(run_dir / "meta.json", {
        "brief": brief,
        "model": "swe-2-1-max",
        "requestedModel": "swe-2-1-max",
        "startedAt": "2026-11-28T00:01:00.0000000+00:00",
        "admission": {"access": "write", "files": ["scripts/orch/devin_telemetry_extract.py"]},
    })
    write_json(run_dir / "runner-output" / "run.json", {
        "status": status,
        "startedAt": "2026-11-28T00:01:00.0000000+00:00",
        "endedAt": "2026-11-28T00:04:00.0000000+00:00",
        "elapsedMs": 180000,
        "exitCode": 0 if status == "passed" else 1,
    })
    write_json(run_dir / "admission.json", {
        "access": "write",
        "files": ["scripts/orch/devin_telemetry_extract.py"],
    })
    (run_dir / "verdict.txt").write_text(verdict + "\n", encoding="utf-8")
    write_atif(run_dir / "conversation.export")


class TimestampAndWeightTests(unittest.TestCase):
    def test_kst_iso_and_invalid_timestamp_parsing(self) -> None:
        dt_kst = parse_timestamp_utc("2026-11-28 09:13:47 KST")
        self.assertEqual(dt_kst, datetime(2026, 11, 28, 0, 13, 47, tzinfo=timezone.utc))
        dt_fraction = parse_timestamp_utc("2026-11-28T00:16:07.9083276+00:00")
        self.assertIsNotNone(dt_fraction)
        self.assertEqual((dt_fraction.hour, dt_fraction.minute, dt_fraction.second), (0, 16, 7))
        dt_z = parse_timestamp_utc("2026-11-28T00:02:23.129Z")
        self.assertIsNotNone(dt_z)
        self.assertEqual(dt_z.tzinfo, timezone.utc)
        self.assertIsNone(parse_timestamp_utc("not-a-timestamp"))

    def test_half_life_weighting(self) -> None:
        now = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
        old = now - timedelta(days=42)
        self.assertAlmostEqual(half_life_weight(old, now, half_life_days=14.0), 0.125)
        self.assertAlmostEqual(half_life_weight(now, now, half_life_days=14.0), 1.0)
        self.assertAlmostEqual(decay_weight(14.0 * 86400.0, 14.0), 0.5)
        self.assertEqual(decay_weight(-10.0, 14.0), 1.0)
        self.assertEqual(half_life_weight("bad", now), 0.0)
        self.assertEqual(half_life_weight(None, None, delta_sec=28.0 * 86400.0, half_life_days=14.0), 0.25)

    def test_explicit_censor_classification(self) -> None:
        cases = [
            (("NEEDS_CONFIRM", "rate_limit_no_replay", "RATE_LIMITED", "UNKNOWN", False), "rate_limit"),
            (("DELIVERY_UNKNOWN", "native_dedupe_unconfirmed", "", "", None), "dedupe_unknown"),
            (("NEEDS_CONFIRM", "", "PID_GONE_NO_VERDICT", "UNKNOWN", False), "dedupe_unknown"),
            (("DEFERRED_PRE_REBOOT", "", "", "", None), "preboot"),
            (("PENDING", "", "", "", None), "preboot"),
            (("DONE", "", "DONE", "PASS", True), "none"),
        ]
        for args, expected in cases:
            with self.subTest(expected=expected):
                censor, accepted, state = classify_censor_kind(*args)
                self.assertEqual(censor, expected)
                self.assertIsInstance(state, str)
                if expected != "none":
                    self.assertIsNone(accepted)
        censor, accepted, _ = classify_censor_kind("DONE", "", "DONE", "PASS", True)
        self.assertEqual((censor, accepted), ("none", True))
        censor, accepted, _ = classify_censor_kind("DONE", "", "DONE", "UNKNOWN", False)
        self.assertEqual((censor, accepted), ("none", None))
        censor, accepted, _ = classify_censor_kind("BLOCKED", "source_brief_changed", "", "", None)
        self.assertEqual((censor, accepted), ("infra_hold", None))


class ExtractorFixtureTests(unittest.TestCase):
    def build_fixture(self, root: Path) -> tuple[Path, Path, str]:
        sub_root = root / "devin-sub" / "runs"
        dd_root = root / "devin-dispatch" / "runs"
        sub_id = "20261128-090000-edit-py-111111"
        sub_dir = sub_root / sub_id
        write_json(sub_dir / "sub-run.json", {
            "id": sub_id,
            "title": "Secret prompt title " + fake_secret("FAKE"),
            "goal": "TOP SECRET USER PROMPT",
            "access": "edit",
            "allowedPaths": ["scripts/orch/devin_telemetry_extract.py"],
            "state": "DONE",
            "verdict": "DONE",
            "accepted": True,
            "acceptanceStatus": "PASS",
            "requestedModel": "swe-2-1-max",
            "activeModel": "swe-2-1-max",
            "loadoutId": fake_secret("LeakInLoadout"),
            "createdAt": "2026-11-28 09:00:00 KST",
            "startedAt": "2026-11-28 09:01:00 KST",
            "endedAt": "2026-11-28 09:04:00 KST",
            "runDir": str(root / "missing_moved_run_dir"),
        })
        write_dispatch(dd_root / "dd-run-111111", sub_id=sub_id)
        return sub_root, dd_root, sub_id

    def test_join_extracts_atif_without_prompt_or_secret_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sub_root, dd_root, _ = self.build_fixture(Path(td))
            observations = extract_devin_telemetry(sub_root, dd_root, limit=10, include_orphan_dispatch=False)
            self.assertEqual(len(observations), 1)
            obs = observations[0]
            self.assertEqual(obs.source_kind, "devin_sub")
            self.assertEqual((obs.agent_id, obs.model), ("devin:swe-2-1-max", "swe-2-1-max"))
            self.assertEqual((obs.censor_kind, obs.accepted, obs.verifier_passed), ("none", True, True))
            self.assertEqual((obs.exec_sec, obs.queue_wait_sec), (180.0, 60.0))
            self.assertEqual((obs.steps, obs.total_tokens), (1, 1200))
            self.assertAlmostEqual(obs.cache_hit_pct or 0.0, 44.4, delta=0.05)
            self.assertEqual(obs.task_class, "python_script_edit")
            self.assertEqual(obs.n_allowed_paths, 1)
            serialized = json.dumps([row.to_dict() for row in observations], ensure_ascii=False)
            for leak in (fake_secret("FAKE"), fake_secret("SECRET_ABC"), "TOP SECRET USER PROMPT", fake_secret("LeakInLoadout")):
                self.assertNotIn(leak, serialized)
            self.assertIn("[REDACTED]", serialized)

    def test_censor_kinds_missing_dirs_orphans_and_bound(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sub_root, dd_root, _ = self.build_fixture(root)
            fixture_rows = [
                ("run-rl", "NEEDS_CONFIRM", "rate_limit_no_replay", "RATE_LIMITED", False, "rate_limit"),
                ("run-dedupe", "DELIVERY_UNKNOWN", "native_dedupe_unconfirmed", "", None, "dedupe_unknown"),
                ("run-preboot", "PENDING", "", "", None, "preboot"),
                ("run-hold", "STOPPED", "user_hold_polyai_credits", "", None, "infra_hold"),
            ]
            for slug, state, reason, verdict, accepted, _kind in fixture_rows:
                write_json(sub_root / slug / "sub-run.json", {
                    "id": slug,
                    "state": state,
                    "reason": reason,
                    "verdict": verdict,
                    "accepted": accepted,
                    "access": "read-only",
                    "requestedModel": "swe-2-1-max",
                    "createdAt": "2026-11-28 09:05:00 KST",
                })
            orphan = dd_root / "dd-orphan"
            write_dispatch(orphan, sub_id="", verdict="DONE", status="passed")
            observations = extract_devin_telemetry(sub_root, dd_root, limit=20)
            self.assertEqual(len(observations), 6)
            self.assertEqual(
                {row.censor_kind for row in observations if row.source_kind == "devin_sub"},
                {"none", "rate_limit", "dedupe_unknown", "preboot", "infra_hold"},
            )
            orphans = [row for row in observations if row.source_kind == "devin_dispatch"]
            self.assertEqual(len(orphans), 1)
            self.assertEqual((orphans[0].censor_kind, orphans[0].accepted, orphans[0].exec_sec), ("none", True, 180.0))
            self.assertEqual(len(extract_devin_telemetry(sub_root, dd_root, limit=2)), 2)
            self.assertEqual(extract_devin_telemetry(root / "missing-sub", root / "missing-dd"), [])
            no_orphans = extract_devin_telemetry(sub_root, dd_root, limit=20, include_orphan_dispatch=False)
            self.assertNotIn("devin_dispatch", {row.source_kind for row in no_orphans})

    def test_malformed_sub_run_is_skipped_and_missing_run_dir_is_safe(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sub_root = root / "sub"
            dd_root = root / "dd"
            bad = sub_root / "bad-json"
            bad.mkdir(parents=True)
            (bad / "sub-run.json").write_text("{not-json", encoding="utf-8")
            write_json(sub_root / "safe" / "sub-run.json", {
                "id": "safe",
                "state": "PENDING",
                "access": "read-only",
                "requestedModel": "swe-2-1-max",
                "createdAt": "2026-11-28 09:05:00 KST",
                "runDir": str(root / "does-not-exist"),
            })
            observations = extract_devin_telemetry(sub_root, dd_root, include_orphan_dispatch=False)
            self.assertEqual(len(observations), 1)
            self.assertEqual((observations[0].censor_kind, observations[0].steps), ("preboot", None))


class SourceConstraintTests(unittest.TestCase):
    def test_module_line_and_function_bounds(self) -> None:
        module_path = ROOT / "scripts" / "orch" / "devin_telemetry_extract.py"
        source = module_path.read_text(encoding="utf-8")
        self.assertLessEqual(len(source.splitlines()), 400)
        tree = ast.parse(source)
        too_long = {
            node.name: node.end_lineno - node.lineno + 1
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.end_lineno - node.lineno + 1 > 55
        }
        self.assertEqual(too_long, {})


if __name__ == "__main__":
    unittest.main()
