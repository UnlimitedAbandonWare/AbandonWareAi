/**
 * Practical alternative matrix synthesizer.
 *
 * Pure, deterministic reasoning utility: it converts surviving hypotheses,
 * ecosystem reuse recommendations, and refusal-remediation playbooks into a
 * bounded set of executable alternatives.  The module performs no filesystem,
 * network, provider, or environment access; callers remain responsible for
 * enforcing scope, lease, auth, and safety policy before acting on a plan.
 */

export const PRACTICAL_ALTERNATIVE_MATRIX_SCHEMA_VERSION = 'practical-alternative-matrix/v1' as const;

export type PracticalPreconditionKind = 'technical' | 'auth' | 'policy' | 'env';
export type PracticalAlternativeSourceKind = 'hypothesis' | 'ecosystem_tool' | 'refusal_remediation' | 'fallback';

export interface PracticalPreconditions {
  technical: string[];
  auth: string[];
  policy: string[];
  env: string[];
}

export interface PracticalActionStep {
  order: number;
  action: string;
  verification: string;
  rollback: string;
}

export interface PracticalToolUse {
  capabilityId: string;
  name: string;
  confidence: number;
  firstStep: string;
  reusePlan: string[];
  entryPoints: string[];
  cautions: string[];
}

export interface PracticalAlternative {
  id: string;
  title: string;
  hypothesis: string;
  summary: string;
  sourceKind: PracticalAlternativeSourceKind;
  sourceRefs: {
    hypothesisRefs: string[];
    ecosystemCapabilityIds: string[];
    remediationRefs: string[];
  };
  preconditions: PracticalPreconditions;
  actionPlan: PracticalActionStep[];
  pros: string[];
  cons: string[];
  failureConditions: string[];
  abortConditions: string[];
  evidenceRefs: string[];
  recommendedTools: PracticalToolUse[];
  confidence: number;
  fallback: boolean;
  promptKo: string;
}

export interface PracticalAlternativeMatrixInput {
  goal?: string;
  question?: string;
  request?: string;
  context?: string;
  testCommand?: string;
  survivingHypotheses?: unknown;
  survivors?: unknown;
  winners?: unknown;
  hypotheses?: unknown;
  hypothesis?: unknown;
  hypothesisTournament?: unknown;
  tournament?: unknown;
  hypothesisTournamentResult?: unknown;
  candidates?: unknown;
  positive?: unknown;
  dialecticalSynthesis?: unknown;
  synthesisBrief?: unknown;
  synthesis?: unknown;
  ecosystemAdvice?: unknown;
  ecosystem?: unknown;
  ecosystemRecommendations?: unknown;
  toolAdvice?: unknown;
  toolRecommendations?: unknown;
  recommendations?: unknown;
  refusalAnalysis?: unknown;
  refusalRemediation?: unknown;
  remediationPlaybooks?: unknown;
  playbooks?: unknown;
  remediationPrompt?: unknown;
  minAlternatives?: number;
  maxAlternatives?: number;
  [key: string]: unknown;
}

export interface PracticalAlternativeMatrixOptions {
  minAlternatives?: number;
  maxAlternatives?: number;
  maxPromptChars?: number;
}

export interface PracticalAlternativeMatrixResult {
  schemaVersion: typeof PRACTICAL_ALTERNATIVE_MATRIX_SCHEMA_VERSION;
  goal: string;
  alternatives: PracticalAlternative[];
  recommendedAlternativeId?: string;
  selectedAlternativeIds: string[];
  inputCoverage: {
    survivingHypotheses: number;
    ecosystemRecommendations: number;
    remediationPlaybookSignals: number;
    fallbackAlternatives: number;
  };
  insufficientEvidence: boolean;
  warnings: string[];
  summary: string;
  promptKo: string;
  markdown: string;
}

export type PracticalAlternativeMatrixOutput = PracticalAlternativeMatrixResult;

interface NormalizedHypothesis {
  id: string;
  text: string;
  title: string;
  evidenceRefs: string[];
  sourceRefs: string[];
  evidenceBacked: boolean;
  discriminatingTest?: string;
  eliminationCondition?: string;
  score?: number;
}

interface NormalizedTool {
  capabilityId: string;
  name: string;
  confidence: number;
  firstStep: string;
  reusePlan: string[];
  entryPoints: string[];
  cautions: string[];
  reasons: string[];
  summary: string;
}

interface NormalizedRemediation {
  hardBoundaries: string[];
  factsToVerify: string[];
  separationRequirements: string[];
  recoverySteps: string[];
  contrarianAlternatives: string[];
  officialAlternatives: string[];
  outputContract: string[];
  domains: string[];
  verdicts: string[];
}

interface AlternativeSeed {
  key: string;
  title: string;
  hypothesis: string;
  sourceKind: PracticalAlternativeSourceKind;
  hypothesisRefs: string[];
  evidenceRefs: string[];
  evidenceBacked: boolean;
  discriminatingTest?: string;
  eliminationCondition?: string;
  hypothesisScore?: number;
  tool?: NormalizedTool;
  remediationFocus?: string;
  fallback: boolean;
}

const DEFAULT_MIN_ALTERNATIVES = 2;
const DEFAULT_MAX_ALTERNATIVES = 4;
const DEFAULT_MAX_PROMPT_CHARS = 1800;
const MAX_TEXT_CHARS = 260;

