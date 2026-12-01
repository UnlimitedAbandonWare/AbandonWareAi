import { Injectable } from '@nestjs/common';

export interface WebHit { title: string; url: string; snippet: string }

const approvedEngines = new Set(['braveapi', 'wikipedia']);

/**
 * Web search for the POSITIVE explorer through an explicitly configured SearXNG instance.
 * Queries pass through the secret gate first (callers must send redacted text only).
 */
@Injectable()
export class WebSearchService {
  async search(q: string, n = 5): Promise<WebHit[]> {
    const base = process.env.RB_SEARXNG_URL?.trim().replace(/\/+$/, '');
    if (!base) return [];

    // SearXNG query syntax can override the engines parameter or redirect to another site.
    const query = q.replace(/!/g, ' ').trim();
    if (!query) return [];

    try {
      const options = { redirect: 'error' as const, signal: AbortSignal.timeout(5_000) };
      const config = await fetch(`${base}/config`, options);
      if (!config.ok) return [];
      const { engines } = await config.json() as { engines?: { name: string; enabled: boolean }[] };
      if (!Array.isArray(engines) || engines.some(engine => !approvedEngines.has(engine.name))) return [];
      const enabled = engines.filter(engine => engine.enabled === true).map(engine => engine.name);
      if (enabled.length === 0) return [];

      const params = new URLSearchParams({ format: 'json', q: query, engines: enabled.join(',') });
      const response = await fetch(`${base}/search?${params}`, options);
      if (!response.ok) return [];
      const { results } = await response.json() as { results?: { title: string; url: string; content?: string }[] };
      return (results || []).slice(0, n).map(hit => ({
        title: hit.title,
        url: hit.url,
        snippet: hit.content || '',
      }));
    } catch { return []; }
  }
}
