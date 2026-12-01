import { Injectable } from '@nestjs/common';
import { LlmResult } from '../contracts/types';
import { ChatMsg } from './ollama.provider';

/** API fallback (priority 2/3). Reads the key from process.env[keyEnv] at call time; never logs or returns it. */
@Injectable()
export class OpenAICompatProvider {
  available(keyEnv: string): boolean { return !!process.env[keyEnv]; }
  async chat(msgs: ChatMsg[], o: { provider: string; baseUrl: string; model: string; keyEnv: string; temperature: number }): Promise<LlmResult> {
    const t0 = Date.now();
    if (/groq/i.test(o.provider) || /groq/i.test(o.baseUrl)) return this.fail(o, t0, 'groq_never_default');
    const key = process.env[o.keyEnv];
    if (!key) return this.fail(o, t0, `key_env_missing:${o.keyEnv}`);
    try {
      const r = await fetch(`${o.baseUrl}/chat/completions`, {
        method: 'POST', headers: { 'content-type': 'application/json', authorization: `Bearer ${key}` },
        body: JSON.stringify({ model: o.model, messages: msgs, temperature: o.temperature }),
      });
      if ([401, 403, 429].includes(r.status)) return this.fail(o, t0, `http_${r.status}_no_retry`);
      const j: any = await r.json();
      if (!r.ok) return this.fail(o, t0, `http_${r.status}`);
      return { provider: o.provider, model: o.model, content: j?.choices?.[0]?.message?.content ?? '', latencyMs: Date.now() - t0, ok: true,
        usage: { promptTokens: j?.usage?.prompt_tokens ?? 0, completionTokens: j?.usage?.completion_tokens ?? 0, estimated: !j?.usage } };
    } catch (e: any) { return this.fail(o, t0, String(e?.message || e).replace(/Bearer\s+\S+/g, 'Bearer ***')); }
  }
  private fail(o: { provider: string; model: string }, t0: number, error: string): LlmResult {
    return { provider: o.provider, model: o.model, content: '', latencyMs: Date.now() - t0, ok: false, error, usage: { promptTokens: 0, completionTokens: 0, estimated: true } };
  }
}
