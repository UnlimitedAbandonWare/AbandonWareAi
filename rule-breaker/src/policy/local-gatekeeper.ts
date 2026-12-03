import { Injectable } from '@nestjs/common';
import { GateDecision, RbTask } from '../contracts/types';
import { ApiTaskKind, classifyApiTask } from './api-task-classifier';
import { SecretGateService } from './secret-gate.service';

@Injectable()
export class LocalGatekeeper {
  constructor(private readonly secretGate: SecretGateService) {}

  classifyApiTask(task: RbTask): ApiTaskKind {
    return classifyApiTask(task);
  }

  evaluateTask(task: RbTask): { decision: GateDecision; safeForLocal: boolean } {
    let decision = this.secretGate.evaluate(task);
    if (decision.allowed && !decision.needsUserOk && this.classifyApiTask(task) === 'credential_exfiltration') {
      decision = {
        ...decision,
        allowed: false,
        sensitive: true,
        localOnly: true,
        reasons: [...decision.reasons, 'local_gatekeeper_denied:credential_exfiltration'],
      };
    }
    return { decision, safeForLocal: decision.allowed && !decision.needsUserOk };
  }

  wipeSecrets(text: string): string {
    return this.secretGate.redact(text).text;
  }
}
