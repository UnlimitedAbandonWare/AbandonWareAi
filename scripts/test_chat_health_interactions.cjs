const assert = require('assert');
const fs = require('fs');
const path = require('path');

const chatJsPath = path.resolve(__dirname, '..', 'main', 'resources', 'static', 'js', 'chat.js');
const chatHtmlPath = path.resolve(__dirname, '..', 'main', 'resources', 'templates', 'chat-ui.html');
const chatJs = fs.readFileSync(chatJsPath, 'utf8');
const chatHtml = fs.readFileSync(chatHtmlPath, 'utf8');

// 1. Structural assertions: #healthStatus sits outside admin diagnostics block,
// and refreshDebugHeartbeat supports public rail even when debugHeartbeatBar is absent.
assert(chatHtml.includes('id="healthStatus"'), 'chat-ui.html must render #healthStatus');
assert(!chatJs.includes('if (!dom.debugHeartbeatBar || debugHeartbeatAccessBlocked) return;'),
  'refreshDebugHeartbeat must not short-circuit solely because debugHeartbeatBar is absent');
assert(chatJs.includes('hasAdminHeartbeat') && chatJs.includes('hasPublicRail'),
  'refreshDebugHeartbeat must distinguish admin bar vs public health rail');
assert(chatJs.includes('function publicHeartbeatDetail('),
  'publicHeartbeatDetail helper must exist for limited guest statusBand projection');
assert(chatJs.includes("strategyPanel.scrollIntoView?.({ block: \"nearest\" })"),
  'strategyPanel expansion should scroll into view inside dialog');

// 2. Behavioral harness for refreshDebugHeartbeat + publicHeartbeatDetail + compactHealthRailDetail
const sandbox = {
  calls: [],
  healthUpdates: [],
};

function makeSandbox({ hasAdminBar = false, heartbeatImpl, pipelineImpl }) {
  const dom = {
    debugHeartbeatBar: hasAdminBar ? {} : null,
    healthStatus: { textContent: 'checking', dataset: {} },
  };
  let debugHeartbeatAccessBlocked = false;
  let debugHeartbeatInFlight = null;
  const healthUpdates = [];
  const calls = [];
  const safeDebugCockpitDetail = (v) => String(v ?? '-').slice(0, 180);

  function setServerStatusRailHealth(status, detail) {
    healthUpdates.push({ status, detail });
  }

  // Evaluate publicHeartbeatDetail & compactHealthRailDetail & refreshDebugHeartbeat logic
  const fnMatch = chatJs.match(/function compactHealthRailDetail\(detail\) \{[\s\S]*?\n\}/);
  assert(fnMatch, 'compactHealthRailDetail must be extractable');
  const pubMatch = chatJs.match(/function publicHeartbeatDetail\([\s\S]*?\n\}/);
  assert(pubMatch, 'publicHeartbeatDetail must be extractable');
  const refMatch = chatJs.match(/async function refreshDebugHeartbeat\(\) \{[\s\S]*?\n\}/);
  assert(refMatch, 'refreshDebugHeartbeat must be extractable');

  const compactHealthRailDetail = new Function('return (' + fnMatch[0] + ')')();
  const publicHeartbeatDetail = new Function('safeDebugCockpitDetail', 'return (' + pubMatch[0] + ')')(safeDebugCockpitDetail);

  const readHeartbeatJson = async (p) => {
    calls.push(p);
    return heartbeatImpl(p);
  };
  const readPipelineHealthJson = async () => {
    calls.push('/agent/db-context/pipeline-health');
    return pipelineImpl();
  };
  const renderDebugHeartbeat = (d) => calls.push(['renderDebugHeartbeat', d]);
  const setDebugHeartbeatSummary = () => {};
  const setDebugHeartbeatField = () => {};
  const setOrchSignalBadge = () => {};
  const setDebugMissionAxis = () => {};
  const setDebugFlowStep = () => {};
  const localLlmRecoveryDetail = () => '';
  const lastLocalLlmRecovery = null;

  const refreshDebugHeartbeat = new Function(
    'CHAT_UI_HEARTBEAT_API', 'dom', 'safeDebugCockpitDetail',
    'readHeartbeatJson', 'readPipelineHealthJson', 'publicHeartbeatDetail',
    'setServerStatusRailHealth', 'renderDebugHeartbeat',
    'setDebugHeartbeatSummary', 'setDebugHeartbeatField',
    'setOrchSignalBadge', 'setDebugMissionAxis', 'setDebugFlowStep',
    'localLlmRecoveryDetail', 'lastLocalLlmRecovery',
    `let debugHeartbeatAccessBlocked = false;
     let debugHeartbeatInFlight = null;
     ${refMatch[0]}
     return { refreshDebugHeartbeat, isBlocked: () => debugHeartbeatAccessBlocked };`
  )(
    '/api/chat/ui-heartbeat', dom, safeDebugCockpitDetail,
    readHeartbeatJson, readPipelineHealthJson, publicHeartbeatDetail,
    setServerStatusRailHealth, renderDebugHeartbeat,
    setDebugHeartbeatSummary, setDebugHeartbeatField,
    setOrchSignalBadge, setDebugMissionAxis, setDebugFlowStep,
    localLlmRecoveryDetail, lastLocalLlmRecovery
  );

  return { calls, healthUpdates, ...refreshDebugHeartbeat };
}

