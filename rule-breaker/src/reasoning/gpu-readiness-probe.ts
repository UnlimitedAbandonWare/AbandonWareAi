export const GPU_READINESS_PROBE_TIMEOUT_MS = 120;
export const GPU_READINESS_PROBE_TTL_MS = 500;
export const LOCAL_OLLAMA_POSITIVE_URL = 'http://127.0.0.1:11437';
export const LOCAL_OLLAMA_NEUTRAL_URL = 'http://127.0.0.1:11438';
export const DEFAULT_LOCAL_OLLAMA_ENDPOINTS = [
  LOCAL_OLLAMA_POSITIVE_URL,
  LOCAL_OLLAMA_NEUTRAL_URL,
] as const;

export type LocalGpuReadinessState = 'warm_ready' | 'cold_unloaded' | 'busy_inflight' | 'vram_constrained' | 'unreachable';
export type GpuReadinessState = LocalGpuReadinessState;
export type OllamaGpuReadinessState = LocalGpuReadinessState;

export interface GpuProbeRequestInit {
  signal: AbortSignal;
  redirect: 'error';
}

export interface GpuProbeResponse {
  ok: boolean;
  status: number;
  json(): Promise<unknown>;
}

export type GpuProbeFetchFn = (url: string, init: GpuProbeRequestInit) => Promise<GpuProbeResponse>;
export type GpuProbeClock = (() => number) | { now(): number };

export interface LocalGpuReadinessProbeOptions {
  fetchFn?: GpuProbeFetchFn;
  clock?: GpuProbeClock;
  timeoutMs?: number;
  ttlMs?: number;
  endpoints?: readonly string[];
}

export interface OllamaResidentGpuModel {
  name: string;
  sizeBytes?: number;
  sizeVramBytes?: number;
  contextLength?: number;
  vramConstrained: boolean;
}

export interface LocalGpuReadinessProbeResult {
  schemaVersion: 'rb.local-gpu-readiness.v1';
  state: LocalGpuReadinessState;
  baseUrl: string;
  endpoint: '/api/ps';
  url: string;
  latencyMs: number;
  probedAtMs: number;
  fromCache: boolean;
  status?: number;
  reason?: string;
  models: OllamaResidentGpuModel[];
  residentModelCount: number;
  residentCtx?: number;
  inFlight: number;
  vramConstrained: boolean;
  totalSizeBytes: number;
  totalSizeVramBytes: number;
}

export type GpuReadinessProbeResult = LocalGpuReadinessProbeResult;
export type OllamaGpuReadinessProbeResult = LocalGpuReadinessProbeResult;

interface NormalizedLoopbackBaseUrl {
  baseUrl: string;
  cacheKey: string;
  port: string;
}

interface CacheEntry {
  promise: Promise<LocalGpuReadinessProbeResult>;
  startedAtMs: number;
  completedAtMs?: number;
}

const IN_FLIGHT_KEYS = [
  'inFlight', 'inflight', 'in_flight',
  'running', 'runningRequests', 'running_requests',
  'processing', 'processingRequests', 'processing_requests',
  'pending', 'pendingRequests', 'pending_requests',
  'queued', 'queuedRequests', 'queued_requests',
  'queueLength', 'queue_length',
] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function finiteNumber(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

function nonNegativeNumber(value: unknown): number | undefined {
  const numberValue = finiteNumber(value);
  return numberValue !== undefined && numberValue >= 0 ? numberValue : undefined;
}

function positiveInteger(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : undefined;
}

function truthyFlag(value: unknown): boolean {
  return value === true || (typeof value === 'number' && Number.isFinite(value) && value > 0);
}

function loopbackHostname(hostname: string): boolean {
  const normalized = hostname.trim().toLowerCase().replace(/^\[/, '').replace(/\]$/, '').replace(/\.$/, '');
  if (normalized === 'localhost' || normalized === '::1') return true;
  const parts = normalized.split('.');
  return parts.length === 4 && parts[0] === '127' && parts.every((part) => {
    if (!/^\d{1,3}$/.test(part)) return false;
    const value = Number(part);
    return value >= 0 && value <= 255;
  });
}

function normalizeLoopbackBaseUrl(value: string): NormalizedLoopbackBaseUrl | { error: string } {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return { error: 'invalid_url' };
  }
  if (url.protocol !== 'http:') return { error: 'loopback_only' };
  if (url.username || url.password) return { error: 'loopback_only' };
  if (!loopbackHostname(url.hostname)) return { error: 'loopback_only' };
  if (url.pathname !== '/' || url.search || url.hash) return { error: 'invalid_url' };
  const port = url.port || '80';
  return {
    baseUrl: url.origin,
    cacheKey: `loopback:${port}:/api/ps`,
    port,
  };
}

