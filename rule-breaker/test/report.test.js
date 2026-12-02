// node --test test/report.test.js  (runs against dist/; `npm test` builds first)
const test = require('node:test');
const assert = require('node:assert');
const { renderReport, escapeHtml } = require('../dist/report/report.html');

// summary shaped like MetricsService.summary() incl. trend from ?bucket=day
const summary = {
  runs: 3, finished: 3,
  completionRate: 0.333,
  explorationSuccessRate: 0.5,
  codeVerificationPassRate: 0.75,
  selfFixCount: 4,
  avgIterations: 2.333,
  failureCauses: { test_failed: 7, parse_error: 5, timeout: 4, gate_denied: 3, llm_error: 2, dropped_cause: 1 },
  tokens: {
    'positive:ollama:qwen3.5:9b': { prompt: 600, completion: 300, calls: 6 },
    'negative:codex-oauth:gpt-6.1-sol': { prompt: 180, completion: 54, calls: 6 },
  },
  gpuPeakMiB: { '0': 7820, '1': 21500 },
  byStatus: { accepted: 1, failed: 2 },
  trend: [
    { date: '2026-11-08', runs: 1, completionRate: 1, selfFixCount: 0 },
    { date: '2026-11-09', runs: 1, completionRate: 0, selfFixCount: 1 },
    { date: '2026-11-10', runs: 1, completionRate: 0, selfFixCount: 2 },
  ],
};
const runs = [
  { runId: 'rb-aaa111', status: 'accepted', source: 'cli', goal: 'fix <script>alert("x")</script> & "quotes" <b>', iterations: 2, startedAt: '2026-11-08T10:00:00Z', finishedAt: '2026-11-08T11:00:00Z' },
  { runId: 'rb-bbb222', status: 'failed', source: 'api', goal: 'plain goal', iterations: 3, startedAt: '2026-11-09T10:00:00Z' },
];

const html = renderReport(summary, runs);

test('renderReport returns a full HTML document', () => {
  assert.strictEqual(typeof html, 'string');
  assert.match(html, /<!doctype html/i);
  assert.match(html, /<\/html>/);
});

test('report contains all 7 metrics: exploration, verify, selfFix, failure Top5, tokens, gpuPeak, completion', () => {
  for (const m of ['explorationSuccessRate', 'codeVerificationPassRate', 'selfFixCount', 'failureCauses', 'tokens', 'gpuPeakMiB', 'completionRate']) {
    assert.ok(html.includes(`data-metric="${m}"`), `missing metric ${m}`);
  }
  // rendered values, not just labels
  assert.ok(html.includes('50.0%'), 'explorationSuccessRate value');   // 0.5
  assert.ok(html.includes('75.0%'), 'codeVerificationPassRate value'); // 0.75
  assert.ok(html.includes('33.3%'), 'completionRate value');           // 0.333
  assert.ok(html.includes('7820'), 'gpu peak MiB');
  assert.ok(html.includes('21500'), 'gpu peak MiB gpu1');
  assert.ok(html.includes('qwen3.5:9b'), 'token row model');
});

test('failure causes are Top5 only, sorted by count desc', () => {
  const i = html.indexOf('data-metric="failureCauses"');
  const j = html.indexOf('data-metric="', i + 10);
  const section = html.slice(i, j > i ? j : undefined);
  assert.ok(section.includes('test_failed'));
  assert.ok(section.includes('llm_error'));
  assert.ok(!section.includes('dropped_cause'), '6th cause must be cut');
  assert.ok(section.indexOf('test_failed') < section.indexOf('parse_error'), 'sorted desc');
});

test('improvement trend section renders per-day rows', () => {
  assert.ok(html.includes('data-metric="trend"'));
  for (const d of ['2026-11-08', '2026-11-09', '2026-11-10']) assert.ok(html.includes(d), d);
});

test('user input (goal) is HTML-escaped in run rows', () => {
  assert.ok(!html.includes('<script>alert'), 'raw script tag must not appear');
  assert.ok(html.includes('&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;'));
  assert.ok(html.includes('&amp;'));
  // escaping must not break the page itself
  assert.match(html, /<\/html>/);
});

test('no external assets: inline CSS/SVG only', () => {
  assert.ok(!/src\s*=\s*"https?:/i.test(html), 'no external script/img src');
  assert.ok(!/href\s*=\s*"https?:/i.test(html), 'no external stylesheet link');
  assert.ok(html.includes('<style>'), 'inline style present');
  assert.ok(html.includes('<svg'), 'inline svg bars present');
});

test('tolerates missing fields (empty summary/runs, no trend)', () => {
  const h = renderReport({}, []);
  assert.match(h, /<!doctype html/i);
  assert.ok(h.includes('data-metric="trend"') || h.includes('data-metric="runs"'));
});

test('escapeHtml escapes all five chars', () => {
  assert.strictEqual(escapeHtml(`a<b>&"'`), 'a&lt;b&gt;&amp;&quot;&#39;');
});
