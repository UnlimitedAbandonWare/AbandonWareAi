import { createHash } from 'node:crypto';
import type { Evidence, GateDecision, IterationRecord, ModelTier, RbTask } from '../contracts/types';
import { applyModelRoutingEscalation, classifyFailureTaxonomy } from '../policy/api-task-classifier';
import type { ModelRoutingSignals } from '../policy/api-task-classifier';

export const WORKLOAD_PROFILES = [
  'trivial_single',
  'external_grounding',
  'hypothesis_dual',
  'complex_sol_deep',
  'conflict_sol_cross_verify',
  'over_refusal_remediation',
  'local_private_locked',
] as const;

export type WorkloadProfile = typeof WORKLOAD_PROFILES[number];
export type DynamicWorkloadProfile = WorkloadProfile;

export const NON_RETRY_STATUSES: readonly [401, 403, 429] = [401, 403, 429];
export const NEVER_USE_PROVIDERS: readonly ['groq', 'duckduckgo'] = ['groq', 'duckduckgo'];

export interface WorkloadProfileDefinition {
  baseTier: ModelTier;
  routingReason: string;
  capabilities: readonly string[];
}

export const WORKLOAD_PROFILE_DEFINITIONS: Record<WorkloadProfile, WorkloadProfileDefinition> = {
  trivial_single: {
    baseTier: 'local',
    routingReason: 'trivial_single: one bounded local pass is sufficient for a direct low-complexity ask',
    capabilities: ['single_pass', 'low_cost'],
  },
  external_grounding: {
    baseTier: 'local',
    routingReason: 'external_grounding: local synthesis consumes approved external evidence without broad escalation',
    capabilities: ['external_grounding', 'evidence_bound', 'web_grounding'],
  },
  hypothesis_dual: {
    baseTier: 'mid',
    routingReason: 'hypothesis_dual: competing hypotheses need mid-tier comparison and synthesis',
    capabilities: ['dual_hypothesis', 'comparison', 'synthesis'],
  },
  complex_sol_deep: {
    baseTier: 'high',
    routingReason: 'complex_sol_deep: deep multi-step reasoning uses the SOL high tier',
    capabilities: ['deep_reasoning', 'multi_step', 'sol_high_tier'],
  },
  conflict_sol_cross_verify: {
    baseTier: 'high',
    routingReason: 'conflict_sol_cross_verify: evidenced conflict requires independent SOL cross-verification',
    capabilities: ['cross_verify', 'conflict_resolution', 'sol_high_tier'],
  },
  over_refusal_remediation: {
    baseTier: 'mid',
    routingReason: 'over_refusal_remediation: unevidenced refusals are remediated by evidence-bound local synthesis before escalation',
    capabilities: ['over_refusal_remediation', 'evidence_bound', 'refusal_discounting'],
  },
  local_private_locked: {
    baseTier: 'mid',
    routingReason: 'local_private_locked: privacy-sensitive work is locked to loopback local models',
    capabilities: ['local_only', 'privacy_lock', 'private_context'],
  },
};

export interface ModelEndpoint {
  tier: ModelTier;
  provider: string;
  model: string;
  baseUrl?: string;
  reasoningEffort?: string;
  temperature?: number;
  topP?: number;
  numCtx?: number;
}

export const DEFAULT_MODEL_CATALOG: Record<ModelTier, ModelEndpoint> = {
  local: {
    tier: 'local',
    provider: 'ollama',
    model: 'qwen3.5:9b',
    baseUrl: 'http://127.0.0.1:11437',
    temperature: 1.05,
    topP: 0.95,
    numCtx: 16384,
  },
  mid: {
    tier: 'mid',
    provider: 'ollama',
    model: 'qwen3.6-27b-coding:q4_k_m',
    baseUrl: 'http://127.0.0.1:11438',
    temperature: 0.25,
    topP: 0.9,
    numCtx: 16384,
  },
  high: {
    tier: 'high',
    provider: 'codex-oauth',
    model: 'gpt-6.2-sol',
    reasoningEffort: 'ultra',
    temperature: 0.2,
  },
};

export interface DynamicModelRouterOptions {
  models?: Partial<Record<ModelTier, Partial<ModelEndpoint>>>;
  localOnly?: boolean;
  now?: () => string;
}

