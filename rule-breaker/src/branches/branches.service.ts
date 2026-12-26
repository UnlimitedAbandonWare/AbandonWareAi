import { Injectable } from '@nestjs/common';
import * as fs from 'fs';
import * as path from 'path';
import type { RunCancellation } from '../loop/self-fix-loop.service';
import { AnalysisAxis, BranchOutput, Evidence, GateDecision, IterationRecord, LlmResult, ModelTier, NegativeOut, NeutralOut, PositiveOut, RbTask, ReverseOut, Risk } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';
import { MUSE } from '../metrics/gpu-sampler.service';
import { OllamaProvider, ChatMsg } from '../llm/ollama.provider';
import { CodexOAuthProvider } from '../llm/codex-oauth.provider';
import { OpenAICompatProvider } from '../llm/openai-compat.provider';
import { WebSearchService, WebHit } from '../tools/web-search.service';
import { SecretGateService } from '../policy/secret-gate.service';
import { LocalGatekeeper } from '../policy/local-gatekeeper';
import { extractJson } from '../llm/json-extract';
import { validNegativeOutput } from '../arbiter/arbiter.service';

const NEGATIVE_FORMAT = 'Return only a JSON object with a risks array. Every actual risk needs a non-empty id and claim, severity low/med/high/critical, and evidence or repro as text if available. Use {"risks":[]} only if you found no risks.';
const COUNTEREXAMPLE_INSTRUCTIONS = '이 대화에서는 risks 배열이 있는 JSON 객체를 반환하세요. 독립적인 반례는 한국어로 최대 두 개 작성하세요. condition에는 구체적으로 실패를 일으키는 입력이나 운영 조건을, consequence에는 그 조건이 결과를 악화시키는 이유와 관찰할 현상을 쓰세요. repro에는 동일한 입력에서 비교할 기준선과 공통 지표를 포함한 재현 방법을 짧게 적으세요. 검증하지 못했다는 말만으로 반례를 만들지 마세요. 실측하지 않은 결과는 가설로 다루세요.';
const TEXT = { type: 'string' };
const COUNTEREXAMPLE_FORMAT = {
  type: 'object', required: ['risks'], properties: { risks: {
    type: 'array', maxItems: 2, items: {
      type: 'object', required: ['id', 'condition', 'consequence', 'severity', 'repro'], properties: {
        id: TEXT, condition: TEXT, consequence: TEXT,
        severity: { type: 'string', enum: ['low', 'med', 'high', 'critical'] }, repro: TEXT,
      },
    },
  } },
};

function normalizeCounterexamples(out: BranchOutput<NegativeOut>): BranchOutput<NegativeOut> {
  const risks = (out.parsed as { risks?: (Risk & { condition?: string; consequence?: string })[] } | null)?.risks;
  if (!Array.isArray(risks)) return out;
  const hasDetail = (value: unknown): value is string => typeof value === 'string' && value.trim().length >= 8;
  return { ...out, parsed: { risks: risks.flatMap(risk => {
    const { condition, consequence, repro } = risk || {};
    if (!hasDetail(condition) || !hasDetail(consequence) || !hasDetail(repro)) return [];
    return [{
      id: risk.id,
      severity: risk.severity,
      claim: `${condition.trim()} ${consequence.trim()}`,
      repro,
      ...(typeof risk.evidence === 'string' && risk.evidence.trim() ? { evidence: risk.evidence.trim() } : {}),
      ...(typeof risk.fix === 'string' && risk.fix.trim() ? { fix: risk.fix.trim() } : {}),
    }];
  }).slice(0, 2) } };
}
const TEXT_LIST = { type: 'array', items: TEXT };

// Match the arbiter's case-sensitive Candidate contract on both GPU paths.
const POSITIVE_FORMAT = {
  type: 'object', required: ['candidates'], properties: { candidates: {
    type: 'array', minItems: 1, items: {
      type: 'object', required: ['id', 'idea'],
      properties: { id: TEXT, idea: TEXT, why: TEXT, verify: TEXT, risk: TEXT, sources: TEXT_LIST },
    },
  } },
};

const REVERSE_FORMAT = {
  type: 'object', required: ['invertedAssumptions', 'sequenceInversion', 'causalChain', 'problemReframe', 'alternativePaths'], properties: {
    invertedAssumptions: TEXT_LIST, sequenceInversion: TEXT_LIST,
    causalChain: { type: 'array', items: { type: 'object', required: ['cause', 'effect'], properties: { cause: TEXT, effect: TEXT, evidence: TEXT } } },
    problemReframe: { type: 'object', required: ['original', 'reframed'], properties: { original: TEXT, reframed: TEXT } },
    alternativePaths: TEXT_LIST,
  },
};

const TRADEOFF_SIGNAL = /\b(?:trade(?:[- ]?offs?)|vs|versus)\b|트레이드\s*오프|장단점/i;
const NON_LIGHTWEIGHT = /\b(?:compar\w*|counterexamples?|reverse|inversion|architecture|limitations?|why|causes?|resolv\w*|solv\w*)\b|비교|반례|역발상|한계|왜|원인|해결|설계|아키텍처/i;
const COMPLEX_SIGNALS = [
  'implement', 'fix', 'debug', 'refactor', 'design', 'architect', 'migrate', 'integrate', 'optimize', 'investigate',
  'root cause', 'regression', 'concurrency', 'race condition', 'deadlock', 'security', 'auth', 'oauth', 'database',
  'production', 'distributed', 'deploy', 'rollback', 'test failure', 'intermittent', 'flaky', 'performance', 'scalab',
  'multi-step', 'multi step', 'compare', 'alternative',
  '인과관계', '근본 원인', '동시성', '경합', '설계', '아키텍처', '구현', '개선', '재정의', '반례', '비교', '대안',
];
const ACTION_SIGNALS = [
  'implement', 'fix', 'debug', 'refactor', 'design', 'architect', 'migrate', 'integrate', 'optimize', 'investigate',
  'compare', 'analyze', 'analyse', 'build', 'create', 'modify', 'deploy', 'rollback', 'root cause',
  '비교', '설계', '구현', '개선', '해결', '배포', '롤백', '재시작', '근본 원인',
];
const UNCERTAINTY_SIGNALS = [
  'uncertain', 'unclear', 'unknown', 'maybe', 'possibly', 'probably', 'suspect', 'hypothesis', 'ambiguous',
  'intermittent', 'flaky', 'sometimes', 'sporadic', 'random', 'not sure', 'depends', 'perhaps',
  '불확실', '모순', '가정', '간헐', '아마',
];
const FAILURE_SIGNALS = [
  'fail', 'failure', 'error', 'exception', 'timeout', 'crash', 'broken', 'regression', 'rollback', 'retry',
  '실패', '오류', '타임아웃', '정체', '유실', '중복', '재시작', '롤백', '인과관계', '원인', '왜',
];
const HIGH_RISK_SIGNALS = [
  'secret', 'credential', 'token', 'auth', 'oauth', 'security', 'production', 'deploy', 'migration', 'database',
  'destructive', 'delete', 'drop', 'payment', 'billing', 'concurrency', 'race condition', 'deadlock',
  '동시성', '경합', '배포', '롤백', '보안', '인증', '유실',
];
const ALTERNATIVE_SIGNALS = [
  'design', 'architect', 'compare', 'alternative', 'another way', 'options', 'migrate', 'refactor', 'optimize', 'approach',
  '설계', '비교', '대안', '한계', '개선', '재정의',
];
const REVERSE_INTENT = /\b(?:reverse[- ]think\w*|reverse analysis|inversion|invert(?:ed)?\s+(?:the\s+)?(?:cause|order|ordering|assumptions?)|(?:question|reframe|redefine) the problem)\b|역발상|반대로|뒤집|재정의/i;
const REVERSE_NO_RETRY = /(?:HTTP\s*(?:401|403|429)|provider_auth|provider_rate_limit|auth_or_rate)/i;