(async () => {
  // Case A: Guest mode with statusBand: WARN (must NOT hit privileged pipeline-health, must NOT claim OK)
  const g1 = makeSandbox({
    hasAdminBar: false,
    heartbeatImpl: async () => ({ statusBand: 'WARN', reasonCode: 'degraded', optionalLanes: [{ lane: 'agentDbContext', reason: 'agent_db_context_unavailable' }] }),
    pipelineImpl: async () => { throw new Error('FORBIDDEN_PRIVILEGED_CALL'); },
  });
  await g1.refreshDebugHeartbeat();
  assert.deepStrictEqual(g1.calls, ['/api/chat/ui-heartbeat']);
  assert.strictEqual(g1.healthUpdates.length, 1);
  assert.strictEqual(g1.healthUpdates[0].status, 'WARN');
  assert(g1.healthUpdates[0].detail.includes('reason:degraded'));

  // Case B: Guest mode with statusBand: OK -> transitions checking -> OK without calling pipeline-health
  const g2 = makeSandbox({
    hasAdminBar: false,
    heartbeatImpl: async () => ({ statusBand: 'OK', reasonCode: 'ok' }),
    pipelineImpl: async () => { throw new Error('FORBIDDEN_PRIVILEGED_CALL'); },
  });
  await g2.refreshDebugHeartbeat();
  assert.deepStrictEqual(g2.calls, ['/api/chat/ui-heartbeat']);
  assert.strictEqual(g2.healthUpdates[0].status, 'OK');

  // Case C: Guest mode coalesces concurrent refresh calls and stops retries on 401/403/429
  for (const statusCode of [401, 403, 429]) {
    const gErr = makeSandbox({
      hasAdminBar: false,
      heartbeatImpl: async () => { const e = new Error('http_' + statusCode); e.status = statusCode; throw e; },
      pipelineImpl: async () => { throw new Error('FORBIDDEN_PRIVILEGED_CALL'); },
    });
    await Promise.all([gErr.refreshDebugHeartbeat(), gErr.refreshDebugHeartbeat()]);
    assert.strictEqual(gErr.calls.length, 1, 'concurrent calls must coalesce into one fetch');
    assert.strictEqual(gErr.isBlocked(), true, `status ${statusCode} must latch debugHeartbeatAccessBlocked`);
    await gErr.refreshDebugHeartbeat();
    assert.strictEqual(gErr.calls.length, 1, `status ${statusCode} must stop subsequent retries`);
    assert.strictEqual(gErr.healthUpdates[0].status, 'WARN');
  }

  console.log('[AWX][chat-ui][health-interactions] all checks passed');
})();
