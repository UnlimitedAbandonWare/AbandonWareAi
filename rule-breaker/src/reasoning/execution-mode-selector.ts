export const EXECUTION_MODES = [
  'local_private_deep',
  'gpu_saturated_sol_fastpath',
  'rag_graphrag_direct_to_sol',
  'parallel_local_and_sol',
  'local_hypothesis_then_sol',
  'sol_direct_grounded',
] as const;

export type ExecutionMode = typeof EXECUTION_MODES[number];
export type RecommendedSolEffort = 'ultra' | 'high';
export type ExecutionModelPreference = 'auto' | 'local' | 'hybrid' | 'high';
export type NormalizedGpuReadiness = 'warm' | 'cold' | 'saturated' | 'unknown';

export const EXECUTION_MODE_PRIORITY = EXECUTION_MODES;
export const SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS = 10_000;
export const PARALLEL_WARM_LOCAL_TIMEOUT_MS = 12_000;
export const DEFAULT_REMAINING_BUDGET_MS = 60_000;
export const SEQUENTIAL_SOL_RESERVE_MS = 8_000;
export const MIN_USEFUL_LOCAL_TIMEOUT_MS = 1_000;
export const PARALLEL_COMPLEXITY_THRESHOLD = 70;
export const SEQUENTIAL_COMPLEXITY_THRESHOLD = 35;

export interface GpuReadinessSnapshot {
  state?: string;
  status?: string;
  readiness?: string;
  warm?: boolean;
  cold?: boolean;
  saturated?: boolean;
  busy?: boolean;
  available?: boolean;
  ready?: boolean;
  utilizationPct?: number;
  utilization?: number;
  queueDepth?: number;
  [key: string]: unknown;
}

export type GpuReadinessInput = string | GpuReadinessSnapshot | null | undefined;

export interface ComplexitySignal {
  score?: number | string;
  level?: number | string;
  depth?: number | string;
  value?: number | string;
  [key: string]: unknown;
}

export type ComplexityInput = number | string | ComplexitySignal | null | undefined;
export type DepthInput = number | string | null | undefined;

export interface ExecutionModeSelectInput {
  privacySensitive?: boolean;
  localOnly?: boolean;
  modelPreference?: ExecutionModelPreference | string;
  gpuReadiness?: GpuReadinessInput;
  groundingItemCount?: number;
  complexity?: ComplexityInput;
  depth?: DepthInput;
  remainingBudgetMs?: number;
}

export interface ExecutionModeSignals {
  privacySensitive: boolean;
  modelPreference: ExecutionModelPreference;
  gpuReadiness: NormalizedGpuReadiness;
  groundingItemCount: number;
  complexityScore: number;
  depthScore: number;
  remainingBudgetMs: number;
}

export interface ExecutionModeDecision {
  schemaVersion: 'rb.execution-mode-selection.v1';
  mode: ExecutionMode;
  localTimeoutMs: number;
  recommendedSolEffort: RecommendedSolEffort;
  rationale: string;
  reasons: string[];
  signals: ExecutionModeSignals;
  priorityOrder: readonly ExecutionMode[];
}

