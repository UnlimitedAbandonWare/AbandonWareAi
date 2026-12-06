(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ChatDeviceHub = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function mount(env = {}) {
    const doc = env.document || (typeof document !== 'undefined' ? document : null);
    if (!doc || typeof doc.getElementById !== 'function') return null;

    const trigger = doc.getElementById('deviceHubTrigger');
    const menuTrigger = doc.getElementById('deviceHubMenuOpen');
    const dialog = doc.getElementById('deviceHubDialog');
    const statusEl = doc.getElementById('deviceHubStatus');
    if (!dialog) return null;

    const fetchImpl = env.fetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    let catalogChecked = false;
    let lastTrigger = trigger;

    function anyOpenDialog() {
      return typeof doc.querySelector === 'function' ? doc.querySelector('dialog[open]') : null;
    }

    function closeWorkspaceMenu() {
      const menu = menuTrigger && typeof menuTrigger.closest === 'function'
        ? menuTrigger.closest('.workspace-menu')
        : (typeof doc.querySelector === 'function' ? doc.querySelector('.workspace-menu[open]') : null);
      if (menu && menu.open) menu.open = false;
    }

    async function refreshCatalogStatus() {
      if (catalogChecked || !fetchImpl || !statusEl) return;
      catalogChecked = true;
      const controller = typeof AbortController === 'function' ? new AbortController() : null;
      const timer = controller ? setTimeout(() => controller.abort(), 4000) : null;
      try {
        const res = await fetchImpl('/api/public/devices/surfaces', {
          method: 'GET',
          credentials: 'same-origin',
          cache: 'no-store',
          signal: controller ? controller.signal : undefined,
        });
        if (!res || !res.ok) throw new Error('http_status');
        const data = await res.json();
        const count = Number.isFinite(data && data.surfaceCount) ? data.surfaceCount : null;
        statusEl.setAttribute('data-device-hub-state', 'verified');
        statusEl.textContent = count !== null
          ? `서버 기기 어댑터 ${count}종 응답 확인됨 · 링크는 새 탭에서 열려 현재 채팅이 유지됩니다 (실기기 표시는 안경·앱 연결 별도).`
          : '서버 기기 어댑터 응답 확인됨 · 링크는 새 탭에서 열려 현재 채팅이 유지됩니다.';
      } catch (_) {
        statusEl.setAttribute('data-device-hub-state', 'offline-fallback');
        statusEl.textContent = '정적 기기 링크 사용 가능 · 실시간 어댑터 상태는 확인하지 못했습니다 (현재 채팅에는 영향 없음).';
      } finally {
        if (timer) clearTimeout(timer);
      }
    }

    function openHub(sourceEl) {
      const openNow = anyOpenDialog();
      if (dialog.open || (openNow && openNow !== dialog)) return false;
      closeWorkspaceMenu();
      lastTrigger = sourceEl || trigger;
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
      void refreshCatalogStatus();
      return true;
    }

    function closeHub() {
      if (!dialog.open) return false;
      if (typeof dialog.close === 'function') dialog.close();
      else dialog.removeAttribute('open');
      return true;
    }

    if (trigger && typeof trigger.addEventListener === 'function') {
      trigger.addEventListener('click', () => openHub(trigger));
    }
    if (menuTrigger && typeof menuTrigger.addEventListener === 'function') {
      menuTrigger.addEventListener('click', () => openHub(trigger || menuTrigger));
    }
    if (typeof dialog.addEventListener === 'function') {
      dialog.addEventListener('close', () => {
        const target = lastTrigger || trigger;
        if (target && typeof target.focus === 'function') target.focus();
      });
      dialog.addEventListener('click', (event) => {
        if (event && event.target === dialog) closeHub();
      });
    }
    if (typeof doc.addEventListener === 'function') {
      doc.addEventListener('keydown', (event) => {
        if (!event || event.defaultPrevented || !event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
        if (event.code === 'KeyG' || String(event.key || '').toLowerCase() === 'g') {
          const handled = dialog.open ? closeHub() : openHub(trigger);
          if (handled && typeof event.preventDefault === 'function') event.preventDefault();
        }
      });
    }

    return { openHub, closeHub, refreshCatalogStatus, dialog, trigger };
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => mount(), { once: true });
    } else {
      mount();
    }
  }

  return { mount };
});
