#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/test_stochastic_evolution_orchestrator.py — 단위 및 통합 테스트."""

import concurrent.futures
import datetime as dt
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from stochastic_evolution_orchestrator import (
    ARCH_BLOCKS,
    ARCH_BLOCKS_MAP,
    JevProbabilisticEvaluator,
    SwarmFleetAllocator,
)
import stochastic_evolution_orchestrator as evolution


class TestStochasticEvolutionOrchestrator(unittest.TestCase):
    def test_arch_blocks_integrity(self):
        """16종 아키텍처 블록의 필드 및 수치 범위 검증."""
        self.assertEqual(len(ARCH_BLOCKS), 16)
        for b in ARCH_BLOCKS:
            self.assertTrue(b.id.startswith("BLK-"))
            self.assertTrue(0.0 <= b.performance_gain <= 1.0)
            self.assertTrue(0.0 <= b.harmony_score <= 1.0)
            self.assertTrue(0.0 <= b.complexity_cost <= 1.0)
            self.assertIn(b.id, ARCH_BLOCKS_MAP)

    def test_jev_probabilistic_evaluator_candidates(self):
        """후보군 생성 및 확률 분포 합계 1.0 수렴 검증."""
        evaluator = JevProbabilisticEvaluator(temperature=1.0, seed=123)
        candidates = evaluator.generate_candidates("채팅창 에러 수정", count=6)
        self.assertEqual(len(candidates), 6)

        evaluated, elite = evaluator.evaluate_and_blend(candidates)
        self.assertEqual(len(evaluated), 6)
        self.assertTrue(elite.is_elite)

        prob_sum = sum(c.probability for c in evaluated)
        self.assertTrue(math.isclose(prob_sum, 1.0, abs_tol=0.01))

    def test_non_myopic_steering(self):
        """명령 매몰 방지: 목표 일치도가 낮아도 혁신도와 조화도 덕분에 엘리트로 선출 가능함 검증."""
        evaluator = JevProbabilisticEvaluator(
            temperature=0.8,
            novelty_weight=0.60,
            harmony_weight=0.30,
            goal_weight=0.10,
            seed=42,
        )
        candidates = evaluator.generate_candidates("단순 버튼 색상 변경", count=5)
        _, elite = evaluator.evaluate_and_blend(candidates)
        self.assertIsNotNone(elite)
        self.assertTrue(len(elite.blocks) >= 2)
        self.assertTrue(len(elite.rationale) > 10)

    def test_swarm_fleet_allocation_22_slots(self):
        """15 Devin + 7 Codex SOL 6.2 Ultra 정확한 22개 슬롯 배분 검증."""
        evaluator = JevProbabilisticEvaluator(seed=99)
        candidates = evaluator.generate_candidates("성능 최적화", count=3)
        _, elite = evaluator.evaluate_and_blend(candidates)

        allocator = SwarmFleetAllocator(elite, "성능 최적화")
        slots = allocator.build_slots()

        self.assertEqual(len(slots), 22)

        devin_slots = [s for s in slots if s.agent_type == "devin"]
        sol_slots = [s for s in slots if s.agent_type == "codex_sol_ultra"]

        self.assertEqual(len(devin_slots), 15)
        self.assertEqual(len(sol_slots), 7)

        # 슬롯 ID 체계 검증
        self.assertEqual(devin_slots[0].slot_id, "D01")
        self.assertEqual(devin_slots[-1].slot_id, "D15")
        self.assertEqual(sol_slots[0].slot_id, "S01")
        self.assertEqual(sol_slots[-1].slot_id, "S07")

        # 모든 SOL 슬롯의 기어가 ultra_sentinel인지 확인
        for s in sol_slots:
            self.assertEqual(s.exploration_gear, "ultra_sentinel")

    def test_cli_execution_smoke(self):
        """CLI evolve --json 호출 스모크 테스트."""
        with tempfile.TemporaryDirectory() as temp:
            scripts = Path(temp) / "scripts"
            scripts.mkdir()
            script = shutil.copyfile(evolution.__file__, scripts / Path(evolution.__file__).name)
            cmd = [sys.executable, "-B", str(script), "evolve", "스모크 테스트 명령", "--json", "--seed", "7"]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
            archived = json.loads((Path(temp) / "data/agent-handoff/stochastic-evolution/evolution_archive.jsonl")
                                  .read_text(encoding="utf-8"))
        self.assertEqual(res.returncode, 0, f"CLI 실패: {res.stderr}")
        self.assertIn("JSON OUTPUT", res.stdout)
        payload, _ = json.JSONDecoder().raw_decode(res.stdout.split("=== JSON OUTPUT ===", 1)[1].lstrip())
        for record in (archived, payload):
            self.assertEqual(record["evaluationEvidence"], {"kind": "heuristic-only", "observedGain": None})
        self.assertIn("실측 성능 미평가", res.stdout)
        self.assertNotIn("성능 도약", payload["elite"]["rationale"])


