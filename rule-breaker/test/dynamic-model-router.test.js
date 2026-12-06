// node --test test/dynamic-model-router.test.js  (runs against dist/; npm build first)
const test = require('node:test');
const assert = require('node:assert/strict');
const {
  WORKLOAD_PROFILES,
  createDynamicModelRouter,
  selectWorkloadModel,
  verifyContextHandoffPacketLossless,
} = require('../dist/reasoning/dynamic-model-router');

const EXPECTED_PROFILE_ROUTES = {
  trivial_single: { model: 'qwen3.5:9b', provider: 'ollama', tier: 'local', capability: 'single_pass' },
  external_grounding: { model: 'qwen3.5:9b', provider: 'ollama', tier: 'local', capability: 'external_grounding' },
  hypothesis_dual: { model: 'qwen3.6-27b-coding:q4_k_m', provider: 'ollama', tier: 'mid', capability: 'dual_hypothesis' },
  complex_sol_deep: { model: 'gpt-6.2-sol', provider: 'codex-oauth', tier: 'high', capability: 'deep_reasoning' },
  conflict_sol_cross_verify: { model: 'gpt-6.2-sol', provider: 'codex-oauth', tier: 'high', capability: 'cross_verify' },
  over_refusal_remediation: { model: 'qwen3.6-27b-coding:q4_k_m', provider: 'ollama', tier: 'mid', capability: 'over_refusal_remediation' },
  local_private_locked: { model: 'qwen3.6-27b-coding:q4_k_m', provider: 'ollama', tier: 'mid', capability: 'local_only' },
};

test('router exposes exactly the seven required workload profiles', () => {
  assert.deepEqual([...WORKLOAD_PROFILES].sort(), Object.keys(EXPECTED_PROFILE_ROUTES).sort());
});

test('adaptive baseline route covers every workload profile with a complete no-retry receipt', () => {
  for (const [profile, expected] of Object.entries(EXPECTED_PROFILE_ROUTES)) {
    const receipt = selectWorkloadModel(profile);
    assert.equal(receipt.workloadProfile, profile);
    assert.equal(receipt.selectedModel, expected.model, profile);
    assert.equal(receipt.selectedProvider, expected.provider, profile);
    assert.equal(receipt.selectedTier, expected.tier, profile);
    assert.ok(receipt.capabilities.includes(expected.capability), profile);
    assert.equal(typeof receipt.requestedModel, 'string');
    assert.equal(typeof receipt.routingReason, 'string');
    assert.ok(receipt.routingReason.length > 20);
    assert.ok(Array.isArray(receipt.fallbackPath));
    assert.deepEqual(receipt.nonRetryStatuses, [401, 403, 429]);
    assert.equal(receipt.retryOnAuthOrRateLimit, false);
    assert.equal(receipt.authOrRateLimitPolicy, 'no_retry');
    assert.equal(receipt.fallbackEnabled, false);
    assert.equal(receipt.paidAutoFallback, false);
    assert.deepEqual(receipt.fallbacks, []);
    assert.deepEqual(receipt.neverUse, ['groq', 'duckduckgo']);
  }
});

test('localOnly strictly fences high-tier SOL routes to a loopback local model', () => {
  for (const profile of ['complex_sol_deep', 'conflict_sol_cross_verify']) {
    const receipt = selectWorkloadModel(profile, { localOnly: true, requestedModel: 'gpt-6.2-sol' });
    assert.equal(receipt.requestedModel, 'gpt-6.2-sol', profile);
    assert.equal(receipt.selectedModel, 'qwen3.6-27b-coding:q4_k_m', profile);
    assert.equal(receipt.selectedProvider, 'ollama', profile);
    assert.equal(receipt.selectedTier, 'mid', profile);
    assert.equal(receipt.localOnly, true, profile);
    assert.equal(receipt.privacyFenceApplied, true, profile);
    assert.equal(receipt.privacyFenceReason, 'local_only_high_tier_fence', profile);
    assert.equal(receipt.selectedEndpointPrivacySafe, true, profile);
    assert.deepEqual(receipt.fallbackPath, ['codex-oauth:gpt-6.2-sol', 'ollama:qwen3.6-27b-coding:q4_k_m'], profile);
    assert.equal(receipt.fallbackHops.length, 1, profile);
    assert.match(receipt.routingReason, /localOnly privacy fence/, profile);
  }
});

