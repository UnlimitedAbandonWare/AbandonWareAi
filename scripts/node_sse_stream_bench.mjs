import http from "node:http";
import { performance } from "node:perf_hooks";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { relayToBackend } from "../frontend/src/lib/bff.js";

export const BENCH_SCHEMA = "demo1.node_sse_stream_bench.v1";

const DEFAULT_OPTIONS = Object.freeze({
  frames: 96,
  iterations: 3,
  interFrameMs: 2,
  chunkPieces: 3,
  timeoutMs: 10000
});

/**
 * Same frame-boundary rule as the main chat page: complete SSE frames end at
 * a blank line (`\n\n`); the tail remains buffered for the next network chunk.
 */
export function parseSseFrames(buffer) {
  const frames = String(buffer ?? "").split("\n\n");
  return { complete: frames.slice(0, -1), rest: frames.at(-1) || "" };
}

/**
 * Same payload rule as the main chat page: `data:` lines join with `\n`, and
 * a JSON payload is spread into the event with its own `type` taking precedence.
 */
export function eventFromFrame(frame) {
  let eventType = "message";
  const data = [];
  for (const line of String(frame ?? "").split("\n")) {
    if (line.startsWith("event:")) eventType = line.slice(6).trim() || eventType;
    if (line.startsWith("data:")) data.push(line.slice(5).trim());
  }
  const raw = data.join("\n");
  if (!raw) return { type: eventType, data: "" };
  try {
    const parsed = JSON.parse(raw);
    return { ...parsed, type: parsed.type || eventType };
  } catch {
    return { type: eventType, data: raw };
  }
}

function positiveInteger(value, fallback, name, minimum = 1) {
  if (value == null) return fallback;
  const number = Number(value);
  if (!Number.isInteger(number) || number < minimum) {
    throw new TypeError(`${name} must be an integer >= ${minimum}`);
  }
  return number;
}

function nonNegativeNumber(value, fallback, name) {
  if (value == null) return fallback;
  const number = Number(value);
  if (!Number.isFinite(number) || number < 0) throw new TypeError(`${name} must be a number >= 0`);
  return number;
}

export function normalizeBenchmarkOptions(options = {}) {
  return {
    frames: positiveInteger(options.frames, DEFAULT_OPTIONS.frames, "frames", 5),
    iterations: positiveInteger(options.iterations, DEFAULT_OPTIONS.iterations, "iterations", 1),
    interFrameMs: nonNegativeNumber(options.interFrameMs, DEFAULT_OPTIONS.interFrameMs, "interFrameMs"),
    chunkPieces: positiveInteger(options.chunkPieces, DEFAULT_OPTIONS.chunkPieces, "chunkPieces", 1),
    timeoutMs: positiveInteger(options.timeoutMs, DEFAULT_OPTIONS.timeoutMs, "timeoutMs", 1)
  };
}

function eventPayload(type, sequence) {
  if (type === "token") {
    return { type, data: `token-${sequence}`, seq: sequence };
  }
  if (type === "status") {
    return { type, data: "streaming", statusSignal: { code: "streaming" }, seq: sequence };
  }
  if (type === "evidence") {
    return {
      type,
      evidence: [{ id: `bench-evidence-${sequence}`, title: "local mock evidence", score: 0.99 }],
      seq: sequence
    };
  }
  return {
    type: "trace",
    id: `bench-trace-${sequence}`,
    data: `trace frame ${sequence}`,
    seq: sequence
  };
}

/** Builds deterministic token/status/evidence/trace frames plus one final frame. */
export function buildSseEvents(frameCount) {
  const count = positiveInteger(frameCount, DEFAULT_OPTIONS.frames, "frameCount", 5);
  const cycle = ["token", "status", "evidence", "trace"];
  const events = [];
  for (let index = 0; index < count - 1; index += 1) {
    events.push(eventPayload(cycle[index % cycle.length], index));
  }
  events.push({
    type: "final",
    data: "done",
    sessionId: "bench-session",
    modelUsed: "node-sse-stream-bench",
    ragUsed: true,
    evidence: [{ id: "bench-final-evidence", title: "local mock final evidence", score: 1 }]
  });
  return events;
}

