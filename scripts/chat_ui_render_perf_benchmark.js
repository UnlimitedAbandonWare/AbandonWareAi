'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');
const STREAM_WINDOW_MS = 2000;
const RATES_HZ = [10, 30];
const FIXTURES = [
  { label: '2KB', targetBytes: 2000 },
  { label: '20KB', targetBytes: 20000 },
  { label: '100KB', targetBytes: 100000 }
];

function loadChromium() {
  try {
    return require('playwright').chromium;
  } catch {
    const local = path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core');
    return require(local).chromium;
  }
}

function findBrowserExecutable() {
  const candidates = [
    process.env.CHROME_PATH,
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
    process.env.LOCALAPPDATA ? path.join(process.env.LOCALAPPDATA, 'Google/Chrome/Application/chrome.exe') : '',
    'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
  ].filter(Boolean);
  return candidates.find((candidate) => fs.existsSync(candidate)) || null;
}

function sha256File(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

function fixtureBlock(index) {
  return [
    `## Evidence section ${index}`,
    '',
    `Paragraph ${index} measures streaming markdown rendering with citations [W1] [V2] and a [public source](https://example.com/evidence-${index}).`,
    'The text stays ASCII so byte length equals UTF-16 character length in this deterministic fixture.',
    '',
    '- alpha evidence item with **bold text** and citation [W1]',
    '- beta evidence item with `inline_code()` and citation [V2]',
    '',
    '1. Plan the answer',
    '2. Retrieve evidence',
    '3. Compose the final response',
    '',
    '```js',
    `// code fence ${index}`,
    `function chunk${index}(value) {`,
    '  return String(value).trim();',
    '}',
    '```',
    '',
    '| Item | Value | Unit | Source |',
    '| --- | ---: | --- | --- |',
    `| latency-${index} | ${index + 12} | ms | [W1] |`,
    `| evidence-${index} | ${index + 3} | count | [V2] |`,
    '',
    `> Quoted synthesis ${index} with citation [W1].`,
    ''
  ].join('\n');
}

function makeFixture(targetBytes) {
  let text = '# Streaming render benchmark\n\nIntro paragraph with citations [W1] [V2] [D3].\n\n';
  for (let index = 0; text.length < targetBytes + 512; index += 1) text += fixtureBlock(index);
  text = text.slice(0, targetBytes);
  const actualBytes = Buffer.byteLength(text, 'utf8');
  if (actualBytes !== targetBytes || text.length !== targetBytes) {
    throw new Error(`fixture length mismatch: target=${targetBytes} bytes=${actualBytes} chars=${text.length}`);
  }
  if (!text.includes('```js') || !text.includes('[W1]') || !text.includes('[V2]')) {
    throw new Error(`fixture ${targetBytes} lacks required code fences or citations`);
  }
  return { targetBytes, actualBytes, text };
}

function percentile(values, p) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1));
  return sorted[index];
}

function summarize(values) {
  const totalMs = values.reduce((sum, value) => sum + value, 0);
  return {
    count: values.length,
    totalMs,
    avgMs: values.length ? totalMs / values.length : 0,
    p50Ms: percentile(values, 50),
    p95Ms: percentile(values, 95),
    maxMs: values.length ? Math.max(...values) : 0
  };
}

function summarizeKey(rows, key) {
  return summarize(rows.map((row) => row[key] || 0));
}

function roundValue(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? Math.round(value * 1000) / 1000 : 0;
  if (Array.isArray(value)) return value.map(roundValue);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, roundValue(item)]));
  }
  return value;
}

function pickFrame(frame) {
  if (!frame) return null;
  return {
    kind: frame.kind,
    inputBytes: frame.inputBytes,
    invokeMs: frame.invokeMs,
    parseMs: frame.parseMs,
    sanitizeMs: frame.sanitizeMs,
    domRenderMs: frame.domRenderMs,
    layoutMs: frame.layoutMs,
    frameMs: frame.frameMs,
    scheduledOffsetMs: frame.scheduledOffsetMs,
    arrivedOffsetMs: frame.arrivedOffsetMs,
    arrivalLagMs: frame.arrivalLagMs,
    intervalFromPrevMs: frame.intervalFromPrevMs,
    budgetOverrun: frame.budgetOverrun,
    missedNextArrivalDeadline: frame.missedNextArrivalDeadline,
    mode: frame.mode,
    childNodes: frame.childNodes,
    textLength: frame.textLength
  };
}