test('local_private_locked cannot be escalated out of loopback execution', () => {
  const receipt = selectWorkloadModel('local_private_locked', {
    requestedModel: 'codex-oauth:gpt-6.2-sol',
    signals: { repeatedFailure: true, complexContradiction: true },
  });
  assert.equal(receipt.localOnly, true);
  assert.equal(receipt.selectedProvider, 'ollama');
  assert.equal(receipt.selectedEndpointPrivacySafe, true);
  assert.notEqual(receipt.selectedProvider, 'codex-oauth');
  assert.equal(receipt.selectedModel, 'qwen3.6-27b-coding:q4_k_m');
  assert.match(receipt.routingReason, /local_private_locked/);
});

test('explicit remote request on private work is recorded as privacy-fenced even without escalation signals', () => {
  const receipt = selectWorkloadModel('local_private_locked', { requestedModel: 'gpt-6.2-sol' });
  assert.equal(receipt.localOnly, true);
  assert.equal(receipt.privacyFenceApplied, true);
  assert.equal(receipt.privacyFenceReason, 'local_only_high_tier_fence');
  assert.equal(receipt.selectedProvider, 'ollama');
  assert.deepEqual(receipt.fallbackPath, ['codex-oauth:gpt-6.2-sol', 'ollama:qwen3.6-27b-coding:q4_k_m']);
  assert.match(receipt.fallbackHops[0].reason, /local_only_high_tier_fence/);
});

test('adaptive profile selection can override an explicit model request for cost and workload fit', () => {
  const receipt = selectWorkloadModel('trivial_single', { requestedModel: 'gpt-6.2-sol' });
  assert.equal(receipt.requestedModel, 'gpt-6.2-sol');
  assert.equal(receipt.selectedModel, 'qwen3.5:9b');
  assert.equal(receipt.selectedTier, 'local');
  assert.equal(receipt.localOnly, false);
  assert.equal(receipt.privacyFenceApplied, false);
  assert.deepEqual(receipt.fallbackPath, ['codex-oauth:gpt-6.2-sol', 'ollama:qwen3.5:9b']);
  assert.equal(receipt.fallbackHops[0].reason, 'adaptive_workload_profile');
});

test('escalation signals adapt a dual-hypothesis workload to the SOL high tier', () => {
  const receipt = selectWorkloadModel('hypothesis_dual', { signals: { complexContradiction: true } });
  assert.equal(receipt.selectedTier, 'high');
  assert.equal(receipt.selectedModel, 'gpt-6.2-sol');
  assert.ok(receipt.triggers.includes('complex_contradiction'));
});

test('HTTP 401/403/429 failure evidence degrades high-tier selection without any retry', () => {
  for (const status of [401, 403, 429]) {
    const receipt = selectWorkloadModel('complex_sol_deep', {
      priorFailureCauses: [`provider failed with HTTP ${status}`],
    });
    assert.equal(receipt.authOrRateLimitNoRetry, true, String(status));
    assert.equal(receipt.selectedProvider, 'ollama', String(status));
    assert.equal(receipt.selectedTier, 'mid', String(status));
    assert.equal(receipt.retryOnAuthOrRateLimit, false, String(status));
    assert.equal(receipt.paidAutoFallback, false, String(status));
    assert.ok(receipt.triggers.includes('provider_auth_or_rate_limit_no_retry'), String(status));
    assert.match(receipt.routingReason, /terminal/, String(status));
  }
});

