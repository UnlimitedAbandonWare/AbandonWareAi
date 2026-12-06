const test = require('node:test');
const assert = require('node:assert/strict');
const {
  EcosystemToolAdvisor,
  EcosystemToolAdvisorService,
  EcosystemAdvisor,
  ECOSYSTEM_CAPABILITIES,
  adviseEcosystemTools,
  analyzeEcosystemQuery,
  matchEcosystemCapabilities,
  getEcosystemCapabilityCatalog,
  createEcosystemToolAdvisor,
} = require('../dist/tools/ecosystem-tool-advisor');

const advisor = new EcosystemToolAdvisor();
const ids = (advice) => advice.recommendations.map((item) => item.capabilityId);

test('catalog covers the required reusable ecosystem capabilities without retired providers', () => {
  const catalog = getEcosystemCapabilityCatalog();
  const catalogIds = new Set(catalog.map((capability) => capability.id));
  for (const id of [
    'springboot-langchain4j-services',
    'hybrid-retriever-rag',
    'knowledge-graph-handler',
    'rule-breaker-mcp-stdio',
    'agent-connector-registry',
    'connector-antigravity',
    'connector-codex',
    'connector-dot',
    'connector-hermes',
    'devin-offload',
    'python-cli-helpers',
  ]) {
    assert.ok(catalogIds.has(id), id + ' must be in the exported catalog');
  }

  const mcp = catalog.find((capability) => capability.id === 'rule-breaker-mcp-stdio');
  const toolNames = mcp.entryPoints.filter((entry) => entry.type === 'mcp-tool').map((entry) => entry.name);
  assert.deepEqual(toolNames, ['rb_run', 'rb_get', 'rb_metrics', 'rb_health']);
  assert.ok(ECOSYSTEM_CAPABILITIES.length >= catalog.length);
  assert.equal(EcosystemToolAdvisorService, EcosystemToolAdvisor);
  assert.equal(EcosystemAdvisor, EcosystemToolAdvisor);
  assert.ok(createEcosystemToolAdvisor() instanceof EcosystemToolAdvisor);

  const serialized = JSON.stringify(catalog).toLowerCase();
  assert.equal(serialized.includes('groq'), false, 'retired Groq provider must not be recommended');
  assert.equal(serialized.includes('duckduckgo'), false, 'retired DuckDuckGo path must not be recommended');
});

test('hybrid retrieval and GraphRAG questions map to the existing retrieval owners', () => {
  const advice = advisor.advise('Implement citation-aware hybrid retrieval using BM25 and vector search, then expand graph neighborhoods for GraphRAG multi-hop evidence.');
  assert.equal(advice.primaryRecommendation.capabilityId, 'hybrid-retriever-rag');
  assert.ok(ids(advice).includes('knowledge-graph-handler'));
  assert.ok(advice.queryKinds.includes('technical'));
  assert.ok(advice.queryKinds.includes('retrieval'));
  assert.equal(advice.reuseRecommended, true);
  assert.ok(['medium', 'high'].includes(advice.reinventingRisk));

  const hybrid = advice.recommendations[0];
  assert.ok(hybrid.confidence > 0.6, 'strong exact retrieval evidence should produce high confidence');
  assert.ok(hybrid.matchedTerms.some((term) => term.toLowerCase().includes('hybrid')));
  assert.ok(hybrid.entryPoints.some((entry) => entry.reference === 'main/java/com/example/lms/service/rag/HybridRetriever.java'));

  const graph = advice.recommendations.find((item) => item.capabilityId === 'knowledge-graph-handler');
  assert.ok(graph.entryPoints.some((entry) => entry.reference === 'main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java'));
  assert.ok(graph.reusePlan.join(' ').includes('handler-chain'));
});

test('Spring Boot API questions prefer the pinned LangChain4j backend service seam', () => {
  const advice = advisor.advise('Add a Spring Boot REST API endpoint to the /chat backend using LangChain4j 1.0.1 ChatModel provider routing.');
  assert.equal(advice.primaryRecommendation.capabilityId, 'springboot-langchain4j-services');
  assert.ok(advice.queryKinds.includes('api'));
  assert.equal(advice.reuseRecommended, true);
  assert.match(advice.summary, /Reuse AbandonWareAi Spring Boot/);
  assert.ok(advice.primaryRecommendation.entryPoints.some((entry) => entry.reference === 'main/java/com/example/lms/api/ChatApiController.java'));
  assert.ok(advice.primaryRecommendation.reusePlan.join(' ').includes('LangChain4j 1.0.1'));
  assert.equal(ids(advice).includes('python-cli-helpers'), false);
});

test('MCP stdio automation maps run, get, metrics, and health to the existing bridge', () => {
  const advice = advisor.advise('Automate a self-fix run through MCP stdio: call rb_run, inspect rb_get, then read rb_metrics and rb_health.');
  assert.equal(advice.primaryRecommendation.capabilityId, 'rule-breaker-mcp-stdio');
  assert.ok(advice.queryKinds.includes('automation'));
  assert.ok(advice.queryKinds.includes('api'));
  assert.ok(advice.primaryRecommendation.confidence > 0.75);
  const names = advice.primaryRecommendation.entryPoints.map((entry) => entry.name);
  for (const expected of ['rb_run', 'rb_get', 'rb_metrics', 'rb_health']) assert.ok(names.includes(expected));
  assert.match(advice.primaryRecommendation.firstStep, /handleRpc|createHttpBackend|registered tool schemas/);
});

