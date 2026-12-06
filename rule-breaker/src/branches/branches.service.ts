import { Injectable } from '@nestjs/common';
import type { RunCancellation } from '../loop/self-fix-loop.service';
import { BranchOutput, Evidence, IterationRecord, LlmResult, NegativeOut, NeutralOut, PositiveOut, RbTask } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';
import { OllamaProvider, ChatMsg } from '../llm/ollama.provider';
import { CodexOAuthProvider } from '../llm/codex-oauth.provider';
import { OpenAICompatProvider } from '../llm/openai-compat.provider';
import { WebSearchService, WebHit } from '../tools/web-search.service';
import { SecretGateService } from '../policy/secret-gate.service';
import { extractJson } from '../llm/json-extract';
import { validNegativeOutput } from '../arbiter/arbiter.service';

const NEGATIVE_FORMAT = 'Return only a JSON object with a risks array. Every actual risk needs a non-empty id and claim, severity low/med/high/critical, and evidence or repro as text if available. Use {"risks":[]} only if you found no risks.';
const TEXT = { type: 'string' };
const TEXT_LIST = { type: 'array', items: TEXT };
const NEUTRAL_FORMAT = {
  type: 'object', required: ['chosen', 'plan'], properties: {
    chosen: TEXT_LIST, plan: TEXT, addressedRisks: TEXT_LIST,
    rejectedRisks: { type: 'array', items: { type: 'object', required: ['id', 'why'], properties: { id: TEXT, why: TEXT } } },
    files: { type: 'array', items: { type: 'object', required: ['path', 'content'], properties: { path: TEXT, content: TEXT } } },
  },
};

function testContext(task: RbTask): string {
  if (!task.testCommand) return '(none)';
  return task.mode === 'live' && task.workdir
    ? 'The runner executes the configured test independently from the sandbox root. Keep the configured verification intact.'
    : task.testCommand;
}

