#!/usr/bin/env python3
"""codex_scriptize_mine 단위 테스트 (가짜 rollout 생성, 실제 세션 미사용).

실행: python -B scripts/test_codex_scriptize_mine.py -v
"""
import io
import json
import sys
import tempfile
import unittest
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_scriptize_mine as m  # noqa: E402

DEMO_CWD = "C:\\AbandonWare\\demo-1\\demo-1\\src"
FAKE_KEY = "gsk_" + "Ab3dEf9" * 5 + "Zz"   # 조립 가짜 키 (패턴 일치용)


def rec(ts, rtype, payload):
    return json.dumps({"ordinal": 0, "timestamp": ts, "type": rtype, "payload": payload},
                      ensure_ascii=False)


def exec_call(ts, call_id, cmds_js, name="exec"):
    return rec(ts, "response_item", {
        "type": "custom_tool_call", "name": name, "call_id": call_id,
        "input": cmds_js, "status": "completed"})


def fc_call(ts, call_id, name, arguments):
    return rec(ts, "response_item", {
        "type": "function_call", "name": name, "call_id": call_id,
        "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments)})


def exec_out(ts, call_id, text):
    return rec(ts, "response_item", {
        "type": "custom_tool_call_output", "call_id": call_id,
        "output": [{"type": "input_text", "text": text}]})


def js_cmd(cmd, i=0):
    # cmd 를 JS 문자열 리터럴로 인코딩
    esc = cmd.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return 'const r%d = await tools.exec_command({cmd:"%s"}); text(r%d);' % (i, esc, i)


def make_session(dirpath, uuid, cwd, seqs, extra_lines=None, day=None):
    """seqs: 턴 리스트, 각 턴은 [(call_id, [cmd,...], out_text)] 리스트."""
    day = day or date.today()
    fname = "rollout-%sT10-00-00-%s.jsonl" % (day.strftime("%Y-%m-%d"), uuid)
    lines = [rec("2026-10-03T01:00:00.000Z", "session_meta", {"cwd": cwd, "id": uuid})]
    t = 1
    for turn in seqs:
        lines.append(rec("2026-10-03T01:00:%02d.000Z" % t, "event_msg",
                         {"type": "task_started", "turn_id": "t%d" % t}))
        t += 1
        for call_id, cmds, out_text in turn:
            body = "".join(js_cmd(c, i) for i, c in enumerate(cmds))
            lines.append(exec_call("2026-10-03T01:00:%02d.100Z" % t, call_id, body))
            lines.append(exec_out("2026-10-03T01:00:%02d.900Z" % t, call_id, out_text))
            t += 1
    if extra_lines:
        lines.extend(extra_lines)
    path = Path(dirpath) / fname
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines))
    return path


def run_mine(sessions_dir, cwd_filter="AbandonWare\\demo-1", **kw):
    tmp = tempfile.mkdtemp(prefix="mine-out-")
    jout = str(Path(tmp) / "out.json")
    argv = ["--sessions-dir", str(sessions_dir), "--days", "7",
            "--cwd-filter", cwd_filter, "--json-out", jout]
    for k, v in kw.items():
        argv += ["--" + k.replace("_", "-"), str(v)]
    rc = m.main(argv)
    assert rc == 0
    data = json.loads(io.open(jout, encoding="utf-8").read())
    md = io.open(jout.replace(".json", ".md"), encoding="utf-8").read()
    return data, md


class TestExtract(unittest.TestCase):
    def test_m1_two_exec_commands_and_escapes(self):
        inp = ('const a = await tools.exec_command({cmd:"Get-Content \\"C:\\\\x\\\\y.md\\""});'
               'const b = await tools.exec_command({cmd:"git status --porcelain"});')
        cmds = m.extract_cmds_from_input(inp)
        self.assertEqual(len(cmds), 2)
        self.assertEqual(cmds[0], 'Get-Content "C:\\x\\y.md"')
        self.assertEqual(cmds[1], "git status --porcelain")

    def test_m2_normalize_merges(self):
        a = m.normalize(r'Select-String -Path C:\repo\a\one.py -Pattern "foo"')
        b = m.normalize(r"Select-String -Path D:\other\b2\three.py -Pattern 'bar'")
        self.assertEqual(a, b)
        self.assertIn("<PATH>.py", a)
        self.assertIn("<STR>", a)
        c = m.normalize("git log -5 --oneline")
        d = m.normalize("git log -42 --oneline")
        self.assertEqual(c, d)
        e = m.normalize("python -B scripts/x.py --task-id 01a100a2-7e77-7762-b433-433bd7acc6ae --since 2026-10-01")
        self.assertIn("<ID>", e)
        self.assertIn("<DATE>", e)