test('agent handoff queries surface connectors and the managed Devin offload lane', () => {
  const advice = advisor.advise(
    'Prepare a bounded handoff where codex delegates scoped implementation to Devin, Hermes submits the run, dot receives the channel line, and antigravity stays official-session only.',
    { maxResults: 8 },
  );
  const found = ids(advice);
  for (const id of ['connector-codex', 'devin-offload', 'connector-hermes', 'connector-dot', 'connector-antigravity']) {
    assert.ok(found.includes(id), id + ' should be recommended');
  }
  assert.ok(advice.queryKinds.includes('orchestration'));
  const devin = advice.recommendations.find((item) => item.capabilityId === 'devin-offload');
  assert.ok(devin.entryPoints.some((entry) => entry.reference === 'scripts/devin_dispatch.ps1'));
  assert.ok(devin.cautions.join(' ').includes('401/403/429'));
  const antigravity = advice.recommendations.find((item) => item.capabilityId === 'connector-antigravity');
  assert.ok(antigravity.cautions.join(' ').includes('account'));
});

test('local scripting automation reuses Python/PowerShell helper CLI seams', () => {
  const advice = advisor.advise('Automate local maintenance with a python cli helper, db_agent.py and a PowerShell scheduled script.');
  assert.equal(advice.primaryRecommendation.capabilityId, 'python-cli-helpers');
  assert.ok(advice.queryKinds.includes('automation'));
  assert.ok(advice.primaryRecommendation.entryPoints.some((entry) => entry.reference === 'scripts/db_agent.py'));
  assert.ok(advice.primaryRecommendation.reusePlan.join(' ').includes('smallest CLI'));
});

test('action-oriented in-scope requests produce reuse guidance instead of a false refusal', () => {
  const advice = adviseEcosystemTools('Implement a REST endpoint for chat retrieval instead of saying this is impossible.');
  assert.equal(advice.falseRefusalGuard.shouldRefuse, false);
  assert.equal(advice.falseRefusalGuard.avoidFalseRefusal, true);
  assert.match(advice.falseRefusalGuard.rationale, /greenfield rewrite|blanket inability/);
  assert.match(advice.falseRefusalGuard.suggestedResponse, /^Reuse /);
  assert.equal(advice.reuseRecommended, true);
  assert.ok(['medium', 'high'].includes(advice.reinventingRisk));
});

test('unrelated requests do not fabricate a match and still avoid blanket refusal language', () => {
  const advice = advisor.advise('plan a birthday picnic with sandwiches');
  assert.equal(advice.recommendations.length, 0);
  assert.equal(advice.reuseRecommended, false);
  assert.equal(advice.falseRefusalGuard.shouldRefuse, false);
  assert.equal(advice.falseRefusalGuard.avoidFalseRefusal, false);
  assert.match(advice.falseRefusalGuard.rationale, /narrower evidence gathering|not invention/);
  assert.ok(advice.unmatchedNeeds.includes('no ecosystem capability reached the confidence threshold'));
  assert.match(advice.summary, /No reusable ecosystem capability/);
});

test('object input, kind hints, maxResults, and low-confidence fallback are honored', () => {
  const exact = matchEcosystemCapabilities({
    goal: 'Expose MCP stdio automation',
    context: 'Use rb_run and rb_health for a Rule Breaker workflow.',
    testCommand: 'node --test rule-breaker/test/ecosystem-tool-advisor.test.js',
    kindHints: ['api'],
  }, { maxResults: 1, minConfidence: 0.2 });
  assert.equal(exact.length, 1);
  assert.equal(exact[0].capabilityId, 'rule-breaker-mcp-stdio');

  const withoutFallback = advisor.advise('sandbox', { minConfidence: 1, maxResults: 3 });
  assert.equal(withoutFallback.recommendations.length, 0, 'minConfidence filters a weak single-term match');
  const fallback = advisor.advise('sandbox', { includeLowConfidence: true, minConfidence: 1, maxResults: 3 });
  assert.equal(fallback.recommendations.length, 1, 'includeLowConfidence exposes the best below-threshold match');
  assert.equal(fallback.recommendations[0].capabilityId, 'rule-breaker-sandbox-runner');

  const hinted = analyzeEcosystemQuery({ query: 'health metrics endpoint', kindHints: ['observability'] }, { maxResults: 2 });
  assert.ok(hinted.queryKinds.includes('observability'));
  assert.ok(ids(hinted).includes('rule-breaker-observability'));
});

test('ranking is deterministic, bounded, and evidence-shaped', () => {
  const input = 'Implement a Spring Boot REST endpoint and verify it in the existing backend service.';
  const first = advisor.advise(input);
  const second = advisor.advise(input);
  assert.deepEqual(ids(second), ids(first));
  assert.ok(first.recommendations.every((item) => item.confidence >= 0 && item.confidence <= 1));
  assert.ok(first.recommendations.every((item) => item.matchDetails.length > 0));
  assert.ok(first.recommendations.every((item) => item.reasons.length > 0));
  for (let index = 1; index < first.recommendations.length; index += 1) {
    assert.ok(first.recommendations[index - 1].score >= first.recommendations[index].score);
  }
  assert.equal(advisor.analyze(input).summary, first.summary);
});