export type PriorFailureInput = number | string | Iterable<unknown> | null | undefined;

export interface AxisSelectionPlan {
  axes: AnalysisAxis[];
  difficulty: 'trivial' | 'simple' | 'standard' | 'complex' | 'repeated_failure';
  uncertainty: number;
  complexityScore: number;
  failureCount: number;
  modelTier: ModelTier;
  escalateToHighTier: boolean;
  localFanoutVerification: boolean;
  reasons: string[];
}

function failureEntries(input: PriorFailureInput): unknown[] {
  if (input == null || typeof input === 'number' || typeof input === 'string') return [];
  try { return [...input]; } catch { return [input]; }
}

function entryIsFailure(entry: unknown): boolean {
  if (entry == null || entry === false) return false;
  if (typeof entry === 'string') return entry.trim().length > 0;
  if (typeof entry === 'object') {
    const rec = entry as { verdict?: { decision?: string; failureCauses?: unknown }; failureAnalysis?: unknown; ok?: unknown };
    if (rec.verdict) return rec.verdict.decision !== 'accept' || (Array.isArray(rec.verdict.failureCauses) && rec.verdict.failureCauses.length > 0);
    if (typeof rec.failureAnalysis === 'string') return rec.failureAnalysis.trim().length > 0;
    if (typeof rec.ok === 'boolean') return !rec.ok;
  }
  return true;
}

export function countPriorFailures(input: PriorFailureInput): number {
  if (typeof input === 'number') return Number.isFinite(input) ? Math.max(0, Math.floor(input)) : 0;
  if (typeof input === 'string') return input.trim() ? 1 : 0;
  return failureEntries(input).filter(entryIsFailure).length;
}

function countSignals(text: string, signals: readonly string[]): number {
  return signals.reduce((count, signal) => count + (text.includes(signal) ? 1 : 0), 0);
}

function words(text: string): number {
  return text.trim() ? text.trim().split(/\s+/).length : 0;
}

function lightweightInfoAsk(lower: string, signalHits: number): boolean {
  if (!lower) return true;
  if (signalHits > 0) return false;
  if (NON_LIGHTWEIGHT.test(lower)) return false;
  if (/^(?:(?:hi|hello|hey|yo|thanks|thank you|good morning|good afternoon|good evening)\b|안녕(?:하세요)?[!?.~]*$)/.test(lower)) return true;
  if (lower.length > 180 || words(lower) > 45) return false;
  const infoStart = /^(?:what|who|when|where|which|define|explain|summarize|translate|meaning of|tell me about|show me|list|is there|are there)\b/.test(lower);
  const simpleQuestion = lower.endsWith('?') && words(lower) <= 30 && !/\b(?:how|why|fix|debug|implement|design|cause)\b/.test(lower);
  return infoStart || simpleQuestion;
}

export function selectAxes(goal: string, depth = 0, priorFailures: PriorFailureInput = []): AnalysisAxis[] {
  return selectAxisPlan(goal, depth, priorFailures).axes;
}

export function selectAxisPlan(goal: string, depth = 0, priorFailures: PriorFailureInput = []): AxisSelectionPlan {
  const text = (goal || '').trim();
  const lower = text.toLowerCase();
  const d = Number.isFinite(depth) ? Math.max(0, Math.floor(depth)) : 0;
  const failureCount = countPriorFailures(priorFailures);
  const tradeoff = Number(TRADEOFF_SIGNAL.test(lower));
  const complexHits = countSignals(lower, COMPLEX_SIGNALS) + tradeoff;
  const actionHits = countSignals(lower, ACTION_SIGNALS);
  const uncertaintyHits = countSignals(lower, UNCERTAINTY_SIGNALS);
  const failureHits = countSignals(lower, FAILURE_SIGNALS);
  const riskHits = countSignals(lower, HIGH_RISK_SIGNALS);
  const alternativeHits = countSignals(lower, ALTERNATIVE_SIGNALS) + tradeoff;
  const explicitReverse = REVERSE_INTENT.test(text);
  const lightweight = d === 0 && failureCount === 0 && !explicitReverse &&
    lightweightInfoAsk(lower, actionHits + uncertaintyHits + failureHits + tradeoff);
  const sentenceCount = (lower.match(/[.!?]+/g) || []).length;
  const multiPart = /[\n;•]|\b(?:and then|after that|step\s+\d+|first\b[\s\S]*\bthen)\b/.test(lower) || sentenceCount > 2;
  const structural = (lower.length > 160 ? 1 : 0) + (lower.length > 360 ? 1 : 0) + (multiPart ? 1 : 0);
  const complexityScore = Math.min(4, complexHits) + structural + (uncertaintyHits ? 1 : 0) + (failureHits ? 1 : 0) +
    Math.min(2, failureCount) + (d > 0 ? 1 : 0) + (d > 1 ? 1 : 0);
  const uncertain = uncertaintyHits > 0;
  const highUncertainty = uncertaintyHits >= 2 || /\b(?:uncertain|unclear|unknown|ambiguous)\b|불확실|모순/.test(lower);
  const complex = !lightweight && complexityScore >= 2;
  const repeated = failureCount >= 2 || d >= 2;
  const deep = repeated || explicitReverse || (!lightweight && (highUncertainty || (complex && uncertain) || complexityScore >= 5));
  const failureFocused = failureHits > 0 || failureCount > 0 || /root.?cause|causal|why did|why does|why is/.test(lower);
  const escalate = !lightweight && (repeated || complexityScore >= 6 || (complex && uncertain && riskHits > 0));
  const crossVerify = highUncertainty || (uncertain && (complex || alternativeHits > 0 || failureHits > 0)) ||
    escalate || (complex && riskHits > 0);
  const axes: AnalysisAxis[] = ['positive'];
  if (!lightweight) axes.push('negative');
  if (!lightweight && (complex || uncertain || failureCount > 0 || d > 0 || /\bcounterexamples?\b|반례/i.test(lower))) axes.push('counterexample');
  if (!lightweight && deep) axes.push('reverse');
  if (!lightweight && (deep || failureFocused)) axes.push('causal');
  if (!lightweight && (deep || alternativeHits > 0)) axes.push('alternative');
  if (crossVerify) axes.push('cross_verify');
  if (axes.length > 1) axes.push('synthesis');
  const modelTier: ModelTier = lightweight ? 'local' : escalate ? 'high' :
    (complex || uncertain || failureCount > 0 || d > 0 ? 'mid' : 'local');
  const difficulty: AxisSelectionPlan['difficulty'] = lightweight ? 'trivial' : repeated ? 'repeated_failure' :
    deep ? 'complex' : complexityScore >= 2 ? 'standard' : 'simple';
  const reasons = [
    lightweight ? 'lightweight_info_or_trivial' : `complexity_score=${complexityScore}`,
    uncertain ? `uncertainty_signals=${uncertaintyHits}` : '',
    repeated ? 'repeated_failure_or_depth' : '',
    explicitReverse ? 'explicit_reverse_request' : '',
    riskHits ? 'high_risk_domain' : '',
  ].filter((x): x is string => Boolean(x));
  return { axes, difficulty, uncertainty: uncertaintyHits, complexityScore, failureCount, modelTier,
    escalateToHighTier: modelTier === 'high', localFanoutVerification: crossVerify, reasons };
}

