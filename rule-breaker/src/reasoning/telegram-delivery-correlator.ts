import { createHash } from 'node:crypto';

export type TelegramCorrelationId = string | number | bigint;

export interface TelegramChunkManifestEntry {
  index: number;
  total: number;
  utf16Length: number;
  sha256: string;
}

export interface TelegramChunkManifest {
  runId: string;
  total: number;
  digest: string;
  chunks: TelegramChunkManifestEntry[];
}

export interface TelegramDeliveryVerificationChecks {
  updateId: boolean;
  nonce: boolean;
  runId: boolean;
  chatId: boolean;
  messageIdsPositive: boolean;
  messageIdsOrdered: boolean;
  duplicateMessageIds: number;
  missingChunks: number;
  extraChunks: number;
  manifest: boolean;
}

export interface TelegramDeliveryVerificationReport {
  ok: boolean;
  errors: string[];
  checks: TelegramDeliveryVerificationChecks;
}

type UnknownRecord = Record<string, unknown>;
type FenceMarker = { char: '`' | '~'; length: number };

const NONCE_PATTERN = /^[0-9a-f]{32}$/;
const SHA256_PATTERN = /^[0-9a-f]{64}$/;
const MAX_TELEGRAM_UTF16_UNITS = 4096;

function sha256Hex(value: string): string {
  return createHash('sha256').update(value, 'utf8').digest('hex');
}

function correlationText(value: unknown, field: string): string {
  if (typeof value === 'string') {
    if (!value.length) throw new TypeError(`${field} must be a non-empty string`);
    return value;
  }
  if (typeof value === 'number') {
    if (!Number.isSafeInteger(value)) throw new TypeError(`${field} must be a safe integer`);
    return String(value);
  }
  if (typeof value === 'bigint') return value.toString();
  throw new TypeError(`${field} must be a string, safe integer, or bigint`);
}

function safeCorrelationText(value: unknown, field: string): string | undefined {
  try {
    return correlationText(value, field);
  } catch {
    return undefined;
  }
}

export function computeTelegramUpdateNonce(updateId: TelegramCorrelationId): string {
  return sha256Hex(`tg:update:v1:${correlationText(updateId, 'updateId')}`).slice(0, 32);
}

export function computeExpectedRunId(updateId: TelegramCorrelationId): string {
  return `rb-chat-${computeTelegramUpdateNonce(updateId)}`;
}

function stripBlockquoteAndIndent(line: string): string {
  return line.replace(/^(?: {0,3}> ?)* {0,3}/, '');
}

function parseOpeningFence(line: string): FenceMarker | null {
  const char = line[0];
  if (char !== '`' && char !== '~') return null;
  let length = 0;
  while (length < line.length && line[length] === char) length++;
  if (length < 3) return null;
  if (char === '`' && line.slice(length).includes('`')) return null;
  return { char, length };
}

function isClosingFence(line: string, marker: FenceMarker): boolean {
  if (!line.startsWith(marker.char)) return false;
  let length = 0;
  while (length < line.length && line[length] === marker.char) length++;
  return length >= marker.length && line.slice(length).trim() === '';
}

function hasBalancedCodeFences(chunk: string): boolean {
  let position = 0;
  let open: FenceMarker | null = null;
  while (position < chunk.length) {
    const newline = chunk.indexOf('\n', position);
    const lineEnd = newline < 0 ? chunk.length : newline;
    let contentEnd = lineEnd;
    if (contentEnd > position && chunk[contentEnd - 1] === '\r') contentEnd--;
    const nextPosition = lineEnd < chunk.length ? lineEnd + 1 : chunk.length;
    const stripped = stripBlockquoteAndIndent(chunk.slice(position, contentEnd));
    if (open) {
      if (isClosingFence(stripped, open)) open = null;
    } else {
      const marker = parseOpeningFence(stripped);
      if (marker) open = marker;
    }
    position = nextPosition;
  }
  return open === null;
}

