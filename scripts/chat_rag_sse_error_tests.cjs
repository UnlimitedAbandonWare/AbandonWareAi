'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { compileFunction } = require('node:vm');
const harness = path.resolve(process.cwd(), 'scripts/chat_rag_golden_browser.js');
const { safeMetadata, judge } = require(harness);
const source = fs.readFileSync(harness, 'utf8');
const start = source.indexOf('const observed={answer,evidence:sourceTitles.join');
const end = source.indexOf('\n        const verdict=judge', start);
assert(start >= 0 && end > start, 'scenario observation seam missing');
const observe = compileFunction(`return async ({answer,sourceTitles,webSourceLinked,trace,modelStatus,firstBodyMs,
  observedModel,scenarioEntry,observedProvider,options,normId,page,captures,startCapture,
  releaseAllowed=true,releaseReason=null,meta={},traceProof=null}) => {
  ${source.slice(start, end)}
  return observed;
}`)();
const final = 'event: final\ndata: {"type":"final","data":"canary answer","observedModel":"fixture-model"}\n\n';
const partial = 'event: token\ndata: {"type":"token","data":"canary answer"}\n\n';
const typed = 'event: error\ndata: {"type":"error","data":"stream_failed"}\n\n';
const opaque = 'event: error\ndata: {"type":"error","data":"Chat stream failed errorHash=fixture errorLength=7"}\n\n';
const empty = 'event: final\ndata: {"type":"final","data":""}\n\n';
const unnamedError = 'data: {"type":"error","code":"backend_unavailable"}\n\n';
const namedFailure = 'event: stream_failed\ndata: {"type":"stream_failed","code":"backend_timeout"}\n\n';
const conflictingTerminal = 'event: final\ndata: {"type":"error","code":"backend_unavailable"}\n\n';
const malformedFinal = 'event: final\ndata: invalid JSON\n\n';
for (const item of [
  { name: 'clean final is accepted', body: final, verdict: 'PASS' },
  { name: 'typed SSE error rejects plausible partial text', body: partial+typed+empty, verdict: 'FAIL', reason: 'stream_error' },
  { name: 'opaque SSE error rejects plausible partial text', body: partial+opaque+empty, verdict: 'FAIL', reason: 'stream_error' },
  { name: 'unnamed error payload rejects plausible partial text', body: partial+unnamedError, verdict: 'FAIL', reason: 'stream_error' },
  { name: 'named stream_failed rejects plausible partial text', body: partial+namedFailure, verdict: 'FAIL', reason: 'stream_error' },
  { name: 'conflicting terminal type rejects plausible partial text', body: partial+conflictingTerminal, verdict: 'FAIL', reason: 'stream_error' },
  { name: 'malformed final rejects plausible partial text', body: partial+malformedFinal, verdict: 'FAIL', reason: 'stream_error' },
  { name: 'typed JSON failure cannot pass from stale answer text', body: '{"type":"error","code":"backend_timeout"}', json: true, verdict: 'FAIL', reason: 'stream_error' },
  { name: 'prior scenario errors do not poison current final', body: final, prior: typed, verdict: 'PASS' },
  { name: 'visible UI error still rejects a clean stream', body: final, toast: 1, verdict: 'FAIL', reason: 'ui_error' }
]) {
  test(item.name, async () => {
    const diagnostic = {}, captures = [];
    const metadata = safeMetadata(item.body, diagnostic);
    if (item.prior) { const previous = {}; safeMetadata(item.prior, previous); captures.push(previous); }
    const startCapture = captures.length;
    captures.push(diagnostic);
    const observed = await observe({ answer: 'canary answer', sourceTitles: ['fixture.md'], webSourceLinked: false, trace: '',
      modelStatus: 'fixture-model', firstBodyMs: 10, observedModel: metadata.observedModel || null,
      observedProvider: 'fixture-provider', scenarioEntry: { id: 'fixture-model', modelId: 'fixture-model', provider: 'fixture-provider' },
      options: { selectionMode: 'strict' }, normId: String,
      page: { locator: () => ({ count: async () => item.toast || 0 }) }, captures, startCapture });
    const result = judge('C2', { expected: ['canary answer'], evidence: ['fixture.md'] }, observed);
    if (item.json) assert.equal(diagnostic.jsonParseSucceeded, 1);
    else assert(diagnostic.eventCount > 0, 'must execute the real SSE parser');
    assert.equal(result.verdict, item.verdict);
    if (item.reason) assert(result.reasons.includes(item.reason), `missing ${item.reason}`);
  });
}
