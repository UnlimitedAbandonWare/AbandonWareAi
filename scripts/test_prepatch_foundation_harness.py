from __future__ import annotations

from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import prepatch_foundation_harness as pfh


def test_weights_sum_to_100_and_clamp():
    assert sum(pfh.WEIGHTS.values()) == 100
    full = pfh.compute_100pt_score({k: 1.0 for k in pfh.WEIGHTS})
    assert full["total"] == 100.0
    zero = pfh.compute_100pt_score({})
    assert zero["total"] == 0.0
    clamped = pfh.compute_100pt_score({"stability": 2.5, "synergy": -1.0})
    assert clamped["breakdown"]["stability"] == 25.0
    assert clamped["breakdown"]["synergy"] == 0.0


def test_hard_gate_prevents_low_frequency_security_or_gem_from_legacy_drop():
    gem = {
        "metrics": {"stability": 0.90, "synergy": 0.90, "productivity": 0.80, "modularity": 0.85, "recovery": 0.80, "frequency": 0.20, "maintenance": 0.85},
        "flags": ["underutilized_gem", "hard_gate_preserve"],
    }
    tier, _ = pfh.classify_artifact(gem)
    assert tier == "HIGH_PERF_UNDERUTILIZED"

    security_low_freq = {
        "metrics": {"stability": 0.60, "synergy": 0.50, "productivity": 0.50, "modularity": 0.50, "recovery": 0.90, "frequency": 0.10, "maintenance": 0.50},
        "flags": ["hard_gate_preserve"],
    }
    tier_sec, _ = pfh.classify_artifact(security_low_freq)
    assert tier_sec == "CORE_TOOL"


def test_safe_walk_handles_missing_or_normal_tmp_dir(tmp_path: Path):
    sub = tmp_path / "nested"
    sub.mkdir()
    (sub / "ok.json").write_text("{}", encoding="utf-8")
    res_ok = pfh.safe_walk_summary(tmp_path)
    assert res_ok["files"] == 1
    assert res_ok["dirs"] == 1
    assert res_ok["quarantinedErrorCount"] == 0

    res_missing = pfh.safe_walk_summary(tmp_path / "does_not_exist_at_all")
    assert res_missing["quarantinedErrorCount"] == 1


def test_curated_catalog_reports_every_tier_key_and_eleven_axes():
    # Cycle-2: the earlier "every tier has >=1 member" assertion encoded a refuted premise
    # (no evidenced HIGH_PERF_UNDERUTILIZED member remains). Tier keys must still all be reported
    # and counts must reconcile with the catalog; no tier is filled without evidence.
    report = pfh.build_foundation_report(pfh.ROOT)
    assert len(report["elevenAxisSynergy"]) == 11
    assert set(report["tierCounts"]) == set(pfh.SEVEN_TIERS)
    assert sum(report["tierCounts"].values()) == len(pfh.curated_catalog())


def test_cycle2_and_cycle3_catalog_withdrawals_and_optin_wiring():
    rows = {r["id"]: r for r in pfh.curated_catalog()}
    assert "opt-in @Bean in AcmeWebSearchAdapterConfig" in rows["A04"]["name"]
    assert "withdrawn" in rows["A04"]["note"]
    assert "experimental_only" in rows["A04"]["flags"]
    assert "underutilized_gem" not in rows["A03"]["flags"]
    assert "exact" in rows["A03"]["name"]


def test_lint_flags_readonly_chains_and_wave1_starvation():
    starved = {"tasks": [
        {"worker": "a", "access": "read-only"},
        {"worker": "b", "access": "read-only", "after": ["a"]},
        {"worker": "c", "access": "read-only", "after": ["a"]},
        {"worker": "d", "access": "edit", "after": ["b"]},
        {"worker": "e", "access": "read-only", "after": ["zz"]},
    ]}
    res = pfh.lint_plan_dependencies(starved)
    rules = sorted({f["rule"] for f in res["findings"]})
    assert rules == ["R1", "R2", "R3"]
    assert res["ok"] is False
    flat = {"tasks": [{"worker": n, "access": "read-only"} for n in "abc"]
            + [{"worker": "d", "access": "edit", "after": ["a"]}]}
    ok = pfh.lint_plan_dependencies(flat)
    assert ok["ok"] is True and ok["initiallyAdmissible"] == 3
    declared = {"tasks": [{"worker": "a", "access": "read-only"},
                          {"worker": "b", "access": "read-only", "after": ["a"], "dependsOnOutput": True}]}
    assert not [f for f in pfh.lint_plan_dependencies(declared)["findings"] if f["rule"] == "R1"]


def test_lint_catches_dependency_cycle_even_when_initial_ratio_ok():
    # Exact SOL #5 counterexample: A <-> B cycle + independent C, D (initialIdleRatio = 0.5 <= 0.5)
    cyclic_plan = {"tasks": [
        {"worker": "a", "access": "edit", "after": ["b"]},
        {"worker": "b", "access": "edit", "after": ["a"]},
        {"worker": "c", "access": "read-only"},
        {"worker": "d", "access": "read-only"},
    ]}
    res = pfh.lint_plan_dependencies(cyclic_plan)
    assert res["ok"] is False
    assert any(f["rule"] == "R4" for f in res["findings"])
