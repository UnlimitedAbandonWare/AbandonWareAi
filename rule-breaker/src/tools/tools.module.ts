import { Module } from '@nestjs/common';
import { WebSearchService } from './web-search.service';
import { SandboxRunnerService } from './sandbox-runner.service';
import { EcosystemGroundingService } from './ecosystem-grounding.service';
import { EcosystemToolAdvisor } from './ecosystem-tool-advisor';

@Module({
  providers: [
    WebSearchService,
    SandboxRunnerService,
    EcosystemGroundingService,
    { provide: EcosystemToolAdvisor, useFactory: () => new EcosystemToolAdvisor() },
  ],
  exports: [
    WebSearchService,
    SandboxRunnerService,
    EcosystemGroundingService,
    EcosystemToolAdvisor,
  ],
})
export class ToolsModule {}
