(function (host) {
  'use strict';
  var doc = host.document, mounted = false;
  function get(id) { return doc.getElementById(id); }
  async function copyText(value) {
    if (!host.navigator.clipboard || typeof host.navigator.clipboard.writeText !== 'function') throw new Error('COPY_UNAVAILABLE');
    await host.navigator.clipboard.writeText(value);
  }
  function mountQuestionRuntime(template) {
    if (!template || !template.content) return;
    // Create an active module only for the explicitly enabled optional page mode.
    var original = template.content.querySelector('script[type="module"]');
    if (!original) return;
    var script = doc.createElement('script');
    script.type = 'module';
    script.crossOrigin = 'anonymous';
    script.src = original.getAttribute('src');
    doc.head.appendChild(script);
  }
  function mountEvenAgent(launchUrl) {
    var prepare = get('even-agent-prepare');
    if (!prepare) return;
    var name = get('even-agent-name'), endpoint = get('even-agent-url');
    var copyName = get('even-agent-copy-name'), copyUrl = get('even-agent-copy-url');
    var status = get('even-agent-status'), copyStatus = get('even-agent-copy-status');
    var pending = null, pageClosed = false;
    function publish(phase, message) {
      status.setAttribute('data-phase', phase);
      status.textContent = message;
    }
    prepare.disabled = false;
    copyName.disabled = true;
    copyUrl.disabled = true;
    prepare.addEventListener('click', async function () {
      if (prepare.disabled || pageClosed) return;
      var request = { controller: null };
      pending = request;
      prepare.disabled = true;
      prepare.setAttribute('aria-busy', 'true');
      copyName.disabled = true;
      copyUrl.disabled = true;
      endpoint.hidden = true;
      endpoint.textContent = '';
      copyStatus.textContent = '';
      publish('PREPARING', '연결 준비 정보를 확인하고 있습니다…');
      try {
        if (typeof host.AbortController === 'function') request.controller = new host.AbortController();
        var response = await host.fetch('/api/public/g2/even-agent-connection', {
          method: 'GET', mode: 'same-origin', credentials: 'omit', redirect: 'error',
          headers: { Accept: 'application/json' },
          signal: request.controller ? request.controller.signal : undefined
        });
        if (pending !== request) return;
        if (!response.ok) throw new Error('PREPARE_FAILED');
        var data = await response.json();
        if (pending !== request) return;
        if (!data || data.schemaVersion !== 'awx.g2.even-agent-connection.v1' ||
            (data.endpointPath !== '/v1/chat/completions' && data.endpointPath !== '/api/chat/sync') ||
            data.settingsPath !== '/assets/g2-agent/index.html' ||
            data.suggestedName !== 'AbandonWare AI') throw new Error('INVALID_CONNECTION_METADATA');
        if (!name.value) name.value = data.suggestedName;
        endpoint.textContent = new host.URL(data.endpointPath, launchUrl).href;
        endpoint.hidden = false;
        copyName.disabled = false;
        copyUrl.disabled = false;
        publish('READY', '후보 URL이 준비되었습니다. Even 앱에서 연결 결과를 확인해 주세요.');
      } catch (_) {
        if (pending === request) publish('PREPARE_FAILED', '연결 준비 정보를 가져오지 못했습니다. 다시 확인해 주세요.');
      } finally {
        if (pending === request) {
          pending = null;
          prepare.disabled = false;
          prepare.setAttribute('aria-busy', 'false');
        }
      }
    });
    host.addEventListener('pagehide', function () {
      pageClosed = true;
      if (!pending) return;
      var request = pending;
      pending = null;
      prepare.disabled = false;
      prepare.setAttribute('aria-busy', 'false');
      publish('IDLE', '연결 준비를 다시 눌러 후보 URL을 확인해 주세요.');
      if (request.controller) request.controller.abort();
    });
    host.addEventListener('pageshow', function () { pageClosed = false; });
    copyName.addEventListener('click', function () {
      if (!copyName.disabled) return copyValue(name.value.trim(), '에이전트 이름을 복사했습니다.');
    });
    copyUrl.addEventListener('click', function () {
      if (!copyUrl.disabled) return copyValue(endpoint.textContent, '후보 URL을 복사했습니다.');
    });
    async function copyValue(value, message) {
      if (!value) {
        copyStatus.textContent = '복사할 에이전트 이름을 입력해 주세요.';
        return;
      }
      try {
        await copyText(value);
        copyStatus.textContent = message;
      } catch (_) {
        copyStatus.textContent = '복사하지 못했습니다. 화면의 값을 직접 선택해 주세요.';
      }
    }
  }
  function mount() {
    if (mounted) return;
    mounted = true;
    var api = host.G2Connect;
    if (!api) return;
    var qr = get('launch-qr'), qrStatus = get('qr-status'), checkButton = get('auth-check');
    var account = get('auth-status'), dialog = get('qr-dialog'), opener = get('qr-enlarge');
    var closeButton = get('qr-dialog-close'), returnFocus = null, pageClosed = false;
    var url = api.createPublicLaunchUrl();
    mountEvenAgent(url);
    var runtime = get('g2-question-runtime');
    // Pages predating the optional-runtime template retain their existing tools.
    var questionMode = !runtime || !runtime.content || doc.body.getAttribute('data-g2-question-home') === 'true';
    get('g2-question-panel').hidden = !questionMode;
    get('start').hidden = !questionMode;
    var launchNote = get('g2-public-launch-note');
    if (launchNote) launchNote.hidden = !questionMode;
    if (!questionMode) return;
    mountQuestionRuntime(runtime);
    var publicLink = get('public-url');
    publicLink.textContent = url; publicLink.setAttribute('href', url);
    get('answer-status').textContent = '개인 답변은 아직 연결하지 않았습니다.';
    get('device-status').textContent = '안경 화면 표시는 아직 확인하지 않았습니다.';
    var result = api.renderPublicQr(qr, host.G2AuthQr, { scale: 6 });
    qrStatus.textContent = result.ok ? '공개 실행 QR이 준비되었습니다. 로그인 없이 사용할 수 있습니다.' : 'QR을 표시하지 못했습니다. 공개 주소를 복사해 사용해 주세요.';
    opener.disabled = !result.ok;
    var labels = {
      UNCHECKED: '아직 계정 상태를 확인하지 않았습니다.',
      LOCAL_PREVIEW: '로컬 미리보기입니다. 계정 확인은 공개 홈페이지에서 사용할 수 있습니다.',
      STATUS_READ: '서버 계정 상태를 확인했습니다. 개인 답변 연결은 별도로 필요합니다.',
      LOGIN_REQUIRED: '서버 로그인이 필요합니다. 로그인 페이지에서 진행해 주세요.',
      PERMISSION_REQUIRED: '현재 계정의 연결 권한을 확인해 주세요.',
      RATE_LIMITED: '확인 요청이 많습니다. 잠시 후 다시 눌러 주세요.',
      CHECK_FAILED: '계정 상태를 확인하지 못했습니다. 잠시 후 다시 눌러 주세요.',
      CONNECTION_UNAVAILABLE: '계정 연결을 준비해야 합니다. 로그인 페이지에서 확인해 주세요.',
      CONNECTION_REQUIRED: '계정 연결이 필요합니다. 로그인 페이지에서 확인해 주세요.',
      DISPOSED: '계정 상태 확인을 마쳤습니다.'
    };
    function update(value) {
      if (pageClosed || doc.hidden) return;
      checkButton.disabled = value.busy;
      checkButton.setAttribute('aria-busy', value.busy ? 'true' : 'false');
      account.textContent = value.busy ? '계정 상태를 확인하고 있습니다…' : (labels[value.phase] || labels.CHECK_FAILED);
      account.setAttribute('data-phase', value.phase);
    }
    function newChecker() {
      return api.createAuthChecker({ actualOrigin: host.location.origin,
        fetchImpl: function (input, options) { return host.fetch(input, options); },
        AbortController: host.AbortController, onChange: update });
    }
    var checker = newChecker();
    update(checker.state());
    checkButton.addEventListener('click', function () { return checker.check(); });
    get('copy-link').addEventListener('click', async function () {
      var status = get('copy-status');
      try {
        await copyText(url);
        if (!pageClosed) status.textContent = '공개 실행 주소를 복사했습니다.';
      } catch (_) {
        if (!pageClosed) status.textContent = '복사하지 못했습니다. 아래 공개 주소를 직접 선택해 주세요.';
      }
    });
    function restoreFocus() {
      if (returnFocus && typeof returnFocus.focus === 'function') returnFocus.focus();
      returnFocus = null;
    }
    function closeDialog() {
      if (typeof dialog.close === 'function') dialog.close();
      else { dialog.removeAttribute('open'); dialog.hidden = true; }
      restoreFocus();
    }
    opener.addEventListener('click', function () {
      var enlarged = api.renderPublicQr(get('enlarged-qr'), host.G2AuthQr, { scale: 12 });
      if (!enlarged.ok) { qrStatus.textContent = '크게 보기를 열지 못했습니다. 기본 QR이나 공개 주소를 사용해 주세요.'; return; }
      returnFocus = doc.activeElement || opener;
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else { dialog.hidden = false; dialog.setAttribute('open', ''); }
      closeButton.focus();
    });
    closeButton.addEventListener('click', closeDialog);
    dialog.addEventListener('cancel', function (event) { event.preventDefault(); closeDialog(); });
    dialog.addEventListener('close', restoreFocus);
    dialog.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') { event.preventDefault(); closeDialog(); }
      else if (event.key === 'Tab') { event.preventDefault(); closeButton.focus(); }
    });
    dialog.addEventListener('click', function (event) { if (event.target === dialog) closeDialog(); });
    doc.addEventListener('visibilitychange', function () {
      if (doc.hidden) checker.dispose();
      else if (!pageClosed) { checker = newChecker(); update(checker.state()); }
    });
    host.addEventListener('pagehide', function () { pageClosed = true; checker.dispose(); });
    host.addEventListener('pageshow', function () {
      if (!pageClosed) return;
      pageClosed = false;
      checker = newChecker();
      update(checker.state());
    });
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', mount, { once: true });
  else mount();
})(window);
