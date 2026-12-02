'use strict';

const {MODEL, PreviewFailure, readAnswer, requestBody} =
  require('../../../../main/resources/static/assets/g2-display/g2-browser-chat.js');
const {checkG2Live: runG2LiveChecks} = require('./preview_g2_checks.cjs');
const ENDPOINT = 'http://127.0.0.1:18180/api/chat/stream';
const TIMEOUT_MS = 23000;

async function generate(input, conversation, searchMode, controller) {
  const headers = {'content-type': 'application/json', accept: 'text/event-stream'};
  if (conversation.owner) headers.cookie = conversation.owner;
  const response = await fetch(ENDPOINT, {method: 'POST', redirect: 'error', headers,
    body: JSON.stringify(requestBody(input, conversation.sessionId, searchMode)),
    signal: AbortSignal.any([controller.signal, AbortSignal.timeout(TIMEOUT_MS)])});
  const {content, sessionId, ...proof} = await readAnswer(response, conversation.owner ? conversation.sessionId : null);
  const issuedOwner = response.headers.getSetCookie().map(value => value.split(';', 1)[0])
    .find(value => /^ownerKey=/i.test(value));
  const owner = issuedOwner || conversation.owner;
  const validOwner = /^ownerKey=[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(owner || '');
  if (!validOwner || (conversation.owner && (conversation.owner !== owner || conversation.sessionId !== sessionId))) {
    throw new PreviewFailure('preview_session_changed');
  }
  return {content, sessionId, owner, proof: {...proof, http: response.status}};
}

function createBridge(page) {
  let sequence = 0;
  let conversation = null;
  let active;
  const reset = () => {
    const pending = active;
    active = undefined;
    conversation = null;
    pending?.controller.abort();
  };
  page.once('close', reset);
  page.on('framenavigated', frame => { if (frame === page.mainFrame()) reset(); });
  page.on('requestfailed', request => {
    if (request === active?.request) active.controller.abort();
  });
  return async function live(route, state) {
    const request = route.request();
    const frame = request.frame();
    if (frame !== page.mainFrame() || frame.url() !== 'https://g2-preview.invalid/assets/g2-display/index.html') {
      return route.abort();
    }
    let input;
    try { input = request.postDataJSON(); } catch {}
    if (typeof input?.message !== 'string' || !input.message.trim() || input.message.length > 8000) {
      return route.fulfill({status: 400, json: {error: 'invalid_preview_input'}});
    }
    if (input.sessionId === null) {
      reset();
      conversation = {id: ++sequence, sessionId: null, priorTurns: 0};
    } else if (!conversation || input.sessionId !== conversation.id || active) {
      const staleSession = !conversation || input.sessionId !== conversation.id;
      return route.fulfill({
        status: 409,
        headers: {'x-awx-g2-recovery': staleSession ? 'reset-session' : 'retry'},
        json: {error: staleSession ? 'reset_preview_conversation' : 'preview_conversation_busy'}
      });
    }
    const controller = new AbortController();
    const turn = conversation;
    active = {controller, request};
    state.chat++;
    try {
      await deliver(route, frame, input.message, turn, controller, state);
    } finally {
      if (active?.controller === controller) active = undefined;
    }
  };
}

async function deliver(route, frame, message, turn, controller, state) {
  const diagnostics = {priorTurns: turn.priorTurns};
  state.last = diagnostics;
  let result;
  let response;
  try {
    const searchMode = await frame.locator('#g2-preview-search').inputValue();
    if (!['OFF', 'AUTO', 'FORCE_LIGHT'].includes(searchMode)) throw new PreviewFailure('invalid_search_mode', 400);
    diagnostics.searchMode = searchMode;
    result = await generate(message, turn, searchMode, controller);
    response = {json: {content: result.content, sessionId: turn.id}};
  } catch (error) {
    const reason = error.reason || (error.name === 'TimeoutError' ? 'upstream_timeout' : 'upstream_failed');
    const staleBinding = reason === 'preview_session_changed' && Boolean(turn.owner);
    const status = staleBinding ? 409 : error.status || 502;
    Object.assign(diagnostics, {reason, http: status});
    response = {status, json: {error: reason}};
    if (status === 409 || status >= 500) {
      response.headers = {'x-awx-g2-recovery': staleBinding ? 'reset-session' : 'retry'};
    }
  }
  if (controller.signal.aborted) return;
  if (result) Object.assign(diagnostics, result.proof);
  try {
    await route.fulfill(response);
  } catch (error) {
    diagnostics.http = 502;
    diagnostics.reason = 'preview_delivery_failed';
    throw error;
  }
  if (result && !controller.signal.aborted) {
    Object.assign(turn, {owner: result.owner, sessionId: result.sessionId, priorTurns: turn.priorTurns + 1});
  }
}

function checkG2Live(page, state, capture, step, samples) {
  return runG2LiveChecks(page, state, capture, step, samples, MODEL);
}

module.exports = {createBridge, checkG2Live, readAnswer, requestBody};
