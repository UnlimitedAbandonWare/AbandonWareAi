import { BadRequestException, Body, Controller, Get, Headers, HttpCode, NotFoundException, Param, Post } from '@nestjs/common';
import type { AnalysisAxis } from '../contracts/types';
import { ChatInput, TelegramChatService } from './telegram-chat.service';

const NONCE = /^[0-9a-f]{32}$/;
const CAPABILITY = /^[0-9a-f]{64}$/;
const MODES = ['chat', 'critique', 'reverse', 'command'] as const;
const MODEL_PREFERENCES = ['auto', 'local', 'hybrid', 'high'] as const;
const AXES: readonly AnalysisAxis[] = ['positive', 'negative', 'counterexample', 'reverse', 'causal', 'alternative', 'cross_verify', 'synthesis'];
const SUBMIT_FIELDS = ['requestId', 'question', 'history', 'mode', 'axes', 'modelPreference'];

type ChatMode = typeof MODES[number];
type ModelPreference = typeof MODEL_PREFERENCES[number];
type ChatOptions = { mode?: ChatMode; axes?: AnalysisAxis[]; modelPreference?: ModelPreference };
type SubmitBody = Partial<ChatInput> & { requestId?: unknown; mode?: unknown; axes?: unknown; modelPreference?: unknown };

function bounded(value: unknown, limit: number): value is string {
  return typeof value === 'string' && !!value.trim() && Buffer.byteLength(value) <= limit;
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[]): value is T {
  return typeof value === 'string' && (allowed as readonly string[]).includes(value);
}

function validAxes(value: unknown): value is AnalysisAxis[] {
  return Array.isArray(value) && value.length <= AXES.length && new Set(value).size === value.length &&
    value.every(axis => oneOf(axis, AXES));
}

@Controller('runs/telegram-chat')
export class TelegramChatController {
  constructor(private readonly chat: TelegramChatService) {}

  @Post() @HttpCode(202)
  submit(@Body() body: SubmitBody, @Headers('x-rb-cancel-capability') key = '') {
    this.requireKey(key);
    if (typeof body?.requestId !== 'string' || !NONCE.test(body.requestId) || !bounded(body.question, 8192) ||
        !Array.isArray(body.history) || body.history.length > 6 ||
        body.history.some(turn => !turn || !bounded(turn.question, 2048) || !bounded(turn.answer, 4096) ||
          (turn.review !== undefined && !bounded(turn.review, 2048))) ||
        (body.mode !== undefined && !oneOf(body.mode, MODES)) ||
        (body.axes !== undefined && !validAxes(body.axes)) ||
        (body.modelPreference !== undefined && !oneOf(body.modelPreference, MODEL_PREFERENCES)) ||
        Object.keys(body).some(field => !SUBMIT_FIELDS.includes(field))) {
      throw new BadRequestException('bounded conversation required');
    }
    const history = body.history.map(({ question, answer, review }) => ({ question, answer, review }));
    const input: ChatInput & ChatOptions = {
      question: body.question.trim(),
      history,
      ...(body.mode === undefined ? {} : { mode: body.mode as ChatMode }),
      ...(body.axes === undefined ? {} : { axes: [...(body.axes as AnalysisAxis[])] }),
      ...(body.modelPreference === undefined ? {} : { modelPreference: body.modelPreference as ModelPreference }),
    };
    return this.chat.submit(body.requestId, key, input);
  }

  @Get(':id')
  get(@Param('id') id: string, @Headers('x-rb-cancel-capability') key = '') {
    this.requireKey(key);
    return this.chat.get(id, key);
  }

  @Post(':id/cancel') @HttpCode(200)
  cancel(@Param('id') id: string, @Headers('x-rb-cancel-capability') key = '') {
    this.requireKey(key);
    return this.chat.cancel(id, key);
  }

  private requireKey(key: string) {
    if (typeof key !== 'string' || !CAPABILITY.test(key)) throw new NotFoundException();
  }
}
