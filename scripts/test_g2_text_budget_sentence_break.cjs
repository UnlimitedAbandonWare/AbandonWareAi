// test_g2_text_budget_sentence_break.cjs — uaw-02 read-only RED probe.
// Finds where g2-text-budget.js paging cuts Korean text mid-sentence.
// Checks per rendered page:
//   MID_SENTENCE_BREAK  page ends without sentence-terminal punct and text continues
//   ORPHAN_LINE         a wrapped line holding <=1 glyph (e.g. lone '.' or '다')
//   OVERWIDE_LINE       a line wider than spec.columns units (>45u)
//   TOO_MANY_LINES      a page holding more than spec.totalLines lines (>8)
//   HINT_TRUNCATED      layout() dropped hint chars at hintCharsMax before paging
// Modes: paginate() raw pager + layout('', hint) production path.
// Usage: node scripts\test_g2_text_budget_sentence_break.cjs [--out <file.json>]
// Exit: 0 = clean, 1 = violations found (expected RED), 2 = harness error.
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const G2 = require('../main/resources/static/assets/g2-display/g2-text-budget.js');

const ROOT = path.resolve(__dirname, '..');
const SAMPLES = path.join(ROOT, 'data', 'eval', 'g2-paging', 'samples.json');

const SENT_END = new Set(['.', '!', '?', '。', '！', '？']);
const CLOSERS = new Set([...'"\'」』)]}》〉']);

function sentenceTerminal(line) {
  const cps = [...String(line).trimEnd()];
  while (cps.length && CLOSERS.has(cps[cps.length - 1])) cps.pop();
  return cps.length > 0 && SENT_END.has(cps[cps.length - 1]);
}

function lastContentLine(lines) {
  for (let i = lines.length - 1; i >= 0; i--) if (lines[i].trim()) return lines[i];
  return '';
}

function firstContentLine(lines) {
  for (const l of lines) if (l.trim()) return l;
  return '';
}

function clip(s, n) {
  const cps = [...String(s)];
  return cps.length <= n ? s : cps.slice(0, n).join('') + '…';
}

function checkPages(sample, mode, pageStrings, spec) {
  const out = [];
  const pages = pageStrings.map((p) => String(p).split('\n'));
  for (let pi = 0; pi < pages.length; pi++) {
    const lines = pages[pi];
    if (lines.length > spec.totalLines) {
      out.push({ sample: sample.id, mode, page: pi, kind: 'TOO_MANY_LINES', detail: `${lines.length} lines > ${spec.totalLines}`, excerpt: clip(lines[0], 24) });
    }
    for (let li = 0; li < lines.length; li++) {
      const line = lines[li];
      const units = G2.textUnits(line);
      if (units > spec.columns) {
        out.push({ sample: sample.id, mode, page: pi, line: li, kind: 'OVERWIDE_LINE', detail: `${units}u > ${spec.columns}u`, excerpt: clip(line, 24) });
      }
      const trimmed = line.trim();
      if (trimmed && [...trimmed].length <= 1) {
        out.push({ sample: sample.id, mode, page: pi, line: li, kind: 'ORPHAN_LINE', detail: `lone '${trimmed}'`, excerpt: clip(trimmed, 24) });
      }
    }
    if (pi < pages.length - 1) {
      const last = lastContentLine(lines);
      const nextFirst = firstContentLine(pages[pi + 1]);
      if (last && nextFirst && !sentenceTerminal(last)) {
        out.push({ sample: sample.id, mode, page: pi, kind: 'MID_SENTENCE_BREAK', detail: `page end '…${clip(last.slice(-12), 12)}' -> next '​${clip(nextFirst, 12)}'`, excerpt: clip(last, 30) });
      }
    }
  }
  return out;
}

function main() {
  const argv = process.argv.slice(2);
  let outPath = null;
  for (let i = 0; i < argv.length; i++) if (argv[i] === '--out') outPath = argv[++i];

  const samples = JSON.parse(fs.readFileSync(SAMPLES, 'utf8')).samples;
  const spec = G2.spec();
  const violations = [];
  const stats = { samples: samples.length, columns: spec.columns, totalLines: spec.totalLines, modes: ['paginate', 'layout'], pages: { paginate: 0, layout: 0 } };

  for (const s of samples) {
    const paginatePages = G2.paginate(s.text, { cols: spec.columns, linesPerPage: spec.totalLines });
    stats.pages.paginate += paginatePages.length;
    violations.push(...checkPages(s, 'paginate', paginatePages, spec));

    const lay = G2.layout('', s.text);
    stats.pages.layout += lay.hintPages.length;
    violations.push(...checkPages(s, 'layout', lay.hintPages, spec));
    if (lay.hintTruncated) {
      violations.push({ sample: s.id, mode: 'layout', page: -1, kind: 'HINT_TRUNCATED', detail: `hintCharsMax=${spec.hintCharsMax} cut input (${[...G2.clean(s.text)].length}cp)`, excerpt: clip(s.text, 30) });
    }
  }

  const byKind = {};
  for (const v of violations) byKind[v.kind] = (byKind[v.kind] || 0) + 1;
  const report = { generated: '2026-11-12', spec: stats, violationCount: violations.length, byKind, violations };

  console.log(`G2 sentence-break probe: ${stats.samples} samples, cols=${stats.columns}, lines/page=${stats.totalLines}`);
  console.log(`pages: paginate=${stats.pages.paginate} layout=${stats.pages.layout}`);
  console.log(`violations: ${violations.length}`, JSON.stringify(byKind));
  for (const v of violations) {
    console.log(`  ${v.sample} ${v.mode} p${v.page}${v.line != null ? ' l' + v.line : ''} ${v.kind} ${v.detail}`);
  }
  if (outPath) {
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, JSON.stringify(report, null, 2) + '\n', 'utf8');
    console.log(`wrote ${outPath}`);
  }
  process.exitCode = violations.length ? 1 : 0;
}

try {
  main();
} catch (err) {
  console.error('harness error:', err && err.stack ? err.stack : err);
  process.exitCode = 2;
}
