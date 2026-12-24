"""Test launcher snapshots and the native one-attempt boundary in a temporary repo."""

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


PROJECT = Path(os.environ.get("MEMSYNC_TEST_PROJECT", Path(__file__).resolve().parents[1]))
TOOLS = Path(os.environ.get("MEMSYNC_TEST_TOOL_ROOT", Path.home() / "grokbot-tools"))
ADAPTER = TOOLS / "memsync" / "launcher_context.py"
FAKE = r"""
import json, pathlib, re, sys, time
cwd = pathlib.Path.cwd()
with (cwd / 'fake-starts.txt').open('a') as f:
    f.write('started\n')
mode, prompt, last, status = sys.argv[1:]
if status in ('timeout', 'unknown'):
    time.sleep(4 if status == 'timeout' else 3)
if status == 'fail-finish':
    journal = cwd / 'data' / 'agent-handoff' / 'shared-memory' / 'journal.jsonl'
    with journal.open('ab') as f:
        f.write(b'{"torn":')
text = sys.stdin.read() if mode == 'dot' else pathlib.Path(prompt).read_text(encoding='utf-8')
hit = re.search(r'"receiptChallenge"\s*:\s*"([0-9a-f]{64})"', text)
ack = ('MEMSYNC_ACK:' + hit[1]) if hit and status not in ('missing', 'fail-finish') else 'MEMSYNC_ACK:wrong'
if mode == 'dot':
    pathlib.Path(last).write_text(ack, encoding='utf-8')
    print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':ack}}))
    print(json.dumps({'type':'turn.completed'}))
elif mode == 'grok':
    result = {'text':ack,'sessionId':'fake-grok','modelUsage':{'fake-model':{}},
              'requestId':'fixture-request','stopReason':'end_turn','num_turns':1,'usage':{}}
    if status == 'tool-echo':
        result['type'] = 'tool_result'
    print(json.dumps(result))
else:
    print(ack)
    step = {'step_id':1,'source':'agent','message':ack}
    if status == 'tool-echo':
        step.update(message='Unverified response',reasoning_content=ack)
    pathlib.Path(prompt).with_name('conversation.export').write_text(json.dumps({
        'schema_version':'ATIF-v1.7','session_id':'fixture-devin','agent':{'model_name':'fixture-model'},
        'steps':[step],'final_metrics':{}}), encoding='utf-8')
if status == 'debug-stderr':
    print('MCP plugin debug: HTTP status: 403', file=sys.stderr)
if status.isdigit():
    sys.exit(int(status))
"""
NATIVE_FAKE = r"""
using System;
using System.IO;
using System.Text.RegularExpressions;
class Provider {
  static string Value(string[] args, string name) {
    int pos = Array.IndexOf(args, name);
    return pos < 0 || pos + 1 >= args.Length ? "" : args[pos + 1];
  }
  static int Main(string[] args) {
    if (Array.IndexOf(args, "--version") >= 0) { Console.WriteLine("fixture 1"); return 0; }
    if (Array.IndexOf(args, "app-server") >= 0) return AppServer();
    string lane = Path.GetFileNameWithoutExtension(Environment.GetCommandLineArgs()[0]);
    if (lane == "devin" && args.Length >= 2) {
      if (args[0] == "auth" && args[1] == "status") {
        Console.WriteLine("User ID: fixture\nPlan: Pro");
        return 0;
      }
      if (args[0] == "models" && args[1] == "list") {
        Console.WriteLine("{\"families\":[{\"family_uid\":\"swe-2-1\",\"variants\":[" +
                          "{\"model_uid\":\"swe-2-1-max\",\"cost_tier\":\"Free\"}]}]}");
        return 0;
      }
    }
    if (lane == "grok" && Array.IndexOf(args, "--help") >= 0) {
      Console.WriteLine("  --no-memory Disable memory\n  --no-subagents Disable subagents\n" +
                        "  --tools <TOOLS>\n  --sandbox <MODE>");
      return 0;
    }
    string status = Environment.GetEnvironmentVariable("MEMSYNC_FIXTURE_REPLY") ?? "ack";
    string prompt;
    if (lane == "codex") {
      if (Value(args,"-C") != Directory.GetCurrentDirectory() ||
          Array.IndexOf(args, "approval_policy=\"never\"") < 0 ||
          Value(args, "-s") != "read-only") return 91;
      prompt = Console.In.ReadToEnd();
    } else {
      string path = Value(args,"--prompt-file");
      if (path.Length == 0 || !File.Exists(path)) return 92;
      if (lane == "devin" && (Value(args, "--respect-workspace-trust") != "true" ||
          Array.IndexOf(args, "--permission-mode") >= 0)) return 93;
      if (lane == "grok" && (Value(args, "--permission-mode") != "plan" ||
          Value(args, "--tools") != "Read,Grep,Glob" || Value(args, "--deny") != "Write" ||
          Array.IndexOf(args, "--no-memory") < 0 || Array.IndexOf(args, "--no-subagents") < 0 ||
          Array.IndexOf(args, "--disable-web-search") < 0)) return 94;
      prompt = File.ReadAllText(path);
    }
    File.AppendAllText("fake-starts.txt", lane + "\n");
    string ready = Environment.GetEnvironmentVariable("MEMSYNC_FIXTURE_READY");
    if (status == "unknown" && !String.IsNullOrEmpty(ready)) {
      File.WriteAllText(ready, lane);
      System.Threading.Thread.Sleep(3000);
    }
    Match hit = Regex.Match(prompt, "\"receiptChallenge\"\\s*:\\s*\"([0-9a-f]{64})\"");
    string response = hit.Success && status == "ack" ? "MEMSYNC_ACK:" + hit.Groups[1].Value : "unverified";
    if (lane == "codex") {
      File.WriteAllText(Value(args, "-o"), response);
      Console.WriteLine("{\"type\":\"item.completed\",\"item\":{\"type\":\"agent_message\",\"text\":\"" + response + "\"}}");
      Console.WriteLine("{\"type\":\"turn.completed\"}");
    } else if (lane == "grok") {
      Console.WriteLine("{\"type\":\"result\",\"text\":\"" + response + "\"}");
    } else {
      Console.WriteLine(response);
      string export = Value(args,"--export");
      foreach (string arg in args) if (arg.StartsWith("--export=")) export = arg.Substring(9);
      File.WriteAllText(export, "{\"schema_version\":\"ATIF-v1.7\",\"session_id\":\"fixture-devin\","
         + "\"agent\":{\"model_name\":\"fixture-model\"},\"final_metrics\":{},\"steps\":["
         + "{\"step_id\":1,\"source\":\"agent\",\"message\":\"" + response + "\"}]}");
    }
    int code;
    if (Int32.TryParse(status, out code)) return code;
    return 0;
  }
  static int AppServer() {
    string line;
    while ((line = Console.ReadLine()) != null) {
      if (line.Contains("\"method\":\"initialize\"")) {
        Console.WriteLine("{\"id\":1,\"result\":{}}");
      } else if (line.Contains("\"method\":\"config/read\"")) {
        Console.WriteLine("{\"id\":2,\"result\":{\"config\":{\"model\":\"gpt-6.2-sol\",\"model_provider\":\"openai\",\"forced_login_method\":\"chatgpt\",\"sandbox_mode\":\"read-only\",\"approval_policy\":\"never\"}}}");
      } else if (line.Contains("\"method\":\"account/read\"")) {
        if (File.Exists("fixture-pause-target.txt")) {
          string path = File.ReadAllText("fixture-pause-target.txt");
          File.WriteAllText(path, File.ReadAllText(path).Replace("\"running\"", "\"paused\""));
        }
        Console.WriteLine("{\"id\":3,\"result\":{\"account\":{\"type\":\"chatgpt\"}}}");
      }
    }
    return 0;
  }
}
"""