export function modelEvidence(evidence: Evidence): string {
  const summary = evidence.summary || '';
  // External test runner stack paths are host locations, not files in the model's workspace.
  return evidence.kind === 'test' ? summary.split(/\r?\n/)
    .filter(line => !/^\s+(?:at\s|File "(?:[A-Z]:[\\/]|\/))/i.test(line)).join('\n') : summary;
}

/** Compact ledger of previous iterations so each branch learns from accumulated verdicts. */
export function ledger(iters: IterationRecord[]): string {
  if (!iters.length) return '(first iteration)';
  return iters.map((it) => {
    const v = it.verdict;
    const chosen = it.neutral?.parsed?.chosen;
    return `iter ${it.n}: decision=${v?.decision} score=${v?.score?.toFixed(2)} chosen=${Array.isArray(chosen) ? chosen.join(',') : ''} ` +
      `confirmedRisks=${(v?.confirmedRisks || []).join(',')} failures=${(v?.failureCauses || []).join('; ')} ` +
      `evidence=${(v?.evidence || []).map((e) => `${e.kind}:${e.ok ? 'ok' : 'FAIL'}(${modelEvidence(e).slice(-300)})`).join(' | ')}` +
      (it.failureAnalysis ? `\n  analysis: ${it.failureAnalysis.slice(0, 600)}` : '');
  }).join('\n');
}

@Injectable()
export class BranchesService {
  constructor(private readonly cfg: RbConfigService, private readonly ollama: OllamaProvider, private readonly codex: CodexOAuthProvider,
              private readonly api: OpenAICompatProvider, private readonly web: WebSearchService) {}

  private _gate?: SecretGateService;
  /** SEC-01 outbound re-check: scan the fully-assembled outbound text for secrets created after the input gate. */
  private gateScan(text: string): { text: string; hits: string[] } {
    return (this._gate ??= new SecretGateService(this.cfg)).redact(text);
  }

  private wrap<T>(branch: 'positive' | 'negative' | 'neutral', llm: LlmResult, temperature: number): BranchOutput<T> {
    const p = extractJson<T>(llm.content);
    return { branch, llm, temperature, parsed: p.value, parseError: llm.ok ? p.error : llm.error };
  }

  async positive(task: RbTask, goal: string, iters: IterationRecord[], allowWeb: boolean, deadline?: number, control?: RunCancellation): Promise<{ out: BranchOutput<PositiveOut>; hits: WebHit[] }> {
    const a = this.cfg.cfg.agents.positive;
    let hits: WebHit[] = []; let webGated = '';
    if (allowWeb && a.webSearch) {
      const q = this.gateScan(goal);
      if (q.hits.length) webGated = `+web-gated:${[...new Set(q.hits)].join(',')}`; // sensitive query stays local
      else hits = await this.web.search(q.text.slice(0, 200), 5);
    }
    const temp = Math.max(0.6, a.temperature - 0.1 * iters.length); // cool down slightly as evidence accumulates
    const msgs: ChatMsg[] = [
      { role: 'system', content: this.cfg.persona('positive') },
      { role: 'user', content: `GOAL:\n${goal}\n\nVERIFICATION:\n${testContext(task)}\n\nWEB RESULTS:\n${hits.map((h) => `- ${h.title} <${h.url}> ${h.snippet}`).join('\n') || '(none)'}\n\nLEDGER (previous iterations):\n${ledger(iters)}\n\nGive ${this.cfg.cfg.loop.positiveCandidates} distinct candidates as JSON.` },
    ];
    const llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl!, model: a.model, temperature: temp, topP: a.topP, numCtx: a.numCtx, json: true, deadline, control });
    const out = this.wrap<PositiveOut>('positive', llm, temp);
    if (webGated) out.llm.provider = `${out.llm.provider}${webGated}`;
    return { out, hits };
  }

  async neutral(task: RbTask, goal: string, iters: IterationRecord[], pos: PositiveOut | null, neg: NegativeOut | null, files: string, correction?: string, deadline?: number, control?: RunCancellation): Promise<BranchOutput<NeutralOut>> {
    const a = this.cfg.cfg.agents.neutral;
    const live = task.mode === 'live' && task.workdir;
    const fileInstructions = live
      ? 'Return a files array with the full contents of every changed file. Use workspace-relative paths in files[].path. Copy existing file paths exactly from the ### headings below. A section title is never a path. Create a new file only if the task needs one. Use forward slashes and preserve the test.'
      : 'Dry mode: describe the plan; "files" optional.';
    const schema = live ? { ...NEUTRAL_FORMAT, required: [...NEUTRAL_FORMAT.required, 'files'] } : NEUTRAL_FORMAT;
    const msgs: ChatMsg[] = [
      { role: 'system', content: this.cfg.persona('neutral') },
      { role: 'user', content: `GOAL:\n${goal}\n\nMODE: ${task.mode}\n${fileInstructions}\n\nWORKSPACE FILES:\n${files || '(none)'}\n\nVERIFICATION:\n${testContext(task)}\n\nPOSITIVE CANDIDATES:\n${JSON.stringify(pos?.candidates || [], null, 1)}\n\nNEGATIVE RISKS (from previous verification):\n${JSON.stringify(neg?.risks || [], null, 1)}\n\nLEDGER:\n${ledger(iters)}\n\nReturn a JSON object with a plan and a chosen array of candidate IDs.` },
    ];
    if (correction) msgs.push({ role: 'user', content: correction });
    let llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl!, model: a.model, temperature: a.temperature, topP: a.topP, numCtx: a.numCtx, json: schema, timeoutMs: 600_000, deadline, control });
    control?.check();
    if (!llm.ok && a.fallbackModel && Date.now() < (deadline ?? Infinity) && !/no_retry|auth_or_rate/.test(llm.error || '')) {
      llm = await this.ollama.chat(msgs, { baseUrl: a.baseUrl!, model: a.fallbackModel, temperature: a.temperature, numCtx: a.numCtx, json: schema, timeoutMs: 600_000, deadline, control });
    }
    return this.wrap<NeutralOut>('neutral', llm, a.temperature);
  }

  async negative(task: RbTask, goal: string, iters: IterationRecord[], neu: NeutralOut | null, evidenceSummary: string, localOnly: boolean, final = false, deadline?: number, control?: RunCancellation): Promise<BranchOutput<NegativeOut>> {
    const a = this.cfg.cfg.agents.negative;
    const rawBody = `${final ? 'FINAL INDEPENDENT VERIFICATION. ' : ''}GOAL:\n${goal}\n\nPROPOSED SOLUTION (neutral):\n${JSON.stringify({ plan: neu?.plan, chosen: neu?.chosen, files: (neu?.files || []).map((f) => ({ path: f.path, content: f.content.slice(0, 6000) })) }, null, 1)}\n\nEXECUTION EVIDENCE:\n${evidenceSummary || '(none)'}\n\nLEDGER:\n${ledger(iters)}\n\nLocal execution context: runs on the user's own Windows PC with the user's permissions. Secrets stay local and are redacted here.`;
    const persona = `${this.cfg.persona('negative')}\n\n${NEGATIVE_FORMAT}`;
    // SEC-01: re-scan the completed system+prompt for secrets minted after the input gate
    // (sandbox output, neutral plan/files, ledger). New hits force the existing localOnly path.
    const scan = this.gateScan(`${persona}\n${rawBody}`);
    const body = scan.text;
    const outboundHits = [...new Set(scan.hits)];
    const gatedLocal = outboundHits.length > 0;
    let llm: LlmResult | null = null;
    let request: (input: string, deadline?: number) => Promise<LlmResult>;
    let repairable = true;
    if (!localOnly && !gatedLocal && task.negativeProvider !== 'local') {
      request = (input, end) => this.codex.complete(persona, input, a.model, a.reasoningEffort || 'ultra', undefined, end);
      llm = await request(body, deadline);
      if (control?.signal.aborted && !llm.ok) control.cleanupUnverified = true;
      control?.check();
      for (const f of a.fallbacks || []) {
        if (control?.approvedWork || llm.ok || Date.now() >= (deadline ?? Infinity)) break;
        if (/no_retry|auth_or_rate/.test(llm.error || '')) break; // never retry 401/403/429 on another key route automatically
        if (this.api.available(f.keyEnv)) {
          repairable = false;
          request = (input) => this.api.chat([{ role: 'system', content: persona }, { role: 'user', content: input }], { ...f, temperature: a.temperature });
          llm = await request(body);
          control?.check();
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
      repairable = true;
      request = (input, end) => this.ollama.chat([{ role: 'system', content: persona }, { role: 'user', content: input }], { baseUrl: n.baseUrl!, model: n.model, temperature: 0.15, numCtx: n.numCtx, json: true, timeoutMs: 600_000, deadline: end, control });
      llm = await request(body, deadline);
      if (prev) llm.error = llm.error ? `${llm.error};remote_failed:${prev}` : `remote_failed:${prev}`;
      const why = [localOnly ? 'localOnly' : '', gatedLocal ? `outbound_gate:${outboundHits.join(',')}` : ''].filter(Boolean).join('+');
      llm.provider = `ollama-local-negative${why ? `(${why})` : ''}`;
    }
    control?.check();
    let out = this.wrap<NegativeOut>('negative', llm, a.temperature);
    if (repairable && llm.ok && !validNegativeOutput(out.parsed) && deadline !== undefined && Date.now() < deadline &&
        !/no_retry|auth_or_rate/.test(llm.error || '')) {
      const corrected = await request!(`${body}\n\nYour previous response did not match the required JSON format. Review the evidence again and return the complete JSON object.`, deadline);
      if (control?.signal.aborted && !corrected.ok) control.cleanupUnverified = true;
      control?.check();
      out = this.wrap<NegativeOut>('negative', { ...corrected, provider: llm.provider,
        latencyMs: llm.latencyMs + corrected.latencyMs, error: corrected.error || llm.error }, a.temperature);
    }
    if (out.llm.ok && !validNegativeOutput(out.parsed)) return { ...out, parsed: null, parseError: 'json_format_error:negative_risks_schema' };
    return out;
  }

  async failureAnalysis(goal: string, it: IterationRecord, correction?: string, deadline?: number, control?: RunCancellation): Promise<{ text: string; llm: LlmResult }> {
    const a = this.cfg.cfg.agents.neutral;
    const verdict = it.verdict && { ...it.verdict, evidence: it.verdict.evidence.map(e => ({ ...e, summary: modelEvidence(e) })) };
    const llm = await this.ollama.chat([
      { role: 'system', content: 'You are a root-cause analyst. In <=6 short lines: what failed, the evidence, the single most likely root cause, and the concrete change for the next iteration. No speculation without marking it.' + (correction ? `\n${correction}` : '') },
      { role: 'user', content: `GOAL: ${goal}\nVERDICT: ${JSON.stringify(verdict)}\nNEUTRAL PLAN: ${it.neutral?.parsed?.plan || it.neutral?.parseError}\nNEGATIVE: ${JSON.stringify(it.negative?.parsed?.risks || []).slice(0, 3000)}` },
    ], { baseUrl: a.baseUrl!, model: a.model, temperature: 0.1, numCtx: 8192, deadline, control });
    return { text: llm.content.trim(), llm };
  }

  /** POSITIVE model as local gatekeeper: permission/feasibility opinion for sensitive tasks (advisory; hard rules win). */
  async localPermissionOpinion(redactedGoal: string, deadline?: number, control?: RunCancellation): Promise<{ allow: boolean; reason: string; llm: LlmResult }> {
    const a = this.cfg.cfg.agents.positive;
    const llm = await this.ollama.chat([
      { role: 'system', content: 'You are the LOCAL gatekeeper on the user\'s own PC. Decide if this task can be done locally within the user\'s own permission scope without sending secrets outside. Allow authorized local API client, DTO, env-var name, timeout, and synthetic credential tests. A name or placeholder carries no credential value. Reply JSON {"allow":true|false,"reason":"...","localSteps":["..."]}.' },
      { role: 'user', content: redactedGoal },
    ], { baseUrl: a.baseUrl!, model: a.model, temperature: 0.2, numCtx: 4096, json: true, deadline, control });
    const p = extractJson<{ allow: boolean; reason: string }>(llm.content).value;
    return { allow: p?.allow !== false, reason: p?.reason || (llm.ok ? 'no_reason' : `gatekeeper_unavailable:${llm.error}`), llm };
  }
}
