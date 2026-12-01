import { AgentConnector } from './connector.types';
import { RbTask, RunRecord } from '../contracts/types';

const INSTRUCTION_FILE = 'integrations/dot/DOT_RULEBREAKER.md';
const MAX_CHANNEL_LINE = 300; // GROK_DOT_CHANNEL 한 줄 상한
const MAX_ITEM = 48; // 채널 줄 안 item 슬러그 상한

// secret-gate.service.ts의 SECRET_PATTERNS와 같은 형태 — 채널 줄 스크럽용 최소 로컬 사본
// (게이트 목록은 모듈 비공개라 필요한 것만 둔다).
const SECRET_PATTERNS: RegExp[] = [
  /\b(pass(word)?|pwd|passwd)\s*[:=]\s*\S+/gi,
  /\b[a-z][a-z0-9+.-]*:\/\/[^\s:/@]+:[^\s@]+@[^\s]+/gi,
  /\bsk-[A-Za-z0-9_-]{16,}/g,
  /\bAIza[0-9A-Za-z_-]{20,}/g,
  /\bBearer\s+[A-Za-z0-9._-]{16,}/g,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/g,
];

/** 채널 줄에 넣을 item 슬러그. [A-Za-z0-9._-]만 남기고 선행·후행 구분자를 제거한다. */
export function sanitizeItem(raw: unknown): string {
  const s = String(raw || '')
    .replace(/[^A-Za-z0-9._-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^[-.]+|[-.]+$/g, '');
  return (s || 'run').slice(0, MAX_ITEM);
}

const scrubSecrets = (line: string): string => {
  let out = line;
  for (const re of SECRET_PATTERNS) out = out.replace(re, '[REDACTED]');
  return out;
};

/**
 * GROK_DOT_CHANNEL 한 줄을 문자열로 만든다 — 채널 파일에는 쓰지 않는다(caller가 chan.py로 붙인다).
 * 형식: dot -> grok | RB_RUN | <item> | runId=<id> status=<status> | var\rb-<item>.json
 * item 기본값 = task.id -> runId. 300자 상한 + 비밀 패턴 스크럽.
 */
export function channelLine(run: RunRecord, item?: string): string {
  const it = sanitizeItem(item || run.task?.id || run.runId);
  const line = `dot -> grok | RB_RUN | ${it} | runId=${run.runId} status=${run.status} | var\\rb-${it}.json`;
  return scrubSecrets(line).slice(0, MAX_CHANNEL_LINE);
}

/** dot 인바운드 정규화 — base()와 같은 형태, source/requester만 dot로 고정한다. */
export function normalizeDotInbound(body: Record<string, unknown>): Partial<RbTask> & { goal: string } {
  return {
    goal: String(body.goal || ''),
    context: body.context as string | undefined,
    workdir: body.workdir as string | undefined,
    testCommand: body.testCommand as string | undefined,
    mode: body.mode === 'live' ? 'live' : 'dry',
    maxIterations: body.maxIterations as number | undefined,
    requester: (body.requester as string) || 'dot',
    source: 'dot',
  };
}

export const dotConnector: AgentConnector = {
  name: 'dot',
  describeInbound: () => ({
    http: 'POST http://127.0.0.1:18290/connectors/dot/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}',
    cli: 'node C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js run --source dot --goal "..."',
    instructionFile: INSTRUCTION_FILE,
  }),
  normalize: normalizeDotInbound,
  delegate: async (run: RunRecord) => ({ ok: true, ref: channelLine(run) }),
};