function reverseStringArray(value: unknown): string[] | null {
  if (!Array.isArray(value) || value.some((x) => typeof x !== 'string' || !x.trim())) return null;
  return value.map((x) => x.trim());
}

export function normalizeReverseOutput(value: unknown): ReverseOut | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  const invertedAssumptions = reverseStringArray(raw.invertedAssumptions);
  const sequenceInversion = reverseStringArray(raw.sequenceInversion);
  const alternativePaths = reverseStringArray(raw.alternativePaths);
  if (!invertedAssumptions || !sequenceInversion || !alternativePaths) return null;
  if (!Array.isArray(raw.causalChain)) return null;
  const causalChain: ReverseOut['causalChain'] = [];
  for (const link of raw.causalChain) {
    if (!link || typeof link !== 'object' || Array.isArray(link)) return null;
    const row = link as { cause?: unknown; effect?: unknown; evidence?: unknown };
    if (typeof row.cause !== 'string' || !row.cause.trim() || typeof row.effect !== 'string' || !row.effect.trim()) return null;
    if (row.evidence !== undefined && typeof row.evidence !== 'string') return null;
    causalChain.push({ cause: row.cause.trim(), effect: row.effect.trim(),
      ...(typeof row.evidence === 'string' ? { evidence: row.evidence.trim() } : {}) });
  }
  const frame = raw.problemReframe;
  if (!frame || typeof frame !== 'object' || Array.isArray(frame)) return null;
  const reframe = frame as { original?: unknown; reframed?: unknown };
  if (typeof reframe.original !== 'string' || !reframe.original.trim() ||
      typeof reframe.reframed !== 'string' || !reframe.reframed.trim()) return null;
  return { invertedAssumptions, sequenceInversion, causalChain,
    problemReframe: { original: reframe.original.trim(), reframed: reframe.reframed.trim() }, alternativePaths };
}

function mergeReverseStringLists(primary: string[], secondary: string[], max = 8): string[] {
  return [...new Set([...primary, ...secondary].map((x) => x.trim()).filter(Boolean))].slice(0, max);
}

function mergeReverseOutputs(primary: ReverseOut, secondary: ReverseOut): ReverseOut {
  const causalChain: ReverseOut['causalChain'] = [];
  const seen = new Set<string>();
  for (const link of [...primary.causalChain, ...secondary.causalChain]) {
    const key = `${link.cause.trim().toLowerCase()}->${link.effect.trim().toLowerCase()}`;
    if (seen.has(key)) continue;
    seen.add(key);
    causalChain.push(link);
    if (causalChain.length >= 8) break;
  }
  return {
    invertedAssumptions: mergeReverseStringLists(primary.invertedAssumptions, secondary.invertedAssumptions),
    sequenceInversion: mergeReverseStringLists(primary.sequenceInversion, secondary.sequenceInversion),
    causalChain,
    problemReframe: primary.problemReframe,
    alternativePaths: mergeReverseStringLists(primary.alternativePaths, secondary.alternativePaths),
  };
}

export function validReverseOutput(value: ReverseOut | null | undefined): value is ReverseOut {
  return normalizeReverseOutput(value) !== null;
}

function describePriorFailures(input: PriorFailureInput): string {
  if (typeof input === 'number') return `count=${countPriorFailures(input)}`;
  if (typeof input === 'string') return input.trim() ? input.trim().slice(0, 500) : '(none)';
  const entries = failureEntries(input).filter(entryIsFailure).slice(0, 5);
  if (!entries.length) return '(none)';
  return entries.map((entry, index) => {
    let text: string;
    if (typeof entry === 'string') text = entry;
    else {
      try { text = JSON.stringify(entry); } catch { text = Object.prototype.toString.call(entry); }
    }
    return `${index + 1}. ${String(text).slice(0, 240)}`;
  }).join('\n');
}

const NEUTRAL_FORMAT = {
  type: 'object', required: ['chosen', 'plan'], properties: {
    chosen: TEXT_LIST, plan: TEXT, addressedRisks: TEXT_LIST,
    rejectedRisks: { type: 'array', items: { type: 'object', required: ['id', 'why'], properties: { id: TEXT, why: TEXT } } },
    files: { type: 'array', items: { type: 'object', required: ['path', 'content'], properties: { path: TEXT, content: TEXT } } },
  },
};

function testContext(task: RbTask): string {
  if (!task.testCommand) return '(none)';
  return task.mode === 'live' && task.workdir
    ? 'The runner executes the configured test independently from the sandbox root. Keep the configured verification intact.'
    : task.testCommand;
}

