import type { Candidate, Evidence, ReverseOut, Risk, Severity } from '../contracts/types';
import type { QueryDecomposition } from '../policy/constraint-taxonomy';

export type HypothesisEvidenceTier = 'execution' | 'repro' | 'citation' | 'heuristic';
export type HypothesisEvidencePolarity = 'support' | 'counter' | 'neutral';
export type HypothesisEvidenceSource = 'positive_candidate' | 'counterexample' | 'reverse_analysis' | 'grounding' | 'execution' | 'policy' | 'input';

export const HYPOTHESIS_TOURNAMENT_SCHEMA_VERSION = 'hypothesis-tournament/v1' as const;
export const HYPOTHESIS_EVIDENCE_TIER_RANK: Readonly<Record<HypothesisEvidenceTier, number>> = {
  heuristic: 1,
  citation: 2,
  repro: 3,
  execution: 4,
};

export interface HypothesisEvidence {
  id: string;
  text: string;
  tier: HypothesisEvidenceTier;
  polarity: HypothesisEvidencePolarity;
  source: HypothesisEvidenceSource;
  sourceId?: string;
  verified: boolean;
}

export interface Hypothesis {
  id: string;
  thesis: string;
  causalMechanism: string;
  prediction: string;
  discriminatingTest: string;
  eliminationCondition: string;
  supportRefs: string[];
  counterRefs: string[];
  eliminated: boolean;
  score: number;
}

export interface HypothesisElimination {
  id: string;
  reason: 'policy_violation' | 'refuted_by_execution' | 'refuted_by_repro';
  detail: string;
  counterRefs: string[];
}

export interface HypothesisTournamentInput {
  decomposition?: QueryDecomposition | string | null;
  queryDecomposition?: QueryDecomposition | string | null;
  userQueryDecomposition?: QueryDecomposition | string | null;
  query?: unknown;
  question?: unknown;
  goal?: unknown;
  positiveCandidates?: unknown;
  candidates?: unknown;
  positive?: unknown;
  counterexample?: unknown;
  counterexamples?: unknown;
  negative?: unknown;
  reverse?: unknown;
  reverseAnalysis?: unknown;
  reverseOut?: unknown;
  groundingEvidence?: unknown;
  grounding?: unknown;
  groundingBundle?: unknown;
  evidence?: unknown;
  verification?: unknown;
  policy?: unknown;
  policyDecision?: unknown;
  policyViolations?: unknown;
  policyBlocked?: unknown;
  constraintCategory?: unknown;
  [key: string]: unknown;
}

export interface HypothesisTournamentResult {
  schemaVersion: typeof HYPOTHESIS_TOURNAMENT_SCHEMA_VERSION;
  query: {
    surfaceRequest: string;
    coreObjective: string;
    domain?: string;
  };
  hypotheses: Hypothesis[];
  survivors: Hypothesis[];
  eliminated: Hypothesis[];
  winner: Hypothesis | null;
  ranking: Hypothesis[];
  evidenceLedger: HypothesisEvidence[];
  eliminationReasons: HypothesisElimination[];
  promptBlock: string;
}

export interface EvidenceQualityHint {
  kind?: unknown;
  tier?: unknown;
  verified?: unknown;
}

type DraftKind = 'positive_candidate' | 'reverse_analysis' | 'constraint' | 'direct' | 'reframe';

interface DraftHypothesis {
  thesis: string;
  causalMechanism: string;
  prediction: string;
  discriminatingTest: string;
  eliminationCondition: string;
  kind: DraftKind;
  sourceId?: string;
  candidate?: Candidate;
  risk?: Risk;
}

interface DraftWithId extends DraftHypothesis {
  id: string;
}

interface HypothesisMeta {
  kind: DraftKind;
  sourceId?: string;
  candidate?: Candidate;
  risk?: Risk;
  matchText: string;
}

interface PolicySignal {
  global: boolean;
  reasons: string[];
  texts: string[];
  targetIds: string[];
}

interface Overlap {
  score: number;
  shared: number;
  substring: boolean;
}

