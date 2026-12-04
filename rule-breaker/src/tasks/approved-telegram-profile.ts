import { NotFoundException, ServiceUnavailableException } from '@nestjs/common';
import { createHash } from 'node:crypto';
import * as fs from 'node:fs';
import * as path from 'node:path';
import type { RbConfigService } from '../config/rb-config.service';

const PROFILE_ID = 'synthetic-addition';
const APPROVED_ADDITION_FILE = 'addition.js';
const FIXTURE = Buffer.from('module.exports = 2 + 2;\n', 'utf8');
const FIXTURE_SHA256 = createHash('sha256').update(FIXTURE).digest('hex');
const PROFILE_DIR = 'synthetic-addition-v1';

function samePath(left: string, right: string): boolean {
  return process.platform === 'win32' ? left.toLowerCase() === right.toLowerCase() : left === right;
}

function isCanonical(file: string): boolean {
  return samePath(fs.realpathSync.native(file), file);
}

function createPlainDirectory(directory: string): void {
  try {
    fs.mkdirSync(directory);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
  }
  if (!fs.lstatSync(directory).isDirectory() || !isCanonical(directory)) throw new Error('invalid directory');
}

function fixtureDirectory(cfg: RbConfigService): string {
  if (!path.isAbsolute(cfg.root)) throw new Error('invalid root');
  let directory = path.resolve(cfg.root);
  if (!fs.lstatSync(directory).isDirectory() || !isCanonical(directory)) throw new Error('invalid root');
  const dataSegments = cfg.cfg.dataDir.split(/[\\/]/);
  if (dataSegments.some((segment) => !/^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(segment) || segment.endsWith('.'))) {
    throw new Error('invalid data directory');
  }
  for (const segment of [...dataSegments, 'approved-telegram-profiles', PROFILE_DIR]) {
    directory = path.join(directory, segment);
    createPlainDirectory(directory);
  }
  return directory;
}

function preserveFixture(directory: string): void {
  const file = path.join(directory, APPROVED_ADDITION_FILE);
  let fd: number | undefined;
  try {
    fd = fs.openSync(file, 'wx');
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
  }
  if (fd !== undefined) {
    try {
      fs.writeFileSync(fd, FIXTURE);
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
  }

  const entry = fs.lstatSync(file);
  if (!entry.isFile() || entry.nlink !== 1 || entry.size !== FIXTURE.length || !isCanonical(file)) {
    throw new Error('invalid fixture');
  }
  const opened = fs.openSync(file, 'r');
  try {
    const actual = fs.fstatSync(opened);
    if (entry.dev !== actual.dev || entry.ino !== actual.ino || actual.nlink !== 1) throw new Error('invalid fixture');
    const bytes = Buffer.alloc(FIXTURE.length + 1);
    const length = fs.readSync(opened, bytes, 0, bytes.length, null);
    if (length !== FIXTURE.length || createHash('sha256').update(bytes.subarray(0, length)).digest('hex') !== FIXTURE_SHA256) {
      throw new Error('fixture changed');
    }
  } finally {
    fs.closeSync(opened);
  }
  const entries = fs.readdirSync(directory);
  if (entries.length !== 1 || entries[0] !== APPROVED_ADDITION_FILE) throw new Error('unexpected fixture content');
}

function commandPath(file: string, singleLink: boolean): string {
  const safe = process.platform === 'win32' ? /^[A-Za-z]:\\[A-Za-z0-9_.\\ -]+$/ : /^\/[A-Za-z0-9_.\/ -]+$/;
  if (!safe.test(file)) throw new Error('invalid verifier path');
  const entry = fs.lstatSync(file);
  if (!entry.isFile() || (singleLink && entry.nlink !== 1) || !isCanonical(file)) throw new Error('invalid verifier path');
  return `"${file}"`;
}

export function approvedTelegramProfile(cfg: RbConfigService, profile: string): {
  goal: string; workdir: string; testCommand: string; allowedFile: string;
} {
  if (profile !== PROFILE_ID) throw new NotFoundException('approved_profile_not_found');
  try {
    const node = commandPath(process.execPath, false);
    const checker = commandPath(path.join(__dirname, 'approved-telegram-check.js'), true);
    const workdir = fixtureDirectory(cfg);
    preserveFixture(workdir);
    return {
      goal: 'Edit only addition.js. Change only the right-hand numeric literal so the exported addition yields 5. Keep the form module.exports = 2 + N;',
      workdir,
      testCommand: `${node} ${checker}`,
      allowedFile: APPROVED_ADDITION_FILE,
    };
  } catch {
    throw new ServiceUnavailableException('approved_profile_unavailable');
  }
}
