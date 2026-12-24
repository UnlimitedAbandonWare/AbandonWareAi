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

    def checkpoint(self, version, text, code=0, session="project", *extra):
        rc, out, err = run(self.env, "progress", "--agent", "codex", "--task", "case-7",
                           "--session", session, "--checkpoint", "--if-version", str(version),
                           "--text", text, *extra)
        self.assertEqual(rc, code, err)
        return json.loads(out)

    def test_development_resume_uses_one_reviewed_task_and_current_revision(self):
        first = self.checkpoint(0, "[dev-next] A passed, next B")
        corrected = self.checkpoint(1, "[dev-next] A passed, next C")
        self.assertEqual(corrected["receipt"], self.checkpoint(2, "[dev-next] A passed, next C")["receipt"])
        self.assertEqual(self.checkpoint(0, "[dev-next] A passed, next B")["receipt"], first["receipt"])
        cmd = ("progress", "--agent", "codex", "--session", "fixture", "--task", "unrelated",
               "--checkpoint", "--if-version", "0", "--text", "unrelated-only")
        self.assertEqual(run(self.env, *cmd)[0], 0)
        with patch.dict(os.environ, self.env):
            for text in ("아까 하던 개발 이어서 해 줘", "[SD개발] demo-1에서 아까 하던 개발 이어서 해 줘"):
                hint = memsync.project_hint(self.repo, self.repo, text)
                self.assertIn("--receipt " + corrected["receipt"]["id"], hint)
                self.assertNotIn("next C", hint)
            self.assertNotIn("--receipt", memsync.project_hint(self.repo, self.repo, "continue"))
            self.assertIsNone(memsync.project_hint(self.repo, self.home, text))
            self.assertIsNone(memsync.project_hint(self.repo, self.repo, "[SD접수] 문안 작성 | case-7 이어서"))
            self.assertIsNone(memsync.project_hint(self.repo, self.repo, "아까 하던 개발 이어서 해 줘. 아니 그만"))
            self.assertIsNone(memsync.project_hint(self.repo, self.repo, "로그: [SD개발] case-7 이어서"))
            for data in ("다음 회의 안건을 한 줄로 정리해 줘.", "이전 달력을 보여 줘.", "중복 단어를 찾아 줘.",
                         "화면: [SD개발] case-7 이어서", "“[SD개발] case-7 이어서”",
                         "다음 문구를 번역: [SD개발] case-7 이어서", "아까 하던 개발 이어서 해 줘. 잠깐만.",
                         "case-7 계속. 여기서 멈춰 주세요.", "case-7 이어서. 아니; 그만해 줘",
                         '"case-7 작업을 이어서 해 줘"', "“case-7 작업을 이어서 해 줘”",
                         "[SD개발] case-7 작업을 이어서 해 줘. 일단 중단해 주세요.",
                         "case-7 작업을 이어서 해 줘. 여기까지 하고 기다려 주세요.",
                         "[SD개발] case-7 작업을 이어서 해 줘. 더 진행하지 마.",
                         "case-7 재미있는 이름이네.", "[SD개발] case-7 수정해 줘. 아니, 수정하지 마."):
                with self.subTest(data=data):
                    self.assertIsNone(memsync.project_hint(self.repo, self.repo, data))
        result = self.resume_view()
        self.assertEqual(result["id"], corrected["receipt"]["id"])
        self.assertEqual(result["revision"], 2)
        self.assertNotIn("unrelated", str(result))
        self.assertEqual(self.resume_view(self.home, 4), {"status": "HOLD"})
        self.checkpoint(2, "work complete")
        self.assertEqual(self.resume_view(code=4), {"status": "HOLD"})

    def resume_view(self, cwd=None, code=0):
        r = subprocess.run([sys.executable, "-B", MS, "print", "--agent", "codex",
                            "--resume-development", "--current-only"],
                           cwd=cwd or self.repo, env=self.env, capture_output=True)
        self.assertEqual(r.returncode, code, r.stderr)
        return json.loads(r.stdout)

    def test_development_view_is_read_only_and_stops_on_unreviewed_input(self):
        receipt = self.checkpoint(0, "[dev-next] check input")["receipt"]["id"]
        folder = Path(self.repo, "var/project-bridge")
        folder.mkdir(parents=True)
        with patch.dict(os.environ, self.env):
            lock = Path(memsync.P().lock)
            stamp = lock.stat().st_mtime_ns
            self.assertEqual(self.resume_view()["id"], receipt)
            self.assertEqual(lock.stat().st_mtime_ns, stamp)
            bridge = folder / "Context-Bridge-20261224.md"
            bridge.write_text(f"## 2026-12-24 13:59 KST chatgpt_dot {receipt}\nUNREVIEWED\n", encoding="utf8")
            self.assertEqual(self.resume_view(code=4), {"status": "HOLD"})

    def test_parallel_development_checkpoints_do_not_choose_by_time(self):
        self.checkpoint(0, "[dev-next] check A")
        self.assertEqual(run(self.env, "progress", "--agent", "codex", "--session", "fixture",
                             "--task", "second", "--checkpoint", "--if-version", "0",
                             "--text", "[dev-next] check B")[0], 0)
        self.assertEqual(self.resume_view(code=4), {"status": "HOLD"})
        with patch.dict(os.environ, self.env):
            hint = memsync.project_hint(self.repo, self.repo, "아까 하던 개발 이어서 해 줘")
            self.assertNotIn("--receipt", hint)

    def test_checkpoint_noop_recovery_and_out_of_order(self):
        first = self.checkpoint(0, "first decision")
        Path(self.h, "MEMORY_FOR_DOT.md").write_text("obsolete", encoding="utf8")
        same = self.checkpoint(1, " first    decision ")
        self.assertTrue(same["replayed"] and same["materialized"])
        self.assertIn("first decision", Path(self.h, "MEMORY_FOR_DOT.md").read_text(encoding="utf8"))
        self.assertEqual(first["receipt"], same["receipt"])
        self.checkpoint(1, "corrected next step")
        self.assertEqual(self.checkpoint(0, "first decision")["currentVersion"], 2)
        self.assertEqual(self.checkpoint(1, "stale", 4)["reason"], "version_conflict")
        rc, out, err = run(self.env, "print", "--agent", "codex", "--receipt", first["receipt"]["id"])
        self.assertEqual(rc, 0, err)
        self.assertIn("corrected next step", out)
        self.assertNotIn("first decision", out)
        self.assertNotIn("corrected next step", run(self.env, "print", "--receipt", "0"*16)[1])
        self.assertEqual(len(self.journal()), 2)

    def test_checkpoint_rejects_ambiguous_and_lossy_updates(self):
        self.checkpoint(0, "first")
        self.assertEqual(self.checkpoint(0, "writer two", 4, "other")["reason"], "writer_conflict")
        for value in ("x"*301, "x"*300 + " NOT approved"):
            self.assertEqual(self.checkpoint(1, value, 2)["reason"], "invalid_packet")
        self.assertEqual(self.checkpoint(1, "append", 2, "project", "--on-conflict", "rebase-append")["reason"],
                         "invalid_packet")
        self.assertEqual(len(self.journal()), 1)

    def test_current_view_excludes_writer_unrelated_tasks_and_unverified_data(self):
        def view(*args):
            rc, raw, _ = run(self.env, "print", "--agent", "codex", "--current-only", *args)
            return rc, json.loads(raw)
        selected = ("--task", "case-7")
        hold = (4, {"status": "HOLD"})
        self.assertEqual(view(), hold)
        self.assertEqual(view(*selected), hold)
        head = self.checkpoint(0, "reviewed")["receipt"]["id"]
        self.assertEqual(view("--task", "other"), hold)
        self.assertEqual(view(*selected), (0, {"id": head, "revision": 1, "text": "reviewed"}))
        f = Path(self.repo, "var/project-bridge/Context-Bridge-20261224.md")
        f.parent.mkdir(parents=True)
        f.write_text(f"## 2026-12-24 14:05 KST chatgpt_dot {head}\nPRIVATE_PROPOSAL\n", encoding="utf8")
        self.assertEqual(view(*selected), hold)

    def test_managed_task_rejects_legacy_overwrite_without_changing_other_tasks(self):
        self.checkpoint(0, "managed task")
        for session, version in (("project", 1), ("other", 0)):
            rc, out, _ = run(self.env, "progress", "--agent", "codex", "--task", "case-7",
                             "--session", session, "--event", "older", "--if-version", str(version),
                             "--text", "unreviewed")
            self.assertEqual(rc, 4)
            self.assertEqual(json.loads(out)["reason"], "checkpoint_required")
        self.assertEqual(self.checkpoint(1, "next step")["currentVersion"], 2)

    def test_bridge_is_a_proposal_until_review_then_old_base_cannot_loop(self):
        one = self.checkpoint(0, "verified baseline")["receipt"]["id"]
        folder = Path(self.repo, "var/project-bridge")
        folder.mkdir(parents=True)
        f = folder / "Context-Bridge-20261224.md"
        section = f"## 2026-12-24 13:59 KST chatgpt_dot {one}\nPRIVATE_PROPOSAL\n"
        f.write_text(section + section, encoding="utf8")
        with patch.dict(os.environ, self.env):
            hint = memsync.project_hint(self.repo, self.repo, "이어서")
            self.assertIn("review", hint)
            self.assertNotIn("PRIVATE_PROPOSAL", hint)
        def read():
            return run(self.env, "print", "--agent", "codex", "--receipt", one)[1]
        out = read()
        self.assertEqual(out.count("PRIVATE_PROPOSAL"), 1)
        self.assertIn("UNVERIFIED", out)
        digest = out.split("review-sha256=")[1][:64]
        self.assertEqual(self.checkpoint(1, "blind", 4)["reason"], "review_required")
        self.assertEqual(self.checkpoint(1, "blind", 4, "project", "--review", "0"*64)["reason"], "review_required")
        f.write_text(section + section.replace("PRIVATE_PROPOSAL", "conflict"), encoding="utf8")
        self.assertIn("HOLD", read())
        self.assertEqual(self.checkpoint(1, "blind", 4, "project", "--review", digest)["reason"], "review_required")
        f.write_text(section, encoding="utf8")
        self.checkpoint(1, "verified correction", 0, "project", "--review", digest)
        self.assertIn("verified correction", read())
        self.assertNotIn("PRIVATE_PROPOSAL", read())
        self.assertEqual(len(self.journal()), 2)
        self.assertNotIn("PRIVATE_PROPOSAL", json.dumps(self.journal()))

    def test_legacy_proposal_is_not_bypassed_or_partially_reviewed(self):
        cmd = ("progress", "--agent", "codex", "--task", "case-7", "--session", "project", "--text", "base")
        old = json.loads(run(self.env, *cmd, "--event", "old", "--if-version", "0")[1])["receipt"]["id"]
        f = Path(self.repo, "var/project-bridge/Context-Bridge-20261224.md")
        f.parent.mkdir(parents=True)
        def send(base, count):
            f.write_text("".join(f"## 2026-12-24 14:05 KST chatgpt_dot {base}\n{i} " + "가"*295 + "\n"
                                 for i in range(count)), encoding="utf8")
            return run(self.env, "print", "--receipt", base)[1]
        out = send(old, 30)
        self.assertNotIn("review-sha256=", out)
        self.assertIn("HOLD", out)
        self.assertEqual(self.checkpoint(1, "blind", 4)["reason"], "bridge_unavailable")
        out = send(old, 2)
        self.assertEqual(out.count("가"*295), 2)
        rc, result, _ = run(self.env, *cmd, "--event", "bypass", "--if-version", "1")
        self.assertEqual(rc, 4)
        self.assertEqual(json.loads(result)["reason"], "review_required")
        review = out.split("review-sha256=")[1][:64]
        new = self.checkpoint(1, "reconciled", 0, "project", "--review", review)["receipt"]["id"]
        self.assertNotIn("review-sha256=", send(new, 2))

    def test_codex_ack_is_local_even_without_print_and_never_returns_as_work(self):
        rc, _, err = run(self.env, "tick")
        self.assertEqual(rc, 0, err)
        rc, note, err = run(self.env, "note", "--agent", "grok", "--kind", "PLAN",
                            "--session", "sender", "--text", "Synthetic pending review")
        self.assertEqual(rc, 0, err)
        rc, raw, err = run(self.env, "tick", "--agent", "codex", "--session", "reader")
        self.assertEqual(rc, 0, err)
        ack = next(e for e in self.journal() if e["id"] == json.loads(raw)["ack"])
        self.assertIn(json.loads(note)["id"], ack["ref"])
        self.assertEqual((ack["agent"], ack["session"]), ("dot", "reader"))
        self.assertEqual(ack.get("receiptScope"), "local-journal")
        self.assertEqual(ack.get("requestedAgent"), "codex")
        self.assertNotIn("Read receipt", ack["text"])
        rc, raw, err = run(self.env, "tick", "--agent", "dot", "--session", "reader")
        self.assertEqual(rc, 0, err)
        self.assertIsNone(json.loads(raw)["ack"])
        rc, digest, err = run(self.env, "print", "--agent", "grok", "--session", "sender")
        self.assertEqual(rc, 0, err)
        self.assertIn("web receipt and application unverified", digest)
        self.assertNotIn(ack["id"], digest.split("## Peer unread", 1)[1].split("\n## ", 1)[0])

    def test_reviewed_correction_is_first_for_a_fresh_reader_after_late_replay(self):
        def record(event, expected, text, code=0):
            rc, raw, err = run(self.env, "progress", "--task", "review", "--agent", "codex",
                               "--session", "reviewer", "--event", event, "--if-version",
                               str(expected), "--text", text)
            self.assertEqual(rc, code, err)
            return json.loads(raw)

        first = record("original", 0, "Sample missing")
        second = record("correction", 1, "Sample restored, verify replay")
        self.assertEqual(record("correction", 1, "Sample restored, verify replay")["receipt"], second["receipt"])
        self.assertEqual(record("original", 0, "Sample missing")["receipt"], first["receipt"])
        self.assertEqual(record("correction", 1, "Other content", 4)["reason"], "event_conflict")
        conflict = record("competing", 1, "Other decision", 4)
        self.assertEqual(conflict["reason"], "version_conflict")
        self.assertEqual(conflict["currentVersion"], 2)
        rc, digest, err = run(self.env, "print", "--agent", "codex", "--session", "fresh")
        self.assertEqual(rc, 0, err)
        self.assertLess(digest.index("Sample restored"), digest.index("Sample missing"))
        self.assertEqual([e["revision"] for e in self.journal() if e.get("task") == "review"], [1, 2])

    def test_old_digest_cannot_hide_correction_and_replay_repairs_cache(self):
        args = ("progress", "--agent", "codex", "--session", "reviewer", "--task", "review")
        first = ("--event", "old", "--if-version", "0", "--text", "Missing sample")
        second = ("--event", "new", "--if-version", "1", "--text", "Restored sample")
        self.assertEqual(run(self.env, *args, *first)[0], 0)
        digest = Path(self.h, "MEMORY_FOR_DOT.md")
        old = digest.read_bytes()
        self.assertEqual(run(self.env, *args, *second)[0], 0)
        digest.write_bytes(old)
        rc, text, err = run(self.env, "print", "--agent", "codex")
        self.assertEqual(rc, 0, err)
        self.assertIn("Restored sample", text)
        self.assertIn("projection=stale", text)
        self.assertEqual(digest.read_bytes(), old)
        rc, raw, err = run(self.env, *args, *second)
        self.assertEqual(rc, 0, err)
        self.assertTrue(json.loads(raw)["replayed"])
        self.assertIn(b"Restored sample", digest.read_bytes())
        self.assertEqual(len(self.journal()), 2)

    def test_print_holds_on_journal_rollback_instead_of_reviving_old_work(self):
        args = ("progress", "--agent", "codex", "--session", "reviewer", "--task", "review")
        journal = Path(self.h, "shared-memory", "journal.jsonl")
        self.assertEqual(run(self.env, *args, "--event", "a", "--if-version", "0", "--text", "Redo E1")[0], 0)
        old = journal.read_bytes()
        self.assertEqual(run(self.env, *args, "--event", "b", "--if-version", "1", "--text", "E1 passed")[0], 0)
        full = journal.read_bytes()
        digest = Path(self.h, "MEMORY_FOR_DOT.md")
        good = digest.read_bytes()
        journal.write_bytes(old)
        for reader in ((), ("--session", "fresh")):
            rc, text, err = run(self.env, "print", "--agent", "codex", *reader)
            self.assertEqual(rc, 0, err)
            self.assertNotIn("Redo E1", text)
            self.assertIn("projection=stale", text)
            self.assertIn("journal_corrupt", text)
        self.assertEqual(journal.read_bytes(), old)
        self.assertEqual(digest.read_bytes(), good)
        journal.write_bytes(full)
        self.assertIn("E1 passed", run(self.env, "print", "--agent", "codex")[1])

    def test_resume_after_unrelated_traffic_keeps_writer_streams_separate(self):
        def save(task, session, event, version, text):
            rc, _, err = run(self.env, "progress", "--agent", "codex", "--session", session,
                             "--task", task, "--event", event, "--if-version", str(version), "--text", text)
            self.assertEqual(rc, 0, err)

        save("sample", "one", "a", 0, "Outdated decision")
        save("sample", "one", "b", 1, "Verified correction")
        save("sample", "two", "c", 0, "Separate opinion")
        save("sample-other", "one", "d", 0, "Different task")
        with patch.dict(os.environ, self.env):
            journal = memsync.Journal(memsync.P())
            for i in range(32):
                journal.add("grok", "NOTE", f"Unrelated note {i}", "fixture")
            journal.flush()
        before = self.journal()
        args = ("print", "--agent", "codex", "--session", "reader")
        self.assertIn("Verified correction", run(self.env, *args)[1])
        rc, text, err = run(self.env, *args, "--task", "sample")
        self.assertEqual(rc, 0, err)
        self.assertIn("dot/one task=sample rev=2", text)
        self.assertIn("Verified correction", text)
        self.assertIn("dot/two task=sample rev=1", text)
        self.assertIn("Separate opinion", text)
        for excluded in ("Outdated decision", "Unrelated note", "Different task"):
            self.assertNotIn(excluded, text)
        self.assertIn("No matching progress", run(self.env, *args, "--task", "unknown")[1])
        self.assertEqual(before, self.journal())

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
