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
  readonly profile?: string;
  constructor() {
    this.root = process.env.RB_ROOT || path.resolve(__dirname, '..', '..');
    const file = process.env.RB_CONFIG || path.join(this.root, 'rb.config.json');
    this.cfg = JSON.parse(fs.readFileSync(file, 'utf8')) as RbConfig;
    const neutral = this.cfg.agents.neutral;
    if (process.env.RB_PROFILE) {
      const selector = process.env.RB_PROFILE;
      const fileName = /^[\w-]+$/.test(selector)
        ? path.join(this.root, 'profiles', selector + '.profile.json')
        : path.resolve(this.root, selector);
      if (path.extname(fileName).toLowerCase() !== '.json') throw new Error('RB_PROFILE requires a JSON profile');
      let overlay: unknown;
      try { overlay = JSON.parse(fs.readFileSync(fileName, 'utf8')); }
      catch { throw new Error('RB_PROFILE could not be read as JSON'); }
      if (!overlay || typeof overlay !== 'object' || Array.isArray(overlay)) throw new Error('Invalid RB_PROFILE object');
      const fields = overlay as Record<string, unknown>;
      neutral.model = this.neutralModel(fields.model) ?? neutral.model;
      neutral.fallbackModel = this.neutralModel(fields.fallbackModel) ?? neutral.fallbackModel;
      neutral.numCtx = this.neutralContext(fields.numCtx) ?? neutral.numCtx;
      if (typeof fields.temperature === 'number' && fields.temperature >= 0 && fields.temperature <= 2) {
        neutral.temperature = fields.temperature;
      }
      this.profile = path.parse(fileName).name.replace(/\.profile$/i, '');
    }

    // Env overrides take precedence over the optional profile.
    if (process.env.RB_POSITIVE_URL) this.cfg.agents.positive.baseUrl = process.env.RB_POSITIVE_URL;
    if (process.env.RB_NEUTRAL_URL) this.cfg.agents.neutral.baseUrl = process.env.RB_NEUTRAL_URL;
    const model = this.neutralModel(process.env.RB_NEUTRAL_MODEL);
    const fallbackModel = this.neutralModel(process.env.RB_FALLBACK_MODEL);
    const neutralFallbackModel = this.neutralModel(process.env.RB_NEUTRAL_FALLBACK_MODEL);
    const numCtx = this.neutralContext(process.env.RB_NEUTRAL_NUM_CTX);
    if (model) neutral.model = model;
    if (fallbackModel) neutral.fallbackModel = fallbackModel;
    if (neutralFallbackModel) neutral.fallbackModel = neutralFallbackModel;
    if (numCtx !== undefined) neutral.numCtx = numCtx;
    if (process.env.RB_PORT) this.cfg.port = Number(process.env.RB_PORT);
  }
  private neutralModel(value: unknown): string | undefined {
    if (typeof value !== 'string' || !/^[a-z\d][a-z\d._/-]*(?::[a-z\d][a-z\d._-]*)?$/i.test(value)) return undefined;
    const parts = value.toLowerCase().split(/[/:]/);
    return parts.includes('groq') || parts.includes('qwen3-coder') ? undefined : value;
  }

  private neutralContext(value: unknown): number | undefined {
    const ctx = typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : value;
    if (typeof ctx === 'number' && Number.isInteger(ctx) && ctx > 0) return Math.min(ctx, 32768);
    return undefined;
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
      name: this.cfg.name, port: this.cfg.port, loop: this.cfg.loop, profile: this.profile,
      agents: Object.fromEntries(Object.entries(a).map(([k, v]) => [k, {
        role: v.role, provider: v.provider, model: v.model, baseUrl: v.baseUrl, temperature: v.temperature, numCtx: v.numCtx,
        reasoningEffort: v.reasoningEffort, webSearch: v.webSearch,
        fallbacks: (v.fallbacks || []).map(f => ({ provider: f.provider, model: f.model, keyEnv: f.keyEnv, keyPresent: !!process.env[f.keyEnv] })),
      }])),
    };
  }
}
