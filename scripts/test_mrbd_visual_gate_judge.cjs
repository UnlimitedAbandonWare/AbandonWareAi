// Unit tests for judge(c, m) inside mrbd_visual_gate.cjs (DEMO1-MRBD-VISUAL-GATE).
// The driver file is protected and exports nothing, so the pure function is
// extracted by source-text brace matching and evaluated once.
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const GATE_SRC = path.join(__dirname, 'mrbd_visual_gate.cjs');
const ROOT = path.dirname(__dirname);
const src = fs.readFileSync(GATE_SRC, 'utf8');

function loadJudge() {
  const start = src.indexOf('function judge(');
  assert.notStrictEqual(start, -1, 'judge() not found in gate source');
  const open = src.indexOf('{', start);
  let depth = 0, end = -1;
  for (let i = open; i < src.length; i++) {
    const ch = src[i];
    if (ch === '{') depth++;
    else if (ch === '}') { depth--; if (depth === 0) { end = i + 1; break; } }
  }
  assert.ok(end > open, 'judge() body not brace-matched');
  return new Function('return ' + src.slice(start, end))();
}
const judge = loadJudge();

function mkEl(o = {}) {
  const lh = o.lineH != null ? o.lineH : 20;
  const clientH = o.clientH != null ? o.clientH : 100;
  return {
    textLines: o.textLines != null ? o.textLines : Math.round(clientH / lh),
    textBottom: o.textBottom != null ? o.textBottom : null,
    box: o.box || { x: 0, y: 0, w: 560, h: clientH, b: clientH, r: 560 },
    scrollH: o.scrollH != null ? o.scrollH : clientH,
    clientH,
    scrollW: o.scrollW != null ? o.scrollW : 560,
    clientW: o.clientW != null ? o.clientW : 560,
    lineH: lh,
    fontPx: o.fontPx || 16,
    lines: +(clientH / lh).toFixed(2),
    text: o.text != null ? o.text : '',
    overflowY: o.overflowY != null ? o.overflowY : 'hidden',
    contentTop: o.contentTop != null ? o.contentTop : 0,
    firstLineTop: o.firstLineTop !== undefined ? o.firstLineTop : (o.contentTop != null ? o.contentTop : 0),
    childCount: o.childCount != null ? o.childCount : 0,
    rowMinH: o.rowMinH != null ? o.rowMinH : null,
    rowLineH: o.rowLineH != null ? o.rowLineH : null,
  };
}

function mkMeasure(els = {}, over = {}) {
  return Object.assign({
    viewport: { w: 600, h: 600 },
    doc: { scrollW: 600, scrollH: 600 },
    stage: {
      box: { x: 0, y: 0, w: 600, h: 600, b: 600, r: 600 },
      inner: { top: 0, bottom: 600, left: 0, right: 600 },
      scrollH: 600, clientH: 600,
    },
    els, vars: {},
  }, over);
}

const rules = f => f.map(x => x.rule);
const has = (f, r) => rules(f).includes(r);
const sev = (f, r) => { const x = f.find(y => y.rule === r); return x ? x.sev : null; };

test('clean measure produces zero findings', () => {
  assert.deepStrictEqual(judge({}, mkMeasure()), []);
});

test('viewport other than 600x600 is HIGH VIEWPORT_NOT_600', () => {
  const f = judge({}, mkMeasure({}, { viewport: { w: 640, h: 600 } }));
  assert.ok(has(f, 'VIEWPORT_NOT_600'));
  assert.strictEqual(sev(f, 'VIEWPORT_NOT_600'), 'HIGH');
});

test('PAGE_OVERFLOW boundary: 601 tolerated, 602 flagged', () => {
  assert.ok(!has(judge({}, mkMeasure({}, { doc: { scrollW: 600, scrollH: 601 } })), 'PAGE_OVERFLOW'));
  const f = judge({}, mkMeasure({}, { doc: { scrollW: 600, scrollH: 602 } }));
  assert.strictEqual(sev(f, 'PAGE_OVERFLOW'), 'HIGH');
});

