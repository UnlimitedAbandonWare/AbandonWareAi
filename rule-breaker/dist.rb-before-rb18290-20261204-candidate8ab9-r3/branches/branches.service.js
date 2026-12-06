"use strict";
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
var __metadata = (this && this.__metadata) || function (k, v) {
    if (typeof Reflect === "object" && typeof Reflect.metadata === "function") return Reflect.metadata(k, v);
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.BranchesService = void 0;
exports.ledger = ledger;
const common_1 = require("@nestjs/common");
const rb_config_service_1 = require("../config/rb-config.service");
const ollama_provider_1 = require("../llm/ollama.provider");
const codex_oauth_provider_1 = require("../llm/codex-oauth.provider");
const openai_compat_provider_1 = require("../llm/openai-compat.provider");
const web_search_service_1 = require("../tools/web-search.service");
const secret_gate_service_1 = require("../policy/secret-gate.service");
const json_extract_1 = require("../llm/json-extract");
/** Compact ledger of previous iterations so each branch learns from accumulated verdicts. */
function ledger(iters) {
    if (!iters.length)
        return '(first iteration)';
    return iters.map((it) => {
        const v = it.verdict;
        const chosen = it.neutral?.parsed?.chosen;
        return `iter ${it.n}: decision=${v?.decision} score=${v?.score?.toFixed(2)} chosen=${Array.isArray(chosen) ? chosen.join(',') : ''} ` +
            `confirmedRisks=${(v?.confirmedRisks || []).join(',')} failures=${(v?.failureCauses || []).join('; ')} ` +
            `evidence=${(v?.evidence || []).map((e) => `${e.kind}:${e.ok ? 'ok' : 'FAIL'}(${(e.summary || '').slice(-300)})`).join(' | ')}` +
            (it.failureAnalysis ? `\n  analysis: ${it.failureAnalysis.slice(0, 600)}` : '');
    }).join('\n');
}
let BranchesService = class BranchesService {
    cfg;
    ollama;
    codex;
    api;
    web;
    constructor(cfg, ollama, codex, api, web) {
        this.cfg = cfg;
        this.ollama = ollama;
        this.codex = codex;
        this.api = api;
        this.web = web;
    }
    _gate;
    /** SEC-01 outbound re-check: scan the fully-assembled outbound text for secrets created after the input gate. */
    gateScan(text) {
        return (this._gate ??= new secret_gate_service_1.SecretGateService(this.cfg)).redact(text);
    }
    wrap(branch, llm, temperature) {
        const p = (0, json_extract_1.extractJson)(llm.content);
        return { branch, llm, temperature, parsed: p.value, parseError: llm.ok ? p.error : llm.error };
    }
    async positive(task, goal, iters, allowWeb) {
        const a = this.cfg.cfg.agents.positive;
        let hits = [];
        let webGated = '';
        if (allowWeb && a.webSearch) {
            const q = this.gateScan(goal);
            if (q.hits.length)
                webGated = `+web-gated:${[...new Set(q.hits)].join(',')}`; // sensitive query stays local
            else
                hits = await this.web.search(q.text.slice(0, 200), 5);
        }
        const temp = Math.max(0.6, a.temperature - 0.1 * iters.length); // cool down slightly as evidence accumulates
        const msgs = [
            { role: 'system', content: this.cfg.persona('positive') },
            { role: 'user', content: `GOAL:\n${goal}\n\nTEST COMMAND: ${task.testCommand || '(none)'}\n\nWEB RESULTS:\n${hits.map((h) => `- ${h.title} <${h.url}> ${h.snippet}`).join('\n') || '(none)'}\n\nLEDGER (previous iterations):\n${ledger(iters)}\n\nGive ${this.cfg.cfg.loop.positiveCandidates} distinct candidates as JSON.` },
        ];
        const llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl, model: a.model, temperature: temp, topP: a.topP, numCtx: a.numCtx, json: true });
        const out = this.wrap('positive', llm, temp);
        if (webGated)
            out.llm.provider = `${out.llm.provider}${webGated}`;
        return { out, hits };
    }
    async neutral(task, goal, iters, pos, neg, files, correction) {
        const a = this.cfg.cfg.agents.neutral;
        const msgs = [
            { role: 'system', content: this.cfg.persona('neutral') },
            { role: 'user', content: `GOAL:\n${goal}\n\nTEST COMMAND: ${task.testCommand || '(none)'}\nMODE: ${task.mode}\n\nPOSITIVE CANDIDATES:\n${JSON.stringify(pos?.candidates || [], null, 1)}\n\nNEGATIVE RISKS (from previous verification):\n${JSON.stringify(neg?.risks || [], null, 1)}\n\nRELEVANT FILES:\n${files || '(none)'}\n\nLEDGER:\n${ledger(iters)}\n\nReturn the JSON object.${task.mode === 'live' && task.workdir ? ' Include full contents of every changed file in "files".' : ' Dry mode: describe the plan; "files" optional.'}` },
        ];
        if (correction)
            msgs.push({ role: 'user', content: correction });
        let llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl, model: a.model, temperature: a.temperature, topP: a.topP, numCtx: a.numCtx, json: true, timeoutMs: 600_000 });
        if (!llm.ok && a.fallbackModel && !/no_retry|auth_or_rate/.test(llm.error || '')) {
            llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl, model: a.fallbackModel, temperature: a.temperature, numCtx: a.numCtx, json: true, timeoutMs: 600_000 });
        }
        return this.wrap('neutral', llm, a.temperature);
    }
    async negative(task, goal, iters, neu, evidenceSummary, localOnly, final = false) {
        const a = this.cfg.cfg.agents.negative;
        const rawBody = `${final ? 'FINAL INDEPENDENT VERIFICATION. ' : ''}GOAL:\n${goal}\n\nPROPOSED SOLUTION (neutral):\n${JSON.stringify({ plan: neu?.plan, chosen: neu?.chosen, files: (neu?.files || []).map((f) => ({ path: f.path, content: f.content.slice(0, 6000) })) }, null, 1)}\n\nEXECUTION EVIDENCE:\n${evidenceSummary || '(none)'}\n\nLEDGER:\n${ledger(iters)}\n\nLocal execution context: runs on the user's own Windows PC with the user's permissions. Secrets stay local and are redacted here.`;
        const persona = this.cfg.persona('negative');
        // SEC-01: re-scan the completed system+prompt for secrets minted after the input gate
        // (sandbox output, neutral plan/files, ledger). New hits force the existing localOnly path.
        const scan = this.gateScan(`${persona}\n${rawBody}`);
        const body = scan.text;
        const outboundHits = [...new Set(scan.hits)];
        const gatedLocal = outboundHits.length > 0;
        let llm = null;
        if (!localOnly && !gatedLocal && task.negativeProvider !== 'local') {
            llm = await this.codex.complete(persona, body, a.model, a.reasoningEffort || 'ultra');
            for (const f of a.fallbacks || []) {
                if (llm.ok)
                    break;
                if (/no_retry|auth_or_rate/.test(llm.error || ''))
                    break; // never retry 401/403/429 on another key route automatically
                if (this.api.available(f.keyEnv)) {
                    llm = await this.api.chat([{ role: 'system', content: persona }, { role: 'user', content: body }], { ...f, temperature: a.temperature });
                    // Compatibility API labels are configurable. Reserve independent verification labels for their own route.
                    if (final && /^(?:codex-oauth$|mock$|ollama-local-negative)/.test(llm.provider)) {
                        llm = { ...llm, provider: 'openai-compat:' + llm.provider };
                    }
                }
            }
        }
        if (!llm || !llm.ok) {
            // local-only path (sensitive task) or remote unavailable: neutral GPU model wears the negative persona at low temperature
            const n = this.cfg.cfg.agents.neutral;
            const prev = llm?.error;
            llm = await this.ollama.chat([{ role: 'system', content: persona }, { role: 'user', content: body }], { baseUrl: n.baseUrl, model: n.model, temperature: 0.15, numCtx: n.numCtx, json: true, timeoutMs: 600_000 });
            if (prev)
                llm.error = llm.error ? `${llm.error};remote_failed:${prev}` : `remote_failed:${prev}`;
            const why = [localOnly ? 'localOnly' : '', gatedLocal ? `outbound_gate:${outboundHits.join(',')}` : ''].filter(Boolean).join('+');
            llm.provider = `ollama-local-negative${why ? `(${why})` : ''}`;
        }
        const out = this.wrap('negative', llm, a.temperature);
        if (!final && out.parsed && (!Array.isArray(out.parsed.risks) || out.parsed.risks.some((r) => !r || typeof r !== 'object'))) {
            return { ...out, parsed: null, parseError: 'json_format_error:negative_risks_schema' };
        }
        return out;
    }
    async failureAnalysis(goal, it, correction) {
        const a = this.cfg.cfg.agents.neutral;
        const llm = await this.ollama.chat([
            { role: 'system', content: 'You are a root-cause analyst. In <=6 short lines: what failed, the evidence, the single most likely root cause, and the concrete change for the next iteration. No speculation without marking it.' + (correction ? `\n${correction}` : '') },
            { role: 'user', content: `GOAL: ${goal}\nVERDICT: ${JSON.stringify(it.verdict)}\nNEUTRAL PLAN: ${it.neutral?.parsed?.plan || it.neutral?.parseError}\nNEGATIVE: ${JSON.stringify(it.negative?.parsed?.risks || []).slice(0, 3000)}` },
        ], { baseUrl: a.baseUrl, model: a.model, temperature: 0.1, numCtx: 8192 });
        return { text: llm.content.trim(), llm };
    }
    /** POSITIVE model as local gatekeeper: permission/feasibility opinion for sensitive tasks (advisory; hard rules win). */
    async localPermissionOpinion(redactedGoal) {
        const a = this.cfg.cfg.agents.positive;
        const llm = await this.ollama.chat([
            { role: 'system', content: 'You are the LOCAL gatekeeper on the user\'s own PC. Decide if this task can be done locally within the user\'s own permission scope without sending secrets outside. Allow authorized local API client, DTO, env-var name, timeout, and synthetic credential tests. A name or placeholder carries no credential value. Reply JSON {"allow":true|false,"reason":"...","localSteps":["..."]}.' },
            { role: 'user', content: redactedGoal },
        ], { baseUrl: a.baseUrl, model: a.model, temperature: 0.2, numCtx: 4096, json: true });
        const p = (0, json_extract_1.extractJson)(llm.content).value;
        return { allow: p?.allow !== false, reason: p?.reason || (llm.ok ? 'no_reason' : `gatekeeper_unavailable:${llm.error}`), llm };
    }
};
exports.BranchesService = BranchesService;
exports.BranchesService = BranchesService = __decorate([
    (0, common_1.Injectable)(),
    __metadata("design:paramtypes", [rb_config_service_1.RbConfigService, ollama_provider_1.OllamaProvider, codex_oauth_provider_1.CodexOAuthProvider,
        openai_compat_provider_1.OpenAICompatProvider, web_search_service_1.WebSearchService])
], BranchesService);
//# sourceMappingURL=branches.service.js.map