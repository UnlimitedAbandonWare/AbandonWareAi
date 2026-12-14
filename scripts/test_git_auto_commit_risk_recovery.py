#!/usr/bin/env python3
"""End-to-end verification of the 8 conditional auto-commit, backup, recovery, and router scenarios."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import awx_auto_trigger_engine as auto_trigger  # noqa: E402
import demo1_vibe_skill_router as skill_router  # noqa: E402
import dot_tool_pick as picker  # noqa: E402
from git_auto_commit_policy import git_text, postimages, tool_json  # noqa: E402
import git_auto_commit_risk as risk_engine  # noqa: E402
from test_git_auto_commit_orchestrator import FAIL, PASS, make_repo, require_git, seed, write  # noqa: E402
from test_git_autocommit_e2e_matrix import install_foreign_lease  # noqa: E402
import work_journal  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


def run_risk(repo: Path, *paths: str, task: str = "task-risk", agent: str = "agy-test",
             purpose: str = "Verify risk-aware commit", verify: str | None = PASS, more: tuple = ()) -> tuple[int, dict]:
    argv = ["run", "--repo", str(repo), "--task-id", task, "--agent", agent, "--purpose", purpose, "--json"]
    for p in paths:
        argv.extend(("--path", p))
    if verify:
        argv.extend(("--verify-cmd", verify.replace("python", f'"{Path(sys.executable).as_posix()}"', 1)))
    argv.extend(more)
    return tool_json(repo, "git_auto_commit_risk.py", argv, 120)


class CommitBoundaryTest(unittest.TestCase):
    def test_helper_must_not_clear_a_replacement_lock(self):
        args = SimpleNamespace(task_id="interrupted-task", agent="codex")
        with patch.object(risk_engine, "tool_json", return_value=(0, {"outcome": "noop"})) as call:
            risk_engine._commit_with_metadata(REPO_ROOT, args, ["scripts/helper.py"], "test", {}, [], {})
        self.assertIn("--no-stale-lock-clear", call.call_args.args[2])

    def test_perf_requires_baseline_and_all_guardrails(self):
        images = {"scripts/experiment.py": "a" * 64}
        base = dict(accuracy=0.9, regressionFailures=0, latencyP95Ms=100, costUnits=1, elapsedMs=10)
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder).resolve()
            receipt = repo / "perf.json"
            for missing in ("baselineRef", "accuracy", "regressionFailures", "latencyP95Ms", "costUnits"):
                with self.subTest(missing=missing):
                    metrics = {k: v for k, v in base.items() if k != missing}
                    doc = dict(candidatePostimages=images, baseline=metrics, candidate=dict(metrics, elapsedMs=9))
                    if missing != "baselineRef":
                        doc["baselineRef"] = "b" * 40
                    receipt.write_text(json.dumps(doc), encoding="utf-8")
                    with self.assertRaises(risk_engine.CycleError):
                        risk_engine.validate_perf_receipt(repo, receipt, images)

    def test_perf_rejects_incomparable_measurements(self):
        images = {"scripts/experiment.py": "a" * 64}
        base = dict(accuracy=0.9, regressionFailures=0, latencyP95Ms=100, costUnits=1)
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder).resolve()
            receipt = repo / "perf.json"
            for field in ("workload", "environment", "sampleCount", "units", "boolean-count"):
                with self.subTest(field=field):
                    doc = dict(candidatePostimages=images, baselineRef="b" * 40,
                               baseline={**base, field: 17}, candidate={**base, "accuracy": 0.95, field: 18})
                    if field == "boolean-count":
                        doc["baseline"]["sampleCount"] = True
                        doc["candidate"]["sampleCount"] = 1
                    receipt.write_text(json.dumps(doc), encoding="utf-8")
                    with self.assertRaisesRegex(risk_engine.CycleError, "perf-receipt-incomparable"):
                        risk_engine.validate_perf_receipt(repo, receipt, images)


class RiskAutoCommitAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = make_repo(Path(self.tmp.name) / "repo", "codex/test-risk-cycle")

    def test_01_low_risk_verified_auto_commit_and_dedupe(self) -> None:
        src, tst = "scripts/helper_fix.py", "scripts/test_helper_fix.py"
        write(self.repo, src, "ANSWER = 42\n")
        write(self.repo, tst, "from helper_fix import ANSWER\nassert ANSWER == 42\n")
        code, res = run_risk(self.repo, src, tst, verify=None, more=("--auto-verify",))
        self.assertEqual((code, res["outcome"]), (0, "committed"), res)
        self.assertEqual(res["risk"]["riskTier"], "low_risk_verified")
        sha = res["committed"]
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), sha)
        body = git_text(self.repo, "log", "-1", "--format=%B")
        for token in ("Reason:", "Verify:", "Constraint:", "risk=low_risk_verified", "Task-Id: task-risk"):
            self.assertIn(token, body)
        # Re-invoking on the same clean state creates zero empty/duplicate commits
        code2, res2 = run_risk(self.repo, src, tst, verify=None, more=("--auto-verify",))
        self.assertEqual((code2, res2["outcome"], res2["committed"]), (0, "noop", None))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), sha)

    def test_02_high_risk_requires_and_records_pre_backup(self) -> None:
        core = "main/java/com/example/lms/service/rag/SearchDecisionService.java"
        write(self.repo, core, "class SearchDecisionService { int k = 3; }\n")
        base_sha = seed(self.repo, [core])
        write(self.repo, core, "class SearchDecisionService { int k = 5; }\n")
        # Without pre-backup, high-risk commit is conservatively blocked
        code_blk, blk = run_risk(self.repo, core, task="high-no-backup")
        self.assertEqual((code_blk, blk["deferred"], blk["committed"]), (2, "high-risk-pre-backup-required", None))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), base_sha)
        # Restore baseline, take pre-modification recovery snapshot, then apply & verify
        write(self.repo, core, "class SearchDecisionService { int k = 3; }\n")
        idx_before = (self.repo / ".git/index").read_bytes()
        code_pre, pre = run_risk(self.repo, core, task="high-with-backup", verify=None,
                                 more=("--transition", "pre_high_risk_backup"))
        self.assertEqual((code_pre, pre["outcome"]), (0, "backed_up"), pre)
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), base_sha)
        self.assertEqual((self.repo / ".git/index").read_bytes(), idx_before)
        write(self.repo, core, "class SearchDecisionService { int k = 5; }\n")
        code_ok, ok = run_risk(self.repo, core, task="high-with-backup")
        self.assertEqual((code_ok, ok["outcome"]), (0, "committed"), ok)
        self.assertIn("recovery=refs/agent-snapshots/agy-test/high-with-backup/pre",
                      git_text(self.repo, "log", "-1", "--format=%B"))

    def test_03_verification_failure_blocks_commit_and_non_blocking_mode(self) -> None:
        target = "scripts/broken_patch.py"
        write(self.repo, target, "ok = True\n")
        base_sha = seed(self.repo, [target])
        write(self.repo, target, "ok = False\n")
        code, fail = run_risk(self.repo, target, verify=FAIL)
        self.assertEqual((code, fail["deferred"], fail["committed"]), (2, "verification-failed", None))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), base_sha)
        # --non-blocking keeps exit=0 so normal dev pipelines continue without hiding failure metadata
        code_nb, nb = run_risk(self.repo, target, verify=FAIL, more=("--non-blocking",))
        self.assertEqual((code_nb, nb["outcome"], nb["deferred"], nb["nonBlocking"], nb["deferredExit"]),
                         (0, "deferred", "verification-failed", True, 2))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), base_sha)

    def test_04_transient_logs_and_temp_artifacts_never_commit(self) -> None:
        base_file = "scripts/base.py"
        write(self.repo, base_file, "x = 1\n")
        base_sha = seed(self.repo, [base_file])
        for noise in ("var/runtime.log", "logs/trace.log", "scratch/note.md", "scripts/debug.tmp"):
            write(self.repo, noise, "ephemeral log line\n")
        code, res = run_risk(self.repo, "var/runtime.log", "logs/trace.log", "scratch/note.md", "scripts/debug.tmp")
        self.assertEqual((code, res["outcome"], res["statusClass"], res["committed"]),
                         (0, "noop", "transient_skipped", None))
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), base_sha)
        # Mixed submission strips transient log and commits only verified owned source
        write(self.repo, "scripts/real_fix.py", "y = 2\n")
        code_m, mix = run_risk(self.repo, "scripts/real_fix.py", "logs/trace.log")
        self.assertEqual((code_m, mix["outcome"], mix["paths"], mix["transientSkippedPaths"]),
                         (0, "committed", ["scripts/real_fix.py"], ["logs/trace.log"]))
        committed_tree = git_text(self.repo, "ls-tree", "-r", "--name-only", mix["committed"]).splitlines()
        self.assertNotIn("logs/trace.log", committed_tree)

    def test_05_preserves_foreign_uncommitted_staging_leases_and_heals_stale_lock(self) -> None:
        foreign_staged = "scripts/foreign_staged.py"
        foreign_dirty = "scripts/foreign_dirty.py"
        foreign_leased = "scripts/foreign_leased.py"
        owned = "scripts/owned_clean.py"
        for p in (foreign_staged, foreign_dirty):
            write(self.repo, p, "v = 0\n")
        seed(self.repo, [foreign_staged, foreign_dirty])
        write(self.repo, foreign_staged, "v = 1  # staged by user\n")
        require_git(self.repo, "add", "--", foreign_staged)
        staged_entry_before = require_git(self.repo, "ls-files", "--stage", "-z", "--", foreign_staged)
        write(self.repo, foreign_staged, "v = 2  # unstaged user edit on top\n")
        write(self.repo, foreign_dirty, "v = 99  # peer uncommitted work\n")
        write(self.repo, foreign_leased, "leased = True\n")
        install_foreign_lease(self.repo, foreign_leased)
        code_l, leased_res = run_risk(self.repo, foreign_leased)
        self.assertEqual((code_l, leased_res["deferred"]), (2, "foreign-lease-or-claim"))
        # Plant a >7h old 0-byte stale index.lock (reproducing 2026-12-13 daily deferral)
        lock = self.repo / ".git/index.lock"
        lock.write_bytes(b"")
        stale_ts = time.time() - 8 * 3600
        os.utime(lock, (stale_ts, stale_ts))
        write(self.repo, owned, "owned_ok = 1\n")
        code_ok, ok = run_risk(self.repo, owned)
        self.assertEqual((code_ok, ok["outcome"]), (0, "committed"), ok)
        self.assertIn(ok["staleLockRecovery"]["action"], ("cleared", "moved"))
        self.assertEqual(require_git(self.repo, "ls-files", "--stage", "-z", "--", foreign_staged), staged_entry_before)
        self.assertEqual((self.repo / foreign_staged).read_text(encoding="utf-8"), "v = 2  # unstaged user edit on top\n")
        self.assertEqual((self.repo / foreign_dirty).read_text(encoding="utf-8"), "v = 99  # peer uncommitted work\n")

    def test_06_interrupted_agent_checkpoint_and_journal_resume_with_experience(self) -> None:
        path = "scripts/resumable_worker.py"
        tst = "scripts/test_resumable_worker.py"
        write(self.repo, path, "STEP = 1\n")
        base_sha = seed(self.repo, [path])
        work_journal.open_journal(self.repo, "resume-429", "agy-test", "Resumable feature across 429 stop", [path, tst])
        work_journal.add_note(
            self.repo, "resume-429", "plan",
            "INTENT: Preserve partial state in shadow refs on 429\n"
            "PATTERN: Isolate pre/post refs from branch HEAD\n"
            "PITFALL: Never commit unverified mid-flight edits\n"
            "FOLLOWUP: Run focused unit test after quota reset",
            [path],
        )
        write(self.repo, path, "STEP = 2  # mid-flight partial work\n")
        # Simulate 429 / session interruption: save shadow post checkpoint without advancing HEAD
        code_cp, cp = run_risk(self.repo, path, task="resume-429", verify=None,
                               more=("--transition", "interruption_checkpoint"))
        self.assertEqual((code_cp, cp["outcome"]), (0, "checkpointed"), cp)
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), base_sha)
        self.assertTrue(git_text(self.repo, "rev-parse", "--verify", "refs/agent-snapshots/agy-test/resume-429/post"))
        # Resume in next session, add test, and close journal with --auto-commit
        write(self.repo, tst, "from resumable_worker import STEP\nassert STEP == 2\n")
        code_cl, closed = tool_json(
            self.repo, "work_journal.py",
            ["close", "--root", str(self.repo), "--task", "resume-429", "--result", "verified",
             "--summary", "Resumed from shadow checkpoint and verified", "--no-status-doc", "--auto-commit"],
            120,
        )
        self.assertEqual((code_cl, closed["autoCommit"]["outcome"]), (0, "committed"), closed)
        commit_body = git_text(self.repo, "log", "-1", "--format=%B")
        for trailer in ("Decision: Preserve partial state in shadow refs on 429",
                        "Pattern: Isolate pre/post refs from branch HEAD",
                        "Failed-Approach: Never commit unverified mid-flight edits",
                        "Follow-Up: Run focused unit test after quota reset"):
            self.assertIn(trailer, commit_body)

    def test_07_experimental_perf_regression_blocks_and_selectively_rolls_back(self) -> None:
        algo = "scripts/bench_rerank_exp.py"
        extra_new = "scripts/exp_scratch_helper.py"
        peer = "scripts/peer_unrelated.py"
        write(self.repo, algo, "WEIGHT = 1.0  # verified baseline\n")
        write(self.repo, peer, "PEER = 'baseline'\n")
        base_sha = seed(self.repo, [algo, peer])
        # Pre-experiment recovery point captures algo (existing) and extra_new (pre-absent)
        code_pre, _ = run_risk(self.repo, algo, extra_new, task="perf-exp-1", verify=None,
                               more=("--transition", "pre_high_risk_backup"))
        self.assertEqual(code_pre, 0)
        # Peer makes concurrent dirty edit and stages another file
        write(self.repo, peer, "PEER = 'concurrent-peer-edit'\n")
        # Experiment modifies algo and creates extra_new, but regresses accuracy (0.95 -> 0.81) despite faster p95
        write(self.repo, algo, "WEIGHT = 0.2  # fast but inaccurate\n")
        write(self.repo, extra_new, "TEMP_HELPER = True\n")
        imgs = postimages(self.repo, [algo, extra_new])
        bad_perf = "var/perf-bad.json"
        write(self.repo, bad_perf, json.dumps({
            "baselineRef": base_sha, "candidatePostimages": imgs,
            "baseline": {"accuracy": 0.95, "regressionFailures": 0, "latencyP95Ms": 120.0, "costUnits": 1.0},
            "candidate": {"accuracy": 0.81, "regressionFailures": 0, "latencyP95Ms": 75.0, "costUnits": 0.9},
        }))
        code_reg, reg = run_risk(
            self.repo, algo, extra_new, task="perf-exp-1",
            more=("--transition", "verified_perf_gain", "--perf-receipt", bad_perf, "--rollback-on-verify-fail"),
        )
        self.assertEqual((code_reg, reg["deferred"], reg["committed"]), (2, "perf-regression-accuracy", None))
        self.assertEqual(reg["rollback"]["outcome"], "rolled_back")
        self.assertEqual((self.repo / algo).read_text(encoding="utf-8"), "WEIGHT = 1.0  # verified baseline\n")
        self.assertFalse((self.repo / extra_new).exists())
        self.assertEqual((self.repo / peer).read_text(encoding="utf-8"), "PEER = 'concurrent-peer-edit'\n")
        self.assertEqual(git_text(self.repo, "rev-parse", "HEAD"), base_sha)
        # Now apply a genuinely improved candidate and verify measured commit succeeds
        write(self.repo, algo, "WEIGHT = 1.15  # calibrated improvement\n")
        good_imgs = postimages(self.repo, [algo])
        good_perf = "var/perf-good.json"
        write(self.repo, good_perf, json.dumps({
            "baselineRef": base_sha, "candidatePostimages": good_imgs,
            "baseline": {"accuracy": 0.95, "regressionFailures": 0, "latencyP95Ms": 120.0, "costUnits": 1.0},
            "candidate": {"accuracy": 0.965, "regressionFailures": 0, "latencyP95Ms": 92.0, "costUnits": 0.95},
        }))
        code_win, win = run_risk(self.repo, algo, task="perf-exp-1",
                                 more=("--transition", "verified_perf_gain", "--perf-receipt", good_perf))
        self.assertEqual((code_win, win["outcome"]), (0, "committed"), win)
        self.assertIn("Metric-Delta: accuracy:0.95->0.965", git_text(self.repo, "log", "-1", "--format=%B"))

    def test_08_plugin_skill_router_non_regression_and_overhead_budget(self) -> None:
        # 1) dot_tool_pick routing for risk-aware auto-commit AND classic local commit
        for ask in ("위험도 기반 자동 커밋", "지능형 자동 커밋", "conditional auto-commit", "git_auto_commit_risk"):
            picked = picker.pick(REPO_ROOT, ask)
            self.assertEqual(picked["intent"], "conditional-auto-commit", ask)
            self.assertEqual(picked["skill"]["name"], "demo1-conditional-auto-commit", ask)
            self.assertTrue(picked["verifiedExisting"], ask)
        self.assertEqual(picker.pick(REPO_ROOT, "git commit")["intent"], "conditional-commit")
        # 2) skills-intent-index.yaml resolution
        idx = skill_router.load_index(REPO_ROOT, skill_router.DEFAULT_INDEX)
        routed = skill_router.resolve(idx, "위험도 기반 조건부 자동 커밋 및 백업 복구", root=str(REPO_ROOT))
        self.assertEqual(routed["intent"], "conditional-auto-commit")
        self.assertEqual(routed["primary"], "demo1-conditional-auto-commit")
        # 3) awx_auto_trigger_engine routing
        trig = auto_trigger.evaluate_trigger("조건부 자동 커밋 및 pre_high_risk_backup 점검", root=REPO_ROOT, client="agy")
        self.assertIn("conditional_auto_commit", trig["scenarios"])
        self.assertEqual(trig["primarySkill"], "demo1-conditional-auto-commit")
        # 4) Pure-Python 40-path risk classification p95 latency < 50ms budget
        sample_paths = [
            "main/java/com/example/lms/service/rag/SearchDecisionService.java",
            "main/java/com/example/lms/api/ChatApiController.java",
            "scripts/bench_rerank.py",
            ".agents/skills/demo1-conditional-auto-commit/SKILL.md",
            *[f"scripts/helper_{i:02d}.py" for i in range(36)],
        ]
        samples_ms = []
        for _ in range(25):
            t0 = time.perf_counter()
            decision = risk_engine.evaluate_risk(sample_paths, has_pre_backup=True)
            samples_ms.append((time.perf_counter() - t0) * 1000.0)
        samples_ms.sort()
        p95_ms = samples_ms[int(len(samples_ms) * 0.95)]
        self.assertEqual(decision["riskTier"], "high_risk_core")
        self.assertLess(p95_ms, 50.0, f"Risk classification p95={p95_ms:.3f}ms exceeded 50ms budget")

    def test_09_sol5_adversarial_counterexamples_hardened(self) -> None:
        # (a) Mixed medium + experimental still requires pre-backup
        mixed = risk_engine.evaluate_risk(["scripts/dot_tool_pick.py", "scripts/bench_probe.py"])
        self.assertEqual((mixed["riskTier"], mixed["requiresPreBackup"], mixed["holdReason"]),
                         ("medium_risk_integration", True, "high-risk-pre-backup-required"))
        # (b) Embedded secret is blocked BEFORE ensure_recovery_point writes any blob to .git/objects
        sec_path = "scripts/has_secret.py"
        tok = "gh" + "p_" + "Z" * 24
        write(self.repo, sec_path, f"TOKEN = '{tok}'\n")
        objs_before = sum(1 for _ in (self.repo / ".git/objects").rglob("*") if _.is_file())
        code_sec, res_sec = run_risk(self.repo, sec_path, task="sec-snap", verify=None,
                                     more=("--transition", "pre_high_risk_backup"))
        objs_after = sum(1 for _ in (self.repo / ".git/objects").rglob("*") if _.is_file())
        self.assertEqual((code_sec, res_sec["deferred"], objs_before), (2, "secret-scan-blocked", objs_after))
        (self.repo / sec_path).unlink()
        # (c) Post-edit snapshot cannot fake a pre-edit baseline
        core = "main/java/com/example/lms/service/rag/DynamicRagRoutePolicy.java"
        write(self.repo, core, "class DynamicRagRoutePolicy { int v = 1; }\n")
        base_sha = seed(self.repo, [core])
        write(self.repo, core, "class DynamicRagRoutePolicy { int v = 2; }\n")
        run_risk(self.repo, core, task="fake-pre", verify=None, more=("--transition", "pre_high_risk_backup"))
        code_fake, res_fake = run_risk(self.repo, core, task="fake-pre")
        self.assertEqual((code_fake, res_fake["deferred"]), (2, "high-risk-pre-backup-required"))
        write(self.repo, core, "class DynamicRagRoutePolicy { int v = 1; }\n")
        # (d) NaN tolerance & partial candidatePostimages in --perf-receipt are rejected
        exp1, exp2 = "scripts/bench_a.py", "scripts/bench_b.py"
        for p in (exp1, exp2):
            write(self.repo, p, "X = 1\n")
        seed(self.repo, [exp1, exp2])
        run_risk(self.repo, exp1, exp2, task="nan-test", verify=None, more=("--transition", "pre_high_risk_backup"))
        for p in (exp1, exp2):
            write(self.repo, p, "X = 2\n")
        imgs = postimages(self.repo, [exp1, exp2])
        write(self.repo, "var/perf-partial.json", json.dumps({
            "baselineRef": base_sha, "candidatePostimages": {exp1: imgs[exp1]},
            "baseline": {"accuracy": 0.9, "latencyP95Ms": 100.0}, "candidate": {"accuracy": 0.95, "latencyP95Ms": 80.0},
        }))
        c_part, r_part = run_risk(self.repo, exp1, exp2, task="nan-test",
                                  more=("--transition", "verified_perf_gain", "--perf-receipt", "var/perf-partial.json"))
        self.assertEqual((c_part, r_part["deferred"]), (2, "perf-receipt-postimage-mismatch"))
        write(self.repo, "var/perf-nan.json", '{"baselineRef":"' + base_sha + '","candidatePostimages":'
              + json.dumps(imgs) + ',"tolerances":{"accuracyMaxDrop":"NaN"},'
              + '"baseline":{"accuracy":0.95,"latencyP95Ms":100.0},"candidate":{"accuracy":0.50,"latencyP95Ms":80.0}}')
        c_nan, r_nan = run_risk(self.repo, exp1, exp2, task="nan-test",
                                more=("--transition", "verified_perf_gain", "--perf-receipt", "var/perf-nan.json"))
        self.assertEqual((c_nan, r_nan["deferred"]), (2, "perf-receipt-invalid-tolerance"))
        # (e) Non-empty Python marker index.lock is preserved, never stolen
        lock = self.repo / ".git/index.lock"
        marker = b"conditional-local-git:active-python-owner"
        lock.write_bytes(marker)
        write(self.repo, "scripts/new_low.py", "z = 1\n")
        c_mk, r_mk = run_risk(self.repo, "scripts/new_low.py")
        self.assertEqual((c_mk, r_mk["deferred"], lock.read_bytes()), (2, "index-lock", marker))
        lock.unlink()
        # (f) Cross-branch deduplication allows committing identical delta on a second branch from same base
        base2 = git_text(self.repo, "rev-parse", "HEAD")
        c_b1, r_b1 = run_risk(self.repo, "scripts/new_low.py", task="branch-1")
        self.assertEqual((c_b1, r_b1["outcome"]), (0, "committed"))
        require_git(self.repo, "checkout", "-b", "codex/second-branch", base2)
        write(self.repo, "scripts/new_low.py", "z=1\n")
        c_b2, r_b2 = run_risk(self.repo, "scripts/new_low.py", task="branch-2")
        self.assertEqual((c_b2, r_b2["outcome"]), (0, "committed"))
        self.assertNotEqual(r_b1["committed"], r_b2["committed"])


if __name__ == "__main__":
    unittest.main()
