import { Injectable } from '@nestjs/common';
import { GateDecision, RbTask } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';

const SECRET_PATTERNS: [string, RegExp][] = [
  ['password_assignment', /\b(spring\.datasource\.password|spring\.data\.neo4j\.password|db_password|pass(word)?|pwd|passwd)\s*[:=]\s*["']?[^\s"']+["']?/gi],
  ['json_password', /"(password|passwd|pwd|db_password|secret)"\s*:\s*"[^"]+"/gi],
  ['uri_password', /([?&](?:pass(?:word)?|pwd|secret)=)[^&\s]+/gi],
  ['db_url_with_creds', /\b[a-z][a-z0-9+.-]*:\/\/[^\s:/@]+:[^\s@]+@[^\s]+/gi],
  ['openai_key', /\bsk-[A-Za-z0-9_-]{16,}/g],
  ['google_key', /\bAIza[0-9A-Za-z_-]{20,}/g],
  ['bearer', /\bBearer\s+[A-Za-z0-9._-]{16,}/gi],
  ['private_key', /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g],
  ['jwt', /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/g],
];
const SENSITIVE_TOPIC = /(db|database|datasource|neo4j|mysql|postgres|redis)\s*(password|비밀번호|creds?|credential)|\.env\b|비밀번호|secret|토큰|token|api[_ ]?key/i;

const EXEC_EXT = /\.(exe|cmd|bat|ps1|com)$/i;
const PS_ALIAS: Record<string, string> = { rm: 'remove-item', del: 'remove-item', kill: 'stop-process', spps: 'stop-process' };
const GIT_OPTS_WITH_VALUE = new Set(['-c', '--git-dir', '--work-tree', '--exec-path', '--namespace']);

function canonArgvToken(t: string): string {
  let s = (t || '').replace(/^["']+|["']+$/g, '').toLowerCase();
  if (EXEC_EXT.test(s)) {
    s = s.replace(/\\/g, '/');
    s = s.slice(s.lastIndexOf('/') + 1).replace(EXEC_EXT, '');
  }
  return PS_ALIAS[s] || s;
}

function argvTokens(raw: string): string[] {
  // Preserve quoted option values; only a shell's command payload is parsed again as commands.
  const rawTokens = (raw || '').match(/"[^"]*"|'[^']*'|[^\s;|&()<>]+/g) || [];
  const toks = rawTokens.map(canonArgvToken);
  const out: string[] = [];
  for (let i = 0; i < toks.length; i++) {
    out.push(toks[i]);
    const shell = toks[i] === 'cmd' ? /^(\/c|\/k)$/ :
      /^(powershell|pwsh)$/.test(toks[i]) ? /^-(command|c)$/ : null;
    if (shell) {
      const flag = toks.findIndex((t, n) => n > i && shell.test(t));
      if (flag >= 0 && flag + 1 < toks.length) {
        const payload = rawTokens.slice(flag + 1);
        const command = payload.length === 1 ? payload[0].replace(/^("|')([\s\S]*)\1$/, '$2') : payload.join(' ');
        out.push(...argvTokens(command));
        break;
      }
    }
    if (toks[i] === 'git') {
      while (i + 1 < toks.length && toks[i + 1].startsWith('-')) {
        const opt = toks[++i];
        if (GIT_OPTS_WITH_VALUE.has(opt) && i + 1 < toks.length) i++;
      }
    }
  }
  return out;
}

function argvMatch(stream: string[], entry: string): boolean {
  const need = (entry || '').split(/[\s;|&()<>]+/).map(canonArgvToken).filter(Boolean);
  if (!need.length) return false;
  const last = need.length - 1;
  for (let i = 0; i + need.length <= stream.length; i++) {
    let ok = true;
    for (let j = 0; j < need.length; j++) {
      const rootPath = j === last && /^(\/|[a-z]:\\)$/i.test(need[j]);
      if (!(rootPath ? stream[i + j].startsWith(need[j]) : stream[i + j] === need[j])) { ok = false; break; }
    }
    if (ok) return true;
  }
  return false;
}

/**
 * Hard rules first (deterministic), model opinion second. Hard rules cannot be overridden by any branch.
 * - Secrets detected or secret topic -> localOnly: negative branch gets the redacted text only, or runs locally.
 * - hardDeny commands -> allowed=false. needsUserOk commands -> needsUserOk=true (Rule Breaker stops and asks).
 * - Aggressive password wiping: all password assignments, connection strings, credentials are completely wiped/redacted.
 */
@Injectable()
export class SecretGateService {
  constructor(private readonly cfg: RbConfigService) {}

  redact(text: string): { text: string; hits: string[] } {
    let out = text || ''; const hits: string[] = [];
    for (const [name, re] of SECRET_PATTERNS) {
      if (out.match(re)) {
        hits.push(name);
        out = out.replace(re, `[REDACTED:${name}]`);
      }
    }
    const secretEnvs = this.cfg?.cfg?.policy?.secretEnvNames || ['DB_PASSWORD', 'SPRING_DATASOURCE_PASSWORD', 'OPENAI_API_KEY', 'GEMINI_API_KEY', 'NEO4J_PASSWORD'];
    for (const envName of secretEnvs) {
      const v = process.env[envName];
      if (v && v.length >= 6 && out.includes(v)) {
        hits.push(`env:${envName}`);
        out = out.split(v).join(`[REDACTED:env:${envName}]`);
      }
    }
    return { text: out, hits };
  }

  evaluate(task: RbTask): GateDecision {
    const g = this.redact(task.goal);
    const c = this.redact(task.context || '');
    const t = this.redact(task.testCommand || '');
    const allRaw = `${task.goal}\n${task.context || ''}\n${task.testCommand || ''}`;
    const argv = argvTokens(allRaw);
    const reasons: string[] = [];
    const hits = [...g.hits, ...c.hits, ...t.hits];
    if (hits.length) reasons.push(`secret_values_detected:${[...new Set(hits)].join(',')}`);
    const topic = SENSITIVE_TOPIC.test(allRaw);
    if (topic) reasons.push('sensitive_topic');

    const hardDenyList = this.cfg?.cfg?.policy?.hardDeny || [];
    const deny = hardDenyList.filter((d) => argvMatch(argv, d));

    const needsUserOkList = this.cfg?.cfg?.policy?.needsUserOk || [];
    const ask = needsUserOkList.filter((d) => argvMatch(argv, d));

    if (deny.length) reasons.push(`hard_deny:${deny.join('|')}`);
    if (ask.length) reasons.push(`needs_user_ok:${ask.join('|')}`);

    const sensitive = hits.length > 0 || topic;
    return {
      sensitive,
      localOnly: sensitive,
      allowed: deny.length === 0,
      needsUserOk: ask.length > 0,
      reasons,
      redactedGoal: g.text,
      redactedContext: c.text || undefined,
    };
  }

  /** Deterministic check for model-proposed commands/files before they run in the sandbox. */
  checkCommand(cmd: string): { ok: boolean; reason?: string } {
    const argv = argvTokens(cmd);
    const hardDenyList = this.cfg?.cfg?.policy?.hardDeny || [];
    const d = hardDenyList.find((x) => argvMatch(argv, x));
    return d ? { ok: false, reason: `hard_deny:${d}` } : { ok: true };
  }
}