test('STAGE_OVERFLOW when scrollH exceeds clientH + tol', () => {
  assert.ok(!has(judge({}, mkMeasure({}, { stage: { box: {}, inner: { top: 0, bottom: 600, left: 0, right: 600 }, scrollH: 601, clientH: 600 } })), 'STAGE_OVERFLOW'));
  const f = judge({}, mkMeasure({}, { stage: { box: {}, inner: { top: 0, bottom: 600, left: 0, right: 600 }, scrollH: 602, clientH: 600 } }));
  assert.strictEqual(sev(f, 'STAGE_OVERFLOW'), 'HIGH');
});

test('OUTSIDE_STAGE when box crosses content area (without crossing 600)', () => {
  const stage = { box: { x: 0, y: 0, w: 600, h: 600, b: 600, r: 600 }, inner: { top: 0, bottom: 500, left: 0, right: 600 }, scrollH: 600, clientH: 600 };
  const el = mkEl({ box: { x: 0, y: 480, w: 560, h: 30, b: 510, r: 560 } });
  const f = judge({}, mkMeasure({ hint: el }, { stage }));
  assert.strictEqual(sev(f, 'OUTSIDE_STAGE'), 'HIGH');
  assert.ok(!has(f, 'OUTSIDE_600'));
});

test('OUTSIDE_600 when box bottom passes the lens edge', () => {
  const el = mkEl({ box: { x: 0, y: 580, w: 560, h: 30, b: 602, r: 560 } });
  const f = judge({}, mkMeasure({ hint: el }));
  assert.strictEqual(sev(f, 'OUTSIDE_600'), 'HIGH');
});

test('TEXT_CLIPPED boundary on hint: scrollH - clientH vs max(2, 0.2*lineH)', () => {
  // lineH 20 -> threshold max(2,4)=4: diff 4 tolerated, diff 5 flagged
  const ok = judge({}, mkMeasure({ hint: mkEl({ lineH: 20, clientH: 100, scrollH: 104 }) }));
  assert.ok(!has(ok, 'TEXT_CLIPPED'));
  const f = judge({}, mkMeasure({ hint: mkEl({ lineH: 20, clientH: 100, scrollH: 105 }) }));
  assert.strictEqual(sev(f, 'TEXT_CLIPPED'), 'HIGH');
});

test('TEXT_CLIPPED_SUBLINE is MED on sub-1-line clip at big font', () => {
  // lineH 36 -> HIGH threshold max(2,7.2)=7.2: +6px clip is MED, +1px tolerated
  const f = judge({}, mkMeasure({ transcript: mkEl({ lineH: 36, clientH: 144, scrollH: 150 }) }));
  assert.strictEqual(sev(f, 'TEXT_CLIPPED_SUBLINE'), 'MED');
  assert.ok(!has(f, 'TEXT_CLIPPED'));
  const ok = judge({}, mkMeasure({ transcript: mkEl({ lineH: 36, clientH: 144, scrollH: 145 }) }));
  assert.ok(!has(ok, 'TEXT_CLIPPED_SUBLINE'));
});

test('TEXT_CLIPPED stays HIGH alone once overflow passes the 1-line threshold', () => {
  const f = judge({}, mkMeasure({ transcript: mkEl({ lineH: 36, clientH: 144, scrollH: 152 }) }));
  assert.strictEqual(sev(f, 'TEXT_CLIPPED'), 'HIGH');
  assert.ok(!has(f, 'TEXT_CLIPPED_SUBLINE'));
});

test('TEXT_CLIPPED_X on horizontal overflow', () => {
  const ok = judge({}, mkMeasure({ status: mkEl({ scrollW: 561, clientW: 560 }) }));
  assert.ok(!has(ok, 'TEXT_CLIPPED_X'));
  const f = judge({}, mkMeasure({ status: mkEl({ scrollW: 562, clientW: 560 }) }));
  assert.strictEqual(sev(f, 'TEXT_CLIPPED_X'), 'HIGH');
});

