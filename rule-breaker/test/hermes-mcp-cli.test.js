const test = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const http = require('node:http');
const path = require('node:path');
require('reflect-metadata');
const { Module } = require('@nestjs/common');
const { NestFactory } = require('@nestjs/core');
const { ConnectorsController } = require('../dist/connectors/connectors.controller');
const { CONNECTORS } = require('../dist/connectors/connectors');
const { TasksService } = require('../dist/tasks/tasks.service');
const { handleRpc } = require('../dist/cli/mcp-stdio');

const rb = path.join(__dirname, '..', 'dist', 'cli', 'rb.js');
const rpc = (id, method, params) => ({ jsonrpc: '2.0', id, method, params });
const toolCall = (id, name, args = {}) => rpc(id, 'tools/call', { name, arguments: args });
const payload = ({ result }) => JSON.parse(result.content[0].text);

async function withNestedEnv(value, action) {
  const previous = process.env.RB_NESTED;
  if (value === undefined) delete process.env.RB_NESTED;
  else process.env.RB_NESTED = value;
  try {
    return await action();
  } finally {
    if (previous === undefined) delete process.env.RB_NESTED;
    else process.env.RB_NESTED = previous;
  }
}

function runCli(args, base, input = '') {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [rb, ...args], {
      env: { ...process.env, RB_URL: base, RB_NESTED: '' },
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    child.stdout.setEncoding('utf8').on('data', (chunk) => { stdout += chunk; });
    child.stderr.setEncoding('utf8').on('data', (chunk) => { stderr += chunk; });
    child.on('error', reject);
    child.stdin.on('error', reject);
    child.on('close', (code) => resolve({ code, stdout, stderr }));
    child.stdin.end(input);
  });
}

async function loopback(t, respond) {
  const seen = [];
  const server = http.createServer(async (req, res) => {
    req.setEncoding('utf8');
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const call = { method: req.method, url: req.url, body: raw ? JSON.parse(raw) : undefined };
    seen.push(call);
    res.setHeader('content-type', 'application/json');
    res.end(JSON.stringify(respond(call)));
  });
  t.after(() => new Promise((resolve) => server.close(resolve)));
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  return { base: 'http://127.0.0.1:' + server.address().port, seen };
}

test('Hermes connector lists its instruction file and normalizes HTTP submissions', async (t) => {
  const submitted = [];
  const tasks = {
    submit(task) {
      submitted.push(task);
      return { runId: 'hermes-fixture', status: 'queued' };
    },
    async wait(runId) { return { runId, status: 'accepted' }; },
  };
  class FixtureModule {}
  Module({ controllers: [ConnectorsController], providers: [{ provide: TasksService, useValue: tasks }] })(FixtureModule);
  const app = await NestFactory.create(FixtureModule, { logger: false });
  t.after(() => app.close());
  await app.listen(0, '127.0.0.1');
  const base = await app.getUrl();

  await withNestedEnv(undefined, async () => {
    const list = await (await fetch(base + '/connectors')).json();
    const hermes = list.find((connector) => connector.name === 'hermes');
    assert.equal(hermes?.instructionFile, 'integrations/hermes/SKILL.md');
    assert.match(hermes.cli, /--source hermes/);

    const post = async (body = {}, headers = {}, query = '') => {
      const response = await fetch(base + '/connectors/hermes/runs' + query, {
        method: 'POST',
        headers: { 'content-type': 'application/json', ...headers },
        body: JSON.stringify({ goal: 'fixture', ...body }),
      });
      assert.equal(response.status, 201);
      return { task: submitted.at(-1), response: await response.json() };
    };
    const normal = await post();
    assert.deepEqual(normal.response, { runId: 'hermes-fixture', status: 'queued' });
    assert.equal(normal.task.source, 'hermes');
    assert.equal(normal.task.requester, 'hermes');
    assert.equal(normal.task.mode, 'dry');
    assert.equal(normal.task.maxIterations, undefined);
    assert.equal(normal.task.negativeProvider, undefined);
    assert.equal(normal.task.nested, false);

    const capped = await post({ requester: 'fixture-user', maxIterations: 99, mode: 'live' }, {}, '?wait=true');
    assert.equal(capped.task.requester, 'fixture-user');
    assert.equal(capped.task.maxIterations, 6);
    assert.equal(capped.task.mode, 'live');
    assert.deepEqual(capped.response, { runId: 'hermes-fixture', status: 'accepted' });
    assert.equal((await post({ maxIterations: -9 })).task.maxIterations, 1);
    assert.equal((await post({ maxIterations: 3 })).task.maxIterations, 3);

    const nested = [
      await post({ nested: true }),
      await post({}, { 'x-rb-nested': '1' }),
      await withNestedEnv('1', () => post()),
    ];
    for (const { task } of nested) {
      assert.equal(task.nested, true);
      assert.equal(task.negativeProvider, 'local');
    }
  });
});

