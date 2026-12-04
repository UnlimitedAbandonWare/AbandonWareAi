"use strict";
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.OpenAICompatProvider = void 0;
const common_1 = require("@nestjs/common");
/** API fallback (priority 2/3). Reads the key from process.env[keyEnv] at call time; never logs or returns it. */
let OpenAICompatProvider = class OpenAICompatProvider {
    available(keyEnv) { return !!process.env[keyEnv]; }
    async chat(msgs, o) {
        const t0 = Date.now();
        if (/groq/i.test(o.provider) || /groq/i.test(o.baseUrl))
            return this.fail(o, t0, 'groq_never_default');
        const key = process.env[o.keyEnv];
        if (!key)
            return this.fail(o, t0, `key_env_missing:${o.keyEnv}`);
        try {
            const r = await fetch(`${o.baseUrl}/chat/completions`, {
                method: 'POST', headers: { 'content-type': 'application/json', authorization: `Bearer ${key}` },
                body: JSON.stringify({ model: o.model, messages: msgs, temperature: o.temperature }),
            });
            if ([401, 403, 429].includes(r.status))
                return this.fail(o, t0, `http_${r.status}_no_retry`);
            const j = await r.json();
            if (!r.ok)
                return this.fail(o, t0, `http_${r.status}`);
            return { provider: o.provider, model: o.model, content: j?.choices?.[0]?.message?.content ?? '', latencyMs: Date.now() - t0, ok: true,
                usage: { promptTokens: j?.usage?.prompt_tokens ?? 0, completionTokens: j?.usage?.completion_tokens ?? 0, estimated: !j?.usage } };
        }
        catch (e) {
            return this.fail(o, t0, String(e?.message || e).replace(/Bearer\s+\S+/g, 'Bearer ***'));
        }
    }
    fail(o, t0, error) {
        return { provider: o.provider, model: o.model, content: '', latencyMs: Date.now() - t0, ok: false, error, usage: { promptTokens: 0, completionTokens: 0, estimated: true } };
    }
};
exports.OpenAICompatProvider = OpenAICompatProvider;
exports.OpenAICompatProvider = OpenAICompatProvider = __decorate([
    (0, common_1.Injectable)()
], OpenAICompatProvider);
//# sourceMappingURL=openai-compat.provider.js.map