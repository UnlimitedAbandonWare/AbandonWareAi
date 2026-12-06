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
exports.ConnectorsController = void 0;
const common_1 = require("@nestjs/common");
const connectors_1 = require("./connectors");
const tasks_service_1 = require("../tasks/tasks.service");
let ConnectorsController = class ConnectorsController {
    tasks;
    constructor(tasks) {
        this.tasks = tasks;
    }
    list() { return connectors_1.CONNECTORS.map((c) => ({ name: c.name, ...c.describeInbound(), outbound: !!c.delegate })); }
    async run(name, body, wait, nestedHeader) {
        const c = connectors_1.CONNECTORS.find((x) => x.name === name);
        if (!c)
            throw new common_1.NotFoundException(name);
        // 중첩 표시: 요청 본문 nested=true 또는 x-rb-nested:1 헤더 = rb 안쪽에서 다시 rb를 호출.
        // negativeProvider='local'을 강제해 SOL 재귀를 막고, nested 플래그를 submit에 넘겨 전용 레인을 쓴다.
        const nested = body?.nested === true || nestedHeader === '1' || process.env.RB_NESTED === '1';
        const t = c.normalize(body || {});
        if (!t.goal)
            throw new common_1.BadRequestException('goal required');
        if (nested)
            t.negativeProvider = 'local';
        const run = this.tasks.submit({ ...t, nested });
        return wait === 'true' ? this.tasks.wait(run.runId) : { runId: run.runId, status: run.status };
    }
};
exports.ConnectorsController = ConnectorsController;
__decorate([
    (0, common_1.Get)(),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", []),
    __metadata("design:returntype", void 0)
], ConnectorsController.prototype, "list", null);
__decorate([
    (0, common_1.Post)(':name/runs'),
    __param(0, (0, common_1.Param)('name')),
    __param(1, (0, common_1.Body)()),
    __param(2, (0, common_1.Query)('wait')),
    __param(3, (0, common_1.Headers)('x-rb-nested')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [String, Object, String, String]),
    __metadata("design:returntype", Promise)
], ConnectorsController.prototype, "run", null);
exports.ConnectorsController = ConnectorsController = __decorate([
    (0, common_1.Controller)('connectors'),
    __metadata("design:paramtypes", [tasks_service_1.TasksService])
], ConnectorsController);
//# sourceMappingURL=connectors.controller.js.map