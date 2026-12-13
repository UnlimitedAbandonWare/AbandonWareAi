export type VoiceModelPreference = 'auto' | 'local' | 'hybrid' | 'high';

export interface VoiceRepair {
  superseded: string;
  active: string;
}

export interface KoreanVoiceNormalizationResult {
  originalText: string;
  text: string;
  normalizedText: string;
  repairedText: string;
  repairs: VoiceRepair[];
}

interface ProtectedSegment {
  protected: boolean;
  text: string;
}

interface TokenSpan {
  start: number;
  end: number;
}

interface RepairCandidate {
  markerIndex: number;
  markerEnd: number;
  superseded: TokenSpan;
  active: TokenSpan;
  removeStart: number;
  kind: 'ani' | 'malgo' | 'anira' | 'cancel' | 'negated-use';
}

const PROTECTED_SEGMENT_RE = /(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\r\n]*`|(?:https?:\/\/|www\.)[^\s<>"']+)/gi;

const SPOKEN_TECH_TERMS: readonly (readonly [string, string])[] = [
  ['그래프래그', 'GraphRAG'],
  ['랭체인포제이', 'LangChain4j'],
  ['웹소켓', 'WebSocket'],
  ['엠씨피', 'MCP'],
  ['오어스', 'OAuth'],
  ['래그', 'RAG'],
];

const ALWAYS_FILLER_TOKENS = new Set(['음', '어', '으음', '어어', '음음', '아', '저']);
const HESITATION_FILLER_TOKENS = new Set(['뭐', '에', '그']);
const MODIFIER_TOKENS = new Set([
  '로컬', 'local', '고성능', '최고성능', '하이엔드', '고급', '강력한', '최신', '빠른', '정확한',
  '하이브리드', 'hybrid', '무료', '유료', '대형', '소형', '큰', '작은', '기본', '저성능', '외부', '내부',
  '온라인', '오프라인', '새', '다른',
]);
const HEAD_NOUN_RE = /(?:모델|포트|서버|엔진|검색|방식|도구|기능|파일|경로|질의|쿼리|데이터베이스|db|model|port|server|engine)(?:으로|으?로|[은는이가을를도만에의과와])?$/iu;
const COMMAND_TOKEN_RE = /(?:써줘|써|사용해줘|사용|use|해줘|열어줘|열어|바꿔줘|바꿔|변경해줘|변경|설정해줘|설정|실행해줘|실행|보여줘|보여|찾아줘|찾아|만들어줘|만들어|알려줘|알려|정리해줘|정리|적용해줘|적용|주세요|줘)$/iu;
const REPAIR_PARTICLES = ['으로', '에서', '부터', '까지', '은', '는', '이', '가', '을', '를', '로', '도', '만', '에', '의', '와', '과'];

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function stripEdgePunctuation(token: string): string {
  return token.replace(/^[\s"'“”‘’()[\]{}<>.,!?;:~…·-]+|[\s"'“”‘’()[\]{}<>.,!?;:~…·-]+$/gu, '');
}

function cleanToken(token: string): string {
  return stripEdgePunctuation(token).toLowerCase();
}

function hasHesitationPunctuation(token: string): boolean {
  return /…|\.{2,}|,{2,}|·/u.test(token);
}

function isFillerToken(token: string): boolean {
  const tokenClean = cleanToken(token);
  if (!tokenClean) return false;
  if (ALWAYS_FILLER_TOKENS.has(tokenClean)) return true;
  return HESITATION_FILLER_TOKENS.has(tokenClean) && hasHesitationPunctuation(token);
}

function duplicateKey(token: string): string {
  return cleanToken(token);
}

function canJoinAsStutter(token: string): boolean {
  if (/[?!]$/u.test(token)) return false;
  return !/[^.]\.$/u.test(token) || /\.{2,}$/u.test(token);
}

function removeFillersAndStutters(tokens: string[]): string[] {
  const withoutFillers = tokens.filter((token) => !isFillerToken(token));
  const collapsed: string[] = [];
  for (const token of withoutFillers) {
    const previous = collapsed[collapsed.length - 1];
    const key = duplicateKey(token);
    if (previous && key && duplicateKey(previous) === key && canJoinAsStutter(previous)) {
      collapsed[collapsed.length - 1] = token;
    } else {
      collapsed.push(token);
    }
  }
  return collapsed;
}

function isModifierToken(token: string): boolean {
  return MODIFIER_TOKENS.has(cleanToken(token));
}

function isPhraseHeadToken(token: string): boolean {
  return HEAD_NOUN_RE.test(stripEdgePunctuation(token));
}

function isCommandToken(token: string): boolean {
  return COMMAND_TOKEN_RE.test(stripEdgePunctuation(token));
}

function isNegativeUseVerb(token: string): boolean {
  const value = cleanToken(token);
  return /^(?:쓰지|사용하지)(?:는)?$/u.test(value);
}

function markerAt(tokens: string[], index: number): Pick<RepairCandidate, 'markerIndex' | 'markerEnd' | 'kind'> & { supersededEnd: number } | undefined {
  const value = cleanToken(tokens[index] || '');
  if (value === '말고') {
    if (index > 0 && isNegativeUseVerb(tokens[index - 1])) {
      return { markerIndex: index, markerEnd: index + 1, supersededEnd: index - 1, kind: 'negated-use' };
    }
    return { markerIndex: index, markerEnd: index + 1, supersededEnd: index, kind: 'malgo' };
  }
  if (value === '아니') return { markerIndex: index, markerEnd: index + 1, supersededEnd: index, kind: 'ani' };
  if (value === '아니라') return { markerIndex: index, markerEnd: index + 1, supersededEnd: index, kind: 'anira' };
  if (value === '취소하고') return { markerIndex: index, markerEnd: index + 1, supersededEnd: index, kind: 'cancel' };
  return undefined;
}

function extractSupersededSpan(tokens: string[], end: number): TokenSpan | undefined {
  if (end <= 0 || end > tokens.length) return undefined;
  let start = end - 1;
  if (isPhraseHeadToken(tokens[start])) {
    while (start > 0 && isModifierToken(tokens[start - 1])) start -= 1;
  }
  return { start, end };
}

function extractActiveSpan(tokens: string[], start: number, parallelLength: number): TokenSpan | undefined {
  if (start >= tokens.length) return undefined;
  let end = start + 1;
  if (parallelLength > 1) {
    while (end < tokens.length && end - start < parallelLength && !isCommandToken(tokens[end])) end += 1;
  } else if (isModifierToken(tokens[start])) {
    while (end < tokens.length && end - start < 3 && !isCommandToken(tokens[end]) && !markerAt(tokens, end)) {
      if (!isPhraseHeadToken(tokens[end]) && !isModifierToken(tokens[end]) && end - start >= 1) break;
      end += 1;
    }
  }
  while (end > start + 1 && isCommandToken(tokens[end - 1])) end -= 1;
  return end > start ? { start, end } : undefined;
}

function locateRepair(tokens: string[]): RepairCandidate | undefined {
  for (let index = 0; index < tokens.length; index += 1) {
    const marker = markerAt(tokens, index);
    if (!marker) continue;
    const superseded = extractSupersededSpan(tokens, marker.supersededEnd);
    if (!superseded) continue;
    const active = extractActiveSpan(tokens, marker.markerEnd, superseded.end - superseded.start);
    if (!active) continue;
    let removeStart = superseded.start;
    if (marker.kind === 'cancel' && superseded.start > 0) {
      const before = cleanToken(tokens[superseded.start - 1]);
      if (before === '잠깐' || before === '잠깐만') removeStart = superseded.start - 1;
    }
    return {
      markerIndex: marker.markerIndex,
      markerEnd: marker.markerEnd,
      superseded,
      active,
      removeStart,
      kind: marker.kind,
    };
  }
  return undefined;
}

function stripTerminalParticle(text: string): string {
  const parts = text.split(/\s+/u).filter(Boolean);
  if (!parts.length) return '';
  const last = parts[parts.length - 1];
  for (const particle of REPAIR_PARTICLES) {
    if (last.length > particle.length && last.endsWith(particle)) {
      parts[parts.length - 1] = last.slice(0, -particle.length);
      return parts.join(' ');
    }
  }
  return parts.join(' ');
}

function replaceSpokenTerm(text: string, spoken: string, canonical: string): string {
  const pattern = new RegExp(
    `(^|[^\\p{L}\\p{N}_])(${escapeRegExp(spoken)})(으?로|[은는이가을를도만에의과와])?(?=$|[\\s.,!?;:()\\[\\]{}"'<>])`,
    'gu',
  );
  return text.replace(pattern, (_match, prefix: string, _term: string, particle?: string) => (
    `${prefix}${canonical}${particle || ''}`
  ));
}

