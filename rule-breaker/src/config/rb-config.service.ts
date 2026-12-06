import { Injectable } from '@nestjs/common';
import * as fs from 'fs';
import * as path from 'path';
import { ModelTier } from '../contracts/types';
import {
  applyModelRoutingEscalation,
  MODEL_ROUTING_BASE_TIER,
  ModelRoutingSignals,
  ModelRoutingWork,
  normalizeModelRoutingWork,
} from '../policy/api-task-classifier';

export interface ModelTierRouteConfig {
  provider?: string;
  model?: string;
  baseUrl?: string;
  reasoningEffort?: string;
}

export interface ModelRoutingConfig {
  work?: Partial<Record<ModelRoutingWork, ModelTier>>;
  tiers?: Partial<Record<ModelTier, ModelTierRouteConfig>>;
  local?: ModelTierRouteConfig;
  mid?: ModelTierRouteConfig;
  high?: ModelTierRouteConfig;
}

export interface ResolvedModelRoute {
  tier: ModelTier;
  executionTier: ModelTier;
  work?: ModelRoutingWork;
  escalationTriggers: string[];
  localExecutionReason?: 'local_only_high_tier_fence';
  provider: string;
  model: string;
  baseUrl?: string;
  temperature: number;
  topP?: number;
  numCtx?: number;
  reasoningEffort?: string;
  secondaryModel?: string;
  nonRetryStatuses: [401, 403, 429];
  retryOnAuthOrRateLimit: false;
  authOrRateLimitPolicy: 'no_retry';
  fallbackEnabled: false;
  paidAutoFallback: false;
  fallbacks: [];
  localOnly: boolean;
  neverUse: ['groq', 'duckduckgo'];
}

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
  modelRouting?: ModelRoutingConfig;
  routing?: ModelRoutingConfig;
}

function isModelTier(value: unknown): value is ModelTier {
  return value === 'local' || value === 'mid' || value === 'high';
}

function isObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

function retiredRoutingValue(value: string): boolean {
  const lower = value.toLowerCase();
  return lower.includes('groq') || lower.includes('duckduckgo') || lower.includes('qwen3-coder');
}

function safeProvider(value: unknown): string | undefined {
  return typeof value === 'string' && /^[a-z][a-z0-9._-]*$/i.test(value) && !retiredRoutingValue(value) ? value : undefined;
}

function safeRoutingModel(value: unknown): string | undefined {
  return typeof value === 'string' && /^[a-z\d][a-z\d._/-]*(?::[a-z\d][a-z\d._-]*)?$/i.test(value) && !retiredRoutingValue(value) ? value : undefined;
}

function safeReasoningEffort(value: unknown): string | undefined {
  return typeof value === 'string' && /^(?:low|medium|high|ultra)$/i.test(value) ? value : undefined;
}