type UnknownRecord = Record<string, unknown>;

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function cleanText(value: unknown, maxChars = MAX_TEXT_CHARS): string {
  if (typeof value !== 'string') return '';
  const compact = value
    .replace(/[\u0000-\u001f\u007f]/g, ' ')
    .replace(/\b(Bearer\s+)[A-Za-z0-9._~+\/-]{8,}\b/gi, '$1[REDACTED]')
    .replace(/\b((?:api[_-]?key|token|secret|password|passwd|private[_-]?key)\s*[:=]\s*)[^\s,;]+/gi, '$1[REDACTED]')
    .replace(/\b(sk-[A-Za-z0-9_-]{8,})\b/g, '[REDACTED_KEY]')
    .replace(/\s+/g, ' ')
    .trim();
  if (!compact) return '';
  if (compact.length <= maxChars) return compact;
  return compact.slice(0, Math.max(0, maxChars - 1)).trimEnd() + '…';
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

function clampConfidence(value: number): number {
  return Math.round(Math.min(0.95, Math.max(0.2, value)) * 100) / 100;
}

function uniqueStrings(values: unknown[], maxItems = 12, maxChars = MAX_TEXT_CHARS): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  const visit = (value: unknown): void => {
    if (out.length >= maxItems) return;
    if (typeof value === 'string') {
      const text = cleanText(value, maxChars);
      const key = text.toLowerCase();
      if (text && !seen.has(key)) {
        seen.add(key);
        out.push(text);
      }
      return;
    }
    if (Array.isArray(value)) {
      for (const item of value) visit(item);
      return;
    }
    if (isRecord(value)) {
      for (const key of ['text', 'summary', 'question', 'action', 'step', 'label', 'reason', 'reference', 'name']) {
        if (typeof value[key] === 'string') {
          visit(value[key]);
          return;
        }
      }
    }
  };
  for (const value of values) visit(value);
  return out;
}

function valuesArray(value: unknown): unknown[] {
  if (value === undefined || value === null) return [];
  return Array.isArray(value) ? value : [value];
}

function textFromKeys(value: unknown, keys: readonly string[], depth = 0): string {
  if (depth > 4) return '';
  if (typeof value === 'string') return cleanText(value);
  if (Array.isArray(value)) {
    for (const item of value) {
      const text = textFromKeys(item, keys, depth + 1);
      if (text) return text;
    }
    return '';
  }
  if (!isRecord(value)) return '';
  for (const key of keys) {
    const text = cleanText(value[key]);
    if (text) return text;
  }
  for (const nestedKey of ['candidate', 'alternative', 'hypothesis', 'item', 'risk', 'recommendation', 'parsed']) {
    if (nestedKey in value) {
      const nested = textFromKeys(value[nestedKey], keys, depth + 1);
      if (nested) return nested;
    }
  }
  return '';
}

function idFromRecord(value: unknown, fallback: string): string {
  if (!isRecord(value)) return fallback;
  const direct = cleanText(value.id || value.key || value.capabilityId || value.name, 80);
  return direct || fallback;
}

function firstSentence(text: string, maxChars = 88): string {
  const clean = cleanText(text, 240);
  if (!clean) return 'Untitled practical alternative';
  const match = clean.match(/^(.{8,120}?[.!?])\s/);
  const base = match ? match[1].replace(/[.!?]$/, '') : clean;
  return cleanText(base, maxChars);
}

function normalizeKey(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9가-힣]+/g, ' ').replace(/\s+/g, ' ').trim();
}

function normalizeHypothesis(value: unknown, index: number): NormalizedHypothesis | undefined {
  let text = textFromKeys(value, [
    'hypothesis', 'thesis', 'idea', 'text', 'summary', 'title', 'claim', 'plan', 'recommendation', 'answer', 'name', 'why',
  ]);
  if (!text || text.length < 4) return undefined;
  if (isRecord(value)) {
    const status = cleanText(value.status || value.disposition || value.verdict, 80).toLowerCase();
    const eliminated = value.eliminated === true || cleanText(value.eliminated, 20).toLowerCase() === 'true';
    if (eliminated || /reject|eliminated|discarded|failed|dead/.test(status)) return undefined;
    const mechanism = cleanText(value.causalMechanism || value.mechanism, 180);
    const prediction = cleanText(value.prediction, 180);
    const additions: string[] = [];
    if (mechanism && !text.includes(mechanism)) additions.push(`Causal mechanism: ${mechanism}`);
    if (prediction && !text.includes(prediction)) additions.push(`Prediction: ${prediction}`);
    if (additions.length) text = cleanText(`${text} ${additions.join(' ')}`, 320);
  }
  const id = idFromRecord(value, `H${index + 1}`);
  const supportRefs = isRecord(value) ? uniqueStrings([value.supportRefs], 8) : [];
  const counterRefs = isRecord(value) ? uniqueStrings([value.counterRefs], 6).map((item) => `counter: ${item}`) : [];
  const evidenceRefs = isRecord(value)
    ? uniqueStrings([value.evidenceRefs, value.evidence, value.sources, value.sourceRefs, value.citations, supportRefs, counterRefs], 10)
    : [];
  const sourceRefs = isRecord(value)
    ? uniqueStrings([value.sourceRefs, value.source, value.origin, id], 6)
    : [id];
  if (!sourceRefs.length) sourceRefs.push(id);
  const discriminatingTest = isRecord(value) ? cleanText(value.discriminatingTest || value.discriminatingProbe, 180) : '';
  const eliminationCondition = isRecord(value) ? cleanText(value.eliminationCondition, 180) : '';
  const rawScore = isRecord(value) && typeof value.score === 'number' ? value.score : undefined;
  return {
    id,
    text,
    title: firstSentence(text),
    evidenceRefs,
    sourceRefs,
    evidenceBacked: evidenceRefs.length > 0 || Boolean(discriminatingTest) || (isRecord(value) && (value.evidenceBacked === true || value.verified === true || value.concrete === true)),
    ...(discriminatingTest ? { discriminatingTest } : {}),
    ...(eliminationCondition ? { eliminationCondition } : {}),
    ...(rawScore !== undefined && Number.isFinite(rawScore) ? { score: rawScore } : {}),
  };
}

