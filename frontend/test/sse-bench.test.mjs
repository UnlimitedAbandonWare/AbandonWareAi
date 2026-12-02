import assert from "node:assert/strict";
import test from "node:test";

import {
  BENCH_SCHEMA,
  buildSseFrames,
  chunkFrame,
  eventFromFrame,
  parseSseFrames,
  runBenchmark
} from "../../scripts/node_sse_stream_bench.mjs";

test("chunked SSE frames parse as token/status/evidence/trace/final events", () => {
  const frames = buildSseFrames(9);
  assert.equal(frames.length, 9);
  for (const frame of frames) {
    const chunks = chunkFrame(frame, 3);
    assert.equal(chunks.join(""), frame);
    assert.ok(chunks.length >= 3);
  }

  const stream = frames.join("");
  const events = [];
  let buffer = "";
  for (let offset = 0; offset < stream.length; offset += 7) {
    buffer += stream.slice(offset, offset + 7);
    const parsed = parseSseFrames(buffer);
    buffer = parsed.rest;
    for (const frame of parsed.complete) events.push(eventFromFrame(frame));
  }
  assert.equal(buffer, "");

  const counts = {};
  for (const event of events) counts[event.type] = (counts[event.type] || 0) + 1;
  assert.deepEqual(counts, { token: 2, status: 2, evidence: 2, trace: 2, final: 1 });
  assert.equal(events.at(-1).type, "final");
  assert.equal(Array.isArray(events.at(-1).evidence), true);
  assert.equal(events.find((event) => event.type === "status").statusSignal.code, "streaming");
});

test("runBenchmark emits structured direct and BFF relay metrics", async () => {
  const result = await runBenchmark({
    frames: 13,
    iterations: 2,
    interFrameMs: 1,
    chunkPieces: 2,
    timeoutMs: 5000
  });

  assert.equal(result.schema, BENCH_SCHEMA);
  assert.equal(result.server.bind, "127.0.0.1:0");
  assert.equal(typeof result.server.port, "number");
  assert.ok(result.server.port > 0);
  assert.equal(result.config.frames, 13);
  assert.equal(result.config.iterations, 2);

  for (const laneName of ["direct", "bffRelay"]) {
    const lane = result[laneName];
    assert.equal(lane.runs, 2, laneName);
    assert.equal(lane.events, 26, laneName);
    assert.equal(lane.eventTypes.final, 2, laneName);
    for (const type of ["token", "status", "evidence", "trace"]) {
      assert.equal(lane.eventTypes[type], 6, `${laneName}.${type}`);
    }
    for (const metric of ["ttfbMs", "p50FrameMs", "p95FrameMs", "totalMs"]) {
      assert.equal(Number.isFinite(lane[metric]), true, `${laneName}.${metric}`);
      assert.ok(lane[metric] >= 0, `${laneName}.${metric}`);
    }
    assert.ok(lane.p95FrameMs >= lane.p50FrameMs, `${laneName} percentile ordering`);
  }

  for (const metric of ["ttfbMs", "p50FrameMs", "p95FrameMs", "totalMs"]) {
    assert.equal(Number.isFinite(result.overhead[metric]), true, `overhead.${metric}`);
  }

  const serialized = JSON.stringify(result);
  for (const metric of ["ttfbMs", "p50FrameMs", "p95FrameMs", "totalMs"]) {
    assert.ok(serialized.includes(`"${metric}"`), metric);
  }
});