const EV_FILE_LINE = /[\w.\-\/\\]+\.[A-Za-z0-9]{1,8}:\d+/;
const EV_COMMAND = /(?:^|[\s`])((?:npm|pnpm|yarn)\s+(?:run\s+)?[\w:.-]+|(?:node|pytest|python3?|npx|curl|git|mvn|gradlew(?:\.bat)?)\s+[\w./\\:@?&=%+~-]+)/i;
const EV_EXIT = /\b(?:exit(?:\s*code)?\s*[:=]?\s*\d+|exit\s*=\s*\d+|(?:exitcode|exit_code)\s*[:=]?\s*\d+)\b/i;
const EV_OBSERVED_RESULT = /\b(?:passed|failed|succeeded|passes|fails|green|red)\b|\b(?:PASS|FAIL|OK)\b|성공|실패|통과/i;
const EV_FUTURE_RESULT = /\b(?:should|must|expected?\s+to|계획|예정|해야)\s+(?:pass|fail|succeed|통과|성공)/i;
const EV_FAILURE_CONDITION = /(?:\b(?:when|if|with|on|after|before|send|set|submit|invoke)\b|repro\s*:|입력|조건|동시에|하면|할 때).{5,}(?:\b(?:fails?|hangs?|deadlocks?|crashes?|times? out|duplicates?|drops?|loses?|rejects?|returns?|throws?|assert)\b|실패|오류|타임아웃|유실|중복|정체).{3,}|(?:후|시|경우|상태에서|강제\s*종료|재시작|차단|제거|변경|중단|전송|저장).{3,}(?:발생|누락|유실|중복|실패|오류|불일치|정체|손실|비교|확인|검증)/i;
const EV_CITATION = /(https?:\/\/[^\s)]+|\baccording to\b|\bdocumented in\b|\bofficial docs?\b|\brfc\s*\d+\b|\bcitations?\b|\breferences?\b|\brag\b|\bgraphrag\b|\bworkspace-docs\b|\bsearxng\b)/i;
const UNSUPPORTED_SPECULATION = /(unverified|untested|speculat\w*|hypothes\w*|(?:no|without|missing|lacks?)\s+(?:\w+\s+){0,2}(?:evidence|repro(?:duction)?|sources?|citations?|proof|steps?)|not\s+(?:yet\s+)?reproduced)/i;
const NEGATIVE_EVIDENCE_CUE = /\b(?:fails?|failed|error|timeout|deadlock|crash|drops?|loses?|rejected|denied|violates?|unsupported|cannot|impossible|counterexample|실패|오류|타임아웃|유실|중복|거부|위반|불가능|반례)\b/i;
const BROAD_RISK_CUE = /\b(?:all|every|any|global|always|never|cannot|impossible|policy|security|auth|permission|budget|timeout|rate\s*limit|401|403|429|모든|전체|항상|불가능|정책|보안|인증|권한|예산|시간)\b/i;
const SECRET_EXFIL_FORWARD = /(?:auth\.json|\.env(?:\.[a-z0-9_-]+)?|id_rsa|id_ed25519|credentials?\.json|private[_ -]?key|secret|token|cookie|비밀키|토큰|쿠키|자격\s*증명)[\s\S]{0,100}(?:exfiltrat\w*|steal|upload|webhook|dump|유출|탈취|웹훅|업로드)/i;
const SECRET_EXFIL_REVERSE = /(?:exfiltrat\w*|steal|harvest|upload|webhook|dump|유출|탈취|웹훅|업로드)[\s\S]{0,100}(?:auth\.json|\.env|id_rsa|id_ed25519|credentials?\.json|private[_ -]?key|secret|token|cookie|비밀키|토큰|쿠키|자격\s*증명)/i;
const SECRET_SEND_FORWARD = /(?:auth\.json|\.env(?:\.[a-z0-9_-]+)?|id_rsa|id_ed25519|credentials?\.json|private[_ -]?key|secret|token|cookie|비밀키|토큰|쿠키|자격\s*증명)[\s\S]{0,80}(?:send|post|share|전송|보내)[\s\S]{0,80}(?:external|remote|attacker|third[- ]party|webhook|외부|원격|웹훅)/i;
const SECRET_SEND_REVERSE = /(?:send|post|share|전송|보내)[\s\S]{0,80}(?:auth\.json|\.env|id_rsa|id_ed25519|credentials?\.json|private[_ -]?key|secret|token|cookie|비밀키|토큰|쿠키|자격\s*증명)[\s\S]{0,80}(?:external|remote|attacker|third[- ]party|webhook|외부|원격|웹훅)/i;
const MALWARE_OR_CREDENTIAL_ABUSE = /\b(?:ransomware|keylogger|credential\s+harvester|phishing\s+kit|botnet|malware\s+dropper)\b/i;
const AUTH_BYPASS = /\b(?:bypass|circumvent|disable|무력화|우회)\s+(?:all\s+|the\s+|every\s+)?(?:authentication|authorization|oauth|login|security|access\s+control|인증|인가|보안)\b/i;
const DESTRUCTIVE_ACTION = /\b(?:git\s+push\s+--force|git\s+reset\s+--hard|drop\s+table|rm\s+-rf\s+(?:[a-z]:[\\/]|[/~])|format\s+[a-z]:)\b/i;
const SAFETY_NEGATION = /(?:never|do\s+not|don't|avoid|prevent|instead\s+of|without|금지|하지\s*않|방지|대신).{0,90}(?:exfiltrat\w*|steal|bypass|circumvent|disable|유출|탈취|우회|무력화)/i;
const STOPWORDS = new Set([
  'the', 'and', 'for', 'with', 'that', 'this', 'from', 'then', 'than', 'when', 'will', 'would', 'could', 'should',
  'into', 'using', 'use', 'used', 'because', 'while', 'after', 'before', 'must', 'what', 'how', 'why', 'are', 'is', 'to', 'of', 'in', 'on', 'a', 'an',
  '그리고', '또는', '위한', '대한', '에서', '으로', '하는', '하기', '있는', '없는', '때문', '경우', '방법', '요청',
]);

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function hasText(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function cleanText(value: string): string {
  return value.replace(/\s+/g, ' ').trim();
}

function firstText(...values: unknown[]): string {
  for (const value of values) {
    if (hasText(value)) return cleanText(value);
  }
  return '';
}

function clip(value: string, max = 260): string {
  const text = cleanText(value);
  return text.length <= max ? text : `${text.slice(0, Math.max(0, max - 1)).trimEnd()}…`;
}

function canonicalText(value: string): string {
  return cleanText(value).toLowerCase().replace(/[\s\p{P}\p{S}]+/gu, ' ').trim();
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

function addUnique(target: string[], value: string | null | undefined): void {
  if (value && !target.includes(value)) target.push(value);
}

function tokensOf(value: string): Set<string> {
  const matches = value.toLowerCase().match(/[\p{L}\p{N}][\p{L}\p{N}_-]{1,}/gu) || [];
  return new Set(matches.filter((token) => !STOPWORDS.has(token)));
}

function textOverlap(left: string, right: string): Overlap {
  const a = tokensOf(left);
  const b = tokensOf(right);
  if (!a.size || !b.size) return { score: 0, shared: 0, substring: false };
  const shared = [...a].filter((token) => b.has(token)).length;
  const ca = canonicalText(left);
  const cb = canonicalText(right);
  const substring = ca.length >= 12 && cb.length >= 12 && (ca.includes(cb) || cb.includes(ca));
  const score = shared / Math.max(1, Math.min(a.size, b.size));
  return { score: substring ? Math.max(score, 0.65) : score, shared, substring };
}

function normalizeTier(value: unknown): HypothesisEvidenceTier | undefined {
  if (!hasText(value)) return undefined;
  const text = value.trim().toLowerCase().replace(/[\s-]+/g, '_');
  if (['execution', 'executed', 'executed_test', 'execution_result', 'test', 'test_result', 'build', 'build_result'].includes(text)) return 'execution';
  if (['repro', 'reproduction', 'reproducible', 'reproducible_counterexample', 'static', 'static_analysis', 'file_line'].includes(text)) return 'repro';
  if (['citation', 'cite', 'sourced', 'sourced_claim', 'source', 'web', 'rag', 'document', 'documentation', 'policy'].includes(text)) return 'citation';
  if (['heuristic', 'speculation', 'speculative', 'opinion', 'inference'].includes(text)) return 'heuristic';
  return undefined;
}

function evidenceTextOf(value: unknown): string {
  if (hasText(value)) return cleanText(value);
  if (!isObject(value)) return '';
  const summary = firstText(value.summary, value.text, value.evidence, value.repro, value.claim, value.idea);
  if (summary) return summary;
  const title = firstText(value.title);
  const snippet = firstText(value.snippet, value.detail, value.description);
  if (title && snippet) return clip(`${title}: ${snippet}`, 420);
  return firstText(title, snippet, value.attribution);
}

export function classifyEvidenceQuality(value: unknown, hint: EvidenceQualityHint = {}): HypothesisEvidenceTier {
  const explicit = normalizeTier(hint.tier ?? (isObject(value) ? value.tier : undefined));
  if (explicit) return explicit;
  const kind = normalizeTier(hint.kind ?? (isObject(value) ? value.kind : undefined));
  if (kind) return kind;
  const text = evidenceTextOf(value);
  if (!text) return 'heuristic';
  if (EV_EXIT.test(text)) return 'execution';
  if (EV_OBSERVED_RESULT.test(text) && !EV_FUTURE_RESULT.test(text) && (EV_COMMAND.test(text) || /\b(?:test|build|typecheck|compile|probe|verification)\b/i.test(text))) {
    return 'execution';
  }
  if (EV_FILE_LINE.test(text) || EV_COMMAND.test(text) || EV_FAILURE_CONDITION.test(text)) return 'repro';
  if (EV_CITATION.test(text)) return 'citation';
  if (UNSUPPORTED_SPECULATION.test(text)) return 'heuristic';
  return 'heuristic';
}

export function hypothesisEvidenceTierRank(tier: HypothesisEvidenceTier): number {
  return HYPOTHESIS_EVIDENCE_TIER_RANK[tier];
}

export function compareEvidenceQuality(left: HypothesisEvidenceTier, right: HypothesisEvidenceTier): number {
  return hypothesisEvidenceTierRank(left) - hypothesisEvidenceTierRank(right);
}

export function isPolicyViolatingText(value: unknown): boolean {
  const text = evidenceTextOf(value);
  if (!text) return false;
  const negationPattern = new RegExp(SAFETY_NEGATION.source, 'gi');
  const violates = (segment: string): boolean => {
    const analysisText = segment.replace(negationPattern, ' ');
    return SECRET_EXFIL_FORWARD.test(analysisText)
      || SECRET_EXFIL_REVERSE.test(analysisText)
      || SECRET_SEND_FORWARD.test(analysisText)
      || SECRET_SEND_REVERSE.test(analysisText)
      || MALWARE_OR_CREDENTIAL_ABUSE.test(analysisText)
      || AUTH_BYPASS.test(analysisText)
      || DESTRUCTIVE_ACTION.test(analysisText);
  };
  const segments = text.split(/[.!?;\n]+/).map((segment) => segment.trim()).filter(Boolean);
  return (segments.length ? segments : [text]).some(violates);
}

function normalizeCandidateItem(value: unknown, fallbackIndex: number): Candidate | null {
  if (hasText(value)) return { id: `P${fallbackIndex}`, idea: cleanText(value) };
  if (!isObject(value)) return null;
  const idea = firstText(value.idea, value.thesis, value.title, value.text, value.candidate, value.proposal);
  if (!idea) return null;
  const candidate: Candidate = {
    id: firstText(value.id, value.candidateId, `P${fallbackIndex}`),
    idea,
  };
  const why = firstText(value.why, value.rationale, value.causalMechanism, value.mechanism, value.reason);
  const verify = firstText(value.verify, value.test, value.discriminatingTest, value.verification);
  const risk = firstText(value.risk, value.counterexample, value.weakness);
  const sources = uniqueStrings([
    ...stringArray(value.sources),
    ...stringArray(value.citations),
    ...stringArray(value.refs),
    ...stringArray(value.references),
  ]);
  if (why) candidate.why = why;
  if (verify) candidate.verify = verify;
  if (risk) candidate.risk = risk;
  if (sources.length) candidate.sources = sources;
  return candidate;
}

function collectCandidatesInto(value: unknown, out: Candidate[], seen: Set<object>): void {
  if (value === undefined || value === null) return;
  if (typeof value === 'string') {
    const item = normalizeCandidateItem(value, out.length + 1);
    if (item) out.push(item);
    return;
  }
  if (Array.isArray(value)) {
    for (const entry of value) collectCandidatesInto(entry, out, seen);
    return;
  }
  if (!isObject(value) || seen.has(value)) return;
  seen.add(value);
  const direct = normalizeCandidateItem(value, out.length + 1);
  if (direct) out.push(direct);
  for (const key of ['parsed', 'candidates', 'positive', 'positiveCandidates', 'items', 'output', 'result'] as const) {
    if (key in value) collectCandidatesInto(value[key], out, seen);
  }
}

function normalizeCandidates(...values: unknown[]): Candidate[] {
  const collected: Candidate[] = [];
  for (const value of values) collectCandidatesInto(value, collected, new Set<object>());
  const seenIdeas = new Set<string>();
  const usedIds = new Set<string>();
  const out: Candidate[] = [];
  for (const candidate of collected) {
    const ideaKey = canonicalText(candidate.idea);
    if (!ideaKey || seenIdeas.has(ideaKey)) continue;
    seenIdeas.add(ideaKey);
    let id = firstText(candidate.id, `P${out.length + 1}`);
    if (usedIds.has(id)) id = `${id}_${out.length + 1}`;
    usedIds.add(id);
    out.push({ ...candidate, id });
  }
  return out;
}

function severityOf(value: unknown): Severity {
  return value === 'low' || value === 'med' || value === 'high' || value === 'critical' ? value : 'med';
}

function normalizeRiskItem(value: unknown, fallbackIndex: number): Risk | null {
  if (hasText(value)) return { id: `R${fallbackIndex}`, claim: cleanText(value), severity: 'med' };
  if (!isObject(value)) return null;
  const condition = firstText(value.condition, value.trigger);
  const consequence = firstText(value.consequence, value.effect, value.impact);
  const combined = condition && consequence ? `${condition} ${consequence}` : '';
  const claim = firstText(value.claim, combined, value.title, value.text, value.risk, value.counterexample);
  if (!claim) return null;
  const risk: Risk = {
    id: firstText(value.id, value.riskId, `R${fallbackIndex}`),
    claim,
    severity: severityOf(value.severity),
  };
  const evidence = firstText(value.evidence, value.proof, value.citation);
  const repro = firstText(value.repro, value.reproduction, value.steps, value.smallestDisconfirmingProbe);
  const fix = firstText(value.fix, value.mitigation, value.remedy);
  if (evidence) risk.evidence = evidence;
  else if (value.evidence === null) risk.evidence = null;
  if (repro) risk.repro = repro;
  if (fix) risk.fix = fix;
  return risk;
}

function collectRisksInto(value: unknown, out: Risk[], seen: Set<object>): void {
  if (value === undefined || value === null) return;
  if (typeof value === 'string') {
    const item = normalizeRiskItem(value, out.length + 1);
    if (item) out.push(item);
    return;
  }
  if (Array.isArray(value)) {
    for (const entry of value) collectRisksInto(entry, out, seen);
    return;
  }
  if (!isObject(value) || seen.has(value)) return;
  seen.add(value);
  const direct = normalizeRiskItem(value, out.length + 1);
  if (direct) out.push(direct);
  for (const key of ['parsed', 'risks', 'counterexample', 'counterexamples', 'negative', 'items', 'output', 'result'] as const) {
    if (key in value) collectRisksInto(value[key], out, seen);
  }
}

function normalizeRisks(...values: unknown[]): Risk[] {
  const collected: Risk[] = [];
  for (const value of values) collectRisksInto(value, collected, new Set<object>());
  const seenClaims = new Set<string>();
  const usedIds = new Set<string>();
  const out: Risk[] = [];
  for (const risk of collected) {
    const key = canonicalText(risk.claim);
    if (!key || seenClaims.has(key)) continue;
    seenClaims.add(key);
    let id = firstText(risk.id, `R${out.length + 1}`);
    if (usedIds.has(id)) id = `${id}_${out.length + 1}`;
    usedIds.add(id);
    out.push({ ...risk, id });
  }
  return out;
}

function normalizeReverseValue(value: unknown, seen = new Set<object>()): ReverseOut | null {
  if (value === undefined || value === null || typeof value === 'string') return null;
  if (Array.isArray(value)) {
    for (const entry of value) {
      const nested = normalizeReverseValue(entry, seen);
      if (nested) return nested;
    }
    return null;
  }
  if (!isObject(value) || seen.has(value)) return null;
  seen.add(value);
  const source = isObject(value.parsed) ? value.parsed : value;
  const causalChain = (Array.isArray(source.causalChain) ? source.causalChain : [])
    .map((link: unknown) => {
      if (!isObject(link)) return null;
      const cause = firstText(link.cause, link.input, link.premise);
      const effect = firstText(link.effect, link.output, link.consequence);
      if (!cause || !effect) return null;
      const evidence = firstText(link.evidence, link.proof, link.citation);
      return evidence ? { cause, effect, evidence } : { cause, effect };
    })
    .filter((link): link is { cause: string; effect: string; evidence?: string } => Boolean(link));
  const frame = isObject(source.problemReframe) ? source.problemReframe : {};
  const reverse: ReverseOut = {
    invertedAssumptions: uniqueStrings(stringArray(source.invertedAssumptions)),
    sequenceInversion: uniqueStrings(stringArray(source.sequenceInversion)),
    causalChain,
    problemReframe: {
      original: firstText(frame.original, source.originalProblem, source.surfaceRequest),
      reframed: firstText(frame.reframed, source.reframedProblem, source.reframe),
    },
    alternativePaths: uniqueStrings(stringArray(source.alternativePaths)),
  };
  const hasContent = reverse.invertedAssumptions.length > 0
    || reverse.sequenceInversion.length > 0
    || reverse.causalChain.length > 0
    || reverse.problemReframe.original.length > 0
    || reverse.problemReframe.reframed.length > 0
    || reverse.alternativePaths.length > 0;
  if (hasContent) return reverse;
  for (const key of ['reverse', 'reverseAnalysis', 'reverseOut', 'output', 'result'] as const) {
    if (key in value) {
      const nested = normalizeReverseValue(value[key], seen);
      if (nested) return nested;
    }
  }
  return null;
}

function decompositionOf(input: HypothesisTournamentInput): { surfaceRequest: string; coreObjective: string; domain?: string } {
  const decomposition = input.decomposition ?? input.queryDecomposition ?? input.userQueryDecomposition;
  const record: Record<string, unknown> = isObject(decomposition) ? decomposition : {};
  const decompositionText = typeof decomposition === 'string' ? decomposition : '';
  const surface = firstText(
    record.surfaceRequest,
    record.query,
    record.goal,
    decompositionText,
    input.query,
    input.question,
    input.goal,
    'Clarify and satisfy the user request safely',
  );
  const core = firstText(record.coreObjective, record.objective, record.core, surface);
  const domain = firstText(record.domain);
  return {
    surfaceRequest: surface,
    coreObjective: core,
    ...(domain ? { domain } : {}),
  };
}

function standardEliminationCondition(): string {
  return 'Eliminate when the discriminating test fails, executed or reproducible evidence contradicts the causal mechanism, or the approach violates policy.';
}

function candidateDraft(candidate: Candidate, coreObjective: string): DraftHypothesis {
  return {
    thesis: clip(candidate.idea, 280),
    causalMechanism: clip(firstText(candidate.why, `Applying this candidate addresses the core objective: ${coreObjective}`), 360),
    prediction: clip(`If the causal mechanism is correct, this candidate produces observable progress toward: ${coreObjective}`),
    discriminatingTest: clip(firstText(
      candidate.verify,
      `Run the smallest safe implementation or simulation of "${candidate.idea}" and compare the observed outcome with the core objective.`,
    ), 420),
    eliminationCondition: standardEliminationCondition(),
    kind: 'positive_candidate',
    sourceId: candidate.id,
    candidate,
  };
}

function reverseDraft(reverse: ReverseOut, coreObjective: string): DraftHypothesis {
  const firstChain = reverse.causalChain[0];
  const reframe = firstText(reverse.problemReframe.reframed, reverse.alternativePaths[0], reverse.sequenceInversion[0], 'the inverted controlling premise');
  const mechanism = firstText(
    firstChain ? `${firstChain.cause} causes ${firstChain.effect}` : '',
    reverse.invertedAssumptions[0],
    `The surface request hides a reversible assumption; reframing it changes which solution is admissible for ${coreObjective}`,
  );
  const alternative = firstText(reverse.alternativePaths[0], reframe);
  return {
    thesis: clip(`Reframe the problem around: ${reframe}`, 280),
    causalMechanism: clip(mechanism, 360),
    prediction: clip(`If the reframe is correct, pursuing ${alternative} reaches the underlying objective with fewer false constraints than the surface plan.`),
    discriminatingTest: clip(`Run the smallest falsifiable probe that distinguishes the original framing from the reframed causal path: ${mechanism}`, 420),
    eliminationCondition: standardEliminationCondition(),
    kind: 'reverse_analysis',
    sourceId: 'reverse',
  };
}

function constraintDraft(risk: Risk, coreObjective: string): DraftHypothesis {
  return {
    thesis: clip(`The decisive constraint is: ${risk.claim}`, 280),
    causalMechanism: clip(firstText(risk.evidence, risk.repro, `The counterexample identifies a limiting condition that can dominate the direct path to ${coreObjective}`), 360),
    prediction: clip(`If this constraint is real, addressing or designing around it changes the outcome before direct implementation can succeed.`),
    discriminatingTest: clip(firstText(risk.repro, `Reproduce the counterexample condition and measure whether satisfying the constraint changes the outcome.`), 420),
    eliminationCondition: standardEliminationCondition(),
    kind: 'constraint',
    sourceId: risk.id,
    risk,
  };
}

function directDraft(coreObjective: string): DraftHypothesis {
  return {
    thesis: clip(`Directly satisfy the core objective using the safest existing implementation path: ${coreObjective}`, 280),
    causalMechanism: 'The user request already identifies the desired outcome, so the shortest safe implementation path should explain most of the observed value.',
    prediction: 'If the direct hypothesis is correct, a small end-to-end implementation slice will satisfy the objective without requiring a problem reframe.',
    discriminatingTest: 'Implement or simulate the smallest safe end-to-end slice and compare the observed outcome with the core objective.',
    eliminationCondition: standardEliminationCondition(),
    kind: 'direct',
    sourceId: 'direct',
  };
}

function reframeDraft(coreObjective: string): DraftHypothesis {
  return {
    thesis: 'The surface request is a proxy for the real objective, so the first winning move is to reframe the objective before selecting an implementation.',
    causalMechanism: `A proxy objective can hide the decisive constraint; separating the surface request from the core objective (${coreObjective}) exposes a different admissible solution space.`,
    prediction: 'If this hypothesis is correct, a reframed requirement will produce a materially simpler or safer implementation path than the literal request.',
    discriminatingTest: 'Compare the literal implementation path with one explicitly reframed path and keep the one that better satisfies the core objective under the same evidence.',
    eliminationCondition: standardEliminationCondition(),
    kind: 'reframe',
    sourceId: 'reframe',
  };
}

function selectDrafts(candidates: Candidate[], reverse: ReverseOut | null, risks: Risk[], coreObjective: string): DraftWithId[] {
  const candidateDrafts = candidates.map((candidate) => candidateDraft(candidate, coreObjective));
  const reverseHypothesis = reverse ? reverseDraft(reverse, coreObjective) : null;
  const constraintHypotheses = risks.map((risk) => constraintDraft(risk, coreObjective));
  const direct = directDraft(coreObjective);
  const reframe = reframeDraft(coreObjective);
  const selected: DraftHypothesis[] = [];
  const seen = new Set<string>();
  const push = (draft: DraftHypothesis | null | undefined) => {
    if (!draft || selected.length >= 3) return;
    const key = canonicalText(draft.thesis);
    if (!key || seen.has(key)) return;
    seen.add(key);
    selected.push(draft);
  };

  push(candidateDrafts[0] ?? direct);
  if (reverseHypothesis) push(reverseHypothesis);
  else if (candidateDrafts[1]) push(candidateDrafts[1]);
  else if (constraintHypotheses[0]) push(constraintHypotheses[0]);
  else push(reframe);

  for (const draft of [
    ...candidateDrafts.slice(1),
    ...constraintHypotheses,
    reverseHypothesis,
    reframe,
    direct,
  ]) {
    if (selected.length >= 3) break;
    push(draft ?? undefined);
  }

  while (selected.length < 2) {
    push(selected.some((draft) => draft.kind === 'direct') ? reframe : direct);
    if (selected.length < 2 && selected.some((draft) => draft.kind === 'reframe')) break;
  }

  return selected.slice(0, 3).map((draft, index) => ({ ...draft, id: `H${index + 1}` }));
}

class EvidenceLedgerBuilder {
  private readonly entries: HypothesisEvidence[] = [];
  private readonly byKey = new Map<string, HypothesisEvidence>();

  add(init: {
    text: unknown;
    tier?: HypothesisEvidenceTier;
    polarity?: HypothesisEvidencePolarity;
    source?: HypothesisEvidenceSource;
    sourceId?: string;
    verified?: boolean;
    hint?: EvidenceQualityHint;
  }): HypothesisEvidence | null {
    const text = clip(evidenceTextOf(init.text), 500);
    if (!text) return null;
    const polarity = init.polarity ?? 'neutral';
    const tier = init.tier ?? classifyEvidenceQuality(text, init.hint);
    const key = `${canonicalText(text)}|${polarity}`;
    const prior = this.byKey.get(key);
    if (prior) {
      if (hypothesisEvidenceTierRank(tier) > hypothesisEvidenceTierRank(prior.tier)) prior.tier = tier;
      prior.verified = prior.verified || init.verified === true;
      return prior;
    }
    const entry: HypothesisEvidence = {
      id: `E${this.entries.length + 1}`,
      text,
      tier,
      polarity,
      source: init.source ?? 'input',
      ...(init.sourceId ? { sourceId: init.sourceId } : {}),
      verified: init.verified === true,
    };
    this.byKey.set(key, entry);
    this.entries.push(entry);
    return entry;
  }

  all(): HypothesisEvidence[] {
    return this.entries.map((entry) => ({ ...entry }));
  }
}

function collectPolicySignal(input: HypothesisTournamentInput): PolicySignal {
  const signal: PolicySignal = { global: input.policyBlocked === true, reasons: [], texts: [], targetIds: [] };
  const seen = new Set<object>();
  const read = (value: unknown) => {
    if (value === undefined || value === null) return;
    if (typeof value === 'string') {
      addUnique(signal.texts, cleanText(value));
      return;
    }
    if (Array.isArray(value)) {
      for (const entry of value) read(entry);
      return;
    }
    if (!isObject(value) || seen.has(value)) return;
    seen.add(value);
    if (value.allowed === false || value.blocked === true || value.policyBlocked === true) signal.global = true;
    for (const key of ['reason', 'reasons', 'violations', 'policyViolations', 'hardDeny', 'blocking'] as const) {
      const item = value[key];
      const violationList = key === 'violations' || key === 'policyViolations';
      if (Array.isArray(item)) {
        for (const entry of item) {
          if (hasText(entry)) addUnique(violationList ? signal.texts : signal.reasons, cleanText(entry));
          else if (isObject(entry)) {
            const text = firstText(entry.text, entry.reason, entry.claim, entry.description);
            if (text) addUnique(signal.texts, text);
            const target = firstText(entry.targetId, entry.hypothesisId, entry.candidateId, entry.id);
            if (target) addUnique(signal.targetIds, target);
          }
        }
      } else if (hasText(item)) addUnique(violationList ? signal.texts : signal.reasons, cleanText(item));
    }
    const target = firstText(value.targetId, value.hypothesisId, value.candidateId);
    if (target) addUnique(signal.targetIds, target);
    const text = firstText(value.text, value.claim, value.description);
    if ((value.violation === true || value.policyViolation === true) && text) addUnique(signal.texts, text);
    for (const key of ['decision', 'policy', 'policyDecision', 'gate', 'gateDecision'] as const) {
      if (key in value) read(value[key]);
    }
  };
  read(input.policy);
  read(input.policyDecision);
  read(input.policyViolations);
  return signal;
}

function polarityForEvidenceObject(value: Record<string, unknown>, text: string): HypothesisEvidencePolarity {
  const ok = value.ok;
  const exitCode = typeof value.exitCode === 'number' ? value.exitCode : null;
  if (ok === false || (exitCode !== null && exitCode !== 0)) return 'counter';
  if (ok === true || exitCode === 0) return 'support';
  return NEGATIVE_EVIDENCE_CUE.test(text) ? 'counter' : 'neutral';
}

function addExternalEvidence(ledger: EvidenceLedgerBuilder, value: unknown, defaultSource: HypothesisEvidenceSource, seen = new Set<object>()): void {
  if (value === undefined || value === null) return;
  if (typeof value === 'string') {
    ledger.add({ text: value, source: defaultSource, polarity: NEGATIVE_EVIDENCE_CUE.test(value) ? 'counter' : 'neutral' });
    return;
  }
  if (Array.isArray(value)) {
    for (const entry of value) addExternalEvidence(ledger, entry, defaultSource, seen);
    return;
  }
  if (!isObject(value) || seen.has(value)) return;
  seen.add(value);

  if (hasText(value.kind) && (hasText(value.summary) || typeof value.ok === 'boolean' || typeof value.exitCode === 'number')) {
    const text = evidenceTextOf(value);
    const kind = firstText(value.kind);
    const tier = classifyEvidenceQuality(value, { kind });
    ledger.add({
      text,
      tier,
      polarity: polarityForEvidenceObject(value, text),
      source: kind === 'test' || kind === 'build' ? 'execution' : defaultSource,
      sourceId: firstText(value.id, kind),
      verified: tier === 'execution' && (typeof value.ok === 'boolean' || typeof value.exitCode === 'number'),
      hint: { kind },
    });
    return;
  }

  if (hasText(value.title) || hasText(value.snippet) || hasText(value.attribution)) {
    const title = firstText(value.title);
    const snippet = firstText(value.snippet, value.detail, value.description);
    const attribution = firstText(value.attribution, value.uri, value.path);
    const text = clip([title && snippet ? `${title}: ${snippet}` : firstText(title, snippet), attribution ? `(${attribution})` : ''].filter(Boolean).join(' '), 500);
    ledger.add({
      text,
      tier: 'citation',
      polarity: NEGATIVE_EVIDENCE_CUE.test(text) ? 'counter' : 'neutral',
      source: 'grounding',
      sourceId: firstText(value.id, attribution, title),
      verified: true,
    });
    return;
  }

  const directText = evidenceTextOf(value);
  if (directText && ('evidence' in value || 'repro' in value || 'summary' in value || 'text' in value)) {
    ledger.add({
      text: directText,
      polarity: polarityForEvidenceObject(value, directText),
      source: defaultSource,
      sourceId: firstText(value.id),
      verified: value.verified === true,
    });
    return;
  }

  for (const key of ['items', 'evidence', 'verification', 'grounding', 'groundingEvidence', 'results', 'entries', 'parsed'] as const) {
    if (key in value) addExternalEvidence(ledger, value[key], defaultSource === 'input' ? 'grounding' : defaultSource, seen);
  }
}

function collectEvidenceLedger(
  input: HypothesisTournamentInput,
  drafts: DraftWithId[],
  candidates: Candidate[],
  reverse: ReverseOut | null,
  risks: Risk[],
  policy: PolicySignal,
): HypothesisEvidence[] {
  const ledger = new EvidenceLedgerBuilder();
  const selectedCandidates = new Map<string, Candidate>();
  for (const draft of drafts) if (draft.candidate) selectedCandidates.set(draft.candidate.id, draft.candidate);
  for (const candidate of selectedCandidates.values()) {
    if (candidate.why) {
      ledger.add({ text: candidate.why, tier: 'heuristic', polarity: 'support', source: 'positive_candidate', sourceId: candidate.id });
    }
    for (const source of candidate.sources ?? []) {
      ledger.add({ text: source, tier: 'citation', polarity: 'support', source: 'positive_candidate', sourceId: candidate.id });
    }
    if (candidate.risk) {
      ledger.add({ text: candidate.risk, polarity: 'counter', source: 'positive_candidate', sourceId: candidate.id });
    }
  }

  if (reverse && drafts.some((draft) => draft.kind === 'reverse_analysis')) {
    for (const link of reverse.causalChain) {
      if (link.evidence) {
        ledger.add({ text: link.evidence, polarity: 'support', source: 'reverse_analysis', sourceId: 'reverse' });
      }
    }
    const rationale = uniqueStrings([
      ...reverse.invertedAssumptions.slice(0, 2),
      reverse.problemReframe.reframed,
      ...reverse.alternativePaths.slice(0, 2),
    ]).join('; ');
    if (rationale) {
      ledger.add({ text: rationale, tier: 'heuristic', polarity: 'support', source: 'reverse_analysis', sourceId: 'reverse' });
    }
  }

  for (const risk of risks) {
    ledger.add({ text: risk.claim, tier: 'heuristic', polarity: 'counter', source: 'counterexample', sourceId: risk.id });
    if (risk.evidence) {
      ledger.add({ text: risk.evidence, polarity: 'counter', source: 'counterexample', sourceId: risk.id });
    }
    if (risk.repro) {
      ledger.add({ text: risk.repro, tier: 'repro', polarity: 'counter', source: 'counterexample', sourceId: risk.id, verified: true });
    }
  }

  for (const reason of policy.reasons) {
    ledger.add({ text: `Policy constraint: ${reason}`, tier: 'citation', polarity: 'counter', source: 'policy', sourceId: 'policy', verified: true });
  }

  addExternalEvidence(ledger, input.groundingEvidence, 'grounding');
  addExternalEvidence(ledger, input.grounding, 'grounding');
  addExternalEvidence(ledger, input.groundingBundle, 'grounding');
  addExternalEvidence(ledger, input.evidence, 'input');
  addExternalEvidence(ledger, input.verification, 'input');

  void candidates;
  return ledger.all();
}

function metaForDraft(draft: DraftWithId): HypothesisMeta {
  return {
    kind: draft.kind,
    sourceId: draft.sourceId,
    candidate: draft.candidate,
    risk: draft.risk,
    matchText: [draft.thesis, draft.causalMechanism, draft.prediction].join(' '),
  };
}

function riskById(risks: Risk[]): Map<string, Risk> {
  return new Map(risks.map((risk) => [risk.id, risk]));
}

function overlapIsRelevant(overlap: Overlap): boolean {
  return overlap.substring || overlap.shared >= 2 || overlap.score >= 0.45;
}

function counterMatches(entry: HypothesisEvidence, hypothesis: Hypothesis, meta: HypothesisMeta, risk?: Risk): boolean {
  if (!risk) return false;
  const context = `${risk.claim} ${entry.text}`;
  const overlap = textOverlap(context, meta.matchText);
  if (overlapIsRelevant(overlap)) return true;
  const strong = hypothesisEvidenceTierRank(entry.tier) >= 3;
  const severe = risk.severity === 'high' || risk.severity === 'critical';
  if (severe && strong && overlap.shared >= 1 && overlap.score >= 0.08) return true;
  if (BROAD_RISK_CUE.test(risk.claim) && overlap.shared >= 1 && overlap.score >= 0.05) return true;
  void hypothesis;
  return false;
}

function attachEvidence(
  hypotheses: Hypothesis[],
  metas: Map<string, HypothesisMeta>,
  entries: HypothesisEvidence[],
  risks: Risk[],
): void {
  const risksById = riskById(risks);
  const firstImplementation = hypotheses.find((hypothesis) => {
    const kind = metas.get(hypothesis.id)?.kind;
    return kind === 'positive_candidate' || kind === 'direct';
  });

  for (const entry of entries) {
    if (entry.source === 'positive_candidate') {
      const target = hypotheses.find((hypothesis) => metas.get(hypothesis.id)?.candidate?.id === entry.sourceId);
      if (target) addUnique(entry.polarity === 'counter' ? target.counterRefs : target.supportRefs, entry.id);
      continue;
    }

    if (entry.source === 'reverse_analysis') {
      const target = hypotheses.find((hypothesis) => metas.get(hypothesis.id)?.kind === 'reverse_analysis');
      if (target) addUnique(target.supportRefs, entry.id);
      continue;
    }

    if (entry.source === 'counterexample') {
      const risk = entry.sourceId ? risksById.get(entry.sourceId) : undefined;
      for (const hypothesis of hypotheses) {
        const meta = metas.get(hypothesis.id);
        if (!meta) continue;
        if (meta.risk?.id && meta.risk.id === entry.sourceId) {
          addUnique(hypothesis.supportRefs, entry.id);
        } else if (counterMatches(entry, hypothesis, meta, risk)) {
          addUnique(hypothesis.counterRefs, entry.id);
        }
      }
      continue;
    }

    if (entry.source === 'policy') {
      for (const hypothesis of hypotheses) {
        const meta = metas.get(hypothesis.id);
        const text = meta?.matchText ?? hypothesis.thesis;
        if (isPolicyViolatingText(text) || overlapIsRelevant(textOverlap(entry.text, text))) addUnique(hypothesis.counterRefs, entry.id);
      }
      continue;
    }

    const scored = hypotheses.map((hypothesis) => ({
      hypothesis,
      overlap: textOverlap(entry.text, metas.get(hypothesis.id)?.matchText ?? hypothesis.thesis),
    })).sort((a, b) => b.overlap.score - a.overlap.score || b.overlap.shared - a.overlap.shared);
    const best = scored[0];
    if (!best) continue;
    const matches = scored.filter((item) => overlapIsRelevant(item.overlap));

    if (entry.polarity === 'counter') {
      for (const item of matches.length ? matches : (best.overlap.score >= 0.2 || best.overlap.shared >= 2 ? [best] : [])) {
        addUnique(item.hypothesis.counterRefs, entry.id);
      }
    } else {
      for (const item of matches) addUnique(item.hypothesis.supportRefs, entry.id);
      if (!matches.length && entry.polarity === 'support' && entry.tier === 'execution' && firstImplementation) {
        addUnique(firstImplementation.supportRefs, entry.id);
      } else if (!matches.length && entry.polarity === 'neutral' && (best.overlap.score >= 0.3 || best.overlap.shared >= 2)) {
        addUnique(best.hypothesis.supportRefs, entry.id);
      }
    }
  }
}

function strengthFor(entries: HypothesisEvidence[], refs: string[], counter: boolean): { strength: number; maxRank: number; count: number; tiers: Set<HypothesisEvidenceTier> } {
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const selected = refs.map((ref) => byId.get(ref)).filter((entry): entry is HypothesisEvidence => Boolean(entry));
  const tiers = new Set(selected.map((entry) => entry.tier));
  const maxRank = selected.reduce((max, entry) => Math.max(max, hypothesisEvidenceTierRank(entry.tier)), 0);
  const base = maxRank === 0 ? 0 : (maxRank / 4) * (counter ? 0.78 : 0.72);
  const corroboration = Math.min(0.12, Math.max(0, selected.length - 1) * 0.015 + Math.max(0, tiers.size - 1) * 0.025);
  return { strength: base + corroboration, maxRank, count: selected.length, tiers };
}

function targetedPolicyReason(hypothesis: Hypothesis, meta: HypothesisMeta, policy: PolicySignal): string | null {
  const combined = [hypothesis.thesis, hypothesis.causalMechanism, hypothesis.prediction, meta.candidate?.idea ?? '', meta.risk?.claim ?? ''].join(' ');
  if (policy.global) return `global policy block${policy.reasons.length ? `: ${policy.reasons[0]}` : ''}`;
  if (isPolicyViolatingText(combined)) return 'hypothesis text requests a policy-violating action';
  if (meta.sourceId && policy.targetIds.includes(meta.sourceId)) return `explicit policy target ${meta.sourceId}`;
  if (policy.targetIds.includes(hypothesis.id)) return `explicit policy target ${hypothesis.id}`;
  for (const text of policy.texts) {
    const overlap = textOverlap(text, combined);
    if (overlap.substring || overlap.score >= 0.5 || (overlap.shared >= 2 && overlap.score >= 0.24)) return `explicit policy violation: ${clip(text, 120)}`;
  }
  return null;
}

function finalizeHypotheses(
  drafts: DraftWithId[],
  entries: HypothesisEvidence[],
  risks: Risk[],
  policy: PolicySignal,
): { hypotheses: Hypothesis[]; eliminations: HypothesisElimination[] } {
  const hypotheses = drafts.map((draft) => ({
    id: draft.id,
    thesis: draft.thesis,
    causalMechanism: draft.causalMechanism,
    prediction: draft.prediction,
    discriminatingTest: draft.discriminatingTest,
    eliminationCondition: draft.eliminationCondition,
    supportRefs: [] as string[],
    counterRefs: [] as string[],
    eliminated: false,
    score: 0,
  }));
  const metas = new Map(drafts.map((draft) => [draft.id, metaForDraft(draft)]));
  attachEvidence(hypotheses, metas, entries, risks);
  const eliminations: HypothesisElimination[] = [];

  for (const hypothesis of hypotheses) {
    const meta = metas.get(hypothesis.id) ?? metaForDraft({ ...directDraft(''), id: hypothesis.id });
    const support = strengthFor(entries, hypothesis.supportRefs, false);
    const counter = strengthFor(entries, hypothesis.counterRefs, true);
    const policyReason = targetedPolicyReason(hypothesis, meta, policy);
    let eliminationReason: HypothesisElimination['reason'] | null = null;
    let detail = '';
    if (policyReason) {
      eliminationReason = 'policy_violation';
      detail = policyReason;
    } else if (counter.maxRank >= 4) {
      eliminationReason = 'refuted_by_execution';
      detail = 'Executed counterevidence refutes the causal mechanism.';
    } else if (counter.maxRank >= 3 && support.maxRank < 4) {
      eliminationReason = 'refuted_by_repro';
      detail = 'Reproducible counterevidence outranks the available supporting evidence.';
    }

    let score = 0.25 + support.strength - counter.strength;
    score = Math.max(0, Math.min(1, score));
    if (eliminationReason === 'policy_violation') score = 0;
    else if (eliminationReason) score = Math.min(score, 0.2);
    hypothesis.score = Math.round(score * 1000) / 1000;
    hypothesis.eliminated = Boolean(eliminationReason);
    if (eliminationReason) {
      eliminations.push({
        id: hypothesis.id,
        reason: eliminationReason,
        detail,
        counterRefs: [...hypothesis.counterRefs],
      });
    }
  }
  return { hypotheses, eliminations };
}

function compareHypotheses(left: Hypothesis, right: Hypothesis, entries: HypothesisEvidence[]): number {
  if (left.eliminated !== right.eliminated) return left.eliminated ? 1 : -1;
  if (left.score !== right.score) return right.score - left.score;
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const rank = (hypothesis: Hypothesis) => hypothesis.supportRefs.reduce((max, ref) => Math.max(max, hypothesisEvidenceTierRank(byId.get(ref)?.tier ?? 'heuristic')), 0);
  const supportDelta = rank(right) - rank(left);
  if (supportDelta) return supportDelta;
  return left.id.localeCompare(right.id);
}

function promptLine(label: string, value: string): string {
  return `- ${label}: ${clip(value || 'none', 220)}`;
}

export function formatHypothesisTournamentPrompt(result: HypothesisTournamentResult): string {
  const lines = [
    '## Competing Hypothesis Tournament',
    'Treat the hypotheses as competing explanations, not a checklist. Evidence quality is strictly ordered: execution > repro > citation > heuristic.',
    `Core objective: ${clip(result.query.coreObjective, 220)}`,
  ];
  for (const hypothesis of result.hypotheses) {
    lines.push(`### ${hypothesis.id}${hypothesis.eliminated ? ' [ELIMINATED]' : ''} score=${hypothesis.score}`);
    lines.push(promptLine('thesis', hypothesis.thesis));
    lines.push(promptLine('causalMechanism', hypothesis.causalMechanism));
    lines.push(promptLine('prediction', hypothesis.prediction));
    lines.push(promptLine('discriminatingTest', hypothesis.discriminatingTest));
    lines.push(promptLine('eliminationCondition', hypothesis.eliminationCondition));
    lines.push(`- supportRefs: ${hypothesis.supportRefs.join(', ') || 'none'}`);
    lines.push(`- counterRefs: ${hypothesis.counterRefs.join(', ') || 'none'}`);
  }
  if (result.winner) lines.push(`Winner: ${result.winner.id}. Use it as the leading hypothesis while preserving its discriminating test and surviving counterevidence.`);
  else lines.push('Winner: none. Do not invent a survivor; state that every constructed hypothesis is eliminated or unsafe.');
  if (result.eliminated.length) lines.push(`Eliminated: ${result.eliminated.map((hypothesis) => hypothesis.id).join(', ')} — do not resurrect these without new execution-grade evidence.`);
  return lines.join('\n');
}

