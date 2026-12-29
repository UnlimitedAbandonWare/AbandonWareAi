(function (root) {
  'use strict';

  const API_BASE = '/api/chat/sessions';

  function normalizeSessionId(raw) {
    const value = String(raw ?? '').trim();
    return /^[1-9][0-9]{0,18}$/.test(value) ? value : null;
  }

  function formatBytes(bytes) {
    const n = Number(bytes);
    if (!Number.isFinite(n) || n <= 0) return '';
    if (n < 1024) return `${n} B`;
    return `${(n / 1024).toFixed(1)} KiB`;
  }

  function buildReuseSnippet(item) {
    const id = String(item?.artifactId || '').slice(0, 48);
    const kind = String(item?.kind || 'artifact').slice(0, 32);
    const purpose = String(item?.purpose || item?.family || 'session-artifact').slice(0, 64);
    const summary = String(item?.reuseSummary || '').trim().slice(0, 240);
    return summary
      ? `[아티팩트 참조 ${kind}:${id} (${purpose})] ${summary}`
      : `[아티팩트 참조 ${kind}:${id} (${purpose})] 이전 실행 산출물을 기준으로 이어서 분석해 주세요.`;
  }

  function bind({
    getCurrentSessionId,
    getComposerInput = () => root.document?.getElementById('messageInput') || null,
    document = root.document,
    fetch = typeof root.fetch === 'function' ? root.fetch.bind(root) : null
  } = {}) {
    if (!document || typeof getCurrentSessionId !== 'function' || typeof fetch !== 'function') {
      return null;
    }
    const panel = document.querySelector('[data-session-artifacts]');
    if (!panel) return null;

    const listNode = panel.querySelector('[data-session-artifacts-list]');
    const statusNode = panel.querySelector('[data-session-artifacts-status]');
    const refreshBtn = panel.querySelector('[data-session-artifacts-refresh]');
    if (!listNode || !statusNode) return null;

    let busy = false;
    let generation = 0;
    let refreshPending = false;
    let activeSession = '';

    function setStatus(text) {
      statusNode.textContent = String(text || '');
    }

    function clearList() {
      if (typeof listNode.replaceChildren === 'function') {
        listNode.replaceChildren();
      } else {
        listNode.textContent = '';
      }
    }

    function insertIntoComposer(item) {
      const input = getComposerInput();
      if (!input || input.disabled) {
        setStatus('질문 입력창이 비활성 상태여서 아티팩트를 삽입할 수 없습니다.');
        return false;
      }
      const snippet = buildReuseSnippet(item);
      const existing = String(input.value || '').trim();
      input.value = existing ? `${existing}\n${snippet}` : snippet;
      if (typeof input.dispatchEvent === 'function' && typeof root.Event === 'function') {
        try {
          input.dispatchEvent(new root.Event('input', { bubbles: true }));
        } catch {
          // Safe fallback for synthetic DOM hosts.
        }
      }
      const dialog = panel.closest?.('dialog');
      if (dialog?.open) dialog.close();
      if (typeof input.focus === 'function') {
        input.focus();
      }
      setStatus(`아티팩트(${item.artifactId}) 참조를 질문 입력창에 추가했습니다.`);
      return true;
    }

    function renderItems(items) {
      clearList();
      for (const item of items) {
        const card = document.createElement('div');
        card.className = 'session-artifact-row';
        card.setAttribute('data-artifact-id', String(item.artifactId || ''));
        card.setAttribute('data-artifact-kind', String(item.kind || ''));

        const title = document.createElement('strong');
        const sizeLabel = formatBytes(item.sizeBytes);
        const metaParts = [
          item.purpose || item.family || '산출물',
          item.status || 'COMPLETED',
          item.sourceVersion ? `v:${item.sourceVersion}` : '',
          sizeLabel
        ].filter(Boolean);
        title.textContent = `${item.artifactId} · ${metaParts.join(' · ')}`;
        card.appendChild(title);

        if (item.reuseSummary) {
          const desc = document.createElement('p');
          desc.className = 'session-artifact-summary';
          desc.textContent = String(item.reuseSummary);
          card.appendChild(desc);
        }

        const actions = document.createElement('div');
        actions.className = 'session-artifact-actions';

        const reuseBtn = document.createElement('button');
        reuseBtn.type = 'button';
        reuseBtn.setAttribute('data-artifact-reuse', String(item.artifactId || ''));
        reuseBtn.textContent = '질문창에 재사용';
        reuseBtn.addEventListener('click', () => insertIntoComposer(item));
        actions.appendChild(reuseBtn);

        if (typeof item.viewUrl === 'string' && item.viewUrl.startsWith('/api/chat/sessions/')) {
          const viewLink = document.createElement('a');
          viewLink.setAttribute('href', item.viewUrl);
          viewLink.setAttribute('target', '_blank');
          viewLink.setAttribute('rel', 'noopener noreferrer');
          viewLink.textContent = '열람';
          actions.appendChild(viewLink);
        }

        if (typeof item.exportUrl === 'string' && item.exportUrl.startsWith('/api/chat/sessions/')) {
          const exportLink = document.createElement('a');
          exportLink.setAttribute('href', item.exportUrl);
          exportLink.setAttribute('download', '');
          exportLink.textContent = '내보내기';
          actions.appendChild(exportLink);
        }

        card.appendChild(actions);
        listNode.appendChild(card);
      }
    }

    async function load() {
      const sid = normalizeSessionId(getCurrentSessionId());
      if (sid !== activeSession) {
        generation++;
        busy = false;
        refreshPending = false;
        activeSession = sid;
        clearList();
        if (refreshBtn) refreshBtn.disabled = false;
      }
      if (!sid) {
        clearList();
        setStatus('진행 중이거나 저장된 대화를 선택하면 아티팩트 목록을 불러옵니다.');
        return [];
      }
      if (busy) return [];
      busy = true;
      const myGen = ++generation;
      if (refreshBtn) refreshBtn.disabled = true;
      setStatus('대화 아티팩트를 확인하는 중입니다…');
      try {
        const res = await fetch(`${API_BASE}/${encodeURIComponent(sid)}/artifacts?limit=25`, {
          credentials: 'same-origin',
          cache: 'no-store'
        });
        if (myGen !== generation || sid !== normalizeSessionId(getCurrentSessionId())) return [];
        if (!res.ok) {
          clearList();
          const msg = res.status === 403
            ? '본인 대화 소유권이 확인된 세션에서만 아티팩트를 열람할 수 있습니다.'
            : res.status === 404
              ? '선택한 대화를 찾을 수 없습니다.'
              : '아티팩트 목록을 불러오지 못했습니다.';
          setStatus(msg);
          return [];
        }
        const payload = await res.json();
        if (myGen !== generation || sid !== normalizeSessionId(getCurrentSessionId())) return [];
        if (payload?.sessionId != null && String(payload.sessionId) !== sid) {
          clearList();
          setStatus('선택한 대화의 아티팩트를 확인할 수 없습니다.');
          return [];
        }
        const items = Array.isArray(payload?.items) ? payload.items : [];
        if (items.length === 0) {
          clearList();
          setStatus('이 대화에 저장된 도구 산출물이나 실행 트레이스 번들이 아직 없습니다.');
          return [];
        }
        renderItems(items);
        setStatus(`총 ${items.length}개의 대화 아티팩트를 발견했습니다. 열람·재사용·내보내기가 가능합니다.`);
        return items;
      } catch {
        if (myGen === generation) {
          clearList();
          setStatus('네트워크 오류로 아티팩트 목록을 확인하지 못했습니다.');
        }
        return [];
      } finally {
        if (myGen === generation) {
          busy = false;
          if (refreshBtn) refreshBtn.disabled = false;
          if (refreshPending && panel.open) {
            refreshPending = false;
            void load();
          }
        }
      }
    }

    document.addEventListener?.('brain-state:session', () => {
      generation++;
      busy = false;
      refreshPending = false;
      clearList();
      setStatus('');
      if (refreshBtn) refreshBtn.disabled = false;
      if (panel.open) void load();
    });
    document.addEventListener?.('brain-state:answer', () => {
      if (!panel.open) return;
      if (busy) refreshPending = true;
      else void load();
    });
    panel.addEventListener('toggle', () => {
      if (panel.open) {
        void load();
      }
    });
    if (refreshBtn) {
      refreshBtn.addEventListener('click', () => {
        void load();
      });
    }

    return { load, buildReuseSnippet, insertIntoComposer };
  }

  const api = { bind, buildReuseSnippet, normalizeSessionId, formatBytes };
  root.ChatSessionArtifacts = api;
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : window);
