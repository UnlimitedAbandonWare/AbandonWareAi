import { Injectable } from '@nestjs/common';
import * as fs from 'fs';
import { MetricEvent, RunRecord } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';

/** Append-only JSONL metric store (var/metrics/events.jsonl) + summary over persisted runs (var/runs/*.json). */
@Injectable()
export class MetricsService {
  constructor(private readonly cfg: RbConfigService) {}
  emit(ev: Omit<MetricEvent, 'ts'>): void {
    fs.appendFileSync(this.cfg.dataPath('metrics', 'events.jsonl'), JSON.stringify({ ts: new Date().toISOString(), ...ev }) + '\n', 'utf8');
  }
  summary(sinceIso?: string): Record<string, unknown> {
    const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
    const runs: RunRecord[] = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith('.json')).map((f) => { try { return JSON.parse(fs.readFileSync(`${dir}/${f}`, 'utf8')); } catch { return null; } }).filter(Boolean) : [];
    const rs = sinceIso ? runs.filter((r) => r.startedAt >= sinceIso) : runs;
    const finished = rs.filter((r) => r.finishedAt);
    let posTotal = 0, posAdopted = 0, tests = 0, testsOk = 0, selfFix = 0;
    const causes: Record<string, number> = {}; const tokens: Record<string, { prompt: number; completion: number; calls: number }> = {};
    const gpuPeak: Record<string, number> = {};
    for (const r of rs) {
      selfFix += Math.max(0, r.iterations.length - 1);
      for (const [k, v] of Object.entries(r.gpuPeakMiB || {})) gpuPeak[k] = Math.max(gpuPeak[k] || 0, v);
      for (const it of r.iterations) {
        if (it.positive) { posTotal++; if ((it.neutral?.parsed?.chosen || []).length) posAdopted++; }
        for (const e of it.verdict?.evidence || []) if (e.kind === 'test') { tests++; if (e.ok) testsOk++; }
        for (const c of it.verdict?.failureCauses || []) { const k = c.split('(')[0].split(':')[0]; causes[k] = (causes[k] || 0) + 1; }
        for (const b of [it.positive, it.neutral, it.negative]) {
          if (!b) continue; const k = `${b.branch}:${b.llm.provider}:${b.llm.model}`;
          tokens[k] = tokens[k] || { prompt: 0, completion: 0, calls: 0 };
          tokens[k].prompt += b.llm.usage.promptTokens; tokens[k].completion += b.llm.usage.completionTokens; tokens[k].calls++;
        }
      }
    }
    const rate = (a: number, b: number) => (b ? +(a / b).toFixed(3) : null);
    return {
      runs: rs.length, finished: finished.length,
      completionRate: rate(rs.filter((r) => r.status === 'accepted').length, finished.length),
      explorationSuccessRate: rate(posAdopted, posTotal),
      codeVerificationPassRate: rate(testsOk, tests),
      selfFixCount: selfFix, avgIterations: rate(rs.reduce((s, r) => s + r.iterations.length, 0), rs.length),
      failureCauses: causes, tokens, gpuPeakMiB: gpuPeak,
      byStatus: rs.reduce((m: Record<string, number>, r) => { m[r.status] = (m[r.status] || 0) + 1; return m; }, {}),
    };
  }
}
