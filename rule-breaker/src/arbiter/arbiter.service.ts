import { Injectable } from '@nestjs/common';
import { Evidence, IterationRecord, NegativeOut, NeutralOut, PositiveOut, ReverseOut, Risk, Verdict } from '../contracts/types';
import { failureReframeAssessment } from '../loop/ledger';

export interface ArbiterInput {
  iteration: number; maxIterations: number; acceptScore: number;
  pos: PositiveOut | null; neu: NeutralOut | null; neg: NegativeOut | null;
  evidence: Evidence[]; hasTest: boolean; policyBlocked?: string;
  parseErrors: string[];
  counterexample?: unknown;
  counterexamples?: unknown;
  reverse?: ReverseOut | null;
  reverseOut?: ReverseOut | null;
  priorIterations?: IterationRecord[];
  iterations?: IterationRecord[];
  ledger?: IterationRecord[];
  previousFailureCauses?: Array<string[] | string>;
  failureCauseHistory?: Array<string[] | string>;
  /** ARCH-01: independent final-verify outcome wired by the loop (oa-03).
   *  undefined = not run/not required; null = required but missing. */
  finalVerify?: { ok?: boolean; parseError?: string; criticalIds?: string[] } | null;
}

export interface CrossVerificationReport {
  weights: string[];
  tests: { total: number; passed: number; failed: number };
  positiveCandidates: { adopted: string[]; sourced: string[]; speculative: string[] };
  counterexamples: { reproducible: string[]; sourced: string[]; speculative: string[]; blocking: string[] };
  reverse: { evidenced: string[]; speculative: string[]; reframe?: string };
  contradictions: string[];
}

export interface ArbiterVerdict extends Verdict {
  reframeRequired: boolean;
  reframeGuidance: string[];
  repeatedFailureCauses: string[];
  crossVerification: CrossVerificationReport;
}

const EV_MIN_LEN = 16;
const EV_FILE_LINE = /[\w.\-\/\\]+\.[A-Za-z0-9]{1,8}:\d+/;
const EV_COMMAND = /(?:^|[\s\x60])(?:npm\s+run\s+[\w:-]+|(?:node|pytest|python(?:3)?|npx|curl|git|gradlew(?:\.bat)?|npm|pnpm|yarn|mvn)\s+(?:--?[\w-]+\s+)*[\w./\\:@-]+\.[\w-]+|(?:npm|pnpm|yarn)\s+test\s+--?\S+)/i;
const EV_FAILURE_OBSERVATION = /\b(?:exit(?:\s+code)?\s*[:=]?\s*[1-9]\d*|expected\b.{3,}\b(?:got|actual|received)\b|(?:returns?|throws?)\s+(?:HTTP\s*)?[45]\d{2}|throws?\s+[\w.]+(?:Error|Exception))\b|예상.{2,}(?:실제|관측)/i;
const EV_FAILURE_CONDITION = /(?:\b(?:when|if|with|on|after|before|send|set|submit|invoke)\b|repro\s*:|입력|조건|동시에|하면|할 때).{5,}(?:\b(?:fails?|hangs?|deadlocks?|crashes?|times? out|duplicates?|drops?|loses?|rejects?|returns?|throws?|assert)\b|실패|오류|타임아웃|유실|중복|정체).{3,}|(?:후|시|경우|상태에서|강제\s*종료|재시작|차단|제거|변경|중단|전송|저장).{3,}(?:발생|누락|유실|중복|실패|오류|불일치|정체|손실|비교|확인|검증)/i;
const EV_SOURCE = /(https?:\/\/[^\s)]+|\baccording to\b|\bdocumented in\b|\bofficial docs?\b|\brfc\s*\d+\b|\bcitations?\b|\breferences?\b)/i;
const EV_PLACEHOLDER = /^(?:(?:unknown|none|null|undefined|n\/a|todo|tbd|[?.-]+)[\s,;:]*)+$/i;
const EV_UNSUPPORTED = /(unverified|untested|speculat\w*|hypothes\w*|(?:no|without|missing|lacks?)\s+(?:\w+\s+){0,2}(?:evidence|repro(?:duction)?|sources?|citations?|proof|steps?)|not\s+(?:yet\s+)?reproduced)/i;
const hasText = (v: unknown): v is string => typeof v === 'string' && v.trim().length > 0;
const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null;