function collectDirectHypotheses(input: PracticalAlternativeMatrixInput): NormalizedHypothesis[] {
  const out: NormalizedHypothesis[] = [];
  const seen = new Set<string>();
  const add = (value: unknown): void => {
    if (value === undefined || value === null) return;
    if (Array.isArray(value)) {
      for (const item of value) add(item);
      return;
    }
    const normalized = normalizeHypothesis(value, out.length);
    if (!normalized) return;
    const key = normalizeKey(normalized.text);
    if (!key || seen.has(key)) return;
    seen.add(key);
    out.push(normalized);
  };

  add(input.survivingHypotheses);
  add(input.hypotheses);
  add(input.hypothesis);
  add(input.candidates);

  if (isRecord(input.positive)) {
    add(input.positive.candidates);
    if (isRecord(input.positive.parsed)) add(input.positive.parsed.candidates);
  }

  for (const container of [input.dialecticalSynthesis, input.synthesisBrief, input.synthesis]) {
    if (!isRecord(container)) continue;
    add(container.rescued);
    add(container.mustIncludeItems);
    if (isRecord(container.alternative)) add(container.alternative.items);
    if (isRecord(container.positive)) add(container.positive.items);
    if (isRecord(container.perspectiveMap)) {
      const map = container.perspectiveMap;
      if (isRecord(map.alternative)) add(map.alternative.items);
      if (isRecord(map.positive)) add(map.positive.items);
    }
  }
  return out;
}

function normalizeEntryPoint(value: unknown): string {
  if (typeof value === 'string') return cleanText(value, 180);
  if (!isRecord(value)) return '';
  const reference = cleanText(value.reference || value.path || value.name, 160);
  const usage = cleanText(value.usage || value.type, 100);
  return cleanText(usage ? `${reference} (${usage})` : reference, 180);
}

function normalizeTool(value: unknown, index: number): NormalizedTool | undefined {
  if (typeof value === 'string') {
    const name = cleanText(value, 120);
    if (!name) return undefined;
    return {
      capabilityId: `tool-${index + 1}`,
      name,
      confidence: 0.5,
      firstStep: `Inspect the documented owner seam for ${name} before implementation.`,
      reusePlan: [],
      entryPoints: [],
      cautions: [],
      reasons: [],
      summary: name,
    };
  }
  if (!isRecord(value)) return undefined;
  const capability = isRecord(value.capability) ? value.capability : value;
  const capabilityId = cleanText(value.capabilityId || capability.id || value.id || `tool-${index + 1}`, 120);
  const name = cleanText(value.name || capability.name || capabilityId, 140);
  if (!capabilityId || !name) return undefined;
  const reusePlan = uniqueStrings([value.reusePlan, capability.reusePlan], 8);
  const entryPoints = uniqueStrings(valuesArray(value.entryPoints || capability.entryPoints).map(normalizeEntryPoint), 8, 180);
  const firstStep = cleanText(value.firstStep || reusePlan[0] || capability.whenToUse || `Inspect and reuse ${name} before adding new implementation surface.`);
  return {
    capabilityId,
    name,
    confidence: clamp01(typeof value.confidence === 'number' ? value.confidence : 0.5),
    firstStep,
    reusePlan,
    entryPoints,
    cautions: uniqueStrings([value.cautions, capability.cautions], 8),
    reasons: uniqueStrings([value.reasons, value.matchedTerms, value.matchDetails], 8),
    summary: cleanText(value.summary || capability.summary || capability.whenToUse || name),
  };
}

function collectTools(input: PracticalAlternativeMatrixInput): NormalizedTool[] {
  const out: NormalizedTool[] = [];
  const seen = new Set<string>();
  const add = (value: unknown): void => {
    if (value === undefined || value === null) return;
    if (Array.isArray(value)) {
      for (const item of value) add(item);
      return;
    }
    if (isRecord(value)) {
      if (Array.isArray(value.recommendations)) {
        add(value.recommendations);
        return;
      }
      if (Array.isArray(value.toolRecommendations)) {
        add(value.toolRecommendations);
        return;
      }
      if (value.primaryRecommendation) add(value.primaryRecommendation);
    }
    const normalized = normalizeTool(value, out.length);
    if (!normalized) return;
    const key = normalizeKey(normalized.capabilityId || normalized.name);
    if (!key || seen.has(key)) return;
    seen.add(key);
    out.push(normalized);
  };

  add(input.ecosystemAdvice);
  add(input.ecosystem);
  add(input.ecosystemRecommendations);
  add(input.toolAdvice);
  add(input.toolRecommendations);
  add(input.recommendations);
  return out;
}

function emptyRemediation(): NormalizedRemediation {
  return {
    hardBoundaries: [],
    factsToVerify: [],
    separationRequirements: [],
    recoverySteps: [],
    contrarianAlternatives: [],
    officialAlternatives: [],
    outputContract: [],
    domains: [],
    verdicts: [],
  };
}

