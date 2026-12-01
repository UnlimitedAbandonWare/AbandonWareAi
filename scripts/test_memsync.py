# -*- coding: utf-8 -*-
import json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import memsync
else:
    import memsync

HERE = os.path.dirname(os.path.abspath(__file__))
MS = os.path.join(HERE, "memsync.py")


def run(env, *a):
    r = subprocess.run([sys.executable, "-B", MS] + list(a), env=env, capture_output=True)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.repo = os.path.join(self.d, "repo"); self.home = os.path.join(self.d, "home")
        self.h = os.path.join(self.repo, "data", "agent-handoff")
        os.makedirs(self.h); os.makedirs(os.path.join(self.home, "Downloads")); os.makedirs(os.path.join(self.home, ".grokbot"))
        self.tmp = os.path.join(self.d, "temp"); os.makedirs(self.tmp)
        self.env = dict(os.environ, MEMSYNC_REPO=self.repo, MEMSYNC_HOME=self.home, MEMSYNC_TEMP=self.tmp,
                        MEMSYNC_NO_CHANNEL="1", PYTHONIOENCODING="utf-8")
        self.w("DOT_OUTBOX.md", "# outbox\n2026-11-01 dot -> grok | DONE | 예전 일 | x | y\n")
        self.w("GROK_INBOX_FOR_DOT.md", "## [t1u 2026-11-09T10:00:00+09:00] GrokBot -> dot | STEER | 첫 지시\n- 내용 하나\n")
        self.w("DOT_MEMORY_PACK.md", "# P\n## TIER 1 - core\n- 원칙 A\n- 원칙 B\n## TIER 2\n- x\n")
        self.chan = os.path.join(self.home, "Downloads", "GROK_DOT_CHANNEL.md")
        self.env.update(MEMSYNC_CHANNEL=self.chan, MEMSYNC_ACTIVITY_SIGNAL="0")
        with open(self.chan, "w", encoding="utf-8") as f:
            f.write("[2026-11-09 18:00 KST] devin-dispatch -> grok | CLAIM | noise | a | b\n"
                    "[2026-11-09 18:01 KST] GrokBot -> dot | PLAN | 공유메모 sess=s1 | a | b\n")

    def w(self, name, text, mode="w"):
        with open(os.path.join(self.h, name), mode, encoding="utf-8") as f:
            f.write(text)

    def journal(self):
        with open(os.path.join(self.h, "shared-memory", "journal.jsonl"), encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def test_flow(self):
        rc, out, err = run(self.env, "tick"); self.assertEqual(rc, 0, err)
        J = self.journal()
        texts = " ".join(e["text"] for e in J)
        self.assertIn("예전 일", texts); self.assertIn("첫 지시", texts); self.assertNotIn("noise", texts)
        self.assertTrue(any(e["kind"] == "SIGNAL" and "s1" in e["text"] for e in J), J)
        self.assertTrue(os.path.exists(os.path.join(self.h, "GROK_SESSION_CHANGED.flag")))
        n = len(J)
        run(self.env, "tick"); self.assertEqual(len(self.journal()), n)  # idempotent, dedupe
        # dot appends -> grok digest shows it, grok tick ACKs it
        self.w("DOT_OUTBOX.md", "2026-11-09 dot -> grok | DECISION | 테스트 결정 memsync | f | e\n", "a")
        run(self.env, "tick")
        dg = open(os.path.join(self.h, "MEMORY_FOR_GROK.md"), encoding="utf-8").read()
        self.assertIn("테스트 결정", dg)
        rc, out, err = run(self.env, "tick", "--agent", "grok", "--session", "s2", "--print"); self.assertEqual(rc, 0, err)
        self.assertIn("테스트 결정", out)  # --print shows entries BEFORE they are ACKed
        J = self.journal()
        dec = [e for e in J if "테스트 결정" in e["text"]][0]
        acks = [e for e in J if e["kind"] == "ACK" and e["agent"] == "grok"]
        self.assertTrue(acks and dec["id"] in acks[-1]["ref"])
        self.assertTrue(any(e["kind"] == "SIGNAL" and "s1 -> s2" in e["text"] for e in J))
        dg = open(os.path.join(self.h, "MEMORY_FOR_GROK.md"), encoding="utf-8").read()
        self.assertIn("모두 읽음", dg); self.assertIn("원칙 A", dg)
        # explicit agree
        rc, out, err = run(self.env, "ack", "--agent", "grok", "--id", dec["id"], "--verdict", "agree", "--text", "맞아요")
        self.assertEqual(rc, 0, err)
        rc, out, err = run(self.env, "ack", "--agent", "grok", "--id", "zzzz", "--verdict", "agree"); self.assertEqual(rc, 2)
        # grok note -> dot digest, dot tick ACKs + clears flag
        run(self.env, "note", "--agent", "grok", "--kind", "GOAL", "--text", "다음 목표 G")
        run(self.env, "tick")
        dd = open(os.path.join(self.h, "MEMORY_FOR_DOT.md"), encoding="utf-8").read()
        self.assertIn("다음 목표 G", dd); self.assertIn("맞아요", dd)
        run(self.env, "tick", "--agent", "dot")
        self.assertFalse(os.path.exists(os.path.join(self.h, "GROK_SESSION_CHANGED.flag")))
        self.assertLessEqual(len(dd.splitlines()), 150)
        rc, out, err = run(self.env, "status"); self.assertEqual(rc, 0, err)
        self.assertIn("tick_count", out)

    def test_redact_and_lock_reacquire(self):
        run(self.env, "tick")
        rc, o, e = run(self.env, "note", "--agent", "grok", "--kind", "NOTE", "--text", "Authorization: Bearer abcdefghijkl12345 api_key=XYZ123")
        self.assertEqual(rc, 0, e)
        J = self.journal()
        self.assertNotIn("abcdefghijkl12345", json.dumps(J)); self.assertNotIn("XYZ123", json.dumps(J))
        rc, o, e = run(self.env, "tick"); self.assertEqual(rc, 0, e)  # lock file left behind is reusable

    def test_app_restart_and_partial_line(self):
        dj = os.path.join(self.home, ".grokbot", "local-exec-daemon.json")
        open(dj, "w").write('{"pid": 1, "startedAt": 10}')
        run(self.env, "tick")
        open(dj, "w").write('{"pid": 2, "startedAt": 20}')
        with open(self.chan, "a", encoding="utf-8") as f:
            f.write("[2026-11-09 18:05 KST] dot -> grok | DONE | half")  # no newline yet
        run(self.env, "tick")
        J = self.journal()
        self.assertTrue(any("app-restart" in e["text"] for e in J if e["kind"] == "SIGNAL"))
        self.assertFalse(any("half" in e["text"] for e in J))
        with open(self.chan, "a", encoding="utf-8") as f:
            f.write(" line | a | b\n")
        run(self.env, "tick")
        self.assertTrue(any("half line" in e["text"] for e in self.journal()))

    def test_channel_replay_preserves_explicit_session_and_projection(self):
        original = Path(self.chan).read_text(encoding="utf-8")
        replay = original.splitlines()[-1].replace("18:01", "18:02")
        with patch.dict(os.environ, self.env), patch.object(memsync.subprocess, "run") as run_switch, \
                patch.object(memsync, "ts", return_value="2026-11-09 18:03 KST"):
            p = memsync.P()
            memsync.tick(p)
            memsync.tick(p, agent="grok", session="s2")
            before = [Path(path).read_bytes() for path in (p.journal, p.shared, *p.dig.values(), p.flag)]
            with open(p.channel, "a", encoding="utf-8") as f:
                f.write(replay + "\n")
            for rewind in (False, True):
                with self.subTest(rewind=rewind):
                    if rewind:
                        state = memsync.load_state(p)
                        state["offsets"]["channel"] = 0
                        memsync.wr_atomic(p.state, json.dumps(state))
                    result = memsync.tick(p)
                    self.assertEqual(memsync.load_state(p)["grok"]["session"], "s2")
                    self.assertEqual(result["signals"], [])
                    self.assertEqual(result["merged"]["channel"], 0)
                    self.assertEqual([Path(path).read_bytes() for path in
                                      (p.journal, p.shared, *p.dig.values(), p.flag)], before)
            with open(p.channel, "a", encoding="utf-8") as f:
                f.write(replay.replace("sess=s1", "sess=s3") + "\n")
            result = memsync.tick(p, agent="grok", session="s2")
            self.assertEqual(memsync.load_state(p)["grok"]["session"], "s2")
            self.assertEqual(result["signals"], [])
            self.assertEqual(result["merged"]["channel"], 1)
            run_switch.assert_not_called()

    def test_live_refresh_runs_once_after_unlock_and_skips_fixture_repo(self):
        switch = Path(self.home, "grokbot-tools", "live-state", "Invoke-SessionSwitch.ps1")
        switch.parent.mkdir(parents=True)
        switch.touch()
        daemon = Path(self.home, ".grokbot", "local-exec-daemon.json")
        daemon.write_text('{"pid": 1, "startedAt": 1}', encoding="utf-8")
        calls = []
        with patch.dict(os.environ, self.env), patch.object(memsync.subprocess, "run") as run_switch:
            p = memsync.P()

            def probe_refresh(argv, **kwargs):
                try:
                    with memsync.Lock(p.lock, wait=0):
                        state = memsync.load_state(p)
                        journal = memsync.Journal(p)
                        calls.append((state["grok"]["session"], memsync._projection_current(p, state, journal)))
                except memsync.LockBusy:
                    calls.append("locked")

            run_switch.side_effect = probe_refresh
            with patch.object(memsync, "HERE", os.path.join(self.repo, "scripts")):
                self.assertEqual(len(memsync.tick(p)["signals"]), 1)
            run_switch.assert_not_called()
            with patch.object(memsync, "PRODUCTION_REPO", self.repo):
                replay = Path(p.channel).read_text(encoding="utf-8").splitlines()[-1]
                with open(p.channel, "a", encoding="utf-8") as f:
                    f.write(replay.replace("sess=s1", "sess=s2") + "\n")
                daemon.write_text('{"pid": 2, "startedAt": 2}', encoding="utf-8")
                self.assertEqual(len(memsync.tick(p)["signals"]), 2)
                with open(p.channel, "a", encoding="utf-8") as f:
                    f.write(replay + "\n")
                self.assertEqual(memsync.tick(p)["signals"], [])
            self.assertEqual(calls, [("s2", True)])
            self.assertEqual(run_switch.call_count, 1)
            self.assertEqual(run_switch.call_args.args[0][-3:], [str(switch), "-Owner", "grokbot"])

    def test_channel_session_uses_event_time_for_backfill(self):
        with patch.dict(os.environ, self.env), patch.object(memsync, "refresh_live_state") as refresh, \
                patch.object(memsync, "ts", return_value="2026-11-09 18:03 KST"):
            p = memsync.P()
            original = Path(p.channel).read_text(encoding="utf-8").splitlines()[-1]
            memsync.tick(p, agent="grok", session="s2")
            refresh.reset_mock()
            with open(p.channel, "a", encoding="utf-8") as f:
                f.write(original.replace("18:01", "18:00").replace("sess=s1", "sess=unseen-old") + "\n")
                f.write("grok -> dot | INFO | timestamp missing sess=undated-old\n")
            result = memsync.tick(p)
            self.assertEqual(result["merged"]["channel"], 2)
            self.assertEqual(memsync.load_state(p)["grok"]["session"], "s2")
            self.assertEqual(result["signals"], [])
            refresh.assert_not_called()

            # A later observation can return to a known tag without duplicating the journal text.
            with open(p.channel, "a", encoding="utf-8") as f:
                f.write(original.replace("18:01", "18:04") + "\n")
            result = memsync.tick(p)
            self.assertEqual(result["merged"]["channel"], 0)
            self.assertEqual(memsync.load_state(p)["grok"]["session"], "s1")
            self.assertEqual(len(result["signals"]), 1)
            refresh.assert_called_once_with(p)

    def test_bom_first_line_ingested(self):
        # A UTF-8 BOM at byte 0 must not cost a source its first line.
        bom = b"\xef\xbb\xbf"
        Path(self.h, "DOT_OUTBOX.md").write_bytes(
            bom + "2026-11-10 dot -> grok | NOTE | BOM-OUTBOX-HEAD | f | e\n".encode("utf-8"))
        Path(self.h, "GROK_INBOX_FOR_DOT.md").write_bytes(
            bom + "## [t2u 2026-11-10T10:00:00+09:00] GrokBot -> dot | STEER | BOM-INBOX-HEAD\n- 내용\n".encode("utf-8"))
        Path(self.chan).write_bytes(
            bom + "[2026-11-09 18:00 KST] GrokBot -> dot | INFO | BOM-CHANNEL-HEAD | a | b\n".encode("utf-8"))
        Path(self.h, "API_FAIL_FOR_DOT.jsonl").write_bytes(
            bom + '{"provider":"prov","name":"mdl","reason":"boom","status":500}\n'.encode("utf-8"))
        rc, out, err = run(self.env, "tick")
        self.assertEqual(rc, 0, err)
        J = self.journal()
        texts = " ".join(e["text"] for e in J)
        self.assertIn("BOM-OUTBOX-HEAD", texts)
        self.assertIn("BOM-INBOX-HEAD", texts)
        self.assertIn("BOM-CHANNEL-HEAD", texts)
        self.assertTrue(any(e["kind"] == "API_FAIL" and "[prov/mdl]" in e["text"] for e in J), J)
        self.assertNotIn("\ufeff", json.dumps(J, ensure_ascii=False))

    def test_truncation_resets_offset_to_zero(self):
        # A source rewritten smaller than the stored offset re-baselines at byte 0:
        # the head is ingested (no skip) and entry-hash dedupe prevents double-emit.
        dup = "2026-11-01 dot -> grok | DONE | 예전 일 | x | y\n"
        big = "# outbox\n" + dup + "".join(
            "2026-11-02 dot -> grok | DONE | old-%02d | x | y\n" % i for i in range(40))
        self.w("DOT_OUTBOX.md", big)
        run(self.env, "tick")
        self.assertEqual(sum("예전 일" in e["text"] for e in self.journal()), 1)
        with patch.dict(os.environ, self.env), patch.object(memsync, "BACKFILL", 64):
            p = memsync.P()
            base = memsync.load_state(p)["offsets"]["outbox"]
            new = ("2026-11-10 dot -> grok | NOTE | TRUNC-HEAD | f | e\n" + dup +
                   "".join("# pad %02d\n" % i for i in range(40)) +
                   "2026-11-10 dot -> grok | NOTE | TRUNC-TAIL | f | e\n")
            Path(p.outbox).write_bytes(new.encode("utf-8"))
            self.assertGreater(base, os.path.getsize(p.outbox))
            self.assertGreater(os.path.getsize(p.outbox), 64)
            memsync.tick(p)
            texts = [e["text"] for e in self.journal()]
            self.assertTrue(any("TRUNC-HEAD" in t for t in texts), texts)
            self.assertTrue(any("TRUNC-TAIL" in t for t in texts), texts)
            self.assertEqual(sum("예전 일" in t for t in texts), 1)
            self.assertEqual(memsync.load_state(p)["offsets"]["outbox"], os.path.getsize(p.outbox))
            Path(p.outbox).write_bytes(b"")
            memsync.tick(p)  # fully truncated: no crash, nothing merged
            Path(p.outbox).write_bytes(
                "2026-11-11 dot -> grok | NOTE | REFILL | f | e\n".encode("utf-8"))
            memsync.tick(p)
            self.assertTrue(any("REFILL" in e["text"] for e in self.journal()))

    def test_empty_truncation_persists_zero_offset_before_refill(self):
        # Empty truncation on tick N must persist cursor=0 so a tick N+1 refill
        # >= the old offset does not skip the replacement first line.
        first = "2026-11-10 dot -> grok | NOTE | BEFORE-EMPTY | f | e\n"
        second = "2026-11-11 dot -> grok | NOTE | REFILL-EXACT | f | e\n"
        self.assertGreaterEqual(len(second.encode("utf-8")), len(first.encode("utf-8")))
        self.w("DOT_OUTBOX.md", first)
        run(self.env, "tick")
        self.w("DOT_OUTBOX.md", "")
        run(self.env, "tick")
        with patch.dict(os.environ, self.env):
            self.assertEqual(memsync.load_state(memsync.P())["offsets"]["outbox"], 0)
        self.w("DOT_OUTBOX.md", second)
        run(self.env, "tick")
        texts = [e["text"] for e in self.journal()]
        self.assertTrue(any("REFILL-EXACT" in t for t in texts), texts)


class PromotionProjectionTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.repo = os.path.join(self.d, "repo")
        self.home = os.path.join(self.d, "home")
        self.tmp = os.path.join(self.d, "temp")
        os.makedirs(os.path.join(self.repo, "data", "agent-handoff"))
        os.makedirs(os.path.join(self.home, "Downloads"))
        os.makedirs(self.tmp)
        self.env = dict(os.environ, MEMSYNC_REPO=self.repo, MEMSYNC_HOME=self.home, MEMSYNC_TEMP=self.tmp,
                        MEMSYNC_NO_CHANNEL="1", PYTHONIOENCODING="utf-8")

    def test_prepared_only_no_effect_commit_replay_and_conflict(self):
        # 1. Prepared-only has no active effect on materialized projection
        rc, out, err = run(self.env, "promote", "--agent", "dot", "--tx-id", "tx-1", "--target-id", "fluid.brief",
                           "--kind", "fluid_parameter", "--candidate-id", "cand-1", "--if-revision", "0",
                           "--text", "Use compact brief profile", "--evidence", "ev-1,ev-2",
                           "--payload-json", '{"briefProfile":"compact"}', "--phase", "prepare")
        self.assertEqual(rc, 0, err)
        res = json.loads(out)
        self.assertTrue(res["prepared"])
        self.assertFalse(res["committed"])
        _, p_out, _ = run(self.env, "promotions", "--json")
        self.assertEqual(json.loads(p_out)["active"], {})
        self.assertEqual(json.loads(p_out)["pendingPrepared"], ["tx-1"])

        # 2. Input mismatch against prepared tx returns conflict
        rc, out, _ = run(self.env, "promote", "--agent", "dot", "--tx-id", "tx-1", "--target-id", "fluid.brief",
                           "--kind", "fluid_parameter", "--candidate-id", "cand-1", "--if-revision", "0",
                           "--text", "Different tampered text", "--evidence", "ev-1,ev-2",
                           "--payload-json", '{"briefProfile":"compact"}', "--phase", "commit")
        self.assertEqual(rc, 4)
        self.assertEqual(json.loads(out)["reason"], "tx_conflict")

        # 3. Valid commit activates revision 1 and deterministic replay returns same receipt
        rc, out, err = run(self.env, "promote", "--agent", "dot", "--tx-id", "tx-1", "--target-id", "fluid.brief",
                           "--kind", "fluid_parameter", "--candidate-id", "cand-1", "--if-revision", "0",
                           "--text", "Use compact brief profile", "--evidence", "ev-1,ev-2",
                           "--payload-json", '{"briefProfile":"compact"}', "--phase", "commit")
        self.assertEqual(rc, 0, err)
        res1 = json.loads(out)
        self.assertTrue(res1["committed"])
        self.assertTrue(res1["materialized"])
        self.assertEqual(res1["revision"], 1)

        rc, out, _ = run(self.env, "promote", "--agent", "dot", "--tx-id", "tx-1", "--target-id", "fluid.brief",
                           "--kind", "fluid_parameter", "--candidate-id", "cand-1", "--if-revision", "99",
                           "--text", "Use compact brief profile", "--evidence", "ev-1,ev-2",
                           "--payload-json", '{"briefProfile":"compact"}')
        self.assertEqual(rc, 0)
        res_rep = json.loads(out)
        self.assertTrue(res_rep["replayed"])
        self.assertEqual(res_rep["receipt"], res1["receipt"])

        # 4. Stale expected revision on a new tx is rejected
        rc, out, _ = run(self.env, "promote", "--agent", "dot", "--tx-id", "tx-2", "--target-id", "fluid.brief",
                           "--kind", "fluid_parameter", "--candidate-id", "cand-2", "--if-revision", "0",
                           "--text", "Competing write")
        self.assertEqual(rc, 4)
        self.assertEqual(json.loads(out)["reason"], "revision_conflict")

    def test_unmaterialized_recovery_expiry_supersession_and_rollback(self):
        # Simulate crash right after COMMITTED journal append (promotions.json missing/deleted)
        rc, out, err = run(self.env, "promote", "--agent", "dot", "--tx-id", "tx-a", "--target-id", "note.one",
                           "--kind", "shared_memory_note", "--candidate-id", "cand-a", "--if-revision", "0",
                           "--text", "First vetted note")
        self.assertEqual(rc, 0, err)
        promo_file = os.path.join(self.repo, "data", "agent-handoff", "shared-memory", "promotions.json")
        os.remove(promo_file)
        rc, _, err = run(self.env, "tick")
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.path.isfile(promo_file))
        proj = json.loads(Path(promo_file).read_text(encoding="utf-8"))
        self.assertEqual(proj["active"]["note.one"]["txId"], "tx-a")

        # Promote v2 then roll back to tx-a while keeping historical journal records
        rc, out, err = run(self.env, "promote", "--agent", "dot", "--tx-id", "tx-b", "--target-id", "note.one",
                           "--kind", "shared_memory_note", "--candidate-id", "cand-b", "--if-revision", "1",
                           "--text", "Second trial note")
        self.assertEqual(rc, 0, err)
        rc, out, err = run(self.env, "supersede", "--agent", "dot", "--tx-id", "tx-rb", "--target-id", "note.one",
                           "--target-tx-id", "tx-b", "--restore-tx-id", "tx-a", "--status", "ROLLED_BACK",
                           "--kind", "shared_memory_note", "--candidate-id", "cand-b", "--if-revision", "2",
                           "--reason", "guard-breach", "--receipt-ref", "sha256-deadbeef")
        self.assertEqual(rc, 0, err)
        rb = json.loads(out)
        self.assertEqual(rb["revision"], 3)
        self.assertEqual(rb["projection"]["active"]["note.one"]["txId"], "tx-a")
        self.assertEqual(rb["projection"]["active"]["note.one"]["revision"], 3)
        self.assertEqual(rb["projection"]["historyCount"], 3)

        # Past-expiry promotion is filtered from active projection without erasing history
        rc, out, err = run(self.env, "promote", "--agent", "dot", "--tx-id", "tx-exp", "--target-id", "note.exp",
                           "--kind", "shared_memory_note", "--candidate-id", "cand-exp", "--if-revision", "0",
                           "--text", "Expired entry", "--expires-at", "2020-01-01T00:00:00Z")
        self.assertEqual(rc, 0, err)
        exp_proj = json.loads(out)["projection"]
        self.assertNotIn("note.exp", exp_proj["active"])
        self.assertEqual(len(exp_proj["expired"]), 1)
        self.assertEqual(exp_proj["expired"][0]["txId"], "tx-exp")

        # Concurrent writer LockBusy fails cleanly without corrupting journal
        with patch.dict(os.environ, self.env):
            p = memsync.P()
            with patch.object(memsync, "Lock", side_effect=memsync.LockBusy("busy")):
                rc, res = memsync._promo_tx(p, agent="dot", op="promote", tx_id="tx-busy", target_id="note.one",
                                            promo_kind="shared_memory_note", candidate_id="c", if_revision=3,
                                            text="blocked")
        self.assertEqual(rc, 5)
        self.assertEqual(res["reason"], "storage_busy")


if __name__ == "__main__":
    unittest.main()