class LauncherContext(unittest.TestCase):
    def test_campaign_sol_stop_race_is_fenced_at_native_spawn(self):
        from run_verified_command import campaign_state_path

        adapter = runpy.run_path(str(ADAPTER))
        invoke = adapter["invoke"]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            plan = b'{"tasks":[]}'
            sha = hashlib.sha256(plan).hexdigest()
            binding = "fixture:" + sha
            state = campaign_state_path(root, binding)
            state.parent.mkdir(parents=True)
            (state.parent.parent / "fleet.plan.json").write_bytes(plan)
            active = dict(schema="grok-fleet-cadence/v1", taskId="fixture", planSha256=sha,
                          creditLimit=0, paidApiAllowed=False, subscriptionCallsAllowed=True,
                          mode="running", until=time.time() + 60)
            state.write_text(json.dumps(active), encoding="utf-8")
            prompt = root / "prompt.md"
            prompt.write_text("fixture", encoding="utf-8")
            args = SimpleNamespace(agent="dot", root=root, run_dir=root, prompt=prompt, timeout=60)

            def stop_during_oauth(*_):
                state.write_text(json.dumps({**active, "mode": "stopped"}), encoding="utf-8")
                return [], {}

            with patch.dict(invoke.__globals__, {"campaign_review_binding": lambda *_: binding,
                            "verify_brief": lambda *_: None, "campaign_review_subscription": stop_during_oauth}), \
                    patch.object(subprocess, "Popen") as native:
                with self.assertRaisesRegex(adapter["Refused"], "^campaign_stopped$"):
                    invoke(None, None, args, "", ["codex.exe"], {})
                native.assert_not_called()

    def test_campaign_sol_packet_cannot_use_ambient_credentials_path(self):
        adapter = runpy.run_path(str(ADAPTER))
        campaign_binding = adapter["campaign_review_binding"]
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve() / ("rl29-" + "f" * 32)
            directory.mkdir()
            brief = directory / "fallback-sol.txt"
            attempt = hashlib.sha256(f"{directory.name}:terminal-review:sol".encode()).hexdigest()[:24]
            binding = "fixture:" + "a" * 64
            task = f"fallback-terminal-review-{attempt}"
            args = SimpleNamespace(brief_source=brief, agent="dot", task=task, root=directory.parent)
            packet = dict(campaign=binding, owner="sol", purpose="terminal-review", allowedPaths=[],
                          task=directory.name, attempt=attempt, sharedTaskId=task, confirmedPauseCount=0)
            raw = json.dumps(packet).encode()
            (directory / "fallback-handoff.json").write_bytes(raw)
            argv = ["C:/native/codex.exe", "exec", "-C", str(args.root), "-s", "read-only",
                    "-m", "gpt-6.2-sol", "-"]
            key = "AWX_CAMPAIGN_REVIEW_PACKET_SHA"
            with patch.dict(os.environ, {key: ""}):
                with self.assertRaisesRegex(adapter["Refused"], "campaign_review_binding_unconfirmed"):
                    campaign_binding(args, argv)
            with patch.dict(os.environ, {key: hashlib.sha256(raw).hexdigest()}):
                self.assertEqual(campaign_binding(args, argv), binding)
                with self.assertRaisesRegex(adapter["Refused"], "campaign_review_binding_unconfirmed"):
                    campaign_binding(args, argv[:-1] + ["-s", "workspace-write", "-"])

    def test_campaign_sol_pause_rearms_the_existing_shared_launcher(self):
        from run_verified_command import campaign_state_path

        launchers, _ = self.native_fixture()
        for module in ("status_doc.py", "awx_codex_review_adapter.py"):
            shutil.copyfile(PROJECT / "scripts" / module, self.root / "scripts" / module)
        plan = b'{"tasks":[]}'
        sha = hashlib.sha256(plan).hexdigest()
        binding = "fixture:" + sha
        path = campaign_state_path(self.root, binding)
        path.parent.mkdir(parents=True)
        (path.parent.parent / "fleet.plan.json").write_bytes(plan)
        state = dict(schema="grok-fleet-cadence/v1", taskId="fixture", planSha256=sha, creditLimit=0,
                     paidApiAllowed=False, subscriptionCallsAllowed=True, mode="running",
                     until=time.time() + 60)
        path.write_text(json.dumps(state), encoding="utf-8")
        pause = self.root / "fixture-pause-target.txt"
        pause.write_text(str(path), encoding="utf-8")
        child = self.root / ("rl29-" + "f" * 32)
        child.mkdir()
        brief = child / "fallback-sol.txt"

        def invoke(pause_count):
            seed = f"{child.name}:terminal-review:sol"
            if pause_count:
                seed += f":paused:{pause_count}"
            attempt = hashlib.sha256(seed.encode()).hexdigest()[:24]
            shared = f"fallback-terminal-review-{attempt}"
            packet = dict(campaign=binding, owner="sol", purpose="terminal-review", allowedPaths=[],
                          task=child.name, attempt=attempt, sharedTaskId=shared, confirmedPauseCount=pause_count)
            raw = json.dumps(packet).encode()
            (child / "fallback-handoff.json").write_bytes(raw)
            brief.write_text(f"READ-ONLY\nAccess: read-only\nAdapter reservation: {attempt}.\n", encoding="utf-8")
            args = self.launcher_args(launchers, "codex", brief)
            result = self.powershell(*args, "-SharedTaskId", shared, "-Model", "gpt-6.2-sol", "-Goal", "off",
                                     environment=dict(self.env, AWX_CAMPAIGN_REVIEW_PACKET_SHA=
                                                      hashlib.sha256(raw).hexdigest()))
            return json.loads(result.stdout)

        held = invoke(0)
        self.assertEqual((held["shared"]["providerAttempts"], held["shared"]["reason"]), (0, "campaign_paused"))
        self.assertFalse((self.root / "fake-starts.txt").exists())
        pause.unlink()
        path.write_text(json.dumps(state), encoding="utf-8")
        resumed = invoke(1)
        self.assertNotEqual(held["runDir"], resumed["runDir"])
        self.assertEqual(resumed["shared"]["providerAttempts"], 1)
        self.assertEqual(resumed["shared"]["campaignReviewAuth"], "chatgpt")
        self.assertTrue(resumed["shared"]["ackVerified"])
        self.assertEqual((self.root / "fake-starts.txt").read_text().splitlines(), ["codex"])

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="memsync-launcher-")
        self.addCleanup(directory.cleanup)
        name = "Repo space" if self._testMethodName == "test_unscoped_child_generation" else "Repo's space"
        self.root = Path(directory.name) / name
        self.root.mkdir()
        (self.root / "scripts").mkdir()
        for name in ("memsync.py", "owned_windows_process.py", "run_verified_command.py"):
            shutil.copyfile(PROJECT / "scripts" / name, self.root / "scripts" / name)
        self.fake = self.root / "fake_provider.py"
        self.fake.write_text(FAKE, encoding="utf-8")
        self.env = dict(os.environ, MEMSYNC_REPO=str(self.root), MEMSYNC_NO_CHANNEL="1", PYTHONUTF8="1")
        self.journal = self.root / "data" / "agent-handoff" / "shared-memory" / "journal.jsonl"

    def seed(self, task, session, text, agent="grok"):
        return self.call([self.root / "scripts" / "memsync.py", "progress", "--agent", agent,
                          "--task", task, "--session", session, "--event", f"{task}-{session}",
                          "--if-version", "0", "--text", text])

    def call(self, args, expected=0):
        child = subprocess.run([sys.executable, "-B", *map(str, args)], env=self.env,
                               capture_output=True, text=True, encoding="utf-8", timeout=45)
        self.assertIn(child.returncode, expected if isinstance(expected, tuple) else (expected,), child.stderr)
        return json.loads(child.stdout)

    def launch(self, directory, *, agent="dot", status="ack", expected=0, brief_hash="a" * 64, timeout=15):
        run = self.root / directory
        run.mkdir()
        prompt = run / "PROMPT.txt"
        prompt.write_text("Original scoped task and output contract.\n", encoding="utf-8")
        brief = run / "original.txt"
        brief.write_text(brief_hash, encoding="utf-8")
        argv = [sys.executable, "-B", str(self.fake), agent, str(prompt),
                str(run / "last_message.md"), status]
        encoded = base64.b64encode(json.dumps(argv).encode()).decode()
        return self.call([ADAPTER, "--root", self.root, "--run-dir", run, "--task", "task-a",
                          "--agent", agent, "--brief-sha", hashlib.sha256(brief.read_bytes()).hexdigest(),
                          "--brief-source", brief, "--prompt", prompt,
                          "--argv-base64", encoded, "--timeout", timeout], expected)

    def rows(self):
        return [json.loads(line) for line in self.journal.read_text(encoding="utf-8").splitlines()]

    def test_scoped_snapshot_and_automatic_receipt(self):
        self.seed("task-b", "wrong", "other-task-only")
        for i in range(21):
            self.seed("task-a", f"peer-{i}", f"bounded peer {i}")
        result = self.launch("run one")
        run = self.root / "run one"
        packet = json.loads((run / "shared-snapshot.json").read_text(encoding="utf-8"))
        challenge = packet.pop("receiptChallenge")
        serialized = json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(result["snapshotSha256"], hashlib.sha256(serialized).hexdigest())
        self.assertEqual(challenge, result["snapshotSha256"])
        self.assertEqual(len(packet["events"]), 21)
        self.assertTrue(all(event["task"] == "task-a" for event in packet["events"]))
        self.assertNotIn("other-task-only", (run / "PROMPT.txt").read_text(encoding="utf-8"))
        self.assertTrue(result["ackVerified"])
        self.assertEqual(result["providerAttempts"], 1)
        self.assertEqual([e["text"].split()[0] for e in self.rows() if e["agent"] == "dot"],
                         ["DISPATCH_REQUESTED", "DISPATCHED", "ACK_VERIFIED"])

    def test_supported_progress_actor_preserves_launcher_readability(self):
        junie = self.seed("task-a", "prior-junie", "Provider returned a bounded result", agent="junie")
        codex = self.seed("task-a", "prior-codex", "Reviewer preserved the result", agent="codex")
        self.assertEqual(junie["receipt"]["agent"], "junie")
        self.assertEqual(codex["receipt"]["agent"], "dot")
        self.assertEqual([row["agent"] for row in self.rows()], ["junie", "dot"])
        prefix = self.journal.read_bytes()
        result = self.launch("read persisted actors")
        self.assertTrue(result["ackVerified"])
        self.assertEqual(result["providerAttempts"], 1)
        self.assertTrue(self.journal.read_bytes().startswith(prefix))

    def test_concurrent_duplicate_has_at_most_one_attempt(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda run: self.launch(run, expected=(0, 1)), ("run one", "run two")))
        self.assertEqual(sorted(x["providerAttempts"] for x in outcomes), [0, 1])
        duplicate = next(x for x in outcomes if x["providerAttempts"] == 0)
        self.assertEqual(duplicate["reason"], "shared_attempt_already_reserved")
        self.assertEqual((self.root / "fake-starts.txt").read_text().splitlines(), ["started"])
        self.assertEqual(len(self.rows()), 3)

    def test_missing_ack_and_http_failures_are_single_attempts(self):
        missing = self.launch("missing", agent="devin", status="missing")
        self.assertFalse(missing["ackVerified"])
        for status in ("401", "403", "429"):
            result = self.launch(status, agent="grok", status=status, expected=1,
                                 brief_hash=hashlib.sha256(status.encode()).hexdigest())
            self.assertEqual(result["providerHttpStatus"], int(status))
            self.assertFalse(result["ackVerified"])
            self.assertEqual(result["providerAttempts"], 1)
        self.assertEqual(len((self.root / "fake-starts.txt").read_text().splitlines()), 4)

    def test_corrupt_prepare_starts_no_provider(self):
        self.seed("task-a", "prior", "last known")
        with self.journal.open("ab") as stream:
            stream.write(b'{"torn":')
        before = self.journal.read_bytes()
        result = self.launch("corrupt", expected=1)
        self.assertEqual(result["reason"], "shared_storage_JournalCorrupt")
        self.assertEqual(result["providerAttempts"], 0)
        self.assertFalse((self.root / "fake-starts.txt").exists())
        self.assertEqual(self.journal.read_bytes(), before)

    def test_exact_public_ack_survives_unrelated_stderr(self):
        result = self.launch("debug stderr", agent="grok", status="debug-stderr", expected=(0, 1))
        self.assertTrue(result["ackVerified"])
        self.assertIsNone(result["providerHttpStatus"])

    def test_nonterminal_echo_cannot_ack(self):
        for agent in ("devin", "grok"):
            with self.subTest(agent=agent):
                result = self.launch(agent, agent=agent, status="tool-echo")
                self.assertFalse(result["ackVerified"])

    def test_unconfirmed_stop_has_no_exit_claim(self):
        helper = self.root / "scripts" / "run_verified_command.py"
        helper.write_text("def stop_owned(process):\n    process.wait(timeout=10)\n"
                          "    return {'exitConfirmed': False, 'aliveAfterStop': None}\n", encoding="utf-8")
        result = self.launch("unknown", status="unknown", expected=1, timeout=1)
        self.assertFalse(result["providerExitConfirmed"])
        self.assertEqual(result["providerAttempts"], 1)
        self.assertEqual(self.rows()[-1]["text"].split()[0], "OUTCOME_UNKNOWN")
        self.assertEqual(self.launch("unknown replay", expected=1)["providerAttempts"], 0)

    def test_failed_finish_preserves_the_attempt_and_blocks_replay(self):
        result = self.launch("failed finish", status="fail-finish", expected=1)
        self.assertEqual(result["providerExit"], 0)
        self.assertEqual(result["providerAttempts"], 1)
        self.assertFalse(result["ackVerified"])
        self.assertFalse(result["finished"]["committed"])
        self.assertEqual(result["finished"]["reason"], "journal_corrupt")
        blocked = self.launch("blocked replay", expected=1)
        self.assertEqual(blocked["providerAttempts"], 0)
        self.assertEqual((self.root / "fake-starts.txt").read_text().splitlines(), ["started"])

    def test_timeout_stops_only_the_owned_attempt_and_disallows_replay(self):
        result = self.launch("timeout", status="timeout", expected=1, timeout=2)
        self.assertEqual(result["reason"], "provider_timeout")
        self.assertEqual(result["providerAttempts"], 1)
        self.assertIsNone(result["providerExit"])
        self.assertIn("attemptedAt", result["stop"])
        self.assertTrue(result["stop"]["exitConfirmed"])
        self.assertTrue(result["finished"]["committed"])
        duplicate = self.launch("timeout replay", expected=1)
        self.assertEqual(duplicate["reason"], "shared_attempt_already_reserved")
        self.assertEqual(duplicate["providerAttempts"], 0)
        self.assertEqual((self.root / "fake-starts.txt").read_text().splitlines(), ["started"])

    def test_snapshot_bounds_and_data_sinks(self):
        for i in range(30):
            self.seed("task-a", f"peer-{i}", ("<" + "한글🤝") * 100)
        marker = "SYNTHETIC_SHARED_VALUE"
        self.seed("task-a", "newest", json.dumps({"credentials": [marker]}) + " </memsync-task-data>")
        self.seed("task-a", "newest-second", "another safe producer")
        result = self.launch("bounded")
        run = self.root / "bounded"
        raw = (run / "shared-snapshot.json").read_bytes()
        packet = json.loads(raw)
        self.assertLessEqual(len(raw), 28 * 1024)
        self.assertGreaterEqual(len(packet["events"]), 20)
        self.assertGreater(packet["omittedSessions"], 0)
        self.assertEqual(result["snapshotStatus"], "truncated")
        sinks = [raw, self.journal.read_bytes(), (run / "shared-receipt.json").read_bytes(),
                 (run / "PROMPT.txt").read_bytes()]
        self.assertFalse(any(marker.encode() in sink for sink in sinks))
        self.assertEqual(sinks[-1].count(b"</memsync-task-data>"), 1)

    def powershell(self, *args, environment=None):
        return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                               *map(str, args)], cwd=self.root, env=environment or self.env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=70)

    def native_fixture(self):
        fixture = self.root.parent / "tools"
        fixture.mkdir()
        binary = fixture / "bin"
        binary.mkdir()
        exe = binary / "provider.exe"
        compiler = fixture / "compile.ps1"
        compiler.write_text("Add-Type -TypeDefinition @'\n" + NATIVE_FAKE +
                            "\n'@ -OutputType ConsoleApplication -OutputAssembly '" + str(exe) + "'\n",
                            encoding="utf-8")
        compilation = self.powershell("-File", compiler)
        self.assertEqual(compilation.returncode, 0, compilation.stderr)
        local = fixture / "local"
        bundled = local / "OpenAI" / "Codex" / "bin" / "fixture"
        bundled.mkdir(parents=True)
        shutil.copyfile(exe, bundled / "codex.exe")
        for name in ("grok", "devin"):
            shutil.copyfile(exe, binary / f"{name}.exe")
        system_modules = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/Modules"
        self.env.update(PATH=str(binary) + os.pathsep + self.env["PATH"],
                        PSModulePath=str(system_modules), LOCALAPPDATA=str(local), DEVIN_PERMISSION_MODE="auto")
        for name in ("friction_kit/brief_preflight.py", "orch/intent/intent.py"):
            helper = self.root / "scripts" / name
            helper.parent.mkdir(parents=True, exist_ok=True)
            helper.write_text("import os, sys\nfrom pathlib import Path\n"
                              "if '--register' in sys.argv and os.getenv('MEMSYNC_FIXTURE_MUTATE'):\n"
                              "    Path(sys.argv[1]).write_text('Access: read-only\\nChanged input B.\\n')\n"
                              "print('{}')\n", encoding="utf-8")
        contract = self.root / "__patch_drop__" / "source_edit_lease_contract.ps1"
        contract.parent.mkdir()
        contract.write_text("function Get-AwxSourceEditLeaseSummary {\n"
                            " if ($env:MEMSYNC_FIXTURE_MUTATE) {\n"
                            "  [IO.File]::WriteAllText($env:MEMSYNC_FIXTURE_MUTATE, "
                            "\"Access: read-only`nChanged input B.`n\")\n"
                            " }\n @{sourceLeases=@()}\n}\n", encoding="utf-8")
        adapter = fixture / "memsync" / "launcher_context.py"
        adapter.parent.mkdir()
        shutil.copyfile(ADAPTER, adapter)
        watcher = fixture / "fleet" / "tf" / "tf_fallback.ps1"
        watcher.parent.mkdir(parents=True)
        sentinel = fixture / "unexpected-hook.txt"
        watcher.write_text(f"[IO.File]::AppendAllText('{sentinel}','watch')", encoding="utf-8")
        launchers = {}
        for lane in ("codex", "devin", "grok"):
            relative = f"{lane}-dispatch/{lane}_dispatch.ps1"
            launchers[lane] = target = fixture / relative
            target.parent.mkdir()
            code = (TOOLS / relative).read_text(encoding="utf-8-sig")
            # Replace only machine paths. Every dispatch and admission branch runs from the real script.
            code = code.replace(r"C:\Users\nninn\grokbot-tools", str(fixture))
            code = code.replace(r"C:\AbandonWare\demo-1\demo-1\src\scripts\agent_session_digest.ps1",
                                str(fixture / "unused-digest.ps1"))
            if lane == "devin":
                for key, value in (("DevinExe", binary / "devin.exe"), ("Repo", self.root), ("Inbox", fixture)):
                    code = re.sub(rf"(?m)^\${key}\s*=\s*'.*'$",
                                  lambda _: f"\u0024{key} = '{str(value).replace(chr(39), chr(39)*2)}'", code)
                # Admit against a synthetic healthy host while retaining the real pacing and state rules.
                for signature, sample in (("Get-CpuPercent", "10"), ("Get-FreeRamGB([switch]$RequireVerified)", "32"),
                                          ("Get-FreshHeadlessDevinCount", "0")):
                    function = f"function {signature} {{"
                    self.assertIn(function, code)
                    code = code.replace(function, f"{function}\n  return {sample}", 1)
                recheck = "  # Revalidate current input hashes and leases"
                self.assertIn(recheck, code)
                mutation = ('  if ($env:MEMSYNC_FIXTURE_MUTATE) {\n'
                            '    [IO.File]::WriteAllText($env:MEMSYNC_FIXTURE_MUTATE, '
                            '"Access: read-only`nChanged input B.`n")\n'
                            '  }\n')
                code = code.replace(recheck, mutation + recheck, 1)
            start = "  $p = Start-Process -FilePath 'powershell.exe'" if lane == "devin" else "$p = [Diagnostics.Process]::Start($psi)"
            capture = """if ($env:MEMSYNC_FIXTURE_CAPTURE_CHILD) {
  $tokens=$null; $errors=$null
  [void][Management.Automation.Language.Parser]::ParseInput($child,[ref]$tokens,[ref]$errors)
  $record=@{generated=$true; parseErrors=@($errors | ForEach-Object {$_.Message}); child=$child}
  $record | ConvertTo-Json -Compress | Set-Content -LiteralPath $env:MEMSYNC_FIXTURE_CAPTURE_CHILD -Encoding UTF8
  exit 0
}
"""
            self.assertIn(start, code)
            code = code.replace(start, capture + start, 1)
            target.write_text(code, encoding="utf-8-sig")
        gate = fixture / "codex-dispatch" / "pc_codex_gate.ps1"
        gate.write_text("function Assert-PcCodexSlot { @{ok=$true} }\n", encoding="utf-8")
        devin_dir = launchers["devin"].parent
        shutil.copyfile(TOOLS / "devin-dispatch" / "swe21_policy.py", devin_dir / "swe21_policy.py")
        # The standard policy probes both plan and catalog under the fixture's LOCALAPPDATA.
        probe = local / "Programs/Devin/resources/app/extensions/windsurf/devin/bin/devin.exe"
        probe.parent.mkdir(parents=True)
        shutil.copyfile(exe, probe)
        (devin_dir / "dispatch.config.json").write_text(json.dumps({"managedLocalModel": {
            "model": "swe-2-1-max", "freeUntilExclusive": None,
        }}), encoding="utf-8")
        uaw_gate = fixture / "uaw-gate" / "uaw_gate_lib.ps1"
        uaw_gate.parent.mkdir()
        uaw_code = (TOOLS / "uaw-gate" / uaw_gate.name).read_text(encoding="utf-8-sig")
        uaw_code = uaw_code.replace(r"C:\Users\nninn\grokbot-tools", str(fixture))
        # Exercise the real gate without sampling the host load or writing its logs.
        uaw_gate.write_text(uaw_code + "\nfunction Get-UawCpuPercent { 0 }\n", encoding="utf-8-sig")
        return launchers, sentinel

    def launcher_args(self, launchers, lane, brief):
        opts = (["-Root", self.root, "-Sandbox", "read-only", "-Profile", "none"] if lane == "codex"
                else ["-Root", self.root, "-PermissionMode", "plan"] if lane == "grok"
                else ["-Mode", "inherit", "-MinFreeRamGB", "0", "-Channel", self.root / "channel.md"])
        return ["-File", launchers[lane], "-Brief", brief, *opts]

    def assert_shared_replay_fenced(self, args, lane):
        if lane == "grok":
            forced = json.loads(self.powershell(*args, "-Force", "-Wait").stdout)
            self.assertEqual((forced["reason"], forced["providerAttempts"]), ("read_only_scope_conflict", 0))
        replay_options = {"codex": ("-Force", "-Wait"), "devin": ("-Force",), "grok": ("-Wait",)}
        replay = self.powershell(*args, *replay_options[lane])
        self.assertEqual(json.loads(replay.stdout)["reason"], "shared_attempt_fenced")

    def age_devin_start_fixture(self, lane, result):
        if lane == "devin":
            receipt = Path(result["runDir"]) / "shared-receipt.json"
            past = time.time() - 120
            os.utime(receipt, (past, past))

    def test_brief_mutated_in_admission_is_not_launched(self):
        launchers, _ = self.native_fixture()
        for lane in launchers:
            with self.subTest(lane=lane):
                brief = self.root / f"{lane}'s changing brief.txt"
                brief.write_text("Access: read-only\nREAD-ONLY\nOriginal input A.\n", encoding="utf-8")
                result = self.powershell(*self.launcher_args(launchers, lane, brief), "-SharedTaskId", "task-a",
                                         environment=dict(self.env, MEMSYNC_FIXTURE_MUTATE=str(brief)))
                payload = json.loads(result.stdout)
                self.assertIn(payload.get("reason"), ("shared_brief_changed", "scope_preimage_changed"))
                self.assertFalse((self.root / "fake-starts.txt").exists())

    def test_three_powershell_call_sites_and_opt_out(self):
        launchers, sentinel = self.native_fixture()
        for lane in ("codex", "grok", "devin"):
            with self.subTest(lane=lane):
                brief = self.root / f"{lane}'s brief.txt"
                brief.write_text("Access: read-only\nREAD-ONLY\nUse the original output contract.\n", encoding="utf-8")
                base = self.launcher_args(launchers, lane, brief)
                preview = self.powershell(*base, "-DryRun" if lane == "devin" else "-Preview")
                self.assertEqual(preview.returncode, 0, preview.stderr)
                self.assertNotIn("receiptChallenge", preview.stdout)
                before = self.journal.read_bytes() if self.journal.exists() else None
                preview_shared = self.powershell(*base, "-SharedTaskId", "task-a",
                                                 "-DryRun" if lane == "devin" else "-Preview")
                self.assertEqual(preview_shared.returncode, 0, preview_shared.stderr)
                self.assertEqual(self.journal.read_bytes() if self.journal.exists() else None, before)
                success = self.powershell(*base, "-SharedTaskId", "task-a")
                self.assertEqual(success.returncode, 0, success.stderr)
                result = json.loads(success.stdout)
                self.assertTrue(result["shared"]["ackVerified"], result.get("reason"))
                self.assertEqual(result["shared"]["providerAttempts"], 1)
                run = Path(result["runDir"])
                self.assertTrue((run / "shared-snapshot.json").is_file())
                self.assertFalse((run / "done-watcher.ps1").exists())
                self.assert_shared_replay_fenced(base, lane)
                self.age_devin_start_fixture(lane, result)
                brief.write_text(f"Access: read-only\nREAD-ONLY\n{lane} HTTP fixture.\n", encoding="utf-8")
                status = {"codex": 401, "devin": 403, "grok": 429}[lane]
                failure = self.powershell(*base, "-SharedTaskId", "task-a",
                                          environment=dict(self.env, MEMSYNC_FIXTURE_REPLY=str(status)))
                failed = json.loads(failure.stdout)
                self.assertIn("shared", failed, failed.get("reason"))
                error = failed["shared"]
                self.assertEqual(error["providerHttpStatus"], status)
                self.assertEqual(error["providerAttempts"], 1)
                self.assertFalse(error["ackVerified"])
        self.assertEqual((self.root / "fake-starts.txt").read_text().splitlines(),
                         ["codex", "codex", "grok", "grok", "devin", "devin"])
        self.assertFalse(sentinel.exists())
        self.assertFalse((self.root / "channel.md").exists())

    def test_missing_adapter_and_corrupt_prepare_never_launch(self):
        launchers, _ = self.native_fixture()
        adapter = self.root.parent / "tools" / "memsync" / "launcher_context.py"
        adapter.unlink()
        for lane in launchers:
            brief = self.root / f"{lane}-invalid.txt"
            brief.write_text("Access: read-only\nREAD-ONLY\nLocal fixture.\n", encoding="utf-8")
            args = self.launcher_args(launchers, lane, brief)
            result = json.loads(self.powershell(*args, "-SharedTaskId", "task-a").stdout)
            self.assertEqual(result.get("reason"), "shared_adapter_missing")
            self.assertEqual(result["providerAttempts"], 0)
        self.assertFalse(self.journal.exists())
        shutil.copyfile(ADAPTER, adapter)
        self.seed("task-a", "before-corruption", "committed test row")
        with self.journal.open("ab") as stream:
            stream.write(b'{"torn":')
        for lane in launchers:
            args = self.launcher_args(launchers, lane, self.root / f"{lane}-invalid.txt")
            result = json.loads(self.powershell(*args, "-SharedTaskId", "task-a").stdout)["shared"]
            self.assertEqual(result["reason"], "shared_storage_JournalCorrupt")
            self.assertEqual(result["providerAttempts"], 0)
        adapter.write_text("print('invalid local adapter output')\n", encoding="utf-8")
        for lane in launchers:
            args = self.launcher_args(launchers, lane, self.root / f"{lane}-invalid.txt")
            result = json.loads(self.powershell(*args, "-SharedTaskId", "task-a").stdout)["shared"]
            self.assertEqual(result["reason"], "shared_receipt_unavailable")
            self.assertIsNone(result["providerAttempts"])
        self.assertFalse((self.root / "fake-starts.txt").exists())

    def test_unscoped_child_generation(self):
        launchers, _ = self.native_fixture()
        for lane in launchers:
            with self.subTest(lane=lane):
                brief = self.root / f"{lane} legacy.txt"
                brief.write_text("Access: read-only\nREAD-ONLY\nUnscoped fixture.\n", encoding="utf-8")
                path = self.root / f"{lane} child.json"
                result = self.powershell(*self.launcher_args(launchers, lane, brief),
                                         environment=dict(self.env, MEMSYNC_FIXTURE_CAPTURE_CHILD=str(path)))
                self.assertEqual(result.returncode, 0, result.stderr)
                record = json.loads(path.read_text(encoding="utf-8-sig"))
                self.assertEqual(record["parseErrors"], [])
                self.assertNotIn("launcher_context.py", record["child"])
                self.assertIn({"codex": "approval_policy", "devin": "--respect-workspace-trust",
                               "grok": "--permission-mode"}[lane], record["child"])
        self.assertFalse(self.journal.exists())
        self.assertFalse((self.root / "fake-starts.txt").exists())

    def test_failed_finish_and_unknown_are_fenced_in_every_launcher(self):
        launchers, _ = self.native_fixture()
        memsync = self.root / "scripts" / "memsync.py"
        with memsync.open("a", encoding="utf-8") as stream:
            stream.write("\n_previous = _progress\ndef _progress(paths, args):\n"
                         "    state = __import__('os').environ.get('MEMSYNC_FIXTURE_REPLY')\n"
                         "    if state == 'unknown' and args.event.endswith('-dispatched'):\n"
                         "        from pathlib import Path\n"
                         "        ready = Path(os.environ['MEMSYNC_FIXTURE_READY'])\n"
                         "        deadline = time.monotonic() + 5\n"
                         "        while not ready.exists() and time.monotonic() < deadline:\n"
                         "            time.sleep(0.01)\n"
                         "        raise OSError('local fixture')\n"
                         "    if state == 'finish-failure' and args.event.endswith('-finished'):\n"
                         "        return 1, {'committed': False, 'reason': 'fixture_finish_failure'}\n"
                         "    return _previous(paths, args)\n")
        runner = self.root / "scripts" / "run_verified_command.py"
        runner.write_text("def stop_owned(process):\n    process.wait(timeout=10)\n"
                          "    return {'exitConfirmed': False, 'aliveAfterStop': None}\n", encoding="utf-8")
        for lane in launchers:
            for status in ("finish-failure", "unknown"):
                with self.subTest(lane=lane, status=status):
                    brief = self.root / f"{lane}-{status}.txt"
                    brief.write_text(f"Access: read-only\nREAD-ONLY\n{lane} {status}.\n", encoding="utf-8")
                    args = self.launcher_args(launchers, lane, brief)
                    ready = self.root / f"{lane}-{status}.ready"
                    envelope = json.loads(self.powershell(*args, "-SharedTaskId", "task-a",
                                          environment=dict(self.env, MEMSYNC_FIXTURE_REPLY=status,
                                                           MEMSYNC_FIXTURE_READY=str(ready))).stdout)
                    self.assertIn("shared", envelope, envelope.get("reason"))
                    result = envelope["shared"]
                    self.assertEqual(result["providerAttempts"], 1)
                    self.assertFalse(result["ok"])
                    if status == "unknown":
                        self.assertEqual(ready.read_text(), lane)
                        self.assertIsNone(result["providerExit"])
                        if lane == "devin":
                            self.assertTrue(result["providerExitConfirmed"])
                            self.assertEqual(result["stop"]["policy"], "windows_job.v1")
                            self.assertEqual(result["outcome"], "EXITED_UNVERIFIED")
                        else:
                            self.assertFalse(result["providerExitConfirmed"])
                            self.assertEqual(result["outcome"], "OUTCOME_UNKNOWN")
                    else:
                        self.assertFalse(result["finished"]["committed"])
                    self.assert_shared_replay_fenced(args, lane)
                    self.age_devin_start_fixture(lane, envelope)
        self.assertEqual((self.root / "fake-starts.txt").read_text().splitlines(),
                         ["codex", "codex", "devin", "devin", "grok", "grok"])


if __name__ == "__main__":
    unittest.main()
