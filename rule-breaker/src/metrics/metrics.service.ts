import { Injectable } from '@nestjs/common';
import * as fs from 'fs';
import { MetricEvent, RunRecord } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';

/** Append-only JSONL metric store (var/metrics/events.jsonl) + summary over persisted runs (var/runs/*.json). */
@Injectable()
export class MetricsService {
  maxEventLogBytes = 10 * 1024 * 1024;

  constructor(private readonly cfg: RbConfigService) {}

  emit(ev: Omit<MetricEvent, 'ts'>): void {
    const ts = new Date().toISOString();
    const line = JSON.stringify({ ts, ...ev }) + '\n';
    const file = this.cfg.dataPath('metrics', 'events.jsonl');
    const stat = fs.statSync(file, { throwIfNoEntry: false });
    if (stat && stat.size + Buffer.byteLength(line, 'utf8') > this.maxEventLogBytes) {
      const prefix = this.cfg.dataPath('metrics', 'events-' + ts.slice(0, 10));
      let archive = prefix + '.jsonl';
      for (let n = 1; fs.existsSync(archive); n++) archive = prefix + '-' + n + '.jsonl';
      fs.renameSync(file, archive);
    }
    fs.appendFileSync(file, line, 'utf8');
  }

  summary(sinceIso?: string, bucket?: string): Record<string, unknown> {
    const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
    const runs: RunRecord[] = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith('.json')).map((f) => { try { return JSON.parse(fs.readFileSync(`${dir}/${f}`, 'utf8')); } catch { return null; } }).filter(Boolean) : [];
    const rs = sinceIso ? runs.filter((r) => r.startedAt >= sinceIso) : runs;
    const finished = rs.filter((r) => r.finishedAt);
    let posTotal = 0, posAdopted = 0, tests = 0, testsOk = 0, selfFix = 0;
    const causes: Record<string, number> = {}; const tokens: Record<string, { prompt: number; completion: number; calls: number }> = {};
    const gpuPeak: Record<string, number> = {};
    const daily = new Map<string, { runs: number; finished: number; accepted: number; selfFixCount: number }>();
    for (const r of rs) {
      const fixes = Math.max(0, r.iterations.length - 1);
      selfFix += fixes;
      if (bucket === 'day') {
        const date = r.startedAt.slice(0, 10);
        const day = daily.get(date) ?? { runs: 0, finished: 0, accepted: 0, selfFixCount: 0 };
        day.runs++;
        day.finished += Number(!!r.finishedAt);
        day.accepted += Number(r.status === 'accepted');
        day.selfFixCount += fixes;
        daily.set(date, day);
      }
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
      ...(bucket === 'day' && {
        trend: Array.from(daily.keys()).sort().map((date) => {
          const { runs, finished, accepted, selfFixCount } = daily.get(date)!;
          return { date, runs, completionRate: rate(accepted, finished), selfFixCount };
        }),
      }),
      byStatus: rs.reduce((m: Record<string, number>, r) => { m[r.status] = (m[r.status] || 0) + 1; return m; }, {}),
    };
  }
}