export function validNegativeOutput(value: NegativeOut | null | undefined): value is NegativeOut {
  return Array.isArray(value?.risks) && value.risks.every((r) => r && hasText(r.id) && hasText(r.claim) &&
    ['low', 'med', 'high', 'critical'].includes(r.severity) &&
    (r.evidence == null || typeof r.evidence === 'string') &&
    (r.repro == null || typeof r.repro === 'string'));
}

/** Parsed JSON is not schema validation; distinguish a valid empty critique from missing fields. */
function invalidBranches(x: ArbiterInput): string[] {
  const invalid: string[] = [];
  if (!Array.isArray(x.pos?.candidates) || !x.pos.candidates.length ||
      !x.pos.candidates.every((c) => c && hasText(c.id) && hasText(c.idea))) invalid.push('pos');
  if (!hasText(x.neu?.plan) || !Array.isArray(x.neu?.chosen) || !x.neu.chosen.length ||
      !x.neu.chosen.every(hasText)) invalid.push('neu');
  if (!validNegativeOutput(x.neg)) invalid.push('neg');
  return invalid;
}

type EvidenceTier = 'reproducible_counterexample' | 'sourced_claim' | 'speculation';

function evidenceTextTier(value: string | null | undefined): EvidenceTier {
  const ev = value == null ? '' : String(value).trim();
  if (!ev || EV_PLACEHOLDER.test(ev) || ev.length < EV_MIN_LEN) return 'speculation';
  if (EV_UNSUPPORTED.test(ev)) return 'speculation';
  if (EV_FILE_LINE.test(ev) || EV_COMMAND.test(ev) || EV_FAILURE_OBSERVATION.test(ev) ||
      EV_FAILURE_CONDITION.test(ev)) return 'reproducible_counterexample';
  if (EV_SOURCE.test(ev)) return 'sourced_claim';
  return 'speculation';
}

export function riskEvidenceTier(r: Risk): EvidenceTier {
  const evidence = evidenceTextTier(r.evidence);
  const repro = evidenceTextTier(r.repro);
  if (evidence === 'reproducible_counterexample' || repro === 'reproducible_counterexample') return 'reproducible_counterexample';
  return evidence === 'sourced_claim' || repro === 'sourced_claim' ? 'sourced_claim' : 'speculation';
}

/** ARCH-03: reproducible evidence needs a location, command, or concrete failure condition. */
export function qualifyingEvidence(r: Risk): boolean {
  return riskEvidenceTier(r) === 'reproducible_counterexample';
}

function emptyCrossVerification(): CrossVerificationReport {
  return {
    weights: ['executed_test', 'reproducible_counterexample', 'sourced_claim', 'speculation'],
    tests: { total: 0, passed: 0, failed: 0 },
    positiveCandidates: { adopted: [], sourced: [], speculative: [] },
    counterexamples: { reproducible: [], sourced: [], speculative: [], blocking: [] },
    reverse: { evidenced: [], speculative: [] },
    contradictions: [],
  };
}

function pushUnique(out: string[], value: string): void {
  if (!out.includes(value)) out.push(value);
}

type RiskSet = { risks: Risk[]; blocking: Set<string>; valid: boolean };

function looksLikeRiskArray(value: unknown[]): boolean {
  return value.every((item) => isObject(item) && ('id' in item || 'claim' in item || 'severity' in item));
}

