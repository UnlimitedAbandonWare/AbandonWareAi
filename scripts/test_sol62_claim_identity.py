from __future__ import annotations

import datetime as dt
import os

import pytest

import sol62_fallback_executor as sol


@pytest.mark.parametrize("bundle", [False, True])
def test_same_tick_stale_sol_cleanup(tmp_path, monkeypatch, bundle):
    store_dir = tmp_path / "store"
    store = sol.coord.Store(store_dir)
    now = dt.datetime(2026, 12, 19, 13, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(sol.coord, "utc_now", lambda: now)
    monkeypatch.setattr(sol, "_current_head", lambda _: "f" * 40)
    monkeypatch.setattr(sol.coord, "_notify_vision", lambda *_: None)
    path, peer_path = "scripts/synthetic_probe.py", "scripts/synthetic_peer.py"
    spec = {"worker": "unit", "stage": "READY", "access": "edit", "allowed_paths": [path]}
    peer = {**spec, "worker": "unit-peer", "allowed_paths": [peer_path]}
    options = {"repo_root": tmp_path, "store_dir": store_dir, "pid_alive_fn": lambda _: False,
               "verify_fn": lambda *a, **kw: pytest.fail("simulated worker exception reached review")}

    class SyntheticWorkerExit(Exception):
        pass

    def run(worker_fn):
        if bundle:
            return sol.run_sol62_bundled_fallback(
                {"bundleId": "unit", "access": "edit", "mergedAllowedPaths": [path, peer_path],
                 "members": [{"job": spec, "spec": spec}, {"job": peer, "spec": peer}]},
                exec_fn=worker_fn, **options)
        return sol.run_sol62_fallback_job(spec, {}, {}, plan_worker=spec, exec_fn=worker_fn, **options)

    def current_claim():
        claims = store.load()["claims"]
        assert len(claims) == 1
        return claims[0]

    def first_worker(*_args, **_kwargs):
        first = current_claim()
        stale = sol._claim_receipt(first, first["runId"])
        assert sol._release_claim_exact(store, stale, owner_stopped=False)

        def second_worker(*_args, **_kwargs):
            second = current_claim()
            assert first["runId"] == second["runId"] == "sol62-unit"
            assert all(first[key] == second[key] for key in ("worker", "generation", "acquiredAt", "paths"))
            assert not sol._release_claim_exact(store, stale, owner_stopped=False)
            assert current_claim() == second
            raise SyntheticWorkerExit()

        with pytest.raises(SyntheticWorkerExit):
            run(second_worker)
        assert store.load()["claims"] == []
        raise SyntheticWorkerExit()

    with pytest.raises(SyntheticWorkerExit):
        run(first_worker)
    assert store.load()["claims"] == []


@pytest.mark.parametrize("match", [False, True, None], ids=["disjoint", "same-owner", "anonymous-counter"])
def test_sol_occupancy_counts_disjoint_sources(tmp_path, match):
    worker = "fc-0123456789abcdef-local"
    other = "fc-fedcba9876543210-peer"
    pool = tmp_path / "sol62-active-pool.json"
    pid = os.getpid()
    assert sol._try_acquire_sol_pool_slot(pool, f"fleet:{worker if match else other}:{pid}:42")
    jobs = {"local": {"worker": worker, "executor": "sol62_fallback", "stage": "ACTIVE", "solFallbackPid": pid}}
    schedule = sol.plan_sol62_fallback_schedule(
        [{"jobId": "pending", "worker": "pending", "priority": 0}], jobs=jobs,
        max_sol_fallback=2, sol_pool_path=pool, active_codex_fn=lambda: 0, free_ram_fn=lambda: 24.0,
        active_sol_fn=(lambda: 1) if match is None else None,
    )
    assert schedule["capacity"]["inFlightSolFallback"] == (1 if match else 2)
    assert bool(schedule["admitted"]) is bool(match)
