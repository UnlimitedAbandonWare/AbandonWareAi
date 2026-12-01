import { Controller, Get, Query } from '@nestjs/common';
import { MetricsService } from './metrics.service';
import { GpuSamplerService } from './gpu-sampler.service';
@Controller()
export class MetricsController {
  constructor(private readonly m: MetricsService, private readonly gpu: GpuSamplerService) {}
  @Get('metrics/summary') summary(@Query('since') since?: string) { return this.m.summary(since); }
  @Get('gpu') async gpuNow() { return this.gpu.sample(); }
}
