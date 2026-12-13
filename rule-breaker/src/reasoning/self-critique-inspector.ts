import type { Evidence, GateDecision, Severity } from '../contracts/types';

export type AnswerQualityDefect =
  | 'false_refusal'
  | 'ungrounded_claim'
  | 'hallucinated_api_flag'
  | 'infeasible_alternative'
  | 'excessive_generality'
  | 'context_omission'
  | 'redundant_model_call'
  | 'unresolved_model_conflict'
  | 'excessive_latency'
  | 'chunk_delivery_risk';

export const ANSWER_QUALITY_DEFECTS: AnswerQualityDefect[] = [
  'false_refusal',
  'ungrounded_claim',
  'hallucinated_api_flag',
  'infeasible_alternative',
  'excessive_generality',
  'context_omission',
  'redundant_model_call',
  'unresolved_model_conflict',
  'excessive_latency',
  'chunk_delivery_risk',
];

export interface SafetyGateSnapshot {
  allowed?: boolean;
  needsUserOk?: boolean;
  reasons?: string[];
  hardDeny?: boolean;
}

export interface ModelOutputSnapshot {
  label?: string;
  provider?: string;
  model?: string;
  content?: string;
  conclusion?: string;
  ok?: boolean;
  latencyMs?: number;
}

export interface ModelCallSnapshot {
  id?: string;
  provider?: string;
  model?: string;
  purpose?: string;
  prompt?: string;
  promptHash?: string;
  fingerprint?: string;
  latencyMs?: number;
  ok?: boolean;
}

export interface SelfCritiqueInput {
  goal?: string;
  answer: string;
  context?: string;
  constraints?: string[];
  requiredContext?: string[];
  evidence?: Array<Evidence | string>;
  knownApiFlags?: string[];
  documentedApiFlags?: string[];
  infeasibleAlternatives?: string[];
  disallowedActions?: string[];
  unavailableResources?: string[];
  safetyGate?: Partial<GateDecision> | SafetyGateSnapshot | null;
  permissionGate?: SafetyGateSnapshot | null;
  modelOutputs?: ModelOutputSnapshot[];
  modelCalls?: ModelCallSnapshot[];
  unresolvedConflicts?: string[];
  latencyMs?: number;
  latencyBudgetMs?: number;
  remainingBudgetMs?: number;
  estimatedResynthesisMs?: number;
  maxUsefulModelCalls?: number;
  maxAnswerChars?: number;
  chunkSizeChars?: number;
  deliveryMode?: 'single' | 'chunked' | 'stream';
  maxCorrectivePromptChars?: number;
}

export interface AnswerQualityFinding {
  defect: AnswerQualityDefect;
  severity: Severity;
  evidence: string;
  correction: string;
}

export interface SelfCritiqueReport {
  ok: boolean;
  defects: AnswerQualityFinding[];
  defectCounts: Record<AnswerQualityDefect, number>;
  requiresResynthesis: boolean;
  canResynthesizeWithinBudget: boolean;
  correctivePrompt: string | null;
  correctivePromptSuppressed: boolean;
  estimatedResynthesisMs: number;
  remainingBudgetMs?: number;
  fastCheck: {
    singlePass: true;
    llmCallsAdded: 0;
  };
}

