// node --test test/cli.test.js  (runs against dist/; `npm test` builds first)
// rb-12: MCP stdio JSON-RPC handler (pure fn) + rb.ts arg parser. No live HTTP — backend is injected.
const test = require('node:test');
const assert = require('node:assert');

const { handleRpc, TOOLS, serveMcpStdio, createHttpBackend } = require('../dist/cli/mcp-stdio');
const { parseArgs } = require('../dist/cli/rb');
const { PassThrough } = require('node:stream');
const { spawn } = require('node:child_process');
const http = require('node:http');
const path = require('node:path');
const RB_JS = path.join(__dirname, '..', 'dist', 'cli', 'rb.js');

const rpc = (method, params, id = 1) => ({ jsonrpc: '2.0', id, method, params });

function fakeBackend(overrides = {}) {
  const calls = [];
  return {
    calls,
    async run(body, wait) { calls.push(['run', body, wait]); return { runId: 'r-mcp-1', status: 'accepted', iterations: [] }; },
    async get(runId) { calls.push(['get', runId]); return { runId, status: 'failed' }; },
    async metrics() { calls.push(['metrics']); return { runs: 3, completionRate: 1 }; },
    ...overrides,
  };
}

const textOf = (result) => JSON.parse(result.content[0].text);

test('mcp: initialize returns protocolVersion + tools capability + serverInfo', async () => {
  const res = await handleRpc(rpc('initialize', { protocolVersion: '2024-11-05', capabilities: {} }), fakeBackend());
  assert.strictEqual(res.jsonrpc, '2.0');
  assert.strictEqual(res.id, 1);
  assert.ok(res.result.protocolVersion);
  assert.ok(res.result.capabilities.tools, 'tools capability advertised');
  assert.strictEqual(res.result.serverInfo.name, 'rule-breaker');
});

test('mcp: tools/list exposes rb_run, rb_get, rb_metrics with inputSchemas', async () => {
  const res = await handleRpc(rpc('tools/list'), fakeBackend());
  const names = res.result.tools.map((t) => t.name).sort();
  assert.deepStrictEqual(names, ['rb_get', 'rb_metrics', 'rb_run']);
  const rbRun = res.result.tools.find((t) => t.name === 'rb_run');
  assert.ok(rbRun.inputSchema.required.includes('goal'));
  for (const p of ['goal', 'workdir', 'testCommand', 'mode']) assert.ok(p in rbRun.inputSchema.properties, `rb_run missing ${p}`);
  const rbGet = res.result.tools.find((t) => t.name === 'rb_get');
  assert.ok(rbGet.inputSchema.required.includes('runId'));
  assert.strictEqual(TOOLS.length, 3);
});

test('mcp: tools/call rb_run maps args to POST /runs body (mode/workdir/testCommand)', async () => {
  const be = fakeBackend();
  const res = await handleRpc(rpc('tools/call', { name: 'rb_run', arguments: { goal: 'fix flaky test', workdir: 'C:\\w', testCommand: 'npm test', mode: 'live' } }), be);
  const [call] = be.calls;
  assert.strictEqual(call[0], 'run');
  assert.strictEqual(call[1].goal, 'fix flaky test');
  assert.strictEqual(call[1].workdir, 'C:\\w');
  assert.strictEqual(call[1].testCommand, 'npm test');
  assert.strictEqual(call[1].mode, 'live');
  assert.strictEqual(call[1].source, 'mcp');
  const payload = textOf(res.result);
  assert.strictEqual(payload.runId, 'r-mcp-1');
  assert.strictEqual(res.result.content[0].type, 'text');
});

test('mcp: tools/call rb_run requires goal (-32602)', async () => {
  const res = await handleRpc(rpc('tools/call', { name: 'rb_run', arguments: {} }), fakeBackend());
  assert.strictEqual(res.error.code, -32602);
});

test('mcp: tools/call rb_get and rb_metrics hit the right backend methods', async () => {
  const be = fakeBackend();
  const g = await handleRpc(rpc('tools/call', { name: 'rb_get', arguments: { runId: 'r9' } }, 2), be);
  assert.strictEqual(textOf(g.result).runId, 'r9');
  const m = await handleRpc(rpc('tools/call', { name: 'rb_metrics', arguments: {} }, 3), be);
  assert.strictEqual(textOf(m.result).runs, 3);
  assert.deepStrictEqual(be.calls.map((c) => c[0]), ['get', 'metrics']);
});

test('mcp: unknown tool -> isError result, unknown method -> -32601', async () => {
  const be = fakeBackend();
  const bad = await handleRpc(rpc('tools/call', { name: 'rb_nope', arguments: {} }), be);
  assert.strictEqual(bad.result.isError, true);
  const res = await handleRpc(rpc('no/such.method'), be);
  assert.strictEqual(res.error.code, -32601);
});