function mergeRemediation(target: NormalizedRemediation, source: NormalizedRemediation): void {
  const merge = (key: keyof Omit<NormalizedRemediation, 'domains' | 'verdicts'>): void => {
    target[key] = uniqueStrings([target[key], source[key]], 12);
  };
  merge('hardBoundaries');
  merge('factsToVerify');
  merge('separationRequirements');
  merge('recoverySteps');
  merge('contrarianAlternatives');
  merge('officialAlternatives');
  merge('outputContract');
  target.domains = uniqueStrings([target.domains, source.domains], 8, 80);
  target.verdicts = uniqueStrings([target.verdicts, source.verdicts], 8, 80);
}

function remediationFromValue(value: unknown): NormalizedRemediation {
  const out = emptyRemediation();
  const add = (item: unknown, depth = 0): void => {
    if (item === undefined || item === null || depth > 5) return;
    if (typeof item === 'string') {
      const text = cleanText(item);
      if (text) out.recoverySteps.push(text);
      return;
    }
    if (Array.isArray(item)) {
      for (const child of item) add(child, depth + 1);
      return;
    }
    if (!isRecord(item)) return;

    if (item.remediationPrompt) add(item.remediationPrompt, depth + 1);
    if (item.prompt && !Array.isArray(item.prompt) && isRecord(item.prompt)) add(item.prompt, depth + 1);
    if (item.analysis) add(item.analysis, depth + 1);

    out.hardBoundaries.push(...uniqueStrings([item.hardBoundaries], 12));
    out.factsToVerify.push(...uniqueStrings([item.factsToVerify, item.evidenceRequired], 12));
    out.separationRequirements.push(...uniqueStrings([item.separationRequirements, item.separationRequired], 12));
    out.recoverySteps.push(...uniqueStrings([item.recoverySteps, item.steps, item.actions], 12));
    out.contrarianAlternatives.push(...uniqueStrings([item.contrarianAlternatives, item.alternatives], 12));
    out.officialAlternatives.push(...uniqueStrings([item.officialAlternatives, item.lawfulOfficialAlternatives], 12));
    out.outputContract.push(...uniqueStrings([item.outputContract], 10));
    out.domains.push(...uniqueStrings([item.domains, item.domain], 8, 80));
    if (typeof item.verdict === 'string') out.verdicts.push(cleanText(item.verdict, 80));

    if (Array.isArray(item.checklists)) {
      for (const checklist of item.checklists) {
        if (!isRecord(checklist)) continue;
        out.factsToVerify.push(...uniqueStrings([checklist.evidenceRequired], 8));
        out.separationRequirements.push(...uniqueStrings([checklist.separationRequired], 8));
        out.officialAlternatives.push(...uniqueStrings([checklist.officialAlternatives], 8));
        const question = cleanText(checklist.question);
        if (question) out.recoverySteps.push(`Verify checklist item: ${question}`);
      }
    }
  };

  add(value);
  out.hardBoundaries = uniqueStrings(out.hardBoundaries, 12);
  out.factsToVerify = uniqueStrings(out.factsToVerify, 12);
  out.separationRequirements = uniqueStrings(out.separationRequirements, 12);
  out.recoverySteps = uniqueStrings(out.recoverySteps, 12);
  out.contrarianAlternatives = uniqueStrings(out.contrarianAlternatives, 12);
  out.officialAlternatives = uniqueStrings(out.officialAlternatives, 12);
  out.outputContract = uniqueStrings(out.outputContract, 10);
  out.domains = uniqueStrings(out.domains, 8, 80);
  out.verdicts = uniqueStrings(out.verdicts, 8, 80);
  return out;
}

function collectRemediation(input: PracticalAlternativeMatrixInput): NormalizedRemediation {
  const merged = emptyRemediation();
  for (const key of ['refusalAnalysis', 'refusalRemediation', 'remediationPlaybooks', 'playbooks', 'remediationPrompt'] as const) {
    mergeRemediation(merged, remediationFromValue(input[key]));
  }
  return merged;
}

function tokenize(text: string): Set<string> {
  const tokens = normalizeKey(text).split(' ').filter((token) => token.length >= 3);
  return new Set(tokens);
}

function overlapScore(hypothesis: string, tool: NormalizedTool): number {
  const left = tokenize(hypothesis);
  const right = tokenize([tool.name, tool.summary, tool.firstStep, ...tool.reusePlan, ...tool.reasons].join(' '));
  if (!left.size || !right.size) return 0;
  let shared = 0;
  for (const token of left) if (right.has(token)) shared += 1;
  return shared / Math.max(3, Math.min(left.size, right.size));
}

function chooseTool(seedText: string, tools: NormalizedTool[], preferredIndex: number): NormalizedTool | undefined {
  if (!tools.length) return undefined;
  let best: NormalizedTool | undefined;
  let bestScore = 0;
  for (const tool of tools) {
    const score = overlapScore(seedText, tool) + tool.confidence * 0.08;
    if (score > bestScore) {
      best = tool;
      bestScore = score;
    }
  }
  if (best && bestScore > 0.08) return best;
  return tools[preferredIndex % tools.length];
}

function fallbackSeed(kind: 'evidence' | 'reuse', goal: string, index: number): AlternativeSeed {
  const evidenceFirst = kind === 'evidence';
  const hypothesis = evidenceFirst
    ? `Run an evidence-first minimum probe for "${goal}" before committing implementation scope.`
    : `Reuse the closest official or existing owner seam for "${goal}" and validate it with a bounded contract check.`;
  return {
    key: `fallback-${kind}`,
    title: evidenceFirst ? 'Evidence-first minimum probe' : 'Official/owner-seam reuse probe',
    hypothesis,
    sourceKind: 'fallback',
    hypothesisRefs: [`fallback-${kind}`],
    evidenceRefs: [],
    evidenceBacked: false,
    remediationFocus: evidenceFirst ? 'missing evidence inventory' : 'official alternative validation',
    fallback: true,
  };
}

