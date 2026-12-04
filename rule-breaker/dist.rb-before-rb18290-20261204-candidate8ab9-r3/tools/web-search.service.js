"use strict";
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.WebSearchService = void 0;
const common_1 = require("@nestjs/common");
const approvedEngines = new Set(['braveapi', 'wikipedia']);
/**
 * Web search for the POSITIVE explorer through an explicitly configured SearXNG instance.
 * Queries pass through the secret gate first (callers must send redacted text only).
 */
let WebSearchService = class WebSearchService {
    async search(q, n = 5) {
        const base = process.env.RB_SEARXNG_URL?.trim().replace(/\/+$/, '');
        if (!base)
            return [];
        // SearXNG query syntax can override the engines parameter or redirect to another site.
        const query = q.replace(/!/g, ' ').trim();
        if (!query)
            return [];
        try {
            const options = { redirect: 'error', signal: AbortSignal.timeout(5_000) };
            const config = await fetch(`${base}/config`, options);
            if (!config.ok)
                return [];
            const { engines } = await config.json();
            if (!Array.isArray(engines) || engines.some(engine => !approvedEngines.has(engine.name)))
                return [];
            const enabled = engines.filter(engine => engine.enabled === true).map(engine => engine.name);
            if (enabled.length === 0)
                return [];
            const params = new URLSearchParams({ format: 'json', q: query, engines: enabled.join(',') });
            const response = await fetch(`${base}/search?${params}`, options);
            if (!response.ok)
                return [];
            const { results } = await response.json();
            return (results || []).slice(0, n).map(hit => ({
                title: hit.title,
                url: hit.url,
                snippet: hit.content || '',
            }));
        }
        catch {
            return [];
        }
    }
};
exports.WebSearchService = WebSearchService;
exports.WebSearchService = WebSearchService = __decorate([
    (0, common_1.Injectable)()
], WebSearchService);
//# sourceMappingURL=web-search.service.js.map