export function buildChunkManifest(runId: string, chunks: readonly string[]): TelegramChunkManifest {
  if (typeof runId !== 'string' || !runId.trim()) throw new TypeError('runId must be a non-empty string');
  if (!Array.isArray(chunks)) throw new TypeError('chunks must be an array of non-empty strings');
  if (!chunks.length) throw new RangeError('chunks must contain at least one chunk');
  const total = chunks.length;
  const entries = chunks.map((chunk, offset) => {
    if (typeof chunk !== 'string' || !chunk.length) throw new TypeError(`chunk ${offset + 1} must be a non-empty string`);
    if (chunk.length > MAX_TELEGRAM_UTF16_UNITS) {
      throw new RangeError(`chunk ${offset + 1} exceeds ${MAX_TELEGRAM_UTF16_UNITS} UTF-16 units`);
    }
    if (!hasBalancedCodeFences(chunk)) throw new Error(`chunk ${offset + 1} has unbalanced code fences`);
    return {
      index: offset + 1,
      total,
      utf16Length: chunk.length,
      sha256: sha256Hex(chunk),
    };
  });
  const unsigned = { runId, total, chunks: entries };
  return { runId, total, digest: sha256Hex(JSON.stringify(unsigned)), chunks: entries };
}

function asRecord(value: unknown): UnknownRecord | undefined {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? value as UnknownRecord : undefined;
}

function firstDefined(...values: unknown[]): unknown {
  for (const value of values) if (value !== undefined) return value;
  return undefined;
}

function verificationEnvelope(receiptLike: unknown, expectedLike: unknown): { receipt: UnknownRecord; expected: UnknownRecord; hasExpected: boolean } {
  let receipt = asRecord(receiptLike) ?? {};
  const nestedExpected = asRecord(receipt.expected);
  const expected = asRecord(expectedLike) ?? nestedExpected ?? {};
  const nestedActual = asRecord(receipt.actual) ?? asRecord(receipt.delivery) ?? asRecord(receipt.receipt);
  if (nestedActual) receipt = { ...receipt, ...nestedActual };
  return { receipt, expected, hasExpected: asRecord(expectedLike) !== undefined || nestedExpected !== undefined };
}

function checkCorrelatedId(actualValue: unknown, expectedValue: unknown, field: string, errors: string[]): boolean {
  const actual = safeCorrelationText(actualValue, field);
  const expected = safeCorrelationText(expectedValue, field);
  if (actual === undefined || expected === undefined) {
    errors.push(`${field}_invalid`);
    return false;
  }
  if (actual !== expected) {
    errors.push(`${field}_mismatch`);
    return false;
  }
  return true;
}

function checkExactString(actualValue: unknown, expectedValue: unknown, field: string, pattern: RegExp, errors: string[]): boolean {
  if (typeof actualValue !== 'string' || typeof expectedValue !== 'string' || !pattern.test(actualValue) || !pattern.test(expectedValue)) {
    errors.push(`${field}_invalid`);
    return false;
  }
  if (actualValue !== expectedValue) {
    errors.push(`${field}_mismatch`);
    return false;
  }
  return true;
}

function positiveInteger(value: unknown): bigint | undefined {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0) return BigInt(value);
  if (typeof value === 'bigint' && value > 0n) return value;
  if (typeof value === 'string' && /^[0-9]+$/.test(value)) {
    const parsed = BigInt(value);
    return parsed > 0n ? parsed : undefined;
  }
  return undefined;
}

function extractMessageIds(receipt: UnknownRecord): unknown {
  return firstDefined(
    receipt.messageIds,
    receipt.message_ids,
    receipt.telegramMessageIds,
    receipt.telegram_message_ids,
    Array.isArray(receipt.messages)
      ? receipt.messages.map(message => asRecord(message)?.messageId ?? asRecord(message)?.message_id ?? asRecord(message)?.id)
      : undefined,
  );
}

function extractChunkIndexes(receipt: UnknownRecord): unknown[] | undefined {
  let source = firstDefined(
    receipt.deliveredChunkIndexes,
    receipt.delivered_chunk_indexes,
    receipt.deliveredChunks,
    receipt.delivered_chunks,
    receipt.chunkReceipts,
    receipt.chunk_receipts,
  );
  const indexedRecords = (value: unknown) => Array.isArray(value) && value.some(entry => {
    const record = asRecord(entry);
    return record !== undefined && firstDefined(record.index, record.chunkIndex, record.chunk_index) !== undefined;
  });
  if (source === undefined && indexedRecords(receipt.messages)) source = receipt.messages;
  if (source === undefined && indexedRecords(receipt.chunks)) source = receipt.chunks;
  if (!Array.isArray(source)) return undefined;
  return source.map(entry => {
    const direct = positiveInteger(entry);
    if (direct !== undefined) return entry;
    const record = asRecord(entry);
    return record ? firstDefined(record.index, record.chunkIndex, record.chunk_index) : undefined;
  });
}

