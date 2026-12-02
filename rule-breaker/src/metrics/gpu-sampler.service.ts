import { Injectable } from '@nestjs/common';
import { execFile } from 'child_process';

export interface GpuSample { index: number; name: string; usedMiB: number; totalMiB: number; util: number }

@Injectable()
export class GpuSamplerService {
  sample(): Promise<GpuSample[]> {
    return new Promise((resolve) => {
      execFile('nvidia-smi', ['--query-gpu=index,name,memory.used,memory.total,utilization.gpu', '--format=csv,noheader,nounits'], { windowsHide: true, timeout: 10_000 }, (err, out) => {
        if (err) return resolve([]);
        resolve(out.trim().split(/\r?\n/).filter(Boolean).map((l) => { const [i, n, u, t, g] = l.split(',').map((s) => s.trim()); return { index: +i, name: n, usedMiB: +u, totalMiB: +t, util: +g }; }));
      });
    });
  }
  /** Samples every intervalMs until stop() is called; returns peak used MiB per GPU index. */
  track(intervalMs = 2000): { stop: () => Promise<Record<string, number>> } {
    const peak: Record<string, number> = {}; let alive = true;
    const loop = async () => { while (alive) { for (const s of await this.sample()) peak[String(s.index)] = Math.max(peak[String(s.index)] || 0, s.usedMiB); await new Promise((r) => setTimeout(r, intervalMs)); } };
    const p = loop();
    return { stop: async () => { alive = false; await p; return peak; } };
  }
}