export function encodeSseFrame(event) {
  return `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`;
}

export function buildSseFrames(frameCount) {
  return buildSseEvents(frameCount).map(encodeSseFrame);
}

/**
 * Splits a frame body into deterministic writes and always splits the blank-line
 * terminator into two separate writes, exercising incremental SSE buffering.
 */
export function chunkFrame(frame, pieces = DEFAULT_OPTIONS.chunkPieces) {
  const bodyPieces = positiveInteger(pieces, DEFAULT_OPTIONS.chunkPieces, "pieces", 1);
  const text = String(frame ?? "");
  const body = text.endsWith("\n\n") ? text.slice(0, -2) : text;
  const size = Math.max(1, Math.ceil(body.length / bodyPieces));
  const chunks = [];
  for (let offset = 0; offset < body.length; offset += size) {
    chunks.push(body.slice(offset, offset + size));
  }
  if (text.endsWith("\n\n")) chunks.push("\n", "\n");
  return chunks;
}

/**
 * Creates the in-process upstream server. It binds with `server.listen(0,
 * "127.0.0.1")`, so the OS selects the ephemeral port (`127.0.0.1:0` request).
 */
export function createMockSseServer(options = {}) {
  const config = normalizeBenchmarkOptions({ ...DEFAULT_OPTIONS, ...options, iterations: 1 });
  const frames = buildSseFrames(config.frames);
  return http.createServer((request, response) => {
    if (request.method !== "POST" || !request.url?.startsWith("/api/chat/stream")) {
      response.writeHead(404, { "content-type": "application/json" });
      response.end(JSON.stringify({ error: "not_found" }));
      return;
    }

    request.resume();
    response.writeHead(200, {
      "content-type": "text/event-stream; charset=utf-8",
      "cache-control": "no-store",
      "x-session-id": "bench-session",
      "x-request-id": "bench-upstream-request"
    });

    let frameIndex = 0;
    const writeNextFrame = () => {
      if (response.writableEnded || response.destroyed) return;
      if (frameIndex >= frames.length) {
        response.end();
        return;
      }
      const frame = frames[frameIndex];
      frameIndex += 1;
      for (const chunk of chunkFrame(frame, config.chunkPieces)) {
        response.write(chunk);
      }
      if (frameIndex < frames.length) {
        setTimeout(writeNextFrame, config.interFrameMs);
      } else {
        setTimeout(() => response.end(), config.interFrameMs);
      }
    };
    setTimeout(writeNextFrame, config.interFrameMs);
  });
}

export function listenLoopback(server) {
  return new Promise((resolvePromise, rejectPromise) => {
    const onError = (error) => rejectPromise(error);
    server.once("error", onError);
    server.listen(0, "127.0.0.1", () => {
      server.off("error", onError);
      const address = server.address();
      if (!address || typeof address !== "object") {
        rejectPromise(new Error("mock SSE server did not expose a loopback port"));
        return;
      }
      resolvePromise({ origin: `http://127.0.0.1:${address.port}`, port: address.port });
    });
  });
}

export function closeServer(server) {
  return new Promise((resolvePromise, rejectPromise) => {
    server.close((error) => error ? rejectPromise(error) : resolvePromise());
    if (typeof server.closeIdleConnections === "function") server.closeIdleConnections();
  });
}

function requestInit() {
  return {
    method: "POST",
    headers: {
      "accept": "text/event-stream",
      "content-type": "application/json",
      "x-request-id": "node-sse-stream-bench"
    },
    body: JSON.stringify({ message: "benchmark", mode: "balanced", useRag: true })
  };
}

function countEvent(eventTypes, event) {
  const type = typeof event.type === "string" && event.type ? event.type : "message";
  eventTypes[type] = (eventTypes[type] || 0) + 1;
}

