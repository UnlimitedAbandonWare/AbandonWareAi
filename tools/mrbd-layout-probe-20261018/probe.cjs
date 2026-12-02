// MRBD 600x600 layout probe — runs fixture.html in headless Chrome, extracts
// the <pre id="probe-results"> JSON, prints a verdict table. No server needed.
'use strict';
const { spawnSync } = require('child_process');
const fs = require('fs'), path = require('path'), os = require('os');
const CHROME = process.env.PROBE_CHROME || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const OUT = process.argv[2] || path.resolve(__dirname, '../../data/agent-handoff/devin-mrbd-layout-probe-66df96d4');
const fixture = path.resolve(__dirname, 'fixture.html');
const url = 'file:///' + fixture.replace(/\\/g, '/') + '?preview=1#view=' + 'a'.repeat(64);
fs.mkdirSync(OUT, { recursive: true });
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'mrbd-probe-'));
const t0 = Date.now();
const r = spawnSync(CHROME, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--disable-extensions', '--mute-audio', '--user-data-dir=' + tmp,
  '--window-size=600,600', '--virtual-time-budget=30000', '--dump-dom', url
], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, timeout: 90000 });
const dom = r.stdout || '';
fs.writeFileSync(path.join(OUT, 'dom-dump.html'), dom);
if (r.stderr) fs.writeFileSync(path.join(OUT, 'chrome-stderr.log'), r.stderr);
const m = /<pre id="probe-results"[^>]*>([\s\S]*?)<\/pre>/.exec(dom);
if (!m) { console.error('PROBE_NO_RESULTS exit=' + r.status + ' err=' + String(r.error && r.error.message || '')); process.exit(2); }
const data = JSON.parse(m[1].replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>'));
fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(data, null, 2));
if (data.error) { console.error('PROBE_ERROR ' + data.error); process.exit(3); }
let fails = 0;
console.log('combo'.padEnd(26) + ' hintH   trH   stTop  stH   stageScr  verdict');
for (const x of data.results) {
  if (x.verdict !== 'PASS') fails++;
  console.log(x.n.padEnd(26) + String(x.hintH).padEnd(7) + String(x.trH).padEnd(6) + String(x.stTop).padEnd(7) +
    String(x.stH).padEnd(6) + String(x.stageScrollH).padEnd(10) + x.verdict + (x.fails.length ? ' ' + x.fails.join(',') : ''));
}
console.log('TOTAL ' + data.results.length + ' combos, FAIL=' + fails + ' (' + (Date.now() - t0) + 'ms)');
process.exit(fails ? 1 : 0);