export interface DynamicRouteInput<TPayload = unknown> {
  profile: WorkloadProfile | string;
  requestedModel?: string;
  task?: RbTask;
  goal?: string;
  context?: string;
  testCommand?: string;
  payload?: TPayload;
  iterations?: IterationRecord[];
  evidence?: Evidence[];
  metadata?: Record<string, unknown>;
  localOnly?: boolean;
  sensitive?: boolean;
  gate?: GateDecision;
  signals?: ModelRoutingSignals;
  priorFailureCauses?: (string | undefined)[];
}

export interface FallbackHop {
  from: string;
  to: string;
  reason: string;
}

export interface RoutingReceipt {
  schemaVersion: 'rb.dynamic-model-routing.v1';
  workloadProfile: WorkloadProfile;
  requestedModel: string;
  selectedModel: string;
  requestedModelId: string;
  selectedModelId: string;
  requestedProvider?: string;
  selectedProvider: string;
  requestedTier?: ModelTier;
  selectedTier: ModelTier;
  baseTier: ModelTier;
  desiredTier: ModelTier;
  executionTier: ModelTier;
  fallbackPath: string[];
  fallbackHops: FallbackHop[];
  routingReason: string;
  triggers: string[];
  capabilities: string[];
  localOnly: boolean;
  sensitive: boolean;
  privacyFenceApplied: boolean;
  privacyFenceReason?: 'local_only_high_tier_fence' | 'local_only_remote_provider_fence';
  selectedEndpointPrivacySafe: boolean;
  authOrRateLimitNoRetry: boolean;
  nonRetryStatuses: readonly [401, 403, 429];
  retryOnAuthOrRateLimit: false;
  authOrRateLimitPolicy: 'no_retry';
  fallbackEnabled: false;
  paidAutoFallback: false;
  fallbacks: readonly never[];
  neverUse: readonly ['groq', 'duckduckgo'];
  selectedAt: string;
}

export interface ContextPrivacyReceipt {
  localOnly: boolean;
  sensitive: boolean;
  remoteForbidden: boolean;
  remoteProviderAllowed: boolean;
  remoteProviderSelected: boolean;
  transferScope: 'local_only' | 'remote_allowed';
  redactionRequired: boolean;
  redactionApplied: false;
}

export interface ContextLosslessReceipt {
  verified: true;
  algorithm: 'structured-clone+sha256-canonical-v1';
  sourceHash: string;
  handoffHash: string;
  fields: string[];
}

export interface ContextHandoffPacket<TPayload = unknown> {
  schemaVersion: 'rb.context-handoff.v1';
  packetId: string;
  createdAt: string;
  workloadProfile: WorkloadProfile;
  task?: RbTask;
  goal: string;
  context?: string;
  testCommand?: string;
  payload?: TPayload;
  iterations: IterationRecord[];
  evidence: Evidence[];
  metadata: Record<string, unknown>;
  privacy: ContextPrivacyReceipt;
  lossless: ContextLosslessReceipt;
  routing: RoutingReceipt;
}

export interface DynamicRoutingResult<TPayload = unknown> {
  packet: ContextHandoffPacket<TPayload>;
  receipt: RoutingReceipt;
}

const MODEL_TIERS: readonly ModelTier[] = ['local', 'mid', 'high'];
const PROVIDER_PREFIXES = new Set([
  'ollama', 'local', 'mock', 'codex-oauth', 'chatgpt-oauth', 'openai', 'openai-api', 'gemini', 'gemini-api',
]);

export function normalizeWorkloadProfile(value: unknown): WorkloadProfile | undefined {
  if (typeof value !== 'string') return undefined;
  const key = value.trim()
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .toLowerCase()
    .replace(/[\s-]+/g, '_')
    .replace(/_+/g, '_');
  return (WORKLOAD_PROFILES as readonly string[]).includes(key) ? key as WorkloadProfile : undefined;
}

export function isWorkloadProfile(value: unknown): value is WorkloadProfile {
  return normalizeWorkloadProfile(value) !== undefined;
}

export function modelEndpointId(endpoint: Pick<ModelEndpoint, 'provider' | 'model'>): string {
  return `${endpoint.provider}:${endpoint.model}`;
}

