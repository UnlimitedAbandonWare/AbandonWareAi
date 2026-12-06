import { Injectable, Logger, Optional } from '@nestjs/common';
import { spawn, spawnSync } from 'child_process';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { LlmResult } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';

/**
 * NEGATIVE branch primary route: SOL 6.1 Ultra via `codex exec` using the user's ChatGPT OAuth login ("어소").
 * Rule Breaker never reads ~/.codex/auth.json or any token; the codex CLI owns the credential.
 * Before every start it asks pc_codex_gate.ps1 for a slot (never kills, refuses at cap: waits up to codex.gateWaitSec).
 */
/** Injectable seams so tests can mock every external process call (no live codex/powershell). */
export interface CodexOAuthDeps {
  spawnSyncFn?: typeof spawnSync;
  spawnFn?: typeof spawn;
  sleep?: (ms: number) => Promise<void>;
}

@Injectable()
export class CodexOAuthProvider {
  private readonly log = new Logger('CodexOAuth');
  constructor(private readonly cfg: RbConfigService, @Optional() private readonly deps: CodexOAuthDeps = {}) {}

  gate(timeoutMs = 60_000): { ok: boolean; info: string; cap?: boolean } {
    const gs = this.cfg.cfg.codex.gateScript;
    // SEC-08: no gate script => refuse closed. Codex must never run ungated.
    if (process.platform !== 'win32' || !fs.existsSync(gs)) return { ok: false, info: 'gate_not_present' };
    const ps = `. '${gs}'; $r = Assert-PcCodexSlot; $r | ConvertTo-Json -Compress`;
    try {
      const r = (this.deps.spawnSyncFn || spawnSync)('powershell', ['-NoProfile', '-Command', ps], { encoding: 'utf8', timeout: timeoutMs });
      if (r.error || r.status !== 0) return { ok: false, info: 'gate_unreadable' };
      const j = JSON.parse((r.stdout || '').trim().split(/\r?\n/).pop() || '{}');
      const cap = j.reason === 'pc_codex_cap';
      // Only classification codes cross this boundary; arbitrary gate JSON can contain private diagnostics.
      return { ok: j.ok === true, info: j.ok === true ? 'gate_ok' : cap ? 'pc_codex_cap' : 'gate_refused', cap };
    }
    // SEC-07: classification code only — gate stderr may contain secrets and must not reach logs/metrics.
    catch { return { ok: false, info: 'gate_unreadable' }; }
  }

  /** Poll the gate while it reports pc_codex_cap: every 30s, up to codex.gateWaitSec (default 600), then codex_gate_timeout. */
  private async waitForGate(deadline = Infinity): Promise<{ ok: boolean; info: string }> {
    const waitMs = ((this.cfg.cfg.codex as { gateWaitSec?: number }).gateWaitSec ?? 600) * 1000;
    const sleep = this.deps.sleep || ((ms: number) => new Promise((r) => setTimeout(r, ms)));
    let waited = 0;
    for (;;) {
      const remaining = deadline - Date.now();
      if (remaining <= 0) return { ok: false, info: 'run_budget_exceeded' };
      const g = this.gate(Math.min(60_000, remaining));
      if (g.ok) return { ok: true, info: g.info };
      if (!g.cap) return { ok: false, info: `codex_gate_refused ${g.info}` };
      if (waited >= waitMs) return { ok: false, info: 'codex_gate_timeout' };
      const step = Math.min(30_000, waitMs - waited, Math.max(0, deadline - Date.now()));
      await sleep(step);
      waited += step;
    }
  }

  /** Precheck: codex must be logged in via ChatGPT OAuth. Never reads auth.json — asks the CLI only. */
  private loginIsChatGpt(timeoutMs: number): boolean {
    try {
      const r = (this.deps.spawnSyncFn || spawnSync)(this.cfg.cfg.codex.bin, ['login', 'status'], {
        encoding: 'utf8', timeout: timeoutMs, shell: process.platform === 'win32', windowsHide: true,
      });
      return !r.error && r.status === 0 && `${r.stdout || ''}\n${r.stderr || ''}`
        .split(/\r?\n/).some((line) => /^Logged in using ChatGPT$/i.test(line.trim()));
    } catch { return false; }
  }