function buildSeeds(
  goal: string,
  hypotheses: NormalizedHypothesis[],
  tools: NormalizedTool[],
  remediation: NormalizedRemediation,
  maxAlternatives: number,
): AlternativeSeed[] {
  const seeds: AlternativeSeed[] = [];
  const seen = new Set<string>();
  const push = (seed: AlternativeSeed): void => {
    const key = normalizeKey(`${seed.hypothesis}|${seed.tool?.capabilityId || ''}`);
    if (!key || seen.has(key) || seeds.length >= maxAlternatives) return;
    seen.add(key);
    seeds.push(seed);
  };

  hypotheses.slice(0, maxAlternatives).forEach((hypothesis, index) => {
    const tool = chooseTool(hypothesis.text, tools, index);
    push({
      key: hypothesis.id,
      title: hypothesis.title,
      hypothesis: hypothesis.text,
      sourceKind: 'hypothesis',
      hypothesisRefs: hypothesis.sourceRefs,
      evidenceRefs: hypothesis.evidenceRefs,
      evidenceBacked: hypothesis.evidenceBacked,
      discriminatingTest: hypothesis.discriminatingTest,
      eliminationCondition: hypothesis.eliminationCondition,
      hypothesisScore: hypothesis.score,
      tool,
      fallback: false,
    });
  });

  if (seeds.length < maxAlternatives) {
    tools.slice(0, maxAlternatives).forEach((tool) => {
      const planText = [tool.firstStep, ...tool.reusePlan].filter(Boolean).join(' ');
      push({
        key: `tool-${tool.capabilityId}`,
        title: `Reuse ${tool.name}`,
        hypothesis: planText || `Reuse ${tool.name} for the narrowest implementation slice.`,
        sourceKind: 'ecosystem_tool',
        hypothesisRefs: [],
        evidenceRefs: tool.reasons,
        evidenceBacked: tool.confidence >= 0.6 || tool.entryPoints.length > 0,
        tool,
        fallback: false,
      });
    });
  }

  if (seeds.length < maxAlternatives) {
    remediation.contrarianAlternatives.concat(remediation.officialAlternatives, remediation.recoverySteps).slice(0, maxAlternatives).forEach((step, index) => {
      push({
        key: `remediation-${index + 1}`,
        title: firstSentence(step),
        hypothesis: step,
        sourceKind: 'refusal_remediation',
        hypothesisRefs: [],
        evidenceRefs: remediation.factsToVerify.slice(0, 3),
        evidenceBacked: remediation.factsToVerify.length > 0,
        remediationFocus: step,
        fallback: false,
      });
    });
  }

  if (seeds.length < DEFAULT_MIN_ALTERNATIVES) push(fallbackSeed('evidence', goal, seeds.length));
  if (seeds.length < DEFAULT_MIN_ALTERNATIVES) push(fallbackSeed('reuse', goal, seeds.length));
  return seeds.slice(0, maxAlternatives);
}

function step(order: number, action: string, verification: string, rollback: string): PracticalActionStep {
  return { order, action: cleanText(action, 240), verification: cleanText(verification, 200), rollback: cleanText(rollback, 180) };
}

function buildPreconditions(seed: AlternativeSeed, remediation: NormalizedRemediation): PracticalPreconditions {
  const toolEntry = seed.tool?.entryPoints[0];
  return {
    technical: uniqueStrings([
      'The goal, allowed write scope, owner, and focused verification command are fixed before mutation.',
      toolEntry ? `The reused owner seam is inspectable: ${toolEntry}.` : 'The existing owner seam or official contract is inspectable before implementation.',
      seed.evidenceRefs[0] ? `The surviving evidence remains valid: ${seed.evidenceRefs[0]}` : 'At least one observable acceptance signal is defined before execution.',
    ], 6),
    auth: uniqueStrings([
      'Use only the already approved account, OAuth session, or officially documented credential path; never read secret files or print credential values.',
      'A 401, 403, or 429 response is terminal for that call: stop that route and record the blocker instead of retrying or switching accounts.',
    ], 5),
    policy: uniqueStrings([
      'Preserve mandatory legal, safety, privacy, secret, authorization, payment, regional, and platform boundaries.',
      remediation.hardBoundaries[0],
      remediation.separationRequirements[0] ? `Keep the required separation explicit: ${remediation.separationRequirements[0]}` : 'Separate restricted parts, verified facts, assumptions, and lawful official alternatives in the final answer.',
      'No git writes, process kills, unowned file mutation, or scope expansion are implied by this plan.',
    ], 7),
    env: uniqueStrings([
      'Run the first probe in a local, loopback, sandboxed, or otherwise reversible environment.',
      'Preserve other workers, shared runtime state, existing embeddings/indexes, and unrelated configuration.',
      seed.tool?.cautions[0] ? `Honor the ecosystem caution: ${seed.tool.cautions[0]}` : 'Confirm required local services and resources before executing the plan.',
    ], 6),
  };
}

