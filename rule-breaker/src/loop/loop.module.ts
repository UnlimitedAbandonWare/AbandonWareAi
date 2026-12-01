import { Module } from '@nestjs/common';
import { SelfFixLoopService } from './self-fix-loop.service';
import { BranchesModule } from '../branches/branches.module';
import { ArbiterModule } from '../arbiter/arbiter.module';
import { PolicyModule } from '../policy/policy.module';
import { ToolsModule } from '../tools/tools.module';
@Module({ imports: [BranchesModule, ArbiterModule, PolicyModule, ToolsModule], providers: [SelfFixLoopService], exports: [SelfFixLoopService] })
export class LoopModule {}
