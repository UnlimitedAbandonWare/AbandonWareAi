import { Module } from '@nestjs/common';
import { SecretGateService } from './secret-gate.service';
import { LocalGatekeeper } from './local-gatekeeper';

@Module({
  providers: [SecretGateService, LocalGatekeeper],
  exports: [SecretGateService, LocalGatekeeper],
})
export class PolicyModule {}