function normalizeRiskArray(raw: unknown[]): Risk[] {
  return raw.map((item) => {
    if (!isObject(item) || hasText(item.claim)) return item as unknown as Risk;
    const condition = hasText(item.condition) ? item.condition.trim() : '';
    const consequence = hasText(item.consequence) ? item.consequence.trim() : '';
    return condition && consequence ? { ...item, claim: `${condition} ${consequence}` } as unknown as Risk : item as unknown as Risk;
  });
}

function validRiskSet(raw: unknown[], blocking = new Set<string>()): RiskSet {
  const risks = normalizeRiskArray(raw);
  const valid = validNegativeOutput({ risks });
  return { risks: valid ? risks : [], blocking, valid };
}

function riskSetFrom(value: unknown): RiskSet[] {
  if (value === undefined || value === null) return [];
  if (Array.isArray(value)) {
    if (!value.length || looksLikeRiskArray(value)) return [validRiskSet(value)];
    return value.flatMap((entry) => riskSetFrom(entry));
  }
  if (!isObject(value)) return [{ risks: [], blocking: new Set<string>(), valid: false }];
  if (isObject(value.parsed)) return riskSetFrom(value.parsed);
  if ('id' in value || 'claim' in value || 'severity' in value || 'condition' in value) return [validRiskSet([value])];
  const raw = Array.isArray(value.risks) ? value.risks : Array.isArray(value.counterexamples) ? value.counterexamples : undefined;
  if (!raw) return [{ risks: [], blocking: new Set<string>(), valid: false }];
  const blocking = new Set<string>(Array.isArray(value.blocking) ? value.blocking.filter(hasText) : []);
  return [validRiskSet(raw, blocking)];
}

function counterexampleSets(x: ArbiterInput): RiskSet[] {
  const inputs: unknown[] = [];
  const seen = new Set<unknown>();
  for (const key of ['counterexample', 'counterexamples', 'counterexampleOut', 'counterexamplesOut', 'counterexampleOutput'] as const) {
    const value = (x as unknown as Record<string, unknown>)[key];
    if (value === undefined || value === null || seen.has(value)) continue;
    seen.add(value);
    inputs.push(value);
  }
  return inputs.flatMap((value) => riskSetFrom(value));
}

function reverseOutputOf(x: ArbiterInput): { reverse: ReverseOut | null; invalid: boolean } {
  const value = x.reverse ?? x.reverseOut ?? (x as unknown as Record<string, unknown>).reverseOutput;
  if (value === undefined || value === null) return { reverse: null, invalid: false };
  if (!isObject(value)) return { reverse: null, invalid: true };
  if ('parsed' in value && !isObject(value.parsed)) return { reverse: null, invalid: true };
  const parsed = isObject(value.parsed) ? value.parsed : value;
  const frame = parsed.problemReframe;
  if (!Array.isArray(parsed.invertedAssumptions) || !parsed.invertedAssumptions.every(hasText) ||
      !Array.isArray(parsed.sequenceInversion) || !parsed.sequenceInversion.every(hasText) ||
      !Array.isArray(parsed.alternativePaths) || !parsed.alternativePaths.every(hasText) ||
      !Array.isArray(parsed.causalChain) || !parsed.causalChain.every((link: unknown) =>
        isObject(link) && hasText(link.cause) && hasText(link.effect) &&
        (link.evidence === undefined || typeof link.evidence === 'string')) ||
      !isObject(frame) || !hasText(frame.original) || !hasText(frame.reframed)) {
    return { reverse: null, invalid: true };
  }
  return { reverse: parsed as unknown as ReverseOut, invalid: false };
}

function synthIteration(n: number, causes: string[]): IterationRecord {
  return { n, verdict: { failureCauses: causes } as Verdict };
}