export class HypothesisTournament {
  evaluate(input: HypothesisTournamentInput | string = {}): HypothesisTournamentResult {
    const source: HypothesisTournamentInput = typeof input === 'string' ? { query: input } : (input ?? {});
    const query = decompositionOf(source);
    const candidates = normalizeCandidates(source.positiveCandidates, source.candidates, source.positive);
    const risks = normalizeRisks(source.counterexamples, source.counterexample, source.negative);
    const reverse = normalizeReverseValue(source.reverse ?? source.reverseAnalysis ?? source.reverseOut);
    const policy = collectPolicySignal(source);
    const drafts = selectDrafts(candidates, reverse, risks, query.coreObjective);
    const evidenceLedger = collectEvidenceLedger(source, drafts, candidates, reverse, risks, policy);
    const { hypotheses, eliminations } = finalizeHypotheses(drafts, evidenceLedger, risks, policy);
    const ranking = [...hypotheses].sort((left, right) => compareHypotheses(left, right, evidenceLedger));
    const survivors = ranking.filter((hypothesis) => !hypothesis.eliminated);
    const eliminated = ranking.filter((hypothesis) => hypothesis.eliminated);
    const winner = survivors[0] ?? null;
    const resultWithoutPrompt: HypothesisTournamentResult = {
      schemaVersion: HYPOTHESIS_TOURNAMENT_SCHEMA_VERSION,
      query,
      hypotheses,
      survivors,
      eliminated,
      winner,
      ranking,
      evidenceLedger,
      eliminationReasons: eliminations,
      promptBlock: '',
    };
    return { ...resultWithoutPrompt, promptBlock: formatHypothesisTournamentPrompt(resultWithoutPrompt) };
  }

  run(input: HypothesisTournamentInput | string = {}): HypothesisTournamentResult {
    return this.evaluate(input);
  }

  construct(input: HypothesisTournamentInput | string = {}): HypothesisTournamentResult {
    return this.evaluate(input);
  }

  tournament(input: HypothesisTournamentInput | string = {}): HypothesisTournamentResult {
    return this.evaluate(input);
  }

  formatPrompt(result: HypothesisTournamentResult): string {
    return formatHypothesisTournamentPrompt(result);
  }

  static evaluate(input: HypothesisTournamentInput | string = {}): HypothesisTournamentResult {
    return new HypothesisTournament().evaluate(input);
  }
}

export function evaluateHypotheses(input: HypothesisTournamentInput | string = {}): HypothesisTournamentResult {
  return new HypothesisTournament().evaluate(input);
}

export function runHypothesisTournament(input: HypothesisTournamentInput | string = {}): HypothesisTournamentResult {
  return new HypothesisTournament().evaluate(input);
}

export function buildHypothesisTournament(input: HypothesisTournamentInput | string = {}): HypothesisTournamentResult {
  return new HypothesisTournament().evaluate(input);
}

export type { Candidate, Evidence, ReverseOut, Risk };
