"use strict";
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
var __metadata = (this && this.__metadata) || function (k, v) {
    if (typeof Reflect === "object" && typeof Reflect.metadata === "function") return Reflect.metadata(k, v);
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.HealthController = void 0;
const common_1 = require("@nestjs/common");
const rb_config_service_1 = require("../config/rb-config.service");
const ollama_provider_1 = require("../llm/ollama.provider");
const tasks_service_1 = require("../tasks/tasks.service");
function isReady(ps) {
    return ps !== null && typeof ps === 'object' &&
        !('error' in ps) && 'models' in ps && Array.isArray(ps.models);
}
let HealthController = class HealthController {
    cfg;
    ollama;
    tasks;
    constructor(cfg, ollama, tasks) {
        this.cfg = cfg;
        this.ollama = ollama;
        this.tasks = tasks;
    }
    async health() {
        const a = this.cfg.cfg.agents;
        const [pos, neu] = await Promise.all([this.ollama.ps(a.positive.baseUrl), this.ollama.ps(a.neutral.baseUrl)]);
        const positiveReady = isReady(pos);
        const neutralReady = isReady(neu);
        const ready = positiveReady && neutralReady;
        return {
            ok: true,
            name: this.cfg.cfg.name,
            time: new Date().toISOString(),
            queue: this.tasks.stats(),
            ollama: {
                positive: { url: a.positive.baseUrl, ps: pos },
                neutral: { url: a.neutral.baseUrl, ps: neu },
            },
            ready,
            positiveReady,
            neutralReady,
            ...(!ready && {
                reason: [!positiveReady && 'positive', !neutralReady && 'neutral'].filter(Boolean).join(', ') +
                    ' Ollama /api/ps unavailable',
            }),
        };
    }
    config() { return this.cfg.publicView(); }
};
exports.HealthController = HealthController;
__decorate([
    (0, common_1.Get)('health'),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", []),
    __metadata("design:returntype", Promise)
], HealthController.prototype, "health", null);
__decorate([
    (0, common_1.Get)('config'),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", []),
    __metadata("design:returntype", void 0)
], HealthController.prototype, "config", null);
exports.HealthController = HealthController = __decorate([
    (0, common_1.Controller)(),
    __metadata("design:paramtypes", [rb_config_service_1.RbConfigService, ollama_provider_1.OllamaProvider, tasks_service_1.TasksService])
], HealthController);
//# sourceMappingURL=health.controller.js.map