class TestMine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mine-sess-")

    def _three_sessions_common(self):
        """세 세션에 동일 3-명령 턴 + 한 세션에만 있는 묶음."""
        common = [("c1", ["Get-Location"], "Script completed\nWall time 0.1 seconds\nOutput:\n"),
                  ("c2", ["git status --porcelain"], "Script completed\nWall time 0.3 seconds\nOutput:\n"),
                  ("c3", ["python -B scripts/work_journal.py list --active"], "Script completed\nOutput:\n")]
        for i in range(3):
            make_session(self.dir, "aaaaaaa%d-0000-0000-0000-000000000000" % i,
                         DEMO_CWD, [common])
        # 한 세션에만 있는 고유 묶음 (3회 반복해도 세션 1개 → 탈락해야 함)
        solo = [("s1", ["ollama ps"], "Script completed\nOutput:\n"),
                ("s2", ["nvidia-smi --query-gpu=name"], "Script completed\nOutput:\n")]
        make_session(self.dir, "bbbbbbb9-0000-0000-0000-000000000000",
                     DEMO_CWD, [solo, solo, solo])

    def test_m3_multisession_bundle(self):
        self._three_sessions_common()
        data, _md = run_mine(self.dir)
        shapes = [" → ".join(b["shape"]) for b in data["bundles"]]
        joined = "\n".join(shapes)
        self.assertIn("Get-Location", joined)
        self.assertIn("git status --porcelain", joined)
        hit = [b for b in data["bundles"] if any("Get-Location" in s for s in b["shape"])]
        self.assertTrue(hit)
        self.assertGreaterEqual(hit[0]["session_count"], 3)
        self.assertNotIn("ollama ps", joined)

    def test_m4_secret_values_never_in_output(self):
        cmds = ["$env:FOO_TOKEN = '%s'; git status" % "sekret-VALUE-12345",
                "curl -H \"Authorization: %s\" http://x" % FAKE_KEY]
        make_session(self.dir, "ccccccc1-0000-0000-0000-000000000000",
                     DEMO_CWD, [[("k1", cmds, "Script completed\nOutput:\n")]])
        # 세션 두 개 더(같은 묶음) → 묶음이 결과에 올라오게
        for i in (2, 3):
            make_session(self.dir, "ccccccc%d-0000-0000-0000-000000000000" % i,
                         DEMO_CWD, [[("k1", cmds, "Script completed\nOutput:\n")]])
        data, md = run_mine(self.dir)
        blob = json.dumps(data, ensure_ascii=False) + md
        self.assertNotIn(FAKE_KEY, blob)
        self.assertNotIn("sekret-VALUE-12345", blob)
        self.assertNotIn("FOO_TOKEN", blob.replace("$env:<ENV>", ""))

    def test_m5_encrypted_and_broken_counted(self):
        enc = rec("2026-10-03T01:00:01.000Z", "response_item",
                  {"type": "custom_tool_call", "name": "exec", "call_id": "e1",
                   "input": "gAAAAABhAAAA"})
        broken = '{"type":"response_item","payload":{broken'
        make_session(self.dir, "ddddddd1-0000-0000-0000-000000000000",
                     DEMO_CWD, [], extra_lines=[enc, broken])
        data, _ = run_mine(self.dir)
        s = data["summary"]
        self.assertEqual(s["encrypted_inputs"], 1)
        self.assertEqual(s["bad_json_lines"], 1)

    def test_m6_state_change_risk(self):
        risky = [("r1", ["git add -A", "git commit -m x"], "ok"),
                 ("r2", ["Remove-Item -Recurse build"], "ok")]
        for i in range(3):
            make_session(self.dir, "eeeeeee%d-0000-0000-0000-000000000000" % i,
                         DEMO_CWD, [risky])
        data, _ = run_mine(self.dir)
        rb = [b for b in data["bundles"] if any("git add" in s or "Remove-Item" in s
                                               for s in b["shape"])]
        self.assertTrue(rb)
        self.assertTrue(all(b["risk"] == "state-change" for b in rb))

    def test_m7_existing_tool_verdict(self):
        seq = [("t1", ["Get-Location"], "ok"),
               ("t2", ["python -B scripts\\work_journal.py list --active"], "ok")]
        for i in range(3):
            make_session(self.dir, "fffffff%d-0000-0000-0000-000000000000" % i,
                         DEMO_CWD, [seq])
        data, _ = run_mine(self.dir)
        hits = [b for b in data["bundles"]
                if any("list --active" in s for s in b["shape"])]
        self.assertTrue(hits)
        self.assertTrue(any(b["verdict"] == "기존 도구 사용 중" for b in hits))
        self.assertIn("scripts/work_journal.py", hits[0].get("tools_used", []))

    def test_m8_cwd_filter_excludes(self):
        other = [("o1", ["unique-cmd-a"], "ok"), ("o2", ["unique-cmd-b"], "ok")]
        for i in range(4):   # 다른 cwd 세션 4개 — 반복되지만 제외돼야 함
            make_session(self.dir, "8888888%d-0000-0000-0000-000000000000" % i,
                         "C:\\other\\project", [other])
        for i in range(2):   # demo-1 세션 2개, 같은 묶음
            make_session(self.dir, "9999999%d-0000-0000-0000-000000000000" % i,
                         DEMO_CWD, [other])
        data, _ = run_mine(self.dir)
        s = data["summary"]
        self.assertEqual(s["files_excluded_cwd"], 4)
        self.assertEqual(s["files_demo1"], 2)
        hit = [b for b in data["bundles"] if any("unique-cmd-a" in x for x in b["shape"])]
        if hit:
            self.assertEqual(hit[0]["session_count"], 2)


