import { Module } from '@nestjs/common';
import { TasksService } from './tasks.service';
import { RunsController } from './runs.controller';
import { LoopModule } from '../loop/loop.module';
@Module({ imports: [LoopModule], providers: [TasksService], controllers: [RunsController], exports: [TasksService] })
export class TasksModule {}
