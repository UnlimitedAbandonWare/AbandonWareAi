#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for scripts/grok_agy_intake.py -- all fixtures in temp dirs."""
import json, os, subprocess, sys, tempfile, time, types, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scripts.grok_agy_intake as gi

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "grok_agy_intake.py"


def mk_args(tmp, **kw):
    tmp = Path(tmp)
    a = types.SimpleNamespace(
        sessions_dir=str(tmp / "sessions"), outbox=str(tmp / "outbox"),
        repo=str(tmp / "repo"), runs=str(tmp / "runs"),
        ledger=str(tmp / "state" / "grok-intake.json"),
        briefs_copy=str(tmp / "state" / "briefs"),
        kick_state=str(tmp / "state" / "kick.json"), kick_cmd="",
        no_kick=True, live=False, dry_run=False, bootstrap=False,
        grace_min=0.0, quiet_sec=0.0, once=True,
    )
    for k, v in kw.items():
        setattr(a, k, v)
    for d in (a.sessions_dir, a.outbox, a.repo, a.runs):
        Path(d).mkdir(parents=True, exist_ok=True)
    return a


def turn_user(pi, text, synth=None):
    o = {"type": "user", "prompt_index": pi,
         "content": [{"type": "text", "text": "<user_query>\n%s\n</user_query>" % text}]}
    if synth:
        o["synthetic_reason"] = synth
    return o


def add_session(sdir, cwd, sid, events, created_at="2026-11-25T00:00:00Z", mtime=None, summary=True):
    d = Path(sdir) / gi.encode_cwd(cwd) / sid
    d.mkdir(parents=True, exist_ok=True)
    chat = d / "chat_history.jsonl"
    chat.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n", encoding="utf-8")
    if summary:
        (d / "summary.json").write_text(json.dumps(
            {"info": {"id": sid, "cwd": cwd}, "created_at": created_at}), encoding="utf-8")
    if mtime is not None:
        os.utime(chat, (mtime, mtime))
    return chat


class TestClassify(unittest.TestCase):
    def test_imperative_and_action(self):
        self.assertEqual(gi.classify("scripts/foo.py 수정해줘")[0], True)
        self.assertEqual(gi.classify("fix the parser")[0], True)
        self.assertEqual(gi.classify("전체 구조를 분석해 보고서 작성")[0], True)

    def test_skips(self):
        self.assertEqual(gi.classify("이게 뭐야?")[0], False)
        self.assertEqual(gi.classify("안녕")[0], False)
        self.assertEqual(gi.classify("그거 수정해줘 [no-devin]")[0], False)
        self.assertEqual(gi.classify("PASTE_DEVIN_grok-01-foo_20261125-120000-abcd.txt 내용")[0], False)
        self.assertEqual(gi.classify("[GROK-AUTO] tick")[0], False)

    def test_private_input(self):
        self.assertEqual(gi.grok_classify("fix it, api_key=sk-abcdefghijklmnop1234")[0], False)
        self.assertEqual(gi.grok_classify("fix it")[0], True)

    def test_is_chitchat(self):
        self.assertTrue(gi.is_chitchat("ㅋㅋㅋ"))
        self.assertTrue(gi.is_chitchat("안녕"))
        self.assertFalse(gi.is_chitchat("ㄱㄱ"))
        self.assertFalse(gi.is_chitchat("빌드 해줘"))


