const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { test } = require('node:test');
const {
  buildChunkManifest,
  computeExpectedRunId,
  computeTelegramUpdateNonce,
  inspectTelegramDeliveryReceipt,
  verifyTelegramDeliveryReceipt,
} = require('../dist/reasoning/telegram-delivery-correlator');

const UPDATE_ID = '123456789';
const NONCE = 'bd50183ffdedc096d29c3c80d70643cf';
const RUN_ID = `rb-chat-${NONCE}`;
const CHAT_ID = -100987654321;
const CHUNKS = [
  '첫째 답변\n```js\nconsole.log("ok");\n```',
  '둘째 답변 💡 끝.',
];

function sha256(value) {
  return createHash('sha256').update(value, 'utf8').digest('hex');
}

function validReceipt(overrides = {}) {
  const manifest = buildChunkManifest(RUN_ID, CHUNKS);
  return {
    updateId: UPDATE_ID,
    nonce: NONCE,
    runId: RUN_ID,
    chatId: CHAT_ID,
    messageIds: [101, 102],
    manifest,
    chunks: CHUNKS,
    ...overrides,
  };
}

function validExpected() {
  return { updateId: UPDATE_ID, chatId: CHAT_ID, chunks: CHUNKS };
}

test('computeTelegramUpdateNonce matches the Python bridge sha256 prefix contract', () => {
  assert.equal(computeTelegramUpdateNonce(UPDATE_ID), NONCE);
  assert.equal(computeTelegramUpdateNonce(Number(UPDATE_ID)), NONCE);
  assert.equal(computeTelegramUpdateNonce(BigInt(UPDATE_ID)), NONCE);
  assert.equal(computeTelegramUpdateNonce('42'), '0b508f0d184a57612490e4f96383c848');
  assert.equal(NONCE, sha256(`tg:update:v1:${UPDATE_ID}`).slice(0, 32));
  assert.throws(() => computeTelegramUpdateNonce(''), TypeError);
  assert.throws(() => computeTelegramUpdateNonce(1.5), TypeError);
});

test('computeExpectedRunId uses the rb-chat service run id derived from the update nonce', () => {
  assert.equal(computeExpectedRunId(UPDATE_ID), RUN_ID);
  assert.match(computeExpectedRunId(UPDATE_ID), /^rb-chat-[0-9a-f]{32}$/);
});

test('buildChunkManifest records one-based i/n indexes, UTF-16 lengths, chunk hashes, and a manifest digest', () => {
  const manifest = buildChunkManifest(RUN_ID, CHUNKS);
  assert.equal(manifest.runId, RUN_ID);
  assert.equal(manifest.total, 2);
  assert.match(manifest.digest, /^[0-9a-f]{64}$/);
  assert.deepEqual(manifest.chunks.map(chunk => [chunk.index, chunk.total]), [[1, 2], [2, 2]]);
  assert.equal(manifest.chunks[0].utf16Length, CHUNKS[0].length);
  assert.equal(manifest.chunks[1].utf16Length, CHUNKS[1].length);
  assert.equal(manifest.chunks[0].sha256, sha256(CHUNKS[0]));
  assert.equal(manifest.chunks[1].sha256, sha256(CHUNKS[1]));
  assert.ok(manifest.chunks.every(chunk => chunk.utf16Length <= 4096));
});

test('buildChunkManifest enforces the 4096 UTF-16 unit Telegram boundary without splitting surrogate pairs', () => {
  const exactBoundary = '가'.repeat(4094) + '💡';
  assert.equal(exactBoundary.length, 4096);
  assert.doesNotThrow(() => buildChunkManifest(RUN_ID, [exactBoundary]));
  const overBoundary = '가'.repeat(4095) + '💡';
  assert.equal(overBoundary.length, 4097);
  assert.throws(() => buildChunkManifest(RUN_ID, [overBoundary]), RangeError);
});

test('buildChunkManifest rejects empty chunks, empty input, and unbalanced code fences', () => {
  assert.throws(() => buildChunkManifest(RUN_ID, []), RangeError);
  assert.throws(() => buildChunkManifest(RUN_ID, ['']), TypeError);
  assert.throws(() => buildChunkManifest(' ', ['text']), TypeError);
  assert.throws(() => buildChunkManifest(RUN_ID, ['```js\nunclosed']), /unbalanced code fences/);
  assert.throws(() => buildChunkManifest(RUN_ID, ['~~~txt\nunclosed\n```']), /unbalanced code fences/);
  assert.doesNotThrow(() => buildChunkManifest(RUN_ID, ['```js\nclosed\n```']));
  assert.doesNotThrow(() => buildChunkManifest(RUN_ID, ['~~~txt\nclosed\n~~~']));
});