class TestExtractCodeMode(unittest.TestCase):
    """Code-Mode exec_command 간접 호출 형태 커버."""

    def test_n1_shorthand_and_var(self):
        inp = ('const cmd = "Get-Location";'
               'await tools.exec_command({cmd});'
               'const c = "git log -3";'
               'await tools.exec_command({cmd: c, max_output_tokens: 500});')
        self.assertEqual(m.extract_cmds_from_input(inp), ["Get-Location", "git log -3"])

    def test_n2_pair_and_obj_arrays(self):
        inp = ('await tools.exec_command(["lbl", "git status"]);'
               'const cmds = [{cmd:"alpha-cmd"},{cmd:"beta-cmd"}];'
               'await tools.exec_command(cmds[0]);')
        self.assertEqual(m.extract_cmds_from_input(inp),
                         ["git status", "alpha-cmd"])

    def test_n3_map_forof_spread(self):
        inp = ('const arr = [{cmd:"m-one"},{cmd:"m-two"}];'
               'await Promise.allSettled(arr.map(x => tools.exec_command(x)));'
               'const base = {cmd:"spread-cmd"};'
               'await tools.exec_command({...base, shell:"powershell"});'
               'for (const x of arr) { await tools.exec_command(x); }')
        got = m.extract_cmds_from_input(inp)
        for want in ("m-one", "m-two", "spread-cmd"):
            self.assertIn(want, got)

    def test_n4_backtick_and_bare(self):
        inp = ('await tools.exec_command({cmd:`git log -n 5\\n`});'
               'exec_command({cmd:"bare-one"});')
        self.assertEqual(m.extract_cmds_from_input(inp), ["git log -n 5\n", "bare-one"])