async function consumeSseResponse(response, startedAt, headersAt) {
  if (!response.body) throw new Error("SSE response has no body");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let lastFrameAt = headersAt;
  const frameMs = [];
  const eventTypes = {};
  let eventCount = 0;

  while (true) {
    const next = await reader.read();
    if (next.done) break;
    buffer += decoder.decode(next.value, { stream: true });
    const parsed = parseSseFrames(buffer);
    buffer = parsed.rest;
    for (const frame of parsed.complete) {
      const frameAt = performance.now();
      frameMs.push(frameAt - lastFrameAt);
      lastFrameAt = frameAt;
      countEvent(eventTypes, eventFromFrame(frame));
      eventCount += 1;
    }
  }
  buffer += decoder.decode();
  if (buffer.length > 0) throw new Error(`incomplete SSE frame tail (${buffer.length} chars)`);
  if (eventTypes.final !== 1) throw new Error(`expected exactly one final SSE event, got ${eventTypes.final || 0}`);

  const endedAt = performance.now();
  return {
    ttfbMs: headersAt - startedAt,
    totalMs: endedAt - startedAt,
    frameMs,
    eventCount,
    eventTypes
  };
}

export async function measureDirectRun(origin) {
  const startedAt = performance.now();
  const response = await fetch(`${origin}/api/chat/stream`, requestInit());
  const headersAt = performance.now();
  if (!response.ok) throw new Error(`direct mock stream returned HTTP ${response.status}`);
  return consumeSseResponse(response, startedAt, headersAt);
}

function restoreBackendUrl(previous) {
  if (previous == null) delete process.env.RAG_BACKEND_URL;
  else process.env.RAG_BACKEND_URL = previous;
}

export async function measureBffRelayRun(origin, options = {}) {
  const previousBackendUrl = process.env.RAG_BACKEND_URL;
  process.env.RAG_BACKEND_URL = origin;
  try {
    const startedAt = performance.now();
    const request = new Request("http://127.0.0.1/api/chat/stream", requestInit());
    const response = await relayToBackend(request, "/api/chat/stream", {
      timeoutMs: options.timeoutMs || DEFAULT_OPTIONS.timeoutMs
    });
    const headersAt = performance.now();
    if (!response.ok) throw new Error(`BFF relay returned HTTP ${response.status}`);
    return consumeSseResponse(response, startedAt, headersAt);
  } finally {
    restoreBackendUrl(previousBackendUrl);
  }
}

function roundMs(value) {
  return Math.round(value * 1000) / 1000;
}

