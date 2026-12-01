import { Injectable } from '@nestjs/common';
import { spawn } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';
import { Evidence, FileChange } from '../contracts/types';
import { RbConfigService } from '../config/rb-config.service';

const SKIP = new Set(['node_modules', '.git', 'dist', 'build', 'var', '.gradle', 'target']);

/** Copies the workdir into var/sandboxes/<runId>/iter-<n>, applies file changes there, runs the test command. Never writes to the original tree. */
@Injectable()
export class SandboxRunnerService {
  constructor(private readonly cfg: RbConfigService) {}

  prepare(runId: string, iter: number, workdir: string): string {
    const dst = this.cfg.dataPath('sandboxes', runId, `iter-${iter}`, '.keep');
    const dir = path.dirname(dst);
    const srcReal = realpathDeep(workdir);
    const dstReal = realpathDeep(dir);
    // A project-local var tree is safe only when copyDir excludes its first component.
    const excludedDestination = insidePath(srcReal, dstReal) && SKIP.has(path.relative(srcReal, dstReal).split(path.sep)[0]);
    if (insideOrSame(dstReal, srcReal) || (insidePath(srcReal, dstReal) && !excludedDestination)) {
      throw new Error(`sandbox prepare refused: destination ${dstReal} is inside source ${srcReal}`); // sol-01 ARCH-09
    }
    copyDir(srcReal, dir);
    // node_modules: link instead of copy so tests can run
    const nm = path.join(srcReal, 'node_modules');
    if (fs.existsSync(nm) && !fs.existsSync(path.join(dir, 'node_modules'))) {
      try { fs.symlinkSync(nm, path.join(dir, 'node_modules'), 'junction'); } catch { /* ignore */ }
    }
    return dir;
  }

  apply(dir: string, files: FileChange[]): string[] {
    const written: string[] = [];
    const rootReal = realpathDeep(dir);
    for (const f of files || []) {
      if (!f.path || path.isAbsolute(f.path)) continue;
      const target = path.resolve(rootReal, f.path);
      if (!insidePath(rootReal, target)) continue; // path.relative guard (sol-01 ARCH-08: sibling/prefix bypass)
      // resolve ancestor junctions/symlinks so a write cannot escape via a linked parent (sol-02 SEC-04)
      const finalReal = path.join(realpathDeep(path.dirname(target)), path.basename(target));
      if (!insidePath(rootReal, finalReal)) continue;
      try { if (fs.existsSync(finalReal) && fs.lstatSync(finalReal).isSymbolicLink()) continue; } catch { continue; } // no writes through links
      fs.mkdirSync(path.dirname(finalReal), { recursive: true });
      fs.writeFileSync(finalReal, f.content, 'utf8');
      written.push(f.path);
    }
    return written;
  }

  run(cmd: string, cwd: string, timeoutSec = 300): Promise<Evidence> {
    const t0 = Date.now();
    return new Promise((resolve) => {
      const child = spawn(cmd, { cwd, shell: true, windowsHide: true });
      let out = '';
      const add = (d: Buffer) => { out += d.toString(); if (out.length > 40000) out = out.slice(-40000); };
      child.stdout.on('data', add); child.stderr.on('data', add);
      const timer = setTimeout(() => child.kill(), timeoutSec * 1000);
      child.on('close', (code) => {
        clearTimeout(timer);
        resolve({ kind: 'test', ok: code === 0, exitCode: code, durationMs: Date.now() - t0, summary: tail(out, 1500) });
      });
    });
  }
}
function tail(s: string, n: number): string { return s.length > n ? '…' + s.slice(-n) : s; }
/** Real path of p: realpath of the nearest existing ancestor plus the still-missing tail. */
function realpathDeep(p: string): string {
  const tailSegs: string[] = [];
  let cur = path.resolve(p);
  for (;;) {
    try {
      const real = fs.realpathSync(cur);
      return tailSegs.length ? path.join(real, ...tailSegs.reverse()) : real;
    } catch {
      const parent = path.dirname(cur);
      if (parent === cur) return path.resolve(p);
      tailSegs.push(path.basename(cur));
      cur = parent;
    }
  }
}
/** p strictly below root (path.relative based; no string-prefix compare). */
function insidePath(root: string, p: string): boolean {
  const rel = path.relative(root, p);
  return rel !== '' && rel !== '..' && !rel.startsWith('..' + path.sep) && !path.isAbsolute(rel);
}
/** p equal to root or below it. */
function insideOrSame(root: string, p: string): boolean {
  return path.relative(root, p) === '' || insidePath(root, p);
}
function copyDir(src: string, dst: string): void {
  fs.mkdirSync(dst, { recursive: true });
  for (const e of fs.readdirSync(src, { withFileTypes: true })) {
    if (SKIP.has(e.name) || e.name.startsWith('.env')) continue; // never copy secret env files
    const s = path.join(src, e.name), d = path.join(dst, e.name);
    if (e.isDirectory()) copyDir(s, d); else if (e.isFile()) fs.copyFileSync(s, d);
  }
}
