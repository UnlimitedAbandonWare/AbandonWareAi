"use strict";
var __decorate = (this && this.__decorate) || function (decorators, target, key, desc) {
    var c = arguments.length, r = c < 3 ? target : desc === null ? desc = Object.getOwnPropertyDescriptor(target, key) : desc, d;
    if (typeof Reflect === "object" && typeof Reflect.decorate === "function") r = Reflect.decorate(decorators, target, key, desc);
    else for (var i = decorators.length - 1; i >= 0; i--) if (d = decorators[i]) r = (c < 3 ? d(r) : c > 3 ? d(target, key, r) : d(target, key)) || r;
    return c > 3 && r && Object.defineProperty(target, key, r), r;
};
Object.defineProperty(exports, "__esModule", { value: true });
exports.LlmModule = void 0;
const common_1 = require("@nestjs/common");
const config_module_1 = require("../config/config.module");
const metrics_module_1 = require("../metrics/metrics.module");
const ollama_provider_1 = require("./ollama.provider");
const codex_oauth_provider_1 = require("./codex-oauth.provider");
const openai_compat_provider_1 = require("./openai-compat.provider");
let LlmModule = class LlmModule {
};
exports.LlmModule = LlmModule;
exports.LlmModule = LlmModule = __decorate([
    (0, common_1.Module)({
        imports: [config_module_1.RbConfigModule, metrics_module_1.MetricsModule],
        providers: [ollama_provider_1.OllamaProvider, codex_oauth_provider_1.CodexOAuthProvider, openai_compat_provider_1.OpenAICompatProvider],
        exports: [ollama_provider_1.OllamaProvider, codex_oauth_provider_1.CodexOAuthProvider, openai_compat_provider_1.OpenAICompatProvider],
    })
], LlmModule);
//# sourceMappingURL=llm.module.js.map