function manifestRunId(manifest: UnknownRecord): unknown {
  return firstDefined(manifest.runId, manifest.run_id);
}

function manifestUtf16Length(entry: UnknownRecord): unknown {
  return firstDefined(entry.utf16Length, entry.utf16_length);
}

function canonicalManifest(manifest: UnknownRecord): string | undefined {
  if (!Array.isArray(manifest.chunks)) return undefined;
  const chunks = manifest.chunks.map(entry => {
    const record = asRecord(entry);
    if (!record) return undefined;
    return {
      index: record.index,
      total: record.total,
      utf16Length: manifestUtf16Length(record),
      sha256: record.sha256,
    };
  });
  if (chunks.some(entry => entry === undefined)) return undefined;
  return JSON.stringify({
    runId: manifestRunId(manifest),
    total: manifest.total,
    digest: manifest.digest,
    chunks,
  });
}

function validateManifest(value: unknown, expectedRunId: string | undefined, errors: string[]): { ok: boolean; total?: number; canonical?: string } {
  const manifest = asRecord(value);
  if (!manifest) {
    errors.push('manifest_missing');
    return { ok: false };
  }
  let ok = true;
  const runId = manifestRunId(manifest);
  if (typeof runId !== 'string' || !runId.trim()) {
    errors.push('manifest_run_id_invalid');
    ok = false;
  } else if (expectedRunId && runId !== expectedRunId) {
    errors.push('manifest_run_id_mismatch');
    ok = false;
  }
  const total = manifest.total;
  if (typeof total !== 'number' || !Number.isSafeInteger(total) || total < 1) {
    errors.push('manifest_total_invalid');
    ok = false;
  }
  const entries = manifest.chunks;
  if (!Array.isArray(entries) || (typeof total === 'number' && Number.isSafeInteger(total) && entries.length !== total)) {
    errors.push('manifest_chunk_count_mismatch');
    ok = false;
  }
  if (Array.isArray(entries)) {
    entries.forEach((entryValue, offset) => {
      const entry = asRecord(entryValue);
      if (!entry) {
        errors.push(`manifest_chunk_${offset + 1}_invalid`);
        ok = false;
        return;
      }
      if (entry.index !== offset + 1 || entry.total !== total) {
        errors.push(`manifest_chunk_${offset + 1}_index_mismatch`);
        ok = false;
      }
      const utf16Length = manifestUtf16Length(entry);
      if (typeof utf16Length !== 'number' || !Number.isSafeInteger(utf16Length) ||
          utf16Length < 1 || utf16Length > MAX_TELEGRAM_UTF16_UNITS) {
        errors.push(`manifest_chunk_${offset + 1}_utf16_length_invalid`);
        ok = false;
      }
      if (typeof entry.sha256 !== 'string' || !SHA256_PATTERN.test(entry.sha256)) {
        errors.push(`manifest_chunk_${offset + 1}_sha256_invalid`);
        ok = false;
      }
    });
  }
  if (typeof manifest.digest !== 'string' || !SHA256_PATTERN.test(manifest.digest)) {
    errors.push('manifest_digest_invalid');
    ok = false;
  }
  const canonical = canonicalManifest(manifest);
  if (!canonical) {
    errors.push('manifest_shape_invalid');
    ok = false;
  }
  return { ok, total: typeof total === 'number' && Number.isSafeInteger(total) ? total : undefined, canonical };
}

function expectedChunkCount(expected: UnknownRecord, receipt: UnknownRecord): number | undefined {
  const direct = firstDefined(
    expected.chunkCount,
    expected.chunk_count,
    expected.totalChunks,
    expected.total_chunks,
    receipt.expectedChunkCount,
    receipt.expected_chunk_count,
  );
  if (typeof direct === 'number' && Number.isSafeInteger(direct) && direct > 0) return direct;
  return undefined;
}