function mergedCatalog(options: DynamicModelRouterOptions): Record<ModelTier, ModelEndpoint> {
  const merge = (tier: ModelTier): ModelEndpoint => ({
    ...DEFAULT_MODEL_CATALOG[tier],
    ...(options.models?.[tier] ?? {}),
    tier,
  });
  return { local: merge('local'), mid: merge('mid'), high: merge('high') };
}

function normalizeKey(value: string): string {
  return value.trim().toLowerCase();
}

function parseModelIdentifier(value: string): { provider?: string; model: string } {
  const trimmed = value.trim();
  const firstColon = trimmed.indexOf(':');
  if (firstColon > 0) {
    const prefix = trimmed.slice(0, firstColon).toLowerCase();
    if (PROVIDER_PREFIXES.has(prefix) && trimmed.slice(firstColon + 1)) {
      return { provider: prefix, model: trimmed.slice(firstColon + 1) };
    }
  }
  return { model: trimmed };
}

function inferRequestedModel(value: string, catalog: Record<ModelTier, ModelEndpoint>): { tier?: ModelTier; provider?: string; model: string } {
  const parsed = parseModelIdentifier(value);
  const exact = normalizeKey(value);
  const bare = normalizeKey(parsed.model);
  for (const tier of MODEL_TIERS) {
    const endpoint = catalog[tier];
    if (bare === normalizeKey(endpoint.model) || exact === normalizeKey(modelEndpointId(endpoint))) {
      return { tier, provider: parsed.provider ?? endpoint.provider, model: endpoint.model };
    }
  }
  if (parsed.provider === 'codex-oauth' || parsed.provider === 'chatgpt-oauth' || parsed.provider === 'openai'
    || parsed.provider === 'openai-api' || parsed.provider === 'gemini' || parsed.provider === 'gemini-api'
    || /gpt-6\.2-sol/i.test(parsed.model)) {
    return { tier: 'high', provider: parsed.provider ?? 'codex-oauth', model: parsed.model };
  }
  if (parsed.provider === 'ollama' || parsed.provider === 'local') {
    return { tier: 'local', provider: parsed.provider, model: parsed.model };
  }
  return { provider: parsed.provider, model: parsed.model };
}

function loopbackHttpUrl(value: string | undefined): boolean {
  if (!value) return true;
  try {
    const url = new URL(value);
    return url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(url.hostname)
      && !url.username && !url.password;
  } catch {
    return false;
  }
}

export function isPrivacySafeProvider(provider: string): boolean {
  const normalized = provider.trim().toLowerCase();
  return normalized === 'local' || normalized === 'mock' || normalized.startsWith('ollama');
}

export function isPrivacySafeEndpoint(endpoint: Pick<ModelEndpoint, 'provider' | 'baseUrl'>): boolean {
  const provider = endpoint.provider.trim().toLowerCase();
  if (provider === 'local' || provider === 'mock') return true;
  return provider.startsWith('ollama') && loopbackHttpUrl(endpoint.baseUrl);
}

function uniquePush(list: string[], value: string): void {
  if (value && !list.includes(value)) list.push(value);
}

function uniqueTiers(values: ModelTier[]): ModelTier[] {
  return [...new Set(values)];
}

function selectPrivacySafeTier(desiredTier: ModelTier, catalog: Record<ModelTier, ModelEndpoint>): { tier: ModelTier; endpoint: ModelEndpoint } | undefined {
  const order = desiredTier === 'local' ? ['local', 'mid'] as ModelTier[] : ['mid', 'local'] as ModelTier[];
  for (const tier of uniqueTiers(order)) {
    const endpoint = catalog[tier];
    if (isPrivacySafeEndpoint(endpoint)) return { tier, endpoint };
  }
  return undefined;
}

