/* Pure projection layer for summary.mechanismProjection v1 (browser + Node CommonJS). */
((root, factory) => {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root && typeof root === 'object') root.AwxChatMechanismProjection = api;
})(typeof window !== 'undefined' ? window : globalThis, () => {
  'use strict';

  const MAX_COUNT = 1000000;
  const DELIVERY_STATES = new Set(['NOT_REQUESTED', 'NO_RAW_RESULTS', 'FILTERED_BEFORE_PROMPT', 'PROMOTED_WITHHELD_AT_RELEASE', 'DELIVERED_TO_ANSWER']);
  const CODEX_MODES = new Set(['live', 'cached', 'indexed', 'disabled', 'off']);
  const CODEX_CONTROLS = new Set(['auto', 'live', 'indexed', 'off', 'only']);
  const CODEX_REASONS = new Set(['VERIFIED_OK', 'CLIENT_CANCELLED', 'BUDGET_EXHAUSTED', 'PROVIDER_BUSY', 'PROVIDER_ERROR', 'AUTH_OR_QUOTA', 'POLICY_SKIPPED', 'NO_RELEVANT_EVIDENCE']);
  const LEGACY_REASONS = new Set(['VERIFIED_OK', 'CLIENT_CANCELLED', 'BUDGET_EXHAUSTED', 'PROVIDER_ERROR', 'AUTH_OR_QUOTA', 'POLICY_SKIPPED']);
  const SUBSYSTEM_STATES = new Set(['VERIFIED_OK', 'SKIPPED_BY_POLICY', 'EXECUTED_NO_EVIDENCE', 'EXECUTION_FAILED', 'AUTH_OR_QUOTA_LIMITED', 'RECOVERED_BY_FALLBACK', 'PARTIAL_WITH_RESIDUAL_FAILURE']);
  const SUBSYSTEM_KEYS = ['overallState', 'legacyWebState', 'codexWebState', 'vectorRagState', 'graphRagState', 'agentOrchState'];
  const CONTRIBUTING_LANES = new Set(['CODEX_WEB', 'LEGACY_WEB', 'VECTOR_RAG', 'GRAPH_RAG', 'LOCAL_DOCS', 'DIRECT_MODEL']);
  const FUSION_METHODS = { RRF: 'RRF', WEIGHTED_RRF: '가중 RRF', SOFTMAX: 'Softmax', FLATTEN_FALLBACK: '순서대로 합치기' };
  const ROUTES = {
    DIRECT_ANSWER: '직접 답변', LITE_RAG: '경량 RAG', WEB_SEARCH_RAG: '웹 검색 RAG',
    GRAPH_RAG: '그래프 RAG', HYBRID_AGENTIC_RAG: '복합 RAG'
  };
  const ROUTE_REASONS = {
    self_contained_task: '질문 안에서 해결 가능', explicit_cross_verification: '교차검증 요청',
    relation_requires_cross_check: '관계의 교차확인 필요', multi_hop_relation: '여러 단계의 관계 확인',
    time_sensitive_comparison: '시점에 민감한 비교', current_or_verified_fact: '최신 정보 또는 사실 확인',
    prior_entity_attribute: '이전 대상의 속성 확인', explicit_web_lookup: '웹 검색 요청',
    session_context: '대화 맥락으로 답변', external_comparison: '외부 대상 비교',
    bounded_factual_lookup: '범위를 좁힌 사실 확인', no_external_evidence_needed: '외부 근거 불필요',
    prior_web_evidence_reused: '이전 웹 근거 재사용',
    lite_evidence_insufficient: '경량 검색 근거 부족', web_evidence_insufficient: '웹 검색 근거 부족'
  };
  const PLAN_STATES = {
    declared: '계획됨', enabled: '활성화됨', delegated: '실행 위임됨', executed: '실행 관측',
    skipped_flag_off: '설정으로 생략', skipped_when_inactive: '조건 미충족으로 생략',
    skipped_dependency: '의존 단계로 생략', skipped_duplicate: '중복으로 생략',
    failed: '실패 관측', unavailable: '사용 불가'
  };
  const STAGE_NAMES = {
    'analyze.selfAsk': 'Self-Ask 검색', 'expand.queryBurst': '검색 질의 확장',
    'expand.extremeZ': 'ExtremeZ', 'narrow.overdrive.anchor': '앵커 좁히기',
    'retrieve.dynamicChain': '동적 검색', 'fuse.rrf.weighted': '가중 RRF',
    'rerank.biEncoder': 'Bi-Encoder', 'rerank.crossEncoder.onnx': 'Cross-Encoder',
    'diversity.dpp': 'DPP 다양성', 'prompt.build': '프롬프트 구성', 'answer.generate': '답변 생성'
  };
  const KG_REASONS = new Set([
    'disabled_by_request', 'excluded_by_plan', 'retriever_unavailable', 'pending',
    'legacy_default', 'enabled_by_request', 'early_stop', 'seeded_graph_authorized', 'fixed_chain_enabled'
  ]);
  const VOLATILITY = new Set(['STABLE_KNOWLEDGE', 'PERIODIC_UPDATE', 'VOLATILE_FACT']);
  const FRESHNESS = new Set([
    'NOT_APPLICABLE', 'BASELINE_GROUNDED', 'FRESH_VERIFIED',
    'CACHED_REUSED', 'CONFLICT_DETECTED', 'UNVERIFIED_RECENCY'
  ]);

  function observedCount(value, max = MAX_COUNT) {
    return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 && value <= max ? value : null;
  }

  function legacyCount(value, max = MAX_COUNT) {
    if (typeof value === 'string' && /^(0|[1-9][0-9]{0,6})$/.test(value)) value = Number(value);
    return observedCount(value, max);
  }

  function formatObservedCount(value) {
    const count = observedCount(value);
    return count === null ? '관측 정보 없음' : count.toLocaleString('ko-KR') + '건';
  }

  function hasOwn(obj, key) {
    return Boolean(obj && typeof obj === 'object' && Object.prototype.hasOwnProperty.call(obj, key));
  }

  function safeToken(val, re) {
    return typeof val === 'string' && re.test(val) ? val : null;
  }

  function normalizeCompression(before, after, unit, included) {
    const b = observedCount(before);
    const a = observedCount(after);
    if (b === null || a === null || a > b) return null;
    const pct = b > 0 && a < b ? Math.round(((b - a) / b) * 100) : null;
    const out = { before: b, after: a, unit, reductionPercent: pct };
    if (typeof included === 'boolean') out.included = included;
    return Object.freeze(out);
  }

  function projectCompression(prev, summary, fields) {
    const facts = fields?.executionTrace?.facts;
    const usage = fields?.contextUsage;
    let mem = prev?.memoryCompression ?? null;
    let doc = prev?.documentCompression ?? null;
    if (hasOwn(facts, 'prompt.memory.compressor.activated')) {
      mem = facts['prompt.memory.compressor.activated'] === true
        ? normalizeCompression(facts['prompt.memory.compressor.inputLen'],
            facts['prompt.memory.compressor.outputLen'], 'chars', facts['llm.call.memoryIncluded'])
        : null;
    } else if (hasOwn(usage, 'memoryCompressionActivated')) {
      const ok = usage.memoryCompressionActivated === true
        && usage.memoryCompressionReason !== 'exception_original_returned';
      mem = ok ? normalizeCompression(usage.memoryBeforeChars, usage.memoryAfterChars, 'chars', usage.memoryIncluded) : null;
    } else if (summary?.memoryCompression && mem === null) {
      mem = normalizeCompression(summary.memoryCompression.before, summary.memoryCompression.after, 'chars', summary.memoryCompression.included);
    }
    if (hasOwn(facts, 'rag.compress.applied')) {
      doc = facts['rag.compress.applied'] === true
        ? normalizeCompression(facts['rag.compress.beforeDocs'], facts['rag.compress.afterDocs'], 'docs')
        : null;
    } else if (summary?.documentCompression && doc === null) {
      doc = normalizeCompression(summary.documentCompression.before, summary.documentCompression.after, 'docs');
    }
    return { memoryCompression: mem, documentCompression: doc };
  }

  function projectRoute(prev, fields) {
    const facts = fields?.executionTrace?.facts;
    const stages = Array.isArray(fields?.planStages) ? fields.planStages : null;
    let routeId = prev?.route?.id || null;
    let reasonCode = prev?.route?.reasonCode || null;
    let escalated = prev?.route?.escalated ?? false;
    let escalationReason = prev?.route?.escalationReason || null;
    let volatilityClass = prev?.route?.volatilityClass || null;
    let freshnessState = prev?.route?.freshnessState || null;
    if (hasOwn(facts, 'rag.dynamic.route')) {
      routeId = Object.hasOwn(ROUTES, facts['rag.dynamic.route']) ? facts['rag.dynamic.route'] : null;
    } else if (!routeId && stages) {
      const d = stages.find((s) => Object.hasOwn(ROUTES, s?.dynamicRoute));
      if (d) {
        routeId = d.dynamicRoute;
        if (Object.hasOwn(ROUTE_REASONS, d.reason)) reasonCode = d.reason;
      }
    }
    if (hasOwn(facts, 'rag.dynamic.escalated')) escalated = facts['rag.dynamic.escalated'] === true;
    if (hasOwn(facts, 'rag.dynamic.escalationReason')) {
      const er = facts['rag.dynamic.escalationReason'];
      escalationReason = er && er !== 'none' && Object.hasOwn(ROUTE_REASONS, er) ? er : null;
    }
    if (hasOwn(facts, 'rag.dynamic.routeReason')) {
      const rr = facts['rag.dynamic.routeReason'];
      reasonCode = Object.hasOwn(ROUTE_REASONS, rr) ? rr : null;
    }
    if (hasOwn(facts, 'chat.search.volatilityClass')) {
      volatilityClass = VOLATILITY.has(facts['chat.search.volatilityClass']) ? facts['chat.search.volatilityClass'] : null;
    }
    if (hasOwn(facts, 'chat.search.freshnessState')) {
      freshnessState = FRESHNESS.has(facts['chat.search.freshnessState']) ? facts['chat.search.freshnessState'] : null;
    }
    if (!routeId) return null;
    const activeReason = (escalated && escalationReason) || reasonCode;
    return Object.freeze({
      id: routeId, label: ROUTES[routeId], reasonCode: activeReason || null,
      reasonLabel: activeReason ? (ROUTE_REASONS[activeReason] || activeReason) : null,
      escalated, escalationReason, volatilityClass, freshnessState
    });
  }

  function projectPlanStages(prev, fields) {
    if (!hasOwn(fields, 'planStages')) return prev?.planStages || [];
    if (!Array.isArray(fields.planStages)) return [];
    return Object.freeze(fields.planStages.slice(0, 32)
      .filter((r) => Object.hasOwn(STAGE_NAMES, r?.stage) && Object.hasOwn(PLAN_STATES, r?.status))
      .map((r) => Object.freeze({
        stage: r.stage, stageLabel: STAGE_NAMES[r.stage], status: r.status,
        statusLabel: PLAN_STATES[r.status], count: observedCount(r.count),
        durationMs: observedCount(r.durationMs, 3600000),
        reason: typeof r.reason === 'string' && r.reason.length <= 64 ? r.reason : null
      })));
  }

  function projectSubsystems(prev, fields) {
    const facts = fields?.executionTrace?.facts;
    const states = { ...(prev?.subsystems?.states || {}) };
    let lanes = prev?.subsystems?.contributingLanes || [];
    for (const k of SUBSYSTEM_KEYS) {
      const fk = 'chat.subsystem.' + k;
      if (hasOwn(facts, fk)) {
        if (SUBSYSTEM_STATES.has(facts[fk])) states[k] = facts[fk];
        else delete states[k];
      }
    }
    if (hasOwn(facts, 'rag.attribution.contributingLanes')) {
      const raw = facts['rag.attribution.contributingLanes'];
      const list = Array.isArray(raw) ? raw : (typeof raw === 'string' ? raw.split(',').map((s) => s.trim()) : []);
      lanes = Object.freeze(list.filter((x) => CONTRIBUTING_LANES.has(x)));
    }
    return Object.freeze({ states: Object.freeze(states), contributingLanes: lanes });
  }

  function normalizeSearchRow(row) {
    const provider = row?.provider;
    if (!['brave', 'naver'].includes(provider)) return null;
    const returned = observedCount(row.returnedCount);
    const kept = observedCount(row.afterFilterCount);
    const received = row.clientAttemptObserved === true && row.providerReceiptObserved === true;
    let outcome = ['OK', 'TRUE_ZERO', 'FILTER_ZERO', 'FAIL_SOFT', 'SKIPPED', 'CACHE_HIT', 'UNKNOWN']
      .includes(row.outcome) ? row.outcome : 'UNKNOWN';
    if (['OK', 'TRUE_ZERO', 'FILTER_ZERO'].includes(outcome) && !received) outcome = 'UNKNOWN';
    if (outcome === 'TRUE_ZERO' && returned !== 0) outcome = 'UNKNOWN';
    if (outcome === 'FILTER_ZERO' && !(returned > 0 && kept === 0)) outcome = 'UNKNOWN';
    if (outcome === 'OK' && returned === 0) {
      outcome = provider === 'brave' && row.failureReason === 'true_zero' && kept === 0 ? 'TRUE_ZERO' : 'UNKNOWN';
    }
    if (returned !== null && kept !== null && kept > returned) outcome = 'UNKNOWN';
    if (outcome === 'SKIPPED' && row.clientAttemptObserved === true) outcome = 'UNKNOWN';
    if (outcome === 'CACHE_HIT' && row.cacheHit !== true) outcome = 'UNKNOWN';
    const evidenceLevel = outcome === 'CACHE_HIT' ? 'cache_observed'
      : (received ? 'receipt_observed' : (row.clientAttemptObserved === true ? 'start_observed' : 'not_observed'));
    return Object.freeze({
      provider, outcome, evidenceLevel, returnedCount: returned, keptCount: kept,
      attemptId: safeToken(row.providerAttemptId, /^hash:[a-f0-9]{12}$/),
      countScope: typeof row.countScope === 'string' ? row.countScope : null
    });
  }

  function projectCodexWeb(prevCodex, facts) {
    const base = { ...(prevCodex || {
      mode: null, control: null, invoked: null, enabled: null, searchObserved: null,
      sourcesCount: null, afterFilterCount: null, contributedCount: null,
      deliveryState: null, reason: null, legacyReason: null, rescuedLegacy: null
    }) };
    if (hasOwn(facts, 'web.codex.mode')) base.mode = CODEX_MODES.has(facts['web.codex.mode']) ? facts['web.codex.mode'] : null;
    if (hasOwn(facts, 'web.codex.control')) base.control = CODEX_CONTROLS.has(facts['web.codex.control']) ? facts['web.codex.control'] : null;
    if (hasOwn(facts, 'web.codex.invoked')) base.invoked = typeof facts['web.codex.invoked'] === 'boolean' ? facts['web.codex.invoked'] : null;
    if (hasOwn(facts, 'web.codex.enabled')) base.enabled = typeof facts['web.codex.enabled'] === 'boolean' ? facts['web.codex.enabled'] : null;
    if (hasOwn(facts, 'web.codex.searchCallObserved')) {
      base.searchObserved = typeof facts['web.codex.searchCallObserved'] === 'boolean' ? facts['web.codex.searchCallObserved'] : null;
    }
    if (hasOwn(facts, 'web.codex.rescuedLegacyFailure')) {
      base.rescuedLegacy = typeof facts['web.codex.rescuedLegacyFailure'] === 'boolean' ? facts['web.codex.rescuedLegacyFailure'] : null;
    }
    if (hasOwn(facts, 'web.codex.sourcesCount')) base.sourcesCount = observedCount(facts['web.codex.sourcesCount']);
    if (hasOwn(facts, 'web.codex.afterFilterCount')) base.afterFilterCount = observedCount(facts['web.codex.afterFilterCount']);
    if (hasOwn(facts, 'web.codex.contributedCount')) base.contributedCount = observedCount(facts['web.codex.contributedCount']);
    if (hasOwn(facts, 'chat.evidence.deliveryState')) {
      base.deliveryState = DELIVERY_STATES.has(facts['chat.evidence.deliveryState']) ? facts['chat.evidence.deliveryState'] : null;
    }
    if (hasOwn(facts, 'chat.subsystem.codexReason')) {
      base.reason = CODEX_REASONS.has(facts['chat.subsystem.codexReason']) ? facts['chat.subsystem.codexReason'] : null;
    }
    if (hasOwn(facts, 'chat.subsystem.legacyReason')) {
      base.legacyReason = LEGACY_REASONS.has(facts['chat.subsystem.legacyReason']) ? facts['chat.subsystem.legacyReason'] : null;
    }
    return Object.freeze(base);
  }

  function projectWebLane(prev, fields, requested) {
    const facts = fields?.executionTrace?.facts;
    const codex = projectCodexWeb(prev?.lanes?.web?.codex, facts);
    const hasSearchPayload = hasOwn(fields, 'searchProviders') || hasOwn(fields?.executionTrace, 'searches');
    const rawList = fields?.searchProviders ?? fields?.executionTrace?.searches;
    const rows = hasSearchPayload
      ? (Array.isArray(rawList) ? rawList.slice(0, 32).map(normalizeSearchRow).filter(Boolean) : [])
      : (prev?.lanes?.web?.rows || []);
    const attemptIds = new Set(rows.filter((r) => r.attemptId && r.outcome !== 'CACHE_HIT').map((r) => r.attemptId));
    const isMultipleAttempts = attemptIds.size > 1 || rows.length > 1;
    let outcome = 'NOT_OBSERVED';
    let evidenceLevel = 'not_observed';
    if (requested === false) {
      outcome = 'DISABLED_BY_REQUEST';
    } else if (rows.some((r) => r.evidenceLevel === 'receipt_observed') || codex.searchObserved === true) {
      evidenceLevel = 'receipt_observed';
      outcome = isMultipleAttempts ? 'MULTIPLE_ATTEMPTS' : (rows[0]?.outcome || 'OK');
    } else if (rows.some((r) => r.evidenceLevel === 'cache_observed') || codex.mode === 'cached') {
      evidenceLevel = 'cache_observed';
      outcome = 'CACHE_HIT';
    } else if (rows.some((r) => r.evidenceLevel === 'start_observed') || codex.invoked === true) {
      evidenceLevel = 'start_observed';
      outcome = rows[0]?.outcome || 'UNKNOWN';
    } else if (rows.length > 0 || codex.mode || codex.deliveryState) {
      evidenceLevel = 'summary_only';
      outcome = rows[0]?.outcome || 'NOT_OBSERVED';
    }
    return Object.freeze({
      requested, outcome, evidenceLevel, isMultipleAttempts,
      rows: Object.freeze(rows), codex
    });
  }

  function validateVectorRow(row) {
    const idOk = typeof row?.executionId === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(row.executionId);
    let outcome = ['OK', 'ZERO', 'FILTER_ZERO', 'ERROR', 'NOT_RUN', 'UNKNOWN'].includes(row?.outcome) ? row.outcome : 'UNKNOWN';
    const att = observedCount(row?.storeAttempts), res = observedCount(row?.storeResponses);
    const raw = observedCount(row?.rawMatchCount), kept = observedCount(row?.keptCount);
    if (!idOk || row?.bindingVerified !== true || att === null || res === null || res > att
        || (['OK', 'ZERO', 'FILTER_ZERO'].includes(outcome) && (raw === null || kept === null || kept > raw || res === 0 || res !== att))
        || (outcome === 'OK' && kept <= 0) || (outcome === 'ZERO' && (raw !== 0 || kept !== 0))
        || (outcome === 'FILTER_ZERO' && (raw <= 0 || kept !== 0))
        || (outcome === 'NOT_RUN' && att !== 0) || (outcome === 'ERROR' && (att === 0 || res !== 0))) {
      outcome = 'UNKNOWN';
    }
    return { id: row?.executionId || '', outcome, raw, kept, sig: `${outcome}:${raw}:${kept}` };
  }

  function projectVectorLane(prev, fields, requested) {
    if (!hasOwn(fields, 'vectorRetrievals')) {
      const cur = prev?.lanes?.vector;
      return cur ? Object.freeze({ ...cur, requested }) : Object.freeze({
        requested, outcome: requested === false ? 'DISABLED_BY_REQUEST' : 'NOT_OBSERVED',
        evidenceLevel: 'not_observed', hasConflict: false, returnedCount: null, keptCount: null
      });
    }
    const list = Array.isArray(fields.vectorRetrievals) ? fields.vectorRetrievals.slice(0, 32) : [];
    const seen = new Map();
    let hasConflict = false;
    for (const raw of list) {
      const r = validateVectorRow(raw);
      if (r.outcome === 'UNKNOWN' || (seen.has(r.id) && seen.get(r.id).sig !== r.sig)) {
        hasConflict = true;
        seen.delete(r.id);
      } else {
        seen.set(r.id, r);
      }
    }
    const valid = [...seen.values()];
    const first = valid[0] || null;
    const outcome = requested === false ? 'DISABLED_BY_REQUEST'
      : (hasConflict ? 'UNKNOWN' : (first?.outcome || 'NOT_OBSERVED'));
    const evidenceLevel = ['OK', 'ZERO', 'FILTER_ZERO'].includes(outcome) ? 'receipt_observed'
      : (valid.length || hasConflict ? 'summary_only' : 'not_observed');
    return Object.freeze({
      requested, outcome, evidenceLevel, hasConflict,
      returnedCount: valid.length === 1 && !hasConflict ? first.raw : null,
      keptCount: valid.length === 1 && !hasConflict ? first.kept : null
    });
  }

  function projectGraphLane(prev, fields, subsystems, route) {
    const facts = fields?.executionTrace?.facts;
    const orders = Array.isArray(facts?.['retrieval.order.executions']) ? facts['retrieval.order.executions'] : [];
    const kgStartedByOrder = orders.some((o) => Array.isArray(o?.handlerStarts) && o.handlerStarts.includes('KG'));
    const kgActivated = hasOwn(facts, 'rag.dynamic.kgActivated')
      ? facts['rag.dynamic.kgActivated'] === true
      : prev?.lanes?.graph?.activated ?? false;
    const kgReason = hasOwn(facts, 'rag.dynamic.kgReason')
      ? (KG_REASONS.has(facts['rag.dynamic.kgReason']) ? facts['rag.dynamic.kgReason'] : null)
      : prev?.lanes?.graph?.reason || null;
    const graphState = subsystems.states.graphRagState || null;
    let evidenceLevel = 'not_observed';
    if (kgActivated || kgStartedByOrder) evidenceLevel = 'start_observed';
    else if (graphState) evidenceLevel = 'summary_only';
    else if (kgReason || route?.id === 'GRAPH_RAG' || route?.id === 'HYBRID_AGENTIC_RAG') evidenceLevel = 'planned';
    return Object.freeze({
      activated: kgActivated || kgStartedByOrder,
      reason: kgReason,
      subsystemState: graphState,
      evidenceLevel,
      returnedCount: null,
      keptCount: null
    });
  }

  function projectFusion(prev, fields) {
    if (!hasOwn(fields, 'retrievalFusion')) return prev?.fusion ?? null;
    const { method, nonemptyInputs, outputCount } = fields.retrievalFusion || {};
    const inputs = observedCount(nonemptyInputs);
    const out = observedCount(outputCount);
    if (!Object.hasOwn(FUSION_METHODS, method) || inputs === null || out === null || (inputs === 0 && out > 0)) {
      return null;
    }
    return Object.freeze({
      method, methodLabel: FUSION_METHODS[method], nonemptyInputs: inputs, outputCount: out
    });
  }

  function projectSources(prev, fields, options) {
    const facts = fields?.executionTrace?.facts;
    const promptCitable = hasOwn(facts, 'prompt.citableEvidenceCount')
      ? observedCount(facts['prompt.citableEvidenceCount'])
      : (hasOwn(fields, 'prompt.citableEvidenceCount') ? legacyCount(fields['prompt.citableEvidenceCount']) : prev?.sourceCounts?.promptCitable ?? null);
    const publicEvidence = hasOwn(facts, 'finalAnswer.publicEvidenceCount')
      ? observedCount(facts['finalAnswer.publicEvidenceCount'])
      : (hasOwn(fields, 'finalAnswer.publicEvidenceCount') ? legacyCount(fields['finalAnswer.publicEvidenceCount']) : prev?.sourceCounts?.publicEvidence ?? null);
    const srcRaw = facts?.finalContextCountSource ?? fields?.finalContextCountSource;
    const isEstimate = hasOwn(facts, 'finalContextCountSource') || hasOwn(fields, 'finalContextCountSource')
      ? srcRaw === 'web_vector_estimate'
      : prev?.sourceCounts?.isEstimate ?? false;
    const countSourceLabel = isEstimate ? '검색 결과 합계 추정' : null;
    const bodyCitations = hasOwn(options, 'bodyCitations')
      ? observedCount(options.bodyCitations)
      : prev?.sourceCounts?.bodyCitations ?? null;
    return Object.freeze({ promptCitable, publicEvidence, bodyCitations, isEstimate, countSourceLabel });
  }

  function projectTimings(prev, fields) {
    const stages = fields?.executionTrace?.stages;
    const facts = fields?.executionTrace?.facts;
    let firstBody = prev?.timings?.controllerFirstBodyMs ?? null;
    if (Array.isArray(stages)) {
      const row = stages.find((r) => r?.stage === 'stream_delivery' && r.step === 'controller_first_body' && r.component === 'ChatApiController' && r.status === 'ok');
      firstBody = observedCount(row?.durationMs, 3600000);
    }
    const serverElapsedMs = hasOwn(facts, 'serverElapsedMs')
      ? observedCount(facts.serverElapsedMs, 3600000)
      : prev?.timings?.serverElapsedMs ?? null;
    return Object.freeze({ controllerFirstBodyMs: firstBody, serverElapsedMs, providerTtftObserved: false });
  }

  function buildMechanismProjection(prev, summary, fields, options = {}) {
    const base = options?.rebind ? null : (prev || summary?.mechanismProjection || null);
    const route = projectRoute(base, fields);
    const planStages = projectPlanStages(base, fields);
    const subsystems = projectSubsystems(base, fields);
    const webReq = hasOwn(fields, 'webRequested') ? (typeof fields.webRequested === 'boolean' ? fields.webRequested : null) : base?.lanes?.web?.requested ?? null;
    const ragReq = hasOwn(fields, 'ragRequested') ? (typeof fields.ragRequested === 'boolean' ? fields.ragRequested : null) : base?.lanes?.vector?.requested ?? null;
    const lanes = Object.freeze({
      web: projectWebLane(base, fields, webReq),
      vector: projectVectorLane(base, fields, ragReq),
      graph: projectGraphLane(base, fields, subsystems, route)
    });
    const comp = projectCompression(base, summary, fields);
    const model = hasOwn(fields?.executionTrace?.facts, 'observedModel') || hasOwn(fields, 'observedModel')
      ? safeToken(fields?.executionTrace?.facts?.observedModel ?? fields?.observedModel, /^[A-Za-z0-9][A-Za-z0-9._/:+\-]{0,199}$/)
      : (base?.observedModel ?? summary?.observedModel ?? null);
    const provider = hasOwn(fields?.executionTrace?.facts, 'observedProvider') || hasOwn(fields, 'observedProvider')
      ? safeToken(fields?.executionTrace?.facts?.observedProvider ?? fields?.observedProvider, /^[A-Za-z0-9_.:-]{1,80}$/)
      : (base?.observedProvider ?? summary?.observedProvider ?? null);
    return Object.freeze({
      version: 1, route, planStages, subsystems, lanes,
      fusion: projectFusion(base, fields),
      memoryCompression: comp.memoryCompression,
      documentCompression: comp.documentCompression,
      sourceCounts: projectSources(base, fields, options),
      timings: projectTimings(base, fields),
      observedModel: model,
      observedProvider: provider,
      evidenceDelivered: lanes.web.codex.deliveryState === 'DELIVERED_TO_ANSWER',
      answerCompleted: false,
      recoveryObserved: false,
      accuracyPercent: null
    });
  }

  return Object.freeze({
    observedCount, formatObservedCount, buildMechanismProjection,
    LABELS: Object.freeze({ ROUTES, ROUTE_REASONS, PLAN_STATES, STAGE_NAMES, FUSION_METHODS })
  });
});
