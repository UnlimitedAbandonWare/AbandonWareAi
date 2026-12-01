import { IterationRecord } from '../contracts/types';

/** Risk resolution state tracked across iterations (sol-01 ARCH-05). Owner: oa-03 / rb-04 lane. */
export type RiskState = 'open' | 'addressed' | 'verified';
export interface RiskEntry { id: string; state: RiskState; severity?: string; firstIter: number; lastIter: number }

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
  if (line && out.length) {
    const last = out[out.length - 1];
    // The branch prompt keeps only the first 600 analysis characters; put current state first.
    last.failureAnalysis = `riskStates: ${line}` + (last.failureAnalysis ? `\n  ${last.failureAnalysis}` : '');
  }
  return out;
}
