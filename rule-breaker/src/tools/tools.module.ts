import { Module } from '@nestjs/common';
import { WebSearchService } from './web-search.service';
import { SandboxRunnerService } from './sandbox-runner.service';
@Module({ providers: [WebSearchService, SandboxRunnerService], exports: [WebSearchService, SandboxRunnerService] })
export class ToolsModule {}
