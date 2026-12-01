import { BadRequestException, Body, Controller, Get, Param, Post, Query } from '@nestjs/common';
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
  @Get() list(@Query('limit') limit?: string) { return this.tasks.list(Number(limit || 20)); }
  @Get(':id') get(@Param('id') id: string) { return this.tasks.get(id); }
}
