import { Module } from '@nestjs/common';
import { ConnectorsController } from './connectors.controller';
import { TasksModule } from '../tasks/tasks.module';
@Module({ imports: [TasksModule], controllers: [ConnectorsController] })
export class ConnectorsModule {}
