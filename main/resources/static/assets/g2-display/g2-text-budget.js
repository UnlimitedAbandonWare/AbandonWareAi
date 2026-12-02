// g2-text-budget.js — G2 텍스트 레이아웃 소유 모듈 (SINGLE OWNER, devin-g2d-layoutowner-261103g2d).
// Pure-function text layout + budget for Even Realities G2 (576x288 px/eye,
// mono green 4-bit, single fixed LVGL firmware font, no size control, NOT
// monospaced). 모든 G2 텍스트 레이아웃은 이 모듈로 위임한다:
//   - main/java/.../g2/G2TextLayout.java   = JVM 포트(서버 측) — 상수·규칙은 여기가 SSOT,
//                                            교차 언어 parity fixture/스모크로 고정.
//   - assets/g2-display/g2-core.js paginate    = 클라이언트 lossless pager — 단위 모델(widthUnits)만 위임.
//   - assets/g2-display/g2-mono-renderer.js    = 픽셀 계층(4bpp 양자화) — 레이아웃 아님, sanitizeText만 보유.
// Official-doc constants (devin-g2c-fontbudget §0): line pitch 27px
// (measureTextWrap), paddingLength 4, content caps create 1000 / upgrade 2000,
// page-flip guidance ~400-500 chars. Column model = conservative wcwidth-style
// UNITS (narrow=1, CJK=2); the real font is proportional so units are a floor.
(function (global, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { global.G2TextBudget = factory(); }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
'use strict';

const G2 = Object.freeze({
  widthPx: 576,
  heightPx: 288,
  colorBits: 4,          // 16 green levels
  linePitchPx: 27,       // pretext measureTextWrap: height = lineCount * 27
  paddingPx: 4,          // official TextContainerProperty paddingLength: 4
  statusRowPx: 27,       // one text line reserved for status (힌트 n/m)
  upgradeCharsMax: 2000, // textContainerUpgrade content limit
  pageCharsMax: 1000,    // create/rebuildPageContainer content limit
});

// Budget knobs shared with the JVM port (G2TextLayout.Spec.g2()). Any change
// here must be mirrored there — pinned by the cross-language parity fixture.
const MARGINS = Object.freeze({
  padX: 16, padY: 12, statusLines: 1,   // fix576-like band margins -> 45u x 8ln
  transcriptMinLines: 2, transcriptMaxLines: 4,
  hintMaxPages: 64, hintCharsMax: 520, conversationCharsMax: 520,
});

// wcwidth-style column cost: tab=4, control/combining=0, wide(CJK/fullwidth)=2, else 1.
function widthUnits(cp) {
  if (cp === 9) return 4;
  if (cp < 0x20 || (cp >= 0x300 && cp <= 0x36F)) return 0;
  if ((cp >= 0x1100 && cp <= 0x11FF) || (cp >= 0x2E80 && cp <= 0x9FFF) ||
      (cp >= 0xA000 && cp <= 0xA4FF) || (cp >= 0xAC00 && cp <= 0xD7AF) ||
      (cp >= 0xF900 && cp <= 0xFAFF) || (cp >= 0xFF00 && cp <= 0xFF60) ||
      (cp >= 0xFFE0 && cp <= 0xFFE6) || (cp >= 0x20000 && cp <= 0x2FA1F)) return 2;
  return 1;
}

function textUnits(s) {
  let u = 0;
  for (const ch of String(s)) u += widthUnits(ch.codePointAt(0));
  return u;
}

// Resolved band layout: how many rendered lines each band owns.
function bands(opts = {}) {
  const padY = opts.padY ?? G2.paddingPx;
  const statusLines = opts.statusLines ?? 1;
  const transcriptLines = Math.max(0, Math.min(opts.transcriptLines ?? 2, 4));
  const separatorLines = opts.separator === false ? 0 : (transcriptLines > 0 && (opts.hintLines ?? 0) !== 0 ? 1 : 0);
  const usablePx = G2.heightPx - 2 * padY - statusLines * G2.statusRowPx;
  const totalLines = Math.max(1, Math.floor(usablePx / G2.linePitchPx));
  const hintLines = Math.max(0, totalLines - transcriptLines - separatorLines);
  const usableWidthPx = G2.widthPx - 2 * (opts.padX ?? G2.paddingPx);
  return { usablePx, usableWidthPx, totalLines, transcriptLines, separatorLines, hintLines, statusLines };
}

// Column budget: conservative narrow units per line.
// narrowUnitPx: conservative advance for a 1-unit glyph (12px matches fix576);
// cjkUnitPx: conservative CJK advance (24px; real value needs on-device measure).
function columns(opts = {}) {
  const { usableWidthPx } = bands(opts);
  const narrowUnitPx = opts.narrowUnitPx ?? 12;
  const cjkUnitPx = opts.cjkUnitPx ?? 24;
  return {
    usableWidthPx,
    narrowUnits: Math.floor(usableWidthPx / narrowUnitPx),
    cjkChars: Math.floor(usableWidthPx / (2 * narrowUnitPx)),
    cjkAtAdvance: Math.floor(usableWidthPx / cjkUnitPx),
  };
}

function clean(text) {
  return String(text == null ? '' : text).normalize('NFC').replace(/\r\n?/g, '\n');
}

// Greedy unit-budget wrap (mirrors G2TextLayout.wrap): honor \n, prefer last space.
function wrap(text, opts = {}) {
  const cols = (opts.cols ?? columns(opts).narrowUnits);
  const out = [];
  for (const raw of clean(text).split('\n')) {
    const cps = [...raw];
    let pos = 0;
    if (cps.length === 0) { out.push(''); continue; }
    while (pos < cps.length) {
      let used = 0, end = pos, lastSpace = -1;
      while (end < cps.length) {
        const w = widthUnits(cps[end].codePointAt(0));
        if (used + w > cols) break;
        used += w;
        if (cps[end] === ' ') lastSpace = end;
        end++;
      }
      if (end < cps.length && lastSpace >= pos) end = lastSpace;
      out.push(cps.slice(pos, end).join('').replace(/\s+$/, ''));
      pos = Math.max(end + (end < cps.length && cps[end] === ' ' ? 1 : 0), pos + 1);
    }
  }
  return out;
}

function paginate(text, opts = {}) {
  const lines = wrap(text, opts);
  const per = Math.max(1, opts.linesPerPage ?? bands(opts).hintLines);
  const pages = [];
  for (let i = 0; i < lines.length; i += per) pages.push(lines.slice(i, i + per).join('\n'));
  return pages.length ? pages : [''];
}

// Char budgets for generation-side caps (transport cap stays upgradeCharsMax).
function charBudget(opts = {}) {
  const b = bands(opts), c = columns(opts);
  return {
    hintPageUnits: b.hintLines * c.narrowUnits,        // worst-case Latin units/page
    hintPageCjk: b.hintLines * c.cjkChars,             // CJK chars/page
    transcriptCjk: b.transcriptLines * c.cjkChars,
    fullPageCjk: b.totalLines * c.cjkChars,            // no transcript, no separator
    fullPageUnits: b.totalLines * c.narrowUnits,
    transportMax: G2.upgradeCharsMax,
    createMax: G2.pageCharsMax,
  };
}

// ── Meta-parity contract (ported 1:1 from G2TextLayout.java — same fixtures) ──

const RE_SENTENCE = /^[^.!?。！？]{0,240}?[.!?。！？](?:\s+|$)/;
const RE_COMMA    = /^[^,]{1,120}?,\s*/;
const RE_WORD     = /^\S+\s+/;
const RE_HINT_SENTENCES = /[^.!?。！？]+[.!?。！？]+(?:\s|$)|[^.!?。！？]+$/g;

// Code-point-safe head cap; never splits a surrogate pair.
function capChars(text, maxCodePoints) {
  const s = clean(text);
  const cps = [...s];
  return cps.length <= maxCodePoints ? s : cps.slice(0, maxCodePoints).join('');
}

// Drop the oldest complete unit — sentence, then comma, then word.
function dropOldestUnit(raw) {
  if (raw == null || !/\S/.test(raw)) return '';
  for (const re of [RE_SENTENCE, RE_COMMA, RE_WORD]) {
    const m = re.exec(raw);
    if (m && m[0].length > 0 && m[0].length < raw.length) return raw.slice(m[0].length).replace(/^\s+/, '');
  }
  return '';
}

// Transcript fit: newest-units-first; unbreakable overflow keeps the fitting tail.
function fitTranscript(text, opts = {}) {
  const maxLines = Math.max(1, opts.maxLines ?? MARGINS.transcriptMaxLines);
  const cur0 = clean(text).replace(/\s+/g, ' ').trim();
  if (!cur0) return '';
  if (wrap(cur0, opts).length <= maxLines) return cur0;
  let cur = cur0, prev = cur0;
  for (let i = 0; i < 500 && cur; i++) {
    const next = dropOldestUnit(cur);
    if (!next || next === cur) break;
    prev = cur; cur = next;
    if (wrap(cur, opts).length <= maxLines) return cur;
  }
  // No droppable boundary (one long token): keep the fitting tail by units.
  const cps = [...prev];
  let lo = 1, hi = cps.length, best = 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const tail = cps.slice(cps.length - mid).join('');
    if (wrap(tail, opts).length <= maxLines) { best = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return cps.slice(cps.length - best).join('').replace(/^\s+/, '');
}

// Atomic hint fit: whole sentences until lines x chars is exhausted.
function fitHint(text, opts = {}) {
  const maxLines = Math.max(1, opts.maxLines ?? bands(opts).hintLines);
  const maxChars = Math.max(1, opts.maxChars ?? MARGINS.hintCharsMax);
  const src = clean(text).trim();
  if (!src) return '';
  let accepted = '';
  const re = new RegExp(RE_HINT_SENTENCES.source, 'g');
  let m;
  while ((m = re.exec(src)) !== null) {
    const next = (accepted ? ' ' : '') + m[0].trim();
    if ((accepted + next).length > maxChars) break;
    if (wrap(accepted + next, opts).length > maxLines) break;
    accepted += next;
  }
  if (!accepted) {
    const lines = wrap(src, opts);
    return lines.slice(0, Math.min(lines.length, maxLines)).join('\n');
  }
  return accepted;
}

// Resolved Spec (JVM G2TextLayout.Spec.g2() mirror).
function spec(opts = {}) {
  const padX = opts.padX ?? MARGINS.padX, padY = opts.padY ?? MARGINS.padY;
  const statusLines = opts.statusLines ?? MARGINS.statusLines;
  const b = bands({ padY, statusLines, transcriptLines: 0, separator: false });
  const c = columns({ padX });
  return {
    widthPx: G2.widthPx, heightPx: G2.heightPx, padX, padY,
    statusPx: statusLines * G2.statusRowPx, linePitchPx: G2.linePitchPx,
    columns: c.narrowUnits, totalLines: b.totalLines,
    transcriptMinLines: MARGINS.transcriptMinLines, transcriptMaxLines: MARGINS.transcriptMaxLines,
    hintMaxPages: MARGINS.hintMaxPages, hintCharsMax: MARGINS.hintCharsMax,
    conversationCharsMax: MARGINS.conversationCharsMax,
  };
}

// Shared budget: transcript takes its needed lines inside [min,max],
// the remainder is the hint page height (>=1 line when a hint exists).
function layout(conversation, hint, opts = {}) {
  const s = spec(opts);
  const wopts = Object.assign({ cols: s.columns }, opts);
  const hasHint = hint != null && /\S/.test(clean(hint));
  const convo = capChars(conversation, s.conversationCharsMax);
  const flat = convo.replace(/\s+/g, ' ').trim();
  const needed = wrap(flat, wopts).length;
  const cap = Math.min(s.transcriptMaxLines, hasHint ? s.totalLines - 1 : s.totalLines);
  const tBudget = Math.min(Math.max(s.transcriptMinLines, needed), Math.max(s.transcriptMinLines, cap));
  const fitted = fitTranscript(convo, Object.assign({ maxLines: tBudget }, wopts));
  const tTrunc = fitted !== flat && flat.length > 0;
  const tActual = fitted ? wrap(fitted, wopts).length : 0;
  const hintLines = hasHint ? Math.max(1, s.totalLines - tActual) : 0;
  const cutHint = hasHint ? capChars(hint, s.hintCharsMax) : '';
  let pages = hasHint ? paginate(cutHint, Object.assign({ linesPerPage: hintLines }, wopts)) : [];
  const hTrunc = pages.length > s.hintMaxPages || (hasHint && clean(hint) !== cutHint);
  if (pages.length > s.hintMaxPages) pages = pages.slice(0, s.hintMaxPages);
  return {
    transcript: fitted, transcriptLines: tActual,
    hintPages: pages, hintPageLines: hintLines,
    transcriptTruncated: tTrunc, hintTruncated: hTrunc, spec: s,
    // Mono displays cannot dim text; a literal rule row is the divider.
    separatorLine() { return '─'.repeat(Math.min(s.columns, 40)); },
    effectiveHintPageLines(reserveSeparator) {
      return Math.max(1, hintLines - (reserveSeparator && tActual > 0 && pages.length ? 1 : 0));
    },
  };
}

return {
  G2, MARGINS, widthUnits, textUnits, clean, capChars,
  bands, columns, wrap, paginate, charBudget,
  dropOldestUnit, fitTranscript, fitHint, spec, layout,
};
});
