"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.TOOLS = void 0;
exports.createHttpBackend = createHttpBackend;
exports.handleRpc = handleRpc;
exports.serveMcpStdio = serveMcpStdio;
/* MCP stdio server for Rule Breaker — JSON-RPC 2.0, one message per line on stdin/stdout.
   handleRpc is pure (backend injected) so tests never touch the network; the real
   backend is plain HTTP to the loopback service (default http://127.0.0.1:18290). */
const node_readline_1 = require("node:readline");
const BASE = process.env.RB_URL || 'http://127.0.0.1:18290';
const PROTOCOL_VERSION = '2024-11-05';
exports.TOOLS = [
    {
        name: 'rb_run',
        description: 'Start a Rule Breaker three-way run (positive/negative/neutral arbiter loop). Returns the run record; waits for the verdict unless wait=false.',
        inputSchema: {
            type: 'object',
            required: ['goal'],
            properties: {
                goal: { type: 'string', description: 'What to accomplish.' },
                context: { type: 'string' },
                workdir: { type: 'string', description: 'Absolute path; live mode writes only into a sandbox copy.' },
                testCommand: { type: 'string', description: 'e.g. "npm test" — the pass/fail source of truth.' },
                mode: { type: 'string', enum: ['dry', 'live'], default: 'dry' },
                maxIterations: { type: 'integer' },
                requester: { type: 'string' },
                wait: { type: 'boolean', default: true, description: 'Wait for the run to finish before returning.' },
            },
        },
    },
    {
        name: 'rb_get',
        description: 'Fetch a Rule Breaker run record by runId.',
        inputSchema: { type: 'object', required: ['runId'], properties: { runId: { type: 'string' } } },
    },
    {
        name: 'rb_metrics',
        description: 'Rule Breaker metrics summary (rates, failure causes, tokens, GPU peaks).',
        inputSchema: { type: 'object', properties: {} },
    },
];
const HEALTH_TOOL = {
    name: 'rb_health',
    description: 'Fetch Rule Breaker service health and queue status.',
    inputSchema: { type: 'object', properties: {} },
};
function createHttpBackend(base = BASE) {
    const call = async (method, path, body) => {
        const r = await fetch(base + path, { method, headers: { 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
        const t = await r.text();
        if (!r.ok)
            throw new Error(`HTTP ${r.status} ${path}`);
        try {
            return JSON.parse(t);
        }
        catch {
            return t;
        }
    };
    return {
        run: (body, wait) => call('POST', `/runs${wait ? '?wait=true' : ''}`, body),
        get: (runId) => call('GET', `/runs/${encodeURIComponent(runId)}`),
        metrics: () => call('GET', '/metrics/summary'),
        health: () => call('GET', '/health'),
    };
}
const ok = (id, result) => ({ jsonrpc: '2.0', id: id ?? null, result });
const err = (id, code, message) => ({ jsonrpc: '2.0', id: id ?? null, error: { code, message } });
const textResult = (value) => ({ content: [{ type: 'text', text: typeof value === 'string' ? value : JSON.stringify(value, null, 1) }] });
const toolError = (text) => ({ isError: true, content: [{ type: 'text', text }] });
async function handleToolCall(req, backend) {
    const p = req.params ?? {};
    const name = p.name;
    const a = p.arguments ?? {};
    if (typeof name !== 'string' || typeof a !== 'object' || a === null)
        return err(req.id, -32602, 'tools/call requires params {name, arguments}');
    try {
        if (name === 'rb_run') {
            if (typeof a.goal !== 'string' || !a.goal)
                return err(req.id, -32602, 'rb_run requires arguments.goal (string)');
            const body = { goal: a.goal, source: 'mcp', mode: a.mode === 'live' ? 'live' : 'dry' };
            for (const k of ['context', 'workdir', 'testCommand', 'maxIterations', 'requester'])
                if (a[k] !== undefined)
                    body[k] = a[k];
            if (process.env.RB_NESTED === '1') {
                body.nested = true;
                body.negativeProvider = 'local';
            }
            const run = await backend.run(body, a.wait !== false);
            const result = textResult(run);
            // Transport success can still carry a rejected submission or failed run.
            if (run && typeof run === 'object' && 'status' in run && ['failed', 'error', 'blocked', 'escalated'].includes(String(run.status))) {
                return ok(req.id, { ...result, isError: true });
            }
            return ok(req.id, result);
        }
        if (name === 'rb_get') {
            if (typeof a.runId !== 'string' || !a.runId)
                return err(req.id, -32602, 'rb_get requires arguments.runId (string)');
            return ok(req.id, textResult(await backend.get(a.runId)));
        }
        if (name === 'rb_metrics')
            return ok(req.id, textResult(await backend.metrics()));
        if (name === 'rb_health')
            return ok(req.id, textResult(await (backend.health?.() ?? { ok: true })));
        return ok(req.id, toolError(`unknown tool: ${name}`));
    }
    catch (e) {
        return ok(req.id, toolError(`tool ${name} failed: ${e?.message || e}`));
    }
}
async function handleRpc(req, backend) {
    if (!req || typeof req !== 'object' || typeof req.method !== 'string')
        return err(req?.id ?? null, -32600, 'invalid request');
    if (req.id === undefined || req.id === null)
        return null; // notifications are never answered
    switch (req.method) {
        case 'initialize':
            return ok(req.id, { protocolVersion: PROTOCOL_VERSION, capabilities: { tools: {} }, serverInfo: { name: 'rule-breaker', version: '0.1.0' } });
        case 'ping':
            return ok(req.id, {});
        case 'tools/list':
            return ok(req.id, { tools: backend.health ? [...exports.TOOLS, HEALTH_TOOL] : exports.TOOLS });
        case 'tools/call':
            return handleToolCall(req, backend);
        default:
            return err(req.id, -32601, `method not found: ${req.method}`);
    }
}
function serveMcpStdio(opts = {}) {
    const backend = opts.backend ?? createHttpBackend(opts.base ?? BASE);
    const input = opts.input ?? process.stdin;
    const output = opts.output ?? process.stdout;
    const pending = new Set();
    return new Promise((resolve, reject) => {
        const rl = (0, node_readline_1.createInterface)({ input, terminal: false });
        rl.on('line', (line) => {
            const s = line.trim();
            if (!s)
                return;
            const p = (async () => {
                let req;
                try {
                    try {
                        req = JSON.parse(s);
                    }
                    catch {
                        output.write(JSON.stringify(err(null, -32700, 'parse error')) + '\n');
                        return;
                    }
                    const res = await handleRpc(req, backend);
                    if (res)
                        output.write(JSON.stringify(res) + '\n');
                }
                catch (e) {
                    try {
                        output.write(JSON.stringify(err(req?.id ?? null, -32603, `internal error: ${e?.message || e}`)) + '\n');
                    }
                    catch { /* stdout gone */ }
                }
            })();
            pending.add(p);
            void p.finally(() => pending.delete(p)).catch(() => undefined);
        });
        rl.on('close', () => { void Promise.all([...pending]).then(() => resolve(), reject); });
        rl.on('error', reject);
        input.on('error', reject);
    });
}
//# sourceMappingURL=mcp-stdio.js.map