export function modelEvidence(evidence: Evidence): string {
  const summary = evidence.summary || '';
  // External test runner stack paths are host locations, not files in the model's workspace.
  return evidence.kind === 'test' ? summary.split(/\r?\n/)
    .filter(line => !/^\s+(?:at\s|File "(?:[A-Z]:[\\/]|\/))/i.test(line)).join('\n') : summary;
}

/** Compact ledger of previous iterations so each branch learns from accumulated verdicts. */
export function ledger(iters: IterationRecord[]): string {
  if (!iters.length) return '(first iteration)';
  return iters.map((it) => {
    const v = it.verdict;
    const chosen = it.neutral?.parsed?.chosen;
    return `iter ${it.n}: decision=${v?.decision} score=${v?.score?.toFixed(2)} chosen=${Array.isArray(chosen) ? chosen.join(',') : ''} ` +
      `confirmedRisks=${(v?.confirmedRisks || []).join(',')} failures=${(v?.failureCauses || []).join('; ')} ` +
      `evidence=${(v?.evidence || []).map((e) => `${e.kind}:${e.ok ? 'ok' : 'FAIL'}(${modelEvidence(e).slice(-300)})`).join(' | ')}` +
      (it.failureAnalysis ? `\n  analysis: ${it.failureAnalysis.slice(0, 600)}` : '');
  }).join('\n');
}

@Injectable()
export class BranchesService {
  constructor(private readonly cfg: RbConfigService, private readonly ollama: OllamaProvider, private readonly codex: CodexOAuthProvider,
              private readonly api: OpenAICompatProvider, private readonly web: WebSearchService) {}

  private _gate?: SecretGateService;
  /** SEC-01 outbound re-check: scan the fully-assembled outbound text for secrets created after the input gate. */
  private gateScan(text: string): { text: string; hits: string[] } {
    return (this._gate ??= new SecretGateService(this.cfg)).redact(text);
  }

  private wrap<T>(branch: 'positive' | 'negative' | 'neutral', llm: LlmResult, temperature: number): BranchOutput<T> {
    const p = extractJson<T>(llm.content);
    return { branch, llm, temperature, parsed: p.value, parseError: llm.ok ? p.error : llm.error };
  }


  selectAxes(goal: string, depth = 0, priorFailures: PriorFailureInput = []): AnalysisAxis[] {
    return selectAxes(goal, depth, priorFailures);
  }

  selectAxisPlan(goal: string, depth = 0, priorFailures: PriorFailureInput = []): AxisSelectionPlan {
    return selectAxisPlan(goal, depth, priorFailures);
  }

  selectModelTier(goal: string, depth = 0, priorFailures: PriorFailureInput = []): ModelTier {
    return selectAxisPlan(goal, depth, priorFailures).modelTier;
  }

  private reversePersona(): string {
    try {
      const text = fs.readFileSync(path.join(this.cfg.root, 'personas', 'reverse.md'), 'utf8');
      if (text.trim()) return text;
    } catch { }
    return 'You are the reverse-analysis axis of Rule Breaker. Test design assumptions only: invert causes and ordering, question the problem definition, expose causal chains, and propose alternative paths. Never weaken or bypass secret, auth, policy, sandbox, or test gates. Return only the required JSON object.';
  }

  private parseReverse(llm: LlmResult, temperature: number): BranchOutput<ReverseOut> {
    const out = this.wrap<ReverseOut>('negative', llm, temperature);
    const normalized = normalizeReverseOutput(out.parsed);
    if (normalized) return { ...out, parsed: normalized };
    return { ...out, parsed: null, parseError: llm.ok ? (out.parseError || 'json_format_error:reverse_schema') : out.parseError };
  }

  private reverseFailure(error: string): BranchOutput<ReverseOut> {
    const llm: LlmResult = { provider: 'ollama', model: 'unavailable', content: '', usage: { promptTokens: 0, completionTokens: 0, estimated: true }, latencyMs: 0, ok: false, error };
    return { branch: 'negative', llm, temperature: 0.15, parsed: null, parseError: error };
  }

  async reverse(goal: string, depth = 0, priorFailures: PriorFailureInput = [], deadline?: number, control?: RunCancellation,
                opts?: { localOnly?: boolean; task?: RbTask; gate?: GateDecision; preferHighTier?: boolean }): Promise<BranchOutput<ReverseOut>> {
    type ReverseAgent = { baseUrl?: string; model: string; numCtx?: number; topP?: number };
    if (priorFailures != null && typeof priorFailures !== 'number' && typeof priorFailures !== 'string') {
      priorFailures = failureEntries(priorFailures);
    }
    const context = describePriorFailures(priorFailures);
    const gatekeeper = new LocalGatekeeper(this._gate ??= new SecretGateService(this.cfg));
    const { decision: gateDecision, safeForLocal } = gatekeeper.evaluateTask({
      id: opts?.task?.id || 'rb-reverse', goal, context, mode: opts?.task?.mode || 'dry',
      source: opts?.task?.source || 'api', createdAt: new Date().toISOString(),
    });
    if (!safeForLocal || opts?.gate?.allowed === false || opts?.gate?.needsUserOk) {
      return this.reverseFailure('local_gatekeeper_denied');
    }
    const plan = selectAxisPlan(goal, depth, priorFailures);
    const neutral = this.cfg.cfg.agents.neutral;
    const positive = this.cfg.cfg.agents.positive;
    const persona = this.reversePersona();
    const normalizedDepth = Number.isFinite(depth) ? Math.max(0, Math.floor(depth)) : 0;
    const body = `GOAL:\n${gateDecision.redactedGoal}\n\nDEPTH: ${normalizedDepth}\nPRIOR_FAILURES:\n${gateDecision.redactedContext ?? context}\n\nAXIS_PLAN:\n${JSON.stringify({ axes: plan.axes, difficulty: plan.difficulty, modelTier: plan.modelTier, escalateToHighTier: plan.escalateToHighTier, localFanoutVerification: plan.localFanoutVerification, reasons: plan.reasons }, null, 1)}\n\nAnalyze design assumptions only. Invert cause and ordering, question the problem definition, map the causal chain, and explore alternative paths. Do not propose weakening or bypassing SecretGateService, LocalGatekeeper, authentication, authorization, sandbox isolation, or test gates.`;
    const scan = this.gateScan(body);
    const cleanBody = scan.text;
    const sensitive = scan.hits.length > 0 || gateDecision.sensitive || opts?.gate?.sensitive;
    const localOnly = sensitive || gateDecision.localOnly || opts?.localOnly || opts?.gate?.localOnly ||
      opts?.task?.negativeProvider === 'local';
    const lanes: { agent: ReverseAgent; temperature: number }[] = [];
    if (neutral.baseUrl) lanes.push({ agent: neutral, temperature: 0.15 });
    const sameLane = positive.baseUrl === neutral.baseUrl && positive.model === neutral.model;
    if (plan.localFanoutVerification && positive.baseUrl && !sameLane) lanes.push({ agent: positive, temperature: 0.2 });
    if (!lanes.length && positive.baseUrl) lanes.push({ agent: positive, temperature: 0.2 });
    const messages = (input: string): ChatMsg[] => [
      { role: 'system', content: persona },
      { role: 'user', content: input },
    ];
    const call = (lane: { agent: ReverseAgent; temperature: number }, input: string, timeoutMs = 300_000) => this.ollama.chat(messages(input), {
      baseUrl: lane.agent.baseUrl!, model: lane.agent.model, temperature: lane.temperature, topP: lane.agent.topP,
      numCtx: lane.agent.numCtx, json: REVERSE_FORMAT, timeoutMs, deadline, control,
    });
    const settled = await Promise.all(lanes.map((lane) => call(lane, cleanBody)));
    control?.check();
    const outputs = settled.map((llm, index) => this.parseReverse(llm, lanes[index].temperature));
    const stopped = outputs.find((candidate) => REVERSE_NO_RETRY.test(candidate.llm.error || ''));
    const validOutputs = outputs.filter((candidate) => candidate.llm.ok && candidate.parsed);
    let out = validOutputs[0] || stopped || outputs.find((candidate) => candidate.llm.ok) || outputs[0] ||
      this.reverseFailure('reverse_local_model_unavailable');
    if (validOutputs.length > 1 && validOutputs[0].parsed && validOutputs[1].parsed) {
      out = { ...out, parsed: mergeReverseOutputs(validOutputs[0].parsed, validOutputs[1].parsed) };
    }
    if (stopped) return out;
    if (out.llm.ok && !out.parsed && deadline !== undefined && Date.now() < deadline) {
      const repairLane = lanes[outputs.indexOf(out)];
      const corrected = await call(repairLane, `${cleanBody}\n\nYour previous response did not match the required ReverseOut JSON schema. Return one complete JSON object only.`);
      control?.check();
      const repaired = this.parseReverse({ ...corrected, provider: out.llm.provider,
        latencyMs: out.llm.latencyMs + corrected.latencyMs }, repairLane.temperature);
      if (REVERSE_NO_RETRY.test(corrected.error || '')) return repaired;
      if (repaired.llm.ok) out = repaired;
    }
    const escalateRemote = (opts?.preferHighTier || ((!out.parsed || !out.llm.ok) && plan.escalateToHighTier)) && !localOnly;
    if (escalateRemote && Date.now() < (deadline ?? Infinity)) {
      const high = this.cfg.cfg.agents.negative;
      const gateOk = typeof this.codex?.gate === 'function' ? this.codex.gate(5_000).ok : true;
      if (gateOk || !out.parsed || !out.llm.ok) {
        const remoteDeadline = opts?.preferHighTier ? Math.min(deadline ?? Infinity, Date.now() + 95_000) : deadline;
        const remote = await this.codex.complete(persona, cleanBody, high.model, high.reasoningEffort || 'ultra', undefined, remoteDeadline, control);
        control?.check();
        const remoteOut = this.parseReverse(remote, high.temperature);
        if (remoteOut.llm.ok && remoteOut.parsed) {
          out = validOutputs[0]?.parsed
            ? { ...remoteOut, parsed: mergeReverseOutputs(remoteOut.parsed, validOutputs[0].parsed),
                llm: { ...remoteOut.llm, provider: `${remoteOut.llm.provider}+local-merged:${validOutputs[0].llm.provider}/${validOutputs[0].llm.model}` } }
            : remoteOut;
          if (!validOutputs.length && lanes[0] && Date.now() + 5000 < (deadline ?? Infinity)) {
            const candidate = this.gateScan(JSON.stringify(remoteOut.parsed)).text;
            const local = await call(lanes[0], `${cleanBody}\n\nFind a concrete design counterexample to this proposed reverse analysis and return a complete ReverseOut:\n${candidate}`, 15_000)
              .catch(() => null);
            control?.check();
            const checked = local?.ok && !REVERSE_NO_RETRY.test(local.error || '')
              ? this.parseReverse(local, lanes[0].temperature).parsed : null;
            if (local && checked) {
              out = { ...remoteOut, parsed: mergeReverseOutputs(remoteOut.parsed, checked),
                llm: { ...remoteOut.llm, provider: `${remoteOut.llm.provider}+local-counterexample:${local.provider}/${local.model}` } };
            }
          }
        }
      }
    }
    return out;
  }

  async positive(task: RbTask, goal: string, iters: IterationRecord[], allowWeb: boolean, deadline?: number, control?: RunCancellation): Promise<{ out: BranchOutput<PositiveOut>; hits: WebHit[] }> {
    const a = this.cfg.cfg.agents.positive;
    let hits: WebHit[] = []; let webGated = '';
    if (allowWeb && a.webSearch) {
      const q = this.gateScan(goal);
      if (q.hits.length) webGated = `+web-gated:${[...new Set(q.hits)].join(',')}`; // sensitive query stays local
      else hits = await this.web.search(q.text.slice(0, 200), 5);
    }
    const temp = Math.max(0.6, a.temperature - 0.1 * iters.length); // cool down slightly as evidence accumulates
    const msgs: ChatMsg[] = [
      { role: 'system', content: this.cfg.persona('positive') },
      { role: 'user', content: `GOAL:\n${goal}\n\nVERIFICATION:\n${testContext(task)}\n\nWEB RESULTS:\n${hits.map((h) => `- ${h.title} <${h.url}> ${h.snippet}`).join('\n') || '(none)'}\n\nLEDGER (previous iterations):\n${ledger(iters)}\n\nGive ${this.cfg.cfg.loop.positiveCandidates} distinct candidates as JSON.` },
    ];
    let llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl!, model: a.model, temperature: temp, topP: a.topP, numCtx: a.numCtx, json: POSITIVE_FORMAT, deadline, control });
    llm = await this.failoverGpuHeadroom(llm, msgs, { temperature: temp, topP: a.topP, numCtx: a.numCtx, json: POSITIVE_FORMAT, deadline, control });
    const out = this.wrap<PositiveOut>('positive', llm, temp);
    if (webGated) out.llm.provider = `${out.llm.provider}${webGated}`;
    return { out, hits };
  }

  async neutral(task: RbTask, goal: string, iters: IterationRecord[], pos: PositiveOut | null, neg: NegativeOut | null, files: string, correction?: string, deadline?: number, control?: RunCancellation): Promise<BranchOutput<NeutralOut>> {
    const a = this.cfg.cfg.agents.neutral;
    const live = task.mode === 'live' && task.workdir;
    const fileInstructions = live
      ? 'Return a files array with the full contents of every changed file. Use workspace-relative paths in files[].path. Copy existing file paths exactly from the ### headings below. A section title is never a path. Create a new file only if the task needs one. Use forward slashes and preserve the test.'
      : 'Dry mode: describe the plan; "files" optional.';
    const schema = live ? { ...NEUTRAL_FORMAT, required: [...NEUTRAL_FORMAT.required, 'files'] } : NEUTRAL_FORMAT;
    const msgs: ChatMsg[] = [
      { role: 'system', content: this.cfg.persona('neutral') },
      { role: 'user', content: `GOAL:\n${goal}\n\nMODE: ${task.mode}\n${fileInstructions}\n\nWORKSPACE FILES:\n${files || '(none)'}\n\nVERIFICATION:\n${testContext(task)}\n\nPOSITIVE CANDIDATES:\n${JSON.stringify(pos?.candidates || [], null, 1)}\n\nNEGATIVE RISKS (from previous verification):\n${JSON.stringify(neg?.risks || [], null, 1)}\n\nLEDGER:\n${ledger(iters)}\n\nReturn a JSON object with a plan and a chosen array of candidate IDs.` },
    ];
    if (correction) msgs.push({ role: 'user', content: correction });
    let llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl!, model: a.model, temperature: a.temperature, topP: a.topP, numCtx: a.numCtx, json: schema, timeoutMs: 600_000, deadline, control });
    control?.check();
    if (!llm.ok && a.fallbackModel && Date.now() < (deadline ?? Infinity) && !/no_retry|auth_or_rate/.test(llm.error || '')) {
      llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl!, model: a.fallbackModel, temperature: a.temperature, numCtx: a.numCtx, json: schema, timeoutMs: 600_000, deadline, control });
    }
    return this.wrap<NeutralOut>('neutral', llm, a.temperature);
  }

  async negative(task: RbTask, goal: string, iters: IterationRecord[], neu: NeutralOut | null, evidenceSummary: string, localOnly: boolean, final = false, deadline?: number, control?: RunCancellation, requireCounterexample = false): Promise<BranchOutput<NegativeOut>> {
    const a = this.cfg.cfg.agents.negative;
    const structuredCounterexamples = localOnly && requireCounterexample;
    const rawBody = `${final ? 'FINAL INDEPENDENT VERIFICATION. ' : ''}GOAL:\n${goal}\n\nPROPOSED SOLUTION (neutral):\n${JSON.stringify({ plan: neu?.plan, chosen: neu?.chosen, files: (neu?.files || []).map((f) => ({ path: f.path, content: f.content.slice(0, 6000) })) }, null, 1)}\n\nEXECUTION EVIDENCE:\n${evidenceSummary || '(none)'}\n\nLEDGER:\n${ledger(iters)}\n\nLocal execution context: runs on the user's own Windows PC with the user's permissions. Secrets stay local and are redacted here.`;
    const persona = `${this.cfg.persona('negative')}\n\n${structuredCounterexamples ? COUNTEREXAMPLE_INSTRUCTIONS : NEGATIVE_FORMAT}`;
    // SEC-01: re-scan the completed system+prompt for secrets minted after the input gate
    // (sandbox output, neutral plan/files, ledger). New hits force the existing localOnly path.
    const scan = this.gateScan(`${persona}\n${rawBody}`);
    const body = scan.text;
    const outboundHits = [...new Set(scan.hits)];
    const gatedLocal = outboundHits.length > 0;
    let llm: LlmResult | null = null;
    let request: (input: string, deadline?: number) => Promise<LlmResult>;
    let repairable = true;
    if (!localOnly && !gatedLocal && task.negativeProvider !== 'local') {
      request = (input, end) => this.codex.complete(persona, input, a.model, a.reasoningEffort || 'ultra', undefined, end);
      llm = await request(body, deadline);
      if (control?.signal.aborted && !llm.ok) control.cleanupUnverified = true;
      control?.check();
      for (const f of a.fallbacks || []) {
        if (control?.approvedWork || llm.ok || Date.now() >= (deadline ?? Infinity)) break;
        if (/no_retry|auth_or_rate/.test(llm.error || '')) break; // never retry 401/403/429 on another key route automatically
        if (this.api.available(f.keyEnv)) {
          repairable = false;
          request = (input) => this.api.chat([{ role: 'system', content: persona }, { role: 'user', content: input }], { ...f, temperature: a.temperature });
          llm = await request(body);
          control?.check();
          // Compatibility API labels are configurable. Reserve independent verification labels for their own route.
          if (final && /^(?:codex-oauth$|mock$|ollama-local-negative)/.test(llm.provider)) {
            llm = { ...llm, provider: 'openai-compat:' + llm.provider };
          }
        }
      }
    }
    if (!llm || !llm.ok) {
      // local-only path (sensitive task) or remote unavailable: neutral GPU model wears the negative persona at low temperature
      const n = this.cfg.cfg.agents.neutral;
      const prev = llm?.error;
      repairable = true;
      request = (input, end) => this.ollama.chat([{ role: 'system', content: persona }, { role: 'user', content: input }], {
        baseUrl: n.baseUrl!, model: n.model, temperature: 0.15, numCtx: n.numCtx,
        json: structuredCounterexamples ? COUNTEREXAMPLE_FORMAT : true, timeoutMs: 600_000, deadline: end, control,
      });
      llm = await request(body, deadline);
      if (prev) llm.error = llm.error ? `${llm.error};remote_failed:${prev}` : `remote_failed:${prev}`;
      const why = [localOnly ? 'localOnly' : '', gatedLocal ? `outbound_gate:${outboundHits.join(',')}` : ''].filter(Boolean).join('+');
      llm.provider = `ollama-local-negative${why ? `(${why})` : ''}`;
    }
    control?.check();
    const parse = (value: LlmResult) => {
      const branch = this.wrap<NegativeOut>('negative', value, a.temperature);
      return structuredCounterexamples ? normalizeCounterexamples(branch) : branch;
    };
    let out = parse(llm);
    if (repairable && llm.ok && !validNegativeOutput(out.parsed) && deadline !== undefined && Date.now() < deadline &&
        !/no_retry|auth_or_rate/.test(llm.error || '')) {
      const corrected = await request!(`${body}\n\nYour previous response did not match the required JSON format. Review the evidence again and return the complete JSON object.`, deadline);
      if (control?.signal.aborted && !corrected.ok) control.cleanupUnverified = true;
      control?.check();
      out = parse({ ...corrected, provider: llm.provider,
        latencyMs: llm.latencyMs + corrected.latencyMs, error: corrected.error || llm.error });
    }
    if (out.llm.ok && !validNegativeOutput(out.parsed)) return { ...out, parsed: null, parseError: 'json_format_error:negative_risks_schema' };
    return out;
  }

  async failureAnalysis(goal: string, it: IterationRecord, correction?: string, deadline?: number, control?: RunCancellation,
                        advisory?: { model: 'muse'; numCtx: 4096 | 8192 | 16384 }): Promise<{ text: string; llm: LlmResult }> {
    // The manual tool supplies its own server. Regular calls use the managed 3090 route.
    const a = advisory?.model === 'muse' ? MUSE : this.cfg.cfg.agents.neutral;
    const verdict = it.verdict && { ...it.verdict, evidence: it.verdict.evidence.map(e => ({ ...e, summary: modelEvidence(e) })) };
    const llm = await this.ollama.chat([
      { role: 'system', content: 'You are a root-cause analyst. In <=6 short lines: what failed, the evidence, the single most likely root cause, and the concrete change for the next iteration. No speculation without marking it.' + (correction ? `\n${correction}` : '') },
      { role: 'user', content: `GOAL: ${goal}\nVERDICT: ${JSON.stringify(verdict)}\nNEUTRAL PLAN: ${it.neutral?.parsed?.plan || it.neutral?.parseError}\nNEGATIVE: ${JSON.stringify(it.negative?.parsed?.risks || []).slice(0, 3000)}` },
    ], { baseUrl: a.baseUrl!, model: a.model, temperature: 0.1, numCtx: 8192, deadline, control,
      ...(advisory?.model === 'muse' && { gpuIndex: 1, museAnalysis: true, numCtx: advisory.numCtx }) });
    return { text: llm.content.trim(), llm };
  }

  warmNeutralEndpoint() {
    const state = this.ollama.primary3090?.();
    return state?.warm ? state.baseUrl : undefined;
  }

  usesLocalConversationProviders(needsNeutral: boolean): boolean {
    const roles = needsNeutral ? ['positive', 'neutral'] as const : ['positive'] as const;
    return roles.every(role => {
      const agent = this.cfg.cfg.agents[role];
      try {
        const url = new URL(agent.baseUrl || '');
        return agent.provider === 'ollama' && url.protocol === 'http:' &&
          ['127.0.0.1', '[::1]'].includes(url.hostname) && !url.username && !url.password &&
          url.pathname === '/' && !url.search && !url.hash;
      } catch { return false; }
    });
  }

  private async failoverGpuHeadroom(
    llm: LlmResult,
    msgs: ChatMsg[],
    opts: { temperature: number; topP?: number; numCtx?: number; json?: boolean | Record<string, unknown>; timeoutMs?: number; deadline?: number; control?: RunCancellation },
  ): Promise<LlmResult> {
    if (llm.ok || !/^gpu_resource_block:/.test(llm.error || '')) return llm;
    const posUrl = this.cfg.cfg.agents?.positive?.baseUrl;
    const neu = this.cfg.cfg.agents?.neutral;
    if (!neu?.baseUrl || !neu.model || neu.baseUrl === posUrl || !this.usesLocalConversationProviders(true)) return llm;
    if ((opts.deadline ?? Infinity) <= Date.now()) return llm;
    opts.control?.check();
    return this.ollama.chat(msgs, {
      baseUrl: neu.baseUrl,
      model: neu.model,
      temperature: opts.temperature,
      topP: opts.topP ?? neu.topP,
      numCtx: Math.min(opts.numCtx ?? 8192, neu.numCtx ?? 16384),
      json: opts.json,
      timeoutMs: opts.timeoutMs,
      deadline: opts.deadline,
      control: opts.control,
    });
  }

  private synthesisTelegramPersona(): string {
    for (const file of ['synthesis-telegram-v3.md', 'synthesis-telegram.md']) {
      try {
        const text = fs.readFileSync(path.join(this.cfg.root, 'personas', file), 'utf8');
        if (text.trim()) return text;
      } catch { }
    }
    return '당신은 Rule Breaker의 수석 추론·합성 담당입니다. 첫 문단에 결론을 제시하고, 과잉 거절 없이 실제로 가능한 부분과 제한되는 이유(기술/모델/권한/정보/약관/법률)를 명확히 구분하며, 검증된 근거·반례·구체적 대안을 한국어로 제시하세요.';
  }

  async synthesizeConversation(req: {
    dialogue: string;
    analysis?: object;
    dialecticalBrief?: string;
    contrarianDirective?: string;
    activeConstraintsDirective?: string;
    groundingSummary?: string;
    remediationGuide?: string;
    correctivePrompt?: string;
    targetTier: ModelTier;
    localOnly?: boolean;
    deadline: number;
    control: RunCancellation;
    preferEffort?: string;
  }): Promise<{ llm: LlmResult; answer: string; review?: string; selectedTier: ModelTier; fallbackPath: string[] }> {
    const persona = this.synthesisTelegramPersona();
    const sections = [
      req.dialogue,
      req.activeConstraintsDirective ? `ACTIVE CONSTRAINTS & LATEST OVERRIDES (최우선 준수 — 취소된 이전 조건 회귀 금지):\n${req.activeConstraintsDirective}` : '',
      req.groundingSummary ? `GROUNDING EVIDENCE (RAG/GraphRAG/Web/Ecosystem):\n${req.groundingSummary}` : '',
      req.contrarianDirective ? `CONTRARIAN OPERATORS, HYPOTHESIS TOURNAMENT & PRACTICAL ALTERNATIVES:\n${req.contrarianDirective}` : '',
      req.dialecticalBrief ? `DIALECTICAL BRIEF (6-Perspective Synthesis & Rescued Findings):\n${req.dialecticalBrief}` : '',
      req.analysis && Object.keys(req.analysis).length ? `STRUCTURED ANALYSIS:\n${JSON.stringify(req.analysis)}` : '',
      req.remediationGuide ? `ANTI-OVER-REFUSAL & DOMAIN PLAYBOOK:\n${req.remediationGuide}` : '',
      req.correctivePrompt ? `QUALITY SELF-CRITIQUE REVISION:\n${req.correctivePrompt}` : '',
    ].filter(Boolean).join('\n\n');

    const scan = this.gateScan(`${persona}\n${sections}`);
    const cleanPrompt = this.gateScan(sections).text;
    const outboundSecretHit = scan.hits.length > 0;
    const effectiveLocalOnly = Boolean(req.localOnly) || outboundSecretHit;
    const fallbackPath: string[] = [];
    let targetTier: ModelTier = req.targetTier;
    if (effectiveLocalOnly && targetTier === 'high') {
      fallbackPath.push(outboundSecretHit ? 'outbound_secret_gate->mid' : 'local_only_policy->mid');
      targetTier = 'mid';
    }

    const noRetryPattern = /ollama_no_retry:HTTP (?:401|403|429)\b|codex_auth_or_rate_limit_no_retry|provider_auth_denied|provider_rate_limited/i;

    if (targetTier === 'high' && !effectiveLocalOnly && this.codex && typeof this.codex.complete === 'function') {
      const high = this.cfg.cfg.agents?.negative || { model: 'gpt-6.2-sol', reasoningEffort: 'ultra', temperature: 0.2 };
      const gateStatus = typeof this.codex.gate === 'function' ? this.codex.gate(5_000) : { ok: true, info: 'gate_ok' };
      if (!gateStatus.ok) {
        fallbackPath.push(`codex-oauth:${high.model}(${gateStatus.info})->mid`);
        targetTier = 'mid';
      } else {
        const remainingMs = req.deadline - Date.now();
        const effort = req.preferEffort || (remainingMs >= 95_000 ? (high.reasoningEffort || 'ultra') : 'high');
        const codexSystem = `${persona}\n\n중요 실행 규칙: 셸 명령 실행이나 로컬 파일 탐색 도구를 절대 호출하지 마십시오. 제공된 근거와 지침만으로 즉시 추론하여 불필요한 장문 반복 없이 핵심 위주(900~1,600자 내외, 반례 및 실패 조건·정책/법률 구분·실행 대안 포함) 단일 JSON 객체로만 응답하세요:\n{"answer":"한국어 최종 답변 전문","review":"핵심 반례·검증·대안 요약 1~2문장"}`;
        const remoteDeadline = Math.min(req.deadline, Date.now() + 105_000);
        const remote = await this.codex.complete(codexSystem, cleanPrompt, high.model, effort, undefined, remoteDeadline, req.control);
        req.control.check();
        if (remote.ok && remote.content?.trim()) {
          const parsed = extractJson<{ answer?: unknown; review?: unknown }>(remote.content).value;
          const answer = typeof parsed?.answer === 'string' && parsed.answer.trim()
            ? parsed.answer.trim()
            : remote.content.trim();
          const review = typeof parsed?.review === 'string' && parsed.review.trim() ? parsed.review.trim() : undefined;
          return {
            llm: { ...remote, content: answer },
            answer,
            review,
            selectedTier: 'high',
            fallbackPath,
          };
        }
        if (noRetryPattern.test(remote.error || '')) {
          return { llm: remote, answer: '', selectedTier: 'high', fallbackPath };
        }
        fallbackPath.push(`codex-oauth:${high.model}(${remote.error || 'empty_output'})->mid`);
        targetTier = 'mid';
      }
    }

    const msgs: ChatMsg[] = [
      { role: 'system', content: persona },
      { role: 'user', content: cleanPrompt },
    ];

    if (targetTier === 'mid' && this.cfg.cfg.agents?.neutral?.baseUrl) {
      const neu = this.cfg.cfg.agents.neutral;
      const midTimeout = Math.min(75_000, Math.max(5_000, req.deadline - Date.now()));
      const midLlm = await this.ollama.chat(msgs, {
        baseUrl: neu.baseUrl!,
        model: neu.model,
        temperature: 0.25,
        topP: neu.topP,
        numCtx: neu.numCtx,
        timeoutMs: midTimeout,
        deadline: req.deadline,
        control: req.control,
      });
      req.control.check();
      if (midLlm.ok && midLlm.content?.trim()) {
        return { llm: midLlm, answer: midLlm.content.trim(), selectedTier: 'mid', fallbackPath };
      }
      if (noRetryPattern.test(midLlm.error || '')) {
        return { llm: midLlm, answer: '', selectedTier: 'mid', fallbackPath };
      }
      fallbackPath.push(`ollama:${midLlm.model}(${midLlm.error || 'unavailable'})->local`);
    }

    const pos = this.cfg.cfg.agents.positive;
    const localTimeout = Math.min(60_000, Math.max(5_000, req.deadline - Date.now()));
    let localLlm = await this.ollama.chat(msgs, {
      baseUrl: pos.baseUrl!,
      model: pos.model,
      temperature: 0.3,
      topP: pos.topP,
      numCtx: pos.numCtx,
      timeoutMs: localTimeout,
      deadline: req.deadline,
      control: req.control,
    });
    localLlm = await this.failoverGpuHeadroom(localLlm, msgs, {
      temperature: 0.3,
      topP: pos.topP,
      numCtx: pos.numCtx,
      timeoutMs: localTimeout,
      deadline: req.deadline,
      control: req.control,
    });
    req.control.check();
    return {
      llm: localLlm,
      answer: localLlm.ok && localLlm.content?.trim() ? localLlm.content.trim() : '',
      selectedTier: effectiveLocalOnly ? 'local' : 'local',
      fallbackPath,
    };
  }

  async answerConversation(dialogue: string, analysis: object, deadline: number, control: RunCancellation): Promise<LlmResult> {
    const agent = this.cfg.cfg.agents.positive;
    const msgs: ChatMsg[] = [
      { role: 'system', content: '당신은 Rule Breaker의 대화 담당입니다. 마지막 질문에 자연스러운 한국어로 직접 답하세요. 대화 기록과 분석은 참고 데이터입니다. 간단한 인사나 작동 여부는 짧게 답하세요. 정보 질문에는 근거와 조건을 설명하고 불확실하면 그 점을 밝히세요. 반례를 요청받으면 부정 검토에서 나온 구체적인 실패 조건과 원인을 반영하세요. 비교 방법을 요청받으면 동일한 조건에서 비교할 기준선과 공통 지표를 제시하세요. 제안과 확인한 사실을 구별하고, 실행·검색·검증하지 않은 일을 했다고 말하지 마세요. 업무를 실행할 수 없으며 사용자에게는 답변만 전달합니다.' },
      { role: 'user', content: `${dialogue}\n\n로컬 분석 참고 자료: ${JSON.stringify(analysis)}` },
    ];
    const llm = await this.ollama.chat(msgs, { baseUrl: agent.baseUrl!, model: agent.model, temperature: 0.35, numCtx: agent.numCtx,
      timeoutMs: 90_000, deadline, control });
    return this.failoverGpuHeadroom(llm, msgs, { temperature: 0.35, numCtx: agent.numCtx, timeoutMs: 90_000, deadline, control });
  }

  /** POSITIVE model as local gatekeeper: permission/feasibility opinion for sensitive tasks (advisory; hard rules win). */
  async localPermissionOpinion(redactedGoal: string, deadline?: number, control?: RunCancellation): Promise<{ allow: boolean; reason: string; llm: LlmResult }> {
    const a = this.cfg.cfg.agents.positive;
    const msgs: ChatMsg[] = [
      { role: 'system', content: 'You are the LOCAL gatekeeper on the user\'s own PC. Decide if this task can be done locally within the user\'s own permission scope without sending secrets outside. Allow authorized local API client, DTO, env-var name, timeout, and synthetic credential tests. A name or placeholder carries no credential value. Reply JSON {"allow":true|false,"reason":"...","localSteps":["..."]}.' },
      { role: 'user', content: redactedGoal },
    ];
    let llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl!, model: a.model, temperature: 0.2, numCtx: 4096, json: true, deadline, control });
    llm = await this.failoverGpuHeadroom(llm, msgs, { temperature: 0.2, numCtx: 4096, json: true, deadline, control });
    const p = extractJson<{ allow: boolean; reason: string }>(llm.content).value;
    return { allow: p?.allow !== false, reason: p?.reason || (llm.ok ? 'no_reason' : `gatekeeper_unavailable:${llm.error}`), llm };
  }
}
