import 'reflect-metadata';
import { ValidationPipe } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import { DocumentBuilder, SwaggerModule } from '@nestjs/swagger';
import { AppModule } from './app.module';
import { RbConfigService } from './config/rb-config.service';

async function bootstrap() {
  const app = await NestFactory.create(AppModule, { logger: ['log', 'warn', 'error'] });
  app.useGlobalPipes(new ValidationPipe({ whitelist: true, transform: true }));
  const swaggerDoc = SwaggerModule.createDocument(app, new DocumentBuilder()
    .setTitle('rule-breaker')
    .setDescription('Rule Breaker Three-Way Long-Tail Query Branch API')
    .setVersion('0.1.0')
    .build());
  SwaggerModule.setup('docs', app, swaggerDoc); // loopback-only service: /docs stays local
  app.enableShutdownHooks();
  const cfg = app.get(RbConfigService);
  await app.listen(cfg.cfg.port, '127.0.0.1'); // loopback only: local agents call it; never exposed publicly
  console.log(`[rule-breaker] listening on http://127.0.0.1:${cfg.cfg.port}`);
}
bootstrap().catch((e) => { console.error(`[rule-breaker] bootstrap failed: ${e?.message || e}`); process.exit(1); });
