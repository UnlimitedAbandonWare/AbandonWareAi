import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { appendFile, mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const script = fileURLToPath(new URL('./project_preview.mjs', import.meta.url));
const root = resolve(script, '../..');
const workspaces = ['abandonware-homepage', 'even-realities-g2', 'meta-ray-ban-display'];

function cli(cwd, ...args) {
  const result = spawnSync(process.execPath, [script, ...args], { cwd, encoding: 'utf8', timeout: 15_000 });
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(result.stdout);
}

async function stop(child) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  const ended = once(child, 'exit');
  child.kill();
  await ended;
}

async function launch(children, cwd, args) {
  const child = spawn(process.execPath, ['preview.mjs', 'serve', '--port', '0', ...args], { cwd });
  children.push(child);
  const ready = await new Promise((resolveReady, reject) => {
    child.once('error', reject);
    child.once('exit', code => reject(new Error('preview exited before ready: ' + code)));
    child.stderr.once('data', data => reject(new Error(String(data))));
    createInterface({ input: child.stdout }).once('line', line => resolveReady(JSON.parse(line)));
  });
  return { child, url: ready.url };
}

function read(url, path, options = {}) {
  return fetch(url + path, { redirect: 'manual', signal: AbortSignal.timeout(7000), ...options });
}

async function probe() {
  let releaseStream;
  const upstream = createServer((req, res) => {
    if (req.url === '/api/chat/stream?resume=1') {
      res.writeHead(200, { 'content-type': 'text/event-stream', 'x-chat-run-token': 'mock-run' });
      res.write('id: 7\ndata: first\n\n');
      releaseStream = () => res.end('id: 8\ndata: done\n\n');
      return;
    }
    const chunks = [];
    req.on('data', chunk => chunks.push(chunk));
    req.on('end', () => {
      res.writeHead(200, { 'content-type': 'application/json', 'set-cookie': ['one=1; Path=/', 'two=2; Path=/'] });
      res.end(JSON.stringify({
        path: req.url, method: req.method, body: Buffer.concat(chunks).toString(),
        surface: req.headers['x-awx-chat-surface'], display: req.headers['x-display-client'],
        forwarded: req.headers['x-forwarded-host'] ?? null,
      }));
    });
  });
  upstream.listen(0, '127.0.0.1');
  await once(upstream, 'listening');
  return { upstream, url: 'http://127.0.0.1:' + upstream.address().port, finish: () => releaseStream() };
}

