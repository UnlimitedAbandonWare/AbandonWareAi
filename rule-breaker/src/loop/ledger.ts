import { IterationRecord, ReverseOut } from '../contracts/types';

/** Risk resolution state tracked across iterations (sol-01 ARCH-05). Owner: oa-03 / rb-04 lane. */
export type RiskState = 'open' | 'addressed' | 'verified';
export interface RiskEntry { id: string; state: RiskState; severity?: string; firstIter: number; lastIter: number }

export interface FailureReframeAssessment {
  reframeRequired: boolean;
  repeatedCauses: string[];
  occurrences: Record<string, number>;
  guidance: string[];
}

export function canonicalFailureCause(cause: unknown): string {
  return String(cause ?? '').trim().replace(/\s+/g, ' ').toLowerCase();
}

function nonEmpty(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function pushUnique(out: string[], value: string): void {
  if (!out.includes(value)) out.push(value);
}

export function problemRedefinitionGuidance(repeatedCauses: string[], reverse?: ReverseOut | null): string[] {
  const guidance: string[] = [];
  const causes = repeatedCauses.join('; ');
  const original = reverse?.problemReframe?.original;
  const reframed = reverse?.problemReframe?.reframed;
  if (nonEmpty(reframed)) {
    pushUnique(guidance, `Problem redefinition: replace "${nonEmpty(original) ? original.trim() : 'the failed framing'}" with "${reframed.trim()}" and verify the reframed invariant before editing again.`);
  }
  const inverted = (reverse?.invertedAssumptions || []).filter(nonEmpty);
  if (inverted.length) pushUnique(guidance, `Invert the assumption that kept repeating: ${inverted[0].trim()}.`);
  const alternatives = (reverse?.alternativePaths || []).filter(nonEmpty);
  if (alternatives.length) pushUnique(guidance, `Do not repeat the failed patch shape; take an untried path: ${alternatives[0].trim()}.`);
  if (!guidance.length) {
    pushUnique(guidance, `Stop repeating the approach behind ${causes}; redefine the problem around the invariant that keeps failing, state the assumption being removed, and require one falsifiable check before editing.`);
  } else {
    pushUnique(guidance, `Tie the reframe to the repeated failure cause(s): ${causes}; do not submit the same patch shape again.`);
  }
  return guidance.slice(0, 4);
}

export function failureReframeAssessment(iters: IterationRecord[] = [], currentCauses: string[] = [], reverse?: ReverseOut | null, minOccurrences = 2): FailureReframeAssessment {
  const seen = new Map<string, { cause: string; iterations: Set<string> }>();
  const addIteration = (causes: unknown, iterationKey: string) => {
    if (!Array.isArray(causes)) return;
    const local = new Set<string>();
    for (const raw of causes) {
      const display = String(raw ?? '').trim().replace(/\s+/g, ' ');
      const key = canonicalFailureCause(raw);
      if (!key || local.has(key)) continue;
      local.add(key);
      const entry = seen.get(key) || { cause: display, iterations: new Set<string>() };
      if (!entry.cause && display) entry.cause = display;
      entry.iterations.add(iterationKey);
      seen.set(key, entry);
    }
  };
  (iters || []).forEach((it, index) => {
    const n = typeof it?.n === 'number' ? it.n : index + 1;
    addIteration(it?.verdict?.failureCauses, `iter:${n}`);
  });
  addIteration(currentCauses, 'current');
  const repeated = [...seen.values()].filter((entry) => entry.iterations.size >= minOccurrences).map((entry) => entry.cause);
  const occurrences: Record<string, number> = {};
  for (const entry of seen.values()) if (entry.iterations.size >= minOccurrences) occurrences[entry.cause] = entry.iterations.size;
  return {
    reframeRequired: repeated.length > 0,
    repeatedCauses: repeated,
    occurrences,
    guidance: repeated.length ? problemRedefinitionGuidance(repeated, reverse) : [],
  };
}

export function repeatedFailureCauses(iters: IterationRecord[] = [], currentCauses: string[] = [], minOccurrences = 2): string[] {
  return failureReframeAssessment(iters, currentCauses, null, minOccurrences).repeatedCauses;
}

/**
 * Derives per-risk resolution state from accumulated iterations:
 * evidence-backed or arbiter-confirmed -> open; neutral addressedRisks claim -> addressed;
 * a successful critique and verdict that stop confirming it -> verified; re-confirmed later -> open again.
 */
export function riskStates(iters: IterationRecord[]): RiskEntry[] {
  const m = new Map<string, RiskEntry>();
  const sev: Record<string, string> = {};
  for (const it of iters) {
    const confirmed = new Set<string>(it.verdict?.confirmedRisks || []);
    for (const r of it.negative?.parsed?.risks || []) if (r.evidence) { confirmed.add(r.id); sev[r.id] = r.severity; }
    for (const id of it.neutral?.parsed?.addressedRisks || []) {
      const e = m.get(id);
      if (e && e.state !== 'verified') { e.state = 'addressed'; e.lastIter = it.n; }
    }
    for (const id of confirmed) {
      const e = m.get(id);
      if (e) { e.state = 'open'; e.lastIter = it.n; } else m.set(id, { id, state: 'open', severity: sev[id], firstIter: it.n, lastIter: it.n });
    }
    if (it.verdict && it.negative?.llm.ok && it.negative.parsed) {
      for (const e of m.values()) if (e.state === 'addressed' && !confirmed.has(e.id)) { e.state = 'verified'; e.lastIter = it.n; }
    }
  }
  return [...m.values()];
}

/** One-line digest, e.g. "N1=verified N2=open". */
export function riskStateLine(iters: IterationRecord[]): string {
  return riskStates(iters).map((s) => `${s.id}=${s.state}`).join(' ');
}

/**
 * Bounded prompt view of the accumulated ledger (sol-01 ARCH-05): returns copies (never mutates the
 * persisted run record), compresses failure analyses older than `keepRecent` iterations, dedupes
 * identical repeats, and prepends the current risk-state line so branches see resolution transitions.
 */
export function compressIters(iters: IterationRecord[], keepRecent = 2): IterationRecord[] {
  const cutoff = iters.length - keepRecent;
  const out = iters.map((it, i) => {
    const c: IterationRecord = { ...it };
    const fa = c.failureAnalysis;
    if (i < cutoff && fa) {
      const prev = iters[i - 1]?.failureAnalysis;
      c.failureAnalysis = prev && prev.slice(0, 160) === fa.slice(0, 160)
        ? `(repeat of iter ${iters[i - 1].n} analysis)`
        : fa.slice(0, 160) + (fa.length > 160 ? '…[compressed]' : '');
    }
    return c;
  });
  const line = riskStateLine(iters);
  const reverse = [...iters].reverse().find((it) => it.reverse)?.reverse || null;
  const reframe = failureReframeAssessment(iters, [], reverse);
  if ((line || reframe.reframeRequired) && out.length) {
    const last = out[out.length - 1];
    const prefix: string[] = [];
    if (line) prefix.push(`riskStates: ${line}`);
    if (reframe.reframeRequired) {
      prefix.push(`reframeRequired=true repeatedFailureCauses=${reframe.repeatedCauses.join('; ')}`);
      prefix.push(`reframeGuidance: ${reframe.guidance.join(' | ')}`);
      (last as IterationRecord & { reframeRequired?: boolean; reframeGuidance?: string[] }).reframeRequired = true;
      (last as IterationRecord & { reframeRequired?: boolean; reframeGuidance?: string[] }).reframeGuidance = reframe.guidance;
    }
    // The branch prompt keeps only the first 600 analysis characters; put current state first.
    last.failureAnalysis = prefix.join('\n  ') + (last.failureAnalysis ? `\n  ${last.failureAnalysis}` : '');
  }
  return out;
}
