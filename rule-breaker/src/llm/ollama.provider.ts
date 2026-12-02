import { Injectable } from '@nestjs/common';
import { LlmResult } from '../contracts/types';

export interface ChatMsg { role: 'system' | 'user' | 'assistant'; content: string }
export interface OllamaOpts { baseUrl: string; model: string; temperature: number; topP?: number; numCtx?: number; json?: boolean; timeoutMs?: number; keepAlive?: string }

@Injectable()
export class OllamaProvider {
  async chat(msgs: ChatMsg[], o: OllamaOpts): Promise<LlmResult> {
    const t0 = Date.now();
    const body: Record<string, unknown> = {
      model: o.model, messages: msgs, stream: false, think: false, keep_alive: o.keepAlive ?? '10m',
      options: { temperature: o.temperature, top_p: o.topP ?? 0.9, num_ctx: o.numCtx ?? 8192 },
    };
    if (o.json) body.format = 'json';
    try {
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), o.timeoutMs ?? 300_000);
      const r = await fetch(`${o.baseUrl}/api/chat`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body), signal: ctl.signal });
      clearTimeout(timer);
      const j: any = await r.json();
      if (!r.ok) throw new Error(j?.error || `HTTP ${r.status}`);
      return {
        provider: 'ollama', model: o.model, content: j?.message?.content ?? '', latencyMs: Date.now() - t0, ok: true,
        usage: { promptTokens: j.prompt_eval_count ?? 0, completionTokens: j.eval_count ?? 0, estimated: false },
      };
    } catch (e: any) {
      return { provider: 'ollama', model: o.model, content: '', latencyMs: Date.now() - t0, ok: false, error: String(e?.message || e), usage: { promptTokens: 0, completionTokens: 0, estimated: true } };
    }
  }

  async ps(baseUrl: string): Promise<unknown> {
    try { const r = await fetch(`${baseUrl}/api/ps`); return await r.json(); } catch (e: any) { return { error: String(e?.message || e) }; }
  }
}