function mean(values) {
  if (values.length === 0) return 0;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

/** Nearest-rank percentile for small benchmark samples, rounded to microseconds. */
export function percentileMs(values, percentile) {
  if (!values.length) return 0;
  const sorted = [...values].sort((left, right) => left - right);
  const index = Math.max(0, Math.min(sorted.length - 1, Math.ceil((percentile / 100) * sorted.length) - 1));
  return roundMs(sorted[index]);
}

export function summarizeRuns(runs) {
  const frameMs = runs.flatMap((run) => run.frameMs);
  const eventTypes = {};
  for (const run of runs) {
    for (const [type, count] of Object.entries(run.eventTypes)) {
      eventTypes[type] = (eventTypes[type] || 0) + count;
    }
  }
  return {
    runs: runs.length,
    events: runs.reduce((sum, run) => sum + run.eventCount, 0),
    ttfbMs: roundMs(mean(runs.map((run) => run.ttfbMs))),
    p50FrameMs: percentileMs(frameMs, 50),
    p95FrameMs: percentileMs(frameMs, 95),
    totalMs: roundMs(mean(runs.map((run) => run.totalMs))),
    eventTypes
  };
}

function latencyOverhead(direct, bffRelay) {
  return {
    ttfbMs: roundMs(bffRelay.ttfbMs - direct.ttfbMs),
    p50FrameMs: roundMs(bffRelay.p50FrameMs - direct.p50FrameMs),
    p95FrameMs: roundMs(bffRelay.p95FrameMs - direct.p95FrameMs),
    totalMs: roundMs(bffRelay.totalMs - direct.totalMs)
  };
}

function assertExpectedEvents(run, expectedFrames, lane) {
  if (run.eventCount !== expectedFrames) {
    throw new Error(`${lane} parsed ${run.eventCount} SSE events; expected ${expectedFrames}`);
  }
  for (const type of ["token", "status", "evidence", "trace", "final"]) {
    if (!run.eventTypes[type]) throw new Error(`${lane} did not parse required SSE event type ${type}`);
  }
}

export async function runBenchmark(options = {}) {
  const config = normalizeBenchmarkOptions(options);
  const server = createMockSseServer(config);
  const { origin, port } = await listenLoopback(server);
  const directRuns = [];
  const bffRelayRuns = [];
  try {
    for (let iteration = 0; iteration < config.iterations; iteration += 1) {
      const directRun = await measureDirectRun(origin, config);
      assertExpectedEvents(directRun, config.frames, "direct");
      directRuns.push(directRun);

      const bffRelayRun = await measureBffRelayRun(origin, config);
      assertExpectedEvents(bffRelayRun, config.frames, "bffRelay");
      bffRelayRuns.push(bffRelayRun);
    }

    const direct = summarizeRuns(directRuns);
    const bffRelay = summarizeRuns(bffRelayRuns);
    return {
      schema: BENCH_SCHEMA,
      generatedAt: new Date().toISOString(),
      node: process.version,
      platform: process.platform,
      server: {
        bind: "127.0.0.1:0",
        host: "127.0.0.1",
        port
      },
      config,
      direct,
      bffRelay,
      overhead: latencyOverhead(direct, bffRelay),
      measurement: {
        frameMs: "client-observed spacing between completed SSE frames; the first sample starts at response headers",
        overhead: "bffRelay metric minus direct metric; negative values mean the relayed lane was faster in this local run"
      }
    };
  } finally {
    await closeServer(server);
  }
}

function readOptionValue(argv, index, name) {
  const inline = argv[index].split("=")[1];
  if (inline != null && inline !== "") return { value: inline, nextIndex: index + 1 };
  if (index + 1 >= argv.length) throw new TypeError(`${name} requires a value`);
  return { value: argv[index + 1], nextIndex: index + 2 };
}

export function parseCliArgs(argv) {
  const parsed = { json: false };
  for (let index = 0; index < argv.length;) {
    const arg = argv[index];
    if (arg === "--json") {
      parsed.json = true;
      index += 1;
    } else if (arg === "--frames" || arg.startsWith("--frames=")) {
      const read = readOptionValue(argv, index, "--frames");
      parsed.frames = Number(read.value);
      index = read.nextIndex;
    } else if (arg === "--iterations" || arg.startsWith("--iterations=")) {
      const read = readOptionValue(argv, index, "--iterations");
      parsed.iterations = Number(read.value);
      index = read.nextIndex;
    } else if (arg === "--interval-ms" || arg.startsWith("--interval-ms=")) {
      const read = readOptionValue(argv, index, "--interval-ms");
      parsed.interFrameMs = Number(read.value);
      index = read.nextIndex;
    } else if (arg === "--chunk-pieces" || arg.startsWith("--chunk-pieces=")) {
      const read = readOptionValue(argv, index, "--chunk-pieces");
      parsed.chunkPieces = Number(read.value);
      index = read.nextIndex;
    } else {
      throw new TypeError(`unknown option: ${arg}`);
    }
  }
  return parsed;
}

const invokedPath = process.argv[1] ? pathToFileURL(resolve(process.argv[1])).href : "";
if (import.meta.url === invokedPath) {
  try {
    const cli = parseCliArgs(process.argv.slice(2));
    const metrics = await runBenchmark(cli);
    if (cli.json) console.log(JSON.stringify(metrics, null, 2));
    else console.log(`ttfbMs=${metrics.bffRelay.ttfbMs} p50FrameMs=${metrics.bffRelay.p50FrameMs} p95FrameMs=${metrics.bffRelay.p95FrameMs} totalMs=${metrics.bffRelay.totalMs}`);
  } catch (error) {
    console.error(`node_sse_stream_bench: ${error?.message || error}`);
    process.exitCode = 1;
  }
}
