import { Module } from '@nestjs/common';
import { RbConfigModule } from '../config/config.module';
import { MetricsModule } from '../metrics/metrics.module';
import { OllamaProvider } from './ollama.provider';
import { CodexOAuthProvider } from './codex-oauth.provider';
import { OpenAICompatProvider } from './openai-compat.provider';

@Module({
  imports: [RbConfigModule, MetricsModule],
  providers: [OllamaProvider, CodexOAuthProvider, OpenAICompatProvider],
  exports: [OllamaProvider, CodexOAuthProvider, OpenAICompatProvider],
})
export class LlmModule {}
