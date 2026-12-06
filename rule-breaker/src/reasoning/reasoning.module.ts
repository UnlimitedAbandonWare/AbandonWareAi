import { Module } from '@nestjs/common';
import { BranchesModule } from '../branches/branches.module';
import { PolicyModule } from '../policy/policy.module';
import { ToolsModule } from '../tools/tools.module';
import { LocalGpuReadinessProbe } from './gpu-readiness-probe';
import { ReasoningOrchestratorService } from './reasoning-orchestrator.service';

@Module({
  imports: [BranchesModule, PolicyModule, ToolsModule],
  providers: [
    {
      provide: LocalGpuReadinessProbe,
      useFactory: () => new LocalGpuReadinessProbe(),
    },
    ReasoningOrchestratorService,
  ],
  exports: [ReasoningOrchestratorService, LocalGpuReadinessProbe],
})
export class ReasoningModule {}