function countModes(frames) {
  const out = {};
  for (const frame of frames) out[frame.mode] = (out[frame.mode] || 0) + 1;
  return out;
}

function aggregateStreaming(raw) {
  const streamFrames = raw.frames.filter((frame) => frame.kind === 'stream');
  const duplicate = raw.frames.find((frame) => frame.kind === 'duplicate-final');
  const finalStream = streamFrames[streamFrames.length - 1];
  const intervals = streamFrames.slice(1).map((frame) => frame.intervalFromPrevMs);
  const timingKeys = ['invokeMs', 'parseMs', 'sanitizeMs', 'domRenderMs', 'layoutMs', 'frameMs'];
  const totals = Object.fromEntries(timingKeys.map((key) => [key, streamFrames.reduce((sum, frame) => sum + (frame[key] || 0), 0)]));
  return {
    label: raw.label,
    targetBytes: raw.targetBytes,
    actualBytes: raw.actualBytes,
    rateHz: raw.rateHz,
    streamWindowMs: raw.streamWindowMs,
    streamFrames: streamFrames.length,
    duplicateFinalFrames: duplicate ? 1 : 0,
    timing: Object.fromEntries(timingKeys.map((key) => [key, summarizeKey(streamFrames, key)])),
    totals,
    cadence: {
      nominalIntervalMs: raw.nominalIntervalMs,
      elapsedWindowMs: finalStream.arrivedOffsetMs - streamFrames[0].arrivedOffsetMs,
      observedIntervalsMs: summarize(intervals),
      arrivalLagMs: summarizeKey(streamFrames, 'arrivalLagMs'),
      budgetOverrunFrames: streamFrames.filter((frame) => frame.budgetOverrun).length,
      missedNextArrivalDeadlines: streamFrames.filter((frame) => frame.missedNextArrivalDeadline).length
    },
    finalStreamingFrame: pickFrame(finalStream),
    duplicateFinalFrame: pickFrame(duplicate),
    domMutations: raw.mutations,
    output: raw.output,
    heap: raw.heap,
    modeCounts: countModes(raw.frames)
  };
}

function aggregateMechanism(raw) {
  const rows = raw.cycles;
  return {
    cycles: rows.length,
    mountMs: summarizeKey(rows, 'mountMs'),
    updateMs: summarizeKey(rows, 'updateMs'),
    cleanupMs: summarizeKey(rows, 'cleanupMs'),
    updateCancelCount: rows.reduce((sum, row) => sum + row.updateCancelCount, 0),
    updateCancelMs: rows.reduce((sum, row) => sum + row.updateCancelMs, 0),
    cleanupCancelCount: rows.reduce((sum, row) => sum + row.cleanupCancelCount, 0),
    cleanupCancelMs: rows.reduce((sum, row) => sum + row.cleanupCancelMs, 0),
    mountAnimationCount: summarizeKey(rows, 'mountAnimationCount'),
    updateAnimationCount: summarizeKey(rows, 'updateAnimationCount'),
    afterCleanupAnimationCount: rows.reduce((sum, row) => sum + row.afterCleanupAnimationCount, 0),
    mountInfiniteAnimations: rows.reduce((sum, row) => sum + row.mountInfiniteAnimations, 0),
    updateInfiniteAnimations: rows.reduce((sum, row) => sum + row.updateInfiniteAnimations, 0),
    heap: raw.heap
  };
}

