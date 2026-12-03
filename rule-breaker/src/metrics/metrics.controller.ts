import { Controller, Get, Query } from '@nestjs/common';
import { MetricsService } from './metrics.service';
import { GpuSamplerService } from './gpu-sampler.service';
@Controller()
export class MetricsController {
  constructor(private readonly m: MetricsService, private readonly gpu: GpuSamplerService) {}
  @Get('metrics/summary')
  summary(@Query('since') since?: string, @Query('bucket') bucket?: string) {
    return this.m.summary(since, bucket);
  }
  @Get('gpu') async gpuNow() { return this.gpu.sample(); }
}
