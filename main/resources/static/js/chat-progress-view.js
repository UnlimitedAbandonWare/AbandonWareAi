/* Presents the current turn's wait state. The stream and cancellation lifecycle stay in chat.js. */
(() => {
  'use strict';

  const transcript = document.getElementById('chatWindow');
  if (!transcript) return;
  const terminalStatus = document.getElementById('chatTurnStatus');

  const steps = [
    ['request', '요청 준비'], ['strategy', '질문 분석'],
    ['search', '근거 탐색'], ['verify', '교차검증'], ['answer', '답변 구성']
  ];
  const phases = {
    request: [0, 'request', '요청을 준비하는 중'],
    attaching: [0, '', '이전 응답에 다시 연결 중'],
    analyzing: [1, 'strategy', '질문 분석 중'],
    strategy: [2, 'strategy', '검색 필요성 판단 중'],
    retrieving: [3, '', '참고자료 확인 중'],
    searching: [3, 'search', '관련 자료 탐색 중'],
    expanding: [4, 'search', '추가 근거 검색 중'],
    codexDelegated: [4, 'search', 'Codex에 추가 조사 요청'],
    codexPreparing: [4, 'search', 'Codex 웹 검색 연결 중'],
    codexCompleted: [4, 'search', 'Codex 웹 검색 결과 수신'],
    preparing: [5, 'answer', '답변 구성 중'],
    waitingForModel: [5, 'answer', '기본 응답 모델 대기 중'],
    generating: [6, 'answer', '답변 작성 중'],
    verifying: [7, 'verify', '검색 결과 교차검증 중']
  };
  const observedPhases = new Map([
    ['question_analysis_started', 'analyzing'],
    ['search_strategy_started', 'strategy'],
    ['web_search_running', 'searching'],
    ['codex_search_delegated', 'codexDelegated'],
    ['codex_search_preparing', 'codexPreparing'],
    ['codex_search_completed', 'codexCompleted'],
    ['source_search_started', 'retrieving'],
    ['search_expansion_started', 'expanding'],
    ['search_verification_started', 'verifying'],
    ['answer_preparation_ready', 'preparing'],
    ['waiting_for_default_model', 'waitingForModel'],
    ['answer_generation_started', 'generating']
  ]);
  const searchOutcomes = {
    ready: ['done', '참고자료 확보'],
    empty: ['empty', '참고자료 미확보'],
    partial: ['partial', '일부 참고자료 확보']
  };
  const searchInterludePhases = new Set(['verifying', 'expanding', 'codexDelegated', 'codexPreparing', 'codexCompleted']);
  const generationReentryPhases = new Set(['preparing', 'waitingForModel', 'generating']);
  const views = new WeakMap();
  const turns = new WeakMap();
  const executionLedgers = new WeakMap();
  const completed = new WeakSet();
  const stageSections = new WeakMap();
  let candidate;
  let currentLabel;
  let labelSequence = 0;
  let syncingPending = false;

  const executionEventTypes = new Set([
    'TASK_STARTED', 'PLAN_UPDATED', 'SEARCH_STARTED', 'SEARCH_COMPLETED', 'EVIDENCE_FOUND',
    'TOOL_STARTED', 'TOOL_COMPLETED', 'TOOL_FAILED', 'FILE_CHANGED',
    'VALIDATION_STARTED', 'VALIDATION_COMPLETED', 'TASK_COMPLETED', 'TASK_CANCELLED'
  ]);
  const lifecycleLabels = new Map([
    ['PLANNED', '계획됨'], ['STARTED', '실행 중'], ['WAITING', '결과 대기'],
    ['COMPLETED', '완료'], ['PARTIAL', '부분 완료'], ['FAILED', '실패'], ['CANCELLED', '중단됨'],
    ['SKIPPED', '생략'], ['PERSISTED', '저장 완료'], ['EPHEMERAL', '임시 응답']
  ]);

  function getOrCreateExecutionLedger(bubble) {
    let ledger = executionLedgers.get(bubble);
    if (!ledger) {
      ledger = {
        seenKeys: new Set(),
        evictedKeys: new Set(),
        events: [],
        localOrder: 0,
        route: null,
        latestNarration: null
      };
      executionLedgers.set(bubble, ledger);
    }
    return ledger;
  }

  function sanitizeExecutionSignal(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    const eventType = boundedText(raw.eventType, 40);
    if (!eventType || !executionEventTypes.has(eventType)) return null;
    const seq = boundedCount(raw.seq);
    const taskIdHash = boundedText(raw.taskIdHash, 80);
    const actorId = boundedText(raw.actorId, 80) || 'system';
    const lifecycleState = boundedText(raw.lifecycleState, 24) || 'STARTED';
    const stage = boundedText(raw.stage, 64);
    const reasonCode = boundedText(raw.reasonCode, 64);
    const opIdHash = boundedText(raw.operationIdHash ?? raw.opIdHash, 80);
    if (eventType === 'SEARCH_COMPLETED' && (actorId !== 'retrieval:rag' || !taskIdHash || !opIdHash
        || !['COMPLETED', 'PARTIAL', 'FAILED', 'CANCELLED'].includes(lifecycleState))) return null;
    const targetPath = boundedText(raw.targetPath, 160);
    const changeKind = boundedText(raw.changeKind, 24);
    const preSha256 = boundedText(raw.preSha256, 64);
    const postSha256 = boundedText(raw.postSha256, 64);
    const evidenceCount = boundedCount(raw.count ?? raw.evidenceCount);
    const durationMs = boundedCount(raw.durationMs);
    const verdict = boundedText(raw.verdict, 40);
    let narration = boundedText(raw.narration, 200);
    if (narration && /(?:sk-[A-Za-z0-9]{12,}|AIza[0-9A-Za-z_-]{16,}|eyJ[A-Za-z0-9_-]{16,}|Bearer\s+\S+)/.test(narration)) {
      narration = null;
    }
    return {
      eventType, seq, taskIdHash, actorId, lifecycleState, stage, reasonCode,
      opIdHash, targetPath, changeKind, preSha256, postSha256, evidenceCount, durationMs, verdict, narration
    };
  }

  const PINNED_UI_MILESTONES = new Set([
    'TASK_STARTED', 'PLAN_UPDATED', 'SEARCH_COMPLETED', 'EVIDENCE_FOUND', 'FILE_CHANGED',
    'TOOL_FAILED', 'VALIDATION_COMPLETED', 'TASK_COMPLETED', 'TASK_CANCELLED'
  ]);
  const openRagStates = new Set(['STARTED', 'RUNNING', 'WAITING']);

  function latestRagObservation(events) {
    let start = null;
    let latest = null;
    let unboundPredecessor = null;
    for (const ev of events) {
      if (ev.actorId !== 'retrieval:rag') continue;
      if (ev.eventType === 'SEARCH_STARTED') {
        // Two still-open starts without operation IDs cannot safely share a later terminal event.
        unboundPredecessor = start && !ev.opIdHash && !start.opIdHash && ev.taskIdHash === start.taskIdHash
          && openRagStates.has(latest.lifecycleState) ? start : null;
        start = ev;
        latest = ev;
      } else if ((!start && ev.eventType !== 'SEARCH_COMPLETED')
          || (start && !unboundPredecessor && latest.eventType !== 'SEARCH_COMPLETED'
            && ev.taskIdHash === start.taskIdHash && ev.opIdHash === start.opIdHash)) {
        latest = ev;
      }
    }
    return { start, latest, unboundPredecessor };
  }

  function recordExecutionSignal(bubble, rawSignal) {
    if (!bubble) return { ledger: null, added: false };
    const signal = sanitizeExecutionSignal(rawSignal);
    if (!signal) return { ledger: null, added: false };
    const ledger = getOrCreateExecutionLedger(bubble);
    // Merge pre-persistence and final TASK_COMPLETED into the same logical slot
    if (signal.eventType === 'TASK_COMPLETED' && signal.actorId === 'chat:turn') {
      const prevIdx = ledger.events.findIndex(e => e.eventType === 'TASK_COMPLETED' && e.actorId === signal.actorId);
      if (prevIdx >= 0) {
        const prev = ledger.events[prevIdx];
        if (prev.verdict === signal.verdict && prev.evidenceCount === signal.evidenceCount) {
          return { ledger, added: false };
        }
        signal._order = prev._order;
        ledger.events[prevIdx] = signal;
        recomputeOrderedLedgerState(ledger);
        return { ledger, added: true };
      }
    }
    const dedupeKey = signal.eventType === 'SEARCH_COMPLETED'
      ? JSON.stringify([signal.eventType, signal.taskIdHash, signal.opIdHash])
      : signal.seq != null && signal.seq > 0
      ? `${signal.taskIdHash || 'run'}:${signal.seq}:${signal.eventType}:${signal.opIdHash || signal.actorId || ''}:${signal.lifecycleState || ''}`
      : `${signal.eventType}:${signal.actorId}:${signal.opIdHash || ''}:${signal.targetPath || ''}:${signal.lifecycleState}`
        + (signal.eventType === 'SEARCH_STARTED' ? `:${signal.verdict || ''}` : '');
    if (ledger.seenKeys.has(dedupeKey)) return { ledger, added: false };
    const wasEvicted = ledger.evictedKeys.delete(dedupeKey);
    if (wasEvicted && ledger.localOmittedCount > 0) {
      ledger.localOmittedCount -= 1;
    }
    ledger.seenKeys.add(dedupeKey);
    signal._dedupeKey = dedupeKey;
    signal._order = ++ledger.localOrder;
    ledger.events.push(signal);
    ledger.events.sort((a, b) => {
      const aSeq = a.seq != null && a.seq > 0 ? a.seq : Number.MAX_SAFE_INTEGER;
      const bSeq = b.seq != null && b.seq > 0 ? b.seq : Number.MAX_SAFE_INTEGER;
      if (aSeq !== bSeq) return aSeq - bSeq;
      if (a._order !== b._order) return a._order - b._order;
      return String(a.actorId).localeCompare(String(b.actorId));
    });
    if (ledger.events.length > 64) {
      const { start, latest, unboundPredecessor } = latestRagObservation(ledger.events);
      const eligible = (ev, i) => i > 0 && i < ledger.events.length - 1 && ev !== start
        && ev !== latest && ev !== unboundPredecessor;
      const intermediate = ledger.events.findIndex((ev, i) => eligible(ev, i) && !PINNED_UI_MILESTONES.has(ev.eventType));
      const evictIdx = intermediate > 0 ? intermediate : ledger.events.findIndex(eligible);
      const [evicted] = ledger.events.splice(evictIdx, 1);
      if (evicted?._dedupeKey) {
        ledger.seenKeys.delete(evicted._dedupeKey);
        ledger.evictedKeys.add(evicted._dedupeKey);
      }
      ledger.localOmittedCount = (ledger.localOmittedCount || 0) + 1;
    }
    recomputeOrderedLedgerState(ledger);
    return { ledger, added: true };
  }

  function recomputeOrderedLedgerState(ledger) {
    if (!ledger || !Array.isArray(ledger.events)) return;
    let route = null;
    let latestNarrationEvent = null;
    let latestPlanRevision = null;
    for (const ev of ledger.events) {
      if (ev.eventType === 'PLAN_UPDATED' && ev.verdict) {
        route = ev.verdict;
        if (ev.narration && ev.verdict !== 'DIRECT_ANSWER') {
          latestPlanRevision = ev.narration;
        }
      }
      if (ev.narration && !(route === 'DIRECT_ANSWER' && ev.eventType === 'PLAN_UPDATED')) {
        latestNarrationEvent = ev;
      }
    }
    ledger.route = route;
    ledger.latestNarration = latestNarrationEvent?.narration || null;
    ledger.latestNarrationEvent = latestNarrationEvent;
    ledger.latestPlanRevision = latestPlanRevision;
  }

  function summarizeExecutionLedger(ledger) {
    const out = {
      route: ledger?.route || null,
      narration: ledger?.latestNarration || null,
      planRevision: ledger?.latestPlanRevision || null,
      actors: new Map(),
      operations: [],
      files: [],
      validations: [],
      searches: 0,
      evidenceTotal: 0,
      cancelled: false,
      detachedExpired: false,
      subtaskCounts: { completed: 0, inFlight: 0, retried: 0, failed: 0 },
      adoptedActors: [],
      retriedActors: [],
      omittedCount: Math.max(Number(ledger?.serverOmittedCount || 0), Number(ledger?.localOmittedCount || 0))
    };
    if (!ledger || !Array.isArray(ledger.events)) return out;
    const opByKey = new Map();
    const actorHistory = new Map();
    for (const ev of ledger.events) {
      if (ev.actorId && !['chat:turn', 'chat:planner', 'system', 'retrieval:rag'].includes(ev.actorId)) {
        out.actors.set(ev.actorId, ev.lifecycleState);
      }
      if (ev.eventType === 'SEARCH_STARTED') {
        out.searches += 1;
      } else if (ev.eventType === 'EVIDENCE_FOUND' && ev.evidenceCount != null) {
        out.evidenceTotal = Math.max(out.evidenceTotal, ev.evidenceCount);
      } else if (ev.eventType === 'TOOL_STARTED' || ev.eventType === 'TOOL_COMPLETED' || ev.eventType === 'TOOL_FAILED') {
        const key = ev.opIdHash || `${ev.actorId}:${ev.seq || ev._order}`;
        const existing = opByKey.get(key) || {
          key, actorId: ev.actorId, state: ev.lifecycleState, reasonCode: null,
          verdict: null, durationMs: null, evidenceCount: null, retriedAfterFailure: false
        };
        existing.state = ev.lifecycleState;
        if (ev.verdict) existing.verdict = ev.verdict;
        if (ev.reasonCode) existing.reasonCode = ev.reasonCode;
        if (ev.durationMs != null) existing.durationMs = ev.durationMs;
        if (ev.evidenceCount != null) existing.evidenceCount = ev.evidenceCount;
        if (!opByKey.has(key)) {
          const priorOps = actorHistory.get(ev.actorId) || [];
          if (priorOps.some(p => p.state === 'FAILED' || p.state === 'SKIPPED')) {
            existing.retriedAfterFailure = true;
          }
          priorOps.push(existing);
          actorHistory.set(ev.actorId, priorOps);
          opByKey.set(key, existing);
          out.operations.push(existing);
        }
      } else if (ev.eventType === 'FILE_CHANGED' && ev.targetPath) {
        out.files.push(ev);
      } else if (ev.eventType === 'VALIDATION_STARTED' || ev.eventType === 'VALIDATION_COMPLETED') {
        const key = ev.opIdHash || `verify:${ev.actorId}`;
        const existing = out.validations.find(v => v.key === key);
        if (existing) {
          existing.state = ev.lifecycleState;
          if (ev.verdict) existing.verdict = ev.verdict;
          if (ev.reasonCode) existing.reasonCode = ev.reasonCode;
          if (ev.durationMs != null) existing.durationMs = ev.durationMs;
        } else {
          out.validations.push({
            key, actorId: ev.actorId, state: ev.lifecycleState,
            verdict: ev.verdict || null, reasonCode: ev.reasonCode || null, durationMs: ev.durationMs
          });
        }
      } else if (ev.eventType === 'TASK_CANCELLED' && ev.actorId !== 'retrieval:rag') {
        if (ev.verdict === 'detached_guard_expired') out.detachedExpired = true;
        else out.cancelled = true;
      }
    }
    const search = latestRagObservation(ledger.events).latest;
    if (search) out.actors.set(search.actorId, search.lifecycleState);
    for (const [actorId, ops] of actorHistory.entries()) {
      const latest = ops[ops.length - 1];
      const hadPriorFailure = ops.length > 1 && ops.slice(0, -1).some(o => o.state === 'FAILED' || o.state === 'SKIPPED');
      if (hadPriorFailure) {
        out.subtaskCounts.retried += 1;
        out.retriedActors.push(actorId);
        if (latest.state === 'STARTED' || latest.state === 'RUNNING' || latest.state === 'WAITING') {
          out.subtaskCounts.inFlight += 1;
        } else if (latest.state === 'COMPLETED' || latest.state === 'PARTIAL') {
          out.adoptedActors.push(actorId);
        }
      } else if (latest.state === 'COMPLETED' || latest.state === 'PARTIAL') {
        out.subtaskCounts.completed += 1;
        out.adoptedActors.push(actorId);
      } else if (latest.state === 'STARTED' || latest.state === 'RUNNING' || latest.state === 'WAITING') {
        out.subtaskCounts.inFlight += 1;
      } else if (latest.state === 'FAILED') {
        out.subtaskCounts.failed += 1;
      }
    }
    return out;
  }

  const SERVER_BUDGET_NOTICES = Object.freeze({
    EVIDENCE_READY: '답변에 필요한 근거를 확보했습니다.',
    CHECKING_MORE_EVIDENCE: '추가 근거를 확인하고 있습니다.',
    PIVOTED_EFFICIENT_ROUTE: '더 효율적인 탐색 경로로 전환했습니다.',
    LOW_MARGINAL_GAIN_ANSWER: '추가 검색의 효과가 낮아 확보한 근거로 답변합니다.',
    BUDGET_REACHED_PARTIAL: '시간 예산에 도달하여 확인된 범위에서 답변합니다.'
  });

  function formatActorLabel(actorId) {
    if (!actorId) return '시스템';
    if (actorId === 'budget:policy') return '시간 예산 정책';
    if (actorId.startsWith('agent:')) return '에이전트 ' + actorId.slice(6);
    if (actorId.startsWith('tool:')) return '도구 ' + actorId.slice(5);
    if (actorId === 'retrieval:graph_rag') return 'GraphRAG 탐색';
    if (actorId === 'retrieval:rag') return '자료 검색';
    if (actorId === 'retrieval:public_evidence') return '출처 연결';
    return actorId;
  }

  function createCodexExecutionDock() {
    const commentary = document.createElement('p');
    commentary.className = 'chat-codex-commentary';
    commentary.dataset.codexCommentary = '';
    commentary.hidden = true;
    const dock = document.createElement('details');
    dock.className = 'chat-codex-live-exec';
    dock.dataset.codexExecutionDock = '';
    dock.hidden = true;
    const dockSummary = document.createElement('summary');
    dockSummary.textContent = '실행 내역';
    const actorStrip = document.createElement('div');
    actorStrip.className = 'chat-codex-actors';
    actorStrip.dataset.codexActors = '';
    const opList = document.createElement('dl');
    opList.className = 'chat-codex-ops';
    opList.dataset.codexOps = '';
    dock.append(dockSummary, actorStrip, opList);
    return { commentary, dock, dockSummary, actorStrip, opList };
  }

  function syncLiveExecutionView(view, ledger) {
    if (!view?.codexUi || !ledger) return;
    const digest = summarizeExecutionLedger(ledger);
    const { commentary, dock, dockSummary, actorStrip, opList } = view.codexUi;
    const quietDirect = digest.route === 'DIRECT_ANSWER'
      && digest.operations.length === 0
      && digest.files.length === 0
      && digest.validations.length === 0
      && digest.searches === 0;
    if (!quietDirect && digest.narration) {
      if (commentary.textContent !== digest.narration) commentary.textContent = digest.narration;
      commentary.hidden = false;
    } else {
      commentary.hidden = true;
    }
    syncCurrentSearchNarration(view, ledger);
    const hasActivity = digest.operations.length > 0
      || digest.files.length > 0
      || digest.validations.length > 0
      || digest.searches > 0
      || digest.evidenceTotal > 0
      || digest.cancelled
      || digest.detachedExpired;
    if (!hasActivity || quietDirect) {
      dock.hidden = true;
      return;
    }
    const summaryParts = [digest.omittedCount > 0 ? '관측된 작업' : '실행 내역'];
    if (digest.operations.length > 0) {
      summaryParts.push(`도구·에이전트 ${digest.operations.length}건`);
    }
    const sc = digest.subtaskCounts;
    if (sc.completed > 0 || sc.inFlight > 0 || sc.retried > 0) {
      const subParts = [];
      if (sc.completed > 0) subParts.push(`완료 ${sc.completed}`);
      if (sc.inFlight > 0) subParts.push(`진행 중 ${sc.inFlight}`);
      if (sc.retried > 0) subParts.push(`보존 후 재처리 ${sc.retried}`);
      summaryParts.push(subParts.join(' · '));
    }
    if (digest.searches > 0) summaryParts.push(`탐색 ${digest.searches}회`);
    if (digest.evidenceTotal > 0) summaryParts.push(`근거 ${digest.evidenceTotal}건`);
    if (digest.files.length > 0) summaryParts.push(`변경 파일 ${digest.files.length}건`);
    if (digest.validations.length > 0) summaryParts.push(`검증 ${digest.validations.length}건`);
    if (digest.cancelled) summaryParts.push('사용자 중단 반영');
    if (digest.detachedExpired) summaryParts.push('연결 유예 만료');
    const nextSummaryText = summaryParts.join(' · ');
    const renderSig = JSON.stringify({
      s: nextSummaryText,
      a: Array.from(digest.actors.entries()),
      o: digest.operations.length,
      f: digest.files.length,
      v: digest.validations.length,
      om: digest.omittedCount
    });
    if (view.codexUi._lastSig === renderSig) {
      dock.hidden = false;
      return;
    }
    view.codexUi._lastSig = renderSig;
    dockSummary.textContent = nextSummaryText;
    actorStrip.replaceChildren();
    for (const [actorId, stateCode] of digest.actors.entries()) {
      const pill = document.createElement('span');
      pill.className = 'chat-codex-actor-pill';
      pill.dataset.actorId = actorId;
      pill.dataset.lifecycle = stateCode;
      if (digest.retriedActors.includes(actorId)) pill.dataset.actorRetried = 'true';
      const retrySuffix = digest.retriedActors.includes(actorId) ? ' (재처리)' : '';
      pill.textContent = `${formatActorLabel(actorId)} · ${lifecycleLabels.get(stateCode) || stateCode}${retrySuffix}`;
      actorStrip.append(pill);
    }
    opList.replaceChildren();
    if (digest.operations.length > 0) {
      detailRow(opList, '도구 및 에이전트 실행', digest.operations.slice(0, 8).map(op => {
        const parts = [formatActorLabel(op.actorId), lifecycleLabels.get(op.state) || op.state];
        if (op.evidenceCount != null && op.evidenceCount > 0) parts.push(`근거 ${op.evidenceCount}건`);
        if (op.durationMs != null) parts.push(formatLatency(op.durationMs));
        if (op.state === 'FAILED' && op.reasonCode) parts.push(`사유 ${op.reasonCode}`);
        return parts.filter(Boolean).join(' · ');
      }));
    }
    if (digest.files.length > 0) {
      detailRow(opList, '실제 변경된 파일', digest.files.slice(0, 8).map(file => {
        if (file.preSha256 || file.postSha256) {
          const pre = file.preSha256 ? file.preSha256.slice(0, 8) : '신규';
          const post = file.postSha256 ? file.postSha256.slice(0, 8) : '변경';
          return `${file.targetPath} (${pre} → ${post})`;
        }
        return file.changeKind ? `${file.targetPath} (${file.changeKind})` : file.targetPath;
      }));
    }
    if (digest.validations.length > 0) {
      detailRow(opList, '검증 상태', digest.validations.slice(0, 4).map(v => {
        const parts = [formatActorLabel(v.actorId), v.verdict || (lifecycleLabels.get(v.state) || v.state)];
        if (v.durationMs != null) parts.push(formatLatency(v.durationMs));
        if (v.reasonCode && v.verdict !== 'PASS') parts.push(v.reasonCode);
        return parts.filter(Boolean).join(' · ');
      }));
    }
    if (digest.adoptedActors.length >= 2 || digest.actors.has('agent:synthesis')) {
      detailRow(opList, '총괄 합성 요약', [
        `채택된 하위 작업: ${digest.adoptedActors.map(formatActorLabel).join(', ')}`,
        ...(digest.retriedActors.length > 0
          ? [`보존 후 재처리: ${digest.retriedActors.map(formatActorLabel).join(', ')}`]
          : [])
      ]);
    }
    if (digest.omittedCount > 0) {
      detailRow(opList, '기록 압축 안내', [`기록 압축으로 실행 이벤트 ${digest.omittedCount}건 생략`]);
    }
    dock.hidden = false;
  }

  function createProgressDetails() {
    const details = document.createElement('details');
    details.className = 'chat-progress-details';
    const heading = document.createElement('summary');
    heading.textContent = '진행 기록';
    const history = document.createElement('ol');
    details.append(heading, history);
    return { details, history };
  }

  function mount(row, bubble) {
    const status = document.createElement('span');
    status.id = 'chat-progress-label-' + (++labelSequence);
    status.dataset.chatProgressStatus = '';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-atomic', 'true');
    const list = document.createElement('ol');
    list.className = 'chat-progress-steps';
    list.setAttribute('aria-hidden', 'true');
    const items = new Map();
    for (const [key, label] of steps) {
      const item = document.createElement('li');
      item.dataset.chatProgressStep = key;
      item.dataset.state = 'unseen';
      item.textContent = label;
      items.set(key, item);
      list.append(item);
    }
    const title = document.createElement('strong');
    title.className = 'chat-progress-title';
    title.textContent = '응답 진행';
    const stop = document.createElement('button');
    stop.className = 'chat-progress-stop';
    stop.type = 'button';
    stop.textContent = '중지';
    const composerStop = document.getElementById('stopBtn');
    stop.addEventListener('click', () => composerStop?.click());
    const preview = document.createElement('ul');
    preview.className = 'chat-progress-sources';
    preview.setAttribute('aria-label', '수신한 자료 미리보기');
    preview.hidden = true;
    const { details, history } = createProgressDetails();
    const codexUi = createCodexExecutionDock();
    row.querySelector('[data-wait-label]').after(status);
    row.append(title, stop, codexUi.commentary, list, preview, codexUi.dock, details);
    row.dataset.chatProgressView = '';
    const view = { row, status, items, order: -1, phase: '', step: '',
      observed: new Set(), attached: false, bubble, preview, history, stop, composerStop, codexUi,
      display: {}, bodyVisible: false, preBodyGeneration: false, generationInterlude: false, liveBlocks: null };
    views.set(row, view);
    turns.set(bubble, view);
    const existingLedger = executionLedgers.get(bubble);
    if (existingLedger) syncLiveExecutionView(view, existingLedger);
    try { window.AwxChatMechanismMap?.syncWaitCube?.(view.row, view); } catch {}
    return view;
  }

  function recordStep(view, label) {
    if (view.history.lastElementChild?.textContent === label || view.history.childElementCount >= 20) return;
    const item = document.createElement('li');
    item.textContent = label;
    view.history.append(item);
  }

  function show(view, phase) {
    const next = Object.hasOwn(phases, phase) ? phases[phase] : phases.request;
    const [order, step, label] = next;
    if (phase === 'attaching') view.attached = true;
    if (phase === view.phase) return;
    const preBodySearchInterlude = !view.bodyVisible && searchInterludePhases.has(phase)
      && (view.preBodyGeneration || view.phase === 'verifying' || view.generationInterlude);
    if (preBodySearchInterlude) view.generationInterlude = true;
    const generationReentry = view.generationInterlude && !view.bodyVisible
      && (searchInterludePhases.has(view.phase) || generationReentryPhases.has(view.phase))
      && generationReentryPhases.has(phase);
    const legacyOrderBypass = ['expanding', 'verifying'].includes(phase)
      || (phase === 'generating' && view.phase === 'verifying');
    if (order < view.order && !legacyOrderBypass && !preBodySearchInterlude && !generationReentry) return;
    if (generationReentry && phase === 'generating') view.generationInterlude = false;
    if (phase === 'generating' && !view.bodyVisible) view.preBodyGeneration = true;
    if (view.step && view.step !== step) {
      const previous = view.items.get(view.step);
      if (previous.dataset.state === 'active') previous.dataset.state = 'observed';
    }
    view.order = Math.max(order, view.order);
    view.phase = phase;
    view.step = step;
    const activeItem = view.items.get(step);
    if (activeItem && activeItem.dataset.state !== 'active') activeItem.dataset.state = 'active';
    recordStep(view, label);
    updateStatus(view, label);
  }

  function updateStatus(view, label) {
    const key = view.bubble.dataset.waitSearchOutcome;
    const outcome = Object.hasOwn(searchOutcomes, key) ? searchOutcomes[key] : null;
    const search = view.items.get('search');
    const searching = view.step === 'search' && ['expanding', 'codexDelegated', 'codexPreparing'].includes(view.phase);
    const state = searching ? ['active', '근거 탐색'] : outcome
      || (view.retrievalSkipped && search.dataset.state === 'unseen' ? ['skipped', '자료 확인 생략'] : null);
    if (state) {
      if (search.dataset.state !== state[0]) search.dataset.state = state[0];
      if (search.textContent !== state[1]) search.textContent = state[1];
    }
    syncStop(view);
    const retrievalWasPrimary = view.step === 'search' || view.phase === 'retrieving';
    const status = outcome && !searching ? (retrievalWasPrimary ? outcome[1] : `${label} · ${outcome[1]}`) : label;
    if (view.status.textContent !== status) view.status.textContent = status;
    syncCurrentSearchNarration(view, executionLedgers.get(view.bubble));
    try { window.AwxChatMechanismMap?.syncWaitCube?.(view.row, view); } catch {}
  }

  function syncCurrentSearchNarration(view, ledger) {
    const event = ledger?.latestNarrationEvent;
    if (event?.eventType !== 'SEARCH_STARTED') return;
    const reportedPhase = observedPhases.get(event.verdict);
    const phaseMatches = reportedPhase ? view.phase === reportedPhase
      : ['retrieving', 'searching', 'expanding'].includes(view.phase);
    const latest = latestRagObservation(ledger.events).latest;
    const current = phaseMatches && (event.actorId !== 'retrieval:rag' || openRagStates.has(latest?.lifecycleState))
      && (view.phase === 'expanding' || !view.bubble.dataset.waitSearchOutcome);
    view.codexUi.commentary.hidden = !current;
  }

  function syncStop(view) {
    if (!view) return;
    const disabled = !view.composerStop || view.composerStop.hidden || view.composerStop.disabled;
    if (view.stop.disabled !== disabled) view.stop.disabled = disabled;
  }

  function announce(message) {
    if (terminalStatus && terminalStatus.textContent !== message) terminalStatus.textContent = message;
  }

  function pendingView(bubble = transcript.querySelector('.message.assistant[data-state="pending"]')) {
    if (syncingPending) return null;
    syncingPending = true;
    try {
      const row = bubble?.querySelector('.chat-wait-progress');
      if (currentLabel && currentLabel.row !== row) {
        const previous = currentLabel;
        if (previous.bubble.getAttribute('aria-labelledby') === previous.id) {
          previous.bubble.removeAttribute('aria-labelledby');
        }
        currentLabel = null;
      }
      if (!row?.querySelector('[data-wait-label]')) return null;
      const view = views.get(row) || mount(row, bubble);
      if (!Object.hasOwn(view.display, 'ack')) view.display.ack = elapsedSince(bubble.dataset.turnUiStartedAt);
      if (!currentLabel) currentLabel = { row, bubble, id: view.status.id };
      if (bubble.getAttribute('aria-labelledby') !== view.status.id) {
        bubble.setAttribute('aria-labelledby', view.status.id);
      }
      const phase = bubble.dataset.waitPhase;
      if (phase || !view.phase) show(view, phase || 'request');
      updateStatus(view, phases[view.phase]?.[2] || phases.request[2]);
      return view;
    } finally {
      try { observer.takeRecords?.(); } finally { syncingPending = false; }
    }
  }

  function elapsedSince(start) {
    return start && Number.isFinite(Number(start)) ? Math.max(0, Math.round(performance.now() - Number(start))) : null;
  }

  function boundedText(value, max = 160) {
    if (typeof value !== 'string') return null;
    const text = value.trim();
    return text ? text.slice(0, max) : null;
  }

  function boundedCount(value) {
    if (value == null || value === '') return null;
    const count = Number(value);
    return Number.isSafeInteger(count) && count >= 0 && count <= 1000000 ? count : null;
  }

  function boundedValue(value, depth = 0) {
    if (value == null || typeof value === 'boolean') return value;
    if (typeof value === 'number') return Number.isFinite(value) ? value : null;
    if (typeof value === 'string') return value.slice(0, 240);
    if (depth >= 3) return undefined;
    if (Array.isArray(value)) {
      return value.slice(0, 32).map(item => boundedValue(item, depth + 1)).filter(item => item !== undefined);
    }
    if (typeof value === 'object') {
      const copy = {};
      for (const [key, item] of Object.entries(value).slice(0, 32)) {
        if (!/^[A-Za-z0-9_.:-]{1,64}$/.test(key)) continue;
        const bounded = boundedValue(item, depth + 1);
        if (bounded !== undefined) copy[key] = bounded;
      }
      return copy;
    }
    return undefined;
  }

  function boundedBlockRows(value) {
    if (!Array.isArray(value)) return null;
    return value.slice(0, 32).map(row => {
      if (!row || typeof row !== 'object' || Array.isArray(row)) return null;
      const copy = {};
      for (const key of ['id', 'name', 'type', 'label', 'phase', 'status', 'state', 'reason']) {
        const text = boundedText(row[key], key === 'reason' ? 96 : 80);
        if (text) copy[key] = text;
      }
      const order = boundedCount(row.order);
      if (order !== null && order <= 1024) copy.order = order;
      const tookMs = boundedCount(row.tookMs);
      if (tookMs !== null && tookMs <= 3600000) copy.tookMs = tookMs;
      return copy.id || copy.name || copy.type || copy.label ? copy : null;
    }).filter(Boolean);
  }

  function mergeLiveBlocks(current, payload) {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
    const next = { ...(current || {}) };
    let changed = false;
    const rows = boundedBlockRows(Array.isArray(payload.blocks) ? payload.blocks : payload.transformerBlocks);
    if (rows) {
      next.blocks = rows;
      next.transformerBlocks = rows;
      changed = true;
    }
    const pipeline = payload.pipelineSnapshot || payload.pipeline;
    if (pipeline && typeof pipeline === 'object' && !Array.isArray(pipeline)) {
      next.pipelineSnapshot = boundedValue(pipeline);
      changed = true;
    }
    const trace = payload.traceSignal || payload.signal;
    if (trace && typeof trace === 'object' && !Array.isArray(trace)) {
      next.traceSignal = boundedValue(trace);
      changed = true;
    }
    const status = boundedText(payload.status) || boundedText(payload.streamStatus) || boundedText(payload.state)
      || boundedText(payload.type) || boundedText(payload.meta?.status) || boundedText(payload.meta?.streamStatus);
    if (status) {
      next.status = status;
      changed = true;
    }
    const seed = boundedText(payload.seed) || boundedText(payload.traceSignal?.requestIdHash)
      || boundedText(payload.signal?.requestIdHash) || boundedText(payload.turnId);
    if (seed) {
      next.seed = seed;
      changed = true;
    }
    const evidenceCount = boundedCount(payload.evidenceCount ?? payload.evidence?.length);
    if (evidenceCount !== null) {
      next.evidenceCount = evidenceCount;
      changed = true;
    }
    if (payload.ready === true || payload.final === true || payload.isFinal === true) {
      next.final = true;
      changed = true;
    }
    return changed ? next : null;
  }

  function observeBlocks(bubble, blockPayload) {
    if (!transcript.contains(bubble) || bubble.dataset.state !== 'pending') return;
    const view = pendingView(bubble);
    if (!view) return;
    const liveBlocks = mergeLiveBlocks(view.liveBlocks, blockPayload);
    if (!liveBlocks) return;
    view.liveBlocks = liveBlocks;
    try { window.AwxChatMechanismMap?.syncWaitCube?.(view.row, view); } catch {}
  }

  function observeDisplay(bubble, kind) {
    const view = turns.get(bubble);
    if (!view || (kind !== 'sources' && kind !== 'body')) return;
    if (kind === 'body') {
      view.bodyVisible = true;
      view.generationInterlude = false;
    }
    if (!view.attached && view.display[kind] == null) view.display[kind] = elapsedSince(bubble.dataset.turnUiStartedAt);
  }

  function presentSources(bubble, items) {
    if (!transcript.contains(bubble) || bubble.dataset.state !== 'pending') return;
    const view = pendingView(bubble);
    if (!view) return;
    const titles = [...new Set(items.slice(0, 8).map(item => window.ChatEvidenceGraph?.sourceLabel?.(item))
      .filter(Boolean))].slice(0, 3);
    view.preview.replaceChildren(...titles.map(title => {
      const item = document.createElement('li');
      item.textContent = title;
      return item;
    }));
    view.preview.hidden = titles.length === 0;
    if (titles.length) observeDisplay(bubble, 'sources');
  }

  function observeExecutionEvent(bubble, rawSignal) {
    if (!bubble || !transcript.contains(bubble)) return;
    const { ledger, added } = recordExecutionSignal(bubble, rawSignal);
    if (!ledger || !added) return;
    if (bubble.dataset.state === 'pending') {
      const view = pendingView(bubble);
      if (view) {
        syncLiveExecutionView(view, ledger);
        const latest = ledger.events[ledger.events.length - 1];
        if (latest?.narration && !(ledger.route === 'DIRECT_ANSWER' && latest.eventType === 'PLAN_UPDATED')) {
          recordStep(view, latest.narration);
        }
      }
    } else {
      const existing = stageSections.get(bubble);
      if (existing) renderCompletedExecutionLedger(existing, ledger, existing.lastSummary);
    }
  }

  function restoreExecutionEvents(bubble, events, meta = null) {
    if (!bubble) return;
    let ledger = Array.isArray(events) && events.length ? null : executionLedgers.get(bubble);
    let anyAdded = false;
    if (Array.isArray(events)) {
      for (const item of events.slice(0, 64)) {
        const res = recordExecutionSignal(bubble, item);
        if (res.ledger) ledger = res.ledger;
        if (res.added) anyAdded = true;
      }
    }
    if (meta && typeof meta === 'object') {
      ledger = ledger || getOrCreateExecutionLedger(bubble);
      const omitted = receiptCount(meta.omittedExecutionEventCount ?? meta.omittedCount);
      if (omitted != null && ledger.serverOmittedCount !== omitted) {
        ledger.serverOmittedCount = omitted;
        anyAdded = true;
      }
      if (typeof meta.terminalCause === 'string' && meta.terminalCause && ledger.terminalCause !== meta.terminalCause) {
        ledger.terminalCause = meta.terminalCause;
        ledger.terminalCategory = typeof meta.terminalCategory === 'string' ? meta.terminalCategory : null;
        anyAdded = true;
      }
    }
    if (!ledger || !anyAdded) return;
    if (bubble.dataset.state === 'pending') {
      const view = pendingView(bubble);
      if (view) syncLiveExecutionView(view, ledger);
    } else {
      const existing = stageSections.get(bubble);
      if (existing) renderCompletedExecutionLedger(existing, ledger, existing.lastSummary);
    }
  }

  function renderCompletedExecutionLedger(view, ledger, summary) {
    if (!view?.panel) return;
    const traceEvents = Array.isArray(summary?.executionTrace?.executionEvents)
      ? summary.executionTrace.executionEvents
      : (Array.isArray(summary?.executionEvents) ? summary.executionEvents : []);
    if (traceEvents.length > 0) {
      for (const ev of traceEvents) {
        const res = recordExecutionSignal(view.assistant, ev);
        if (res.ledger) ledger = res.ledger;
      }
    }
    const facts = summary?.executionTrace?.facts || {};
    const traceOmitted = receiptCount(facts['execution.events.omittedCount']);
    if (traceOmitted > 0) {
      ledger = ledger || getOrCreateExecutionLedger(view.assistant);
      ledger.serverOmittedCount = Math.max(Number(ledger.serverOmittedCount || 0), traceOmitted);
    }
    if (!ledger || (!ledger.events.length && !ledger.serverOmittedCount)) return;
    const digest = summarizeExecutionLedger(ledger);
    const silentDrop = facts['rag.lineage.silentDrop'] === true;
    const quietDirect = digest.route === 'DIRECT_ANSWER'
      && digest.operations.length === 0
      && digest.files.length === 0
      && digest.validations.length === 0
      && digest.searches === 0
      && !silentDrop
      && digest.omittedCount === 0;
    if (quietDirect) return;
    let section = view.panel.querySelector('[data-codex-mechanism-ledger]');
    if (!section) {
      section = document.createElement('dl');
      section.className = 'chat-codex-mechanism-ledger';
      section.dataset.codexMechanismLedger = '';
      if (view.execution?.parentElement === view.panel) view.execution.after(section);
      else view.panel.append(section);
    }
    section.replaceChildren();
    const searchNotices = ledger.events.filter(ev => ev.eventType === 'SEARCH_STARTED' && ev.narration)
      .map(ev => ev.narration).slice(-8);
    const notices = [...new Set([...searchNotices, digest.narration].filter(Boolean))];
    if (notices.length) {
      detailRow(section, '작업 당시 안내', notices);
    }
    if (digest.planRevision && digest.planRevision !== digest.narration) {
      detailRow(section, '근거 기반 계획 보강', [digest.planRevision]);
    }
    if (digest.adoptedActors.length > 0 || digest.retriedActors.length > 0 || digest.subtaskCounts.failed > 0) {
      const synthLines = [];
      if (digest.adoptedActors.length > 0) {
        synthLines.push(`채택한 결과: ${digest.adoptedActors.map(formatActorLabel).join(', ')}`);
      }
      if (digest.retriedActors.length > 0) {
        synthLines.push(`유효 결과 보존 후 재처리: ${digest.retriedActors.map(formatActorLabel).join(', ')}`);
      }
      if (digest.subtaskCounts.failed > 0) {
        synthLines.push(`미채택/실패 하위 작업: ${digest.subtaskCounts.failed}건`);
      }
      detailRow(section, '총괄 합성 요약', synthLines);
    }
    if (digest.actors.size > 0) {
      detailRow(section, '실행 주체별 상태', Array.from(digest.actors.entries()).map(([actorId, stateCode]) => {
        const searchUnresolved = actorId === 'retrieval:rag' && openRagStates.has(stateCode);
        const state = searchUnresolved ? '시작 기록 (종료 미관측)' : (lifecycleLabels.get(stateCode) || stateCode);
        return `${formatActorLabel(actorId)} · ${state}`;
      }));
    }
    if (digest.operations.length > 0) {
      detailRow(section, '도구·하위 에이전트 결과', digest.operations.slice(0, 8).map(op => {
        const parts = [formatActorLabel(op.actorId), lifecycleLabels.get(op.state) || op.state];
        if (op.evidenceCount != null && op.evidenceCount > 0) parts.push(`근거 ${op.evidenceCount}건`);
        if (op.durationMs != null) parts.push(formatLatency(op.durationMs));
        if (op.state === 'FAILED' && op.reasonCode) parts.push(`사유 ${op.reasonCode}`);
        return parts.filter(Boolean).join(' · ');
      }));
    }
    if (digest.files.length > 0) {
      detailRow(section, '검증된 파일 변경', digest.files.slice(0, 8).map(file => {
        if (file.preSha256 || file.postSha256) {
          const pre = file.preSha256 ? file.preSha256.slice(0, 8) : '신규';
          const post = file.postSha256 ? file.postSha256.slice(0, 8) : '변경';
          return `${file.targetPath} (${pre} → ${post})`;
        }
        return file.changeKind ? `${file.targetPath} (${file.changeKind})` : file.targetPath;
      }));
    }
    if (digest.validations.length > 0) {
      detailRow(section, '실행 검증 판정', digest.validations.slice(0, 4).map(v => {
        const parts = [formatActorLabel(v.actorId), v.verdict || (lifecycleLabels.get(v.state) || v.state)];
        if (v.durationMs != null) parts.push(formatLatency(v.durationMs));
        if (v.reasonCode && v.verdict !== 'PASS') parts.push(v.reasonCode);
        return parts.filter(Boolean).join(' · ');
      }));
    }
    if (typeof facts['rag.lineage.status'] === 'string') {
      const retrieved = receiptCountText(facts['rag.lineage.retrievedCount']);
      const gCount = receiptCount(facts['rag.lineage.graphRetrievedCount']) ?? 0;
      const gDeliv = receiptCount(facts['rag.lineage.graphDeliveredCount']) ?? 0;
      const prompt = receiptCountText(facts['rag.lineage.promptEvidenceCount']);
      const publicEvidence = receiptCountText(facts['finalAnswer.publicEvidenceCount']);
      const brokenStage = typeof facts['rag.lineage.firstBrokenStage'] === 'string' ? facts['rag.lineage.firstBrokenStage'] : null;
      const recoveryAct = typeof facts['rag.lineage.recoveryAction'] === 'string' ? facts['rag.lineage.recoveryAction'] : null;
      const lineageLines = [
        `탐색 ${retrieved}${gCount > 0 ? ` (GraphRAG ${gCount}건)` : ''} → 프롬프트 ${prompt} → 최종 출처 ${publicEvidence}${gDeliv > 0 ? ` (GraphRAG 반영 ${gDeliv}건)` : ''}`
      ];
      if (brokenStage && brokenStage !== 'NONE') {
        lineageLines.push(`최초 단절 단계: ${brokenStage}`);
      }
      if (recoveryAct && recoveryAct !== 'none') {
        lineageLines.push(`계보 복구·보류 조치: ${recoveryAct}`);
      }
      if (silentDrop) {
        lineageLines.push(`경고: 근거 계보 누락 (${facts['rag.lineage.dropReason'] || 'lineage_incomplete'})`);
      }
      detailRow(section, 'RAG·GraphRAG 근거 계보', lineageLines);
    }
    if (digest.omittedCount > 0) {
      detailRow(section, '기록 압축 안내', [`기록 압축으로 실행 이벤트 ${digest.omittedCount}건 생략`]);
    }
  }

  // Stream callbacks carry the assistant node which owns the event.
  function observe(bubble, code) {
    if (!transcript.contains(bubble) || bubble.dataset.state !== 'pending') return;
    const phase = observedPhases.get(code);
    const view = pendingView(bubble);
    if (!view) return;
    if (code === 'retrieval_completed_skipped') {
      view.retrievalSkipped = true;
      recordStep(view, '자료 확인 단계 생략');
    }
    const outcome = code.match(/^retrieval_completed_(ready|empty|partial)$/)?.[1];
    if (outcome) recordStep(view, searchOutcomes[outcome][1]);
    if (phase) {
      view.observed.add(phase);
      show(view, phase);
    }
    updateStatus(view, phases[view.phase]?.[2] || phases.request[2]);
  }

  // The trace UI invokes this optional hook with its validated public fields.
  // The completed-answer event is dispatched in the same final render only.
  function capture(assistant, summary) {
    if (!assistant?.matches?.('.message.assistant') || !transcript.contains(assistant)) return;
    if (completed.has(assistant)) {
      if (summary?.legacyUnobserved) return;
      const existing = stageSections.get(assistant);
      if (existing) {
        existing.legacyUnobserved = false;
        updateTraceSections(existing, summary);
      }
      return;
    }
    const view = turns.get(assistant);
    const startedAt = Number(assistant.dataset.streamStartedAt);
    const hasLiveClock = view && !view.attached && Number.isFinite(startedAt);
    const final = {
      assistant, summary, observed: view?.observed, display: hasLiveClock ? view.display : null,
      elapsed: hasLiveClock ? Math.max(0, Math.round(performance.now() - startedAt)) : null,
      firstAnswer: hasLiveClock && /^\d+$/.test(assistant.dataset.streamFirstAnswerMs || '')
        ? Number(assistant.dataset.streamFirstAnswerMs) : null
    };
    candidate = final;
    queueMicrotask(() => { if (candidate === final) candidate = null; });
  }

  function detailRow(list, label, lines) {
    lines = lines.filter(Boolean);
    if (!lines.length) return;
    const term = document.createElement('dt');
    term.textContent = label;
    const description = document.createElement('dd');
    for (const text of lines) {
      const line = document.createElement('span');
      line.textContent = text;
      description.append(line);
    }
    list.append(term, description);
    return description;
  }

  const factLabels = {
    'chat.subsystem.overallState': '전체 서브시스템 판정',
    'chat.subsystem.codexWebState': 'Codex 웹검색 상태',
    'chat.subsystem.legacyWebState': '기존 웹검색 상태',
    'chat.subsystem.vectorRagState': '내부 Vector RAG 상태',
    'chat.subsystem.graphRagState': 'Graph RAG 상태',
    'chat.subsystem.agentOrchState': '에이전트 오케스트레이션 상태',
    'chat.subsystem.codexReason': 'Codex 상세 사유',
    'chat.subsystem.legacyReason': '기존 웹 상세 사유',
    'chat.evidence.deliveryState': '근거 전달 상태',
    'rag.attribution.contributingLanes': '근거 기여 레인',
    'rag.dynamic.route': '동적 라우팅 경로',
    'rag.dynamic.routeReason': '동적 라우팅 사유',
    'rag.dynamic.searchCalls': '동적 검색 호출 수',
    'rag.dynamic.comparisonEvidenceRecovered': '누락된 비교 대상의 근거 추가',
    'web.codex.control': 'Codex 검색 제어',
    'web.codex.mode': 'Codex 검색 모드',
    'web.codex.invoked': 'Codex 검색 기동',
    'web.codex.searchCallObserved': 'Codex 실제 검색 관측',
    'web.codex.sourcesCount': 'Codex 원시 후보 수',
    'web.codex.afterFilterCount': 'Codex 관련 필터 통과 수',
    'web.codex.contributedCount': 'Codex 병합 채택 수',
    'web.codex.rescuedLegacyFailure': '기존 검색 실패 보완',
    'chat.search.autoDecision.initialWeb': '초기 웹 검색 결정',
    'chat.search.autoDecision.source': '검색 판단 근거',
    'chat.search.autoDecision.depth': '탐색 깊이',
    'chat.search.autoDecision.vectorFirst': '저장 자료 우선 확인',
    'chat.search.autoDecision.vectorCovered': '저장 자료로 근거 충족',
    'chat.search.autoDecision.vectorGapSearch': '자료 부족 후 웹 탐색',
    'chat.search.autoDecision.webVerification': '웹 근거 교차검증 시작 신호',
    'chat.citableAlias.initialPromotionReason': '첫 근거 승격 결과',
    'chat.citableAlias.attempted': '추가 검색 시도',
    'chat.citableAlias.lastSkipReason': '추가 검색 생략 사유',
    'chat.citableAlias.repromotions': '근거 재평가 횟수',
    'chat.citableAlias.lastOutcome': '근거 재평가 결과',
    'chat.jev.main.reason': 'JEV 판정 결과',
    'webSearch.providerPreference': '우선 검색 제공자',
    'executionMode.httpAttempts': '웹 HTTP 호출 예약 수',
    requestedModel: '요청 모델', observedModel: '실제 모델', observedProvider: '응답 제공자',
    routeId: '모델 경로', 'llm.route': '라우팅 결정', observedReason: '모델 관측 사유',
    'answer.mode': '응답 모드', 'orch.mode': '오케스트레이션 모드',
    fallbackCount: '폴백 횟수', fallbackReason: '폴백 사유',
    'executionMode.effective': '적용된 실행 전략', 'executionMode.reason': '전략 사유',
    'selfask.safetyGate.detail': '추가 검색 제한 사유',
    'prompt.outputDepth': '초안 프롬프트 설명 수준', 'prompt.targetOutputTokens': '초안 프롬프트 출력 목표 토큰',
    ragUsed: '웹·내부 검색 근거 사용 집계', 'prompt.memoryPresent': '메모리 포함', 'prompt.historyRendered': '대화 이력 포함',
    'extremez.execute.activated': 'Extreme Z 실행', 'extremez.execute.skipped': 'Extreme Z 생략',
    'extremez.execute.reason': 'Extreme Z 사유', 'guard.action': '가드레일 조치',
    'guard.final.action': '최종 가드레일', 'guard.degradedToEvidence': '근거만 반환',
    'finalAnswer.releaseAllowed': '답변 공개 허용', 'finalAnswer.releaseStatus': '최종 공개 상태',
    'finalAnswer.releaseReason': '공개 또는 보류 사유', 'finalAnswer.verificationStatus': '근거 검증',
    'finalAnswer.releaseDetail': '부분 답변 보류 상세', 'finalAnswer.presentationHeld': '화면 본문 보류',
    'finalAnswer.presentationReason': '화면 표시 판정',
    'factVerifier.corrective.attempts': '교정·재검사 시도',
    'factVerifier.corrective.firstStage': '교정 시작 단계',
    'factVerifier.corrective.firstReason': '교정 시작 사유',
    'factVerifier.corrective.stopReason': '교정·재검사 결과',
    'factVerifier.meta.status': '출처 의미 검증 판정',
    'factVerifier.terminalStage': '검증 종료 단계', 'factVerifier.terminalReason': '검증 종료 결과',
    'claimVerifier.judge.disabledReason': '주장 판정 미완료 사유',
    'topicCarry.resolvedSubjectHash': '후속 주제 식별값', 'topicCarry.resolvedSubjectLen': '후속 주제 길이',
    'finalAnswer.evidenceReleaseState': '근거 공개 상태', 'prompt.citableEvidenceCount': '프롬프트 인용 가능 근거',
    'finalAnswer.publicEvidenceCount': '답변에 공개한 근거',
    'chat.llm.authOnly': 'OAuth 전용 실행',
    'chat.llm.oauthTransports': 'OAuth 요청 전송',
    'chat.llm.oauthResponses': 'OAuth 응답 수신',
    'chat.llm.rejectedTransports': '전송 전 차단된 비OAuth 호출',
    'chat.llm.oauth.draft': 'OAuth 답변 생성', 'chat.llm.oauth.verification': 'OAuth 사실 검증',
    'chat.llm.oauth.query': 'OAuth 검색 질의', 'chat.llm.oauth.expansion': 'OAuth 검색 확장',
    'chat.llm.oauth.context': 'OAuth 대화 컨텍스트',
    'chat.llm.oauth.repair': 'OAuth 답변 복구', 'chat.llm.oauth.other': 'OAuth 기타 호출',
    'chatgpt.oauth.generation.effortRequested': '요청한 추론 강도',
    'chatgpt.oauth.generation.effortSent': '공급자에 전송한 추론 강도',
    'chatgpt.oauth.generation.effortEchoed': '공급자 응답에서 추론 강도 확인',
    'prompt.webCount': '웹 맥락 항목', 'prompt.ragCount': 'RAG 맥락 항목',
    'prompt.localDocsCount': '로컬 문서 맥락 항목',
    'web.evidenceSupplier.priorEvidenceReused': '이전 웹 근거 재사용',
    'web.evidenceSupplier.priorEvidenceCount': '이전 턴에서 가져온 웹 자료',
    'chat.search.autoDecision.reason': '자동 검색 결정 사유', 'queryTransformer.reason': '질의 변환 생략 사유',
    'chatApi.web.prefetch.stream.providerQueryHash': '검색어 식별값',
    'chatApi.web.prefetch.stream.providerQueryLength': '검색어 길이',
    'web.await.events.count': '검색 대기 기록 수', 'web.await.events.nonOk.count': '비정상 검색 대기 기록 수',
    'tool.invoke.receiptCount': '도구 호출 기록 수',
    'execution.events.count': '실행 이벤트 기록 수',
    'rag.lineage.retrievedCount': '탐색 단계 확보 근거 수',
    'rag.lineage.graphRetrievedCount': 'GraphRAG 확보 근거 수',
    'rag.lineage.promptEvidenceCount': '프롬프트 전달 근거 수',
    'rag.lineage.silentDrop': '근거 전달 누락 감지',
    'rag.lineage.graphDropped': 'GraphRAG 근거 누락 감지',
    'rag.lineage.status': '근거 계보 판정',
    'rag.lineage.dropReason': '근거 누락 사유',
    'timeBudget.policy.decision': '시간 예산 판단',
    'timeBudget.policy.causeClass': '예산 원인 분류',
    'timeBudget.policy.pivotReason': '예산 판단 사유',
    'timeBudget.policy.elapsedMs': '정책 관측 경과 (ms)',
    'timeBudget.policy.budgetMs': '상위 허용 예산 (ms)',
    'timeBudget.policy.remainingMs': '남은 시간 예산 (ms)',
    'timeBudget.policy.reserveMs': '응답·검증 예약 (ms)',
    'timeBudget.policy.cumulativeWorkMs': '병렬 누적 투입 (ms)',
    'timeBudget.policy.routePath': '실제 탐색 경로',
    'timeBudget.policy.duplicateRewardSuppressed': '중복 보상 산정 억제',
    inputTokens: '제공자가 보고한 입력 토큰', outputTokens: '제공자가 보고한 출력 토큰',
    totalTokens: '제공자가 보고한 전체 토큰', serverElapsedMs: '서버에서 답변 준비까지 (ms)'
  };
  const rowLabels = {
    seq: '순서', stage: '단계', step: '처리', component: '구성 요소', status: '상태', durationMs: '소요 (ms)',
    returnedCount: '반환', queryHash: '검색어 식별값', queryLen: '검색어 길이', failureAction: '실패 조치',
    reason: '사유', engine: '엔진', cause: '원인', outcome: '결과', waitedMs: '대기 (ms)',
    timeoutMs: '제한 (ms)', resultCount: '결과 수', httpStatus: 'HTTP 상태', tool: '도구',
    provider: '제공자', requestCount: '호출 수', requestCountScope: '호출 수 범위', latencyMs: '소요 (ms)', failureReason: '실패 사유',
    fallbackReason: '폴백 사유', cacheHit: '캐시 사용', clientAttemptObserved: '클라이언트 호출 관측',
    providerReceiptObserved: '제공자 응답 수신', receiptScope: '영수증 범위', receiptKind: '영수증 종류',
    countScope: '카운트 범위', sequence: '순서', lane: '라우팅 단계',
    nativeMode: 'Codex 검색 모드', nativeSearchCompleted: 'Codex 검색 완료 관측',
    delegationReason: 'Codex 조사 요청 사유',
    researchTaskHash: 'Codex 조사 과제 식별값',
    afterFilterCount: '관련 근거 수', contributionCount: '후속 검증에 전달한 근거 수', nativeInputTokens: 'CLI 보고 입력 토큰',
    nativeOutputTokens: 'CLI 보고 출력 토큰', nativeCachedInputTokens: 'CLI 보고 캐시 입력 토큰',
    terminal: '종료 상태', failureClass: '실패 분류', attemptObserved: '호출 관측',
    deliveryObserved: '응답 관측', observedAtElapsedMs: '관측 시간 (ms)'
  };

  function labeledValues(values, labels) {
    return Object.entries(labels).flatMap(([key, name]) => {
      const value = values?.[key];
      if (value === 'not_run' && values?.['factVerifier.corrective.attempts'] === 0
          && (key === 'factVerifier.corrective.firstStage' || key === 'factVerifier.corrective.firstReason')) {
        return [name + ' 미실행'];
      }
      if (typeof value === 'boolean') return [name + ' ' + (value ? '예' : '아니요')];
      if (Number.isSafeInteger(value) && value >= 0) return [name + ' ' + value.toLocaleString('ko-KR')];
      if (typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.,:/+@-]{0,79}$/.test(value)) {
        return [name + ' ' + value];
      }
      return [];
    });
  }

  function formatRetrievalOrder(row) {
    const lanes = { WEB: '웹', KG: '그래프', VECTOR: '벡터' };
    const origins = { fixed_chain: '고정 체인', order_service: '검색 순서 결정',
      explicit_override: '순서 재지정', default_fallback: '기본 순서 복구' };
    const origin = Object.hasOwn(origins, row?.origin) ? origins[row.origin] : '';
    if (!origin || !Array.isArray(row.plan) || !Array.isArray(row.handlerStarts)) return '';
    const format = order => order.length === 0 ? '없음' : order.map(lane => lanes[lane]).join(' → ');
    if ([row.plan, row.handlerStarts].some(order =>
      order.length > 3 || !order.every(lane => Object.hasOwn(lanes, lane)))) return '';
    const planLabel = row.origin === 'fixed_chain' ? '구성 순서 ' : '결정 순서 ';
    return origin + ' · ' + planLabel + format(row.plan) + ' · 실제 시작 ' + format(row.handlerStarts)
      + (row.earlyStopped === true ? ' · 조기 종료' : '');
  }

  function computeBodyCitations(assistant) {
    if (window.ChatEvidenceGraph?.view?.(assistant)?.status !== 'ready') return null;
    const body = assistant?.matches?.('.chat-answer-body') ? assistant : assistant?.querySelector?.('.chat-answer-body');
    return body ? body.querySelectorAll('.answer-citation').length : null;
  }

  const relationTypes = Object.freeze({
    DATE_MENTION_ORDER: '언급된 날짜의 순서', RELATED: '어휘가 겹치는 단서',
    POTENTIAL_CONFLICT: '상충 가능성', OPEN_LINK: '연결 미확인', TWO_HOP: '중간 단서를 거친 연결 후보'
  });

  function renderRelationConnections(description, facts, assistant, provenance) {
    const sources = new Set((provenance?.sources || [])
      .filter(source => source.cited && !source.ambiguous).map(source => source.marker));
    for (let index = 1; index <= 4; index++) {
      const value = facts['relationReasoning.connection' + index];
      if (typeof value !== 'string') continue;
      const [type, ...markers] = value.split(':');
      if (!Object.hasOwn(relationTypes, type) || markers.length !== (type === 'TWO_HOP' ? 3 : 2)
          || !markers.every(marker => /^(?:[UP][1-9]|[WVD][1-9][0-9]?)$/.test(marker))) continue;
      const row = document.createElement('div');
      row.className = 'chat-relation-connection';
      const label = document.createElement('span');
      label.textContent = relationTypes[type];
      row.append(label);
      markers.forEach((marker, position) => {
        if (position) row.append(document.createTextNode(' → '));
        const linked = sources.has(marker) && typeof window.ChatEvidenceGraph?.revealCitation === 'function';
        const node = document.createElement(linked ? 'button' : 'span');
        node.textContent = '[' + marker + ']';
        if (linked) {
          node.type = 'button';
          node.setAttribute('aria-label', '이 답변에서 출처 ' + marker + ' 보기');
          node.addEventListener('click', () => window.ChatEvidenceGraph.revealCitation(assistant, marker));
        }
        row.append(node);
      });
      description.append(row);
    }
  }

  function updateTraceSections(view, summary) {
    updatePlanStages(view, summary.planStages);
    if (!view) return;
    summary = summary || {};
    view.lastSummary = summary;
    if (!view.legacyUnobserved && window.AwxChatMechanismProjection?.buildMechanismProjection) {
      summary.mechanismProjection = window.AwxChatMechanismProjection.buildMechanismProjection(
        summary.mechanismProjection, summary, summary,
        { restored: Boolean(view.restored), bodyCitations: computeBodyCitations(view.assistant) }
      );
    }
    updateTimeline(view, summary);
    renderCompletedExecutionLedger(view, executionLedgers.get(view.assistant), summary);
    updateSummaryBadges(view, summary);
    window.AwxChatMechanismMap?.syncAnswerMap?.(view.assistant, view, summary, {
      restored: Boolean(view.restored), legacyUnobserved: Boolean(view.legacyUnobserved)
    });
    const count = summary['prompt.citableEvidenceCount'];
    const label = count == null ? '' : '프롬프트 인용 가능 근거 ' + Number(count).toLocaleString('ko-KR') + '건';
    view.reflectedCitable.textContent = label || '인용 가능한 근거 미관측';
    view.citableBadge.textContent = label;
    view.citableBadge.hidden = !label;
    view.modelBadge.textContent = summary.observedModel ? '응답 모델 ' + summary.observedModel : '';
    view.modelBadge.hidden = !summary.observedModel;
    const receipt = summary.executionTrace;
    const provenance = window.ChatEvidenceGraph?.view?.(view.assistant);
    if (!receipt?.facts || (view.receipt === receipt && view.traceEvidence === summary.traceEvidence
        && view.provenance === provenance)) return;
    view.receipt = receipt;
    view.traceEvidence = summary.traceEvidence;
    view.provenance = provenance;
    const list = view.execution;
    list.replaceChildren();
    detailRow(list, '서버 실행 기록', labeledValues(receipt.facts, factLabels));
    const subsystemLines = [
      ['전체', 'chat.subsystem.overallState'],
      ['Codex웹', 'chat.subsystem.codexWebState'],
      ['기존웹', 'chat.subsystem.legacyWebState'],
      ['VectorRAG', 'chat.subsystem.vectorRagState'],
      ['GraphRAG', 'chat.subsystem.graphRagState'],
      ['상위 오케스트레이션 판정', 'chat.subsystem.agentOrchState'],
      ['근거전달', 'chat.evidence.deliveryState']
    ].flatMap(([label, key]) => {
      const value = receipt.facts[key];
      return typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_,.-]{0,79}$/.test(value)
        ? [`${label}: ${value}`] : [];
    });
    detailRow(list, '6종 서브시스템 상태', subsystemLines);
    detailRow(list, '근거 기여 경로', summary.mechanismProjection?.subsystems?.contributingLanes || []);
    if (receipt.facts['chat.subsystem.legacyReason'] === 'TIMEOUT_OR_BUDGET') {
      detailRow(list, '기존 웹 검색 사유', ['대기 시간 또는 검색 예산 한도']);
    }
    detailRow(list, '내부 에이전트 검증', labeledValues(receipt.facts, {
      'rag.dynamic.agentCalls': '검증기 호출 횟수',
      'chat.agentOrch.executedAgents': '실행한 검증 에이전트',
      'chat.agentOrch.stage': '검증 단계',
      'chat.agentOrch.verifyVerdict': '검증기 판정',
      'chat.agentOrch.synergyApplied': '교차검증 적용',
      'chat.agentOrch.roleSwapReason': '제한 사유',
      'chat.agentOrch.cooldownNonRetryable': '재시도 제한'
    }));
    detailRow(list, '검증 및 공개 판정', labeledValues(receipt.facts, {
      'finalAnswer.verificationStatus': '주장 검증',
      'finalAnswer.evidenceReleaseState': '요청된 근거 확인',
      'finalAnswer.releaseStatus': '답변 공개',
      'finalAnswer.releaseReason': '공개 판정 사유'
    }));
    const budgetPolicyLines = labeledValues(receipt.facts, {
      'timeBudget.policy.decision': '판단',
      'timeBudget.policy.causeClass': '원인',
      'timeBudget.policy.pivotReason': '사유',
      'timeBudget.policy.elapsedMs': '경과(ms)',
      'timeBudget.policy.budgetMs': '예산(ms)',
      'timeBudget.policy.remainingMs': '잔여(ms)',
      'timeBudget.policy.reserveMs': '예약(ms)',
      'timeBudget.policy.cumulativeWorkMs': '누적작업(ms)',
      'timeBudget.policy.routePath': '경로',
      'timeBudget.policy.duplicateRewardSuppressed': '중복보상억제'
    });
    if (budgetPolicyLines.length > 0) {
      detailRow(list, '시간 예산 및 경로 판단', budgetPolicyLines);
    }
    const promoted = receipt.facts['rag.evidence.promotion.promotedCount'];
    const citable = receipt.facts['rag.evidence.promotion.distinctCitableLocatorCount'];
    const localDocs = receipt.facts['prompt.localDocsCount'];
    const mediaFrames = receipt.facts['attachment.media.frameCount'];
    const verification = [[citable, '고유 인용 위치'], [promoted, '승격 근거'],
      [localDocs, '프롬프트의 로컬 문서'], [mediaFrames, '모델 경로에 전달한 첨부 프레임']]
      .flatMap(([value, label]) => Number.isSafeInteger(value) && value >= 0 ? [`${label} ${value}건`] : []);
    if (receipt.facts['rag.evidence.promotion.evidenceGatePassed'] === false) verification.push('본문 커버리지 조건 미충족');
    if (receipt.facts['rag.evidence.promotion.citationGateMinPassed'] === false) verification.push('최소 인용 조건 미충족');
    detailRow(list, '근거 승격 및 첨부 전달', verification);
    const retrievalOrders = receipt.facts['retrieval.order.executions'];
    if (Array.isArray(retrievalOrders)) {
      detailRow(list, '검색 실행 순서', retrievalOrders.slice(0, 4).map(formatRetrievalOrder).filter(Boolean));
    }
    if (receipt.facts['relationReasoning.status'] === 'graph_prepared') {
      const hypotheses = new Map([
        ['POSSIBLE_LINK_NEEDS_DIRECT_EVIDENCE', '직접 연결 가능성 · 직접 근거 필요'],
        ['SHARED_FACTOR_NEEDS_EVIDENCE', '공통 요인 가능성 · 추가 근거 필요'],
        ['INDEPENDENT_EVENTS_ALTERNATIVE', '서로 독립적인 사건일 가능성 · 대안']
      ]);
      const count = receipt.facts['relationReasoning.nodeCount'];
      const edges = receipt.facts['relationReasoning.edgeCount'];
      const lines = [];
      if (Number.isInteger(count) && count >= 0 && count <= 16 &&
          Number.isInteger(edges) && edges >= 0 && edges <= 12) {
        lines.push('관계 입력 준비 · 표시 가능한 전제·근거 ' + count + '개 · 연결 ' + edges + '개');
      }
      const duration = formatLatency(receipt.facts['relationReasoning.preparationMillis']);
      if (duration) lines.push('관계 분석 준비 ' + duration);
      const connections = document.createElement('dd');
      renderRelationConnections(connections, receipt.facts, view.assistant, provenance);
      if (lines.length || connections.childElementCount) {
        const description = detailRow(list, '관계 검토 단서', lines.length ? lines : ['이 답변에서 기록된 연결 후보']);
        description.append(...Array.from(connections.children));
      }
      detailRow(list, '검토 가능한 가설 유형', [1, 2, 3]
        .map(index => hypotheses.get(receipt.facts['relationReasoning.hypothesis' + index])));
    }
    const relationSearchOutcomes = new Map([
      ['FOUND', '후보 자료 수신'], ['EMPTY', '새 후보 자료 없음'],
      ['UNAVAILABLE', '검색 경로 이용 불가'], ['DEADLINE', '시간 한도 또는 취소']
    ]);
    const relationSearch = [];
    for (const [direction, label] of [['supportSearch', '지지 근거 탐색'], ['refuteSearch', '반박 근거 탐색']]) {
      const outcome = relationSearchOutcomes.get(receipt.facts['relationReasoning.' + direction]);
      if (outcome) relationSearch.push(label + ' · ' + outcome);
    }
    if (relationSearch.length) {
      const duration = formatLatency(receipt.facts['relationReasoning.searchMillis']);
      if (duration) relationSearch.push('후속 검색 ' + duration);
      detailRow(list, '관계 후속 검색', relationSearch);
    }
    const searchProjection = window.AwxChatMechanismProjection;
    const web = summary.mechanismProjection?.lanes?.web;
    if (web?.observationNote) detailRow(list, '검색 기록 상태', [web.observationNote]);
    for (const [key, label, limit] of [['stages', '단계 및 분기', 20], ['searches', '검색 처리', 12],
      ['tools', '도구 호출', 8], ['modelAttempts', '모델 호출 경로', 8]]) {
      if (!Array.isArray(receipt[key])) continue;
      if (key === 'searches' && web?.authoritative && searchProjection?.describeSearchRow) {
        const counted = web.rows.map(row => {
          const { provider, text } = searchProjection.describeSearchRow(row);
          return provider + ' · ' + text + (row.httpStatus ? ' · HTTP ' + row.httpStatus : '');
        });
        const related = receipt.searches.filter(row => !searchProjection.isProviderSearchRow(row)).slice(0, limit);
        detailRow(list, label, [...counted, ...related.map(row => formatSearchReceiptRow(row))]);
      } else {
        detailRow(list, label, receipt[key].slice(0, limit)
          .map(row => key === 'searches' ? formatSearchReceiptRow(row) : labeledValues(row, rowLabels).join(' · ')));
      }
    }
    const evidence = Array.isArray(summary.traceEvidence) ? summary.traceEvidence : [];
    detailRow(list, '응답에 연결된 근거', evidence.filter(item => /^[A-Z]\d{1,6}$/.test(item?.marker || ''))
      .map(item => {
        const title = window.ChatEvidenceGraph?.sourceLabel?.(item)?.slice(0, 160);
        return '[' + item.marker + '] ' + (title || '출처 제목 미제공');
      }));
    if (list.childElementCount > 0) view.panel.append(list);
  }

  function updateSummaryBadges(view, summary) {
    const facts = summary.executionTrace?.facts;
    const strategy = summary.executionMode?.effective ?? facts?.['executionMode.effective'];
    const fallback = Number.isSafeInteger(facts?.fallbackCount) && facts.fallbackCount > 0;
    const evidenceFallback = facts?.['answer.mode'] === 'FALLBACK_EVIDENCE';
    const release = String(facts?.['finalAnswer.releaseStatus'] || '').toUpperCase();
    const held = facts?.['finalAnswer.presentationHeld'] === true || facts?.['finalAnswer.releaseAllowed'] === false
      || ['HOLD', 'WITHHELD', 'REJECT'].includes(release);
    const degraded = facts?.['guard.degradedToEvidence'] === true;
    const searches = summary.executionTrace?.searches;
    const searchFailed = Array.isArray(searches) && searches.some(row => {
      const scope = receiptScope(row);
      return (scope === 'provider' || scope === 'unknown')
        && /^(?:HTTP_5[0-9]{2}|HTTP_ERROR|EXCEPTION|ERROR|FAILED|FAILURE|TIMEOUT)$/.test(row?.outcome || row?.status || '');
    });
    const methodFailed = Array.isArray(searches) && searches.some(row => receiptScope(row) === 'method'
      && ['PROVIDER_ERROR', 'PARSE_ERROR', 'TRANSFORM_ERROR', 'ITEM_MAPPING_ERROR', 'TIMEOUT_OR_BUDGET'].includes(row?.failureReason));
    const providerHit = Array.isArray(searches) && searches.some(row => {
      const scope = receiptScope(row);
      return ['provider', 'filter', 'cache'].includes(scope)
        && (firstReceiptCount(row, ['returnedCount', 'rawCount', 'rawSize', 'parsedCount']) > 0 || receiptCount(row.afterFilterCount) > 0);
    });
    const promptWebCount = receiptCount(facts?.['prompt.webCount']);
    const citableCount = receiptCount(facts?.['prompt.citableEvidenceCount']);
    const publicEvidenceCount = receiptCount(facts?.['finalAnswer.publicEvidenceCount']);
    const verificationStatus = typeof facts?.['finalAnswer.verificationStatus'] === 'string'
      ? facts['finalAnswer.verificationStatus'].toLowerCase() : '';
    const searchSucceeded = providerHit || (promptWebCount ?? 0) > 0 || (citableCount ?? 0) > 0;
    const citationLinkIncomplete = searchSucceeded && publicEvidenceCount === 0 && verificationStatus === 'pass';
    const verificationIncomplete = !held && verificationStatus !== 'partial'
      && searchSucceeded && publicEvidenceCount === 0 && !citationLinkIncomplete
      && (facts?.['finalAnswer.releaseStatus'] === 'UNVERIFIED'
        || facts?.['finalAnswer.releaseStatus'] === 'REJECT'
        || ['partial', 'insufficient', 'unknown', 'fail_soft', 'rejected', 'inconsistent'].includes(verificationStatus));
    const verifiedComplete = !held && searchSucceeded && publicEvidenceCount > 0
      && facts?.['finalAnswer.releaseStatus'] === 'APPROVE' && verificationStatus === 'pass';
    const noticeCode = facts?.['timeBudget.policy.userNoticeCode'];
    const incompatibleNotice = ['EVIDENCE_READY', 'LOW_MARGINAL_GAIN_ANSWER'].includes(noticeCode)
      && (release === 'UNVERIFIED'
        || ['insufficient', 'unknown', 'fail_soft', 'rejected', 'inconsistent', 'not_run'].includes(verificationStatus));
    const partial = !held && verificationStatus === 'partial';

    const compression = summary.memoryCompression;
    const lineageDrop = facts?.['rag.lineage.silentDrop'] === true;
    const ledgerDigest = typeof summarizeExecutionLedger === 'function' && typeof executionLedgers !== 'undefined'
      ? summarizeExecutionLedger(executionLedgers.get(view.assistant))
      : { operations: [], files: [] };
    const badges = [
      [strategy === 'STRIKE', '빠른 경로', 'strike'],
      [strategy === 'SELF_ASK', '추가 확인 전략', ''],
      [facts?.['extremez.execute.activated'] === true, 'Extreme Z 실행', ''],
      [fallback, '모델 폴백 ' + facts?.fallbackCount + '회', 'bypass'],
      [evidenceFallback, '근거 폴백', 'strike'],
      [degraded && !evidenceFallback, '근거만 반환', 'bypass'],
      [held, '답변 보류', 'strike'],
      [lineageDrop, '근거 계보 누락 감지', 'bypass'],
      [ledgerDigest.operations.length > 0, '도구·에이전트 실행 ' + ledgerDigest.operations.length + '건', ''],
      [ledgerDigest.files.length > 0, '파일 변경 ' + ledgerDigest.files.length + '건', ''],
      [citationLinkIncomplete, '검색 자료 확보 · 출처 연결 미완료', 'bypass'],
      [verificationIncomplete, '검색 자료 확보 · 답변 검증 미완료', 'bypass'],
      [verifiedComplete, '검색 근거 검증 완료', ''],
      [searchFailed, '검색 호출 실패', 'bypass'],
      [methodFailed, '검색 메서드 실패', 'bypass'],
      [summary.vectorSearchOutcome === 'MATCHES', '벡터 검색 · 후보 확인', ''],
      [summary.vectorSearchOutcome === 'EMPTY', '벡터 검색 · 채택 후보 없음', ''],
      [compression, '기억 압축', 'compression'],
      [summary.documentCompression, '검색 문서 압축', 'compression'],
      [partial, '일부 내용만 확인했습니다.', 'bypass'],
      [!held && !partial && !incompatibleNotice && Object.hasOwn(SERVER_BUDGET_NOTICES, noticeCode),
        SERVER_BUDGET_NOTICES[noticeCode], noticeCode === 'BUDGET_REACHED_PARTIAL' ? 'bypass' : '']
    ];
    view.badges.replaceChildren();
    for (const [observed, text, tone] of badges) {
      if (!observed) continue;
      const badge = document.createElement('span');
      badge.className = 'chat-trace-badge';
      if (tone) badge.dataset.traceTone = tone;
      badge.textContent = text;
      view.badges.append(badge);
    }
    const attention = held || degraded || fallback || evidenceFallback || searchFailed || methodFailed
      || verificationIncomplete || citationLinkIncomplete || lineageDrop;
    view.panel.classList.toggle('chat-mechanism-attention', attention);
    if (!view.restored && !view.disclosureSet && attention) {
      view.disclosureSet = true;
      view.panel.open = true;
    }
  }

  function showMechanism(event) {
    const final = candidate;
    candidate = null;
    if (final) renderMechanism(final, event.detail?.evidenceCount);
  }

  function restore(assistant, summary, rebind = false) {
    if (rebind) {
      window.AwxChatMechanismMap?.cleanupAnswerMap?.(assistant);
      stageSections.get(assistant)?.panel.remove();
      stageSections.delete(assistant);
      completed.delete(assistant);
      if (candidate?.assistant === assistant) candidate = null;
    }
    renderMechanism({ assistant, summary, observed: null, elapsed: null, firstAnswer: null, restored: true }, null);
  }

  function updatePlanStages(view, stages) {
    if (!view) return;
    const lines = window.AwxChatTraceUi?.planStageLines(stages) || [];
    if (!lines.length) return;
    const { panel, section, badge } = view;
    badge.textContent = lines.length === 1 ? lines[0] : '단계 관측 ' + lines.length + '개';
    if (!badge.parentElement) panel.querySelector('summary')?.append(badge);
    section.replaceChildren();
    detailRow(section, '계획 단계 관측', lines);
    if (!section.parentElement) panel.append(section);
  }

  function formatLatency(ms) {
    if (!Number.isFinite(ms) || ms < 0) return null;
    if (ms >= 1000) {
      const sec = (ms / 1000).toFixed(2).replace(/\.?0+$/, '');
      return `${sec}초 (${ms.toLocaleString('ko-KR')} ms)`;
    }
    return `${ms.toLocaleString('ko-KR')} ms`;
  }

  const searchScopeLabels = {
    provider: '제공자 응답', filter: '제공자 필터', method: '검색 메서드',
    await: '검색 대기', cache: '캐시', native: 'Codex 검색', unknown: '관측 범위 미확인'
  };

  function safeReceiptToken(value) {
    return typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$/.test(value) ? value : null;
  }

  function receiptCount(value) {
    if (typeof value === 'string' && /^(0|[1-9][0-9]{0,6})$/.test(value)) value = Number(value);
    return Number.isSafeInteger(value) && value >= 0 && value <= 1000000 ? value : null;
  }

  function firstReceiptCount(row, keys) {
    for (const key of keys) {
      const count = receiptCount(row?.[key]);
      if (count != null) return count;
    }
    return null;
  }

  function receiptCountText(value, unit = '건') {
    const count = receiptCount(value);
    return count == null ? '미관측' : count.toLocaleString('ko-KR') + unit;
  }

  function receiptProvider(row) {
    const raw = safeReceiptToken(row?.provider) || safeReceiptToken(row?.engine);
    if (!raw) return null;
    const lower = raw.toLowerCase();
    if (lower.includes('brave')) return 'Brave';
    if (lower.includes('naver')) return 'Naver';
    if (lower.includes('exa')) return 'Exa';
    if (lower.includes('codex')) return 'Codex';
    if (lower === 'openai') return 'OpenAI';
    return raw;
  }

  function receiptScope(row) {
    const explicit = [row?.receiptScope, row?.receiptKind, row?.countScope, row?.requestCountScope]
      .map(safeReceiptToken).find(Boolean);
    if (explicit) {
      const kind = explicit.toLowerCase();
      if (kind.includes('provider_search_method') || kind.includes('adapter_method') || kind.includes('method')) return 'method';
      if (kind.includes('await') || kind.includes('wait')) return 'await';
      if (kind.includes('cache')) return 'cache';
      if (kind.includes('native') || kind.includes('codex')) return 'native';
      if (kind.includes('filter')) return 'filter';
      if (kind.includes('single_response') || kind.includes('provider_response') || kind.includes('wire') || kind.includes('http')) return 'provider';
    }
    if (row?.nativeMode || row?.researchTaskHash) return 'native';
    if (row?.cacheHit === true && row?.clientAttemptObserved !== true) return 'cache';
    if (Object.hasOwn(row || {}, 'clientAttemptObserved') || Object.hasOwn(row || {}, 'providerReceiptObserved')) return 'provider';
    if (Object.hasOwn(row || {}, 'waitedMs') || Object.hasOwn(row || {}, 'timeoutMs') || Object.hasOwn(row || {}, 'engine')) return 'await';
    return 'unknown';
  }

  function receiptOutcome(row) {
    const outcome = safeReceiptToken(row?.outcome);
    if (!outcome) return null;
    const labels = {
      OK: '검색 완료', TRUE_ZERO: '제공자 결과 0건', FILTER_ZERO: '필터 후 0건', ZERO: '결과 0건',
      CACHE_HIT: '캐시 사용', SKIPPED: '검색 미실행', NOT_RUN: '실행 안 함', not_run: '실행 안 함',
      FAIL_SOFT: '검색 오류', ERROR: '검색 오류', FAILED: '검색 실패', FAILURE: '검색 실패',
      TIMEOUT: '시간 초과', UNKNOWN: '결과 미확인'
    };
    return labels[outcome] || '관측 결과 ' + outcome;
  }

  function receiptFailure(row) {
    const reason = safeReceiptToken(row?.failureReason) || safeReceiptToken(row?.failureClass);
    if (!reason || reason === 'NONE' || reason === 'none' || reason === safeReceiptToken(row?.outcome)) return null;
    const labels = {
      TRUE_ZERO: '결과 0건', true_zero: '결과 0건', FILTER_ZERO: '필터 후 0건',
      PROVIDER_ERROR: '제공자 어댑터 오류', AUTH_OR_CONFIG: '인증·설정 문제',
      RATE_LIMIT: '요청 제한', RATE_LIMIT_LOCAL: '요청 제한', TIMEOUT_OR_BUDGET: '시간·예산 초과',
      CLIENT_CANCELLED: '클라이언트 취소', BREAKER_OR_COOLDOWN: '제공자 대기',
      timeout: '시간 초과', RESPONSE_NOT_OBSERVED: '응답 미관측',
      PARSE_ERROR: '응답 해석 실패', TRANSFORM_ERROR: '응답 변환 실패', ITEM_MAPPING_ERROR: '응답 항목 해석 실패',
      UNKNOWN: '원인 미확인'
    };
    return (labels[reason] || '실패') + ' ' + reason;
  }

  function receiptHttpStatus(row) {
    const status = receiptCount(row?.httpStatus);
    return status != null && status >= 100 && status <= 599 ? status : null;
  }

  function formatSearchReceiptRow(row, includeProvider = true) {
    if (!row || typeof row !== 'object') return null;
    const scope = receiptScope(row);
    const provider = receiptProvider(row);
    const parts = [];
    if (includeProvider && provider) parts.push(provider);
    parts.push(row.receiptKind === 'responses_web_search' ? 'Responses 웹 검색' : searchScopeLabels[scope]);
    const outcome = receiptOutcome(row);
    const failure = receiptFailure(row);
    if (scope === 'provider' || scope === 'filter') {
      if (row.receiptBinding === 'unknown') return [...parts, '검색 기록 연결 확인 불가'].join(' · ');
      if (Object.hasOwn(row, 'httpStatus')) {
        const status = receiptHttpStatus(row);
        parts.push(status == null ? 'HTTP 상태 미관측' : 'HTTP ' + status);
      } else if (row.providerReceiptObserved === false) {
        parts.push('제공자 응답 미수신');
      }
      if (outcome) parts.push(outcome);
      if (failure) parts.push(failure);
      if (row.receiptKind === 'responses_web_search') {
        const model = safeReceiptToken(row.model);
        if (model) parts.push(model);
        if (typeof row.nativeSearchCompleted === 'boolean') {
          parts.push(row.nativeSearchCompleted ? '웹 검색 완료 관측' : '웹 검색 완료 미관측');
        }
        for (const [key, label, unit] of [
          ['nativeSearchCalls', '완료 검색', '회'], ['nativeInputTokens', '입력', '토큰'],
          ['nativeOutputTokens', '출력', '토큰'], ['nativeCachedInputTokens', '캐시 입력', '토큰']
        ]) {
          if (receiptCount(row[key]) != null) parts.push(label + ' ' + receiptCountText(row[key], unit));
        }
        parts.push('공급자 보고 검색 요청 ' + receiptCountText(row.nativeSearchRequests, '회'));
      }
      const returned = firstReceiptCount(row, ['returnedCount', 'rawCount', 'rawSize', 'parsedCount']);
      parts.push((scope === 'filter' ? '필터 입력 ' : '제공자 반환 ') + (returned == null ? '미관측' : returned.toLocaleString('ko-KR') + '건'));
      parts.push('필터 후 ' + receiptCountText(row.afterFilterCount));
      if (/^hash:[a-f0-9]{12}$/.test(row.queryHash) && row.queryHash !== 'hash:017ad73325fc') {
        parts.push('질의 ' + row.queryHash);
      }
      const latency = formatLatency(row.latencyMs);
      if (latency) parts.push(latency);
    } else if (scope === 'method') {
      parts.push('메서드 호출 ' + receiptCountText(row.requestCount, '회'));
      parts.push('메서드 결과 ' + receiptCountText(row.resultCount));
      if (failure) {
        parts.push(/^결과 0건|^필터 후 0건/.test(failure) ? failure : '메서드 실패 · ' + failure);
      } else if (receiptCount(row.resultCount) != null) {
        parts.push('메서드 완료');
      }
      const fallback = safeReceiptToken(row.fallbackReason);
      if (fallback && fallback !== 'none' && fallback !== 'unknown') parts.push('보충 사유 ' + fallback);
      if (row.cacheHit === true) parts.push('캐시 사용');
    } else if (scope === 'await') {
      if (outcome) parts.push(outcome);
      const cause = safeReceiptToken(row.cause);
      if (cause) parts.push('원인 ' + cause);
      parts.push('대기 결과 ' + receiptCountText(row.resultCount));
      const waited = receiptCount(row.waitedMs);
      const timeout = receiptCount(row.timeoutMs);
      if (waited != null) parts.push('대기 ' + formatLatency(waited));
      if (timeout != null) parts.push('제한 ' + formatLatency(timeout));
    } else if (scope === 'cache') {
      if (outcome) parts.push(outcome);
      if (row.cacheHit === true) parts.push('캐시 사용');
      const cached = firstReceiptCount(row, ['returnedCount', 'resultCount', 'afterFilterCount']);
      parts.push('캐시 결과 ' + (cached == null ? '미관측' : cached.toLocaleString('ko-KR') + '건'));
    } else if (scope === 'native') {
      if (outcome) parts.push(outcome);
      if (typeof row.nativeSearchCompleted === 'boolean') parts.push('Codex 검색 완료 ' + (row.nativeSearchCompleted ? '예' : '아니요'));
      if (Object.hasOwn(row, 'requestCount')) parts.push('호출 수 ' + receiptCountText(row.requestCount, '회'));
      const scopeName = safeReceiptToken(row.requestCountScope);
      if (scopeName) parts.push('호출 수 범위 ' + scopeName);
    } else {
      const legacy = labeledValues(row, rowLabels).join(' · ');
      parts.push(legacy || '관측 필드 없음');
    }
    return parts.filter(Boolean).join(' · ');
  }

  function scopedSearchLines(label, rows) {
    if (!Array.isArray(rows)) return [];
    const lines = new Map();
    for (const row of rows.filter(row => receiptProvider(row) === label).slice(0, 12)) {
      const line = label + ' · ' + formatSearchReceiptRow(row, false);
      const key = /^hash:[a-f0-9]{12}$/.test(row.providerAttemptId)
        ? receiptScope(row) + ':' + row.providerAttemptId : line;
      lines.set(key, lines.has(key) && lines.get(key) !== line ? label + ' · 검색 기록 충돌' : line);
    }
    return [...lines.values()];
  }

  function formatSearchSummary(raw, returnedLabel = '반환') {
    if (typeof raw !== 'string') return null;
    const text = raw.trim();
    if (!text || /^(?:NOT_OBSERVED|UNKNOWN|미관측)/i.test(text)) return null;
    return text
      .replace(/^NOT_RUN\s*\([^)]*\)/, '실행 안 함')
      .replace(/^(?:OK|TRUE_ZERO|FILTER_ZERO|ZERO|SKIPPED|CACHE_HIT|FAIL_SOFT|ERROR)\s*\(([^)]+)\)/, '$1')
      .replace(/· 반환 /g, '· ' + returnedLabel + ' ');
  }

  function strategyLines(mode) {
    if (!mode) return [];
    const labels = { AUTO: '자동', STRIKE: '빠른 경로', SELF_ASK: '추가 확인' };
    const reasons = new Map([
      ['user-strike', '빠른 경로 선택'], ['user-self-ask', '추가 확인 선택'],
      ['evidence-gap', '근거 보완'], ['evidence-sufficient', '근거가 충분해 추가 검색 생략'],
      ['search-off', '웹 검색 꺼짐'], ['cheap-search-mode', '경량 검색'],
      ['safety-gate', '실행 제한 적용'], ['search-budget', '검색 예산 제한'],
      ['deadline-or-cancel', '시간 제한 또는 취소']
    ]);
    return [
      mode.requested === mode.effective ? labels[mode.effective] + ' 적용'
        : labels[mode.requested] + ' 요청 → ' + labels[mode.effective] + ' 적용',
      reasons.get(mode.reason),
      mode.queryCount == null ? null : '검색 질의 ' + mode.queryCount + '개',
      mode.httpAttempts == null ? null : '웹 HTTP 호출 예약 ' + mode.httpAttempts + '회'
    ];
  }

  function renderFusionScores(panel, rows) {
    if (!rows?.length) return;
    const scores = document.createElement('details');
    scores.className = 'chat-fusion-scores';
    const heading = document.createElement('summary');
    heading.textContent = '검색 점수 구성';
    const scope = document.createElement('p');
    scope.textContent = '검색 융합 상위 3건에서 관측된 점수입니다. 입력 목록 번호는 한 번의 검색 융합 안에서만 유효합니다.';
    const items = document.createElement('ol');
    const score = value => value.toLocaleString('ko-KR', { maximumSignificantDigits: 6 });
    for (const row of rows) {
      const item = document.createElement('li');
      item.value = row.rank;
      const total = document.createElement('strong');
      total.textContent = '기본 점수 ' + score(row.baseScore);
      if (row.finalScore !== row.baseScore) total.textContent += ' · 조정 후 ' + score(row.finalScore);
      item.append(total);
      for (const term of row.terms) {
        const line = document.createElement('span');
        line.textContent = '목록 ' + term.inputList + ' · 입력 순위 ' + term.inputRank + ' · +' + score(term.score);
        item.append(line);
      }
      items.append(item);
    }
    scores.append(heading, scope, items);
    panel.append(scores);
    return scores;
  }

  function updateTimeline(view, summary) {
    const { timeline, observed, firstAnswer, elapsed, evidence, restored, display } = view;
    const requested = (label, enabled) => `${label} ${typeof enabled === 'boolean' ? (enabled ? '켜짐' : '꺼짐') : '미관측'}`;
    const lanes = summary.mechanismProjection?.lanes;
    const ran = phase => observed?.has(phase) === true;
    const searches = [
      ['벡터 검색', summary.vectorRetrieval, '저장소 반환'],
      ['Brave', summary.brave, '제공자 반환'],
      ['Naver', summary.naver, '제공자 반환']
    ];
    timeline.replaceChildren();
    detailRow(timeline, '관측', [
      requested('내부 벡터 검색 요청', summary.ragRequested), requested('웹 검색 요청', summary.webRequested),
      ['receipt_observed', 'cache_observed'].includes(lanes?.web?.evidenceLevel) && '웹 검색 사용 관측',
      lanes?.graph?.subsystemState === 'SKIPPED_BY_POLICY' && '그래프 탐색 정책상 생략'
    ]);
    detailRow(timeline, '실행 전략', strategyLines(summary.executionMode));
    detailRow(timeline, '실행', [
      lanes?.web?.observationNote,
      ran('strategy') && '검색 전략 수립 시작',
      ...searches.flatMap(([label, raw, returnedLabel]) => {
        const scoped = label === '벡터 검색' ? [] : scopedSearchLines(label, summary.executionTrace?.searches);
        if (scoped.length) return scoped;
        const outcome = formatSearchSummary(raw, returnedLabel);
        return outcome ? [`${label} · ${outcome}`] : [];
      }),
      ran('preparing') && '프롬프트 구성 단계',
      summary.retrievalFusion && `검색 융합 (${summary.retrievalFusion})`
    ]);
    const compression = summary.memoryCompression;
    if (compression) {
      const before = compression.before.toLocaleString('ko-KR');
      const after = compression.after.toLocaleString('ko-KR');
      detailRow(timeline, '기억 압축', [`${before} → ${after} 문자`, compression.included === true
        ? '프롬프트에 포함' : compression.included === false ? '프롬프트 미포함' : null]);
    }
    const documents = summary.documentCompression;
    if (documents) {
      detailRow(timeline, '검색 문서 압축', [
        documents.before.toLocaleString('ko-KR') + ' → ' + documents.after.toLocaleString('ko-KR') + '건'
      ]);
    }
    const firstTiming = formatLatency(firstAnswer);
    const finalTiming = formatLatency(elapsed);
    const held = summary.executionTrace?.facts?.['finalAnswer.presentationHeld'] === true;
    detailRow(timeline, '수신 처리 · 스트림 요청 기준', [
      firstTiming && (held ? '첫 보류 안내 ' : '첫 본문 이벤트 처리 ') + firstTiming,
      finalTiming && '최종 이벤트 처리 ' + finalTiming]);
    if (display) {
      const point = (label, ms) => `${label} ${formatLatency(ms) || '미관측'}`;
      detailRow(timeline, '브라우저 DOM 반영 · 전송 기준', [point('전송 확인', display.ack),
        point('첫 자료 표시', display.sources), point(held ? '첫 보류 안내 표시' : '첫 본문 표시', display.body),
        point('완료 표시', display.complete)]);
    }
    const reflection = detailRow(timeline, '반영', [restored ? '저장된 응답' : '최종 응답 수신',
      evidence, '프롬프트 인용 가능 근거 미관측']);
    view.reflectedCitable = reflection.lastElementChild;
    if (view.fusionRows !== summary.scoreBreakdown) {
      const wasOpen = view.scores?.open;
      view.scores?.remove();
      view.fusionRows = summary.scoreBreakdown;
      view.scores = renderFusionScores(view.panel, view.fusionRows);
      if (view.scores && wasOpen) view.scores.open = true;
    }
  }

  function revealFreshMechanism(assistant, panel, heading) {
    if (typeof chatScrollFollowPinned !== 'boolean' || !chatScrollFollowPinned
        || typeof writeChatScrollTop !== 'function' || typeof latestAssistantMessage !== 'function'
        || latestAssistantMessage() !== assistant || transcript.clientHeight <= 0) return;

    const viewportTop = transcript.getBoundingClientRect().top + transcript.clientTop;
    const viewportBottom = viewportTop + transcript.clientHeight;
    const summary = heading.getBoundingClientRect();
    const answer = assistant.getBoundingClientRect();
    const summaryShift = Math.max(0, summary.bottom - viewportBottom);
    // Keep the whole answer when it fits with the summary, or retain its last visible portion.
    const answerAnchor = summary.bottom - answer.top <= transcript.clientHeight
      ? answer.top : answer.bottom - 24;
    const availableShift = Math.min(summary.top - viewportTop, Math.max(summaryShift, answerAnchor - viewportTop));
    const mapHead = panel.querySelector('.chat-mechanism-map__head')?.getBoundingClientRect();
    const mapRow = mapHead?.height > 0 ? mapHead
      : panel.querySelector('.chat-mechanism-map__title')?.getBoundingClientRect();
    const target = mapRow?.height > 0 && mapRow.bottom - viewportBottom <= availableShift ? mapRow : summary;
    const shift = Math.min(availableShift, target.bottom + 8 - viewportBottom);
    if (shift > 0) writeChatScrollTop(transcript.scrollTop + shift);
  }

  // Recheck wrapped badges without moving a reader or a restored turn.
  function followOpenSummary() {
    if (typeof latestAssistantMessage !== 'function') return;
    const assistant = latestAssistantMessage();
    const view = stageSections.get(assistant);
    if (!view?.panel.open || view.restored || !view.panel.isConnected ||
        view.panel.contains(document.activeElement)) return;
    const heading = view.panel.querySelector('summary');
    if (heading) revealFreshMechanism(assistant, view.panel, heading);
  }
  window.addEventListener?.('resize', followOpenSummary);

  function renderMechanism({ assistant, summary, observed, elapsed, firstAnswer, restored, display }, count) {
    if (!assistant?.matches?.('.message.assistant') || !transcript.contains(assistant) ||
        assistant.dataset.state !== 'ready') return;
    if (completed.has(assistant)) {
      if (summary?.legacyUnobserved) return;
      const existing = stageSections.get(assistant);
      if (existing) {
        existing.legacyUnobserved = false;
        updateTraceSections(existing, summary);
      }
      return;
    }

    const evidence = Number.isSafeInteger(count) && count >= 0 && count <= 1000000
      ? `응답 근거 항목 ${count.toLocaleString('ko-KR')}건` : null;
    if (display) display.complete = elapsedSince(assistant.dataset.turnUiStartedAt);
    const panel = document.createElement('details');
    panel.dataset.chatMechanism = '';
    panel.className = 'chat-mechanism';
    const heading = document.createElement('summary');
    const title = document.createElement('strong');
    title.textContent = '응답 실행 지표';
    const modelBadge = document.createElement('span');
    const citableBadge = document.createElement('span');
    const badges = document.createElement('span');
    badges.className = 'chat-trace-badges';
    heading.append(title, modelBadge, citableBadge);
    const shown = formatLatency(display?.complete);
    for (const text of [restored ? null : evidence,
      restored ? '저장된 응답' : shown ? `화면 완료 ${shown}` : null].filter(Boolean)) {
      const badge = document.createElement('span');
      badge.textContent = text;
      heading.append(badge);
    }
    heading.append(badges);
    const timeline = document.createElement('dl');
    const stageSection = document.createElement('dl');
    stageSection.dataset.chatPlanStages = '';
    const execution = document.createElement('dl');
    execution.dataset.chatExecutionTrace = '';
    const stageView = { assistant, panel, section: stageSection, execution, badge: document.createElement('span'),
      modelBadge, citableBadge, badges, timeline, observed, elapsed, firstAnswer, evidence, restored, display,
      legacyUnobserved: summary?.legacyUnobserved === true };
    stageSections.set(assistant, stageView);
    heading.addEventListener('click', () => { stageView.disclosureSet = true; });
    panel.append(heading, timeline);
    const sibling = assistant.nextElementSibling;
    const provenance = sibling?.matches('.awx-trace-slot') ? sibling.nextElementSibling : sibling;
    if (provenance?.matches('.answer-provenance')) provenance.after(panel);
    else assistant.after(panel);
    if (!restored) {
      stageView.disclosureSet = true;
      if (!stageView.legacyUnobserved) panel.open = true;
    }
    updateTraceSections(stageView, summary);
    completed.add(assistant);
    if (!restored) {
      if (panel.open) {
        revealFreshMechanism(assistant, panel, heading);
        window.requestAnimationFrame?.(followOpenSummary);
      }
      queueMicrotask(() => {
        if (stageView.panel.isConnected && window.ChatEvidenceGraph?.view?.(assistant)?.status === 'ready') {
          updateTraceSections(stageView, stageView.lastSummary || summary);
        }
      });
    }
  }

  function open(assistant) {
    const view = stageSections.get(assistant);
    if (!view?.panel.isConnected) return false;
    view.disclosureSet = true;
    view.panel.open = true;
    view.panel.firstElementChild.focus();
    return true;
  }

  window.AwxChatProgressView = {
    capture, observe, observeBlocks, observeDisplay, observeExecutionEvent,
    restoreExecutionEvents, presentSources, announce, restore, open
  };
  document.addEventListener('brain-state:answer', showMechanism);

  const observer = new MutationObserver(() => pendingView());
  observer.observe(transcript, {
    subtree: true, childList: true, attributes: true, attributeFilter: ['data-wait-phase', 'data-state', 'data-wait-search-outcome']
  });
  const stop = document.getElementById('stopBtn');
  if (stop) observer.observe(stop, { attributes: true, attributeFilter: ['disabled', 'hidden'] });
  pendingView();
})();
