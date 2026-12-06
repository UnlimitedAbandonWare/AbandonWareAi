import { BadRequestException, Body, Controller, Get, Headers, HttpCode, NotFoundException, Param, Post, Query } from '@nestjs/common';
import { timingSafeEqual } from 'node:crypto';
import { TasksService } from './tasks.service';
import { RbTask } from '../contracts/types';

@Controller('runs')
export class RunsController {
  constructor(private readonly tasks: TasksService) {}
  @Post()
  async create(@Body() body: Partial<RbTask> & { goal: string; nested?: boolean }, @Query('wait') wait?: string) {
    if (!body?.goal || typeof body.goal !== 'string') throw new BadRequestException('goal required');
    const run = this.tasks.submit(body);
    return wait === 'true' ? this.tasks.wait(run.runId) : { runId: run.runId, status: run.status, error: run.error };
  }
  @Post('local-analysis') @HttpCode(202)
  createLocalAnalysis(@Body() body: { goal?: unknown; requestId?: unknown },
                      @Headers('x-rb-cancel-capability') capability?: string) {
    if (typeof body?.requestId !== 'string' || !/^[0-9a-f]{32}$/.test(body.requestId) ||
        typeof body.goal !== 'string' || !body.goal.trim() || Buffer.byteLength(body.goal) > 8192) {
      throw new BadRequestException('requestId and bounded goal required');
    }
    if (capability !== undefined && (typeof capability !== 'string' || !/^[0-9a-f]{64}$/.test(capability))) {
      throw new BadRequestException('invalid cancellation capability format');
    }
    const run = this.tasks.submitLocalAnalysis(body.requestId, body.goal.trim(), capability);
    return this.tasks.localAnalysisReceipt(run.runId);
  }
  @Get('local-analysis/:id')
  getLocalAnalysis(@Param('id') id: string) {
    if (!/^rb-local-[0-9a-f]{32}$/.test(id)) throw new NotFoundException();
    return this.tasks.localAnalysisReceipt(id);
  }
  @Post('local-analysis/:id/cancel') @HttpCode(200)
  cancelLocalAnalysis(@Param('id') id: string, @Headers('x-rb-cancel-capability') capability?: string) {
    if (!/^rb-local-[0-9a-f]{32}$/.test(id) || typeof capability !== 'string' || !/^[0-9a-f]{64}$/.test(capability)) {
      throw new NotFoundException();
    }
    return this.tasks.cancelLocalAnalysis(id, capability);
  }

  @Post('approved-work') @HttpCode(202)
  createApprovedWork(@Body() body: { requestId?: unknown; profileId?: unknown },
      @Headers('x-rb-work-capability') workKey?: string, @Headers('x-rb-cancel-capability') runKey?: string) {
    this.requireWorkKey(workKey, runKey);
    if (typeof body?.requestId !== 'string' || !/^[0-9a-f]{32}$/.test(body.requestId) ||
        typeof body.profileId !== 'string' || !/^[a-z0-9-]{1,48}$/.test(body.profileId) ||
        Object.keys(body).some((key) => key !== 'requestId' && key !== 'profileId')) {
      throw new BadRequestException('approved request ID and profile ID required');
    }
    return this.tasks.submitApprovedWork(body.requestId, body.profileId, runKey!);
  }

  @Get('approved-work/:id')
  getApprovedWork(@Param('id') id: string, @Headers('x-rb-work-capability') workKey?: string,
      @Headers('x-rb-cancel-capability') runKey?: string) {
    this.requireWorkKey(workKey, runKey);
    if (!/^rb-work-[0-9a-f]{32}$/.test(id)) throw new NotFoundException();
    return this.tasks.approvedWorkReceipt(id, runKey!);
  }

  @Post('approved-work/:id/cancel') @HttpCode(200)
  cancelApprovedWork(@Param('id') id: string, @Headers('x-rb-work-capability') workKey?: string,
      @Headers('x-rb-cancel-capability') runKey?: string) {
    this.requireWorkKey(workKey, runKey);
    if (!/^rb-work-[0-9a-f]{32}$/.test(id)) throw new NotFoundException();
    return this.tasks.cancelLocalAnalysis(id, runKey!, true);
  }

  private requireWorkKey(workKey?: string, runKey?: string): void {
    const expected = process.env.RB_TELEGRAM_WORK_CAPABILITY;
    const valid = (key?: string): key is string => typeof key === 'string' && /^[0-9a-f]{64}$/.test(key);
    if (!valid(expected) || !valid(workKey) || !valid(runKey) || runKey === expected ||
        !timingSafeEqual(Buffer.from(expected, 'hex'), Buffer.from(workKey, 'hex'))) throw new NotFoundException();
  }

  @Get() list(@Query('limit') limit?: string) { return this.tasks.list(Number(limit || 20)); }
  @Get(':id') get(@Param('id') id: string) { return this.tasks.get(id); }
}
