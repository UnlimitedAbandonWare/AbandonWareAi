import { Injectable } from '@nestjs/common';
import * as fs from 'fs';
import * as path from 'path';

export interface AgentCfg {
  role: string; provider: string; model: string; baseUrl?: string; temperature: number; topP?: number;
  numCtx?: number; persona: string; reasoningEffort?: string; webSearch?: boolean; fallbackModel?: string;
  fallbacks?: { provider: string; model: string; keyEnv: string; baseUrl: string }[]; vramBudgetMiB?: number;
}
export interface RbConfig {
  name: string; port: number; dataDir: string;
  loop: { maxIterations: number; acceptScore: number; finalVerifyWithSol: boolean; positiveCandidates: number };
  agents: { positive: AgentCfg; negative: AgentCfg; neutral: AgentCfg };
  policy: { hardDeny: string[]; needsUserOk: string[]; secretEnvNames: string[] };
  codex: { bin: string; gateScript: string; timeoutSec: number };
}

@Injectable()
export class RbConfigService {
  readonly root: string;
  readonly cfg: RbConfig;
  constructor() {
    this.root = process.env.RB_ROOT || path.resolve(__dirname, '..', '..');
    const file = process.env.RB_CONFIG || path.join(this.root, 'rb.config.json');
    this.cfg = JSON.parse(fs.readFileSync(file, 'utf8')) as RbConfig;
    // env overrides (non-secret only)
    if (process.env.RB_POSITIVE_URL) this.cfg.agents.positive.baseUrl = process.env.RB_POSITIVE_URL;
    if (process.env.RB_NEUTRAL_URL) this.cfg.agents.neutral.baseUrl = process.env.RB_NEUTRAL_URL;
    if (process.env.RB_NEUTRAL_MODEL) this.cfg.agents.neutral.model = process.env.RB_NEUTRAL_MODEL;
    if (process.env.RB_PORT) this.cfg.port = Number(process.env.RB_PORT);
  }
  dataPath(...p: string[]): string {
    const d = path.join(this.root, this.cfg.dataDir, ...p);
    fs.mkdirSync(path.dirname(d), { recursive: true });
    return d;
  }
  persona(name: 'positive' | 'negative' | 'neutral'): string {
    try { return fs.readFileSync(path.join(this.root, this.cfg.agents[name].persona), 'utf8'); } catch { return ''; }
  }
  /** Public view: never includes secret values (only env var NAMES and whether they are set). */
  publicView(): unknown {
    const a = this.cfg.agents;
    return {
      name: this.cfg.name, port: this.cfg.port, loop: this.cfg.loop,
      agents: Object.fromEntries(Object.entries(a).map(([k, v]) => [k, {
        role: v.role, provider: v.provider, model: v.model, baseUrl: v.baseUrl, temperature: v.temperature, numCtx: v.numCtx,
        reasoningEffort: v.reasoningEffort, webSearch: v.webSearch,
        fallbacks: (v.fallbacks || []).map(f => ({ provider: f.provider, model: f.model, keyEnv: f.keyEnv, keyPresent: !!process.env[f.keyEnv] })),
      }])),
    };
  }
}
