(function () {
  'use strict';
  const LIMIT = 20;
  const TIME = new Intl.DateTimeFormat('ko-KR', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'});
  const SEARCH_LABEL = {OFF: '검색 끄기', AUTO: '자동 검색', FORCE_LIGHT: '검색 켜기'};
  const ERROR_LABEL = {
    'luna_not_observed': 'Luna의 완료 응답을 확인하지 못했습니다.',
    'missing_or_incomplete_answer': '완료되지 않은 답변입니다.',
    'preview_session_changed': '대화 연결이 바뀌었습니다. 새 대화를 시작해 주세요.',
    'session-forbidden': '이 대화를 계속할 수 없습니다. 새 대화를 시작해 주세요.',
    'rate-limited': '요청 한도에 도달했습니다.',
    'admission-unavailable': '서버가 바쁩니다.',
    'outcome-unknown': '지금은 답변을 완료하지 못했습니다.'
  };

  function el(id) { return document.getElementById(id); }

  function proof(record) {
    return [record.model, record.provider, (record.durationMs / 1000).toFixed(2) + '초',
      SEARCH_LABEL[record.searchMode], '근거 ' + record.evidenceCount + '건'].join(' · ');
  }

  function isRecord(record) {
    return record?.model === G2BrowserChat.MODEL && record.provider === 'chatgpt_oauth'
      && typeof record.question === 'string' && typeof record.answer === 'string'
      && Number.isFinite(record.completedAt) && Number.isFinite(record.durationMs)
      && Number.isSafeInteger(record.evidenceCount) && Object.hasOwn(SEARCH_LABEL, record.searchMode);
  }

  function historyRow(record) {
    const row = document.createElement('li');
    const details = document.createElement('details');
    const summary = document.createElement('summary');
    const answer = document.createElement('p');
    const status = document.createElement('p');
    summary.textContent = record.question;
    answer.textContent = record.answer;
    status.className = 'g2-proof';
    status.textContent = TIME.format(record.completedAt) + ' · ' + proof(record);
    details.append(summary, answer, status);
    row.append(details);
    return row;
  }

  function mount(store) {
    document.body.dataset.g2Browser = 'true';
    for (const id of ['g2-browser-heading', 'g2-browser-controls', 'g2-latest', 'g2-history']) el(id).hidden = false;
    const input = el('g2-message');
    const submit = el('g2-composer').querySelector('button[type=submit]');
    const search = el('g2-browser-search');
    const latest = el('g2-latest-answer');
    const latestProof = el('g2-latest-proof');
    const history = el('g2-history-entries');
    const oldRecords = store.get('records', []);
    let records = Array.isArray(oldRecords) ? oldRecords.filter(isRecord).slice(0, LIMIT) : [];
    input.maxLength = 2000;

    function showLatest(record) {
      latest.textContent = record?.answer ?? '아직 받은 답변이 없습니다.';
      latestProof.textContent = record ? proof(record) : '';
    }
    history.replaceChildren(...records.map(historyRow));
    if (Array.isArray(store.get('turns', null)) && store.get('turns', []).length) showLatest(records[0]);

    return {
      searchMode: () => search.value,
      update(state) {
        const busy = state.phase === 'LOADING';
        submit.disabled = busy;
        search.disabled = busy;
        el('g2-status').textContent = busy ? '답변 받는 중…' : state.phase === 'RESULT' ? '답변 받음'
          : state.phase === 'ERROR' ? (ERROR_LABEL[state.error?.code] ?? '답변을 받지 못했습니다.') : '질문을 입력하세요.';
      },
      record(question, answer, metadata) {
        const record = {...metadata, question: question.slice(0, 2000), answer: answer.slice(0, 8000), completedAt: Date.now()};
        if (!isRecord(record)) return;
        records = [record, ...records].slice(0, LIMIT);
        store.set('records', records);
        showLatest(record);
        history.prepend(historyRow(record));
        if (history.children.length > LIMIT) history.lastElementChild.remove();
      },
      reset() {
        submit.disabled = false;
        search.disabled = false;
        showLatest(null);
        el('g2-status').textContent = '새 대화를 시작하세요.';
      }
    };
  }

  window.G2Dashboard = {mount};
})();
