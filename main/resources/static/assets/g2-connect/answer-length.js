(function (host) {
  'use strict';
  const endpoint = '/api/public/g2/owner-token/answer-length';
  const get = id => host.document.getElementById('g2-answer-' + id);
  const form = get('form');
  const input = get('max-chars');
  const save = get('save');
  const status = get('status');
  const login = get('login');
  if (!form || !input || !save || !status || !login) return;

  const requestOptions = { credentials: 'same-origin', cache: 'no-store', redirect: 'error' };
  let limits;
  let busy = false;

  function requireLogin() {
    limits = undefined;
    input.disabled = save.disabled = true;
    login.hidden = false;
    status.textContent = '답변 설정을 바꾸려면 관리자 로그인이 필요합니다.';
  }

  function validLength(value, min, max) {
    return Number.isInteger(value) && value >= min && value <= max;
  }

  async function load() {
    try {
      const response = await host.fetch(endpoint, requestOptions);
      if (response.status === 403) return requireLogin();
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (!validLength(data.minChars, 1, 600) || !validLength(data.maxAllowedChars, data.minChars, 600) ||
          !validLength(data.maxChars, data.minChars, data.maxAllowedChars) ||
          !data.csrf || !/^X-[A-Za-z0-9-]+$/i.test(data.csrf.headerName) ||
          typeof data.csrf.value !== 'string' || !data.csrf.value) throw new Error();
      limits = data;
      input.min = String(data.minChars);
      input.max = String(data.maxAllowedChars);
      input.value = String(data.maxChars);
      input.disabled = save.disabled = false;
      status.textContent = '현재 최대 ' + data.maxChars + '자';
    } catch (_) {
      status.textContent = '답변 설정을 불러올 수 없습니다. 페이지를 다시 열어 확인해 주세요.';
    }
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!limits || busy) return;
    const value = Number(input.value);
    if (!/^[0-9]+$/.test(input.value) || !validLength(value, limits.minChars, limits.maxAllowedChars)) {
      status.textContent = limits.minChars + '~' + limits.maxAllowedChars + ' 사이의 정수를 입력해 주세요.';
      return;
    }
    busy = input.disabled = save.disabled = true;
    try {
      const response = await host.fetch(endpoint, { ...requestOptions, method: 'POST',
        headers: { 'Content-Type': 'application/json', [limits.csrf.headerName]: limits.csrf.value },
        body: JSON.stringify({ maxChars: String(value) }) });
      if (response.status === 403) return requireLogin();
      if (!response.ok || (await response.json()).maxChars !== value) throw new Error();
      input.value = String(value);
      status.textContent = '최대 ' + value + '자로 저장했습니다.';
    } catch (_) {
      status.textContent = '저장 결과를 확인할 수 없습니다. 페이지를 다시 열어 확인해 주세요.';
    } finally {
      busy = false;
      input.disabled = save.disabled = !limits;
    }
  });
  load();
})(window);
