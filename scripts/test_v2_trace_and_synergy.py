"""V2 14-scenario stress, counterexample, trace-reuse, and multi-session synergy test suite."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agy_fleet_hook as hook  # noqa: E402
import awx_auto_trigger_engine as auto_trig  # noqa: E402
import central_exec_coordinator as coord  # noqa: E402
import devin_fleet_progress as progress  # noqa: E402
import devin_fleet_supervisor_helper as sup  # noqa: E402
from scripts.orch import trace_reuse_index as tri  # noqa: E402


HOST_OK = {"cpuPercent": 30.0, "freeRamGB": 20.0, "diskBusyPercent": 5.0}
CAP16 = {"effectiveModelCap": 16, "reason": "canonical_ramp", "globalScope": True}


def _make_jobs(
    inflight: int = 0,
    ready: int = 0,
    *,
    inf_state: str = "RUNNING",
    priority: int = 2,
) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(inflight):
        out[f"a{i}"] = {"stage": "ACTIVE", "state": inf_state, "started": inf_state == "RUNNING"}
    for i in range(ready):
        out[f"r{i}"] = {"stage": "READY", "priority": priority}
    return out


class V2StressAndCounterexampleTests(unittest.TestCase):
    """Covers all 14 mandatory V2 stress & SOL-4/SOL-5 counterexample scenarios."""

    def test_01_five_sessions_simultaneous_launch_exact_cap(self):
        peers_all = {f"agy-{i}": {"inflight": 0, "os_running": 0, "ready": 20, "demand": 20} for i in range(1, 6)}
        ceilings = []
        for me in peers_all:
            others = {k: v for k, v in peers_all.items() if k != me}
            fs = sup.fleet_fair_share(
                f"{me}.fleet-progress.json", _make_jobs(0, 20), 16, slots=20, peers=others, mode="C"
            )
            ceilings.append(fs["ceiling"])
            self.assertEqual(fs["prefetch"], 0)
            self.assertEqual(fs["mode"], "C")
        self.assertEqual(sorted(ceilings), [3, 3, 3, 3, 4])
        self.assertEqual(sum(ceilings), 16)  # strict zero cap overshoot

    def test_02_staggered_arrival_and_non_preemptive_attrition_return(self):
        # Session 1 starts solo -> gets all 16
        solo = sup.fleet_fair_share("s1.fleet-progress.json", _make_jobs(0, 20), 16, slots=20, peers={}, mode="C")
        self.assertEqual(solo["ceiling"], 16)
        # Sessions 2..5 arrive while s1 has 14 running -> s1 is not preempted (ceiling=14), newcomers take free 2 seats
        peers_for_s1 = {f"s{i}": {"inflight": 0, "os_running": 0, "ready": 20, "demand": 20} for i in range(2, 6)}
        s1_under_load = sup.fleet_fair_share(
            "s1.fleet-progress.json", _make_jobs(14, 6), 16, slots=20, peers=peers_for_s1, mode="C"
        )
        self.assertEqual(s1_under_load["ceiling"], 14)
        # As s1 finishes 4 jobs (14 -> 10), s1 cannot refill while newcomers hold 2..6
        peers_growing = {
            "s2": {"inflight": 2, "os_running": 2, "ready": 18, "demand": 20},
            "s3": {"inflight": 2, "os_running": 2, "ready": 18, "demand": 20},
            "s4": {"inflight": 1, "os_running": 1, "ready": 19, "demand": 20},
            "s5": {"inflight": 1, "os_running": 1, "ready": 19, "demand": 20},
        }
        s1_attrition = sup.fleet_fair_share(
            "s1.fleet-progress.json", _make_jobs(10, 6), 16, slots=20, peers=peers_growing, mode="C"
        )
        self.assertEqual(s1_attrition["ceiling"], 10)

    def test_03_mixed_short_long_and_dependency_blocked_dag_tail(self):
        # Session 1 has 1 running root job + 19 READY jobs blocked on root -> runnable demand is 1, not 20!
        jobs = {"root": {"stage": "ACTIVE", "state": "RUNNING", "started": True}}
        deps: dict[str, dict[str, str]] = {"root": {}}
        for i in range(19):
            jobs[f"leaf_{i}"] = {"stage": "READY"}
            deps[f"leaf_{i}"] = {"root": "PASS"}
        dem = sup.fleet_job_demand(jobs, slots=20, dependencies=deps)
        self.assertEqual((dem["inflight"], dem["ready"], dem["dep_blocked"], dem["demand"]), (1, 0, 19, 1))
        # Peers immediately borrow the remaining 15 seats
        peer_fs = sup.fleet_fair_share(
            "s2.fleet-progress.json",
            _make_jobs(0, 20),
            16,
            slots=20,
            peers={"s1": {**dem, "running": 1, "group": "s1"}},
            mode="C",
        )
        self.assertEqual(peer_fs["ceiling"], 15)
        # Once root reaches PASS, all 19 leaf tasks become runnable immediately
        jobs["root"] = {"stage": "PASS", "started": True}
        dem_unlocked = sup.fleet_job_demand(jobs, slots=20, dependencies=deps)
        self.assertEqual((dem_unlocked["ready"], dem_unlocked["dep_blocked"], dem_unlocked["demand"]), (19, 0, 19))

    def test_04_p0_critical_path_tiebreak_without_starving_peers(self):
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "coord"
            # 5 groups at inflight=3 (15 used, 1 free seat on cap=16); only g3 has a runnable P0 task
            all_jobs = {f"g{i}": _make_jobs(3, 5, priority=(1 if i == 3 else 2)) for i in range(5)}
            peers_base = {
                k: {**sup.fleet_job_demand(j, 20), "running": 3, "group": k}
                for k, j in all_jobs.items()
            }
            first_winner = None
            for me in sorted(all_jobs):
                fs = sup.fleet_fair_share(
                    f"{me}.fleet-progress.json",
                    all_jobs[me],
                    16,
                    slots=20,
                    peers={k: v for k, v in peers_base.items() if k != me},
                    lease_store=store,
                    mode="C",
                    now_epoch=1000.0,
                )
                if fs["ceiling"] == 4:
                    self.assertIsNone(first_winner)
                    first_winner = me
            self.assertEqual(first_winner, "g3")  # P0 critical-path group wins first free seat

    def test_05_provider_429_and_cooldown_prevent_retry_storm_and_fast_poll(self):
        cap0 = {"effectiveModelCap": 0, "reason": "account_cooldown_wait", "globalScope": True}
        b = sup.compute_dynamic_devin_budget(20, cap0, HOST_OK, 8, fair_share_ceiling=4)
        self.assertEqual(b["effectiveSlots"], 0)
        self.assertEqual(b["reason"], "account_cooldown_wait")
        self.assertIn("SOL_62_TAKEOVER_P0", b["recommendedRoleAdjustments"])
        # When cap == 0, fair_share_waiting is False so supervisor does NOT fast-poll at 12s
        jobs = _make_jobs(0, 4)
        counts = sup.summarize_progress_jobs(jobs)
        iv, _, _, reason = sup.compute_dynamic_interval(
            counts, jobs, "CONTINUE", None, 0, min_sec=60, max_sec=120, fair_share_waiting=False, jitter_key="m1"
        )
        self.assertEqual((iv, reason), (60, "ready_or_submitting"))

    def test_06_orphan_registration_recovery_bypassing_brief_dir_shadowing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            runs_dir = root / "runs"
            runs_dir.mkdir()
            # Create 300 lexicographically later 'brief-*' dirs that shadowed _recent_recs(250) in live runs/
            for i in range(300):
                (runs_dir / f"brief-{i:06d}").mkdir()
            binding = {"contextSha256": "b" * 64, "scopePreimages": {"docs/out.md": None}}
            h_val = "14b183ce61a7ab83721d076176d87ba2cee48541f5e57cf993f586e7bce8260e"
            rid = "20261206-073706-orphan-d01-14b183"
            rec_dir = runs_dir / rid
            rec_dir.mkdir()
            rec = {
                "id": rid,
                "state": "DELIVERY_UNKNOWN",
                "reason": "sub_registration_owner_exited",
                "hash": h_val,
                "workIdentity": "work:v1:d01",
                "workBinding": binding,
                "campaign": None,
                "access": "edit",
                "allowedPaths": ["docs/out.md"],
                "dryRun": False,
            }
            (rec_dir / "rec.json").write_text(json.dumps(rec), encoding="utf-8")
            bridge = root / "bridge.py"
            bridge.write_text(
                f"import json\nfrom pathlib import Path\n"
                f"RUNS = {str(runs_dir)!r}\nALLOWED_MODELS = ['swe-2-1-max']\n"
                f"def ledger_get(): return {{}}\n"
                f"def spec_hash(g, p, a, ac, m): return {h_val!r} if m == 'swe-2-1-max' else '0'*64\n"
                f"def work_identity(g, p, a, ac): return 'work:v1:d01'\n"
                f"def load_rec(r):\n"
                f"    f = Path(RUNS) / r / 'rec.json'\n"
                f"    return json.loads(f.read_text(encoding='utf-8')) if f.is_file() else None\n",
                encoding="utf-8",
            )
            spec = {
                "goal": "analyze command patterns",
                "acceptance": ["report exists"],
                "access": "edit",
                "allowed_paths": ["docs/out.md"],
                "registrationBinding": binding,
            }
            found = progress.lookup_registrations({"d01": spec}, bridge)
            self.assertEqual(found, {"d01": rid})

    def test_07_dead_supervisor_pid_with_running_status_is_detected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "agent-handoff" / "devin-fleet"
            root.mkdir(parents=True)
            for name in ("me", "zombie", "healthy"):
                (root / f"{name}.fleet-progress.json").write_text(
                    json.dumps({"slots": 20, "jobs": _make_jobs(4, 4)}), encoding="utf-8"
                )
            # Zombie supervisor crashed while leaving status == "RUNNING" (exact pid 39684 bug)
            zsup = root / "zombie.fleet-progress.json.supervisor"
            zsup.mkdir()
            (zsup / "state.json").write_text(
                json.dumps({"status": "RUNNING", "pid": 99999999, "counts": {"running": 4}}), encoding="utf-8"
            )
            hsup = root / "healthy.fleet-progress.json.supervisor"
            hsup.mkdir()
            (hsup / "state.json").write_text(
                json.dumps({"status": "RUNNING", "pid": os.getpid(), "counts": {"running": 4}}), encoding="utf-8"
            )
            self.assertTrue(sup._supervisor_dead(root / "zombie.fleet-progress.json"))
            self.assertIsNone(sup.supervisor_running(root / "zombie.fleet-progress.json"))
            self.assertFalse(sup._supervisor_dead(root / "healthy.fleet-progress.json"))
            peers = sup.read_peer_fleet_demand(root / "me.fleet-progress.json")
            self.assertEqual(set(peers), {"healthy"})

    def test_08_external_headless_with_pending_dispatching_own_jobs_sol5_r3(self):
        # SOL-5 R3 counterexample: 15 external headless runs + 5 own PENDING/DISPATCHING jobs + own_running=None
        jobs = _make_jobs(3, 10, inf_state="PENDING")
        jobs["d0"] = {"stage": "ACTIVE", "state": "DISPATCHING", "started": False}
        jobs["d1"] = {"stage": "SUBMITTING", "started": False}
        dem = sup.fleet_job_demand(jobs, slots=20)
        self.assertEqual((dem["inflight"], dem["os_running"]), (5, 0))
        fs = sup.fleet_fair_share(
            "me.fleet-progress.json", jobs, 16, slots=20, peers={}, observed_headless=15, own_running=None, mode="C"
        )
        self.assertEqual(fs["externalOccupied"], 15)
        self.assertEqual(fs["ceiling"], 5)  # 0 new registrations allowed!

    def test_09_epoch_boundary_and_concurrent_tick_lease_exclusivity(self):
        # Part A: 599.9s vs 600.1s boundary produces zero shift and sum == 16
        peers_all = {f"p{i}": {"inflight": 0, "os_running": 0, "ready": 20, "demand": 20} for i in range(5)}
        before = [
            sup.fleet_fair_share(
                f"{m}.fleet-progress.json", _make_jobs(0, 20), 16, slots=20,
                peers={k: v for k, v in peers_all.items() if k != m}, mode="C", now_epoch=599.9
            )["ceiling"]
            for m in peers_all
        ]
        after = [
            sup.fleet_fair_share(
                f"{m}.fleet-progress.json", _make_jobs(0, 20), 16, slots=20,
                peers={k: v for k, v in peers_all.items() if k != m}, mode="C", now_epoch=600.1
            )["ceiling"]
            for m in peers_all
        ]
        self.assertEqual(before, after)
        self.assertEqual(sum(before), 16)

        # Part B: 5 threads ticking concurrently on 1 freed seat with stale peer snapshots (15 inflight on cap 16)
        with tempfile.TemporaryDirectory() as td:
            lease_store = Path(td) / "coord"
            stale_peers = {f"t{i}": {"inflight": 3, "os_running": 3, "ready": 10, "demand": 13} for i in range(5)}
            results: dict[str, int] = {}
            barrier = threading.Barrier(5)

            def worker(me: str) -> None:
                others = {k: dict(v) for k, v in stale_peers.items() if k != me}
                barrier.wait(timeout=5)
                fs = sup.fleet_fair_share(
                    f"{me}.fleet-progress.json",
                    _make_jobs(3, 10),
                    16,
                    slots=20,
                    peers=others,
                    lease_store=lease_store,
                    mode="C",
                    now_epoch=2000.0,
                )
                results[me] = fs["ceiling"]

            threads = [threading.Thread(target=worker, args=(f"t{i}",)) for i in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            self.assertEqual(len(results), 5)
            # Exactly one thread wins ceiling=4; the other four stay at ceiling=3 -> sum == 16!
            self.assertEqual(sorted(results.values()), [3, 3, 3, 3, 4])
            self.assertEqual(sum(results.values()), 16)

    def test_10_skewed_historical_served_no_borrower_starvation_sol4(self):
        # SOL-4 / SOL-5 R3 counterexample: g0 borrowed 50 solo jobs earlier; g1..g4 have 0.
        # Under Mode C last_grant_seq, 5 single-seat returns must serve all 5 distinct groups!
        lgs = {"g0": 50, "g1": 0, "g2": 0, "g3": 0, "g4": 0}
        served = {"g0": 50, "g1": 0, "g2": 0, "g3": 0, "g4": 0}
        winners = []
        for _ in range(5):
            alloc = sup.fair_share_allocation(
                1,
                {k: 0 for k in served},
                {k: 5 for k in served},
                served=served,
                last_grant_seq=lgs,
            )
            w = next(k for k, v in alloc.items() if v == 1)
            winners.append(w)
            served[w] += 1
        self.assertEqual(len(set(winners)), 5)
        self.assertEqual(winners[:4], ["g1", "g2", "g3", "g4"])
        self.assertEqual(winners[4], "g0")

    def test_11_trace_reuse_six_tier_classification_and_sha256_drift(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts").mkdir()
            target = root / "scripts" / "agy_fleet_hook.py"
            target.write_text("print('v1')\n", encoding="utf-8")
            idx = root / "trace.jsonl"
            out_d10 = root / "out" / "d10"
            out_d10.mkdir(parents=True)
            res_payload = {"status": "DONE"}
            (out_d10 / "result.json").write_text(json.dumps(res_payload) + "\n", encoding="utf-8")
            res_sha = progress.result_digest(res_payload)
            spec = {
                "worker": "d10",
                "access": "read-only",
                "goal": "Analyze scripts/agy_fleet_hook.py overhead across 5 sessions",
                "context": "Inspect scripts/agy_fleet_hook.py",
                "acceptance": ["check hook invocations"],
                "allowed_paths": [],
            }
            job = {"stage": "PASS", "run_id": "20261206-073821-hook-931bcf", "resultDir": "out/d10", "resultSha256": res_sha}
            tri.record_verified_pass(repo_root=root, spec=spec, job=job, index_path=idx)

            # 1) Exact match + unchanged SHA-256 -> DIRECT_REUSE
            r1 = tri.lookup_reusable_trace(spec, root, index_path=idx)
            self.assertEqual(r1["classification"], "DIRECT_REUSE")
            self.assertEqual(r1["runId"], "20261206-073821-hook-931bcf")
            self.assertTrue(any(g["id"] == "CE-D10-HOOK" for g in r1["counterexampleGuards"]))

            # 2) Edit task on same target -> CONDITIONAL_REUSE (requires lease + postimage)
            r2 = tri.lookup_reusable_trace({**spec, "access": "edit"}, root, index_path=idx)
            self.assertEqual(r2["classification"], "CONDITIONAL_REUSE")

            # 3) Different goal on same unchanged file -> CONDITIONAL_REUSE
            r3 = tri.lookup_reusable_trace(
                {**spec, "goal": "Audit prompt budget constants in scripts/agy_fleet_hook.py"}, root, index_path=idx
            )
            self.assertEqual(r3["classification"], "CONDITIONAL_REUSE")

            # 4) Modify 1 byte of inspected file -> REVERIFY_REQUIRED
            target.write_text("print('v2')\n", encoding="utf-8")
            r4 = tri.lookup_reusable_trace(spec, root, index_path=idx)
            self.assertEqual(r4["classification"], "REVERIFY_REQUIRED")

            # 5) Different goal on drifted file with known guard -> ADAPTABLE_PATTERN
            r5 = tri.lookup_reusable_trace(
                {**spec, "goal": "New refactor on scripts/agy_fleet_hook.py"}, root, index_path=idx
            )
            self.assertEqual(r5["classification"], "ADAPTABLE_PATTERN")

            # 6) Repo-blind mcp_cli fallback -> DEPRECATED_CANDIDATE; unknown file -> UNCONFIRMED
            r6 = tri.lookup_reusable_trace({**spec, "provider": "mcp_cli"}, root, index_path=idx)
            self.assertEqual(r6["classification"], "DEPRECATED_CANDIDATE")
            self.assertEqual(r6["reason"], "mcp_cli_lacks_repo_access")
            r7 = tri.lookup_reusable_trace(
                {"goal": "Unrelated docs/brand_new_topic.md", "acceptance": ["x"], "access": "read-only"},
                root,
                index_path=idx,
            )
            self.assertEqual(r7["classification"], "UNCONFIRMED")

    def test_runtime_source_drift_invalidates_reuse_even_with_unchanged_script(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            idx = root / "trace.jsonl"
            spec = {"goal": "Audit scripts/check.py and main/java/sample/Chat.java",
                    "context": r"Compare main\resources\templates\chat-ui.html",
                    "access": "read-only", "acceptance": ["inspect"]}
            sources = ["scripts/check.py", "main/java/sample/Chat.java", "main/resources/templates/chat-ui.html"]
            for rel in sources:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("baseline", encoding="utf-8")
            report = {"status": "DONE"}
            (root / "result.json").write_text(json.dumps(report), encoding="utf-8")
            tri.record_verified_pass(
                repo_root=root, spec=spec, index_path=idx,
                job={"run_id": "runtime", "stage": "PASS", "resultDir": "result.json",
                     "resultSha256": progress.result_digest(report)},
            )
            self.assertEqual("DIRECT_REUSE", tri.lookup_reusable_trace(spec, root, index_path=idx)["classification"])
            for rel in sources[1:]:
                with self.subTest(path=rel):
                    (root / rel).write_text("changed", encoding="utf-8")
                    verdict = tri.lookup_reusable_trace(spec, root, index_path=idx)
                    self.assertEqual("REVERIFY_REQUIRED", verdict["classification"])
                    (root / rel).write_text("baseline", encoding="utf-8")

    def test_trace_checks_related_sources_once_and_ignores_unrelated_receipts(self):
        with tempfile.TemporaryDirectory() as td:
            fixture = Path(td).resolve()
            root = fixture / "repo"
            sources = root / "scripts"
            sources.mkdir(parents=True)
            primary = sources / "primary.py"
            corroborating = sources / "corroborating.py"
            unrelated = sources / "unrelated.py"
            neighbor = fixture / "neighbor.py"
            for path in (primary, corroborating, unrelated, neighbor):
                path.write_text(f"# fixture {path.name}\n", encoding="utf-8")

            spec = {"goal": "Audit scripts/primary.py", "access": "read-only", "acceptance": ["inspect"]}
            related = {
                "goal": "Check scripts/primary.py and scripts/corroborating.py",
                "acceptance": ["compare"],
                "access": "read-only",
            }
            report = {"status": "DONE"}
            result = root / "result.json"
            result.write_text(json.dumps(report), encoding="utf-8")
            idx = root / "trace.jsonl"
            for run_id, receipt_spec in (("primary", spec), ("related", related), ("related-copy", related)):
                tri.record_verified_pass(
                    repo_root=root, spec=receipt_spec, index_path=idx,
                    job={"run_id": run_id, "stage": "PASS", "resultDir": "result.json",
                         "resultSha256": progress.result_digest(report)},
                )
            row = json.loads(idx.read_text(encoding="utf-8").splitlines()[0])
            row.update({
                "runId": "unrelated",
                "goalSha256": "0" * 64,
                "inspectedFilesSha256": {
                    "../neighbor.py": hashlib.sha256(neighbor.read_bytes()).hexdigest(),
                    "scripts/unrelated.py": hashlib.sha256(unrelated.read_bytes()).hexdigest(),
                },
            })
            with idx.open("a", encoding="utf-8") as index:
                index.write(json.dumps(row) + "\n")

            with patch.object(tri, "_sha256_file", wraps=tri._sha256_file) as hash_file:
                verdict = tri.lookup_reusable_trace(spec, root, index_path=idx)
            self.assertEqual((verdict["classification"], verdict["runId"]), ("DIRECT_REUSE", "primary"))
            reads = [call.args[0] for call in hash_file.call_args_list]
            self.assertNotIn(neighbor, reads)
            self.assertNotIn(unrelated, reads)
            self.assertEqual(reads.count(primary), 1)
            self.assertEqual(reads.count(corroborating), 1)
            alternate = {**spec, "goal": "Review scripts/primary.py", "acceptance": ["other"]}
            self.assertEqual(tri.lookup_reusable_trace(alternate, root, index_path=idx)["classification"],
                             "CONDITIONAL_REUSE")
            primary.write_text("# drift\n", encoding="utf-8")
            self.assertEqual(tri.lookup_reusable_trace(spec, root, index_path=idx)["classification"],
                             "REVERIFY_REQUIRED")

    def test_trace_source_hashes_preserve_dot_directory_and_refuse_unsafe_paths(self):
        invalid = (
            "../neighbor.py", "/root/sample.py", r"C:\sample.py", "C:sample.py",
            ".env", ".env.local", ".secrets/sample.py", "config/secrets/sample.py",
            ".git/config", "scripts/file.py:stream", "scripts/../sample.py",
            "scripts./sample.py",
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            protected = root / ".env"
            protected.write_text("# never hash this test fixture\n", encoding="utf-8")
            dotted = root / ".agents" / "test_source.py"
            dotted.parent.mkdir()
            dotted.write_text("# permitted source\n", encoding="utf-8")
            link = root / "linked"
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(dotted.parent), str(link))
            else:
                link.symlink_to(dotted.parent, target_is_directory=True)
            try:
                spec = {"allowed_paths": [*invalid, ".agents/test_source.py", "linked/test_source.py"]}
                original_open = Path.open
                with patch.object(Path, "open", autospec=True, side_effect=original_open) as open_file:
                    hashes = tri.extract_inspected_file_hashes(spec, root)
                self.assertEqual(set(hashes), {".agents/test_source.py"})
                self.assertEqual([call.args[0] for call in open_file.call_args_list], [dotted])
                for path in invalid:
                    with self.subTest(path=path):
                        self.assertIsNone(tri._canon_rel(path))
            finally:
                if os.name == "nt":
                    link.rmdir()

    def test_trace_protected_source_names_allow_ordinary_token_code(self):
        protected = (
            "secret", ".secret", "secrets.json", ".secrets.json",
            "credential", ".credential", "credentials.json", ".credentials.json",
            "token", ".token", "tokens.json", ".tokens.json",
            "auth", ".auth", "auth.json", ".auth.json", "shared.env", "shared.env.local",
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            scripts = root / "scripts"
            scripts.mkdir()
            for name in protected:
                (scripts / name).write_text("# protected synthetic fixture", encoding="utf-8")
            source = scripts / "test_token.py"
            source.write_text("# ordinary source", encoding="utf-8")
            spec = {"allowed_paths": [*(f"scripts/{name}" for name in protected), "scripts/test_token.py"]}
            original_open = Path.open
            with patch.object(Path, "open", autospec=True, side_effect=original_open) as open_file:
                hashes = tri.extract_inspected_file_hashes(spec, root)
            self.assertEqual(set(hashes), {"scripts/test_token.py"})
            self.assertEqual([call.args[0] for call in open_file.call_args_list], [source])

    def test_trace_enriches_same_run_without_replacing_original_source(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "scripts" / "alpha.py"
            source.parent.mkdir()
            source.write_text("alpha = 1", encoding="utf-8")
            spec = {"goal": "Audit scripts/alpha.py", "acceptance": ["checks"], "access": "read-only"}
            job = {"run_id": "fixture", "stage": "PASS"}

            def record(specification, receipt):
                return tri.record_verified_pass(repo_root=root, spec=specification, job=receipt)

            record(spec, job)
            idx = tri.default_index_path(root)
            original = idx.read_bytes()
            result_path = root / "out" / "result.json"
            result_path.parent.mkdir()
            result = {"status": "DONE"}
            result_path.write_text(json.dumps(result), encoding="utf-8")
            complete = {**job, "resultDir": "out", "resultSha256": progress.result_digest(result)}

            mismatches = (
                ({**spec, "context": "different"}, complete),
                ({**spec, "allowed_paths": ["scripts/other.py"]}, complete),
                (spec, {**complete, "resultSha256": "0" * 64}),
            )
            for other_spec, receipt in mismatches:
                with self.subTest(spec=other_spec):
                    self.assertIsNone(record(other_spec, receipt))
                    self.assertEqual(idx.read_bytes(), original)

            source.write_text("alpha = 2", encoding="utf-8")
            self.assertIsNone(record(spec, complete))
            self.assertEqual(idx.read_bytes(), original)
            source.write_text("alpha = 1", encoding="utf-8")
            record(spec, complete)
            self.assertIsNone(record(spec, complete))
            self.assertTrue(idx.read_bytes().startswith(original))
            rows = [json.loads(line) for line in idx.read_bytes().splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["inspectedFilesSha256"], rows[1]["inspectedFilesSha256"])
            self.assertEqual(tri.lookup_reusable_trace(spec, root)["classification"], "DIRECT_REUSE")

    def test_trace_backfill_never_uses_current_files_as_historical_source(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "scripts" / "alpha.py"
            source.parent.mkdir()
            source.write_text("alpha = 1", encoding="utf-8")
            spec = {"worker": "d01", "goal": "Audit scripts/alpha.py", "access": "read-only"}
            historical_hashes = tri.extract_inspected_file_hashes(spec, root)
            source.write_text("alpha = 2", encoding="utf-8")
            result = {"status": "DONE"}
            result_path = root / "out" / "result.json"
            result_path.parent.mkdir()
            result_path.write_text(json.dumps(result), encoding="utf-8")
            plan = root / "plan.json"
            plan.write_text(json.dumps({"fleetId": "fixture", "tasks": [spec]}), encoding="utf-8")
            job = {"stage": "PASS", "run_id": "fixture", "resultDir": "out", "resultSha256": progress.result_digest(result)}
            manifest = root / "fixture.fleet-progress.json"

            def backfill(plan_digest):
                manifest.write_text(json.dumps({
                    "plan": str(plan), "planSha256": plan_digest, "jobs": {"d01": job},
                }), encoding="utf-8")
                return tri.backfill_from_manifest(manifest, root)

            digest = hashlib.sha256(plan.read_bytes()).hexdigest()
            self.assertEqual(backfill(digest), 0)
            self.assertFalse(tri.default_index_path(root).is_file())
            job["inspectedFilesSha256"] = historical_hashes
            self.assertEqual(backfill("0" * 64), 0)
            self.assertEqual(backfill(digest), 1)
            self.assertEqual(backfill(digest), 0)
            self.assertEqual(tri.lookup_reusable_trace(spec, root)["classification"], "REVERIFY_REQUIRED")
            source.write_text("alpha = 1", encoding="utf-8")
            self.assertEqual(tri.lookup_reusable_trace(spec, root)["classification"], "DIRECT_REUSE")

    def test_12_agy_hook_prompt_bloat_cap_and_agy_manifest_owner(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".agents").mkdir()
            (root / "AGENTS.md").write_text("# demo-1\n", encoding="utf-8")
            fdir = root / "data" / "agent-handoff" / "devin-fleet"
            fdir.mkdir(parents=True)
            conv_id = "synthetic-v2-agy-owner"
            big_kr_prompt = "안티그래비티 5세션 병렬 지휘 고도화 지시서\n" * 300  # ~18 KiB (>12 KiB, <96 KiB)
            ev0 = {
                "workspacePaths": [str(root)],
                "conversationId": conv_id,
                "invocationNum": 0,
                "lastUserInput": big_kr_prompt,
            }
            key = hook.agy_key(root, ev0)
            self.assertIsNotNone(key)
            mf = root / f"data/agent-handoff/devin-fleet/agy-{key[1][:24]}.fleet-progress.json"
            mf.write_text(
                json.dumps({
                    "schema": "devin-fleet-progress/v1",
                    "executionOwner": "agy",
                    "recoveryStatus": "active",
                    "jobs": {"w1": {"stage": "ACTIVE", "state": "RUNNING", "run_id": "20261206-010101-w1-aaaaaa"}},
                }),
                encoding="utf-8",
            )
            self.assertTrue(hook._manifest_owned_by_agy(mf))
            res_owner = hook.managed_pre(
                root,
                {"workspacePaths": [str(root)], "conversationId": conv_id, "invocationNum": 0, "lastUserInput": big_kr_prompt},
            )
            msg_owner = res_owner["injectSteps"][0]["ephemeralMessage"]
            self.assertIn("Antigravity Main Orchestrator", msg_owner)
            self.assertNotIn("yield to Codex", msg_owner)

            # Without manifest, Carbon-primary default emits budget note once at 0, suppresses 1..200, and fires on mid-turn hold
            mf.unlink()
            res_native0 = hook.managed_pre(
                root,
                {"workspacePaths": [str(root)], "conversationId": conv_id, "invocationNum": 0, "lastUserInput": big_kr_prompt},
            )
            self.assertIn("Keep the Antigravity commander", res_native0["injectSteps"][0]["ephemeralMessage"])
            self.assertEqual(
                hook.managed_pre(root, {"workspacePaths": [str(root)], "conversationId": conv_id, "invocationNum": 5, "lastUserInput": big_kr_prompt}),
                {},
            )
            res_native_hold = hook.managed_pre(
                root,
                {"workspacePaths": [str(root)], "conversationId": conv_id, "invocationNum": 25, "lastUserInput": big_kr_prompt, "scopeChanged": True},
            )
            self.assertIn("Pause new assignments", res_native_hold["injectSteps"][0]["ephemeralMessage"])

            # With codex-owned manifest, static >12KB prompt warns up to invocation 8 then stops spamming at 9..200
            mf.write_text(json.dumps({"schema": "devin-fleet-progress/v1", "executionOwner": "codex", "jobs": {}}), encoding="utf-8")
            res_early = hook.managed_pre(
                root,
                {"workspacePaths": [str(root)], "conversationId": conv_id, "invocationNum": 5, "lastUserInput": big_kr_prompt},
            )
            self.assertIn("yield to Codex", res_early["injectSteps"][0]["ephemeralMessage"])
            res_late = hook.managed_pre(
                root,
                {"workspacePaths": [str(root)], "conversationId": conv_id, "invocationNum": 25, "lastUserInput": big_kr_prompt},
            )
            self.assertEqual(res_late, {})
            # Mid-turn hold still fires even at invocation 25
            res_hold = hook.managed_pre(
                root,
                {
                    "workspacePaths": [str(root)],
                    "conversationId": conv_id,
                    "invocationNum": 25,
                    "lastUserInput": big_kr_prompt,
                    "scopeChanged": True,
                },
            )
            self.assertIn("yield to Codex", res_hold["injectSteps"][0]["ephemeralMessage"])

    def test_13_auto_trigger_skill_router_and_coordinator_lock_convoy_fix(self):
        # Part A: live vsr.resolve returns non-empty primarySkill & English multi-wave matches agy-main-orchestrator
        cls_res = auto_trig.evaluate_trigger(
            "/chat 배포 검증 및 Launch multi-wave Devin x20 and SOL x5 campaign across scripts/agy_fleet_hook.py",
            root=REPO_ROOT,
        )
        self.assertTrue(cls_res["triggered"])
        self.assertIn("multi_wave_campaign", cls_res["scenarios"])
        self.assertIn("lane=agy-main-orchestrator", cls_res["hookHint"])
        self.assertIn("skill=", cls_res["hookHint"])

        # Part B: reap_stale calls fleet_run_lookup once across 20 expired claims, and read_status(read_only=True) is lock-free
        with tempfile.TemporaryDirectory() as td:
            store = coord.Store(Path(td) / "coord")
            past = "2020-01-01T00:00:00+00:00"
            state = store.load()
            for i in range(20):
                state["claims"].append({
                    "claimId": f"c{i}",
                    "worker": f"fc-dead-w{i}",
                    "runId": f"20261206-010101-w{i:02d}-aaaaaa",
                    "paths": [f"scripts/f{i}.py"],
                    "acquiredAt": past,
                    "heartbeatAt": past,
                    "expiresAt": past,
                    "pid": None,
                })
            with store.mutex():
                store.save(state)
            with patch.object(
                coord,
                "fleet_run_lookup",
                side_effect=lambda *a, **kw: (lambda _entry: "DONE"),
            ) as spy:
                with store.mutex():
                    loaded = store.load()
                    reaped = coord.reap_stale(loaded, coord.utc_now())
                self.assertEqual(reaped["claimsReaped"], 20)
                self.assertEqual(spy.call_count, 1)

            # Hold exclusive mutex on store and confirm read_status(read_only=True) returns immediately without blocking
            with store.mutex():
                t0 = time.perf_counter()
                ro = coord.read_status(store, read_only=True)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(ro["counts"]["claims"], 20)  # unconfirmed runId fenced while lock-free read succeeds
                self.assertLess(elapsed_ms, 500.0)

    def test_14_host_overload_precedence_gradual_ramp_and_fast_jittered_refill(self):
        # CPU & RAM holds beat fair_share_wait; recovery ramps 0 -> 2 -> 4; Mode C refill interval is 12..15s
        r1 = sup.compute_dynamic_devin_budget(20, CAP16, HOST_OK, 10, prev_effective_slots=0, fair_share_ceiling=8)
        r2 = sup.compute_dynamic_devin_budget(
            20, CAP16, HOST_OK, 10, prev_effective_slots=r1["effectiveSlots"], fair_share_ceiling=8
        )
        self.assertEqual((r1["effectiveSlots"], r2["effectiveSlots"]), (2, 4))

        jobs = _make_jobs(3, 5)
        counts = sup.summarize_progress_jobs(jobs)
        ivs = {
            sup.compute_dynamic_interval(
                counts, jobs, "CONTINUE", "same_sig", 1, min_sec=60, max_sec=120,
                fair_share_waiting=True, jitter_key=f"agy-{i}.fleet-progress.json",
            )[0]
            for i in range(8)
        }
        self.assertTrue(all(12 <= v <= 15 for v in ivs))
        self.assertGreaterEqual(len(ivs), 2)  # jitter spreads concurrent supervisors

    def test_15_lease_ledger_never_resurrects_dead_or_expired_peer_sol5_r4(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fdir = root / "agent-handoff" / "devin-fleet"
            fdir.mkdir(parents=True)
            lease_store = root / "coord"
            ghost_mf = fdir / "ghost.fleet-progress.json"
            me_mf = fdir / "me.fleet-progress.json"
            ghost_mf.write_text(json.dumps({"slots": 20, "jobs": _make_jobs(16, 4)}), encoding="utf-8")
            me_mf.write_text(json.dumps({"slots": 20, "jobs": _make_jobs(0, 20)}), encoding="utf-8")

            # At t=1000, ghost reserves/holds 16 seats in fair_share_leases
            fs_ghost = sup.fleet_fair_share(
                ghost_mf, _make_jobs(16, 4), 16, slots=20, peers={}, lease_store=lease_store, mode="C", now_epoch=1000.0
            )
            self.assertEqual(fs_ghost["ceiling"], 16)

            # Case A: ghost's supervisor dies (status=RUNNING, dead PID) -> me gets 16 seats immediately even at t=1010s
            zsup = fdir / "ghost.fleet-progress.json.supervisor"
            zsup.mkdir()
            (zsup / "state.json").write_text(json.dumps({"status": "RUNNING", "pid": 99999999}), encoding="utf-8")
            fs_me_dead = sup.fleet_fair_share(
                me_mf, _make_jobs(0, 20), 16, slots=20, lease_store=lease_store, mode="C", now_epoch=1010.0
            )
            self.assertEqual(fs_me_dead["ceiling"], 16)

            # Case B: mock ledger peer absent from peers={} at t + 50s (>45s lease TTL, <600s) -> me gets 16 seats at 50s!
            sup.fleet_fair_share(
                "mock_gone.fleet-progress.json",
                _make_jobs(0, 20),
                16,
                slots=20,
                peers={},
                lease_store=lease_store,
                mode="C",
                now_epoch=2000.0,
            )
            fs_after_50s = sup.fleet_fair_share(
                me_mf, _make_jobs(0, 20), 16, slots=20, peers={}, lease_store=lease_store, mode="C", now_epoch=2050.0
            )
            self.assertEqual(fs_after_50s["ceiling"], 16)

    def test_16_mid_submit_lease_expiry_prevents_24_registrations_on_cap_16_sol5_r4(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fdir = root / "agent-handoff" / "devin-fleet"
            fdir.mkdir(parents=True)
            coord_dir = root / "coord"
            coord_dir.mkdir()

            def make_fleet_state(name: str):
                mf = fdir / f"{name}.fleet-progress.json"
                specs = [
                    (
                        f"w{i:02d}",
                        {
                            "worker": f"fc-{name}-w{i:02d}",
                            "goal": f"Read task {name} {i}",
                            "context": "ctx",
                            "acceptance": ["ok"],
                            "access": "read-only",
                            "allowed_paths": [],
                        },
                    )
                    for i in range(20)
                ]
                deps = {f"w{i:02d}": {} for i in range(20)}
                jobs = {
                    f"w{i:02d}": {
                        "worker": f"fc-{name}-w{i:02d}",
                        "access": "read-only",
                        "allowed_paths": [],
                        "stage": "READY",
                        "run_id": None,
                        "started": False,
                        "released": False,
                    }
                    for i in range(20)
                }
                state = {
                    "schema": "devin-fleet-progress/v1",
                    "planSha256": "0" * 64,
                    "slots": 20,
                    "store": str(coord_dir),
                    "devinRecoveryState": {"effectiveModelCap": 16, "recovered": True},
                    "jobs": jobs,
                }
                progress.save(mf, state)
                return mf, state, jobs, specs, deps

            mf_a, state_a, jobs_a, specs_a, deps_a = make_fleet_state("fleetA")

            clock = {"now": 1000.0}
            delegated_calls: list[tuple[str, str]] = []

            def fake_delegate_b(spec, _args):
                idx = len(delegated_calls)
                delegated_calls.append(("B", spec["worker"]))
                return {"run_id": f"20261206-120000-b{idx:02d}-bbbbbb", "state": "PENDING"}

            fleet_b = SimpleNamespace(
                REPO_ROOT=root,
                DEFAULT_TTL_SEC=600,
                offload=SimpleNamespace(DEVIN_SUB=root / "sub.py"),
                _claim_and_delegate=fake_delegate_b,
            )

            def fake_delegate_a(spec, _args):
                idx = len(delegated_calls)
                delegated_calls.append(("A", spec["worker"]))
                rid = f"20261206-120000-a{idx:02d}-aaaaaa"
                # After Fleet A registers its 8th job, advance clock by 55s (>45s lease TTL) and let newcomer Fleet B arrive!
                a_count = sum(1 for who, _ in delegated_calls if who == "A")
                if a_count == 8:
                    clock["now"] = 1055.0
                    mf_b, state_b, jobs_b, specs_b, deps_b = make_fleet_state("fleetB")
                    jobs_a[spec["worker"].split("-")[-1]].update(run_id=rid, stage="ACTIVE", state="PENDING")
                    progress.save(mf_a, state_a)
                    gate_b = {
                        "capacity": 16,
                        "peers_fn": None,
                        "headless_fn": lambda: None,
                        "group": "fleetB",
                        "lease_store": coord_dir,
                        "specs_by_name": dict(specs_b),
                        "now_fn": lambda: clock["now"],
                    }
                    fs_b = sup.fleet_fair_share(
                        mf_b, jobs_b, 16, slots=20, lease_store=coord_dir, mode="C", now_epoch=clock["now"]
                    )
                    self.assertEqual(fs_b["ceiling"], 8)
                    progress.submit(
                        mf_b, state_b, jobs_b, specs_b, deps_b, fleet_b, time.monotonic() + 300,
                        admission_limit=fs_b["ceiling"], fair_share_gate=gate_b,
                    )
                return {"run_id": rid, "state": "PENDING"}

            fleet_a = SimpleNamespace(
                REPO_ROOT=root,
                DEFAULT_TTL_SEC=600,
                offload=SimpleNamespace(DEVIN_SUB=root / "sub.py"),
                _claim_and_delegate=fake_delegate_a,
            )

            old_env = os.environ.get(sup.FAIR_SHARE_ENV)
            os.environ[sup.FAIR_SHARE_ENV] = "1"
            try:
                fs_a = sup.fleet_fair_share(
                    mf_a, jobs_a, 16, slots=20, lease_store=coord_dir, mode="C", now_epoch=clock["now"]
                )
                self.assertEqual(fs_a["ceiling"], 16)
                gate_a = {
                    "capacity": 16,
                    "peers_fn": None,
                    "headless_fn": lambda: None,
                    "group": "fleetA",
                    "lease_store": coord_dir,
                    "specs_by_name": dict(specs_a),
                    "now_fn": lambda: clock["now"],
                }
                progress.submit(
                    mf_a, state_a, jobs_a, specs_a, deps_a, fleet_a, time.monotonic() + 300,
                    admission_limit=16, fair_share_gate=gate_a,
                )
            finally:
                if old_env is None:
                    os.environ.pop(sup.FAIR_SHARE_ENV, None)
                else:
                    os.environ[sup.FAIR_SHARE_ENV] = old_env

            a_calls = sum(1 for who, _ in delegated_calls if who == "A")
            b_calls = sum(1 for who, _ in delegated_calls if who == "B")
            self.assertEqual((a_calls, b_calls), (8, 8))
            self.assertEqual(len(delegated_calls), 16)  # Hard invariant: 16 total, NEVER 24!

    def test_17_trace_direct_reuse_rejects_case_flip_allowed_paths_missing_result_and_guards_resolve_sol5_r4(self):
        import importlib

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts").mkdir()
            f1 = root / "scripts" / "a.py"
            f2 = root / "scripts" / "b.py"
            f1.write_text("GateX = 1\n", encoding="utf-8")
            f2.write_text("GateY = 2\n", encoding="utf-8")
            rdir = root / "out" / "r1"
            rdir.mkdir(parents=True)
            res_file = rdir / "result.json"
            res_payload = {"status": "DONE"}
            res_file.write_text(json.dumps(res_payload) + "\n", encoding="utf-8")
            res_sha = progress.result_digest(res_payload)
            idx = root / "trace.jsonl"

            base_spec = {
                "worker": "w1",
                "access": "read-only",
                "goal": "Verify symbol GateX in scripts/a.py",
                "context": "Inspect scripts/a.py",
                "acceptance": ["GateX verified"],
                "allowed_paths": ["scripts/a.py"],
            }
            tri.record_verified_pass(
                repo_root=root,
                run_id="20261206-120000-w1-111111",
                spec=base_spec,
                job={"stage": "PASS", "resultDir": "out/r1", "resultSha256": res_sha},
                index_path=idx,
            )
            self.assertEqual(tri.lookup_reusable_trace(base_spec, root, index_path=idx)["classification"], "DIRECT_REUSE")

            # 1) Case change GateX -> gatex must NOT return DIRECT_REUSE
            case_flip = {**base_spec, "goal": "Verify symbol gatex in scripts/a.py"}
            self.assertNotEqual(
                tri.lookup_reusable_trace(case_flip, root, index_path=idx)["classification"], "DIRECT_REUSE"
            )

            # 2) Swapping allowed_paths must NOT return DIRECT_REUSE
            path_swap = {**base_spec, "allowed_paths": ["scripts/b.py"]}
            self.assertNotEqual(
                tri.lookup_reusable_trace(path_swap, root, index_path=idx)["classification"], "DIRECT_REUSE"
            )

            # 3) Deleting result artifact on disk downgrades to REVERIFY_REQUIRED
            res_file.unlink()
            missing_res = tri.lookup_reusable_trace(base_spec, root, index_path=idx)
            self.assertEqual(missing_res["classification"], "REVERIFY_REQUIRED")
            self.assertEqual(missing_res["reason"], "result_artifact_missing_or_drifted")

        # 4) Every COUNTEREXAMPLE_GUARDS test reference must resolve to a real callable test method
        for g in tri.COUNTEREXAMPLE_GUARDS:
            mod_file, cls_method = g["test"].split("::", 1)
            cls_name, method_name = cls_method.split(".", 1)
            mod_name = Path(mod_file).stem
            mod = importlib.import_module(mod_name)
            cls_obj = getattr(mod, cls_name)
            self.assertTrue(callable(getattr(cls_obj, method_name)), f"Unresolved guard test: {g['test']}")

    def test_18_prelock_stale_snapshot_17_race_and_result_sha_whitespace_guards_sol5_r5(self):
        # Part A: SOL-5 R5 race: B has stale pre-lock peers snapshot showing A=15 while A just finished 16th + synced!
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fdir = root / "agent-handoff" / "devin-fleet"
            fdir.mkdir(parents=True)
            coord_dir = root / "coord"
            mf_a = fdir / "fleetA.fleet-progress.json"
            mf_b = fdir / "fleetB.fleet-progress.json"
            jobs_a16 = _make_jobs(16, 4)
            jobs_b0 = _make_jobs(0, 20)
            mf_a.write_text(json.dumps({"slots": 20, "jobs": jobs_a16}), encoding="utf-8")
            mf_b.write_text(json.dumps({"slots": 20, "jobs": jobs_b0}), encoding="utf-8")

            # A finishes its 16th registration and calls sync_fair_share_inflight
            sup.sync_fair_share_inflight(mf_a, jobs_a16, slots=20, lease_store=coord_dir, group="fleetA", now_epoch=100.0)

            # Even if B passes a stale pre-lock peers dict claiming fleetA only has 15 inflight, claim_seat MUST fail!
            stale_peers = {"fleetA": {"inflight": 15, "os_running": 15, "ready": 5, "demand": 20, "group": "fleetA"}}
            b_claim = sup.fleet_fair_share(
                mf_b, jobs_b0, 16, slots=20, peers=stale_peers, lease_store=coord_dir,
                mode="C", now_epoch=100.5, claim_seat=True,
            )
            self.assertFalse(b_claim["seatClaimed"])
            self.assertEqual(b_claim["ceiling"], 0)
            # Even at t = 145.001s (past 45s lease expiry!), stale explicit peers={A:15} checks on-disk mf_a (16) -> 0!
            b_claim_post_ttl = sup.fleet_fair_share(
                mf_b, jobs_b0, 16, slots=20, peers=stale_peers, lease_store=coord_dir,
                mode="C", now_epoch=145.001, claim_seat=True,
            )
            self.assertFalse(b_claim_post_ttl["seatClaimed"])
            self.assertEqual(b_claim_post_ttl["ceiling"], 0)

        # Part B: SOL-5 R5/R6 trace checks: wrong 64-hex, output.md hash substitution, "a  b" vs "a b", legacy row
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "scripts").mkdir()
            (root / "scripts" / "x.py").write_text("S = 'a  b'\n", encoding="utf-8")
            rdir = root / "out" / "x"
            rdir.mkdir(parents=True)
            payload = {"status": "DONE", "val": 1}
            (rdir / "result.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
            (rdir / "output.md").write_text("# Summary\n", encoding="utf-8")
            import hashlib as _hl
            out_md_sha = _hl.sha256((rdir / "output.md").read_bytes()).hexdigest()
            raw_json_bytes_sha = _hl.sha256((rdir / "result.json").read_bytes()).hexdigest()
            good_sha = progress.result_digest(payload)
            bad_sha = "f" * 64
            idx = root / "trace.jsonl"
            spec = {
                "worker": "wx",
                "access": "read-only",
                "goal": 'Check literal "a  b" in scripts/x.py',
                "context": "Inspect scripts/x.py",
                "acceptance": ["ok"],
                "allowed_paths": ["scripts/x.py"],
            }
            # 1) Wrong 64-hex, output.md sha, or pretty-printed raw file sha != canonical result.json digest -> REVERIFY_REQUIRED
            for idx_name, wrong_sha in (("t_bad", bad_sha), ("t_md", out_md_sha), ("t_raw", raw_json_bytes_sha)):
                p_idx = root / f"{idx_name}.jsonl"
                tri.record_verified_pass(
                    repo_root=root,
                    run_id=f"20261206-130000-{idx_name}-111111",
                    spec=spec,
                    job={"stage": "PASS", "resultDir": "out/x", "resultSha256": wrong_sha},
                    index_path=p_idx,
                )
                self.assertEqual(tri.lookup_reusable_trace(spec, root, index_path=p_idx)["classification"], "REVERIFY_REQUIRED")

            # 2) Valid 64-hex resultSha256 -> DIRECT_REUSE, while "a b" (single space) -> CONDITIONAL_REUSE
            idx2 = root / "trace2.jsonl"
            tri.record_verified_pass(
                repo_root=root,
                run_id="20261206-130001-good-222222",
                spec=spec,
                job={"stage": "PASS", "resultDir": "out/x", "resultSha256": good_sha},
                index_path=idx2,
            )
            self.assertEqual(tri.lookup_reusable_trace(spec, root, index_path=idx2)["classification"], "DIRECT_REUSE")
            one_space_spec = {**spec, "goal": 'Check literal "a b" in scripts/x.py'}
            self.assertEqual(
                tri.lookup_reusable_trace(one_space_spec, root, index_path=idx2)["classification"], "CONDITIONAL_REUSE"
            )

            # 3) Legacy row missing contextSha256/resultArtifactsSha256 -> CONDITIONAL_REUSE (never DIRECT_REUSE)
            rec_doc = json.loads(idx2.read_text(encoding="utf-8").strip())
            rec_doc.pop("contextSha256", None)
            rec_doc.pop("resultArtifactsSha256", None)
            idx3 = root / "trace3.jsonl"
            idx3.write_text(json.dumps(rec_doc) + "\n", encoding="utf-8")
            self.assertEqual(
                tri.lookup_reusable_trace(spec, root, index_path=idx3)["classification"], "CONDITIONAL_REUSE"
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