class TestNewFields(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mine-sess-")

    def _sess(self, uuid, lines_fn):
        day = date.today()
        path = Path(self.dir) / ("rollout-%sT10-00-00-%s.jsonl"
                                 % (day.strftime("%Y-%m-%d"), uuid))
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [rec("2026-10-03T01:00:00.000Z", "session_meta",
                     {"cwd": DEMO_CWD, "id": uuid})]
        lines.extend(lines_fn())
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines))
        return path

    def test_o1_js_custom_tool_name(self):
        """custom_tool_call name='js' 도 exec_command 를 추출한다."""
        def lines():
            out = []
            for i in range(3):
                out.append(exec_call("2026-10-03T01:00:0%d.000Z" % i, "j%d" % i,
                                     'await tools.exec_command({cmd:"js-name-cmd"})',
                                     name="js"))
                out.append(exec_out("2026-10-03T01:00:1%d.000Z" % i, "j%d" % i, "ok"))
            return out
        self._sess("1111111a-0000-0000-0000-000000000000", lines)
        data, _ = run_mine(self.dir)
        self.assertTrue(any("js-name-cmd" in r["shape"]
                            for r in data["process_reuse_candidates"]))
        self.assertEqual(data["summary"]["custom_tool_names"].get("js"), 3)

    def test_o2_function_call_js_code(self):
        """function_call name='js' 의 arguments.code 안 exec_command 도 추출."""
        def lines():
            out = []
            for i in range(3):
                out.append(fc_call("2026-10-03T01:00:0%d.000Z" % i, "f%d" % i, "js",
                                   {"code": 'await tools.exec_command({cmd:"fc-js-cmd"})',
                                    "title": "run"}))
            out.append(fc_call("2026-10-03T01:00:09.000Z", "f9", "js",
                               {"code": "await cua.getState();", "title": "no-exec"}))
            return out
        self._sess("2222222b-0000-0000-0000-000000000000", lines)
        data, _ = run_mine(self.dir)
        self.assertTrue(any("fc-js-cmd" in r["shape"]
                            for r in data["process_reuse_candidates"]))
        self.assertFalse(any("cua.getState" in r["shape"]
                             for r in data["process_reuse_candidates"]))
        self.assertEqual(data["summary"]["function_call_names"].get("js"), 4)

    def test_o3_process_reuse_candidates(self):
        """세션 내 동일 명령 >=3회 → process_reuse_candidates."""
        cmds = ["python -B probe_health --json"] * 4
        self._sess("3333333c-0000-0000-0000-000000000000",
                   lambda: [exec_call("2026-10-03T01:00:0%d.000Z" % i, "r%d" % i,
                                      js_cmd(c, i)) for i, c in enumerate(cmds)])
        data, md = run_mine(self.dir)
        hits = [r for r in data["process_reuse_candidates"]
                if "probe_health" in r["shape"]]
        self.assertTrue(hits)
        self.assertGreaterEqual(hits[0]["count"], 3)
        self.assertIn("프로세스 재사용 후보", md)

    def test_o4_popup_hotspots_guarded_vs_unguarded(self):
        """AWX_RAG_NO_PAUSE 없는 powershell 호출만 hotspot 에 잡힌다."""
        def lines():
            return [
                exec_call("2026-10-03T01:00:01.000Z", "p1",
                          js_cmd('powershell.exe -NoProfile -File C:\\x\\a.ps1')),
                exec_call("2026-10-03T01:00:02.000Z", "p2",
                          js_cmd('AWX_RAG_NO_PAUSE=1 powershell.exe -File b.ps1')),
                exec_call("2026-10-03T01:00:03.000Z", "p3",
                          js_cmd('powershell.exe -WindowStyle Hidden -File c.ps1')),
                exec_call("2026-10-03T01:00:04.000Z", "p4",
                          js_cmd('cmd /c run.bat')),
            ]
        self._sess("4444444d-0000-0000-0000-000000000000", lines)
        data, md = run_mine(self.dir)
        kinds = {h["kind"]: h["count"] for h in data["console_popup_hotspots"]}
        self.assertEqual(kinds.get("powershell"), 1)   # unguarded only
        self.assertEqual(kinds.get("cmd"), 1)          # cmd /c run.bat
        self.assertIn("콘솔 팝업 핫스팟", md)
        blob = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("a.ps1\n", blob)

    def test_o5_reuse_example_masked(self):
        """재사용 후보 example 도 시크릿 마스킹된다."""
        cmd = 'curl -H "Authorization: %s" http://x' % FAKE_KEY
        self._sess("5555555e-0000-0000-0000-000000000000",
                   lambda: [exec_call("2026-10-03T01:00:0%d.000Z" % i, "s%d" % i,
                                      js_cmd(cmd, i)) for i in range(3)])
        data, md = run_mine(self.dir)
        blob = json.dumps(data, ensure_ascii=False) + md
        self.assertNotIn(FAKE_KEY, blob)
        self.assertTrue(any("curl" in r["shape"] for r in data["process_reuse_candidates"]))


if __name__ == "__main__":
    unittest.main()
