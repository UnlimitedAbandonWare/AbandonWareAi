const { test } = require('node:test');
const assert = require('node:assert/strict');
const { WebSearchService } = require('../dist/tools/web-search.service');

function useSearchUrl(t, value) {
  const previous = process.env.RB_SEARXNG_URL;
  if (value === undefined) delete process.env.RB_SEARXNG_URL;
  else process.env.RB_SEARXNG_URL = value;
  t.after(() => {
    if (previous === undefined) delete process.env.RB_SEARXNG_URL;
    else process.env.RB_SEARXNG_URL = previous;
  });
}

test('unconfigured search makes no network request', async (t) => {
  useSearchUrl(t);
  const fetch = t.mock.method(global, 'fetch');
  assert.deepEqual(await new WebSearchService().search('project docs'), []);
  assert.equal(fetch.mock.callCount(), 0);
});

test('an unapproved engine prevents a search request even when disabled', async (t) => {
  useSearchUrl(t, 'https://search.example.test');
  const fetch = t.mock.method(global, 'fetch', async () => Response.json({
    engines: [{ name: 'wikipedia', enabled: true }, { name: 'unapproved', enabled: false }],
  }));
  assert.deepEqual(await new WebSearchService().search('project docs'), []);
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(fetch.mock.calls[0].arguments[0], 'https://search.example.test/config');
});

test('JSON search keeps only approved enabled engines and blocks query selectors', async (t) => {
  useSearchUrl(t, 'https://search.example.test/');
  const fetch = t.mock.method(global, 'fetch', async (url) => {
    if (url.endsWith('/config')) return Response.json({
      engines: [{ name: 'wikipedia', enabled: true }, { name: 'braveapi', enabled: false }],
    });
    return Response.json({ results: [{ title: 'Docs', url: 'https://example.test', content: 'Text' }] });
  });
  const hits = await new WebSearchService().search('!!other project docs');
  assert.deepEqual(hits, [{ title: 'Docs', url: 'https://example.test', snippet: 'Text' }]);
  assert.equal(fetch.mock.callCount(), 2);
  const [url, options] = fetch.mock.calls[1].arguments;
  assert.equal(new URL(url).searchParams.get('engines'), 'wikipedia');
  assert.equal(new URL(url).searchParams.get('q'), 'other project docs');
  assert.equal(options.redirect, 'error');
});
