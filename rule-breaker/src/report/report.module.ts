import { Module } from '@nestjs/common';
import { TasksModule } from '../tasks/tasks.module';
import { ReportController } from './report.controller';

// MetricsService comes from the @Global MetricsModule; TasksService via TasksModule export.
@Module({ imports: [TasksModule], controllers: [ReportController] })
export class ReportModule {}
