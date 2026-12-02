'use strict';
// g2-agent-draft.test.cjs — G2 BYOA 연결 메타데이터/초안 정합성 단위 테스트.
// SSOT: docs/kb/2026-11-09-even-g2-byoa-agent-url-spec.md (endpointPath 규격
// '/v1/chat/completions', 기존 '/api/chat/sync' 호환). 서버 실구현 리터럴과
// g2-connect / g2-agent 프런트 수용 규격이 같은 값을 가리키는지 검증한다.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

const CONTROLLER_SRC = 'main/java/com/example/lms/api/EvenAgentConnectionController.java';
const GATEWAY_SRC = 'main/java/com/example/lms/device/DeviceSurfaceGatewayService.java';
const CONNECT_APP_SRC = 'main/resources/static/assets/g2-connect/app.js';
const AGENT_CONFIG_SRC = 'main/resources/static/assets/g2-agent/config.js';

const G2AgentConfig = require(path.join(ROOT, AGENT_CONFIG_SRC));

// 프런트(g2-connect/app.js)와 동일한 수용 집합. 새 규격 또는 기존 호환 경로.
const SPEC_ENDPOINT_PATHS = new Set(['/v1/chat/completions', '/api/chat/sync']);

function extractGetMappingPath(src) {
  const m = src.match(/@GetMapping\(\s*value\s*=\s*"([^"]+)"/);
  assert.ok(m, 'controller must declare a @GetMapping value');
  return m[1];
}

function extractPayloadString(src, key) {
  const start = src.indexOf('evenConnectionPayload() {');
  assert.ok(start >= 0, 'gateway must define evenConnectionPayload()');
  const body = src.slice(start);
  const m = body.match(new RegExp('out\\.put\\("' + key + '",\\s*"([^"]+)"\\)'));
  assert.ok(m, 'payload builder must set "' + key + '"');
  return m[1];
}

test('controller exposes the public even-agent-connection route and delegates to the gateway', () => {
  const controller = read(CONTROLLER_SRC);
  assert.equal(extractGetMappingPath(controller), '/api/public/g2/even-agent-connection');
  assert.match(controller, /evenConnectionPayload\(\)/,
    'controller must serve the shared gateway payload so endpointPath stays single-sourced');
});

test('server endpointPath literal matches the BYOA spec (/v1/chat/completions or /api/chat/sync)', () => {
  const gateway = read(GATEWAY_SRC);
  const endpointPath = extractPayloadString(gateway, 'endpointPath');
  assert.ok(SPEC_ENDPOINT_PATHS.has(endpointPath),
    `endpointPath ${endpointPath} must be one of ${[...SPEC_ENDPOINT_PATHS].join(', ')}`);
});

test('g2-connect client accepts the exact endpointPath the server advertises', () => {
  const gateway = read(GATEWAY_SRC);
  const serverPath = extractPayloadString(gateway, 'endpointPath');
  const app = read(CONNECT_APP_SRC);
  const accepted = new Set();
  for (const m of app.matchAll(/data\.endpointPath !== '([^']+)'/g)) accepted.add(m[1]);
  assert.ok(accepted.size >= 1, 'g2-connect must enumerate accepted endpointPath values');
  for (const p of accepted) assert.ok(SPEC_ENDPOINT_PATHS.has(p), `client accepts non-spec path ${p}`);
  assert.ok(accepted.has(serverPath),
    `client accepted paths ${[...accepted].join(', ')} must include server value ${serverPath}`);
});

test('schemaVersion, settingsPath and suggestedName literals match the client contract', () => {
  const gateway = read(GATEWAY_SRC);
  const app = read(CONNECT_APP_SRC);
  assert.equal(extractPayloadString(gateway, 'schemaVersion'), 'awx.g2.even-agent-connection.v1');
  assert.ok(app.includes("data.schemaVersion !== 'awx.g2.even-agent-connection.v1'"));
  assert.equal(extractPayloadString(gateway, 'settingsPath'), '/assets/g2-agent/index.html');
  assert.ok(app.includes("data.settingsPath !== '/assets/g2-agent/index.html'"));
  assert.equal(extractPayloadString(gateway, 'suggestedName'), 'AbandonWare AI');
  assert.ok(app.includes("data.suggestedName !== 'AbandonWare AI'"));
  assert.ok(/out\.put\("answerBudgetMs",\s*\d+\)/.test(gateway), 'answerBudgetMs must be numeric');
});

test('G2AgentConfig.createDraft emits a spec-compliant full URL', () => {
  const draft = G2AgentConfig.createDraft('https://demo1.example');
  assert.equal(draft, 'https://demo1.example/api/chat/sync');
  const pathname = new URL(draft).pathname;
  assert.ok(SPEC_ENDPOINT_PATHS.has(pathname));
  assert.equal(G2AgentConfig.validateEndpoint(draft).ok, true);
});

test('G2AgentConfig validates every endpointPath the server may advertise', () => {
  const gateway = read(GATEWAY_SRC);
  const serverPath = extractPayloadString(gateway, 'endpointPath');
  for (const p of SPEC_ENDPOINT_PATHS) {
    const endpoint = 'https://demo1.example' + p;
    const res = G2AgentConfig.validateEndpoint(endpoint);
    assert.equal(res.ok, true, `validateEndpoint must accept ${endpoint}`);
    assert.equal(res.endpoint, endpoint);
  }
  assert.equal(G2AgentConfig.validateEndpoint('https://demo1.example' + serverPath).ok, true);
});

test('G2AgentConfig profile round-trip and rejection of invalid endpoints', () => {
  const profile = G2AgentConfig.createProfile('내 G2 에이전트', 'https://demo1.example/v1/chat/completions');
  assert.equal(profile.version, 1);
  assert.equal(profile.name, '내 G2 에이전트');
  assert.equal(profile.endpoint, 'https://demo1.example/v1/chat/completions');
  const decoded = G2AgentConfig.decodeProfile(JSON.stringify(profile));
  assert.deepEqual({ version: decoded.version, name: decoded.name, endpoint: decoded.endpoint },
    { version: 1, name: '내 G2 에이전트', endpoint: 'https://demo1.example/v1/chat/completions' });
  for (const bad of ['https://demo1.example/api/legacy', 'notaurl',
      'https://demo1.example/v1/chat/completions?x=1', 'ftp://demo1.example/v1/chat/completions']) {
    assert.equal(G2AgentConfig.validateEndpoint(bad).ok, false, `must reject ${bad}`);
    assert.throws(() => G2AgentConfig.createProfile('x', bad), /INVALID_ENDPOINT/);
  }
});
