import { Injectable } from '@nestjs/common';
import { GateDecision, RbTask } from '../contracts/types';
import { SecretGateService } from './secret-gate.service';

/**
 * LocalGatekeeper: Evaluates whether tasks containing sensitive credentials/passwords
 * can proceed safely under local-only PC execution boundary.
 *
 * Rules:
 * - Credentials and passwords must be wiped before leaving local isolation.
 * - Sensitive tasks (passwords, db credentials, tokens) are pinned to localOnly execution.
 * - Evaluates deterministic permission boundary on user's own machine.
 */
@Injectable()
export class LocalGatekeeper {
  constructor(private readonly secretGate: SecretGateService) {}

  evaluateTask(task: RbTask): { decision: GateDecision; safeForLocal: boolean } {
    const decision = this.secretGate.evaluate(task);
    // Tasks with secrets/passwords are wiped and permitted ONLY in local sandbox.
    const safeForLocal = decision.allowed && !decision.needsUserOk;
    return { decision, safeForLocal };
  }

  wipeSecrets(text: string): string {
    return this.secretGate.redact(text).text;
  }
}