test('mcp: notifications get no response; backend failure -> isError not throw', async () => {
  const n = await handleRpc({ jsonrpc: '2.0', method: 'notifications/initialized' }, fakeBackend());
  assert.strictEqual(n, null);
  const failing = fakeBackend({ async run() { throw new Error('ECONNREFUSED'); } });
  const res = await handleRpc(rpc('tools/call', { name: 'rb_run', arguments: { goal: 'x' } }), failing);
  assert.strictEqual(res.result.isError, true);
  assert.ok(res.result.content[0].text.includes('ECONNREFUSED'));
});

test('mcp: stdio loop reads line-delimited JSON-RPC and writes responses', async () => {
  const input = new PassThrough();
  const output = new PassThrough();
  const done = serveMcpStdio({ input, output, backend: fakeBackend() });
  input.write(JSON.stringify(rpc('initialize')) + '\n');
  input.write(JSON.stringify(rpc('tools/list', undefined, 2)) + '\n');
  input.end();
  await done;
  const lines = output.read().toString('utf8').trim().split('\n').map((l) => JSON.parse(l));
  assert.strictEqual(lines.length, 2);
  assert.strictEqual(lines[0].result.serverInfo.name, 'rule-breaker');
  assert.strictEqual(lines[1].id, 2);
});

test('cli: parseArgs handles --live/--test/--source and positionals', () => {
  const p = parseArgs(['run', '--goal', 'fix bug', '--live', '--test', 'npm test', '--source', 'devin']);
  assert.strictEqual(p.cmd, 'run');
  assert.strictEqual(p.opts.goal, 'fix bug');
  assert.strictEqual(p.opts.live, true);
  assert.strictEqual(p.opts.test, 'npm test');
  assert.strictEqual(p.opts.source, 'devin');
  const g = parseArgs(['get', 'r1']);
  assert.strictEqual(g.cmd, 'get');
  assert.deepStrictEqual(g.positional, ['r1']);
  assert.strictEqual(parseArgs(['metrics']).cmd, 'metrics');
});

// oa-09: INT-04 (HTTP/network/smoke failure must exit non-zero; MCP backend errors -> isError)
// and INT-02 cli side (RB_NESTED=1 -> POST /runs body.nested === true). Stub server on loopback only.
function stubServer(handler) {
  return new Promise((resolve) => {
    const seen = [];
    const srv = http.createServer((req, res) => {
      let body = '';
      req.on('data', (c) => (body += c));
      req.on('end', () => { seen.push({ method: req.method, url: req.url, body }); handler(req, res, body); });
    });
    srv.listen(0, '127.0.0.1', () => resolve({ srv, seen, url: `http://127.0.0.1:${srv.address().port}` }));
  });
}

function runRb(args, env = {}) {
  return new Promise((resolve) => {
    const cp = spawn(process.execPath, [RB_JS, ...args], { env: { ...process.env, RB_NESTED: '', ...env } });
    let out = '', err = '';
    cp.stdout.on('data', (d) => (out += d));
    cp.stderr.on('data', (d) => (err += d));
    cp.on('close', (code) => resolve({ code, out, err }));
  });
}

const jsonRes = (res, code, obj) => { res.writeHead(code, { 'content-type': 'application/json' }); res.end(JSON.stringify(obj)); };

test('cli: HTTP 5xx on submit -> non-zero exit (INT-04)', async () => {
  const s = await stubServer((req, res) => jsonRes(res, 503, { message: 'boom' }));
  try {
    const r = await runRb(['run', '--goal', 'fixture', '--no-wait'], { RB_URL: s.url });
    assert.notStrictEqual(r.code, 0, `expected non-zero, got ${r.code} out=${r.out}`);
  } finally { s.srv.close(); }
});

test('cli: network error (connection refused) -> non-zero exit (INT-04)', async () => {
  const srv = http.createServer(() => {});
  await new Promise((res) => srv.listen(0, '127.0.0.1', res));
  const port = srv.address().port;
  await new Promise((res) => srv.close(res));
  const r = await runRb(['health'], { RB_URL: `http://127.0.0.1:${port}` });
  assert.notStrictEqual(r.code, 0, `expected non-zero, got ${r.code}`);
});

test('cli: smoke run failure (status!=accepted) -> non-zero; accepted -> 0 (INT-04)', async () => {
  const bad = await stubServer((req, res) => jsonRes(res, 200, { runId: 'r1', status: 'failed', iterations: [] }));
  try {
    const r = await runRb(['smoke'], { RB_URL: bad.url });
    assert.notStrictEqual(r.code, 0, `smoke failure should exit non-zero, got ${r.code}`);
  } finally { bad.srv.close(); }
  const okSrv = await stubServer((req, res) => jsonRes(res, 200, { runId: 'r1', status: 'accepted', iterations: [] }));
  try {
    const r = await runRb(['smoke'], { RB_URL: okSrv.url });
    assert.strictEqual(r.code, 0, r.err);
  } finally { okSrv.srv.close(); }
});

