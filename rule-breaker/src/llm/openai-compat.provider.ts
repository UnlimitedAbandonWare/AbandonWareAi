import { Injectable } from '@nestjs/common';
import { LlmResult } from '../contracts/types';
import type { RunCancellation } from '../loop/self-fix-loop.service';
import { ChatMsg } from './ollama.provider';

interface OpenAICompatOptions {
  provider: string; baseUrl: string; model: string; keyEnv: string; temperature: number;
  deadline?: number; timeoutMs?: number; control?: RunCancellation;
}

/** API fallback (priority 2/3). Reads the key from process.env[keyEnv] at call time; never logs or returns it. */
@Injectable()
export class OpenAICompatProvider {
  available(keyEnv: string): boolean { return !!process.env[keyEnv]; }
  async chat(msgs: ChatMsg[], o: OpenAICompatOptions): Promise<LlmResult> {
    const t0 = Date.now();
    const remaining = (o.deadline ?? Infinity) - Date.now();
    if (remaining <= 0) return this.fail(o, t0, 'run_budget_exceeded');
    const parentSignal = o.control?.signal;
    if (parentSignal?.aborted) return this.fail(o, t0, 'run_cancelled');
    if (/groq/i.test(o.provider) || /groq/i.test(o.baseUrl)) return this.fail(o, t0, 'groq_never_default');
    const key = process.env[o.keyEnv];
    if (!key) return this.fail(o, t0, `key_env_missing:${o.keyEnv}`);
    const ctl = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      ctl.abort();
    }, Math.min(o.timeoutMs ?? 60_000, remaining));
    const onAbort = () => {
      clearTimeout(timer);
      ctl.abort();
    };
    parentSignal?.addEventListener('abort', onAbort, { once: true });
    try {
      const r = await fetch(`${o.baseUrl}/chat/completions`, {
        method: 'POST', signal: ctl.signal, headers: { 'content-type': 'application/json', authorization: `Bearer ${key}` },
        body: JSON.stringify({ model: o.model, messages: msgs, temperature: o.temperature }),
      });
      if (r.status === 401 || r.status === 403) return this.fail(o, t0, `provider_auth_denied:http_${r.status}_no_retry`);
      if (r.status === 429) return this.fail(o, t0, 'provider_rate_limited:http_429_no_retry');
      ctl.signal.throwIfAborted();
      if (!r.ok) return this.fail(o, t0, `http_${r.status}`);
      const j: any = await r.json();
      ctl.signal.throwIfAborted();
      const text = j?.choices?.[0]?.message?.content;
      const content = typeof text === 'string' ? text.replaceAll(key, '***') : '';
      return { provider: o.provider, model: o.model, content, latencyMs: Date.now() - t0, ok: true,
        usage: { promptTokens: j?.usage?.prompt_tokens ?? 0, completionTokens: j?.usage?.completion_tokens ?? 0, estimated: !j?.usage } };
    } catch (e) {
      if (timedOut) return this.fail(o, t0, 'model_timeout');
      if (parentSignal?.aborted) return this.fail(o, t0, 'run_cancelled');
      const message = e instanceof Error ? e.message : String(e);
      return this.fail(o, t0, message.replaceAll(key, '***').replace(/\bBearer\s+\S+/gi, 'Bearer ***'));
    } finally {
      clearTimeout(timer);
      parentSignal?.removeEventListener('abort', onAbort);
    }
  }
  private fail(o: { provider: string; model: string }, t0: number, error: string): LlmResult {
    return { provider: o.provider, model: o.model, content: '', latencyMs: Date.now() - t0, ok: false, error, usage: { promptTokens: 0, completionTokens: 0, estimated: true } };
  }
}