async function measureInBrowser({ fixtures, ratesHz, streamWindowMs, mechanismCycles }) {
  if (!window.marked?.Marked || !window.DOMPurify?.sanitize || !window.ChatAnswerRenderer?.renderStreaming) {
    throw new Error('browser renderer dependencies missing');
  }

  function installMeters() {
    const meters = { parseCount: 0, parseMs: 0, sanitizeCount: 0, sanitizeMs: 0 };
    const proto = window.marked.Marked.prototype;
    const originalParseMarkdown = proto.parseMarkdown;
    proto.parseMarkdown = function parseMarkdownWithMeter(...markdownArgs) {
      const parseImplementation = originalParseMarkdown.apply(this, markdownArgs);
      if (markdownArgs[0] !== true) return parseImplementation;
      return function parseWithMeter(...parseArgs) {
        const started = performance.now();
        try {
          return parseImplementation.apply(this, parseArgs);
        } finally {
          meters.parseCount += 1;
          meters.parseMs += performance.now() - started;
        }
      };
    };
    const originalSanitize = window.DOMPurify.sanitize;
    window.DOMPurify.sanitize = function sanitizeWithMeter(...args) {
      const started = performance.now();
      try {
        return originalSanitize.apply(window.DOMPurify, args);
      } finally {
        meters.sanitizeCount += 1;
        meters.sanitizeMs += performance.now() - started;
      }
    };
    return meters;
  }

  const meters = installMeters();
  const readMeters = () => ({ ...meters });
  const host = document.createElement('main');
  host.id = 'render-perf-benchmark';
  document.body.append(host);

  function collectGarbage() {
    if (typeof window.gc === 'function') window.gc();
  }

  function heapBytes() {
    return performance.memory ? performance.memory.usedJSHeapSize : 0;
  }

  function subtreeCount(node) {
    let count = 1;
    for (const child of node.childNodes || []) count += subtreeCount(child);
    return count;
  }

  function outputHash(text) {
    let fnv = 0x811c9dc5;
    let weighted = 0;
    for (let index = 0; index < text.length; index += 1) {
      const code = text.charCodeAt(index);
      fnv ^= code;
      fnv = Math.imul(fnv, 0x01000193) >>> 0;
      weighted = (weighted + Math.imul(code, index + 1)) >>> 0;
    }
    return `${text.length}:${fnv.toString(16)}:${weighted.toString(16)}`;
  }

  function chunkEnds(size, rateHz, windowMs) {
    const count = Math.max(1, Math.round((rateHz * windowMs) / 1000));
    const ends = [];
    for (let index = 1; index <= count; index += 1) ends.push(Math.ceil((size * index) / count));
    return ends;
  }

  async function waitUntil(scheduledAt) {
    let remainingMs = scheduledAt - performance.now();
    while (remainingMs > 2) {
      await new Promise((resolve) => setTimeout(resolve, Math.floor(remainingMs - 1)));
      remainingMs = scheduledAt - performance.now();
    }
    // Align the final two milliseconds after the timer without another clamped wait.
    while (performance.now() < scheduledAt) { /* align to deadline */ }
  }

  async function measureStreamingScenario(fixture, rateHz) {
    host.replaceChildren();
    collectGarbage();
    const heapBefore = heapBytes();
    const target = document.createElement('div');
    target.className = 'chat-answer-body';
    host.append(target);
    const mutations = { records: 0, addedNodes: 0, removedNodes: 0, addedDescendantNodes: 0, removedDescendantNodes: 0 };
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        mutations.records += 1;
        mutations.addedNodes += record.addedNodes.length;
        mutations.removedNodes += record.removedNodes.length;
        for (const node of record.addedNodes) mutations.addedDescendantNodes += subtreeCount(node);
        for (const node of record.removedNodes) mutations.removedDescendantNodes += subtreeCount(node);
      }
    });
    observer.observe(target, { childList: true, subtree: true });
    const ends = chunkEnds(fixture.text.length, rateHz, streamWindowMs);
    const inputs = ends.map((end, index) => ({ kind: 'stream', index, end }));
    inputs.push({ kind: 'duplicate-final', index: inputs.length, end: fixture.text.length });
    const frames = [];
    const nominalIntervalMs = 1000 / rateHz;
    let prevStarted = null;
    const scenarioStart = performance.now();
    for (const item of inputs) {
      const scheduledOffsetMs = item.index * nominalIntervalMs;
      const scheduledAt = scenarioStart + scheduledOffsetMs;
      if (item.index > 0) await waitUntil(scheduledAt);
      const input = fixture.text.slice(0, item.end);
      const before = readMeters();
      const started = performance.now();
      const rendered = window.ChatAnswerRenderer.renderStreaming(target, input);
      const ended = performance.now();
      const after = readMeters();
      const invokeMs = ended - started;
      const parseMs = after.parseMs - before.parseMs;
      const sanitizeMs = after.sanitizeMs - before.sanitizeMs;
      const layoutStarted = performance.now();
      void target.offsetHeight;
      const layoutMs = performance.now() - layoutStarted;
      const frameMs = invokeMs + layoutMs;
      frames.push({
        kind: item.kind,
        index: item.index,
        inputBytes: input.length,
        inputChars: input.length,
        invokeMs,
        parseMs,
        parseCount: after.parseCount - before.parseCount,
        sanitizeMs,
        sanitizeCount: after.sanitizeCount - before.sanitizeCount,
        domRenderMs: Math.max(0, invokeMs - parseMs - sanitizeMs),
        layoutMs,
        frameMs,
        scheduledOffsetMs,
        arrivedOffsetMs: started - scenarioStart,
        arrivalLagMs: Math.max(0, started - scheduledAt),
        intervalFromPrevMs: prevStarted === null ? null : started - prevStarted,
        budgetOverrun: frameMs > nominalIntervalMs,
        missedNextArrivalDeadline: started + frameMs > scheduledAt + nominalIntervalMs,
        mode: rendered.mode,
        childNodes: target.childNodes.length,
        textLength: target.textContent.length
      });
      prevStarted = started;
    }
    await new Promise((resolve) => setTimeout(resolve, 0));
    observer.disconnect();
    const finalHtml = target.innerHTML;
    const output = {
      htmlLength: finalHtml.length,
      htmlHash: outputHash(finalHtml),
      textLength: target.textContent.length
    };
    const heapBeforeCleanup = heapBytes();
    target.remove();
    host.replaceChildren();
    collectGarbage();
    const heapAfterCleanup = heapBytes();
    return {
      label: fixture.label,
      targetBytes: fixture.targetBytes,
      actualBytes: fixture.actualBytes,
      rateHz,
      streamWindowMs,
      nominalIntervalMs,
      frames,
      mutations,
      output,
      heap: {
        beforeBytes: heapBefore,
        beforeCleanupBytes: heapBeforeCleanup,
        afterCleanupBytes: heapAfterCleanup,
        growthDuringRenderBytes: heapBeforeCleanup - heapBefore,
        retainedDeltaBytes: heapAfterCleanup - heapBefore
      }
    };
  }

  function makeItems(states) {
    return new Map(['request', 'strategy', 'search', 'verify', 'answer'].map((key) => [key, { dataset: { state: states[key] || 'unseen' } }]));
  }

  function liveBlocks(rows) {
    return {
      status: 'running',
      pipelineSnapshot: { answerMode: 'HYBRID_AGENTIC_RAG' },
      transformerBlocks: rows
    };
  }

  function animationCounts(cube) {
    const out = { count: 0, running: 0, pending: 0, infinite: 0 };
    for (const node of cube?.querySelectorAll?.('[data-block-motion]') || []) {
      const animations = typeof node.getAnimations === 'function' ? node.getAnimations() : [];
      out.count += animations.length;
      for (const animation of animations) {
        if (animation.playState === 'running') out.running += 1;
        if (animation.playState === 'pending') out.pending += 1;
        if (animation.effect?.getTiming?.().iterations === Infinity) out.infinite += 1;
      }
    }
    return out;
  }

  function measureMechanism(cycles) {
    const api = window.AwxChatMechanismMap;
    if (!api?.syncWaitCube || !api?.cleanupWaitCube) throw new Error('AwxChatMechanismMap wait-cube API missing');
    const mechanismHost = document.createElement('section');
    mechanismHost.id = 'mechanism-lifecycle-benchmark';
    document.body.append(mechanismHost);
    const probe = { count: 0, ms: 0 };
    const originalCancel = window.Animation?.prototype?.cancel;
    if (originalCancel) {
      window.Animation.prototype.cancel = function cancelWithMeter() {
        const started = performance.now();
        try {
          return originalCancel.call(this);
        } finally {
          probe.count += 1;
          probe.ms += performance.now() - started;
        }
      };
    }
    const resetProbe = () => {
      probe.count = 0;
      probe.ms = 0;
    };
    const rows = [];
    collectGarbage();
    const heapBefore = heapBytes();
    try {
      for (let cycle = 0; cycle < cycles; cycle += 1) {
        const row = document.createElement('div');
        row.dataset.streamRequestHash = `benchmark-${cycle}`;
        row.dataset.turnId = `turn-${cycle}`;
        mechanismHost.append(row);
        const items = makeItems({ request: 'observed', strategy: 'active' });
        const view = {
          row,
          bubble: row,
          step: 'search',
          phase: 'retrieving',
          retrievalSkipped: false,
          items,
          liveBlocks: liveBlocks([
            { id: 'intake', status: 'done' },
            { id: 'retrieve', status: 'running' },
            { id: 'compress', status: 'queued' },
            { id: 'model', status: 'running' }
          ])
        };
        let started = performance.now();
        const cube = api.syncWaitCube(row, view);
        const mountMs = performance.now() - started;
        const mountAnimations = animationCounts(cube);
        items.get('strategy').dataset.state = 'observed';
        items.get('search').dataset.state = 'observed';
        items.get('verify').dataset.state = 'active';
        view.step = 'answer';
        view.phase = 'answering';
        view.liveBlocks = liveBlocks([
          { id: 'intake', status: 'done' },
          { id: 'retrieve', status: 'done' },
          { id: 'compress', status: 'done' },
          { id: 'rerank', status: 'done' },
          { id: 'model', status: 'running' },
          { id: 'sources', status: 'running' }
        ]);
        resetProbe();
        started = performance.now();
        api.syncWaitCube(row, view);
        const updateMs = performance.now() - started;
        const updateCancelCount = probe.count;
        const updateCancelMs = probe.ms;
        const updateAnimations = animationCounts(cube);
        resetProbe();
        started = performance.now();
        api.cleanupWaitCube(row);
        const cleanupMs = performance.now() - started;
        const cleanupCancelCount = probe.count;
        const cleanupCancelMs = probe.ms;
        const afterCleanup = animationCounts(cube);
        row.remove();
        rows.push({
          cycle,
          mountMs,
          updateMs,
          cleanupMs,
          updateCancelCount,
          updateCancelMs,
          cleanupCancelCount,
          cleanupCancelMs,
          mountAnimationCount: mountAnimations.count,
          mountInfiniteAnimations: mountAnimations.infinite,
          updateAnimationCount: updateAnimations.count,
          updateInfiniteAnimations: updateAnimations.infinite,
          afterCleanupAnimationCount: afterCleanup.count
        });
      }
    } finally {
      if (originalCancel) window.Animation.prototype.cancel = originalCancel;
    }
    mechanismHost.replaceChildren();
    mechanismHost.remove();
    collectGarbage();
    const heapAfterCleanup = heapBytes();
    return {
      cycles: rows,
      heap: {
        beforeBytes: heapBefore,
        afterCleanupBytes: heapAfterCleanup,
        retainedDeltaBytes: heapAfterCleanup - heapBefore
      }
    };
  }

  const warmup = document.createElement('div');
  warmup.className = 'chat-answer-body';
  host.append(warmup);
  window.ChatAnswerRenderer.renderStreaming(warmup, '# warmup\n\n```js\nconsole.log(1)\n```\n\ncitation [W1]');
  warmup.remove();

  const scenarios = [];
  for (const fixture of fixtures) {
    for (const rateHz of ratesHz) scenarios.push(await measureStreamingScenario(fixture, rateHz));
  }
  const mechanism = measureMechanism(mechanismCycles);
  host.remove();
  return { scenarios, mechanism };
}

