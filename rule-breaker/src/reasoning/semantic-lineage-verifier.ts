export interface LineageConstraint {
  id: string;
  text: string;
  mandatory: boolean;
  source: 'active' | 'turn' | 'explicit';
  turnIndex?: number;
}

export interface LineageOverride {
  id: string;
  key: string;
  activeValue: string;
  supersededValues: string[];
  mandatory: boolean;
  source: 'explicit' | 'turn';
  turnIndex?: number;
  evidence?: string;
}

export interface LineageCitation {
  id: string;
  title?: string;
  text?: string;
  url?: string;
  attribution?: string;
  required: boolean;
}

export interface SemanticLineageSpec {
  constraints: LineageConstraint[];
  overrides: LineageOverride[];
  citations: LineageCitation[];
}

export interface LineageConstraintInput {
  id?: string;
  text?: string;
  value?: string;
  constraint?: string;
  mandatory?: boolean;
}

export interface LineageOverrideInput {
  id?: string;
  key?: string;
  activeValue?: string;
  value?: string;
  newValue?: string;
  supersededValue?: string;
  previousValue?: string;
  oldValue?: string;
  supersededValues?: string[];
  mandatory?: boolean;
  turnIndex?: number;
  evidence?: string;
}

export interface LineageTurnInput {
  role?: string;
  question?: string;
  user?: string;
  text?: string;
  content?: string;
  prompt?: string;
  constraints?: Array<string | LineageConstraintInput>;
  overrides?: LineageOverrideInput[];
}

export interface LineageCitationInput {
  id?: string;
  title?: string;
  text?: string;
  url?: string;
  attribution?: string;
  source?: string;
  required?: boolean;
}

export interface LineageExtractionInput {
  activeConstraints?: Array<string | LineageConstraintInput>;
  constraints?: Array<string | LineageConstraintInput>;
  mandatoryConstraints?: Array<string | LineageConstraintInput>;
  turns?: LineageTurnInput[];
  history?: LineageTurnInput[];
  overrides?: LineageOverrideInput[];
  citations?: Array<string | LineageCitationInput>;
  groundingCitations?: Array<string | LineageCitationInput>;
  retrievedCitations?: Array<string | LineageCitationInput>;
}

export interface RevertedOverrideViolation {
  key: string;
  activeValue: string;
  supersededValue: string;
  evidence: string;
}

export interface LineageVerificationResult {
  ok: boolean;
  score: number;
  missingConstraints: string[];
  revertedOverrides: RevertedOverrideViolation[];
  missingCitations: string[];
  correctiveInstruction: string | null;
}

interface ParsedOverrideStatement {
  key: string;
  activeValue: string;
  supersededValue: string;
  evidence: string;
}

interface VerificationOptions {
  surface: 'prompt' | 'answer';
  detectRevertedOverrides: boolean;
  maxCorrectiveInstructionChars: number;
}

const DEFAULT_CORRECTIVE_CHARS = 1200;
const MAX_OVERRIDE_VALUE_CHARS = 120;

const STOPWORDS = new Set([
  'a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'can', 'could', 'do', 'does', 'for', 'from', 'in', 'into', 'is',
  'it', 'must', 'no', 'not', 'of', 'on', 'only', 'or', 'our', 'please', 'should', 'that', 'the', 'their', 'this', 'to',
  'use', 'using', 'with', 'without', 'you', 'your', 'keep', 'make', 'never', 'avoid', 'answer', 'respond', 'reply',
]);

const TOKEN_CANONICAL: Record<string, string> = {
  apis: 'api',
  char: 'character',
  chars: 'character',
  characters: 'character',
  en: 'english',
  english: 'english',
  ko: 'korean',
  korean: 'korean',
  js: 'javascript',
  py: 'python',
  responses: 'response',
  writes: 'write',
  한글: 'korean',
  한국어: 'korean',
  영어: 'english',
};