test('OVERLAP boundary: 1px tolerated, 2px flagged', () => {
  const hint = mkEl({ box: { x: 0, y: 0, w: 560, h: 100, b: 100, r: 560 } });
  const t1 = mkEl({ box: { x: 0, y: 99, w: 560, h: 100, b: 199, r: 560 } });
  assert.ok(!has(judge({}, mkMeasure({ hint, transcript: t1 })), 'OVERLAP'));
  const t2 = mkEl({ box: { x: 0, y: 98, w: 560, h: 100, b: 198, r: 560 } });
  const f = judge({}, mkMeasure({ hint, transcript: t2 }));
  assert.strictEqual(sev(f, 'OVERLAP'), 'HIGH');
});

test('STATUS_MULTILINE is MED when status box exceeds 1.5 lines', () => {
  const ok = judge({}, mkMeasure({ status: mkEl({ text: 'ok', clientH: 30, lineH: 20 }) }));
  assert.ok(!has(ok, 'STATUS_MULTILINE'));
  const f = judge({}, mkMeasure({ status: mkEl({ text: 'link expired please renew', clientH: 40, lineH: 20 }) }));
  assert.strictEqual(sev(f, 'STATUS_MULTILINE'), 'MED');
});

test('PARTIAL_LINE is MED on fractional visible line with scroll', () => {
  const el = mkEl({ text: 'tail text', clientH: 105, lineH: 20, scrollH: 108 });
  const f = judge({}, mkMeasure({ transcript: el }));
  assert.strictEqual(sev(f, 'PARTIAL_LINE'), 'MED');
});

test('PARTIAL_LINE not flagged when fractional box has no overflow', () => {
  // scrollH == clientH: fractional clientH alone must not trip the rule
  const el = mkEl({ text: 'tail text', clientH: 105, lineH: 20, scrollH: 105 });
  assert.ok(!has(judge({}, mkMeasure({ transcript: el })), 'PARTIAL_LINE'));
});

test('TOP_LINE_CLIPPED is HIGH when the first visible line is cut at the box top', () => {
  // nova-answer-2500-f30 regression: mid-shift translate leaves a partial top
  // row while scrollH == clientH, so scroll-height rules cannot see it.
  const el = mkEl({ text: 'cut top line plus more', overflowY: 'hidden', contentTop: 211.5, firstLineTop: 193.8, lineH: 37.5, clientH: 362, scrollH: 362 });
  const f = judge({}, mkMeasure({ 'nova-answer': el }));
  assert.strictEqual(sev(f, 'TOP_LINE_CLIPPED'), 'HIGH');
});

test('TOP_LINE_CLIPPED stays quiet on whole-line tops and non-clipping overflow', () => {
  const whole = judge({}, mkMeasure({ 'nova-answer': mkEl({ text: 'ok', overflowY: 'hidden', contentTop: 200, firstLineTop: 200 }) }));
  assert.ok(!has(whole, 'TOP_LINE_CLIPPED'));
  const sub = judge({}, mkMeasure({ 'nova-answer': mkEl({ text: 'ok', overflowY: 'hidden', contentTop: 200, firstLineTop: 198.5 }) }));
  assert.ok(!has(sub, 'TOP_LINE_CLIPPED'));
  const vis = judge({}, mkMeasure({ 'nova-answer': mkEl({ text: 'ok', overflowY: 'visible', contentTop: 200, firstLineTop: 183 }) }));
  assert.ok(!has(vis, 'TOP_LINE_CLIPPED'));
  const scrolly = judge({}, mkMeasure({ 'nova-answer': mkEl({ text: 'ok', overflowY: 'auto', contentTop: 200, firstLineTop: 183 }) }));
  assert.ok(!has(scrolly, 'TOP_LINE_CLIPPED'));
});

