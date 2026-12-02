(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.G2BrowserChat = factory();
})(globalThis, function () {
  'use strict';

  const MODEL = 'gpt-6-luna';
  const ROUTE_MODEL = 'chatgpt-oauth:' + MODEL;
  const MAX_STREAM_BYTES = 2 * 1024 * 1024;

  class PreviewFailure extends Error {
    constructor(reason, status = 502) {
      super(reason);
      this.reason = reason;
      this.status = status;
    }
  }

  function finalAnswer(data, historySessionId) {
    if (data?.type !== 'final' || data.generationTermination || typeof data.data !== 'string' || !data.data.trim()) {
      throw new PreviewFailure('missing_or_incomplete_answer');
    }
    const sessionHistory = data.modelUsed === 'history:fallback:recent';
    const validHistory = Number.isSafeInteger(historySessionId) && historySessionId > 0
      && data.sessionId === historySessionId
      && data.observedModel == null && data.observedProvider == null
      && data.observedReason == null && data.fallbackReason == null && data.fallbackCount == null;
    const validLuna = data.observedModel === MODEL && data.observedProvider === 'chatgpt_oauth'
      && !data.observedReason && !data.fallbackReason && data.fallbackCount === 0;
    if (sessionHistory ? !validHistory : !validLuna) {
      throw new PreviewFailure('luna_not_observed');
    }
    if (!Number.isSafeInteger(data.sessionId) || data.sessionId <= 0) throw new PreviewFailure('invalid_session');
    const evidence = Array.isArray(data.evidence) ? data.evidence : [];
    const sources = evidence.flatMap(item => {
      const source = typeof item?.source === 'string' ? URL.parse(item.source) : null;
      return source && ['http:', 'https:'].includes(source.protocol) ? [source.origin + source.pathname] : [];
    });
    return {content: data.data, sessionId: data.sessionId, model: data.observedModel, provider: data.observedProvider,
      evidenceCount: evidence.length, sources, ...(sessionHistory ? {answerOrigin: 'session_history'} : {})};
  }

  async function readAnswer(response, historySessionId) {
    if (!response.ok) throw new PreviewFailure('upstream_http_' + response.status, response.status);
    if (!response.headers.get('content-type')?.startsWith('text/event-stream') || !response.body) {
      throw new PreviewFailure('invalid_stream');
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let bytes = 0;
    try {
      for (;;) {
        const {done, value} = await reader.read();
        if (done) throw new PreviewFailure('missing_final');
        bytes += value.byteLength;
        if (bytes > MAX_STREAM_BYTES) throw new PreviewFailure('stream_limit');
        buffer += decoder.decode(value, {stream: true});
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop();
        let answer;
        for (const frame of frames) {
          const event = frame.match(/^event: *([^\r\n]+)$/m)?.[1];
          if (event === 'error' || event === 'terminal') throw new PreviewFailure('upstream_' + event);
          if (event !== 'final') continue;
          if (answer) throw new PreviewFailure('duplicate_final');
          const json = frame.split(/\r?\n/).filter(line => line.startsWith('data:'))
            .map(line => line.slice(5).replace(/^ /, '')).join('\n');
          answer = finalAnswer(JSON.parse(json), historySessionId);
        }
        // A final terminates this request. Process already buffered frames before releasing it.
        if (answer) return answer;
      }
    } finally {
      void reader.cancel().catch(() => {});
    }
  }

  function requestBody(message, sessionId, searchMode) {
    return {message, sessionId, model: ROUTE_MODEL, modelSelectionMode: 'strict', strictModelSelection: true,
      searchMode, useWebSearch: searchMode !== 'OFF', useRag: false, memoryMode: 'hybrid'};
  }

  function redact(value) {
    return String(value ?? '')
      .replace(/\b(?:awxe_|sk-)[A-Za-z0-9_-]{16,}\b/g, '[숨김]')
      .replace(/\bBearer +[A-Za-z0-9._~+/=-]{16,}/gi, 'Bearer [숨김]');
  }

  function createFetch(getSearchMode) {
    return async function (endpoint, init) {
      const {message, sessionId} = JSON.parse(init.body);
      const searchMode = getSearchMode();
      const started = performance.now();
      const response = await fetch(endpoint, {
        ...init,
        redirect: 'error',
        cache: 'no-store',
        headers: {...init.headers, Accept: 'text/event-stream'},
        body: JSON.stringify({...requestBody(message, sessionId, searchMode), responseLength: 'brief'})
      });
      if (!response.ok) return response;
      const result = await readAnswer(response);
      if (sessionId !== null && result.sessionId !== sessionId) {
        throw new PreviewFailure('preview_session_changed');
      }
      return {
        ok: true,
        json: async () => ({
          content: redact(result.content),
          sessionId: result.sessionId,
          preview: {
            model: result.model,
            provider: result.provider,
            durationMs: Math.round(performance.now() - started),
            evidenceCount: result.evidenceCount,
            searchMode
          }
        })
      };
    };
  }

  return {MODEL, PreviewFailure, readAnswer, requestBody, createFetch, redact};
});
