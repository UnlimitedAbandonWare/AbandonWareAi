"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
require("reflect-metadata");
const common_1 = require("@nestjs/common");
const core_1 = require("@nestjs/core");
const swagger_1 = require("@nestjs/swagger");
const app_module_1 = require("./app.module");
const rb_config_service_1 = require("./config/rb-config.service");
async function bootstrap() {
    const app = await core_1.NestFactory.create(app_module_1.AppModule, { logger: ['log', 'warn', 'error'] });
    app.useGlobalPipes(new common_1.ValidationPipe({ whitelist: true, transform: true }));
    const swaggerDoc = swagger_1.SwaggerModule.createDocument(app, new swagger_1.DocumentBuilder()
        .setTitle('rule-breaker')
        .setDescription('Rule Breaker Three-Way Long-Tail Query Branch API')
        .setVersion('0.1.0')
        .build());
    swagger_1.SwaggerModule.setup('docs', app, swaggerDoc); // loopback-only service: /docs stays local
    app.enableShutdownHooks();
    const cfg = app.get(rb_config_service_1.RbConfigService);
    await app.listen(cfg.cfg.port, '127.0.0.1'); // loopback only: local agents call it; never exposed publicly
    console.log(`[rule-breaker] listening on http://127.0.0.1:${cfg.cfg.port}`);
}
bootstrap().catch((e) => { console.error(`[rule-breaker] bootstrap failed: ${e?.message || e}`); process.exit(1); });
//# sourceMappingURL=main.js.map