test('TRANSCRIPT_BLANK when conversation expected but transcript empty', () => {
  const c = { expect: { transcriptTail: 'anything sent' } };
  const f = judge(c, mkMeasure({ transcript: mkEl({ text: '   ' }) }));
  assert.strictEqual(sev(f, 'TRANSCRIPT_BLANK'), 'HIGH');
});

test('TRANSCRIPT_TAIL_LOST when newest chars are not rendered', () => {
  const c = { expect: { transcriptTail: 'the quick brown fox' } };
  const f = judge(c, mkMeasure({ transcript: mkEl({ text: 'older words only', textLines: 3 }) }));
  assert.strictEqual(sev(f, 'TRANSCRIPT_TAIL_LOST'), 'HIGH');
});

test('TRANSCRIPT_COLLAPSED when band shows a single short line', () => {
  const c = { expect: { transcriptTail: 'x'.repeat(280) } };
  const el = mkEl({ text: '자', textLines: 1, clientH: 160, lineH: 20 });
  const f = judge(c, mkMeasure({ transcript: el }));
  assert.strictEqual(sev(f, 'TRANSCRIPT_COLLAPSED'), 'HIGH');
});

test('TRANSCRIPT_UNDERFILLED is MED when band capacity is unused', () => {
  const text = 'shown tail fits';
  const c = { expect: { transcriptTail: 'prefix ' + text } };
  const el = mkEl({ text, textLines: 2, textBottom: 158, clientH: 160, lineH: 20 });
  const f = judge(c, mkMeasure({ transcript: el }));
  assert.strictEqual(sev(f, 'TRANSCRIPT_UNDERFILLED'), 'MED');
});

test('TRANSCRIPT_NOT_BOTTOM is MED when newest line floats above band bottom', () => {
  const text = 'tail line here ok';
  const c = { expect: { transcriptTail: 'p ' + text } };
  const el = mkEl({ text, textLines: 7, textBottom: 120, clientH: 160, lineH: 20, box: { x: 0, y: 0, w: 560, h: 160, b: 160, r: 560 } });
  const f = judge(c, mkMeasure({ transcript: el }));
  assert.strictEqual(sev(f, 'TRANSCRIPT_NOT_BOTTOM'), 'MED');
});

test('TRANSCRIPT_SQUEEZED is MED below minTranscriptLines floor', () => {
  const text = 'tail ok now';
  const c = { expect: { transcriptTail: 'q ' + text, minTranscriptLines: 3 } };
  const el = mkEl({ text, textLines: 2, clientH: 40, lineH: 20, scrollH: 40 });
  const f = judge(c, mkMeasure({ transcript: el }));
  assert.strictEqual(sev(f, 'TRANSCRIPT_SQUEEZED'), 'MED');
});

test('HINT_MISSING is HIGH when hint expected but element absent', () => {
  const f = judge({ expect: { hint: true } }, mkMeasure({}));
  assert.strictEqual(sev(f, 'HINT_MISSING'), 'HIGH');
});

// --- overlay judge (WP3): runs only when c.overlay is true ---
test('overlay: luna-body clipped content is HIGH CONTENT_CLIPPED', () => {
  const c = { overlay: true, id: 'luna-body-2500-f36', payload: { focus: { luna: { active: true } } } };
  const m = mkMeasure({ 'luna-tp': mkEl(), 'luna-body': mkEl({ clientH: 444, scrollH: 1082, overflowY: 'hidden', childCount: 1 }) });
  const f = judge(c, m);
  assert.strictEqual(sev(f, 'CONTENT_CLIPPED'), 'HIGH');
});

test('overlay rules stay silent for non-overlay cases', () => {
  const c = { id: 'luna-body-2500-f36', payload: { focus: { luna: { active: true } } } };
  const m = mkMeasure({ 'luna-body': mkEl({ clientH: 444, scrollH: 1082, overflowY: 'hidden' }) });
  assert.ok(!has(judge(c, m), 'CONTENT_CLIPPED'));
});