test('ContextHandoffPacket is lossless, immutable with respect to later input mutation, and verifiable', () => {
  const router = createDynamicModelRouter({ now: () => '2026-12-06T00:00:00.000Z' });
  const task = {
    id: 'task-dynamic-router-test',
    goal: 'compare two implementation hypotheses',
    context: 'nested context must survive the handoff',
    testCommand: 'node --test test/dynamic-model-router.test.js',
    mode: 'dry',
    source: 'cli',
    createdAt: '2026-12-06T00:00:00.000Z',
  };
  const payload = {
    nested: { alpha: [1, { beta: true }], absentValue: undefined },
    note: 'preserve every field',
  };
  const expectedPayload = structuredClone(payload);
  const iterations = [{ n: 1, modelTier: 'mid' }];
  const evidence = [{ kind: 'test', ok: true, summary: 'fixture evidence', exitCode: 0 }];
  const input = {
    task,
    payload,
    iterations,
    evidence,
    metadata: { owner: 'dynamic-router-test', sequence: 1 },
  };
  const { packet, receipt } = router.route({ ...input, profile: 'hypothesis_dual' });

  assert.equal(packet.schemaVersion, 'rb.context-handoff.v1');
  assert.equal(packet.workloadProfile, 'hypothesis_dual');
  assert.equal(packet.goal, task.goal);
  assert.equal(packet.context, task.context);
  assert.equal(packet.testCommand, task.testCommand);
  assert.deepEqual(packet.payload, expectedPayload);
  assert.notEqual(packet.payload, payload);
  assert.notEqual(packet.iterations, iterations);
  assert.deepEqual(packet.iterations, iterations);
  assert.deepEqual(packet.evidence, evidence);
  assert.equal(packet.createdAt, '2026-12-06T00:00:00.000Z');
  assert.equal(packet.lossless.verified, true);
  assert.match(packet.lossless.sourceHash, /^[a-f0-9]{64}$/);
  assert.equal(packet.lossless.sourceHash, packet.lossless.handoffHash);
  assert.notEqual(packet.routing, receipt);
  assert.deepEqual(packet.routing, receipt);
  assert.equal(verifyContextHandoffPacketLossless(packet), true);

  payload.nested.alpha[0] = 999;
  payload.note = 'mutated after handoff';
  iterations[0].modelTier = 'high';
  evidence[0].ok = false;
  assert.deepEqual(packet.payload, expectedPayload);
  assert.equal(packet.iterations[0].modelTier, 'mid');
  assert.equal(packet.evidence[0].ok, true);
  assert.equal(verifyContextHandoffPacketLossless(packet), true);
});

test('packet mutation is detected by the lossless receipt verifier', () => {
  const { packet } = createDynamicModelRouter().route({ profile: 'trivial_single', payload: { value: 1 } });
  assert.equal(verifyContextHandoffPacketLossless(packet), true);
  packet.payload.value = 2;
  assert.equal(verifyContextHandoffPacketLossless(packet), false);
});

test('sensitive local-only packets are marked local-only and never select a remote provider', () => {
  const { packet, receipt } = createDynamicModelRouter().route({
    profile: 'local_private_locked',
    sensitive: true,
    goal: 'private local fixture analysis',
    payload: { privateFixture: true },
  });
  assert.equal(receipt.localOnly, true);
  assert.equal(receipt.selectedEndpointPrivacySafe, true);
  assert.equal(packet.privacy.transferScope, 'local_only');
  assert.equal(packet.privacy.remoteForbidden, true);
  assert.equal(packet.privacy.remoteProviderAllowed, false);
  assert.equal(packet.privacy.remoteProviderSelected, false);
  assert.equal(packet.privacy.redactionRequired, true);
});

test('unknown workload profiles and privacy-unsafe custom catalogs fail closed', () => {
  assert.throws(() => selectWorkloadModel('not_a_real_profile'), /unknown_workload_profile/);
  assert.throws(() => selectWorkloadModel('trivial_single', { localOnly: true }, {
    models: {
      local: { provider: 'codex-oauth', model: 'gpt-6.2-sol' },
      mid: { provider: 'codex-oauth', model: 'gpt-6.2-sol' },
      high: { provider: 'codex-oauth', model: 'gpt-6.2-sol' },
    },
  }), /local_only_no_safe_model_route/);
});
