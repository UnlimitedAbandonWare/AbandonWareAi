import { Controller, Get } from '@nestjs/common';
import { RbConfigService } from '../config/rb-config.service';
import { OllamaProvider } from '../llm/ollama.provider';
import { TasksService } from '../tasks/tasks.service';

function isReady(ps: unknown): boolean {
  return ps !== null && typeof ps === 'object' &&
    !('error' in ps) && 'models' in ps && Array.isArray(ps.models);
}

@Controller()
export class HealthController {
  constructor(private readonly cfg: RbConfigService, private readonly ollama: OllamaProvider, private readonly tasks: TasksService) {}
  @Get('health')
  async health() {
    const a = this.cfg.cfg.agents;
    const [pos, neu] = await Promise.all([this.ollama.ps(a.positive.baseUrl!), this.ollama.ps(a.neutral.baseUrl!)]);
    const positiveReady = isReady(pos);
    const primary = this.ollama.primary3090?.();
    const neutralReady = !!primary?.warm || isReady(neu);
    const ready = positiveReady && neutralReady;
    return {
      ok: true,
      name: this.cfg.cfg.name,
      time: new Date().toISOString(),
      queue: this.tasks.stats(),
      ollama: {
        positive: { url: a.positive.baseUrl, ps: pos },
        neutral: { url: a.neutral.baseUrl, ps: neu, ...(primary && { primary }) },
      },
      ready,
      positiveReady,
      neutralReady,
      ...(!ready && {
        reason: [!positiveReady && 'positive', !neutralReady && 'neutral'].filter(Boolean).join(', ') +
          ' Ollama /api/ps unavailable',
      }),
    };
  }
  @Get('config') config() { return this.cfg.publicView(); }
}