test('Hermes normalizer sets the nested flag and forces local negative directly', async () => {
  const hermes = CONNECTORS.find((connector) => connector.name === 'hermes');
  assert.ok(hermes);
  await withNestedEnv(undefined, () => {
    const task = hermes.normalize({ goal: 'fixture', nested: true });
    assert.equal(task.nested, true);
    assert.equal(task.negativeProvider, 'local');
  });
  await withNestedEnv('1', () => {
    const task = hermes.normalize({ goal: 'fixture' });
    assert.equal(task.nested, true);
    assert.equal(task.negativeProvider, 'local');
  });
});

test('Hermes CLI help advertises --source hermes', async () => {
  const result = await runCli([], 'http://127.0.0.1:1');
  assert.equal(result.code, 0, result.stderr);
  assert.match(result.stdout, /--source [^\s]*\bhermes\b/);
});

test('Hermes CLI preserves exit codes and optional verification fields in brief output', async (t) => {
  const records = {
    verified: { status: 'accepted', solVerified: true },
    failed: { status: 'failed', solVerified: false, failureCategory: 'test_failed' },
    legacy: { status: 'accepted' },
  };
  const server = await loopback(t, ({ body }) => ({
    runId: 'hermes-cli', iterations: [], ...records[body.goal],
  }));

  for (const [goal, record] of Object.entries(records)) {
    const result = await runCli(['run', '--source', 'hermes', '--goal', goal], server.base);
    assert.equal(result.code, record.status === 'accepted' ? 0 : 1, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout), { runId: 'hermes-cli', iterations: 0, ...record });
    assert.deepEqual(server.seen.at(-1), {
      method: 'POST',
      url: '/runs?wait=true',
      body: { goal, mode: 'dry', source: 'hermes', negativeProvider: 'auto' },
    });
  }
});

test('MCP advertises health and runs tools over real JSON-RPC stdio', async (t) => {
  const health = { ok: true, queue: { active: 0 } };
  const run = { runId: 'mcp-fixture', status: 'accepted' };
  const server = await loopback(t, ({ url }) => url === '/health' ? health : run);
  const messages = [
    rpc(1, 'tools/list'),
    toolCall(2, 'rb_health'),
    toolCall(3, 'rb_run', { goal: 'stdio fixture' }),
  ];
  const result = await runCli(['mcp'], server.base, messages.map((message) => JSON.stringify(message) + '\n').join(''));
  assert.equal(result.code, 0, result.stderr);
  const lines = result.stdout.trim().split('\n').map(JSON.parse);
  assert.equal(lines.length, messages.length);
  for (const line of lines) assert.equal(line.jsonrpc, '2.0');
  const replies = new Map(lines.map((reply) => [reply.id, reply]));
  const tools = replies.get(1).result.tools;
  assert.deepEqual(tools.map((tool) => tool.name).sort(), ['rb_get', 'rb_health', 'rb_metrics', 'rb_run']);
  assert.deepEqual(tools.find((tool) => tool.name === 'rb_health').inputSchema, { type: 'object', properties: {} });
  assert.deepEqual(payload(replies.get(2)), health);
  assert.deepEqual(payload(replies.get(3)), run);
  assert.deepEqual(server.seen.sort((a, b) => a.url.localeCompare(b.url)), [
    { method: 'GET', url: '/health', body: undefined },
    { method: 'POST', url: '/runs?wait=true', body: { goal: 'stdio fixture', source: 'mcp', mode: 'dry' } },
  ]);
});

test('MCP rb_health falls back for a custom backend without health', async () => {
  const unused = async () => { throw new Error('unexpected backend call'); };
  const reply = await handleRpc(toolCall(1, 'rb_health'), { run: unused, get: unused, metrics: unused });
  assert.notEqual(reply.result.isError, true);
  assert.deepEqual(payload(reply), { ok: true });
});