test('cli: --no-wait rejected submission (status=error) -> non-zero; queued -> 0 (INT-04)', async () => {
  const bad = await stubServer((req, res) => jsonRes(res, 200, { runId: 'r1', status: 'error', error: 'queue_full' }));
  try {
    const r = await runRb(['run', '--goal', 'x', '--no-wait'], { RB_URL: bad.url });
    assert.notStrictEqual(r.code, 0, `rejected submit should exit non-zero, got ${r.code}`);
  } finally { bad.srv.close(); }
  const okSrv = await stubServer((req, res) => jsonRes(res, 200, { runId: 'r1', status: 'queued' }));
  try {
    const r = await runRb(['run', '--goal', 'x', '--no-wait'], { RB_URL: okSrv.url });
    assert.strictEqual(r.code, 0, r.err);
  } finally { okSrv.srv.close(); }
});

test('cli: RB_NESTED=1 -> POST /runs body.nested===true; unset -> absent (INT-02)', async () => {
  const s = await stubServer((req, res) => jsonRes(res, 200, { runId: 'r1', status: 'queued' }));
  try {
    const r1 = await runRb(['run', '--goal', 'x', '--no-wait'], { RB_URL: s.url, RB_NESTED: '1' });
    assert.strictEqual(r1.code, 0, r1.err);
    const b1 = JSON.parse(s.seen.find((c) => c.url.startsWith('/runs')).body);
    assert.strictEqual(b1.nested, true);
    assert.strictEqual(b1.negativeProvider, 'local', 'nested /runs must not re-enter OAuth');
    const r2 = await runRb(['run', '--goal', 'x', '--no-wait'], { RB_URL: s.url });
    assert.strictEqual(r2.code, 0, r2.err);
    const b2 = JSON.parse(s.seen.filter((c) => c.url.startsWith('/runs'))[1].body);
    assert.ok(!('nested' in b2), 'nested must be absent without RB_NESTED');
  } finally { s.srv.close(); }
});

test('mcp: HTTP backend non-2xx -> isError:true tool result (INT-04)', async () => {
  const s = await stubServer((req, res) => { res.writeHead(500); res.end('oops'); });
  try {
    const res = await handleRpc(rpc('tools/call', { name: 'rb_metrics', arguments: {} }), createHttpBackend(s.url));
    assert.strictEqual(res.result.isError, true);
    assert.ok(res.result.content[0].text.includes('500'), res.result.content[0].text);
  } finally { s.srv.close(); }
});

test('mcp: nested run forces local negative and normal run preserves default (INT-02)', async () => {
  const previous = process.env.RB_NESTED;
  try {
    process.env.RB_NESTED = '1';
    const be = fakeBackend();
    await handleRpc(rpc('tools/call', { name: 'rb_run', arguments: { goal: 'fixture' } }), be);
    assert.strictEqual(be.calls[0][1].nested, true);
    assert.strictEqual(be.calls[0][1].negativeProvider, 'local');
    delete process.env.RB_NESTED;
    await handleRpc(rpc('tools/call', { name: 'rb_run', arguments: { goal: 'fixture' } }), be);
    assert.strictEqual(be.calls[1][1].nested, undefined);
    assert.strictEqual(be.calls[1][1].negativeProvider, undefined);
  } finally {
    if (previous === undefined) delete process.env.RB_NESTED; else process.env.RB_NESTED = previous;
  }
});

test('mcp: HTTP 200 run rejection isError, while queued/accepted and rb_get remain data (INT-04)', async () => {
  for (const status of ['error', 'failed', 'blocked', 'escalated', 'queued', 'accepted']) {
    const s = await stubServer((req, res) => jsonRes(res, 200, { runId: 'r1', status, error: status === 'error' ? 'queue_full' : undefined }));
    try {
      const res = await handleRpc(rpc('tools/call', { name: 'rb_run', arguments: { goal: 'fixture', wait: false } }), createHttpBackend(s.url));
      assert.strictEqual(res.result.isError === true, ['error', 'failed', 'blocked', 'escalated'].includes(status), status);
      assert.strictEqual(textOf(res.result).status, status, 'keep the structured failure reason');
    } finally { s.srv.close(); }
  }
  const get = await handleRpc(rpc('tools/call', { name: 'rb_get', arguments: { runId: 'r1' } }), fakeBackend());
  assert.notStrictEqual(get.result.isError, true, 'fetching a failed record is a successful read');
});

test('CLI/MCP HTTP errors expose status but do not echo backend body', async () => {
  const marker = 'S5_PRIVATE_RESPONSE_SENTINEL';
  const s = await stubServer((req, res) => jsonRes(res, 503, { message: marker }));
  try {
    const cli = await runRb(['run', '--goal', 'fixture', '--no-wait'], { RB_URL: s.url });
    assert.strictEqual(cli.code, 1);
    assert.ok(cli.err.includes('503'));
    assert.strictEqual(cli.err.includes(marker), false, 'raw backend body reached stderr');
    const mcp = await handleRpc(rpc('tools/call', { name: 'rb_metrics', arguments: {} }), createHttpBackend(s.url));
    assert.strictEqual(mcp.result.isError, true);
    assert.ok(mcp.result.content[0].text.includes('503'));
    assert.strictEqual(mcp.result.content[0].text.includes(marker), false, 'raw backend body reached MCP output');
  } finally { s.srv.close(); }
});
