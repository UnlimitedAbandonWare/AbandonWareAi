import { Global, Module } from '@nestjs/common';
import { MetricsService } from './metrics.service';
import { GpuSamplerService } from './gpu-sampler.service';
import { MetricsController } from './metrics.controller';
@Global()
@Module({ providers: [MetricsService, GpuSamplerService], controllers: [MetricsController], exports: [MetricsService, GpuSamplerService] })
export class MetricsModule {}
