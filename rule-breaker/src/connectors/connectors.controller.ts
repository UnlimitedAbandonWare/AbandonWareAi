import { BadRequestException, Body, Controller, Get, Headers, NotFoundException, Param, Post, Query } from '@nestjs/common';
import { CONNECTORS } from './connectors';
import { TasksService } from '../tasks/tasks.service';
@Controller('connectors')
export class ConnectorsController {
  constructor(private readonly tasks: TasksService) {}
  @Get() list() { return CONNECTORS.map((c) => ({ name: c.name, ...c.describeInbound(), outbound: !!c.delegate })); }
  @Post(':name/runs')
  async run(@Param('name') name: string, @Body() body: Record<string, unknown>, @Query('wait') wait?: string, @Headers('x-rb-nested') nestedHeader?: string) {
    const c = CONNECTORS.find((x) => x.name === name); if (!c) throw new NotFoundException(name);
    // 중첩 표시: 요청 본문 nested=true 또는 x-rb-nested:1 헤더 = rb 안쪽에서 다시 rb를 호출.
    // negativeProvider='local'을 강제해 SOL 재귀를 막고, nested 플래그를 submit에 넘겨 전용 레인을 쓴다.
    const nested = body?.nested === true || nestedHeader === '1' || process.env.RB_NESTED === '1';
    const t = c.normalize(body || {}); if (!t.goal) throw new BadRequestException('goal required');
    if (nested) t.negativeProvider = 'local';
    const run = this.tasks.submit({ ...t, nested });
    return wait === 'true' ? this.tasks.wait(run.runId) : { runId: run.runId, status: run.status };
  }
}
