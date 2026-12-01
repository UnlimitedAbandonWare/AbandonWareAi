// Pure HTML renderer for the /report dashboard. Inline CSS + inline SVG only — zero external assets.

export interface ReportRun {
  runId?: string;
  status?: string;
  source?: string;
  goal?: string;
  iterations?: number;
  startedAt?: string;
  finishedAt?: string;
}

export interface ReportTrendRow {
  date?: string;
  runs?: number;
  completionRate?: number | null;
  selfFixCount?: number;
}

export interface ReportSummary {
  runs?: number;
  finished?: number;
  completionRate?: number | null;
  explorationSuccessRate?: number | null;
  codeVerificationPassRate?: number | null;
  selfFixCount?: number;
  avgIterations?: number | null;
  failureCauses?: Record<string, number>;
  tokens?: Record<string, { prompt?: number; completion?: number; calls?: number }>;
  gpuPeakMiB?: Record<string, number>;
  byStatus?: Record<string, number>;
  trend?: ReportTrendRow[];
}

export function escapeHtml(s: unknown): string {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

const pct = (v: number | null | undefined): string => (v == null ? 'n/a' : `${(v * 100).toFixed(1)}%`);
const num = (v: number | null | undefined): string => (v == null ? 'n/a' : String(v));

/** Inline SVG bar; ratio is clamped to [0,1]. */
function bar(ratio: number | null | undefined, color = '#4f8ef7'): string {
  const w = Math.max(0, Math.min(100, (ratio ?? 0) * 100));
  return `<svg class="bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect width="100" height="8" rx="2" fill="#26304a"/><rect width="${w.toFixed(1)}" height="8" rx="2" fill="${color}"/></svg>`;
}

function kpi(metric: string, label: string, value: string, ratio: number | null | undefined): string {
  return `<div class="kpi" data-metric="${metric}"><div class="kpi-label">${escapeHtml(label)}</div><div class="kpi-val">${escapeHtml(value)}</div>${bar(ratio)}</div>`;
}

const CSS = `:root{color-scheme:dark}
body{margin:0;background:#0e1220;color:#dfe6f5;font:14px/1.45 system-ui,'Segoe UI',Roboto,sans-serif}
main{max-width:960px;margin:0 auto;padding:24px}
h1{font-size:20px;margin:0 0 4px}
.sub{color:#8b96b8;font-size:12px;margin-bottom:20px}
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:20px}
.kpi{background:#171d33;border:1px solid #26304a;border-radius:8px;padding:12px}
.kpi-label{color:#8b96b8;font-size:11px;text-transform:uppercase;letter-spacing:.05em}
.kpi-val{font-size:22px;font-weight:600;margin:4px 0 8px}
.bar{display:block;width:100%;height:8px}
section{background:#141a2c;border:1px solid #26304a;border-radius:8px;padding:16px;margin-bottom:16px}
h2{font-size:14px;margin:0 0 12px;color:#aeb9dc}
.row{display:grid;grid-template-columns:160px 1fr 110px;gap:10px;align-items:center;margin:6px 0}
.row-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:ui-monospace,Consolas,monospace;font-size:12px}
.row-val{text-align:right;color:#aeb9dc;font-family:ui-monospace,Consolas,monospace;font-size:12px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #232c49;vertical-align:top}
th{color:#8b96b8;font-weight:600}
td .bar{width:80px;display:inline-block;vertical-align:middle;margin-left:8px}
.goal{max-width:420px;word-break:break-word}
.mono{font-family:ui-monospace,Consolas,monospace;font-size:12px}
.empty{color:#5c6787}`;

export function renderReport(summary: ReportSummary = {}, runs: ReportRun[] = []): string {
  const s = summary || {};
  const causes = Object.entries(s.failureCauses || {}).sort((a, b) => b[1] - a[1]).slice(0, 5);
  const maxCause = Math.max(1, ...causes.map(([, c]) => c));
  const tokens = Object.entries(s.tokens || {});
  const gpus = Object.entries(s.gpuPeakMiB || {});
  const maxGpu = Math.max(1, ...gpus.map(([, v]) => v || 0));
  const trend = Array.isArray(s.trend) ? s.trend : [];
  const rows = Array.isArray(runs) ? runs : [];
  const totalTok = tokens.reduce((a, [, t]) => ({ prompt: a.prompt + (t?.prompt || 0), completion: a.completion + (t?.completion || 0), calls: a.calls + (t?.calls || 0) }), { prompt: 0, completion: 0, calls: 0 });

  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Rule Breaker — report</title><style>${CSS}</style></head>
<body><main>
<h1>Rule Breaker — report</h1>
<div class="sub">generated ${escapeHtml(new Date().toISOString())} · runs ${num(s.runs)} · finished ${num(s.finished)} · avg iterations ${num(s.avgIterations)}</div>
<div class="kpi-grid">
${kpi('explorationSuccessRate', 'Exploration success', pct(s.explorationSuccessRate), s.explorationSuccessRate)}
${kpi('codeVerificationPassRate', 'Verify pass', pct(s.codeVerificationPassRate), s.codeVerificationPassRate)}
${kpi('completionRate', 'Completion', pct(s.completionRate), s.completionRate)}
${kpi('selfFixCount', 'Self-fixes', num(s.selfFixCount), 0)}
</div>
<section data-metric="failureCauses"><h2>Failure causes · Top 5</h2>
${causes.length ? causes.map(([k, c]) => `<div class="row"><span class="row-label">${escapeHtml(k)}</span>${bar(c / maxCause, '#f76b4f')}<span class="row-val">${c}</span></div>`).join('') : '<p class="empty">no data</p>'}
</section>
<section data-metric="tokens"><h2>Tokens</h2>
<table><thead><tr><th>branch · provider · model</th><th>prompt</th><th>completion</th><th>calls</th></tr></thead><tbody>
${tokens.map(([k, t]) => `<tr><td class="mono">${escapeHtml(k)}</td><td>${num(t?.prompt)}</td><td>${num(t?.completion)}</td><td>${num(t?.calls)}</td></tr>`).join('') || '<tr><td colspan="4" class="empty">no data</td></tr>'}
${tokens.length ? `<tr><th>total</th><th>${totalTok.prompt}</th><th>${totalTok.completion}</th><th>${totalTok.calls}</th></tr>` : ''}
</tbody></table></section>
<section data-metric="gpuPeakMiB"><h2>GPU peak</h2>
${gpus.length ? gpus.map(([k, v]) => `<div class="row"><span class="row-label">GPU ${escapeHtml(k)}</span>${bar((v || 0) / maxGpu, '#4ff78e')}<span class="row-val">${num(v)} MiB</span></div>`).join('') : '<p class="empty">no data</p>'}
</section>
<section data-metric="trend"><h2>Improvement trend</h2>
<table><thead><tr><th>date</th><th>runs</th><th>completion</th><th>self-fixes</th></tr></thead><tbody>
${trend.map((t) => `<tr><td class="mono">${escapeHtml(t?.date)}</td><td>${num(t?.runs)}</td><td>${pct(t?.completionRate)}${bar(t?.completionRate)}</td><td>${num(t?.selfFixCount)}</td></tr>`).join('') || '<tr><td colspan="4" class="empty">no trend data</td></tr>'}
</tbody></table></section>
<section data-metric="runs"><h2>Recent runs</h2>
<table><thead><tr><th>run</th><th>status</th><th>source</th><th>iters</th><th>started</th><th>goal</th></tr></thead><tbody>
${rows.map((r) => `<tr><td class="mono">${escapeHtml(r?.runId)}</td><td>${escapeHtml(r?.status)}</td><td>${escapeHtml(r?.source)}</td><td>${num(r?.iterations)}</td><td class="mono">${escapeHtml(r?.startedAt)}</td><td class="goal">${escapeHtml(r?.goal)}</td></tr>`).join('') || '<tr><td colspan="6" class="empty">no runs</td></tr>'}
</tbody></table></section>
</main></body></html>`;
}
