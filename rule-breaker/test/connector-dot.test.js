// node --test test/connector-dot.test.js  (runs against dist/; `npm test` builds first)
const test = require('node:test');
const assert = require('node:assert');
const { dotConnector, channelLine, sanitizeItem } = require('../dist/connectors/dot.connector');

// secret-gate.service.ts SECRET_PATTERNS와 동일한 형태 — 채널 한 줄에 비밀값이 새면 안 된다.
const SECRET_RES = [
  /\b(pass(word)?|pwd|passwd)\s*[:=]\s*\S+/i,
  /\b[a-z][a-z0-9+.-]*:\/\/[^\s:/@]+:[^\s@]+@[^\s]+/i,
  /\bsk-[A-Za-z0-9_-]{16,}/,
  /\bAIza[0-9A-Za-z_-]{20,}/,
  /\bBearer\s+[A-Za-z0-9._-]{16,}/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/,
];
const noSecret = (s) => SECRET_RES.every((re) => !re.test(s));

const run = (over = {}) => ({
  runId: 'r-2026-11-10-001',
  status: 'accepted',
  iterations: [],
  startedAt: '2026-11-10T00:00:00Z',
  task: { id: 'judge-flaky-login', goal: 'judge item', mode: 'dry', source: 'dot', createdAt: '2026-11-10T00:00:00Z' },
  ...over,
});

test('dot connector: normalize sets source=dot', () => {
  const t = dotConnector.normalize({ goal: 'judge item X', mode: 'dry' });
  assert.strictEqual(t.source, 'dot');
  assert.strictEqual(t.goal, 'judge item X');
  assert.strictEqual(t.requester, 'dot');
  assert.strictEqual(t.mode, 'dry');
  assert.strictEqual(dotConnector.normalize({ goal: 'g', mode: 'live' }).mode, 'live');
});

test('dot connector: channelLine matches channel format, <=300 chars, no secrets', () => {
  const line = channelLine(run());
  assert.ok(line.startsWith('dot -> grok | RB_RUN | '));
  assert.match(line, /\| runId=r-2026-11-10-001 status=accepted \| /);
  assert.ok(line.endsWith('var\\rb-judge-flaky-login.json'));
  assert.ok(line.length <= 300);
  assert.ok(noSecret(line));
});

test('dot connector: channelLine explicit item + oversized item stays <=300 and clean', () => {
  const line = channelLine(run({ runId: 'r2', status: 'failed' }), 'x'.repeat(500));
  assert.ok(line.length <= 300);
  assert.match(line, /\| runId=r2 status=failed \| /);
  assert.ok(noSecret(line));
});

test('dot connector: channelLine scrubs a secret smuggled inside item', () => {
  const line = channelLine(run(), 'probe sk-' + 'A'.repeat(30) + ' tail');
  assert.ok(noSecret(line));
  assert.ok(line.includes('[REDACTED]'));
});

test('dot connector: sanitizeItem strips path separators and spaces', () => {
  assert.strictEqual(sanitizeItem('..\\evil path/x y'), 'evil-path-x-y');
  assert.strictEqual(sanitizeItem(''), 'run');
});

test('dot connector: describeInbound advertises http, cli and DOT_RULEBREAKER.md', () => {
  const d = dotConnector.describeInbound();
  assert.ok(d.http.includes('/connectors/dot/runs'));
  assert.ok(d.cli.includes('--source dot'));
  assert.strictEqual(d.instructionFile, 'integrations/dot/DOT_RULEBREAKER.md');
});
