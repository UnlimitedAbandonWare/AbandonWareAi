import { Module } from '@nestjs/common';
import { BranchesService } from './branches.service';
import { LlmModule } from '../llm/llm.module';
import { ToolsModule } from '../tools/tools.module';
@Module({ imports: [LlmModule, ToolsModule], providers: [BranchesService], exports: [BranchesService] })
export class BranchesModule {}