test('verifyTelegramDeliveryReceipt accepts exact flat, two-argument, and nested correlation receipts', () => {
  assert.equal(verifyTelegramDeliveryReceipt(validReceipt()), true);
  assert.equal(verifyTelegramDeliveryReceipt(validReceipt(), validExpected()), true);
  assert.equal(verifyTelegramDeliveryReceipt({
    expected: validExpected(),
    actual: validReceipt(),
  }), true);
  const report = inspectTelegramDeliveryReceipt(validReceipt(), validExpected());
  assert.equal(report.ok, true);
  assert.deepEqual(report.errors, []);
  assert.deepEqual(report.checks, {
    updateId: true,
    nonce: true,
    runId: true,
    chatId: true,
    messageIdsPositive: true,
    messageIdsOrdered: true,
    duplicateMessageIds: 0,
    missingChunks: 0,
    extraChunks: 0,
    manifest: true,
  });
});

test('verifyTelegramDeliveryReceipt rejects every exact-correlation mutation', () => {
  const tamperedManifest = buildChunkManifest(RUN_ID, CHUNKS);
  tamperedManifest.chunks[0].sha256 = '0'.repeat(64);
  const cases = {
    updateId_mismatch: validReceipt({ updateId: '987654321' }),
    nonce_mismatch: validReceipt({ nonce: '0'.repeat(32) }),
    run_id_mismatch: validReceipt({ runId: `rb-chat-${'0'.repeat(32)}` }),
    chat_id_mismatch: validReceipt({ chatId: -42 }),
    zero_message_id: validReceipt({ messageIds: [0, 102] }),
    negative_message_id: validReceipt({ messageIds: [101, -102] }),
    descending_message_ids: validReceipt({ messageIds: [102, 101] }),
    duplicate_message_ids: validReceipt({ messageIds: [101, 101] }),
    missing_chunk: validReceipt({ messageIds: [101] }),
    extra_chunk: validReceipt({ messageIds: [101, 102, 103] }),
    tampered_manifest: validReceipt({ manifest: tamperedManifest }),
  };
  for (const [name, receipt] of Object.entries(cases)) {
    assert.equal(verifyTelegramDeliveryReceipt(receipt, validExpected()), false, name);
  }
});

test('verifyTelegramDeliveryReceipt accepts Python-style snake_case aliases and requestId nonce carrier', () => {
  const receipt = validReceipt();
  delete receipt.nonce;
  delete receipt.runId;
  delete receipt.chatId;
  delete receipt.updateId;
  delete receipt.messageIds;
  receipt.requestId = NONCE;
  receipt.run_id = RUN_ID;
  receipt.chat_id = CHAT_ID;
  receipt.update_id = UPDATE_ID;
  receipt.message_ids = [101, 102];
  assert.equal(verifyTelegramDeliveryReceipt(receipt, {
    update_id: UPDATE_ID,
    chat_id: CHAT_ID,
    chunks: CHUNKS,
  }), true);
});

test('verifyTelegramDeliveryReceipt rejects internally consistent but wrong nonce and runId derivations', () => {
  const wrongNonce = computeTelegramUpdateNonce('987654321');
  const wrongRunId = `rb-chat-${wrongNonce}`;
  const receipt = validReceipt({ nonce: wrongNonce, runId: wrongRunId });
  const expected = { ...validExpected(), nonce: wrongNonce, runId: wrongRunId };
  const report = inspectTelegramDeliveryReceipt(receipt, expected);
  assert.equal(report.ok, false);
  assert.equal(report.checks.nonce, false);
  assert.equal(report.checks.runId, false);
  assert.ok(report.errors.includes('nonce_mismatch') || report.errors.includes('nonce_derivation_mismatch'));
  assert.ok(report.errors.includes('run_id_mismatch') || report.errors.includes('run_id_derivation_mismatch'));
});

test('inspectTelegramDeliveryReceipt reports missing chunks and delivered-index gaps distinctly', () => {
  const missing = inspectTelegramDeliveryReceipt(validReceipt({ messageIds: [101] }), validExpected());
  assert.equal(missing.ok, false);
  assert.equal(missing.checks.missingChunks, 1);
  assert.ok(missing.errors.includes('missing_chunks'));

  const gapReceipt = validReceipt({ deliveredChunkIndexes: [1, 1] });
  const gap = inspectTelegramDeliveryReceipt(gapReceipt, validExpected());
  assert.equal(gap.ok, false);
  assert.equal(gap.checks.missingChunks, 1);
  assert.ok(gap.errors.includes('missing_chunks'));
  assert.ok(gap.errors.includes('duplicate_chunk_indexes'));

  const indexedMessages = validReceipt({
    messageIds: undefined,
    messages: [
      { messageId: 101, chunkIndex: 1 },
      { messageId: 102, chunkIndex: 2 },
    ],
  });
  assert.equal(verifyTelegramDeliveryReceipt(indexedMessages, validExpected()), true);

  const missingIndexedMessages = validReceipt({
    messageIds: undefined,
    messages: [
      { messageId: 101, chunkIndex: 1 },
      { messageId: 102, chunkIndex: 1 },
    ],
  });
  const missingIndexReport = inspectTelegramDeliveryReceipt(missingIndexedMessages, validExpected());
  assert.equal(missingIndexReport.ok, false);
  assert.equal(missingIndexReport.checks.missingChunks, 1);
  assert.equal(missingIndexReport.checks.extraChunks, 1);
});
