import type { Candidate, Risk, ReverseOut, Severity } from '../contracts/types';

export type DialecticalPerspective = 'positive' | 'negative' | 'counterexample' | 'alternative' | 'verification' | 'synthesis';
export const DIALECTICAL_PERSPECTIVES: readonly DialecticalPerspective[] = [
  'positive',
  'negative',
  'counterexample',
  'alternative',
  'verification',
  'synthesis',
] as const;

export const DIALECTICAL_SYNTHESIS_SCHEMA_VERSION = 'dialectical-synthesis/v1' as const;

export type DialecticalEvidenceTier = 'executed_test' | 'reproducible_counterexample' | 'sourced_claim' | 'speculation';
export type ModelStance = 'affirmative' | 'negative' | 'mixed' | 'unknown';

export interface DialecticalEvidence {
  id: string;
  text: string;
  tier: DialecticalEvidenceTier;
  verified: boolean;
  evidenceBacked: boolean;
  kind?: string;
  ok?: boolean;
  exitCode?: number | null;
  sourcePerspective?: DialecticalPerspective;
  sourceId?: string;
  originalId?: string;
}

export interface DialecticalAlternative {
  id: string;
  text: string;
  evidence: string[];
  concrete: boolean;
}

export interface DialecticalCandidateEntry {
  candidate: Candidate;
  evidenceRefs: string[];
  source: string;
}

export interface DialecticalRiskEntry {
  risk: Risk;
  evidenceRefs: string[];
  source: string;
}

export interface DialecticalAlternativeEntry {
  alternative: DialecticalAlternative;
  evidenceRefs: string[];
  source: string;
}

export interface DialecticalSynthesisEntry {
  text: string;
  evidenceRefs: string[];
  source: string;
}

export interface NormalizedModelOutput {
  label: string;
  candidates: DialecticalCandidateEntry[];
  negativeRisks: DialecticalRiskEntry[];
  counterexamples: DialecticalRiskEntry[];
  alternatives: DialecticalAlternativeEntry[];
  evidence: DialecticalEvidence[];
  synthesis: DialecticalSynthesisEntry[];
  claims: string[];
  chosen: string[];
  answer: string;
  stance: ModelStance;
}

export interface DialecticalItem {
  id: string;
  perspective: DialecticalPerspective;
  text: string;
  detail?: string;
  evidenceRefs: string[];
  evidenceBacked: boolean;
  verified: boolean;
  concrete?: boolean;
  severity?: Severity;
  source: string;
}

export interface DialecticalPerspectiveSection {
  perspective: DialecticalPerspective;
  title: string;
  items: DialecticalItem[];
  evidenceRefs: string[];
  verifiedEvidenceRefs: string[];
  summary: string;
}

export interface DialecticalContradiction {
  id: string;
  kind: 'missing_in_single_model' | 'missing_in_multi_model' | 'direct_conflict' | 'unresolved_evidence';
  topic: 'verdict' | 'candidate' | 'counterexample' | 'alternative' | 'verification' | 'evidence' | 'synthesis';
  severity: Severity;
  summary: string;
  singleModel?: string;
  multiModel?: string;
  evidenceRefs: string[];
  rescued: boolean;
  resolution: string;
}

export interface DialecticalCrossCheck {
  singleModel: NormalizedModelOutput;
  multiModel: NormalizedModelOutput;
  contradictions: DialecticalContradiction[];
  missingInSingleModel: DialecticalContradiction[];
  missingInMultiModel: DialecticalContradiction[];
  directConflicts: DialecticalContradiction[];
  hasContradictions: boolean;
}

export interface DialecticalRescue {
  id: string;
  kind: 'candidate' | 'counterexample' | 'alternative' | 'evidence';
  text: string;
  reason: string;
  evidenceRefs: string[];
  evidenceBacked: boolean;
  verified: boolean;
  concrete?: boolean;
  source: string;
}

export interface DialecticalSynthesisInput {
  goal?: string;
  positive?: unknown;
  negative?: unknown;
  counterexample?: unknown;
  counterexamples?: unknown;
  alternative?: unknown;
  alternatives?: unknown;
  reverse?: ReverseOut | null | object;
  verification?: unknown;
  evidence?: unknown;
  synthesis?: unknown;
  finalAnswer?: unknown;
  singleModel?: unknown;
  multiModel?: unknown;
  [key: string]: unknown;
}

export interface NormalizedDialecticalInput {
  input: NormalizedModelOutput;
  singleModel: NormalizedModelOutput;
  multiModel: NormalizedModelOutput;
  combined: NormalizedModelOutput;
  sections: DialecticalPerspectiveSection[];
  perspectiveMap: Record<DialecticalPerspective, DialecticalPerspectiveSection>;
  evidenceLedger: DialecticalEvidence[];
}

export interface DialecticalSynthesisBrief {
  schemaVersion: typeof DIALECTICAL_SYNTHESIS_SCHEMA_VERSION;
  goal: string;
  perspectives: DialecticalPerspectiveSection[];
  sections: DialecticalPerspectiveSection[];
  perspectiveMap: Record<DialecticalPerspective, DialecticalPerspectiveSection>;
  positive: DialecticalPerspectiveSection;
  negative: DialecticalPerspectiveSection;
  counterexample: DialecticalPerspectiveSection;
  alternative: DialecticalPerspectiveSection;
  verification: DialecticalPerspectiveSection;
  synthesis: DialecticalPerspectiveSection;
  contradictions: DialecticalContradiction[];
  rescued: DialecticalRescue[];
  evidenceLedger: DialecticalEvidence[];
  verifiedEvidence: DialecticalEvidence[];
  mustIncludeItems: DialecticalRescue[];
  mustInclude: string[];
  finalAnswerGuardrails: string[];
  briefText: string;
  markdown: string;
}

const TIER_RANK: Record<DialecticalEvidenceTier, number> = {
  speculation: 0,
  sourced_claim: 1,
  reproducible_counterexample: 2,
  executed_test: 3,
};

const SECTION_TITLES: Record<DialecticalPerspective, string> = {
  positive: 'Positive',
  negative: 'Negative',
  counterexample: 'Counterexample',
  alternative: 'Alternative',
  verification: 'Verification',
  synthesis: 'Synthesis',
};

