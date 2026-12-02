import { Module } from '@nestjs/common';
import { ArbiterService } from './arbiter.service';
@Module({ providers: [ArbiterService], exports: [ArbiterService] })
export class ArbiterModule {}