const PROGRAMMING_LANGUAGE = /\b(?:python|java|javascript|typescript|node(?:\.js)?|powershell|golang|go|rust|ruby|php|kotlin|swift|c\+\+|c#)\b|파이썬|타입스크립트|파워셸|자바스크립트/i;
const HUMAN_LANGUAGE = /\b(?:english|korean|japanese|chinese|spanish|french|german|영어|한국어|한글|일본어|중국어)\b/i;
const LOCATION_VALUE = /\b(?:busan|seoul|incheon|daegu|daejeon|gwangju|ulsan|suwon|tokyo|osaka|kyoto|부산|서울|인천|대구|대전|광주|울산|수원|도쿄|오사카)\b/i;

function textOf(value: unknown): string {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '';
}

function hasText(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function unique<T>(items: T[]): T[] {
  return [...new Set(items)];
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function truncate(text: string, max = 160): string {
  const clean = text.replace(/\s+/g, ' ').trim();
  return clean.length <= max ? clean : clean.slice(0, Math.max(0, max - 1)) + '…';
}

function normalizeText(text: string): string {
  return text
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[’‘]/g, "'")
    .replace(/[“”]/g, '"')
    .replace(/(\p{L})(\p{N})/gu, '$1 $2')
    .replace(/(\p{N})(\p{L})/gu, '$1 $2')
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function compactNormalized(text: string): string {
  return normalizeText(text).replace(/\s+/g, '');
}

function stem(token: string): string {
  if (token.length > 4 && token.endsWith('ies')) return token.slice(0, -3) + 'y';
  if (token.length > 3 && token.endsWith('s') && !token.endsWith('ss')) return token.slice(0, -1);
  return token;
}

function canonicalToken(token: string): string {
  const stemmed = stem(token);
  return TOKEN_CANONICAL[stemmed] || TOKEN_CANONICAL[token] || stemmed;
}

function contentTokens(text: string): string[] {
  const normalized = normalizeText(text);
  const tokens = normalized.match(/[\p{L}\p{N}][\p{L}\p{N}_+.-]*/gu) || [];
  return unique(tokens
    .map((token) => canonicalToken(token))
    .filter((token) => token.length > 1 && !STOPWORDS.has(token)));
}

const KO_TRAILING_PARTICLES = '(?:으로|에서|부터|까지|이나|이란|은|는|이|가|을|를|에|의|와|과|로|만|도)';

function phrasePresent(text: string, phrase: string): boolean {
  const needle = normalizeText(phrase);
  if (!needle) return false;
  const haystack = normalizeText(text);
  if (!haystack) return false;
  if (` ${haystack} `.includes(` ${needle} `)) return true;
  if (/[가-힣]/.test(needle) && needle.length >= 2) {
    const koRe = new RegExp(`(?:^|\\s)${escapeRegExp(needle)}${KO_TRAILING_PARTICLES}?(?:\\s|$)`, 'u');
    return koRe.test(haystack);
  }
  return false;
}

function numericTokens(tokens: string[]): string[] {
  return tokens.filter((token) => /^\d+(?:\.\d+)?$/.test(token));
}

function tokenCoverage(text: string, tokens: string[]): { covered: number; total: number; ratio: number; numericMissing: string[] } {
  if (!tokens.length) return { covered: 0, total: 0, ratio: 1, numericMissing: [] };
  const present = new Set(contentTokens(text));
  const numeric = numericTokens(tokens);
  const numericMissing = numeric.filter((token) => !present.has(token));
  const covered = tokens.filter((token) => present.has(token)).length;
  return { covered, total: tokens.length, ratio: covered / tokens.length, numericMissing };
}

function aliasesForValue(value: string, key?: string): string[] {
  const clean = textOf(value).replace(/^[\s"'`]+|[\s"'`.,;:!?]+$/g, '');
  if (!clean) return [];
  const aliases = [clean];
  const lower = clean.toLowerCase();
  if (key === 'port' || /^port\s+\d{2,5}$/i.test(clean)) {
    const port = clean.match(/\d{2,5}/)?.[0];
    if (port) aliases.push(port, `port ${port}`, `:${port}`);
  }
  if (/^java\s*\d+$/i.test(clean)) {
    const version = clean.match(/\d+/)?.[0] || '';
    aliases.push(`java${version}`, `jdk ${version}`, `java version ${version}`);
  }
  if (/^python$/i.test(clean)) aliases.push('python3', 'python 3');
  if (/^python\s*3$/i.test(clean)) aliases.push('python3');
  if (key === 'response_language' || HUMAN_LANGUAGE.test(clean)) {
    if (/^english$/i.test(lower)) aliases.push('en', 'en-us', 'english language');
    if (/^(?:korean|한국어|한글)$/i.test(clean)) aliases.push('korean', 'ko', 'ko-kr', '한국어', '한글');
  }
  const colonless = clean.replace(/:\s*/g, ' ');
  if (colonless !== clean) aliases.push(colonless);
  return unique(aliases.filter(hasText));
}

function valuePresent(text: string, value: string, key?: string): boolean {
  if (!hasText(text) || !hasText(value)) return false;
  const aliases = aliasesForValue(value, key);
  for (const alias of aliases) {
    if (phrasePresent(text, alias)) return true;
    const compact = compactNormalized(alias);
    if (/\d/.test(compact) && compact.length >= 3 && compactNormalized(text).includes(compact)) return true;
    if (key === 'port' && /^\d{2,5}$/.test(alias)) {
      const portPattern = new RegExp(`(?<!\\d)${escapeRegExp(alias)}(?!\\d)`);
      if (portPattern.test(text)) return true;
    }
  }
  const tokens = contentTokens(value);
  if (!tokens.length) return false;
  const coverage = tokenCoverage(text, tokens);
  if (coverage.numericMissing.length) return false;
  const threshold = tokens.length <= 2 ? 1 : 0.67;
  return coverage.ratio >= threshold;
}

function countAnswerSentences(text: string): number {
  const cleaned = text
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/\[추적\s+rb-chat-[^\]]*\]/g, ' ')
    .replace(/\r?\n+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  if (!cleaned) return 0;
  // Mask decimals/versions like 1.0.1 or 127.0.0.1 before splitting on sentence endings
  const masked = cleaned.replace(/(\d)\.(\d)/g, '$1_$2');
  const parts = masked
    .split(/(?<=[.!?。！？])\s+/u)
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
  return parts.length;
}

function answerSatisfiesSemanticValue(text: string, value: string, key?: string): { handled: boolean; ok: boolean } {
  const cleanVal = value.trim();
  const sentMatch = cleanVal.match(/^(\d+)\s*(?:문장|sentences?)(?:\s*(?:이내|이하|안쪽|로만))?$/i);
  if (sentMatch || key === 'sentenceLimit' || key === 'sentence_limit') {
    const numMatch = cleanVal.match(/(\d+)/);
    if (numMatch) {
      const cap = Math.max(1, Number(numMatch[1]));
      const count = countAnswerSentences(text);
      return { handled: true, ok: count >= 1 && count <= cap };
    }
  }
  const lowerVal = cleanVal.toLowerCase();
  const canonicalLang = TOKEN_CANONICAL[lowerVal] || lowerVal;
  if (key === 'language' || key === 'response_language' || /^(?:한글|한국어|korean|영어|english)$/i.test(cleanVal)) {
    const hangulCount = (text.match(/[가-힣]/g) || []).length;
    const latinWords = (text.match(/\b[A-Za-z]{3,}\b/g) || []).length;
    if (canonicalLang === 'korean') {
      return { handled: true, ok: hangulCount >= 8 || valuePresent(text, value, key) };
    }
    if (canonicalLang === 'english') {
      return { handled: true, ok: (latinWords >= 4 && hangulCount === 0) || valuePresent(text, value, key) };
    }
  }
  return { handled: false, ok: false };
}

function answerSatisfiesSemanticConstraint(text: string, constraintText: string): { handled: boolean; ok: boolean } {
  const sentMatch = constraintText.match(/(\d+)\s*(?:문장|sentences?)\s*(?:이내|이하|안쪽|로만|under|max|at\s+most)?/i);
  const asksKorean = /(?:한글|한국어|\bkorean\b)/i.test(constraintText);
  if (sentMatch) {
    const cap = Math.max(1, Number(sentMatch[1]));
    const count = countAnswerSentences(text);
    const sentOk = count >= 1 && count <= cap;
    if (asksKorean) {
      const hangulCount = (text.match(/[가-힣]/g) || []).length;
      return { handled: true, ok: sentOk && (hangulCount >= 8 || valuePresent(text, 'Korean', 'response_language')) };
    }
    return { handled: true, ok: sentOk };
  }
  if (asksKorean && /(?:답변|답해|요약|작성|출력|respond|answer|reply)/i.test(constraintText)) {
    const hangulCount = (text.match(/[가-힣]/g) || []).length;
    if (hangulCount >= 8) {
      return { handled: true, ok: true };
    }
  }
  return { handled: false, ok: false };
}

function constraintPresent(text: string, constraint: LineageConstraint, surface: 'prompt' | 'answer' = 'prompt'): boolean {
  if (surface === 'answer') {
    const sem = answerSatisfiesSemanticConstraint(text, constraint.text);
    if (sem.handled) return sem.ok;
    const semVal = answerSatisfiesSemanticValue(text, constraint.text);
    if (semVal.handled) return semVal.ok;
  }
  if (phrasePresent(text, constraint.text)) return true;
  const tokens = contentTokens(constraint.text);
  if (!tokens.length) return false;
  const coverage = tokenCoverage(text, tokens);
  if (coverage.numericMissing.length) return false;
  const threshold = tokens.length <= 2 ? 1 : 0.6;
  return coverage.ratio >= threshold;
}

function cleanOverrideValue(raw: string): string {
  let value = textOf(raw).replace(/^["'`“”‘’]+|["'`“”‘’.,;:!?]+$/g, '').trim();
  let changed = true;
  while (changed) {
    const before = value;
    value = value.replace(/^(?:the|a|an|our|your|their|to|from|with|by|use|using|choose|prefer|select|set|as)\s+/i, '').trim();
    changed = before !== value;
  }
  value = value.replace(/\s+(?:now|then|instead)$/i, '').trim();
  if (/^port\s+\d{2,5}$/i.test(value)) value = value.match(/\d{2,5}/)?.[0] || value;
  return value.slice(0, MAX_OVERRIDE_VALUE_CHARS).trim();
}

const OVERRIDE_KEY_ALIASES: Record<string, string> = {
  language: 'response_language',
  region: 'location',
  runtime: 'implementation_language',
  modelpreference: 'model',
  model_preference: 'model',
};

function inferOverrideKey(supersededValue: string, activeValue: string, rawStatement: string, explicitKey?: string): string {
  const explicit = textOf(explicitKey).toLowerCase().replace(/\s+/g, '_');
  if (explicit) return OVERRIDE_KEY_ALIASES[explicit] || explicit;
  const combined = `${rawStatement}\n${supersededValue}\n${activeValue}`;
  if (/\bport\b|포트/i.test(combined) || (/^\d{2,5}$/.test(supersededValue) && /^\d{2,5}$/.test(activeValue))) return 'port';
  if (/\b(?:implementation|programming|coding|runtime|source)\s+language\b/i.test(combined) || PROGRAMMING_LANGUAGE.test(combined)) {
    return 'implementation_language';
  }
  if (/\b(?:response|answer|output|human)\s+language\b/i.test(combined) || HUMAN_LANGUAGE.test(combined)) return 'response_language';
  if (/\b(?:city|location|region|area)\b/i.test(combined) || LOCATION_VALUE.test(combined)) return 'location';
  if (/\b(?:model|llm)\b/i.test(combined)) return 'model';
  if (/\bframework\b/i.test(combined)) return 'framework';
  if (/\b(?:database|db)\b/i.test(combined)) return 'database';
  return 'override';
}

function pushParsedOverride(out: ParsedOverrideStatement[], seen: Set<string>, key: string, activeValue: string, supersededValue: string, evidence: string): void {
  if (!activeValue || !supersededValue || activeValue.toLowerCase() === supersededValue.toLowerCase()) return;
  const fingerprint = `${key}\n${activeValue.toLowerCase()}\n${supersededValue.toLowerCase()}`;
  if (seen.has(fingerprint)) return;
  seen.add(fingerprint);
  out.push({ key, activeValue, supersededValue, evidence: truncate(evidence, 180) });
}

function cleanKoreanOverrideTarget(raw: string): string {
  let val = cleanOverrideValue(raw)
    .replace(/\s*(?:재사용|활용|기반|기준|방식|모드|체계|경로)(?:\s*(?:방식|기준|경로))?(?:으로|로)?$/u, '')
    .replace(/(?:으로|로|을|를|은|는|이|가)$/u, '')
    .trim();
  if (/^포트\s*\d{2,5}$/u.test(val)) val = val.match(/\d{2,5}/)?.[0] || val;
  return val;
}

function parseOverrideStatements(text: string): ParsedOverrideStatement[] {
  const out: ParsedOverrideStatement[] = [];
  const seen = new Set<string>();
  const statements = text.split(/\r?\n+|(?<=[.!?])\s+/).map((line) => line.trim()).filter(Boolean);
  for (const statement of statements) {
    let match = statement.match(/\b(?:use|choose|prefer|select)\s+([^.,;\n]+?)\s+instead\s+of\s+([^.,;\n]+)/i);
    if (match) {
      const activeValue = cleanOverrideValue(match[1]);
      const supersededValue = cleanOverrideValue(match[2].replace(/\s+for\s+[a-z0-9 _-]+$/i, ''));
      pushParsedOverride(out, seen, inferOverrideKey(supersededValue, activeValue, statement), activeValue, supersededValue, statement);
    }

    match = statement.match(/\breplace\s+([^.,;\n]+?)\s+(?:with|by)\s+([^.,;\n]+)/i);
    if (match) {
      const supersededValue = cleanOverrideValue(match[1]);
      const activeValue = cleanOverrideValue(match[2]);
      pushParsedOverride(out, seen, inferOverrideKey(supersededValue, activeValue, statement), activeValue, supersededValue, statement);
    }

    match = statement.match(/\bfrom\s+([^.,;\n]+?)\s+(?:to|into)\s+([^.,;\n]+)/i);
    if (match) {
      const supersededValue = cleanOverrideValue(match[1]);
      const activeValue = cleanOverrideValue(match[2]);
      pushParsedOverride(out, seen, inferOverrideKey(supersededValue, activeValue, statement), activeValue, supersededValue, statement);
    }

    match = statement.match(/\b(?:switch|change|migrate|move|update)\s+(?:to|into)\s+([^.,;\n]+?)\s+from\s+([^.,;\n]+)/i);
    if (match) {
      const activeValue = cleanOverrideValue(match[1]);
      const supersededValue = cleanOverrideValue(match[2]);
      pushParsedOverride(out, seen, inferOverrideKey(supersededValue, activeValue, statement), activeValue, supersededValue, statement);
    }

    match = statement.match(/([^.,;\n]{1,90}?)\s*(?:->|→|⇒)\s*([^.,;\n]{1,90})/);
    if (match) {
      const supersededValue = cleanOverrideValue(match[1]);
      const activeValue = cleanOverrideValue(match[2]);
      pushParsedOverride(out, seen, inferOverrideKey(supersededValue, activeValue, statement), activeValue, supersededValue, statement);
    }

    match = statement.match(/([^.,;\n]{1,60}?)\s+(?:말고|대신(?:에)?|(?:이|가)\s*아니라)\s+([^\s.,;\n]+(?:\s+(?:포트|\d{2,5}|17|3|\S+\s*(?:방식|기준|모드|기반)))?)(?:으로|로)(?=\s|[.!?]|$)/u)
      || statement.match(/([^.,;\n]{1,60}?)\s+(?:말고|대신(?:에)?|(?:이|가)\s*아니라)\s+([^.,;\n]{1,60}?)(?=\s+(?:재사용|변경|전환|바꿔|작성|설계|구현|다시|점검|요약|사용|적용|처리|설명|해(?:\s*줘)?|주세요)|[.!?]|$)/u);
    if (match) {
      const supersededValue = cleanKoreanOverrideTarget(match[1]);
      const activeValue = cleanKoreanOverrideTarget(match[2]);
      pushParsedOverride(out, seen, inferOverrideKey(supersededValue, activeValue, statement), activeValue, supersededValue, statement);
    }
  }
  return out;
}

function normalizeConstraint(item: string | LineageConstraintInput, index: number, source: LineageConstraint['source'], turnIndex?: number, forceMandatory?: boolean): LineageConstraint | undefined {
  const text = typeof item === 'string' ? textOf(item) : textOf(item.text || item.value || item.constraint);
  if (!text) return undefined;
  const mandatory = forceMandatory ?? (typeof item === 'string' ? true : item.mandatory !== false);
  return {
    id: typeof item === 'string' ? `constraint-${index + 1}` : textOf(item.id) || `constraint-${index + 1}`,
    text,
    mandatory,
    source,
    ...(turnIndex === undefined ? {} : { turnIndex }),
  };
}

function normalizeCitation(item: string | LineageCitationInput, index: number): LineageCitation | undefined {
  if (typeof item === 'string') {
    const text = textOf(item);
    if (!text) return undefined;
    const isUrl = /^https?:\/\//i.test(text);
    const isAttribution = /[\w./\\-]+\.[A-Za-z0-9]{1,10}(?::\d+(?::\d+)?)?/.test(text);
    return {
      id: `citation-${index + 1}`,
      ...(isUrl ? { url: text } : {}),
      ...(!isUrl && isAttribution ? { attribution: text } : {}),
      ...(!isUrl && !isAttribution ? { title: text } : {}),
      text,
      required: true,
    };
  }
  const title = textOf(item.title);
  const body = textOf(item.text);
  const url = textOf(item.url);
  const attribution = textOf(item.attribution || item.source);
  if (!title && !body && !url && !attribution) return undefined;
  return {
    id: textOf(item.id) || `citation-${index + 1}`,
    ...(title ? { title } : {}),
    ...(body ? { text: body } : {}),
    ...(url ? { url } : {}),
    ...(attribution ? { attribution } : {}),
    required: item.required !== false,
  };
}

function normalizeOverrideInput(item: LineageOverrideInput, index: number, source: LineageOverride['source'], turnIndex?: number): LineageOverride | undefined {
  const activeValue = cleanOverrideValue(item.activeValue || item.newValue || item.value || '');
  const supersededValues = unique([
    ...(item.supersededValues || []),
    ...(item.supersededValue ? [item.supersededValue] : []),
    ...(item.previousValue ? [item.previousValue] : []),
    ...(item.oldValue ? [item.oldValue] : []),
  ].map(cleanOverrideValue).filter(hasText));
  if (!activeValue) return undefined;
  const evidence = textOf(item.evidence);
  return {
    id: textOf(item.id) || `override-${index + 1}`,
    key: inferOverrideKey(supersededValues[0] || '', activeValue, evidence || `${supersededValues.join(' ')} ${activeValue}`, item.key),
    activeValue,
    supersededValues,
    mandatory: item.mandatory !== false,
    source,
    ...(turnIndex === undefined ? (typeof item.turnIndex === 'number' ? { turnIndex: item.turnIndex } : {}) : { turnIndex }),
    ...(evidence ? { evidence } : {}),
  };
}

function mergeOverride(existing: LineageOverride | undefined, incoming: LineageOverride): LineageOverride {
  if (!existing) return incoming;
  const superseded: string[] = [];
  const push = (value: string) => {
    const clean = cleanOverrideValue(value);
    if (!clean || clean.toLowerCase() === incoming.activeValue.toLowerCase()) return;
    if (!superseded.some((item) => item.toLowerCase() === clean.toLowerCase())) superseded.push(clean);
  };
  for (const value of existing.supersededValues) push(value);
  if (existing.activeValue.toLowerCase() !== incoming.activeValue.toLowerCase()) push(existing.activeValue);
  for (const value of incoming.supersededValues) push(value);
  return {
    ...incoming,
    supersededValues: superseded,
    turnIndex: Math.max(existing.turnIndex ?? -1, incoming.turnIndex ?? -1) >= 0
      ? Math.max(existing.turnIndex ?? -1, incoming.turnIndex ?? -1)
      : incoming.turnIndex,
  };
}

function upsertOverride(map: Map<string, LineageOverride>, override: LineageOverride): void {
  map.set(override.key, mergeOverride(map.get(override.key), override));
}

function userTurnText(turn: LineageTurnInput): string {
  if ((turn.role || '').toLowerCase() === 'assistant') return '';
  return [turn.question, turn.user, turn.text, turn.content, turn.prompt].map(textOf).filter(Boolean).join('\n');
}

function citationIdentity(citation: LineageCitation): string {
  return normalizeText(citation.attribution || citation.url || citation.title || citation.text || citation.id);
}

function displayCitation(citation: LineageCitation): string {
  return citation.attribution || citation.url || citation.title || truncate(citation.text || citation.id, 100);
}

export function extractLineageSpec(input: LineageExtractionInput = {}): SemanticLineageSpec {
  const constraints: LineageConstraint[] = [];
  const constraintSeen = new Set<string>();
  const addConstraint = (constraint: LineageConstraint | undefined) => {
    if (!constraint) return;
    const fingerprint = normalizeText(constraint.text);
    if (!fingerprint || constraintSeen.has(fingerprint)) return;
    constraintSeen.add(fingerprint);
    constraints.push(constraint);
  };

  let constraintIndex = 0;
  for (const item of input.activeConstraints || []) addConstraint(normalizeConstraint(item, constraintIndex++, 'active'));
  for (const item of input.constraints || []) addConstraint(normalizeConstraint(item, constraintIndex++, 'explicit'));
  for (const item of input.mandatoryConstraints || []) addConstraint(normalizeConstraint(item, constraintIndex++, 'explicit', undefined, true));

  const turns = [...(input.turns || []), ...(input.history || [])];
  turns.forEach((turn, turnIndex) => {
    for (const item of turn.constraints || []) addConstraint(normalizeConstraint(item, constraintIndex++, 'turn', turnIndex));
  });

  const overrideMap = new Map<string, LineageOverride>();
  let overrideIndex = 0;
  turns.forEach((turn, turnIndex) => {
    for (const item of turn.overrides || []) {
      const override = normalizeOverrideInput(item, overrideIndex++, 'turn', turnIndex);
      if (override) upsertOverride(overrideMap, override);
    }
    const userText = userTurnText(turn);
    for (const parsed of parseOverrideStatements(userText)) {
      const override = normalizeOverrideInput({
        key: parsed.key,
        activeValue: parsed.activeValue,
        supersededValue: parsed.supersededValue,
        evidence: parsed.evidence,
        turnIndex,
      }, overrideIndex++, 'turn', turnIndex);
      if (override) upsertOverride(overrideMap, override);
    }
  });
  for (const item of input.overrides || []) {
    const override = normalizeOverrideInput(item, overrideIndex++, 'explicit');
    if (override) upsertOverride(overrideMap, override);
  }

  const citations: LineageCitation[] = [];
  const citationSeen = new Set<string>();
  let citationIndex = 0;
  for (const item of [
    ...(input.citations || []),
    ...(input.groundingCitations || []),
    ...(input.retrievedCitations || []),
  ]) {
    const citation = normalizeCitation(item, citationIndex++);
    if (!citation) continue;
    const identity = citationIdentity(citation);
    if (!identity || citationSeen.has(identity)) continue;
    citationSeen.add(identity);
    citations.push(citation);
  }

  return {
    constraints,
    overrides: [...overrideMap.values()],
    citations,
  };
}

function normalizeReference(ref: string): string {
  return ref.toLowerCase().replace(/\\/g, '/').replace(/\s+/g, ' ').trim();
}

function citationPresent(text: string, citation: LineageCitation): boolean {
  if (!hasText(text)) return false;
  const normalizedText = normalizeReference(text);
  const exactCandidates = [citation.attribution, citation.url].filter(hasText);
  for (const candidate of exactCandidates) {
    const normalizedCandidate = normalizeReference(candidate);
    if (normalizedCandidate && normalizedText.includes(normalizedCandidate)) return true;
  }

  if (citation.url) {
    try {
      const parsed = new URL(citation.url);
      const hostPath = normalizeReference(parsed.host + parsed.pathname.replace(/\/$/, ''));
      if (parsed.pathname !== '/' && hostPath && normalizedText.includes(hostPath)) return true;
      if (parsed.pathname === '/' && normalizedText.includes(parsed.host.toLowerCase())) return true;
    } catch {
      if (normalizedText.includes(normalizeReference(citation.url))) return true;
    }
  }

  const title = citation.title || citation.text || '';
  if (title) {
    if (phrasePresent(text, title)) return true;
    const tokens = contentTokens(title).slice(0, 12);
    if (tokens.length) {
      const coverage = tokenCoverage(text, tokens);
      if (!coverage.numericMissing.length && coverage.ratio >= (tokens.length <= 2 ? 1 : 0.75)) return true;
    }
  }
  return false;
}

function boundedAliasPattern(alias: string): RegExp {
  if (/[가-힣]/.test(alias) && alias.length >= 2) {
    return new RegExp(`(?<![\\p{L}\\p{N}])${escapeRegExp(alias)}${KO_TRAILING_PARTICLES}?(?![\\p{L}\\p{N}])`, 'giu');
  }
  return new RegExp(`(?<![\\p{L}\\p{N}])${escapeRegExp(alias)}(?![\\p{L}\\p{N}])`, 'giu');
}

function occurrenceWindows(text: string, value: string, key: string, radius = 110): string[] {
  const windows: string[] = [];
  const occupied = new Set<number>();
  for (const alias of aliasesForValue(value, key)) {
    let pattern: RegExp;
    try {
      pattern = boundedAliasPattern(alias);
    } catch {
      pattern = new RegExp(escapeRegExp(alias), 'gi');
    }
    let match: RegExpExecArray | null;
    while ((match = pattern.exec(text)) && windows.length < 20) {
      const index = match.index;
      if (!occupied.has(index)) {
        occupied.add(index);
        windows.push(text.slice(Math.max(0, index - radius), Math.min(text.length, index + alias.length + radius)));
      }
      if (match[0] === '') pattern.lastIndex += 1;
    }
  }
  return windows;
}

function firstIndexOfAny(text: string, value: string, key: string): number {
  const lower = text.toLowerCase();
  const positions = aliasesForValue(value, key)
    .map((alias) => lower.indexOf(alias.toLowerCase()))
    .filter((index) => index >= 0);
  return positions.length ? Math.min(...positions) : -1;
}

function benignSupersededMention(window: string, supersededValue: string, activeValue: string, key: string): boolean {
  const lower = window.toLowerCase();
  const oldIndex = firstIndexOfAny(window, supersededValue, key);
  const activeIndex = firstIndexOfAny(window, activeValue, key);
  if (oldIndex < 0) return true;

  const insteadIndex = lower.search(/(?:instead\s+of|rather\s+than)/i);
  if (insteadIndex >= 0 && activeIndex >= 0) {
    if (activeIndex < insteadIndex && oldIndex > insteadIndex) return true;
    if (oldIndex < insteadIndex && activeIndex > insteadIndex) return false;
  }

  const arrowIndex = lower.search(/(?:->|→|⇒)/);
  if (arrowIndex >= 0 && activeIndex >= 0) {
    return oldIndex < arrowIndex && activeIndex > arrowIndex;
  }

  const prefix = window.slice(0, oldIndex);
  const suffix = window.slice(oldIndex + supersededValue.length, Math.min(window.length, oldIndex + supersededValue.length + 40));
  if (/(?:do\s+not|don't|must\s+not|never|avoid|not\s+use|no\s+longer(?:\s+use)?)\b[^.!?\n]{0,60}$/i.test(prefix)) return true;
  if (/(?:previous(?:ly)?|formerly|old|was|were|superseded|deprecated|replaced|migrated|changed|switched)\b[^.!?\n]{0,60}$/i.test(prefix)) return true;
  if (/^\s*(?:\([^)]{0,40}\)\s*)?(?:이|가)?\s*(?:아닌|아니라|대신(?:에)?|말고|(?:을|를)?\s*사용하지\s*않고|(?:은|는)?\s*배제하고)/u.test(suffix) && activeIndex > oldIndex) {
    return true;
  }

  if (activeIndex >= 0) {
    const fromTo = /(?:from|migrated\s+from|changed\s+from|switched\s+from)\b[\s\S]{0,80}\b(?:to|into)\b/i.test(window);
    if (fromTo && oldIndex < activeIndex) return true;
    if (/(?:replaced\s+(?:by|with)|superseded\s+by|overridden\s+by)\b/i.test(window) && oldIndex < activeIndex) return true;
  }
  return false;
}

function detectRevertedOverrides(answer: string, override: LineageOverride): RevertedOverrideViolation[] {
  const violations: RevertedOverrideViolation[] = [];
  for (const supersededValue of override.supersededValues) {
    if (!valuePresent(answer, supersededValue, override.key)) continue;
    const windows = occurrenceWindows(answer, supersededValue, override.key);
    const offending = windows.find((window) => !benignSupersededMention(window, supersededValue, override.activeValue, override.key));
    if (offending) {
      violations.push({
        key: override.key,
        activeValue: override.activeValue,
        supersededValue,
        evidence: truncate(offending, 180),
      });
    }
  }
  return violations;
}

function buildCorrectiveInstruction(
  surface: 'prompt' | 'answer',
  missingConstraints: string[],
  revertedOverrides: RevertedOverrideViolation[],
  missingCitations: string[],
  maxChars: number,
): string | null {
  const parts: string[] = [];
  if (missingConstraints.length) {
    parts.push(`Preserve the active constraint lineage in the ${surface}: ${missingConstraints.map((item) => truncate(item, 120)).join(' | ')}.`);
  }
  if (revertedOverrides.length) {
    const corrections = unique(revertedOverrides.map((item) => `${item.key} must use active value "${item.activeValue}" (not superseded "${item.supersededValue}")`));
    parts.push(`Remove reverted override values: ${corrections.join(' | ')}.`);
  }
  if (missingCitations.length) {
    parts.push(`Attribute the retrieved grounding citation(s): ${missingCitations.map((item) => truncate(item, 120)).join(' | ')}.`);
  }
  if (!parts.length) return null;
  const instruction = `${parts.join(' ')} Do not weaken safety, ownership, no-retry, secret, or citation requirements while correcting the ${surface}.`;
  return instruction.length <= maxChars ? instruction : instruction.slice(0, Math.max(0, maxChars - 1)) + '…';
}

function verifyInternal(text: string, spec: SemanticLineageSpec, options: VerificationOptions): LineageVerificationResult {
  const safeText = typeof text === 'string' ? text : '';
  const missingConstraints: string[] = [];
  const missingCitations: string[] = [];
  const revertedOverrides: RevertedOverrideViolation[] = [];
  let totalWeight = 0;
  let earnedWeight = 0;

  for (const constraint of spec.constraints) {
    const weight = constraint.mandatory ? 1 : 0.5;
    totalWeight += weight;
    if (constraintPresent(safeText, constraint, options.surface)) earnedWeight += weight;
    else missingConstraints.push(constraint.text);
  }

  for (const override of spec.overrides) {
    const weight = override.mandatory ? 1 : 0.5;
    totalWeight += weight;
    const semOverride = options.surface === 'answer'
      ? answerSatisfiesSemanticValue(safeText, override.activeValue, override.key)
      : { handled: false, ok: false };
    const overrideSatisfied = semOverride.handled
      ? semOverride.ok
      : valuePresent(safeText, override.activeValue, override.key);
    if (overrideSatisfied) earnedWeight += weight;
    else missingConstraints.push(`override:${override.key} active value "${override.activeValue}"`);
    if (options.detectRevertedOverrides) revertedOverrides.push(...detectRevertedOverrides(safeText, override));
  }

  for (const citation of spec.citations) {
    const weight = citation.required ? 1 : 0.5;
    totalWeight += weight;
    if (citationPresent(safeText, citation)) earnedWeight += weight;
    else missingCitations.push(displayCitation(citation));
  }

  const baseScore = totalWeight === 0 ? 100 : Math.round((earnedWeight / totalWeight) * 100);
  const score = Math.max(0, baseScore - revertedOverrides.length * 25);
  const uniqueMissingConstraints = unique(missingConstraints);
  const uniqueMissingCitations = unique(missingCitations);
  const uniqueReverted = unique(revertedOverrides.map((item) => JSON.stringify(item))).map((item) => JSON.parse(item) as RevertedOverrideViolation);
  const ok = uniqueMissingConstraints.length === 0 && uniqueMissingCitations.length === 0 && uniqueReverted.length === 0;
  return {
    ok,
    score,
    missingConstraints: uniqueMissingConstraints,
    revertedOverrides: uniqueReverted,
    missingCitations: uniqueMissingCitations,
    correctiveInstruction: buildCorrectiveInstruction(
      options.surface,
      uniqueMissingConstraints,
      uniqueReverted,
      uniqueMissingCitations,
      options.maxCorrectiveInstructionChars,
    ),
  };
}

export function verifyOutboundPrompt(prompt: string, spec: SemanticLineageSpec): LineageVerificationResult {
  return verifyInternal(prompt, spec, {
    surface: 'prompt',
    detectRevertedOverrides: false,
    maxCorrectiveInstructionChars: DEFAULT_CORRECTIVE_CHARS,
  });
}

export function verifyFinalAnswer(answer: string, spec: SemanticLineageSpec): LineageVerificationResult {
  return verifyInternal(answer, spec, {
    surface: 'answer',
    detectRevertedOverrides: true,
    maxCorrectiveInstructionChars: DEFAULT_CORRECTIVE_CHARS,
  });
}

export class SemanticLineageVerifier {
  private readonly maxCorrectiveInstructionChars: number;

  constructor(options: { maxCorrectiveInstructionChars?: number } = {}) {
    const maxChars = options.maxCorrectiveInstructionChars ?? DEFAULT_CORRECTIVE_CHARS;
    if (!Number.isFinite(maxChars) || maxChars < 80) throw new TypeError('max_corrective_instruction_chars_must_be_at_least_80');
    this.maxCorrectiveInstructionChars = Math.floor(maxChars);
  }

  extractLineageSpec(input: LineageExtractionInput = {}): SemanticLineageSpec {
    return extractLineageSpec(input);
  }

  verifyOutboundPrompt(prompt: string, spec: SemanticLineageSpec): LineageVerificationResult {
    return verifyInternal(prompt, spec, {
      surface: 'prompt',
      detectRevertedOverrides: false,
      maxCorrectiveInstructionChars: this.maxCorrectiveInstructionChars,
    });
  }

  verifyFinalAnswer(answer: string, spec: SemanticLineageSpec): LineageVerificationResult {
    return verifyInternal(answer, spec, {
      surface: 'answer',
      detectRevertedOverrides: true,
      maxCorrectiveInstructionChars: this.maxCorrectiveInstructionChars,
    });
  }
}
