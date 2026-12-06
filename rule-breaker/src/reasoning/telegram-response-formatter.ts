type TextRange = { start: number; end: number };
type FenceMarker = { char: '`' | '~'; length: number };
type ReasoningTag = { name: string; length: number; closing: boolean; selfClosing: boolean };
type BoundaryType = 'paragraph' | 'newline' | 'sentence' | 'space';
type Boundary = { position: number; type: BoundaryType };

export interface TelegramSection {
  kind: 'answer' | 'review';
  title: string;
  text: string;
}

export interface TelegramFormattedOutput {
  sections: TelegramSection[];
  chunks: string[];
}

export interface TelegramFormatOptions {
  maxUnits?: number;
}

export interface TelegramResponseInput {
  answer: string;
  review?: string;
  maxUnits?: number;
}

export interface ChainOfThoughtStripResult {
  text: string;
  removedBlocks: number;
  removedUnits: number;
  truncated: boolean;
}

export interface KoreanTelegramStructure {
  conclusionFirst: boolean;
  distinguishesFeasibleRestricted: boolean;
  hasGroundedCitations: boolean;
}

const DEFAULT_MAX_UNITS = 3000;
const REASONING_TAGS = new Set([
  'think',
  'thinking',
  'reasoning',
  'chain-of-thought',
  'chain_of_thought',
  'chainofthought',
  'cot',
]);

function isHorizontalSpace(value: string | undefined): boolean {
  return value === ' ' || value === '\t';
}

function isEscaped(text: string, index: number): boolean {
  let slashes = 0;
  for (let cursor = index - 1; cursor >= 0 && text[cursor] === '\\'; cursor--) slashes++;
  return slashes % 2 === 1;
}

function stripBlockquoteAndIndent(line: string): string {
  return line.replace(/^(?: {0,3}> ?)* {0,3}/, '');
}

function parseOpeningFence(line: string): FenceMarker | null {
  const char = line[0];
  if (char !== '`' && char !== '~') return null;
  let length = 0;
  while (length < line.length && line[length] === char) length++;
  if (length < 3) return null;
  if (char === '`' && line.slice(length).includes('`')) return null;
  return { char, length };
}

function isClosingFence(line: string, marker: FenceMarker): boolean {
  if (!line.startsWith(marker.char)) return false;
  let length = 0;
  while (length < line.length && line[length] === marker.char) length++;
  return length >= marker.length && line.slice(length).trim() === '';
}

function fencedCodeRanges(text: string): TextRange[] {
  const ranges: TextRange[] = [];
  let position = 0;
  let open: { start: number; marker: FenceMarker } | null = null;
  while (position < text.length) {
    const newline = text.indexOf('\n', position);
    const lineEnd = newline < 0 ? text.length : newline;
    let contentEnd = lineEnd;
    if (contentEnd > position && text[contentEnd - 1] === '\r') contentEnd--;
    const nextPosition = lineEnd < text.length ? lineEnd + 1 : text.length;
    const stripped = stripBlockquoteAndIndent(text.slice(position, contentEnd));
    if (open) {
      if (isClosingFence(stripped, open.marker)) {
        ranges.push({ start: open.start, end: nextPosition });
        open = null;
      }
    } else {
      const marker = parseOpeningFence(stripped);
      if (marker) open = { start: position, marker };
    }
    position = nextPosition;
  }
  if (open) ranges.push({ start: open.start, end: text.length });
  return ranges;
}

function containingRange(ranges: TextRange[], index: number): TextRange | undefined {
  for (const range of ranges) {
    if (index < range.start) return undefined;
    if (index >= range.start && index < range.end) return range;
  }
  return undefined;
}

function blankLineStartsAt(text: string, index: number): boolean {
  return (text[index] === '\n' && text[index + 1] === '\n')
    || (text[index] === '\r' && text[index + 1] === '\n' && text[index + 2] === '\r' && text[index + 3] === '\n');
}