export function selectDynamicModel(input: DynamicRouteInput, options: DynamicModelRouterOptions = {}): RoutingReceipt {
  const profile = normalizeWorkloadProfile(input.profile);
  if (!profile) throw new Error(`unknown_workload_profile:${String(input.profile)}`);
  const definition = WORKLOAD_PROFILE_DEFINITIONS[profile];
  const catalog = mergedCatalog(options);
  const gate = input.gate;
  const sensitive = Boolean(input.sensitive || gate?.sensitive);
  const privacyLockedProfile = profile === 'local_private_locked';
  const localOnly = Boolean(options.localOnly || input.localOnly || sensitive || gate?.localOnly
    || input.task?.negativeProvider === 'local' || privacyLockedProfile);

  const escalation = applyModelRoutingEscalation(definition.baseTier, input.signals ?? {});
  const requestedTierBeforeFences = escalation.tier;
  const preferredEndpoint = catalog[requestedTierBeforeFences];
  const triggers = [...escalation.triggers];
  const taxonomy = classifyFailureTaxonomy(...(input.priorFailureCauses ?? []));
  const authOrRateLimitNoRetry = taxonomy.authOrRateLimited;
  let desiredTier = requestedTierBeforeFences;
  let noRetryDegraded = false;
  if (authOrRateLimitNoRetry && desiredTier === 'high') {
    desiredTier = 'mid';
    noRetryDegraded = true;
    uniquePush(triggers, 'provider_auth_or_rate_limit_no_retry');
  }

  const explicitRequestedModel = typeof input.requestedModel === 'string' && input.requestedModel.trim()
    ? input.requestedModel.trim()
    : undefined;
  const requestedModel = explicitRequestedModel ?? preferredEndpoint.model;
  const inferred = inferRequestedModel(requestedModel, catalog);
  const requestedProvider = explicitRequestedModel ? inferred.provider : preferredEndpoint.provider;
  const requestedTier = explicitRequestedModel ? inferred.tier : requestedTierBeforeFences;
  const requestedModelId = requestedProvider ? `${requestedProvider}:${inferred.model}` : requestedModel;

  let executionTier = desiredTier;
  let selectedEndpoint = catalog[desiredTier];
  let privacyFenceApplied = false;
  let privacyFenceReason: RoutingReceipt['privacyFenceReason'];
  if (localOnly && (desiredTier === 'high' || !isPrivacySafeEndpoint(selectedEndpoint))) {
    const safe = selectPrivacySafeTier(desiredTier, catalog);
    if (!safe) throw new Error('local_only_no_safe_model_route');
    privacyFenceApplied = true;
    privacyFenceReason = desiredTier === 'high' ? 'local_only_high_tier_fence' : 'local_only_remote_provider_fence';
    executionTier = safe.tier;
    selectedEndpoint = safe.endpoint;
  }
  const requestedProviderUnsafe = Boolean(localOnly && explicitRequestedModel && !isPrivacySafeProvider(requestedProvider ?? ''));
  if (requestedProviderUnsafe) {
    privacyFenceApplied = true;
    if (!privacyFenceReason) {
      privacyFenceReason = requestedTier === 'high' ? 'local_only_high_tier_fence' : 'local_only_remote_provider_fence';
    }
  }

  const selectedModelId = modelEndpointId(selectedEndpoint);
  const fallbackPath = requestedModelId === selectedModelId ? [selectedModelId] : [requestedModelId, selectedModelId];
  const hopReasons = [
    privacyFenceApplied ? privacyFenceReason : undefined,
    noRetryDegraded ? 'provider_auth_or_rate_limit_no_retry' : undefined,
  ].filter((reason): reason is NonNullable<typeof reason> => Boolean(reason));
  const fallbackHops = requestedModelId === selectedModelId ? [] : [{
    from: requestedModelId,
    to: selectedModelId,
    reason: hopReasons.length ? hopReasons.join('+') : 'adaptive_workload_profile',
  }];

  const reasonParts = [definition.routingReason];
  if (explicitRequestedModel && requestedModelId !== modelEndpointId(preferredEndpoint)) {
    reasonParts.push(`requested model ${requestedModelId} was evaluated but the workload profile selected ${selectedModelId}`);
  }
  if (triggers.length) reasonParts.push(`adaptive triggers: ${triggers.join(', ')}`);
  if (localOnly) reasonParts.push('localOnly privacy fence is active; remote providers are forbidden for this handoff');
  if (privacyFenceApplied) reasonParts.push(`${privacyFenceReason}: ${requestedModelId} -> ${selectedModelId}`);
  if (authOrRateLimitNoRetry) reasonParts.push('HTTP 401/403/429 is terminal for the current provider call; no retry and no alternate paid credential fallback');
  if (privacyLockedProfile) reasonParts.push('local_private_locked profile forces local execution regardless of escalation signals');

  return {
    schemaVersion: 'rb.dynamic-model-routing.v1',
    workloadProfile: profile,
    requestedModel,
    selectedModel: selectedEndpoint.model,
    requestedModelId,
    selectedModelId,
    ...(requestedProvider ? { requestedProvider } : {}),
    selectedProvider: selectedEndpoint.provider,
    ...(requestedTier ? { requestedTier } : {}),
    selectedTier: executionTier,
    baseTier: definition.baseTier,
    desiredTier,
    executionTier,
    fallbackPath,
    fallbackHops,
    routingReason: reasonParts.join('; '),
    triggers,
    capabilities: [...definition.capabilities],
    localOnly,
    sensitive,
    privacyFenceApplied,
    ...(privacyFenceApplied && privacyFenceReason ? { privacyFenceReason } : {}),
    selectedEndpointPrivacySafe: isPrivacySafeEndpoint(selectedEndpoint),
    authOrRateLimitNoRetry,
    nonRetryStatuses: NON_RETRY_STATUSES,
    retryOnAuthOrRateLimit: false,
    authOrRateLimitPolicy: 'no_retry',
    fallbackEnabled: false,
    paidAutoFallback: false,
    fallbacks: [],
    neverUse: NEVER_USE_PROVIDERS,
    selectedAt: options.now?.() ?? new Date().toISOString(),
  };
}