function positiveCount(value: unknown): number {
  if (value === true) return 1;
  const numberValue = finiteNumber(value);
  return numberValue !== undefined && numberValue > 0 ? numberValue : 0;
}

function inFlightCount(record: Record<string, unknown>): number {
  let count = 0;
  for (const key of IN_FLIGHT_KEYS) count = Math.max(count, positiveCount(record[key]));
  for (const nestedKey of ['runtime', 'scheduler', 'stats', 'status'] as const) {
    const nested = record[nestedKey];
    if (isRecord(nested)) {
      for (const key of IN_FLIGHT_KEYS) count = Math.max(count, positiveCount(nested[key]));
    }
  }
  return count;
}

function extractInFlight(body: Record<string, unknown>, rawModels: unknown[]): number {
  let count = inFlightCount(body);
  for (const model of rawModels) {
    if (isRecord(model)) count = Math.max(count, inFlightCount(model));
  }
  return count;
}

function explicitVramConstrained(record: Record<string, unknown>): boolean {
  if (truthyFlag(record.vramConstrained) || truthyFlag(record.vram_constrained) ||
      truthyFlag(record.vramHeadroomBlocked) || truthyFlag(record.vram_headroom_blocked)) return true;
  const headroomMiB = finiteNumber(record.vramHeadroomMiB ?? record.vram_headroom_mib ??
    record.freeVramMiB ?? record.free_vram_mib);
  return headroomMiB !== undefined && headroomMiB <= 0;
}

function normalizeResidentModel(value: unknown): OllamaResidentGpuModel | undefined {
  if (!isRecord(value)) return undefined;
  const rawName = value.name ?? value.model;
  const name = typeof rawName === 'string' && rawName.trim() ? rawName : '(unknown)';
  const sizeBytes = nonNegativeNumber(value.size);
  const sizeVramBytes = nonNegativeNumber(value.size_vram ?? value.sizeVram);
  const contextLength = positiveInteger(value.context_length ?? value.contextLength);
  const zeroVram = sizeVramBytes !== undefined && sizeVramBytes <= 0 && (sizeBytes === undefined || sizeBytes > 0);
  const partialVram = sizeBytes !== undefined && sizeVramBytes !== undefined && sizeVramBytes < sizeBytes;
  return {
    name,
    ...(sizeBytes !== undefined ? { sizeBytes } : {}),
    ...(sizeVramBytes !== undefined ? { sizeVramBytes } : {}),
    ...(contextLength !== undefined ? { contextLength } : {}),
    vramConstrained: explicitVramConstrained(value) || zeroVram || partialVram,
  };
}

function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return String(error);
}

function abortLike(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false;
  const name = (error as { name?: unknown }).name;
  return name === 'AbortError' || name === 'TimeoutError';
}

function ollamaPort(baseUrl: string): string | undefined {
  try {
    return new URL(baseUrl).port || '80';
  } catch {
    return undefined;
  }
}

export function resolveSafeOllamaCtx(baseUrl: string, requestedCtx: number, residentCtx?: number): number {
  if (!Number.isInteger(requestedCtx) || requestedCtx <= 0) throw new RangeError('invalid_requested_ctx');
  const port = ollamaPort(baseUrl);
  const endpointCap = port === undefined || port === '11438' ? 8192 : 32768;
  const requestedCap = Math.min(requestedCtx, endpointCap);
  const residentCap = positiveInteger(residentCtx);
  return residentCap === undefined ? requestedCap : Math.min(requestedCap, residentCap);
}

export class LocalGpuReadinessProbe {
  private readonly fetchFn: GpuProbeFetchFn;
  private readonly clock: () => number;
  readonly timeoutMs: number;
  readonly ttlMs: number;
  private readonly endpoints: readonly string[];
  private readonly cache = new Map<string, CacheEntry>();

