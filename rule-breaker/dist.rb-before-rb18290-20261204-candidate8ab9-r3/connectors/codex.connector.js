"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.codexConnector = void 0;
exports.normalizeCodexInbound = normalizeCodexInbound;
const INSTRUCTION_FILE = 'integrations/codex/AGENTS.rulebreaker.md';
/**
 * codex/dot 인바운드 정규화.
 * RB_NESTED=1 = Rule Breaker 실행 안쪽(negative 분기의 `codex exec` 등)에서
 * 다시 rb를 호출한 경우. 이때 negativeProvider='local'을 강제해 SOL이
 * 자기 자신을 재귀 호출하는 것을 막는다. 호출 시점에 읽어야 하므로 모듈 상수가 아니라 함수 안에서 본다.
 * 요청 수준 표시인 body.nested=true도 같은 의미다(HTTP는 x-rb-nested:1 헤더가 컨트롤러에서 nested로 합쳐진다).
 */
function normalizeCodexInbound(body) {
    const t = {
        goal: String(body.goal || ''),
        context: body.context,
        workdir: body.workdir,
        testCommand: body.testCommand,
        mode: body.mode === 'live' ? 'live' : 'dry',
        maxIterations: body.maxIterations,
        requester: body.requester || 'codex',
        source: 'codex',
    };
    if (process.env.RB_NESTED === '1' || body.nested === true)
        t.negativeProvider = 'local';
    return t;
}
exports.codexConnector = {
    name: 'codex',
    describeInbound: () => ({
        http: 'POST http://127.0.0.1:18290/connectors/codex/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}',
        cli: 'node C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js run --source codex --goal "..."',
        instructionFile: INSTRUCTION_FILE,
    }),
    normalize: normalizeCodexInbound,
};
//# sourceMappingURL=codex.connector.js.map