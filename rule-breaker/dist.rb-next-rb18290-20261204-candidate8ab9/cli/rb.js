#!/usr/bin/env node
"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.parseArgs = parseArgs;
/* Rule Breaker CLI — used by Devin / Codex / Antigravity / DOT / Hermes as a sub-agent entrypoint.
   rb health | rb run --goal "..." [--workdir D --test "npm test" --live --source codex --max 3 --local-negative] [--no-wait]
   rb get <runId> | rb metrics | rb smoke | rb mcp (JSON-RPC stdio server for MCP clients) */
const node_crypto_1 = require("node:crypto");
const node_fs_1 = require("node:fs");
const BASE = process.env.RB_URL || 'http://127.0.0.1:18290';
function parseArgs(argv) {
    const out = { positional: [], opts: {} };
    let i = 0;
    if (argv[0] && !argv[0].startsWith('--')) {
        out.cmd = argv[0];
        i = 1;
    }
    for (; i < argv.length; i++) {
        const t = argv[i];
        if (t.startsWith('--')) {
            const name = t.slice(2);
            if (i + 1 < argv.length && !argv[i + 1].startsWith('--'))
                out.opts[name] = argv[++i];
            else
                out.opts[name] = true;
        }
        else
            out.positional.push(t);
    }
    return out;
}
async function call(method, p, body) {
    const r = await fetch(BASE + p, { method, headers: { 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
    const t = await r.text();
    if (!r.ok)
        throw new Error(`HTTP ${r.status} ${p}`);
    try {
        return JSON.parse(t);
    }
    catch {
        return t;
    }
}
async function callLocalAnalysis(route, body) {
    const url = new URL(BASE);
    if (url.protocol !== 'http:' || !['127.0.0.1', '[::1]'].includes(url.hostname) || !url.port ||
        url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
        throw new Error('Rule Breaker analysis requires a literal loopback RB_URL');
    }
    const response = await fetch(new URL(`/runs/local-analysis${route}`, url), {
        method: body ? 'POST' : 'GET',
        headers: { 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined,
        redirect: 'error', signal: AbortSignal.timeout(5000),
    });
    if (!response.ok)
        throw new Error(`Rule Breaker analysis HTTP ${response.status}`);
    return response.json();
}
function brief(run) {
    const last = run.iterations?.[run.iterations.length - 1];
    return {
        runId: run.runId,
        status: run.status,
        iterations: run.iterations?.length,
        lastVerdict: last?.verdict && {
            decision: last.verdict.decision,
            score: last.verdict.score,
            failureCauses: last.verdict.failureCauses,
            confirmedRisks: last.verdict.confirmedRisks,
        },
        plan: last?.neutral?.parsed?.plan,
        gpuPeakMiB: run.gpuPeakMiB,
        error: run.error,
        solVerified: run.solVerified,
        failureCategory: run.failureCategory,
    };
}
async function main() {
    const { cmd, positional, opts } = parseArgs(process.argv.slice(2));
    const arg = (name) => (typeof opts[name] === 'string' ? opts[name] : undefined);
    const flag = (name) => opts[name] !== undefined;
    if (cmd === 'health')
        return console.log(JSON.stringify(await call('GET', '/health'), null, 1));
    if (cmd === 'metrics')
        return console.log(JSON.stringify(await call('GET', '/metrics/summary'), null, 1));
    if (cmd === 'get')
        return console.log(JSON.stringify(await call('GET', `/runs/${positional[0]}`), null, 1));
    if (cmd === 'analyze') {
        if (process.env.RB_NESTED === '1')
            throw new Error('Nested local analysis is disabled');
        const file = arg('goal-file');
        if (!file)
            throw new Error('A bounded --goal-file is required');
        const stats = (0, node_fs_1.statSync)(file);
        if (!stats.isFile() || stats.size > 8192)
            throw new Error('A bounded --goal-file is required');
        const goal = (0, node_fs_1.readFileSync)(file, 'utf8').trim();
        if (!goal || Buffer.byteLength(goal) > 8192)
            throw new Error('A bounded --goal-file is required');
        const requestId = (0, node_crypto_1.randomUUID)().replace(/-/g, '');
        try {
            return console.log(JSON.stringify(await callLocalAnalysis('', { requestId, goal }), null, 1));
        }
        catch (err) {
            throw new Error(`rb-local-${requestId}: ${err instanceof Error ? err.message : 'submission unknown'}`);
        }
    }
    if (cmd === 'analysis-get') {
        const runId = positional[0];
        if (!/^rb-local-[0-9a-f]{32}$/.test(runId || ''))
            throw new Error('A local analysis run ID is required');
        return console.log(JSON.stringify(await callLocalAnalysis(`/${runId}`), null, 1));
    }
    if (cmd === 'mcp') {
        const { serveMcpStdio } = require('./mcp-stdio');
        return serveMcpStdio({ base: BASE });
    }
    if (cmd === 'run' || cmd === 'smoke') {
        const nested = process.env.RB_NESTED === '1' ? { nested: true, negativeProvider: 'local' } : {};
        const body = cmd === 'smoke'
            ? { goal: 'Smoke: propose the smallest TypeScript function isPalindrome(s) ignoring case and non-alphanumerics, with 3 edge-case tests.', mode: 'dry', maxIterations: 1, source: 'cli', negativeProvider: 'local', ...nested }
            : { goal: arg('goal'), context: arg('context'), workdir: arg('workdir'), testCommand: arg('test'), mode: flag('live') ? 'live' : 'dry', maxIterations: arg('max') ? Number(arg('max')) : undefined, source: arg('source') || 'cli', requester: arg('requester'), negativeProvider: flag('local-negative') ? 'local' : 'auto', ...nested };
        if (!body.goal) {
            console.error('--goal required');
            process.exit(2);
        }
        const wait = !flag('no-wait');
        const r = await call('POST', `/runs${wait ? '?wait=true' : ''}`, body);
        console.log(JSON.stringify(wait ? (flag('full') ? r : brief(r)) : r, null, 1));
        process.exit(wait ? (r?.status === 'accepted' ? 0 : 1) : (['failed', 'error', 'blocked', 'escalated'].includes(r?.status) ? 1 : 0));
    }
    console.log('usage: rb health | rb run --goal "..." [--workdir D --test CMD --live --source devin|codex|antigravity|dot|hermes --max N --local-negative --no-wait --full] | rb get <runId> | rb analyze --goal-file FILE | rb analysis-get RUN_ID | rb metrics | rb smoke | rb mcp');
}
if (require.main === module) {
    main().catch((e) => { console.error(String(e?.message || e)); process.exit(1); });
}
//# sourceMappingURL=rb.js.map