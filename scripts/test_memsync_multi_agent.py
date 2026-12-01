# -*- coding: utf-8 -*-
import json, os, subprocess, sys, tempfile, unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import errno
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from . import memsync
else:
    import memsync
HERE = os.path.dirname(os.path.abspath(__file__))
MS = os.path.join(HERE, "memsync.py")


def run(env, *a):
    r = subprocess.run([sys.executable, "-B", MS] + list(a), env=env, capture_output=True, timeout=12)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


class MultiAgentProgress(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name in ("repo", "home", "temp"):
            (root / name).mkdir()
        self.env = dict(os.environ, MEMSYNC_REPO=str(root / "repo"), MEMSYNC_HOME=str(root / "home"),
                        MEMSYNC_TEMP=str(root / "temp"), MEMSYNC_NO_CHANNEL="1",
                        MEMSYNC_CHANNEL=str(root / "home" / "channel.md"))
        self.handoff = root / "repo" / "data" / "agent-handoff"
        self.primary = self.handoff / "shared-memory" / "journal.jsonl"

    def cli(self, *args, code=0):
        actual, stdout, stderr = run(self.env, *args)
        self.assertEqual(actual, code, stderr)
        return stdout

    def packet(self, event, *, task="task-a", agent="codex", session="alpha",
               version=0, text="bounded progress", rebase=False):
        args = ["progress", "--task", task, "--agent", agent, "--session", session,
                "--event", event, "--if-version", str(version), "--text", text]
        return args + (["--on-conflict", "rebase-append"] if rebase else [])

    def committed_rows(self):
        return [json.loads(line) for line in self.primary.read_text(encoding="utf-8").splitlines()]

    def unread(self, agent, session):
        return self.cli("print", "--agent", agent, "--session", session).split("## Peer unread", 1)[1].split("\n## ", 1)[0]

    def progress_in_process(self, args, code=0):
        with patch.dict(os.environ, self.env), redirect_stdout(SimpleNamespace(buffer=io.BytesIO())) as stdout:
            self.assertEqual(memsync.main(args), code)
        return json.loads(stdout.buffer.getvalue())

    def test_devin_notes_and_independent_session_receipts(self):
        note = ("note", "--agent", "codex", "--kind", "DONE", "--text", "same milestone")
        a = json.loads(self.cli(*note, "--session", "alpha"))
        b = json.loads(self.cli(*note, "--session", "beta"))
        self.assertNotEqual(a["id"], b["id"])
        self.assertTrue(json.loads(self.cli(*note, "--session", "alpha"))["dup"])
        d = json.loads(self.cli("note", "--agent", "devin", "--session", "worker", "--text", "Devin milestone"))
        g = json.loads(self.cli("note", "--agent", "grok", "--session", "reviewer", "--text", "Grok milestone"))
        self.assertTrue((self.handoff / "MEMORY_FOR_DEVIN.md").exists())
        self.assertIn("#" + b["id"], self.unread("codex", "alpha"))
        self.assertNotIn("#" + a["id"], self.unread("codex", "alpha"))
        self.assertIn("#" + a["id"], self.unread("codex", "beta"))
        self.assertIn("#" + g["id"], self.unread("devin", "worker"))
        self.assertIn("#" + d["id"], self.unread("grok", "reviewer"))
        self.cli("ack", "--agent", "codex", "--session", "alpha", "--id", d["id"])
        self.assertNotIn("#" + d["id"], self.unread("codex", "alpha"))
        self.assertIn("#" + d["id"], self.unread("codex", "beta"))
        self.assertIn("#" + g["id"], self.cli("tick", "--agent", "codex", "--session", "alpha", "--print"))
        self.assertNotIn("#" + g["id"], self.unread("codex", "alpha"))
        self.assertIn("#" + g["id"], self.unread("codex", "beta"))
        self.cli("tick", "--agent", "codex", "--session", "beta")
        ack = [e for e in self.committed_rows() if e["kind"] == "ACK"]
        self.assertEqual({e["session"] for e in ack if g["id"] in e["ref"]}, {"alpha", "beta"})
        self.assertEqual(len({e["id"] for e in ack}), len(ack))

    def test_real_process_cas_replay_and_semantic_conflict(self):
        packets = [self.packet("event-a"), self.packet("event-b")]
        gate = Path(self.env["MEMSYNC_TEMP"]) / "start-cas"
        script = (
            "import sys,time; from pathlib import Path\n"
            "sys.path.insert(0,sys.argv[1]); from memsync import main\n"
            "print('ready', file=sys.stderr, flush=True)\n"
            "until=time.monotonic()+10\n"
            "while not Path(sys.argv[2]).exists() and time.monotonic()<until: time.sleep(.005)\n"
            "sys.exit(main(sys.argv[3:]) if Path(sys.argv[2]).exists() else 99)\n"
        )
        commands = [[sys.executable, "-B", "-c", script, HERE, str(gate), *args] for args in packets]
        options = dict(env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with subprocess.Popen(commands[0], **options) as first, subprocess.Popen(commands[1], **options) as second:
            for process in (first, second):
                self.assertEqual(process.stderr.readline().strip(), b"ready")
            gate.touch()
            results = []
            for process in (first, second):
                stdout, stderr = process.communicate(timeout=10)
                results.append((process.returncode, stdout, stderr))
        self.assertEqual(sorted(rc for rc, _, _ in results), [0, 4])
        winner = next(i for i, (rc, _, _) in enumerate(results) if rc == 0)
        commit, conflict = (json.loads(results[i][1]) for i in (winner, 1 - winner))
        self.assertEqual(commit["receipt"]["revision"], 1)
        self.assertEqual((conflict["expectedVersion"], conflict["currentVersion"]), (0, 1))
        self.assertTrue(conflict["pending"])
        winner_args = packets[winner]
        same = json.loads(self.cli(*winner_args))
        self.assertTrue(same["replayed"])
        self.assertEqual(same["receipt"], commit["receipt"])
        for changes in ({"text": "different"}, {"task": "task-b"}, {"session": "beta"}):
            invalid = self.packet(winner_args[8], **changes)
            result = json.loads(self.cli(*invalid, code=4))
            self.assertEqual(result["reason"], "event_conflict")
        next_commit = json.loads(self.cli(*packets[1 - winner], "--on-conflict", "rebase-append"))
        self.assertEqual(next_commit["receipt"]["revision"], 2)
        self.assertGreaterEqual(next_commit["attempts"], 2)
        self.assertTrue(json.loads(self.cli(*self.packet("event-c", task="task-b")))["committed"])
        self.assertTrue(json.loads(self.cli(*self.packet("event-d", session="beta")))["committed"])
        self.assertEqual(len(self.committed_rows()), 4)

    def test_postcommit_projection_failure_and_corrupt_primary(self):
        base = self.packet("projection-base", agent="devin", session="worker", text="prior milestone")
        self.assertTrue(json.loads(self.cli(*base))["materialized"])
        args = self.packet("recovery-event", agent="devin", session="worker", version=1)
        cache = self.handoff / "MEMORY_FOR_DOT.md"
        old_cache = cache.read_bytes()
        atomic = memsync.wr_atomic

        def fail_render(path, text):
            if Path(path).name == "SHARED_MEMORY.md":
                raise PermissionError(errno.EACCES, "fixture")
            atomic(path, text)

        with patch.object(memsync, "wr_atomic", side_effect=fail_render):
            degraded = self.progress_in_process(args)
            peer = self.progress_in_process(self.packet("peer-event", agent="grok", session="reviewer",
                                                        text="peer milestone"))
        self.assertTrue(degraded["committed"])
        self.assertFalse(degraded["materialized"])
        self.assertTrue(degraded["recovery_required"])
        self.assertTrue(peer["committed"])
        self.assertEqual(cache.read_bytes(), old_cache)
        self.assertIn("projection=stale", self.cli("print", "--agent", "codex", "--session", "alpha"))
        self.assertIn("bounded progress", self.unread("codex", "alpha"))
        self.assertIn("peer milestone", self.unread("codex", "alpha"))
        replay = json.loads(self.cli(*args))
        self.assertEqual(replay["receipt"], degraded["receipt"])
        self.assertTrue(replay["materialized"])
        self.assertEqual(len(self.committed_rows()), 3)
        self.assertNotIn("projection=stale", self.cli("print", "--agent", "codex", "--session", "alpha"))
        self.assertNotEqual(cache.read_bytes(), old_cache)

        def fail_state(path, text):
            if Path(path).name == "state.json":
                raise PermissionError(errno.EACCES, "fixture")
            atomic(path, text)

        later = self.packet("state-event", agent="devin", session="worker", version=2)
        with patch.object(memsync, "wr_atomic", side_effect=fail_state):
            state_error = self.progress_in_process(later)
        self.assertTrue(state_error["committed"])
        self.assertTrue(state_error["recovery_required"])
        self.assertIn("projection=stale", self.cli("print", "--agent", "codex"))
        self.assertEqual(json.loads(self.cli(*later))["receipt"], state_error["receipt"])
        self.assertEqual(len(self.committed_rows()), 4)

        with self.primary.open("ab") as journal:
            journal.write(b'{"kind":"PROGRESS",')
        before = self.primary.read_bytes()
        blocked = json.loads(self.cli(*self.packet("next-event", agent="devin", session="worker", version=3), code=5))
        self.assertEqual(blocked["reason"], "journal_corrupt")
        self.assertIsNone(blocked["currentVersion"])
        self.assertEqual(self.primary.read_bytes(), before)

    def test_truncated_committed_prefix_keeps_last_good_projection(self):
        self.cli(*self.packet("prefix"))
        first = self.primary.read_bytes()
        self.cli(*self.packet("last", version=1))
        digest = self.handoff / "MEMORY_FOR_DOT.md"
        last_good = digest.read_bytes()
        self.primary.write_bytes(first)
        bad = json.loads(self.cli(*self.packet("third", version=1, rebase=True), code=5))
        self.assertEqual(bad["reason"], "journal_corrupt")
        self.assertIn("projection=stale", self.cli("print", "--agent", "dot"))
        self.assertEqual(digest.read_bytes(), last_good)
        self.assertEqual(self.primary.read_bytes(), first)

    def test_safe_rebase_exhaustion_and_future_revision(self):
        future = json.loads(self.cli(*self.packet("future", version=10, rebase=True), code=4))
        self.assertEqual(future["attempts"], 1)
        self.cli(*self.packet("other-0"))
        delays = []

        def competing_writer(delay):
            delays.append(delay)
            n = len(delays)
            self.cli(*self.packet(f"other-{n}", version=n))

        with patch.object(memsync.time, "sleep", side_effect=competing_writer):
            result = self.progress_in_process(self.packet("retained", rebase=True), code=4)
        self.assertTrue(result["pending"])
        self.assertEqual(result["event"], "retained")
        self.assertEqual(result["reason"], "version_conflict")
        self.assertEqual((result["attempts"], result["currentVersion"]), (4, 4))
        self.assertEqual(len(delays), 3)
        self.assertEqual([row["revision"] for row in self.committed_rows()], [1, 2, 3, 4])
        self.assertFalse(any(row["event"] == "retained" for row in self.committed_rows()))

    def test_concurrent_publishers_and_readers(self):
        writers = [("grok", "reviewer"), ("devin", "worker"), ("codex", "alpha"), ("codex", "beta")]
        writes = [self.packet("parallel-" + session, agent=agent, session=session) for agent, session in writers]
        reads = [("print", "--agent", agent, "--session", session) for agent, session in writers]
        with ThreadPoolExecutor(max_workers=8) as pool:
            output = list(pool.map(lambda args: run(self.env, *args), writes + reads + writes))
        self.assertEqual([rc for rc, _, _ in output], [0] * 12)
        self.assertEqual(len(self.committed_rows()), 4)
        for agent, session in writers:
            peer_lines = self.unread(agent, session)
            self.assertEqual(peer_lines.count("bounded progress"), 3)
            self.cli("tick", "--agent", agent, "--session", session)
            self.assertNotIn("bounded progress", self.unread(agent, session))

    def test_transient_sharing_failure_and_permanent_storage_failures(self):
        args = self.packet("disk-fixture")
        self.cli(*self.packet("last-good", task="other"))
        previous = self.primary.read_bytes()
        share = PermissionError(errno.EACCES, "fixture")
        share.winerror = 32
        replace = memsync.os.replace
        failures = [share]

        def transient(source, dest):
            if failures:
                raise failures.pop()
            return replace(source, dest)

        with patch.object(memsync.Journal, "flush", side_effect=PermissionError(errno.EACCES, "fixture")) as denied:
            reply = self.progress_in_process(args, code=5)
        self.assertEqual((reply["reason"], denied.call_count), ("access_denied", 1))
        fsync = memsync.os.fsync
        errors = [OSError(errno.ENOSPC, "fixture")]

        def disk_full(fd):
            if errors:
                raise errors.pop()
            fsync(fd)

        with patch.object(memsync.Lock, "_write_meta"), patch.object(memsync.os, "fsync", side_effect=disk_full):
            reply = self.progress_in_process(args, code=5)
        self.assertEqual((reply["reason"], reply["attempts"]), ("disk_full", 1))
        self.assertEqual(self.primary.read_bytes(), previous)
        sleeps = []
        with patch.object(memsync.os, "replace", side_effect=transient) as attempt, patch.object(
            memsync.time, "sleep", side_effect=sleeps.append
        ):
            reply = self.progress_in_process(args)
        self.assertTrue(reply["materialized"])
        self.assertGreater(attempt.call_count, 5)
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(len(self.committed_rows()), 2)

    def test_os_lock_contention_budget_and_termination_recovery(self):
        code = (
            "import sys,time; sys.path.insert(0,sys.argv[1]); "
            "from memsync import Lock,P\n"
            "with Lock(P().lock):\n"
            " print('locked',flush=True)\n"
            " time.sleep(20)\n"
        )
        with subprocess.Popen([sys.executable, "-B", "-c", code, HERE], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as holder:
            try:
                # The holder has a fixed lifetime, so a broken fixture cannot wait forever.
                self.assertEqual(holder.stdout.readline().strip(), b"locked")
                busy = json.loads(self.cli(*self.packet("after-exit"), code=5))
                self.assertEqual((busy["reason"], busy["attempts"]), ("storage_busy", 4))
                waiting_code = (
                    "import sys; sys.path.insert(0,sys.argv[1]); import memsync\n"
                    "run_once=memsync._progress_once\n"
                    "def observed(*args):\n"
                    " try: return run_once(*args)\n"
                    " except memsync.LockBusy:\n"
                    "  print('contended',file=sys.stderr,flush=True)\n"
                    "  raise\n"
                    "memsync._progress_once=observed\n"
                    "sys.exit(memsync.main(sys.argv[2:]))\n"
                )
                with subprocess.Popen([sys.executable, "-B", "-c", waiting_code, HERE,
                                       *self.packet("after-exit")], env=self.env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as waiting:
                    self.assertEqual(waiting.stderr.readline().strip(), b"contended")
                    holder.terminate()
                    holder.wait(timeout=5)
                    stdout, stderr = waiting.communicate(timeout=5)
                self.assertEqual(waiting.returncode, 0, stderr)
                self.assertGreater(json.loads(stdout)["attempts"], 1)
            finally:
                if holder.poll() is None:
                    holder.kill()
                    holder.wait(timeout=5)

    def test_redaction_in_packet_projections_and_lock_metadata(self):
        secrets = ("SYNTHETIC_VALUE_A", "SYNTHETIC_VALUE_B", "SYNTHETIC_VALUE_C")
        document = json.dumps({"api_key": secrets[0], "nested": {"client_secret": {"raw": secrets[1]}}})
        assignment = "{}={}".format("token", secrets[2])
        text = f"{document} {assignment}"
        self.cli(*self.packet("event-safe", text=text))
        paths = [self.primary, self.primary.with_name("memsync.lock"), self.handoff / "SHARED_MEMORY.md"]
        paths.extend(self.handoff.glob("MEMORY_FOR_*.md"))
        for path in paths:
            data = path.read_bytes()
            self.assertFalse(any(value.encode() in data for value in secrets), path.name)
        self.assertIn(b"[REDACTED]", self.primary.read_bytes())

    def test_sensitive_json_containers_are_removed_from_all_sinks(self):
        secrets = [f"SYNTHETIC_CONTAINER_{n}" for n in range(7)]
        raw = (
            r'progress {"api\u005fkeys":["%s"],"Nested":[{"refresh-TOKENS":{"raw":"%s"}},'
            r'{"PRIVATE_KEYS":[{"pem":"%s"}],"credentials":{"raw":"%s"},'
            r'"CoOkIeS":["%s"],"ApiKeys":["%s"],"client_secret":{"raw":"%s"}}]} finished'
        ) % tuple(secrets)
        args = self.packet("container-event", text=raw)
        snapshots = []
        render = memsync.render

        def inspect_lock(p, st, j):
            with open(p.lock, "rb") as lock_meta:
                lock_meta.seek(1)  # Windows denies reads of the OS-locked byte zero.
                snapshots.append(lock_meta.read())
            render(p, st, j)

        with patch.object(sys, "argv", [MS, *args]), patch.object(memsync, "render", side_effect=inspect_lock):
            first = self.progress_in_process(args)
        self.assertTrue(first["committed"])
        self.assertEqual(len(snapshots), 1)
        self.assertIn(b'"cmd": "progress"', snapshots[0])
        replay = self.cli(*args)
        conflict = self.cli(*self.packet("other-id", text=raw), code=4)
        wrong_stream = self.cli(*self.packet("container-event", task="other", text=raw), code=4)
        bad_input = self.cli(*self.packet("bad-input", version=-1, text=raw), code=2)
        malformed = self.packet("malformed")
        malformed[10] = secrets[0]  # Numeric-argument parse errors must not echo caller input.
        malformed_rc, malformed_out, malformed_err = run(self.env, *malformed)
        self.assertEqual(malformed_rc, 2)
        printout = self.cli("print", "--agent", "devin", "--session", "worker")
        paths = [self.primary, self.primary.with_name("state.json"), self.handoff / "SHARED_MEMORY.md"]
        paths.extend(self.handoff.glob("MEMORY_FOR_*.md"))
        sinks = snapshots + [path.read_bytes() for path in paths]
        sinks += [value.encode() for value in (
            json.dumps(first), replay, conflict, wrong_stream, bad_input, printout, malformed_out, malformed_err,
        )]
        self.assertFalse(any(value.encode() in sink for sink in sinks for value in secrets))
        self.assertNotIn(b'"raw"', self.primary.read_bytes())
        self.assertIn(b"finished", self.primary.read_bytes())

    def test_uncertain_complete_append_requires_replay_fsync(self):
        args = self.packet("uncertain-event")
        with patch.object(memsync.Lock, "_write_meta"), patch.object(
            memsync.os, "fsync", side_effect=OSError(errno.EIO, "fixture")
        ), patch.object(memsync.os, "ftruncate", side_effect=OSError(errno.EIO, "fixture")):
            uncertain = self.progress_in_process(args, code=5)
        self.assertIsNone(uncertain["committed"])
        self.assertEqual(uncertain["reason"], "commit_uncertain")
        self.assertEqual(len(self.committed_rows()), 1)
        before = self.primary.read_bytes()
        with patch.object(memsync.Lock, "_write_meta"), patch.object(
            memsync.os, "fsync", side_effect=OSError(errno.EIO, "fixture")
        ):
            uncertain_replay = self.progress_in_process(args, code=5)
        self.assertIsNone(uncertain_replay["committed"])
        self.assertEqual(uncertain_replay["reason"], "commit_uncertain")
        self.assertEqual(uncertain["receipt"], uncertain_replay["receipt"])
        self.assertEqual(self.primary.read_bytes(), before)
        recovered = json.loads(self.cli(*args))
        self.assertTrue(recovered["committed"])
        self.assertTrue(recovered["materialized"])
        self.assertEqual(recovered["receipt"], uncertain["receipt"])
        self.assertEqual(self.primary.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
