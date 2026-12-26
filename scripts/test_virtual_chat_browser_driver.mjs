import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createInterface } from 'node:readline';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { parseSseFrames, completedTurn } from './virtual_chat_browser_driver.mjs';

const answer = 'The documented result is 408.';
const guidance = '[검증 미완료 · 확인 범위 안내]\n1차 출처에서 확인하지 못했습니다.';
const frame = (type, fields = {}) => 'event: ' + type + '\ndata: ' + JSON.stringify({ type, ...fields }) + '\n\n';
const final = frame('final', { data: answer, traceTurnId: 22, executionTrace: {
  facts: { observedModel: 'observed-fixture', observedProvider: 'fixture', webSearchAttemptCount: 0 },
} });

const citationAnswer = 'The current result is 408 [W1] and it applies since March [W2].';
const citationRows = [
  { marker: 'W1', source: 'https://example.org/current', lineStart: 6, lineEnd: 8 },
  { marker: 'W2', source: 'https://example.org/march' },
];

function fixtureScript(answer, guidance, citationAnswer, citationRows) {
  const byId = id => document.getElementById(id);
  function restoreBubble(mode, restored) {
    const node = document.createElement('article');
    node.className = 'message assistant chat-answer-body';
    node.dataset.state = 'ready';
    if (!restored || mode === 'trace-pointer') node.dataset.answerTraceTurnId = '22';
    if (restored) node.dataset.sessionId = '9';
    else node.dataset.answerTraceSessionId = '9';
    const ownerOnly = mode.startsWith('owner-') && !['owner-conflicts-live', 'owner-both-agree'].includes(mode);
    if (restored || (!ownerOnly && !['no-identity', 'trace-pointer'].includes(mode))) node.dataset.turnId = '202';
    if (restored && mode === 'empty-ui') return node;
    if (mode === 'owner-without-claims') {
      node.textContent = answer;
      return node;
    }
    const swapped = mode === (restored ? 'swapped-ui' : 'swapped-live');
    const wrongBody = mode === 'body-both-ui' || (restored && mode === 'body-ui');
    const shown = wrongBody ? citationAnswer.replace('408', '409') : citationAnswer;
    const rail = restored && mode === 'rail-only-ui' ? document.createElement('aside') : null;
    if (rail) rail.className = 'evidence-rail';
    for (const text of shown.split(/(\[W[12]\])/u)) {
      const index = citationRows.findIndex(row => '[' + row.marker + ']' === text);
      if (index < 0) {
        node.append(text);
        continue;
      }
      const chip = document.createElement('span');
      chip.className = 'answer-citation';
      const panelId = 'fixture-' + citationRows[index].marker;
      chip.innerHTML = '<button data-role="inline-citation" popovertarget="' + panelId + '">' + text + '</button>'
        + '<span class="citation-popover" popover="auto" id="' + panelId + '">'
        + '<a data-role="source-original" href="' + citationRows[swapped ? 1 - index : index].source + '">Source</a>'
        + (index === 0 ? '<span data-role="citation-source-location">줄 6–8</span>' : '') + '</span>';
      if (rail) {
        node.append(text);
        rail.append(chip);
      } else node.append(chip);
    }
    if (rail) node.append(rail);
    if (!restored && mode === 'stale-detail') {
      node.addEventListener('keydown', event => {
        if (event.key === 'Escape' && event.target.textContent === '[W2]') {
          void fetch('/api/chat/sessions/9?staleProbe=true', { keepalive: true }).catch(() => {});
        }
      });
    }
    return node;
  }
  const priorMode = sessionStorage.getItem('restore-fixture');
  if (priorMode) {
    void fetch('/api/chat/sessions/9?restoreProbe=true').then(response => response.json()).then(() => {
      if (priorMode !== 'old-only-ui') byId('chatWindow').append(restoreBubble(priorMode, true));
    });
  }
  byId('chatForm').onsubmit = async event => {
    event.preventDefault();
    const prompt = byId('messageInput').value;
    const send = byId('sendBtn');
    const stop = byId('stopBtn');
    const controller = new AbortController();
    stop.onclick = () => controller.abort();
    send.disabled = true;
    stop.hidden = false;
    try {
      const body = JSON.stringify({ message: prompt === 'unbound' ? 'wrong body' : prompt,
        model: byId('modelSelect').value, searchMode: 'AUTO', useRag: true });
      const post = () => fetch('/api/chat/stream?debug=true', { method: 'POST', body, signal: controller.signal });
      const response = await post();
      if (prompt === 'double') await post();
      if (!response.ok) return;
      const reader = response.body.getReader();
      while (!(await reader.read()).done) {}
      if (prompt.startsWith('restore ')) {
        const mode = prompt.slice('restore '.length);
        sessionStorage.setItem('restore-fixture', mode);
        byId('chatWindow').append(restoreBubble(mode, false));
        return;
      }
      if (prompt === 'missing') return;
      const bubble = document.createElement('article');
      bubble.className = 'message assistant';
      bubble.dataset.state = 'ready';
      bubble.dataset.answerTraceTurnId = prompt === 'wrong trace' ? '21' : '22';
      bubble.innerHTML = '<div class="chat-answer-body"></div><aside data-role="evidence">Evidence title</aside>';
      const content = bubble.firstElementChild;
      if (prompt === 'healthy') {
        const trace = document.createElement('details');
        trace.open = true;
        trace.setAttribute('data-chat-mechanism', '');
        trace.innerHTML = '<summary>Trace</summary><dl data-chat-execution-trace><dd><span>실제 모델 observed-fixture</span>'
          + '<span>응답 제공자 fixture</span></dd></dl>';
        byId('chatWindow').append(bubble, trace);
      } else {
        byId('chatWindow').append(bubble);
      }
      if (prompt === 'hidden') content.hidden = true;
      content.textContent = ['placeholder', 'late'].includes(prompt) ? '확인 중입니다.' : answer;
      if (prompt === 'fragment') content.textContent = 'The documented';
      if (prompt === 'late') setTimeout(() => { content.textContent = answer; }, 280);
      if (prompt === 'guidance') {
        const prose = document.createElement('p');
        prose.textContent = guidance;
        content.replaceWith(prose);
        bubble.classList.add('chat-answer-body');
        bubble.querySelector('[data-role="evidence"]').classList.add('evidence-rail');
      }
    } catch {} finally {
      send.disabled = false;
      stop.hidden = true;
    }
  };
}

