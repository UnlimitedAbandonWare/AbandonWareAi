import { Module } from '@nestjs/common';
import { TasksService } from './tasks.service';
import { RunsController } from './runs.controller';
import { LoopModule } from '../loop/loop.module';
import { BranchesModule } from '../branches/branches.module';
import { PolicyModule } from '../policy/policy.module';
import { ReasoningModule } from '../reasoning/reasoning.module';
import { TelegramChatController } from './telegram-chat.controller';
import { TelegramChatService } from './telegram-chat.service';

@Module({
  imports: [LoopModule, BranchesModule, PolicyModule, ReasoningModule],
  providers: [TasksService, TelegramChatService],
  controllers: [RunsController, TelegramChatController],
  exports: [TasksService, TelegramChatService],
})
export class TasksModule {}
