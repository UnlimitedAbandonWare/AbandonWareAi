import { Module } from '@nestjs/common';
import { HealthController } from './health.controller';
import { LlmModule } from '../llm/llm.module';
import { TasksModule } from '../tasks/tasks.module';
@Module({ imports: [LlmModule, TasksModule], controllers: [HealthController] })
export class HealthModule {}