interface HandoffContent<TPayload = unknown> {
  task?: RbTask;
  goal: string;
  context?: string;
  testCommand?: string;
  payload?: TPayload;
  iterations: IterationRecord[];
  evidence: Evidence[];
  metadata: Record<string, unknown>;
}

function canonicalSnapshot(value: unknown, seen = new Set<object>()): string {
  if (value === undefined) return 'undefined';
  if (value === null) return 'null';
  if (typeof value === 'string') return `string:${JSON.stringify(value)}`;
  if (typeof value === 'number') return `number:${Number.isFinite(value) ? String(value) : JSON.stringify(String(value))}`;
  if (typeof value === 'boolean') return `boolean:${String(value)}`;
  if (typeof value === 'bigint') return `bigint:${value.toString()}`;
  if (typeof value === 'function' || typeof value === 'symbol') throw new Error(`context_handoff_unsupported_type:${typeof value}`);
  if (seen.has(value)) throw new Error('context_handoff_circular_unsupported');
  seen.add(value);
  try {
    if (value instanceof Date) return `date:${Number.isNaN(value.getTime()) ? 'invalid' : value.toISOString()}`;
    if (Array.isArray(value)) {
      const rows: string[] = [];
      for (let i = 0; i < value.length; i++) {
        rows.push(i in value ? canonicalSnapshot(value[i], seen) : 'hole');
      }
      return `array[${rows.join(',')}]`;
    }
    if (value instanceof Map) {
      const rows = [...value.entries()].map(([key, entry]) =>
        `${canonicalSnapshot(key, seen)}=>${canonicalSnapshot(entry, seen)}`).sort();
      return `map{${rows.join(',')}}`;
    }
    if (value instanceof Set) {
      const rows = [...value.values()].map((entry) => canonicalSnapshot(entry, seen)).sort();
      return `set{${rows.join(',')}}`;
    }
    const object = value as Record<string, unknown>;
    const rows = Object.keys(object).sort().map((key) => `${JSON.stringify(key)}:${canonicalSnapshot(object[key], seen)}`);
    return `object{${rows.join(',')}}`;
  } finally {
    seen.delete(value);
  }
}

function sha256Canonical(value: unknown): string {
  return createHash('sha256').update(canonicalSnapshot(value), 'utf8').digest('hex');
}

function handoffContent<TPayload>(packet: ContextHandoffPacket<TPayload>): HandoffContent<TPayload> {
  return {
    task: packet.task,
    goal: packet.goal,
    context: packet.context,
    testCommand: packet.testCommand,
    payload: packet.payload,
    iterations: packet.iterations,
    evidence: packet.evidence,
    metadata: packet.metadata,
  };
}

