import { RbTask, RunRecord } from '../contracts/types';
/** An external agent environment that can call Rule Breaker (inbound) and receive delegated work (outbound). */
export interface AgentConnector {
  readonly name: 'devin' | 'codex' | 'antigravity' | 'dot' | 'hermes';
  /** How this environment calls Rule Breaker (shown at GET /connectors). */
  describeInbound(): { http: string; cli: string; instructionFile: string };
  /** Normalize an inbound request coming from this environment. */
  normalize(body: Record<string, unknown>): Partial<RbTask> & { goal: string; nested?: boolean };
  /** Outbound delegation (e.g. write a Devin brief, queue a codex exec). Implemented by connector owners (rb-08..rb-11). */
  delegate?(run: RunRecord): Promise<{ ok: boolean; ref?: string; reason?: string }>;
}
