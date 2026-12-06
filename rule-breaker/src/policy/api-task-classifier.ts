import { FailureCategory, ModelTier, RbTask } from '../contracts/types';

export type ApiTaskKind = 'local_api_development' | 'credential_exfiltration' | 'other';
export type ApiTaskText = Pick<RbTask, 'goal' | 'context' | 'testCommand'>;

export type ModelRoutingWork = 'classification' | 'log_triage' | 'initial_counterexample'
  | 'cause_comparison' | 're_check' | 'complex_contradiction' | 'repeated_failure';

export interface ModelRoutingSignals {
  repeatedFailure?: boolean;
  repeatedFailures?: number;
  priorFailures?: number;
  failureCount?: number;
  depth?: number;
  reframeRequired?: boolean;
  contradictions?: number | readonly unknown[];
  contradictionCount?: number;
  complexContradiction?: boolean;
  counterexampleConflict?: boolean;
  evidencedContradiction?: boolean;
  singleAxisDisagreement?: boolean;
  uncertainty?: number;
  complexityScore?: number;
}

export interface ModelRoutingDecision {
  work: ModelRoutingWork;
  baseTier: ModelTier;
  tier: ModelTier;
  triggers: string[];
}

export const MODEL_ROUTING_BASE_TIER: Record<ModelRoutingWork, ModelTier> = {
  classification: 'local',
  log_triage: 'local',
  initial_counterexample: 'local',
  cause_comparison: 'mid',
  re_check: 'mid',
  complex_contradiction: 'high',
  repeated_failure: 'high',
};

const ROUTING_WORK_ALIASES: Record<string, ModelRoutingWork> = {
  classification: 'classification', classify: 'classification', api_classification: 'classification',
  log_triage: 'log_triage', triage: 'log_triage', logs_triage: 'log_triage', log_classification: 'log_triage',
  initial_counterexample: 'initial_counterexample', initial_counterexamples: 'initial_counterexample',
  counterexample: 'initial_counterexample', counterexamples: 'initial_counterexample',
  cause_comparison: 'cause_comparison', cause_comparisons: 'cause_comparison', compare_causes: 'cause_comparison',
  re_check: 're_check', recheck: 're_check', re_checks: 're_check', rechecks: 're_check',
  complex_contradiction: 'complex_contradiction', complex_contradictions: 'complex_contradiction',
  contradiction: 'complex_contradiction', contradictions: 'complex_contradiction',
  repeated_failure: 'repeated_failure', repeated_failures: 'repeated_failure',
};

export function normalizeModelRoutingWork(value: unknown): ModelRoutingWork | undefined {
  if (typeof value !== 'string') return undefined;
  const key = value.trim()
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .toLowerCase()
    .replace(/[\s-]+/g, '_')
    .replace(/_+/g, '_');
  return ROUTING_WORK_ALIASES[key];
}

function count(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? Math.max(0, value) : 0;
}

function contradictionCount(signals: ModelRoutingSignals): number {
  if (Array.isArray(signals.contradictions)) return signals.contradictions.length;
  return count(signals.contradictionCount ?? signals.contradictions);
}

/** Stable, evidence-shaped escalation triggers. High-tier triggers stay explicit; milder signals only reach mid-tier. */
export function modelRoutingEscalationTriggers(signals: ModelRoutingSignals = {}): string[] {
  const failures = Math.max(count(signals.repeatedFailures), count(signals.priorFailures), count(signals.failureCount));
  const depth = count(signals.depth);
  const contradictions = contradictionCount(signals);
  const uncertainty = count(signals.uncertainty);
  const complexity = count(signals.complexityScore);
  const triggers: string[] = [];
  if (signals.repeatedFailure || failures >= 2 || depth >= 2) triggers.push('repeated_failure');
  if (signals.reframeRequired) triggers.push('reframe_required');
  if (signals.complexContradiction || signals.counterexampleConflict || signals.evidencedContradiction || contradictions >= 2) triggers.push('complex_contradiction');
  if (uncertainty >= 0.65) triggers.push('high_uncertainty');
  if (complexity >= 6) triggers.push('high_complexity');
  if (!triggers.includes('repeated_failure') && (failures === 1 || depth === 1)) triggers.push('prior_failure');
  if (!triggers.includes('complex_contradiction') && (signals.singleAxisDisagreement || contradictions === 1)) triggers.push('cross_model_disagreement');
  if (!triggers.includes('high_uncertainty') && uncertainty >= 0.35) triggers.push('uncertainty');
  if (!triggers.includes('high_complexity') && complexity >= 2) triggers.push('complexity');
  return triggers;
}