function coerceIterations(value: unknown, startAt = 1): IterationRecord[] {
  if (!Array.isArray(value)) return [];
  const out: IterationRecord[] = [];
  value.forEach((entry, index) => {
    if (typeof entry === 'string') out.push(synthIteration(startAt + index, [entry]));
    else if (Array.isArray(entry)) out.push(synthIteration(startAt + index, entry.filter(hasText)));
    else if (isObject(entry) && isObject(entry.verdict)) out.push(entry as unknown as IterationRecord);
    else if (isObject(entry) && Array.isArray(entry.failureCauses)) out.push(synthIteration(startAt + index, entry.failureCauses.filter(hasText)));
  });
  return out;
}

function priorIterationsOf(x: ArbiterInput): IterationRecord[] {
  const out: IterationRecord[] = [];
  const seenObjects = new Set<object>();
  const add = (items: IterationRecord[]) => {
    for (const item of items) {
      if (seenObjects.has(item) || item?.n === x.iteration) continue;
      seenObjects.add(item);
      out.push(item);
    }
  };
  add(coerceIterations(x.priorIterations));
  add(coerceIterations(x.iterations));
  add(coerceIterations(x.ledger));
  for (const key of ['prior', 'history', 'iterationHistory'] as const) add(coerceIterations((x as unknown as Record<string, unknown>)[key]));
  for (const key of ['previousFailureCauses', 'failureCauseHistory', 'priorFailureCauses'] as const) {
    const value = (x as unknown as Record<string, unknown>)[key];
    if (!Array.isArray(value)) continue;
    value.forEach((entry, index) => {
      if (typeof entry === 'string') out.push(synthIteration(10_000 + index, [entry]));
      else if (Array.isArray(entry)) out.push(synthIteration(10_000 + index, entry.filter(hasText)));
    });
  }
  return out;
}

type ClassifiedRisk = { risk: Risk; sources: Set<'negative' | 'counterexample'>; explicitBlocking: boolean };
type ReverseEvidence = { label: string; text: string; tier: EvidenceTier };

const CLAIM_STOPWORDS = new Set(['that', 'this', 'with', 'from', 'then', 'than', 'when', 'will', 'would', 'could', 'should', 'fails', 'failed', 'failure']);
function claimTokens(value: string): Set<string> {
  const tokens = String(value || '').toLowerCase().match(/[\p{L}\p{N}]{4,}/gu) || [];
  return new Set(tokens.filter((token) => !CLAIM_STOPWORDS.has(token)));
}

function corroboratingText(claim: string, text: string): boolean {
  const a = claimTokens(claim);
  const b = claimTokens(text);
  if (!a.size || !b.size) return false;
  const overlap = [...a].filter((token) => b.has(token)).length;
  return overlap >= 2 && overlap / Math.min(a.size, b.size) >= 0.5;
}

function severityRank(severity: string): number {
  return { low: 1, med: 2, high: 3, critical: 4 }[severity] || 0;
}

function mergeRiskEntries(entries: ClassifiedRisk[]): ClassifiedRisk[] {
  const merged = new Map<string, ClassifiedRisk>();
  for (const entry of entries) {
    if (!entry.risk || !hasText(entry.risk.id)) continue;
    const key = entry.risk.id.trim();
    const copy: ClassifiedRisk = {
      risk: { ...entry.risk, id: key },
      sources: new Set(entry.sources),
      explicitBlocking: entry.explicitBlocking,
    };
    const prior = merged.get(key);
    if (!prior) {
      merged.set(key, copy);
      continue;
    }
    for (const source of copy.sources) prior.sources.add(source);
    prior.explicitBlocking = prior.explicitBlocking || copy.explicitBlocking;
    prior.risk = {
      ...prior.risk,
      severity: severityRank(copy.risk.severity) > severityRank(prior.risk.severity) ? copy.risk.severity : prior.risk.severity,
      evidence: prior.risk.evidence || copy.risk.evidence,
      repro: prior.risk.repro || copy.risk.repro,
      claim: prior.risk.claim || copy.risk.claim,
    };
  }
  return [...merged.values()];
}

/**
 * Evidence-based arbiter. NOT a majority vote.
 * Weights: executed tests > reproducible risks (with evidence) > sourced claims > speculation.
 * A risk without evidence is discounted (counters over-conservative vetoes); a high/critical risk WITH evidence
 * that the neutral solution did not address blocks acceptance.
 */