  constructor(options: LocalGpuReadinessProbeOptions = {}) {
    this.fetchFn = options.fetchFn ?? (async (url, init) => fetch(url, init));
    const clock = options.clock;
    this.clock = typeof clock === 'function' ? clock : clock && typeof clock.now === 'function' ? () => clock.now() : () => Date.now();
    const timeoutMs = options.timeoutMs ?? GPU_READINESS_PROBE_TIMEOUT_MS;
    const boundedTimeoutMs = Number.isFinite(timeoutMs) ? Math.floor(timeoutMs) : GPU_READINESS_PROBE_TIMEOUT_MS;
    this.timeoutMs = Math.max(1, Math.min(GPU_READINESS_PROBE_TIMEOUT_MS, boundedTimeoutMs));
    const ttlMs = options.ttlMs ?? GPU_READINESS_PROBE_TTL_MS;
    this.ttlMs = Math.max(0, Math.floor(Number.isFinite(ttlMs) ? ttlMs : GPU_READINESS_PROBE_TTL_MS));
    this.endpoints = options.endpoints ?? DEFAULT_LOCAL_OLLAMA_ENDPOINTS;
  }

  async probe(baseUrl: string): Promise<LocalGpuReadinessProbeResult> {
    return this.probeEndpoint(baseUrl);
  }

  async probeEndpoint(baseUrl: string, endpoint: '/api/ps' = '/api/ps'): Promise<LocalGpuReadinessProbeResult> {
    const startedAtMs = this.now();
    if (endpoint !== '/api/ps') {
      return this.failureResult(baseUrl, endpoint as '/api/ps', baseUrl, 'unsupported_endpoint', startedAtMs);
    }
    const normalized = normalizeLoopbackBaseUrl(baseUrl);
    if ('error' in normalized) {
      return this.failureResult(baseUrl, endpoint, baseUrl, normalized.error, startedAtMs);
    }
    const key = normalized.cacheKey;
    const existing = this.cache.get(key);
    if (existing) {
      const ageMs = existing.completedAtMs === undefined ? 0 : startedAtMs - existing.completedAtMs;
      const fresh = existing.completedAtMs === undefined || (ageMs >= 0 && ageMs < this.ttlMs);
      if (fresh) {
        return existing.promise.then((result) => ({ ...result, fromCache: true }));
      }
      this.cache.delete(key);
    }

    let entry!: CacheEntry;
    const promise = this.performProbe(normalized.baseUrl, endpoint, startedAtMs).then((result) => {
      entry.completedAtMs = this.now();
      return result;
    });
    entry = { promise, startedAtMs };
    this.cache.set(key, entry);
    return promise.then((result) => ({ ...result, fromCache: false }));
  }

  async probeAll(baseUrls?: readonly string[]): Promise<LocalGpuReadinessProbeResult[]> {
    return Promise.all((baseUrls ?? this.endpoints).map((baseUrl) => this.probeEndpoint(baseUrl)));
  }

  clearCache(): void {
    this.cache.clear();
  }

  private now(): number {
    const value = this.clock();
    return Number.isFinite(value) ? value : Date.now();
  }

  private failureResult(
    baseUrl: string,
    endpoint: '/api/ps',
    url: string,
    reason: string,
    probedAtMs: number,
    status?: number,
    state: LocalGpuReadinessState = 'unreachable',
  ): LocalGpuReadinessProbeResult {
    return {
      schemaVersion: 'rb.local-gpu-readiness.v1',
      state,
      baseUrl,
      endpoint,
      url,
      latencyMs: 0,
      probedAtMs,
      fromCache: false,
      ...(status !== undefined ? { status } : {}),
      reason,
      models: [],
      residentModelCount: 0,
      inFlight: 0,
      vramConstrained: false,
      totalSizeBytes: 0,
      totalSizeVramBytes: 0,
    };
  }

