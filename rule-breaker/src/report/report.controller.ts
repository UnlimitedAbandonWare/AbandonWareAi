import { Controller, Get, Header, Query } from '@nestjs/common';
import { MetricsService } from '../metrics/metrics.service';
import { TasksService } from '../tasks/tasks.service';
import { renderReport, ReportRun, ReportSummary } from './report.html';

// MetricsService.summary(sinceIso, bucket='day') adds trend[]; the bound-fn call
// stays compatible whether or not the bucket parameter has landed yet.
type SummaryFn = (sinceIso?: string, bucket?: string) => ReportSummary;

@Controller()
export class ReportController {
  constructor(private readonly metrics: MetricsService, private readonly tasks: TasksService) {}

  private summary(since?: string): ReportSummary {
    const fn = this.metrics.summary.bind(this.metrics) as unknown as SummaryFn;
    return fn(since, 'day');
  }

  @Get('report')
  report(@Query('since') since?: string, @Query('limit') limit?: string) {
    return { generatedAt: new Date().toISOString(), summary: this.summary(since), runs: this.tasks.list(Number(limit || 20)) };
  }

  @Get('report.html')
  @Header('Content-Type', 'text/html; charset=utf-8')
  reportHtml(@Query('since') since?: string, @Query('limit') limit?: string): string {
    return renderReport(this.summary(since), this.tasks.list(Number(limit || 50)) as ReportRun[]);
  }
}