async function main() {
  const chromium = loadChromium();
  const executablePath = findBrowserExecutable();
  const fixtures = FIXTURES.map((fixture) => ({ ...fixture, ...makeFixture(fixture.targetBytes) }));
  const browser = await chromium.launch({
    headless: true,
    executablePath: executablePath || undefined,
    args: [
      '--js-flags=--expose-gc',
      '--enable-precise-memory-info',
      '--disable-background-timer-throttling',
      '--disable-renderer-backgrounding'
    ]
  });
  try {
    const page = await browser.newPage();
    await page.setContent('<!doctype html><html><head><meta charset="utf-8"><title>chat render benchmark</title></head><body></body></html>');
    for (const file of [
      'main/resources/static/js/vendor/chat/marked-18.0.14.min.js',
      'main/resources/static/js/vendor/chat/dompurify-3.4.15.min.js',
      'main/resources/static/js/chat-answer-renderer.js',
      'main/resources/static/js/chat-mechanism-map.js'
    ]) {
      await page.addScriptTag({ path: path.join(ROOT, file) });
    }
    const raw = await page.evaluate(measureInBrowser, {
      fixtures: fixtures.map(({ label, targetBytes, actualBytes, text }) => ({ label, targetBytes, actualBytes, text })),
      ratesHz: RATES_HZ,
      streamWindowMs: STREAM_WINDOW_MS,
      mechanismCycles: 20
    });
    const rendererPath = path.join(ROOT, 'main/resources/static/js/chat-answer-renderer.js');
    const benchmarkPath = path.join(ROOT, 'scripts/chat_ui_render_perf_benchmark.js');
    const streaming = raw.scenarios.map(aggregateStreaming);
    const report = roundValue({
      benchmark: 'chat_ui_render_perf_benchmark',
      version: 1,
      generatedAtUtc: new Date().toISOString(),
      environment: {
        node: process.version,
        browserExecutable: executablePath || 'playwright-default',
        headless: true,
        streamWindowMs: STREAM_WINDOW_MS,
        ratesHz: RATES_HZ,
        fixtureByteBasis: 'decimal KB labels; ASCII fixtures make UTF-8 bytes equal UTF-16 chars; 100KB uses 100000 bytes, the renderer streaming ceiling'
      },
      files: {
        renderer: { path: 'main/resources/static/js/chat-answer-renderer.js', sha256: sha256File(rendererPath) },
        benchmark: { path: 'scripts/chat_ui_render_perf_benchmark.js', sha256: sha256File(benchmarkPath) }
      },
      streaming,
      mechanismMap: aggregateMechanism(raw.mechanism),
      checks: {
        streamingScenarios: raw.scenarios.length,
        mechanismCycles: raw.mechanism.cycles.length,
        allStreamingFramesMarkdown: raw.scenarios.every((scenario) => scenario.frames.every((frame) => frame.mode === 'markdown-streaming')),
        allStreamingCadencesScheduled: streaming.every(({ streamFrames, cadence }) =>
          cadence.elapsedWindowMs >= (streamFrames - 1) * cadence.nominalIntervalMs * 0.85
          && cadence.observedIntervalsMs.count === streamFrames - 1),
        allMechanismAnimationsCleaned: raw.mechanism.cycles.every((cycle) => cycle.afterCleanupAnimationCount === 0)
      }
    });
    console.log(JSON.stringify(report, null, 2));
    if (
      report.checks.streamingScenarios !== FIXTURES.length * RATES_HZ.length
      || report.checks.mechanismCycles !== 20
      || !report.checks.allStreamingFramesMarkdown
      || !report.checks.allStreamingCadencesScheduled
      || !report.checks.allMechanismAnimationsCleaned
    ) {
      throw new Error(`Render performance benchmark checks failed: ${JSON.stringify(report.checks)}`);
    }
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(1);
});
