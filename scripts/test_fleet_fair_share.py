"""agy5 B1: cross-fleet max-min fair share of the shared Devin pool (offline, no live calls)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devin_fleet_supervisor_helper as sup  # noqa: E402


def _jobs(inflight: int, ready: int, done: int = 0, sol: int = 0) -> dict:
    jobs = {}
    for i in range(inflight):
        jobs[f"a{i}"] = {"stage": "ACTIVE"}
    for i in range(ready):
        jobs[f"r{i}"] = {"stage": "READY"}
    for i in range(done):
        jobs[f"d{i}"] = {"stage": "PASS"}
    for i in range(sol):
        jobs[f"s{i}"] = {"stage": "ACTIVE", "executor": "sol62_fallback"}
    return jobs


HOST_OK = {"cpuPercent": 30.0, "freeRamGB": 20.0, "diskBusyPercent": 5.0}
CAP16 = {"effectiveModelCap": 16, "reason": "canonical_ramp", "globalScope": True}


class AllocationTests(unittest.TestCase):
    """Expected values taken from SOL-05 / SOL-02 pre-mortem acceptance tables."""

    def alloc(self, cap, inflight, demand):
        ids = [f"f{i}" for i in range(len(demand))]
        r = sup.fair_share_allocation(cap, dict(zip(ids, inflight)), dict(zip(ids, demand)))
        return [r[i] for i in ids]

    def test_five_saturated_groups(self):
        self.assertEqual(self.alloc(16, [0] * 5, [20] * 5), [4, 3, 3, 3, 3])

    def test_four_and_three_groups(self):
        self.assertEqual(self.alloc(16, [0] * 4, [20] * 4), [4, 4, 4, 4])
        self.assertEqual(sorted(self.alloc(16, [0] * 3, [20] * 3)), [5, 5, 6])

    def test_small_demand_releases_capacity(self):
        self.assertEqual(self.alloc(16, [0] * 5, [20, 2, 0, 0, 0]), [14, 2, 0, 0, 0])
        self.assertEqual(self.alloc(16, [0] * 3, [20, 1, 1]), [14, 1, 1])

    def test_no_double_subtraction_of_own_inflight(self):
        # self 5 running, peer 10 running, cap 16 -> one free seat goes to the lower group (self)
        self.assertEqual(self.alloc(16, [5, 10], [20, 20]), [6, 10])
        self.assertEqual(self.alloc(16, [4, 11], [20, 20]), [5, 11])

    def test_no_preemption_of_over_share_group(self):
        self.assertEqual(self.alloc(16, [6, 0, 0], [20, 20, 20]), [6, 5, 5])
        self.assertEqual(self.alloc(16, [17, 1], [19, 11]), [17, 1])  # over-registered: no revocation

    def test_capacity_below_group_count_and_zero(self):
        self.assertEqual(sum(self.alloc(2, [0, 0, 0], [5, 5, 5])), 2)
        self.assertEqual(self.alloc(0, [0], [5]), [0])

    def test_view_order_independent(self):
        a = sup.fair_share_allocation(16, {"b": 0, "a": 0, "c": 0}, {"b": 20, "a": 20, "c": 20})
        b = sup.fair_share_allocation(16, {"c": 0, "a": 0, "b": 0}, {"c": 20, "a": 20, "b": 20})
        self.assertEqual(a, b)


class FairShareTests(unittest.TestCase):
    """Global invariant: sum of ceilings across viewers <= pool + FAIR_SHARE_PREFETCH (one buffered seat)."""

    P = sup.FAIR_SHARE_PREFETCH

    def test_single_fleet_keeps_previous_headroom(self):
        fs = sup.fleet_fair_share("x/me.fleet-progress.json", _jobs(0, 20), 16, slots=20, peers={})
        self.assertEqual(fs["ceiling"], 16 + self.P)
        b = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 20, fair_share_ceiling=fs["ceiling"])
        self.assertEqual(b["effectiveSlots"], 16)  # provider headroom still bounds a lone fleet
        self.assertFalse(b["fairShareLimited"])

    def test_five_sessions_converge_to_capacity(self):
        peers_all = {f"p{i}": {"inflight": 0, "ready": 20, "demand": 20} for i in range(5)}
        total = 0
        for me in peers_all:
            others = {k: v for k, v in peers_all.items() if k != me}
            fs = sup.fleet_fair_share(f"{me}.fleet-progress.json", _jobs(0, 20), 16, slots=20, peers=others,
                                      rotation_epoch=3)
            total += fs["ceiling"]
        self.assertEqual(total, 16 + self.P)  # old behaviour: 5 x 16 = 80 submitted into one queue

    def test_idle_capacity_is_borrowable(self):
        peers = {"p1": {"inflight": 2, "ready": 0, "demand": 2}}
        fs = sup.fleet_fair_share("x/me.fleet-progress.json", _jobs(0, 20), 16, slots=20, peers=peers)
        self.assertEqual(fs["ceiling"], 14 + self.P)

    def test_borrower_does_not_refill_and_newcomer_gets_freed_seats(self):
        peers = {"p1": {"inflight": 14, "ready": 6, "demand": 20}}
        fs = sup.fleet_fair_share("x/me.fleet-progress.json", _jobs(0, 20), 16, slots=20, peers=peers)
        self.assertEqual(fs["ceiling"], 2 + self.P)
        b = sup.fleet_fair_share("p1.fleet-progress.json", _jobs(13, 7), 16, slots=20,
                                 peers={"me": {"inflight": 2 + self.P, "ready": 18, "demand": 20}})
        self.assertEqual(b["ceiling"], 13)

    def test_same_session_waves_share_one_group(self):
        peers = {"wave2": {"inflight": 3, "ready": 10, "demand": 13, "group": "S1"},
                 "other": {"inflight": 0, "ready": 20, "demand": 20, "group": "S2"}}
        fs = sup.fleet_fair_share("wave1.fleet-progress.json", _jobs(0, 20), 16, slots=20, peers=peers, group="S1",
                                  rotation_epoch=1)
        g = fs["self"]["groupAllocation"]
        self.assertIn(g, (8, 9))
        self.assertLessEqual(fs["ceiling"] + 3, g)  # wave2's 3 in flight count against the same share
        self.assertGreaterEqual(fs["ceiling"], 3)

    def test_same_group_manifests_respect_global_bound(self):
        for epoch in range(6):
            a = sup.fleet_fair_share("w1.fleet-progress.json", _jobs(0, 5), 1,
                                     peers={"w2": {"inflight": 0, "ready": 5, "demand": 5, "group": "S"}}, group="S",
                                     rotation_epoch=epoch)
            b = sup.fleet_fair_share("w2.fleet-progress.json", _jobs(0, 5), 1,
                                     peers={"w1": {"inflight": 0, "ready": 5, "demand": 5, "group": "S"}}, group="S",
                                     rotation_epoch=epoch)
            self.assertEqual(a["ceiling"] + b["ceiling"], 1 + self.P)

    def test_tie_rotation_avoids_permanent_winner(self):
        winners = set()
        for epoch in range(12):
            a = sup.fair_share_allocation(1, {"s1": 0, "s2": 0, "s3": 0}, {"s1": 5, "s2": 5, "s3": 5}, rotation_epoch=epoch)
            winners.add(next(k for k, v in a.items() if v == 1))
        self.assertGreaterEqual(len(winners), 2)

    def test_least_served_group_wins_ties_within_epoch(self):
        # 5 groups compete for one returned seat repeatedly inside one epoch: service rotates.
        served = {f"g{i}": 0 for i in range(5)}
        got = []
        for _ in range(10):
            a = sup.fair_share_allocation(1, {k: 0 for k in served}, {k: 5 for k in served}, rotation_epoch=9, served=served)
            w = next(k for k, v in a.items() if v == 1)
            got.append(w)
            served[w] += 1
        self.assertEqual(set(got), set(served))  # every group served within N returns
        self.assertEqual(len(set(got[:5])), 5)

    def test_external_headless_runs_reduce_pool(self):
        fs = sup.fleet_fair_share("x/me.fleet-progress.json", _jobs(0, 20), 16, slots=20, peers={}, observed_headless=15)
        self.assertEqual(fs["externalOccupied"], 15)
        self.assertEqual(fs["ceiling"], 1 + self.P)
        # runs owned by fresh manifests are not double counted (unknown running -> in-flight fallback)
        fs2 = sup.fleet_fair_share("x/me.fleet-progress.json", _jobs(5, 10), 16, slots=20,
                                   peers={"p": {"inflight": 10, "ready": 0, "demand": 10}}, observed_headless=15)
        self.assertEqual(fs2["externalOccupied"], 0)
        self.assertEqual(fs2["ceiling"], 6 + self.P)
        # SOL-5 r2: 15 external runs + our 5 still queued (supervisor says 0 running) -> no new registration
        fs3 = sup.fleet_fair_share("x/me.fleet-progress.json", _jobs(5, 10), 16, slots=20, peers={},
                                   observed_headless=15, own_running=0)
        self.assertEqual(fs3["externalOccupied"], 15)
        self.assertEqual(fs3["ceiling"], 5)

    def test_model_blocked_ready_not_demand_but_transient_blocker_is(self):
        jobs = _jobs(0, 2)
        jobs["blk"] = {"stage": "READY", "blockerReason": "free_model_evidence_needed"}
        jobs["retry"] = {"stage": "READY", "blockerReason": "campaign_registration_unavailable"}
        self.assertEqual(sup.fleet_job_demand(jobs)["ready"], 3)

    def test_sol_fallback_jobs_not_counted(self):
        d = sup.fleet_job_demand(_jobs(2, 1, done=3, sol=4))
        self.assertEqual((d["inflight"], d["ready"], d["demand"]), (2, 1, 3))

    def test_identity_avoids_basename_collision(self):
        self.assertEqual(sup.fleet_identity("a/devin-fleet/f.fleet-progress.json"), "f")
        self.assertNotEqual(sup.fleet_identity("a/codex-autonomy/t1/fleet.fleet-progress.json"),
                            sup.fleet_identity("a/codex-autonomy/t2/fleet.fleet-progress.json"))
        self.assertNotEqual(sup.fleet_identity("a/agy-campaigns/c1/waves/wave-u1.fleet-progress.json"),
                            sup.fleet_identity("a/agy-campaigns/c2/waves/wave-u1.fleet-progress.json"))

    def test_default_is_opt_in(self):
        old = os.environ.pop(sup.FAIR_SHARE_ENV, None)
        try:
            self.assertFalse(sup.fair_share_enabled())
        finally:
            if old is not None:
                os.environ[sup.FAIR_SHARE_ENV] = old


class BudgetIntegrationTests(unittest.TestCase):
    def test_none_ceiling_is_identical_to_previous(self):
        a = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10)
        b = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10, fair_share_ceiling=None)
        self.assertEqual(a, b)
        self.assertEqual(a["effectiveSlots"], 16)

    def test_fair_ceiling_bounds_slots(self):
        b = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10, fair_share_ceiling=4)
        self.assertEqual(b["effectiveSlots"], 4)
        self.assertTrue(b["fairShareLimited"])
        self.assertIn("SHARED_POOL_COEXISTENCE", b["recommendedRoleAdjustments"])

    def test_fair_zero_defers_without_sol_takeover(self):
        b = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10, fair_share_ceiling=0)
        self.assertEqual(b["effectiveSlots"], 0)
        self.assertEqual(b["reason"], "fair_share_wait")
        self.assertNotIn("SOL_62_TAKEOVER_P0", b["recommendedRoleAdjustments"])

    def test_provider_zero_keeps_original_reason(self):
        cap0 = {"effectiveModelCap": 0, "reason": "account_cooldown_wait", "globalScope": True}
        b = sup.compute_dynamic_devin_budget(20, cap0, HOST_OK, 10, fair_share_ceiling=0)
        self.assertEqual(b["reason"], "account_cooldown_wait")

    def test_host_holds_take_precedence_over_fair_wait(self):
        cpu = sup.compute_dynamic_devin_budget(20, CAP16, {"cpuPercent": 92.0, "freeRamGB": 20.0, "diskBusyPercent": 1.0}, 10,
                                               fair_share_ceiling=0)
        self.assertEqual(cpu["reason"], "cpu_wait")
        self.assertFalse(cpu["fairShareBinding"])
        ram = sup.compute_dynamic_devin_budget(20, CAP16, {"cpuPercent": 20.0, "freeRamGB": 3.0, "diskBusyPercent": 1.0}, 10,
                                               fair_share_ceiling=0)
        self.assertEqual(ram["reason"], "ram_wait")

    def test_binding_flag_only_when_fairness_sets_ceiling(self):
        soft = sup.compute_dynamic_devin_budget(20, CAP16, {"cpuPercent": 80.0, "freeRamGB": 20.0, "diskBusyPercent": 1.0}, 10,
                                                fair_share_ceiling=4)
        self.assertEqual(soft["reason"], "cpu_soft_throttle")
        self.assertFalse(soft["fairShareBinding"])
        ok = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10, fair_share_ceiling=4)
        self.assertTrue(ok["fairShareBinding"])
        wait = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10, fair_share_ceiling=0)
        self.assertTrue(wait["fairShareBinding"])
        # SOL-5 r2: a tick whose ceiling the recovery ramp set is not fairness-bound (0 -> 2 -> 4, not 0 -> 2 -> 10)
        ramp = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10, prev_effective_slots=0, fair_share_ceiling=10)
        self.assertEqual(ramp["effectiveSlots"], 2)
        self.assertFalse(ramp["fairShareBinding"])

    def test_ceiling_above_headroom_is_noop(self):
        b = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10, fair_share_ceiling=19)
        self.assertEqual(b["effectiveSlots"], 16)
        self.assertFalse(b["fairShareLimited"])


class PeerFileTests(unittest.TestCase):
    def test_reads_fresh_peers_skips_self_stale_and_idle(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "devin-fleet"
            root.mkdir()

            def write(name, jobs, age=0):
                p = root / f"{name}.fleet-progress.json"
                p.write_text(json.dumps({"schema": "devin-fleet-progress/v1", "slots": 20, "jobs": jobs}), encoding="utf-8")
                if age:
                    t = time.time() - age
                    os.utime(p, (t, t))
                return p

            me = write("me", _jobs(1, 5))
            write("live", _jobs(3, 4))
            write("stale", _jobs(5, 5), age=3600)
            write("idle", _jobs(0, 0, done=10))
            (root / "broken.fleet-progress.json").write_text("{not json", encoding="utf-8")
            peers = sup.read_peer_fleet_demand(me)
            self.assertEqual(set(peers), {"live"})
            self.assertEqual(peers["live"]["inflight"], 3)
            fs = sup.fleet_fair_share(me, _jobs(1, 5), 16, slots=20)
            self.assertEqual(fs["activePeers"], 1)
            self.assertEqual(fs["ceiling"], 6)

    def test_dead_supervisor_and_canonical_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "agent-handoff" / "devin-fleet"
            root.mkdir(parents=True)
            for name in ("me", "ghost", "live"):
                (root / f"{name}.fleet-progress.json").write_text(
                    json.dumps({"slots": 20, "jobs": _jobs(4, 4)}), encoding="utf-8")
            sup_dir = root / "ghost.fleet-progress.json.supervisor"
            sup_dir.mkdir()
            (sup_dir / "state.json").write_text(json.dumps({"status": "STOPPED", "pid": 999999}), encoding="utf-8")
            me = root / "me.fleet-progress.json"
            self.assertEqual(sup._canonical_handoff_root(me.resolve()), (Path(td) / "agent-handoff").resolve())
            self.assertEqual(set(sup.read_peer_fleet_demand(me)), {"live"})
            deep = Path(td) / "agent-handoff" / "codex-autonomy" / "t" / "tmp-pytest" / "x" / "m.fleet-progress.json"
            self.assertIsNone(sup._canonical_handoff_root(deep))

    def test_env_switch(self):
        old = os.environ.get(sup.FAIR_SHARE_ENV)
        try:
            os.environ[sup.FAIR_SHARE_ENV] = "0"
            self.assertFalse(sup.fair_share_enabled())
            os.environ[sup.FAIR_SHARE_ENV] = "1"
            self.assertTrue(sup.fair_share_enabled())
        finally:
            if old is None:
                os.environ.pop(sup.FAIR_SHARE_ENV, None)
            else:
                os.environ[sup.FAIR_SHARE_ENV] = old

    def test_mode_b_vs_mode_c_prefetch_and_epoch_behavior(self):
        peers = {f"p{i}": {"inflight": 0, "ready": 20, "demand": 20} for i in range(4)}
        b = sup.fleet_fair_share("me.fleet-progress.json", _jobs(0, 20), 16, slots=20, peers=peers, mode="B",
                                 rotation_epoch=2)
        c = sup.fleet_fair_share("me.fleet-progress.json", _jobs(0, 20), 16, slots=20, peers=peers, mode="C",
                                 now_epoch=599.9)
        self.assertEqual((b["mode"], b["prefetch"]), ("B", 1))
        self.assertEqual((c["mode"], c["prefetch"], c["rotationEpoch"]), ("C", 0, None))


if __name__ == "__main__":
    unittest.main(verbosity=1)