@Injectable()
export class ArbiterService {
  judge(x: ArbiterInput): ArbiterVerdict {
    const rationale: string[] = []; const failureCauses: string[] = [...(Array.isArray(x.parseErrors) ? x.parseErrors : [])];
    const cross = emptyCrossVerification();
    const reverseInfo = reverseOutputOf(x);
    const priors = priorIterationsOf(x);
    const priorReverse = [...priors].reverse().find((it) => it.reverse)?.reverse || null;
    const reframeReverse = reverseInfo.reverse || priorReverse;
    if (x.policyBlocked) {
      failureCauses.push(`policy_blocked:${x.policyBlocked}`);
      const reframe = failureReframeAssessment(priors, failureCauses, reframeReverse);
      rationale.push(`policy: ${x.policyBlocked}`, 'meta: blockingCount=0 overGuard=0');
      return { iteration: x.iteration, decision: 'reject', score: 0, rationale, evidence: x.evidence, confirmedRisks: [], discountedRisks: [], failureCauses, reframeRequired: reframe.reframeRequired, reframeGuidance: reframe.guidance, repeatedFailureCauses: reframe.repeatedCauses, crossVerification: cross };
    }
    // ARCH-01: a failed/absent branch (parse error or null output) can never approve.
    for (const k of ['pos', 'neu', 'neg'] as const) if (x[k] == null) failureCauses.push(`branch_missing:${k}`);
    const invalid = invalidBranches(x);
    for (const k of invalid) failureCauses.push(`branch_invalid:${k}`);
    const counterSets = counterexampleSets(x);
    if (counterSets.some((set) => !set.valid)) failureCauses.push('branch_invalid:counterexample');
    if (reverseInfo.invalid) failureCauses.push('branch_invalid:reverse');
    const branchFailed = (Array.isArray(x.parseErrors) && x.parseErrors.length > 0) || invalid.length > 0 ||
      counterSets.some((set) => !set.valid) || reverseInfo.invalid;
    // ARCH-01: finalVerify failure/missing can never approve; its critical findings stay blocking.
    const fv = x.finalVerify;
    const fvBad = fv === null || (fv !== undefined && (fv.ok !== true || !!fv.parseError));
    if (fv === null) failureCauses.push('final_verify_missing');
    else if (fvBad) failureCauses.push(`final_verify_failed:${(fv!.parseError || 'llm_error').slice(0, 120)}`);

    const positiveCandidates = Array.isArray(x.pos?.candidates) ? x.pos.candidates.filter((c) => c && hasText(c.id)) : [];
    const chosen = new Set((x.neu?.chosen || []).filter(hasText));
    const positiveIds = new Set(positiveCandidates.map((candidate) => candidate.id));
    for (const candidate of positiveCandidates) {
      const sourced = Array.isArray(candidate.sources) && candidate.sources.some(hasText);
      if (sourced) pushUnique(cross.positiveCandidates.sourced, candidate.id);
      else pushUnique(cross.positiveCandidates.speculative, candidate.id);
      if (chosen.has(candidate.id)) pushUnique(cross.positiveCandidates.adopted, candidate.id);
    }
    for (const id of chosen) {
      if (!positiveIds.has(id)) {
        pushUnique(cross.contradictions, `neutral_chosen_unknown_positive:${id}`);
        failureCauses.push(`cross_verify_neutral_unknown_candidate:${id}`);
      }
    }

    const reverseEvidence: ReverseEvidence[] = [];
    if (reverseInfo.reverse) {
      const reverse = reverseInfo.reverse;
      const causal = Array.isArray(reverse.causalChain) ? reverse.causalChain : [];
      causal.forEach((link, index) => {
        const label = `R${index + 1}`;
        const tier = evidenceTextTier(link?.evidence);
        if (tier === 'speculation') pushUnique(cross.reverse.speculative, label);
        else {
          pushUnique(cross.reverse.evidenced, label);
          reverseEvidence.push({ label, text: `${link?.cause || ''} ${link?.effect || ''}`, tier });
        }
      });
      for (const value of [...(reverse.invertedAssumptions || []), ...(reverse.sequenceInversion || [])].filter(hasText)) {
        pushUnique(cross.reverse.speculative, value.slice(0, 80));
      }
      if (hasText(reverse.problemReframe?.reframed)) cross.reverse.reframe = reverse.problemReframe.reframed.trim();
    }

    const evidence = Array.isArray(x.evidence) ? x.evidence : [];
    const tests = evidence.filter((e) => e.kind === 'test');
    const passingTest = (e: Evidence) => e.ok === true && (e.exitCode === undefined || e.exitCode === 0);
    const testOk = tests.length > 0 && tests.every(passingTest);
    cross.tests.total = tests.length;
    cross.tests.passed = tests.filter(passingTest).length;
    cross.tests.failed = tests.length - cross.tests.passed;

    const negativeRisks = validNegativeOutput(x.neg) ? x.neg.risks : [];
    const negativeBlocking = new Set(Array.isArray(x.neg?.blocking) ? x.neg.blocking.filter(hasText) : []);
    const riskEntries: ClassifiedRisk[] = [
      ...negativeRisks.map((risk) => ({ risk, sources: new Set<'negative' | 'counterexample'>(['negative']), explicitBlocking: negativeBlocking.has(risk.id) })),
      ...counterSets.flatMap((set) => set.risks.map((risk) => ({ risk, sources: new Set<'negative' | 'counterexample'>(['counterexample']), explicitBlocking: set.blocking.has(risk.id) }))),
    ];
    const risks = mergeRiskEntries(riskEntries);
    const independentSupport = risks.flatMap((entry) => {
      const tier = riskEvidenceTier(entry.risk);
      return tier === 'speculation' ? [] : [{ id: entry.risk.id, claim: entry.risk.claim, tier }];
    });
    const confirmed: string[] = []; const discounted: string[] = [];
    let overGuard = 0;
    for (const entry of risks) {
      const r = entry.risk;
      let tier = riskEvidenceTier(r);
      const reverseSupport = tier === 'speculation'
        ? reverseEvidence.find((item) => corroboratingText(r.claim, item.text))
        : undefined;
      if (reverseSupport) {
        tier = reverseSupport.tier;
        pushUnique(cross.reverse.evidenced, `${reverseSupport.label}->${r.id}`);
      }
      const riskSupport = tier === 'speculation'
        ? independentSupport.find((item) => item.id !== r.id && corroboratingText(r.claim, item.claim))
        : undefined;
      if (riskSupport) tier = riskSupport.tier;
      const severe = r.severity === 'high' || r.severity === 'critical';
      if (tier === 'speculation') {
        discounted.push(r.id);
        pushUnique(cross.counterexamples.speculative, r.id);
        if (severe) overGuard++;
        continue;
      }
      if (tier === 'reproducible_counterexample') pushUnique(cross.counterexamples.reproducible, r.id);
      else pushUnique(cross.counterexamples.sourced, r.id);
      const dedicatedCounterexample = entry.sources.has('counterexample');
      const reproducibleBlock = tier === 'reproducible_counterexample' && (severe || entry.explicitBlocking || dedicatedCounterexample);
      const sourcedBlock = tier === 'sourced_claim' && (severe || entry.explicitBlocking);
      const blocking = reproducibleBlock || sourcedBlock;
      if (blocking) {
        confirmed.push(r.id);
        pushUnique(cross.counterexamples.blocking, r.id);
      }
    }
    if (fv !== undefined && fv !== null) for (const id of fv.criticalIds || []) if (!confirmed.includes(id)) confirmed.push(id);
    if ((fv?.criticalIds || []).length) failureCauses.push(`final_verify_critical:${fv!.criticalIds!.join(',')}`);

    const addressed = new Set((x.neu?.addressedRisks || []).filter(hasText));
    const rejected = new Set((x.neu?.rejectedRisks || []).filter((r) => r && hasText(r.id)).map((r) => r.id));
    for (const id of confirmed) {
      if (addressed.has(id)) pushUnique(cross.contradictions, `${id}:neutral_addressed_but_evidence_re_raised`);
      if (rejected.has(id)) pushUnique(cross.contradictions, `${id}:neutral_rejected_but_evidence_re_raised`);
    }

    let score = 0;
    if (x.hasTest || tests.length) {
      if (testOk) { score += 0.5; rationale.push('tests passed (+0.50)'); } else { failureCauses.push(tests.length ? `test_failed(exit=${tests.map((t) => t.exitCode).join(',')})` : 'test_not_run'); rationale.push('tests failed or not run (+0)'); }
      if (x.neu?.plan) score += 0.15;
      if ((x.neu?.chosen || []).length) score += 0.1;
    } else {
      if (x.neu?.plan) { score += 0.4; rationale.push('neutral plan parsed (+0.40)'); } else failureCauses.push('neutral_no_plan');
      if ((x.neu?.chosen || []).length) {
        const adoptedSourced = cross.positiveCandidates.adopted.some((id) => cross.positiveCandidates.sourced.includes(id));
        score += adoptedSourced ? 0.15 : 0.1;
        rationale.push(adoptedSourced ? 'adopted sourced positive candidate (+0.15)' : 'adopted speculative positive candidate (+0.10)');
      }
      if ((x.neu?.files || []).length) score += 0.1;
    }
    if (!confirmed.length) { score += 0.1; rationale.push('no evidenced high/critical risk on the table (+0.10)'); }
    if (!confirmed.length) { score += 0.15; rationale.push('no unaddressed evidenced high/critical risk (+0.15)'); }
    else { failureCauses.push(`confirmed_risks:${confirmed.join(',')}`); rationale.push(`blocking risks with evidence: ${confirmed.join(',')}`); }
    if (discounted.length) rationale.push(`discounted ${discounted.length} risk(s) without qualifying evidence`);
    if (cross.counterexamples.sourced.length) rationale.push(`sourced claim(s) below reproducible-counterexample weight: ${cross.counterexamples.sourced.join(',')}`);
    if (cross.positiveCandidates.speculative.length) rationale.push(`speculative positive candidate(s) carry no evidence weight: ${cross.positiveCandidates.speculative.join(',')}`);
    if (!x.pos?.candidates?.length) failureCauses.push('positive_no_candidates');
    const reframe = failureReframeAssessment(priors, failureCauses, reframeReverse);
    if (reframe.reframeRequired) rationale.push(`reframeRequired=true repeated failure cause(s): ${reframe.repeatedCauses.join('; ')}`);
    if (cross.contradictions.length) rationale.push(`cross-verification contradictions: ${cross.contradictions.join('; ')}`);
    rationale.push('evidence weights: executed tests > reproducible counterexamples > sourced claims > speculation');
    rationale.push(`meta: blockingCount=${confirmed.length} overGuard=${overGuard}`);
    score = Math.max(0, Math.min(1, score));
    let decision: Verdict['decision'];
    if (score >= x.acceptScore && !confirmed.length && !branchFailed && !fvBad && (!x.hasTest || testOk) && !cross.tests.failed) decision = 'accept';
    else if (x.iteration >= x.maxIterations) decision = 'escalate';
    else decision = 'revise';
    return { iteration: x.iteration, decision, score, rationale, evidence: x.evidence, confirmedRisks: confirmed, discountedRisks: discounted, failureCauses, reframeRequired: reframe.reframeRequired, reframeGuidance: reframe.guidance, repeatedFailureCauses: reframe.repeatedCauses, crossVerification: cross };
  }
}