function safeLoopbackHttpUrl(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined;
  try {
    const url = new URL(value);
    return url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) ? value : undefined;
  } catch { return undefined; }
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

  /** Canonical tier for a routing workload; malformed or missing routing config falls back to safe local/mid/high defaults. */
  modelTierForWork(workOrTier: string, signals: ModelRoutingSignals = {}): ModelTier {
    if (isModelTier(workOrTier)) return workOrTier;
    const work = normalizeModelRoutingWork(workOrTier) ?? 'classification';
    return applyModelRoutingEscalation(this.modelRoutingWorkTiers()[work], signals).tier;
  }

  /** Resolve a workload or explicit tier to concrete provider/model settings without enabling paid fallback chains. */
  modelRoute(workOrTier: string, options: { localOnly?: boolean; signals?: ModelRoutingSignals } = {}): ResolvedModelRoute {
    if (isModelTier(workOrTier)) return this.modelRouteForTier(workOrTier, options);
    const work = normalizeModelRoutingWork(workOrTier) ?? 'classification';
    const escalated = applyModelRoutingEscalation(this.modelRoutingWorkTiers()[work], options.signals);
    return {
      ...this.modelRouteForTier(escalated.tier, options),
      work,
      escalationTriggers: escalated.triggers,
    };
  }

  modelRouteForTier(tier: ModelTier, options: { localOnly?: boolean } = {}): ResolvedModelRoute {
    const localOnly = !!options.localOnly;
    const executionTier: ModelTier = localOnly && tier === 'high' ? 'mid' : tier;
    const agents = this.cfg.agents;
    const agent = executionTier === 'local' ? agents.positive : executionTier === 'mid' ? agents.neutral : agents.negative;
    const override = this.modelRouteOverride(executionTier);
    const provider = safeProvider(override.provider) ?? agent.provider;
    const model = safeRoutingModel(override.model) ?? agent.model;
    const overrideUrl = provider === 'ollama' ? safeLoopbackHttpUrl(override.baseUrl) : undefined;
    const baseUrl = overrideUrl ?? agent.baseUrl;
    const reasoningEffort = safeReasoningEffort(override.reasoningEffort) ?? agent.reasoningEffort;
    const secondaryModel = executionTier === 'mid' ? safeRoutingModel(agent.fallbackModel) : undefined;
    return {
      tier,
      executionTier,
      escalationTriggers: [],
      ...(localOnly && tier === 'high' ? { localExecutionReason: 'local_only_high_tier_fence' as const } : {}),
      provider,
      model,
      ...(baseUrl ? { baseUrl } : {}),
      temperature: agent.temperature,
      ...(agent.topP !== undefined ? { topP: agent.topP } : {}),
      ...(agent.numCtx !== undefined ? { numCtx: agent.numCtx } : {}),
      ...(reasoningEffort ? { reasoningEffort } : {}),
      ...(secondaryModel ? { secondaryModel } : {}),
      nonRetryStatuses: [401, 403, 429],
      retryOnAuthOrRateLimit: false,
      authOrRateLimitPolicy: 'no_retry',
      fallbackEnabled: false,
      paidAutoFallback: false,
      fallbacks: [],
      localOnly,
      neverUse: ['groq', 'duckduckgo'],
    };
  }

  modelRoutingView(): unknown {
    return {
      work: this.modelRoutingWorkTiers(),
      tiers: {
        local: this.modelRouteForTier('local'),
        mid: this.modelRouteForTier('mid'),
        high: this.modelRouteForTier('high'),
      },
      nonRetryStatuses: [401, 403, 429],
      retryOnAuthOrRateLimit: false,
      authOrRateLimitPolicy: 'no_retry',
      paidAutoFallback: false,
      neverUse: ['groq', 'duckduckgo'],
    };
  }

  private rawModelRouting(): Record<string, unknown> {
    const raw = (this.cfg as RbConfig & { modelRouting?: unknown; routing?: unknown }).modelRouting
      ?? (this.cfg as RbConfig & { routing?: unknown }).routing;
    return isObject(raw) ? raw : {};
  }

  private modelRouteOverride(tier: ModelTier): ModelTierRouteConfig {
    const raw = this.rawModelRouting();
    const tiers = isObject(raw.tiers) ? raw.tiers : {};
    const override = tiers[tier] ?? raw[tier];
    return isObject(override) ? override as ModelTierRouteConfig : {};
  }

  private modelRoutingWorkTiers(): Record<ModelRoutingWork, ModelTier> {
    const merged = { ...MODEL_ROUTING_BASE_TIER };
    const work = this.rawModelRouting().work;
    if (isObject(work)) {
      for (const [key, value] of Object.entries(work)) {
        const normalized = normalizeModelRoutingWork(key);
        if (normalized && isModelTier(value)) merged[normalized] = value;
      }
    }
    return merged;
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
      modelRouting: this.modelRoutingView(),
      agents: Object.fromEntries(Object.entries(a).map(([k, v]) => [k, {
        role: v.role, provider: v.provider, model: v.model, baseUrl: v.baseUrl, temperature: v.temperature, numCtx: v.numCtx,
        reasoningEffort: v.reasoningEffort, webSearch: v.webSearch,
        fallbacks: (v.fallbacks || []).map(f => ({ provider: f.provider, model: f.model, keyEnv: f.keyEnv, keyPresent: !!process.env[f.keyEnv] })),
      }])),
    };
  }
}
