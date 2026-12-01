import { Module } from '@nestjs/common';
import { RbConfigModule } from './config/config.module';
import { MetricsModule } from './metrics/metrics.module';
import { TasksModule } from './tasks/tasks.module';
import { ConnectorsModule } from './connectors/connectors.module';
import { HealthModule } from './health/health.module';
@Module({ imports: [RbConfigModule, MetricsModule, TasksModule, ConnectorsModule, HealthModule] })
export class AppModule {}
