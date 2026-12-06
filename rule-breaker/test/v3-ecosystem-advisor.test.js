const test = require('node:test');
const assert = require('node:assert/strict');
const { EcosystemToolAdvisor } = require('../dist/tools/ecosystem-tool-advisor');

const advisor = new EcosystemToolAdvisor();

const koreanSignals = [
  ['래그', '래그를', 'hybrid-retriever-rag', 'retrieval'],
  ['그래프래그', '그래프래그로', 'knowledge-graph-handler', 'retrieval'],
  ['하이브리드리트리버', '하이브리드리트리버에서', 'hybrid-retriever-rag', 'retrieval'],
  ['엠씨피', '엠씨피로', 'rule-breaker-mcp-stdio', 'api'],
  ['커넥터', '커넥터를', 'agent-connector-registry', 'orchestration'],
  ['룰브레이커', '룰브레이커의', 'rule-breaker-mcp-stdio', 'automation'],
  ['랭체인4j', '랭체인4j로', 'springboot-langchain4j-services', 'technical'],
];

for (const [signal, inflected, capabilityId, kind] of koreanSignals) {
  test(`routes "${signal}" with and without a Korean particle`, () => {
    for (const query of [signal, `${inflected} 확인해 주세요`]) {
      const advice = advisor.advise(query);
      assert.equal(advice.primaryRecommendation?.capabilityId, capabilityId, query);
      assert.ok(advice.primaryRecommendation.matchedTerms.includes(signal), query);
      assert.ok(advice.queryKinds.includes(kind), query);
      assert.equal(advice.reuseRecommended, true, query);
    }
  });
}

test('Korean signals do not match unrelated tokens with the same prefix', () => {
  assert.deepEqual(advisor.advise('커넥터블 엠씨피온').recommendations, []);
});

test('retrieval and graph recommendations describe loopback KG+BM25 grounding', () => {
  for (const query of ['hybrid retriever', 'GraphRAG']) {
    const { primaryRecommendation } = advisor.advise(query);
    const plan = primaryRecommendation.reusePlan.join(' ');
    assert.match(plan, /loopback.*POST \/api\/rag\/query/);
    assert.match(plan, /KG\+BM25/);
    assert.match(plan, /useKg: true/);
    assert.match(plan, /useBm25: true/);
  }
});

test('MCP guidance starts one async run and polls the same run to completion', () => {
  const { primaryRecommendation } = advisor.advise('MCP stdio');
  const plan = primaryRecommendation.reusePlan.join(' ');
  assert.match(plan, /rb_health -> rb_run\(wait:false\) -> rb_get\(runId\)/);
  assert.match(plan, /returned runId/);
  assert.match(plan, /queued or running/);
  assert.match(plan, /terminal status/);
});

test('backend advice exposes Java 17 and the LangChain4j pin as configuration metadata', () => {
  const { primaryRecommendation } = advisor.advise('Spring Boot LangChain4j');
  const config = primaryRecommendation.entryPoints.filter((entry) => entry.type === 'configuration');
  assert.ok(config.some((entry) => entry.name.includes('Java 17') && entry.reference === 'build.gradle.kts'));
  assert.ok(config.some((entry) => entry.reference === 'dev.langchain4j:1.0.1'));
  assert.match(primaryRecommendation.reusePlan.join(' '), /Java 17/);
  assert.match(primaryRecommendation.reusePlan.join(' '), /dev\.langchain4j:1\.0\.1/);
});
