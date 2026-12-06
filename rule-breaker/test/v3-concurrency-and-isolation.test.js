const assert = require('node:assert/strict');
const { test } = require('node:test');
const { TelegramChatService } = require('../dist/tasks/telegram-chat.service');

const keyA = 'a'.repeat(64);
const keyB = 'b'.repeat(64);
const keyC = 'c'.repeat(64);
const reqId = (n) => n.toString(16).padStart(32, '0');
const tick = () => new Promise(setImmediate);

async function waitDone(fn, timeoutMs = 2500) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const r = fn();
    if (r.finishedAt) return r;
    await tick();
  }
  assert.fail('receipt did not reach terminal state in time');
}

test('v3 multi-owner concurrency: distinct owners run in parallel without cross-session bleed or cross-cancel', async (t) => {
  const inFlightOwners = new Set();
  let maxConcurrent = 0;
  let releaseA;
  const seenDialogues = [];

  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    async answerConversation(dialogue) {
      const tag = dialogue.includes('OWNER_A_SECRET_CONTEXT') ? 'A' : 'B';
      seenDialogues.push(dialogue);
      inFlightOwners.add(tag);
      if (inFlightOwners.size > maxConcurrent) maxConcurrent = inFlightOwners.size;
      if (tag === 'A') {
        await new Promise((resolve) => { releaseA = resolve; });
      }
      inFlightOwners.delete(tag);
      return { ok: true, provider: 'ollama', model: 'qwen3.5:9b', latencyMs: 2, content: `Reply-${tag}` };
    },
  }, { redact: (text) => ({ text, hits: [] }) }, undefined, { maxActiveOwners: 4 });

  t.after(() => { service.onModuleDestroy(); releaseA?.(); });

  const subA = service.submit(reqId(1), keyA, {
    question: '안녕',
    history: [{ question: 'OWNER_A_SECRET_CONTEXT', answer: 'A-prev' }],
  });
  const subB = service.submit(reqId(2), keyB, {
    question: '안녕',
    history: [{ question: 'OWNER_B_ISOLATED_CONTEXT', answer: 'B-prev' }],
  });

  await tick();
  // Owner B finishes even while Owner A is still blocked in-flight!
  const doneB = await waitDone(() => service.get(subB.runId, keyB));
  assert.equal(doneB.status, 'accepted');
  assert.match(doneB.answer, /Reply-B/);
  assert.equal(maxConcurrent, 2, 'distinct owners must execute concurrently without head-of-line blocking');

  // Strict cross-owner isolation (404 on read or cancel with wrong capability key)
  assert.throws(() => service.get(subA.runId, keyB), { status: 404 });
  assert.throws(() => service.cancel(subA.runId, keyC), { status: 404 });

  // Verify zero cross-contamination of conversation histories
  const bDialogue = seenDialogues.find((d) => d.includes('OWNER_B_ISOLATED_CONTEXT'));
  assert.ok(bDialogue);
  assert.equal(bDialogue.includes('OWNER_A_SECRET_CONTEXT'), false);

  releaseA();
  const doneA = await waitDone(() => service.get(subA.runId, keyA));
  assert.equal(doneA.status, 'accepted');
  assert.match(doneA.answer, /Reply-A/);
});

test('v3 owner-scoped cancellation blocks only cancelling owner while allowing other owners', async (t) => {
  let resolveA;
  const service = new TelegramChatService({
    usesLocalConversationProviders: () => true,
    answerConversation(dialogue) {
      if (dialogue.includes('A-hang')) {
        return new Promise((r) => { resolveA = r; });
      }
      return Promise.resolve({ ok: true, provider: 'ollama', model: 'local', latencyMs: 1, content: 'B-fast-ok' });
    },
  }, { redact: (text) => ({ text, hits: [] }) }, undefined, { maxActiveOwners: 4 });

  t.after(() => { service.onModuleDestroy(); resolveA?.({ ok: false, error: 'cancelled' }); });

  const a1 = service.submit(reqId(10), keyA, { question: '안녕', history: [{ question: 'A-hang', answer: '1' }] });
  await tick();
  assert.equal(service.cancel(a1.runId, keyA).status, 'cancelling');

  // Same owner (keyA) is blocked by cancellation drain barrier (503)
  assert.throws(() => service.submit(reqId(11), keyA, { question: '안녕', history: [] }), { status: 503 });

  // Different owner (keyB) is NOT blocked by keyA's cancelling drain!
  const b1 = service.submit(reqId(12), keyB, { question: '안녕', history: [] });
  const doneB = await waitDone(() => service.get(b1.runId, keyB));
  assert.equal(doneB.status, 'accepted');
  assert.match(doneB.answer, /B-fast-ok/);

  resolveA({ ok: true, provider: 'ollama', model: 'local', latencyMs: 5, content: 'late' });
  const doneA = await waitDone(() => service.get(a1.runId, keyA));
  assert.equal(doneA.reason, 'run_cancelled');
});
