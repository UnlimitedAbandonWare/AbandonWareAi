"""Quota golden scenarios (DV12 10). Temp-root only."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "codex_lane_quota.py"
PLAN_BASE = "data/agent-handoff/parallel-lanes"
PLAN = "plan-quota001"


class LaneQuotaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="awx-quota-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        d = self.root / PLAN_BASE / PLAN
        d.mkdir(parents=True)
        (d / "plan.json").write_text(json.dumps({
            "schemaVersion": "awx.parallel-lane-plan.v1", "planId": PLAN,
            "goalKey": "goal:X",
            "lanes": [{"laneId": "A", "role": "OWNER", "quota": {}},
                      {"laneId": "B", "role": "OWNER", "quota": {}},
                      {"laneId": "C", "role": "OWNER", "quota": {}},
                      {"laneId": "INT", "role": "INTEGRATOR", "quota": {}}],
            "quotaPolicy": {"chatSmokePlanTotal": 2, "gradleConcurrent": 2}}),
            encoding="utf-8")

    def call(self, *args):
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--root", str(self.root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120)
        line = proc.stdout.strip().splitlines()
        return proc, json.loads(line[-1]) if line else {}

    def test_chat_smoke_plan_cap_refuses_third(self):
        for i in (1, 2):
            proc, row = self.call("consume", "--plan", PLAN, "--lane", "INT",
                                  "--resource", "chat-smoke",
                                  "--request-id", f"req{i}")
            self.assertEqual(proc.returncode, 0, proc.stderr[-200:])
        proc, row = self.call("consume", "--plan", PLAN, "--lane", "INT",
                              "--resource", "chat-smoke",
                              "--request-id", "req3")
        self.assertEqual(proc.returncode, 7)
        self.assertIn("quota-exhausted", row["reason"])
        proc, row = self.call("consume", "--plan", PLAN, "--lane", "INT",
                              "--resource", "chat-smoke",
                              "--request-id", "req1")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(row["dedup"])

    def test_mutex_second_acquire_refused(self):
        proc, first = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                                "--resource", "server-restart",
                                "--owner", "t1")
        self.assertEqual(proc.returncode, 0)
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "server-restart",
                              "--owner", "t2")
        self.assertEqual(proc.returncode, 7)
        proc, row = self.call("release", "--plan", PLAN,
                              "--token", first["token"]["tokenId"])
        self.assertEqual(proc.returncode, 0)
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "server-restart",
                              "--owner", "t2")
        self.assertEqual(proc.returncode, 0)

    def test_gradle_cap_and_build_host_uniqueness(self):
        proc, t1 = self.call("acquire", "--plan", PLAN, "--lane", "A",
                             "--resource", "gradle",
                             "--build-host-id", "codex-lane-a")
        self.assertEqual(proc.returncode, 0)
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "B",
                              "--resource", "gradle",
                              "--build-host-id", "codex-lane-a")
        self.assertEqual(proc.returncode, 7)
        self.assertIn("buildHostId-in-use", row["reason"])
        proc, t2 = self.call("acquire", "--plan", PLAN, "--lane", "B",
                             "--resource", "gradle",
                             "--build-host-id", "codex-lane-b")
        self.assertEqual(proc.returncode, 0)
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "C",
                              "--resource", "gradle",
                              "--build-host-id", "codex-lane-c")
        self.assertEqual(proc.returncode, 7)

    def test_dead_owner_pid_shows_stale_and_reclaims(self):
        # A pid that cannot be alive on this box.
        dead_pid = 4000000
        proc, res = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "ollama-gpu-load",
                              "--owner", "ghost", "--pid", str(dead_pid))
        self.assertEqual(proc.returncode, 0)
        token = res["token"]["tokenId"]
        proc, row = self.call("status", "--plan", PLAN)
        self.assertEqual(proc.returncode, 0)
        states = {t["tokenId"]: t["computedState"] for t in row["tokens"]}
        self.assertEqual(states[token], "stale")
        proc, row = self.call("reclaim", "--plan", PLAN, "--token", token)
        self.assertEqual(proc.returncode, 0)
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "ollama-gpu-load",
                              "--owner", "next")
        self.assertEqual(proc.returncode, 0)

    def test_role_resource_requires_integrator(self):
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "A",
                              "--resource", "project-status-append",
                              "--owner", "t1")
        self.assertEqual(proc.returncode, 7)
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "project-status-append",
                              "--owner", "t1")
        self.assertEqual(proc.returncode, 0)

    def test_heartbeat_extends_ttl(self):
        proc, res = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "server-restart",
                              "--owner", "t1", "--ttl-minutes", "1")
        self.assertEqual(proc.returncode, 0)
        token = res["token"]["tokenId"]
        proc, row = self.call("heartbeat", "--plan", PLAN,
                              "--token", token, "--ttl-minutes", "60")
        self.assertEqual(proc.returncode, 0)
        proc, row = self.call("status", "--plan", PLAN)
        tok = [t for t in row["tokens"] if t["tokenId"] == token][0]
        self.assertEqual(tok["computedState"], "live")

    def test_dead_pid_token_auto_reclaimed_on_next_acquire(self):
        dead_pid = 4000000
        proc, res = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "ollama-gpu-load",
                              "--owner", "ghost", "--pid", str(dead_pid))
        self.assertEqual(proc.returncode, 0)
        token = res["token"]["tokenId"]
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "server-restart",
                              "--owner", "sweeper")
        self.assertEqual(proc.returncode, 0)
        proc, row = self.call("status", "--plan", PLAN)
        states = {t["tokenId"]: t["computedState"] for t in row["tokens"]}
        self.assertEqual(states[token], "reclaimed")
        proc, row = self.call("reclaim", "--plan", PLAN, "--token", token)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(row.get("dedup"))

    def test_double_release_idempotent(self):
        proc, res = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "server-restart",
                              "--owner", "t1")
        self.assertEqual(proc.returncode, 0)
        token = res["token"]["tokenId"]
        for _ in range(2):
            proc, row = self.call("release", "--plan", PLAN,
                                  "--token", token)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(row["state"], "released")
        self.assertTrue(row.get("dedup"))

    def test_orphan_lock_without_pid_reclaimed(self):
        # Crashed writer: lock file exists but never recorded a pid.
        lock = self.root / PLAN_BASE / PLAN / ".quota.lock"
        lock.write_bytes(b"{}")
        old = time.time() - 3600
        os.utime(lock, (old, old))
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "server-restart",
                              "--owner", "t1")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(row["ok"])

    def test_live_lock_holder_refuses_after_bounded_wait(self):
        lock = self.root / PLAN_BASE / PLAN / ".quota.lock"
        lock.write_bytes(json.dumps({"pid": os.getpid()}).encode("utf-8"))
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "server-restart",
                              "--owner", "t1")
        self.assertEqual(proc.returncode, 6)
        self.assertIn("quota-store-locked", row["reason"])

    def test_release_sweeps_other_stale_tokens(self):
        # Releasing one token must auto-reclaim unrelated stale tokens too.
        far = "2999-01-01T00:00:00+00:00"
        past = "2000-01-01T00:00:00+00:00"
        state = {"schemaVersion": "awx.lane-quota.v1", "planId": PLAN,
                 "tokens": {
                     "live-tok": {"tokenId": "live-tok", "resource": "server-restart",
                                  "lane": "INT", "owner": "t1", "taskId": "",
                                  "buildHostId": "", "pid": 0, "state": "live",
                                  "acquiredAtUtc": past, "heartbeatAtUtc": past,
                                  "expiresAtUtc": far},
                     "stale-tok": {"tokenId": "stale-tok", "resource": "ollama-gpu-load",
                                   "lane": "INT", "owner": "ghost", "taskId": "",
                                   "buildHostId": "", "pid": 0, "state": "live",
                                   "acquiredAtUtc": past, "heartbeatAtUtc": past,
                                   "expiresAtUtc": past}},
                 "consumption": {}}
        (self.root / PLAN_BASE / PLAN / "quota.json").write_text(
            json.dumps(state), encoding="utf-8")
        proc, row = self.call("release", "--plan", PLAN, "--token", "live-tok")
        self.assertEqual(proc.returncode, 0)
        proc, row = self.call("status", "--plan", PLAN)
        states = {t["tokenId"]: t["computedState"] for t in row["tokens"]}
        self.assertEqual(states["stale-tok"], "reclaimed")
        self.assertEqual(states["live-tok"], "released")

    def test_concurrent_acquires_never_exceed_cap(self):
        # Real multi-process atomicity: losers may hit quota (7) or a busy
        # store (6), but live tokens can never pass the resource cap.
        def acquire(owner):
            return self.call("acquire", "--plan", PLAN, "--lane", "INT",
                             "--resource", "server-restart",
                             "--owner", owner)[0].returncode
        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = list(pool.map(acquire, [f"w{i}" for i in range(6)]))
        self.assertEqual(codes.count(0), 1)
        self.assertTrue(all(c in (0, 6, 7) for c in codes), codes)
        proc, row = self.call("status", "--plan", PLAN)
        live = [t for t in row["tokens"]
                if t["resource"] == "server-restart"
                and t["computedState"] == "live"]
        self.assertEqual(len(live), 1)

    def test_concurrent_gradle_acquires_stop_at_cap(self):
        def acquire(i):
            return self.call("acquire", "--plan", PLAN, "--lane", "INT",
                             "--resource", "gradle",
                             "--build-host-id", f"host-{i}")[0].returncode
        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = list(pool.map(acquire, range(6)))
        self.assertEqual(codes.count(0), 2)
        self.assertTrue(all(c in (0, 6, 7) for c in codes), codes)
        proc, row = self.call("status", "--plan", PLAN)
        live = [t for t in row["tokens"]
                if t["resource"] == "gradle"
                and t["computedState"] == "live"]
        self.assertEqual(len(live), 2)

    def test_lock_release_only_removes_own_generation(self):
        # If the lock path was recycled under a live holder, the release must
        # not unlink the newer generation's file.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import codex_lane_quota as quota
        directory = self.root / PLAN_BASE / PLAN
        lock = directory / ".quota.lock"
        with quota.exclusive_lock(directory):
            pass
        self.assertFalse(lock.exists())
        with quota.exclusive_lock(directory):
            lock.write_bytes(b'{"pid": 424242, "nonce": "recycled"}')
        self.assertTrue(lock.is_file())
        self.assertEqual(json.loads(lock.read_bytes())["nonce"], "recycled")

    def test_missing_ttl_token_stale_by_activity_age(self):
        # A token with no parsable expiresAtUtc and no live pid is bounded by
        # its last recorded activity so a malformed slot can be reclaimed.
        past = "2000-01-01T00:00:00+00:00"
        far = "2999-01-01T00:00:00+00:00"
        state = {"schemaVersion": "awx.lane-quota.v1", "planId": PLAN,
                 "tokens": {
                     "orphan-no-ttl": {"tokenId": "orphan-no-ttl",
                                       "resource": "server-restart",
                                       "lane": "INT", "owner": "ghost",
                                       "taskId": "", "buildHostId": "",
                                       "pid": 0, "state": "live",
                                       "acquiredAtUtc": past,
                                       "heartbeatAtUtc": past},
                     "fresh-no-ttl": {"tokenId": "fresh-no-ttl",
                                      "resource": "ollama-gpu-load",
                                      "lane": "INT", "owner": "t2",
                                      "taskId": "", "buildHostId": "",
                                      "pid": 0, "state": "live",
                                      "acquiredAtUtc": far,
                                      "heartbeatAtUtc": far}},
                 "consumption": {}}
        (self.root / PLAN_BASE / PLAN / "quota.json").write_text(
            json.dumps(state), encoding="utf-8")
        proc, row = self.call("status", "--plan", PLAN)
        states = {t["tokenId"]: t["computedState"] for t in row["tokens"]}
        self.assertEqual(states["orphan-no-ttl"], "stale")
        self.assertEqual(states["fresh-no-ttl"], "live")
        proc, row = self.call("reclaim", "--plan", PLAN,
                              "--token", "orphan-no-ttl")
        self.assertEqual(proc.returncode, 0)

    def test_reclaim_marks_survive_failed_acquire(self):
        # A failing op must not roll the orphan sweep back: the reclaim
        # mark taken under the same lock has to be persisted even though
        # this acquire exits 7 on the still-pinned mutex cap.
        past = "2000-01-01T00:00:00+00:00"
        far = "2999-01-01T00:00:00+00:00"

        def tok(tid, exp):
            return {"tokenId": tid, "resource": "server-restart",
                    "lane": "INT", "owner": "t", "taskId": "",
                    "buildHostId": "", "pid": 0, "state": "live",
                    "acquiredAtUtc": past, "heartbeatAtUtc": past,
                    "expiresAtUtc": exp}
        state = {"schemaVersion": "awx.lane-quota.v1", "planId": PLAN,
                 "tokens": {"live-mutex": tok("live-mutex", far),
                            "stale-mutex": tok("stale-mutex", past)},
                 "consumption": {}}
        (self.root / PLAN_BASE / PLAN / "quota.json").write_text(
            json.dumps(state), encoding="utf-8")
        proc, row = self.call("acquire", "--plan", PLAN, "--lane", "INT",
                              "--resource", "server-restart",
                              "--owner", "t3")
        self.assertEqual(proc.returncode, 7)
        proc, row = self.call("status", "--plan", PLAN)
        tokens = {t["tokenId"]: t for t in row["tokens"]}
        self.assertEqual(tokens["stale-mutex"]["state"], "reclaimed")

    def test_release_missing_token_still_sweeps_orphans(self):
        # token-missing is a usage error (exit 2), but the sweep taken
        # under the same lock must still be persisted.
        past = "2000-01-01T00:00:00+00:00"
        state = {"schemaVersion": "awx.lane-quota.v1", "planId": PLAN,
                 "tokens": {"stale-tok": {"tokenId": "stale-tok",
                            "resource": "server-restart", "lane": "INT",
                            "owner": "ghost", "taskId": "",
                            "buildHostId": "", "pid": 0, "state": "live",
                            "acquiredAtUtc": past, "heartbeatAtUtc": past,
                            "expiresAtUtc": past}},
                 "consumption": {}}
        (self.root / PLAN_BASE / PLAN / "quota.json").write_text(
            json.dumps(state), encoding="utf-8")
        proc, row = self.call("release", "--plan", PLAN, "--token", "nope")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("token-missing", row["reason"])
        proc, row = self.call("status", "--plan", PLAN)
        states = {t["tokenId"]: t["computedState"] for t in row["tokens"]}
        self.assertEqual(states["stale-tok"], "reclaimed")

    def test_pid_token_on_foreign_host_survives_local_probe(self):
        # pid evidence is only meaningful on the host that recorded it:
        # a dead-pid token whose pidHost is another machine keeps its TTL
        # and is NOT pid-reclaimed here (TTL still bounds it).
        import socket as _socket
        far = "2999-01-01T00:00:00+00:00"
        past = "2000-01-01T00:00:00+00:00"

        def tok(tid, host):
            return {"tokenId": tid, "resource": "ollama-gpu-load",
                    "lane": "INT", "owner": "remote", "taskId": "",
                    "buildHostId": "", "pid": 4000000, "pidHost": host,
                    "state": "live", "acquiredAtUtc": past,
                    "heartbeatAtUtc": past, "expiresAtUtc": far}
        state = {"schemaVersion": "awx.lane-quota.v1", "planId": PLAN,
                 "tokens": {"foreign": tok("foreign", "OTHER-HOST-XYZ"),
                            "local": tok("local", _socket.gethostname()),
                            "legacy": tok("legacy", "")},
                 "consumption": {}}
        (self.root / PLAN_BASE / PLAN / "quota.json").write_text(
            json.dumps(state), encoding="utf-8")
        proc, row = self.call("status", "--plan", PLAN)
        states = {t["tokenId"]: t["computedState"] for t in row["tokens"]}
        self.assertEqual(states["foreign"], "live")
        self.assertEqual(states["local"], "stale")
        self.assertEqual(states["legacy"], "stale")


if __name__ == "__main__":
    unittest.main()
