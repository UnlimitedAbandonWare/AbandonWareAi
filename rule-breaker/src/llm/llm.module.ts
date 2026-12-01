import { Module } from '@nestjs/common';
import { OllamaProvider } from './ollama.provider';
import { CodexOAuthProvider } from './codex-oauth.provider';
import { OpenAICompatProvider } from './openai-compat.provider';
@Module({ providers: [OllamaProvider, CodexOAuthProvider, OpenAICompatProvider], exports: [OllamaProvider, CodexOAuthProvider, OpenAICompatProvider] })
export class LlmModule {}