function findMatchingBacktickRun(text: string, from: number, runLength: number, fences: TextRange[]): number {
  for (let cursor = from; cursor < text.length;) {
    if (containingRange(fences, cursor) || blankLineStartsAt(text, cursor)) return -1;
    if (text[cursor] !== '`' || isEscaped(text, cursor)) {
      cursor++;
      continue;
    }
    let end = cursor;
    while (end < text.length && text[end] === '`') end++;
    if (end - cursor === runLength) return cursor;
    cursor = end;
  }
  return -1;
}

function inlineCodeRanges(text: string, fences: TextRange[]): TextRange[] {
  const ranges: TextRange[] = [];
  let cursor = 0;
  while (cursor < text.length) {
    const fence = containingRange(fences, cursor);
    if (fence) {
      cursor = fence.end;
      continue;
    }
    if (text[cursor] !== '`' || isEscaped(text, cursor)) {
      cursor++;
      continue;
    }
    let runEnd = cursor;
    while (runEnd < text.length && text[runEnd] === '`') runEnd++;
    const runLength = runEnd - cursor;
    const closeStart = findMatchingBacktickRun(text, runEnd, runLength, fences);
    if (closeStart >= 0) {
      ranges.push({ start: cursor, end: closeStart + runLength });
      cursor = closeStart + runLength;
    } else {
      cursor = runEnd;
    }
  }
  return ranges;
}

function literalRanges(text: string): TextRange[] {
  const fences = fencedCodeRanges(text);
  return [...fences, ...inlineCodeRanges(text, fences)].sort((a, b) => a.start - b.start || a.end - b.end);
}

function parseReasoningTag(text: string, index: number): ReasoningTag | null {
  if (text[index] !== '<') return null;
  const window = text.slice(index, index + 512);
  const xml = /^<\s*(\/?)\s*([A-Za-z][A-Za-z0-9_-]*)(?:\s+[^<>]*)?(\/?)>/.exec(window);
  const pipe = xml ? null : /^<\|\s*(\/?)\s*([A-Za-z][A-Za-z0-9_-]*)\s*\|>/.exec(window);
  const match = xml ?? pipe;
  if (!match) return null;
  const name = match[2].toLowerCase();
  if (!REASONING_TAGS.has(name)) return null;
  return {
    name,
    length: match[0].length,
    closing: match[1] === '/',
    selfClosing: !pipe && match[3] === '/',
  };
}

function collapseDuplicateBlankLines(text: string): string {
  return text.replace(/(\r\n|\r|\n)(?:[ \t]*(?:\r\n|\r|\n)){2,}/g, (_match, first: string) => first + first);
}

export function stripChainOfThoughtDetailed(input: string): ChainOfThoughtStripResult {
  const text = String(input ?? '');
  if (!text.includes('<')) {
    return { text, removedBlocks: 0, removedUnits: 0, truncated: false };
  }
  const literals = literalRanges(text);
  const stack: string[] = [];
  let output = '';
  let cursor = 0;
  let removedBlocks = 0;
  let removedUnits = 0;
  while (cursor < text.length) {
    const literal = containingRange(literals, cursor);
    if (literal && stack.length === 0) {
      output += text.slice(cursor, literal.end);
      cursor = literal.end;
      continue;
    }
    const char = text[cursor];
    if (char === '\\' && cursor + 1 < text.length) {
      const escaped = text.slice(cursor, cursor + 2);
      if (stack.length) removedUnits += escaped.length;
      else output += escaped;
      cursor += 2;
      continue;
    }
    const tag = parseReasoningTag(text, cursor);
    if (tag) {
      removedUnits += tag.length;
      if (tag.closing) {
        const matching = stack.lastIndexOf(tag.name);
        if (matching >= 0) stack.splice(matching);
      } else if (!tag.selfClosing) {
        if (stack.length === 0) removedBlocks++;
        stack.push(tag.name);
      }
      cursor += tag.length;
      continue;
    }
    if (stack.length) removedUnits++;
    else output += char;
    cursor++;
  }
  const truncated = stack.length > 0;
  const cleaned = removedUnits ? collapseDuplicateBlankLines(output).trim() : output;
  return { text: cleaned, removedBlocks, removedUnits, truncated };
}

