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
exports.MetricsService = void 0;
const common_1 = require("@nestjs/common");
const fs = __importStar(require("fs"));
const rb_config_service_1 = require("../config/rb-config.service");
/** Append-only JSONL metric store (var/metrics/events.jsonl) + summary over persisted runs (var/runs/*.json). */
let MetricsService = class MetricsService {
    cfg;
    maxEventLogBytes = 10 * 1024 * 1024;
    constructor(cfg) {
        this.cfg = cfg;
    }
    emit(ev) {
        const ts = new Date().toISOString();
        const line = JSON.stringify({ ts, ...ev }) + '\n';
        const file = this.cfg.dataPath('metrics', 'events.jsonl');
        const stat = fs.statSync(file, { throwIfNoEntry: false });
        if (stat && stat.size + Buffer.byteLength(line, 'utf8') > this.maxEventLogBytes) {
            const prefix = this.cfg.dataPath('metrics', 'events-' + ts.slice(0, 10));
            let archive = prefix + '.jsonl';
            for (let n = 1; fs.existsSync(archive); n++)
                archive = prefix + '-' + n + '.jsonl';
            fs.renameSync(file, archive);
        }
        fs.appendFileSync(file, line, 'utf8');
    }
    summary(sinceIso, bucket) {
        const dir = this.cfg.dataPath('runs', '.x').replace(/[\\/]\.x$/, '');
        const runs = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith('.json')).map((f) => { try {
            return JSON.parse(fs.readFileSync(`${dir}/${f}`, 'utf8'));
        }
        catch {
            return null;
        } }).filter(Boolean) : [];
        const rs = sinceIso ? runs.filter((r) => r.startedAt >= sinceIso) : runs;
        const finished = rs.filter((r) => r.finishedAt);
        let posTotal = 0, posAdopted = 0, tests = 0, testsOk = 0, selfFix = 0;
        const causes = {};
        const tokens = {};
        const gpuPeak = {};
        const daily = new Map();
        for (const r of rs) {
            const fixes = Math.max(0, r.iterations.length - 1);
            selfFix += fixes;
            if (bucket === 'day') {
                const date = r.startedAt.slice(0, 10);
                const day = daily.get(date) ?? { runs: 0, finished: 0, accepted: 0, selfFixCount: 0 };
                day.runs++;
                day.finished += Number(!!r.finishedAt);
                day.accepted += Number(r.status === 'accepted');
                day.selfFixCount += fixes;
                daily.set(date, day);
            }
            for (const [k, v] of Object.entries(r.gpuPeakMiB || {}))
                gpuPeak[k] = Math.max(gpuPeak[k] || 0, v);
            for (const it of r.iterations) {
                if (it.positive) {
                    posTotal++;
                    if ((it.neutral?.parsed?.chosen || []).length)
                        posAdopted++;
                }
                for (const e of it.verdict?.evidence || [])
                    if (e.kind === 'test') {
                        tests++;
                        if (e.ok)
                            testsOk++;
                    }
                for (const c of it.verdict?.failureCauses || []) {
                    const k = c.split('(')[0].split(':')[0];
                    causes[k] = (causes[k] || 0) + 1;
                }
                for (const b of [it.positive, it.neutral, it.negative]) {
                    if (!b)
                        continue;
                    const k = `${b.branch}:${b.llm.provider}:${b.llm.model}`;
                    tokens[k] = tokens[k] || { prompt: 0, completion: 0, calls: 0 };
                    tokens[k].prompt += b.llm.usage.promptTokens;
                    tokens[k].completion += b.llm.usage.completionTokens;
                    tokens[k].calls++;
                }
            }
        }
        const rate = (a, b) => (b ? +(a / b).toFixed(3) : null);
        return {
            runs: rs.length, finished: finished.length,
            completionRate: rate(rs.filter((r) => r.status === 'accepted').length, finished.length),
            explorationSuccessRate: rate(posAdopted, posTotal),
            codeVerificationPassRate: rate(testsOk, tests),
            selfFixCount: selfFix, avgIterations: rate(rs.reduce((s, r) => s + r.iterations.length, 0), rs.length),
            failureCauses: causes, tokens, gpuPeakMiB: gpuPeak,
            ...(bucket === 'day' && {
                trend: Array.from(daily.keys()).sort().map((date) => {
                    const { runs, finished, accepted, selfFixCount } = daily.get(date);
                    return { date, runs, completionRate: rate(accepted, finished), selfFixCount };
                }),
            }),
            byStatus: rs.reduce((m, r) => { m[r.status] = (m[r.status] || 0) + 1; return m; }, {}),
        };
    }
};
exports.MetricsService = MetricsService;
exports.MetricsService = MetricsService = __decorate([
    (0, common_1.Injectable)(),
    __metadata("design:paramtypes", [rb_config_service_1.RbConfigService])
], MetricsService);
//# sourceMappingURL=metrics.service.js.map