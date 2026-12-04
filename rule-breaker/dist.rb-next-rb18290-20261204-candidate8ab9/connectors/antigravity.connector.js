"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.antigravityConnector = exports.AntigravityConnector = void 0;
const MAX_ITER_CAP = 4; // Antigravity inbound is bounded tighter than the global default.
const clampMaxIterations = (v) => {
    const n = Number(v);
    return Number.isFinite(n) ? Math.min(MAX_ITER_CAP, Math.max(1, Math.trunc(n))) : undefined;
};
/** Antigravity connector: workspace-rule file + inbound normalize (no outbound delegation). */
class AntigravityConnector {
    name = 'antigravity';
    describeInbound() {
        return {
            http: 'POST http://127.0.0.1:18290/connectors/antigravity/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}',
            cli: 'node C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js run --source antigravity --goal "..."',
            instructionFile: 'integrations/antigravity/rule-breaker.md',
        };
    }
    normalize(body) {
        return {
            goal: String(body.goal || ''),
            context: body.context,
            workdir: body.workdir,
            testCommand: body.testCommand,
            mode: body.mode === 'live' ? 'live' : 'dry',
            maxIterations: clampMaxIterations(body.maxIterations),
            requester: body.requester || 'antigravity',
            source: 'antigravity',
        };
    }
}
exports.AntigravityConnector = AntigravityConnector;
exports.antigravityConnector = new AntigravityConnector();
//# sourceMappingURL=antigravity.connector.js.map