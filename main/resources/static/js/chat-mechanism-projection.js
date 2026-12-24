/* Pure projection layer for summary.mechanismProjection v1 (browser + Node CommonJS). */
((root, factory) => {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root && typeof root === 'object') root.AwxChatMechanismProjection = api;
})(typeof window !== 'undefined' ? window : globalThis, () => {
  'use strict';

  const MAX_COUNT = 1000000;
  const DELIVERY_STATES = new Set(['NOT_REQUESTED', 'NOT_OBSERVED', 'NO_RAW_RESULTS', 'FILTERED_BEFORE_PROMPT', 'PROMPT_CONTEXT_WITHOUT_PROMOTION', 'PROMOTED_WITHHELD_AT_RELEASE', 'DELIVERED_TO_ANSWER']);
  const CODEX_MODES = new Set(['live', 'cached', 'indexed', 'disabled', 'off']);
  const CODEX_CONTROLS = new Set(['auto', 'live', 'indexed', 'off', 'only']);
  const CODEX_REASONS = new Set(['VERIFIED_OK', 'CLIENT_CANCELLED', 'BUDGET_EXHAUSTED', 'PROVIDER_BUSY', 'PROVIDER_ERROR', 'AUTH_OR_QUOTA', 'POLICY_SKIPPED', 'NO_RELEVANT_EVIDENCE']);
  const LEGACY_REASONS = new Set(['VERIFIED_OK', 'CLIENT_CANCELLED', 'BUDGET_EXHAUSTED', 'PROVIDER_ERROR',
    'AUTH_OR_QUOTA', 'POLICY_SKIPPED', 'TIMEOUT_OR_BUDGET']);
  const SUBSYSTEM_STATES = new Set(['VERIFIED_OK', 'SKIPPED_BY_POLICY', 'EXECUTED_NO_EVIDENCE', 'EXECUTION_FAILED', 'AUTH_OR_QUOTA_LIMITED', 'RECOVERED_BY_FALLBACK', 'PARTIAL_WITH_RESIDUAL_FAILURE', 'BUDGET_EXHAUSTED', 'PROVIDER_BUSY']);
  const SUBSYSTEM_KEYS = ['overallState', 'legacyWebState', 'codexWebState', 'vectorRagState', 'graphRagState', 'agentOrchState'];
  const CONTRIBUTING_LANES = new Set(['CODEX_WEB', 'LEGACY_WEB', 'OPENAI_WEB', 'VECTOR_RAG', 'GRAPH_RAG', 'LOCAL_DOCS', 'DIRECT_MODEL']);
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
  const TIME_BUDGET_DECISIONS = new Set([
    'CONTINUE', 'DEEPEN', 'REDUCE', 'PIVOT', 'COMPACT', 'HANDOFF', 'RETURN_PARTIAL', 'STOP'
  ]);
  const TIME_BUDGET_CAUSES = new Set([
    'NONE', 'PARENT_BUDGET_EXHAUSTED', 'STAGE_TIMEOUT', 'PROVIDER_RATE_LIMIT_429',
    'AUTH_OR_FORBIDDEN', 'LOCAL_WAIT_EXPIRED', 'DIMINISHING_MARGINAL_UTILITY',
    'CONTEXT_POLLUTION', 'USER_CANCELLED', 'LATE_AFTER_DEADLINE'
  ]);
  const TIME_BUDGET_NOTICES = Object.freeze({
    EVIDENCE_READY: '답변에 필요한 근거를 확보했습니다.',
    CHECKING_MORE_EVIDENCE: '추가 근거를 확인하고 있습니다.',
    PIVOTED_EFFICIENT_ROUTE: '더 효율적인 탐색 경로로 전환했습니다.',
    LOW_MARGINAL_GAIN_ANSWER: '추가 검색의 효과가 낮아 확보한 근거로 답변합니다.',
    BUDGET_REACHED_PARTIAL: '시간 예산에 도달하여 확인된 범위에서 답변합니다.'
  });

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
        reason: safeToken(r.reason, /^[A-Za-z0-9_.:-]{1,64}$/)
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
      lanes = Object.freeze([...new Set(list.filter((x) => CONTRIBUTING_LANES.has(x)))]);
    }
    return Object.freeze({ states: Object.freeze(states), contributingLanes: lanes });
  }

  const SEARCH_PROVIDERS = Object.freeze({ naver: 'Naver', brave: 'Brave', serpapi: 'SerpApi', tavily: 'Tavily', exa: 'Exa' });
  const SEARCH_RECEIPT_KINDS = new Set(['provider_wire', 'provider_filter', 'provider_cache',
    'provider_adapter_attempt', 'provider_adapter', 'search_receipt']);
  const SEARCH_COMPLETED = new Set(['OK', 'TRUE_ZERO', 'FILTER_ZERO']);

  function isProviderSearchRow(row) {
    return typeof row?.provider === 'string' && Object.hasOwn(SEARCH_PROVIDERS, row.provider)
      && (!row.receiptKind || SEARCH_RECEIPT_KINDS.has(row.receiptKind));
  }

  function normalizeSearchRow(row) {
    const provider = row?.provider;
    const returned = observedCount(row.returnedCount ?? row.rawSize);
    let kept = observedCount(row.afterFilterCount);
    const attempted = row.clientAttemptObserved === true;
    const received = attempted && row.providerReceiptObserved === true && row.receiptBinding !== 'unknown';
    const failure = row.failureReason ?? row.failureClass;
    const http = observedCount(row.httpStatus, 599);
    const raw = row.outcome ?? row.failureClass;
    let outcome = SEARCH_COMPLETED.has(raw) || ['FAIL_SOFT', 'SKIPPED', 'CACHE_HIT'].includes(raw) ? raw : 'UNKNOWN';
    if (raw === 'NONE') outcome = 'OK';
    if (raw === 'EMPTY' && ['provider_empty', 'provider-empty', 'true_zero'].includes(failure)) outcome = 'TRUE_ZERO';
    if (raw === 'EMPTY' && failure === 'after-filter-starvation') outcome = 'FILTER_ZERO';
    if (row.cacheHit === true && !attempted && row.providerReceiptObserved !== true) outcome = 'CACHE_HIT';
    if (outcome === 'OK' && returned === 0 && failure === 'true_zero') outcome = 'TRUE_ZERO';
    if (outcome === 'OK' && returned > 0 && kept === 0) outcome = 'FILTER_ZERO';
    if (outcome === 'TRUE_ZERO' && returned === 0 && kept === null) kept = 0;
    if (SEARCH_COMPLETED.has(outcome) && (!received || http >= 400)) outcome = 'UNKNOWN';
    if (outcome === 'TRUE_ZERO' && returned !== 0) outcome = 'UNKNOWN';
    if (outcome === 'FILTER_ZERO' && !(returned > 0 && kept === 0)) outcome = 'UNKNOWN';
    if (outcome === 'OK' && returned === 0) outcome = 'UNKNOWN';
    if (returned !== null && kept !== null && kept > returned) outcome = 'UNKNOWN';
    if (outcome === 'SKIPPED' && (attempted || row.providerReceiptObserved === true)) outcome = 'UNKNOWN';
    if (outcome === 'CACHE_HIT' && (row.cacheHit !== true || (!attempted && row.providerReceiptObserved === true))) outcome = 'UNKNOWN';
    const reason = row.receiptBinding === 'unknown' ? 'unverified'
      : http === 429 || ['RATE_LIMIT', 'RATE_LIMIT_LOCAL'].includes(failure ?? raw) ? 'rate_limit'
      : [401, 403].includes(http) || failure === 'AUTH_OR_CONFIG' ? 'authorization'
      : http >= 500 || failure === 'PROVIDER_ERROR' ? 'provider_error'
      : failure === 'CLIENT_CANCELLED' ? 'cancelled'
      : failure === 'BREAKER_OR_COOLDOWN' ? 'cooldown'
      : failure === 'TIMEOUT_OR_BUDGET' ? 'time_budget'
      : ['TIMEOUT', 'timeout'].includes(failure ?? raw) ? 'timeout'
      : attempted && row.providerReceiptObserved === false ? 'no_receipt' : null;
    if (reason && !['SKIPPED', 'CACHE_HIT'].includes(outcome) && reason !== 'no_receipt') {
      outcome = reason === 'unverified' ? 'UNKNOWN' : 'FAIL_SOFT';
    }
    const evidenceLevel = outcome === 'CACHE_HIT' ? 'cache_observed'
      : (received ? 'receipt_observed' : (attempted ? 'start_observed' : 'not_observed'));
    return Object.freeze({
      provider, outcome, reason, evidenceLevel, returnedCount: returned, keptCount: kept,
      httpStatus: reason !== 'unverified' && http >= 100 ? http : null,
      queryHash: reason === 'unverified' || row.queryHash === 'hash:017ad73325fc'
        ? null : safeToken(row.queryHash, /^hash:[a-f0-9]{12}$/),
      latencyMs: reason === 'unverified' ? null : observedCount(row.latencyMs),
      cachedCount: outcome === 'CACHE_HIT' ? (observedCount(row.resultCount) ?? returned ?? kept) : null,
      attemptId: safeToken(row.providerAttemptId, /^hash:[a-f0-9]{12}$/),
      countScope: safeToken(row.countScope, /^[A-Za-z0-9_.:-]{1,64}$/)
    });
  }

  function projectSearchRows(list) {
    const attempts = new Map();
    const rows = [];
    for (const raw of list.slice(0, 32).filter(isProviderSearchRow)) {
      const row = normalizeSearchRow(raw);
      const key = row.attemptId && row.provider + ':' + row.attemptId;
      if (!key || !attempts.has(key)) {
        if (key) attempts.set(key, rows.length);
        rows.push(row);
        continue;
      }
      const index = attempts.get(key);
      const previous = rows[index];
      if (previous.outcome === row.outcome && previous.evidenceLevel === row.evidenceLevel
          && previous.reason === row.reason
          && (!previous.queryHash || !row.queryHash || previous.queryHash === row.queryHash)
          && (previous.httpStatus === row.httpStatus || previous.httpStatus === null || row.httpStatus === null)
          && (previous.returnedCount === row.returnedCount || previous.returnedCount === null || row.returnedCount === null)
          && (previous.keptCount === row.keptCount || previous.keptCount === null || row.keptCount === null)
          && (previous.cachedCount === row.cachedCount || previous.cachedCount === null || row.cachedCount === null)) {
        rows[index] = Object.freeze({ ...previous, httpStatus: previous.httpStatus ?? row.httpStatus,
          queryHash: previous.queryHash ?? row.queryHash, latencyMs: previous.latencyMs ?? row.latencyMs,
          returnedCount: previous.returnedCount ?? row.returnedCount,
          keptCount: previous.keptCount ?? row.keptCount, cachedCount: previous.cachedCount ?? row.cachedCount });
      } else {
        rows[index] = Object.freeze({ ...previous, outcome: 'UNKNOWN', reason: 'conflict',
          evidenceLevel: 'summary_only', httpStatus: null, queryHash: null, latencyMs: null,
          returnedCount: null, keptCount: null, cachedCount: null });
      }
    }
    return Object.freeze(rows);
  }

  function describeSearchRow(row, provisional = false) {
    const failureLabels = { rate_limit: '요청 제한', authorization: '인증·설정 문제', timeout: '시간 초과',
      provider_error: '제공자 오류', cancelled: '검색 취소', cooldown: '제공자 대기', time_budget: '시간·예산 초과',
      conflict: '검색 기록 충돌', unverified: '검색 기록 연결 확인 불가' };
    const labels = { OK: '검색 완료', TRUE_ZERO: '검색 결과 0건', FILTER_ZERO: '검색 필터 후 0건',
      CACHE_HIT: '검색 캐시 사용', SKIPPED: '검색 미실행', FAIL_SOFT: '검색 오류', UNKNOWN: '검색 결과 확인 불가' };
    const pending = provisional && row.outcome === 'UNKNOWN' && row.evidenceLevel === 'start_observed';
    const label = failureLabels[row.reason] || (pending ? '검색 진행 중'
      : row.reason === 'no_receipt' ? '검색 응답 미수신' : labels[row.outcome]);
    const parts = [label];
    if (row.outcome === 'CACHE_HIT' && row.cachedCount !== null) {
      parts.push('캐시 결과 ' + formatObservedCount(row.cachedCount));
    } else if (SEARCH_COMPLETED.has(row.outcome)) {
      if (row.returnedCount !== null) parts.push('반환 ' + formatObservedCount(row.returnedCount));
      if (row.keptCount !== null) parts.push('필터 후 ' + formatObservedCount(row.keptCount));
    }
    if (row.queryHash) parts.push('질의 ' + row.queryHash);
    if (row.latencyMs != null) parts.push(row.latencyMs + ' ms');
    return { provider: SEARCH_PROVIDERS[row.provider], text: parts.join(' · ') };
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

  function searchObservationNote(prior, fields, rows, requested) {
    const trace = fields?.executionTrace;
    const omitted = observedCount(trace?.facts?.['search.receipts.omittedCount']);
    const compacted = trace?.facts?.['search.receipts.compacted'] === true;
    if (omitted) return '저장 한도로 검색 기록 ' + omitted + '건 생략';
    if (compacted) return '저장 한도로 검색 기록 축약';
    if (!Array.isArray(trace?.searches)) {
      if (prior?.authoritative) return prior.observationNote;
      if (rows.length) return '잠정 관측 · 최종 검색 기록 미확인';
    } else if (!rows.length) {
      const count = prior?.rows?.length || (Array.isArray(fields.searchProviders)
        ? projectSearchRows(fields.searchProviders).length : 0);
      if (count) return '최종 제공자 기록 없음 · 앞선 ' + (prior?.authoritative ? '' : '잠정 ') + '관측 ' + count + '건';
      if (prior?.authoritative && prior.observationNote) return prior.observationNote;
    }
    if (rows.length || !trace || requested === false) return null;
    if (trace.facts?.['chat.subsystem.legacyWebState'] === 'SKIPPED_BY_POLICY') return '기존 웹 검색은 정책에 따라 생략';
    return requested === true ? '제공자 응답 기록 미관측' : null;
  }

  function projectWebLane(prev, fields, requested) {
    const facts = fields?.executionTrace?.facts;
    const codex = projectCodexWeb(prev?.lanes?.web?.codex, facts);
    const prior = prev?.lanes?.web;
    const finalRows = fields?.executionTrace?.searches;
    const authoritative = Array.isArray(finalRows) || prior?.authoritative === true;
    const rows = Array.isArray(finalRows) ? projectSearchRows(finalRows)
      : !authoritative && Array.isArray(fields?.searchProviders) ? projectSearchRows(fields.searchProviders)
      : (prior?.rows || []);
    const isMultipleAttempts = rows.filter(row => !['SKIPPED', 'CACHE_HIT'].includes(row.outcome)).length > 1;
    const completed = rows.find(row => SEARCH_COMPLETED.has(row.outcome));
    let outcome = 'NOT_OBSERVED';
    let evidenceLevel = 'not_observed';
    if (requested === false) {
      outcome = 'DISABLED_BY_REQUEST';
    } else if (completed || codex.searchObserved === true) {
      evidenceLevel = 'receipt_observed';
      outcome = isMultipleAttempts ? 'MULTIPLE_ATTEMPTS' : (completed?.outcome || 'OK');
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
      requested, outcome, evidenceLevel, isMultipleAttempts, authoritative,
      observationNote: searchObservationNote(prior, fields, rows, requested),
      rows: Object.freeze(rows), codex
    });
  }

  function validateVectorRow(row) {
    const idOk = typeof row?.executionId === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(row.executionId);
    if (!idOk) return { issue: 'MISSING_EXECUTION_ID' };
    if (row.bindingVerified !== true) return { issue: 'UNVERIFIED_BINDING' };
    const outcome = row.outcome;
    const att = observedCount(row?.storeAttempts), res = observedCount(row?.storeResponses);
    const raw = observedCount(row?.rawMatchCount), kept = observedCount(row?.keptCount);
    const completed = ['OK', 'ZERO', 'FILTER_ZERO'].includes(outcome);
    if (row.storeAttempts == null || row.storeResponses == null
        || (completed && (row.rawMatchCount == null || row.keptCount == null))) {
      return { issue: 'MISSING_COUNTS' };
    }
    if (att === null || res === null || (completed && (raw === null || kept === null))) {
      return { issue: 'INVALID_RECEIPT' };
    }
    if (outcome === 'UNKNOWN') {
      if (res > att || row.rawMatchCount != null || row.keptCount != null) return { issue: 'INVALID_RECEIPT' };
      return { id: row.executionId, outcome, raw: null, kept: null, att, res, sig: `UNKNOWN:${att}:${res}` };
    }
    if ((!completed && !['ERROR', 'NOT_RUN'].includes(outcome)) || res > att
        || (completed && (kept > raw || res === 0 || res !== att))
        || (outcome === 'OK' && kept <= 0) || (outcome === 'ZERO' && (raw !== 0 || kept !== 0))
        || (outcome === 'FILTER_ZERO' && (raw <= 0 || kept !== 0))
        || (outcome === 'NOT_RUN' && att !== 0) || (outcome === 'ERROR' && (att === 0 || res !== 0))) {
      return { issue: 'INVALID_RECEIPT' };
    }
    return { id: row.executionId, outcome, raw, kept, sig: `${outcome}:${att}:${res}:${raw}:${kept}` };
  }

  function projectVectorLane(prev, fields, requested, restored) {
    if (!hasOwn(fields, 'vectorRetrievals')) {
      if (restored && hasOwn(fields, 'executionTrace')) {
        // History contains only request-bound numeric pairs. Never borrow a prior live lane.
        const saved = fields?.executionTrace?.facts?.['vector.store.operations.v1'];
        const usable = requested !== false && Array.isArray(saved) && saved.length > 0 && saved.length <= 32
          && saved.every(row => observedCount(row?.attempts) !== null && observedCount(row?.responses) !== null
            && row.responses > 0 && row.responses <= row.attempts && row.attempts <= 1000000);
        const single = usable && saved.length === 1 ? saved[0] : null;
        return Object.freeze({
          requested, outcome: requested === false ? 'DISABLED_BY_REQUEST' : usable ? 'UNKNOWN' : 'NOT_OBSERVED',
          evidenceLevel: usable ? 'summary_only' : 'not_observed', hasConflict: false,
          receiptIssues: Object.freeze(usable ? ['UNKNOWN_OUTCOME'] : []), historyWithoutCounts: !usable,
          storeAttempts: single?.attempts ?? null, storeResponses: single?.responses ?? null,
          storeOperations: usable && !single ? Object.freeze(saved.map(({ attempts, responses }) =>
            Object.freeze({ attempts, responses }))) : undefined,
          returnedCount: null, keptCount: null
        });
      }
      const cur = prev?.lanes?.vector;
      return cur ? Object.freeze({ ...cur, requested }) : Object.freeze({
        requested, outcome: requested === false ? 'DISABLED_BY_REQUEST' : 'NOT_OBSERVED',
        evidenceLevel: 'not_observed', hasConflict: false, receiptIssues: Object.freeze([]), returnedCount: null, keptCount: null
      });
    }
    const list = Array.isArray(fields.vectorRetrievals) ? fields.vectorRetrievals.slice(0, 32) : [];
    const seen = new Map();
    const conflicts = new Set();
    const issues = new Set();
    for (const raw of list) {
      const r = validateVectorRow(raw);
      if (r.issue) {
        issues.add(r.issue);
        continue;
      }
      if (r.outcome === 'UNKNOWN') issues.add('UNKNOWN_OUTCOME');
      if (conflicts.has(r.id)) continue;
      if (seen.has(r.id) && seen.get(r.id).sig !== r.sig) {
        conflicts.add(r.id);
        seen.delete(r.id);
      } else {
        seen.set(r.id, r);
      }
    }
    const valid = [...seen.values()];
    const first = valid[0] || null;
    const hasConflict = conflicts.size > 0;
    const verifiedIO = requested !== false && !hasConflict && issues.size === 1 && issues.has('UNKNOWN_OUTCOME')
      && valid.length > 0 && valid.every(r => r.outcome === 'UNKNOWN' && r.res > 0);
    const partial = verifiedIO && valid.length === 1;
    const outcome = requested === false ? 'DISABLED_BY_REQUEST'
      : (hasConflict ? 'UNKNOWN' : (first?.outcome || (issues.size ? 'UNKNOWN' : 'NOT_OBSERVED')));
    const evidenceLevel = ['OK', 'ZERO', 'FILTER_ZERO'].includes(outcome) ? 'receipt_observed'
      : (list.length ? 'summary_only' : 'not_observed');
    return Object.freeze({
      requested, outcome, evidenceLevel, hasConflict, receiptIssues: Object.freeze([...issues]),
      storeOperations: verifiedIO && valid.length > 1 ? Object.freeze(valid.map(r =>
        Object.freeze({ attempts: r.att, responses: r.res }))) : null,
      storeAttempts: partial ? first.att : null, storeResponses: partial ? first.res : null,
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

  const BLOCK_ASSEMBLY_STATE_LIST = Object.freeze([
    'unseen', 'active', 'docked', 'graph_linked', 'compressed', 'reranked',
    'detached_failed', 'fallback_active', 'skipped', 'assembled'
  ]);
  const BLOCK_ASSEMBLY_STATES = new Set(BLOCK_ASSEMBLY_STATE_LIST);
  const BLOCK_ASSEMBLY_NODES = Object.freeze([
    { id: 'plan', label: 'Plan / Route', order: 0 },
    { id: 'web', label: 'Web Search', order: 1 },
    { id: 'vector', label: 'Vector RAG', order: 2 },
    { id: 'graph', label: 'Graph RAG', order: 3 },
    { id: 'fusion', label: 'Fusion / Rerank', order: 4 },
    { id: 'compression', label: 'Compression', order: 5 },
    { id: 'answer', label: 'Answer Assembly', order: 6 },
    { id: 'sources', label: 'Source Docking', order: 7 }
  ].map((row) => Object.freeze(row)));
  const LIVE_FINAL_STATUSES = new Set(['final', 'ready', 'complete', 'completed']);
  const LIVE_ACTIVE_STATUSES = new Set(['running', 'active', 'started', 'in_progress', 'streaming']);
  const LIVE_SUCCESS_STATUSES = new Set(['done', 'complete', 'completed', 'ok']);
  const LIVE_FAILED_STATUSES = new Set(['warn', 'warning', 'error', 'failed', 'failure', 'timeout', 'cancelled', 'canceled']);
  const LIVE_SKIPPED_STATUSES = new Set(['skipped', 'skipped_by_policy', 'disabled', 'off']);
  const LIVE_STATUS_KEYS = Object.freeze(['status', 'streamStatus', 'state', 'type']);
  const LIVE_BLOCK_KEYS = Object.freeze(['transformerBlocks', 'blocks']);
  const LIVE_SIGNAL_KEYS = Object.freeze([...LIVE_STATUS_KEYS, 'ready', 'final', 'isFinal', ...LIVE_BLOCK_KEYS]);

  function assemblyToken(value) {
    return safeToken(value, /^[A-Za-z0-9_.:-]{1,80}$/);
  }

  function assemblyLabel(value, fallback) {
    if (typeof value !== 'string') return fallback;
    const trimmed = value.trim();
    return /^[A-Za-z0-9][A-Za-z0-9 _/.()+\-]{0,79}$/.test(trimmed) ? trimmed : fallback;
  }

  function assemblyEvidence(items) {
    return Object.freeze([...new Set((Array.isArray(items) ? items : [])
      .filter((item) => typeof item === 'string' && /^[A-Za-z0-9_.:-]{1,80}$/.test(item)))]);
  }

  function assemblyDescriptor(def, state, evidence, extra = {}) {
    const safeState = BLOCK_ASSEMBLY_STATES.has(state) ? state : 'unseen';
    return Object.freeze({
      id: def.id, label: def.label, order: def.order, state: safeState,
      observed: safeState !== 'unseen', evidence: assemblyEvidence(evidence), ...extra
    });
  }

  function firstAssemblyToken(...values) {
    for (const value of values) {
      const signal = assemblyToken(value);
      if (signal) return signal;
    }
    return null;
  }

  function liveStatusToken(liveSignal) {
    const meta = liveSignal?.meta;
    const signal = firstAssemblyToken(liveSignal?.status, liveSignal?.streamStatus, liveSignal?.state, meta?.status, meta?.streamStatus, meta?.state, liveSignal?.type, meta?.type);
    return signal ? signal.toLowerCase() : null;
  }

  function finalSignalObserved(liveSignal) {
    if (!liveSignal || typeof liveSignal !== 'object') return false;
    if (liveSignal.ready === true || liveSignal.final === true || liveSignal.isFinal === true) return true;
    return LIVE_FINAL_STATUSES.has(liveStatusToken(liveSignal));
  }

  function assemblySubsystemStates(projection) {
    const raw = projection?.subsystems?.states;
    const out = {};
    for (const key of SUBSYSTEM_KEYS) {
      if (SUBSYSTEM_STATES.has(raw?.[key])) out[key] = raw[key];
    }
    return out;
  }

  function subsystemFailed(state) {
    return state === 'EXECUTION_FAILED' || state === 'PARTIAL_WITH_RESIDUAL_FAILURE';
  }

  function subsystemFallback(state) {
    return state === 'RECOVERED_BY_FALLBACK';
  }

  function subsystemSkipped(state) {
    return state === 'SKIPPED_BY_POLICY';
  }

  function assemblyPlanStageRows(projection) {
    const rows = projection?.planStages;
    return Array.isArray(rows)
      ? rows.filter((row) => typeof row?.stage === 'string' && typeof row?.status === 'string'
        && Object.hasOwn(STAGE_NAMES, row.stage) && Object.hasOwn(PLAN_STATES, row.status))
      : [];
  }

  function stageVerdict(stages, prefixes) {
    const rows = stages.filter((row) => prefixes.some((prefix) => row.stage === prefix || row.stage.startsWith(prefix)));
    if (rows.some((row) => row.status === 'failed')) return 'failed';
    if (rows.some((row) => row.status === 'executed')) return 'executed';
    if (rows.some((row) => row.status === 'unavailable' || row.status.startsWith('skipped_'))) return 'skipped';
    return null;
  }

  function liveBlockState(id, status, reason, projection) {
    if (id === 'route' && reason === 'route_unobserved' && (status === 'warn' || status === 'warning')) return 'unseen';
    const subsystemStates = Object.values(assemblySubsystemStates(projection));
    const fallbackObserved = subsystemStates.some(subsystemFallback) || projection?.lanes?.web?.codex?.rescuedLegacy === true;
    const failureObserved = subsystemStates.some(subsystemFailed);
    if (LIVE_SKIPPED_STATUSES.has(status)) return 'skipped';
    if (LIVE_FAILED_STATUSES.has(status)) return 'detached_failed';
    if ((id === 'recover' || id === 'recovery' || id === 'gateway') && fallbackObserved) return 'fallback_active';
    if ((id === 'recover' || id === 'recovery') && failureObserved) return 'detached_failed';
    if (id === 'recover' || id === 'recovery') {
      return LIVE_ACTIVE_STATUSES.has(status) && !LIVE_SUCCESS_STATUSES.has(status) ? 'active' : 'unseen';
    }
    if (LIVE_ACTIVE_STATUSES.has(status) || LIVE_SUCCESS_STATUSES.has(status)) return 'active';
    return 'unseen';
  }

  function normalizeLiveTransformerBlocks(liveSignal, projection) {
    const rawList = Array.isArray(liveSignal?.transformerBlocks)
      ? liveSignal.transformerBlocks
      : (Array.isArray(liveSignal?.blocks) ? liveSignal.blocks : []);
    const out = [];
    const seen = new Set();
    for (const row of rawList.slice(0, 32)) {
      const id = assemblyToken(row?.id ?? row?.name ?? row?.type);
      if (!id || seen.has(id)) continue;
      seen.add(id);
      const statusToken = assemblyToken(row?.status ?? row?.state);
      const status = statusToken ? statusToken.toLowerCase() : null;
      const reason = safeToken(row?.reason, /^[A-Za-z0-9_.:-]{1,64}$/);
      const state = liveBlockState(id, status, reason, projection);
      const order = observedCount(row?.order, 1024);
      const tookMs = observedCount(row?.tookMs, 3600000);
      const evidence = ['live.transformerBlocks'];
      if (state === 'fallback_active') evidence.push('subsystem.RECOVERED_BY_FALLBACK');
      if (state === 'detached_failed' && !LIVE_FAILED_STATUSES.has(status)) evidence.push('subsystem.failure');
      out.push(Object.freeze({
        id,
        label: assemblyLabel(row?.label, id),
        phase: assemblyToken(row?.phase),
        order: order === null ? out.length : order,
        status,
        state,
        observed: state !== 'unseen',
        reason,
        tookMs,
        evidence: assemblyEvidence(evidence)
      }));
    }
    return Object.freeze(out);
  }

  function liveAssemblyState(liveBlocks, ids) {
    const rows = liveBlocks.filter((row) => ids.includes(row.id) && row.state !== 'unseen');
    if (rows.some((row) => row.state === 'detached_failed')) return 'detached_failed';
    if (rows.some((row) => row.state === 'fallback_active')) return 'fallback_active';
    if (rows.some((row) => row.state === 'active')) return 'active';
    if (rows.length > 0 && rows.every((row) => row.state === 'skipped')) return 'skipped';
    return null;
  }

  function compressionObserved(value) {
    const before = observedCount(value?.before);
    const after = observedCount(value?.after);
    return before !== null && after !== null && after < before;
  }

  function fusionSignalObserved(value) {
    const inputs = observedCount(value?.nonemptyInputs);
    const output = observedCount(value?.outputCount);
    return inputs !== null && output !== null && !(inputs === 0 && output > 0);
  }

  function canonicalAssemblyBlocks(projection, liveBlocks, finalReady) {
    const states = assemblySubsystemStates(projection);
    const subsystemValues = Object.values(states);
    const stages = assemblyPlanStageRows(projection);
    const web = projection?.lanes?.web;
    const vector = projection?.lanes?.vector;
    const graph = projection?.lanes?.graph;
    const codex = web?.codex || {};
    const rows = Array.isArray(web?.rows) ? web.rows.filter((row) => ['brave', 'naver'].includes(row?.provider)) : [];
    const livePlan = liveAssemblyState(liveBlocks, ['plan', 'route']);
    const liveFusion = liveAssemblyState(liveBlocks, ['rerank', 'compose']);
    const liveAnswer = liveAssemblyState(liveBlocks, ['model', 'gateway', 'harmony', 'cfvm', 'recover', 'recovery']);
    const anyFallback = subsystemValues.some(subsystemFallback) || codex.rescuedLegacy === true;
    return Object.freeze(BLOCK_ASSEMBLY_NODES.map((def) => {
      let state = 'unseen';
      const evidence = [];
      if (def.id === 'plan') {
        const verdict = stageVerdict(stages, ['analyze.', 'expand.', 'narrow.', 'retrieve.']);
        if (verdict === 'failed' || subsystemFailed(states.agentOrchState) || livePlan === 'detached_failed') {
          state = 'detached_failed';
          if (verdict === 'failed') evidence.push('planStages.failed');
          else if (subsystemFailed(states.agentOrchState)) evidence.push('subsystem.failure');
          else evidence.push('live.transformerBlocks');
        } else if (Object.hasOwn(ROUTES, projection?.route?.id) || verdict === 'executed' || livePlan === 'active') {
          state = 'active';
          if (Object.hasOwn(ROUTES, projection?.route?.id)) evidence.push('route');
          if (verdict === 'executed') evidence.push('planStages.executed');
          if (livePlan === 'active') evidence.push('live.transformerBlocks');
        } else if (subsystemSkipped(states.agentOrchState) || verdict === 'skipped' || livePlan === 'skipped') {
          state = 'skipped';
          if (subsystemSkipped(states.agentOrchState)) evidence.push('subsystem.SKIPPED_BY_POLICY');
          else if (verdict === 'skipped') evidence.push('planStages.skipped');
          else evidence.push('live.transformerBlocks');
        }
      } else if (def.id === 'web') {
        const laneStates = [states.legacyWebState, states.codexWebState].filter(Boolean);
        const receiptRows = rows.filter((row) => ['receipt_observed', 'cache_observed'].includes(row?.evidenceLevel)
          && ['OK', 'TRUE_ZERO', 'FILTER_ZERO', 'CACHE_HIT'].includes(row?.outcome));
        const positiveRows = rows.some((row) => !row?.hasConflict
          && ['receipt_observed', 'cache_observed'].includes(row?.evidenceLevel)
          && ['OK', 'CACHE_HIT'].includes(row?.outcome)
          && observedCount(row?.keptCount) > 0);
        const codexPositive = observedCount(codex.contributedCount) > 0 || codex.deliveryState === 'DELIVERED_TO_ANSWER';
        if (web?.requested === false || web?.outcome === 'DISABLED_BY_REQUEST') {
          state = 'skipped';
          evidence.push('web.disabled');
        } else if (laneStates.some(subsystemFailed) || rows.some((row) => row?.outcome === 'FAIL_SOFT')) {
          state = 'detached_failed';
          evidence.push(laneStates.some(subsystemFailed) ? 'subsystem.failure' : 'searchRows.FAIL_SOFT');
        } else if (laneStates.some(subsystemFallback) || codex.rescuedLegacy === true) {
          state = 'fallback_active';
          evidence.push(codex.rescuedLegacy === true ? 'codex.rescuedLegacy' : 'subsystem.RECOVERED_BY_FALLBACK');
        } else if (positiveRows || codexPositive) {
          state = 'docked';
          if (positiveRows) evidence.push('searchRows.kept');
          if (observedCount(codex.contributedCount) > 0) evidence.push('codex.contributed');
          if (codex.deliveryState === 'DELIVERED_TO_ANSWER') evidence.push('delivery.delivered');
        } else if (receiptRows.length > 0 || codex.searchObserved === true || laneStates.includes('EXECUTED_NO_EVIDENCE')) {
          state = 'active';
          if (receiptRows.length > 0) evidence.push('searchRows.receipt');
          if (codex.searchObserved === true) evidence.push('codex.searchObserved');
          if (laneStates.includes('EXECUTED_NO_EVIDENCE')) evidence.push('subsystem.EXECUTED_NO_EVIDENCE');
        } else if (laneStates.includes('PROVIDER_BUSY') || codex.reason === 'PROVIDER_BUSY') {
          state = 'active';
          evidence.push('subsystem.PROVIDER_BUSY');
        } else if (rows.some((row) => row?.evidenceLevel === 'start_observed') || codex.invoked === true) {
          state = 'active';
          evidence.push(rows.some((row) => row?.evidenceLevel === 'start_observed') ? 'web.startObserved' : 'codex.invoked');
        } else if (subsystemSkipped(states.legacyWebState) && subsystemSkipped(states.codexWebState)) {
          state = 'skipped';
          evidence.push('subsystem.SKIPPED_BY_POLICY');
        } else if (rows.length > 0 && rows.every((row) => row?.outcome === 'SKIPPED')
            && laneStates.every(subsystemSkipped) && (!codex.mode || ['off', 'disabled'].includes(codex.mode))) {
          state = 'skipped';
          evidence.push('searchRows.SKIPPED');
        }
      } else if (def.id === 'vector') {
        if (subsystemFailed(states.vectorRagState) || vector?.outcome === 'ERROR') {
          state = 'detached_failed';
          evidence.push(subsystemFailed(states.vectorRagState) ? 'subsystem.failure' : 'vector.ERROR');
        } else if (subsystemFallback(states.vectorRagState)) {
          state = 'fallback_active';
          evidence.push('subsystem.RECOVERED_BY_FALLBACK');
        } else if (vector?.requested === false || vector?.outcome === 'DISABLED_BY_REQUEST' || vector?.outcome === 'NOT_RUN' || subsystemSkipped(states.vectorRagState)) {
          state = 'skipped';
          if (vector?.requested === false || vector?.outcome === 'DISABLED_BY_REQUEST') evidence.push('vector.disabled');
          else if (subsystemSkipped(states.vectorRagState)) evidence.push('subsystem.SKIPPED_BY_POLICY');
          else evidence.push('vector.NOT_RUN');
        } else if (!vector?.hasConflict && vector?.evidenceLevel === 'receipt_observed' && vector?.outcome === 'OK' && observedCount(vector?.keptCount) > 0) {
          state = 'docked';
          evidence.push('vector.receipt.kept');
        } else if (!vector?.hasConflict && (vector?.evidenceLevel === 'receipt_observed' || states.vectorRagState === 'EXECUTED_NO_EVIDENCE')) {
          state = 'active';
          evidence.push(vector?.evidenceLevel === 'receipt_observed' ? 'vector.receipt' : 'subsystem.EXECUTED_NO_EVIDENCE');
        }
      } else if (def.id === 'graph') {
        if (subsystemFailed(states.graphRagState)) {
          state = 'detached_failed';
          evidence.push('subsystem.failure');
        } else if (subsystemFallback(states.graphRagState)) {
          state = 'fallback_active';
          evidence.push('subsystem.RECOVERED_BY_FALLBACK');
        } else if (subsystemSkipped(states.graphRagState) || ['disabled_by_request', 'excluded_by_plan'].includes(graph?.reason)) {
          state = 'skipped';
          evidence.push(subsystemSkipped(states.graphRagState) ? 'subsystem.SKIPPED_BY_POLICY' : 'graph.excluded');
        } else if (graph?.activated === true || graph?.evidenceLevel === 'start_observed') {
          state = 'graph_linked';
          evidence.push('graph.kgActivated');
        }
      } else if (def.id === 'fusion') {
        const verdict = stageVerdict(stages, ['fuse.', 'rerank.', 'diversity.']);
        const fusionValid = fusionSignalObserved(projection?.fusion);
        const fusionMethod = fusionValid && ['WEIGHTED_RRF', 'RRF', 'SOFTMAX'].includes(projection?.fusion?.method) ? projection.fusion.method : null;
        const rerankReceipt = liveBlocks.find((row) => row.id === 'rerank' && LIVE_SUCCESS_STATUSES.has(row.status));
        const rerankExecuted = stageVerdict(stages, ['rerank.', 'diversity.']) === 'executed';
        if (verdict === 'failed' || liveFusion === 'detached_failed') {
          state = 'detached_failed';
          evidence.push(verdict === 'failed' ? 'planStages.failed' : 'live.transformerBlocks');
        } else if (rerankExecuted || (rerankReceipt && !rerankReceipt.reason?.startsWith('fusion:'))) {
          state = 'reranked';
          evidence.push(rerankExecuted ? 'planStages.executed' : 'live.transformerBlocks');
        } else if (fusionMethod || verdict === 'executed' || rerankReceipt) {
          state = 'docked';
          evidence.push(fusionMethod ? 'fusion.method' : verdict === 'executed' ? 'planStages.executed' : 'live.transformerBlocks');
        } else if ((fusionValid && projection?.fusion?.method === 'FLATTEN_FALLBACK') || liveFusion === 'active') {
          state = 'active';
          evidence.push(fusionValid && projection?.fusion?.method === 'FLATTEN_FALLBACK' ? 'fusion.method' : 'live.transformerBlocks');
        } else if (verdict === 'skipped' || liveFusion === 'skipped') {
          state = 'skipped';
          evidence.push(verdict === 'skipped' ? 'planStages.skipped' : 'live.transformerBlocks');
        }
      } else if (def.id === 'compression') {
        const memory = compressionObserved(projection?.memoryCompression);
        const document = compressionObserved(projection?.documentCompression);
        if (memory || document) {
          state = 'compressed';
          if (memory) evidence.push('memoryCompression');
          if (document) evidence.push('documentCompression');
        }
      } else if (def.id === 'answer') {
        const answerVerdict = stageVerdict(stages, ['answer.']);
        if (finalReady) {
          state = 'assembled';
          evidence.push('ready.final');
        } else if (subsystemFailed(states.overallState) || answerVerdict === 'failed' || liveAnswer === 'detached_failed') {
          state = 'detached_failed';
          if (subsystemFailed(states.overallState)) evidence.push('subsystem.failure');
          else if (answerVerdict === 'failed') evidence.push('planStages.failed');
          else evidence.push('live.transformerBlocks');
        } else if (anyFallback || liveAnswer === 'fallback_active') {
          state = 'fallback_active';
          if (subsystemValues.some(subsystemFallback)) evidence.push('subsystem.RECOVERED_BY_FALLBACK');
          if (codex.rescuedLegacy === true) evidence.push('codex.rescuedLegacy');
          if (liveAnswer === 'fallback_active') evidence.push('live.transformerBlocks');
        } else if (safeToken(projection?.observedModel, /^[A-Za-z0-9][A-Za-z0-9._/:+\-]{0,199}$/) || answerVerdict === 'executed' || liveAnswer === 'active') {
          state = 'active';
          if (safeToken(projection?.observedModel, /^[A-Za-z0-9][A-Za-z0-9._/:+\-]{0,199}$/)) evidence.push('observedModel');
          if (answerVerdict === 'executed') evidence.push('planStages.executed');
          if (liveAnswer === 'active') evidence.push('live.transformerBlocks');
        } else if (subsystemSkipped(states.overallState) || answerVerdict === 'skipped') {
          state = 'skipped';
          evidence.push(subsystemSkipped(states.overallState) ? 'subsystem.SKIPPED_BY_POLICY' : 'planStages.skipped');
        }
      } else if (def.id === 'sources') {
        const counts = projection?.sourceCounts || {};
        const countObserved = [counts.promptCitable, counts.publicEvidence, counts.bodyCitations].some((value) => observedCount(value) !== null);
        if (codex.deliveryState === 'PROMOTED_WITHHELD_AT_RELEASE') {
          state = 'detached_failed';
          evidence.push('delivery.withheld');
        } else if (codex.deliveryState === 'DELIVERED_TO_ANSWER' || countObserved) {
          state = 'docked';
          evidence.push(codex.deliveryState === 'DELIVERED_TO_ANSWER' ? 'delivery.delivered' : 'sourceCounts');
        }
      }
      return assemblyDescriptor(def, state, evidence);
    }));
  }

  function projectBlockAssembly(projection, liveSignal = {}) {
    const finalReady = finalSignalObserved(liveSignal);
    const liveBlocks = normalizeLiveTransformerBlocks(liveSignal, projection);
    const blocks = canonicalAssemblyBlocks(projection, liveBlocks, finalReady);
    const counts = Object.fromEntries(BLOCK_ASSEMBLY_STATE_LIST.map((state) => [state, 0]));
    for (const block of blocks) counts[block.state] += 1;
    const observed = blocks.filter((block) => block.observed).length;
    const transformerObserved = liveBlocks.filter((block) => block.observed).length;
    const anyDetached = blocks.some((block) => block.state === 'detached_failed') || liveBlocks.some((block) => block.state === 'detached_failed');
    const anyFallback = blocks.some((block) => block.state === 'fallback_active') || liveBlocks.some((block) => block.state === 'fallback_active');
    const anyAssembled = blocks.some((block) => block.state === 'assembled');
    const anyActive = blocks.some((block) => ['active', 'docked', 'graph_linked', 'compressed', 'reranked'].includes(block.state))
      || liveBlocks.some((block) => block.state === 'active');
    const anySkipped = blocks.some((block) => block.state === 'skipped') || liveBlocks.some((block) => block.state === 'skipped');
    const state = anyDetached ? 'detached_failed'
      : anyFallback ? 'fallback_active'
        : anyAssembled ? 'assembled'
          : anyActive ? 'active'
            : anySkipped ? 'skipped' : 'unseen';
    const status = liveStatusToken(liveSignal);
    const byId = Object.fromEntries([
      ...liveBlocks.map((block) => [block.id, block]),
      ...blocks.map((block) => [block.id, block])
    ]);
    return Object.freeze({
      version: 1,
      state,
      final: finalReady,
      ready: finalReady,
      live: !finalReady && (LIVE_ACTIVE_STATUSES.has(status) || liveBlocks.some((block) => block.state === 'active')),
      liveStatus: status,
      blocks,
      transformerBlocks: liveBlocks,
      byId: Object.freeze(byId),
      counts: Object.freeze({
        ...counts,
        total: blocks.length,
        observed,
        transformerTotal: liveBlocks.length,
        transformerObserved
      })
    });
  }

  function priorLiveSignal(blockAssembly) {
    if (!blockAssembly || typeof blockAssembly !== 'object') return {};
    const signal = {
      status: blockAssembly.liveStatus,
      final: blockAssembly.final,
      ready: blockAssembly.ready
    };
    if (Array.isArray(blockAssembly.transformerBlocks) && blockAssembly.transformerBlocks.length > 0) {
      signal.transformerBlocks = blockAssembly.transformerBlocks;
    }
    return signal;
  }

  function mergedLiveSignal(baseAssembly, summary, fields) {
    const out = {};
    for (const source of [priorLiveSignal(baseAssembly), summary, fields]) {
      if (!source || typeof source !== 'object') continue;
      const meta = hasOwn(source, 'meta') ? source.meta : null;
      if (LIVE_STATUS_KEYS.some((key) => hasOwn(source, key) || hasOwn(meta, key))) {
        for (const key of LIVE_STATUS_KEYS) delete out[key];
        out.meta = meta;
      }
      if (LIVE_BLOCK_KEYS.some((key) => hasOwn(source, key))) {
        for (const key of LIVE_BLOCK_KEYS) delete out[key];
      }
      for (const key of LIVE_SIGNAL_KEYS) {
        if (hasOwn(source, key)) out[key] = source[key];
      }
    }
    return out;
  }

  function projectTimeBudgetPolicy(prev, fields) {
    const facts = fields?.executionTrace?.facts;
    const base = prev?.timeBudgetPolicy || null;
    if (!facts || typeof facts !== 'object') return base;
    const hasAny = [
      'timeBudget.policy.decision', 'timeBudget.policy.causeClass',
      'timeBudget.policy.pivotReason', 'timeBudget.policy.userNoticeCode',
      'timeBudget.policy.elapsedMs', 'timeBudget.policy.budgetMs',
      'timeBudget.policy.remainingMs', 'timeBudget.policy.reserveMs',
      'timeBudget.policy.cumulativeWorkMs', 'timeBudget.policy.routePath',
      'timeBudget.policy.duplicateRewardSuppressed'
    ].some((k) => hasOwn(facts, k));
    if (!hasAny) return base;
    const decision = TIME_BUDGET_DECISIONS.has(facts['timeBudget.policy.decision'])
      ? facts['timeBudget.policy.decision'] : (base?.decision ?? null);
    const causeClass = TIME_BUDGET_CAUSES.has(facts['timeBudget.policy.causeClass'])
      ? facts['timeBudget.policy.causeClass'] : (base?.causeClass ?? null);
    const pivotReason = safeToken(facts['timeBudget.policy.pivotReason'], /^[a-z0-9_]{2,64}$/)
      ?? (base?.pivotReason ?? null);
    const noticeCode = Object.hasOwn(TIME_BUDGET_NOTICES, facts['timeBudget.policy.userNoticeCode'])
      ? facts['timeBudget.policy.userNoticeCode'] : null;
    const userNoticeText = noticeCode ? TIME_BUDGET_NOTICES[noticeCode] : null;
    const routePath = safeToken(facts['timeBudget.policy.routePath'], /^[a-z0-9_]{1,24}(?::[a-z0-9_]{1,24}){0,5}$/)
      ?? (base?.routePath ?? null);
    const dup = typeof facts['timeBudget.policy.duplicateRewardSuppressed'] === 'boolean'
      ? facts['timeBudget.policy.duplicateRewardSuppressed'] : (base?.duplicateRewardSuppressed ?? null);
    return Object.freeze({
      decision,
      causeClass,
      pivotReason,
      userNoticeCode: noticeCode,
      userNoticeText,
      elapsedMs: observedCount(facts['timeBudget.policy.elapsedMs'], 3600000) ?? (base?.elapsedMs ?? null),
      budgetMs: observedCount(facts['timeBudget.policy.budgetMs'], 3600000) ?? (base?.budgetMs ?? null),
      remainingMs: observedCount(facts['timeBudget.policy.remainingMs'], 3600000) ?? (base?.remainingMs ?? null),
      reserveMs: observedCount(facts['timeBudget.policy.reserveMs'], 3600000) ?? (base?.reserveMs ?? null),
      cumulativeWorkMs: observedCount(facts['timeBudget.policy.cumulativeWorkMs'], 36000000) ?? (base?.cumulativeWorkMs ?? null),
      routePath,
      duplicateRewardSuppressed: dup
    });
  }

  function buildMechanismProjection(prev, summary, fields, options = {}) {
    const base = options?.rebind ? null : (prev || summary?.mechanismProjection || null);
    const route = projectRoute(base, fields);
    const planStages = projectPlanStages(base, fields);
    const subsystems = projectSubsystems(base, fields);
    const facts = fields?.executionTrace?.facts;
    const webReq = requestedFlag(facts?.['chat.request.useWebSearch'], fields, 'webRequested', base?.lanes?.web?.requested);
    const ragReq = requestedFlag(facts?.['chat.request.useRag'], fields, 'ragRequested', base?.lanes?.vector?.requested);
    const lanes = Object.freeze({
      web: projectWebLane(base, fields, webReq),
      vector: projectVectorLane(base, fields, ragReq, options?.restored),
      graph: projectGraphLane(base, fields, subsystems, route)
    });
    const comp = projectCompression(base, summary, fields);
    const model = hasOwn(fields?.executionTrace?.facts, 'observedModel') || hasOwn(fields, 'observedModel')
      ? safeToken(fields?.executionTrace?.facts?.observedModel ?? fields?.observedModel, /^[A-Za-z0-9][A-Za-z0-9._/:+\-]{0,199}$/)
      : (base?.observedModel ?? summary?.observedModel ?? null);
    const provider = hasOwn(fields?.executionTrace?.facts, 'observedProvider') || hasOwn(fields, 'observedProvider')
      ? safeToken(fields?.executionTrace?.facts?.observedProvider ?? fields?.observedProvider, /^[A-Za-z0-9_.:-]{1,80}$/)
      : (base?.observedProvider ?? summary?.observedProvider ?? null);
    const projected = Object.freeze({
      version: 1, route, planStages, subsystems, lanes,
      fusion: projectFusion(base, fields),
      memoryCompression: comp.memoryCompression,
      documentCompression: comp.documentCompression,
      sourceCounts: projectSources(base, fields, options),
      timings: projectTimings(base, fields),
      timeBudgetPolicy: projectTimeBudgetPolicy(base, fields),
      observedModel: model,
      observedProvider: provider,
      evidenceDelivered: lanes.web.codex.deliveryState === 'DELIVERED_TO_ANSWER',
      answerCompleted: false,
      recoveryObserved: false,
      accuracyPercent: null
    });
    const liveSignal = options?.rebind ? mergedLiveSignal(null, {}, fields) : mergedLiveSignal(base?.blockAssembly, summary, fields);
    return Object.freeze({ ...projected, blockAssembly: projectBlockAssembly(projected, liveSignal) });
  }

  function requestedFlag(recorded, fields, key, previous) {
    if (typeof recorded === 'boolean') return recorded;
    if (hasOwn(fields, key)) return typeof fields[key] === 'boolean' ? fields[key] : null;
    return previous ?? null;
  }

  return Object.freeze({
    observedCount, formatObservedCount, buildMechanismProjection, projectBlockAssembly, isProviderSearchRow, describeSearchRow,
    BLOCK_ASSEMBLY_STATES: BLOCK_ASSEMBLY_STATE_LIST,
    LABELS: Object.freeze({ ROUTES, ROUTE_REASONS, PLAN_STATES, STAGE_NAMES, FUSION_METHODS, TIME_BUDGET_NOTICES })
  });
});
