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
exports.RbConfigService = void 0;
const common_1 = require("@nestjs/common");
const fs = __importStar(require("fs"));
const path = __importStar(require("path"));
let RbConfigService = class RbConfigService {
    root;
    cfg;
    profile;
    constructor() {
        this.root = process.env.RB_ROOT || path.resolve(__dirname, '..', '..');
        const file = process.env.RB_CONFIG || path.join(this.root, 'rb.config.json');
        this.cfg = JSON.parse(fs.readFileSync(file, 'utf8'));
        const neutral = this.cfg.agents.neutral;
        if (process.env.RB_PROFILE) {
            const selector = process.env.RB_PROFILE;
            const fileName = /^[\w-]+$/.test(selector)
                ? path.join(this.root, 'profiles', selector + '.profile.json')
                : path.resolve(this.root, selector);
            if (path.extname(fileName).toLowerCase() !== '.json')
                throw new Error('RB_PROFILE requires a JSON profile');
            let overlay;
            try {
                overlay = JSON.parse(fs.readFileSync(fileName, 'utf8'));
            }
            catch {
                throw new Error('RB_PROFILE could not be read as JSON');
            }
            if (!overlay || typeof overlay !== 'object' || Array.isArray(overlay))
                throw new Error('Invalid RB_PROFILE object');
            const fields = overlay;
            neutral.model = this.neutralModel(fields.model) ?? neutral.model;
            neutral.fallbackModel = this.neutralModel(fields.fallbackModel) ?? neutral.fallbackModel;
            neutral.numCtx = this.neutralContext(fields.numCtx) ?? neutral.numCtx;
            if (typeof fields.temperature === 'number' && fields.temperature >= 0 && fields.temperature <= 2) {
                neutral.temperature = fields.temperature;
            }
            this.profile = path.parse(fileName).name.replace(/\.profile$/i, '');
        }
        // Env overrides take precedence over the optional profile.
        if (process.env.RB_POSITIVE_URL)
            this.cfg.agents.positive.baseUrl = process.env.RB_POSITIVE_URL;
        if (process.env.RB_NEUTRAL_URL)
            this.cfg.agents.neutral.baseUrl = process.env.RB_NEUTRAL_URL;
        const model = this.neutralModel(process.env.RB_NEUTRAL_MODEL);
        const fallbackModel = this.neutralModel(process.env.RB_FALLBACK_MODEL);
        const neutralFallbackModel = this.neutralModel(process.env.RB_NEUTRAL_FALLBACK_MODEL);
        const numCtx = this.neutralContext(process.env.RB_NEUTRAL_NUM_CTX);
        if (model)
            neutral.model = model;
        if (fallbackModel)
            neutral.fallbackModel = fallbackModel;
        if (neutralFallbackModel)
            neutral.fallbackModel = neutralFallbackModel;
        if (numCtx !== undefined)
            neutral.numCtx = numCtx;
        if (process.env.RB_PORT)
            this.cfg.port = Number(process.env.RB_PORT);
    }
    neutralModel(value) {
        if (typeof value !== 'string' || !/^[a-z\d][a-z\d._/-]*(?::[a-z\d][a-z\d._-]*)?$/i.test(value))
            return undefined;
        const parts = value.toLowerCase().split(/[/:]/);
        return parts.includes('groq') || parts.includes('qwen3-coder') ? undefined : value;
    }
    neutralContext(value) {
        const ctx = typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : value;
        if (typeof ctx === 'number' && Number.isInteger(ctx) && ctx > 0)
            return Math.min(ctx, 32768);
        return undefined;
    }
    dataPath(...p) {
        const d = path.join(this.root, this.cfg.dataDir, ...p);
        fs.mkdirSync(path.dirname(d), { recursive: true });
        return d;
    }
    persona(name) {
        try {
            return fs.readFileSync(path.join(this.root, this.cfg.agents[name].persona), 'utf8');
        }
        catch {
            return '';
        }
    }
    /** Public view: never includes secret values (only env var NAMES and whether they are set). */
    publicView() {
        const a = this.cfg.agents;
        return {
            name: this.cfg.name, port: this.cfg.port, loop: this.cfg.loop, profile: this.profile,
            agents: Object.fromEntries(Object.entries(a).map(([k, v]) => [k, {
                    role: v.role, provider: v.provider, model: v.model, baseUrl: v.baseUrl, temperature: v.temperature, numCtx: v.numCtx,
                    reasoningEffort: v.reasoningEffort, webSearch: v.webSearch,
                    fallbacks: (v.fallbacks || []).map(f => ({ provider: f.provider, model: f.model, keyEnv: f.keyEnv, keyPresent: !!process.env[f.keyEnv] })),
                }])),
        };
    }
};
exports.RbConfigService = RbConfigService;
exports.RbConfigService = RbConfigService = __decorate([
    (0, common_1.Injectable)(),
    __metadata("design:paramtypes", [])
], RbConfigService);
//# sourceMappingURL=rb-config.service.js.map