test('overlay: luna-scripts rows squeezed below line height -> HIGH OVL_ROW_SQUEEZED', () => {
  const c = { overlay: true, id: 'luna-scripts-20', keys: ['Enter'], payload: { focus: {} } };
  const m = mkMeasure({ 'luna-scripts': mkEl({ rowMinH: 17, rowLineH: 26.4 }) });
  const f = judge(c, m);
  assert.strictEqual(sev(f, 'OVL_ROW_SQUEEZED'), 'HIGH');
});

test('overlay: nova-question overflow:auto needing scroll -> MED SCROLLBAR_ON_LENS', () => {
  const c = { overlay: true, id: 'nova-question-700-f26', payload: { focus: { active: true } } };
  const m = mkMeasure({ 'nova-focus': mkEl(), 'nova-question': mkEl({ clientH: 40, scrollH: 340, overflowY: 'auto' }) });
  const f = judge(c, m);
  assert.strictEqual(sev(f, 'SCROLLBAR_ON_LENS'), 'MED');
  assert.ok(!has(f, 'CONTENT_CLIPPED'));
});

test('overlay: expected-visible overlay absent -> HIGH OVL_HIDDEN', () => {
  const c = { overlay: true, id: 'pick-2items', keys: ['Enter'], payload: { focus: {} } };
  const f = judge(c, mkMeasure({}));
  assert.strictEqual(sev(f, 'OVL_HIDDEN'), 'HIGH');
});

const KEYS_RESULTS = path.join(ROOT, 'data', 'agent-handoff', 'devin-mrbd-overlay-screens-survey-946b78c8',
  'run-20261018-154711-overlay-v1', 'keys-results.json');
test('replay luna-body-2500-f36 recorded measure -> HIGH CONTENT_CLIPPED', { skip: !fs.existsSync(KEYS_RESULTS) }, () => {
  const raw = JSON.parse(fs.readFileSync(KEYS_RESULTS, 'utf8'));
  const r = raw.results.find(x => x.id === 'luna-body-2500-f36');
  assert.ok(r, 'luna-body-2500-f36 missing from recorded run');
  const f = judge(Object.assign({ overlay: true }, r), r.measure);
  assert.strictEqual(sev(f, 'CONTENT_CLIPPED'), 'HIGH');
});

// Replay of recorded measures: real gate runs must reproduce their verdicts.
const artifacts = [
  { dir: '20261018-145914-before-preimage', expect: { 'cue-f36-t8-h13': 'OVERLAP' } },
  { dir: '20261018-145945-tree', expect: { 'tr-f26-t3': 'TRANSCRIPT_COLLAPSED' } },
];
for (const a of artifacts) {
  const base = path.join(ROOT, 'var', 'diagnostics', 'mrbd-visual', a.dir);
  const cfgP = path.join(base, 'gate-config.json');
  const rawP = path.join(base, 'raw-results.json');
  test(`replay ${a.dir} reproduces recorded HIGH rules`, { skip: !fs.existsSync(rawP) || !fs.existsSync(cfgP) }, () => {
    const cases = Object.fromEntries(JSON.parse(fs.readFileSync(cfgP, 'utf8')).cases.map(c => [c.id, c]));
    const raw = JSON.parse(fs.readFileSync(rawP, 'utf8'));
    let replayed = 0;
    for (const r of raw.results) {
      const c = cases[r.id];
      if (!c) continue;
      const again = judge(c, r.measure);
      assert.deepStrictEqual(rules(again), rules(r.findings), `judge replay diverged for ${r.id}`);
      replayed++;
    }
    assert.ok(replayed > 0, 'no cases replayed');
    for (const [id, rule] of Object.entries(a.expect)) {
      const r = raw.results.find(x => x.id === id);
      assert.ok(r, `${id} missing from artifact`);
      assert.ok(has(judge(cases[id], r.measure), rule), `${id} lost ${rule} on replay`);
    }
  });
}