function mapSpokenTechTerms(text: string): string {
  let mapped = text;
  for (const [spoken, canonical] of SPOKEN_TECH_TERMS) mapped = replaceSpokenTerm(mapped, spoken, canonical);
  return mapped;
}

function normalizeRepairEntity(surface: string): string {
  const cleaned = surface.split(/\s+/u).map(stripEdgePunctuation).filter(Boolean).join(' ');
  return mapSpokenTechTerms(stripTerminalParticle(cleaned));
}

function extractSelfRepairs(inputTokens: string[]): { tokens: string[]; repairs: VoiceRepair[] } {
  let tokens = [...inputTokens];
  const repairs: VoiceRepair[] = [];
  for (let guard = 0; guard < 8; guard += 1) {
    const candidate = locateRepair(tokens);
    if (!candidate) break;
    const supersededSurface = tokens.slice(candidate.superseded.start, candidate.superseded.end).join(' ');
    const activeSurface = tokens.slice(candidate.active.start, candidate.active.end).join(' ');
    const replacement = tokens.slice(candidate.active.start, candidate.active.end);
    tokens = [
      ...tokens.slice(0, candidate.removeStart),
      ...replacement,
      ...tokens.slice(candidate.active.end),
    ];
    repairs.push({
      superseded: normalizeRepairEntity(supersededSurface),
      active: normalizeRepairEntity(activeSurface),
    });
  }
  return { tokens, repairs };
}

