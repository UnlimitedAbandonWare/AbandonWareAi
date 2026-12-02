import { Global, Module } from '@nestjs/common';
import { RbConfigService } from './rb-config.service';
@Global()
@Module({ providers: [RbConfigService], exports: [RbConfigService] })
export class RbConfigModule {}