test('three relocatable packages share one explicit upstream and restart independently', { timeout: 30_000 }, async t => {
  const isolated = await mkdtemp(join(tmpdir(), 'abw-project-preview-'));
  const children = [];
  let upstream;
  t.after(async () => {
    upstream?.closeAllConnections();
    upstream?.close();
    await Promise.all(children.map(stop));
    await rm(isolated, { recursive: true, force: true, maxRetries: 3 });
  });
  const builds = workspaces.map(name => cli(join(root, 'projects', name), 'build', '--out', join(isolated, name)));
  assert.deepEqual(builds.map(result => result.surface), workspaces);
  const api = await probe();
  upstream = api.upstream;
  const g2 = await launch(children, builds[1].artifact, ['--backend', api.url]);
  const meta = await launch(children, builds[2].artifact, ['--backend', api.url]);
  const home = await launch(children, builds[0].artifact, ['--backend', api.url, '--g2', g2.url, '--meta', meta.url]);

  assert.equal((await read(home.url, '/')).headers.get('location'), '/assets/services/index.html');
  assert.equal((await read(home.url, '/assets/services/styles.css')).status, 200);
  assert.equal((await read(home.url, '/chat')).headers.get('location'), api.url + '/chat');
  assert.equal((await read(home.url, '/assets/g2-hub/index.html?hangul=bitmap')).headers.get('location'),
    g2.url + '/assets/g2-hub/index.html?hangul=bitmap');
  assert.equal((await read(home.url, '/assets/display/meta/index.html')).headers.get('location'),
    meta.url + '/assets/display/meta/index.html');
  assert.equal((await read(g2.url, '/assets/g2-display/index.html')).status, 200);
  assert.equal((await read(meta.url, '/assets/display/meta/index.html')).status, 200);
  assert.equal((await read(meta.url, '/js/vendor/chat/marked-18.0.14.min.js')).status, 200);
  assert.equal((await read(meta.url, '/assets/g2-display/index.html')).status, 404);
  assert.equal((await read(g2.url, '/assets/display/meta/index.html')).status, 404);
  assert.notEqual(new URL(g2.url).hostname, new URL(meta.url).hostname);

  const g2Style = '/assets/g2-display/g2-dashboard.css';
  const metaStyle = '/assets/display/styles.css';
  await Promise.all([
    appendFile(join(builds[1].artifact, 'static', g2Style.slice(1)), '\n/* g2-only change */\n'),
    appendFile(join(builds[2].artifact, 'static', metaStyle.slice(1)), '\n/* meta-only change */\n'),
  ]);
  const [g2Css, metaCss] = await Promise.all([
    read(g2.url, g2Style).then(result => result.text()),
    read(meta.url, metaStyle).then(result => result.text()),
  ]);
  assert.match(g2Css, /g2-only change/);
  assert.doesNotMatch(g2Css, /meta-only change/);
  assert.match(metaCss, /meta-only change/);
  assert.doesNotMatch(metaCss, /g2-only change/);

  const text = '{"input":"fixture"}';
  const g2Reply = await read(g2.url, '/api/chat/sync', {
    method: 'POST', headers: { origin: g2.url, 'x-awx-chat-surface': 'g2-preview', 'x-forwarded-host': 'ignored' }, body: text,
  });
  assert.deepEqual(g2Reply.headers.getSetCookie(), ['one=1; Path=/', 'two=2; Path=/']);
  assert.deepEqual(await g2Reply.json(), {
    path: '/api/chat/sync', method: 'POST', body: text, surface: 'g2-preview', forwarded: null,
  });
  const metaReply = await read(meta.url, '/api/assist/display/lens/text', {
    method: 'POST', headers: { origin: meta.url, 'x-display-client': '1' }, body: text,
  });
  assert.deepEqual(await metaReply.json(), {
    path: '/api/assist/display/lens/text', method: 'POST', body: text, display: '1', forwarded: null,
  });
  assert.equal((await read(g2.url, '/api/assist/display/lens/text', { method: 'POST' })).status, 404);
  assert.equal((await read(meta.url, '/api/assist/display/lens/text')).status, 405);
  assert.equal((await read(meta.url, '/api/assist/display/lens/text', {
    method: 'POST', headers: { origin: g2.url },
  })).status, 403);
  assert.equal((await read(meta.url, '/api/settings/preferences')).status, 404);

  const stream = await read(g2.url, '/api/chat/stream?resume=1', { method: 'POST', body: text });
  assert.equal(stream.headers.get('x-chat-run-token'), 'mock-run');
  const reader = stream.body.getReader();
  assert.match(new TextDecoder().decode((await reader.read()).value), /id: 7/);
  api.finish();
  assert.match(new TextDecoder().decode((await reader.read()).value), /id: 8/);
  assert.equal((await reader.read()).done, true);

  await stop(g2.child);
  assert.equal((await read(meta.url, '/assets/display/meta/index.html')).status, 200);
  assert.equal((await read(home.url, '/assets/services/index.html')).status, 200);
  const restarted = await launch(children, builds[1].artifact, ['--backend', api.url]);
  assert.equal((await read(restarted.url, '/assets/g2-display/index.html')).status, 200);
  await new Promise((resolveClose, reject) => api.upstream.close(error => error ? reject(error) : resolveClose()));
  assert.equal((await read(restarted.url, '/api/chat/sync', { method: 'POST' })).status, 502);
  assert.equal((await read(meta.url, '/api/assist/display/lens/text', { method: 'POST' })).status, 502);
  assert.equal((await read(home.url, '/assets/services/index.html')).status, 200);
});
