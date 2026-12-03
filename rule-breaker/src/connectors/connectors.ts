import { AgentConnector } from './connector.types';
import { antigravityConnector } from './antigravity.connector';
import { codexConnector } from './codex.connector';
import { dotConnector } from './dot.connector';
import { hermesConnector } from './hermes.connector';
const base = (name: AgentConnector['name'], instructionFile: string): AgentConnector => ({
  name,
  describeInbound: () => ({ http: `POST http://127.0.0.1:18290/connectors/${name}/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}`, cli: `node C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js run --source ${name} --goal "..."`, instructionFile }),
  normalize: (b) => ({ goal: String(b.goal || ''), context: b.context as string | undefined, workdir: b.workdir as string | undefined, testCommand: b.testCommand as string | undefined, mode: b.mode === 'live' ? 'live' : 'dry', maxIterations: b.maxIterations as number | undefined, requester: (b.requester as string) || name, source: name }),
});
// 전용 커넥터가 있는 환경은 base() 스텁이 아니라 실제 구현을 등록한다 — 그래야
// HTTP 경유 인입에서도 antigravity 상한·codex RB_NESTED·dot delegate hook이 적용된다.
// devin은 전용 connector 파일이 아직 없으므로 base()를 유지한다.
export const CONNECTORS: AgentConnector[] = [
  base('devin', 'integrations/devin/SKILL.md'),
  codexConnector,
  antigravityConnector,
  dotConnector,
  hermesConnector,
];
