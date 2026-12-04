import { BadRequestException, Body, Controller, Get, HttpCode, NotFoundException, Param, Post, Query } from '@nestjs/common';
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
  createLocalAnalysis(@Body() body: { goal?: unknown; requestId?: unknown }) {
    if (typeof body?.requestId !== 'string' || !/^[0-9a-f]{32}$/.test(body.requestId) ||
        typeof body.goal !== 'string' || !body.goal.trim() || Buffer.byteLength(body.goal) > 8192) {
      throw new BadRequestException('requestId and bounded goal required');
    }
    const run = this.tasks.submitLocalAnalysis(body.requestId, body.goal.trim());
    return this.tasks.localAnalysisReceipt(run.runId);
  }
  @Get('local-analysis/:id')
  getLocalAnalysis(@Param('id') id: string) {
    if (!/^rb-local-[0-9a-f]{32}$/.test(id)) throw new NotFoundException();
    return this.tasks.localAnalysisReceipt(id);
  }
  @Get() list(@Query('limit') limit?: string) { return this.tasks.list(Number(limit || 20)); }
  @Get(':id') get(@Param('id') id: string) { return this.tasks.get(id); }
}