const html = [
  '<!doctype html><meta charset="utf-8">',
  '<form id="chatForm"><textarea id="messageInput"></textarea><button id="sendBtn">Send</button></form>',
  '<select id="modelSelect" data-awx-settings-ready="ready"><option>fixture-default</option></select>',
  '<button id="stopBtn" hidden>Stop</button>',
  '<main id="chatWindow"><article class="message assistant" data-state="ready" data-answer-trace-turn-id="21" data-turn-id="201" data-session-id="9">Stale answer</article></main>',
  '<script>(' + fixtureScript.toString() + ')(...' + JSON.stringify([answer, guidance, citationAnswer, citationRows]) + ')</script>',
].join('\n');

let server;
let origin;
const posts = [];
let restoreMode;
let staleDetailReady;
let staleReloadStarted = false;
let staleDetailSent = false;
before(async () => {
  server = createServer(async (req, res) => {
    if (req.url === '/chat') {
      const sendDocument = () => res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(html);
      if (restoreMode === 'stale-detail') {
        staleReloadStarted = true;
        staleDetailReady?.();
        setTimeout(sendDocument, 180);
      } else sendDocument();
      return;
    }
    if (req.method === 'GET' && ['/api/chat/sessions/9?restoreProbe=true',
      '/api/chat/sessions/9?staleProbe=true'].includes(req.url)) {
      const messages = [{ role: 'assistant', turnId: 201, content: 'Stale answer',
        evidence: [{ marker: 'W1', source: 'https://example.org/old' }] }];
      if (restoreMode !== 'missing-saved') {
        const evidence = { 'no-current-evidence': [], 'wrong-location': [{ ...citationRows[0], lineEnd: 9 }, citationRows[1]],
          'swapped-source': [{ ...citationRows[0], source: citationRows[1].source },
            { ...citationRows[1], source: citationRows[0].source }] }[restoreMode] || citationRows;
        messages.push({ role: 'assistant', turnId: restoreMode === 'trace-as-saved-id' ? 22 : 202,
          content: restoreMode === 'body-saved' ? citationAnswer.replace('408', '409') : citationAnswer, evidence });
      }
      const trace = savedId => ({ turnId: savedId, snapshotId: 'turn_22', fields: {
        sessionId: '9', traceTurnId: '22', assistantMessageId: String(savedId),
      } });
      if (restoreMode.startsWith('owner-')) {
        const [older, current] = messages;
        older.traceTurnId = ['owner-duplicate', 'owner-conflicts-live'].includes(restoreMode) ? 22 : 21;
        if (!['owner-missing-current', 'owner-conflicts-live'].includes(restoreMode)) current.traceTurnId = 22;
        if (restoreMode === 'owner-not-assistant') current.role = 'user';
        if (restoreMode === 'owner-unsafe-id') current.turnId = Number.MAX_SAFE_INTEGER + 1;
        if (restoreMode === 'owner-malformed-trace') current.traceTurnId = [22];
        if (restoreMode === 'owner-contradicts-pointer') current.traceTurnId = 21;
        if (restoreMode === 'owner-without-claims') {
          current.content = answer;
          current.evidence = [];
        }
      }
      const turnTraces = { 'trace-pointer': [trace(202)], 'swapped-turn': [trace(201)],
        'owner-both-agree': [trace(202)], 'owner-conflicts-pointer': [trace(201)],
        'owner-contradicts-pointer': [trace(202)] }[restoreMode] || [];
      if (restoreMode === 'stale-detail') {
        if (req.url.endsWith('?staleProbe=true')) {
          staleDetailReady = () => {
            staleDetailSent = true;
            res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ id: 9, messages }));
          };
          if (staleReloadStarted) staleDetailReady();
          return;
        }
        messages.pop();
      }
      res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ id: 9, messages, turnTraces }));
      return;
    }
    if (req.method !== 'POST' || !req.url.startsWith('/api/chat/stream?')) {
      res.writeHead(404).end();
      return;
    }
    let body = '';
    for await (const chunk of req) body += chunk;
    const payload = JSON.parse(body);
    posts.push(payload);
    if (payload.message === 'limited') {
      res.writeHead(429).end();
      return;
    }
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    if (payload.message.startsWith('restore ')) {
      restoreMode = payload.message.slice('restore '.length);
      const cited = restoreMode !== 'owner-without-claims';
      res.end(frame('final', { data: cited ? citationAnswer : answer, sessionId: 9, traceTurnId: 22,
        evidence: cited ? citationRows : [] }));
      return;
    }
    if (['cancel', 'timeout'].includes(payload.message)) {
      res.write(frame('token', { data: 'Partial text' }));
      const timer = setTimeout(() => res.end(final), 1400);
      res.once('close', () => clearTimeout(timer));
      return;
    }
    if (payload.message === 'network drop') {
      res.write(frame('token', { data: 'Partial text' }));
      setTimeout(() => res.destroy(), 60);
      return;
    }
    const legacy = frame('final', { data: answer, modelUsed: 'unverified-model', traceTurnId: 22 });
    res.end({
      duplicate: final + final, truncated: final.trimEnd(), legacy,
      fragment: frame('token', { data: 'The documented' }) + final,
      guidance: frame('final', { data: guidance, traceTurnId: 22, executionTrace: {
        facts: { 'finalAnswer.releaseStatus': 'UNVERIFIED', 'finalAnswer.presentationHeld': false },
      } }),
      disconnect: frame('token', { data: 'Partial text' }),
      error: frame('error', { code: 'fixture_error' }),
    }[payload.message] || final);
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  origin = 'http://127.0.0.1:' + server.address().port;
});
after(() => server.close());