export function stripChainOfThought(input: string): string {
  return stripChainOfThoughtDetailed(input).text;
}

export function inspectKoreanTelegramStructure(text: string): KoreanTelegramStructure {
  const firstLine = text.split(/\r?\n/).map(line => line.trim()).find(Boolean) ?? '';
  const firstContent = firstLine.replace(/^(?:#{1,6}\s*|[-*•]\s*)/, '');
  return {
    conclusionFirst: /^(?:결론|요약|답변)\s*[:：-]/.test(firstContent),
    distinguishesFeasibleRestricted:
      /(?:가능한\s*(?:부분|방법|대안)|실행\s*가능|공식\s*(?:대안|방법)|\bfeasible\b|\blawful\b|\bofficial\b)/i.test(text)
      && /(?:제한되는\s*부분|제한\s*사항|제한|불가능|우회.*(?:불가|금지)|\brestricted\b|\bprohibited\b|\bblocked\b)/i.test(text),
    hasGroundedCitations:
      /(?:\[[0-9]{1,3}\]|근거\s*[:：]|출처\s*[:：]|https?:\/\/|[\w./-]+\.(?:ts|js|java|md|py|json):\d+)/i.test(text),
  };
}

export function joinTelegramSections(sections: TelegramSection[]): string {
  return sections.map(section => `${section.title}\n${section.text}`).join('\n\n');
}

function lineBreakLengthAt(text: string, index: number): number {
  if (text[index] === '\r' && text[index + 1] === '\n') return 2;
  if (text[index] === '\r' || text[index] === '\n') return 1;
  return 0;
}

function terminalSentenceChar(char: string | undefined): boolean {
  return char === '.' || char === '!' || char === '?' || char === '…' || char === '。' || char === '！' || char === '？';
}

function closingSentenceChar(char: string | undefined): boolean {
  return char === '"' || char === "'" || char === '”' || char === '’'
    || char === ')' || char === ']' || char === '}' || char === '》' || char === '」' || char === '』' || char === '】';
}

function sentenceBoundaryAfter(text: string, index: number): number {
  const char = text[index];
  if (!terminalSentenceChar(char)) return 0;
  if (char === '.') {
    const previous = text[index - 1] ?? '';
    const next = text[index + 1] ?? '';
    if (/\d/.test(previous) && /\d/.test(next)) return 0;
    if (next === '.') return 0;
  }
  let end = index + 1;
  while (closingSentenceChar(text[end])) end++;
  if (end < text.length && !/\s/.test(text[end])) return 0;
  while (isHorizontalSpace(text[end])) end++;
  return end;
}

function collectBoundaries(text: string, start: number, end: number): Boundary[] {
  const boundaries: Boundary[] = [];
  const add = (position: number, type: BoundaryType) => {
    if (position > start && position <= end) boundaries.push({ position, type });
  };
  for (let cursor = start; cursor < end; cursor++) {
    const breakLength = lineBreakLengthAt(text, cursor);
    if (breakLength) {
      const afterBreak = cursor + breakLength;
      add(afterBreak, 'newline');
      let blankCursor = afterBreak;
      while (isHorizontalSpace(text[blankCursor])) blankCursor++;
      const secondBreak = lineBreakLengthAt(text, blankCursor);
      if (secondBreak) {
        let paragraphEnd = blankCursor + secondBreak;
        for (;;) {
          let lookahead = paragraphEnd;
          while (isHorizontalSpace(text[lookahead])) lookahead++;
          const anotherBreak = lineBreakLengthAt(text, lookahead);
          if (!anotherBreak) break;
          paragraphEnd = lookahead + anotherBreak;
        }
        add(paragraphEnd, 'paragraph');
      }
    }
    const sentenceEnd = sentenceBoundaryAfter(text, cursor);
    if (sentenceEnd) add(sentenceEnd, 'sentence');
    if (isHorizontalSpace(text[cursor])) {
      let spaceEnd = cursor;
      while (isHorizontalSpace(text[spaceEnd])) spaceEnd++;
      add(spaceEnd, 'space');
      cursor = spaceEnd - 1;
    }
  }
  return boundaries;
}

function insideFenceForBoundary(fences: TextRange[], position: number): boolean {
  return fences.some(range => position > range.start && position < range.end);
}

function chooseBoundary(text: string, start: number, end: number): number {
  const minPos = end - start >= 200 ? start + 16 : start + 1;
  const fences = fencedCodeRanges(text);
  const boundaries = collectBoundaries(text, start, end).filter(b => b.position >= minPos);
  for (const type of ['paragraph', 'newline', 'sentence', 'space'] as const) {
    for (let index = boundaries.length - 1; index >= 0; index--) {
      const boundary = boundaries[index];
      if (boundary.type === type && !insideFenceForBoundary(fences, boundary.position)) return boundary.position;
    }
  }
  for (const type of ['paragraph', 'newline', 'sentence', 'space'] as const) {
    for (let index = boundaries.length - 1; index >= 0; index--) {
      const boundary = boundaries[index];
      if (boundary.type === type) return boundary.position;
    }
  }
  return 0;
}

function highSurrogate(code: number): boolean {
  return code >= 0xd800 && code <= 0xdbff;
}

function lowSurrogate(code: number): boolean {
  return code >= 0xdc00 && code <= 0xdfff;
}

function adjustUtf16Boundary(text: string, start: number, end: number): number {
  if (end <= start || end >= text.length) return end;
  let adjusted = end;
  if (text[adjusted] === '\n' && text[adjusted - 1] === '\r') adjusted--;
  if (adjusted > start && highSurrogate(text.charCodeAt(adjusted - 1)) && lowSurrogate(text.charCodeAt(adjusted))) adjusted--;
  return adjusted;
}

function validMaxUnits(maxUnits: number): number {
  if (!Number.isInteger(maxUnits) || maxUnits < 2) throw new RangeError('maxUnits must be an integer >= 2');
  return maxUnits;
}

export function splitUtf16Chunks(fullText: string, maxUnits = DEFAULT_MAX_UNITS): string[] {
  const limit = validMaxUnits(maxUnits);
  if (!fullText) return [];
  if (fullText.length <= limit) return [fullText];
  const chunks: string[] = [];
  let start = 0;
  while (start < fullText.length) {
    let end = adjustUtf16Boundary(fullText, start, Math.min(start + limit, fullText.length));
    if (end < fullText.length) {
      const preferred = chooseBoundary(fullText, start, end);
      if (preferred > start) end = adjustUtf16Boundary(fullText, start, preferred);
    }
    if (end <= start) throw new Error('utf16_chunk_boundary_unavailable');
    chunks.push(fullText.slice(start, end));
    start = end;
  }
  return chunks;
}

function findUnclosedFenceHeader(chunk: string): { marker: FenceMarker; header: string } | null {
  let position = 0;
  let open: { marker: FenceMarker; header: string } | null = null;
  while (position < chunk.length) {
    const newline = chunk.indexOf('\n', position);
    const lineEnd = newline < 0 ? chunk.length : newline;
    let contentEnd = lineEnd;
    if (contentEnd > position && chunk[contentEnd - 1] === '\r') contentEnd--;
    const nextPosition = lineEnd < chunk.length ? lineEnd + 1 : chunk.length;
    const stripped = stripBlockquoteAndIndent(chunk.slice(position, contentEnd));
    if (open) {
      if (isClosingFence(stripped, open.marker)) open = null;
    } else {
      const marker = parseOpeningFence(stripped);
      if (marker) open = { marker, header: stripped.trimEnd() };
    }
    position = nextPosition;
  }
  return open;
}

function splitUtf16ChunksBalancedFences(fullText: string, maxUnits: number): string[] {
  const initial = splitUtf16Chunks(fullText, maxUnits);
  if (initial.length <= 1 || !initial.some((chunk) => findUnclosedFenceHeader(chunk) !== null)) {
    return initial;
  }
  // Re-chunk reserving room for synthetic closing/reopening fences when a single code block exceeds maxUnits.
  if (maxUnits < 16) return initial;
  const out: string[] = [];
  let cursor = 0;
  let carryOpen: { marker: FenceMarker; header: string } | null = null;
  while (cursor < fullText.length) {
    const prefix: string = carryOpen ? `${carryOpen.header}\n` : '';
    if (prefix.length + (fullText.length - cursor) <= maxUnits) {
      const finalCandidate = prefix + fullText.slice(cursor);
      if (!findUnclosedFenceHeader(finalCandidate)) {
        out.push(finalCandidate);
        carryOpen = null;
        break;
      }
    }
    const initialCloseReserve = carryOpen ? carryOpen.marker.length + 1 : 0;
    const bodyBudget = maxUnits - prefix.length - initialCloseReserve;
    if (bodyBudget < 2 || prefix.length >= maxUnits - 2) return initial;
    let end = adjustUtf16Boundary(fullText, cursor, Math.min(cursor + bodyBudget, fullText.length));
    if (end < fullText.length) {
      const preferred = chooseBoundary(fullText, cursor, end);
      if (preferred > cursor) end = adjustUtf16Boundary(fullText, cursor, preferred);
    }
    let candidate = prefix + fullText.slice(cursor, end);
    let unclosed = findUnclosedFenceHeader(candidate);
    if (unclosed && end < fullText.length) {
      let closeFence = `\n${unclosed.marker.char.repeat(unclosed.marker.length)}`;
      if (candidate.length + closeFence.length > maxUnits) {
        const clampedLen = Math.max(1, maxUnits - prefix.length - closeFence.length);
        end = adjustUtf16Boundary(fullText, cursor, Math.min(fullText.length, cursor + clampedLen));
        if (end <= cursor) return initial;
        candidate = prefix + fullText.slice(cursor, end);
        unclosed = findUnclosedFenceHeader(candidate);
        closeFence = unclosed ? `\n${unclosed.marker.char.repeat(unclosed.marker.length)}` : '';
      }
      if (unclosed && end < fullText.length) {
        out.push(candidate + closeFence);
        carryOpen = unclosed;
      } else {
        out.push(candidate);
        carryOpen = null;
      }
    } else {
      out.push(candidate);
      carryOpen = null;
    }
    cursor = end;
  }
  return out;
}

export function formatTelegramResponse(answer: string, review?: string, options?: TelegramFormatOptions): TelegramFormattedOutput;
export function formatTelegramResponse(input: TelegramResponseInput): TelegramFormattedOutput;
export function formatTelegramResponse(
  first: string | TelegramResponseInput,
  review?: string,
  options: TelegramFormatOptions = {},
): TelegramFormattedOutput {
  const input: TelegramResponseInput = typeof first === 'string'
    ? { answer: first, review, maxUnits: options.maxUnits }
    : first;
  const maxUnits = validMaxUnits(input.maxUnits ?? DEFAULT_MAX_UNITS);
  const answerText = stripChainOfThought(String(input.answer ?? '')).trim();
  const reviewText = typeof input.review === 'string' ? stripChainOfThought(input.review).trim() : '';
  const sections: TelegramSection[] = [{ kind: 'answer', title: '답변', text: answerText }];
  if (reviewText) sections.push({ kind: 'review', title: '검토 요약', text: reviewText });
  return { sections, chunks: splitUtf16ChunksBalancedFences(joinTelegramSections(sections), maxUnits) };
}
