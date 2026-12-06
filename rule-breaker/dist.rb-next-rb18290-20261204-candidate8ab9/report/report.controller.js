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
exports.ReportController = void 0;
const common_1 = require("@nestjs/common");
const metrics_service_1 = require("../metrics/metrics.service");
const tasks_service_1 = require("../tasks/tasks.service");
const report_html_1 = require("./report.html");
let ReportController = class ReportController {
    metrics;
    tasks;
    constructor(metrics, tasks) {
        this.metrics = metrics;
        this.tasks = tasks;
    }
    summary(since) {
        const fn = this.metrics.summary.bind(this.metrics);
        return fn(since, 'day');
    }
    report(since, limit) {
        return { generatedAt: new Date().toISOString(), summary: this.summary(since), runs: this.tasks.list(Number(limit || 20)) };
    }
    reportHtml(since, limit) {
        return (0, report_html_1.renderReport)(this.summary(since), this.tasks.list(Number(limit || 50)));
    }
};
exports.ReportController = ReportController;
__decorate([
    (0, common_1.Get)('report'),
    __param(0, (0, common_1.Query)('since')),
    __param(1, (0, common_1.Query)('limit')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [String, String]),
    __metadata("design:returntype", void 0)
], ReportController.prototype, "report", null);
__decorate([
    (0, common_1.Get)('report.html'),
    (0, common_1.Header)('Content-Type', 'text/html; charset=utf-8'),
    __param(0, (0, common_1.Query)('since')),
    __param(1, (0, common_1.Query)('limit')),
    __metadata("design:type", Function),
    __metadata("design:paramtypes", [String, String]),
    __metadata("design:returntype", String)
], ReportController.prototype, "reportHtml", null);
exports.ReportController = ReportController = __decorate([
    (0, common_1.Controller)(),
    __metadata("design:paramtypes", [metrics_service_1.MetricsService, tasks_service_1.TasksService])
], ReportController);
//# sourceMappingURL=report.controller.js.map