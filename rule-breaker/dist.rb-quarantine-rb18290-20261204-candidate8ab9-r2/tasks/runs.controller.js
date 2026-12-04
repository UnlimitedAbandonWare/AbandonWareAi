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
var __param = (this && this.__param) || function (paramIndex, decorator) {
    return function (target, key) { decorator(target, key, paramIndex); }
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.RunsController = void 0;
const common_1 = require("@nestjs/common");
const tasks_service_1 = require("./tasks.service");
let RunsController = class RunsController {
    tasks;
    constructor(tasks) {
        this.tasks = tasks;
    }
    async create(body, wait) {
        if (!body?.goal || typeof body.goal !== 'string')
            throw new common_1.BadRequestException('goal required');
        const run = this.tasks.submit(body);
        return wait === 'true' ? this.tasks.wait(run.runId) : { runId: run.runId, status: run.status, error: run.error };
    }
    createLocalAnalysis(body, capability) {
        if (typeof body?.requestId !== 'string' || !/^[0-9a-f]{32}$/.test(body.requestId) ||
            typeof body.goal !== 'string' || !body.goal.trim() || Buffer.byteLength(body.goal) > 8192) {
            throw new common_1.BadRequestException('requestId and bounded goal required');
        }
        if (capability !== undefined && (typeof capability !== 'string' || !/^[0-9a-f]{64}$/.test(capability))) {
            throw new common_1.BadRequestException('invalid cancellation capability format');
        }
        const run = this.tasks.submitLocalAnalysis(body.requestId, body.goal.trim(), capability);
        return this.tasks.localAnalysisReceipt(run.runId);
    }
    getLocalAnalysis(id) {
        if (!/^rb-local-[0-9a-f]{32}$/.test(id))
            throw new common_1.NotFoundException();
        return this.tasks.localAnalysisReceipt(id);
    }
    cancelLocalAnalysis(id, capability) {
        if (!/^rb-local-[0-9a-f]{32}$/.test(id) || typeof capability !== 'string' || !/^[0-9a-f]{64}$/.test(capability)) {
            throw new common_1.NotFoundException();
        }
        return this.tasks.cancelQueuedLocalAnalysis(id, capability);
    }
    list(limit) { return this.tasks.list(Number(limit || 20)); }
    get(id) { return this.tasks.get(id); }
};
exports.RunsController = RunsController;
__decorate([
    (0, common_1.Post)(),
    __param(0, (0, common_1.Body)()),
    __param(1, (0, common_1.Query)('wait')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [Object, String]),
    __metadata("design:returntype", Promise)
], RunsController.prototype, "create", null);
__decorate([
    (0, common_1.Post)('local-analysis'),
    (0, common_1.HttpCode)(202),
    __param(0, (0, common_1.Body)()),
    __param(1, (0, common_1.Headers)('x-rb-cancel-capability')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [Object, String]),
    __metadata("design:returntype", void 0)
], RunsController.prototype, "createLocalAnalysis", null);
__decorate([
    (0, common_1.Get)('local-analysis/:id'),
    __param(0, (0, common_1.Param)('id')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [String]),
    __metadata("design:returntype", void 0)
], RunsController.prototype, "getLocalAnalysis", null);
__decorate([
    (0, common_1.Post)('local-analysis/:id/cancel'),
    (0, common_1.HttpCode)(200),
    __param(0, (0, common_1.Param)('id')),
    __param(1, (0, common_1.Headers)('x-rb-cancel-capability')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [String, String]),
    __metadata("design:returntype", void 0)
], RunsController.prototype, "cancelLocalAnalysis", null);
__decorate([
    (0, common_1.Get)(),
    __param(0, (0, common_1.Query)('limit')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [String]),
    __metadata("design:returntype", void 0)
], RunsController.prototype, "list", null);
__decorate([
    (0, common_1.Get)(':id'),
    __param(0, (0, common_1.Param)('id')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [String]),
    __metadata("design:returntype", void 0)
], RunsController.prototype, "get", null);
exports.RunsController = RunsController = __decorate([
    (0, common_1.Controller)('runs'),
    __metadata("design:paramtypes", [tasks_service_1.TasksService])
], RunsController);
//# sourceMappingURL=runs.controller.js.map