export function buildContextHandoffPacket<TPayload>(input: DynamicRouteInput<TPayload>, receipt: RoutingReceipt): ContextHandoffPacket<TPayload> {
  const profile = normalizeWorkloadProfile(input.profile);
  if (!profile || profile !== receipt.workloadProfile) throw new Error('context_handoff_profile_mismatch');
  const source: HandoffContent<TPayload> = {
    task: input.task,
    goal: input.goal ?? input.task?.goal ?? '',
    context: input.context ?? input.task?.context,
    testCommand: input.testCommand ?? input.task?.testCommand,
    payload: input.payload,
    iterations: input.iterations ?? [],
    evidence: input.evidence ?? [],
    metadata: input.metadata ?? {},
  };
  const cloned = structuredClone(source) as HandoffContent<TPayload>;
  const sourceHash = sha256Canonical(source);
  const handoffHash = sha256Canonical(cloned);
  if (sourceHash !== handoffHash) throw new Error('context_handoff_lossless_clone_failed');
  const sensitive = Boolean(input.sensitive || input.gate?.sensitive || receipt.sensitive);
  const remoteProviderSelected = !receipt.selectedEndpointPrivacySafe;
  const clonedRouting = structuredClone(receipt) as RoutingReceipt;
  return {
    schemaVersion: 'rb.context-handoff.v1',
    packetId: `chp-${handoffHash.slice(0, 20)}`,
    createdAt: receipt.selectedAt,
    workloadProfile: profile,
    task: cloned.task,
    goal: cloned.goal,
    context: cloned.context,
    testCommand: cloned.testCommand,
    payload: cloned.payload,
    iterations: cloned.iterations,
    evidence: cloned.evidence,
    metadata: cloned.metadata,
    privacy: {
      localOnly: receipt.localOnly,
      sensitive,
      remoteForbidden: receipt.localOnly,
      remoteProviderAllowed: !receipt.localOnly,
      remoteProviderSelected,
      transferScope: receipt.localOnly ? 'local_only' : 'remote_allowed',
      redactionRequired: sensitive,
      redactionApplied: false,
    },
    lossless: {
      verified: true,
      algorithm: 'structured-clone+sha256-canonical-v1',
      sourceHash,
      handoffHash,
      fields: Object.keys(source),
    },
    routing: clonedRouting,
  };
}

export function verifyContextHandoffPacketLossless(packet: ContextHandoffPacket): boolean {
  try {
    const currentHash = sha256Canonical(handoffContent(packet));
    return packet.lossless.verified === true
      && packet.lossless.sourceHash === packet.lossless.handoffHash
      && currentHash === packet.lossless.handoffHash;
  } catch {
    return false;
  }
}

export function routeDynamicModel<TPayload>(input: DynamicRouteInput<TPayload>, options: DynamicModelRouterOptions = {}): DynamicRoutingResult<TPayload> {
  const receipt = selectDynamicModel(input, options);
  const packet = buildContextHandoffPacket(input, receipt);
  return { packet, receipt };
}

export function selectWorkloadModel<TPayload>(profile: WorkloadProfile | string,
  input: Omit<DynamicRouteInput<TPayload>, 'profile'> = {}, options: DynamicModelRouterOptions = {}): RoutingReceipt {
  return selectDynamicModel({ ...input, profile }, options);
}

export function routeWorkload<TPayload>(profile: WorkloadProfile | string,
  input: Omit<DynamicRouteInput<TPayload>, 'profile'> = {}, options: DynamicModelRouterOptions = {}): DynamicRoutingResult<TPayload> {
  return routeDynamicModel({ ...input, profile }, options);
}

export class DynamicModelRouter {
  constructor(private readonly options: DynamicModelRouterOptions = {}) {}

  select<TPayload>(input: DynamicRouteInput<TPayload>): RoutingReceipt {
    return selectDynamicModel(input, this.options);
  }

  handoff<TPayload>(input: DynamicRouteInput<TPayload>): ContextHandoffPacket<TPayload> {
    return buildContextHandoffPacket(input, this.select(input));
  }

  route<TPayload>(input: DynamicRouteInput<TPayload>): DynamicRoutingResult<TPayload> {
    const receipt = this.select(input);
    return { packet: buildContextHandoffPacket(input, receipt), receipt };
  }
}

export function createDynamicModelRouter(options: DynamicModelRouterOptions = {}): DynamicModelRouter {
  return new DynamicModelRouter(options);
}