class TestG2Learning(unittest.TestCase):
    def profile(self, candidate, evidence, quality, **fields):
        return {
            "patternId": "grounded-answer",
            "candidateSha256": candidate * 64,
            "evidenceSha256": evidence * 64,
            "corpusSha256": "a" * 64,
            "evaluatorSha256": "b" * 64,
            "settingsSha256": "c" * 64,
            "model": "fixture/fixture-model",
            "dimension": "grounding",
            "evidenceKind": "isolated-harness",
            "cohort": "holdout",
            "cases": [{"caseId": f"case-{index}", "quality": score, "guardPass": True, "latencyMs": 100}
                      for index, score in enumerate(quality)],
            **fields,
        }

    def setUp(self):
        self.baseline = self.profile("1", "4", [0.7, 0.8, 0.9])
        self.challenger = self.profile("2", "5", [0.8, 0.9, 1.0])
        self.now = dt.datetime.fromisoformat("2026-11-14T15:00:00+09:00")

    def test_pattern_priority_does_not_depend_on_arrival_order(self):
        ids = ["bounded-latency", "owner-scope", "grounded-answer", "owner-scope"]
        expected = ["owner-scope", "grounded-answer", "bounded-latency"]
        self.assertEqual(evolution.rank_g2_patterns(ids), expected)
        self.assertEqual(evolution.rank_g2_patterns(reversed(ids)), expected)
        with self.assertRaisesRegex(ValueError, "unknown-pattern"):
            evolution.rank_g2_patterns(["unrecognized"])

    def test_matched_holdout_is_order_independent_and_redacted(self):
        first = evolution.compare_g2_holdout(self.baseline, self.challenger)
        self.challenger["cases"].reverse()
        second = evolution.compare_g2_holdout(self.baseline, self.challenger)
        self.assertEqual(first, second)
        self.assertEqual(first["verdict"], "win")
        self.assertEqual(first["caseCount"], 3)
        self.assertAlmostEqual(first["qualityDelta"], 0.1)
        self.assertNotIn("case-0", json.dumps(first))

    def test_comparison_holds_for_mixed_context_and_unmatched_cases(self):
        for field, value in {
            "model": "fixture/other-model", "dimension": "other", "corpusSha256": "d" * 64,
            "evaluatorSha256": "d" * 64, "settingsSha256": "d" * 64, "evidenceKind": "live-g2",
        }.items():
            with self.subTest(field=field):
                candidate = {**self.challenger, field: value}
                result = evolution.compare_g2_holdout(self.baseline, candidate)
                self.assertEqual((result["verdict"], result["reason"]), ("hold", "context-mismatch"))
        for case_id in ("other-case", "case-1"):
            with self.subTest(case_id=case_id):
                self.challenger["cases"][0]["caseId"] = case_id
                self.assertEqual(evolution.compare_g2_holdout(self.baseline, self.challenger)["verdict"], "hold")

    def test_improved_average_does_not_hide_regressions(self):
        for field, value, reason in (
            ("quality", 0.69, "quality-regression"),
            ("guardPass", False, "guard-failed"),
            ("latencyMs", 101, "latency-regression"),
        ):
            with self.subTest(field=field):
                candidate = self.profile("2", "5", [0.8, 0.9, 1.0])
                candidate["cases"][0][field] = value
                result = evolution.compare_g2_holdout(self.baseline, candidate)
                self.assertEqual((result["verdict"], result["reason"]), ("keep", reason))

    def test_only_latency_pattern_can_win_on_quality_tie(self):
        candidate = self.profile("2", "5", [0.7, 0.8, 0.9])
        for row in candidate["cases"]:
            row["latencyMs"] = 95
        self.assertEqual(evolution.compare_g2_holdout(self.baseline, candidate)["verdict"], "keep")
        self.baseline["patternId"] = candidate["patternId"] = "bounded-latency"
        self.assertEqual(evolution.compare_g2_holdout(self.baseline, candidate)["verdict"], "win")
        del candidate["cases"][0]["latencyMs"]
        self.assertEqual(evolution.compare_g2_holdout(self.baseline, candidate)["verdict"], "hold")

    def test_only_verified_improvements_are_admitted_once_per_context(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "promotions.json"
            synthetic = [dict(p, evidenceKind="synthetic") for p in (self.baseline, self.challenger)]
            result = evolution.record_g2_holdout(archive, *synthetic, now=self.now, verify_evidence=lambda _: True)
            self.assertEqual(result["reason"], "synthetic-evidence")
            result = evolution.record_g2_holdout(archive, self.baseline, self.challenger, now=self.now)
            self.assertEqual(result["reason"], "evidence-unverified")
            self.assertFalse(archive.exists())

            def record(baseline, challenger):
                return evolution.record_g2_holdout(archive, baseline, challenger, now=self.now,
                                                  verify_evidence=lambda _: True)

            self.assertEqual(record(self.baseline, self.challenger)["verdict"], "promoted")
            durable = archive.read_bytes()
            self.assertEqual(record(self.baseline, self.challenger)["verdict"], "duplicate")
            next_candidate = self.profile("3", "6", [1, 1, 1])
            self.assertEqual(record(self.baseline, next_candidate)["reason"], "stale-baseline")
            self.assertEqual(archive.read_bytes(), durable)
            drifted_baseline = self.profile("2", "7", [0.7, 0.8, 0.9])
            self.assertEqual(record(drifted_baseline, next_candidate)["reason"], "baseline-score-drift")
            self.assertEqual(archive.read_bytes(), durable)
            new_baseline = self.profile("2", "7", [0.8, 0.9, 1.0])
            self.assertEqual(record(new_baseline, next_candidate)["verdict"], "promoted")
            records = json.loads(archive.read_bytes())["promotions"]
            self.assertEqual([record["challengerSha256"] for record in records], ["2" * 64, "3" * 64])

    def test_verifier_errors_and_metric_mutations_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "promotions.json"

            def unavailable(_):
                raise OSError("private diagnostic excluded")

            def mutate(profile):
                profile["cases"][0]["quality"] += 0.01
                return True

            for verifier in (unavailable, mutate):
                result = evolution.record_g2_holdout(archive, self.baseline, self.challenger,
                                                      now=self.now, verify_evidence=verifier)
                self.assertEqual(result["reason"], "evidence-unverified")
                self.assertNotIn("private diagnostic excluded", json.dumps(result))
                self.assertFalse(archive.exists())

    def test_incumbent_latency_caps_a_slower_fresh_baseline(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "promotions.json"

            def record(baseline, challenger):
                return evolution.record_g2_holdout(archive, baseline, challenger, now=self.now,
                                                  verify_evidence=lambda _: True)

            self.assertEqual(record(self.baseline, self.challenger)["verdict"], "promoted")
            durable = archive.read_bytes()
            slow_baseline = self.profile("2", "7", [0.8, 0.9, 1.0])
            slow_candidate = self.profile("3", "6", [0.9, 1.0, 1.0])
            for row in slow_baseline["cases"]:
                row["latencyMs"] = 150
            for row in slow_candidate["cases"]:
                row["latencyMs"] = 120
            self.assertEqual(record(slow_baseline, slow_candidate)["reason"], "incumbent-latency-regression")
            self.assertEqual(archive.read_bytes(), durable)

    def test_latency_only_win_must_also_beat_previous_incumbent(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "promotions.json"

            def record(baseline, challenger):
                return evolution.record_g2_holdout(archive, baseline, challenger, now=self.now,
                                                  verify_evidence=lambda _: True)

            self.baseline["patternId"] = self.challenger["patternId"] = "bounded-latency"
            self.assertEqual(record(self.baseline, self.challenger)["verdict"], "promoted")
            durable = archive.read_bytes()
            slow_baseline = self.profile("2", "7", [0.8, 0.9, 1.0], patternId="bounded-latency")
            for row in slow_baseline["cases"]:
                row["latencyMs"] = 150
            equally_fast = self.profile("3", "6", [0.8, 0.9, 1.0], patternId="bounded-latency")
            self.assertEqual(record(slow_baseline, equally_fast)["reason"], "incumbent-latency-not-improved")
            self.assertEqual(archive.read_bytes(), durable)

    def test_archive_serializes_arms_and_preserves_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "promotions.json"
            candidate = self.profile("3", "6", [1, 1, 1])

            def record(challenger):
                return evolution.record_g2_holdout(archive, self.baseline, challenger, now=self.now,
                                                  verify_evidence=lambda _: True)

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(record, [candidate, self.challenger]))
            self.assertCountEqual([row["verdict"] for row in results], ["promoted", "hold"])
            self.assertEqual(len(json.loads(archive.read_bytes())["promotions"]), 1)
            archive.write_bytes(b"incomplete json {")
            self.assertEqual(record(candidate)["reason"], "archive-unavailable")
            self.assertEqual(archive.read_bytes(), b"incomplete json {")

    def test_g2_compare_cli_does_not_persist_or_echo_profile_payload(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            scripts = folder / "scripts"
            scripts.mkdir()
            script = shutil.copyfile(evolution.__file__, scripts / Path(evolution.__file__).name)
            baseline, challenger = folder / "baseline.json", folder / "challenger.json"
            self.challenger["privateFixture"] = "test-only-ignore-payload"
            baseline.write_text(json.dumps(self.baseline), encoding="utf-8")
            challenger.write_text(json.dumps(self.challenger), encoding="utf-8")
            cmd = [sys.executable, "-B", str(script), "g2-compare", "--baseline", str(baseline),
                   "--challenger", str(challenger)]
            response = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(response.returncode, 0)
            self.assertEqual(json.loads(response.stdout)["verdict"], "win")
            self.assertNotIn("test-only-ignore-payload", response.stdout)
            self.assertEqual(sorted(path.name for path in folder.iterdir()), ["baseline.json", "challenger.json", "scripts"])
            challenger.write_text('{"model":"a","model":"b"}', encoding="utf-8")
            response = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(response.returncode, 2)
            self.assertEqual(json.loads(response.stdout)["reason"], "input-unavailable")

    def test_deadline_admission_and_adaptive_schedule(self):
        cutoff = dt.datetime.fromisoformat("2026-11-30T23:59:59+09:00")
        expired = cutoff + dt.timedelta(seconds=1)
        self.assertEqual(evolution.G2_DEADLINE_KST, cutoff)
        self.assertLess(evolution.g2_next_delay(self.now, 120, progress=True), 120)
        self.assertGreater(evolution.g2_next_delay(self.now, 120, progress=False), 120)
        self.assertEqual(evolution.g2_next_delay(cutoff, 120, progress=True), 1)
        self.assertEqual(evolution.g2_next_delay(expired, 120, progress=True), 0)
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "promotions.json"
            result = evolution.record_g2_holdout(archive, self.baseline, self.challenger, now=expired)
            self.assertEqual(result["reason"], "deadline-reached")
            self.assertFalse(archive.exists())


if __name__ == "__main__":
    unittest.main()
