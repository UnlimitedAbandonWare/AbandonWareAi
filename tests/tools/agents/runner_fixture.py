"""Isolated, offline harness for the current product runner (no credentials)."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
RUNNER = ROOT / "tools/agents/run-agent.mjs"
NODE = shutil.which("node")

FAKE = r'''
import fs from 'node:fs';
if (process.argv.includes('--version')) {
  console.log('codex-cli 0.163.0 (offline fixture)'); process.exit(0);
}
if (process.argv.includes('--help')) {
  console.log(process.argv.includes('resume')
    ? 'Usage: codex exec resume [OPTIONS] [SESSION_ID] [PROMPT]'
    : 'Usage: codex exec [OPTIONS] [PROMPT]');
  console.log('--sandbox\n--cd\n--json\n--model\n--config\n--output-last-message\n--output-schema');
  process.exit(0);
}
const p = JSON.parse(fs.readFileSync(0, 'utf8'));
const args = process.argv.slice(2);
console.error(`fixture:${p.marker}`);
if (p.barrier) {
  fs.writeFileSync(`${p.barrier}.${p.marker}`, 'entered');
  const deadline = Date.now() + 10000;
  while (!fs.existsSync(`${p.barrier}.release`)) {
    if (Date.now() > deadline) process.exit(9);
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 10);
  }
}
if (p.scenario === 'timeout') {
  console.log(JSON.stringify({type:'thread.started', thread_id:p.threadId}));
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 10000);
}
if (p.scenario === 'empty') process.exit(0);
if (p.scenario === 'reverse-events') {
  console.log(JSON.stringify({type:'turn.completed'}));
  console.log(JSON.stringify({type:'thread.started',thread_id:p.threadId}));
  process.exit(0);
}
if (p.scenario === 'malformed') console.log('not-json');
if (p.scenario !== 'missing') console.log(JSON.stringify({
  type:'thread.started', thread_id:p.scenario === 'mismatch' ? 'different-thread' : p.threadId || 'fixture-thread'
}));
console.log(JSON.stringify({type:'turn.started'}));
console.log(JSON.stringify({type:'item.completed', item:{type:'agent_message', text:p.marker}, args}));
const finalIndex = args.indexOf('--output-last-message');
if (finalIndex >= 0) fs.writeFileSync(args[finalIndex + 1], p.marker);
console.log(JSON.stringify({type:p.scenario === 'failed' ? 'turn.failed' : 'turn.completed'}));
if (p.scenario === 'incomplete-last-turn') console.log(JSON.stringify({type:'turn.started'}));
process.exit(p.scenario === 'nonzero' ? 7 : 0);
'''


class RunnerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="runner contract ")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.fake = self.base / "fake codex.mjs"
        self.fake.write_text(FAKE, encoding="utf-8")
        self.freeze = self.base / "freeze date.mjs"
        self.freeze.write_text("const RealDate = Date; globalThis.Date = class extends RealDate {"
                               "constructor(...a) { super(...(a.length ? a : ['2026-11-09T00:00:00Z'])); }"
                               "static now() { return new RealDate('2026-11-09T00:00:00Z').getTime(); }};",
                               encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items()
                    if k.upper() in {"SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "PATHEXT"}}
        empty_path = self.base / "empty path"
        empty_path.mkdir()
        # A missing fixture executable must never resolve the user's real CLI.
        self.env.update(PATH=str(empty_path), CODEX_EXE=str(self.fake), AWX_AGY_YOLO="0",
                        AWX_AGENT_RUNS_DIR=str(self.base / "run artifacts"))

    def command(self, marker="ONE", extra=(), **payload):
        prompt = self.base / f"prompt {marker}.md"
        prompt.write_text(json.dumps(dict(marker=marker, **payload)), encoding="utf-8")
        return [NODE, "--import", self.freeze.as_uri(), str(RUNNER), "--cli", "codex",
                "--role", "same role!?", "--prompt-file", str(prompt), *extra]

    def invoke(self, marker="ONE", extra=(), **payload):
        result = subprocess.run(self.command(marker, extra, **payload), cwd=ROOT, env=self.env,
                                capture_output=True, text=True, timeout=20)
        return self.receipt(result)

    def receipt(self, result):
        matches = re.findall(r"^\[run-agent\] runDir=(.+)$", result.stdout, flags=re.M)
        self.assertEqual(len(matches), 1, result.stderr)
        run_dir = Path(matches[0].strip())
        self.assertTrue(run_dir.is_dir())
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(meta["runDir"]), run_dir)
        return result, run_dir, meta

    def snapshot(self, run_dir):
        return {p.name: p.read_bytes() for p in run_dir.iterdir() if p.is_file()}

    def assert_marker(self, run_dir, meta, marker):
        self.assertEqual(json.loads((run_dir / "prompt.md").read_text())["marker"], marker)
        events = [json.loads(line) for line in (run_dir / meta["stdoutFile"]).read_text().splitlines()]
        self.assertEqual([e["item"]["text"] for e in events if e["type"] == "item.completed"], [marker])
        self.assertIn(f"fixture:{marker}", (run_dir / "stderr.log").read_text())
