"use strict";
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.LoopModule = void 0;
const common_1 = require("@nestjs/common");
const self_fix_loop_service_1 = require("./self-fix-loop.service");
const branches_module_1 = require("../branches/branches.module");
const arbiter_module_1 = require("../arbiter/arbiter.module");
const policy_module_1 = require("../policy/policy.module");
const tools_module_1 = require("../tools/tools.module");
let LoopModule = class LoopModule {
};
exports.LoopModule = LoopModule;
exports.LoopModule = LoopModule = __decorate([
    (0, common_1.Module)({ imports: [branches_module_1.BranchesModule, arbiter_module_1.ArbiterModule, policy_module_1.PolicyModule, tools_module_1.ToolsModule], providers: [self_fix_loop_service_1.SelfFixLoopService], exports: [self_fix_loop_service_1.SelfFixLoopService] })
], LoopModule);
//# sourceMappingURL=loop.module.js.map