import * as fs from 'node:fs';
import * as path from 'node:path';

const APPROVED_ADDITION_FILE = 'addition.js';
const MAX_SOURCE_BYTES = 128;
const ADDITION = /^[ \t\r\n]*module\.exports[ \t]*=[ \t]*2[ \t]*\+[ \t]*([0-9])[ \t]*;[ \t\r\n]*$/;

function readApprovedAddition(directory: string): number | undefined {
  const file = path.join(directory, APPROVED_ADDITION_FILE);
  const expected = fs.lstatSync(file);
  if (!expected.isFile() || expected.nlink !== 1 || expected.size > MAX_SOURCE_BYTES) return undefined;

  const fd = fs.openSync(file, 'r');
  try {
    const actual = fs.fstatSync(fd);
    if (actual.dev !== expected.dev || actual.ino !== expected.ino || actual.nlink !== 1) return undefined;
    const buffer = Buffer.alloc(MAX_SOURCE_BYTES + 1);
    const length = fs.readSync(fd, buffer, 0, buffer.length, null);
    if (length > MAX_SOURCE_BYTES || length !== expected.size) return undefined;
    const match = ADDITION.exec(buffer.subarray(0, length).toString('utf8'));
    return match ? 2 + Number(match[1]) : undefined;
  } finally {
    fs.closeSync(fd);
  }
}

export function checkApprovedAddition(directory: string): boolean {
  return readApprovedAddition(directory) === 5;
}

if (require.main === module) {
  try {
    const answer = readApprovedAddition(process.cwd());
    if (answer === undefined) throw new Error('invalid approved fixture');
    if (answer === 5) console.log('approved addition verified');
    else {
      console.error('expected one approved addition that yields 5');
      process.exitCode = 1;
    }
  } catch {
    console.error('approved addition source unavailable');
    process.exitCode = 2;
  }
}
