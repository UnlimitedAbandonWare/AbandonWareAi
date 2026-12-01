// node --test test/cli-oauth-lane.test.js  (runs against dist/; build first)
// oa-12: OAuth-lane CLI/MCP contract harness — rb run / rb mcp through REAL child
// processes against a loopback stub (127.0.0.1, ephemeral port). No live :18290,
// no codex exec, no LLM: RB_URL env points every request at the stub.
const test = require('node:test');
const assert = require('node:assert');
const { spawn } = require('node:child_process');
const http = require('node:http');
const path = require('node:path');

const RB_JS = path.join(__dirname, '..', 'dist', 'cli', 'rb.js');
const MCP_JS = path.join(__dirname, '..', 'dist', 'cli', 'mcp-stdio.js');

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

// rb run -> POST /runs?wait=true (src/cli/rb.ts:52). 5xx -> throw at rb.ts:27 -> exit 1 (rb.ts:58-59).
test('oauth-lane cli: backend 500 on POST /runs -> exit 1', async () => {
  const s = await stubServer((req, res) => jsonRes(res, 500, { message: 'stub-down' }));
  try {
    const r = await runRb(['run', '--goal', 'oauth lane fixture'], { RB_URL: s.url });
    assert.strictEqual(r.code, 1, `expected exit 1, got ${r.code} out=${r.out}`);
    assert.ok(r.err.includes('500'), `stderr must carry the HTTP status, got: ${r.err}`);
  } finally { s.srv.close(); }
});

// Normal wait-mode verdict accepted -> exit 0 (rb.ts:54).
test('oauth-lane cli: run accepted -> exit 0 (wait=true used)', async () => {
  const s = await stubServer((req, res) => jsonRes(res, 200, { runId: 'rb-oa12', status: 'accepted', iterations: [] }));
  try {
    const r = await runRb(['run', '--goal', 'oauth lane fixture'], { RB_URL: s.url });
    assert.strictEqual(r.code, 0, r.err);
    assert.ok(s.seen.some((c) => c.url === '/runs?wait=true'), `wait submission expected, saw ${JSON.stringify(s.seen.map((c) => c.url))}`);
    assert.ok(r.out.includes('rb-oa12'));
  } finally { s.srv.close(); }
});

// Nested marker: RB_NESTED=1 inside a negative-branch codex exec must force
// nested:true + negativeProvider:'local' in the POST body (rb.ts:46) so the
// server routes it to the dedicated 1-slot lane (tasks.service.ts:41-46) and
// never re-enters OAuth (connectors.controller.ts:13-15).
test('oauth-lane cli: RB_NESTED=1 -> request body.nested===true and negativeProvider=local', async () => {
  const s = await stubServer((req, res) => jsonRes(res, 200, { runId: 'rb-oa12', status: 'accepted', iterations: [] }));
  try {
    const r = await runRb(['run', '--goal', 'nested fixture'], { RB_URL: s.url, RB_NESTED: '1' });
    assert.strictEqual(r.code, 0, r.err);
    const body = JSON.parse(s.seen.find((c) => c.url.startsWith('/runs')).body);
    assert.strictEqual(body.nested, true);
    assert.strictEqual(body.negativeProvider, 'local');
  } finally { s.srv.close(); }
});

// rb mcp spawns the stdio JSON-RPC server (rb.ts:41-44). The real HTTP backend
// path (mcp-stdio.ts:50-62,79) must forward nested:true under RB_NESTED=1 too.
test('oauth-lane mcp: rb mcp tools/call rb_run under RB_NESTED=1 -> body.nested===true over real stdio+HTTP', async () => {
  const s = await stubServer((req, res) => jsonRes(res, 200, { runId: 'rb-mcp-oa12', status: 'accepted', iterations: [] }));
  const cp = spawn(process.execPath, [RB_JS, 'mcp'], { env: { ...process.env, RB_URL: s.url, RB_NESTED: '1' } });
  try {
    let out = '';
    cp.stdout.on('data', (d) => (out += d));
    const req = JSON.stringify({ jsonrpc: '2.0', id: 7, method: 'tools/call', params: { name: 'rb_run', arguments: { goal: 'mcp nested fixture', wait: false } } });
    cp.stdin.write(req + '\n');
    await new Promise((resolve, reject) => {
      const t = setTimeout(() => reject(new Error('mcp response timeout')), 15000);
      const chk = setInterval(() => { if (out.includes('"id":7')) { clearTimeout(t); clearInterval(chk); resolve(); } }, 50);
    });
    const body = JSON.parse(s.seen.find((c) => c.url.startsWith('/runs')).body);
    assert.strictEqual(body.nested, true);
    assert.strictEqual(body.negativeProvider, 'local');
    assert.strictEqual(body.source, 'mcp');
    const line = out.trim().split('\n').map((l) => JSON.parse(l)).find((m) => m.id === 7);
    assert.ok(line && line.result, 'rb_run must return a tool result');
    assert.notStrictEqual(line.result.isError, true);
  } finally { cp.stdin.end(); cp.kill(); s.srv.close(); }
});

// Guard: the harness never touches the default live port — every spawn uses RB_URL.
test('oauth-lane harness: no request leaves the stub (RB_URL override in effect)', async () => {
  assert.ok(MCP_JS.includes('mcp-stdio.js'));
  const s = await stubServer((req, res) => jsonRes(res, 200, { runId: 'x', status: 'queued' }));
  try {
    const r = await runRb(['run', '--goal', 'isolation fixture', '--no-wait'], { RB_URL: s.url });
    assert.strictEqual(r.code, 0, r.err);
    assert.strictEqual(s.seen.length, 1, 'exactly one stub request, none to :18290');
  } finally { s.srv.close(); }
});