const EV_MIN_LEN = 16;
const EV_FILE_LINE = /[\w.\-\/\\]+\.[A-Za-z0-9]{1,8}:\d+/;
const EV_COMMAND = /(?:^|[\s`])((?:npm|pnpm|yarn)\s+(?:run\s+)?[\w:.-]+|(?:node|pytest|python3?|npx|curl|git|mvn|gradlew(?:\.bat)?)\s+[\w./\\:@?&=%+~-]+)/i;
const EV_FAILURE_OBSERVATION = /\b(?:exit(?:\s+code)?\s*[:=]?\s*[1-9]\d*|expected\b[\s\S]{3,80}\b(?:got|actual|received)\b|(?:returns?|throws?)\s+(?:HTTP\s*)?[45]\d{2}|throws?\s+[\w.]+(?:Error|Exception))\b|예상.{2,}(?:실제|관측)/i;
const EV_FAILURE_CONDITION = /(?:\b(?:when|if|with|on|after|before|send|set|submit|invoke)\b|repro\s*:|입력|조건|동시에|하면|할 때).{5,}(?:\b(?:fails?|hangs?|deadlocks?|crashes?|times? out|duplicates?|drops?|loses?|rejects?|returns?|throws?|assert)\b|실패|오류|타임아웃|유실|중복|정체).{3,}|(?:후|시|경우|상태에서|강제\s*종료|재시작|차단|제거|변경|중단|전송|저장).{3,}(?:발생|누락|유실|중복|실패|오류|불일치|정체|손실|비교|확인|검증)/i;
const EV_SOURCE = /(https?:\/\/[^\s)]+|\baccording to\b|\bdocumented in\b|\bofficial docs?\b|\brfc\s*\d+\b|\bcitations?\b|\breferences?\b)/i;
const EV_PLACEHOLDER = /^(?:(?:unknown|none|null|undefined|n\/a|todo|tbd|[?.-]+)[\s,;:]*)+$/i;
const EV_UNSUPPORTED = /(unverified|untested|speculat\w*|hypothes\w*|(?:no|without|missing|lacks?)\s+(?:\w+\s+){0,2}(?:evidence|repro(?:duction)?|sources?|citations?|proof|steps?)|not\s+(?:yet\s+)?reproduced)/i;
const CLAIM_STOPWORDS = new Set([
  'the', 'and', 'for', 'with', 'that', 'this', 'from', 'then', 'than', 'when', 'will', 'would', 'could', 'should',
  'into', 'using', 'use', 'used', 'fails', 'failed', 'failure', 'risk', 'because', 'while', 'after', 'before', 'must',
]);
const VAGUE_ALTERNATIVE = /^(?:(?:use|try|do|consider|think about)\s+)?(?:a\s+|an\s+)?(?:another|different|alternative|something else|better way|other approach)(?:\s+(?:way|approach))?[.!\s]*$/i;

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function hasText(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function cleanText(value: string): string {
  return value.replace(/\s+/g, ' ').trim();
}

function canonicalText(value: string): string {
  return cleanText(value).toLowerCase().replace(/[\s\p{P}\p{S}]+/gu, ' ').trim();
}

function firstText(...values: unknown[]): string {
  for (const value of values) if (hasText(value)) return cleanText(value);
  return '';
}

function stringArray(value: unknown): string[] {
  if (hasText(value)) return [cleanText(value)];
  if (!Array.isArray(value)) return [];
  return value.filter(hasText).map((item) => cleanText(item));
}

function uniqueStrings(values: string[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    const text = cleanText(value);
    const key = canonicalText(text);
    if (!text || seen.has(key)) continue;
    seen.add(key);
    out.push(text);
  }
  return out;
}

function hashText(value: string): string {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(36);
}

function stableId(prefix: string, value: string): string {
  return `${prefix}${hashText(value)}`;
}

function validTier(value: unknown): DialecticalEvidenceTier | undefined {
  return value === 'executed_test' || value === 'reproducible_counterexample' || value === 'sourced_claim' || value === 'speculation'
    ? value
    : undefined;
}

function severityOf(value: unknown): Severity {
  return value === 'low' || value === 'med' || value === 'high' || value === 'critical' ? value : 'med';
}

function severityRank(value: Severity): number {
  return value === 'critical' ? 4 : value === 'high' ? 3 : value === 'med' ? 2 : 1;
}

interface EvidenceDetails {
  text: string;
  kind?: string;
  ok?: boolean;
  exitCode?: number | null;
  id?: string;
  tier?: DialecticalEvidenceTier;
}

function evidenceDetails(value: unknown): EvidenceDetails {
  if (hasText(value)) return { text: cleanText(value) };
  if (!isObject(value)) return { text: '' };
  const text = firstText(
    value.summary,
    value.text,
    value.content,
    value.description,
    value.message,
    value.evidence,
    value.repro,
    value.claim,
    value.title,
  );
  const kind = firstText(value.kind, value.type);
  const ok = typeof value.ok === 'boolean' ? value.ok : undefined;
  const exitCode = typeof value.exitCode === 'number' && Number.isFinite(value.exitCode)
    ? value.exitCode
    : value.exitCode === null
      ? null
      : undefined;
  const id = firstText(value.id, value.key, value.name);
  const tier = validTier(value.tier);
  if (text) return { text, ...(kind ? { kind } : {}), ...(ok !== undefined ? { ok } : {}), ...(exitCode !== undefined ? { exitCode } : {}), ...(id ? { id } : {}), ...(tier ? { tier } : {}) };
  const parts: string[] = [];
  if (kind) parts.push(kind);
  if (ok !== undefined) parts.push(ok ? 'ok' : 'failed');
  if (exitCode !== undefined) parts.push(`exit=${exitCode ?? 'null'}`);
  return {
    text: cleanText(parts.join(' ')),
    ...(kind ? { kind } : {}),
    ...(ok !== undefined ? { ok } : {}),
    ...(exitCode !== undefined ? { exitCode } : {}),
    ...(id ? { id } : {}),
    ...(tier ? { tier } : {}),
  };
}

export function classifyEvidenceText(value: string): DialecticalEvidenceTier {
  const text = cleanText(value);
  if (!text || EV_PLACEHOLDER.test(text)) return 'speculation';
  if (EV_UNSUPPORTED.test(text)) return 'speculation';
  if (EV_FILE_LINE.test(text) || EV_COMMAND.test(text) || EV_FAILURE_OBSERVATION.test(text) || EV_FAILURE_CONDITION.test(text)) {
    return 'reproducible_counterexample';
  }
  if (text.length >= EV_MIN_LEN && EV_SOURCE.test(text)) return 'sourced_claim';
  return 'speculation';
}

export function dialecticalEvidenceTier(value: unknown): DialecticalEvidenceTier {
  if (hasText(value)) return classifyEvidenceText(value);
  if (!isObject(value)) return 'speculation';
  const details = evidenceDetails(value);
  if (details.tier) return details.tier;
  const classified = classifyEvidenceText(details.text);
  if (details.kind === 'test' || details.kind === 'build') {
    if (details.ok !== undefined || details.exitCode !== undefined) return 'executed_test';
    return classified;
  }
  if (details.ok !== undefined || details.exitCode !== undefined) return 'executed_test';
  if (details.kind === 'web' || details.kind === 'policy') {
    return classified === 'speculation' && details.text.length >= EV_MIN_LEN ? 'sourced_claim' : classified;
  }
  return classified;
}

export function isVerifiedEvidence(value: unknown): boolean {
  const tier = dialecticalEvidenceTier(value);
  return tier === 'executed_test' || tier === 'reproducible_counterexample';
}

export function isEvidenceBacked(value: unknown): boolean {
  return dialecticalEvidenceTier(value) !== 'speculation';
}

interface EvidenceHint {
  kind?: string;
  ok?: boolean;
  exitCode?: number | null;
  perspective?: DialecticalPerspective;
  sourceId?: string;
  id?: string;
  tier?: DialecticalEvidenceTier;
}

function makeEvidenceAtom(value: unknown, hint: EvidenceHint = {}): DialecticalEvidence | null {
  const details = evidenceDetails(value);
  const text = cleanText(details.text);
  if (!text) return null;
  const kind = hint.kind || details.kind;
  const ok = hint.ok !== undefined ? hint.ok : details.ok;
  const exitCode = hint.exitCode !== undefined ? hint.exitCode : details.exitCode;
  const explicitTier = hint.tier || details.tier;
  const tier = explicitTier || dialecticalEvidenceTier({ ...(isObject(value) ? value : { summary: text }), kind, ok, exitCode });
  const originalId = hint.id || details.id;
  const id = stableId('E', `${kind || 'evidence'}|${canonicalText(text)}`);
  const verified = tier === 'executed_test' || tier === 'reproducible_counterexample';
  return {
    id,
    text,
    tier,
    verified,
    evidenceBacked: tier !== 'speculation',
    ...(kind ? { kind } : {}),
    ...(ok !== undefined ? { ok } : {}),
    ...(exitCode !== undefined ? { exitCode } : {}),
    ...(hint.perspective ? { sourcePerspective: hint.perspective } : {}),
    ...(hint.sourceId ? { sourceId: hint.sourceId } : {}),
    ...(originalId ? { originalId } : {}),
  };
}

function mergeEvidenceAtoms(values: DialecticalEvidence[]): DialecticalEvidence[] {
  const byText = new Map<string, DialecticalEvidence>();
  for (const atom of values) {
    const key = canonicalText(atom.text);
    if (!key) continue;
    const prior = byText.get(key);
    if (!prior) {
      byText.set(key, { ...atom });
      continue;
    }
    const prefer = TIER_RANK[atom.tier] > TIER_RANK[prior.tier] ? atom : prior;
    byText.set(key, {
      ...prefer,
      id: prior.id,
      ...(prefer.kind || prior.kind ? { kind: prefer.kind || prior.kind } : {}),
      ok: prefer.ok !== undefined ? prefer.ok : prior.ok,
      exitCode: prefer.exitCode !== undefined ? prefer.exitCode : prior.exitCode,
      sourcePerspective: prefer.sourcePerspective || prior.sourcePerspective,
      sourceId: prefer.sourceId || prior.sourceId,
      originalId: prefer.originalId || prior.originalId,
    });
  }
  return [...byText.values()];
}

function evidenceValuesFrom(value: unknown): unknown[] {
  const unwrapped = unwrapParsed(value);
  if (Array.isArray(unwrapped)) return unwrapped.flatMap((item) => evidenceValuesFrom(item));
  if (!isObject(unwrapped)) return [unwrapped];
  for (const key of ['evidence', 'items', 'results', 'tests', 'checks', 'testResults'] as const) {
    const nested = unwrapped[key];
    if (Array.isArray(nested)) return nested.flatMap((item) => evidenceValuesFrom(item));
  }
  return [unwrapped];
}

function evidenceAtomsFrom(value: unknown, perspective: DialecticalPerspective, sourceId?: string): DialecticalEvidence[] {
  return mergeEvidenceAtoms(evidenceValuesFrom(value)
    .map((item) => makeEvidenceAtom(item, { perspective, ...(sourceId ? { sourceId } : {}) }))
    .filter((item): item is DialecticalEvidence => item !== null));
}

function unwrapParsed(value: unknown): unknown {
  if (!isObject(value)) return value;
  const parsed = value.parsed;
  return parsed !== undefined && parsed !== null ? parsed : value;
}

function riskEvidenceText(value: unknown): string {
  if (hasText(value)) return cleanText(value);
  if (isObject(value)) return evidenceDetails(value).text;
  return '';
}

function evidenceAtomsForRisk(risk: Risk, perspective: DialecticalPerspective): DialecticalEvidence[] {
  const atoms: DialecticalEvidence[] = [];
  const evidence = riskEvidenceText(risk.evidence);
  const repro = riskEvidenceText(risk.repro);
  if (evidence) {
    const atom = makeEvidenceAtom(evidence, { perspective, sourceId: risk.id });
    if (atom) atoms.push(atom);
  }
  if (repro && canonicalText(repro) !== canonicalText(evidence)) {
    const atom = makeEvidenceAtom(repro, { perspective, sourceId: risk.id });
    if (atom) atoms.push(atom);
  }
  return mergeEvidenceAtoms(atoms);
}

function evidenceAtomsForCandidate(candidate: Candidate): DialecticalEvidence[] {
  const atoms = (candidate.sources || []).map((source) => makeEvidenceAtom(source, {
    perspective: 'positive',
    sourceId: candidate.id,
    kind: 'web',
    tier: 'sourced_claim',
  })).filter((item): item is DialecticalEvidence => item !== null);
  return mergeEvidenceAtoms(atoms);
}

function evidenceTextArray(value: unknown): string[] {
  if (value === undefined || value === null) return [];
  if (Array.isArray(value)) return value.flatMap((item) => evidenceTextArray(item));
  const text = riskEvidenceText(value);
  return text ? [text] : [];
}

function evidenceAtomsForAlternative(alternative: DialecticalAlternative): DialecticalEvidence[] {
  return mergeEvidenceAtoms(alternative.evidence
    .map((source) => makeEvidenceAtom(source, { perspective: 'alternative', sourceId: alternative.id }))
    .filter((item): item is DialecticalEvidence => item !== null));
}

export function dialecticalRiskEvidenceTier(risk: Risk): DialecticalEvidenceTier {
  const evidence = dialecticalEvidenceTier(riskEvidenceText(risk.evidence));
  const repro = dialecticalEvidenceTier(riskEvidenceText(risk.repro));
  return TIER_RANK[evidence] >= TIER_RANK[repro] ? evidence : repro;
}

export function riskEvidenceTier(risk: Risk): DialecticalEvidenceTier {
  return dialecticalRiskEvidenceTier(risk);
}

export function isEvidenceBackedRisk(risk: Risk): boolean {
  return dialecticalRiskEvidenceTier(risk) !== 'speculation';
}

export function isVerifiedRisk(risk: Risk): boolean {
  const tier = dialecticalRiskEvidenceTier(risk);
  return tier === 'executed_test' || tier === 'reproducible_counterexample';
}

export function isConcreteAlternative(value: unknown): boolean {
  const text = hasText(value) ? cleanText(value) : isObject(value) ? firstText(value.text, value.path, value.idea, value.description, value.action, value.claim) : '';
  if (!text || text.length < 12 || VAGUE_ALTERNATIVE.test(text)) return false;
  if (isObject(value) && evidenceTextArray(value.evidence).some((item) => isEvidenceBacked(item))) return true;
  return !/\b(?:maybe|somehow|perhaps|vague|unknown)\b/i.test(text);
}

function candidateFromEntry(entry: unknown, _index: number, loose = false): Candidate | null {
  const value = unwrapParsed(entry);
  if (hasText(value)) return { id: stableId('P', canonicalText(value)), idea: cleanText(value) };
  if (!isObject(value)) return null;
  if (Array.isArray(value.candidates)) return null;
  const idea = firstText(value.idea, value.proposal, value.solution, value.recommendation, loose ? value.text : undefined, loose ? value.summary : undefined);
  if (!idea) return null;
  if (!loose && !('idea' in value) && !('proposal' in value) && !('solution' in value) && !('recommendation' in value)) return null;
  const id = firstText(value.id, value.key, value.name) || stableId('P', canonicalText(idea));
  return {
    id,
    idea,
    ...(hasText(value.why) ? { why: cleanText(value.why) } : {}),
    ...(hasText(value.verify) ? { verify: cleanText(value.verify) } : {}),
    ...(hasText(value.risk) ? { risk: cleanText(value.risk) } : {}),
    ...(Array.isArray(value.sources) ? { sources: stringArray(value.sources) } : {}),
  };
}

function normalizeCandidateValue(value: unknown): Candidate[] {
  const unwrapped = unwrapParsed(value);
  if (Array.isArray(unwrapped)) return unwrapped.flatMap((item, index) => {
    const candidate = candidateFromEntry(item, index, true);
    return candidate ? [candidate] : [];
  });
  if (isObject(unwrapped) && Array.isArray(unwrapped.candidates)) return normalizeCandidateValue(unwrapped.candidates);
  const candidate = candidateFromEntry(unwrapped, 0, false);
  return candidate ? [candidate] : [];
}

function riskFromEntry(entry: unknown, _index: number, loose = false): Risk | null {
  const value = unwrapParsed(entry);
  if (hasText(value)) return { id: stableId('R', canonicalText(value)), claim: cleanText(value), severity: 'med', evidence: null };
  if (!isObject(value)) return null;
  const condition = firstText(value.condition);
  const consequence = firstText(value.consequence);
  const claim = firstText(value.claim, value.text, value.description, value.summary) || [condition, consequence].filter(Boolean).join(' ');
  if (!claim) return null;
  const shaped = 'claim' in value || 'severity' in value || 'condition' in value || 'consequence' in value || 'repro' in value || 'evidence' in value;
  if (!loose && !shaped) return null;
  const evidence = riskEvidenceText(value.evidence);
  const repro = riskEvidenceText(value.repro);
  return {
    id: firstText(value.id, value.key, value.name) || stableId('R', canonicalText(claim)),
    claim,
    severity: severityOf(value.severity),
    ...(repro ? { repro } : {}),
    evidence: evidence || null,
    ...(hasText(value.fix) ? { fix: cleanText(value.fix) } : {}),
  };
}

function normalizeRiskValue(value: unknown): Risk[] {
  const unwrapped = unwrapParsed(value);
  if (Array.isArray(unwrapped)) return unwrapped.flatMap((item, index) => {
    const risk = riskFromEntry(item, index, true);
    return risk ? [risk] : [];
  });
  if (isObject(unwrapped) && Array.isArray(unwrapped.risks)) return normalizeRiskValue(unwrapped.risks);
  const risk = riskFromEntry(unwrapped, 0, false);
  return risk ? [risk] : [];
}

function alternativeFromEntry(entry: unknown, _index: number, loose = false): DialecticalAlternative | null {
  const value = unwrapParsed(entry);
  if (hasText(value)) {
    const text = cleanText(value);
    return { id: stableId('A', canonicalText(text)), text, evidence: [], concrete: isConcreteAlternative(text) };
  }
  if (!isObject(value)) return null;
  if (Array.isArray(value.alternatives) || Array.isArray(value.alternativePaths)) return null;
  const text = firstText(value.text, value.path, value.idea, value.description, value.action, value.claim, value.summary, loose ? value.title : undefined);
  if (!text) return null;
  const shaped = 'text' in value || 'path' in value || 'idea' in value || 'description' in value || 'action' in value || 'claim' in value || 'summary' in value;
  if (!loose && !shaped) return null;
  const evidence = uniqueStrings([
    ...evidenceTextArray(value.evidence),
    ...evidenceTextArray(value.sources),
    ...evidenceTextArray(value.citations),
    ...evidenceTextArray(value.repro),
  ]);
  return {
    id: firstText(value.id, value.key, value.name) || stableId('A', canonicalText(text)),
    text,
    evidence,
    concrete: isConcreteAlternative({ text, evidence }),
  };
}

function normalizeAlternativeValue(value: unknown): DialecticalAlternative[] {
  const unwrapped = unwrapParsed(value);
  if (Array.isArray(unwrapped)) return unwrapped.flatMap((item, index) => {
    const alternative = alternativeFromEntry(item, index, true);
    return alternative ? [alternative] : [];
  });
  if (isObject(unwrapped)) {
    if (Array.isArray(unwrapped.alternatives)) return normalizeAlternativeValue(unwrapped.alternatives);
    if (Array.isArray(unwrapped.alternativePaths)) return normalizeAlternativeValue(unwrapped.alternativePaths);
  }
  const alternative = alternativeFromEntry(unwrapped, 0, false);
  return alternative ? [alternative] : [];
}

interface ReverseParts {
  alternatives: DialecticalAlternative[];
  evidence: DialecticalEvidence[];
  reframed: string[];
}

function reverseRecord(value: unknown): Record<string, unknown> | null {
  const unwrapped = unwrapParsed(value);
  if (!isObject(unwrapped)) return null;
  if (Array.isArray(unwrapped.alternativePaths) || Array.isArray(unwrapped.causalChain) || isObject(unwrapped.problemReframe)) return unwrapped;
  return null;
}

function extractReverseParts(value: unknown): ReverseParts {
  const record = reverseRecord(value);
  if (!record) return { alternatives: [], evidence: [], reframed: [] };
  const alternatives = normalizeAlternativeValue(Array.isArray(record.alternativePaths) ? record.alternativePaths : []);
  const evidence = mergeEvidenceAtoms((Array.isArray(record.causalChain) ? record.causalChain : []).flatMap((link) => {
    if (!isObject(link) || !hasText(link.evidence)) return [];
    const atom = makeEvidenceAtom(link.evidence, { perspective: 'verification' });
    return atom ? [atom] : [];
  }));
  const frame = isObject(record.problemReframe) ? record.problemReframe : null;
  const reframed = frame && hasText(frame.reframed) ? [cleanText(frame.reframed)] : [];
  return { alternatives, evidence, reframed };
}

interface KeyedValue {
  value: unknown;
  path: string[];
}

const CONTAINER_KEYS = [
  'parsed', 'output', 'result', 'data', 'response', 'positive', 'negative', 'counterexample', 'counterexamples',
  'alternative', 'alternatives', 'reverse', 'reverseOut', 'reverseOutput', 'verification', 'synthesis', 'multiModel', 'singleModel',
  'outputs', 'models', 'branches', 'variants', 'responses',
];

function collectKeyed(root: unknown, keys: readonly string[]): KeyedValue[] {
  const out: KeyedValue[] = [];
  const seen = new Set<object>();
  const wanted = new Set(keys);
  const visit = (value: unknown, depth: number, path: string[]): void => {
    if (depth > 5 || value === null || value === undefined) return;
    if (Array.isArray(value)) {
      for (const item of value) visit(item, depth + 1, path);
      return;
    }
    if (!isObject(value) || seen.has(value)) return;
    seen.add(value);
    for (const key of Object.keys(value)) {
      if (wanted.has(key)) out.push({ value: value[key], path: [...path, key] });
    }
    for (const key of CONTAINER_KEYS) {
      if (key in value) visit(value[key], depth + 1, [...path, key]);
    }
  };
  visit(root, 0, []);
  return out;
}

function pathHasCounterexample(path: string[]): boolean {
  return path.some((part) => /counterexamples?/i.test(part));
}

function emptyNormalized(label: string): NormalizedModelOutput {
  return {
    label,
    candidates: [],
    negativeRisks: [],
    counterexamples: [],
    alternatives: [],
    evidence: [],
    synthesis: [],
    claims: [],
    chosen: [],
    answer: '',
    stance: 'unknown',
  };
}

function uniqueRefs(values: string[]): string[] {
  return [...new Set(values.filter(hasText))];
}

function mergeCandidateEntries(entries: DialecticalCandidateEntry[]): DialecticalCandidateEntry[] {
  const byText = new Map<string, DialecticalCandidateEntry>();
  for (const entry of entries) {
    const key = canonicalText(entry.candidate.idea || entry.candidate.id);
    if (!key) continue;
    const prior = byText.get(key);
    if (!prior) byText.set(key, { ...entry, evidenceRefs: uniqueRefs(entry.evidenceRefs) });
    else {
      prior.evidenceRefs = uniqueRefs([...prior.evidenceRefs, ...entry.evidenceRefs]);
      if (!prior.candidate.sources?.length && entry.candidate.sources?.length) prior.candidate = { ...prior.candidate, sources: entry.candidate.sources };
      if (!prior.source.includes(entry.source)) prior.source = `${prior.source}+${entry.source}`;
    }
  }
  return [...byText.values()];
}

function mergeRiskEntries(entries: DialecticalRiskEntry[]): DialecticalRiskEntry[] {
  const byText = new Map<string, DialecticalRiskEntry>();
  for (const entry of entries) {
    const key = canonicalText(entry.risk.claim || entry.risk.id);
    if (!key) continue;
    const prior = byText.get(key);
    if (!prior) byText.set(key, { ...entry, evidenceRefs: uniqueRefs(entry.evidenceRefs) });
    else {
      prior.evidenceRefs = uniqueRefs([...prior.evidenceRefs, ...entry.evidenceRefs]);
      prior.risk = {
        ...prior.risk,
        severity: severityRank(entry.risk.severity) > severityRank(prior.risk.severity) ? entry.risk.severity : prior.risk.severity,
        evidence: prior.risk.evidence || entry.risk.evidence,
        repro: prior.risk.repro || entry.risk.repro,
        fix: prior.risk.fix || entry.risk.fix,
      };
      if (!prior.source.includes(entry.source)) prior.source = `${prior.source}+${entry.source}`;
    }
  }
  return [...byText.values()];
}

function mergeAlternativeEntries(entries: DialecticalAlternativeEntry[]): DialecticalAlternativeEntry[] {
  const byText = new Map<string, DialecticalAlternativeEntry>();
  for (const entry of entries) {
    const key = canonicalText(entry.alternative.text || entry.alternative.id);
    if (!key) continue;
    const prior = byText.get(key);
    if (!prior) byText.set(key, { ...entry, evidenceRefs: uniqueRefs(entry.evidenceRefs) });
    else {
      prior.evidenceRefs = uniqueRefs([...prior.evidenceRefs, ...entry.evidenceRefs]);
      prior.alternative = {
        ...prior.alternative,
        evidence: uniqueStrings([...prior.alternative.evidence, ...entry.alternative.evidence]),
        concrete: prior.alternative.concrete || entry.alternative.concrete,
      };
      if (!prior.source.includes(entry.source)) prior.source = `${prior.source}+${entry.source}`;
    }
  }
  return [...byText.values()];
}

function mergeSynthesisEntries(entries: DialecticalSynthesisEntry[]): DialecticalSynthesisEntry[] {
  const byText = new Map<string, DialecticalSynthesisEntry>();
  for (const entry of entries) {
    const key = canonicalText(entry.text);
    if (!key) continue;
    const prior = byText.get(key);
    if (!prior) byText.set(key, { ...entry, evidenceRefs: uniqueRefs(entry.evidenceRefs) });
    else {
      prior.evidenceRefs = uniqueRefs([...prior.evidenceRefs, ...entry.evidenceRefs]);
      if (!prior.source.includes(entry.source)) prior.source = `${prior.source}+${entry.source}`;
    }
  }
  return [...byText.values()];
}

function dedupeNormalized(output: NormalizedModelOutput): NormalizedModelOutput {
  return {
    ...output,
    candidates: mergeCandidateEntries(output.candidates),
    negativeRisks: mergeRiskEntries(output.negativeRisks),
    counterexamples: mergeRiskEntries(output.counterexamples),
    alternatives: mergeAlternativeEntries(output.alternatives),
    evidence: mergeEvidenceAtoms(output.evidence),
    synthesis: mergeSynthesisEntries(output.synthesis),
    claims: uniqueStrings(output.claims),
    chosen: uniqueStrings(output.chosen),
  };
}

function normalizeSynthesisValue(value: unknown): DialecticalSynthesisEntry[] {
  const unwrapped = unwrapParsed(value);
  if (hasText(unwrapped)) return [{ text: cleanText(unwrapped), evidenceRefs: [], source: 'input' }];
  if (Array.isArray(unwrapped)) return unwrapped.flatMap((item) => normalizeSynthesisValue(item));
  if (!isObject(unwrapped)) return [];
  for (const key of ['synthesis', 'finalAnswer', 'answer', 'recommendation', 'resolution', 'plan', 'summary', 'content', 'text'] as const) {
    if (hasText(unwrapped[key])) {
      const evidenceRefs = evidenceAtomsFrom(unwrapped.evidence, 'synthesis').map((atom) => atom.id);
      return [{ text: cleanText(unwrapped[key]), evidenceRefs, source: 'input' }];
    }
  }
  return [];
}

function synthesisEvidenceAtoms(value: unknown): DialecticalEvidence[] {
  const unwrapped = unwrapParsed(value);
  if (Array.isArray(unwrapped)) return mergeEvidenceAtoms(unwrapped.flatMap((item) => synthesisEvidenceAtoms(item)));
  if (!isObject(unwrapped)) return [];
  return evidenceAtomsFrom(unwrapped.evidence, 'synthesis');
}

function candidateEntriesFor(value: unknown, source: string): { entries: DialecticalCandidateEntry[]; evidence: DialecticalEvidence[] } {
  const entries: DialecticalCandidateEntry[] = [];
  const evidence: DialecticalEvidence[] = [];
  for (const candidate of normalizeCandidateValue(value)) {
    const atoms = evidenceAtomsForCandidate(candidate);
    evidence.push(...atoms);
    entries.push({ candidate, evidenceRefs: atoms.map((atom) => atom.id), source });
  }
  return { entries: mergeCandidateEntries(entries), evidence: mergeEvidenceAtoms(evidence) };
}

function riskEntriesFor(value: unknown, source: string, perspective: 'negative' | 'counterexample'): { entries: DialecticalRiskEntry[]; evidence: DialecticalEvidence[] } {
  const entries: DialecticalRiskEntry[] = [];
  const evidence: DialecticalEvidence[] = [];
  for (const risk of normalizeRiskValue(value)) {
    const atoms = evidenceAtomsForRisk(risk, perspective);
    evidence.push(...atoms);
    entries.push({ risk, evidenceRefs: atoms.map((atom) => atom.id), source });
  }
  return { entries: mergeRiskEntries(entries), evidence: mergeEvidenceAtoms(evidence) };
}

function alternativeEntriesFor(value: unknown, source: string): { entries: DialecticalAlternativeEntry[]; evidence: DialecticalEvidence[] } {
  const entries: DialecticalAlternativeEntry[] = [];
  const evidence: DialecticalEvidence[] = [];
  for (const alternative of normalizeAlternativeValue(value)) {
    const atoms = evidenceAtomsForAlternative(alternative);
    evidence.push(...atoms);
    entries.push({ alternative, evidenceRefs: atoms.map((atom) => atom.id), source });
  }
  return { entries: mergeAlternativeEntries(entries), evidence: mergeEvidenceAtoms(evidence) };
}

function scalarStrings(value: unknown): string[] {
  if (hasText(value)) return [cleanText(value)];
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    if (hasText(item)) return [cleanText(item)];
    if (isObject(item)) {
      const text = firstText(item.text, item.claim, item.summary, item.title);
      return text ? [text] : [];
    }
    return [];
  });
}

function firstDeepText(value: unknown, keys: readonly string[], depth = 0): string {
  if (depth > 4 || value === null || value === undefined) return '';
  if (Array.isArray(value)) {
    for (const item of value) {
      const found = firstDeepText(item, keys, depth + 1);
      if (found) return found;
    }
    return '';
  }
  if (!isObject(value)) return '';
  for (const key of keys) if (hasText(value[key])) return cleanText(value[key]);
  for (const key of CONTAINER_KEYS) {
    const found = firstDeepText(value[key], keys, depth + 1);
    if (found) return found;
  }
  return '';
}

function countMatches(text: string, pattern: RegExp): number {
  return (text.match(pattern) || []).length;
}

export function stanceOfText(value: string): ModelStance {
  const text = value.toLowerCase();
  if (!text.trim()) return 'unknown';
  const negative = countMatches(text, /\b(?:fail(?:s|ed|ure)?|failing|unsafe|incorrect|broken|reject(?:ed)?|blocked?|not\s+(?:safe|correct|ready|working|recommended)|does\s+not\s+work|did\s+not\s+work|cannot\s+pass|high\s+risk|critical\s+risk|contradict(?:s|ion)?)\b/gi) +
    2 * countMatches(text, /\b(?:not\s+(?:safe|correct|ready|working|recommended)|does\s+not\s+work|did\s+not\s+work|cannot\s+pass)\b/gi) +
    countMatches(text, /실패|위험|반례|불가|부적합|모순/gi);
  const affirmative = countMatches(text, /\b(?:pass(?:es|ed)?|passing|safe|correct|works?|working|accept(?:ed)?|approved?|ready|no\s+(?:evidenced\s+)?risk|low\s+risk)\b/gi) +
    2 * countMatches(text, /\b(?:no\s+(?:evidenced\s+)?risk|works?\s+correctly|safe\s+to\s+(?:use|ship)|ready)\b/gi) +
    countMatches(text, /통과|안전|적합|가능/gi);
  if (negative > 0 && affirmative === 0) return 'negative';
  if (affirmative > 0 && negative === 0) return 'affirmative';
  if (affirmative > 0 && negative > 0) return affirmative === negative ? 'mixed' : affirmative > negative ? 'affirmative' : 'negative';
  return 'unknown';
}

export function normalizeModelOutput(value: unknown, label = 'model'): NormalizedModelOutput {
  if (Array.isArray(value)) {
    const merged = emptyNormalized(label);
    for (const [index, item] of value.entries()) {
      const part = normalizeModelOutput(item, `${label}:${index + 1}`);
      merged.candidates.push(...part.candidates);
      merged.negativeRisks.push(...part.negativeRisks);
      merged.counterexamples.push(...part.counterexamples);
      merged.alternatives.push(...part.alternatives);
      merged.evidence.push(...part.evidence);
      merged.synthesis.push(...part.synthesis);
      merged.claims.push(...part.claims);
      merged.chosen.push(...part.chosen);
      if (!merged.answer && part.answer) merged.answer = part.answer;
    }
    const deduped = dedupeNormalized(merged);
    return { ...deduped, stance: stanceOfText([deduped.answer, ...deduped.claims].join('\n')) };
  }

  const out = emptyNormalized(label);
  const candidateValues = [value, ...collectKeyed(value, ['candidates', 'positiveCandidates']).map((item) => item.value)];
  const candidateParts = candidateValues.map((item) => candidateEntriesFor(item, label));
  out.candidates = mergeCandidateEntries(candidateParts.flatMap((part) => part.entries));

  const riskValues = [value, ...collectKeyed(value, ['risks'])
    .filter((item) => !pathHasCounterexample(item.path))
    .map((item) => item.value)];
  const riskParts = riskValues.map((item) => riskEntriesFor(item, label, 'negative'));
  out.negativeRisks = mergeRiskEntries(riskParts.flatMap((part) => part.entries));

  const counterInputs: unknown[] = [];
  for (const item of collectKeyed(value, ['counterexample', 'counterexamples', 'counterexampleOut', 'counterexamplesOut', 'counterexampleOutput'])) {
    const raw = unwrapParsed(item.value);
    if (isObject(raw) && Array.isArray(raw.counterexamples)) counterInputs.push(raw.counterexamples);
    else counterInputs.push(raw);
  }
  for (const item of collectKeyed(value, ['risks']).filter((keyed) => pathHasCounterexample(keyed.path))) counterInputs.push(item.value);
  const counterParts = counterInputs.map((item) => riskEntriesFor(item, label, 'counterexample'));
  out.counterexamples = mergeRiskEntries(counterParts.flatMap((part) => part.entries));

  const reverseInputs = [value, ...collectKeyed(value, ['reverse', 'reverseOut', 'reverseOutput']).map((item) => item.value)];
  const reverseParts = reverseInputs.map((item) => extractReverseParts(item));
  const alternativeValues = [
    ...collectKeyed(value, ['alternatives', 'alternativePaths']).map((item) => item.value),
    ...reverseParts.flatMap((part) => part.alternatives),
  ];
  const alternativeParts = alternativeValues.map((item) => alternativeEntriesFor(item, label));
  out.alternatives = mergeAlternativeEntries(alternativeParts.flatMap((part) => part.entries));

  const evidenceInputs = collectKeyed(value, ['evidence', 'verification', 'testResults', 'tests', 'checks']).map((item) => item.value);
  const directEvidence = evidenceInputs.flatMap((item) => evidenceAtomsFrom(item, 'verification'));
  const reverseEvidence = reverseParts.flatMap((part) => part.evidence);
  out.evidence = mergeEvidenceAtoms([
    ...directEvidence,
    ...reverseEvidence,
    ...candidateParts.flatMap((part) => part.evidence),
    ...riskParts.flatMap((part) => part.evidence),
    ...counterParts.flatMap((part) => part.evidence),
    ...alternativeParts.flatMap((part) => part.evidence),
  ]);

  const answer = firstDeepText(value, ['answer', 'finalAnswer', 'content', 'text', 'plan', 'summary', 'recommendation']);
  out.answer = answer;
  const synthesisEntries: DialecticalSynthesisEntry[] = [];
  const synthesisEvidence: DialecticalEvidence[] = [];
  if (answer) synthesisEntries.push({ text: answer, evidenceRefs: [], source: label });
  for (const item of collectKeyed(value, ['synthesis'])) {
    synthesisEntries.push(...normalizeSynthesisValue(item.value).map((entry) => ({ ...entry, source: label })));
    synthesisEvidence.push(...synthesisEvidenceAtoms(item.value));
  }
  for (const reframed of reverseParts.flatMap((part) => part.reframed)) synthesisEntries.push({ text: `problem reframe: ${reframed}`, evidenceRefs: [], source: label });
  out.synthesis = mergeSynthesisEntries(synthesisEntries);
  out.evidence = mergeEvidenceAtoms([...out.evidence, ...synthesisEvidence]);

  const claimValues = collectKeyed(value, ['claims', 'conclusions', 'keyFindings']).flatMap((item) => scalarStrings(item.value));
  const scalarClaims = ['decision', 'recommendation', 'verdict']
    .map((key) => firstDeepText(value, [key]))
    .filter(hasText);
  out.claims = uniqueStrings([...claimValues, ...scalarClaims]);
  out.chosen = uniqueStrings(collectKeyed(value, ['chosen', 'selected', 'adopted']).flatMap((item) => scalarStrings(item.value)));
  out.stance = stanceOfText([out.answer, ...out.claims].join('\n'));
  return dedupeNormalized(out);
}

function mergeNormalizedOutputs(label: string, parts: NormalizedModelOutput[]): NormalizedModelOutput {
  const out = emptyNormalized(label);
  for (const part of parts) {
    out.candidates.push(...part.candidates);
    out.negativeRisks.push(...part.negativeRisks);
    out.counterexamples.push(...part.counterexamples);
    out.alternatives.push(...part.alternatives);
    out.evidence.push(...part.evidence);
    out.synthesis.push(...part.synthesis);
    out.claims.push(...part.claims);
    out.chosen.push(...part.chosen);
    if (!out.answer && part.answer) out.answer = part.answer;
  }
  const deduped = dedupeNormalized(out);
  return { ...deduped, stance: stanceOfText([deduped.answer, ...deduped.claims].join('\n')) };
}

function explicitInputNormalized(input: DialecticalSynthesisInput): NormalizedModelOutput {
  const out = emptyNormalized('input');
  const evidence: DialecticalEvidence[] = [];
  for (const key of ['positive', 'positiveOut', 'positiveOutput'] as const) {
    if (input[key] !== undefined) {
      const part = candidateEntriesFor(input[key], 'input');
      out.candidates.push(...part.entries);
      evidence.push(...part.evidence);
    }
  }
  for (const key of ['negative', 'negativeOut', 'negativeOutput'] as const) {
    if (input[key] !== undefined) {
      const part = riskEntriesFor(input[key], 'input', 'negative');
      out.negativeRisks.push(...part.entries);
      evidence.push(...part.evidence);
    }
  }
  for (const key of ['counterexample', 'counterexamples', 'counterexampleOut', 'counterexamplesOut', 'counterexampleOutput'] as const) {
    if (input[key] !== undefined) {
      const part = riskEntriesFor(input[key], 'input', 'counterexample');
      out.counterexamples.push(...part.entries);
      evidence.push(...part.evidence);
    }
  }
  for (const key of ['alternative', 'alternatives', 'alternativePaths'] as const) {
    if (input[key] !== undefined) {
      const part = alternativeEntriesFor(input[key], 'input');
      out.alternatives.push(...part.entries);
      evidence.push(...part.evidence);
      const reverse = extractReverseParts(input[key]);
      if (reverse.alternatives.length) {
        const reversePart = alternativeEntriesFor(reverse.alternatives, 'input');
        out.alternatives.push(...reversePart.entries);
        evidence.push(...reversePart.evidence);
      }
      evidence.push(...reverse.evidence);
      for (const reframed of reverse.reframed) out.synthesis.push({ text: `problem reframe: ${reframed}`, evidenceRefs: [], source: 'input' });
    }
  }
  for (const key of ['reverse', 'reverseOut', 'reverseOutput'] as const) {
    if (input[key] !== undefined && input[key] !== null) {
      const reverse = extractReverseParts(input[key]);
      const reversePart = alternativeEntriesFor(reverse.alternatives, 'input');
      out.alternatives.push(...reversePart.entries);
      evidence.push(...reversePart.evidence, ...reverse.evidence);
      for (const reframed of reverse.reframed) out.synthesis.push({ text: `problem reframe: ${reframed}`, evidenceRefs: [], source: 'input' });
    }
  }
  for (const key of ['verification', 'evidence', 'verificationOut', 'verificationOutput', 'evidenceLedger'] as const) {
    if (input[key] !== undefined) evidence.push(...evidenceAtomsFrom(input[key], 'verification'));
  }
  for (const key of ['synthesis', 'finalAnswer', 'answer', 'recommendation'] as const) {
    if (input[key] !== undefined) {
      out.synthesis.push(...normalizeSynthesisValue(input[key]));
      evidence.push(...synthesisEvidenceAtoms(input[key]));
    }
  }
  out.evidence = mergeEvidenceAtoms(evidence);
  return dedupeNormalized(out);
}

function refsBacked(refs: string[], evidenceMap: Map<string, DialecticalEvidence>): { evidenceBacked: boolean; verified: boolean } {
  let evidenceBacked = false;
  let verified = false;
  for (const ref of refs) {
    const atom = evidenceMap.get(ref);
    if (!atom) continue;
    evidenceBacked = evidenceBacked || atom.evidenceBacked;
    verified = verified || atom.verified;
  }
  return { evidenceBacked, verified };
}

function makeSection(
  perspective: DialecticalPerspective,
  items: DialecticalItem[],
  evidenceMap: Map<string, DialecticalEvidence>,
): DialecticalPerspectiveSection {
  const refs = uniqueRefs(items.flatMap((item) => item.evidenceRefs));
  const verifiedRefs = refs.filter((ref) => evidenceMap.get(ref)?.verified);
  return {
    perspective,
    title: SECTION_TITLES[perspective],
    items,
    evidenceRefs: refs,
    verifiedEvidenceRefs: verifiedRefs,
    summary: `${items.length} item(s); ${refs.length} evidence ref(s); ${verifiedRefs.length} verified evidence ref(s)`,
  };
}

function sectionsFromCombined(combined: NormalizedModelOutput, evidenceLedger: DialecticalEvidence[]): {
  sections: DialecticalPerspectiveSection[];
  perspectiveMap: Record<DialecticalPerspective, DialecticalPerspectiveSection>;
} {
  const evidenceMap = new Map(evidenceLedger.map((atom) => [atom.id, atom]));
  const positiveItems = combined.candidates.map((entry) => {
    const backing = refsBacked(entry.evidenceRefs, evidenceMap);
    const detail = [
      entry.candidate.why ? `why: ${entry.candidate.why}` : '',
      entry.candidate.verify ? `verify: ${entry.candidate.verify}` : '',
      entry.candidate.risk ? `risk: ${entry.candidate.risk}` : '',
    ].filter(Boolean).join('; ');
    return {
      id: entry.candidate.id,
      perspective: 'positive' as const,
      text: entry.candidate.idea,
      ...(detail ? { detail } : {}),
      evidenceRefs: entry.evidenceRefs,
      ...backing,
      source: entry.source,
    };
  });
  const negativeItems = combined.negativeRisks.map((entry) => {
    const backing = refsBacked(entry.evidenceRefs, evidenceMap);
    return {
      id: entry.risk.id,
      perspective: 'negative' as const,
      text: entry.risk.claim,
      ...(entry.risk.fix ? { detail: `fix: ${entry.risk.fix}` } : {}),
      evidenceRefs: entry.evidenceRefs,
      ...backing,
      severity: entry.risk.severity,
      source: entry.source,
    };
  });
  const counterexampleItems = combined.counterexamples.map((entry) => {
    const backing = refsBacked(entry.evidenceRefs, evidenceMap);
    return {
      id: entry.risk.id,
      perspective: 'counterexample' as const,
      text: entry.risk.claim,
      ...(entry.risk.repro ? { detail: `repro: ${entry.risk.repro}` } : {}),
      evidenceRefs: entry.evidenceRefs,
      ...backing,
      severity: entry.risk.severity,
      source: entry.source,
    };
  });
  const alternativeItems = combined.alternatives.map((entry) => {
    const backing = refsBacked(entry.evidenceRefs, evidenceMap);
    return {
      id: entry.alternative.id,
      perspective: 'alternative' as const,
      text: entry.alternative.text,
      evidenceRefs: entry.evidenceRefs,
      ...backing,
      concrete: entry.alternative.concrete,
      source: entry.source,
    };
  });
  const verificationItems = combined.evidence.map((atom) => ({
    id: atom.id,
    perspective: 'verification' as const,
    text: atom.text,
    detail: `${atom.tier}${atom.exitCode !== undefined ? ` exit=${atom.exitCode ?? 'null'}` : ''}${atom.ok !== undefined ? ` ok=${atom.ok}` : ''}`,
    evidenceRefs: [atom.id],
    evidenceBacked: atom.evidenceBacked,
    verified: atom.verified,
    source: atom.sourceId || atom.sourcePerspective || 'verification',
  }));
  const synthesisItems = combined.synthesis.map((entry, index) => {
    const backing = refsBacked(entry.evidenceRefs, evidenceMap);
    return {
      id: stableId('S', `${index}|${entry.text}`),
      perspective: 'synthesis' as const,
      text: entry.text,
      evidenceRefs: entry.evidenceRefs,
      ...backing,
      source: entry.source,
    };
  });
  const sections = [
    makeSection('positive', positiveItems, evidenceMap),
    makeSection('negative', negativeItems, evidenceMap),
    makeSection('counterexample', counterexampleItems, evidenceMap),
    makeSection('alternative', alternativeItems, evidenceMap),
    makeSection('verification', verificationItems, evidenceMap),
    makeSection('synthesis', synthesisItems, evidenceMap),
  ];
  const perspectiveMap = Object.fromEntries(sections.map((section) => [section.perspective, section])) as Record<DialecticalPerspective, DialecticalPerspectiveSection>;
  return { sections, perspectiveMap };
}

function firstDefined(...values: unknown[]): unknown {
  return values.find((value) => value !== undefined);
}

export function normalizeDialecticalInput(input: DialecticalSynthesisInput = {}): NormalizedDialecticalInput {
  const explicit = explicitInputNormalized(input);
  const singleSource = firstDefined(input.singleModel, input.single, input.singleOutput, input.singleModelOutput);
  const multiSource = firstDefined(input.multiModel, input.multi, input.multiOutput, input.multiModelOutput);
  const single = singleSource === undefined ? emptyNormalized('single_model') : normalizeModelOutput(singleSource, 'single_model');
  const multi = multiSource === undefined ? emptyNormalized('multi_model') : normalizeModelOutput(multiSource, 'multi_model');
  const combined = mergeNormalizedOutputs('combined', [explicit, multi, single]);
  const evidenceLedger = mergeEvidenceAtoms([...explicit.evidence, ...multi.evidence, ...single.evidence]);
  const shaped = sectionsFromCombined(combined, evidenceLedger);
  return { input: explicit, singleModel: single, multiModel: multi, combined, sections: shaped.sections, perspectiveMap: shaped.perspectiveMap, evidenceLedger };
}

export function organizeDialecticalPerspectives(input: DialecticalSynthesisInput = {}): DialecticalPerspectiveSection[] {
  return normalizeDialecticalInput(input).sections;
}

function claimTokens(value: string): Set<string> {
  const tokens = value.toLowerCase().match(/[\p{L}\p{N}]{3,}/gu) || [];
  return new Set(tokens.filter((token) => !CLAIM_STOPWORDS.has(token)));
}

function similarText(left: string, right: string): boolean {
  const a = canonicalText(left);
  const b = canonicalText(right);
  if (!a || !b) return false;
  if (a === b) return true;
  if (Math.min(a.length, b.length) >= 12 && (a.includes(b) || b.includes(a))) return true;
  const leftTokens = claimTokens(a);
  const rightTokens = claimTokens(b);
  if (!leftTokens.size || !rightTokens.size) return false;
  const overlap = [...leftTokens].filter((token) => rightTokens.has(token)).length;
  return overlap >= 2 && overlap / Math.min(leftTokens.size, rightTokens.size) >= 0.55;
}

function sameRisk(left: DialecticalRiskEntry, right: DialecticalRiskEntry): boolean {
  return left.risk.id === right.risk.id || similarText(left.risk.claim, right.risk.claim);
}

function sameCandidate(left: DialecticalCandidateEntry, right: DialecticalCandidateEntry): boolean {
  return left.candidate.id === right.candidate.id || similarText(left.candidate.idea, right.candidate.idea);
}

function sameAlternative(left: DialecticalAlternativeEntry, right: DialecticalAlternativeEntry): boolean {
  return left.alternative.id === right.alternative.id || similarText(left.alternative.text, right.alternative.text);
}

function addIdentityConflicts<T>(
  contradictions: DialecticalContradiction[],
  singleEntries: T[],
  multiEntries: T[],
  topic: DialecticalContradiction['topic'],
  select: {
    id: (entry: T) => string;
    text: (entry: T) => string;
    refs: (entry: T) => string[];
    severity?: (entry: T) => Severity;
  },
): void {
  const seen = new Set<string>();
  for (const single of singleEntries) {
    for (const multi of multiEntries) {
      const id = select.id(single);
      if (!id || id !== select.id(multi) || similarText(select.text(single), select.text(multi))) continue;
      const pairKey = `${topic}|${id}|${canonicalText(select.text(single))}|${canonicalText(select.text(multi))}`;
      if (seen.has(pairKey)) continue;
      seen.add(pairKey);
      const singleSeverity = select.severity ? select.severity(single) : 'med';
      const multiSeverity = select.severity ? select.severity(multi) : 'med';
      contradictions.push(makeContradiction({
        kind: 'direct_conflict',
        topic,
        severity: severityRank(singleSeverity) >= severityRank(multiSeverity) ? singleSeverity : multiSeverity,
        summary: `${topic} ${id} has conflicting single-model and multi-model content`,
        singleModel: select.text(single),
        multiModel: select.text(multi),
        evidenceRefs: uniqueRefs([...select.refs(single), ...select.refs(multi)]),
        rescued: false,
        resolution: 'compare the conflicting claims against executed verification before choosing the final synthesis',
      }));
    }
  }
}

function contradictionId(kind: DialecticalContradiction['kind'], topic: DialecticalContradiction['topic'], left: string, right: string): string {
  return stableId('C', `${kind}|${topic}|${canonicalText(left)}|${canonicalText(right)}`);
}

function makeContradiction(input: Omit<DialecticalContradiction, 'id'>): DialecticalContradiction {
  return { ...input, id: contradictionId(input.kind, input.topic, input.singleModel || '', input.multiModel || input.summary) };
}

function dedupeContradictions(values: DialecticalContradiction[]): DialecticalContradiction[] {
  const out: DialecticalContradiction[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    const key = `${value.kind}|${value.topic}|${canonicalText(value.singleModel || value.multiModel || value.summary)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(value);
  }
  return out;
}

function evidenceBackedRiskEntries(entries: DialecticalRiskEntry[]): DialecticalRiskEntry[] {
  return entries.filter((entry) => isEvidenceBackedRisk(entry.risk));
}

function crossCheckNormalized(singleModel: NormalizedModelOutput, multiModel: NormalizedModelOutput): DialecticalCrossCheck {
  const contradictions: DialecticalContradiction[] = [];
  if ((singleModel.stance === 'affirmative' && multiModel.stance === 'negative') || (singleModel.stance === 'negative' && multiModel.stance === 'affirmative')) {
    contradictions.push(makeContradiction({
      kind: 'direct_conflict',
      topic: 'verdict',
      severity: 'high',
      summary: `single-model verdict is ${singleModel.stance} while multi-model verdict is ${multiModel.stance}`,
      singleModel: singleModel.answer || singleModel.stance,
      multiModel: multiModel.answer || multiModel.stance,
      evidenceRefs: uniqueRefs([...singleModel.evidence, ...multiModel.evidence].filter((atom) => atom.verified).map((atom) => atom.id)),
      rescued: false,
      resolution: 'resolve by executed tests and reproducible counterexample evidence before final synthesis',
    }));
  }

  const allSingleRisks = mergeRiskEntries([...singleModel.counterexamples, ...singleModel.negativeRisks]);
  const allMultiRisks = mergeRiskEntries([...multiModel.counterexamples, ...multiModel.negativeRisks]);
  addIdentityConflicts(contradictions, allSingleRisks, allMultiRisks, 'counterexample', {
    id: (entry) => entry.risk.id,
    text: (entry) => entry.risk.claim,
    refs: (entry) => entry.evidenceRefs,
    severity: (entry) => entry.risk.severity,
  });
  const singleRisks = allSingleRisks.filter((entry) => evidenceBackedRiskEntries([entry]).length > 0);
  const multiRisks = allMultiRisks.filter((entry) => evidenceBackedRiskEntries([entry]).length > 0);
  for (const entry of singleRisks) {
    if (!multiRisks.some((candidate) => sameRisk(entry, candidate))) {
      contradictions.push(makeContradiction({
        kind: 'missing_in_multi_model',
        topic: 'counterexample',
        severity: entry.risk.severity,
        summary: `evidence-backed counterexample ${entry.risk.id} appears in the single-model output but not in evidence-backed multi-model output`,
        singleModel: entry.risk.claim,
        evidenceRefs: entry.evidenceRefs,
        rescued: true,
        resolution: 'carry the counterexample and its evidence into the synthesis brief unless stronger executed evidence refutes it',
      }));
    }
  }
  for (const entry of multiRisks) {
    if (!singleRisks.some((candidate) => sameRisk(entry, candidate))) {
      contradictions.push(makeContradiction({
        kind: 'missing_in_single_model',
        topic: 'counterexample',
        severity: entry.risk.severity,
        summary: `evidence-backed counterexample ${entry.risk.id} appears in the multi-model output but not in evidence-backed single-model output`,
        multiModel: entry.risk.claim,
        evidenceRefs: entry.evidenceRefs,
        rescued: true,
        resolution: 'rescue the counterexample and its evidence into the final answer instead of trusting the single-model omission',
      }));
    }
  }

  addIdentityConflicts(contradictions, singleModel.alternatives, multiModel.alternatives, 'alternative', {
    id: (entry) => entry.alternative.id,
    text: (entry) => entry.alternative.text,
    refs: (entry) => entry.evidenceRefs,
  });
  const singleAlternatives = singleModel.alternatives.filter((entry) => entry.alternative.concrete);
  const multiAlternatives = multiModel.alternatives.filter((entry) => entry.alternative.concrete);
  for (const entry of singleAlternatives) {
    if (!multiAlternatives.some((candidate) => sameAlternative(entry, candidate))) {
      contradictions.push(makeContradiction({
        kind: 'missing_in_multi_model',
        topic: 'alternative',
        severity: 'med',
        summary: `concrete alternative ${entry.alternative.id} appears only in the single-model output`,
        singleModel: entry.alternative.text,
        evidenceRefs: entry.evidenceRefs,
        rescued: true,
        resolution: 'keep the concrete alternative visible as an implementation option or rebut it with evidence',
      }));
    }
  }
  for (const entry of multiAlternatives) {
    if (!singleAlternatives.some((candidate) => sameAlternative(entry, candidate))) {
      contradictions.push(makeContradiction({
        kind: 'missing_in_single_model',
        topic: 'alternative',
        severity: 'med',
        summary: `concrete alternative ${entry.alternative.id} appears only in the multi-model output`,
        multiModel: entry.alternative.text,
        evidenceRefs: entry.evidenceRefs,
        rescued: true,
        resolution: 'rescue the concrete alternative into the synthesis brief instead of losing it in the single-model answer',
      }));
    }
  }

  addIdentityConflicts(contradictions, singleModel.candidates, multiModel.candidates, 'candidate', {
    id: (entry) => entry.candidate.id,
    text: (entry) => entry.candidate.idea,
    refs: (entry) => entry.evidenceRefs,
  });
  const singleCandidates = singleModel.candidates.filter((entry) => entry.evidenceRefs.length > 0);
  const multiCandidates = multiModel.candidates.filter((entry) => entry.evidenceRefs.length > 0);
  for (const entry of singleCandidates) {
    if (!multiCandidates.some((candidate) => sameCandidate(entry, candidate))) {
      contradictions.push(makeContradiction({
        kind: 'missing_in_multi_model',
        topic: 'candidate',
        severity: 'low',
        summary: `sourced candidate ${entry.candidate.id} appears only in the single-model output`,
        singleModel: entry.candidate.idea,
        evidenceRefs: entry.evidenceRefs,
        rescued: true,
        resolution: 'retain the sourced candidate or reject it explicitly with stronger evidence',
      }));
    }
  }
  for (const entry of multiCandidates) {
    if (!singleCandidates.some((candidate) => sameCandidate(entry, candidate))) {
      contradictions.push(makeContradiction({
        kind: 'missing_in_single_model',
        topic: 'candidate',
        severity: 'low',
        summary: `sourced candidate ${entry.candidate.id} appears only in the multi-model output`,
        multiModel: entry.candidate.idea,
        evidenceRefs: entry.evidenceRefs,
        rescued: true,
        resolution: 'retain the sourced candidate or reject it explicitly with stronger evidence',
      }));
    }
  }

  const verifiedSingle = singleModel.evidence.filter((atom) => atom.verified);
  const verifiedMulti = multiModel.evidence.filter((atom) => atom.verified);
  const accountedEvidenceRefs = new Set(contradictions
    .filter((item) => item.topic !== 'verdict')
    .flatMap((item) => item.evidenceRefs));
  for (const atom of verifiedSingle) {
    if (!accountedEvidenceRefs.has(atom.id) && !verifiedMulti.some((candidate) => similarText(candidate.text, atom.text))) {
      contradictions.push(makeContradiction({
        kind: 'missing_in_multi_model',
        topic: 'verification',
        severity: 'high',
        summary: `verified evidence ${atom.id} is absent or unverified in the multi-model output`,
        singleModel: atom.text,
        evidenceRefs: [atom.id],
        rescued: true,
        resolution: 'copy the verified evidence into the evidence ledger and final-answer requirements',
      }));
    }
  }
  for (const atom of verifiedMulti) {
    if (!accountedEvidenceRefs.has(atom.id) && !verifiedSingle.some((candidate) => similarText(candidate.text, atom.text))) {
      contradictions.push(makeContradiction({
        kind: 'missing_in_single_model',
        topic: 'verification',
        severity: 'high',
        summary: `verified evidence ${atom.id} is absent or unverified in the single-model output`,
        multiModel: atom.text,
        evidenceRefs: [atom.id],
        rescued: true,
        resolution: 'copy the verified evidence into the evidence ledger and final-answer requirements',
      }));
    }
  }

  const unique = dedupeContradictions(contradictions);
  return {
    singleModel,
    multiModel,
    contradictions: unique,
    missingInSingleModel: unique.filter((item) => item.kind === 'missing_in_single_model'),
    missingInMultiModel: unique.filter((item) => item.kind === 'missing_in_multi_model'),
    directConflicts: unique.filter((item) => item.kind === 'direct_conflict'),
    hasContradictions: unique.length > 0,
  };
}

export function crossCheckModelOutputs(singleModel: unknown, multiModel: unknown): DialecticalCrossCheck {
  return crossCheckNormalized(normalizeModelOutput(singleModel, 'single_model'), normalizeModelOutput(multiModel, 'multi_model'));
}

function looksLikeSections(value: unknown): value is DialecticalPerspectiveSection[] {
  return Array.isArray(value) && value.every((item) => isObject(item) && typeof item.perspective === 'string' && Array.isArray(item.items));
}

export function rescueEvidenceBackedFindings(input: DialecticalSynthesisInput | DialecticalPerspectiveSection[] | DialecticalSynthesisBrief): DialecticalRescue[] {
  const sections = looksLikeSections(input)
    ? input
    : looksLikeSections((input as DialecticalSynthesisBrief).perspectives)
      ? (input as DialecticalSynthesisBrief).perspectives
      : organizeDialecticalPerspectives(input as DialecticalSynthesisInput);
  const rescued: DialecticalRescue[] = [];
  for (const section of sections) {
    for (const item of section.items) {
      if ((section.perspective === 'counterexample' || section.perspective === 'negative') && item.evidenceBacked) {
        rescued.push({
          id: stableId('RSC', `counterexample|${canonicalText(item.text)}`),
          kind: 'counterexample',
          text: item.text,
          reason: 'evidence-backed counterexample must survive synthesis',
          evidenceRefs: item.evidenceRefs,
          evidenceBacked: item.evidenceBacked,
          verified: item.verified,
          source: item.source,
        });
      }
      if (section.perspective === 'alternative' && item.concrete) {
        rescued.push({
          id: stableId('RSC', `alternative|${canonicalText(item.text)}`),
          kind: 'alternative',
          text: item.text,
          reason: 'concrete alternative must remain visible in the final answer',
          evidenceRefs: item.evidenceRefs,
          evidenceBacked: item.evidenceBacked,
          verified: item.verified,
          concrete: true,
          source: item.source,
        });
      }
      if (section.perspective === 'verification' && item.verified) {
        rescued.push({
          id: stableId('RSC', `evidence|${canonicalText(item.text)}`),
          kind: 'evidence',
          text: item.text,
          reason: 'verified evidence must be copied into the final answer evidence ledger',
          evidenceRefs: item.evidenceRefs,
          evidenceBacked: item.evidenceBacked,
          verified: true,
          source: item.source,
        });
      }
      if (section.perspective === 'positive' && item.evidenceBacked) {
        rescued.push({
          id: stableId('RSC', `candidate|${canonicalText(item.text)}`),
          kind: 'candidate',
          text: item.text,
          reason: 'sourced positive candidate must not be dropped silently',
          evidenceRefs: item.evidenceRefs,
          evidenceBacked: item.evidenceBacked,
          verified: item.verified,
          source: item.source,
        });
      }
    }
  }
  const byKey = new Map<string, DialecticalRescue>();
  for (const item of rescued) {
    const key = `${item.kind}|${canonicalText(item.text)}`;
    if (!byKey.has(key)) byKey.set(key, item);
  }
  return [...byKey.values()];
}

function markRescuedContradictions(contradictions: DialecticalContradiction[], rescued: DialecticalRescue[]): DialecticalContradiction[] {
  return contradictions.map((contradiction) => {
    const text = contradiction.multiModel || contradiction.singleModel || '';
    const found = rescued.some((item) => similarText(item.text, text));
    return found ? { ...contradiction, rescued: true } : contradiction;
  });
}

function itemLine(item: DialecticalItem): string {
  const evidence = item.evidenceRefs.length ? ` [evidence: ${item.evidenceRefs.join(', ')}]` : '';
  const markers = [
    item.verified ? 'verified' : '',
    item.evidenceBacked && !item.verified ? 'evidence-backed' : '',
    item.concrete ? 'concrete' : '',
    item.severity ? `severity=${item.severity}` : '',
  ].filter(Boolean).join('; ');
  return `- ${item.id}: ${item.text}${markers ? ` (${markers})` : ''}${evidence}${item.detail ? `\n  detail: ${item.detail}` : ''}`;
}

function contradictionLine(item: DialecticalContradiction): string {
  const sides = [item.singleModel ? `single: ${item.singleModel}` : '', item.multiModel ? `multi: ${item.multiModel}` : ''].filter(Boolean).join(' | ');
  return `- ${item.id} [${item.kind}/${item.topic}/severity=${item.severity}] ${item.summary}${sides ? `\n  ${sides}` : ''}\n  resolution: ${item.resolution}${item.evidenceRefs.length ? ` [evidence: ${item.evidenceRefs.join(', ')}]` : ''}`;
}

function rescueLine(item: DialecticalRescue): string {
  return `- ${item.id} [${item.kind}] ${item.text}\n  reason: ${item.reason}${item.evidenceRefs.length ? ` [evidence: ${item.evidenceRefs.join(', ')}]` : ''}`;
}

function buildBriefText(
  goal: string,
  sections: DialecticalPerspectiveSection[],
  contradictions: DialecticalContradiction[],
  rescued: DialecticalRescue[],
  evidenceLedger: DialecticalEvidence[],
  guardrails: string[],
): string {
  const lines: string[] = [`# Dialectical Synthesis Brief`, '', `Goal: ${goal}`, ''];
  sections.forEach((section, index) => {
    lines.push(`## ${index + 1}. ${section.title}`, '');
    lines.push(section.summary);
    if (!section.items.length) lines.push('- (no items supplied)');
    for (const item of section.items) lines.push(itemLine(item));
    lines.push('');
  });
  lines.push('## Cross-Model Contradictions', '');
  if (!contradictions.length) lines.push('- (none detected)');
  for (const item of contradictions) lines.push(contradictionLine(item));
  lines.push('', '## Rescued Evidence-Backed Findings', '');
  if (!rescued.length) lines.push('- (none required)');
  for (const item of rescued) lines.push(rescueLine(item));
  lines.push('', '## Evidence Ledger', '');
  if (!evidenceLedger.length) lines.push('- (no evidence supplied)');
  for (const atom of evidenceLedger) {
    lines.push(`- ${atom.id} [${atom.tier}; verified=${atom.verified}; evidenceBacked=${atom.evidenceBacked}] ${atom.text}`);
  }
  lines.push('', '## Final Answer Guardrails', '');
  for (const item of guardrails) lines.push(`- ${item}`);
  return `${lines.join('\n')}\n`;
}

export function buildDialecticalSynthesisBrief(input: DialecticalSynthesisInput = {}): DialecticalSynthesisBrief {
  const normalized = normalizeDialecticalInput(input);
  const sections = normalized.sections.map((section) => ({
    ...section,
    items: section.items.map((item) => ({ ...item, evidenceRefs: [...item.evidenceRefs] })),
    evidenceRefs: [...section.evidenceRefs],
    verifiedEvidenceRefs: [...section.verifiedEvidenceRefs],
  }));
  const perspectiveMap = Object.fromEntries(sections.map((section) => [section.perspective, section])) as Record<DialecticalPerspective, DialecticalPerspectiveSection>;
  const cross = crossCheckNormalized(normalized.singleModel, normalized.multiModel);
  const rescued = rescueEvidenceBackedFindings(sections);
  const contradictions = markRescuedContradictions(cross.contradictions, rescued);
  const verifiedEvidence = normalized.evidenceLedger.filter((atom) => atom.verified);
  const evidenceRefs = normalized.evidenceLedger.filter((atom) => atom.evidenceBacked).map((atom) => atom.id);
  const guardrailItem: DialecticalItem = {
    id: 'SYNTHESIS-GUARD',
    perspective: 'synthesis',
    text: 'Final synthesis must choose by evidence weight while explicitly preserving verified evidence, evidence-backed counterexamples, and concrete alternatives.',
    evidenceRefs,
    evidenceBacked: evidenceRefs.length > 0,
    verified: verifiedEvidence.length > 0,
    source: 'dialectical-synthesizer',
  };
  perspectiveMap.synthesis.items.push(guardrailItem);
  perspectiveMap.synthesis.evidenceRefs = uniqueRefs([...perspectiveMap.synthesis.evidenceRefs, ...evidenceRefs]);
  perspectiveMap.synthesis.verifiedEvidenceRefs = uniqueRefs([...perspectiveMap.synthesis.verifiedEvidenceRefs, ...verifiedEvidence.map((atom) => atom.id)]);
  perspectiveMap.synthesis.summary = `${perspectiveMap.synthesis.items.length} item(s); ${perspectiveMap.synthesis.evidenceRefs.length} evidence ref(s); ${perspectiveMap.synthesis.verifiedEvidenceRefs.length} verified evidence ref(s)`;

  const mustIncludeItems = rescued.filter((item) => item.kind === 'counterexample' || item.kind === 'alternative' || item.kind === 'evidence');
  const mustInclude = mustIncludeItems.map((item) => `Include ${item.kind} ${item.id}: ${item.text}${item.evidenceRefs.length ? ` [evidence: ${item.evidenceRefs.join(', ')}]` : ''}`);
  const finalAnswerGuardrails = [
    'Use executed tests and reproducible counterexamples above sourced claims and speculation; never decide by majority vote.',
    'Do not drop verified evidence: every executed-test or reproducible-counterexample ledger entry must be included or explicitly rebutted with stronger executed evidence.',
    'When single-model and multi-model outputs conflict, disclose the contradiction and resolve it by evidence weight rather than fluency.',
    'Carry forward every rescued evidence-backed counterexample and concrete alternative, or reject it with a concrete evidence-backed reason.',
  ];
  const goal = hasText(input.goal) ? cleanText(input.goal) : '(unspecified goal)';
  const briefText = buildBriefText(goal, sections, contradictions, rescued, normalized.evidenceLedger, finalAnswerGuardrails);
  return {
    schemaVersion: DIALECTICAL_SYNTHESIS_SCHEMA_VERSION,
    goal,
    perspectives: sections,
    sections,
    perspectiveMap,
    positive: perspectiveMap.positive,
    negative: perspectiveMap.negative,
    counterexample: perspectiveMap.counterexample,
    alternative: perspectiveMap.alternative,
    verification: perspectiveMap.verification,
    synthesis: perspectiveMap.synthesis,
    contradictions,
    rescued,
    evidenceLedger: normalized.evidenceLedger,
    verifiedEvidence,
    mustIncludeItems,
    mustInclude,
    finalAnswerGuardrails,
    briefText,
    markdown: briefText,
  };
}

export function synthesizeDialectical(input: DialecticalSynthesisInput = {}): DialecticalSynthesisBrief {
  return buildDialecticalSynthesisBrief(input);
}

export const synthesize = synthesizeDialectical;

export function buildSynthesisBrief(input: DialecticalSynthesisInput = {}): DialecticalSynthesisBrief {
  return buildDialecticalSynthesisBrief(input);
}

export function organizePerspectives(input: DialecticalSynthesisInput = {}): DialecticalPerspectiveSection[] {
  return organizeDialecticalPerspectives(input);
}

export function crossCheck(singleModel: unknown, multiModel: unknown): DialecticalCrossCheck {
  return crossCheckModelOutputs(singleModel, multiModel);
}

export function rescueEvidenceBackedItems(input: DialecticalSynthesisInput | DialecticalPerspectiveSection[] | DialecticalSynthesisBrief): DialecticalRescue[] {
  return rescueEvidenceBackedFindings(input);
}

export class DialecticalSynthesizer {
  organize(input: DialecticalSynthesisInput = {}): DialecticalPerspectiveSection[] {
    return organizeDialecticalPerspectives(input);
  }

  crossCheck(singleModel: unknown, multiModel: unknown): DialecticalCrossCheck {
    return crossCheckModelOutputs(singleModel, multiModel);
  }

  rescue(input: DialecticalSynthesisInput | DialecticalPerspectiveSection[] | DialecticalSynthesisBrief): DialecticalRescue[] {
    return rescueEvidenceBackedFindings(input);
  }

  buildSynthesisBrief(input: DialecticalSynthesisInput = {}): DialecticalSynthesisBrief {
    return buildDialecticalSynthesisBrief(input);
  }

  synthesize(input: DialecticalSynthesisInput = {}): DialecticalSynthesisBrief {
    return buildDialecticalSynthesisBrief(input);
  }
}
