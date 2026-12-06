import { BadRequestException, Body, Controller, Get, Headers, NotFoundException, Optional, Param, Post, Query } from '@nestjs/common';
import { CONNECTORS } from './connectors';
import { antigravityConnector } from './antigravity.connector';
import { buildAgentAmplificationPacket, parseAgentTargetRole, sanitizeCorrelationId } from './codex.connector';
import { SecretGateService } from '../policy/secret-gate.service';
import { TasksService } from '../tasks/tasks.service';

function stringList(value: unknown): string[] | undefined {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : undefined;
}

@Controller('connectors')
export class ConnectorsController {
  constructor(private readonly tasks: TasksService, @Optional() private readonly secretGate?: SecretGateService) {}

  @Get('status') status() {
    return {
      ok: true,
      connectors: this.list(),
      accountProtection: antigravityConnector.describeOrchestrationBoundary(),
      roles: ['local-ollama', 'mid-tier', 'sol-6.2', 'devin-swe-2-1-max', 'antigravity-commander'],
    };
  }

  @Get() list() { return CONNECTORS.map((c) => ({ name: c.name, ...c.describeInbound(), outbound: !!c.delegate })); }

  @Post('fanout-packet')
  createFanoutPacket(@Body() body: Record<string, unknown>, @Headers('x-rb-request-id') reqHeader?: string) {
    const targetRole = parseAgentTargetRole(body?.targetRole);
    if (typeof body?.goal !== 'string' || !body.goal.trim()) throw new BadRequestException('goal required');
    return buildAgentAmplificationPacket({
      requestId: sanitizeCorrelationId(body.requestId) ?? sanitizeCorrelationId(reqHeader),
      runId: sanitizeCorrelationId(body.runId),
      targetRole,
      goal: body.goal,
      hypothesis: typeof body.hypothesis === 'string' ? body.hypothesis : undefined,
      axes: stringList(body.axes),
      allowedPaths: stringList(body.allowedPaths),
    }, this.secretGate);
  }

  @Post(':name/runs')
  async run(@Param('name') name: string, @Body() body: Record<string, unknown>, @Query('wait') wait?: string,
            @Headers('x-rb-nested') nestedHeader?: string, @Headers('x-rb-request-id') reqHeader?: string) {
    const c = CONNECTORS.find((x) => x.name === name); if (!c) throw new NotFoundException(name);
    // 중첩 표시: 요청 본문 nested=true 또는 x-rb-nested:1 헤더 = rb 안쪽에서 다시 rb를 호출.
    // negativeProvider='local'을 강제해 SOL 재귀를 막고, nested 플래그를 submit에 넘겨 전용 레인을 쓴다.
    const nested = body?.nested === true || nestedHeader === '1' || process.env.RB_NESTED === '1';
    const t = c.normalize(body || {}); if (!t.goal) throw new BadRequestException('goal required');
    if (nested) t.negativeProvider = 'local';
    const requestId = sanitizeCorrelationId(body?.requestId) ?? sanitizeCorrelationId(reqHeader);
    if (requestId) t.context = [t.context, `[requestId: ${requestId}]`].filter(Boolean).join('\n');
    const run = this.tasks.submit({ ...t, nested });
    return wait === 'true' ? this.tasks.wait(run.runId) : { runId: run.runId, status: run.status, ...(requestId ? { requestId } : {}) };
  }
}