  private async performProbe(baseUrl: string, endpoint: '/api/ps', startedAtMs: number): Promise<LocalGpuReadinessProbeResult> {
    const url = baseUrl + endpoint;
    const controller = new AbortController();
    let timedOut = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const operation = (async () => {
      const response = await this.fetchFn(url, { signal: controller.signal, redirect: 'error' });
      if (!response.ok) return { response, body: undefined };
      let body: unknown;
      try {
        body = await response.json();
      } catch (error) {
        throw new Error('invalid_json', { cause: error });
      }
      return { response, body };
    })();
    const observed = operation.then(
      (value) => ({ kind: 'value' as const, value }),
      (error) => ({ kind: 'error' as const, error }),
    );
    const timeout = new Promise<{ kind: 'timeout' }>((resolve) => {
      timer = setTimeout(() => {
        timedOut = true;
        resolve({ kind: 'timeout' });
        controller.abort();
      }, this.timeoutMs);
    });
    let outcome: { kind: 'value'; value: { response: GpuProbeResponse; body: unknown } } |
      { kind: 'error'; error: unknown } | { kind: 'timeout' };
    try {
      outcome = await Promise.race([observed, timeout]);
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }

    const latencyMs = Math.max(0, this.now() - startedAtMs);
    if (outcome.kind === 'timeout' || (outcome.kind === 'error' && timedOut && abortLike(outcome.error))) {
      return {
        ...this.failureResult(baseUrl, endpoint, url, `probe_timeout_${this.timeoutMs}ms`, startedAtMs),
        latencyMs,
      };
    }
    if (outcome.kind === 'error') {
      const invalidJson = outcome.error instanceof Error && outcome.error.message === 'invalid_json';
      return {
        ...this.failureResult(baseUrl, endpoint, url, invalidJson ? 'invalid_json' : `probe_error:${errorMessage(outcome.error)}`, startedAtMs),
        latencyMs,
      };
    }

    const { response, body } = outcome.value;
    if (!response.ok) {
      const terminal = [401, 403, 429].includes(response.status);
      const state = response.status === 429 ? 'busy_inflight' : 'unreachable';
      const reason = terminal ? `ollama_no_retry:HTTP ${response.status}` : `http_${response.status}`;
      return {
        ...this.failureResult(baseUrl, endpoint, url, reason, startedAtMs, response.status, state),
        latencyMs,
      };
    }
    return this.classifyBody(baseUrl, endpoint, url, body, startedAtMs, latencyMs, response.status);
  }

  private classifyBody(
    baseUrl: string,
    endpoint: '/api/ps',
    url: string,
    body: unknown,
    probedAtMs: number,
    latencyMs: number,
    status: number,
  ): LocalGpuReadinessProbeResult {
    const invalid = (reason: string) => ({
      ...this.failureResult(baseUrl, endpoint, url, reason, probedAtMs, status),
      latencyMs,
    });
    if (!isRecord(body)) return invalid('invalid_response');
    if (Object.prototype.hasOwnProperty.call(body, 'error')) return invalid('ollama_error');
    if (!Array.isArray(body.models)) return invalid('invalid_response');

    const models: OllamaResidentGpuModel[] = [];
    for (const rawModel of body.models) {
      const model = normalizeResidentModel(rawModel);
      if (!model) return invalid('invalid_model');
      models.push(model);
    }

    const inFlight = extractInFlight(body, body.models);
    const vramConstrained = explicitVramConstrained(body) || models.some((model) => model.vramConstrained);
    const residentCtx = models.reduce<number | undefined>((maximum, model) => {
      if (model.contextLength === undefined) return maximum;
      return maximum === undefined ? model.contextLength : Math.max(maximum, model.contextLength);
    }, undefined);
    const state: LocalGpuReadinessState = inFlight > 0 ? 'busy_inflight'
      : vramConstrained ? 'vram_constrained'
      : models.length === 0 ? 'cold_unloaded'
      : 'warm_ready';
    return {
      schemaVersion: 'rb.local-gpu-readiness.v1',
      state,
      baseUrl,
      endpoint,
      url,
      latencyMs,
      probedAtMs,
      fromCache: false,
      status,
      models,
      residentModelCount: models.length,
      ...(residentCtx !== undefined ? { residentCtx } : {}),
      inFlight,
      vramConstrained,
      totalSizeBytes: models.reduce((total, model) => total + (model.sizeBytes ?? 0), 0),
      totalSizeVramBytes: models.reduce((total, model) => total + (model.sizeVramBytes ?? 0), 0),
    };
  }
}