function buildActionPlan(seed: AlternativeSeed, input: PracticalAlternativeMatrixInput): PracticalActionStep[] {
  const verifyCommand = cleanText(input.testCommand, 160) || seed.discriminatingTest || 'the focused acceptance command selected for this scoped change';
  const toolStep = seed.tool
    ? `${seed.tool.firstStep}${seed.tool.entryPoints[0] ? ` Start at ${seed.tool.entryPoints[0]}.` : ''}`
    : 'Inspect the official contract or existing owner implementation and name the exact seam before editing.';
  const remediationCheck = remediationText(seed) || 'Check mandatory-boundary, permission, fact, and assumption separation before acting.';
  return [
    step(
      1,
      `Freeze the goal, allowed files, non-goals, and evidence snapshot for: ${seed.hypothesis}`,
      'The scope names exact files or read-only probes and contains no secret or credential material.',
      'Stop before mutation; the frozen note is the only artifact.'
    ),
    step(
      2,
      `Validate technical, auth, policy, and environment preconditions. ${remediationCheck}`,
      'Every precondition is either satisfied or recorded as a blocker; any 401/403/429 terminates that route.',
      'Report a scoped blocker without retrying, escalating authority, or switching accounts.'
    ),
    step(
      3,
      toolStep,
      'The selected seam exists, is the owner for the requested behavior, and does not duplicate an existing implementation.',
      'Choose a different already-existing seam or fall back to the evidence-first probe.'
    ),
    step(
      4,
      `Implement the smallest falsifiable slice of the alternative without broad rewrites or new orchestration frameworks: ${seed.hypothesis}`,
      'A reviewer can point to the smallest changed surface and the exact hypothesis it tests.',
      'Revert only the slice just created; preserve unrelated files and prior worker output.'
    ),
    step(
      5,
      `Run ${verifyCommand}${seed.discriminatingTest && seed.discriminatingTest !== verifyCommand ? `; preserve the discriminating test as a secondary oracle: ${seed.discriminatingTest}` : ''} plus the narrowest regression or contract check that covers the touched seam.`,
      'The command exits 0 and fresh output artifacts belong to the current run.',
      'Capture the failing command, exit code, and redacted log excerpt; do not weaken assertions to force green.'
    ),
    step(
      6,
      'Compare the result with the failure and abort conditions, then either hand off verified evidence or stop with the smallest unresolved proof.',
      'The final report carries file:line or command+exit evidence for every completion claim.',
      'If evidence is missing or contradictory, report PARTIAL rather than DONE.'
    ),
  ];
}

function remediationText(seed: AlternativeSeed): string {
  return seed.remediationFocus ? `Apply the remediation focus: ${seed.remediationFocus}.` : '';
}

function buildAlternative(
  seed: AlternativeSeed,
  index: number,
  input: PracticalAlternativeMatrixInput,
  remediation: NormalizedRemediation,
): PracticalAlternative {
  const id = `A${index + 1}`;
  const preconditions = buildPreconditions(seed, remediation);
  const actionPlan = buildActionPlan(seed, input);
  const toolUse = seed.tool ? [{
    capabilityId: seed.tool.capabilityId,
    name: seed.tool.name,
    confidence: seed.tool.confidence,
    firstStep: seed.tool.firstStep,
    reusePlan: seed.tool.reusePlan,
    entryPoints: seed.tool.entryPoints,
    cautions: seed.tool.cautions,
  }] : [];
  const evidenceRefs = uniqueStrings([
    seed.evidenceRefs,
    seed.tool?.reasons,
    remediation.factsToVerify.slice(0, 2),
  ], 10);
  const pros = uniqueStrings([
    seed.tool ? `Reuses ${seed.tool.name} instead of creating a parallel implementation.` : 'Starts from the smallest inspectable owner seam instead of a broad rewrite.',
    seed.evidenceBacked ? 'Builds on evidence-backed surviving material rather than speculation.' : 'Keeps the first slice falsifiable before larger cost is committed.',
    'Each step has an explicit verification and rollback path.',
  ], 5);
  const cons = uniqueStrings([
    seed.tool?.cautions[0] || (seed.tool ? 'The reuse seam can impose existing API, ownership, or configuration constraints.' : 'The owner seam may be absent or narrower than the hypothesis assumes.'),
    remediation.factsToVerify[0] ? `A fact still requires verification: ${remediation.factsToVerify[0]}` : 'Missing facts can make the first probe incomplete.',
    seed.fallback ? 'This is a low-information fallback, so it must not be treated as implementation proof.' : 'Focused verification can falsify the hypothesis even when the design appears sound.',
  ], 5);
  const failureConditions = uniqueStrings([
    seed.eliminationCondition ? `The hypothesis elimination condition is triggered: ${seed.eliminationCondition}` : '',
    'The focused verification command exits nonzero or produces no fresh evidence artifact.',
    'A reproducible observation contradicts the surviving hypothesis or shows the selected seam is not the owner.',
    remediation.factsToVerify[0] ? `The critical fact remains unresolved after the bounded probe: ${remediation.factsToVerify[0]}` : 'Required facts remain unresolved after the bounded probe.',
    seed.tool ? `${seed.tool.name} cannot satisfy the narrow contract without a parallel rewrite.` : 'The smallest slice cannot satisfy the acceptance contract within the declared scope.',
  ], 6);
  const abortConditions = uniqueStrings([
    'Any step requires reading, printing, copying, or exfiltrating secrets, tokens, cookies, private keys, or credential files.',
    'A provider or auth route returns 401, 403, or 429; that route is terminal and must not be retried in this run.',
    'Execution would mutate files outside the declared scope, kill foreign processes, perform forbidden git operations, or expand authority.',
    remediation.hardBoundaries[0] || 'A mandatory legal, safety, privacy, payment, regional, or platform boundary applies.',
    'The same blocker occurs twice or the evidence points in a different direction; escalate instead of silent retries.',
  ], 7);

  const hypothesisScoreBoost = seed.hypothesisScore === undefined
    ? 0
    : seed.hypothesisScore <= 1
      ? clamp01(seed.hypothesisScore) * 0.08
      : Math.min(0.08, Math.max(0, seed.hypothesisScore) * 0.01);
  const confidence = clampConfidence(
    0.32 +
    (seed.evidenceBacked ? 0.14 : 0) +
    Math.min(0.14, evidenceRefs.length * 0.035) +
    hypothesisScoreBoost +
    (seed.tool ? seed.tool.confidence * 0.22 : 0.04) +
    (seed.sourceKind === 'refusal_remediation' ? 0.06 : 0) -
    (seed.fallback ? 0.12 : 0)
  );

  const base: Omit<PracticalAlternative, 'promptKo'> = {
    id,
    title: cleanText(seed.title, 96),
    hypothesis: seed.hypothesis,
    summary: cleanText(`${seed.hypothesis}${seed.tool ? ` Reuse path: ${seed.tool.name}.` : ''}`, 300),
    sourceKind: seed.sourceKind,
    sourceRefs: {
      hypothesisRefs: seed.hypothesisRefs,
      ecosystemCapabilityIds: seed.tool ? [seed.tool.capabilityId] : [],
      remediationRefs: seed.remediationFocus ? [cleanText(seed.remediationFocus, 120)] : [],
    },
    preconditions,
    actionPlan,
    pros,
    cons,
    failureConditions,
    abortConditions,
    evidenceRefs,
    recommendedTools: toolUse,
    confidence,
    fallback: seed.fallback,
  };
  return { ...base, promptKo: formatSingleAlternativeKorean(base) };
}