class TestParsing(unittest.TestCase):
    def test_user_inputs(self):
        ev = [
            {"type": "system", "content": "sys"},
            {"type": "user", "content": [{"type": "text", "text": "<user_info> injected"}]},
            turn_user(0, "first ask"),
            turn_user(1, "synthetic", synth="system_reminder"),
            turn_user(2, "second ask"),
            {"type": "reasoning", "encrypted_content": "x"},
            {"type": "assistant", "content": "answer"},
            {"type": "tool_result", "content": "out", "tool_call_id": "c1"},
        ]
        ui = gi.user_inputs(ev)
        self.assertEqual([(u["step"], u["text"]) for u in ui], [(0, "first ask"), (2, "second ask")])
        self.assertEqual(ui[1]["pos"], 4)

    def test_unwrap_and_string_content(self):
        ui = gi.user_inputs([{"type": "user", "prompt_index": 0, "content": "plain text"}])
        self.assertEqual(ui[0]["text"], "plain text")
        ui = gi.user_inputs([{"type": "user", "prompt_index": 0,
                              "content": [{"type": "text", "text": "<user_query>\nhi there\n"}]}])
        self.assertEqual(ui[0]["text"], "hi there")

    def test_scan_sessions_skip_and_decode(self):
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td) / "s"
            keep = r"C:\proj\demo"
            add_session(sdir, keep, "sid-1", [turn_user(0, "hello")])
            add_session(sdir, r"C:\grokbot-tools\grok-telegram\work", "sid-2", [turn_user(0, "tg")])
            add_session(sdir, r"C:\tmp\x\grok-work", "sid-3", [turn_user(0, "w")])
            add_session(sdir, r"C:\proj\work", "sid-4", [turn_user(0, "w2")])
            # encoded dir name innocuous but summary cwd is a work session -> skipped too
            d = Path(sdir) / gi.encode_cwd(r"C:\proj\ok") / "sid-5"
            d.mkdir(parents=True)
            (d / "chat_history.jsonl").write_text(json.dumps(turn_user(0, "x")) + "\n", encoding="utf-8")
            (d / "summary.json").write_text(json.dumps({"info": {"id": "sid-5", "cwd": r"C:\a\grok-work"}}), encoding="utf-8")
            res = gi.scan_sessions(str(sdir))
            self.assertEqual([s["sid"] for s in res], ["sid-1"])
            self.assertEqual(res[0]["cwd"], keep)

    def test_scan_sessions_old_mtime_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td) / "s"
            add_session(sdir, r"C:\proj", "sid-old", [turn_user(0, "x")], mtime=time.time() - 80 * 3600)
            self.assertEqual(gi.scan_sessions(str(sdir)), [])


class TestSplitAndPaths(unittest.TestCase):
    def test_split_heading_numbered_size_single(self):
        m, pre, s = gi.split_text("intro\n# A\n" + "a" * 200 + "\n# B\n" + "b" * 200)
        self.assertEqual((m, len(s)), ("heading", 2))
        m, _, s = gi.split_text("do\n1. " + "a" * 200 + "\n2. " + "b" * 200)
        self.assertEqual((m, len(s)), ("numbered", 2))
        m, _, s = gi.split_text(("para " + "x" * 700 + "\n\n") * 3)
        self.assertEqual(m, "size")
        m, _, s = gi.split_text("short text")
        self.assertEqual((m, len(s)), ("single", 1))

    def test_merge_to_limit(self):
        text = "\n".join("# sec%d\n%s" % (i, "x" * 200) for i in range(8))
        m, _, s = gi.split_text(text, limit=3)
        self.assertEqual(m, "heading")
        self.assertLessEqual(len(s), 3)

    def test_repoindex(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            (repo / "scripts").mkdir(parents=True)
            (repo / "a" / "b").mkdir(parents=True)
            (repo / "scripts" / "f.py").write_text("x")
            (repo / "a" / "dup.py").write_text("x")
            (repo / "a" / "b" / "dup.py").write_text("x")
            (repo / "scripts" / "auth.json").write_text("{}")
            (repo / ".env").write_text("x")
            ri = gi.RepoIndex(str(repo))
            self.assertEqual(ri.resolve("f.py"), ("scripts/f.py", "ok"))
            self.assertEqual(ri.resolve("scripts/f.py")[0], "scripts/f.py")
            self.assertEqual(ri.resolve(str(repo / "scripts" / "f.py"))[0], "scripts/f.py")
            self.assertIsNone(ri.resolve("dup.py")[0])                      # ambiguous
            self.assertIsNone(ri.resolve("nope.py")[0])                     # missing
            self.assertIsNone(ri.resolve(str(Path(td) / "outside.py"))[0])  # outside
            self.assertIsNone(ri.resolve("auth.json")[0])                   # protected
            self.assertIsNone(ri.resolve(".env")[0])                        # protected
            self.assertIsNone(ri.resolve("scripts")[0])                     # not-a-file

    def test_extract_paths_disjoint(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            (repo / "s").mkdir(parents=True)
            (repo / "s" / "f.py").write_text("x")
            ri = gi.RepoIndex(str(repo))
            res, rej = gi.extract_paths("fix s/f.py and also s/f.py plus ghost.py", ri)
            self.assertEqual(res, ["s/f.py"])
            self.assertTrue(any("ghost.py" in r for r in rej))

    def test_grok_delegated(self):
        ev = [turn_user(0, "do it"),
              {"type": "assistant", "content": "", "tool_calls": [
                  {"id": "c1", "name": "run_command", "arguments": "{\"cmd\": \"devin_dispatch.ps1\"}"}]},
              turn_user(1, "next")]
        self.assertTrue(gi.grok_delegated(ev, 0, 2))
        self.assertFalse(gi.grok_delegated(ev, 2, len(ev)))
        ev2 = [turn_user(0, "do it"), {"type": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "name": "read_file", "arguments": "{}"}]}]
        self.assertFalse(gi.grok_delegated(ev2, 0, len(ev2)))


