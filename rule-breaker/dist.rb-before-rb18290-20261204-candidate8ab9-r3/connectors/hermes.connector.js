"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.hermesConnector = void 0;
exports.hermesConnector = {
    name: 'hermes',
    describeInbound: () => ({
        http: 'POST http://127.0.0.1:18290/connectors/hermes/runs?wait=true {"goal":"...","workdir":"...","testCommand":"...","mode":"dry|live"}',
        cli: 'node C:\\AbandonWare\\rule-breaker\\dist\\cli\\rb.js run --source hermes --goal "..."',
        instructionFile: 'integrations/hermes/SKILL.md',
    }),
    normalize(body) {
        const maxIterations = body.maxIterations;
        const nested = body.nested === true || process.env.RB_NESTED === '1';
        return {
            goal: String(body.goal || ''),
            context: body.context,
            workdir: body.workdir,
            testCommand: body.testCommand,
            mode: body.mode === 'live' ? 'live' : 'dry',
            maxIterations: typeof maxIterations === 'number' && Number.isFinite(maxIterations)
                ? Math.min(6, Math.max(1, Math.trunc(maxIterations)))
                : undefined,
            requester: body.requester || 'hermes',
            source: 'hermes',
            ...(nested ? { nested: true, negativeProvider: 'local' } : {}),
        };
    },
};
//# sourceMappingURL=hermes.connector.js.map