async function withVisitor(run) {
  const driver = fileURLToPath(new URL('./virtual_chat_browser_driver.mjs', import.meta.url));
  const child = spawn(process.execPath, [driver, '--rpc', '--url', origin, '--visitor-default',
    '--timeout-ms', '900', '--presentation-timeout-ms', '650'], { stdio: ['pipe', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.setEncoding('utf8').on('data', text => { stderr += text; });
  const exited = once(child, 'exit');
  child.stdin.on('error', () => {});
  const reader = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  async function rpc(cmd, params) {
    child.stdin.write(JSON.stringify({ cmd, params }) + '\n');
    const { value, done } = await reader.next();
    assert.equal(done, false, stderr);
    return JSON.parse(value);
  }
  try {
    assert.equal((await rpc('init')).ok, true);
    assert.equal((await rpc('configure', { model: 'must-not-select', useRag: false })).ok, true);
    await run(rpc);
  } finally {
    if (!child.stdin.destroyed) await rpc('close').catch(() => {});
    child.stdin.end();
    await exited;
  }
}

test('visitor defaults and valid final use the new visible answer', async () => {
  await withVisitor(async rpc => {
    const obs = await rpc('send-turn', { prompt: 'healthy', searchMode: 'OFF', requestedModel: 'test-selected' });
    assert.deepEqual(posts, [{ message: 'healthy', model: 'fixture-default', searchMode: 'AUTO', useRag: true }]);
    assert.equal(obs.requestBound, true);
    assert.equal(obs.completed, true);
    assert.equal(obs.presentationCompleted, true);
    assert.equal(obs.answerText, answer);
    assert.equal(obs.serverAnswerText, answer);
    assert.equal(obs.selectedModel, 'fixture-default');
    assert.equal(obs.requestedModel, 'fixture-default');
    assert.equal(obs.observedModel, 'observed-fixture');
    assert.equal(obs.traceFacts.webSearchAttemptCount, 0);
    assert.equal(obs.currentTurnTraceBound, true);
    assert.equal(obs.currentTurnTraceMatchesWire, true);
  });
});

test('wire success cannot substitute for missing, hidden, stale or wait-only display', async () => {
  await withVisitor(async rpc => {
    for (const prompt of ['missing', 'hidden', 'wrong trace', 'placeholder', 'fragment', 'late']) {
      assert.equal((await rpc('new-chat')).ok, true);
      const obs = await rpc('send-turn', { prompt });
      const late = prompt === 'late';
      assert.equal(obs.completed, true, prompt);
      assert.equal(obs.presentationCompleted, late, prompt);
      assert.equal(obs.answerText, late ? answer : '', prompt);
      assert.equal(obs.serverAnswerText, answer, prompt);
      assert.equal(obs.currentTurnTraceBound, false, prompt);
      if (prompt === 'fragment') assert.equal(obs.presentationStatus, 'token_fragment');
      if (late) {
        assert.equal(obs.presentationLate, true);
        assert.ok(obs.firstBodyMs >= 200);
      }
    }
  });
});

test('the production Markdown bubble exposes visible guidance without evidence titles', async () => {
  await withVisitor(async rpc => {
    const obs = await rpc('send-turn', { prompt: 'guidance' });
    assert.equal(obs.completed, true);
    assert.equal(obs.serverAnswerText, guidance);
    assert.equal(obs.presentationStatus, 'complete');
    assert.equal(obs.presentationCompleted, true);
    assert.match(obs.answerText, /검증 미완료/);
    assert.match(obs.answerText, /1차 출처에서 확인하지 못했습니다/);
    assert.doesNotMatch(obs.answerText, /Evidence title|Stale answer/);
    assert.equal(obs.traceFacts['finalAnswer.releaseStatus'], 'UNVERIFIED');
  });
});

test('one turn binds one request and recognizes interrupted outcomes', async () => {
  await withVisitor(async rpc => {
    for (const prompt of ['unbound', 'double', 'duplicate', 'truncated', 'disconnect', 'network drop', 'error', 'limited', 'cancel', 'timeout', 'legacy']) {
      assert.equal((await rpc('new-chat')).ok, true);
      const got = await rpc('send-turn', { prompt, cancelMidStreamAfterMs: prompt === 'cancel' ? 60 : 0 });
      assert.equal(got.completed, prompt === 'legacy', prompt);
      assert.equal(got.answerText, prompt === 'legacy' ? answer : '', prompt);
      if (['unbound', 'double'].includes(prompt)) assert.equal(got.requestBound, false, prompt);
      if (prompt === 'cancel') assert.equal(got.cancelled, true);
      if (prompt === 'timeout') assert.equal(got.streamTimedOut, true);
      assert.equal(got.transportDropped, prompt === 'network drop', prompt);
      if (prompt === 'limited') assert.equal(got.httpStatus, 429);
      if (prompt === 'legacy') assert.equal(got.observedModel, null);
    }
  });
});

test('completed stream requires terminal integrity and a healthy transport', () => {
  const stream = { closed: true, httpStatus: 200 };
  assert.equal(completedTurn(parseSseFrames(final), stream, false), true);
  assert.equal(completedTurn(parseSseFrames(final + final), stream, false), false);
  assert.equal(completedTurn(parseSseFrames(final.trimEnd()), stream, false), false);
  assert.equal(completedTurn(parseSseFrames(final), { ...stream, transportError: 'stream_disconnected' }, false), false);
  const partial = frame('final', { data: 'part', generationTermination: { status: 'incomplete' } });
  assert.equal(completedTurn(parseSseFrames(partial), stream, false), false);
});

test('reload ties original and reopened citations to the current saved answer', async t => {
  const modes = ['missing-saved', 'swapped-turn', 'trace-as-saved-id', 'no-identity', 'no-current-evidence',
    'swapped-source', 'wrong-location', 'swapped-live', 'swapped-ui', 'body-saved', 'body-both-ui', 'body-ui',
    'empty-ui', 'old-only-ui', 'valid', 'trace-pointer', 'owner-valid', 'owner-without-claims', 'owner-both-agree',
    'owner-missing-current', 'owner-duplicate', 'owner-not-assistant', 'owner-unsafe-id', 'owner-malformed-trace',
    'owner-conflicts-live', 'owner-conflicts-pointer', 'owner-contradicts-pointer', 'rail-only-ui', 'stale-detail'];
  await withVisitor(async rpc => {
    for (const mode of modes) await t.test(mode, async () => {
      assert.equal((await rpc('new-chat')).ok, true);
      const obs = await rpc('send-turn', { prompt: 'restore ' + mode });
      assert.equal(obs.completed, true);
      assert.equal(obs.presentationCompleted, true);
      const reloaded = await rpc('reload-verify', { chatSessionId: obs.chatSessionId });
      const valid = ['valid', 'trace-pointer', 'owner-valid', 'owner-both-agree'].includes(mode);
      assert.equal(reloaded.ok, true);
      assert.equal(reloaded.citationsPreserved, valid);
      if (valid) {
        assert.equal(reloaded.restoredEvidenceCount, 2);
        assert.equal(reloaded.messagesPreserved, true);
      }
      if (mode.startsWith('owner-')) {
        const bound = valid || mode === 'owner-without-claims';
        assert.equal(reloaded.savedTurnBound, bound);
        assert.equal(reloaded.messagesPreserved, bound);
        assert.equal(reloaded.restoreStatus, valid ? 'verified' : bound ? 'citations_unverified' : 'saved_turn_unbound');
      }
      if (mode === 'rail-only-ui') {
        assert.equal(reloaded.messagesPreserved, true);
        assert.equal(reloaded.restoreStatus, 'citations_unverified');
      }
      if (mode === 'stale-detail') {
        assert.equal(staleDetailSent, true);
        assert.equal(reloaded.detailHttp, 200);
        assert.equal(reloaded.restoredMessageCount, 1);
        assert.equal(reloaded.restoreStatus, 'saved_turn_missing');
      }
    });
  });
});