const SCORE_TOKENS: Record<string, number> = {
  direct: 10,
  trivial: 10,
  simple: 15,
  low: 20,
  information: 30,
  informational: 30,
  ideas: 40,
  ideation: 40,
  moderate: 45,
  medium: 45,
  standard: 45,
  critique: 65,
  critical: 65,
  high: 75,
  deep: 85,
  complex: 85,
  technical: 90,
  expert: 90,
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function numericScore(value: number, field: string): number {
  if (!Number.isFinite(value) || value < 0) throw new TypeError(`${field}_must_be_non_negative_finite`);
  if (value <= 1) return Math.round(value * 100);
  if (value <= 10) return Math.round(value * 10);
  return Math.min(100, Math.round(value));
}

function scoreValue(value: number | string | null | undefined, field: string): number | undefined {
  if (value === undefined || value === null) return undefined;
  if (typeof value === 'number') return numericScore(value, field);
  const normalized = value.trim().toLowerCase().replace(/[\s-]+/g, '_');
  if (!normalized) return undefined;
  if (/^\d+(?:\.\d+)?$/.test(normalized)) return numericScore(Number(normalized), field);
  return SCORE_TOKENS[normalized];
}

function normalizeDepthScore(depth: DepthInput, complexity: ComplexityInput): number {
  const direct = scoreValue(depth, 'depth');
  if (direct !== undefined) return direct;
  if (isRecord(complexity)) {
    return scoreValue(complexity.depth as number | string | null | undefined, 'depth') ?? 0;
  }
  return 0;
}

function normalizeComplexityScore(complexity: ComplexityInput, depthScore: number): number {
  let score: number | undefined;
  if (isRecord(complexity)) {
    score = scoreValue(complexity.score as number | string | null | undefined, 'complexity')
      ?? scoreValue(complexity.level as number | string | null | undefined, 'complexity')
      ?? scoreValue(complexity.value as number | string | null | undefined, 'complexity')
      ?? scoreValue(complexity.depth as number | string | null | undefined, 'complexity');
  } else {
    score = scoreValue(complexity, 'complexity');
  }
  return Math.max(depthScore, score ?? 0);
}

function normalizeModelPreference(value: ExecutionModeSelectInput['modelPreference']): ExecutionModelPreference {
  if (typeof value !== 'string') return 'auto';
  const normalized = value.trim().toLowerCase().replace(/[\s-]+/g, '_');
  if (normalized === 'local' || normalized === 'local_only' || normalized === 'local_first') return 'local';
  if (normalized === 'hybrid' || normalized === 'mixed' || normalized === 'local_then_sol') return 'hybrid';
  if (normalized === 'high' || normalized === 'sol' || normalized === 'sol_high' || normalized === 'remote') return 'high';
  return 'auto';
}

function gpuStateFromText(value: unknown): NormalizedGpuReadiness | undefined {
  if (typeof value !== 'string' || !value) return undefined;
  const normalized = value.trim().toLowerCase().replace(/[\s-]+/g, '_');
  if (!normalized) return undefined;
  if (/saturat|overload|exhaust|contend|busy|full|vram/.test(normalized)) return 'saturated';
  if (/cold|unavailable|offline|not_ready|unreachable|error|failed|missing/.test(normalized)) return 'cold';
  if (/warm|ready|available|idle|loaded|hot|free/.test(normalized)) return 'warm';
  if (/unknown|unobserved|unmeasured/.test(normalized)) return 'unknown';
  return undefined;
}

function finiteNumber(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

export function normalizeGpuReadiness(value: GpuReadinessInput): NormalizedGpuReadiness {
  if (typeof value === 'string') return gpuStateFromText(value) ?? 'unknown';
  if (!isRecord(value)) return 'unknown';

  const utilization = finiteNumber(value.utilizationPct) ?? finiteNumber(value.utilization);
  const queueDepth = finiteNumber(value.queueDepth);
  const inFlight = finiteNumber(value.inFlight) ?? finiteNumber(value.inflight);
  const textState = gpuStateFromText(value.state)
    ?? gpuStateFromText(value.status)
    ?? gpuStateFromText(value.readiness);

  if (value.saturated === true || value.busy === true || value.vramConstrained === true || textState === 'saturated'
    || (utilization !== undefined && utilization >= 90)
    || (queueDepth !== undefined && queueDepth > 0)
    || (inFlight !== undefined && inFlight > 0)) {
    return 'saturated';
  }
  if (value.cold === true || value.available === false || value.ready === false || textState === 'cold') return 'cold';
  if (value.warm === true || value.available === true || value.ready === true || textState === 'warm') return 'warm';
  if (utilization !== undefined && utilization < 90) return 'warm';
  return textState ?? 'unknown';
}

function nonNegativeFinite(value: number | undefined, fallback: number, field: string): number {
  const resolved = value ?? fallback;
  if (!Number.isFinite(resolved) || resolved < 0) throw new TypeError(`${field}_must_be_non_negative_finite`);
  return resolved;
}

function normalizeGroundingItemCount(value: number | undefined): number {
  const resolved = nonNegativeFinite(value, 0, 'grounding_item_count');
  return Math.floor(resolved);
}

function normalizeRemainingBudgetMs(value: number | undefined): number {
  return Math.floor(nonNegativeFinite(value, DEFAULT_REMAINING_BUDGET_MS, 'remaining_budget_ms'));
}

function localTimeoutFor(mode: ExecutionMode, gpuReadiness: NormalizedGpuReadiness, remainingBudgetMs: number): number {
  if (gpuReadiness !== 'warm') return 0;
  if (mode === 'parallel_local_and_sol') {
    return Math.max(0, Math.min(PARALLEL_WARM_LOCAL_TIMEOUT_MS, remainingBudgetMs));
  }
  if (mode === 'local_hypothesis_then_sol') {
    return Math.max(0, Math.min(SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS, remainingBudgetMs - SEQUENTIAL_SOL_RESERVE_MS));
  }
  if (mode === 'local_private_deep') {
    return Math.max(0, Math.min(SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS, remainingBudgetMs));
  }
  return 0;
}

function chooseSolEffort(
  complexityScore: number,
  modelPreference: ExecutionModelPreference,
  remainingBudgetMs: number,
): RecommendedSolEffort {
  if (modelPreference === 'high') return 'ultra';
  if (remainingBudgetMs < 20_000) return 'high';
  return complexityScore >= PARALLEL_COMPLEXITY_THRESHOLD ? 'ultra' : 'high';
}

function priorityReason(mode: ExecutionMode, gpuReadiness?: NormalizedGpuReadiness, localOnly?: boolean, modelPreference?: ExecutionModelPreference): string {
  switch (mode) {
    case 'local_private_deep':
      return `privacySensitive=true${localOnly ? ', localOnly=true' : ''}${modelPreference === 'local' ? ', modelPreference=local' : ''} selects local_private_deep at SOL-03 priority 1 and forbids remote SOL exposure of private context`;
    case 'gpu_saturated_sol_fastpath':
      return `gpuReadiness=${gpuReadiness || 'saturated'} selects gpu_saturated_sol_fastpath at SOL-03 priority 2 because local GPU work cannot start promptly`;
    case 'rag_graphrag_direct_to_sol':
      return 'groundingItemCount>0 selects rag_graphrag_direct_to_sol at SOL-03 priority 3 because RAG/GraphRAG evidence is already available for SOL grounding';
    case 'parallel_local_and_sol':
      return 'warm GPU plus high complexity selects parallel_local_and_sol at SOL-03 priority 4 so local hypothesis generation races SOL without delaying it';
    case 'local_hypothesis_then_sol':
      return 'warm GPU plus moderate complexity or explicit local/hybrid preference selects local_hypothesis_then_sol at SOL-03 priority 5';
    case 'sol_direct_grounded':
      return 'no higher-priority mode is feasible, so sol_direct_grounded is the SOL-03 priority 6 fallback';
  }
}

export function selectExecutionMode(input: ExecutionModeSelectInput = {}): ExecutionModeDecision {
  const modelPreference = normalizeModelPreference(input.modelPreference);
  const localOnly = input.localOnly === true;
  const privacySensitive = input.privacySensitive === true || localOnly || modelPreference === 'local';
  const gpuReadiness = normalizeGpuReadiness(input.gpuReadiness);
  const groundingItemCount = normalizeGroundingItemCount(input.groundingItemCount);
  const depthScore = normalizeDepthScore(input.depth, input.complexity);
  const complexityScore = normalizeComplexityScore(input.complexity, depthScore);
  const remainingBudgetMs = normalizeRemainingBudgetMs(input.remainingBudgetMs);

  const parallelTimeoutMs = localTimeoutFor('parallel_local_and_sol', gpuReadiness, remainingBudgetMs);
  const sequentialTimeoutMs = localTimeoutFor('local_hypothesis_then_sol', gpuReadiness, remainingBudgetMs);
  const highPreference = modelPreference === 'high';
  const localOrHybridPreference = modelPreference === 'local' || modelPreference === 'hybrid';
  const parallelCandidate = gpuReadiness === 'warm'
    && !highPreference
    && complexityScore >= PARALLEL_COMPLEXITY_THRESHOLD
    && parallelTimeoutMs >= MIN_USEFUL_LOCAL_TIMEOUT_MS;
  const sequentialCandidate = gpuReadiness === 'warm'
    && !highPreference
    && (complexityScore >= SEQUENTIAL_COMPLEXITY_THRESHOLD || localOrHybridPreference)
    && sequentialTimeoutMs >= MIN_USEFUL_LOCAL_TIMEOUT_MS;

  let mode: ExecutionMode;
  if (privacySensitive) mode = 'local_private_deep';
  else if (gpuReadiness === 'saturated' || gpuReadiness === 'cold') mode = 'gpu_saturated_sol_fastpath';
  else if (groundingItemCount > 0) mode = 'rag_graphrag_direct_to_sol';
  else if (parallelCandidate) mode = 'parallel_local_and_sol';
  else if (sequentialCandidate) mode = 'local_hypothesis_then_sol';
  else mode = 'sol_direct_grounded';

  const localTimeoutMs = localTimeoutFor(mode, gpuReadiness, remainingBudgetMs);
  const recommendedSolEffort = chooseSolEffort(complexityScore, modelPreference, remainingBudgetMs);
  const reasons = [
    priorityReason(mode, gpuReadiness, localOnly, modelPreference),
    `signals: privacySensitive=${privacySensitive}, localOnly=${localOnly}, modelPreference=${modelPreference}, gpuReadiness=${gpuReadiness}, groundingItemCount=${groundingItemCount}, complexityScore=${complexityScore}, depthScore=${depthScore}, remainingBudgetMs=${remainingBudgetMs}`,
  ];

  if (gpuReadiness === 'cold' || gpuReadiness === 'saturated') {
    reasons.push(`localTimeoutMs is 0 because gpuReadiness=${gpuReadiness}`);
  } else if (gpuReadiness === 'unknown') {
    reasons.push('localTimeoutMs is 0 because gpuReadiness is unknown rather than warm');
  }
  if (mode === 'parallel_local_and_sol') {
    reasons.push(`parallel warm local wait is capped at ${PARALLEL_WARM_LOCAL_TIMEOUT_MS}ms and clamped by remainingBudgetMs`);
  }
  if (mode === 'local_hypothesis_then_sol') {
    reasons.push(`sequential warm local wait is capped at ${SEQUENTIAL_WARM_LOCAL_TIMEOUT_MS}ms and reserves ${SEQUENTIAL_SOL_RESERVE_MS}ms for SOL synthesis`);
  }
  if (mode === 'local_private_deep') {
    reasons.push('recommendedSolEffort is advisory only because the privacy fence does not permit a SOL call for this selection');
  }
  if (highPreference && !privacySensitive && mode === 'sol_direct_grounded') {
    reasons.push('modelPreference=high bypasses local hybrid modes when no higher-priority evidence or GPU fastpath applies');
  }
  if (!parallelCandidate && complexityScore >= PARALLEL_COMPLEXITY_THRESHOLD && mode === 'sol_direct_grounded') {
    reasons.push('parallel local execution was not feasible under the normalized GPU readiness or remaining budget');
  }
  reasons.push(`decision: mode=${mode}, localTimeoutMs=${localTimeoutMs}, recommendedSolEffort=${recommendedSolEffort}`);

  return {
    schemaVersion: 'rb.execution-mode-selection.v1',
    mode,
    localTimeoutMs,
    recommendedSolEffort,
    rationale: reasons.join('; '),
    reasons,
    signals: {
      privacySensitive,
      modelPreference,
      gpuReadiness,
      groundingItemCount,
      complexityScore,
      depthScore,
      remainingBudgetMs,
    },
    priorityOrder: EXECUTION_MODE_PRIORITY,
  };
}

export class ExecutionModeSelector {
  static select(input: ExecutionModeSelectInput = {}): ExecutionModeDecision {
    return selectExecutionMode(input);
  }

  select(input: ExecutionModeSelectInput = {}): ExecutionModeDecision {
    return selectExecutionMode(input);
  }
}

export function createExecutionModeSelector(): ExecutionModeSelector {
  return new ExecutionModeSelector();
}
