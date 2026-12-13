const assert = require('node:assert/strict');
const { test } = require('node:test');
const { EcosystemGroundingService } = require('../dist/tools/ecosystem-grounding.service');

test('ragEndpointPath=/api/rag/query sends permitAll fast KG+BM25 payload and interleaves diverse sources', async () => {
  const fetchCalls = [];
  const fetchFn = async (url, init) => {
    fetchCalls.push({ url, body: JSON.parse(init.body), headers: init.headers });
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          requestId: 'req-kg-1',
          planApplied: 'fast_kg_bm25',
          results: [
            {
              id: 'kg-hop-1',
              title: 'KnowledgeGraphHandler Multi-Hop',
              snippet: 'Entity relationship hop from RuleBreaker to HybridRetriever.',
              source: 'neo4j://kg/RuleBreaker->HybridRetriever',
              score: 0.94,
              rank: 1,
              meta: { axis: 'graphrag', stage: 'kg' },
            },
            {
              id: 'bm25-doc-1',
              title: 'LangChain4j 1.0.1 Pin',
              snippet: 'Keep dev.langchain4j pinned at 1.0.1 across Spring Boot services.',
              source: 'docs/PRIMARY_SURFACE.md',
              score: 0.88,
              rank: 2,
              meta: { channel: 'bm25' },
            },
          ],
          debug: {
            'stage.kg': 'ok',
            'stage.bm25': 'ok',
            'retrieval.kg.relationThumbnail.selectedCount': 2,
          },
        };
      },
    };
  };

  const webSearch = {
    async search() {
      return [
        {
          title: 'Official OAuth 2.0 RFC',
          url: 'https://datatracker.ietf.org/doc/html/rfc6749',
          snippet: 'Standard token refresh flow without credential exposure.',
        },
      ];
    },
  };

  const svc = new EcosystemGroundingService();
  const bundle = await svc.gather('GraphRAG and LangChain4j 1.0.1 OAuth routing', {
    ragEndpointPath: '/api/rag/query',
    fetchFn,
    webSearch,
    includeLocalDocs: false,
    maxItems: 6,
  });

  assert.equal(fetchCalls.length, 1);
  assert.equal(fetchCalls[0].url, 'http://127.0.0.1:18180/api/rag/query');
  assert.deepEqual(fetchCalls[0].body, {
    query: 'GraphRAG and LangChain4j 1.0.1 OAuth routing',
    planId: '',
    useKg: true,
    useBm25: true,
    useWeb: false,
    useVector: false,
    enableQueryAnalysis: false,
    enableSelfAsk: false,
    topK: 6,
  });

  const types = bundle.items.map((item) => item.type);
  assert.ok(types.includes('graphrag'));
  assert.ok(types.includes('rag'));
  assert.ok(types.includes('web'));
  assert.equal(types[0], 'graphrag');
});

test('default gather without ragEndpointPath preserves /api/rag/probe contract', async () => {
  const urls = [];
  const svc = new EcosystemGroundingService();
  await svc.gather('legacy probe compatibility', {
    includeWeb: false,
    includeLocalDocs: false,
    fetchFn: async (url) => {
      urls.push(url);
      return { ok: true, status: 200, async json() { return { results: [] }; } };
    },
  });
  assert.deepEqual(urls, ['http://127.0.0.1:18180/api/rag/probe']);
});