function splitProtectedSegments(text: string): ProtectedSegment[] {
  const segments: ProtectedSegment[] = [];
  let offset = 0;
  PROTECTED_SEGMENT_RE.lastIndex = 0;
  for (let match = PROTECTED_SEGMENT_RE.exec(text); match; match = PROTECTED_SEGMENT_RE.exec(text)) {
    if (match.index > offset) segments.push({ protected: false, text: text.slice(offset, match.index) });
    segments.push({ protected: true, text: match[0] });
    offset = match.index + match[0].length;
  }
  if (offset < text.length) segments.push({ protected: false, text: text.slice(offset) });
  return segments;
}

function normalizeUnprotectedSegment(segment: string): { text: string; repairs: VoiceRepair[] } {
  const leading = /^\s*/u.exec(segment)?.[0] || '';
  const trailing = /\s*$/u.exec(segment)?.[0] || '';
  const core = segment.slice(leading.length, segment.length - trailing.length);
  if (!core) return { text: segment, repairs: [] };
  const tokens = core.split(/\s+/u).filter(Boolean);
  const withoutFillers = removeFillersAndStutters(tokens);
  const repaired = extractSelfRepairs(withoutFillers);
  const body = repaired.tokens.map((token) => mapSpokenTechTerms(token)).join(' ');
  return { text: body ? leading + body + trailing : '', repairs: repaired.repairs };
}

export class KoreanVoiceNormalizer {
  static normalize(rawText: string): KoreanVoiceNormalizationResult {
    if (typeof rawText !== 'string') throw new TypeError('rawText_must_be_string');
    const segments = splitProtectedSegments(rawText);
    const repairs: VoiceRepair[] = [];
    let normalizedText = '';
    for (const segment of segments) {
      if (segment.protected) {
        normalizedText += segment.text;
      } else {
        const normalized = normalizeUnprotectedSegment(segment.text);
        normalizedText += normalized.text;
        repairs.push(...normalized.repairs);
      }
    }
    return {
      originalText: rawText,
      text: normalizedText,
      normalizedText,
      repairedText: normalizedText,
      repairs,
    };
  }
}

function compactKorean(text: string): string {
  return text.replace(/\s+/gu, '').toLowerCase();
}

function hasNegatedModelCue(compact: string, cues: string): boolean {
  const cue = `(?:${cues})`;
  const negativeUse = new RegExp(`${cue}(?:모델)?만?(?:쓰지|사용하지)(?:않고|말고|마)`, 'u');
  const replacement = new RegExp(`${cue}(?:모델)?(?:은|는|이|가)?(?:말고|아니라|취소하고)`, 'u');
  return negativeUse.test(compact) || replacement.test(compact);
}

export function inferModelPreferenceWithNegation(text: string): VoiceModelPreference {
  const normalized = KoreanVoiceNormalizer.normalize(text);
  const compactOriginal = compactKorean(text);
  const compactNormalized = compactKorean(normalized.repairedText);
  const localNegBase = '로컬|local|오프라인';
  const highNegBase = '고성능|최고성능|하이엔드|고급|강력한|대형|high|sol';
  const negatedLocal = hasNegatedModelCue(compactOriginal, localNegBase);
  const negatedHigh = hasNegatedModelCue(compactOriginal, highNegBase);

  // Require explicit model-selection directive (never trigger on topic mentions like "로컬 소형 모델이..." or "로컬 개발 환경")
  const explicitLocalDirective = /(?:로컬모델만|로컬로만|로컬전용|오프라인모델만|localonly|useonlylocal|(?:로컬|오프라인)모델(?:로|으로|을|만)?(?:써|사용|실행|돌려|선택|지정|해줘))/u;
  const explicitHighDirective = /(?:고성능모델|최고성능모델|하이엔드모델|고성능으로|최고성능으로|hightier|sol(?:6\.2)?(?:모델|로|으로)|(?:고성능|최고성능|강력한|대형)모델(?:로|으로|을)?(?:써|사용|실행|선택|해줘))/u;
  const explicitHybridDirective = /(?:하이브리드(?:모델|로|으로)?|교차모델|(?:로컬|local)(?:과|와|이랑|하고)(?:고성능|최고성능|high|sol)모델.*(?:같이|함께|병행|둘다)|둘다(?:써|사용))/u;

  const localCue = explicitLocalDirective.test(compactNormalized) || explicitLocalDirective.test(compactOriginal);
  const highCue = explicitHighDirective.test(compactNormalized);
  const hybridCue = explicitHybridDirective.test(compactNormalized) || explicitHybridDirective.test(compactOriginal);

  if (negatedLocal && highCue) return 'high';
  if (negatedHigh && localCue) return 'local';
  if (hybridCue && !negatedLocal && !negatedHigh) return 'hybrid';
  if (highCue && !negatedHigh) return 'high';
  if (localCue && !negatedLocal) return 'local';
  if (hybridCue) return 'hybrid';
  return 'auto';
}

export default KoreanVoiceNormalizer;
