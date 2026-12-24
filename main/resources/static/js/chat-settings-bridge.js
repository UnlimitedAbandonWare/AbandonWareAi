/* Validated browser defaults applied through the existing chat controls. */
(function (root, factory) {
  'use strict';
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else {
    root.AwxSettingsCore = api;
    const start = () => api.installBridge(root);
    if (root.document.readyState === 'loading') {
      root.document.addEventListener('DOMContentLoaded', start, { once: true });
    } else start();
  }
})(typeof window === 'undefined' ? globalThis : window, function () {
  'use strict';
  const STORAGE_KEY = 'awx.settings.v1.preferences';
  const REMEMBER_KEY = 'awx.settings.v1.rememberChatChanges';
  const MAX_BYTES = 16384;
  const KEYS = Object.freeze(['model', 'modelSelectionMode', 'executionMode', 'searchMode', 'useRag', 'googleSearchRescueEnabled', 'alwaysSearchNaverBrave']);
  const BOOLEAN_KEYS = ['useRag', 'googleSearchRescueEnabled', 'alwaysSearchNaverBrave'];
  // A page may ship without an optional toggle; the bridge still installs for the rest.
  const OPTIONAL_KEYS = new Set(['searchMode', 'googleSearchRescueEnabled', 'alwaysSearchNaverBrave']);
  // Explanatory template fallbacks. Never persist this merged object on page load.
  const DEFAULTS = Object.freeze({ modelSelectionMode: 'preferred', executionMode: 'AUTO', searchMode: 'AUTO', useRag: true });
  const IDS = Object.freeze({ model: 'modelSelect', modelSelectionMode: 'modelSelectionMode',
    executionMode: 'executionModeSelect', searchMode: 'searchModeSelect', useRag: 'useRagToggle',
    googleSearchRescueEnabled: 'googleSearchRescueToggle', alwaysSearchNaverBrave: 'alwaysSearchNaverBraveToggle' });

  function isRecord(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
    const proto = Object.getPrototypeOf(value);
    return proto === Object.prototype || proto === null;
  }
  function validModelId(value) {
    return typeof value === 'string' && value.length <= 180 &&
      /^[a-zA-Z0-9][a-zA-Z0-9._/:+-]*$/.test(value) &&
      !/^(sk-|AIza|eyJ)/.test(value);
  }
  function validateValues(value) {
    if (!isRecord(value)) throw new Error('설정은 객체여야 합니다.');
    const clean = {};
    for (const key of Object.keys(value)) {
      if (!KEYS.includes(key)) throw new Error('지원하지 않는 설정 키가 있습니다.');
      const v = value[key];
      const valid = key === 'model' ? validModelId(v) : BOOLEAN_KEYS.includes(key) ? typeof v === 'boolean' :
        key === 'modelSelectionMode' ? ['preferred', 'strict', 'auto', 'oauth_api'].includes(v) :
        key === 'executionMode' ? ['AUTO', 'STRIKE', 'SELF_ASK'].includes(v) :
          ['AUTO', 'OFF', 'FORCE_LIGHT', 'FORCE_DEEP'].includes(v);
      if (!valid) throw new Error('설정 값의 형식 또는 범위가 맞지 않습니다.');
      clean[key] = v;
    }
    return clean;
  }
  function mergeDefaults(value) {
    return Object.assign({}, DEFAULTS, validateValues(value));
  }
  function exportSettings(value) {
    return JSON.stringify({ version: 1, values: validateValues(value) }, null, 2);
  }
  function importSettings(text) {
    if (typeof text !== 'string' || text.length > MAX_BYTES ||
        new TextEncoder().encode(text).byteLength > MAX_BYTES) {
      throw new Error('설정 파일은 UTF-8 기준 16 KiB 이하여야 합니다.');
    }
    let envelope;
    try { envelope = JSON.parse(text); } catch { throw new Error('올바른 JSON 파일이 아닙니다.'); }
    if (!isRecord(envelope) || envelope.version !== 1 || !Object.hasOwn(envelope, 'values') ||
        Object.keys(envelope).some(key => !['version', 'values'].includes(key))) {
      throw new Error('지원하지 않는 설정 파일 버전 또는 구조입니다.');
    }
    return validateValues(envelope.values);
  }
  function readSettings(storage) {
    const raw = storage.getItem(STORAGE_KEY);
    const legacy = raw === null ? {} : importSettings(raw);
    // Only the old local preview is migrated. Explicit imports and current user choices stay intact.
    if (legacy.executionMode === 'SELF_ASK') {
      legacy.executionMode = 'AUTO';
      try {
        if (storage.getItem(STORAGE_KEY) === raw) writeSettings(storage, legacy);
      } catch { /* use the migrated preview even if this browser disallows writes */ }
    }
    return legacy;
  }
  function writeSettings(storage, value) {
    const clean = validateValues(value);
    // One synchronous setItem: failed validation never touches storage.
    storage.setItem(STORAGE_KEY, exportSettings(clean));
    return clean;
  }
  function withoutKeys(value, keys) {
    const next = validateValues(value);
    for (const key of keys) {
      if (!KEYS.includes(key)) throw new Error('초기화 범위를 확인해 주세요.');
      delete next[key];
    }
    return next;
  }

  const PREFERENCE_KEYS = Object.freeze([...KEYS, 'temperature', 'topP', 'frequencyPenalty',
    'presencePenalty', 'maxTokens', 'useWebSearch', 'alwaysSearchNaverBrave', 'ragAnswerPolicy',
    'customInstructions', 'responseTone', 'responseLength', 'responseLanguage', 'memoryMode', 'chatTraceEnabled']);
  const CACHE_KEY = 'awx.settings.v2.preferences';
  const CONTROL_SETTINGS_KEY = 'chat.controlSettings';
  function validatePreferences(value) {
    if (!isRecord(value)) throw new Error('설정은 객체여야 합니다.');
    const clean = {};
    for (const [key, v] of Object.entries(value)) {
      if (!PREFERENCE_KEYS.includes(key)) throw new Error('지원하지 않는 설정 키입니다.');
      if (KEYS.includes(key)) Object.assign(clean, validateValues({[key]:v}));
      else {
        const ranges = {temperature:[0,2], topP:[0,1], frequencyPenalty:[-2,2], presencePenalty:[-2,2], maxTokens:[1,2147483647]};
        const valid = ['useWebSearch','alwaysSearchNaverBrave','chatTraceEnabled'].includes(key) ? typeof v === 'boolean' :
          key === 'ragAnswerPolicy' ? ['adaptive','evidence_only'].includes(v) :
          key === 'customInstructions' ? typeof v === 'string' && v.length <= 4000 && Array.from(v).length <= 2000 :
          key === 'responseTone' ? ['neutral','friendly','formal'].includes(v) :
          key === 'responseLength' ? ['brief','standard','deep'].includes(v) :
          key === 'responseLanguage' ? ['auto','ko','en'].includes(v) :
          key === 'memoryMode' ? ['hybrid','ephemeral','full'].includes(v) :
            typeof v === 'number' && Number.isFinite(v) && v >= ranges[key][0] && v <= ranges[key][1]
              && (key !== 'maxTokens' || Number.isInteger(v));
        if (!valid) throw new Error('설정 값의 형식 또는 범위가 맞지 않습니다.');
        clean[key] = v;
      }
    }
    return clean;
  }
  function snapshot(value) {
    if (!isRecord(value) || !Number.isSafeInteger(value.revision) || value.revision < 0 ||
        !(value.hash === null || /^[0-9a-f]{64}$/.test(value.hash)) ||
        typeof value.defaultsVersion !== 'string' || value.defaultsVersion.length > 64) throw new Error('설정 응답 형식 오류');
    const sources = {};
    for (const [key, source] of Object.entries(value.sources || {})) {
      if (!PREFERENCE_KEYS.includes(key) || !['REQUEST','SESSION','USER','ADMIN_DB','ADMIN_CONFIG','FACTORY'].includes(source)) throw new Error('설정 출처 형식 오류');
      sources[key] = source;
    }
    const raw = value.sampling?.temperature;
    const reasons = ['adapter_omits_sampling','model_omits_sampling','configured_adapter','route_unobserved',
      'automatic_route_unobserved','final_reasoning_unobserved','sampling_not_verified'];
    const temperature = isRecord(raw) && typeof raw.model === 'string' && raw.model.length <= 200
      && ['preferred','strict','auto','oauth_api'].includes(raw.modelSelectionMode)
      && ['YES','NO','UNKNOWN'].includes(raw.support) && reasons.includes(raw.reasonCode)
      ? {model:raw.model,modelSelectionMode:raw.modelSelectionMode,support:raw.support,reasonCode:raw.reasonCode}
      : null;
    return {overrides:validatePreferences(value.overrides), effective:validatePreferences(value.effective),
      factoryDefaults:validatePreferences(value.factoryDefaults), sources, revision:value.revision,
      hash:value.hash, defaultsVersion:value.defaultsVersion, ownerScope:'cookie',
      ownerScopeId:typeof value.ownerScopeId === 'string' && /^[0-9a-f]{64}$/.test(value.ownerScopeId) ? value.ownerScopeId : null,
      ...(temperature ? {sampling:{temperature}} : {})};
  }
  async function requestPreferences(win, options) {
    const request = Object.assign({
      credentials:'same-origin', cache:'no-store', headers:{Accept:'application/json'}
    }, options);
    let timeout;
    if ((!options?.method || options.method === 'GET') && !options?.signal) {
      const controller = new (win.AbortController || globalThis.AbortController)();
      request.signal = controller.signal;
      timeout = setTimeout(() => controller.abort(), 8000);
    }
    try {
      const response = await win.fetch('/api/settings/preferences', request);
      if (!response.ok || response.redirected) {
        const error = new Error('개인 설정 요청 실패 (' + response.status + ')');
        error.status = response.status;
        throw error;
      }
      return snapshot(await response.json());
    } finally {
      if (timeout !== undefined) clearTimeout(timeout);
    }
  }
  function cacheSnapshot(win, value) {
    try { win.localStorage.setItem(CACHE_KEY, JSON.stringify({version:2, ...value})); } catch { /* cache is optional */ }
  }
  async function readPreferences(win) {
    const value = await requestPreferences(win);
    cacheSnapshot(win, value);
    return value;
  }
  async function savePreferences(win, baseline, set, unset = [], migrate = false) {
    const clean = validatePreferences(set);
    if (unset.some(key => !PREFERENCE_KEYS.includes(key) || Object.hasOwn(clean,key))) throw new Error('초기화 범위 오류');
    const ack = await requestPreferences(win, {method:'PATCH', headers:{Accept:'application/json','Content-Type':'application/json'},
      body:JSON.stringify({expectedRevision:baseline.revision, expectedHash:baseline.hash, set:clean, unset,
        ...(baseline.ownerScopeId || Object.hasOwn(clean,'chatTraceEnabled') || unset.includes('chatTraceEnabled')
          ? {expectedOwnerScopeId:baseline.ownerScopeId} : {})})});
    const observed = await readPreferences(win);
    if (ack.revision !== observed.revision || ack.hash !== observed.hash || ack.ownerScopeId !== observed.ownerScopeId
        || (baseline.ownerScopeId && baseline.ownerScopeId !== observed.ownerScopeId))
      throw new Error('저장 확인 충돌 · 다시 읽어 주세요.');
    if (migrate) {
      try {
        // A settings page may omit controls. Do not discard values that were never imported.
        const raw = win.localStorage.getItem(STORAGE_KEY);
        if (raw !== null && Object.entries(importSettings(raw)).every(([key, value]) => observed.overrides[key] === value)
            && win.localStorage.getItem(STORAGE_KEY) === raw) win.localStorage.removeItem(STORAGE_KEY);
      } catch { /* legacy copy survives a storage error */ }
    }
    return observed;
  }
  function importPreferences(text) {
    if (typeof text !== 'string' || new TextEncoder().encode(text).byteLength > MAX_BYTES) throw new Error('설정 파일 크기 제한');
    const envelope = JSON.parse(text);
    if (!isRecord(envelope) || ![1,2].includes(envelope.version) ||
        Object.keys(envelope).some(key => !['version','values'].includes(key))) throw new Error('설정 파일 형식 오류');
    return validatePreferences(envelope.values);
  }

  function installBridge(win) {
    const doc = win.document;
    try { readSettings(win.localStorage); } catch { /* unknown or inaccessible local records stay untouched */ }
    const controls = Object.fromEntries(KEYS.map(key => {
      const element = doc.getElementById(IDS[key]);
      return [key, element?.dataset?.ownerScopeOnly === undefined ? element : null];
    }));
    if (KEYS.some(key => !controls[key] && !OPTIONAL_KEYS.has(key)) || controls.model.dataset.awxSettingsBridge === 'bound') return;
    controls.model.dataset.awxSettingsBridge = 'bound';
    const save = doc.getElementById('chat-save-defaults');
    const status = doc.getElementById('chat-defaults-status');
    const send = doc.getElementById('sendBtn');
    let baseline = null, pending = {}, applying = false, catalogReady = controls.model.dataset.awxModelCatalogHydrated === 'true', generation = 0, ready = false, saving = false, requestedState = 'loading';
    let editRevision = 0;
    let executionEditRevision = 0;
    let successorCatalogRefresh = -1;
    let saveNeedsFreshBaseline = false;
    const edited = new Set();
    const intentQueue = new Map();
    let intentFlushPromise = null;
    const rescue = controls.googleSearchRescueEnabled;
    const ownerScope = doc.getElementById(IDS.googleSearchRescueEnabled);
    const naverBrave = controls.alwaysSearchNaverBrave;
    // Display intent belongs to the verified owner, never a conversation or generation payload.
    const trace = doc.getElementById('chatTraceToggle');
    let traceOwner = null, traceRevision = -1, traceChoice = null, traceSaving = false;
    function applyTrace(state, value = false, traceOwnerReset = false, reason = '') {
      if (!trace) return;
      const changed = trace.dataset.tracePreference !== state || trace.checked !== value || traceOwnerReset;
      trace.dataset.tracePreference = state;
      trace.disabled = state !== 'verified' || traceSaving;
      trace.title = reason;
      applying = true;
      try {
        trace.checked = value;
        if (changed) trace.dispatchEvent(new win.CustomEvent('change', {bubbles:true, detail:{traceOwnerReset}}));
      } finally { applying = false; }
    }
    function verifyTraceOwner(value) {
      if (!trace) return;
      if (!value.ownerScopeId) {
        applyTrace('unavailable', false, false, '답변 추적 표시 권한을 확인하지 못했습니다.');
        return;
      }
      const traceOwnerReset = Boolean(traceOwner && traceOwner !== value.ownerScopeId);
      if (traceOwnerReset) {
        traceChoice = null;
        traceRevision = -1;
      }
      traceOwner = value.ownerScopeId;
      if (value.revision < traceRevision) {
        if (trace.dataset.tracePreference !== 'verified')
          applyTrace('unavailable', false, false, '최신 답변 추적 표시 설정을 확인하지 못했습니다.');
        return;
      }
      traceRevision = value.revision;
      applyTrace('verified', traceChoice?.owner === traceOwner ? traceChoice.value : value.overrides.chatTraceEnabled !== false,
        traceOwnerReset);
    }
    const sessionIdentity = () => {
      try { return win.sessionStorage.getItem('chat.currentSessionId') || null; } catch { return null; }
    };
    const freshSession = () => {
      try { return !win.sessionStorage.getItem('chat.currentSessionId') && !win.sessionStorage.getItem('chat.activeRun'); }
      catch { return false; }
    };
    function message(code, text) {
      controls.model.dataset.awxSettingsStatus = code;
      if (status) status.textContent = text || code;
      doc.dispatchEvent(new win.CustomEvent('awx:settings-bridge-status', {
        detail:{code, readyState:controls.model.dataset.awxSettingsReady}
      }));
    }
    function controlValue(key) {
      const control = controls[key];
      if (!control) return baseline?.effective?.[key];
      return BOOLEAN_KEYS.includes(key) ? control.checked : control.value;
    }
    const preferenceValue = (snapshot, key) => key === 'executionMode' ? snapshot.overrides[key] : snapshot.effective[key];
    function retireSavedExecutionDraft(owner, mode) {
      edited.delete('executionMode');
      delete controls.executionMode.dataset.executionModeEdited;
      try {
        const draft = JSON.parse(win.sessionStorage.getItem(CONTROL_SETTINGS_KEY) || 'null');
        if (owner && draft?.ownerScopeId === owner && draft.sessionId === null && draft.executionMode === mode) {
          draft.executionModeEdited = false;
          win.sessionStorage.setItem(CONTROL_SETTINGS_KEY, JSON.stringify(draft));
        }
      } catch { /* Draft storage is optional after the server acknowledges the save. */ }
    }
    function reportCurrentSettings() {
      // Automatic routing ignores the concrete model currently shown in the picker.
      const bothAuto = controls.modelSelectionMode.value === 'auto' && baseline.effective.modelSelectionMode === 'auto';
      if ([...edited].some(key => controls[key] && (key !== 'model' || !bothAuto) && controlValue(key) !== preferenceValue(baseline, key))) {
        message('conversation-edited', '이 대화의 설정이 변경되었습니다. 새 대화에도 적용하려면 개인 기본값으로 저장하세요.');
      } else if (freshSession()) {
        message('server-applied', '기본 설정을 불러왔습니다.');
      } else {
        message('session-preserved', '현재 대화 설정 유지');
      }
    }
    function gate(nextState) {
      requestedState = nextState;
      if (nextState === 'ready') {
        if (!catalogReady && doc.getElementById('modelBrowser')) nextState = 'loading';
        else if (!selectable(controls.model,controls.model.value)) nextState = 'blocked';
      }
      ready = nextState === 'ready';
      controls.model.dataset.awxSettingsReady = nextState;
      // A refresh can restore an execution choice only after its owner is known.
      controls.executionMode.disabled = !baseline?.ownerScopeId;
      const composer = doc.getElementById('messageInput');
      if (doc.getElementById('chatForm')) doc.dispatchEvent(new win.CustomEvent('awx:chat-settings-readiness'));
      else if (send) send.disabled = !ready || Boolean(composer && (composer.disabled || !composer.value?.trim()));
      if (save) save.disabled = !ready || saving || !baseline;
    }
    function selectable(control, value) {
      return Array.from(control.options || []).some(option => option.value === value && !option.disabled
        && (option.parentElement === control || !option.parentElement?.disabled));
    }
    // The picker keeps an unlisted saved route as a disabled option; persisting it
    // would silently pin a model the next call cannot use.
    function catalogPinnedUnknown() {
      const value = controls.model.value;
      return Boolean(catalogReady && value && !selectable(controls.model, value));
    }
    function pinnedOrMessage(code, text) {
      if (catalogPinnedUnknown()) message('model-unlisted','선택한 모델이 현재 서버 목록에 없습니다 · 사용 가능한 모델을 고른 뒤 저장하세요.');
      else message(code, text);
    }
    function applyAvailable() {
      if (applying || !catalogReady) return;
      if (!freshSession()) {
        pending = {};
        gate('ready');
        if (ready && baseline) reportCurrentSettings();
        else pinnedOrMessage('session-preserved','현재 대화 설정 유지');
        return;
      }
      if (!baseline) return;
      // A selectable catalog default supersedes only the factory model pair.
      const catalogChoice = controls.model.dataset;
      const strictOAuthDefault = baseline.sources.model === 'FACTORY'
        && baseline.sources.modelSelectionMode === 'FACTORY'
        && baseline.effective.modelSelectionMode === 'strict'
        && baseline.effective.model?.startsWith('chatgpt-oauth:');
      const sameVerifiedDefault = baseline.effective.model === controls.model.value
        || (catalogChoice.awxCatalogDefaultKind !== 'verified-successor' && !strictOAuthDefault);
      if (catalogChoice.awxCatalogDefaultModel === controls.model.value && sameVerifiedDefault
          && ['model','modelSelectionMode'].every(key => baseline.sources[key] === 'FACTORY')) {
        delete pending.model; delete pending.modelSelectionMode;
      }
      if (strictOAuthDefault && pending.model && !selectable(controls.model, pending.model)
          && successorCatalogRefresh !== generation) {
        successorCatalogRefresh = generation;
        doc.dispatchEvent(new win.CustomEvent('awx:successor-catalog-refresh'));
        return;
      }
      const mode = pending.modelSelectionMode ?? (edited.has('modelSelectionMode') ? controls.modelSelectionMode.value : null);
      applying = true;
      controls.model.dataset.awxSettingsApplyingDefaults = 'true';
      try {
        for (const key of Object.keys(pending)) {
          const control = controls[key];
          if (!control) { delete pending[key]; continue; }
          // The existing request builder maps auto mode to llmrouter.auto; the catalog keeps concrete choices.
          if (key === 'model' && pending[key] === 'llmrouter.auto' && mode === 'auto') { delete pending[key]; continue; }
          // A disabled execution selector still receives its verified defaults before it opens.
          if ((control.disabled && key !== 'executionMode')
              || (!BOOLEAN_KEYS.includes(key) && !selectable(control, pending[key]))) continue;
          const value = pending[key];
          if (BOOLEAN_KEYS.includes(key)) control.checked = value; else control.value = value;
          delete pending[key];
          control.dataset.awxSettingsApplying = 'true';
          try { control.dispatchEvent(new win.Event('change', {bubbles:true})); }
          finally { delete control.dataset.awxSettingsApplying; }
        }
        // The picker can change mode synchronously when model changes.
        if (mode && selectable(controls.modelSelectionMode,mode)) {
          controls.modelSelectionMode.value = mode;
          controls.modelSelectionMode.dispatchEvent(new win.Event('change', {bubbles:true}));
        }
      } finally {
        delete controls.model.dataset.awxSettingsApplyingDefaults;
        applying = false;
      }
      gate(Object.keys(pending).length === 0 ? 'ready' : 'blocked');
      if (ready) reportCurrentSettings();
      else message('pending-unavailable','저장된 모델 가용성 확인 필요 · 사용할 모델을 선택하세요.');
    }
    // An explicit pick of one of these keys is owner intent, not a conversation
    // draft: it is persisted immediately through the serialized CAS PATCH queue.
    const INTENT_KEYS = new Set(['model', 'modelSelectionMode', 'googleSearchRescueEnabled', 'alwaysSearchNaverBrave']);
    function syncDefaultChecked(snapshotValue) {
      const effective = snapshotValue?.effective || {};
      if (controls.useRag && typeof effective.useRag === 'boolean') {
        controls.useRag.defaultChecked = effective.useRag;
        doc.dispatchEvent(new win.CustomEvent('awx:rag-owner-default-updated'));
      }
      if (rescue && typeof effective.googleSearchRescueEnabled === 'boolean')
        rescue.defaultChecked = effective.googleSearchRescueEnabled;
      if (naverBrave && typeof effective.alwaysSearchNaverBrave === 'boolean')
        naverBrave.defaultChecked = effective.alwaysSearchNaverBrave;
    }
    function queueIntent(key, value) {
      intentQueue.set(key, value);
      void flushIntent();
    }
    function intentSet(batch, current) {
      const set = {};
      for (const [key, value] of Object.entries(batch)) {
        if (key === 'model' || key === 'modelSelectionMode') continue;
        if (value !== current.effective[key]) set[key] = value;
      }
      if (Object.hasOwn(batch, 'model') || Object.hasOwn(batch, 'modelSelectionMode')) {
        const mode = controls.modelSelectionMode.value;
        if (mode === 'auto') {
          if (current.effective.model !== 'llmrouter.auto') set.model = 'llmrouter.auto';
          if (current.effective.modelSelectionMode !== 'auto') set.modelSelectionMode = 'auto';
        } else {
          // An unlisted saved model keeps its disabled placeholder option and its
          // server pin; an explicit mode choice is recorded without pinning the
          // placeholder value the next call could not use.
          if (catalogPinnedUnknown()) pinnedOrMessage();
          else if (controls.model.value !== current.effective.model) set.model = controls.model.value;
          if (mode !== current.effective.modelSelectionMode) set.modelSelectionMode = mode;
        }
      }
      return set;
    }
    async function flushIntent() {
      if (intentFlushPromise) return intentFlushPromise;
      intentFlushPromise = (async () => {
        try {
          while (intentQueue.size) {
            const batch = Object.fromEntries(intentQueue);
            intentQueue.clear();
            if (!baseline) return;
            const ticket = generation, ownerScopeId = baseline.ownerScopeId;
            try {
              let current = await readPreferences(win);
              if (ticket !== generation) return;
              if (ownerScopeId && current.ownerScopeId !== ownerScopeId) { void begin(); return; }
              let set = intentSet(batch, current);
              if (!Object.keys(set).length) { baseline = current; syncDefaultChecked(current); continue; }
              let saved;
              try {
                saved = await savePreferences(win, current, set);
              } catch (error) {
                if (error?.status !== 409) throw error;
                // A racing write won the revision: re-read the newest snapshot and
                // retry once, keeping the user's queued intent intact.
                current = await readPreferences(win);
                if (ticket !== generation) return;
                if (ownerScopeId && current.ownerScopeId !== ownerScopeId) { void begin(); return; }
                set = intentSet(batch, current);
                if (!Object.keys(set).length) { baseline = current; syncDefaultChecked(current); continue; }
                saved = await savePreferences(win, current, set);
              }
              if (ticket !== generation) return;
              baseline = saved;
              saveNeedsFreshBaseline = false;
              syncDefaultChecked(saved);
              message('server-autosaved', '선택이 개인 기본값으로 저장되었습니다 · 다음 새 대화부터 적용');
            } catch {
              if (ticket === generation) {
                saveNeedsFreshBaseline = true;
                message('intent-save-failed', '자동 저장 실패 · 설정 페이지에서 서버 값을 확인하세요.');
              }
              return;
            }
          }
        } finally { intentFlushPromise = null; }
      })();
      return intentFlushPromise;
    }
    async function begin(keepVerifiedTrace = false) {
      const ticket = ++generation; pending = {}; edited.clear(); intentQueue.clear();
      baseline = null;
      if (!keepVerifiedTrace || trace?.dataset.tracePreference !== 'verified')
        applyTrace('checking', false, false, '답변 추적 표시 권한 확인 중');
      const session = sessionIdentity();
      let draft = null, rawDraft = null;
      const priorScope = ownerScope?.dataset.rescueOwnerScopeId;
      if (ownerScope) delete ownerScope.dataset.rescueOwnerScopeId;
      try {
        rawDraft = win.sessionStorage.getItem(CONTROL_SETTINGS_KEY);
        draft = JSON.parse(rawDraft || 'null');
      } catch { /* malformed stored controls grant no preference override */ }
      const fresh = freshSession();
      if (fresh) { gate('loading'); message('server-loading','서버 개인 설정 확인 중'); }
      else { gate('ready'); pinnedOrMessage('session-preserved','현재 대화 설정 유지'); }
      try {
        const value = await requestPreferences(win);
        if (ticket !== generation || sessionIdentity() !== session) return;
        cacheSnapshot(win, value);
        baseline = value;
        if (value.ownerScopeId) controls.model.dataset.awxControlSettingsOwnerScopeId = value.ownerScopeId;
        else delete controls.model.dataset.awxControlSettingsOwnerScopeId;
        const draftMatches = Boolean(value.ownerScopeId && draft?.ownerScopeId === value.ownerScopeId
          && draft.sessionId === session);
        if (draftMatches && draft.executionMode === 'SELF_ASK' && draft.executionModePolicy !== 1) {
          const migrated = { ...draft, executionMode: 'AUTO', executionModeEdited: false };
          try {
            // A choice made while awaiting the server belongs to the new page.
            if (win.sessionStorage.getItem(CONTROL_SETTINGS_KEY) === rawDraft)
              win.sessionStorage.setItem(CONTROL_SETTINGS_KEY, JSON.stringify(migrated));
          } catch { /* the in-memory migration still applies when storage is unavailable */ }
          draft = migrated;
        }
        const userDraft = draftMatches && draft.source === 'user';
        // Start new web conversations in AUTO. A live choice still wins over an in-flight settings read.
        const webDefault = fresh && doc.body?.dataset.chatSurface === 'web';
        const draftExecution = userDraft && !edited.has('executionMode')
          && !(webDefault && draft.executionMode === 'SELF_ASK' && draft.executionModeEdited !== true)
          && draft.executionModeEdited !== false && selectable(controls.executionMode, draft.executionMode);
        const restoreDraft = userDraft && !edited.size;
        if (restoreDraft) {
          for (const key of KEYS) {
            if (key === 'executionMode' && (!draftExecution || draft.executionModeEdited !== true)) continue;
            if (controls[key] && key !== 'googleSearchRescueEnabled' && Object.hasOwn(draft, key)) edited.add(key);
          }
          const detail = draftExecution ? draft : { ...draft, executionMode: undefined };
          doc.dispatchEvent(new win.CustomEvent('awx:control-settings-owner-verified', { detail }));
        }
        verifyTraceOwner(value);
        // A new chat resets the toggle to defaultChecked (chat.js), so the
        // verified value is synced before any scope fallback reads it below.
        syncDefaultChecked(value);
        if (rescue && typeof value.effective.googleSearchRescueEnabled === 'boolean')
          rescue.dataset.rescueInherited = String(value.effective.googleSearchRescueEnabled);
        if (rescue && priorScope && priorScope !== value.ownerScopeId) {
          if (!edited.has('googleSearchRescueEnabled')) {
            delete rescue.dataset.rescueExplicit;
            rescue.checked = rescue.defaultChecked === true;
          }
        } else if (rescue && priorScope && rescue.dataset.rescueExplicit === 'true') edited.add('googleSearchRescueEnabled');
        if (ownerScope && value.ownerScopeId) ownerScope.dataset.rescueOwnerScopeId = value.ownerScopeId;
        // Legacy/unscoped caches are never authority for a new owner's rescue intent.
        if (rescue && !edited.has('googleSearchRescueEnabled') && value.ownerScopeId
            && draft?.googleSearchRescueOwnerScopeId === value.ownerScopeId
            && draft.googleSearchRescueSessionId === session
            && typeof draft.googleSearchRescueEnabled === 'boolean') {
          rescue.checked = draft.googleSearchRescueEnabled;
          rescue.dataset.rescueExplicit = 'true';
          edited.add('googleSearchRescueEnabled');
        }
        doc.dispatchEvent(new win.CustomEvent('awx:rescue-owner-verified', {
          detail:{ignoreControlDraft:Boolean((draft && !draftMatches && !edited.size) || (draftExecution && !restoreDraft))}
        }));
        if (!fresh || !freshSession()) { gate(requestedState); return; }
        pending = Object.fromEntries(KEYS.filter(key => controls[key] && !edited.has(key) && Object.hasOwn(value.effective,key)).map(key => [key,value.effective[key]]));
        if (draftExecution && !edited.has('executionMode')) {
          pending.executionMode = draft.executionMode;
          if (draft.executionModeEdited === true) {
            controls.executionMode.dataset.executionModeEdited = 'true';
            edited.add('executionMode');
          }
        } else if (webDefault && pending.executionMode === 'SELF_ASK'
            && ['USER', 'FACTORY'].includes(value.sources.executionMode)
            && value.overrides.executionMode !== 'SELF_ASK') {
          // Old pages captured their selected option even when only the RAG toggle changed.
          const initial = Array.from(controls.executionMode.options).find(option => option.defaultSelected);
          pending.executionMode = initial?.value || DEFAULTS.executionMode;
        }
        applyAvailable();
      } catch { if (ticket === generation && sessionIdentity() === session) {
        if (ownerScope) delete ownerScope.dataset.rescueOwnerScopeId;
        delete controls.model.dataset.awxControlSettingsOwnerScopeId;
        if (rescue && !edited.has('googleSearchRescueEnabled')) delete rescue.dataset.rescueExplicit;
        baseline = null;
        applyTrace('unavailable', false, false, '개인 설정을 확인하지 못했습니다.');
        gate(freshSession() ? 'error' : 'ready');
        if (save) save.disabled = true;
        doc.dispatchEvent(new win.CustomEvent('awx:rescue-owner-verified', { detail:{ignoreControlDraft:true} }));
        message('server-unavailable','개인 설정을 확인하지 못했습니다 · 저장은 서버 재확인 후 가능합니다.');
      } }
    }
    for (const [key, control] of Object.entries(controls)) { if (!control) continue; control.addEventListener('change', (event) => {
      if (applying || controls.model.dataset.applyingDefault === 'true') return;
      // The session draft records every change; a trusted/explicit pick of an
      // intent key also persists through the owner-scoped CAS PATCH queue.
      edited.add(key); delete pending[key];
      editRevision++;
      if (key === 'executionMode') executionEditRevision++;
      if ((event.isTrusted === true || event.detail?.explicitModelChoice === true) && INTENT_KEYS.has(key))
        queueIntent(key, controlValue(key));
      if (baseline && catalogReady) {
        applyAvailable();
      } else if (!freshSession()) {
        gate('ready');
        pinnedOrMessage('session-preserved','현재 대화 설정 유지');
      }
    }); }
    if (trace) trace.addEventListener('change', async () => {
      if (applying || trace.disabled || trace.dataset.tracePreference !== 'verified' || !traceOwner) return;
      const choice = { owner: traceOwner, value: trace.checked };
      traceChoice = choice;
      traceSaving = true;
      trace.disabled = true;
      try {
        const current = await requestPreferences(win);
        if (traceChoice !== choice || trace.dataset.tracePreference !== 'verified') return;
        if (current.ownerScopeId !== choice.owner) { verifyTraceOwner(current); return; }
        const saved = await savePreferences(win,current,{chatTraceEnabled:choice.value});
        if (traceChoice !== choice || trace.dataset.tracePreference !== 'verified') return;
        traceChoice = null;
        baseline = saved;
        verifyTraceOwner(saved);
        message('trace-saved','답변별 트레이스 표시 설정 저장됨');
      } catch {
        if (traceChoice === choice) {
          applyTrace('unavailable', false, false, '답변 추적 표시 설정을 확인하지 못했습니다.');
          message('trace-save-failed','트레이스 표시 설정 저장 실패 · 서버 설정을 다시 확인해 주세요.');
        }
      } finally {
        traceSaving = false;
        trace.disabled = trace.dataset.tracePreference !== 'verified';
      }
    });
    doc.addEventListener('chat:model-catalog', event => {
      catalogReady = event.detail?.hydrated === true || event.detail?.ready === true;
      gate(requestedState === 'blocked' && !catalogReady ? 'loading' : requestedState);
      if (catalogReady) applyAvailable();
    });
    if (save) save.addEventListener('click', async () => {
      if (!ready || saving || !baseline) return;
      const selection = Object.fromEntries(KEYS.filter(key => controls[key]).map(key => [key, controlValue(key)]));
      const changed = [...edited];
      const ticket = generation, submittedEdit = editRevision;
      const submittedExecutionEdit = executionEditRevision;
      const ownerScopeId = baseline.ownerScopeId;
      const retireExecutionDraft = current => {
        if (submittedExecutionEdit === executionEditRevision && freshSession() && changed.includes('executionMode')
            && selection.executionMode === current.overrides.executionMode) {
          retireSavedExecutionDraft(current.ownerScopeId, selection.executionMode);
        }
      };
      saving = true; save.disabled = true;
      try {
        const current = saveNeedsFreshBaseline ? await readPreferences(win) : baseline;
        if (ticket !== generation) return;
        if (ownerScopeId && current.ownerScopeId !== ownerScopeId) { void begin(); return; }
        const set = Object.fromEntries(changed.filter(key => Object.hasOwn(selection, key) && selection[key] !== preferenceValue(current, key))
          .map(key => [key, selection[key]]));
        if (selection.modelSelectionMode === 'auto') delete set.model;
        if (Object.hasOwn(set, 'model') || Object.hasOwn(set, 'modelSelectionMode')) {
          if (selection.modelSelectionMode !== 'auto' && catalogPinnedUnknown()) { pinnedOrMessage(); return; }
          set.model = selection.modelSelectionMode === 'auto' ? 'llmrouter.auto' : selection.model;
          set.modelSelectionMode = selection.modelSelectionMode;
        }
        if (!Object.keys(set).length) {
          baseline = current;
          saveNeedsFreshBaseline = false;
          syncDefaultChecked(current);
          retireExecutionDraft(current);
          message('server-unchanged','저장할 설정 변경이 없습니다.');
          return;
        }
        const saved = await savePreferences(win,current,set);
        if (ticket !== generation) {
          // A new chat may have read the old default. Refresh its own preferences
          // only after a successful save and before any newer edits.
          if (Object.hasOwn(set, 'executionMode') && freshSession() && !edited.size
              && (!baseline || baseline.ownerScopeId === saved.ownerScopeId)) void begin();
          return;
        }
        saveNeedsFreshBaseline = false;
        baseline = saved;
        syncDefaultChecked(saved);
        retireExecutionDraft(saved);
        if (submittedEdit !== editRevision && KEYS.some(key => controls[key] && controlValue(key) !== selection[key])) {
          message('server-saved-earlier','저장을 누를 때의 선택을 저장했습니다. 이후 변경은 이 대화에만 적용됩니다.');
        } else {
          message('server-saved','개인 기본값 저장됨 · 다음 새 대화부터 적용');
        }
      } catch {
        saveNeedsFreshBaseline = true;
        if (ticket === generation) message('save-failed','저장 실패 · 현재 대화 선택은 유지합니다. 설정 페이지에서 서버 값을 확인하세요.');
      } finally {
        // The new conversation may have loaded its baseline before this save completed.
        if (ticket !== generation) saveNeedsFreshBaseline = true;
        saving = false;
        save.disabled = !ready || !baseline;
      }
    });
    doc.addEventListener('brain-state:session', event => {
      if (event.detail?.sessionId) {
        generation++; pending = {}; intentQueue.clear(); gate('ready'); pinnedOrMessage('session-preserved','현재 대화 설정 유지');
        if (trace || !ownerScope?.dataset.rescueOwnerScopeId) void begin(true);
      }
      else void begin(true);
    });
    doc.addEventListener('awx:settings-retry', () => { void begin(); });
    doc.addEventListener('click', event => {
      if (!ready && event.target?.closest?.('#sendBtn')) { event.preventDefault(); event.stopImmediatePropagation(); }
    }, true);
    doc.addEventListener('keydown', event => {
      if (!ready && event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229 && event.target?.closest?.('textarea')) {
        event.preventDefault(); event.stopImmediatePropagation();
      }
    }, true);
    win.addEventListener('storage', event => {
      if (event.key === CACHE_KEY || event.key === null) {
        void begin();
      }
    });
    win.addEventListener('pagehide', () => {
      generation++;
      applyTrace('checking', false, false, '답변 추적 표시 권한 확인 중');
    });
    // A bfcache restore skips page load: re-verify the server snapshot so the
    // composer, baseline and defaultChecked values reflect the current owner.
    win.addEventListener('pageshow', event => { if (event?.persisted) void begin(); });
    void begin();
  }
  return Object.freeze({ STORAGE_KEY, REMEMBER_KEY, MAX_BYTES, DEFAULTS, KEYS, validModelId,
    validateValues, mergeDefaults, exportSettings, importSettings, readSettings,
    writeSettings, withoutKeys, installBridge, PREFERENCE_KEYS, CACHE_KEY, validatePreferences,
    readPreferences, savePreferences, importPreferences });
});
