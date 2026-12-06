import { AgentConnector } from './connector.types';
import { RbTask } from '../contracts/types';
import { sanitizeCorrelationId } from './codex.connector';

const MAX_ITER_CAP = 4; // Antigravity inbound is bounded tighter than the global default.

const clampMaxIterations = (v: unknown): number | undefined => {
  const n = Number(v);
  return Number.isFinite(n) ? Math.min(MAX_ITER_CAP, Math.max(1, Math.trunc(n))) : undefined;
};

/** Antigravity connector: workspace-rule file + inbound normalize (no outbound delegation). */
export class AntigravityConnector implements AgentConnector {
  readonly name = 'antigravity' as const;

  describeInbound() {
    return {
      http: 'POST http://127.0.0.1:18290/connectors/antigravity/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}',
      cli: 'node C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js run --source antigravity --goal "..."',
      instructionFile: 'integrations/antigravity/rule-breaker.md',
    };
  }

  describeOrchestrationBoundary() {
    return {
      role: 'commander_intake_only' as const,
      childSpawnAllowed: false,
      authReuseAllowed: false,
      maxIterationsCap: MAX_ITER_CAP,
    };
  }

  normalize(body: Record<string, unknown>): Partial<RbTask> & { goal: string; requestId?: string } {
    const requestId = sanitizeCorrelationId(body.requestId);
    return {
      goal: String(body.goal || ''),
      context: body.context as string | undefined,
      workdir: body.workdir as string | undefined,
      testCommand: body.testCommand as string | undefined,
      mode: body.mode === 'live' ? 'live' : 'dry',
      maxIterations: clampMaxIterations(body.maxIterations),
      requester: (body.requester as string) || 'antigravity',
      source: 'antigravity',
      ...(requestId ? { requestId } : {}),
    };
  }
}

export const antigravityConnector = new AntigravityConnector();