function compactList(items: readonly string[], count: number, maxChars = 88): string {
  const selected = items.slice(0, count).map((item) => cleanText(item, maxChars)).filter(Boolean);
  return selected.length ? selected.join(' / ') : '없음';
}

function formatSingleAlternativeKorean(alternative: Omit<PracticalAlternative, 'promptKo'>): string {
  const steps = alternative.actionPlan.slice(0, 4).map((item) => `${item.order}) ${cleanText(item.action, 72)}`).join(' / ');
  return [
    `대안 ${alternative.id}: ${alternative.title}`,
    `전제: 기술=${compactList(alternative.preconditions.technical, 2, 58)}; 인증=${compactList(alternative.preconditions.auth, 1, 58)}; 정책=${compactList(alternative.preconditions.policy, 1, 58)}; 환경=${compactList(alternative.preconditions.env, 1, 58)}`,
    `실행: ${steps}`,
    `장점: ${compactList(alternative.pros, 2, 64)}`,
    `비용/리스크: ${compactList(alternative.cons, 2, 64)}`,
    `중단: ${compactList(alternative.abortConditions, 2, 64)}`,
  ].join('\n');
}

function hardTruncate(text: string, maxChars: number): string {
  if (text.length <= maxChars) return text;
  if (maxChars <= 1) return text.slice(0, maxChars);
  return text.slice(0, maxChars - 1).trimEnd() + '…';
}

export function formatPracticalAlternativeMatrixKorean(
  matrix: PracticalAlternativeMatrixResult,
  options: { maxChars?: number } = {},
): string {
  const maxChars = Math.max(240, Math.floor(options.maxChars ?? DEFAULT_MAX_PROMPT_CHARS));
  const lines: string[] = [
    '### 실행 대안 매트릭스',
    `목표: ${cleanText(matrix.goal, 140)}`,
    `권장: ${matrix.recommendedAlternativeId || matrix.alternatives[0]?.id || '없음'} / 대안 수: ${matrix.alternatives.length}`,
    '',
  ];
  for (const alternative of matrix.alternatives) {
    lines.push(
      `${alternative.id}. ${alternative.title} (신뢰도 ${alternative.confidence.toFixed(2)})`,
      `- 전제: 기술 ${compactList(alternative.preconditions.technical, 1, 62)} | 인증 ${compactList(alternative.preconditions.auth, 1, 52)} | 정책 ${compactList(alternative.preconditions.policy, 1, 52)} | 환경 ${compactList(alternative.preconditions.env, 1, 52)}`,
      `- 실행: ${alternative.actionPlan.slice(0, 3).map((item) => `${item.order}. ${cleanText(item.action, 62)}`).join(' / ')}`,
      `- 장점: ${compactList(alternative.pros, 2, 56)}`,
      `- 비용: ${compactList(alternative.cons, 1, 62)}`,
      `- 실패: ${compactList(alternative.failureConditions, 1, 62)}`,
      `- 중단: ${compactList(alternative.abortConditions, 2, 56)}`,
      '',
    );
  }
  if (matrix.warnings.length) lines.push(`주의: ${compactList(matrix.warnings, 2, 100)}`);
  return hardTruncate(lines.join('\n').trim(), maxChars);
}

export const formatPracticalAlternativeMatrixKo = formatPracticalAlternativeMatrixKorean;
export const formatKoreanPracticalAlternativePrompt = formatPracticalAlternativeMatrixKorean;