function stringChunks(value: unknown): readonly string[] | undefined {
  return Array.isArray(value) && value.every(chunk => typeof chunk === 'string') ? value as readonly string[] : undefined;
}

export function inspectTelegramDeliveryReceipt(receiptLike: unknown, expectedLike?: unknown): TelegramDeliveryVerificationReport {
  const errors: string[] = [];
  const checks: TelegramDeliveryVerificationChecks = {
    updateId: false,
    nonce: false,
    runId: false,
    chatId: false,
    messageIdsPositive: false,
    messageIdsOrdered: false,
    duplicateMessageIds: 0,
    missingChunks: 0,
    extraChunks: 0,
    manifest: false,
  };
  try {
    const { receipt, expected, hasExpected } = verificationEnvelope(receiptLike, expectedLike);
    const actualUpdateId = firstDefined(receipt.updateId, receipt.update_id);
    const expectedUpdateId = firstDefined(
      expected.updateId,
      expected.update_id,
      receipt.expectedUpdateId,
      receipt.expected_update_id,
      hasExpected ? undefined : actualUpdateId,
    );
    checks.updateId = checkCorrelatedId(actualUpdateId, expectedUpdateId, 'update_id', errors);

    const computedNonce = safeCorrelationText(expectedUpdateId, 'update_id') === undefined
      ? undefined
      : computeTelegramUpdateNonce(expectedUpdateId as TelegramCorrelationId);
    const declaredNonce = firstDefined(expected.nonce, expected.requestId, expected.request_id, receipt.expectedNonce, receipt.expected_nonce, receipt.expectedRequestId);
    const actualNonce = firstDefined(receipt.nonce, receipt.requestId, receipt.request_id);
    let nonceOk = checkExactString(actualNonce, computedNonce, 'nonce', NONCE_PATTERN, errors);
    if (declaredNonce !== undefined && declaredNonce !== computedNonce) {
      errors.push('nonce_derivation_mismatch');
      nonceOk = false;
    }
    checks.nonce = nonceOk;

    const computedRunId = safeCorrelationText(expectedUpdateId, 'update_id') === undefined
      ? undefined
      : computeExpectedRunId(expectedUpdateId as TelegramCorrelationId);
    const declaredRunId = firstDefined(expected.runId, expected.run_id, receipt.expectedRunId, receipt.expected_run_id);
    const actualRunId = firstDefined(receipt.runId, receipt.run_id);
    const runIdPattern = /^rb-chat-[0-9a-f]{32}$/;
    let runIdOk = checkExactString(actualRunId, computedRunId, 'run_id', runIdPattern, errors);
    if (declaredRunId !== undefined && declaredRunId !== computedRunId) {
      errors.push('run_id_derivation_mismatch');
      runIdOk = false;
    }
    checks.runId = runIdOk;

    const actualChatId = firstDefined(receipt.chatId, receipt.chat_id);
    const expectedChatId = firstDefined(
      expected.chatId,
      expected.chat_id,
      receipt.expectedChatId,
      receipt.expected_chat_id,
      hasExpected ? undefined : actualChatId,
    );
    checks.chatId = checkCorrelatedId(actualChatId, expectedChatId, 'chat_id', errors);

    const expectedChunks = stringChunks(firstDefined(expected.chunks, receipt.expectedChunks, receipt.expected_chunks, receipt.chunks));
    const actualManifestValue = firstDefined(receipt.manifest, receipt.chunkManifest, receipt.chunk_manifest);
    const manifestValidation = validateManifest(actualManifestValue, typeof computedRunId === 'string' ? computedRunId : undefined, errors);
    let manifestMatches = manifestValidation.ok;
    const expectedManifestValue = firstDefined(expected.manifest, expected.chunkManifest, expected.chunk_manifest, receipt.expectedManifest, receipt.expected_manifest);
    const expectedChunksRunId = typeof computedRunId === 'string' ? computedRunId : undefined;
    let expectedCanonical: string | undefined;
    if (expectedChunks && expectedChunksRunId) {
      try {
        expectedCanonical = canonicalManifest(buildChunkManifest(expectedChunksRunId, expectedChunks) as unknown as UnknownRecord);
      } catch (error) {
        errors.push(`expected_chunks_invalid:${error instanceof Error ? error.message : String(error)}`);
        manifestMatches = false;
      }
    } else if (expectedManifestValue !== undefined) {
      const expectedRecord = asRecord(expectedManifestValue);
      expectedCanonical = expectedRecord ? canonicalManifest(expectedRecord) : undefined;
      if (!expectedCanonical) {
        errors.push('expected_manifest_invalid');
        manifestMatches = false;
      }
    }
    if (expectedCanonical && manifestValidation.canonical && expectedCanonical !== manifestValidation.canonical) {
      errors.push('manifest_digest_or_entries_mismatch');
      manifestMatches = false;
    }
    checks.manifest = manifestMatches;

    const manifestTotal = manifestValidation.total;
    const declaredCount = expectedChunkCount(expected, receipt);
    const expectedCount = expectedChunks?.length ?? declaredCount ?? manifestTotal;
    if (expectedCount !== undefined && manifestTotal !== undefined && expectedCount !== manifestTotal) {
      errors.push('manifest_expected_chunk_count_mismatch');
      checks.manifest = false;
    }

    const rawMessageIds = extractMessageIds(receipt);
    const messageIds = Array.isArray(rawMessageIds) ? rawMessageIds.map(positiveInteger) : [];
    checks.messageIdsPositive = Array.isArray(rawMessageIds) && rawMessageIds.length === messageIds.length &&
      messageIds.every(id => id !== undefined);
    if (!checks.messageIdsPositive) errors.push('message_ids_invalid_or_non_positive');
    checks.messageIdsOrdered = checks.messageIdsPositive && messageIds.every((id, index) =>
      index === 0 || (id as bigint) > (messageIds[index - 1] as bigint));
    if (!checks.messageIdsOrdered) errors.push('message_ids_not_strictly_ordered');
    const idTexts = messageIds.filter((id): id is bigint => id !== undefined).map(id => id.toString());
    checks.duplicateMessageIds = idTexts.length - new Set(idTexts).size;
    if (checks.duplicateMessageIds) errors.push('duplicate_message_ids');

    const count = expectedCount ?? 0;
    checks.missingChunks = Array.isArray(rawMessageIds) ? Math.max(0, count - rawMessageIds.length) : count;
    checks.extraChunks = Array.isArray(rawMessageIds) ? Math.max(0, rawMessageIds.length - count) : count;
    const deliveredIndexes = extractChunkIndexes(receipt);
    if (deliveredIndexes) {
      const seen = new Set<string>();
      let invalidIndex = false;
      let parsedCount = 0;
      for (const value of deliveredIndexes) {
        const parsed = positiveInteger(value);
        if (parsed === undefined || parsed > BigInt(count)) invalidIndex = true;
        else {
          parsedCount++;
          seen.add(parsed.toString());
        }
      }
      const duplicateIndexes = parsedCount - seen.size;
      if (duplicateIndexes) {
        errors.push('duplicate_chunk_indexes');
        checks.extraChunks = Math.max(checks.extraChunks, duplicateIndexes);
      }
      let missing = 0;
      for (let index = 1; index <= count; index++) if (!seen.has(String(index))) missing++;
      if (invalidIndex) {
        errors.push('delivered_chunk_index_invalid');
        checks.missingChunks = Math.max(checks.missingChunks, 1);
      } else {
        checks.missingChunks = Math.max(checks.missingChunks, missing);
      }
    }
    if (checks.missingChunks) errors.push('missing_chunks');
    if (checks.extraChunks) errors.push('extra_chunks');
  } catch (error) {
    errors.push(`verification_input_invalid:${error instanceof Error ? error.message : String(error)}`);
  }
  const ok = checks.updateId && checks.nonce && checks.runId && checks.chatId &&
    checks.messageIdsPositive && checks.messageIdsOrdered && checks.duplicateMessageIds === 0 &&
    checks.missingChunks === 0 && checks.extraChunks === 0 && checks.manifest;
  return { ok, errors, checks };
}

export function verifyTelegramDeliveryReceipt(receipt: unknown, expected?: unknown): boolean {
  return inspectTelegramDeliveryReceipt(receipt, expected).ok;
}
