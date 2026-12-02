(() => {
  'use strict';

  const button = document.getElementById('check-services');
  const controls = document.getElementById('check-controls');
  const summary = document.getElementById('check-summary');
  const grid = document.getElementById('service-grid');
  const services = [...grid.querySelectorAll('.service-card')].map(card => ({
    entry: card.querySelector('[data-service-entry]'),
    status: card.querySelector('[data-service-status]')
  }));
  const labels = {
    checking: '확인 중',
    online: '웹 화면 응답',
    redirect: '이동 응답',
    login: '로그인 필요',
    restricted: '접근 제한',
    missing: '페이지 없음',
    limited: '요청 제한',
    unexpected: '예상과 다른 응답',
    timeout: '응답 시간 초과',
    error: '응답 확인 실패'
  };

  function classify(response) {
    if (response.type === 'opaqueredirect' || (response.status >= 300 && response.status < 400)) {
      return 'redirect';
    }
    switch (response.status) {
      case 200:
        return /^text\/html(?:\s*;|\s*$)/i.test(response.headers.get('content-type') || '')
          ? 'online' : 'unexpected';
      case 401: return 'login';
      case 403: return 'restricted';
      case 404: return 'missing';
      case 429: return 'limited';
      default: return 'error';
    }
  }

  async function probe(entry) {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 4000);
    try {
      const response = await fetch(entry.href, {
        method: 'GET',
        mode: 'same-origin',
        credentials: 'omit',
        cache: 'no-store',
        redirect: 'manual',
        signal: controller.signal
      });
      if (response.body) void response.body.cancel().catch(() => {});
      return classify(response);
    } catch {
      return controller.signal.aborted ? 'timeout' : 'error';
    } finally {
      window.clearTimeout(timeout);
    }
  }

  function show(status, state) {
    status.dataset.state = state;
    status.textContent = labels[state];
  }

  controls.hidden = false;
  for (const service of services) service.status.hidden = false;
  button.addEventListener('click', async () => {
    button.disabled = true;
    grid.setAttribute('aria-busy', 'true');
    summary.textContent = '서비스 웹 접속을 확인 중입니다.';
    for (const service of services) show(service.status, 'checking');

    const results = await Promise.all(services.map(async ({entry, status}) => {
      const state = await probe(entry);
      show(status, state);
      return state;
    }));
    const reachable = results.filter(state => state === 'online').length;

    grid.removeAttribute('aria-busy');
    button.disabled = false;
    summary.textContent = `웹 화면 응답 ${reachable}개, 확인한 링크 ${results.length}개.`;
  });
})();
