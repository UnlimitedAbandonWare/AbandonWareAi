import { BadRequestException } from '@nestjs/common';
import { AgentConnector } from './connector.types';
import { RbTask } from '../contracts/types';
import { SecretGateService } from '../policy/secret-gate.service';

const INSTRUCTION_FILE = 'integrations/codex/AGENTS.rulebreaker.md';

export function sanitizeCorrelationId(v: unknown): string | undefined {
  return typeof v === 'string' && v.length > 0 && v.length <= 96 && !/[^A-Za-z0-9._:-]/.test(v)
    ? v : undefined;
}

const ROLE_MODELS = {
  'devin-implementer': 'swe-2-1-max',
  'devin-counterexample': 'swe-2-1-max',
  'sol-architect': 'gpt-6.2-sol',
  'sol-verifier': 'gpt-6.2-sol',
} as const;

export function parseAgentTargetRole(role: unknown): keyof typeof ROLE_MODELS {
  if (role === 'antigravity') throw new BadRequestException('antigravity_child_execution_forbidden');
  if (typeof role !== 'string' || !Object.hasOwn(ROLE_MODELS, role)) throw new BadRequestException('invalid_target_role');
  return role as keyof typeof ROLE_MODELS;
}

// Standalone callers use the secret gate's built-in patterns and default env names.
const packetSecretGate = new SecretGateService(undefined!);

export function buildAgentAmplificationPacket(input: {
  requestId?: string; runId?: string; goal: string; hypothesis?: string;
  targetRole: keyof typeof ROLE_MODELS; axes?: string[]; allowedPaths?: string[];
}, gate: Pick<SecretGateService, 'redact'> = packetSecretGate) {
  const targetRole = parseAgentTargetRole(input.targetRole);
  const redact = (text: string) => gate.redact(text).text;
  const safeId = (value?: string) => {
    const id = sanitizeCorrelationId(value);
    return id && redact(id) === id ? id : undefined;
  };
  return {
    schema: 'rb.agent-amplification-packet.v1' as const,
    requestId: safeId(input.requestId),
    runId: safeId(input.runId),
    targetRole,
    recommendedModel: ROLE_MODELS[targetRole],
    billingGuard: { freeOnlyForDevin: true, autoRetry401_403_429: false },
    accountProtection: { spawnAntigravityForbidden: true, reuseOAuthForbidden: true },
    axes: (input.axes ?? []).map(redact),
    allowedPaths: (input.allowedPaths ?? []).filter((path) => redact(path) === path),
    goal: redact(input.goal),
    hypothesis: input.hypothesis === undefined ? undefined : redact(input.hypothesis),
  };
}

/**
 * codex/dot 인바운드 정규화.
 * RB_NESTED=1 = Rule Breaker 실행 안쪽(negative 분기의 `codex exec` 등)에서
 * 다시 rb를 호출한 경우. 이때 negativeProvider='local'을 강제해 SOL이
 * 자기 자신을 재귀 호출하는 것을 막는다. 호출 시점에 읽어야 하므로 모듈 상수가 아니라 함수 안에서 본다.
 * 요청 수준 표시인 body.nested=true도 같은 의미다(HTTP는 x-rb-nested:1 헤더가 컨트롤러에서 nested로 합쳐진다).
 */
export function normalizeCodexInbound(body: Record<string, unknown>): Partial<RbTask> & { goal: string; requestId?: string } {
  const requestId = sanitizeCorrelationId(body.requestId);
  const t: Partial<RbTask> & { goal: string; requestId?: string } = {
    goal: String(body.goal || ''),
    context: body.context as string | undefined,
    workdir: body.workdir as string | undefined,
    testCommand: body.testCommand as string | undefined,
    mode: body.mode === 'live' ? 'live' : 'dry',
    maxIterations: body.maxIterations as number | undefined,
    requester: (body.requester as string) || 'codex',
    source: 'codex',
    ...(requestId ? { requestId } : {}),
  };
  if (process.env.RB_NESTED === '1' || body.nested === true) t.negativeProvider = 'local';
  return t;
}

export const codexConnector: AgentConnector = {
  name: 'codex',
  describeInbound: () => ({
    http: 'POST http://127.0.0.1:18290/connectors/codex/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}',
    cli: 'node C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js run --source codex --goal "..."',
    instructionFile: INSTRUCTION_FILE,
  }),
  normalize: normalizeCodexInbound,
};
