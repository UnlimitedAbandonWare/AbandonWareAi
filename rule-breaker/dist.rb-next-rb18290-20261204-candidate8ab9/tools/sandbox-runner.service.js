"use strict";
var __createBinding = (this && this.__createBinding) || (Object.create ? (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    var desc = Object.getOwnPropertyDescriptor(m, k);
    if (!desc || ("get" in desc ? !m.__esModule : desc.writable || desc.configurable)) {
      desc = { enumerable: true, get: function() { return m[k]; } };
    }
    Object.defineProperty(o, k2, desc);
}) : (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    o[k2] = m[k];
}));
var __setModuleDefault = (this && this.__setModuleDefault) || (Object.create ? (function(o, v) {
    Object.defineProperty(o, "default", { enumerable: true, value: v });
}) : function(o, v) {
    o["default"] = v;
});
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
var __importStar = (this && this.__importStar) || (function () {
    var ownKeys = function(o) {
        ownKeys = Object.getOwnPropertyNames || function (o) {
            var ar = [];
            for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) ar[ar.length] = k;
            return ar;
        };
        return ownKeys(o);
    };
    return function (mod) {
        if (mod && mod.__esModule) return mod;
        var result = {};
        if (mod != null) for (var k = ownKeys(mod), i = 0; i < k.length; i++) if (k[i] !== "default") __createBinding(result, mod, k[i]);
        __setModuleDefault(result, mod);
        return result;
    };
})();
var __metadata = (this && this.__metadata) || function (k, v) {
    if (typeof Reflect === "object" && typeof Reflect.metadata === "function") return Reflect.metadata(k, v);
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.SandboxRunnerService = void 0;
const common_1 = require("@nestjs/common");
const child_process_1 = require("child_process");
const fs = __importStar(require("fs"));
const path = __importStar(require("path"));
const rb_config_service_1 = require("../config/rb-config.service");
const SKIP = new Set(['node_modules', '.git', 'dist', 'build', 'var', '.gradle', 'target']);
/** Copies the workdir into var/sandboxes/<runId>/iter-<n>, applies file changes there, runs the test command. Never writes to the original tree. */
let SandboxRunnerService = class SandboxRunnerService {
    cfg;
    constructor(cfg) {
        this.cfg = cfg;
    }
    prepare(runId, iter, workdir) {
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
            try {
                fs.symlinkSync(nm, path.join(dir, 'node_modules'), 'junction');
            }
            catch { /* ignore */ }
        }
        return dir;
    }
    apply(dir, files) {
        const written = [];
        const rootReal = realpathDeep(dir);
        for (const f of files || []) {
            if (!f.path || path.isAbsolute(f.path))
                continue;
            const target = path.resolve(rootReal, f.path);
            if (!insidePath(rootReal, target))
                continue; // path.relative guard (sol-01 ARCH-08: sibling/prefix bypass)
            // resolve ancestor junctions/symlinks so a write cannot escape via a linked parent (sol-02 SEC-04)
            const finalReal = path.join(realpathDeep(path.dirname(target)), path.basename(target));
            if (!insidePath(rootReal, finalReal))
                continue;
            try {
                if (fs.existsSync(finalReal) && fs.lstatSync(finalReal).isSymbolicLink())
                    continue;
            }
            catch {
                continue;
            } // no writes through links
            fs.mkdirSync(path.dirname(finalReal), { recursive: true });
            fs.writeFileSync(finalReal, f.content, 'utf8');
            written.push(f.path);
        }
        return written;
    }
    run(cmd, cwd, timeoutSec = 300) {
        const t0 = Date.now();
        const timeoutMs = timeoutSec * 1000;
        return new Promise((resolve) => {
            const child = (0, child_process_1.spawn)(cmd, { cwd, shell: true, windowsHide: true });
            let out = '';
            let settled = false;
            const finish = (code, reason) => {
                if (settled)
                    return;
                settled = true;
                clearTimeout(timer);
                const summary = tail(out, 1500);
                resolve({ kind: 'test', ok: !reason && code === 0, exitCode: code, durationMs: Date.now() - t0,
                    ...(reason === 'test_timeout' ? { timedOut: true } : {}),
                    summary: reason ? [reason, summary].filter(Boolean).join('\n') : summary });
            };
            const timer = setTimeout(() => {
                finish(null, 'test_timeout');
                child.kill();
            }, timeoutMs);
            const add = (data) => {
                if (settled)
                    return;
                out = (out + data.toString()).slice(-40000);
            };
            child.stdout.on('data', add);
            child.stderr.on('data', add);
            child.on('error', () => finish(null, 'test_spawn_failed'));
            child.once('close', (code) => {
                if (Date.now() - t0 >= timeoutMs)
                    finish(null, 'test_timeout');
                else
                    finish(code);
            });
        });
    }
};
exports.SandboxRunnerService = SandboxRunnerService;
exports.SandboxRunnerService = SandboxRunnerService = __decorate([
    (0, common_1.Injectable)(),
    __metadata("design:paramtypes", [rb_config_service_1.RbConfigService])
], SandboxRunnerService);
function tail(s, n) { return s.length > n ? '…' + s.slice(-n) : s; }
/** Real path of p: realpath of the nearest existing ancestor plus the still-missing tail. */
function realpathDeep(p) {
    const tailSegs = [];
    let cur = path.resolve(p);
    for (;;) {
        try {
            const real = fs.realpathSync(cur);
            return tailSegs.length ? path.join(real, ...tailSegs.reverse()) : real;
        }
        catch {
            const parent = path.dirname(cur);
            if (parent === cur)
                return path.resolve(p);
            tailSegs.push(path.basename(cur));
            cur = parent;
        }
    }
}
/** p strictly below root (path.relative based; no string-prefix compare). */
function insidePath(root, p) {
    const rel = path.relative(root, p);
    return rel !== '' && rel !== '..' && !rel.startsWith('..' + path.sep) && !path.isAbsolute(rel);
}
/** p equal to root or below it. */
function insideOrSame(root, p) {
    return path.relative(root, p) === '' || insidePath(root, p);
}
function copyDir(src, dst) {
    fs.mkdirSync(dst, { recursive: true });
    for (const e of fs.readdirSync(src, { withFileTypes: true })) {
        if (SKIP.has(e.name) || e.name.startsWith('.env'))
            continue; // never copy secret env files
        const s = path.join(src, e.name), d = path.join(dst, e.name);
        if (e.isDirectory())
            copyDir(s, d);
        else if (e.isFile())
            fs.copyFileSync(s, d);
    }
}
//# sourceMappingURL=sandbox-runner.service.js.map