import { Inject, Injectable, Optional } from '@nestjs/common';
import * as fs from 'fs';
import * as path from 'path';
import type { RbConfigService } from '../config/rb-config.service';
import { SecretGateService } from '../policy/secret-gate.service';
import { WebHit, WebSearchService } from './web-search.service';

export type GroundingSourceType = 'web' | 'rag' | 'graphrag' | 'local-docs';
export type GroundingSourceState = 'ok' | 'empty' | 'skipped' | 'unavailable' | 'error' | 'auth_or_rate_limited';
export type FetchLike = typeof fetch;
export type RagEndpointPath = '/api/rag/probe' | '/api/rag/query';

export interface GroundingSourceAttribution {
  type: GroundingSourceType;
  system: 'searxng' | 'abandonwareai-loopback' | 'workspace-docs';
  uri?: string;
  path?: string;
  detail?: string;
}

export interface GroundingItem {
  id: string;
  type: GroundingSourceType;
  title: string;
  snippet: string;
  score?: number;
  rank: number;
  source: GroundingSourceAttribution;
  attribution: string;
  metadata: Record<string, string | number | boolean | null>;
}

export interface GroundingSourceStatus {
  type: GroundingSourceType | 'rag-graphrag';
  system: GroundingSourceAttribution['system'];
  status: GroundingSourceState;
  reason?: string;
  itemCount: number;
  durationMs: number;
}

export interface GroundingBundle {
  schema: 'ecosystem-grounding.v1';
  query: string;
  sensitive: boolean;
  localOnly: boolean;
  metadataOnly: boolean;
  redactionHits: string[];
  items: GroundingItem[];
  sources: GroundingSourceStatus[];
  generatedAt: string;
}

export interface WebSearcherLike {
  search(query: string, count?: number): Promise<WebHit[]>;
}

export interface EcosystemGroundingOptions {
  localOnly?: boolean;
  sensitive?: boolean;
  metadataOnly?: boolean;
  maxItems?: number;
  webMaxResults?: number;
  includeWeb?: boolean;
  includeRag?: boolean;
  includeLocalDocs?: boolean;
  ragBaseUrl?: string;
  ragTimeoutMs?: number;
  ragEndpointPath?: RagEndpointPath;
  ragFastKgBm25?: boolean;
  timeoutMs?: number;
  fetchFn?: FetchLike;
  webSearch?: WebSearcherLike;
  workspaceRoot?: string;
  now?: () => Date;
}

interface QueryGate {
  redactedQuery: string;
  sensitive: boolean;
  localOnly: boolean;
  redactionHits: string[];
}

interface CollectedGrounding {
  status: GroundingSourceStatus;
  items: GroundingItem[];
  redactionHits: string[];
}

interface WorkspaceDoc {
  absPath: string;
  relPath: string;
  title: string;
  text: string;
  size: number;
  truncated: boolean;
}

export const ECOSYSTEM_GROUNDING_OPTIONS = 'ECOSYSTEM_GROUNDING_OPTIONS';

const DEFAULT_RAG_BASE_URL = 'http://127.0.0.1:18180';
const MAX_RAG_TIMEOUT_MS = 3_500;
const MAX_LOCAL_FILES = 200;
const MAX_LOCAL_DEPTH = 5;
const MAX_LOCAL_FILE_BYTES = 64 * 1024;
const MAX_LOCAL_TOTAL_BYTES = 1024 * 1024;
const LOCAL_TEXT_EXTENSIONS = new Set(['.md', '.markdown', '.txt', '.yaml', '.yml', '.json']);
const LOCAL_SKIP_DIRS = new Set(['.git', '.gradle', '.cache', 'node_modules', 'dist', 'build', 'target', 'var', 'runs', '__pycache__']);
const SECRETISH_PATH = /(^|[\\\/._-])(\.env[^\\\/]*|secrets?|tokens?|credentials?|pass(?:word|wd)?s?|api[-_]?keys?|auth\.json|keystores?|private[-_]?keys?|id_rsa|id_dsa|id_ecdsa|id_ed25519)([\\\/._-]|$)/i;
const STOP_WORDS = new Set([
  'a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'for', 'from', 'how', 'in', 'is', 'it', 'of', 'on', 'or', 'the', 'to', 'what', 'when', 'where', 'which', 'who', 'why', 'with',
  '은', '는', '이', '가', '을', '를', '에', '의', '와', '과', '로', '으로', '무엇', '왜', '어떻게', '어떤', '대해', 'about',
]);

