/* Presentation-only 2.5D RAG cube wait indicator, summary flow strip & answer execution map. */
((root, factory) => {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root && typeof root === 'object') root.AwxChatMechanismMap = api;
})(typeof window !== 'undefined' ? window : globalThis, () => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const NODES = Object.freeze([
    { id: 'plan', name: '계획·질문', layer: 'outer', ref: '질문 유형에 따라 Self-Ask(배경 BQ · 관계 ER · 반례 RC)와 계획 선택이 조건부로 동작할 수 있는 단계입니다.' },
    { id: 'web', name: '웹 탐색', layer: 'outer', ref: '웹 검색(Web/Codex) 경로입니다. 인덱스/캐시 모드와 실시간 검색 관측은 별개로 표기됩니다.' },
    { id: 'vector', name: '벡터 탐색', layer: 'outer', ref: '저장 문서 벡터 검색과 조건부 동적 문맥 압축(DynamicContextCompressor) 계층입니다.' },
    { id: 'graph', name: '그래프 탐색', layer: 'outer', ref: '조건부 Knowledge Graph 탐색 경로입니다. 단순 출처 연결(source-only)은 지식 그래프 추론과 다릅니다.' },
    { id: 'fusion', name: '근거 융합', layer: 'mid', ref: '다중 근거가 모일 때 가중 RRF·재순위·다양성(DPP)이 조건부 적용될 수 있으며, DBVM-X-RAG Tesseract는 별도 에이전트 패키지입니다.' },
    { id: 'answer', name: '답변 구성', layer: 'core', ref: 'FinalSigmoidGate는 내부 신호 게이트이며 답변 정확도 백분율이 아닙니다. 시간·중단·복구(ARE) 경계가 포함됩니다.' },
    { id: 'sources', name: '출처 연결', layer: 'core', ref: '프롬프트 인용 가능 근거와 최종 공개 출처, 본문 인용 칩 수를 구분하며 추정 합계 여부를 함께 표기합니다.' }
  ]);
  const mapRecords = new WeakMap();
  const pendingFrames = new WeakMap();
  const waitRecords = new WeakMap();
  const waitRows = new Set();
  const ownedMotions = new WeakMap();
  const motionListeners = new WeakMap();
  const ROUTE_IDS = new Set(['DIRECT_ANSWER', 'LITE_RAG', 'WEB_SEARCH_RAG', 'GRAPH_RAG', 'HYBRID_AGENTIC_RAG']);
  const VALID_BLOCK_STATES = new Set(['unseen', 'active', 'docked', 'graph_linked', 'compressed', 'reranked', 'detached_failed', 'fallback_active', 'skipped', 'assembled']);
  const STATE_ORDER = Object.freeze({
    unseen: 0, skipped: 1, active: 2, docked: 3, graph_linked: 4, compressed: 4,
    reranked: 4, fallback_active: 5, assembled: 6, detached_failed: 7
  });
  const CANONICAL_BLOCK_DEFS = Object.freeze([
    { id: 'plan', label: 'Plan', lane: 'plan', order: 0, x: 80, y: 44, size: 15 },
    { id: 'web', label: 'Web', lane: 'web', order: 1, x: 82, y: 92, size: 12 },
    { id: 'vector', label: 'Vector', lane: 'vector', order: 2, x: 124, y: 100, size: 13 },
    { id: 'graph', label: 'Graph', lane: 'graph', order: 3, x: 205, y: 98, size: 13 },
    { id: 'fusion', label: 'Fusion', lane: 'fusion', order: 4, x: 160, y: 110, size: 14 },
    { id: 'compression', label: 'Compress', lane: 'compression', order: 5, x: 139, y: 82, size: 11 },
    { id: 'answer', label: 'Answer', lane: 'answer', order: 6, x: 160, y: 63, size: 17 },
    { id: 'sources', label: 'Sources', lane: 'sources', order: 7, x: 226, y: 66, size: 12 }
  ].map((row) => Object.freeze(row)));
  const PROVIDER_BLOCK_DEFS = Object.freeze([
    { id: 'naver', label: 'Naver', lane: 'web', order: 20, x: 42, y: 90, size: 9, provider: 'naver' },
    { id: 'brave', label: 'Brave', lane: 'web', order: 21, x: 59, y: 114, size: 9, provider: 'brave' },
    { id: 'codex', label: 'Codex', lane: 'web', order: 22, x: 104, y: 116, size: 9, provider: 'codex' }
  ].map((row) => Object.freeze(row)));

  function el(doc, tag, cls, text) {
    const node = doc.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function svgEl(doc, tag, attrs) {
    const node = doc.createElementNS ? doc.createElementNS(SVG_NS, tag) : doc.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (attrs?.class && typeof node.className === 'string') node.className = attrs.class;
    return node;
  }

  function dataKeyName(key) {
    return key.replace(/[A-Z]/g, (letter) => '-' + letter.toLowerCase());
  }

  function setData(node, key, value) {
    const text = String(value);
    const attribute = 'data-' + dataKeyName(key);
    if (node.getAttribute?.(attribute) === text) return;
    if (node.dataset) node.dataset[key] = text;
    else node.setAttribute?.(attribute, text);
  }

  function buildCubeSvg(doc, cls, size) {
    const svg = svgEl(doc, 'svg', { ...(cls ? { class: cls } : {}), viewBox: '0 0 320 144', width: size[0], height: size[1], 'aria-hidden': 'true', focusable: 'false', preserveAspectRatio: 'xMidYMid meet' });
    if (svg.style) {
      svg.style.width = size[0] + 'px';
      svg.style.maxWidth = '100%';
      svg.style.height = 'auto';
    }
    const staticRoot = svgEl(doc, 'g', { class: 'chat-tesseract-static', 'data-tesseract-static': '' });
    const linksRoot = svgEl(doc, 'g', { class: 'chat-tesseract-links', 'data-constellation-links': '' });
    const blocksRoot = svgEl(doc, 'g', { class: 'chat-tesseract-blocks', 'data-tesseract-blocks': '' });
    const layers = [
      ['outer', '160,8 292,56 160,104 28,56', '#7dd3fc', '0.72'],
      ['mid', '160,30 248,64 160,98 72,64', '#a5b4fc', '0.68'],
      ['core', '160,54 208,78 160,102 112,78', '#fbbf24', '0.78']
    ];
    for (const [layer, pts, stroke, op] of layers) {
      staticRoot.append(svgEl(doc, 'polygon', {
        points: pts, fill: 'none', stroke, 'stroke-width': '1.25', 'stroke-linejoin': 'round',
        opacity: op, 'data-cube-layer': layer
      }));
    }
    const edges = [
      [160, 8, 160, 54], [292, 56, 208, 78], [160, 104, 160, 102], [28, 56, 112, 78],
      [72, 64, 112, 78], [248, 64, 208, 78], [160, 30, 160, 54], [160, 98, 160, 102]
    ];
    for (const [x1, y1, x2, y2] of edges) {
      staticRoot.append(svgEl(doc, 'line', {
        x1, y1, x2, y2, stroke: '#93c5fd', 'stroke-width': '0.8', 'stroke-dasharray': '3 4', opacity: '0.42'
      }));
    }
    const prism = svgEl(doc, 'polygon', {
      points: '160,47 191,62 191,88 160,103 129,88 129,62', fill: '#fbbf24', stroke: '#fde68a',
      'stroke-width': '0.9', opacity: '0.1', 'data-inner-prism': ''
    });
    staticRoot.append(prism);
    staticRoot.append(svgEl(doc, 'ellipse', {
      cx: '160', cy: '76', rx: '34', ry: '15', fill: 'none', stroke: '#67e8f9',
      'stroke-width': '0.7', 'stroke-dasharray': '2 5', opacity: '0.34', 'data-tesseract-core': ''
    }));
    svg.append(staticRoot, linksRoot, blocksRoot);
    svg.__awxTesseractParts = { staticRoot, linksRoot, blocksRoot, prism };
    return svg;
  }

  function boundedToken(value, max = 128) {
    if (typeof value === 'number' && Number.isSafeInteger(value)) value = String(value);
    if (typeof value !== 'string') return null;
    const text = value.trim().slice(0, max);
    return text && /^[A-Za-z0-9_.:-]+$/.test(text) ? text : null;
  }

  function fnv1a32(text) {
    let hash = 0x811c9dc5;
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index);
      hash = Math.imul(hash, 0x01000193) >>> 0;
    }
    return hash >>> 0;
  }

  function mulberry32(seed) {
    let value = seed >>> 0;
    return () => {
      value = (value + 0x6D2B79F5) >>> 0;
      let t = value;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function round2(value) {
    return Math.round(value * 100) / 100;
  }

  function seedTextFrom(parts) {
    const tokens = [];
    for (const value of parts.flat(3)) {
      const token = boundedToken(value, 160);
      if (token && !tokens.includes(token)) tokens.push(token);
      if (tokens.length >= 8) break;
    }
    return tokens.length ? tokens.join(':') : 'awx-tesseract-seed';
  }

  function seededOffsets(seedText, id, order) {
    const random = mulberry32(fnv1a32(seedText + ':' + id + ':' + order));
    const signed = (range) => round2((random() * 2 - 1) * range);
    return {
      trajectoryX: signed(34), trajectoryY: signed(22), rotation: signed(14),
      float: round2(2 + random() * 6), duration: Math.round(980 + random() * 820),
      delay: Math.round(random() * 320), depth: round2(random())
    };
  }

  function validAssemblyState(state) {
    return VALID_BLOCK_STATES.has(state) ? state : 'unseen';
  }

  function mergeAssemblyState(current, next) {
    const a = validAssemblyState(current);
    const b = validAssemblyState(next);
    return (STATE_ORDER[b] || 0) > (STATE_ORDER[a] || 0) ? b : a;
  }

  function evidenceState(state) {
    return ['docked', 'graph_linked', 'compressed', 'reranked', 'detached_failed', 'fallback_active', 'assembled'].includes(state);
  }

  function lockableState(state) {
    return ['active', 'docked', 'graph_linked', 'compressed', 'reranked', 'fallback_active'].includes(state);
  }

  function scanRouteText(value) {
    if (typeof value !== 'string') return null;
    const upper = value.toUpperCase();
    for (const route of ROUTE_IDS) {
      let index = upper.indexOf(route);
      while (index >= 0) {
        const before = index > 0 ? upper[index - 1] : '';
        if (!/[A-Z0-9_]/.test(before)) return route;
        index = upper.indexOf(route, index + 1);
      }
    }
    return null;
  }

  function extractRouteId(projection, liveSignal) {
    const direct = scanRouteText(projection?.route?.id);
    if (direct) return direct;
    const pipeline = liveSignal?.pipelineSnapshot || liveSignal?.pipeline || null;
    for (const value of [pipeline?.route, pipeline?.answerMode, liveSignal?.route, liveSignal?.answerMode]) {
      const route = scanRouteText(value);
      if (route) return route;
    }
    const planRows = Array.isArray(pipeline?.planStages) ? pipeline.planStages : [];
    for (const row of planRows.slice(0, 32)) {
      const route = scanRouteText(row?.dynamicRoute) || scanRouteText(row?.route);
      if (route) return route;
    }
    const rows = Array.isArray(liveSignal?.transformerBlocks)
      ? liveSignal.transformerBlocks
      : (Array.isArray(liveSignal?.blocks) ? liveSignal.blocks : []);
    for (const row of rows.slice(0, 32)) {
      const id = String(row?.id ?? row?.name ?? row?.type ?? '').toLowerCase();
      if (!['route', 'plan', 'answermode'].includes(id)) continue;
      const route = scanRouteText(row?.reason) || scanRouteText(row?.label) || scanRouteText(row?.status) || scanRouteText(row?.state);
      if (route) return route;
    }
    return null;
  }

  function routeAllowsLane(routeId, lane) {
    if (!routeId) return true;
    if (lane === 'web') return routeId === 'WEB_SEARCH_RAG' || routeId === 'HYBRID_AGENTIC_RAG';
    if (lane === 'vector') return routeId !== 'DIRECT_ANSWER';
    if (lane === 'graph') return routeId === 'GRAPH_RAG' || routeId === 'HYBRID_AGENTIC_RAG';
    return true;
  }

  function projectionApiFor(doc) {
    const win = doc?.defaultView || (typeof window !== 'undefined' ? window : null);
    return win?.AwxChatMechanismProjection || globalThis.AwxChatMechanismProjection || null;
  }

  function resolveBlockAssembly(projection, liveSignal, doc) {
    if (projection?.blockAssembly && Array.isArray(projection.blockAssembly.blocks)) return projection.blockAssembly;
    const api = projectionApiFor(doc);
    if (!api || typeof api.projectBlockAssembly !== 'function') return null;
    try {
      return api.projectBlockAssembly(projection || null, liveSignal || {});
    } catch {
      return null;
    }
  }

  function liveRowsFrom(liveSignal, assembly) {
    if (Array.isArray(assembly?.transformerBlocks) && assembly.transformerBlocks.length) return assembly.transformerBlocks;
    const rows = Array.isArray(liveSignal?.transformerBlocks)
      ? liveSignal.transformerBlocks
      : (Array.isArray(liveSignal?.blocks) ? liveSignal.blocks : []);
    return rows.slice(0, 32);
  }

  function finiteCount(value) {
    const count = Number(value);
    return Number.isSafeInteger(count) && count >= 0 && count <= 1000000 ? count : null;
  }

  function rowIsUnobservedRoute(row) {
    const id = String(row?.id ?? row?.name ?? row?.type ?? '').toLowerCase();
    const status = String(row?.status ?? '').toLowerCase();
    return id === 'route' && row.reason === 'route_unobserved' && (status === 'warn' || status === 'warning');
  }

  function rowStateFromStatus(row) {
    if (rowIsUnobservedRoute(row)) return 'unseen';
    const explicit = validAssemblyState(row?.state);
    if (explicit !== 'unseen') return explicit;
    const token = String(row?.status ?? row?.streamStatus ?? row?.phase ?? '').toLowerCase();
    if (['warn', 'warning', 'error', 'failed', 'failure', 'timeout', 'cancelled', 'canceled'].includes(token)) return 'detached_failed';
    if (['skipped', 'skipped_by_policy', 'disabled', 'off'].includes(token)) return 'skipped';
    if (['done', 'complete', 'completed', 'ok'].includes(token)) return 'docked';
    if (['running', 'active', 'started', 'in_progress', 'streaming', 'queued'].includes(token)) return 'active';
    return 'unseen';
  }

  function liveSignalFromView(view) {
    const source = view?.liveBlocks;
    return source && typeof source === 'object' && !Array.isArray(source) ? source : {};
  }

  function liveSignalFromSummary(summary) {
    const out = {};
    if (!summary || typeof summary !== 'object') return out;
    for (const key of ['status', 'streamStatus', 'state', 'type', 'ready', 'final', 'isFinal', 'transformerBlocks', 'blocks', 'pipelineSnapshot', 'pipeline', 'traceSignal', 'signal', 'seed', 'executionTrace', 'searchProviders']) {
      if (Object.hasOwn(summary, key)) out[key] = summary[key];
    }
    return out;
  }

  function seedPartsFrom(assistant, view, summary, liveSignal) {
    const pipeline = liveSignal?.pipelineSnapshot || liveSignal?.pipeline || {};
    const trace = liveSignal?.traceSignal || liveSignal?.signal || {};
    return [
      liveSignal?.seed, trace.requestIdHash, trace.traceIdHash, summary?.requestIdHash, summary?.seed,
      summary?.turnId, pipeline.traceTurnId, pipeline.trace_turn_id, assistant?.dataset?.streamRequestHash,
      assistant?.dataset?.turnId, assistant?.dataset?.sessionId, view?.bubble?.dataset?.streamRequestHash,
      view?.bubble?.dataset?.turnId, view?.bubble?.dataset?.sessionId
    ];
  }

  function searchRowVisualState(row) {
    if (!row || typeof row !== 'object') return 'unseen';
    const outcome = String(row.outcome || '').toUpperCase();
    const returned = finiteCount(row.returnedCount ?? row.rawMatchCount);
    const kept = finiteCount(row.keptCount ?? row.afterFilterCount);
    if (row.maskedBy || outcome === 'FAIL_SOFT' || outcome === 'ERROR') return 'detached_failed';
    if (outcome === 'SKIPPED' || outcome === 'NOT_RUN') return 'skipped';
    if (['OK', 'CACHE_HIT'].includes(outcome) && ((kept ?? 0) > 0 || (returned ?? 0) > 0)) return 'docked';
    if (['OK', 'CACHE_HIT', 'TRUE_ZERO', 'FILTER_ZERO', 'ZERO', 'UNKNOWN'].includes(outcome)) {
      if ((kept ?? 0) > 0) return 'docked';
      if (row.clientAttemptObserved === true || row.providerReceiptObserved === true || ['start_observed', 'receipt_observed', 'cache_observed'].includes(row.evidenceLevel)) return 'active';
    }
    if (['start_observed', 'receipt_observed'].includes(row.evidenceLevel)) return 'active';
    if (row.evidenceLevel === 'cache_observed') return 'docked';
    return 'unseen';
  }

  function codexVisualState(codex) {
    if (!codex || typeof codex !== 'object') return 'unseen';
    if (['PROVIDER_ERROR', 'AUTH_OR_QUOTA'].includes(codex.reason)) return 'detached_failed';
    if (codex.rescuedLegacy === true) return 'fallback_active';
    if (['off', 'disabled'].includes(codex.control) || ['off', 'disabled'].includes(codex.mode)) return 'skipped';
    if (codex.deliveryState === 'DELIVERED_TO_ANSWER' || (finiteCount(codex.contributedCount) ?? 0) > 0) return 'docked';
    if (codex.reason === 'PROVIDER_BUSY') return 'active';
    if (codex.reason === 'BUDGET_EXHAUSTED') return 'unseen';
    if (codex.mode === 'indexed' && codex.searchObserved !== true) return (finiteCount(codex.sourcesCount) ?? 0) > 0 ? 'docked' : 'skipped';
    if (codex.searchObserved === true || codex.invoked === true) return 'active';
    if (codex.mode === 'cached' && (finiteCount(codex.sourcesCount) ?? 0) > 0) return 'docked';
    return 'unseen';
  }

  function providerRowsFrom(projection, liveSignal) {
    const rows = [];
    const projected = Array.isArray(projection?.lanes?.web?.rows) ? projection.lanes.web.rows : [];
    const live = liveSignal?.pipelineSnapshot?.agentWebSearch?.providers || liveSignal?.pipeline?.agentWebSearch?.providers || [];
    const receipt = liveSignal?.executionTrace?.searches || [];
    const direct = liveSignal?.searchProviders || [];
    const allRows = [
      ...projected,
      ...(Array.isArray(live) ? live : []),
      ...(Array.isArray(receipt) ? receipt : []),
      ...(Array.isArray(direct) ? direct : [])
    ];
    for (const row of allRows.slice(0, 96)) {
      const provider = boundedToken(row?.provider, 32)?.toLowerCase();
      if (provider) rows.push({ ...row, provider });
    }
    return rows;
  }

  function providerBlocksFor(projection, liveSignal, routeId) {
    const rows = providerRowsFrom(projection, liveSignal);
    const codex = projection?.lanes?.web?.codex || null;
    const liveLaneTokens = laneTokensFromLiveRows(liveRowsFrom(liveSignal, null));
    const codexTokenState = stateFromLaneToken(liveLaneTokens.codex);
    const codexObserved = codexTokenState !== 'unseen'
      || (codex && Object.values(codex).some((value) => value !== null && value !== undefined && value !== false));
    const webAllowed = routeAllowsLane(routeId, 'web');
    if (!webAllowed && rows.length === 0 && !codexObserved) return [];
    const blocks = [];
    for (const def of PROVIDER_BLOCK_DEFS) {
      let state = 'unseen';
      if (def.id === 'codex') {
        state = mergeAssemblyState(codexVisualState(codex), codexTokenState);
      } else {
        for (const row of rows.filter((item) => item.provider === def.id)) state = mergeAssemblyState(state, searchRowVisualState(row));
      }
      if (!webAllowed && ['unseen', 'active'].includes(state)) state = 'skipped';
      if (webAllowed || state !== 'unseen') blocks.push({ ...def, state, evidenceState: state, routeSkipped: !webAllowed });
    }
    for (const row of rows) {
      const fallbackId = boundedToken(row?.maskedBy, 32)?.toLowerCase();
      const fallback = blocks.find((block) => block.id === fallbackId);
      if (fallback && ['unseen', 'active', 'docked'].includes(fallback.state)) {
        fallback.state = 'fallback_active';
        fallback.evidenceState = 'fallback_active';
      }
    }
    return blocks;
  }

  function laneTokensFromLiveRows(rows) {
    const retrieve = rows.find((row) => String(row?.id ?? row?.name ?? row?.type ?? '').toLowerCase() === 'retrieve');
    const reason = typeof retrieve?.reason === 'string' ? retrieve.reason.toLowerCase() : '';
    const out = {};
    if (!reason) return out;
    for (const part of reason.split('_').slice(0, 12)) {
      const [lane, token] = part.split(':');
      const normalized = lane === 'vec' ? 'vector' : (lane === 'kg' ? 'graph' : lane);
      if (!['web', 'codex', 'vector', 'graph'].includes(normalized) || !token) continue;
      out[normalized] = token;
    }
    return out;
  }

  function stateFromLaneToken(token) {
    if (['fail', 'auth', 'budget', 'busy', 'partial'].includes(token)) return 'detached_failed';
    if (token === 'fallback') return 'fallback_active';
    if (token === 'skip') return 'skipped';
    if (token === 'ok') return 'docked';
    if (token === 'empty') return 'active';
    return 'unseen';
  }

  function baseVisualBlocks() {
    return CANONICAL_BLOCK_DEFS.map((def) => ({
      ...def, state: 'unseen', evidenceState: 'unseen', routeSkipped: false,
      include: true, dockOrder: 0, stratum: 0
    }));
  }

  function blockById(blocks, id) {
    return blocks.find((block) => block.id === id) || null;
  }

  function setBlockState(blocks, id, state) {
    const block = blockById(blocks, id);
    if (!block) return;
    block.state = mergeAssemblyState(block.state, state);
    block.evidenceState = block.state;
  }

  function setBlockStateRespectingSkip(blocks, id, state) {
    if (blockById(blocks, id)?.state !== 'skipped') setBlockState(blocks, id, state);
  }

  function overlayCanonicalAssembly(blocks, assembly) {
    for (const row of Array.isArray(assembly?.blocks) ? assembly.blocks : []) {
      const block = blockById(blocks, row?.id);
      if (!block) continue;
      block.state = mergeAssemblyState(block.state, validAssemblyState(row?.state));
      block.evidenceState = block.state;
    }
  }

  function overlayLiveTransformerRows(blocks, rows, laneTokens, routeUnobserved) {
    let compressionState = 'unseen';
    for (const [lane, token] of Object.entries(laneTokens)) {
      const state = stateFromLaneToken(token);
      if (lane === 'codex') continue;
      if (state !== 'unseen') setBlockState(blocks, lane, state);
      if (lane === 'graph' && ['ok', 'fallback'].includes(token)) setBlockState(blocks, 'graph', token === 'fallback' ? 'fallback_active' : 'graph_linked');
    }
    for (const row of rows.slice(0, 32)) {
      const id = String(row?.id ?? row?.name ?? row?.type ?? '').toLowerCase();
      const state = rowStateFromStatus(row);
      if (!id || state === 'unseen') continue;
      if (id === 'intake') {
        if (!routeUnobserved && state !== 'detached_failed') setBlockState(blocks, 'plan', state);
      } else if (id === 'plan' || id === 'route') {
        setBlockState(blocks, 'plan', state);
      } else if (id === 'retrieve') {
        if (state === 'skipped') {
          for (const lane of ['web', 'vector', 'graph']) setBlockState(blocks, lane, 'skipped');
        }
      } else if (id === 'compress' || id === 'compression' || id === 'anchor') {
        compressionState = mergeAssemblyState(compressionState, state === 'docked' ? 'compressed' : state);
      } else if (id === 'rerank' || id === 'dpp') {
        const rawDone = ['done', 'complete', 'completed', 'ok'].includes(String(row?.status ?? row?.streamStatus ?? '').toLowerCase());
        const fusionOnly = String(row?.reason ?? '').startsWith('fusion:');
        const completedState = fusionOnly ? 'docked' : 'reranked';
        setBlockState(blocks, 'fusion', (state === 'docked' || rawDone) ? completedState : state);
      } else if (id === 'compose' || id === 'prompt' || id === 'context') {
        setBlockState(blocks, 'fusion', state);
      } else if (id === 'model' || id === 'llm' || id === 'harmony' || id === 'cfvm') {
        setBlockState(blocks, 'answer', state);
      } else if (id === 'gateway' || id === 'recover' || id === 'recovery') {
        const reason = String(row?.reason ?? '').toLowerCase();
        if (state === 'detached_failed') setBlockState(blocks, 'answer', 'detached_failed');
        else if (row?.state === 'fallback_active' || /fallback|recover|rescued/.test(reason)) setBlockState(blocks, 'answer', 'fallback_active');
      } else if (id === 'supabase' || id === 'source' || id === 'sources') {
        setBlockState(blocks, 'sources', state);
      }
    }
    const compression = blockById(blocks, 'compression');
    // The canonical projection can already have inferred compression from a ratio.
    if (compressionState === 'skipped' && compression?.state === 'compressed') compression.state = 'skipped';
    setBlockState(blocks, 'compression', compressionState);
  }

  function progressItemState(view, key) {
    return view?.items?.get?.(key)?.dataset?.state || 'unseen';
  }

  function overlayProgressView(blocks, view, routeId, routeUnobserved) {
    if (!view) return;
    if (!routeUnobserved) {
      if (view.phase || view.step) setBlockState(blocks, 'plan', 'active');
      if (progressItemState(view, 'strategy') === 'observed') setBlockState(blocks, 'plan', 'docked');
    }
    const searchState = progressItemState(view, 'search');
    const searchOutcome = view.bubble?.dataset?.waitSearchOutcome;
    if ((searchState === 'active' || searchState === 'observed')
        && routeAllowsLane(routeId, 'web') && blockById(blocks, 'web')?.state === 'unseen') {
      const laneState = searchState === 'active' ? 'active' : (['ready', 'partial'].includes(searchOutcome) ? 'docked' : 'active');
      setBlockStateRespectingSkip(blocks, 'web', laneState);
    } else if (searchState === 'skipped') {
      for (const lane of ['web', 'vector', 'graph']) setBlockState(blocks, lane, 'skipped');
    }
    const verifyState = progressItemState(view, 'verify');
    if (verifyState === 'active') setBlockStateRespectingSkip(blocks, 'fusion', 'active');
    if (verifyState === 'observed') setBlockStateRespectingSkip(blocks, 'fusion', 'docked');
    const answerState = progressItemState(view, 'answer');
    if (answerState === 'active') setBlockState(blocks, 'answer', 'active');
    if (answerState === 'observed') setBlockState(blocks, 'answer', 'docked');
  }

  function applyRouteAdaptation(blocks, routeId, retrievalSkipped) {
    for (const lane of ['web', 'vector', 'graph']) {
      const block = blockById(blocks, lane);
      if (!block) continue;
      const allowed = routeAllowsLane(routeId, lane) && retrievalSkipped !== true;
      block.routeSkipped = !allowed;
      if (!allowed && !evidenceState(block.state)) block.state = 'skipped';
      block.evidenceState = block.state;
    }
    if (routeId === 'DIRECT_ANSWER') {
      const fusion = blockById(blocks, 'fusion');
      if (fusion && fusion.state === 'unseen') fusion.routeSkipped = true;
    }
  }

  function compressionObserved(projection, blocks) {
    const state = blockById(blocks, 'compression')?.state;
    if (state === 'skipped' || state === 'detached_failed') return false;
    if (['active', 'docked', 'compressed', 'reranked', 'assembled'].includes(state)) return true;
    for (const comp of [projection?.memoryCompression, projection?.documentCompression]) {
      const before = finiteCount(comp?.before);
      const after = finiteCount(comp?.after);
      if (before !== null && after !== null && after < before) return true;
    }
    return false;
  }

  function reconcileWebProviderFailure(blocks) {
    const web = blockById(blocks, 'web');
    if (!web || web.state !== 'detached_failed') return;
    const providers = blocks.filter((block) => block.provider || ['naver', 'brave', 'codex'].includes(block.id));
    if (providers.some((block) => block.state === 'fallback_active')) web.state = 'fallback_active';
    else if (providers.some((block) => block.state === 'docked')) web.state = 'docked';
    else if (providers.some((block) => block.state === 'active')) web.state = 'active';
    web.evidenceState = web.state;
  }

  function alignProvidersWithWebLane(blocks) {
    const web = blockById(blocks, 'web');
    if (!web || web.state !== 'skipped') return;
    for (const block of blocks) {
      if (!['naver', 'brave', 'codex'].includes(block.id)) continue;
      if (block.state === 'unseen' || block.state === 'active') {
        block.state = 'skipped';
        block.evidenceState = 'skipped';
        block.routeSkipped = true;
      }
    }
  }

  function activateObservedFinalAnswer(blocks, finalReady) {
    if (!finalReady) return;
    const answer = blockById(blocks, 'answer');
    if (answer && answer.state === 'unseen') {
      answer.state = 'active';
      answer.evidenceState = 'active';
    }
  }

  function assignDockSequence(blocks) {
    const groups = { plan: 0, web: 1, vector: 1, graph: 1, fusion: 2, compression: 3, answer: 4, sources: 5 };
    const dockedStates = ['docked', 'graph_linked', 'compressed', 'reranked', 'fallback_active'];
    const rows = blocks.filter((block) => dockedStates.includes(block.state))
      .sort((a, b) => (groups[a.lane] ?? 1) - (groups[b.lane] ?? 1) || a.order - b.order);
    rows.forEach((block, index) => { block.dockOrder = index; });
  }

  function applyLayout(blocks, flags) {
    const center = { x: 160, y: 76 };
    for (const block of blocks) {
      if (block.motionMode !== 'converge' && block.motionMode !== 'dock') continue;
      block.dispersed = { x: block.x, y: block.y };
      const spread = block.motionMode === 'dock' ? 0.4 : 0.56;
      block.x = center.x + (block.x - center.x) * spread;
      block.y = center.y + (block.y - center.y) * spread;
    }
    if (flags.compression) {
      const slots = [
        [148, 64], [171, 64], [142, 82], [163, 85], [181, 80], [160, 73], [151, 94], [176, 95]
      ];
      const candidates = blocks.filter((block) => ['web', 'vector', 'graph', 'fusion', 'compression'].includes(block.lane)
        && block.motionMode !== 'anti-gravity' && !['skipped', 'unseen', 'detached_failed'].includes(block.state));
      candidates.forEach((block, index) => {
        const slot = slots[index % slots.length];
        block.x = round2(slot[0] + (block.offsets.depth - 0.5) * 3);
        block.y = round2(slot[1] + (block.offsets.float - 5) * 0.45);
      });
    }
    if (flags.reranked) {
      const candidates = blocks.filter((block) => ['web', 'vector', 'graph', 'fusion'].includes(block.lane)
        && !['skipped', 'unseen', 'detached_failed'].includes(block.state))
        .sort((a, b) => a.dockOrder - b.dockOrder || a.order - b.order);
      candidates.forEach((block, index) => {
        block.stratum = index + 1;
        block.y = round2(block.y + (index - (candidates.length - 1) / 2) * 4);
      });
    }
    if (flags.finalReady) {
      const slots = [
        [160, 30], [205, 43], [232, 74], [210, 105], [160, 118], [110, 105], [88, 74], [115, 43],
        [160, 49], [185, 64], [176, 88], [144, 88], [135, 64]
      ];
      const random = mulberry32(fnv1a32(flags.seedText + ':tesseract-slots'));
      const rotation = Math.floor(random() * slots.length);
      const rotated = slots.slice(rotation).concat(slots.slice(0, rotation));
      const assembled = blocks.filter((block) => block.state === 'assembled').sort((a, b) => a.order - b.order);
      assembled.forEach((block, index) => {
        const slot = rotated[index % rotated.length];
        block.x = slot[0];
        block.y = slot[1];
      });
    }
    for (const block of blocks) {
      if (block.state === 'detached_failed') {
        block.x = round2(block.x + (block.x >= center.x ? 22 : -22));
        block.y = round2(block.y + 13);
      }
      block.x = Math.max(24, Math.min(296, round2(block.x)));
      block.y = Math.max(24, Math.min(124, round2(block.y)));
      block.renderOrder = (block.stratum || 0) * 100 + block.order;
    }
  }

  function visualOverallState(blocks, finalReady) {
    if (blocks.some((block) => block.state === 'detached_failed')) return 'detached_failed';
    if (!finalReady && blocks.some((block) => block.state === 'fallback_active')) return 'fallback_active';
    if (finalReady && blocks.some((block) => block.state === 'assembled')) return 'assembled';
    if (blocks.some((block) => ['active', 'docked', 'graph_linked', 'compressed', 'reranked', 'fallback_active'].includes(block.state))) return 'active';
    if (blocks.some((block) => block.state === 'skipped')) return 'skipped';
    return 'unseen';
  }

  function motionModeForBlock(block) {
    if (block.state === 'active') return block.provider || ['web', 'vector', 'graph'].includes(block.lane) ? 'anti-gravity' : 'converge';
    if (block.state === 'detached_failed') return 'detach';
    if (block.state === 'assembled') return 'lock';
    if (['docked', 'graph_linked', 'compressed', 'reranked', 'fallback_active'].includes(block.state)) return 'dock';
    return 'none';
  }

  function buildVisualModel({ projection, assembly, liveSignal, context, finalReady, legacy, view, seedParts }) {
    const routeId = extractRouteId(projection, liveSignal);
    const seedText = seedTextFrom(seedParts || []);
    const seedHash = fnv1a32(seedText);
    const blocks = baseVisualBlocks();
    const rows = legacy ? [] : liveRowsFrom(liveSignal, assembly);
    const laneTokens = laneTokensFromLiveRows(rows);
    if (!legacy) {
      const routeUnobserved = !routeId && rows.some(rowIsUnobservedRoute);
      overlayCanonicalAssembly(blocks, assembly);
      overlayLiveTransformerRows(blocks, rows, laneTokens, routeUnobserved);
      if (context === 'live') overlayProgressView(blocks, view, routeId, routeUnobserved);
    }
    applyRouteAdaptation(blocks, routeId, view?.retrievalSkipped === true);
    if (!legacy) blocks.push(...providerBlocksFor(projection, liveSignal, routeId));
    reconcileWebProviderFailure(blocks);
    alignProvidersWithWebLane(blocks);
    activateObservedFinalAnswer(blocks, finalReady);
    const graph = blockById(blocks, 'graph');
    const graphNoEvidence = laneTokens.graph === 'empty' || projection?.lanes?.graph?.subsystemState === 'EXECUTED_NO_EVIDENCE' || projection?.subsystemStates?.graphRagState === 'EXECUTED_NO_EVIDENCE' || liveSignal?.executionTrace?.facts?.['chat.subsystem.graphRagState'] === 'EXECUTED_NO_EVIDENCE';
    if (graphNoEvidence && graph && graph.state === 'graph_linked') { graph.state = 'active'; graph.evidenceState = 'active'; }
    const graphLinked = !graphNoEvidence && (graph?.state === 'graph_linked' || projection?.lanes?.graph?.activated === true || (graph?.state === 'fallback_active' && laneTokens.graph === 'fallback'));
    const compressed = compressionObserved(projection, blocks);
    const reranked = blockById(blocks, 'fusion')?.state === 'reranked';
    if (graphLinked && graph && graph.state === 'active') graph.state = 'graph_linked';
    assignDockSequence(blocks);
    for (const block of blocks) {
      if (finalReady && lockableState(block.state)) {
        block.evidenceState = block.state;
        block.state = 'assembled';
      } else {
        block.evidenceState = block.state;
      }
      block.offsets = seededOffsets(seedText, block.id, block.order);
      block.motionMode = motionModeForBlock(block);
    }
    applyLayout(blocks, { compression: compressed, reranked, finalReady, seedText });
    const activeCount = blocks.filter((block) => !['unseen', 'skipped', 'detached_failed'].includes(block.state)).length;
    const state = visualOverallState(blocks, finalReady);
    const signature = JSON.stringify({
      routeId, seedHash, state, finalReady, compressed, reranked, graphLinked,
      blocks: blocks.map((block) => [block.id, block.state, block.evidenceState, block.x, block.y, block.dockOrder, block.stratum])
    });
    return {
      routeId, seedText, seedHash, blocks, state, finalReady, compressed, reranked, graphLinked,
      activeCount, totalCount: blocks.length, signature
    };
  }

  function isAbortError(error) {
    return error?.name === 'AbortError' || error?.code === 20;
  }

  function safeMotionAction(animation, action) {
    if (!animation || typeof animation[action] !== 'function') return;
    try {
      animation[action]();
    } catch (error) {
      if (!isAbortError(error)) {
      }
    }
  }

  function motionSetFor(stage, create = false) {
    let rows = ownedMotions.get(stage);
    if (!rows && create) {
      rows = new Set();
      ownedMotions.set(stage, rows);
    }
    return rows || null;
  }

  function rememberMotion(stage, animation) {
    if (animation) motionSetFor(stage, true)?.add(animation);
  }

  function cancelOwnedMotions(stage) {
    const rows = motionSetFor(stage);
    if (!rows) return;
    for (const animation of [...rows]) safeMotionAction(animation, 'cancel');
    ownedMotions.delete(stage);
  }

  function reducedMotionQuery(doc) {
    const win = doc?.defaultView || (typeof window !== 'undefined' ? window : null);
    try {
      return win?.matchMedia?.('(prefers-reduced-motion: reduce)') || null;
    } catch {
      return null;
    }
  }

  function insideClosedDetails(node) {
    let current = node;
    while (current) {
      if (String(current.tagName || '').toUpperCase() === 'DETAILS' && current.open !== true) return true;
      current = current.parentElement || null;
    }
    return false;
  }

  function motionPlaybackMode(doc, node) {
    if (node.isConnected === false) return 'cancel';
    const lifecycle = motionListeners.get(node);
    const query = lifecycle ? lifecycle.query : reducedMotionQuery(doc);
    if (query?.matches === true) return 'cancel';
    if (doc?.hidden === true || insideClosedDetails(node)) return 'pause';
    return 'play';
  }

  function bindMotionLifecycle(stage, doc, model) {
    if (stage.isConnected === false) return;
    const existing = motionListeners.get(stage);
    if (existing?.doc === doc) {
      existing.model = model;
      return;
    }
    unbindMotionLifecycle(stage);
    const query = reducedMotionQuery(doc);
    const lifecycle = { doc, model, query, legacyQuery: typeof query?.addEventListener !== 'function' };
    lifecycle.onVisibility = () => syncMotionPlayback(stage, doc);
    lifecycle.onPreference = () => syncAssemblyStage(stage, lifecycle.model, doc);
    doc.addEventListener?.('visibilitychange', lifecycle.onVisibility);
    if (lifecycle.legacyQuery) query?.addListener?.(lifecycle.onPreference);
    else query.addEventListener('change', lifecycle.onPreference);
    motionListeners.set(stage, lifecycle);
  }

  function unbindMotionLifecycle(stage) {
    const existing = motionListeners.get(stage);
    if (!existing) return;
    const { doc, query, legacyQuery, onVisibility, onPreference } = existing;
    doc.removeEventListener?.('visibilitychange', onVisibility);
    if (legacyQuery) query?.removeListener?.(onPreference);
    else query.removeEventListener?.('change', onPreference);
    motionListeners.delete(stage);
  }

  function syncMotionPlayback(stage, doc) {
    sweepDisconnectedWaitRows();
    const mode = motionPlaybackMode(doc, stage);
    setData(stage, 'motion', mode);
    if (mode === 'cancel') {
      cancelOwnedMotions(stage);
      return;
    }
    const rows = motionSetFor(stage);
    if (!rows) return;
    for (const animation of [...rows]) {
      if (animation.playState === 'finished') continue;
      if (mode === 'pause') safeMotionAction(animation, 'pause');
      else safeMotionAction(animation, 'play');
    }
  }

  function lanePalette(lane) {
    const palettes = {
      plan: ['#67e8f9', '#0ea5e9', '#0369a1', '#bae6fd'],
      web: ['#86efac', '#22c55e', '#15803d', '#bbf7d0'],
      vector: ['#c4b5fd', '#8b5cf6', '#6d28d9', '#ddd6fe'],
      graph: ['#f0abfc', '#d946ef', '#a21caf', '#f5d0fe'],
      fusion: ['#fdba74', '#fb923c', '#c2410c', '#fed7aa'],
      compression: ['#fcd34d', '#f59e0b', '#b45309', '#fde68a'],
      answer: ['#93c5fd', '#3b82f6', '#1d4ed8', '#bfdbfe'],
      sources: ['#99f6e4', '#2dd4bf', '#0f766e', '#ccfbf1']
    };
    return palettes[lane] || palettes.plan;
  }

  function opacityForBlockState(state) {
    if (state === 'unseen') return '0.18';
    if (state === 'skipped') return '0.28';
    if (state === 'detached_failed') return '0.38';
    return '0.96';
  }

  function buildIsoBlock(doc, block) {
    const motion = svgEl(doc, 'g', { class: 'tesseract-block-motion' });
    setData(motion, 'blockMotion', '');
    setData(motion, 'blockId', block.id);
    setData(motion, 'state', block.state);
    setData(motion, 'blockState', block.state);
    setData(motion, 'evidenceState', block.evidenceState || block.state);
    setData(motion, 'lane', block.lane);
    setData(motion, 'motionMode', block.motionMode);
    setData(motion, 'trajectory', `${block.offsets.trajectoryX},${block.offsets.trajectoryY}`);
    setData(motion, 'rotation', block.offsets.rotation);
    setData(motion, 'float', block.offsets.float);
    setData(motion, 'dockOrder', block.dockOrder);
    setData(motion, 'stratum', block.stratum || 0);
    setData(motion, 'routeSkipped', block.routeSkipped === true);
    setData(motion, 'active', !['unseen', 'skipped', 'detached_failed'].includes(block.state));
    if (block.provider) setData(motion, 'provider', block.provider);
    motion.setAttribute('opacity', opacityForBlockState(block.state));
    if (motion.style) {
      motion.style.transformBox = 'fill-box';
      motion.style.transformOrigin = 'center';
    }
    const positioned = svgEl(doc, 'g', { transform: `translate(${round2(block.x)} ${round2(block.y)})`, 'data-iso-position': '' });
    const iso = svgEl(doc, 'g', { class: `tesseract-iso tesseract-iso--${block.state}`, 'data-iso-static': '' });
    const s = block.size;
    const top = `0,${round2(-s * 0.72)} ${round2(s * 0.9)},${round2(-s * 0.36)} 0,0 ${round2(-s * 0.9)},${round2(-s * 0.36)}`;
    const left = `${round2(-s * 0.9)},${round2(-s * 0.36)} 0,0 0,${round2(s * 0.72)} ${round2(-s * 0.9)},${round2(s * 0.36)}`;
    const right = `${round2(s * 0.9)},${round2(-s * 0.36)} 0,0 0,${round2(s * 0.72)} ${round2(s * 0.9)},${round2(s * 0.36)}`;
    const [topFill, leftFill, rightFill, stroke] = lanePalette(block.lane);
    const stateStroke = block.state === 'detached_failed' ? '#f87171' : block.state === 'fallback_active' ? '#fde68a' : block.state === 'skipped' ? '#64748b' : stroke;
    iso.append(svgEl(doc, 'polygon', { points: top, fill: topFill, stroke: stateStroke, 'stroke-width': '0.75', 'stroke-linejoin': 'round' }));
    iso.append(svgEl(doc, 'polygon', { points: left, fill: leftFill, stroke: stateStroke, 'stroke-width': '0.75', 'stroke-linejoin': 'round' }));
    iso.append(svgEl(doc, 'polygon', { points: right, fill: rightFill, stroke: stateStroke, 'stroke-width': '0.75', 'stroke-linejoin': 'round' }));
    if (block.state === 'assembled' || block.state === 'compressed') {
      iso.append(svgEl(doc, 'polygon', {
        points: `0,${round2(-s * 0.46)} ${round2(s * 0.58)},${round2(-s * 0.2)} 0,${round2(s * 0.08)} ${round2(-s * 0.58)},${round2(-s * 0.2)}`,
        fill: 'none', stroke: '#ffffff', 'stroke-width': '0.65', opacity: '0.78'
      }));
    }
    if (block.state === 'reranked') {
      for (const offset of [-0.18, 0.08, 0.34]) {
        iso.append(svgEl(doc, 'line', { x1: round2(-s * 0.62), y1: round2(s * offset), x2: round2(s * 0.62), y2: round2(s * offset), stroke: '#fff7ed', 'stroke-width': '0.55', opacity: '0.72' }));
      }
    }
    if (block.state === 'graph_linked') {
      iso.append(svgEl(doc, 'circle', { cx: round2(s * 0.44), cy: round2(-s * 0.62), r: '1.8', fill: '#f5d0fe' }));
      iso.append(svgEl(doc, 'circle', { cx: round2(-s * 0.45), cy: round2(-s * 0.18), r: '1.3', fill: '#f0abfc', opacity: '0.9' }));
    }
    if (block.state === 'fallback_active') {
      iso.append(svgEl(doc, 'polygon', {
        points: `0,${round2(-s * 0.9)} ${round2(s * 1.08)},${round2(-s * 0.42)} 0,${round2(s * 0.88)} ${round2(-s * 1.08)},${round2(-s * 0.42)}`,
        fill: 'none', stroke: '#fde68a', 'stroke-width': '0.75', 'stroke-dasharray': '2 2', opacity: '0.88'
      }));
    }
    if (block.state === 'detached_failed') {
      iso.append(svgEl(doc, 'line', { x1: round2(-s * 0.46), y1: round2(-s * 0.46), x2: round2(s * 0.46), y2: round2(s * 0.46), stroke: '#fecaca', 'stroke-width': '1.1' }));
      iso.append(svgEl(doc, 'line', { x1: round2(s * 0.46), y1: round2(-s * 0.46), x2: round2(-s * 0.46), y2: round2(s * 0.46), stroke: '#fecaca', 'stroke-width': '1.1' }));
    }
    if (block.state === 'active') {
      iso.append(svgEl(doc, 'circle', { cx: round2(s * 0.58), cy: round2(-s * 0.82), r: '1.6', fill: '#e0f2fe', opacity: '0.9' }));
    }
    const label = svgEl(doc, 'text', {
      x: '0', y: round2(s * 1.18), 'text-anchor': 'middle', 'font-size': block.provider ? '5.6' : '6.2',
      'font-family': 'system-ui, sans-serif', fill: block.state === 'skipped' || block.state === 'unseen' ? '#94a3b8' : '#e2e8f0'
    });
    label.textContent = block.label;
    positioned.append(iso, label);
    motion.append(positioned);
    return motion;
  }

  function addConstellationLink(doc, root, byId, aId, bId, kind, seedHash, added) {
    const a = byId.get(aId);
    const b = byId.get(bId);
    if (!a || !b || a.id === b.id) return;
    if (['unseen', 'skipped', 'detached_failed'].includes(a.state) || ['unseen', 'skipped', 'detached_failed'].includes(b.state)) return;
    const key = [a.id, b.id].sort().join('~') + ':' + kind;
    if (added.has(key)) return;
    added.add(key);
    const bend = ((fnv1a32(key + ':' + seedHash) % 17) - 8) * 0.8;
    const mx = (a.x + b.x) / 2;
    const my = (a.y + b.y) / 2 - 10 + bend;
    const stroke = kind === 'graph' ? '#f0abfc' : kind === 'compression' ? '#fbbf24' : kind === 'final' ? '#93c5fd' : '#67e8f9';
    const path = svgEl(doc, 'path', {
      d: `M ${round2(a.x)} ${round2(a.y)} Q ${round2(mx)} ${round2(my)} ${round2(b.x)} ${round2(b.y)}`,
      fill: 'none', stroke, 'stroke-width': kind === 'graph' ? '0.95' : '0.7',
      'stroke-linecap': 'round', 'stroke-dasharray': kind === 'graph' ? 'none' : '3 4',
      opacity: kind === 'graph' ? '0.68' : '0.38'
    });
    setData(path, 'linkKey', key);
    setData(path, 'linkKind', kind);
    root.append(path);
  }

  function renderConstellationLinks(doc, root, model) {
    const byId = new Map(model.blocks.map((block) => [block.id, block]));
    const added = new Set();
    const evidenceTargets = ['fusion', 'compression', 'answer', 'plan'];
    const providerLinkStates = ['active', 'docked', 'assembled'];
    const webLinkable = providerLinkStates.includes(byId.get('web')?.state);
    const target = evidenceTargets.map((id) => byId.get(id))
      .find((candidate) => candidate && !['unseen', 'skipped', 'detached_failed'].includes(candidate.state));
    for (const block of model.blocks) {
      if (!['web', 'vector', 'graph'].includes(block.lane) && !block.provider) continue;
      if (webLinkable && block.provider && providerLinkStates.includes(block.state)) {
        addConstellationLink(doc, root, byId, block.id, 'web', 'evidence', model.seedHash, added);
      }
      if (!['docked', 'graph_linked', 'compressed', 'reranked', 'fallback_active', 'assembled'].includes(block.state)) continue;
      if (target) addConstellationLink(doc, root, byId, block.id, target.id, 'evidence', model.seedHash, added);
    }
    if (model.graphLinked) {
      for (const [a, b] of [['graph', 'vector'], ['graph', 'fusion'], ['graph', 'answer'], ['graph', 'sources'], ['web', 'graph'], ['vector', 'fusion']]) {
        addConstellationLink(doc, root, byId, a, b, 'graph', model.seedHash, added);
      }
    }
    if (model.compressed) {
      for (const [a, b] of [['compression', 'answer'], ['compression', 'fusion'], ['vector', 'compression'], ['web', 'compression']]) {
        addConstellationLink(doc, root, byId, a, b, 'compression', model.seedHash, added);
      }
      if (model.routeId || byId.get('answer')?.state === 'detached_failed') {
        addConstellationLink(doc, root, byId, 'compression', 'plan', 'compression', model.seedHash, added);
      }
    }
    if (model.finalReady) {
      for (const [a, b] of [['plan', 'answer'], ['answer', 'sources'], ['fusion', 'answer']]) {
        addConstellationLink(doc, root, byId, a, b, 'final', model.seedHash, added);
      }
    }
  }

  function px(value) {
    return round2(value) + 'px';
  }

  function animationSpecForBlock(block) {
    const o = block.offsets;
    if (block.motionMode === 'anti-gravity') {
      return {
        keyframes: [
          { transform: `translate(${px(-o.trajectoryX)}, ${px(-o.trajectoryY)}) rotate(${o.rotation}deg) scale(0.84)`, opacity: 0.36 },
          { transform: `translate(${px(o.trajectoryX * 0.42)}, ${px(-o.float - o.trajectoryY * 0.24)}) rotate(${round2(o.rotation * 0.38)}deg) scale(1.04)`, opacity: 0.9, offset: 0.58 },
          { transform: `translate(0px, ${px(-o.float * 0.5)}) rotate(0deg) scale(1)`, opacity: 1 }
        ],
        options: { duration: 1500 + o.duration, iterations: Infinity, direction: 'alternate', easing: 'ease-in-out', delay: o.delay }
      };
    }
    if (block.motionMode === 'converge' || block.motionMode === 'dock' || block.motionMode === 'lock') {
      const startX = (block.dispersed ? block.dispersed.x - block.x : 0) + o.trajectoryX;
      const startY = (block.dispersed ? block.dispersed.y - block.y : 0) + o.trajectoryY;
      return {
        keyframes: [
          { transform: `translate(${px(startX)}, ${px(startY)}) rotate(${o.rotation}deg) scale(0.72)`, opacity: 0 },
          { transform: `translate(${px(startX * 0.22)}, ${px(startY * 0.22 - o.float)}) rotate(${round2(o.rotation * 0.3)}deg) scale(1.04)`, opacity: 0.86, offset: 0.68 },
          { transform: 'translate(0px, 0px) rotate(0deg) scale(1)', opacity: 1 }
        ],
        options: {
          duration: block.motionMode === 'lock' ? 760 + Math.round(o.duration * 0.35) : 620 + Math.round(o.duration * 0.45),
          iterations: 1, fill: 'both', easing: 'cubic-bezier(.22,.9,.24,1)', delay: block.dockOrder * 140 + (o.delay % 90)
        }
      };
    }
    if (block.motionMode === 'detach') {
      const outwardX = block.x >= 160 ? -18 : 18;
      return {
        keyframes: [
          { transform: `translate(${px(outwardX)}, -12px) rotate(0deg) scale(1)`, opacity: 0.86 },
          { transform: `translate(0px, 0px) rotate(${o.rotation}deg) scale(0.82)`, opacity: 0.38 }
        ],
        options: { duration: 540 + Math.round(o.duration * 0.25), iterations: 1, fill: 'both', easing: 'ease-out', delay: o.delay % 120 }
      };
    }
    return null;
  }

  function createBlockAnimation(stage, node, block, doc, mode) {
    if (mode === 'cancel' || block.motionMode === 'none' || typeof node.animate !== 'function') return;
    const spec = animationSpecForBlock(block);
    if (!spec) return;
    try {
      const animation = node.animate(spec.keyframes, spec.options);
      rememberMotion(stage, animation);
      if (mode === 'pause') safeMotionAction(animation, 'pause');
    } catch (error) {
      if (!isAbortError(error)) {
      }
    }
  }

  function setAssemblyAttributes(svg, model, mode) {
    setData(svg, 'assemblyState', model.state);
    setData(svg, 'route', model.routeId || 'unobserved');
    setData(svg, 'seedHash', model.seedHash.toString(16));
    setData(svg, 'final', model.finalReady === true);
    setData(svg, 'live', model.finalReady !== true);
    setData(svg, 'density', model.compressed ? 'compressed' : 'open');
    setData(svg, 'strata', model.reranked ? 'reranked' : 'natural');
    setData(svg, 'graphLinked', model.graphLinked === true);
    setData(svg, 'blockCount', model.totalCount);
    setData(svg, 'activeBlockCount', model.activeCount);
    setData(svg, 'motion', mode);
  }

  function syncAssemblyStage(svg, model, doc) {
    const parts = svg?.__awxTesseractParts;
    if (!svg || !parts || !model) return null;
    bindMotionLifecycle(svg, doc, model);
    const mode = motionPlaybackMode(doc, svg);
    setAssemblyAttributes(svg, model, mode);
    const prismOpacity = model.compressed ? '0.42' : '0.1';
    if (parts.prism && parts.prism.getAttribute('opacity') !== prismOpacity) {
      parts.prism.setAttribute('opacity', prismOpacity);
    }
    if (svg.__awxAssemblySignature === model.signature) {
      const rows = motionSetFor(svg);
      const missingMotion = mode !== 'cancel' && (!rows || rows.size === 0) && typeof parts.blocksRoot.firstElementChild?.animate === 'function' && model.blocks.some((block) => block.motionMode !== 'none');
      if (!missingMotion) {
        syncMotionPlayback(svg, doc);
        return svg;
      }
    }
    cancelOwnedMotions(svg);
    parts.linksRoot.replaceChildren();
    parts.blocksRoot.replaceChildren();
    renderConstellationLinks(doc, parts.linksRoot, model);
    const rendered = [];
    const ordered = [...model.blocks].sort((a, b) => a.renderOrder - b.renderOrder || a.order - b.order);
    for (const block of ordered) {
      const node = buildIsoBlock(doc, block);
      rendered.push({ node, block });
      parts.blocksRoot.append(node);
    }
    svg.__awxAssemblySignature = model.signature;
    for (const { node, block } of rendered) createBlockAnimation(svg, node, block, doc, mode);
    syncMotionPlayback(svg, doc);
    return svg;
  }

  function waitLayerFor(view) {
    if (view?.step === 'answer') return 'bot';
    if (view?.step === 'search' || view?.step === 'verify' || view?.phase === 'retrieving') return 'mid';
    return 'top';
  }

  function liveFinalObserved(liveSignal) {
    if (liveSignal?.ready === true || liveSignal?.final === true || liveSignal?.isFinal === true) return true;
    const meta = liveSignal?.meta || {};
    const status = String(liveSignal?.status ?? liveSignal?.streamStatus ?? liveSignal?.state ?? liveSignal?.type ?? meta.status ?? meta.streamStatus ?? meta.state ?? meta.type ?? '').toLowerCase();
    return ['final', 'ready', 'complete', 'completed'].includes(status);
  }

  function syncWaitCube(row, view) {
    sweepDisconnectedWaitRows();
    const doc = row?.ownerDocument;
    if (!row || !doc) return null;
    let cube = row.querySelector('[data-wait-cube]');
    let cubeSvg = null;
    if (!cube) {
      cube = el(doc, 'div', 'chat-wait-cube');
      cube.dataset.waitCube = '';
      cube.setAttribute('aria-hidden', 'true');
      const rails = el(doc, 'span', 'chat-wait-cube__rails');
      for (const stepKey of ['request', 'strategy', 'search', 'verify', 'answer']) {
        const dot = el(doc, 'span', 'chat-wait-cube__dot');
        dot.dataset.cubeStep = stepKey;
        dot.dataset.state = 'unseen';
        rails.append(dot);
      }
      cubeSvg = buildCubeSvg(doc, 'chat-wait-cube__svg', ['240', '108']);
      cube.append(cubeSvg, rails, el(doc, 'span', 'chat-wait-cube__phase'));
    } else {
      cubeSvg = cube.querySelector('.chat-wait-cube__svg');
    }
    if (cube.parentNode !== row && !row.contains(cube)) {
      const status = row.querySelector('[data-chat-progress-status]') || row.firstChild;
      if (status?.after) status.after(cube);
      else row.prepend(cube);
    }
    const nextLayer = waitLayerFor(view);
    const nextSkipped = view?.retrievalSkipped ? 'true' : 'false';
    if (cube.dataset.activeLayer !== nextLayer) cube.dataset.activeLayer = nextLayer;
    if (cube.dataset.retrievalSkipped !== nextSkipped) cube.dataset.retrievalSkipped = nextSkipped;
    for (const dot of cube.querySelectorAll('[data-cube-step]')) {
      const stepEl = view?.items?.get(dot.dataset.cubeStep);
      const nextState = stepEl?.dataset?.state || 'unseen';
      if (dot.dataset.state !== nextState) dot.dataset.state = nextState;
    }
    const label = cube.querySelector('.chat-wait-cube__phase');
    const phaseMap = { top: '분석 계층', mid: '근거 계층', bot: '답변 계층' };
    const nextText = phaseMap[nextLayer];
    if (label && label.textContent !== nextText) label.textContent = nextText;
    if (cubeSvg?.__awxTesseractParts) {
      trackWaitCube(row, cubeSvg, doc);
      try {
        const liveSignal = liveSignalFromView(view);
        const assembly = resolveBlockAssembly(null, liveSignal, doc);
        const model = buildVisualModel({
          projection: null, assembly, liveSignal, context: 'live', finalReady: liveFinalObserved(liveSignal),
          legacy: false, view, seedParts: seedPartsFrom(view?.bubble, view, null, liveSignal)
        });
        syncAssemblyStage(cubeSvg, model, doc);
      } catch {}
    }
    return cube;
  }

  function trackWaitCube(row, svg, doc) {
    let observeRoot = row.parentNode;
    while (observeRoot?.parentNode && observeRoot.parentNode !== doc) observeRoot = observeRoot.parentNode;
    observeRoot ||= doc.body || doc.documentElement;
    const current = waitRecords.get(row);
    if (current?.svg === svg && current.observeRoot === observeRoot) return;
    if (current?.svg === svg) current.observer?.disconnect();
    else cleanupWaitCube(row);
    if (row.isConnected === false || svg.isConnected === false) return;
    const rec = { svg, observeRoot, observer: null };
    waitRecords.set(row, rec);
    waitRows.add(row);
    const win = doc.defaultView || (typeof window !== 'undefined' ? window : null);
    if (observeRoot && typeof win?.MutationObserver === 'function') {
      rec.observer = new win.MutationObserver(sweepDisconnectedWaitRows);
      rec.observer.observe(observeRoot, { childList: true, subtree: true });
    }
  }

  function sweepDisconnectedWaitRows() {
    for (const row of waitRows) {
      const rec = waitRecords.get(row);
      if (row.isConnected === false || rec.svg.isConnected === false) cleanupWaitCube(row);
      else trackWaitCube(row, rec.svg, row.ownerDocument);
    }
  }

  function cleanupWaitCube(row) {
    const rec = waitRecords.get(row);
    if (rec) {
      rec.observer?.disconnect();
      cancelOwnedMotions(rec.svg);
      unbindMotionLifecycle(rec.svg);
    }
    waitRecords.delete(row);
    waitRows.delete(row);
  }

  function graphSummaryStatus(g) {
    if (g?.subsystemState === 'EXECUTED_NO_EVIDENCE') {
      return { state: 'observed', node: '실행 · 근거 없음', insp: '그래프 검색 실행 · 답변에 사용한 근거 없음' };
    }
    if (g?.activated) return { state: 'observed', node: '활성 관측', insp: '실행 시작 관측' };
    if (g?.reason && ['excluded_by_plan', 'disabled_by_request'].includes(g.reason)) {
      return { state: 'skipped', node: '계획·요청 제외', insp: '계획 또는 요청으로 제외됨' };
    }
    if (g?.subsystemState === 'SKIPPED_BY_POLICY') {
      return { state: 'skipped', node: '정책상 건너뜀', insp: '정책상 건너뜀' };
    }
    if (g?.evidenceLevel === 'planned') {
      return { state: 'unobserved', node: '계획 포함(미관측)', insp: '계획 포함 · 실행 시작 미관측' };
    }
    return { state: 'unobserved', node: '미관측', insp: '실행 여부 미관측' };
  }

  function summarizeWeb(proj) {
    const web = proj?.lanes?.web;
    if (web?.outcome === 'DISABLED_BY_REQUEST') return { state: 'skipped', text: '웹 검색 꺼짐' };
    const describe = window.AwxChatMechanismProjection?.describeSearchRow;
    if (describe && web?.rows?.length) {
      const labels = web.rows.map(row => {
        const { provider, text } = describe(row, !web.authoritative);
        return web.rows.length === 1 ? '웹 ' + text : `${provider} · ${text}`;
      });
      if (web.codex?.searchObserved === true) labels.push('Codex 웹 검색 관측');
      const state = web.rows.some(row => row.reason === 'conflict' || row.outcome === 'FAIL_SOFT') ? 'attention'
        : ['receipt_observed', 'cache_observed'].includes(web.evidenceLevel) ? 'observed'
        : web.rows.every(row => row.outcome === 'SKIPPED') ? 'skipped' : 'unobserved';
      return { state, text: labels.join('\n') };
    }
    if (web?.codex?.searchObserved === true) return { state: 'observed', text: 'Codex 웹 검색 관측' };
    if (web?.evidenceLevel === 'cache_observed') return { state: 'observed', text: '웹 검색 캐시 사용' };
    const { legacyWebState, codexWebState } = proj?.subsystems?.states || {};
    const states = [legacyWebState, codexWebState, web?.codex?.reason];
    if (states.includes('PROVIDER_BUSY')) return { state: 'unobserved', text: '웹 공급자 처리 중' };
    if (states.includes('BUDGET_EXHAUSTED')) return { state: 'attention', text: '웹 요청 예산 소진' };
    if (web?.codex?.mode === 'indexed') return { state: 'unobserved', text: '웹 인덱스 · 검색 미관측' };
    if (web?.codex?.invoked === true) return { state: 'unobserved', text: 'Codex 검색 결과 확인 불가' };
    const laneStates = [legacyWebState, codexWebState].filter(Boolean);
    const codex = web?.codex;
    const blockState = proj?.blockAssembly?.byId?.web?.state;
    const hasCodexActivity = codex?.mode === 'live'
      || [codex?.sourcesCount, codex?.afterFilterCount, codex?.contributedCount].some(count => count > 0)
      || (codex?.deliveryState != null && !['NOT_REQUESTED', 'NOT_OBSERVED'].includes(codex.deliveryState));
    if (laneStates.length && laneStates.every(state => state === 'SKIPPED_BY_POLICY')
        && !web?.rows?.length && !hasCodexActivity
        && [codex?.legacyReason, codex?.reason].every(reason => reason == null || reason === 'POLICY_SKIPPED')
        && (blockState == null || ['unseen', 'skipped'].includes(blockState))) {
      const prefix = laneStates.length === 2 ? '' : (legacyWebState ? '기존 ' : 'Codex ');
      return { state: 'skipped', text: prefix + '웹 검색 생략' };
    }
    return { state: 'unobserved', text: '웹 검색 미관측' };
  }

  function summarizeNode(id, proj, legacy) {
    if (legacy) return { state: 'unobserved', text: '세부 정보 미관측' };
    if (!proj) return { state: 'unobserved', text: '미관측' };
    if (id === 'plan') {
      const r = proj.route;
      return r ? { state: 'observed', text: r.label } : { state: 'unobserved', text: '미관측' };
    }
    if (id === 'web') return summarizeWeb(proj);
    if (id === 'vector') {
      const v = proj.lanes?.vector;
      if (v?.outcome === 'DISABLED_BY_REQUEST') return { state: 'skipped', text: '요청 꺼짐' };
      if (v?.hasConflict) return { state: 'attention', text: '영수증 충돌' };
      if (v?.evidenceLevel === 'receipt_observed') {
        if (v.returnedCount != null && v.keptCount != null) {
          return { state: 'observed', text: `후보 ${v.returnedCount}·채택 ${v.keptCount}` };
        }
        return { state: 'observed', text: '영수증 관측 · 집계 미관측' };
      }
      if (v?.storeResponses > 0) {
        return { state: 'attention', text: `저장소 호출 ${v.storeAttempts}회 · 응답 ${v.storeResponses}회 · 후보·채택 미확인` };
      }
      if (v?.storeOperations?.length) {
        const pairs = v.storeOperations.slice(0, 3).map(r => r.attempts + '/' + r.responses).join(' · ');
        return { state: 'attention', text: '실행별 호출/응답 ' + pairs + (v.storeOperations.length > 3 ? ' 외 ' + (v.storeOperations.length - 3) + '건' : '') };
      }
      if (v?.historyWithoutCounts) {
        const state = proj.subsystems?.states?.vectorRagState;
        if (state === 'SKIPPED_BY_POLICY') return { state: 'skipped', text: '정책상 건너뜀' };
        if (state === 'EXECUTED_NO_EVIDENCE') return { state: 'observed', text: '실행 · 근거 없음' };
        return { state: 'unobserved', text: '저장된 호출 수 없음' };
      }
      if (v?.receiptIssues?.length) return { state: 'unobserved', text: '영수증 확인 불가' };
      return { state: 'unobserved', text: '미관측' };
    }
    if (id === 'graph') {
      const st = graphSummaryStatus(proj.lanes?.graph);
      return { state: st.state, text: st.node };
    }
    if (id === 'fusion') {
      const f = proj.fusion;
      if (f) return { state: 'observed', text: `${f.methodLabel} · ${f.outputCount}건` };
      if (proj.memoryCompression || proj.documentCompression) return { state: 'observed', text: '압축 관측' };
      return { state: 'unobserved', text: '미관측' };
    }
    if (id === 'answer') {
      const hasFail = proj.lanes?.web?.codex?.deliveryState === 'PROMOTED_WITHHELD_AT_RELEASE';
      if (hasFail) return { state: 'attention', text: '공개 보류 관측' };
      return proj.observedModel ? { state: 'observed', text: proj.observedModel } : { state: 'unobserved', text: '미관측' };
    }
    const sc = proj.sourceCounts || {};
    if (sc.bodyCitations != null || sc.publicEvidence != null) {
      return { state: 'observed', text: `공개 ${sc.publicEvidence ?? '미관측'} · 본문 ${sc.bodyCitations ?? '미관측'}` };
    }
    return { state: 'unobserved', text: '미관측' };
  }

  function appendSummaryPill(doc, flow, label, value, state) {
    const pill = el(doc, 'span', 'chat-mechanism-flow-pill');
    if (state) pill.dataset.state = state;
    if (label === '웹·벡터') pill.dataset.searchSummary = '';
    pill.append(el(doc, 'strong', null, label), el(doc, 'span', null, value));
    flow.append(pill);
  }

  function ensureSummaryFlow(heading, proj, legacy) {
    const doc = heading?.ownerDocument;
    if (!heading || !doc) return null;
    let flow = heading.querySelector('[data-chat-mechanism-flow]');
    if (!flow) {
      flow = el(doc, 'span', 'chat-mechanism-summary-flow');
      flow.dataset.chatMechanismFlow = '';
      heading.append(flow);
    }
    const web = summarizeWeb(proj);
    const vector = summarizeNode('vector', proj, false);
    const retrievalState = web.state === 'attention' || vector.state === 'attention' ? 'attention'
      : web.state === 'observed' || vector.state === 'observed' ? 'observed' : web.state;
    const items = legacy ? [['저장된 응답', { text: '실행 세부 정보 미관측' }]] : [
      ['경로', summarizeNode('plan', proj, false)],
      ['웹·벡터', { state: retrievalState, text: `${web.text}\n벡터 ${vector.text}` }],
      ['융합', summarizeNode('fusion', proj, false)],
      ['모델', summarizeNode('answer', proj, false)],
      ['출처', summarizeNode('sources', proj, false)]
    ];
    if (flow.childElementCount === items.length && items.every(([label, info], index) => {
      const pill = flow.children[index];
      return pill.dataset.state === info.state && pill.firstElementChild?.textContent === label
        && pill.lastElementChild?.textContent === info.text;
    })) return flow;
    flow.replaceChildren();
    for (const [k, info] of items) appendSummaryPill(doc, flow, k, info.text, info.state);
    return flow;
  }

  function findVisibleProvenance(assistant) {
    const win = assistant?.ownerDocument?.defaultView;
    const gv = win?.ChatEvidenceGraph?.view?.(assistant);
    if (!gv || gv.status !== 'ready' || !Array.isArray(gv.sources) || gv.sources.length === 0) return null;
    let sib = assistant.nextElementSibling;
    if (sib?.matches?.('.awx-trace-slot')) sib = sib.nextElementSibling;
    if (!sib?.matches?.('.answer-provenance') || sib.isConnected === false) return null;
    if (sib.hidden || sib.getAttribute('aria-hidden') === 'true' || sib.dataset?.emptyProvenance === 'true') return null;
    if (typeof win?.getComputedStyle === 'function') {
      const st = win.getComputedStyle(sib);
      if (st?.display === 'none' || st?.visibility === 'hidden') return null;
    }
    return sib;
  }

  function addObsRow(doc, dl, k, v) {
    if (!v) return;
    dl.append(el(doc, 'dt', null, k), el(doc, 'dd', null, v));
  }

  function addCompBar(doc, wrap, text, pct) {
    const row = el(doc, 'div', null, text);
    const track = el(doc, 'div', 'chat-mechanism-bar-track');
    const fill = el(doc, 'div', 'chat-mechanism-bar-fill');
    fill.style.width = `${pct}%`;
    track.append(fill);
    wrap.append(row, track);
  }

  function collectObservedRows(id, proj, rows, bars) {
    const addRow = (label, value) => { if (value) rows.push([label, value]); };
    const addBar = (title, comp, unitText) => {
      if (!comp) return;
      const pct = comp.before > 0 ? Math.max(4, Math.min(100, Math.round((comp.after / comp.before) * 100))) : 0;
      const text = `${title}: ${comp.before.toLocaleString('ko-KR')} → ${comp.after.toLocaleString('ko-KR')} ${unitText}` +
        (comp.reductionPercent != null ? ` (${comp.reductionPercent}% 감소)` : '');
      bars.push([text, pct]);
    };
    if (id === 'plan') {
      addRow('선택 경로', proj.route ? `${proj.route.label}${proj.route.reasonLabel ? ' · ' + proj.route.reasonLabel : ''}` : '미관측');
      for (const s of (proj.planStages || []).slice(0, 6)) addRow(s.stageLabel, s.statusLabel);
    } else if (id === 'web') {
      const w = proj.lanes?.web;
      addRow('웹 경로', summarizeWeb(proj).text);
      if (w?.codex?.mode) addRow('Codex 모드', w.codex.mode === 'indexed' && !w.codex.searchObserved ? '인덱스 모드 · 실시간 검색 미관측' : w.codex.mode);
      const deliveryState = w?.codex?.deliveryState;
      const deliveryLabels = { PROMOTED_WITHHELD_AT_RELEASE: '공개 보류 · 답변 미전달',
        PROMPT_CONTEXT_WITHOUT_PROMOTION: '프롬프트 맥락 입력 · 인용 근거 미승격',
        NOT_OBSERVED: '근거 전달 미관측' };
      if (deliveryState) addRow('근거 전달', deliveryLabels[deliveryState] || deliveryState);
    } else if (id === 'vector') {
      const v = proj.lanes?.vector;
      addRow('벡터 검색', v?.hasConflict ? '같은 실행의 영수증 충돌 (집계 보류)' : (v?.outcome || '미관측'));
      const issueLabels = { MISSING_EXECUTION_ID: '실행 ID 확인 불가', UNVERIFIED_BINDING: '요청 연결 미확인',
        MISSING_COUNTS: '건수 미확인', INVALID_RECEIPT: '영수증 값 검증 실패', UNKNOWN_OUTCOME: '실행 결과 미확인' };
      const issues = (v?.receiptIssues || []).filter(issue => Object.hasOwn(issueLabels, issue)).map(issue => issueLabels[issue]);
      if (v?.storeResponses > 0) {
        addRow('저장소 호출/응답', `${v.storeAttempts}회 / ${v.storeResponses}회`);
        addRow('후보·채택', '건수 미확인');
      } else if (v?.storeOperations?.length) {
        v.storeOperations.forEach((r, i) => addRow('실행 ' + (i + 1) + ' 호출/응답', r.attempts + '회 / ' + r.responses + '회'));
        addRow('후보·채택', '건수 미확인');
      } else if (v?.historyWithoutCounts) {
        addRow('저장소 호출/응답', '저장된 기록에 횟수가 없습니다.');
      } else if (issues.length) addRow('영수증 확인 불가', issues.join(' · '));
      if (v?.returnedCount != null && v?.keptCount != null) {
        addRow('저장소 반환/채택', `${v.returnedCount}건 / ${v.keptCount}건`);
      } else if (v?.evidenceLevel === 'receipt_observed') {
        addRow('저장소 반환/채택', '영수증 관측 · 다중 실행으로 합산 미관측');
      }
      if (proj.documentCompression) addBar('검색 문서 압축 (건)', proj.documentCompression, '건');
      if (proj.memoryCompression) addBar('기억 압축 (UTF-16 문자)', proj.memoryCompression, '문자');
    } else if (id === 'graph') {
      const g = proj.lanes?.graph;
      addRow('그래프 탐색', graphSummaryStatus(g).insp);
      if (g?.reason) addRow('사유 코드', g.reason);
    } else if (id === 'fusion') {
      const f = proj.fusion;
      addRow('검색 융합', f ? `${f.methodLabel} · 입력 ${f.nonemptyInputs}개 · 반환 ${f.outputCount}건` : '미관측');
      if (proj.documentCompression) addBar('검색 문서 압축 (건)', proj.documentCompression, '건');
      if (proj.memoryCompression) addBar('기억 압축 (UTF-16 문자)', proj.memoryCompression, '문자');
    } else if (id === 'answer') {
      addRow('실제 모델', proj.observedModel ? `${proj.observedModel}${proj.observedProvider ? ' (' + proj.observedProvider + ')' : ''}` : '미관측');
      addRow('완료/복구', '스트림 완료·내부 복구 신호는 게이트 점수와 별개입니다.');
    } else if (id === 'sources') {
      const sc = proj.sourceCounts || {};
      addRow('인용 가능/공개/본문', `프롬프트 ${sc.promptCitable ?? '미관측'} · 공개 ${sc.publicEvidence ?? '미관측'} · 본문 ${sc.bodyCitations ?? '미관측'}`);
      if (sc.isEstimate && sc.countSourceLabel) addRow('산정 방식', sc.countSourceLabel);
    }
  }

  function updateInspector(rec) {
    const { doc, inspTitle, obsSection, archSection, jumpBtn, assistant, summary, legacy, selectedId } = rec;
    const nodeDef = NODES.find((n) => n.id === selectedId) || NODES[0];
    const jumpHidden = !findVisibleProvenance(assistant);
    if (jumpBtn.hidden !== jumpHidden) jumpBtn.hidden = jumpHidden;
    if (jumpBtn.disabled !== jumpHidden) jumpBtn.disabled = jumpHidden;
    const rows = [], compression = [];
    if (legacy || !summary?.mechanismProjection) {
      rows.push(['상태', '저장된 응답 · 이 답변에서는 실행 세부 정보가 관측되지 않음']);
    } else {
      collectObservedRows(nodeDef.id, summary.mechanismProjection, rows, compression);
    }
    const inspectorKey = JSON.stringify([nodeDef.id, rows, compression]);
    if (rec.inspectorKey === inspectorKey) return;
    inspTitle.textContent = `${nodeDef.name} 상세`;
    const dl = el(doc, 'dl');
    const bars = el(doc, 'div', 'chat-mechanism-bars');
    for (const [label, value] of rows) addObsRow(doc, dl, label, value);
    for (const [text, pct] of compression) addCompBar(doc, bars, text, pct);
    obsSection.replaceChildren(el(doc, 'h4', null, '이번 답변 관측'), dl, ...(compression.length ? [bars] : []));
    archSection.replaceChildren(el(doc, 'h4', null, '아키텍처 구조 참고 (실행 여부와 별개)'), el(doc, 'p', null, nodeDef.ref));
    rec.inspectorKey = inspectorKey;
  }

  function syncSelectedNode(rec) {
    if (rec.cubeSvg.dataset.activeNode !== rec.selectedId) rec.cubeSvg.dataset.activeNode = rec.selectedId;
    for (const [id, button] of rec.buttons) {
      const pressed = String(id === rec.selectedId);
      if (button.getAttribute('aria-pressed') !== pressed) button.setAttribute('aria-pressed', pressed);
    }
  }

  function createAnswerMap(doc, assistant) {
    const root = el(doc, 'section', 'chat-mechanism-map');
    root.dataset.chatMechanismMap = '';
    root.setAttribute('aria-label', '답변 실행 지도');
    const head = el(doc, 'div', 'chat-mechanism-map__head');
    const title = el(doc, 'strong', 'chat-mechanism-map__title', '답변 실행 지도');
    title.setAttribute('aria-hidden', 'true');
    head.append(title, el(doc, 'span', 'chat-mechanism-map__note', '실제 관측과 구조 설명을 구분해 표시합니다.'));
    const grid = el(doc, 'div', 'chat-mechanism-map__grid');
    const stage = el(doc, 'div', 'chat-mechanism-map__stage');
    const cubeRow = el(doc, 'div', 'chat-mechanism-cube-row');
    const cubeSvg = buildCubeSvg(doc, 'chat-mechanism-cube-svg', ['320', '144']);
    if (cubeSvg.style) cubeSvg.style.gridColumn = '1 / -1';
    const nodesBox = el(doc, 'div', 'chat-mechanism-nodes');
    if (nodesBox.style) nodesBox.style.gridColumn = '1 / -1';
    const buttons = new Map();
    const rec = {
      doc, assistant, root, cubeSvg, buttons, selectedId: 'plan', summary: null, legacy: false,
      inspTitle: el(doc, 'h3', 'chat-mechanism-inspector__title'),
      obsSection: el(doc, 'div', 'chat-mechanism-inspector__section'),
      archSection: el(doc, 'div', 'chat-mechanism-inspector__section'),
      jumpBtn: el(doc, 'button', 'chat-mechanism-jump-sources', '연결된 출처 섹션으로 이동')
    };
    rec.obsSection.dataset.inspectorObserved = '';
    rec.archSection.dataset.inspectorArchitecture = '';
    rec.jumpBtn.type = 'button';
    rec.jumpBtn.dataset.mechanismProvenanceJump = '';
    for (const def of NODES) {
      const btn = el(doc, 'button', 'chat-mechanism-node');
      btn.type = 'button';
      btn.dataset.nodeId = def.id;
      btn.setAttribute('aria-pressed', def.id === 'plan' ? 'true' : 'false');
      btn.append(el(doc, 'span', 'chat-mechanism-node__name', def.name), el(doc, 'span', 'chat-mechanism-node__state', '미관측'));
      btn.addEventListener('click', () => {
        rec.selectedId = def.id;
        syncSelectedNode(rec);
        updateInspector(rec);
      });
      buttons.set(def.id, btn);
      nodesBox.append(btn);
    }
    rec.jumpBtn.addEventListener('click', () => {
      const prov = findVisibleProvenance(rec.assistant);
      if (!prov) { rec.jumpBtn.disabled = true; rec.jumpBtn.hidden = true; return; }
      prov.scrollIntoView?.({ block: 'nearest' });
      const target = prov.querySelector('a,button,[tabindex]:not([tabindex="-1"]),summary') || prov;
      if (!target.hasAttribute('tabindex') && !/^(A|BUTTON|SUMMARY)$/.test(target.tagName)) target.setAttribute('tabindex', '-1');
      target.focus?.({ preventScroll: true });
    });
    const inspector = el(doc, 'div', 'chat-mechanism-inspector');
    inspector.append(rec.inspTitle, rec.obsSection, rec.archSection, rec.jumpBtn);
    cubeRow.append(cubeSvg, nodesBox);
    stage.append(cubeRow);
    grid.append(stage, inspector);
    root.append(head, grid);
    return rec;
  }

  function applyAnswerMap(assistant, stageView, summary, options) {
    const panel = stageView?.panel;
    const doc = panel?.ownerDocument;
    if (!assistant || !panel || !doc || panel.isConnected === false) return;
    let rec = mapRecords.get(assistant);
    if (!rec || !panel.contains(rec.root)) {
      if (rec) cleanupAnswerMap(assistant);
      for (const stale of panel.querySelectorAll('[data-chat-mechanism-map]')) stale.remove();
      rec = createAnswerMap(doc, assistant);
      rec.panel = panel;
      mapRecords.set(assistant, rec);
      const heading = panel.querySelector('summary');
      if (heading?.after) heading.after(rec.root);
      else panel.prepend(rec.root);
    }
    rec.summary = summary;
    rec.legacy = Boolean(options?.legacyUnobserved);
    syncSelectedNode(rec);
    const proj = rec.legacy ? null : summary?.mechanismProjection;
    for (const def of NODES) {
      const btn = rec.buttons.get(def.id);
      const info = summarizeNode(def.id, proj, rec.legacy);
      if (btn.dataset.state !== info.state) btn.dataset.state = info.state;
      const label = btn.querySelector('.chat-mechanism-node__state');
      if (label.textContent !== info.text) label.textContent = info.text;
    }
    ensureSummaryFlow(panel.querySelector('summary'), proj, rec.legacy);
    updateInspector(rec);
    if (rec.cubeSvg?.__awxTesseractParts) {
      try {
        const liveSignal = liveSignalFromSummary(summary);
        const assembly = resolveBlockAssembly(proj, liveSignal, doc);
        const stateToken = String(assistant?.dataset?.state ?? summary?.state ?? summary?.status ?? '').toLowerCase();
        const finalReady = !rec.legacy && (assembly?.final === true || assembly?.ready === true || summary?.final === true || summary?.ready === true
          || options?.restored === true || ['ready', 'final', 'complete', 'completed'].includes(stateToken));
        const model = buildVisualModel({
          projection: proj, assembly, liveSignal, context: 'final', finalReady,
          legacy: rec.legacy, view: null, seedParts: seedPartsFrom(assistant, null, summary, liveSignal)
        });
        syncAssemblyStage(rec.cubeSvg, model, doc);
        if (!rec.onMotionToggle && typeof panel.addEventListener === 'function') {
          rec.onMotionToggle = () => syncMotionPlayback(rec.cubeSvg, doc);
          panel.addEventListener('toggle', rec.onMotionToggle);
        }
      } catch {}
    }
  }

  function cleanupAnswerMap(assistant) {
    const win = assistant?.ownerDocument?.defaultView || (typeof window !== 'undefined' ? window : null);
    const frameId = pendingFrames.get(assistant);
    if (frameId != null && typeof win?.cancelAnimationFrame === 'function') win.cancelAnimationFrame(frameId);
    pendingFrames.delete(assistant);
    const rec = mapRecords.get(assistant);
    if (rec?.cubeSvg) {
      cancelOwnedMotions(rec.cubeSvg);
      unbindMotionLifecycle(rec.cubeSvg);
    }
    if (rec?.onMotionToggle) rec.panel.removeEventListener?.('toggle', rec.onMotionToggle);
    rec?.root?.remove?.();
    mapRecords.delete(assistant);
  }

  function syncAnswerMap(assistant, stageView, summary, options = {}) {
    sweepDisconnectedWaitRows();
    if (!assistant || !stageView?.panel) return;
    const win = stageView.panel.ownerDocument?.defaultView || (typeof window !== 'undefined' ? window : null);
    const hasExisting = Boolean(mapRecords.get(assistant)?.root && stageView.panel.contains(mapRecords.get(assistant).root));
    if (!hasExisting || typeof win?.requestAnimationFrame !== 'function') {
      applyAnswerMap(assistant, stageView, summary, options);
      return;
    }
    const prevId = pendingFrames.get(assistant);
    if (prevId != null && typeof win.cancelAnimationFrame === 'function') win.cancelAnimationFrame(prevId);
    const id = win.requestAnimationFrame(() => {
      pendingFrames.delete(assistant);
      applyAnswerMap(assistant, stageView, summary, options);
    });
    pendingFrames.set(assistant, id);
  }

  return Object.freeze({ syncWaitCube, cleanupWaitCube, ensureSummaryFlow, syncAnswerMap, cleanupAnswerMap, findVisibleProvenance });
});
