#!/usr/bin/env node
/*
 * cua_failfast_guard.js — fail-fast gate in front of CUA/GUI tooling.
 *
 * Wraps cua_repl.js-style calls so a session with no attached interactive
 * desktop never reaches coordinate capture (the "coordinate input geometry is
 * unavailable" / "FrameArrived timed out: timed out waiting on channel"
 * stalls). The guard runs scripts/cua_headless_check.py under a hard
 * spawnSync timeout and returns immediately — no channel waiting, ever.
 *
 * Usage:
 *   node tools/cua/cua_failfast_guard.js --check [--timeout MS]
 *       Print the probe JSON and exit 0 (status OK or SKIPPED_HEADLESS).
 *
 *   node tools/cua/cua_failfast_guard.js [--timeout MS] [--cmd-timeout MS] -- <cmd> [args...]
 *       Probe first. SKIPPED_HEADLESS  -> print JSON, exit 0, child NOT run.
 *       OK                           -> run child, propagate its exit code.
 *
 * Env (same contract as scripts/cua_headless_check.py):
 *   CUA_HEADLESS / CUA_NO_GUI / CUA_DISABLE / CUA_DISABLED = truthy -> skip now
 *   CUA_ASSUME_GUI = truthy -> treat display as attached without probing
 *
 * Fail-safe: any precheck error (no python, non-JSON output, spawn timeout)
 * is reported as SKIPPED_HEADLESS. The guard never blocks.
 */
'use strict';

const { spawnSync } = require('child_process');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const CHECK_PY = path.join(ROOT, 'scripts', 'cua_headless_check.py');

const SKIP_STATUS = 'SKIPPED_HEADLESS';
const SKIP_REASON = 'No active GUI display/geometry available';
const FORCE_SKIP_VARS = ['CUA_HEADLESS', 'CUA_NO_GUI', 'CUA_DISABLE', 'CUA_DISABLED'];
const ASSUME_VAR = 'CUA_ASSUME_GUI';

function truthy(v) {
  return !!v && !['0', 'false', 'no', 'off'].includes(String(v).trim().toLowerCase());
}

function skipJson(cause, extra) {
  return { status: SKIP_STATUS, reason: SKIP_REASON, details: Object.assign({ cause }, extra || {}) };
}

function okJson(cause) {
  return { status: 'OK', reason: 'interactive display attached', details: { cause } };
}

function parseArgs(argv) {
  const opts = { check: false, timeoutMs: 20000, cmdTimeoutMs: 0, cmd: null };
  const sep = argv.indexOf('--');
  if (sep >= 0) {
    opts.cmd = argv.slice(sep + 1);
    argv = argv.slice(0, sep);
  }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--check') opts.check = true;
    else if (a === '--timeout') opts.timeoutMs = parseInt(argv[++i], 10) || opts.timeoutMs;
    else if (a === '--cmd-timeout') opts.cmdTimeoutMs = parseInt(argv[++i], 10) || 0;
    else if (a === '-h' || a === '--help') {
      console.log('usage: cua_failfast_guard.js --check [--timeout MS]\n' +
        '       cua_failfast_guard.js [--timeout MS] [--cmd-timeout MS] -- <cmd> [args...]');
      process.exit(0);
    }
  }
  if (!opts.check && !opts.cmd) opts.check = true;
  return opts;
}

function runPrecheck(timeoutMs) {
  for (const v of FORCE_SKIP_VARS) {
    if (truthy(process.env[v])) return skipJson(`env:${v}=1`);
  }
  if (truthy(process.env[ASSUME_VAR])) {
    return okJson(`env:${ASSUME_VAR}=1 (operator override, display not probed)`);
  }

  const probeSec = Math.max(1, Math.ceil(timeoutMs / 1000) - 1);
  const candidates = [
    ['python', ['-B', CHECK_PY, '--timeout', String(probeSec)]],
    ['py', ['-3', '-B', CHECK_PY, '--timeout', String(probeSec)]],
    ['python3', ['-B', CHECK_PY, '--timeout', String(probeSec)]],
  ];
  let lastErr = null;
  for (const [exe, args] of candidates) {
    const r = spawnSync(exe, args, {
      encoding: 'utf8',
      timeout: timeoutMs,
      killSignal: 'SIGKILL',
      windowsHide: true,
    });
    if (r.error) {
      if (r.error.code === 'ENOENT') { lastErr = r.error; continue; }
      return skipJson(`precheck spawn error: ${r.error.code || r.error.message}`);
    }
    const lines = (r.stdout || '').trim().split(/\r?\n/).filter(Boolean);
    try {
      const j = JSON.parse(lines[lines.length - 1]);
      if (j && j.status) return j;
    } catch (e) { /* fall through to non-JSON skip */ }
    return skipJson(`precheck returned non-JSON output (rc=${r.status})`);
  }
  return skipJson(`no python interpreter for precheck: ${lastErr && lastErr.message}`);
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const res = runPrecheck(opts.timeoutMs);

  if (opts.check || !opts.cmd) {
    console.log(JSON.stringify(res));
    process.exit(0);
  }

  if (res.status !== 'OK') {
    // Normalize anything non-OK to the headless contract.
    if (res.status !== SKIP_STATUS) {
      res.status = SKIP_STATUS;
      res.reason = SKIP_REASON;
    }
    console.log(JSON.stringify(res));
    process.exit(0);
  }

  process.stderr.write(`[cua_failfast_guard] display OK -> running: ${opts.cmd.join(' ')}\n`);
  const child = spawnSync(opts.cmd[0], opts.cmd.slice(1), {
    stdio: 'inherit',
    timeout: opts.cmdTimeoutMs > 0 ? opts.cmdTimeoutMs : undefined,
    windowsHide: false,
  });
  if (child.error) {
    if (child.error.code === 'ETIMEDOUT' || child.signal === 'SIGTERM') {
      process.stderr.write(`[cua_failfast_guard] child timed out after ${opts.cmdTimeoutMs}ms\n`);
      process.exit(124);
    }
    process.stderr.write(`[cua_failfast_guard] spawn error: ${child.error.message}\n`);
    process.exit(2);
  }
  process.exit(child.status === null ? 1 : child.status);
}

main();
