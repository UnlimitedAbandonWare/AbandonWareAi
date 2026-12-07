"""agent_preflight signals packet tests; temp fixtures only, no secrets."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import contextlib
import io
import os
from datetime import datetime, timedelta, timezone
import uuid


SCRIPT = Path(__file__).with_name("agent_preflight.py")
SPEC = importlib.util.spec_from_file_location("agent_preflight", SCRIPT) if SCRIPT.exists() else None
AP = importlib.util.module_from_spec(SPEC) if SPEC else None
if SPEC:
    SPEC.loader.exec_module(AP)


def write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def make_task(root, task_id, agent, events=None):
    base = root / "data" / "agent-handoff" / "codex-autonomy" / task_id
    write_json(base / "journal.json", {
        "schemaVersion": "awx.work_journal.v1", "taskId": task_id,
        "agent": agent, "purpose": "synthetic purpose", "status": "in_progress",
        "events": events or []})
    return base


def journal_task(task_id, agent):
    return {"taskId": task_id, "agent": agent, "status": "in_progress",
            "result": None, "startedAtUtc": "2026-09-26T00:00:00+00:00",
            "updatedAtUtc": "2026-09-26T00:01:00+00:00", "eventCount": 1,
            "scopeCount": 2, "purpose": "x" * 400}


class BoundedReadOnlyTest(unittest.TestCase):
    def test_observation_retains_protection_and_lease_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('scripts/behavior_ratchet.py', 'configs/behavior-ratchet.json',
                         'scripts/envboot/doctor.py', 'scripts/agent_work_guard.py',
                         'scripts/embed_provider_order_guard.py',
                         '__patch_drop__/source_edit_session.ps1', '.codex/hooks.json'):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('{}', encoding='utf-8')
            clock, calls = [0.0], []

            def probe(argv, cwd, timeout=30):
                calls.append((argv, timeout))
                clock[0] += timeout
                return {'status': 'ok', 'result': {'sourceLeaseBlockingCount': 100,
                        'sourceLeases': [{'topic': 'fixture', 'targets': ['path'] * 10,
                                          'purpose': 'private task prose'}] * 100}}

            with patch.object(AP, 'run_json', side_effect=probe), \
                    patch('time.monotonic', side_effect=lambda: clock[0]):
                out = AP.collect(root, offline_readonly=True, probe_budget_seconds=15)
            self.assertLessEqual(sum(timeout for _, timeout in calls), 15)
            self.assertTrue(all(0 < timeout <= 3 for _, timeout in calls))
            self.assertEqual(calls[0][0][-4:], ['status', '--recent-registry', '--root', str(root)])
            self.assertEqual(calls[1][0][-3:], ['list', '--active', '--recent-journals'])
            self.assertNotIn('journals', out['signals']['peerJournals'])
            self.assertNotIn('recentSignals', out['signals']['peerJournals'])
            self.assertFalse(any('start' in argv or 'check' in argv for argv, _ in calls))
            self.assertEqual(out['leaseGuidance']['blockingCount']['value'], 100)
            leases = out['leases']['result']
            self.assertEqual(len(leases['sourceLeases']), 5)
            self.assertEqual(leases['sourceLeasesTotalCount'], 100)
            self.assertTrue(leases['sourceLeasesTruncated'])
            self.assertEqual(leases['sourceLeases'][0]['targetsTotalCount'], 10)
            self.assertNotIn('private task prose', json.dumps(out))
            self.assertIsNotNone(out['protections']['codexHook']['sha256'])
            for key in ('behaviorRatchet', 'envboot'):
                self.assertEqual(out[key]['status'], 'skipped')
                self.assertEqual(out[key]['reason'], 'bounded-readonly-observation')

    def test_exhausted_budget_does_not_launch_more_probes_or_claim_lease_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lease = root / '__patch_drop__/source_edit_session.ps1'
            lease.parent.mkdir()
            lease.write_text('', encoding='utf-8')
            clock = [0.0]

            def timeout_probe(argv, cwd, timeout=30):
                clock[0] += timeout
                return {'status': 'unavailable', 'reason': 'TimeoutExpired'}

            with patch.object(AP, 'run_json', side_effect=timeout_probe) as run, \
                    patch('time.monotonic', side_effect=lambda: clock[0]):
                out = AP.collect(root, offline_readonly=True, probe_budget_seconds=1)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(out['leases']['reason'], 'probe-budget-exhausted')
            self.assertIsNone(out['leaseGuidance']['blockingCount']['value'])
            self.assertIn('protections', out)

    def test_recent_registry_sample_reports_coverage_without_changing_full_order(self):
        from scripts.awx_device_bus import registry_status

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = root / 'data' / 'device-resources' / 'registry' / 'desktop'
            now = datetime.now(timezone.utc)

            def receipt(age_seconds, file_age_seconds):
                record = registry / (str(uuid.uuid4()) + '.json')
                write_json(record, {
                    'schemaVersion': 'awx.device-capabilities.v1', 'device': 'desktop',
                    'timestamp': (now - timedelta(seconds=age_seconds)).isoformat(),
                    'ttlSeconds': 300, 'privateField': 'must-not-leave-registry',
                })
                mtime = now.timestamp() - file_age_seconds
                os.utime(record, (mtime, mtime))
                return record

            sampled = receipt(20, 2)
            exact = receipt(5, 100)
            receipt(-30, 1)
            result = registry_status(root, recent_limit=2)

            device = result['devices']['desktop']
            self.assertEqual(device['freshness'], 'fresh')
            self.assertTrue(device['registryRef'].endswith(sampled.name))
            self.assertEqual(device['coverage'], 'recent_sample')
            self.assertNotIn('privateField', json.dumps(result))
            self.assertTrue(registry_status(root)['devices']['desktop']['registryRef'].endswith(exact.name))


class StartupTest(unittest.TestCase):
    def test_import_defers_process_hash_and_cli_modules(self):
        import subprocess
        import sys

        code = (
            "import importlib.util, sys\n"
            "before = set(sys.modules)\n"
            f"spec = importlib.util.spec_from_file_location('startup_preflight', {str(SCRIPT)!r})\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "eager = (set(sys.modules) - before) & {'subprocess', 'hashlib', 'argparse'}\n"
            "assert not eager, sorted(eager)\n"
        )
        proc = subprocess.run([sys.executable, "-B", "-c", code],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class PreflightSignalsTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(AP, "agent_preflight helper is not implemented")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_release_requests_task_and_fallback_dirs(self):
        mine = make_task(self.root, "task-mine-1", "devin-desktop")
        mine.joinpath("LEASE_RELEASE_REQUEST.md").write_text(
            "# LEASE_RELEASE_REQUEST\nsecret-body-marker\n", encoding="utf-8")
        other = make_task(self.root, "task-owner-b", "codex")
        other.joinpath("LEASE_RELEASE_REQUEST.md").write_text(
            "# LEASE_RELEASE_REQUEST\n", encoding="utf-8")
        fb = self.root / "data" / "agent-handoff" / "change-plane" / "release-requests"
        fb.mkdir(parents=True)
        fb.joinpath("cf-0123456789abcdef-task-owner-b.md").write_text(
            "# LEASE_RELEASE_REQUEST\n", encoding="utf-8")
        field = AP.release_requests(self.root, agent="devin-desktop")
        self.assertEqual(field["count"], 3)
        self.assertEqual(field["addressedToAgent"], 1)
        by_path = {e["path"]: e for e in field["requests"]}
        mine_e = by_path[
            "data/agent-handoff/codex-autonomy/task-mine-1/LEASE_RELEASE_REQUEST.md"]
        self.assertFalse(mine_e["fallback"])
        self.assertEqual(mine_e["ownerAgent"], "devin-desktop")
        fb_e = by_path[
            "data/agent-handoff/change-plane/release-requests/"
            "cf-0123456789abcdef-task-owner-b.md"]
        self.assertTrue(fb_e["fallback"])
        self.assertEqual(fb_e["ownerAgent"], "codex")

    def test_release_request_bodies_never_copied(self):
        mine = make_task(self.root, "task-mine-1", "devin-desktop")
        mine.joinpath("LEASE_RELEASE_REQUEST.md").write_text(
            "# LEASE_RELEASE_REQUEST\nbody-marker-must-not-appear\n",
            encoding="utf-8")
        field = AP.release_requests(self.root)
        self.assertNotIn("body-marker-must-not-appear",
                         json.dumps(field, ensure_ascii=True))

    def test_peer_journals_summary_and_recent_signals(self):
        make_task(self.root, "task-a", "grok", events=[
            {"at": "t1", "kind": "info", "text": "ordinary note", "refs": []},
            {"at": "t2", "kind": "lease_conflict",
             "text": "conflict on x.java " + "y" * 300, "refs": []},
            {"at": "t3", "kind": "verify", "text": "AUTO: lease reclaimed",
             "refs": []}])
        make_task(self.root, "task-b", "codex")
        journals = {"status": "ok", "result": {"tasks": [
            journal_task("task-a", "grok"), journal_task("task-b", "codex"),
            journal_task("task-mine", "devin-desktop")]}}
        field = AP.peer_journals(self.root, journals, agent="devin-desktop")
        self.assertEqual(field["activeCount"], 3)
        self.assertEqual(field["ownActiveCount"], 1)
        self.assertEqual(field["peerActiveCount"], 2)
        self.assertTrue(all(len(r["purpose"]) <= 120 for r in field["journals"]))
        kinds = [s["kind"] for s in field["recentSignals"]]
        self.assertIn("lease_conflict", kinds)
        self.assertIn("verify", kinds)  # AUTO: prefix text qualifies
        self.assertNotIn("info", kinds)
        for s in field["recentSignals"]:
            self.assertLessEqual(len(s["text"]), 160)

    def test_peer_journals_skips_unreadable_and_traversal(self):
        bad = self.root / "data" / "agent-handoff" / "codex-autonomy" / "..x"
        bad.mkdir(parents=True)
        journals = {"status": "ok", "result": {"tasks": [
            journal_task("../escape", "grok"), journal_task("a b", "codex")]}}
        field = AP.peer_journals(self.root, journals)
        self.assertEqual(field["activeCount"], 2)
        self.assertEqual(field["recentSignals"], [])

    def test_signals_field_keys(self):
        field = AP.signals_field(self.root, "python", None, {})
        self.assertEqual(field["schemaVersion"], "awx.agent-preflight.signals.v1")
        for key in ("inbox", "releaseRequests", "peerJournals", "goalSwitch"):
            self.assertIn(key, field)
        self.assertEqual(field["goalSwitch"]["status"], "skipped")
        # bus script absent under the temp root -> subprocess rc!=0 -> "error"
        self.assertEqual(field["inbox"]["status"], "error")

    def test_goal_switch_requires_agent(self):
        self.assertEqual(AP.goal_switch_field(self.root, "python", None)["status"],
                         "skipped")

    def test_goal_switch_probe_always_passes_no_auto_reap(self):
        captured = []

        def fake_probe(argv, cwd, timeout=30):
            captured.append(list(argv))
            return {"status": "ok", "exitCode": 0, "result": {"allowedOpen": True, "switchRequired": False}}

        res = AP.goal_switch_field(self.root, "python", "agy", probe=fake_probe, skip_lease_scan=True)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(captured), 1)
        self.assertIn("--no-auto-reap", captured[0])
        self.assertIn("--skip-lease-scan", captured[0])

    def test_main_smoke_collect_missing_root_surfaces(self):
        out = AP.collect(self.root, agent=None)
        self.assertEqual(out["schemaVersion"], "awx.agent-preflight.v1")
        self.assertIn("signals", out)
        self.assertIn("releaseRequests", out["signals"])

    def test_envboot_missing_is_advisory(self):
        out = AP.collect(self.root)
        self.assertEqual(out['envboot']['mode'], 'WARN')
        self.assertEqual(out['envboot']['status'], 'unavailable')

    def test_envboot_failure_keeps_fresh_evidence_and_preflight_exit_zero(self):
        doctor = self.root / 'scripts/envboot/doctor.py'
        doctor.parent.mkdir(parents=True)
        doctor.write_text("import json, sys\nprint(json.dumps({'status':'FAIL','counts':{'BLOCKER':1}}))\nsys.exit(1)\n", encoding='utf-8')
        out = AP.collect(self.root)
        self.assertEqual(out['envboot']['mode'], 'WARN')
        self.assertEqual(out['envboot']['exitCode'], 1)
        self.assertEqual(out['envboot']['result']['status'], 'FAIL')
        with patch.object(AP, 'collect', return_value=out), contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(AP.main(['--root', str(self.root)]), 0)
        self.assertEqual(json.loads(printed.getvalue())['envboot']['result']['counts']['BLOCKER'], 1)


if __name__ == "__main__":
    unittest.main()
