/* Model choices are server-owned; browser preferences never grant availability. */
(function (root) {
  const PAGE = 80;
  const CATALOG_TIMEOUT_MS = 8000;
  const SOL_MODEL_ORDER = ["gpt-6.2-sol", "gpt-6.1-sol"];
  const loopbackHosts = ["127.0.0.1", "localhost", "[::1]"];
  const recoveryReasons = {
    none: "인증 실행기 확인됨",
    recovery_disabled: "이 서버의 웹 인증 실행기가 비활성화되어 있습니다.",
    existing_login_bridge_unavailable: "실행기 등록 또는 OAuth 저장소 연결을 확인할 수 없습니다.",
    runner_installation_unverified: "실행기 설치 검증에 실패했습니다. 서버 설정을 확인하세요.",
    runner_pending_login_exists: "서버에 이전 인증 작업이 남아 있습니다. 서버 PC에서 해당 작업을 확인하세요.",
    server_desktop_required: "인증 시작과 취소는 서버 PC의 로컬 설정에서 할 수 있습니다.",
    operation_in_progress: "실행기가 인증 작업을 처리 중입니다.",
    browser_open_failed: "서버 PC에서 인증 브라우저를 열지 못했습니다.",
    login_dependency_unavailable: "서버 실행기의 인증 검증 구성 요소가 설치되지 않았습니다.",
    callback_port_unavailable: "서버 인증 콜백 포트를 사용할 수 없습니다.",
    login_start_failed: "실행기 시작 실패. 서버 PC에서 실행기 상태를 확인하세요.",
    login_failed: "인증에 실패했습니다. 상태 확인 후 다시 시작할 수 있습니다.",
    login_status_unavailable: "인증 작업 상태를 확인할 수 없습니다.",
    cancellation_unconfirmed: "실행 종료 후 자격증명 저장 여부는 연결 상태에서 확인하세요.",
    csrf_unavailable: "페이지를 새로고침한 후 다시 시도하세요.",
    connection_unreachable: "인증 상태를 불러오지 못했습니다. 상태 확인을 다시 눌러 주세요."
  };
  const reasonLabel = reason => Object.hasOwn(recoveryReasons, reason) ? recoveryReasons[reason] : "";

  // Only a reviewed server adapter may advertise recovery routes. Opening this
  // panel never starts login, refreshes credentials, or changes chat settings.
  function connectionHttpAdapter(doc, card, fetchImpl) {
    if (card.hasAttribute?.("data-connection-desktop-only")
        && !loopbackHosts.includes(root.location?.hostname)) return null;
    const localApi = value => typeof value === "string" && /^\/api\/[a-zA-Z0-9/_-]+$/.test(value) ? value : null;
    const readUrl = localApi(card.dataset.connectionStatusUrl);
    if (!readUrl || typeof fetchImpl !== "function") return null;
    const startUrl = localApi(card.dataset.connectionStartUrl);
    const operationsUrl = localApi(card.dataset.connectionOperationsUrl);
    let operationId = null;
    let contextEpoch = 0;
    let requestGeneration = 0;
    async function request(url, method) {
      const context = contextEpoch;
      const generation = ++requestGeneration;
      if (!url) throw new Error("adapter_unavailable");
      const headers = { Accept: "application/json" };
      if (method === "POST") {
        const token = doc.querySelector('meta[name="_csrf"]')?.content;
        const header = doc.querySelector('meta[name="_csrf_header"]')?.content;
        if (!token || !header || !/^[a-zA-Z0-9-]+$/.test(header)) throw new Error("csrf_unavailable");
        headers[header] = token;
      }
      const response = await fetchImpl(url, { method, credentials: "same-origin", cache: "no-store", redirect: "error", headers });
      if (!response.ok) {
        let reasonCode;
        if ((response.headers.get("content-type") || "").includes("application/json")) {
          const value = await response.json().catch(() => null);
          if (value?.schemaVersion === "awx.chatgpt-oauth.recovery-error.v1" && reasonLabel(value.reasonCode))
            reasonCode = value.reasonCode;
        }
        throw Object.assign(new Error("recovery_unavailable"), { status: response.status, reasonCode });
      }
      if (response.redirected || !(response.headers.get("content-type") || "").includes("application/json")) throw new Error("invalid_response");
      const value = await response.json();
      if (context === contextEpoch && generation === requestGeneration
          && value?.schemaVersion === "awx.chatgpt-oauth.recovery-operation.v1") {
        operationId = typeof value.operationId === "string" && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value.operationId) ? value.operationId : null;
      }
      return value;
    }
    const adapter = {
      read: () => request(operationId && operationsUrl ? operationsUrl + "/" + operationId : readUrl, "GET"),
      invalidate: () => { contextEpoch++; operationId = null; }
    };
    if (startUrl) adapter.start = () => request(startUrl, "POST");
    if (operationsUrl) adapter.cancel = () => request(operationId ? operationsUrl + "/" + operationId + "/cancel" : null, "POST");
    return adapter;
  }

  function createConnectionManager(doc, env = {}) {
    const card = doc.getElementById("chatgpt-connection");
    if (!card) return null;
    const node = name => card.querySelector("[data-connection-" + name + "]");
    const state = node("state"), workflow = node("workflow"), catalog = node("catalog-status"), generation = node("generation");
    const check = node("check"), start = node("start"), cancel = node("cancel"), catalogButton = node("catalog");
    if (![state, workflow, catalog, generation, check, start, cancel, catalogButton].every(Boolean)) return null;
    const adapter = env.adapter === undefined ? connectionHttpAdapter(doc, card, env.fetch || root.fetch) : env.adapter;
    const desktopOnly = card.hasAttribute?.("data-connection-desktop-only");
    const desktopLink = node("desktop-link"), localHelp = node("local-help");
    const localBrowser = loopbackHosts.includes(root.location?.hostname);
    let snapshot = null, busy = false, stopped = false, epoch = 0, flight = null;
    let httpStatus = 0, requestReason = "", pollTimer = null;
    let refreshedRevision = null, catalogObservation = "";
    const phases = {
      NO_OPERATION: "인증 작업 없음", UNAVAILABLE: "웹 인증 실행기 미연결",
      WAITING_FOR_USER: "서버 Windows PC에서 열린 ChatGPT 페이지에서 인증하세요.", CALLBACK_RECEIVED: "콜백 수신 · 저장 완료 미확인",
      EXCHANGING: "인증 교환 중 · 저장 완료 미확인", CREDENTIALS_STORED: "자격증명 저장 확인",
      CANCELLED: "인증 작업 취소", TIMED_OUT: "인증 대기 시간 종료",
      CANCELLATION_UNKNOWN: "취소 완료 미확인", FAILED: "인증 작업 실패"
    };
    const readiness = { ready: "연결 메타데이터 준비됨", not_ready: "연결 메타데이터 준비 필요", unknown: "연결 상태 미확인" };
    const catalogStates = { ready: "목록 준비됨", missing: "목록 없음", empty: "목록 비어 있음", account_mismatch: "목록 계정 확인 필요", unreadable: "목록 읽기 실패", invalid: "목록 확인 필요", unknown: "목록 미확인" };
    const generationStates = { observed_success: "실제 생성 성공 관측", observed_failure: "실제 생성 실패 관측", unverified: "실제 생성 미확인" };
    const axes = {
      credentialState: { present: "자격증명 있음", missing: "자격증명 없음", unreadable: "자격증명 읽기 실패", invalid: "자격증명 확인 필요", unknown: "자격증명 미확인" },
      accessState: { fresh: "인증 유효", refresh_due: "인증 갱신 시점", expired: "인증 만료 · 재인증 필요", refresh_failed: "인증 갱신 실패 · 재인증 필요", unknown: "인증 유효성 미확인" },
      directScopeState: { granted: "호출 권한 확인", missing: "호출 권한 없음", unknown: "호출 권한 미확인" },
      ownerState: { matched: "소유자 일치 확인", mismatch: "소유자 불일치", unknown: "소유자 미확인" },
      requestedModelState: { available: "선택 모델 사용 가능", unavailable: "선택 모델 사용불가", unselected: "모델 선택 전", unknown: "선택 모델 미확인" }
    };
    const active = value => ["WAITING_FOR_USER", "CALLBACK_RECEIVED", "EXCHANGING"].includes(value?.phase)
      || (value?.phase === "CANCELLATION_UNKNOWN" && !value.canStart);
    function render() {
      const connection = snapshot?.connectionStatus;
      if (desktopLink) desktopLink.hidden = snapshot?.serverDesktop ?? localBrowser;
      if (localHelp) localHelp.hidden = httpStatus !== 401;
      const runner = reasonLabel(snapshot?.runnerReasonCode);
      const connectionLabel = readiness[connection?.readiness];
      state.textContent = stopped ? {
        401: "운영자 로그인이 필요합니다.", 403: "이 세션에 인증 관리 권한이 없습니다.",
        429: "요청 한도에 도달했습니다. 자동 확인을 멈췄습니다."
      }[httpStatus] || "이 화면의 상태 확인을 멈췄습니다."
        : requestReason || runner || (desktopOnly && !adapter
          ? recoveryReasons.server_desktop_required : "인증 실행기 상태 미확인");
      let phase = snapshot?.phase === "CREDENTIALS_STORED" && snapshot.credentialCompletion !== "stored"
        ? "자격증명 저장 완료 미확인" : phases[snapshot?.phase];
      if (snapshot?.phase === "UNAVAILABLE" && runner) phase = "인증 작업을 시작할 수 없습니다.";
      const detail = snapshot?.reasonCode === snapshot?.runnerReasonCode ? "" : reasonLabel(snapshot?.reasonCode);
      workflow.textContent = stopped ? "이 탭의 요청을 중단했습니다." :
        [phase, detail, connectionLabel].filter(Boolean).join(" · ") || "상태 확인 버튼으로 확인하세요.";
      catalog.textContent = catalogObservation ? "마지막 목록 확인: " + catalogObservation : catalogStates[connection?.catalogState] || "목록 미확인";
      generation.textContent = generationStates[connection?.generationState] || "실제 생성 미확인";
      const details = node("details");
      if (details) details.textContent = Object.entries(axes).map(([key, labels]) => labels[connection?.[key]] || labels.unknown).join(" · ");
      check.disabled = !adapter || busy || stopped;
      start.disabled = !adapter?.start || !snapshot?.canStart || active(snapshot) || busy || stopped;
      cancel.disabled = !adapter?.cancel || !snapshot?.canCancel || (busy && flight?.action !== "read") || stopped;
      catalogButton.disabled = typeof env.onCatalogRefresh !== "function" || busy || stopped;
      card.setAttribute("aria-busy", String(busy));
    }
    function normalize(value) {
      if (!value || value.schemaVersion !== "awx.chatgpt-oauth.recovery-operation.v1" || !Object.hasOwn(phases, value.phase)) return null;
      const c = value.connectionStatus;
      if (!c || c.schemaVersion !== "awx.chatgpt-oauth.connection-status.v1" || c.proofKind !== "metadata_only") return null;
      // Copy only bounded public states. Raw messages, identifiers and URLs are never rendered.
      return {
        phase: value.phase, canStart: value.canStart === true, canCancel: value.canCancel === true,
        serverDesktop: typeof value.serverDesktop === "boolean" ? value.serverDesktop : undefined,
        reasonCode: reasonLabel(value.reasonCode) ? value.reasonCode : "",
        runnerReasonCode: reasonLabel(value.runnerReasonCode) ? value.runnerReasonCode : "",
        expiresAt: typeof value.expiresAt === "string" ? Date.parse(value.expiresAt) : NaN,
        connectionRevision: typeof value.connectionRevision === "string" && /^[a-zA-Z0-9-]{1,128}$/.test(value.connectionRevision) ? value.connectionRevision : null,
        credentialCompletion: value.credentialCompletion === "stored" ? "stored" : "unobserved",
        connectionStatus: { readiness: Object.hasOwn(readiness, c.readiness) ? c.readiness : "unknown",
          catalogState: Object.hasOwn(catalogStates, c.catalogState) ? c.catalogState : "unknown",
          generationState: Object.hasOwn(generationStates, c.generationState) ? c.generationState : "unverified",
          ...Object.fromEntries(Object.entries(axes).map(([key, labels]) => [key, Object.hasOwn(labels, c[key]) ? c[key] : "unknown"])) }
      };
    }
    async function refreshCatalog(ticket) {
      if (typeof env.onCatalogRefresh !== "function") return;
      const result = await env.onCatalogRefresh();
      if (ticket !== epoch) return;
      if ([401, 403, 429].includes(result?.status)) { stopped = true; httpStatus = result.status; }
      catalogObservation = result?.ok && Number.isSafeInteger(result.oauthCount) && result.oauthCount >= 0
        ? "OAuth 모델 " + result.oauthCount + "개 · 실제 생성은 별도 확인 필요"
        : "목록 갱신 미확인 · 현재 선택과 작성 내용 유지";
    }
    function scheduleStatusCheck() {
      if (pollTimer !== null) root.clearTimeout?.(pollTimer);
      pollTimer = null;
      if (stopped || !["WAITING_FOR_USER", "CALLBACK_RECEIVED", "EXCHANGING"].includes(snapshot?.phase)
          || !(snapshot.expiresAt > Date.now())) return;
      pollTimer = root.setTimeout?.(() => {
        pollTimer = null;
        if (!busy) void perform("read");
      }, 5000) ?? null;
    }
    function perform(action) {
      if (stopped || !adapter || typeof adapter[action] !== "function") return Promise.resolve({ ok: false });
      if (flight?.action === action) return flight.promise;
      // Cancellation is a distinct server mutation. It may supersede a slow
      // read, but never another start/cancel or a catalog refresh.
      if (flight && !(action === "cancel" && flight.action === "read")) return Promise.resolve({ ok: false });
      if (action === "start" && (!snapshot?.canStart || active(snapshot)) || action === "cancel" && !snapshot?.canCancel) return Promise.resolve({ ok: false });
      const ticket = epoch;
      const operation = { action, promise: null };
      const current = () => ticket === epoch && flight === operation;
      flight = operation;
      busy = true; requestReason = ""; render();
      operation.promise = (async () => {
        try {
          const value = await Promise.resolve().then(() => adapter[action]());
          if (!current()) return { ok: false };
          const observed = normalize(value);
          if (!observed) requestReason = recoveryReasons.connection_unreachable;
          snapshot = !observed && action === "cancel"
            ? { ...snapshot, phase: "CANCELLATION_UNKNOWN", canStart: false, canCancel: false } : observed;
          if (snapshot?.phase === "CREDENTIALS_STORED" && snapshot.credentialCompletion === "stored"
              && snapshot.connectionRevision && snapshot.connectionRevision !== refreshedRevision) {
            refreshedRevision = snapshot.connectionRevision;
            await refreshCatalog(ticket);
          }
          return { ok: Boolean(observed) && current() };
        } catch (error) {
          // A same-context terminal HTTP failure still stops future calls even
          // when a newer cancellation superseded this response.
          if (ticket === epoch) {
            if ([401, 403, 429].includes(error?.status)) { stopped = true; httpStatus = error.status; }
            if (current()) {
              requestReason = reasonLabel(error?.reasonCode) || reasonLabel(error?.message)
                || recoveryReasons.connection_unreachable;
              snapshot = action === "cancel"
                ? { ...snapshot, phase: "CANCELLATION_UNKNOWN", canStart: false, canCancel: false } : null;
            }
            if (stopped) render();
          }
          return { ok: false };
        } finally {
          if (flight === operation) { busy = false; flight = null; render(); scheduleStatusCheck(); }
        }
      })();
      return operation.promise;
    }
    check.addEventListener("click", () => perform("read"));
    start.addEventListener("click", () => perform("start"));
    cancel.addEventListener("click", () => perform("cancel"));
    root.addEventListener?.("focus", () => {
      if (snapshot?.phase === "WAITING_FOR_USER" && !busy) void perform("read");
    });
    catalogButton.addEventListener("click", async () => {
      if (busy || stopped) return;
      busy = true; render();
      try { await refreshCatalog(epoch); }
      catch { catalogObservation = "목록 갱신 미확인 · 현재 선택과 작성 내용 유지"; }
      finally { busy = false; render(); }
    });
    doc.addEventListener("awx:rescue-owner-verified", () => {
      adapter?.invalidate?.();
      epoch++; flight = null; busy = false;
      snapshot = null; requestReason = ""; catalogObservation = ""; refreshedRevision = null;
      render(); scheduleStatusCheck();
    });
    render();
    if (root.location?.hash === "#chatgpt-connection" && String(card.tagName).toUpperCase() === "DETAILS") card.open = true;
    return { read: () => perform("read"), start: () => perform("start"), cancel: () => perform("cancel") };
  }

  function createPicker(doc, env) {
    const panel = doc.getElementById("modelBrowser");
    const select = doc.getElementById("modelSelect");
    if (!panel || !select) return null;
    const isDefaults = select.dataset?.preference === "model";
    const search = panel.querySelector("[data-model-search]");
    const filter = panel.querySelector("[data-model-filter]");
    const list = panel.querySelector("[data-model-results]");
    const status = panel.querySelector("[data-model-catalog-status]");
    function setCatalogStatus(message) {
      status.textContent = message + " 공개 /chat의 답변과 보조 LLM 생성은 ChatGPT OAuth 전용이며 유료 API로 자동 전환하지 않습니다."
        + " 웹 검색, 임베딩, 리랭킹은 각각 설정된 제공자를 사용합니다.";
    }
    const countLine = panel.querySelector("[data-model-count]");
    const moreButton = panel.querySelector("[data-model-more]");
    const closer = panel.querySelector("[data-model-close]");
    const opener = doc.getElementById("modelBrowserTrigger");
    const providerTabs = Array.from(panel.querySelectorAll("[data-model-provider]"));
    let providerRank = "";
    const isDialog = String(panel.tagName || panel.tag || "").toUpperCase() === "DIALOG";
    const storage = env.storage;
    const fetchImpl = env.fetch;
    let choices = [];
    let publicCatalogLoaded = false;
    let favorites = readIds("chat.modelFavorites");
    let recent = readIds("chat.recentModels");
    let catalogTicket = 0;
    let connectionContextEpoch = 0;
    let verifiedCatalogOwner = doc.getElementById("googleSearchRescueToggle")?.dataset?.rescueOwnerScopeId || null;
    let initialCatalogBinding = !verifiedCatalogOwner;
    let terminalCatalogStatus = null;
    let catalogCurrent = false;
    let hydratedOwner = null;
    let refreshRequested = false;
    let catalogInFlight = false;
    let windowSize = PAGE;
    let windowKey = "";
    let renderedModel = null;
    let modelTouched = false;
    let defaultApplied = false;
    let applyingDefault = false;
    let automaticDefaultActive = false;
    let automaticDefaultWasSuccessor = false;
    function untouchedFreshChat() {
      if (isDefaults) return false;
      if (modelTouched || defaultApplied) return false;
      try {
        const session = env.sessionStorage || root.sessionStorage;
        if (session && (session.getItem("chat.currentSessionId") || session.getItem("chat.activeRun"))) return false;
        const settings = session?.getItem("chat.controlSettings");
        if (settings && JSON.parse(settings)?.source !== "factory") return false;
        const defaults = root.AwxSettingsCore?.readSettings(storage);
        return !defaults?.model;
      } catch { return false; }
    }

    function readIds(key) {
      try {
        const value = JSON.parse(storage.getItem(key) || "[]");
        return Array.isArray(value) ? value.filter(id => typeof id === "string").slice(0, 20) : [];
      } catch { return []; }
    }
    function save(key, ids) {
      try { storage.setItem(key, JSON.stringify(ids)); } catch { /* optional */ }
    }
    const reasons = {
      remote_selection_disabled: "원격 모델 선택이 꺼져 있습니다",
      cloud_manifest_disabled: "서버 카탈로그에서 비활성화됨",
      route_not_configured: "API 연결 필요",
      auth_missing: "API 연결 필요",
      health_unavailable: "최근 연결 점검 실패",
      capability_not_observed: "채팅 기능 확인 필요",
      catalog_unavailable: "모델 목록을 다시 확인하지 못했습니다",
      provider_unauthorized: "모델 서비스 인증이 필요합니다",
      remote_model_requires_route: "원격 제공업체 연결 필요",
      protocol_unsupported: "호출 방식 미지원",
      catalog_identity_conflict: "같은 모델 ID의 목록 정보가 충돌합니다"
    };
    // Recheck is a metadata-only probe for states a bounded re-observation can fix.
    const recheckableReasons = new Set(["capability_not_observed", "catalog_unavailable"]);
    const recheckInFlight = new Map();
    let recheckSequence = 0;
    let terminalRecheckStatus = null;
    function ready() {
      select.dataset.awxModelCatalogHydrated = catalogCurrent ? "true" : "false";
      const selected = choices.find(row => row.id === select.value);
      select.dataset.awxCatalogDefaultModel = automaticDefaultActive && selected?.selectable === true ? selected.id : "";
      select.dataset.awxCatalogDefaultKind = automaticDefaultActive && automaticDefaultWasSuccessor ? "verified-successor" : "";
      doc.dispatchEvent(new CustomEvent("chat:model-catalog", { detail: { ready: catalogCurrent && selected?.selectable === true, hydrated: catalogCurrent } }));
    }
    function remember(id) {
      recent = [id, ...recent.filter(value => value !== id)].slice(0, 10);
      save("chat.recentModels", recent);
    }
    function hasClass(node, name) {
      if (!node) return false;
      if (node.classList && typeof node.classList.contains === "function") return node.classList.contains(name);
      return String(node.className || "").split(/\s+/).includes(name);
    }
    function focusedMarker() {
      const active = doc.activeElement;
      if (!active || typeof list.contains !== "function" || !list.contains(active)) return null;
      if (hasClass(active, "model-favorite")) {
        return { kind: "favorite", id: active.getAttribute("data-model-id") };
      }
      if (active.getAttribute && active.getAttribute("data-model-more") === "1") return { kind: "more" };
      return null;
    }
    function focusMarker(marker) {
      if (!marker) return;
      if (marker.kind === "favorite") {
        for (const button of list.querySelectorAll(".model-favorite")) {
          if (button.getAttribute("data-model-id") === marker.id) {
            button.focus();
            return;
          }
        }
        if (search && typeof search.focus === "function") search.focus();
        return;
      }
      const more = list.querySelector("[data-model-more]");
      if (more) {
        more.focus();
        return;
      }
      const choiceButtons = list.querySelectorAll(".model-choice-select");
      const last = choiceButtons[choiceButtons.length - 1];
      if (last) last.focus();
    }
    // Classify only identities emitted by the existing catalog producers.
    // Display names and route-like strings alone are not authentication evidence.
    function displayGroup(row) {
      if (row.provider === "chatgpt_oauth" && row.endpointId === "chatgpt-oauth"
          && row.modelId && row.id === "chatgpt-oauth:" + row.modelId) {
        return { rank: 0, label: "Codex OAuth" };
      }
      if (row.provider === "Ollama" && row.endpointId === "local-default" && row.id === row.modelId) {
        return { rank: 3, label: "로컬 · Ollama" };
      }
      if (row.evidence === "server_catalog" && row.endpointId && row.endpointId !== "unconfigured"
          && row.id === "llmrouter." + row.endpointId
          && !["chatgpt_oauth", "chatgpt-oauth", "ollama", "local", "local_llm"].includes(row.provider.toLowerCase())) {
        return { rank: 1, label: row.provider + " · API" };
      }
      return { rank: 2, label: row.provider + " · 등록 모델" };
    }
    function displayRows(rows) {
      return rows.map((row, index) => {
        const group = displayGroup(row);
        const solRank = group.rank === 0 ? SOL_MODEL_ORDER.indexOf(row.modelId) : -1;
        const order = row.metadata?.verifiedSuccessor === true && row.defaultChoice === true
          ? -1 : solRank < 0 ? SOL_MODEL_ORDER.length : solRank;
        return { row, index, group, solRank: order };
      })
        .sort((a, b) => a.group.rank - b.group.rank
          || a.solRank - b.solRank
          || Number(favorites.includes(b.row.id)) - Number(favorites.includes(a.row.id))
          || a.index - b.index)
        .map(item => item.row);
    }
    function routeHint(row) {
      const peers = choices.filter(other => other.modelId === row.modelId && other.provider === row.provider);
      if (peers.length < 2) return "";
      const endpoint = typeof row.endpointId === "string" ? row.endpointId : "";
      const hint = endpoint && peers.filter(other => other.endpointId === endpoint).length === 1 ? endpoint : row.id;
      return " · 경로 " + hint;
    }
    function renderNativeOptions(previous) {
      select.replaceChildren();
      if (isDefaults) {
        const inherit = doc.createElement("option");
        inherit.value = ""; inherit.textContent = "기본 설정 따르기 · 채팅에서 선택";
        select.appendChild(inherit);
      }
      const groups = new Map();
      for (const row of displayRows(choices.filter(row => row.selectable))) {
        const display = displayGroup(row);
        let group = groups.get(display.rank);
        if (!group) {
          group = doc.createElement("optgroup");
          group.label = ["Codex OAuth", "외부 API", "기타 등록 모델", "로컬 · Ollama"][display.rank];
          groups.set(display.rank, group);
          select.appendChild(group);
        }
        const option = doc.createElement("option");
        option.value = row.id;
        option.textContent = row.modelId + (display.rank === 1 || display.rank === 2 ? " · " + row.provider : "") + routeHint(row);
        group.appendChild(option);
      }
      if (!choices.some(row => row.id === previous && row.selectable) && !(isDefaults && previous === "")) {
        const unavailable = doc.createElement("option");
        unavailable.value = previous;
        unavailable.textContent = previous ? previous + " · 사용 가능 여부 확인 필요" : "모델을 선택해 주세요";
        unavailable.disabled = true;
        unavailable.selected = true;
        select.prepend(unavailable);
      } else {
        select.value = previous;
      }
    }
    function render() {
      renderedModel = select.value;
      const query = search.value.trim().toLowerCase();
      const mode = filter.value;
      const key = providerRank + "\0" + mode + "\0" + query;
      if (key !== windowKey) {
        windowKey = key;
        windowSize = PAGE;
      }
      let marker = focusedMarker();
      const scrollTop = list.scrollTop;
      let visible = choices.filter(row => (!query || (row.provider + " " + row.modelId).toLowerCase().includes(query))
        && (!providerRank || String(displayGroup(row).rank) === providerRank)
        && (mode !== "available" || row.selectable)
        && (mode !== "unavailable" || !row.selectable)
        && (mode !== "favorites" || favorites.includes(row.id))
        && (mode !== "recent" || recent.includes(row.id)));
      if (mode === "recent") visible.sort((a, b) => recent.indexOf(a.id) - recent.indexOf(b.id));
      else visible = displayRows(visible);
      const shown = visible.slice(0, windowSize);
      list.replaceChildren();
      for (const row of shown) {
        const item = doc.createElement("div");
        item.className = "model-choice";
        const choice = doc.createElement("button");
        choice.type = "button";
        choice.className = "model-choice-select";
        choice.disabled = !row.selectable;
        choice.setAttribute("data-model-id", row.id);
        choice.setAttribute("aria-pressed", String(row.id === renderedModel));
        const title = doc.createElement("strong");
        title.textContent = row.modelId;
        const info = doc.createElement("small");
        const lifecycle = row.release === "preview" ? " · Preview" : row.release === "stable" ? " · Stable" : "";
        info.textContent = displayGroup(row).label + routeHint(row) + lifecycle + " · " + (row.selectable
          ? row.status === "installed" ? "설치됨 · 생성 미검증" : "연결 설정됨 · 생성 미검증"
          : reasons[row.reason] || "연결 또는 모델 점검 필요");
        choice.append(title, info);
        choice.addEventListener("click", () => {
          select.value = row.id;
          select.dispatchEvent(new CustomEvent("change", { bubbles: true, detail: { explicitModelChoice: true } }));
          closePanel();
          (opener || select).focus();
        });
        const favorite = doc.createElement("button");
        favorite.type = "button";
        favorite.className = "model-favorite";
        favorite.setAttribute("data-model-id", row.id);
        const isFavorite = favorites.includes(row.id);
        favorite.textContent = isFavorite ? "★" : "☆";
        favorite.setAttribute("aria-label", row.modelId + " 즐겨찾기");
        favorite.setAttribute("aria-pressed", String(isFavorite));
        favorite.addEventListener("click", () => {
          favorites = isFavorite ? favorites.filter(id => id !== row.id) : [row.id, ...favorites].slice(0, 20);
          save("chat.modelFavorites", favorites);
          renderNativeOptions(select.value);
          render();
        });
        item.append(choice, favorite);
        if (!row.selectable) {
          const help = doc.createElement("button");
          help.type = "button";
          help.className = "model-help";
          help.textContent = "이유";
          help.setAttribute("aria-expanded", "false");
          help.setAttribute("aria-label", row.modelId + " 연결 이유");
          help.addEventListener("click", () => {
            const open = help.getAttribute("aria-expanded") !== "true";
            help.setAttribute("aria-expanded", String(open));
            let note = item.querySelector(".model-help-note");
            if (!open) {
              if (note) note.textContent = "";
              return;
            }
            if (!note) {
              note = doc.createElement("p");
              note.className = "model-help-note";
              item.appendChild(note);
            }
            note.textContent = (reasons[row.reason] || "연결 또는 모델 점검 필요")
              + ". 운영자 설정에서 연결을 확인하세요. 이 목록에서는 다운로드나 유료 호출을 시작하지 않습니다.";
          });
          item.append(help);
        }
        if (!row.selectable && recheckableReasons.has(row.reason)) {
          const recheck = doc.createElement("button");
          recheck.type = "button";
          recheck.className = "model-recheck";
          recheck.setAttribute("data-model-id", row.id);
          recheck.textContent = terminalRecheckStatus ? "재확인 중단" : "상태 다시 확인";
          recheck.disabled = Boolean(terminalCatalogStatus || terminalRecheckStatus) || recheckInFlight.has(row.id);
          recheck.setAttribute("aria-label", row.modelId + " 상태 다시 확인");
          recheck.addEventListener("click", () => void recheckModel(row, recheck));
          item.append(recheck);
        }
        list.appendChild(item);
      }
      if (!visible.length) {
        const empty = doc.createElement("p");
        empty.textContent = "조건에 맞는 모델이 없습니다.";
        list.appendChild(empty);
      }
      const truncated = visible.length > shown.length;
      const windowLabel = truncated ? "검색 결과 " + visible.length + "개 중 " + shown.length + "개 표시" : "";
      if (countLine && countLine.textContent !== windowLabel) countLine.textContent = windowLabel;
      if (moreButton) {
        const moreHadFocus = doc.activeElement === moreButton;
        moreButton.hidden = !truncated;
        moreButton.textContent = truncated ? "모델 더 보기 · " + windowLabel : "모델 더 보기";
        if (!truncated && moreHadFocus) marker = marker || { kind: "more" };
      } else if (truncated) {
        const more = doc.createElement("button");
        more.type = "button";
        more.className = "model-choice-select";
        more.setAttribute("data-model-more", "1");
        more.textContent = "모델 더 보기 · " + windowLabel;
        more.addEventListener("click", () => {
          windowSize += PAGE;
          render();
        });
        list.appendChild(more);
      }
      focusMarker(marker);
      if (marker) list.scrollTop = scrollTop;
    }
    async function recheckModel(row, button) {
      if (terminalCatalogStatus || terminalRecheckStatus || recheckInFlight.has(row.id)) return;
      const request = { context: connectionContextEpoch, sequence: ++recheckSequence };
      recheckInFlight.set(row.id, request);
      const current = () => request.context === connectionContextEpoch
        && recheckInFlight.get(row.id) === request && !terminalRecheckStatus;
      if (button) button.disabled = true;
      try {
        try {
          // Bounded metadata probe only; never starts a download, warmup or generation.
          const response = await fetchImpl("/api/chat/models/recheck?id=" + encodeURIComponent(row.id),
            { method: "POST", credentials: "same-origin", cache: "no-store" });
          if (!current()) return;
          if ([401, 403, 429].includes(response.status)) {
            terminalRecheckStatus = response.status;
            setCatalogStatus(response.status === 429
              ? "요청 한도로 모델 재확인을 중단했습니다. 현재 선택은 유지합니다."
              : "인증 또는 권한 응답으로 모델 재확인을 중단했습니다. 현재 선택은 유지합니다.");
            return;
          }
        } catch { /* a nonterminal transport failure still permits one metadata refresh */ }
        if (!current()) return;
        await refresh(["all", "unavailable"].includes(filter.value), { preserveSelection: true, recheckCurrent: current });
      } finally {
        if (request.context === connectionContextEpoch && recheckInFlight.get(row.id) === request) {
          recheckInFlight.delete(row.id);
          if (button) button.disabled = Boolean(terminalCatalogStatus || terminalRecheckStatus);
          for (const retry of list.querySelectorAll(".model-recheck")) {
            retry.disabled = Boolean(terminalCatalogStatus || terminalRecheckStatus) || recheckInFlight.has(retry.getAttribute("data-model-id"));
            if (terminalRecheckStatus) retry.textContent = "재확인 중단";
          }
        }
      }
    }
    function closePanel() {
      if (!panel.open) return;
      if (typeof panel.close === "function") panel.close();
      else panel.open = false;
    }
    function openPanel() {
      if (panel.open) return;
      if (isDialog && typeof panel.showModal === "function") panel.showModal();
      else panel.open = true;
      closer?.focus();
    }
    async function refresh(discover = false, options = {}) {
      if (terminalCatalogStatus || terminalRecheckStatus) return { ok: false, status: terminalCatalogStatus || terminalRecheckStatus };
      refreshRequested = true;
      catalogInFlight = true;
      const ticket = ++catalogTicket;
      const initialRead = initialCatalogBinding && !discover && !options.recheckCurrent;
      let receivedCatalog = false;
      const context = connectionContextEpoch;
      const current = () => ticket === catalogTicket && context === connectionContextEpoch
        && (!options.recheckCurrent || options.recheckCurrent());
      catalogCurrent = false;
      setCatalogStatus("설치 모델과 연결 상태 확인 중…");
      select.dataset.awxModelCatalogHydrated = "false";
      doc.dispatchEvent(new CustomEvent("chat:model-catalog", { detail: { ready: false } }));
      const controller = new AbortController();
      const deadline = setTimeout(() => controller.abort(), CATALOG_TIMEOUT_MS);
      try {
        const response = await fetchImpl("/api/chat/models" + (discover ? "?discover=true" : ""), {
          credentials: "same-origin", cache: "no-store", signal: controller.signal
        });
        receivedCatalog = response.ok && !response.redirected
          && (response.headers.get("content-type") || "").includes("application/json");
        if (context !== connectionContextEpoch) return { ok: false };
        if ([401, 403, 429].includes(response.status)) terminalCatalogStatus = response.status;
        if (!current()) return { ok: false };
        if (!response.ok || response.redirected || !(response.headers.get("content-type") || "").includes("application/json")) {
          throw new Error("catalog_unavailable");
        }
        const rows = await response.json();
        if (!current()) return { ok: false };
        if (!Array.isArray(rows)) throw new Error("catalog_invalid");
        const identities = new Map(), conflicts = new Set();
        const fields = ["modelId", "provider", "endpointId", "selectable", "configured", "runtimeVerified", "status", "reason", "evidence", "release"];
        for (const row of rows) {
          if (!row || typeof row.id !== "string" || !row.id.trim()) continue;
          if (typeof row.modelId !== "string" || typeof row.provider !== "string" || typeof row.selectable !== "boolean") {
            conflicts.add(row.id);
            continue;
          }
          const prior = identities.get(row.id);
          if (prior && (!fields.every(key => prior[key] === row[key])
              || JSON.stringify(prior.reasons) !== JSON.stringify(row.reasons))) conflicts.add(row.id);
          if (!prior) identities.set(row.id, row);
        }
        if (rows.length && !identities.size) throw new Error("catalog_invalid");
        choices = Array.from(identities.values()).map(row => conflicts.has(row.id)
          ? { ...row, selectable: false, reason: "catalog_identity_conflict" } : row).slice(0, 1100);
        publicCatalogLoaded = Boolean(discover);
        catalogCurrent = true;
        hydratedOwner = verifiedCatalogOwner;
        const serverDefault = choices.find(row => row.defaultChoice === true && row.selectable);
        // Session restoration may finish after the catalog event. Retain only its selectable default ID.
        select.dataset.awxServerDefaultModel = serverDefault?.id || "";
        const firstSessionDefault = (select.dataset.firstSessionModel || "").split(",")
          .map(id => id.trim()).map(id => choices.find(row => row.id === id && row.selectable))
          .find(Boolean);
        const promotedDefault = serverDefault?.metadata?.verifiedSuccessor === true ? serverDefault : null;
        const defaultChoice = promotedDefault || firstSessionDefault || serverDefault;
        const applyDefault = !options.preserveSelection && defaultChoice && untouchedFreshChat();
        const previous = applyDefault ? defaultChoice.id : select.value;
        renderNativeOptions(previous);
        setCatalogStatus(choices.filter(row => row.selectable).length + "개 선택 가능 · 목록 확인은 실제 생성 성공을 뜻하지 않습니다.");
        if (applyDefault) {
          defaultApplied = true;
          automaticDefaultActive = true;
          automaticDefaultWasSuccessor = Boolean(promotedDefault);
          applyingDefault = true;
          select.dataset.applyingDefault = "true";
          try {
            const mode = doc.getElementById("modelSelectionMode");
            if (mode) {
              mode.value = promotedDefault ? "strict" : firstSessionDefault ? "preferred" : "auto";
              mode.dispatchEvent(new Event("change", { bubbles: true }));
            }
            select.dispatchEvent(new Event("change", { bubbles: true })); ready();
          } finally { applyingDefault = false; delete select.dataset.applyingDefault; }
        }
        render();
        ready();
        return { ok: true, oauthCount: choices.filter(row => row.selectable && (row.provider === "chatgpt_oauth" || row.endpointId === "chatgpt-oauth")).length };
      } catch {
        if (!current()) return { ok: false };
        setCatalogStatus(choices.length
          ? "모델 상태를 새로 확인하지 못했습니다. 이전 목록을 유지합니다."
          : "모델 상태를 확인하지 못했습니다. 서버 연결 후 다시 확인해 주세요.");
        select.dataset.awxModelCatalogHydrated = "false";
        doc.dispatchEvent(new CustomEvent("chat:model-catalog", { detail: { ready: false } }));
        if (terminalCatalogStatus) render();
        return { ok: false, status: terminalCatalogStatus };
      } finally {
        clearTimeout(deadline);
        if (ticket === catalogTicket) {
          catalogInFlight = false;
          // Discard the stale catalog. Only a successful initial anonymous read can race hydration.
          if (initialRead && receivedCatalog && context !== connectionContextEpoch
              && !initialCatalogBinding && !verifiedCatalogOwner && !catalogCurrent
              && select.dataset.awxSettingsStatus !== "server-unavailable") {
            void refresh(false, { preserveSelection: modelTouched });
          }
        }
      }
    }
    if (moreButton) moreButton.addEventListener("click", () => { windowSize += PAGE; render(); });
    if (opener) opener.addEventListener("click", openPanel);
    if (closer) closer.addEventListener("click", () => {
      closePanel();
      if (opener && typeof opener.focus === "function") opener.focus();
    });
    panel.addEventListener("cancel", event => {
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      closePanel();
      if (opener && typeof opener.focus === "function") opener.focus();
    });
    panel.addEventListener("keydown", event => {
      if (event.key === "Escape") { handleEscape(event); return; }
      if (event.key !== "Tab" || !panel.open) return;
      const controls = Array.from(panel.querySelectorAll("button, input, select, [tabindex]"))
        .filter(element => !element.disabled && element.tabIndex !== -1 && element.getClientRects().length > 0);
      const first = controls[0], last = controls[controls.length - 1];
      if (!first) { event.preventDefault(); return; }
      if (event.shiftKey && doc.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && doc.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
    for (const tab of providerTabs) {
      tab.addEventListener("click", () => {
        providerRank = tab.dataset.modelProvider;
        for (const peer of providerTabs) peer.setAttribute("aria-pressed", String(peer === tab));
        render();
      });
    }
    search.addEventListener("input", render);
    filter.addEventListener("change", () => {
      render();
      if (!publicCatalogLoaded && ["all", "unavailable"].includes(filter.value)) void refresh(true);
    });
    panel.querySelector("[data-model-refresh]").addEventListener("click", () => refresh(["all", "unavailable"].includes(filter.value)));
    const selectionMode = doc.getElementById("modelSelectionMode");
    selectionMode?.addEventListener("change", (event) => {
      if (event.isTrusted && automaticDefaultActive) {
        automaticDefaultActive = false;
        ready();
      }
    });
    select.addEventListener("change", (event) => {
      // A settings-bridge defaults replay is not a user edit: it still counts as
      // a touched picker for later automatic defaults, but it must not reorder
      // recents or fight the bridge's own mode write. The automatic-default
      // marker survives only while the applied default stays selected.
      if (select.dataset.awxSettingsApplyingDefaults === "true") {
        modelTouched = true;
        if (automaticDefaultActive && select.value !== select.dataset.awxCatalogDefaultModel) {
          automaticDefaultActive = false;
        }
        ready();
        render();
        return;
      }
      const explicitChoice = event.isTrusted === true || event.detail?.explicitModelChoice === true;
      const explicitAutoChoice = explicitChoice && selectionMode?.value === "auto";
      if (!applyingDefault && (automaticDefaultActive || explicitAutoChoice)) {
        automaticDefaultActive = false;
        if (selectionMode) {
          selectionMode.value = "strict";
          selectionMode.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }
      if (!applyingDefault) {
        modelTouched = true;
        if (select.value) remember(select.value);
        ready();
        render();
      }
    });
    function handleEscape(event) {
      if (event.key !== "Escape" || !panel.open) return;
      const inside = typeof panel.contains === "function" && (panel.contains(event.target) || event.target === opener);
      if (!inside) return;
      if (event.cancelable && typeof event.preventDefault === "function") event.preventDefault();
      if (typeof event.stopPropagation === "function") event.stopPropagation();
      closePanel();
      const home = opener || panel.querySelector("summary") || select;
      if (home && typeof home.focus === "function") home.focus();
    }
    doc.addEventListener("keydown", handleEscape);
    function reconcileRestoredSelection() {
      // Session and saved-control restores select silently. Keep catalog eligibility with the picker.
      queueMicrotask(() => {
        if (!catalogCurrent || select.value === renderedModel) return;
        render();
        ready();
      });
    }
    doc.addEventListener("awx:control-settings-owner-verified", reconcileRestoredSelection);
    select.addEventListener("awx:session-model-restored", reconcileRestoredSelection);
    doc.addEventListener("awx:rescue-owner-verified", () => {
      const verified = doc.getElementById("googleSearchRescueToggle")?.dataset?.rescueOwnerScopeId || null;
      const initial = initialCatalogBinding;
      initialCatalogBinding = false;
      // The existing bridge also emits this on first/same-owner preference
      // hydration. Only a changed or unverified context invalidates catalog IO.
      if (verified && ((initial && !verifiedCatalogOwner) || verified === verifiedCatalogOwner)) {
        verifiedCatalogOwner = verified;
        if (catalogCurrent) {
          hydratedOwner = verified;
        }
        if (refreshRequested && !catalogCurrent && !catalogInFlight) {
          void refresh(["all", "unavailable"].includes(filter.value), { preserveSelection: modelTouched });
        }
        return;
      }
      const priorOwner = verifiedCatalogOwner;
      const ownerChanged = verified !== priorOwner;
      const hadStaleUnverifiedCatalog = Boolean(verified && catalogCurrent && hydratedOwner !== verified);
      verifiedCatalogOwner = verified;
      connectionContextEpoch++;
      recheckInFlight.clear();
      if ((priorOwner && ownerChanged) || hadStaleUnverifiedCatalog) {
        choices = [];
        catalogCurrent = false;
        hydratedOwner = null;
        defaultApplied = false;
        modelTouched = false;
        automaticDefaultActive = false;
        automaticDefaultWasSuccessor = false;
        renderNativeOptions("");
        render();
        ready();
      }
      if (verified && (refreshRequested || hadStaleUnverifiedCatalog) && !catalogCurrent) {
        void refresh(["all", "unavailable"].includes(filter.value), { preserveSelection: modelTouched });
      }
    });
    const refreshPreservingSelection = () => refresh(["all", "unavailable"].includes(filter.value), { preserveSelection: true });
    doc.addEventListener("awx:successor-catalog-refresh", () => { void refresh(false, { preserveSelection: true }); });
    doc.addEventListener("awx:settings-retry", () => {
      if (refreshRequested && !catalogCurrent && !catalogInFlight) {
        void refresh(["all", "unavailable"].includes(filter.value), { preserveSelection: modelTouched });
      }
    });
    const connectionManager = createConnectionManager(doc, { adapter: env.connectionAdapter, fetch: fetchImpl, onCatalogRefresh: refreshPreservingSelection });
    if (env.autostart !== false) void refresh(false);
    return { refresh, refreshPreservingSelection, render, connectionManager };
  }

  if (typeof module === "object" && module.exports) module.exports = { createPicker, createConnectionManager };
  if (root.document && typeof root.document.getElementById === "function" && root.document.getElementById("modelBrowser")) {
    createPicker(root.document, { fetch: root.fetch, storage: root.localStorage });
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
