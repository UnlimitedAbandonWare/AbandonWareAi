(function (root) {
  'use strict';
  const INVALID = '선택한 대화 자료를 확인할 수 없습니다. 새로 캡처해 주세요.';
  const MAX_BYTES = 16 * 1024 * 1024;
  const id = value => typeof value === 'string' && /^[1-9][0-9]{0,18}$/.test(value);

  function projectContext(data, selected, exportId) {
    if (!data || data.schemaVersion !== 'awx.conversation-context.v1' || !exportId || data.exportId !== exportId ||
        !Array.isArray(selected) || !selected.length || selected.length > 10 || !selected.every(id) ||
        new Set(selected).size !== selected.length || !Array.isArray(data.sessions) ||
        data.sessions.length !== selected.length || !Array.isArray(data.snapshot?.selectedSessionIds) ||
        !['partial', 'empty'].includes(data.snapshot.exportStatus)) throw Error(INVALID);
    const sameIds = values => values.length === selected.length && new Set(values).size === selected.length && values.every(value => selected.includes(value));
    if (!sameIds(data.snapshot.selectedSessionIds) || !sameIds(data.sessions.map(session => session?.sessionId))) throw Error(INVALID);
    let total = 0;
    const sessions = data.sessions.map(session => {
      if (!Array.isArray(session.messages) || typeof session.title !== 'string') throw Error(INVALID);
      const messages = session.messages.map(message => {
        if (!message || !['user', 'assistant'].includes(message.role) || typeof message.content !== 'string' || ++total > 10000) throw Error(INVALID);
        return { role: message.role, content: message.content, createdAt: typeof message.createdAt === 'string' ? message.createdAt : '' };
      });
      const provenance = session.clientSurfaceProvenance;
      const declaredG2 = provenance?.version === 1 && provenance.basis === 'client_declared' &&
        provenance.scope === 'session_contains_tagged_request' && Array.isArray(provenance.labels) &&
        provenance.labels.length === 1 && provenance.labels[0] === 'EVEN_G2';
      return { sessionId: session.sessionId, title: session.title, device: 'unknown', declaredG2: Boolean(declaredG2), messages };
    });
    return { sessions, messageCount: total, exportedAt: typeof data.exportedAt === 'string' ? data.exportedAt : '',
      exportStatus: data.snapshot.exportStatus, latestTurnCoverage: data.snapshot.latestTurnCoverage || 'unknown' };
  }

  function bind() {
    const document = root.document;
    const panel = document.querySelector('[data-conversation-export]');
    if (!panel || !root.ChatConversationExport) return null;
    const records = document.querySelector('[data-dashboard-records]');
    const summary = document.querySelector('[data-dashboard-summary]');
    const empty = document.querySelector('[data-dashboard-empty]');
    const search = document.querySelector('[data-dashboard-search]');
    const surface = document.querySelector('[data-dashboard-surface]');
    const save = document.querySelector('[data-dashboard-save]');
    const clearButton = document.querySelector('[data-dashboard-clear]');
    let controller, revision = 0, displayed = null, retainedBlob = null, filename = '';
    const node = (tag, text, className) => {
      const element = document.createElement(tag);
      if (text !== undefined) element.textContent = text;
      if (className) element.className = className;
      return element;
    };
    function clear(cancel = false) {
      revision++;
      if (cancel && controller) controller.invalidate();
      displayed = null; retainedBlob = null; filename = '';
      records.replaceChildren(); save.disabled = true; search.value = ''; search.disabled = true;
      surface.value = 'all'; surface.disabled = true;
      summary.textContent = '아직 연 대화가 없습니다.';
      empty.textContent = '왼쪽 목록에서 본인 대화를 선택한 뒤 선택 대화 열람을 누르세요.';
      empty.hidden = false;
    }
    function render() {
      records.replaceChildren();
      const query = String(search.value || '').trim().toLocaleLowerCase();
      const sessions = displayed.sessions.filter(session =>
        (surface.value !== 'declared-g2' || session.declaredG2) && (surface.value !== 'unmarked' || !session.declaredG2) &&
        (!query || session.title.toLocaleLowerCase().includes(query) || session.messages.some(message => message.content.toLocaleLowerCase().includes(query))));
      empty.hidden = sessions.length > 0;
      empty.textContent = '열어 둔 대화 중 현재 검색·출처 조건에 맞는 대화가 없습니다.';
      for (const session of sessions) {
        const card = node('article', undefined, 'conversation');
        const header = node('header', undefined, 'conversation-heading');
        header.append(node('span', '기기 미확인', 'device-badge'), node('h2', session.title || '제목 없는 대화'),
          node('p', '대화 ' + session.sessionId + ' · ' + session.messages.length + '개 메시지', 'muted'));
        if (session.declaredG2) header.append(node('p', 'G2 신고 요청 포함 · 이전 메시지나 실제 안경 사용을 증명하지 않습니다.', 'muted'));
        card.append(header);
        if (!session.messages.length) card.append(node('p', '보존된 메시지가 없습니다.', 'empty-message'));
        for (const message of session.messages) {
          const item = node('section', undefined, 'message message-' + message.role);
          item.append(node('p', (message.role === 'user' ? '사용자' : '답변') + (message.createdAt ? ' · ' + message.createdAt : ''), 'message-meta'),
            node('pre', message.content));
          card.append(item);
        }
        records.append(card);
      }
    }
    async function show(blob, name) {
      const generation = revision;
      if (!blob || blob.size > MAX_BYTES || !name.endsWith('.json') || (blob.type && !/^application\/json(?:;|$)/i.test(blob.type))) throw Error(INVALID);
      let data;
      try { data = JSON.parse(await blob.text()); } catch { throw Error(INVALID); }
      if (generation !== revision) throw Error(INVALID);
      const state = controller.getState();
      const projected = projectContext(data, state.sessionIds, state.capture?.exportId);
      displayed = projected; retainedBlob = blob; filename = name;
      search.disabled = false; surface.disabled = false; save.disabled = false;
      const pending = ['in_progress', 'awaiting_assistant'].includes(projected.latestTurnCoverage) ? ' · 진행 중인 답변은 빠질 수 있습니다.' : '';
      summary.textContent = projected.sessions.length + '개 대화 · ' + projected.messageCount + '개 메시지 · 기기 미확인\n' +
        '캡처 ' + (projected.exportedAt || '시간 미상') + ' · 대화 ' + projected.sessions.map(session => session.sessionId).join(', ') +
        '\n' + (projected.exportStatus === 'empty' ? '보존된 메시지가 없는 캡처입니다.' : '보존된 메시지 기준이며 일부 과거 진단은 포함되지 않습니다.') + pending;
      render();
    }
    clear();
    controller = root.ChatConversationExport.bind({ getCurrentSessionId: () => null, document, download: show });
    if (!controller) return null;
    // Selection, recapture and a new view release the previous displayed snapshot.
    panel.addEventListener('change', () => clear());
    panel.querySelector('[data-export-fresh]').addEventListener('click', () => clear());
    panel.querySelectorAll('[data-export-format]').forEach(button => button.addEventListener('click', () => clear()));
    clearButton.addEventListener('click', () => clear(true));
    root.addEventListener('pagehide', () => clear(true));
    search.addEventListener('input', () => { if (displayed) render(); });
    surface.addEventListener('change', () => { if (displayed) render(); });
    save.addEventListener('click', () => {
      if (!retainedBlob) return;
      const url = root.URL.createObjectURL(retainedBlob);
      try {
        const link = node('a'); link.href = url; link.download = filename;
        document.body.append(link); link.click(); link.remove();
      } finally { root.setTimeout(() => root.URL.revokeObjectURL(url), 1000); }
    });
    return { clear: () => clear(true) };
  }
  root.ConversationDashboard = { bind, projectContext };
  if (root.document) {
    if (root.document.readyState === 'loading') root.document.addEventListener('DOMContentLoaded', bind);
    else bind();
  }
})(typeof window === 'undefined' ? globalThis : window);
