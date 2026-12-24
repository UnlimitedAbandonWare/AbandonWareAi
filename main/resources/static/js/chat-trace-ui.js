/* Per-answer operator trace. The server remains the authority for full HTML. */
(function () {
  "use strict";

  const MAX_HTML = 60000;
  const MAX_SNAPSHOT_FETCHES = 2;
  const MAX_SCORE_EVENTS = 32;
  const SNAPSHOT_FETCH_TIMEOUT_MS = 12000;
  const SNAPSHOT_ID = /^[A-Za-z0-9_.:-]{1,160}$/;
  const FIELD_KEY = /^[A-Za-z0-9_.:-]{1,80}$/;
  const FIELD_VALUE = /^[\x20-\x7E]{0,160}$/;
  const DETAIL_STATUSES = new Set(["observed", "not_observed", "not_requested", "summary_only"]);
  const DETAIL_REASONS = new Set(["raw_detail_unavailable", "raw_search_detail_unavailable", "web_search_not_requested",
    "sse_utf8_limit", "detail_render_failed", "detail_serialization_failed"]);
  const RUNTIME_KINDS = new Set(["request-scope", "plan-mode", "answer-mode", "debug-live",
    "debug-final", "transformer", "stream-event", "fallback-evidence", "execution-mode"]);
  const TAGS = ["details", "summary", "div", "span", "p", "strong", "em", "small", "code",
    "pre", "table", "thead", "tbody", "tr", "th", "td", "ul", "ol", "li", "section",
    "h3", "h4", "dl", "dt", "dd", "br", "b"];
  const byAssistant = new WeakMap();
  const byPanel = new WeakMap();
  const retiredAssistants = new WeakSet();
  let activeSnapshotFetches = 0;
  const traceToggle = document.querySelector("[data-chat-trace-toggle]");
  const disclosureParts = ["details.search-trace", "details.trace-orch", "details.trace-ablation-contributors"];
  const ablationSelector = ".trace-ablation, .trace-ablation-saved";
  function tracePreference() {
    if (!traceToggle || !document.querySelector("[data-admin-diagnostics]")) return null;
    return traceToggle.dataset.tracePreference || "checking";
  }

  function enabled() {
    return tracePreference() === "verified" && traceToggle.checked;
  }

  function withDebugQuery(path) {
    const url = String(path || "");
    if (!enabled() || /(?:[?&])debug=/.test(url)) return url;
    return url + (url.includes("?") ? "&" : "?") + "debug=true";
  }

  function status(state, message) {
    const note = document.createElement("p");
    note.className = "awx-trace-status";
    note.textContent = message;
    if (state.livePreview) {
      note.className += " awx-trace-status-update";
      state.body.querySelector(".awx-trace-status-update")?.remove();
      state.body.appendChild(note);
    } else state.body.replaceChildren(note);
  }

  function showPreferenceNotice(state, preference) {
    const checking = preference === "checking";
    state.preferenceNotice = true;
    state.summary.textContent = "이 답변 추적 · " + (checking ? "표시 권한 확인 중" : "표시 권한 미확인");
    state.overview.textContent = "";
    state.action.hidden = true;
    state.panel.hidden = false;
    state.slot.hidden = false;
    state.body.replaceChildren();
    status(state, checking ? "개인 설정과 표시 권한을 확인하는 중입니다." : "개인 설정과 표시 권한을 확인하지 못했습니다.");
  }

  const snapshotAttributes = ["traceSnapshotId", "traceStorage", "traceError"];

  function suspendTraceDetail(state, preference) {
    abortSnapshot(state);
    if (!state.preferenceNotice && !state.panel.hidden) {
      // Keep the sanitized working nodes detached so their disclosure and controls survive revalidation.
      const attributes = Object.fromEntries(snapshotAttributes.map(key => [key, state.panel.dataset[key]]));
      state.suspendedDetail = {
        overview: state.overview.textContent,
        metadata: Array.from(state.metadata.childNodes),
        body: Array.from(state.body.childNodes),
        attributes
      };
      state.metadata.replaceChildren();
      for (const key of snapshotAttributes) delete state.panel.dataset[key];
    }
    state.ablationRequested = false;
    showPreferenceNotice(state, preference);
  }

  function resumeTraceDetail(state) {
    const suspended = state.suspendedDetail;
    state.suspendedDetail = null;
    state.preferenceNotice = false;
    if (!suspended) {
      showOverview(state, publicSummaries.get(state.assistant) || {});
      status(state, "이 답변과 연결된 저장 상세가 있으면 표시합니다.");
      return;
    }
    state.overview.textContent = suspended.overview;
    state.metadata.replaceChildren(...suspended.metadata);
    state.body.replaceChildren(...suspended.body);
    for (const [key, value] of Object.entries(suspended.attributes)) {
      if (value !== undefined) state.panel.dataset[key] = value;
    }
  }

  function abortSnapshot(state) {
    state.version += 1;
    if (state.controller) state.controller.abort();
    state.controller = null;
    state.loading = false;
  }

  function updateTraceAction(state) {
    const ablation = state.body.querySelector(ablationSelector);
    const root = state.body.querySelector("details.search-trace");
    const web = publicSummaries.get(state.assistant)?.mechanismProjection?.lanes?.web;
    const searched = web?.rows?.some(row => !row.hasConflict &&
      ["start_observed", "receipt_observed", "cache_observed"].includes(row.evidenceLevel));
    const search = state.detailStatus !== "not_requested" && (searched ||
      state.detailReason === "raw_search_detail_unavailable" ||
      root?.firstElementChild?.textContent?.trim().startsWith("Search Trace"));
    const partial = state.detailStatus === "not_observed" || state.detailStatus === "summary_only" ||
      ["truncated", "missing_or_evicted"].includes(state.panel.dataset.traceError);
    state.summary.textContent = "이 답변 추적" + (search ? " · 검색 상세" : "") +
      (partial ? " · 일부 기록 없음" : state.detailStatus === "not_requested" ? " · 검색하지 않음" : "") +
      (ablation ? " · 기여분해" : "");
    const terminalNotice = state.body.querySelector(".trace-final .trace-ablation-status");
    const canCheck = state.sessionId && state.snapshotId && !state.loaded &&
      !terminalNotice && !state.panel.dataset.traceError;
    state.action.hidden = !enabled() || (!ablation && !canCheck);
    state.action.textContent = ablation ? "기여분해 보기" : "기여분해 확인";
  }

  function revealAblation(state) {
    const ablation = state.body.querySelector(ablationSelector);
    if (!ablation) return false;
    const contributors = ablation.querySelector("details.trace-ablation-contributors");
    for (let node = contributors || ablation; node && node !== state.body; node = node.parentElement) {
      if (node.tagName === "DETAILS") {
        node.open = true;
        for (const part of disclosureParts) if (node.matches(part)) state.manualParts.add(part);
      }
    }
    const target = contributors?.firstElementChild || ablation;
    if (!contributors) target.setAttribute("tabindex", "-1");
    target.focus({ preventScroll: true });
    state.panel.scrollTop += target.getBoundingClientRect().top - state.panel.getBoundingClientRect().top;
    return true;
  }

  function openAblation(state) {
    if (!enabled() || state.action.hidden || !state.panel.isConnected) return;
    state.manualPanel = true;
    state.panel.open = true;
    state.ablationRequested = !revealAblation(state);
    if (state.ablationRequested) loadSnapshot(state);
  }

  function ensurePanel(assistant) {
    if (!assistant || !assistant.parentElement || retiredAssistants.has(assistant)) return null;
    const existing = byAssistant.get(assistant);
    if (existing && existing.panel.isConnected) return existing;
    const panel = document.createElement("details");
    panel.className = "message-trace awx-trace-panel";
    panel.dataset.role = "trace";
    panel.dataset.liveRegion = "excluded";
    panel.setAttribute("aria-live", "off");
    const summary = document.createElement("summary");
    summary.textContent = "이 답변 추적";
    const action = document.createElement("button");
    action.type = "button";
    action.className = "awx-trace-ablation-action";
    action.hidden = true;
    const metadata = document.createElement("div");
    metadata.className = "awx-trace-meta";
    const signals = document.createElement("div");
    signals.className = "awx-trace-signals";
    metadata.appendChild(signals);
    const body = document.createElement("div");
    body.className = "awx-trace-body";
    // A details element directly in the transcript grid can grow beyond its
    // allocated row after opening. The block slot gives that row its real height.
    const slot = document.createElement("div");
    slot.className = "awx-trace-slot";
    const overview = document.createElement("p");
    overview.className = "awx-trace-overview";
    overview.setAttribute("aria-live", "off");
    panel.append(summary, overview, metadata, body);
    slot.append(panel, action);
    if (typeof assistant.after === "function") assistant.after(slot);
    else assistant.parentElement.insertBefore(slot, assistant.nextSibling);
    const state = { assistant, slot, panel, summary, action, overview, metadata, signals, body, snapshotId: null,
      diagnosticNodes: new Map(), scoreKeys: [], summaryFields: {},
      controller: null, loading: false, loaded: false, version: 0, live: false, liveFinal: false, livePreview: false,
      detailStatus: null, detailReason: null,
      autoOpened: false, manualPanel: false, manualParts: new Set() };
    byAssistant.set(assistant, state);
    byPanel.set(panel, state);
    action.addEventListener("click", () => openAblation(state));
    panel.addEventListener("toggle", () => {
      if (panel.open && state.snapshotId && !state.liveFinal) loadSnapshot(state);
    });
    panel.addEventListener("click", event => {
      const details = event.target.closest?.("summary")?.parentElement;
      if (details === panel) {
        state.manualPanel = true;
        if (panel.open) state.ablationRequested = false;
      }
      else if (state.body.contains(details)) {
        for (const part of disclosureParts) if (details.matches(part)) state.manualParts.add(part);
      }
    });
    showOverview(state, {});
    return state;
  }

  const publicSummaries = new WeakMap();
  function observedReduction(applied, before, after, included) {
    return applied === true && Number.isSafeInteger(before) && Number.isSafeInteger(after)
      && after >= 0 && after < before ? { before, after, included } : null;
  }

  function mergeCompression(summary, fields) {
    const facts = fields?.executionTrace?.facts;
    const usage = fields?.contextUsage;
    if (typeof facts?.["prompt.memory.compressor.activated"] === "boolean") {
      summary.memoryCompression = observedReduction(facts["prompt.memory.compressor.activated"],
        facts["prompt.memory.compressor.inputLen"], facts["prompt.memory.compressor.outputLen"],
        facts["llm.call.memoryIncluded"]);
    } else if (typeof usage?.memoryCompressionActivated === "boolean") {
      summary.memoryCompression = observedReduction(
        usage.memoryCompressionActivated && usage.memoryCompressionReason !== "exception_original_returned",
        usage.memoryBeforeChars, usage.memoryAfterChars, usage.memoryIncluded);
    }
    if (typeof facts?.["rag.compress.applied"] === "boolean") {
      summary.documentCompression = observedReduction(facts["rag.compress.applied"],
        facts["rag.compress.beforeDocs"], facts["rag.compress.afterDocs"]);
    }
  }

  const stageNames = new Map([
    ["analyze.selfAsk", "Self-Ask 검색"], ["expand.queryBurst", "검색 질의 확장"],
    ["expand.extremeZ", "ExtremeZ"], ["narrow.overdrive.anchor", "앵커 좁히기"],
    ["retrieve.dynamicChain", "동적 검색"], ["fuse.rrf.weighted", "가중 RRF"],
    ["rerank.biEncoder", "Bi-Encoder"], ["rerank.crossEncoder.onnx", "Cross-Encoder"],
    ["diversity.dpp", "DPP 다양성"], ["prompt.build", "프롬프트 구성"], ["answer.generate", "답변 생성"]
  ]);
  const stageStates = new Map([
    ["executed", "실행"], ["enabled", "활성화"], ["declared", "계획됨"], ["delegated", "실행 위임"],
    ["skipped_flag_off", "비활성으로 생략"], ["skipped_when_inactive", "조건 미충족으로 생략"],
    ["skipped_dependency", "의존 단계로 생략"], ["skipped_duplicate", "중복으로 생략"],
    ["failed", "실패"], ["unavailable", "사용 불가"]
  ]);
  const stageReasons = new Map([
    ["duplicate_stage", "같은 단계가 이미 포함됨"], ["no_binding", "연결된 실행 경로 없음"],
    ["caller_owned", "호출 경로 담당"], ["when_not_true", "실행 조건 미충족"],
    ["planner_absent", "플래너 없음"], ["marker", "실행 신호 확인"], ["no_marker", "실행 신호 미관측"],
    ["selfask_off", "Self-Ask 꺼짐"], ["no_retrieval_marker", "검색 신호 미관측"],
    ["no_fusion_marker", "융합 신호 미관측"], ["biencoder_off", "Bi-Encoder 꺼짐"],
    ["onnx_off", "ONNX 꺼짐"], ["diversity_off", "다양성 처리 꺼짐"],
    ["stage_error", "단계 오류"], ["dependency_skipped", "의존 단계 생략"]
  ]);
  const dynamicRoutes = new Map([
    ["DIRECT_ANSWER", "직접 답변"], ["LITE_RAG", "경량 RAG"], ["WEB_SEARCH_RAG", "웹 검색 RAG"],
    ["GRAPH_RAG", "그래프 RAG"], ["HYBRID_AGENTIC_RAG", "복합 RAG"]
  ]);
  const dynamicRouteReasons = new Map([
    ["self_contained_task", "질문 안에서 해결 가능"], ["explicit_cross_verification", "교차검증 요청"],
    ["relation_requires_cross_check", "관계의 교차확인 필요"], ["multi_hop_relation", "여러 단계의 관계 확인"],
    ["time_sensitive_comparison", "시점에 민감한 비교"], ["current_or_verified_fact", "최신 정보 또는 사실 확인"],
    ["prior_entity_attribute", "이전 대상의 속성 확인"], ["explicit_web_lookup", "웹 검색 요청"],
    ["session_context", "대화 맥락으로 답변"], ["external_comparison", "외부 대상 비교"],
    ["bounded_factual_lookup", "범위를 좁힌 사실 확인"], ["no_external_evidence_needed", "외부 근거 불필요"],
    ["lite_evidence_insufficient", "경량 검색 근거 부족"], ["web_evidence_insufficient", "웹 검색 근거 부족"]
  ]);

  function normalizedPlanStages(rows) {
    if (!Array.isArray(rows)) return [];
    const observed = (value, max) => Number.isSafeInteger(value) && value >= 0 && value <= max ? value : null;
    return rows.slice(0, 32).filter(row => stageNames.has(row?.stage) && stageStates.has(row.status)).map(row => ({
      stage: row.stage, status: row.status, count: observed(row.count, 1000000),
      durationMs: observed(row.durationMs, 3600000), reason: stageReasons.has(row.reason) ? row.reason : null
    }));
  }

  function planStageLines(rows) {
    const lines = normalizedPlanStages(rows).map(row => [
      stageNames.get(row.stage) + " · " + stageStates.get(row.status),
      row.count == null ? null : row.count.toLocaleString("ko-KR") + "건",
      row.durationMs == null ? null : row.durationMs.toLocaleString("ko-KR") + " ms",
      stageReasons.get(row.reason)
    ].filter(Boolean).join(" · "));
    const decision = Array.isArray(rows) && rows.find(row => dynamicRoutes.has(row?.dynamicRoute));
    if (decision) lines.unshift(["Dynamic RAG", dynamicRoutes.get(decision.dynamicRoute),
      dynamicRouteReasons.get(decision.reason)].filter(Boolean).join(" · "));
    return lines;
  }

  function observedCount(value, max = 1000000) {
    if (typeof value === "string" && /^(0|[1-9][0-9]{0,6})$/.test(value)) value = Number(value);
    return Number.isSafeInteger(value) && value >= 0 && value <= max ? value : null;
  }

  function mergeAnswerObservations(summary, fields) {
    const receipt = fields?.executionTrace;
    const facts = receipt?.facts;
    const originLabels = {
      FETCHED: "원문 확보", NOT_FOUND: "문서 없음", AUTH_OR_ACCESS: "접근 제한", RATE_LIMIT: "호출 한도 초과",
      TIMEOUT: "시간 초과", NETWORK_ERROR: "네트워크 오류", POLICY_BLOCKED: "조회 정책 차단",
      RESPONSE_TOO_LARGE: "응답 크기 초과", UNSUPPORTED_CONTENT: "지원하지 않는 문서 형식",
      EMPTY_DOCUMENT: "읽을 수 있는 원문 없음", HTTP_ERROR: "원문 서버 오류", BUDGET_EXHAUSTED: "조회 시간 예산 소진"
    };
    const origin = facts?.["web.origin.fetchOutcome"];
    if (Object.hasOwn(originLabels, origin)) {
      const attempts = observedCount(facts?.["web.origin.fetchAttempts"], 4);
      summary.originFetch = originLabels[origin] + (attempts == null ? "" : " · 조회 시도 " + attempts + "회");
    }
    for (const key of ["requestedModel", "observedModel"]) {
      const model = facts?.[key] ?? fields?.[key];
      if (typeof model === "string" && /^[A-Za-z0-9][A-Za-z0-9._/:@+\-]{0,199}$/.test(model)
        && !/^(sk-|AIza|eyJ)/.test(model)) summary[key] = model;
    }
    const authOnly = facts?.["chat.llm.authOnly"] ?? fields?.["chat.llm.authOnly"];
    if (typeof authOnly === "boolean") summary["chat.llm.authOnly"] = authOnly;
    const fallbackCount = observedCount(facts?.fallbackCount ?? fields?.fallbackCount);
    if (fallbackCount !== null) summary.fallbackCount = fallbackCount;
    for (const key of ["fallbackReason", "embed.apiLane.servingProvider", "embed.apiLane.fallbackReason",
      "rerank.chain.backend", "rerank.api.disabledReason",
      "timeBudget.policy.decision", "timeBudget.policy.causeClass", "timeBudget.policy.pivotReason",
      "timeBudget.policy.userNoticeCode", "timeBudget.policy.routePath",
      "selfask.exploration.status", "selfask.exploration.axes", "selfask.jev.decisionReason",
      "chat.run.terminalCategory", "chat.run.terminalCause"]) {
      const value = facts?.[key] ?? (key === "fallbackReason" ? fields?.[key] : undefined);
      if (typeof value === "string" && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$/.test(value)
        && !/^(sk-|AIza|eyJ)/.test(value)) summary[key] = value;
    }
    for (const key of ["prompt.citableEvidenceCount", "finalAnswer.publicEvidenceCount",
      "rag.lineage.retrievedCount", "rag.lineage.graphRetrievedCount", "rag.lineage.promptEvidenceCount",
      "execution.events.count", "timeBudget.policy.elapsedMs", "timeBudget.policy.budgetMs",
      "timeBudget.policy.remainingMs", "timeBudget.policy.reserveMs", "timeBudget.policy.cumulativeWorkMs"]) {
      const count = observedCount(facts?.[key] ?? fields?.[key], 36000000);
      if (count !== null) summary[key] = String(count);
    }
    if (typeof facts?.["timeBudget.policy.duplicateRewardSuppressed"] === "boolean") {
      summary["timeBudget.policy.duplicateRewardSuppressed"] = facts["timeBudget.policy.duplicateRewardSuppressed"];
    }
    if (typeof facts?.["rag.lineage.silentDrop"] === "boolean") {
      summary.lineageSilentDrop = facts["rag.lineage.silentDrop"];
    }
    if (typeof facts?.["rag.lineage.status"] === "string"
      && /^[A-Z0-9_]{2,40}$/.test(facts["rag.lineage.status"])) {
      summary.lineageStatus = facts["rag.lineage.status"];
    }
    const outputPathMap = {
      GROUNDED_FULL: "근거 기반 정상 답변",
      PARTIAL_GROUNDED_DISTINGUISHED: "부분 근거·추론 구분 답변",
      CONDITIONAL_LOW_CONFIDENCE: "신뢰도 부족 조건부 답변",
      REFERENCE_GENERAL_REASONING: "일반 지식 참고용 답변",
      DEGRADED_PROVIDER_FALLBACK: "공급자 장애 대체 답변",
      RESTRICTED_OR_ACTIONABLE_LIMIT: "제한·추가 정보 안내"
    };
    const rawOutputPath = facts?.["finalAnswer.outputPath"];
    if (typeof rawOutputPath === "string"
      && Object.prototype.hasOwnProperty.call(outputPathMap, rawOutputPath)) {
      summary.outputPathLabel = outputPathMap[rawOutputPath];
    }
    if (Array.isArray(receipt?.stages)) {
      const controller = receipt.stages.find(row => row?.stage === "stream_delivery"
        && row.step === "controller_first_body" && row.component === "ChatApiController" && row.status === "ok");
      summary.controllerFirstBodyMs = observedCount(controller?.durationMs, 3600000);
      const guard = receipt.stages.findLast(row => row?.stage === "evidence_guard");
      summary.guardPartialProse = guard?.failureAction === "allow_no_memory";
    }
  }

  function bodyCitationCount(state, finalCount) {
    if (finalCount === "0") return 0;
    if (window.ChatEvidenceGraph?.view?.(state.assistant)?.status !== "ready") return null;
    const assistant = state.assistant;
    const body = assistant?.matches?.(".chat-answer-body") ? assistant : assistant?.querySelector?.(".chat-answer-body");
    return body ? body.querySelectorAll(".answer-citation").length : null;
  }

  const subsystemLabels = new Map([
    ["VERIFIED_OK", "정상"], ["SKIPPED_BY_POLICY", "정책상 건너뜀"],
    ["EXECUTED_NO_EVIDENCE", "실행됨 · 근거 없음"], ["EXECUTION_FAILED", "실행 실패"],
    ["AUTH_OR_QUOTA_LIMITED", "인증 또는 사용 한도 제한"], ["RECOVERED_BY_FALLBACK", "대체 경로로 복구"],
    ["PARTIAL_WITH_RESIDUAL_FAILURE", "부분 성공 · 일부 실패"],
    ["BUDGET_EXHAUSTED", "예산 소진"], ["PROVIDER_BUSY", "공급자 실행 중"]
  ]);
  const subsystemNames = new Map([
    ["overallState", "전체"], ["legacyWebState", "기존 웹"], ["codexWebState", "Codex 검색"],
    ["vectorRagState", "벡터 RAG"], ["graphRagState", "그래프 RAG"], ["agentOrchState", "에이전트"]
  ]);

  function mergeSubsystemObservations(summary, facts) {
    for (const key of subsystemNames.keys()) {
      const value = facts?.["chat.subsystem." + key];
      if (subsystemLabels.has(value)) (summary.subsystems ??= {})[key] = value;
    }
    if (facts && Object.hasOwn(facts, "chat.agentOrch.stage")) {
      const agent = facts["chat.agentOrch.executedAgents"] === "nova-core" ? "nova-core" : null;
      const stage = facts["chat.agentOrch.stage"];
      const verdict = facts["chat.agentOrch.verifyVerdict"];
      const synergy = facts["chat.agentOrch.synergyApplied"];
      const reason = facts["chat.agentOrch.roleSwapReason"];
      summary.agentVerification = [
        agent,
        ["defense_verify", "skipped"].includes(stage) ? stage : null,
        ["PASS", "PARTIAL", "FAILED", "SKIPPED"].includes(verdict) ? verdict : null,
        typeof synergy === "boolean" ? "교차 검증 " + (synergy ? "예" : "아니요") : null,
        ["agent_ineligible", "prompt_agent_reentry", "limited_evidence", "verification_failed",
          "http_401", "http_403", "http_429"].includes(reason) ? reason : null
      ].filter(Boolean).join(" · ");
    }
    const control = facts?.["web.codex.control"];
    if (["auto", "live", "indexed", "off", "only"].includes(control)) summary.codexControl = control;
    const mode = facts?.["web.codex.mode"];
    if (["live", "cached", "indexed", "disabled", "off"].includes(mode)) summary.codexMode = mode;
    const sources = observedCount(facts?.["web.codex.sourcesCount"]);
    if (sources !== null) summary.codexSources = sources;
    const contributed = observedCount(facts?.["web.codex.contributedCount"]);
    if (contributed !== null) summary.codexContributed = contributed;
    const deliveryState = facts?.["chat.evidence.deliveryState"];
    if (typeof deliveryState === "string" && deliveryState) summary.evidenceDeliveryState = deliveryState;
    for (const [key, fact] of [["codexInvoked", "web.codex.invoked"], ["codexEnabled", "web.codex.enabled"],
      ["codexObserved", "web.codex.searchCallObserved"], ["codexRescuedLegacy", "web.codex.rescuedLegacyFailure"],
      ["novaAnalyzeTimedOut", "chat.subsystem.novaAnalyzeTimedOut"]]) {
      if (typeof facts?.[fact] === "boolean") summary[key] = facts[fact];
    }
  }

  function codexSearchLabel(summary) {
    const mode = { live: "실시간", cached: "캐시", indexed: "색인", disabled: "비활성", off: "꺼짐" }[summary.codexMode];
    const control = { auto: "자동", live: "실시간 요청", indexed: "색인 요청", off: "꺼짐 요청", only: "Codex만" }[summary.codexControl];
    const outcome = subsystemLabels.get(summary.subsystems?.codexWebState);
    const delivery = {
      NOT_REQUESTED: "근거 미요청",
      NO_RAW_RESULTS: "원시 결과 없음",
      NOT_OBSERVED: "근거 전달 미관측",
      FILTERED_BEFORE_PROMPT: "프롬프트 전 필터링",
      PROMPT_CONTEXT_WITHOUT_PROMOTION: "프롬프트 맥락 입력 · 인용 근거 미승격",
      PROMOTED_WITHHELD_AT_RELEASE: "승격됨 · 릴리스 보류",
      DELIVERED_TO_ANSWER: "답변 근거 전달"
    }[summary.evidenceDeliveryState];
    const countLabel = summary.codexSources == null ? null
      : (summary.codexContributed == null
        ? "원시 후보 " + summary.codexSources + "건"
        : "원시 후보 " + summary.codexSources + "건 · 채택 " + summary.codexContributed + "건");
    return [outcome, mode, control, countLabel, delivery,
      summary.codexObserved === true ? "웹 검색 관측" : summary.codexInvoked === true ? "호출 관측" : null,
      summary.codexEnabled === false && !mode ? "비활성" : null,
      summary.codexRescuedLegacy === true ? "기존 웹 대체" : null].filter(Boolean).join(" / ");
  }

  function renderSubsystemBadges(state, summary) {
    if (!state.signals || !summary.subsystems) return;
    let badges = state.signals.querySelector(".awx-subsystem-badges");
    if (!badges) {
      badges = document.createElement("div");
      badges.className = "awx-subsystem-badges";
      state.signals.prepend(badges);
    }
    const tags = [];
    for (const [key, name] of subsystemNames) {
      const status = summary.subsystems[key];
      if (!subsystemLabels.has(status)) continue;
      const badge = document.createElement("span");
      badge.className = "chat-trace-badge";
      badge.dataset.subsystemState = status;
      badge.dataset.traceTone = {
        EXECUTION_FAILED: "strike", AUTH_OR_QUOTA_LIMITED: "strike",
        PARTIAL_WITH_RESIDUAL_FAILURE: "bypass", RECOVERED_BY_FALLBACK: "compression"
      }[status] || "";
      badge.textContent = name + " · " + subsystemLabels.get(status);
      tags.push(badge);
    }
    badges.replaceChildren(...tags);
  }

  function mergeOverviewFields(summary, fields) {
    const stages = normalizedPlanStages(fields?.planStages);
    const facts = fields?.executionTrace?.facts;
    const route = facts?.["rag.dynamic.route"];
    const existingRoute = summary.planStages?.find(row => dynamicRoutes.has(row.dynamicRoute));
    const decision = dynamicRoutes.has(route) ? {
      dynamicRoute: route,
      reason: (facts["rag.dynamic.escalated"] === true
        && dynamicRouteReasons.has(facts["rag.dynamic.escalationReason"])
        && facts["rag.dynamic.escalationReason"]) || facts["rag.dynamic.routeReason"]
    } : existingRoute;
    if (stages.length || decision) {
      summary.planStages = [...(decision ? [decision] : []),
        ...(stages.length ? stages : normalizedPlanStages(summary.planStages))];
    }
    mergeAnswerObservations(summary, fields);
    mergeSubsystemObservations(summary, facts);
    for (const [key, fact] of [["ragRequested", "chat.request.useRag"], ["webRequested", "chat.request.useWebSearch"]]) {
      if (typeof facts?.[fact] === "boolean") summary[key] = facts[fact];
      else if (Object.prototype.hasOwnProperty.call(fields || {}, key))
        summary[key] = typeof fields[key] === "boolean" ? fields[key] : null;
    }
    const mode = facts?.['orch.mode'] ?? fields?.['orch.mode'];
    if (["NORMAL", "STRIKE", "BYPASS", "COMPRESSION"].includes(mode))
      summary['orch.mode'] = mode;
    const provider = facts?.observedProvider ?? fields?.observedProvider;
    if (typeof provider === "string" &&
        /^[A-Za-z0-9_.:-]{1,80}$/.test(provider) &&
        !/^(sk-|AIza|eyJ)/.test(provider)) summary.observedProvider = provider;
    if (Object.prototype.hasOwnProperty.call(fields || {}, "vectorRetrievals")) {
      const rows = Array.isArray(fields.vectorRetrievals) ? fields.vectorRetrievals.slice(0, 32) : [];
      const describe = row => {
        const n = value => Number.isInteger(value) && value >= 0 && value <= 1000000;
        const identity = typeof row?.executionId === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(row.executionId);
        let outcome = ["OK", "ZERO", "FILTER_ZERO", "ERROR", "NOT_RUN", "UNKNOWN"].includes(row?.outcome) ? row.outcome : "UNKNOWN";
        const attempts = row?.storeAttempts, responses = row?.storeResponses;
        const raw = row?.rawMatchCount, kept = row?.keptCount;
        if (!identity || row?.bindingVerified !== true || !n(attempts) || !n(responses) || responses > attempts
            || (["OK", "ZERO", "FILTER_ZERO"].includes(outcome) &&
                (!n(raw) || !n(kept) || kept > raw || responses === 0 || responses !== attempts))
            || (outcome === "OK" && kept <= 0) || (outcome === "ZERO" && (raw !== 0 || kept !== 0))
            || (outcome === "FILTER_ZERO" && (raw <= 0 || kept !== 0))
            || (outcome === "NOT_RUN" && attempts !== 0) || (outcome === "ERROR" && (attempts === 0 || responses !== 0))) outcome = "UNKNOWN";
        const labels = {OK:"검색 완료", ZERO:"검색 결과 0건", FILTER_ZERO:"필터 후 0건", ERROR:"검색 오류", NOT_RUN:"store 미실행", UNKNOWN:"결과 미확인"};
        const skipReasons = {rag_disabled: "RAG 꺼짐", request_budget_low: "요청 시간 부족", web_evidence_ready: "웹 근거 확보"};
        const skip = outcome === "NOT_RUN" && Object.prototype.hasOwnProperty.call(skipReasons, row.skipReason)
          ? " · " + skipReasons[row.skipReason] : "";
        return outcome + " (" + labels[outcome] + ")" + skip + (["OK", "ZERO", "FILTER_ZERO"].includes(outcome)
          ? " · 반환 " + raw + " · 필터 후 " + kept : "");
      };
      const unique = new Map();
      const unresolvedIds = new Set();
      let unresolved = false;
      for (const row of rows) {
        const description = describe(row);
        const id = row?.executionId;
        if (description.startsWith("UNKNOWN") || (unique.has(id) && unique.get(id) !== description)) {
          unresolved = true;
          unique.delete(id);
          unresolvedIds.add(id);
        } else if (!unresolvedIds.has(id)) {
          unique.set(id, description);
        }
      }
      const descriptions = [...unique.values()];
      const hasMatches = descriptions.some(description => description.startsWith("OK "));
      const hasEmpty = descriptions.some(description => /^(?:ZERO|FILTER_ZERO) /.test(description));
      const allConclusive = !unresolved && descriptions.every(description => !description.startsWith("ERROR "));
      summary.vectorSearchOutcome = null;
      if (hasMatches) summary.vectorSearchOutcome = "MATCHES";
      else if (hasEmpty && allConclusive) summary.vectorSearchOutcome = "EMPTY";
      if (unresolved) descriptions.push("UNKNOWN (결과 미확인)");
      summary.vectorRetrieval = descriptions.join(" / ") || "미관측";
    }
    if (Object.prototype.hasOwnProperty.call(fields || {}, "executionMode")) {
      const {requested, effective, reason, queryCount, httpAttempts} = fields.executionMode || {};
      const modes = ["AUTO", "STRIKE", "SELF_ASK"];
      const count = (value, cap) => Number.isInteger(value) && value >= 0 && value <= cap ? value : null;
      summary.executionMode = modes.includes(requested) && modes.includes(effective)
        ? {requested, effective, reason, queryCount: count(queryCount, 3), httpAttempts: count(httpAttempts, 6)}
        : null;
    }
    if (Object.prototype.hasOwnProperty.call(fields || {}, "retrievalFusion")) {
      const {method, nonemptyInputs, outputCount, scoreBreakdown} = fields.retrievalFusion || {};
      summary.scoreBreakdown = null;
      const methods = {RRF: "RRF", WEIGHTED_RRF: "가중 RRF", SOFTMAX: "Softmax", FLATTEN_FALLBACK: "순서대로 합치기"};
      if (Object.prototype.hasOwnProperty.call(methods, method)
          && Number.isInteger(nonemptyInputs) && nonemptyInputs >= 0 && nonemptyInputs <= 1000000
          && Number.isInteger(outputCount) && outputCount >= 0 && outputCount <= 1000000
          && (nonemptyInputs > 0 || outputCount === 0)) {
        summary.retrievalFusion = methods[method] + " · 입력 목록 " + nonemptyInputs + "개 · 반환 " + outputCount + "건";
        if (method === "RRF" || method === "WEIGHTED_RRF") {
          summary.scoreBreakdown = publicFusionRows(scoreBreakdown, outputCount);
        }
      } else {
        summary.retrievalFusion = null;
      }
    }
  }

  function publicFusionRows(rows, outputCount) {
    if (!Array.isArray(rows) || rows.length > 3) return null;
    const rank = (n, cap) => Number.isSafeInteger(n) && n >= 1 && n <= cap;
    return rows.filter(row => rank(row?.rank, Math.min(3, outputCount))
      && Number.isFinite(row.baseScore) && Number.isFinite(row.finalScore)
      && Array.isArray(row.terms) && row.terms.length >= 1 && row.terms.length <= 8
      && row.terms.every(term => rank(term?.inputList, 8) && rank(term.inputRank, Number.MAX_SAFE_INTEGER)
        && Number.isFinite(term.score) && term.score > 0));
  }

  function selfAskExplorationLabel(summary) {
    const statusMap = {
      EXECUTED: "실행",
      SKIPPED_CASUAL: "생략 (인사·단순 대화)",
      SKIPPED_CASUAL_OR_SELF_CONTAINED: "생략 (인사·단순 대화)",
      SKIPPED_SUFFICIENT_EVIDENCE: "생략 (기존 근거 충분)",
      SKIPPED_BUDGET_OR_POLICY: "생략 (예산·정책 보호)",
      FALLBACK_DETERMINISTIC: "결정론적 기본 탐색",
      SKIPPED_JEV_NONE: "생략 (추가 탐색 불필요)",
      SKIPPED_BUDGET: "생략 (탐색 예산 보호)",
      FALLBACK_BASELINE: "기본 경로 전환"
    };
    const axesMap = {
      NONE: "추가 탐색 없음",
      POSITIVE: "긍정 근거 점검",
      POSITIVE_ONLY: "긍정 근거 점검",
      POSITIVE_NEGATIVE: "긍정·부정 관점 점검",
      POSITIVE_COUNTEREXAMPLE: "긍정·반례 관점 점검",
      COUNTER_FOCUS: "반례·예외 집중 점검",
      FULL_TRIAD: "긍정·부정·반례 3축 점검"
    };
    const reasonMap = {
      jev_applied: "확률 판단 적용",
      jev_off: "기본 규칙 적용",
      jev_deferred_fallback: "안전 기본 경로",
      skipped_casual_or_self_contained: "단순 질의 즉시 응답",
      accepted: "확률 판단 적용",
      low_confidence: "확신도 미달 기본 전환",
      off: "기본 규칙 적용",
      casual_or_self_contained: "단순 질의 즉시 응답",
      budget_blocked: "예산 보호 대체",
      permission_denied: "권한 보호 차단",
      rate_limited: "요청 제한 보호",
      fallback_baseline: "안전 기본 경로"
    };
    const parts = [
      statusMap[summary["selfask.exploration.status"]],
      axesMap[summary["selfask.exploration.axes"]],
      reasonMap[summary["selfask.jev.decisionReason"]]
    ].filter(Boolean);
    return parts.length ? parts.join(" · ") : null;
  }

  function terminalStateLabel(summary) {
    const causeMap = {
      USER_CANCELLED: "사용자 취소",
      DETACHED_GUARD_EXPIRED: "연결 분리 보호 종료",
      TRANSPORT_DISCONNECTED: "연결 종료 (재연결 복구 가능)",
      PROVIDER_AUTH_401: "제공자 인증 제한",
      PROVIDER_FORBIDDEN_403: "제공자 권한 제한",
      PROVIDER_RATE_LIMIT_429: "제공자 요청 제한",
      LOCAL_WAIT_EXPIRED: "응답 대기 시간 만료",
      LATE_AFTER_DEADLINE: "마감 이후 지연 응답 차단",
      VALIDATION_OR_EVIDENCE_HELD: "근거 검증 보류"
    };
    return causeMap[summary["chat.run.terminalCause"]] || null;
  }

  function showOverview(state, fields) {
    const summary = state.summaryFields;
    mergeOverviewFields(summary, fields);
    const model = summary.observedModel ?? "미관측";
    const provider = summary.observedProvider ?? "미관측";
    const promptSources = summary['prompt.citableEvidenceCount'] ?? "미관측";
    const publicSources = summary['finalAnswer.publicEvidenceCount'] ?? "미관측";
    const occurrences = bodyCitationCount(state, publicSources) ?? "미관측";
    const firstBody = summary.controllerFirstBodyMs;
    const firstBodyLabel = firstBody == null ? "미관측" : firstBody.toLocaleString("ko-KR") + " ms";
    const mode = summary['orch.mode'] ?? "미관측";
    const web = publicSummaries.get(state.assistant)?.mechanismProjection?.lanes?.web;
    const describe = window.AwxChatMechanismProjection?.describeSearchRow;
    const observations = describe && web?.rows?.map(row => {
      const { provider, text } = describe(row, !web.authoritative);
      return provider + ": " + text;
    });
    state.overview.textContent = "이 답변 추적 · 모델: " + model +
      (summary.requestedModel ? " · 요청 모델: " + summary.requestedModel : "") +
      " · 응답 제공자: " + provider + (observations?.length ? " · " + observations.join(" · ") : "") +
      (web?.observationNote ? " · 검색 기록 상태: " + web.observationNote : "") +
      " · 내부 벡터 검색 요청: " + (summary.ragRequested === false ? "OFF" : summary.ragRequested === true ? "ON" : "미관측") +
      " · 벡터 검색 실행: " + (summary.vectorRetrieval ?? "미관측") +
      (summary.retrievalFusion ? " · 검색 융합: " + summary.retrievalFusion : "") +
      " · 웹 요청: " + (summary.webRequested === false ? "OFF" : summary.webRequested === true ? "ON" : "미관측") +
      (summary.originFetch ? " · 외부 원문: " + summary.originFetch : "") +
      " · 프롬프트 인용 가능 출처: " + promptSources + " · 최종 공개 출처: " + publicSources +
      " · 본문 인용 횟수: " + occurrences +
      (summary.guardPartialProse ? " · 가드: 본문 허용, 메모리 저장 제외" : "") +
      " · 컨트롤러 시작 → 첫 본문: " + firstBodyLabel + " · 제공자 TTFT: 미관측 · 모드: " + mode;
    if (summary.outputPathLabel) state.overview.textContent += " · 출력 경로: " + summary.outputPathLabel;
    if (summary["chat.llm.authOnly"] === true) state.overview.textContent += " · OAuth 전용 생성";
    for (const [key, label] of [
      ["fallbackCount", "생성 대체 횟수"], ["fallbackReason", "생성 대체 사유"],
      ["embed.apiLane.servingProvider", "임베딩 제공자"], ["embed.apiLane.fallbackReason", "임베딩 대체 사유"],
      ["rerank.chain.backend", "리랭킹 백엔드"], ["rerank.api.disabledReason", "리랭킹 API 비활성 사유"]
    ]) {
      if (summary[key] != null) state.overview.textContent += " · " + label + ": " + summary[key];
    }
    const stages = planStageLines(summary.planStages);
    if (stages.length) state.overview.textContent += " · " + stages.join(" / ");
    const codex = codexSearchLabel(summary);
    if (codex) state.overview.textContent += " · Codex 검색: " + codex;
    if (summary.agentVerification) state.overview.textContent += " · 에이전트 검증: " + summary.agentVerification;
    if (summary.lineageStatus) {
      state.overview.textContent += " · 근거 계보: " + summary.lineageStatus
        + (summary.lineageSilentDrop === true ? " (누락 감지)" : "");
    }
    if (summary["execution.events.count"] != null) {
      state.overview.textContent += " · 실행 이벤트: " + summary["execution.events.count"] + "건";
    }
    if (summary["timeBudget.policy.decision"]) {
      const tbParts = [summary["timeBudget.policy.decision"]];
      if (summary["timeBudget.policy.causeClass"] && summary["timeBudget.policy.causeClass"] !== "NONE") {
        tbParts.push(summary["timeBudget.policy.causeClass"]);
      }
      if (summary["timeBudget.policy.pivotReason"]) tbParts.push(summary["timeBudget.policy.pivotReason"]);
      if (summary["timeBudget.policy.elapsedMs"] != null && summary["timeBudget.policy.budgetMs"] != null) {
        tbParts.push(summary["timeBudget.policy.elapsedMs"] + "/" + summary["timeBudget.policy.budgetMs"] + "ms");
      }
      if (summary["timeBudget.policy.routePath"]) tbParts.push("경로 " + summary["timeBudget.policy.routePath"]);
      state.overview.textContent += " · 시간예산 정책: " + tbParts.join(" · ");
    }
    const selfAskSummary = selfAskExplorationLabel(summary);
    if (selfAskSummary) state.overview.textContent += " · Self-Ask 탐색: " + selfAskSummary;
    const terminalSummary = terminalStateLabel(summary);
    if (terminalSummary) state.overview.textContent += " · 연결·종료: " + terminalSummary;
    const overall = summary.subsystems?.overallState;
    if (subsystemLabels.has(overall)) state.overview.textContent += " · 하위상태: " + subsystemLabels.get(overall);
    if (summary.novaAnalyzeTimedOut) state.overview.textContent += " · NovaAnalyze: 시간 초과";
    renderSubsystemBadges(state, summary);
    state.slot.hidden = !enabled();
    state.summaryAvailable = true;
    return summary;
  }

  function upsertSummary(assistant, fields, options = {}) {
    if (options.restored && !Object.prototype.hasOwnProperty.call(fields || {}, "retrievalFusion")) {
      const saved = fields?.executionTrace?.facts?.["retrieval.fusion.completed.v1"];
      if (saved && typeof saved.method === "string") {
        const { method, nonemptyInputs, outputCount } = saved;
        fields = { ...fields, retrievalFusion: { method, nonemptyInputs, outputCount } };
      }
    }
    const publicView = window.AwxChatProgressView;
    if (publicView && assistant) {
      const summary = publicSummaries.get(assistant) || {};
      mergeOverviewFields(summary, fields);
      mergeCompression(summary, fields);
      if (fields?.executionTrace?.facts) summary.executionTrace = fields.executionTrace;
      if (Array.isArray(fields?.executionEvents)) summary.executionEvents = fields.executionEvents.slice(0, 32);
      if (Array.isArray(fields?.traceEvidence)) summary.traceEvidence = fields.traceEvidence.slice(0, 16);
      const projector = window.AwxChatMechanismProjection;
      if (projector?.buildMechanismProjection) {
        summary.mechanismProjection = projector.buildMechanismProjection(
          summary.mechanismProjection, summary, fields, { restored: Boolean(options.restored) }
        );
      }
      publicSummaries.set(assistant, summary);
      if (options.restored) publicView.restore?.(assistant, summary);
      else publicView.capture(assistant, summary);
    }
    if (!enabled()) {
      const preference = tracePreference();
      if (preference !== "checking" && preference !== "unavailable") return null;
      const state = ensurePanel(assistant);
      if (!state) return null;
      showPreferenceNotice(state, preference);
      return state.panel;
    }
    const state = ensurePanel(assistant);
    if (!state) return null;
    if (!options.restored) state.live = true;
    state.panel.hidden = false;
    showOverview(state, fields || {});
    updateTraceAction(state);
    // Live graph binding follows this summary update in the final-event handler.
    if (!options.restored && Array.isArray(fields?.traceEvidence)) {
      queueMicrotask(() => {
        if (enabled() && state.panel.isConnected && byAssistant.get(assistant) === state) showOverview(state, {});
      });
    }
    return state.panel;
  }

  function upsertLegacySummary(assistant, legacyTrace) {
    if (legacyTrace !== true || !enabled()) return null;
    const state = ensurePanel(assistant);
    if (!state || state.snapshotId) return null;
    state.panel.hidden = false;
    state.slot.hidden = false;
    state.overview.textContent = "이 답변의 과거 Trace · 상세 미보존";
    state.summaryAvailable = true;
    return state.panel;
  }

  function openAnswerTrace(assistant) {
    const state = byAssistant.get(assistant);
    if (!enabled() || !state || !state.panel.isConnected || state.panel.hidden) {
      return window.AwxChatProgressView?.open?.(assistant) === true;
    }
    state.manualPanel = true;
    state.panel.open = true;
    state.panel.querySelector("summary")?.focus();
    return true;
  }

  function needsRecovery(assistant) {
    const state = byAssistant.get(assistant);
    return enabled() && !retiredAssistants.has(assistant) && !state?.snapshotId && !state?.liveFinal;
  }

  function sanitizedTrace(html, snapshot) {
    if (!window.DOMPurify || typeof window.DOMPurify.sanitize !== "function") return null;
    const source = String(html || "");
    if (!source || source.length > MAX_HTML) return null;
    const fragment = window.DOMPurify.sanitize(source, {
      RETURN_DOM_FRAGMENT: true,
      ALLOWED_TAGS: TAGS,
      ALLOWED_ATTR: ["class", "colspan", "rowspan"],
      FORBID_TAGS: ["script", "style", "iframe", "object", "embed", "form", "input",
        "img", "svg", "math", "link", "meta", "audio", "video", "source"],
      FORBID_ATTR: ["id", "name", "style", "href", "src", "srcset"],
      ALLOW_DATA_ATTR: false,
      ALLOW_ARIA_ATTR: false
    });
    if (!fragment || fragment.nodeType !== 11) return null;
    for (const node of fragment.querySelectorAll("[class]")) {
      const classes = Array.from(node.classList).filter(value =>
        /^(?:search-trace|trace-[a-z0-9-]+|small|text-muted)$/.test(value));
      node.className = classes.join(" ");
    }
    boundTraceMarkup(fragment);
    if (!snapshot) return fragment;
    // A stored snapshot can be a whole HTML document. Only its sanitized trace
    // panel crosses into the live page; head/style/script never does.
    const details = fragment.querySelector("details.search-trace");
    if (details) return details;
    // Older metadata-only snapshots have a section root. Accept only the two
    // producer shapes, then wrap the sanitized section as a summary, not search detail.
    const markers = Array.from(source.matchAll(/<section data-trace="(trace-memory|chat-harmony)" data-kind="metadata-only">/g));
    if (markers.length !== 1) return null;
    const metadata = markers[0];
    const bare = source.trim().startsWith(metadata[0]) && source.trim().endsWith("</section>");
    const wrapped = source.startsWith('<!doctype html><html><head><meta charset="utf-8"/>') &&
      source.includes("<title>Trace Snapshot ") &&
      source.includes("</head><body><h2>Trace Snapshot</h2><table>") &&
      source.endsWith("</body></html>");
    if (!bare && !wrapped) return null;
    const sections = fragment.querySelectorAll("section");
    if (sections.length !== 1) return null;
    const section = sections[0];
    const heading = section.querySelectorAll("h3");
    const lists = section.querySelectorAll("dl");
    const expectedHeading = metadata[1] === "trace-memory"
      ? "Trace Memory Checkpoint" : "Chat Harmony Trace";
    const maxLists = metadata[1] === "trace-memory" ? 1 : 3;
    if (heading.length !== 1 || heading[0].textContent.trim() !== expectedHeading ||
        lists.length < 1 || lists.length > maxLists ||
        lists[0].querySelectorAll("dt").length === 0) return null;
    const summaryOnly = document.createElement("details");
    summaryOnly.className = "search-trace trace-metadata-only";
    const summary = document.createElement("summary");
    summary.textContent = "진단 요약만 저장됨";
    summaryOnly.append(summary, section);
    return summaryOnly;
  }

  function expectedSnapshotResponse(response, path) {
    if (response.redirected || !response.url) return false;
    const contentType = response.headers?.get?.("content-type") || "";
    if (!/^text\/html(?:\s*;|$)/i.test(contentType)) return false;
    try {
      const expected = new URL(path, window.location.href);
      const actual = new URL(response.url, window.location.href);
      return actual.origin === expected.origin && actual.pathname === expected.pathname &&
        actual.search === expected.search && !actual.hash;
    } catch (_) {
      return false;
    }
  }

  function expectedSnapshotMarkup(html) {
    const source = String(html || "").trim();
    if (source.startsWith('<!doctype html><html data-trace-redacted="1">')) return true;
    const markedDetails = /^<details data-trace-redacted="1" class="search-trace(?:\s|\")/;
    if (markedDetails.test(source)) return true;
    if (source.startsWith('<!doctype html><html><head><meta charset="utf-8"/>')) {
      const body = source.indexOf('</head><body><h2>Trace Snapshot</h2><table>');
      const metadataEnd = body < 0 ? -1 : source.indexOf('</table>', body);
      if (metadataEnd >= 0 && markedDetails.test(source.slice(metadataEnd + '</table>'.length))) return true;
    }
    const metadata = /<section data-trace="(?:trace-memory|chat-harmony)" data-kind="metadata-only">/.test(source);
    return metadata && (source.startsWith('<section data-trace="') ||
      source.startsWith('<!doctype html><html><head><meta charset="utf-8"/>'));
  }

  function boundTraceMarkup(fragment) {
    const holder = document.createElement("div");
    holder.appendChild(fragment);
    const tables = [];
    for (const table of holder.querySelectorAll("table")) {
      // Layout rows hold later diagnostic groups; nested data rows never spend
      // their parent's budget. Header rows are not data.
      if (table.classList.contains("trace-kv") || table.querySelector("table")) continue;
      const rows = Array.from(table.querySelectorAll("tr")).filter(row =>
        row.closest("table") === table && row.parentElement.tagName !== "THEAD" &&
        Array.from(row.cells).some(cell => cell.tagName === "TD"));
      const total = rows.length;
      for (const row of rows.splice(100)) row.remove();
      const note = document.createElement("p");
      note.className = "trace-row-limit small text-muted";
      table.after(note);
      const update = () => {
        note.textContent = "total=" + total + " displayed=" + rows.length +
          " omitted=" + (total - rows.length);
      };
      update();
      tables.push({ rows, update });
    }
    // Budget sanitized, complete DOM nodes rather than cutting source markup
    // inside a tag, character, or later terminal/failure group.
    const budget = MAX_HTML - 256;
    let size = holder.innerHTML.length;
    const omitted = size > budget;
    if (omitted) {
      for (const entry of tables) {
        while (size > budget && entry.rows.length) {
          const row = entry.rows.pop();
          size -= row.outerHTML.length;
          row.remove();
        }
        entry.update();
      }
      size = holder.innerHTML.length;
      const walker = document.createTreeWalker(holder, NodeFilter.SHOW_TEXT);
      const texts = [];
      while (walker.nextNode()) {
        if (walker.currentNode.length > 256) texts.push(walker.currentNode);
      }
      texts.sort((a, b) => b.length - a.length);
      for (const node of texts) {
        if (size <= budget) break;
        const keep = Math.max(128, node.length - (size - budget) - 128);
        // Never leave a dangling UTF-16 high surrogate at the text boundary.
        node.data = node.data.slice(0, keep).replace(/[\uD800-\uDBFF]$/, "") + "…";
        size = holder.innerHTML.length;
      }
      if (size > budget) {
        // Pathological markup alone can exhaust the budget. Fail explicitly,
        // never present an arbitrary partial document as a complete trace.
        holder.replaceChildren();
      }
      const note = document.createElement("p");
      note.className = "trace-size-limit small text-muted";
      note.textContent = "표시 크기 제한으로 세부 항목 일부 생략됨";
      const root = holder.querySelector("details.search-trace, section");
      (root || holder).appendChild(note);
    }
    fragment.append(...holder.childNodes);
  }

  function wireTraceSteps(safe) {
    for (const panel of safe.querySelectorAll("details.trace-steps-panel")) {
      const table = panel.querySelector("table.trace-steps-table");
      const tbody = table?.querySelector("tbody");
      const controls = panel.querySelector(".trace-steps-controls");
      if (!tbody || !controls) continue;
      const rows = Array.from(tbody.querySelectorAll("tr"));
      const entries = rows.map((row, order) => {
        const cells = Array.from(row.querySelectorAll("td"));
        if (cells.length !== 5 && cells.length !== 6) return null;
        const values = cells.map(cell => cell.textContent.trim());
        const numeric = value => /^\d+(?:\.\d+)?$/.test(value) ? Number(value) : null;
        const duration = /^(\d+(?:[.,]\d+)?)(ms|s)$/.exec(values.at(-1));
        return { row, order, query: values[1].toLowerCase(),
          idx: numeric(values[0]), qlen: cells.length === 6 ? numeric(values[2]) : null,
          returned: numeric(values.at(-3)), kept: numeric(values.at(-2)),
          took: duration ? Number(duration[1].replace(",", ".")) * (duration[2] === "s" ? 1000 : 1) : null };
      }).filter(Boolean);
      if (!entries.length) continue;
      controls.replaceChildren();
      const checkbox = label => {
        const wrapper = document.createElement("label");
        const input = document.createElement("input");
        input.type = "checkbox";
        const text = document.createElement("span");
        text.textContent = label;
        wrapper.append(input, text);
        controls.appendChild(wrapper);
        return input;
      };
      const nonOk = checkbox("non-ok");
      const slow = checkbox("slow (1000ms 이상)");
      const query = document.createElement("input");
      query.type = "search";
      query.setAttribute("aria-label", "표시된 검색어 필터");
      controls.appendChild(query);
      const sort = document.createElement("select");
      sort.setAttribute("aria-label", "검색 단계 정렬 항목");
      for (const key of ["idx", "query", ...(entries.some(entry => entry.qlen != null) ? ["qlen"] : []),
        "returned", "kept", "took"]) {
        const option = document.createElement("option");
        option.value = key;
        option.textContent = key === "idx" ? "#" : key;
        sort.appendChild(option);
      }
      sort.value = "idx";
      controls.appendChild(sort);
      const direction = document.createElement("select");
      direction.setAttribute("aria-label", "검색 단계 정렬 방향");
      for (const [value, label] of [["asc", "오름차순"], ["desc", "내림차순"]]) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        direction.appendChild(option);
      }
      direction.value = "asc";
      controls.appendChild(direction);
      const apply = () => {
        const term = String(query.value || "").trim().toLowerCase();
        for (const entry of entries) {
          entry.row.hidden = Boolean((term && !entry.query.includes(term)) ||
            (nonOk.checked && !(entry.returned === 0 || entry.kept === 0)) ||
            (slow.checked && !(entry.took != null && entry.took >= 1000)));
        }
        for (const row of rows) if (!entries.some(entry => entry.row === row)) {
          row.hidden = Boolean(term || nonOk.checked || slow.checked);
        }
      };
      const reorder = () => {
        const key = sort.value;
        const descending = direction.value === "desc";
        entries.sort((a, b) => {
          const left = a[key], right = b[key];
          if (left == null) return right == null ? a.order - b.order : 1;
          if (right == null) return -1;
          const order = key === "query" ? left.localeCompare(right) : left - right;
          return (descending ? -order : order) || a.order - b.order;
        });
        for (const entry of entries) tbody.appendChild(entry.row);
        for (const row of rows) if (!entries.some(entry => entry.row === row)) tbody.appendChild(row);
      };
      query.addEventListener("input", apply);
      nonOk.addEventListener("change", apply);
      slow.addEventListener("change", apply);
      sort.addEventListener("change", reorder);
      direction.addEventListener("change", reorder);
      apply();
    }
  }

  function wirePipelineEvents(safe) {
    for (const table of safe.querySelectorAll("table.trace-pipeline-events-table")) {
      const tbody = table.querySelector("tbody");
      if (!tbody || !table.parentElement) continue;
      const rows = Array.from(tbody.querySelectorAll("tr"));
      if (!rows.length || rows.length > 200) continue;
      const entries = rows.map((row, order) => {
        const cells = Array.from(row.querySelectorAll("td"));
        if (cells.length !== 8) return null;
        const values = cells.map(cell => cell.textContent.trim());
        const count = key => {
          const match = new RegExp("(?:^|\\s)" + key + "=(\\d+)(?:\\s|$)").exec(values[5]);
          return match ? Number(match[1]) : null;
        };
        return { row, order, idx: /^\d+$/.test(values[0]) ? Number(values[0]) : null,
          stage: values[2], status: values[4].toLowerCase(),
          returned: count("returned"), kept: count("afterFilter"), took: count("ms") };
      }).filter(Boolean);
      if (!entries.length) continue;
      const controls = document.createElement("div");
      controls.className = "trace-pipeline-controls";
      const checkbox = label => {
        const wrapper = document.createElement("label");
        const input = document.createElement("input");
        input.type = "checkbox";
        const caption = document.createElement("span");
        caption.textContent = label;
        wrapper.append(input, caption);
        controls.appendChild(wrapper);
        return input;
      };
      const nonOk = checkbox("non-ok");
      const slow = checkbox("slow (1000ms 이상)");
      const stage = document.createElement("select");
      stage.setAttribute("aria-label", "RAG 단계 필터");
      const stageValues = ["", ...new Set(entries.map(entry => entry.stage)
        .filter(value => /^[A-Za-z][A-Za-z0-9_.-]{0,63}$/.test(value)))].slice(0, 33);
      for (const value of stageValues) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value || "모든 단계";
        stage.appendChild(option);
      }
      stage.value = "";
      controls.appendChild(stage);
      const sort = document.createElement("select");
      sort.setAttribute("aria-label", "RAG 이벤트 정렬 항목");
      for (const [key, label] of [["idx", "#"], ["returned", "returned"],
        ["kept", "afterFilter"], ["took", "ms"]]) {
        const option = document.createElement("option");
        option.value = key;
        option.textContent = label;
        sort.appendChild(option);
      }
      sort.value = "idx";
      controls.appendChild(sort);
      const direction = document.createElement("select");
      direction.setAttribute("aria-label", "RAG 이벤트 정렬 방향");
      for (const [value, label] of [["asc", "오름차순"], ["desc", "내림차순"]]) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        direction.appendChild(option);
      }
      direction.value = "asc";
      controls.appendChild(direction);
      table.parentElement.insertBefore(controls, table);
      const apply = () => {
        for (const entry of entries) {
          entry.row.hidden = Boolean((stage.value && entry.stage !== stage.value) ||
            (nonOk.checked && ["ok", "success", "done", "completed", "executed"].includes(entry.status)) ||
            (slow.checked && !(entry.took != null && entry.took >= 1000)));
        }
        for (const row of rows) if (!entries.some(entry => entry.row === row)) {
          row.hidden = Boolean(stage.value || nonOk.checked || slow.checked);
        }
      };
      const reorder = () => {
        const key = sort.value;
        const descending = direction.value === "desc";
        entries.sort((a, b) => {
          const left = a[key], right = b[key];
          if (left == null) return right == null ? a.order - b.order : 1;
          if (right == null) return -1;
          const order = left - right;
          return (descending ? -order : order) || a.order - b.order;
        });
        for (const entry of entries) tbody.appendChild(entry.row);
        for (const row of rows) if (!entries.some(entry => entry.row === row)) tbody.appendChild(row);
      };
      nonOk.addEventListener("change", apply);
      slow.addEventListener("change", apply);
      stage.addEventListener("change", apply);
      sort.addEventListener("change", reorder);
      direction.addEventListener("change", reorder);
      apply();
    }
  }

  function awaitRows(group) {
    const tbody = group.querySelector("table.trace-await-table > tbody");
    if (!tbody) return null;
    const rows = [...tbody.rows].flatMap((row, order) => {
      if (row.cells.length !== 9 || row.cells[0].tagName !== "TD") return [];
      const cells = [...row.cells].map(cell => cell.textContent.trim().replace(/\s+/g, " "));
      const cause = cells[4].toLowerCase();
      const number = value => /^\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value)) ? Number(value) : null;
      return [{ row, order, cells, stage: cells[1].toLowerCase(), engine: cells[2],
        nonOk: row.classList.contains("trace-await-non-ok") || !/^(?:ok|done|done_null|missing_future|skip_.*)$/.test(cause),
        timeout: row.classList.contains("trace-await-timeout") || /^(?:timeout|budget_exhausted|timeout_soft|timeout_hard)$/.test(cause),
        budget: number(cells[5]), waited: number(cells[6]) }];
    });
    return rows.length ? { group, tbody, rows } : null;
  }

  function wireAwaitControls(safe) {
    for (const panel of safe.querySelectorAll("details.trace-await")) {
      const controls = panel.querySelector(".trace-await-controls");
      const groups = [...panel.querySelectorAll("details.trace-await-engine")].map(awaitRows).filter(Boolean);
      if (!controls || !groups.length) continue;
      controls.replaceChildren();
      controls.classList.add("trace-pipeline-controls");
      const select = (label, choices) => {
        const input = document.createElement("select");
        input.setAttribute("aria-label", "Web Await " + label);
        for (const [value, caption] of choices) {
          const option = document.createElement("option");
          option.value = value;
          option.textContent = caption;
          input.appendChild(option);
        }
        controls.appendChild(input);
        return input;
      };
      const checkbox = caption => {
        const label = document.createElement("label");
        const input = document.createElement("input");
        input.type = "checkbox";
        input.setAttribute("aria-label", "Web Await " + caption);
        label.append(input, " " + caption);
        controls.appendChild(label);
        return input;
      };
      const timeout = checkbox("타임아웃만");
      const nonOk = checkbox("non-ok만");
      const stage = select("단계", [["", "모든 단계"], ["soft", "Soft"], ["hard", "Hard"]]);
      const engines = [...new Set(groups.flatMap(({ rows }) => rows.map(entry => entry.engine)))].filter(Boolean);
      const engine = select("엔진", [["", "모든 엔진"], ...engines.map(value => [value, value])]);
      const sort = select("정렬", [["original", "기록 순서"], ["waited", "대기 시간 내림차순"],
        ["budget", "제한 시간 내림차순"]]);
      const apply = () => {
        for (const { group, tbody, rows } of groups) {
          const key = sort.value;
          rows.sort((a, b) => {
            if (key === "original") return a.order - b.order;
            if (a[key] == null) return b[key] == null ? a.order - b.order : 1;
            if (b[key] == null) return -1;
            return b[key] - a[key] || a.order - b.order;
          });
          for (const entry of rows) {
            entry.row.hidden = (timeout.checked && !entry.timeout) || (nonOk.checked && !entry.nonOk)
              || Boolean(stage.value && stage.value !== entry.stage) || Boolean(engine.value && engine.value !== entry.engine);
            tbody.appendChild(entry.row);
          }
          group.hidden = rows.every(entry => entry.row.hidden);
        }
      };
      for (const input of [timeout, nonOk, stage, engine, sort]) input.addEventListener("change", apply);
      appendAwaitCopy(controls, groups);
    }
  }

  function appendAwaitCopy(controls, groups) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "trace-await-copy";
    button.textContent = "표시 행 복사";
    const result = document.createElement("span");
    result.setAttribute("role", "status");
    button.addEventListener("click", async () => {
      const rows = groups.flatMap(({ rows }) => rows.filter(entry => !entry.row.hidden));
      if (!rows.length) {
        result.textContent = "복사할 행 없음";
        return;
      }
      try {
        await navigator.clipboard.writeText(rows.map(entry => entry.cells.join("\t")).join("\n"));
        result.textContent = "복사됨";
      } catch (_) {
        result.textContent = "복사할 수 없음";
      }
    });
    controls.append(button, result);
  }

  function applyTraceDisclosure(state, markup, snapshot) {
    const parts = disclosureParts.map(part =>
      markup.matches?.(part) ? markup : markup.querySelector(part));
    const suggested = parts.slice(0, 2).some(node => node?.classList.contains("trace-open-suggested"));
    let focusTarget;
    for (const [index, details] of parts.entries()) {
      if (!details) continue;
      const part = disclosureParts[index];
      const previous = state.body.querySelector(part);
      if (previous?.firstElementChild === document.activeElement) focusTarget = details.firstElementChild;
      if (state.manualParts.has(part) && previous) details.open = previous.open;
      else details.open = index === 0 ? suggested : details.classList.contains("trace-open-suggested");
    }
    if (!snapshot && suggested && !state.autoOpened) {
      state.autoOpened = true;
      if (!state.manualPanel) state.panel.open = true;
    }
    return focusTarget;
  }

  function recognizeSavedAblation(markup) {
    if (markup.querySelector(ablationSelector)) return;
    for (const details of markup.querySelectorAll(".trace-orch details")) {
      const callout = details.parentElement?.parentElement;
      if (details.firstElementChild?.textContent?.trim() === "Top contributors" &&
          callout?.firstElementChild?.textContent?.trim() === "Trace-Ablation Attribution" &&
          details.querySelector("ol > li")) {
        callout.classList.add("trace-ablation");
        details.classList.add("trace-ablation-contributors");
        return;
      }
    }
    const summary = markup.querySelector(".trace-ablation-summary:not(.trace-ablation-status)");
    if (/^outcome=\S+ \/ risk=\d\.\d{3} \/ v=/.test(summary?.querySelector("div")?.textContent || "") &&
        /top=(?!NOT_OBSERVED)/.test(summary?.lastElementChild?.textContent || "")) {
      summary.classList.add("trace-ablation-saved");
    }
  }

  function showHtml(state, html, snapshot, suppliedStatus) {
    try {
      if (snapshot && String(html).trimEnd().endsWith("<!-- truncated -->")) {
        status(state, "저장 한도로 상세가 잘렸습니다. 답변의 실행 요약은 계속 표시됩니다.");
        return false;
      }
      const safe = sanitizedTrace(html, snapshot);
      if (!safe) {
        if (!state.liveFinal && !state.loaded) status(state, String(html || "").length > MAX_HTML
          ? "트레이스 크기 제한: 60,000자 초과. 잘린 상세 대신 저장된 요약을 확인하세요."
          : "트레이스 표시 불가");
        return false;
      }
      const root = safe.matches?.("details.search-trace") ? safe : safe.querySelector("details.search-trace");
      const preview = root?.classList.contains("trace-preview");
      const summaryOnly = suppliedStatus === "not_observed" || suppliedStatus === "summary_only" ||
        root?.classList.contains("trace-metadata-only") ||
        /\btrace_unavailable\b/.test(root?.firstElementChild?.textContent || "");
      if (preview && (snapshot || state.loaded || state.liveFinal || state.detailStatus)) return false;
      if (!snapshot && state.liveFinal && (!root?.classList.contains("trace-final") || summaryOnly)) return false;
      if (summaryOnly && state.livePreview) return "summary";
      if (!preview) recognizeSavedAblation(safe);
      wireTraceSteps(safe);
      wirePipelineEvents(safe);
      wireAwaitControls(safe);
      const focusTarget = applyTraceDisclosure(state, safe, snapshot);
      state.body.replaceChildren(safe);
      state.livePreview = Boolean(preview);
      if (preview) {
        const notice = document.createElement("p");
        notice.className = "awx-trace-status";
        notice.textContent = "검색 중 수신한 임시 상세입니다.";
        state.body.prepend(notice);
      }
      focusTarget?.focus({ preventScroll: true });
      return preview ? "preview" : summaryOnly ? "summary" : "final";
    } catch (_) {
      if (!state.liveFinal && !state.loaded) status(state, "트레이스 표시 불가");
      return false;
    }
  }

  function upsert(assistant, view) {
    if (!enabled()) return null;
    const html = typeof view?.html === "string" && view.html.trim() ? view.html : null;
    const detailStatus = DETAIL_STATUSES.has(view?.detailStatus) ? view.detailStatus : null;
    const detailReason = DETAIL_REASONS.has(view?.detailReason) ? view.detailReason : null;
    if (!html && (!detailStatus || detailStatus === "observed")) return null;
    const state = ensurePanel(assistant);
    if (!state) return null;
    state.live = true;
    state.panel.hidden = false;
    state.slot.hidden = false;
    const kind = html && showHtml(state, html, false, detailStatus);
    if (kind === "final") {
      state.liveFinal = true;
      state.detailStatus = detailStatus === "not_requested" ? detailStatus : "observed";
      state.detailReason = null;
      if (state.loading) abortSnapshot(state);
      if (state.ablationRequested && state.panel.open && revealAblation(state)) state.ablationRequested = false;
    } else if (!state.liveFinal && !state.loaded && kind !== "preview") {
      if (detailStatus && detailStatus !== "observed") {
        state.detailStatus = detailStatus;
        state.detailReason = detailReason;
        if (!html || state.livePreview) status(state, detailStatus === "not_requested" ? "정책에 따라 웹 검색을 생략했습니다."
          : detailReason === "sse_utf8_limit" ? "전송 크기 제한으로 상세를 생략했습니다. 저장된 상세를 확인할 수 있습니다."
          : detailReason === "raw_search_detail_unavailable" ? "검색은 관측됐지만 원시 상세를 수집하지 못했습니다."
          : detailReason === "detail_render_failed" ? "상세 화면을 생성하지 못했습니다."
          : detailReason === "detail_serialization_failed" ? "상세 기록을 전송 가능한 형태로 만들지 못했습니다."
          : "원시 상세를 확인하지 못했습니다.");
      } else if (kind === "summary" || html?.length > MAX_HTML) {
        state.detailStatus = "summary_only";
      }
    }
    updateTraceAction(state);
    return state.panel;
  }

  function upsertDiagnostic(assistant, kind, detail, eventKey) {
    const runtime = kind === "runtime" && RUNTIME_KINDS.has(eventKey);
    if (!enabled() || !detail || (!runtime && kind !== "trace" && kind !== "score")) return null;
    const state = ensurePanel(assistant);
    if (!state) return null;
    const key = kind === "trace" ? "trace" : runtime ? "runtime:" + eventKey
      : "score:" + String(eventKey || "").slice(0, 512);
    const previous = state.diagnosticNodes.get(key);
    if (previous) previous.remove();
    if (kind === "score" && !previous) {
      state.scoreKeys.push(key);
      if (state.scoreKeys.length > MAX_SCORE_EVENTS) {
        const oldest = state.scoreKeys.shift();
        state.diagnosticNodes.get(oldest)?.remove();
        state.diagnosticNodes.delete(oldest);
      }
    }
    if (runtime) {
      detail.removeAttribute("aria-hidden");
      detail.removeAttribute("role");
    }
    state.signals.appendChild(detail);
    state.diagnosticNodes.set(key, detail);
    state.live = true;
    state.panel.hidden = false;
    state.slot.hidden = false;
    return detail;
  }

  function restore(assistant, turnTrace) {
    if (!enabled()) return null;
    const snapshotId = typeof turnTrace?.snapshotId === "string" ? turnTrace.snapshotId : "";
    if (!SNAPSHOT_ID.test(snapshotId)) return null;
    const fields = turnTrace.fields && typeof turnTrace.fields === "object" ? turnTrace.fields : {};
    const sessionId = fields.sessionId;
    if (sessionId !== undefined && (typeof sessionId !== "string" || !/^[1-9][0-9]{0,15}$/.test(sessionId)
        || !Number.isSafeInteger(Number(sessionId)))) return null;
    const state = ensurePanel(assistant);
    if (!state) return null;
    state.panel.hidden = false;
    const rebind = state.snapshotId !== null && (state.snapshotId !== snapshotId || state.sessionId !== sessionId);
    if (state.snapshotId !== snapshotId || state.sessionId !== sessionId) {
      // First binding belongs to this assistant; a later identity change must
      // never carry observations from a previous answer or session.
      if (rebind) {
        publicSummaries.delete(assistant);
        state.summaryFields = {};
        state.signals.replaceChildren();
        state.diagnosticNodes.clear();
        state.scoreKeys.length = 0;
        state.liveFinal = false;
        state.livePreview = false;
        state.detailStatus = null;
        state.detailReason = null;
        state.body.replaceChildren();
        state.panel.open = false;
        state.autoOpened = false;
        state.manualPanel = false;
        state.manualParts.clear();
        state.ablationRequested = false;
      }
      abortSnapshot(state);
      state.snapshotId = snapshotId;
      state.sessionId = sessionId;
      state.loaded = false;
      delete state.panel.dataset.traceStorage;
      delete state.panel.dataset.traceError;
    }
    state.panel.dataset.traceSnapshotId = snapshotId;
    state.metadata.replaceChildren();
    const list = document.createElement("dl");
    for (const key of Object.keys(fields).slice(0, 16)) {
      const value = fields[key];
      if (!FIELD_KEY.test(key) || typeof value !== "string" || !FIELD_VALUE.test(value)) continue;
      const term = document.createElement("dt");
      term.textContent = key;
      const description = document.createElement("dd");
      description.textContent = value;
      list.append(term, description);
    }
    state.metadata.replaceChildren(list, state.signals);
    const summary = showOverview(state, fields);
    try {
      const pubSummary = { ...summary, ...publicSummaries.get(assistant) };
      const projector = window.AwxChatMechanismProjection;
      if (projector?.buildMechanismProjection) {
        const fieldsInput = fields?.executionTrace ? fields : { ...(fields || {}), executionTrace: { facts: fields || {} } };
        pubSummary.mechanismProjection = projector.buildMechanismProjection(
          pubSummary.mechanismProjection, pubSummary, fieldsInput, { restored: true, rebind: Boolean(rebind) }
        );
      }
      publicSummaries.set(assistant, pubSummary);
      window.AwxChatProgressView?.restore?.(assistant, pubSummary, rebind);
    } catch { /* Saved answers remain available if the optional execution summary fails. */ }
    if (sessionId) {
      const download = document.createElement("a");
      download.className = "awx-trace-download";
      download.textContent = "이 답변 진단 내려받기";
      download.href = "/api/chat/sessions/" + sessionId + "/traces/" +
        encodeURIComponent(snapshotId) + "/html?format=bundle";
      download.download = "answer-trace-bundle.zip";
      state.metadata.appendChild(download);
    }
    if (!state.live && !state.loaded) status(state, "저장된 요약입니다. 상세는 펼칠 때 조회합니다.");
    updateTraceAction(state);
    if (state.panel.open && !state.liveFinal) loadSnapshot(state);
    return state.panel;
  }

  async function loadSnapshot(state) {
    if (!enabled() || !state.snapshotId || state.loaded || state.loading || !state.panel.isConnected) return;
    if (state.panel.dataset.traceError === "unauthorized" || state.panel.dataset.traceError === "rate_limit") return;
    if (activeSnapshotFetches >= MAX_SNAPSHOT_FETCHES) {
      status(state, "상세 조회가 진행 중입니다. 잠시 후 다시 펼쳐 주세요.");
      return;
    }
    const version = ++state.version;
    const snapshotId = state.snapshotId;
    const controller = new AbortController();
    state.controller = controller;
    state.loading = true;
    activeSnapshotFetches += 1;
    status(state, "상세 트레이스를 조회하는 중입니다.");
    let timeoutId;
    let timedOut = false;
    const timeout = new Promise((_, reject) => {
      timeoutId = setTimeout(() => {
        timedOut = true;
        controller.abort();
        reject(new Error("snapshot-fetch-timeout"));
      }, SNAPSHOT_FETCH_TIMEOUT_MS);
    });
    try {
      const detailPath = state.sessionId
        ? "/api/chat/sessions/" + state.sessionId + "/traces/"
        : "/api/diagnostics/trace/snapshots/";
      const requestPath = detailPath + encodeURIComponent(snapshotId) + "/html";
      const response = await Promise.race([fetch(requestPath, {
        method: "GET", cache: "no-store", credentials: "same-origin", signal: controller.signal
      }), timeout]);
      if (version !== state.version || !state.panel.isConnected || !enabled()) return;
      const storedTruncated = response.headers?.get?.("x-trace-truncated") === "true";
      if (!response.ok) {
        state.panel.dataset.traceError = response.status === 404 ? (storedTruncated ? "truncated" : "missing_or_evicted") : response.status === 429 ? "rate_limit"
          : response.status === 401 || response.status === 403 ? "unauthorized"
            : response.status >= 500 ? "server_error" : "unexpected_response";
        status(state, response.status === 429 ? "상세 조회 요청 제한" : response.status === 404
          ? (storedTruncated ? "저장 한도로 상세가 잘렸습니다. 답변의 실행 요약은 계속 표시됩니다."
            : "상세 스냅샷을 현재 저장소에서 찾을 수 없음")
          : response.status === 401 || response.status === 403
            ? "상세 조회 권한 없음" : response.status >= 500
              ? "서버 오류로 상세 조회 불가" : "상세 조회 불가");
        return;
      }
      if (!expectedSnapshotResponse(response, requestPath)) {
        state.panel.dataset.traceError = "unexpected_response";
        status(state, "예상하지 못한 진단 응답으로 표시 불가");
        return;
      }
      const html = await Promise.race([response.text(), timeout]);
      if (version !== state.version || state.snapshotId !== snapshotId ||
          controller.signal.aborted || !state.panel.isConnected || !enabled()) return;
      if (!expectedSnapshotMarkup(html)) {
        state.panel.dataset.traceError = "unexpected_response";
        status(state, "예상하지 못한 진단 응답으로 표시 불가");
        return;
      }
      const truncated = html.trimEnd().endsWith("<!-- truncated -->");
      const kind = showHtml(state, html, true);
      state.loaded = Boolean(kind);
      if (state.loaded) {
        const header = response.headers?.get?.("x-trace-storage");
        const storage = header === "ring" || header === "durable_projection" ? header : "unknown";
        if (state.detailStatus !== "not_requested") {
          if (kind === "final" && !storedTruncated && storage !== "durable_projection") {
            state.detailStatus = "observed";
            state.detailReason = null;
          } else if (!state.detailStatus || state.detailStatus === "observed") state.detailStatus = "summary_only";
        }
        state.panel.dataset.traceStorage = storage;
        delete state.panel.dataset.traceError;
        const provenance = document.createElement("p");
        provenance.className = "awx-trace-status";
        provenance.textContent = storedTruncated && storage === "durable_projection"
          ? "저장 한도로 상세가 잘렸습니다. 저장된 진단 요약을 표시합니다."
          : storage === "ring" ? "현재 프로세스 메모리에 보존된 상세입니다."
          : storage === "durable_projection" ? "저장된 진단 요약입니다. 전체 로그는 보존되지 않았습니다."
            : "진단 출처는 확인되지 않았습니다.";
        state.body.appendChild(provenance);
      } else {
        state.panel.dataset.traceError = truncated ? "truncated" : "unexpected_response";
      }
    } catch (_) {
      if (version === state.version && timedOut && enabled()) {
        state.panel.dataset.traceError = "timeout";
        status(state, "상세 조회 시간 초과. 다시 펼쳐 주세요.");
      } else if (version === state.version && !controller.signal.aborted) {
        state.panel.dataset.traceError = "network_error";
        status(state, "네트워크 오류로 상세 조회 불가");
      }
    } finally {
      clearTimeout(timeoutId);
      activeSnapshotFetches -= 1;
      if (state.controller === controller) state.controller = null;
      if (version === state.version) {
        state.loading = false;
        updateTraceAction(state);
        if (state.ablationRequested && state.panel.open) {
          if (!state.loaded || !revealAblation(state)) state.summary.focus({ preventScroll: true });
          state.ablationRequested = false;
        }
      }
    }
  }

  function dispose(root) {
    if (!root || typeof root.querySelectorAll !== "function") return;
    for (const panel of root.querySelectorAll('[data-role="trace"]')) {
      const state = byPanel.get(panel);
      if (!state) continue;
      abortSnapshot(state);
      state.suspendedDetail = null;
      byAssistant.delete(state.assistant);
      byPanel.delete(panel);
      state.slot.remove();
    }
  }

  document.addEventListener("change", event => {
    if (!event.target?.matches?.("[data-chat-trace-toggle]")) return;
    const ownerReset = event.detail?.traceOwnerReset === true;
    const preference = tracePreference();
    const preferencePending = !ownerReset && (preference === "checking" || preference === "unavailable");
    if (ownerReset) {
      for (const assistant of document.querySelectorAll(".message.assistant")) retiredAssistants.add(assistant);
    }
    for (const panel of document.querySelectorAll('[data-role="trace"]')) {
      const state = byPanel.get(panel);
      if (!state) continue;
      if (preferencePending && !retiredAssistants.has(state.assistant)) {
        suspendTraceDetail(state, preference);
        continue;
      }
      if (ownerReset || !enabled()) {
        if (ownerReset) retiredAssistants.add(state.assistant);
        abortSnapshot(state);
        for (const key of snapshotAttributes) delete panel.dataset[key];
        state.suspendedDetail = null;
        state.ablationRequested = false;
        state.snapshotId = null;
        state.sessionId = undefined;
        state.loaded = false;
        state.live = false;
        state.liveFinal = false;
        state.livePreview = false;
        state.detailStatus = null;
        state.detailReason = null;
        state.summaryAvailable = false;
        state.summaryFields = {};
        state.overview.textContent = "";
        state.signals.replaceChildren();
        state.metadata.replaceChildren(state.signals);
        state.diagnosticNodes.clear();
        state.scoreKeys.length = 0;
        state.manualParts.clear();
        state.body.replaceChildren();
        state.preferenceNotice = false;
        state.autoOpened = false;
        state.manualPanel = false;
        panel.hidden = state.slot.hidden = true;
        panel.open = false;
      } else {
        if (state.preferenceNotice) resumeTraceDetail(state);
        panel.hidden = !state.snapshotId && !state.live && !state.summaryAvailable;
        state.slot.hidden = panel.hidden;
        if (panel.open && state.snapshotId && !state.liveFinal) loadSnapshot(state);
      }
      updateTraceAction(state);
    }
  });

  window.addEventListener?.("pagehide", event => { if (!event.persisted) dispose(document); });
  window.AwxChatTraceUi = { enabled, withDebugQuery, upsert, upsertSummary, upsertDiagnostic,
    restore, upsertLegacySummary, openAnswerTrace, needsRecovery, planStageLines, dispose };
})();