  async complete(system: string, prompt: string, model: string, effort: string, cwd?: string, deadline = Infinity): Promise<LlmResult> {
    const t0 = Date.now();
    const g = await this.waitForGate(deadline);
    if (!g.ok) return this.fail(model, t0, g.info);
    const loginTime = Math.min(15_000, deadline - Date.now());
    if (loginTime <= 0) return this.fail(model, t0, 'run_budget_exceeded');
    const loggedIn = this.loginIsChatGpt(loginTime);
    const execTime = Math.min(this.cfg.cfg.codex.timeoutSec * 1000, deadline - Date.now());
    if (execTime <= 0) return this.fail(model, t0, 'run_budget_exceeded');
    if (!loggedIn) return this.fail(model, t0, 'codex_not_chatgpt_login');
    const outFile = path.join(os.tmpdir(), `rb-codex-${process.pid}-${Date.now()}.txt`);
    const args = ['exec', '--skip-git-repo-check', '-m', model, '-c', `model_reasoning_effort="${effort}"`, '-s', 'read-only', '--output-last-message', outFile, '-'];
    if (cwd) args.splice(1, 0, '-C', cwd);
    const input = `${system}\n\n---\n${prompt}\n\nReply with the JSON object only.`;
    return new Promise<LlmResult>((resolve) => {
      const child = (this.deps.spawnFn || spawn)(this.cfg.cfg.codex.bin, args, { shell: process.platform === 'win32', windowsHide: true, env: { ...process.env, RB_NESTED: '1' } });
      let stderr = '';
      let timedOut = false;
      const timer = setTimeout(() => {
        timedOut = true;
        try { child.kill(); } catch { /* close still owns result collection */ }
      }, execTime);
      child.stderr.on('data', (d) => { stderr += d.toString(); if (stderr.length > 20000) stderr = stderr.slice(-20000); });
      child.stdout.on('data', () => undefined);
      child.on('close', (code) => {
        clearTimeout(timer);
        let content = '';
        try {
          if (!timedOut) content = fs.readFileSync(outFile, 'utf8');
          fs.unlinkSync(outFile);
        } catch { /* no output */ }
        // Do not retry on 401/403/429/usage-limit (user rule). Classify from codex's error lines only —
        // token-usage lines and prompt echoes mentioning e.g. "fix the 429 error" must not trigger this.
        if (this.isAuthOrRateLimit(stderr)) { resolve(this.fail(model, t0, 'codex_auth_or_rate_limit_no_retry')); return; }
        if (timedOut) { resolve(this.fail(model, t0, 'codex_exec_timeout')); return; }
        if (code !== 0 && !content) { resolve(this.fail(model, t0, `codex_exit_${code}`)); return; }
        const usage = this.parseUsage(stderr, input, content);
        resolve({ provider: 'codex-oauth', model: `${model}@${effort}`, content, latencyMs: Date.now() - t0, ok: true, usage });
      });
      child.stdin.write(input); child.stdin.end();
    });
  }

  private isAuthOrRateLimit(stderr: string): boolean {
    const errLines = stderr.split(/\r?\n/).filter((l) => /\b(error|fatal|panic)\b/i.test(l));
    return /\b(401|403|429)\b|rate.?limit|usage.?limit|unauthori/i.test(errLines.join('\n'));
  }

  private parseUsage(stderr: string, input: string, out: string) {
    const m = stderr.match(/tokens used[:\s]+([\d,]+)/i);
    if (m) { const total = Number(m[1].replace(/,/g, '')); const out_ = Math.ceil(out.length / 4); return { promptTokens: Math.max(0, total - out_), completionTokens: out_, estimated: true }; }
    return { promptTokens: Math.ceil(input.length / 4), completionTokens: Math.ceil(out.length / 4), estimated: true };
  }
  private fail(model: string, t0: number, error: string): LlmResult {
    this.log.warn(error.slice(0, 200));
    return { provider: 'codex-oauth', model, content: '', latencyMs: Date.now() - t0, ok: false, error, usage: { promptTokens: 0, completionTokens: 0, estimated: true } };
  }
}