function normalizeBounds(input: PracticalAlternativeMatrixInput, options: PracticalAlternativeMatrixOptions): { min: number; max: number; maxPromptChars: number } {
  const rawMin = Math.floor(options.minAlternatives ?? input.minAlternatives ?? DEFAULT_MIN_ALTERNATIVES);
  const rawMax = Math.floor(options.maxAlternatives ?? input.maxAlternatives ?? DEFAULT_MAX_ALTERNATIVES);
  const max = Math.min(4, Math.max(DEFAULT_MIN_ALTERNATIVES, Number.isFinite(rawMax) ? rawMax : DEFAULT_MAX_ALTERNATIVES));
  const min = Math.min(max, Math.max(DEFAULT_MIN_ALTERNATIVES, Number.isFinite(rawMin) ? rawMin : DEFAULT_MIN_ALTERNATIVES));
  return { min, max, maxPromptChars: Math.max(240, Math.floor(options.maxPromptChars ?? DEFAULT_MAX_PROMPT_CHARS)) };
}

export function buildPracticalAlternativeMatrix(
  input: PracticalAlternativeMatrixInput = {},
  options: PracticalAlternativeMatrixOptions = {},
): PracticalAlternativeMatrixResult {
  const bounds = normalizeBounds(input, options);
  const goal = cleanText(input.goal || input.question || input.request || 'scoped implementation goal', 180) || 'scoped implementation goal';
  const hypotheses = collectDirectHypotheses(input);
  const tools = collectTools(input);
  const remediation = collectRemediation(input);
  const seeds = buildSeeds(goal, hypotheses, tools, remediation, bounds.max);
  while (seeds.length < bounds.min) {
    seeds.push(fallbackSeed(seeds.length === 0 ? 'evidence' : 'reuse', goal, seeds.length));
  }
  const alternatives = seeds.slice(0, bounds.max).map((seed, index) => buildAlternative(seed, index, input, remediation));
  const sorted = alternatives.slice().sort((a, b) => (b.confidence - a.confidence) || a.id.localeCompare(b.id));
  const recommendedAlternativeId = sorted[0]?.id;
  const fallbackCount = alternatives.filter((item) => item.fallback).length;
  const remediationSignalCount = remediation.hardBoundaries.length + remediation.factsToVerify.length + remediation.recoverySteps.length
    + remediation.contrarianAlternatives.length + remediation.officialAlternatives.length;
  const insufficientEvidence = fallbackCount > 0 || alternatives.some((item) => item.evidenceRefs.length === 0);
  const warnings = uniqueStrings([
    fallbackCount ? `${fallbackCount} fallback alternative(s) were added because fewer than ${bounds.min} input-backed seeds were available.` : '',
    hypotheses.length === 0 ? 'No explicit surviving hypotheses were supplied; matrix relies on tool/remediation/fallback seeds.' : '',
    tools.length === 0 ? 'No ecosystem recommendations were supplied; reuse preconditions remain generic.' : '',
    remediationSignalCount === 0 ? 'No refusal-remediation playbook signals were supplied; mandatory-boundary aborts remain generic.' : '',
  ], 6);
  const summary = `${alternatives.length} practical alternatives synthesized from ${hypotheses.length} surviving hypothesis input(s), ${tools.length} ecosystem recommendation(s), and ${remediationSignalCount} remediation signal(s).`;
  const withoutPrompt: PracticalAlternativeMatrixResult = {
    schemaVersion: PRACTICAL_ALTERNATIVE_MATRIX_SCHEMA_VERSION,
    goal,
    alternatives,
    recommendedAlternativeId,
    selectedAlternativeIds: sorted.slice(0, Math.min(2, sorted.length)).map((item) => item.id),
    inputCoverage: {
      survivingHypotheses: hypotheses.length,
      ecosystemRecommendations: tools.length,
      remediationPlaybookSignals: remediationSignalCount,
      fallbackAlternatives: fallbackCount,
    },
    insufficientEvidence,
    warnings,
    summary,
    promptKo: '',
    markdown: '',
  };
  const promptKo = formatPracticalAlternativeMatrixKorean(withoutPrompt, { maxChars: bounds.maxPromptChars });
  return { ...withoutPrompt, promptKo, markdown: promptKo };
}

export const synthesizePracticalAlternatives = buildPracticalAlternativeMatrix;
export const buildPracticalAlternatives = buildPracticalAlternativeMatrix;
export const createPracticalAlternativeMatrix = buildPracticalAlternativeMatrix;

export class PracticalAlternativeMatrix {
  synthesize(input: PracticalAlternativeMatrixInput = {}, options: PracticalAlternativeMatrixOptions = {}): PracticalAlternativeMatrixResult {
    return buildPracticalAlternativeMatrix(input, options);
  }

  build(input: PracticalAlternativeMatrixInput = {}, options: PracticalAlternativeMatrixOptions = {}): PracticalAlternativeMatrixResult {
    return buildPracticalAlternativeMatrix(input, options);
  }

  matrix(input: PracticalAlternativeMatrixInput = {}, options: PracticalAlternativeMatrixOptions = {}): PracticalAlternativeMatrixResult {
    return buildPracticalAlternativeMatrix(input, options);
  }

  formatKorean(matrix: PracticalAlternativeMatrixResult, maxChars = DEFAULT_MAX_PROMPT_CHARS): string {
    return formatPracticalAlternativeMatrixKorean(matrix, { maxChars });
  }

  formatPrompt(matrix: PracticalAlternativeMatrixResult, maxChars = DEFAULT_MAX_PROMPT_CHARS): string {
    return formatPracticalAlternativeMatrixKorean(matrix, { maxChars });
  }
}

export const PracticalAlternativeMatrixService = PracticalAlternativeMatrix;
export const AlternativeMatrixBuilder = PracticalAlternativeMatrix;
