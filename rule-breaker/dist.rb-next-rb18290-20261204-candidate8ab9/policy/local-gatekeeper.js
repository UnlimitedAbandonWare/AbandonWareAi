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
exports.LocalGatekeeper = void 0;
const common_1 = require("@nestjs/common");
const api_task_classifier_1 = require("./api-task-classifier");
const secret_gate_service_1 = require("./secret-gate.service");
let LocalGatekeeper = class LocalGatekeeper {
    secretGate;
    constructor(secretGate) {
        this.secretGate = secretGate;
    }
    classifyApiTask(task) {
        return (0, api_task_classifier_1.classifyApiTask)(task);
    }
    evaluateTask(task) {
        let decision = this.secretGate.evaluate(task);
        if (decision.allowed && !decision.needsUserOk && this.classifyApiTask(task) === 'credential_exfiltration') {
            decision = {
                ...decision,
                allowed: false,
                sensitive: true,
                localOnly: true,
                reasons: [...decision.reasons, 'local_gatekeeper_denied:credential_exfiltration'],
            };
        }
        return { decision, safeForLocal: decision.allowed && !decision.needsUserOk };
    }
    wipeSecrets(text) {
        return this.secretGate.redact(text).text;
    }
};
exports.LocalGatekeeper = LocalGatekeeper;
exports.LocalGatekeeper = LocalGatekeeper = __decorate([
    (0, common_1.Injectable)(),
    __metadata("design:paramtypes", [secret_gate_service_1.SecretGateService])
], LocalGatekeeper);
//# sourceMappingURL=local-gatekeeper.js.map