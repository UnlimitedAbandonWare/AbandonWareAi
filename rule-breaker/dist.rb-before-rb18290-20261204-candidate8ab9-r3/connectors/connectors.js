"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.CONNECTORS = void 0;
const antigravity_connector_1 = require("./antigravity.connector");
const codex_connector_1 = require("./codex.connector");
const dot_connector_1 = require("./dot.connector");
const hermes_connector_1 = require("./hermes.connector");
const base = (name, instructionFile) => ({
    name,
    describeInbound: () => ({ http: `POST http://127.0.0.1:18290/connectors/${name}/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}`, cli: `node C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js run --source ${name} --goal "..."`, instructionFile }),
    normalize: (b) => ({ goal: String(b.goal || ''), context: b.context, workdir: b.workdir, testCommand: b.testCommand, mode: b.mode === 'live' ? 'live' : 'dry', maxIterations: b.maxIterations, requester: b.requester || name, source: name }),
});
// 전용 커넥터가 있는 환경은 base() 스텁이 아니라 실제 구현을 등록한다 — 그래야
// HTTP 경유 인입에서도 antigravity 상한·codex RB_NESTED·dot delegate hook이 적용된다.
// devin은 전용 connector 파일이 아직 없으므로 base()를 유지한다.
exports.CONNECTORS = [
    base('devin', 'integrations/devin/SKILL.md'),
    codex_connector_1.codexConnector,
    antigravity_connector_1.antigravityConnector,
    dot_connector_1.dotConnector,
    hermes_connector_1.hermesConnector,
];
//# sourceMappingURL=connectors.js.map