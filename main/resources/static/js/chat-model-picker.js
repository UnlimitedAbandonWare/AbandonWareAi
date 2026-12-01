/* Model choices are server-owned; browser preferences never grant availability. */
(function (root) {
  const PAGE = 80;

  // Only a reviewed server adapter may advertise recovery routes. Opening this
  // panel never starts login, refreshes credentials, or changes chat settings.
  function connectionHttpAdapter(doc, card, fetchImpl) {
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
      if (!response.ok) throw Object.assign(new Error("recovery_unavailable"), { status: response.status });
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
    let snapshot = null, busy = false, stopped = false, epoch = 0, flight = null;
    let refreshedRevision = null, catalogObservation = "";
    const phases = {
      NO_OPERATION: "인증 작업 없음", UNAVAILABLE: "웹 인증 실행기 미연결",
      WAITING_FOR_USER: "사용자 인증 대기", CALLBACK_RECEIVED: "콜백 수신 · 저장 완료 미확인",
      EXCHANGING: "인증 교환 중 · 저장 완료 미확인", CREDENTIALS_STORED: "자격증명 저장 확인",
      CANCELLED: "인증 작업 취소", TIMED_OUT: "인증 대기 시간 종료",
      CANCELLATION_UNKNOWN: "취소 완료 미확인", FAILED: "인증 작업 실패"
    };
    const readiness = { ready: "연결 메타데이터 준비됨", not_ready: "연결 메타데이터 준비 필요", unknown: "연결 상태 미확인" };
    const catalogStates = { ready: "목록 준비됨", missing: "목록 없음", empty: "목록 비어 있음", account_mismatch: "목록 계정 확인 필요", unreadable: "목록 읽기 실패", invalid: "목록 확인 필요", unknown: "목록 미확인" };
    const generationStates = { observed_success: "실제 생성 성공 관측", observed_failure: "실제 생성 실패 관측", unverified: "실제 생성 미확인" };
    const axes = {
      credentialState: { present: "자격증명 있음", missing: "자격증명 없음", unreadable: "자격증명 읽기 실패", invalid: "자격증명 확인 필요", unknown: "자격증명 미확인" },
      accessState: { fresh: "인증 유효", refresh_due: "인증 갱신 시점", expired: "인증 만료", unknown: "인증 유효성 미확인" },
      directScopeState: { granted: "호출 권한 확인", missing: "호출 권한 없음", unknown: "호출 권한 미확인" },
      ownerState: { matched: "소유자 일치 확인", mismatch: "소유자 불일치", unknown: "소유자 미확인" },
      requestedModelState: { available: "선택 모델 사용 가능", unavailable: "선택 모델 사용불가", unselected: "모델 선택 전", unknown: "선택 모델 미확인" }
    };
    const active = value => ["WAITING_FOR_USER", "CALLBACK_RECEIVED", "EXCHANGING", "CANCELLATION_UNKNOWN"].includes(value?.phase);
    function render() {
      const connection = snapshot?.connectionStatus;
      state.textContent = stopped ? "권한 또는 한도 응답으로 이 화면의 호출 중단"
        : !adapter ? "웹 인증 연결 관리 이용불가 · 실행기 미연결" : readiness[connection?.readiness] || "연결 상태 미확인";
      workflow.textContent = stopped ? "호출 중단 · 이 화면에서 추가 요청을 보내지 않습니다."
        : snapshot?.phase === "CREDENTIALS_STORED" && snapshot.credentialCompletion !== "stored"
        ? "자격증명 저장 완료 미확인" : snapshot ? phases[snapshot.phase] : "상태 확인 버튼으로 확인하세요.";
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
      if ([401, 403, 429].includes(result?.status)) stopped = true;
      catalogObservation = result?.ok && Number.isSafeInteger(result.oauthCount) && result.oauthCount >= 0
        ? "OAuth 모델 " + result.oauthCount + "개 · 실제 생성은 별도 확인 필요"
        : "목록 갱신 미확인 · 현재 선택과 작성 내용 유지";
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
      busy = true; render();
      operation.promise = (async () => {
        try {
          const value = await Promise.resolve().then(() => adapter[action]());
          if (!current()) return { ok: false };
          const observed = normalize(value);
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
            if ([401, 403, 429].includes(error?.status)) stopped = true;
            if (current()) snapshot = action === "cancel"
              ? { ...snapshot, phase: "CANCELLATION_UNKNOWN", canStart: false, canCancel: false } : null;
            if (stopped) render();
          }
          return { ok: false };
        } finally {
          if (flight === operation) { busy = false; flight = null; render(); }
        }
      })();
      return operation.promise;
    }
    check.addEventListener("click", () => perform("read"));
    start.addEventListener("click", () => perform("start"));
    cancel.addEventListener("click", () => perform("cancel"));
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
      snapshot = null; catalogObservation = ""; refreshedRevision = null; render();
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
    const countLine = panel.querySelector("[data-model-count]");
    const moreButton = panel.querySelector("[data-model-more]");
    const closer = panel.querySelector("[data-model-close]");
    const opener = doc.getElementById("modelBrowserTrigger");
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
    let windowSize = PAGE;
    let windowKey = "";
    let modelTouched = false;
    let defaultApplied = false;
    let applyingDefault = false;
    let automaticDefaultActive = false;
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
      return rows.map((row, index) => ({ row, index, group: displayGroup(row) }))
        .sort((a, b) => a.group.rank - b.group.rank
          || Number(b.group.rank === 0 && b.row.modelId === "gpt-5.6-luna")
            - Number(a.group.rank === 0 && a.row.modelId === "gpt-5.6-luna")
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
      const query = search.value.trim().toLowerCase();
      const mode = filter.value;
      const key = mode + "\0" + query;
      if (key !== windowKey) {
        windowKey = key;
        windowSize = PAGE;
      }
      let marker = focusedMarker();
      const scrollTop = list.scrollTop;
      let visible = choices.filter(row => (!query || (row.provider + " " + row.modelId).toLowerCase().includes(query))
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
        choice.setAttribute("aria-pressed", String(row.id === select.value));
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
          select.dispatchEvent(new Event("change", { bubbles: true }));
          closePanel();
          select.focus();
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
            status.textContent = response.status === 429
              ? "요청 한도로 모델 재확인을 중단했습니다. 현재 선택은 유지합니다."
              : "인증 또는 권한 응답으로 모델 재확인을 중단했습니다. 현재 선택은 유지합니다.";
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
      if (search && typeof search.focus === "function") search.focus();
    }
    async function refresh(discover = false, options = {}) {
      if (terminalCatalogStatus || terminalRecheckStatus) return { ok: false, status: terminalCatalogStatus || terminalRecheckStatus };
      const ticket = ++catalogTicket;
      const context = connectionContextEpoch;
      const current = () => ticket === catalogTicket && context === connectionContextEpoch
        && (!options.recheckCurrent || options.recheckCurrent());
      catalogCurrent = false;
      status.textContent = "설치 모델과 연결 상태 확인 중…";
      select.dataset.awxModelCatalogHydrated = "false";
      doc.dispatchEvent(new CustomEvent("chat:model-catalog", { detail: { ready: false } }));
      try {
        const response = await fetchImpl("/api/chat/models" + (discover ? "?discover=true" : ""), { credentials: "same-origin", cache: "no-store" });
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
        const serverDefault = choices.find(row => row.defaultChoice === true && row.selectable);
        const firstSessionDefault = (select.dataset.firstSessionModel || "").split(",")
          .map(id => id.trim()).map(id => choices.find(row => row.id === id && row.selectable))
          .find(Boolean);
        const defaultChoice = firstSessionDefault || serverDefault;
        const applyDefault = !options.preserveSelection && defaultChoice && untouchedFreshChat();
        const previous = applyDefault ? defaultChoice.id : select.value;
        renderNativeOptions(previous);
        status.textContent = choices.filter(row => row.selectable).length + "개 선택 가능 · 목록 확인은 실제 생성 성공을 뜻하지 않습니다.";
        if (applyDefault) {
          defaultApplied = true;
          automaticDefaultActive = true;
          applyingDefault = true;
          select.dataset.applyingDefault = "true";
          try {
            const mode = doc.getElementById("modelSelectionMode");
            if (mode) { mode.value = firstSessionDefault ? "preferred" : "auto"; mode.dispatchEvent(new Event("change", { bubbles: true })); }
            select.dispatchEvent(new Event("change", { bubbles: true })); ready();
          } finally { applyingDefault = false; delete select.dataset.applyingDefault; }
        }
        render();
        ready();
        return { ok: true, oauthCount: choices.filter(row => row.selectable && (row.provider === "chatgpt_oauth" || row.endpointId === "chatgpt-oauth")).length };
      } catch {
        if (!current()) return { ok: false };
        status.textContent = choices.length
          ? "모델 상태를 새로 확인하지 못했습니다. 이전 목록을 유지합니다."
          : "모델 상태를 확인하지 못했습니다. 서버 연결 후 다시 확인해 주세요.";
        select.dataset.awxModelCatalogHydrated = "false";
        doc.dispatchEvent(new CustomEvent("chat:model-catalog", { detail: { ready: false } }));
        if (terminalCatalogStatus) render();
        return { ok: false, status: terminalCatalogStatus };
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
    search.addEventListener("input", render);
    filter.addEventListener("change", () => {
      render();
      if (!publicCatalogLoaded && ["all", "unavailable"].includes(filter.value)) void refresh(true);
    });
    panel.querySelector("[data-model-refresh]").addEventListener("click", () => refresh(["all", "unavailable"].includes(filter.value)));
    select.addEventListener("change", () => {
      if (!applyingDefault && automaticDefaultActive) {
        automaticDefaultActive = false;
        const mode = doc.getElementById("modelSelectionMode");
        if (mode) { mode.value = "strict"; mode.dispatchEvent(new Event("change", { bubbles: true })); }
      }
      modelTouched = true; if (select.value) remember(select.value); if (!applyingDefault) ready(); render();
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
    doc.addEventListener("awx:rescue-owner-verified", () => {
      const verified = doc.getElementById("googleSearchRescueToggle")?.dataset?.rescueOwnerScopeId || null;
      const initial = initialCatalogBinding;
      initialCatalogBinding = false;
      // The existing bridge also emits this on first/same-owner preference
      // hydration. Only a changed or unverified context invalidates catalog IO.
      if (verified && ((initial && !verifiedCatalogOwner) || verified === verifiedCatalogOwner)) {
        verifiedCatalogOwner = verified;
        return;
      }
      verifiedCatalogOwner = verified;
      connectionContextEpoch++;
      recheckInFlight.clear();
    });
    const refreshPreservingSelection = () => refresh(["all", "unavailable"].includes(filter.value), { preserveSelection: true });
    const connectionManager = createConnectionManager(doc, { adapter: env.connectionAdapter, fetch: fetchImpl, onCatalogRefresh: refreshPreservingSelection });
    if (env.autostart !== false) void refresh(false);
    return { refresh, refreshPreservingSelection, render, connectionManager };
  }

  if (typeof module === "object" && module.exports) module.exports = { createPicker, createConnectionManager };
  if (root.document && typeof root.document.getElementById === "function" && root.document.getElementById("modelBrowser")) {
    createPicker(root.document, { fetch: root.fetch, storage: root.localStorage });
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