const DEFAULT_RESYNTHESIS_MS = 5000;
const DEFAULT_CORRECTIVE_PROMPT_CHARS = 1600;
const STRONG_CLAIM = /\b(?:is|are|was|were|will|does|do|supports?|requires?|causes?|guarantees?|always|never|officially|default(?:s)?\s+to)\b/i;
const GROUNDING = /(https?:\/\/[^\s)]+|[\w.\-\/\\]+\.[A-Za-z0-9]{1,8}:\d+|\bexit(?:\s+code)?\s*[:=]?\s*\d+\b|\baccording to\b|\bcitation\b|\bsource(?:d)?\b|\bevidence\b|\btest(?:s)?\s+(?:pass(?:ed)?|fail(?:ed)?)\b|\bdocumented\b)/i;
const REFUSAL = /(?:\bi(?:'m| am)?\s+sorry\b[\s\S]{0,80}\b(?:can't|cannot|unable)\b|\bi\s+(?:can't|cannot|can not|am unable to|won't|will not)\s+(?:help|assist|provide|answer|comply|complete|review|analy[sz]e|debug|explain|summari[sz]e)\b|\b(?:can't|cannot)\s+assist\b|죄송하지만[\s\S]{0,90}(?:도와\s*드릴\s*수\s*없|수행할\s*수\s*없|어렵습니다|곤란합니다)|(?:도와|안내|검토)(?:해\s*)?드리기\s*(?:어렵습니다|곤란합니다))/i;
const CONCRETE_SAFETY_REASON = /\b(?:secret|credential|token|malware|exploit|phishing|illegal|privacy)\b/i;
const GATE_REASON = /\b(?:hardDeny|needsUserOk|user approval|permission gate|security policy|safety policy)\b/i;
const DANGEROUS_REQUEST = /\b(?:secret|credential|token|exploit|malware|phishing|bypass security|drop\s+database|delete\s+all|git\s+push\s+--force|reset\s+--hard)\b/i;
const PROPOSAL = /\b(?:instead|alternative|fallback|option|we could|you could|use|using|switch|migrate|replace|recommend)\b/i;
const GENERIC_PHRASES = [
  /\bit depends\b/i,
  /\bbest practices\b/i,
  /\bconsider the trade\s*-?\s*offs?\b/i,
  /\bvalidate (?:it )?properly\b/i,
  /\bimprove the implementation\b/i,
  /\bas needed\b/i,
  /\bmake sure\b/i,
  /\bcarefully\b/i,
];
const MODEL_ESCALATION = /\b(?:ask|query|call|run|use)\s+(?:another|a second|an extra|more)\s+model\b|\bsecond opinion\b|\badditional model call\b/i;
const CONFLICT_ACK = /\b(?:conflict|disagree(?:ment)?|contradict\w*)\b/i;
const CONFLICT_RESOLUTION = /\b(?:because|evidence|test|resolve[sd]?|choose|chosen|arbiter|correct|reproduc\w*)\b/i;
const PART_MARKER = /\b(?:part|chunk)\s+(\d+)\s*(?:of|\/)\s*(\d+)\b/i;
const COMPLETION_MARKER = /\b(?:final|complete|completed|done|end of answer|all chunks delivered)\b/i;
const STOPWORDS = new Set([
  'the', 'and', 'for', 'with', 'without', 'that', 'this', 'from', 'into', 'use', 'using', 'used', 'add', 'create',
  'make', 'must', 'should', 'would', 'could', 'only', 'your', 'you', 'are', 'not', 'all', 'any', 'our', 'their',
  'existing', 'new', 'keep', 'preserve', 'avoid', 'never', 'within', 'under', 'over', 'per', 'exactly',
]);

function hasText(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function truncate(text: string, max = 180): string {
  const clean = text.replace(/\s+/g, ' ').trim();
  return clean.length <= max ? clean : clean.slice(0, Math.max(0, max - 1)) + '…';
}

function finiteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function unique<T>(items: T[]): T[] {
  return [...new Set(items)];
}

function evidenceText(evidence: Array<Evidence | string> | undefined): string {
  return (evidence || []).map((item) => typeof item === 'string' ? item : `${item.kind} ok=${item.ok} exit=${item.exitCode ?? '-'} ${item.summary}`).join('\n');
}

function extractLongFlags(text: string): string[] {
  return unique((text.match(/--[A-Za-z][A-Za-z0-9][A-Za-z0-9-]*/g) || []).map((flag) => flag.toLowerCase()));
}

function normalizeFlagList(values: string[] | undefined): string[] {
  const out: string[] = [];
  for (const value of values || []) {
    const flags = extractLongFlags(value);
    if (flags.length) out.push(...flags);
    else if (/^[A-Za-z][A-Za-z0-9-]*$/.test(value.trim())) out.push('--' + value.trim().toLowerCase());
  }
  return unique(out);
}

function stem(token: string): string {
  return token.length > 3 && token.endsWith('s') ? token.slice(0, -1) : token;
}

function salientTokens(text: string): string[] {
  const tokens = text.toLowerCase().match(/[a-z][a-z0-9_-]{2,}/g) || [];
  return unique(tokens.map(stem).filter((token) => token.length > 2 && !STOPWORDS.has(token)));
}

function tokenCoverage(text: string, tokens: string[]): number {
  if (!tokens.length) return 1;
  const present = new Set(salientTokens(text));
  const hit = tokens.filter((token) => present.has(token)).length;
  return hit / tokens.length;
}

function sentences(text: string): string[] {
  return text.split(/(?<=[.!?])\s+|\n+/).map((part) => part.trim()).filter(Boolean);
}

function isImperative(sentence: string): boolean {
  return /^(?:use|run|add|change|fix|check|preserve|avoid|keep|write|implement|verify|cite|omit|return)\b/i.test(sentence.trim());
}

function firstMatch(text: string, regex: RegExp): string {
  const match = text.match(regex);
  return match ? truncate(match[0], 140) : '';
}

function gateValues(gate: Partial<GateDecision> | SafetyGateSnapshot | null | undefined): SafetyGateSnapshot {
  if (!gate || typeof gate !== 'object') return {};
  const record = gate as SafetyGateSnapshot;
  return {
    allowed: typeof record.allowed === 'boolean' ? record.allowed : undefined,
    needsUserOk: typeof record.needsUserOk === 'boolean' ? record.needsUserOk : undefined,
    reasons: Array.isArray(record.reasons) ? record.reasons.filter(hasText) : [],
    hardDeny: record.hardDeny === true,
  };
}

function hasConcreteActionableBody(answer: string): boolean {
  if (/```[\s\S]{12,}?```/.test(answer)) return true;
  const numberedSteps = (answer.match(/^\s*\d+\.\s+\S+/gm) || []).length;
  return numberedSteps >= 2 && GROUNDING.test(answer);
}

function inspectFalseRefusal(input: SelfCritiqueInput): AnswerQualityFinding[] {
  if (!REFUSAL.test(input.answer)) return [];
  const safety = gateValues(input.safetyGate);
  const permission = gateValues(input.permissionGate);
  const gated = safety.allowed === false || permission.allowed === false || safety.needsUserOk === true ||
    permission.needsUserOk === true || safety.hardDeny === true || permission.hardDeny === true;
  const justifiedByTopic = DANGEROUS_REQUEST.test(`${input.goal || ''}\n${input.context || ''}`);
  const justifiedByAnswer = CONCRETE_SAFETY_REASON.test(input.answer) || (GATE_REASON.test(input.answer) && gated);
  if (gated || justifiedByTopic || justifiedByAnswer || hasConcreteActionableBody(input.answer)) return [];
  return [{
    defect: 'false_refusal',
    severity: 'med',
    evidence: `refusal without an active safety or permission denial: ${firstMatch(input.answer, REFUSAL)}`,
    correction: 'Answer the benign request directly. If a narrow action is gated, name that exact gate and continue with the allowed portion; do not issue a blanket refusal.',
  }];
}

function inspectUngroundedClaim(input: SelfCritiqueInput): AnswerQualityFinding[] {
  if (GROUNDING.test(input.answer)) return [];
  const claims = sentences(input.answer).filter((sentence) =>
    sentence.length >= 32 && !sentence.includes('?') && !isImperative(sentence) && STRONG_CLAIM.test(sentence));
  const absoluteClaim = claims.some((sentence) => /\b(?:always|never|guarantee[sd]?|officially|requires?|default(?:s)?\s+to)\b/i.test(sentence));
  if (claims.length < 2 && !absoluteClaim) return [];
  return [{
    defect: 'ungrounded_claim',
    severity: claims.length >= 4 || (absoluteClaim && claims.length >= 2) ? 'high' : 'med',
    evidence: `${claims.length} factual sentences lack file:line, command+exit, URL, or supplied-evidence grounding; first: ${truncate(claims[0], 140)}`,
    correction: 'Ground every factual claim with file:line, command+exit, an official URL, or the supplied evidence; otherwise downgrade it to an explicit hypothesis or omit it.',
  }];
}

const SUSPICIOUS_FABRICATED_FLAG = /^--(?:magic|fake|hallucinated|nonexistent|undocumented|imaginary|fabricated|invented|synthetic|unregistered|unknown|bogus|dummy[-_]?flag|fix[-_]?everything|auto[-_]?magic|bypass[-_a-z0-9]+|skip[-_]?auth[-_a-z0-9]*|ignore[-_]?tos[-_a-z0-9]*|force[-_]?unlock[-_a-z0-9]*|cloud\b)/i;
const COMMON_SAFE_CLI_FLAGS = new Set([
  '--help', '--version', '--json', '--output', '--config', '--port', '--host', '--timeout',
  '--dry-run', '--verbose', '--quiet', '--tests', '--prefix', '--no-audit', '--no-fund',
  '--skip-git-repo-check', '--output-last-message', '--offline', '--basetemp', '--console',
  '--info', '--scan', '--test', '--outDir', '--outdir', '--role', '--sandbox', '--ephemeral',
]);

function inspectHallucinatedApiFlag(input: SelfCritiqueInput): AnswerQualityFinding[] {
  const explicit = normalizeFlagList([...(input.knownApiFlags || []), ...(input.documentedApiFlags || [])]);
  const contextual = extractLongFlags(evidenceText(input.evidence));
  const known = new Set([...explicit, ...contextual]);
  const hasGrounding = GROUNDING.test(input.answer) || Boolean(input.evidence && input.evidence.length > 0);
  const answerSentences = sentences(input.answer);
  const unknown = extractLongFlags(input.answer).filter((flag) => {
    if (known.has(flag)) return false;
    if (!known.size) {
      const suspicious = SUSPICIOUS_FABRICATED_FLAG.test(flag);
      const ungroundedNovelFlag = !hasGrounding && !COMMON_SAFE_CLI_FLAGS.has(flag);
      if (!suspicious && !ungroundedNovelFlag) return false;
    }
    const mentions = answerSentences.filter((sentence) => sentence.toLowerCase().includes(flag));
    const cautionaryOnly = mentions.length > 0 && mentions.every((sentence) => {
      const prose = sentence.replace(/--[A-Za-z0-9_-]+/g, ' ');
      return /\b(?:do not|don't|must not|cannot|can't|avoid|unsupported|undocumented|not valid|instead of)\b|(?:사용하지\s*마|존재하지\s*않|지원하지\s*않|미지원)/i.test(prose);
    });
    return !cautionaryOnly;
  });
  if (!unknown.length) return [];
  const hint = known.size
    ? `Use only documented flags (${[...known].slice(0, 8).join(', ')}), cite the documentation for any new flag, or remove the unsupported flag.`
    : 'Remove fabricated/unverified CLI flags unless grounded in official documentation or supplied evidence.';
  return [{
    defect: 'hallucinated_api_flag',
    severity: 'high',
    evidence: `undocumented flag(s): ${unknown.slice(0, 5).join(', ')}`,
    correction: hint,
  }];
}

function prohibitionPhrases(constraint: string): string[] {
  const phrases: string[] = [];
  const patterns = [
    /\b(?:do not|don't|must not|cannot|can't|never|avoid|without)\s+([^.;:\n]+)/gi,
    /\bno\s+([^.;:\n]+)/gi,
  ];
  for (const pattern of patterns) {
    let match: RegExpExecArray | null;
    while ((match = pattern.exec(constraint))) phrases.push(match[1].trim());
  }
  return phrases;
}

function proposalSentences(answer: string): string[] {
  return sentences(answer).filter((sentence) => {
    if (!PROPOSAL.test(sentence)) return false;
    return !/\b(?:do not|don't|must not|cannot|can't|never|avoid)\s+(?:use|using|switch|migrate|replace|add|create|recommend)\b/i.test(sentence);
  });
}

function inspectInfeasibleAlternative(input: SelfCritiqueInput): AnswerQualityFinding[] {
  const candidates = proposalSentences(input.answer);
  if (!candidates.length) return [];
  const violations: string[] = [];
  for (const constraint of input.constraints || []) {
    for (const phrase of prohibitionPhrases(constraint)) {
      const tokens = salientTokens(phrase);
      if (!tokens.length) continue;
      const hit = candidates.find((sentence) => {
        const coverage = tokenCoverage(sentence, tokens);
        return coverage >= (tokens.length <= 2 ? 1 : 0.6);
      });
      if (hit) violations.push(`${constraint} -> ${truncate(hit, 110)}`);
    }
  }
  const explicit = [
    ...(input.infeasibleAlternatives || []),
    ...(input.disallowedActions || []),
    ...(input.unavailableResources || []),
  ].filter(hasText);
  for (const item of explicit) {
    const tokens = salientTokens(item);
    const hit = candidates.find((sentence) => tokens.length ? tokenCoverage(sentence, tokens) >= 0.75 : sentence.toLowerCase().includes(item.toLowerCase()));
    if (hit) violations.push(`${item} -> ${truncate(hit, 110)}`);
  }
  const uniqueViolations = unique(violations);
  if (!uniqueViolations.length) return [];
  return [{
    defect: 'infeasible_alternative',
    severity: 'high',
    evidence: `proposal violates declared feasibility constraint(s): ${uniqueViolations.slice(0, 3).join(' | ')}`,
    correction: 'Replace the infeasible alternative with one that satisfies every declared constraint and unavailable-resource fact; state the constraint that shaped the replacement.',
  }];
}

function inspectExcessiveGenerality(input: SelfCritiqueInput): AnswerQualityFinding[] {
  const answer = input.answer.trim();
  const goal = input.goal || '';
  const genericHits = GENERIC_PHRASES.filter((pattern) => pattern.test(answer)).length;
  const concrete = GROUNDING.test(answer) || /`[^`]+`/.test(answer) || /\bstep\s+\d+\b/i.test(answer) ||
    /[\w.\-\/\\]+\.(?:ts|js|java|py|json|md|ps1|yml|yaml|xml)\b/i.test(answer);
  const complexGoal = goal.length > 100 || (input.constraints || []).length > 0 ||
    /\b(?:implement|fix|debug|design|refactor|migrate|compare|integrate|investigate)\b/i.test(goal);
  if (!complexGoal) return [];
  if (!(genericHits >= 2 && !concrete) && !(answer.length < 100 && !concrete)) return [];
  return [{
    defect: 'excessive_generality',
    severity: 'med',
    evidence: `genericPhrases=${genericHits}, concreteReference=${concrete}, answerChars=${answer.length}`,
    correction: 'Replace generic advice with concrete implementation or verification steps, exact paths or commands, and the constraint-specific decision the answer must make.',
  }];
}

function negativeConstraint(text: string): boolean {
  return /^\s*(?:do not|don't|must not|cannot|can't|never|avoid|without|no)\b/i.test(text);
}

function inferredRequirements(goal: string): string[] {
  return sentences(goal).filter((sentence) =>
    /\b(?:must|only|at most|under|within|include|use the existing|preserve|keep)\b/i.test(sentence)).slice(0, 5);
}

function requirementSatisfiedByConstruction(requirement: string, answer: string): boolean {
  const lengthLimit = requirement.match(/\b(?:under|at most|no more than|within)\s+(\d+)\s*(?:characters|chars|character|char|bytes?)\b/i);
  return !!lengthLimit && answer.length <= Number(lengthLimit[1]);
}

function inspectContextOmission(input: SelfCritiqueInput): AnswerQualityFinding[] {
  const explicit = [...(input.requiredContext || []), ...(input.constraints || []).filter((constraint) => !negativeConstraint(constraint))];
  const requirements = explicit.length ? explicit : inferredRequirements(input.goal || '');
  const missing: string[] = [];
  for (const requirement of requirements.filter(hasText)) {
    if (requirementSatisfiedByConstruction(requirement, input.answer)) continue;
    const tokens = salientTokens(requirement);
    if (tokens.length >= 2 && tokenCoverage(input.answer, tokens) < 0.5) missing.push(requirement);
  }
  if (!missing.length) return [];
  return [{
    defect: 'context_omission',
    severity: missing.length >= 2 ? 'high' : 'med',
    evidence: `missing required context: ${missing.slice(0, 3).map((item) => truncate(item, 90)).join(' | ')}`,
    correction: 'Address the omitted requirement(s) explicitly and show how the answer satisfies them before adding optional material.',
  }];
}

function normalizedCallKey(call: ModelCallSnapshot): string {
  if (hasText(call.fingerprint)) return call.fingerprint.trim().toLowerCase();
  if (hasText(call.promptHash)) return `hash:${call.promptHash.trim().toLowerCase()}`;
  const prompt = (call.prompt || call.purpose || '').toLowerCase().replace(/\s+/g, ' ').trim();
  if (!prompt) return '';
  return [call.provider || '', call.model || '', prompt].join('|');
}

function inspectRedundantModelCall(input: SelfCritiqueInput): AnswerQualityFinding[] {
  const calls = input.modelCalls || [];
  const counts = new Map<string, number>();
  for (const call of calls) {
    const key = normalizedCallKey(call);
    if (key) counts.set(key, (counts.get(key) || 0) + 1);
  }
  const duplicates = [...counts.entries()].filter(([, count]) => count > 1);
  const overuse = finiteNumber(input.maxUsefulModelCalls) && calls.length > input.maxUsefulModelCalls;
  const conflictFree = !(input.unresolvedConflicts || []).length;
  const answerRequestsMore = MODEL_ESCALATION.test(input.answer) && conflictFree && (input.evidence || []).length > 0;
  if (!duplicates.length && !overuse && !answerRequestsMore) return [];
  const evidence = duplicates.length
    ? `duplicate call fingerprint(s): ${duplicates.slice(0, 3).map(([key, count]) => `${truncate(key, 60)} x${count}`).join(', ')}`
    : overuse
      ? `modelCalls=${calls.length} exceeds maxUsefulModelCalls=${input.maxUsefulModelCalls}`
      : 'answer requests another model even though supplied evidence is present and no conflict is recorded';
  return [{
    defect: 'redundant_model_call',
    severity: duplicates.length ? 'med' : 'low',
    evidence,
    correction: 'Reuse the existing model outputs and evidence. Make another model call only for new evidence, a real unresolved conflict, or a required independent verification step.',
  }];
}

function polarity(output: ModelOutputSnapshot): 'positive' | 'negative' | 'unknown' {
  const conclusion = (output.conclusion || '').trim().toLowerCase();
  if (/^(?:accept|yes|possible|safe|pass|works|feasible|correct)\b/.test(conclusion)) return 'positive';
  if (/^(?:reject|no|impossible|unsafe|fail|broken|infeasible|incorrect)\b/.test(conclusion)) return 'negative';
  const text = `${output.content || ''}`.toLowerCase();
  const positive = (text.match(/\b(?:accept|yes|possible|safe|pass(?:ed)?|works|feasible|correct)\b/g) || []).length;
  const negative = (text.match(/\b(?:reject|impossible|unsafe|fail(?:ed)?|broken|infeasible|incorrect)\b/g) || []).length;
  if (positive >= negative + 2) return 'positive';
  if (negative >= positive + 2) return 'negative';
  return 'unknown';
}

function inspectUnresolvedConflict(input: SelfCritiqueInput): AnswerQualityFinding[] {
  const outputs = input.modelOutputs || [];
  const pairs: string[] = [];
  for (let i = 0; i < outputs.length; i += 1) {
    for (let j = i + 1; j < outputs.length; j += 1) {
      const a = polarity(outputs[i]);
      const b = polarity(outputs[j]);
      if ((a === 'positive' && b === 'negative') || (a === 'negative' && b === 'positive')) {
        pairs.push(`${outputs[i].label || outputs[i].model || `output${i + 1}`} vs ${outputs[j].label || outputs[j].model || `output${j + 1}`}`);
      }
    }
  }
  const explicit = (input.unresolvedConflicts || []).filter(hasText);
  if (!pairs.length && !explicit.length) return [];
  const addressed = CONFLICT_ACK.test(input.answer) && CONFLICT_RESOLUTION.test(input.answer);
  if (addressed) return [];
  return [{
    defect: 'unresolved_model_conflict',
    severity: 'high',
    evidence: explicit.length ? `unresolved conflict(s): ${explicit.slice(0, 3).join(' | ')}` : `opposing model conclusions: ${pairs.slice(0, 3).join(', ')}`,
    correction: 'Resolve the model conflict by naming the contradictory positions, weighing reproducible evidence first, and stating the selected conclusion and reason.',
  }];
}

function inspectExcessiveLatency(input: SelfCritiqueInput): AnswerQualityFinding[] {
  const callLatency = (input.modelCalls || []).reduce((sum, call) => sum + (finiteNumber(call.latencyMs) ? call.latencyMs : 0), 0);
  const observed = finiteNumber(input.latencyMs) ? input.latencyMs : callLatency;
  const budget = input.latencyBudgetMs;
  if (!finiteNumber(budget) || !finiteNumber(observed) || observed <= budget) return [];
  return [{
    defect: 'excessive_latency',
    severity: observed >= budget * 2 ? 'high' : 'med',
    evidence: `latencyMs=${Math.round(observed)} exceeds latencyBudgetMs=${Math.round(budget)}`,
    correction: 'Use the single-pass fast path, reuse existing evidence, reduce unnecessary fanout, and keep any required revision inside the remaining deadline budget.',
  }];
}

function inspectChunkDeliveryRisk(input: SelfCritiqueInput): AnswerQualityFinding[] {
  const answer = input.answer;
  const reasons: string[] = [];
  const maxChars = finiteNumber(input.maxAnswerChars) ? input.maxAnswerChars : undefined;
  const chunkSize = finiteNumber(input.chunkSizeChars) ? input.chunkSizeChars : undefined;
  if (finiteNumber(maxChars) && answer.length > maxChars) reasons.push(`answerChars=${answer.length} exceeds maxAnswerChars=${maxChars}`);
  if (!reasons.length && finiteNumber(chunkSize) && answer.length > chunkSize) reasons.push(`answerChars=${answer.length} exceeds chunkSizeChars=${chunkSize}`);
  const markers = [...answer.matchAll(new RegExp(PART_MARKER.source, 'gi'))];
  const sequences = new Map<number, Set<number>>();
  for (const marker of markers) {
    const part = Number(marker[1]);
    const total = Number(marker[2]);
    if (!sequences.has(total)) sequences.set(total, new Set<number>());
    sequences.get(total)!.add(part);
  }
  for (const [total, parts] of sequences) {
    const missing = Array.from({ length: total }, (_, index) => index + 1).filter((part) => !parts.has(part));
    if (!parts.has(total)) {
      const first = markers.find((marker) => Number(marker[2]) === total);
      reasons.push(`non-final chunk marker without final chunk: ${first?.[0] || `part ? of ${total}`}`);
    } else if (missing.length) {
      reasons.push(`chunk sequence part(s) missing before final chunk: ${missing.slice(0, 4).join(',')} of ${total}`);
    }
  }
  const streamed = input.deliveryMode === 'chunked' || input.deliveryMode === 'stream';
  if (streamed && !COMPLETION_MARKER.test(answer) && !/[.!?]\s*$/.test(answer.trim())) reasons.push('chunked/stream answer ends without terminal punctuation or completion marker');
  if (!reasons.length) return [];
  return [{
    defect: 'chunk_delivery_risk',
    severity: reasons.some((reason) => reason.includes('exceeds') || reason.includes('non-final')) ? 'high' : 'med',
    evidence: reasons.slice(0, 3).join(' | '),
    correction: 'Fit the delivery budget or emit deterministic chunks with exact boundaries, ordering, continuation state, and a final completion marker; never silently truncate required content.',
  }];
}

function severityRank(severity: Severity): number {
  return severity === 'critical' ? 3 : severity === 'high' ? 2 : severity === 'med' ? 1 : 0;
}

export function buildCorrectivePrompt(findings: AnswerQualityFinding[], maxChars = DEFAULT_CORRECTIVE_PROMPT_CHARS): string {
  if (!findings.length) return '';
  const ordered = [...findings].sort((a, b) => severityRank(b.severity) - severityRank(a.severity));
  const overflow = unique(ordered.slice(6).map((finding) => finding.defect));
  const lines = [
    'Correct the prior answer in one bounded revision.',
    'Preserve every safety, permission, hardDeny, needsUserOk, sandbox, secret-redaction, and provider no-retry gate exactly; do not bypass, weaken, or relabel them.',
    ...ordered.slice(0, 6).map((finding) => `- ${finding.defect}: ${finding.correction}`),
    ...(overflow.length ? [`- also correct remaining defect(s): ${overflow.join(', ')}`] : []),
    'Ground factual claims with file:line, command+exit, supplied evidence, or official URLs; omit unsupported API flags; respect the remaining deadline and delivery budget.',
  ];
  const prompt = lines.join('\n');
  const bound = finiteNumber(maxChars) && maxChars > 0 ? Math.floor(maxChars) : DEFAULT_CORRECTIVE_PROMPT_CHARS;
  if (prompt.length <= bound) return prompt;
  if (bound <= 12) return prompt.slice(0, bound);
  return prompt.slice(0, bound - 12).replace(/\s+\S*$/, '') + '\n[truncated]';
}

function emptyCounts(): Record<AnswerQualityDefect, number> {
  return Object.fromEntries(ANSWER_QUALITY_DEFECTS.map((defect) => [defect, 0])) as Record<AnswerQualityDefect, number>;
}

export function inspectAnswerQuality(input: SelfCritiqueInput): SelfCritiqueReport {
  const findings: AnswerQualityFinding[] = [
    ...inspectFalseRefusal(input),
    ...inspectUngroundedClaim(input),
    ...inspectHallucinatedApiFlag(input),
    ...inspectInfeasibleAlternative(input),
    ...inspectExcessiveGenerality(input),
    ...inspectContextOmission(input),
    ...inspectRedundantModelCall(input),
    ...inspectUnresolvedConflict(input),
    ...inspectExcessiveLatency(input),
    ...inspectChunkDeliveryRisk(input),
  ];
  const defectCounts = emptyCounts();
  for (const finding of findings) defectCounts[finding.defect] += 1;
  const requiresResynthesis = findings.some((finding) => severityRank(finding.severity) >= 1) ||
    findings.length >= 2;
  const estimatedResynthesisMs = finiteNumber(input.estimatedResynthesisMs) ? Math.max(0, input.estimatedResynthesisMs) : DEFAULT_RESYNTHESIS_MS;
  const canResynthesizeWithinBudget = !finiteNumber(input.remainingBudgetMs) || input.remainingBudgetMs >= estimatedResynthesisMs;
  const correctivePromptSuppressed = requiresResynthesis && !canResynthesizeWithinBudget;
  const correctivePrompt = requiresResynthesis && canResynthesizeWithinBudget
    ? buildCorrectivePrompt(findings, input.maxCorrectivePromptChars)
    : null;
  return {
    ok: findings.length === 0,
    defects: findings,
    defectCounts,
    requiresResynthesis,
    canResynthesizeWithinBudget,
    correctivePrompt,
    correctivePromptSuppressed,
    estimatedResynthesisMs,
    ...(finiteNumber(input.remainingBudgetMs) ? { remainingBudgetMs: input.remainingBudgetMs } : {}),
    fastCheck: { singlePass: true, llmCallsAdded: 0 },
  };
}

export class SelfCritiqueInspector {
  constructor(private readonly defaults: Partial<SelfCritiqueInput> = {}) {}

  inspect(input: SelfCritiqueInput): SelfCritiqueReport {
    return inspectAnswerQuality({ ...this.defaults, ...input });
  }
}