const RB_CONFIG_FOR_GROUNDING = { cfg: { policy: {} } } as unknown as RbConfigService;

function clampInt(value: unknown, fallback: number, min: number, max: number): number {
  const n = typeof value === 'number' && Number.isFinite(value) ? Math.floor(value) : fallback;
  return Math.min(max, Math.max(min, n));
}

function normalizeSpace(value: unknown, maxLen: number): string {
  if (typeof value !== 'string') return '';
  return value.replace(/\s+/g, ' ').trim().slice(0, maxLen);
}

function unique(values: string[]): string[] {
  return [...new Set(values.filter(Boolean))];
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function safeHttpUrl(value: unknown): string | undefined {
  if (typeof value !== 'string' || !value.trim()) return undefined;
  try {
    const url = new URL(value.trim());
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.toString() : undefined;
  } catch { return undefined; }
}

function loopbackHttpOrigin(value: string): string | null {
  try {
    const url = new URL(value);
    const host = url.hostname.toLowerCase();
    const loopback = host === '127.0.0.1' || host === 'localhost' || host === '[::1]' || host === '::1';
    if (!loopback || url.protocol !== 'http:' || url.username || url.password) return null;
    return url.origin;
  } catch { return null; }
}

function status(type: GroundingSourceStatus['type'], system: GroundingSourceAttribution['system'],
                 state: GroundingSourceState, start: number, itemCount: number, reason?: string): GroundingSourceStatus {
  return { type, system, status: state, itemCount, durationMs: Date.now() - start, ...(reason ? { reason } : {}) };
}

function emptyCollected(type: GroundingSourceStatus['type'], system: GroundingSourceAttribution['system'],
                        state: GroundingSourceState, reason: string, start = Date.now()): CollectedGrounding {
  return { status: status(type, system, state, start, 0, reason), items: [], redactionHits: [] };
}

function selectedRagEndpointPath(opts: EcosystemGroundingOptions): RagEndpointPath {
  return opts.ragEndpointPath === '/api/rag/query' ? '/api/rag/query' : '/api/rag/probe';
}

function normalizeUriForDedupe(value: string | undefined): string {
  const text = normalizeSpace(value, 1_000);
  if (!text) return '';
  try {
    const url = new URL(text);
    url.hash = '';
    if ((url.protocol === 'http:' && url.port === '80') || (url.protocol === 'https:' && url.port === '443')) url.port = '';
    url.pathname = url.pathname.replace(/\/{2,}/g, '/').replace(/\/+$/g, '') || '/';
    return url.toString().replace(/\/+$/g, '').toLowerCase();
  } catch {
    return text.replace(/\\/g, '/').replace(/\/{2,}/g, '/').replace(/\/+$/g, '').toLowerCase();
  }
}

function normalizePathForDedupe(value: string | undefined): string {
  return normalizeSpace(value, 1_000)
    .replace(/\\/g, '/')
    .replace(/\/{2,}/g, '/')
    .replace(/^\.\//, '')
    .replace(/\/+$/g, '')
    .toLowerCase();
}

function groundingItemDedupeKey(item: GroundingItem): string {
  const uri = normalizeUriForDedupe(item.source.uri);
  if (uri) return `uri:${uri}`;
  const docPath = normalizePathForDedupe(item.source.path);
  if (docPath) return `path:${docPath}`;
  return `item:${item.type}:${item.id}`;
}

function dedupeAndInterleaveGroundingItems(items: GroundingItem[], maxItems: number): GroundingItem[] {
  const priority: GroundingSourceType[] = ['graphrag', 'rag', 'web', 'local-docs'];
  const buckets = new Map<GroundingSourceType, GroundingItem[]>(priority.map((type) => [type, []]));
  for (const item of items) buckets.get(item.type)?.push(item);

  const seen = new Set<string>();
  const uniqueBuckets = priority.map((type) => {
    const uniqueItems: GroundingItem[] = [];
    for (const item of buckets.get(type) || []) {
      const key = groundingItemDedupeKey(item);
      if (seen.has(key)) continue;
      seen.add(key);
      uniqueItems.push(item);
    }
    return uniqueItems;
  });

  const out: GroundingItem[] = [];
  for (let index = 0; out.length < maxItems; index++) {
    let added = false;
    for (const bucket of uniqueBuckets) {
      const item = bucket[index];
      if (!item) continue;
      out.push(item);
      added = true;
      if (out.length >= maxItems) break;
    }
    if (!added) break;
  }
  return out;
}

function debugPathValue(root: Record<string, unknown>, dottedPath: string): unknown {
  if (Object.prototype.hasOwnProperty.call(root, dottedPath)) return root[dottedPath];
  let current: unknown = root;
  for (const part of dottedPath.split('.')) {
    const record = asRecord(current);
    if (!record || !Object.prototype.hasOwnProperty.call(record, part)) return undefined;
    current = record[part];
  }
  return current;
}

function recordValue(value: unknown, key: string): unknown {
  const record = asRecord(value);
  return record && Object.prototype.hasOwnProperty.call(record, key) ? record[key] : undefined;
}

function firstDefined(...values: unknown[]): unknown {
  for (const value of values) if (value !== undefined) return value;
  return undefined;
}

function debugScalarAtPath(debug: Record<string, unknown>, key: string): unknown {
  const direct = debugPathValue(debug, key);
  if (direct !== undefined) return direct;
  if (key === 'stage.kg' || key === 'stage.bm25') {
    const stageName = key === 'stage.kg' ? 'kg' : 'bm25';
    return firstDefined(
      recordValue(debugPathValue(debug, 'rag.eval.stageCounts'), stageName),
      recordValue(debugPathValue(debug, 'stageCounts'), stageName),
    );
  }
  if (key === 'retrieval.kg.relationThumbnail.selectedCount') {
    return firstDefined(
      recordValue(debugPathValue(debug, 'rag.eval.kgAxis'), 'relationThumbnailSelectedCount'),
      recordValue(debugPathValue(debug, 'retrieval.kg.relationThumbnail'), 'selectedCount'),
    );
  }
  return undefined;
}

function countTerm(haystack: string, term: string): number {
  if (!haystack || !term) return 0;
  let count = 0;
  let at = 0;
  for (;;) {
    const hit = haystack.indexOf(term, at);
    if (hit < 0) return count;
    count++;
    at = hit + term.length;
  }
}

function queryTerms(query: string): string[] {
  const withoutRedactionMarkers = query.replace(/\[REDACTED:[A-Za-z0-9_:-]+\]/g, ' ');
  const words = withoutRedactionMarkers.toLowerCase().match(/[\p{L}\p{N}][\p{L}\p{N}_-]{1,}/gu) || [];
  return unique(words.map((word) => word.trim()).filter((word) => word.length >= 2 && !STOP_WORDS.has(word))).slice(0, 10);
}

function makeSnippet(text: string, terms: string[], maxLen: number): string {
  const compact = normalizeSpace(text, 20_000);
  if (!compact) return '';
  const lower = compact.toLowerCase();
  let first = -1;
  for (const term of terms) {
    const at = lower.indexOf(term);
    if (at >= 0 && (first < 0 || at < first)) first = at;
  }
  if (first < 0) first = 0;
  const start = Math.max(0, first - Math.floor(maxLen / 3));
  const end = Math.min(compact.length, start + maxLen);
  const prefix = start > 0 ? '…' : '';
  const suffix = end < compact.length ? '…' : '';
  return `${prefix}${compact.slice(start, end).trim()}${suffix}`;
}

function isInside(root: string, candidate: string): boolean {
  const rel = path.relative(root, candidate);
  return rel === '' || (rel !== '..' && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel));
}

function readBoundedUtf8(file: string, maxBytes: number): { text: string; truncated: boolean; binary: boolean } | null {
  let fd: number | null = null;
  try {
    fd = fs.openSync(file, 'r');
    const buffer = Buffer.alloc(maxBytes + 1);
    const bytes = fs.readSync(fd, buffer, 0, maxBytes + 1, 0);
    const used = buffer.subarray(0, Math.min(bytes, maxBytes));
    if (used.includes(0)) return { text: '', truncated: false, binary: true };
    return { text: used.toString('utf8'), truncated: bytes > maxBytes, binary: false };
  } catch { return null; }
  finally { if (fd !== null) { try { fs.closeSync(fd); } catch { /* ignore close failure */ } } }
}

function markdownTitle(text: string, fallback: string): string {
  const heading = /^ {0,3}#{1,3}\s+(.+?)\s*#*\s*$/m.exec(text);
  return normalizeSpace(heading?.[1] || fallback, 160);
}

/**
 * Bounded ecosystem grounding for Rule Breaker prompts.
 *
 * The service never sends the caller's raw query anywhere: SecretGate evaluates and redacts it once,
 * external web search is withheld for sensitive/local-only work, the AbandonWareAi probe is a single
 * loopback POST with redirects disabled, and workspace evidence is limited to safe documentation files.
 */
@Injectable()
export class EcosystemGroundingService {
  private readonly secretGate = new SecretGateService(RB_CONFIG_FOR_GROUNDING);

  constructor(
    @Optional() private readonly injectedWebSearch?: WebSearchService,
    @Optional() @Inject(ECOSYSTEM_GROUNDING_OPTIONS) private readonly defaults: EcosystemGroundingOptions = {},
  ) {}

  async gather(query: string, options: EcosystemGroundingOptions = {}): Promise<GroundingBundle> {
    const opts: EcosystemGroundingOptions = { ...this.defaults, ...options };
    const gate = this.gateQuery(query, opts);
    const metadataOnly = gate.sensitive || gate.localOnly || opts.metadataOnly === true;
    const maxItems = clampInt(opts.maxItems, 9, 1, 30);
    const generatedAt = (opts.now?.() || new Date()).toISOString();

    if (!gate.redactedQuery) {
      const sources = [
        emptyCollected('web', 'searxng', 'skipped', 'empty_query').status,
        emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'skipped', 'empty_query').status,
        emptyCollected('local-docs', 'workspace-docs', 'skipped', 'empty_query').status,
      ];
      return { schema: 'ecosystem-grounding.v1', query: '', sensitive: gate.sensitive, localOnly: gate.localOnly,
        metadataOnly, redactionHits: gate.redactionHits, items: [], sources, generatedAt };
    }

    const [web, rag, local] = await Promise.all([
      this.collectWeb(gate, opts).catch(() => emptyCollected('web', 'searxng', 'error', 'web_fail_soft')),
      this.collectLoopbackRag(gate, opts, metadataOnly).catch(() => emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'error', 'rag_fail_soft')),
      Promise.resolve().then(() => this.collectLocalDocs(gate, opts, metadataOnly)).catch(() => emptyCollected('local-docs', 'workspace-docs', 'error', 'local_docs_fail_soft')),
    ]);

    const collected = [web, rag, local];
    const flatItems = collected.flatMap((part) => part.items);
    const items = selectedRagEndpointPath(opts) === '/api/rag/query'
      ? dedupeAndInterleaveGroundingItems(flatItems, maxItems)
      : flatItems.slice(0, maxItems);
    const redactionHits = unique([...gate.redactionHits, ...collected.flatMap((part) => part.redactionHits)]);
    return {
      schema: 'ecosystem-grounding.v1',
      query: gate.redactedQuery,
      sensitive: gate.sensitive,
      localOnly: gate.localOnly,
      metadataOnly,
      redactionHits,
      items,
      sources: collected.map((part) => part.status),
      generatedAt,
    };
  }

  /** Compatibility alias for callers that use ground as the verb. */
  async ground(query: string, options: EcosystemGroundingOptions = {}): Promise<GroundingBundle> {
    return this.gather(query, options);
  }

  /** Compatibility alias for collection-style callers. */
  async collect(query: string, options: EcosystemGroundingOptions = {}): Promise<GroundingBundle> {
    return this.gather(query, options);
  }

  private gateQuery(query: string, opts: EcosystemGroundingOptions): QueryGate {
    const raw = typeof query === 'string' ? query : String(query ?? '');
    const direct = this.secretGate.redact(raw);
    const decision = this.secretGate.evaluate({
      id: 'ecosystem-grounding-query', goal: raw, mode: 'dry', source: 'api', createdAt: new Date(0).toISOString(),
    });
    const reasonHits = decision.reasons
      .filter((reason) => reason.startsWith('secret_values_detected:'))
      .flatMap((reason) => reason.slice('secret_values_detected:'.length).split(','));
    const preRedacted = [...raw.matchAll(/\[REDACTED:([A-Za-z0-9_:-]+)\]/g)].map((match) => match[1]);
    const sensitive = Boolean(opts.sensitive) || decision.sensitive;
    const localOnly = Boolean(opts.localOnly) || decision.localOnly || sensitive;
    return {
      redactedQuery: normalizeSpace(decision.redactedGoal || direct.text, 500),
      sensitive,
      localOnly,
      redactionHits: unique([...direct.hits, ...reasonHits, ...preRedacted]),
    };
  }

  private redactText(value: unknown, maxLen: number, hits: string[], prefix: string): string {
    const scan = this.secretGate.redact(typeof value === 'string' ? value : '');
    hits.push(...scan.hits.map((hit) => `${prefix}:${hit}`));
    return normalizeSpace(scan.text, maxLen);
  }

  private sanitizedRagQueryDebugMetadata(debugValue: unknown, redactionHits: string[]): Record<string, string | number | boolean | null> {
    const debug = asRecord(debugValue);
    const metadata: Record<string, string | number | boolean | null> = {};
    if (!debug) return metadata;
    const keys = ['stage.kg', 'stage.bm25', 'retrieval.kg.relationThumbnail.selectedCount'];
    for (const key of keys) {
      const value = debugScalarAtPath(debug, key);
      if (value === undefined) continue;
      if (value === null || typeof value === 'boolean') {
        metadata[key] = value;
        continue;
      }
      if (typeof value === 'number') {
        if (Number.isFinite(value)) metadata[key] = value;
        continue;
      }
      if (typeof value === 'string') {
        const scan = this.secretGate.redact(normalizeSpace(value, 240));
        redactionHits.push(...scan.hits.map((hit) => `rag-debug:${hit}`));
        metadata[key] = normalizeSpace(scan.text, 160);
      }
    }
    return metadata;
  }

  private async collectWeb(gate: QueryGate, opts: EcosystemGroundingOptions): Promise<CollectedGrounding> {
    const start = Date.now();
    if (opts.includeWeb === false) return emptyCollected('web', 'searxng', 'skipped', 'disabled', start);
    if (gate.sensitive || gate.localOnly) return emptyCollected('web', 'searxng', 'skipped', 'sensitive_or_local_only', start);
    const searcher = opts.webSearch || this.injectedWebSearch || new WebSearchService();
    const count = clampInt(opts.webMaxResults, 5, 1, 10);
    const redactionHits: string[] = [];
    let hits: WebHit[] = [];
    try { hits = await searcher.search(gate.redactedQuery, count); }
    catch { return { ...emptyCollected('web', 'searxng', 'error', 'web_search_failed', start), redactionHits }; }
    if (!Array.isArray(hits) || hits.length === 0) return { ...emptyCollected('web', 'searxng', 'empty', 'no_hits', start), redactionHits };

    const items: GroundingItem[] = [];
    for (const [index, hit] of hits.slice(0, count).entries()) {
      const urlScan = this.secretGate.redact(hit?.url || '');
      if (urlScan.hits.length) {
        redactionHits.push(...urlScan.hits.map((hitName) => `web-url:${hitName}`));
        continue;
      }
      const uri = safeHttpUrl(urlScan.text);
      if (!uri) continue;
      const title = this.redactText(hit?.title, 180, redactionHits, 'web-title') || uri;
      const snippet = this.redactText(hit?.snippet, 520, redactionHits, 'web-snippet');
      items.push({
        id: `web-${index + 1}`,
        type: 'web',
        title,
        snippet,
        rank: index + 1,
        source: { type: 'web', system: 'searxng', uri, detail: 'approved-engines' },
        attribution: `web:searxng:${uri}`,
        metadata: { enginePolicy: 'braveapi+wikipedia' },
      });
    }
    const state: GroundingSourceState = items.length ? 'ok' : 'empty';
    return { status: status('web', 'searxng', state, start, items.length, items.length ? undefined : 'no_safe_hits'), items, redactionHits };
  }

  private async collectLoopbackRag(gate: QueryGate, opts: EcosystemGroundingOptions, metadataOnly: boolean): Promise<CollectedGrounding> {
    const start = Date.now();
    if (opts.includeRag === false) return emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'skipped', 'disabled', start);
    const fetchFn = opts.fetchFn || (typeof fetch === 'function' ? fetch.bind(globalThis) : undefined);
    if (!fetchFn) return emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'unavailable', 'fetch_unavailable', start);
    const base = loopbackHttpOrigin(opts.ragBaseUrl || DEFAULT_RAG_BASE_URL);
    if (!base) return emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'skipped', 'non_loopback_base_url', start);

    const timeoutMs = clampInt(opts.ragTimeoutMs ?? opts.timeoutMs, MAX_RAG_TIMEOUT_MS, 1, MAX_RAG_TIMEOUT_MS);
    const endpointPath = selectedRagEndpointPath(opts);
    const requestBody = endpointPath === '/api/rag/query'
      ? {
          query: gate.redactedQuery,
          planId: '',
          useKg: true,
          useBm25: true,
          useWeb: false,
          useVector: false,
          enableQueryAnalysis: false,
          enableSelfAsk: false,
          topK: 6,
        }
      : { q: gate.redactedQuery };
    const init: RequestInit = {
      method: 'POST',
      headers: {
        accept: 'application/json',
        'content-type': 'application/json',
        'x-budget-ms': String(Math.max(timeoutMs, 3_500)),
      },
      body: JSON.stringify(requestBody),
      redirect: 'error',
      credentials: 'omit',
      signal: AbortSignal.timeout(timeoutMs),
    };
    const redactionHits: string[] = [];
    let response: Response;
    try { response = await fetchFn(`${base}${endpointPath}`, init); }
    catch { return { ...emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'unavailable', 'probe_unreachable_or_timeout', start), redactionHits }; }

    if (response.status === 401 || response.status === 403 || response.status === 429) {
      return { ...emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'auth_or_rate_limited', `http_${response.status}_no_retry`, start), redactionHits };
    }
    if (!response.ok) {
      return { ...emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'error', `http_${response.status}`, start), redactionHits };
    }

    let body: unknown;
    try { body = await response.json(); }
    catch { return { ...emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'error', 'invalid_json', start), redactionHits }; }
    const root = asRecord(body);
    const rows = Array.isArray(root?.results) ? root.results : [];
    if (!rows.length) return { ...emptyCollected('rag-graphrag', 'abandonwareai-loopback', 'empty', 'no_results', start), redactionHits };

    const planScan = this.secretGate.redact(normalizeSpace(root?.planApplied, 240));
    redactionHits.push(...planScan.hits.map((hit) => `rag-plan:${hit}`));
    const planApplied = normalizeSpace(planScan.text, 120);
    const items: GroundingItem[] = [];
    for (const [index, rowValue] of rows.slice(0, 8).entries()) {
      const row = asRecord(rowValue);
      if (!row) continue;
      const meta = asRecord(row.meta) || {};
      const sourceScan = this.secretGate.redact(normalizeSpace(row.source, 500));
      redactionHits.push(...sourceScan.hits.map((hit) => `rag-source:${hit}`));
      const ragSource = normalizeSpace(sourceScan.text, 240);
      const axisText = [ragSource, meta.axis, meta.channel, meta.stage, meta.source]
        .map((value) => normalizeSpace(value, 120)).join(' ').toLowerCase();
      const type: GroundingSourceType = /(?:^|\b)(kg|graph|graphrag|neo4j)(?:\b|$)/.test(axisText) ? 'graphrag' : 'rag';
      const idScan = this.secretGate.redact(normalizeSpace(row.id, 240));
      redactionHits.push(...idScan.hits.map((hit) => `${type}-id:${hit}`));
      const rawId = normalizeSpace(idScan.text, 120);
      const title = this.redactText(row.title, 180, redactionHits, `${type}-title`) ||
        this.redactText(ragSource, 180, redactionHits, `${type}-source`) || `${type}-${index + 1}`;
      const fullSnippet = this.redactText(row.snippet, 520, redactionHits, `${type}-snippet`);
      const snippet = metadataOnly ? '' : fullSnippet;
      const score = typeof row.score === 'number' && Number.isFinite(row.score) ? row.score : undefined;
      const rank = typeof row.rank === 'number' && Number.isFinite(row.rank) ? Math.max(1, Math.floor(row.rank)) : index + 1;
      const uri = safeHttpUrl(ragSource);
      const attributionTarget = uri || ragSource || rawId || `result-${index + 1}`;
      items.push({
        id: `${type}-${rawId || index + 1}`,
        type,
        title,
        snippet,
        ...(score === undefined ? {} : { score }),
        rank,
        source: {
          type,
          system: 'abandonwareai-loopback',
          ...(uri ? { uri } : {}),
          detail: ragSource ? ragSource.slice(0, 240) : 'api/rag/probe',
        },
        attribution: `${type}:abandonwareai-loopback:${attributionTarget}`,
        metadata: {
          probe: 'api/rag/probe',
          ragSource: ragSource || null,
          planApplied: planApplied || null,
          metadataOnly,
        },
      });
    }
    const state: GroundingSourceState = items.length ? 'ok' : 'empty';
    return { status: status('rag-graphrag', 'abandonwareai-loopback', state, start, items.length, items.length ? undefined : 'no_safe_results'), items, redactionHits };
  }

  private collectLocalDocs(gate: QueryGate, opts: EcosystemGroundingOptions, metadataOnly: boolean): CollectedGrounding {
    const start = Date.now();
    if (opts.includeLocalDocs === false) return emptyCollected('local-docs', 'workspace-docs', 'skipped', 'disabled', start);
    const root = this.resolveWorkspaceRoot(opts.workspaceRoot);
    if (!root) return emptyCollected('local-docs', 'workspace-docs', 'unavailable', 'workspace_docs_root_not_found', start);
    const terms = queryTerms(gate.redactedQuery);
    if (!terms.length) return emptyCollected('local-docs', 'workspace-docs', 'empty', 'no_query_terms', start);

    const docs = this.loadWorkspaceIndex(root);
    if (!docs.length) return emptyCollected('local-docs', 'workspace-docs', 'empty', 'no_safe_docs', start);
    const redactionHits: string[] = [];
    const ranked = docs.map((doc) => {
      const titleText = `${doc.title} ${doc.relPath}`.toLowerCase();
      const bodyText = doc.text.toLowerCase();
      let score = 0;
      for (const term of terms) score += countTerm(titleText, term) * 4 + countTerm(bodyText, term);
      return { doc, score };
    }).filter((row) => row.score > 0)
      .sort((a, b) => b.score - a.score || a.doc.relPath.localeCompare(b.doc.relPath))
      .slice(0, 5);

    const items: GroundingItem[] = ranked.map(({ doc, score }, index) => {
      const title = this.redactText(doc.title, 180, redactionHits, 'local-title') || path.basename(doc.relPath);
      const fullSnippet = this.redactText(makeSnippet(doc.text, terms, 420), 480, redactionHits, 'local-snippet');
      const relPath = doc.relPath.split(path.sep).join('/');
      return {
        id: `local-docs-${index + 1}`,
        type: 'local-docs' as const,
        title,
        snippet: metadataOnly ? '' : fullSnippet,
        score,
        rank: index + 1,
        source: { type: 'local-docs' as const, system: 'workspace-docs' as const, path: relPath, detail: metadataOnly ? 'metadata-only' : 'bounded-docs-index' },
        attribution: `local-docs:workspace:${relPath}`,
        metadata: { path: relPath, size: doc.size, truncated: doc.truncated, metadataOnly },
      };
    });
    const state: GroundingSourceState = items.length ? 'ok' : 'empty';
    return { status: status('local-docs', 'workspace-docs', state, start, items.length, items.length ? undefined : 'no_matching_docs'), items, redactionHits };
  }

  private resolveWorkspaceRoot(explicit?: string): string | null {
    const candidates: string[] = [];
    if (explicit) candidates.push(explicit);
    if (process.env.RB_WORKSPACE_ROOT) candidates.push(process.env.RB_WORKSPACE_ROOT);
    const cwd = process.cwd();
    const parent = path.resolve(cwd, '..');
    if (path.basename(cwd).toLowerCase() === 'rule-breaker') candidates.push(parent, cwd, path.resolve(cwd, '..', '..'));
    else candidates.push(cwd, parent, path.resolve(cwd, '..', '..'));
    for (const candidate of candidates) {
      try {
        const resolved = path.resolve(candidate);
        if (!fs.existsSync(resolved) || !fs.statSync(resolved).isDirectory()) continue;
        const real = fs.realpathSync(resolved);
        if (this.docsRoot(real)) return real;
      } catch { /* try the next candidate */ }
    }
    return null;
  }

  private docsRoot(workspaceRoot: string): string | null {
    const base = path.basename(workspaceRoot).toLowerCase();
    if ((base === 'docs' || base === 'kb') && fs.statSync(workspaceRoot).isDirectory()) return workspaceRoot;
    const docs = path.join(workspaceRoot, 'docs');
    try { if (fs.existsSync(docs) && fs.statSync(docs).isDirectory()) return fs.realpathSync(docs); } catch { /* ignore */ }
    return null;
  }

  private loadWorkspaceIndex(workspaceRoot: string): WorkspaceDoc[] {
    const docsRoot = this.docsRoot(workspaceRoot);
    if (!docsRoot || !isInside(workspaceRoot, docsRoot)) return [];
    const out: WorkspaceDoc[] = [];
    let indexedBytes = 0;
    const entryPriority = (entry: fs.Dirent): number => {
      if (entry.isDirectory() && entry.name.toLowerCase() === 'kb') return 0;
      if (entry.isFile()) return 1;
      if (entry.isDirectory()) return 2;
      return 3;
    };
    const walk = (dir: string, depth: number): void => {
      if (depth > MAX_LOCAL_DEPTH || out.length >= MAX_LOCAL_FILES || indexedBytes >= MAX_LOCAL_TOTAL_BYTES) return;
      let entries: fs.Dirent[] = [];
      try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
      entries.sort((a, b) => entryPriority(a) - entryPriority(b) || a.name.localeCompare(b.name));
      for (const entry of entries) {
        if (out.length >= MAX_LOCAL_FILES || indexedBytes >= MAX_LOCAL_TOTAL_BYTES) return;
        const full = path.join(dir, entry.name);
        const rel = path.relative(docsRoot, full);
        if (!rel || SECRETISH_PATH.test(rel)) continue;
        if (entry.isDirectory()) {
          if (!LOCAL_SKIP_DIRS.has(entry.name.toLowerCase())) walk(full, depth + 1);
          continue;
        }
        if (!entry.isFile()) continue;
        const ext = path.extname(entry.name).toLowerCase();
        if (!LOCAL_TEXT_EXTENSIONS.has(ext)) continue;
        try {
          const stat = fs.lstatSync(full);
          if (!stat.isFile() || stat.size <= 0 || stat.size > 2 * 1024 * 1024) continue;
          const bounded = readBoundedUtf8(full, MAX_LOCAL_FILE_BYTES);
          if (!bounded || bounded.binary || !bounded.text.trim()) continue;
          if (this.secretGate.redact(bounded.text).hits.length) continue;
          out.push({
            absPath: full,
            relPath: rel,
            title: markdownTitle(bounded.text, entry.name),
            text: bounded.text,
            size: stat.size,
            truncated: bounded.truncated,
          });
          indexedBytes += Math.min(stat.size, MAX_LOCAL_FILE_BYTES);
        } catch { /* unreadable files are fail-soft empty */ }
      }
    };
    walk(docsRoot, 0);
    return out;
  }
}