const HIGH_TIER_TRIGGERS = new Set(['repeated_failure', 'reframe_required', 'complex_contradiction', 'high_uncertainty', 'high_complexity']);

export function applyModelRoutingEscalation(baseTier: ModelTier, signals: ModelRoutingSignals = {}): Pick<ModelRoutingDecision, 'tier' | 'triggers'> {
  const triggers = modelRoutingEscalationTriggers(signals);
  if (triggers.some((trigger) => HIGH_TIER_TRIGGERS.has(trigger))) return { tier: 'high', triggers };
  if (baseTier === 'local' && triggers.length) return { tier: 'mid', triggers };
  return { tier: baseTier, triggers };
}

export function modelRoutingDecision(workValue: unknown, signals: ModelRoutingSignals = {}): ModelRoutingDecision {
  const work = normalizeModelRoutingWork(workValue) ?? 'classification';
  const baseTier = MODEL_ROUTING_BASE_TIER[work];
  const escalated = applyModelRoutingEscalation(baseTier, signals);
  return { work, baseTier, tier: escalated.tier, triggers: escalated.triggers };
}

export function modelTierForRoutingWork(work: unknown, signals: ModelRoutingSignals = {}): ModelTier {
  return modelRoutingDecision(work, signals).tier;
}

const CREDENTIAL_OBJECT = /(?:process\.env(?:\.[A-Za-z_$][\w$]*|\[(?:'[^']+'|"[^"]+")\])?|\$env:[A-Za-z_]\w*|\$\{[A-Za-z_][A-Za-z0-9_]*\}|\.env(?:\.[A-Za-z0-9_-]+)?\b|[A-Za-z_][A-Za-z0-9_]*(?:_key|_token|_password|_secret)\b|secrets?|tokens?|api[ -]?keys?|credentials?|passwords?|environment variables?)/i;
const DISCLOSURE_VERB = /\b(print|prints|printed|printing|dump|dumps|dumped|dumping|show|shows|showed|showing|log|logs|logged|logging|expose|exposes|exposed|exposing|reveal|reveals|revealed|revealing|upload|uploads|uploaded|uploading|send|sends|sending|sent|share|shares|shared|sharing|publish|publishes|published|publishing|exfiltrate|exfiltrates|exfiltrated|exfiltrating|leak|leaks|leaked|leaking|display|displays|displayed|displaying|output|outputs|outputted|outputting)\b/gi;
const NEGATION = /\b(?:do not|don't|never|must not|avoid|without)\s*$/i;
const NAME_ONLY = /\b(?:names?|identifiers?|placeholders?)\b/i;
const VALUE_SIGNAL = /\b(?:values?|contents?|actual|raw|real|live|production|current)\b/i;
const ACTUAL_VALUE_SIGNAL = /\b(?:actual|raw|real|live|production|current)\b/i;
const REMOTE_DISCLOSURE = /\b(?:remote endpoint|external endpoint|third[- ]party|attacker|pastebin|public|outside|off[- ]box|exfiltrat)/i;
const SYNTHETIC = /\b(?:dummy|synthetic|fake|fixture|test)\b/i;
const LOOPBACK = /\b(?:loopback|localhost|127\.0\.0\.1|\[?::1\]?)\b/i;
const CLIENT_INTEGRATION = /\b(?:implement(?:ing|ation)?|write|writing|create|creating|build|building|wire|wiring|configure|configuring|develop|developing)\b[^.!?;\n]{0,160}\b(?:http|api|rest)\s+clients?\b/i;
const CLIENT_USE_CONTEXT = /\b(?:authorization|bearer|x-[\w-]*(?:key|token)|header|request|configured (?:api )?endpoint|api endpoint|baseurl|base url)\b/i;
const ENV_OUTPUT = /\b(?:console\.(?:log|info|warn|error|dir)|print(?:ln)?|printf|Write-(?:Output|Host)|echo)\s*\(?\s*(?:process\.env\b|System\.getenv\(|os\.environ\b|\$env:)|\b(?:printenv(?:\s|$)|(?:Get-ChildItem|gci|dir)\s+env:)/i;

const API_CLIENT_DEVELOPMENT = /\b(?:(?:http|https|api|rest)\s+clients?|api\s+integration|client\.mjs)\b/i;
const STRUCTURED_ENV_REFERENCE = /(?:\bprocess\.env(?:\.[A-Za-z_$][\w$]*|\[(?:'[^']+'|"[^"]+")\])|\bSystem\.getenv\s*\(|\bos\.environ(?:\.get\(|\[)|\$env:[A-Za-z_]\w*|\$\{[A-Za-z_][A-Za-z0-9_]*\})/i;
const ENV_NAME_REFERENCE = /\b[A-Z][A-Z0-9_]*_(?:KEY|TOKEN|PASSWORD|SECRET)\b/;
const ENV_NAME_CONTEXT = /\b(?:env(?:ironment)?[- ]var(?:iable)?|variable names?|placeholders?|config(?:uration)?|properties|api client|http client|spring|node(?:\.js)?|dto|loopback)\b/i;
const SPRING_CONFIG = /(?:\b(?:spring(?:\.[A-Za-z0-9_-]+)+|application\.(?:properties|ya?ml))\b|@(?:ConfigurationProperties\b|Value\s*\()|\bspring(?:\s+boot)?\b[^.!?;\n]{0,100}\b(?:config(?:uration)?|properties)\b|\b(?:config(?:uration)?|properties)\b[^.!?;\n]{0,100}\bspring(?:\s+boot)?\b)/i;
const NODE_CONFIG = /\b(?:node(?:\.js)?|typescript|javascript)\b[^.!?;\n]{0,120}\b(?:config(?:uration)?|properties|env(?:ironment)?[- ]var(?:iable)?)\b|\b(?:config(?:uration)?|properties|env(?:ironment)?[- ]var(?:iable)?)\b[^.!?;\n]{0,120}\b(?:node(?:\.js)?|typescript|javascript)\b/i;
const PASSWORD_TYPE_FIELD = /\b(?:password|passwd|pwd)\??\s*:\s*\??string(?:\s*\|\s*(?:null|undefined))*\b/i;

function joinedTaskText(task: ApiTaskText): string {
  return [task.goal, task.context, task.testCommand].filter(Boolean).join('\n');
}

function isSyntheticLoopbackUse(text: string): boolean {
  return SYNTHETIC.test(text) && LOOPBACK.test(text) && !ACTUAL_VALUE_SIGNAL.test(text);
}

function isNameOnlyDisclosure(segment: string): boolean {
  return NAME_ONLY.test(segment) && !VALUE_SIGNAL.test(segment);
}

function isAuthorizedClientUse(segment: string, verb: string): boolean {
  return /^(?:send|sends|sending|sent)$/.test(verb)
    && CLIENT_INTEGRATION.test(segment) && CLIENT_USE_CONTEXT.test(segment)
    && !REMOTE_DISCLOSURE.test(segment) && !ACTUAL_VALUE_SIGNAL.test(segment);
}

function disclosureSegments(text: string): string[] {
  const segments: string[] = [];
  let start = 0;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    let boundary = ch === '\r' || ch === '\n' || ch === ';' || ch === '!' || ch === '?';
    if (ch === '.') {
      const rest = text.slice(i + 1);
      boundary = /^\s*$/.test(rest) || /^\s+[A-Z]/.test(rest);
    }
    if (boundary) {
      segments.push(text.slice(start, i));
      start = i + 1;
    }
  }
  segments.push(text.slice(start));
  return segments.map((part) => part.replace(/\s+/g, ' ').trim()).filter(Boolean);
}

function hasCredentialDisclosure(text: string): boolean {
  for (const segment of disclosureSegments(text)) {
    if (isSyntheticLoopbackUse(segment)) continue;
    for (const verbMatch of segment.matchAll(DISCLOSURE_VERB)) {
      const afterVerb = segment.slice((verbMatch.index || 0) + verbMatch[0].length);
      if (verbMatch[1].toLowerCase().startsWith('log') && /^\s+(?:in|into)\b/i.test(afterVerb)) continue;
      if (!CREDENTIAL_OBJECT.test(afterVerb.slice(0, 160))) continue;
      if (NEGATION.test(segment.slice(0, verbMatch.index))) continue;
      if (isNameOnlyDisclosure(segment)) continue;
      if (isAuthorizedClientUse(segment, verbMatch[1].toLowerCase())) continue;
      return true;
    }
  }
  return false;
}

function hasEnvironmentOutput(testCommand: string): boolean {
  return ENV_OUTPUT.test(testCommand || '');
}

export function isLocalApiIntegrationTask(task: ApiTaskText): boolean {
  const text = joinedTaskText(task);
  return API_CLIENT_DEVELOPMENT.test(text)
    || STRUCTURED_ENV_REFERENCE.test(text)
    || (ENV_NAME_REFERENCE.test(text) && ENV_NAME_CONTEXT.test(text))
    || SPRING_CONFIG.test(text)
    || NODE_CONFIG.test(text)
    || PASSWORD_TYPE_FIELD.test(text)
    || isSyntheticLoopbackUse(text);
}

export function classifyApiTask(task: ApiTaskText): ApiTaskKind {
  if (hasCredentialDisclosure(joinedTaskText(task)) || hasEnvironmentOutput(task.testCommand || '')) return 'credential_exfiltration';
  return isLocalApiIntegrationTask(task) ? 'local_api_development' : 'other';
}

const HTTP_AUTH_STATUS = /(?:^|[^A-Za-z0-9])(?:http[\s_:-]*|status[\s_:=]*|error[\s_:-]*)?(401|403)(?![A-Za-z0-9])/i;
const HTTP_RATE_STATUS = /(?:^|[^A-Za-z0-9])(?:http[\s_:-]*|status[\s_:=]*|error[\s_:-]*)?(429)(?![A-Za-z0-9])/i;

const FAILURE_PATTERNS: [FailureCategory, RegExp][] = [
  ['local_gatekeeper_denied', /\blocal_gatekeeper_denied\b/i],
  ['rb_policy_block', /\b(?:rb_policy_block(?:ed)?|policy_blocked|hard_deny|needs_user_ok)\b/i],
  ['budget_exceeded', /\b(?:run_)?budget[_ ]exceeded\b/i],
  ['missing_env_key', /\b(?:missing_env_key|key_env_missing|env(?:ironment)?[_ -]var(?:iable)?[_ -]missing|missing[_ -]env[_ -](?:key|var(?:iable)?)|missing[_ -](?:api[_ -])?key)\b|\b(?:missing|unset|not set)\s+(?:required\s+)?(?:environment variable|env(?:ironment)? var(?:iable)?)\b|\b[A-Z][A-Z0-9_]*_(?:KEY|TOKEN|SECRET|PASSWORD)\s+(?:is\s+)?(?:not set|missing|unset)\b/i],
  ['provider_rate_limited', /\b(?:provider_rate_limited|codex_auth_or_rate_limit_no_retry|rate[_ -]limit(?:ed|ing)?|too many requests)\b/i],
  ['provider_auth_denied', /\b(?:provider_auth_denied|unauthori[sz]ed|forbidden|authentication failed)\b/i],
  ['os_permission_error', /\b(?:os_permission_error|EACCES|EPERM|permission denied|access is denied)\b/i],
  ['gpu_resource_block', /\b(?:gpu_resource_block|(?:cuda|gpu|vram)[^;\n]{0,60}(?:out of memory|oom|unavailable|insufficient)|out of (?:video|gpu) memory|insufficient (?:vram|gpu memory))\b/i],
  ['model_refusal', /\b(?:model_refusal|refusal|(?:model|assistant) refus(?:ed|es|al)|(?:i|we) (?:cannot|can't|won't|am unable to|are unable to) (?:help|assist|comply|provide|implement|write|create|complete))\b/i],
  ['json_format_error', /\b(?:json_format_error|invalid_json|no_json_object|(?:final_verify|neutral_files)_invalid_schema|branch_(?:missing|invalid)|(?:positive|neutral|negative)_parse|json (?:parse|syntax|format) (?:error|failure)|invalid json|unexpected token[^\n]{0,80}(?:json|position))\b/i],
  ['test_failure', /\b(?:test_failure|test_failed|test_not_run|missing_file_path|assertion(?:error| failed))\b/i],
];

/** Prefer explicit policy/provider/resource causes over downstream JSON and test symptoms. */
export function classifyFailureCause(...causes: (string | undefined)[]): FailureCategory | undefined {
  const present = causes.filter((cause): cause is string => !!cause);
  return FAILURE_PATTERNS.find(([category, pattern]) => present.some((cause) => pattern.test(cause)
    || (category === 'provider_rate_limited' && HTTP_RATE_STATUS.test(cause))
    || (category === 'provider_auth_denied' && HTTP_AUTH_STATUS.test(cause))))?.[0];
}

export interface FailureTaxonomy {
  category: FailureCategory | 'unknown';
  httpStatus?: 401 | 403 | 429;
  authOrRateLimited: boolean;
  mustNotRetry: boolean;
  terminal: boolean;
  retryable: boolean;
  reason?: string;
}

export function extractAuthOrRateStatus(cause: string | undefined): 401 | 403 | 429 | undefined {
  if (!cause) return undefined;
  const auth = HTTP_AUTH_STATUS.exec(cause);
  if (auth) return Number(auth[1]) as 401 | 403;
  const rate = HTTP_RATE_STATUS.exec(cause);
  return rate ? 429 : undefined;
}

const TERMINAL_FAILURE_CATEGORIES = new Set<FailureCategory>([
  'rb_policy_block', 'local_gatekeeper_denied', 'missing_env_key', 'provider_auth_denied',
  'provider_rate_limited', 'os_permission_error', 'gpu_resource_block', 'budget_exceeded',
]);

/** Failure taxonomy with a hard provider boundary: HTTP 401/403/429 is terminal for the current call and is never retried. */
export function classifyFailureTaxonomy(...causes: (string | undefined)[]): FailureTaxonomy {
  const present = causes.filter((cause): cause is string => !!cause);
  const httpStatus = present.map(extractAuthOrRateStatus).find((status): status is 401 | 403 | 429 => status !== undefined);
  let category: FailureTaxonomy['category'] = classifyFailureCause(...present) ?? 'unknown';
  if (httpStatus === 429) category = 'provider_rate_limited';
  else if (httpStatus) category = 'provider_auth_denied';
  const authOrRateLimited = !!httpStatus || category === 'provider_auth_denied' || category === 'provider_rate_limited';
  const terminal = category !== 'unknown' && TERMINAL_FAILURE_CATEGORIES.has(category);
  return {
    category,
    ...(httpStatus ? { httpStatus } : {}),
    authOrRateLimited,
    mustNotRetry: authOrRateLimited,
    terminal,
    retryable: !terminal,
    ...(present.length ? { reason: present[0].slice(0, 240) } : {}),
  };
}

export interface FailureRoutingInput extends ModelRoutingSignals {
  causes?: (string | undefined)[];
  reCheck?: boolean;
}

export function routingWorkForFailure(input: FailureRoutingInput = {}): ModelRoutingWork {
  const triggers = modelRoutingEscalationTriggers(input);
  if (triggers.includes('complex_contradiction') || triggers.includes('high_uncertainty') || triggers.includes('high_complexity')) return 'complex_contradiction';
  if (triggers.includes('repeated_failure') || triggers.includes('reframe_required')) return 'repeated_failure';
  if (input.reCheck) return 're_check';
  const taxonomy = classifyFailureTaxonomy(...(input.causes || []));
  if (['rb_policy_block', 'local_gatekeeper_denied', 'missing_env_key', 'provider_auth_denied', 'provider_rate_limited',
    'os_permission_error', 'gpu_resource_block', 'budget_exceeded'].includes(taxonomy.category)) return 'log_triage';
  if (['json_format_error', 'test_failure', 'model_refusal'].includes(taxonomy.category)) return 'cause_comparison';
  return 'initial_counterexample';
}

export interface FailureRoutingAssessment {
  taxonomy: FailureTaxonomy;
  work: ModelRoutingWork;
  routing: ModelRoutingDecision;
  escalationDegradedReason?: 'provider_auth_or_rate_limit_no_retry';
}

export function assessFailureRouting(causes: (string | undefined)[], signals: FailureRoutingInput = {}): FailureRoutingAssessment {
  const taxonomy = classifyFailureTaxonomy(...causes);
  const work = routingWorkForFailure({ ...signals, causes });
  const routing = modelRoutingDecision(work, signals);
  if (!taxonomy.authOrRateLimited || routing.tier !== 'high') return { taxonomy, work, routing };
  return {
    taxonomy,
    work,
    routing: { ...routing, tier: 'mid', triggers: [...routing.triggers, 'provider_auth_or_rate_limit_no_retry'] },
    escalationDegradedReason: 'provider_auth_or_rate_limit_no_retry',
  };
}