class TestRunOnce(unittest.TestCase):
    def _repo(self, tmp):
        repo = Path(tmp) / "repo"
        (repo / "scripts").mkdir(parents=True, exist_ok=True)
        (repo / "docs").mkdir(parents=True, exist_ok=True)
        (repo / "scripts" / "foo.py").write_text("x")
        (repo / "docs" / "bar.md").write_text("x")
        return repo

    def test_bootstrap_then_queue_file_disjoint(self):
        with tempfile.TemporaryDirectory() as td:
            a = mk_args(td)
            repo = self._repo(td)
            cwd = str(repo)
            chat = add_session(a.sessions_dir, cwd, "sid-boot",
                               [{"type": "system", "content": "s"}, turn_user(0, "old ask")])
            a.live = True
            a.bootstrap = True
            self.assertEqual(gi.run_once(a), 0)                       # bootstrap
            self.assertEqual(list(Path(a.outbox).glob("PASTE_DEVIN_grok-*.txt")), [])
            a.bootstrap = False
            ev = [{"type": "system", "content": "s"}, turn_user(0, "old ask"),
                  turn_user(1, "파일 두 개 고쳐줘\n\n# 첫째\nscripts/foo.py 를 수정해줘. " + "x" * 120 +
                           "\n\n# 둘째\ndocs/bar.md 도 수정해줘. " + "y" * 120)]
            chat.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in ev) + "\n", encoding="utf-8")
            old = time.time() - 3600
            os.utime(chat, (old, old))
            self.assertEqual(gi.run_once(a), 0)                       # queue
            briefs = sorted(Path(a.outbox).glob("PASTE_DEVIN_grok-*.txt"))
            self.assertEqual(len(briefs), 2)
            body1 = briefs[0].read_text(encoding="utf-8-sig")
            body2 = briefs[1].read_text(encoding="utf-8-sig")
            self.assertIn("owner: grok", body1)
            self.assertIn("QUEUED #6", body1)
            scope1 = [l for l in body1.splitlines() if "수정 허용:" in l][0]
            scope2 = [l for l in body2.splitlines() if "수정 허용:" in l][0]
            self.assertIn("scripts/foo.py", scope1)
            self.assertNotIn("docs/bar.md", scope1)        # file-disjoint
            self.assertIn("docs/bar.md", scope2)
            self.assertNotIn("scripts/foo.py", scope2)
            L = json.loads(Path(a.ledger).read_text(encoding="utf-8"))
            self.assertEqual(len([d for d in L["decisions"].values() if d["status"] == "queued"]), 1)
            self.assertEqual(len(L["briefs"]), 2)
            n = len(list(Path(a.outbox).glob("PASTE_DEVIN_grok-*.txt")))
            self.assertEqual(gi.run_once(a), 0)                       # idempotent
            self.assertEqual(len(list(Path(a.outbox).glob("PASTE_DEVIN_grok-*.txt"))), n)

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            a = mk_args(td, live=False, dry_run=True)
            repo = self._repo(td)
            add_session(a.sessions_dir, str(repo), "sid-dry",
                        [{"type": "system", "content": "s"}, turn_user(0, "fix scripts/foo.py")],
                        mtime=time.time() - 3600)
            self.assertEqual(gi.run_once(a), 0)                       # bootstrap (dry)
            self.assertFalse(Path(a.ledger).exists())
            self.assertEqual(list(Path(a.outbox).glob("*.txt")), [])

    def test_grok_handled_and_dedupe(self):
        with tempfile.TemporaryDirectory() as td:
            a = mk_args(td, live=True)
            repo = self._repo(td)
            same = "scripts/foo.py 를 고쳐줘 부탁해 " + "x" * 320
            add_session(a.sessions_dir, str(repo), "sid-q", [{"type": "system", "content": "s"}])
            add_session(a.sessions_dir, str(repo), "sid-h", [{"type": "system", "content": "s"}])
            add_session(a.sessions_dir, str(repo), "sid-d", [{"type": "system", "content": "s"}])
            a.bootstrap = True
            gi.run_once(a)
            a.bootstrap = False
            enc = Path(a.sessions_dir) / gi.encode_cwd(str(repo))
            chq = enc / "sid-q" / "chat_history.jsonl"
            chq.write_text(json.dumps({"type": "system", "content": "s"}) + "\n" +
                           json.dumps(turn_user(0, same), ensure_ascii=False) + "\n", encoding="utf-8")
            chh = enc / "sid-h" / "chat_history.jsonl"
            chh.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in [
                {"type": "system", "content": "s"}, turn_user(0, same),
                {"type": "assistant", "content": "", "tool_calls": [
                    {"id": "c1", "name": "run_command", "arguments": "devin_dispatch.ps1"}]}]) + "\n",
                encoding="utf-8")
            chd = enc / "sid-d" / "chat_history.jsonl"
            chd.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in [
                {"type": "system", "content": "s"}, turn_user(0, same)]) + "\n", encoding="utf-8")
            older, old = time.time() - 7200, time.time() - 3600
            os.utime(chq, (older, older))      # oldest at_ts -> evaluated first -> queues + records hash
            os.utime(chh, (old, old)); os.utime(chd, (old, old))
            self.assertEqual(gi.run_once(a), 0)
            L = json.loads(Path(a.ledger).read_text(encoding="utf-8"))
            sts = [d["status"] for d in L["decisions"].values()]
            self.assertEqual(sts.count("queued"), 1)
            self.assertEqual(sts.count("grok-handled"), 1)
            self.assertEqual(sts.count("dup"), 1)
            self.assertEqual(len(list(Path(a.outbox).glob("PASTE_DEVIN_grok-*.txt"))), 1)

    def test_stale_pending(self):
        with tempfile.TemporaryDirectory() as td:
            a = mk_args(td, live=True)
            repo = self._repo(td)
            add_session(a.sessions_dir, str(repo), "sid-st", [{"type": "system", "content": "s"}])
            a.bootstrap = True
            gi.run_once(a)
            a.bootstrap = False
            L = json.loads(Path(a.ledger).read_text(encoding="utf-8"))
            L["pending"]["sid-st:7"] = {"sid": "sid-st", "step": 7, "ctx": [],
                                        "at_ts": time.time() - 7 * 3600, "text": "fix x", "why": "imperative", "reg": "x"}
            Path(a.ledger).write_text(json.dumps(L), encoding="utf-8")
            gi.run_once(a)
            L = json.loads(Path(a.ledger).read_text(encoding="utf-8"))
            self.assertEqual(L["decisions"]["sid-st:7"]["status"], "stale")

    def test_revived_old_session_not_replayed(self):
        with tempfile.TemporaryDirectory() as td:
            a = mk_args(td, live=True)
            repo = self._repo(td)
            add_session(a.sessions_dir, str(repo), "sid-keep", [{"type": "system", "content": "s"}])
            a.bootstrap = True
            gi.run_once(a)
            a.bootstrap = False
            # an old session (created long before bootstrap) appears afterwards -> watermark only
            chat = add_session(a.sessions_dir, str(repo), "sid-old",
                               [{"type": "system", "content": "s"}, turn_user(0, "fix scripts/foo.py"),
                                turn_user(1, "fix docs/bar.md")],
                               created_at="2020-01-01T00:00:00Z", mtime=time.time() - 3600)
            gi.run_once(a)
            L = json.loads(Path(a.ledger).read_text(encoding="utf-8"))
            self.assertEqual(L["sessions"]["sid-old"]["seen"], 1)
            self.assertFalse(any(k.startswith("sid-old:") for k in L["pending"]))


class TestSelftestAndCli(unittest.TestCase):
    def test_selftest_temp(self):
        with tempfile.TemporaryDirectory() as td:
            a = mk_args(td)
            add_session(a.sessions_dir, str(Path(td) / "repo"), "sid-st",
                        [{"type": "system", "content": "s"}, turn_user(0, "fix it")])
            self.assertEqual(gi.selftest(a), 0)

    def test_cli_bootstrap_and_once(self):
        with tempfile.TemporaryDirectory() as td:
            a = mk_args(td)
            add_session(a.sessions_dir, str(Path(td) / "repo"), "sid-cli",
                        [{"type": "system", "content": "s"}, turn_user(0, "fix it")])
            base = [sys.executable, "-B", str(SCRIPT),
                    "--sessions-dir", a.sessions_dir, "--outbox", a.outbox, "--repo", a.repo,
                    "--runs", a.runs, "--ledger", a.ledger, "--briefs-copy", a.briefs_copy,
                    "--kick-state", a.kick_state, "--no-kick"]
            env = dict(os.environ)
            r = subprocess.run(base + ["--bootstrap", "--live"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr[-400:])
            r = subprocess.run(base + ["--once", "--dry-run"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr[-400:])
            self.assertIn("[DONE]", r.stdout)


if __name__ == "__main__":
    unittest.main()
