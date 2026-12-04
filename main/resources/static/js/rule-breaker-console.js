(() => {
    'use strict';

    const $ = id => document.getElementById(id);
    const api = `${location.pathname.replace(/\/$/, '')}/api`;
    const chatKey = `rb-console:${document.body.dataset.chatScope}`;
    const runKey = `${chatKey}:last-run`;
    const roles = { positive: '탐색', neutral: '구현', negative: '검증' };
    const states = { queued: '대기 중', running: '실행 중', verifying: '최종 검증 중', accepted: '수락',
        blocked: '정책 차단', failed: '실패', escalated: '추가 검토 필요', error: '실행 오류' };
    const explanations = { queue_full: '실행 대기열이 가득 찼습니다.', queue_wait_timeout: '대기 시간이 초과됐습니다.',
        interrupted: '서비스가 중단되어 이 실행을 마치지 못했습니다.',
        provider_auth_denied: '공급자 인증에 실패했습니다.', provider_rate_limited: '공급자 호출 한도에 도달했습니다.',
        provider_no_replay: '공급자의 인증 또는 호출 한도 확인이 필요합니다.',
        gpu_resource_block: '자원 입장 검사에서 실행이 보류됐습니다.', gpu_probe_unavailable: 'GPU 상태를 읽지 못했습니다.',
        windows_commit_headroom: 'Windows 커밋 여유가 부족하거나 확인되지 않았습니다.',
        physical_ram_headroom: '사용 가능한 시스템 메모리가 부족합니다.', vram_headroom: 'GPU 메모리가 부족합니다.',
        vram_with_competing_11434: '다른 모델이 GPU 메모리를 사용 중입니다.',
        model_weight_unavailable: '모델 메모리 요구량을 확인하지 못했습니다.',
        model_residency_probe_unavailable: 'GPU에 로드된 모델 상태를 확인하지 못했습니다.',
        competing_11434_probe_unavailable: '공유 Ollama의 GPU 사용 상태를 확인하지 못했습니다.',
        json_format_error: '검토 또는 구현 응답 형식이 올바르지 않습니다.', test_failure: '외부 테스트 통과를 확인하지 못했습니다.',
        final_verify_unavailable: 'SOL 최종 검증 응답을 확인하지 못했습니다.',
        final_verify_sol_not_performed: 'SOL 6.2 최종 검증이 성립하지 않았습니다.',
        final_verify_critical: 'SOL 최종 검증에서 수락을 막는 위험을 확인했습니다.',
        upstream_unavailable: '로컬 서비스가 응답하지 않습니다.', model_busy: '다른 모델 요청이 실행 중입니다.',
        model_stream_interrupted: '모델 연결이 끊겼습니다.', model_generation_failed: '모델 응답 생성에 실패했습니다.' };
    const retryable = new Set(['queue_full', 'queue_wait_timeout', 'interrupted']);
    const resourceRetryable = new Set(['gpu_probe_unavailable', 'windows_commit_headroom', 'physical_ram_headroom',
        'vram_headroom', 'vram_with_competing_11434', 'model_residency_probe_unavailable', 'competing_11434_probe_unavailable']);
    let readiness = { models: [], ready: false };
    let mode = 'run';
    let busy = false;
    let watchedId = '';
    let runStream;
    let lastSubmission;
    let chatHistory = [];

    function write(id, value) { $(id).textContent = value; }

    function request(path, body) {
        const options = { credentials: 'same-origin', cache: 'no-store', redirect: 'error' };
        if (body !== undefined) {
            const csrf = document.querySelector('meta[name="_csrf"]').content;
            const header = document.querySelector('meta[name="_csrf_header"]').content;
            Object.assign(options, { method: 'POST', headers: { [header]: csrf, 'Content-Type': 'application/json' },
                body: JSON.stringify(body) });
        }
        return fetch(`${api}${path}`, options).then(res => {
            if (!res.ok) throw new Error(({ 401: '로그인이 만료되었거나 공급자 인증에 실패했습니다.',
                403: '이 실행을 요청할 권한을 확인할 수 없습니다.', 404: '실행 기록을 찾을 수 없습니다.',
                429: explanations.provider_rate_limited, 503: '서비스가 준비되지 않았습니다.' })[res.status]
                || `요청에 실패했습니다 (${res.status}).`);
            return res;
        });
    }

    function syncControls() {
        $('submit').disabled = busy || !(mode === 'run' ? readiness.ready : $('model').value);
        $('retry').disabled = busy || !readiness.ready;
    }

    async function status() {
        try {
            readiness = await (await request('/status')).json();
            write('engine-state', readiness.ready ? 'Rule Breaker 준비됨' : 'Rule Breaker 대기 중');
            $('refresh-status').classList.toggle('ready', readiness.ready);
            for (const role of Object.keys(roles)) write(`${role}-model`, readiness.branches?.[role] || '확인 불가');
            const model = $('model');
            const selected = model.value;
            model.replaceChildren(...readiness.models.map(name => new Option(name, name)));
            if (readiness.models.includes(selected)) model.value = selected;
            $('execution').querySelector('[value="live"]').disabled = !readiness.live;
            if (!readiness.live) $('execution').value = 'dry';
        } catch (error) {
            readiness = { ready: false, models: [] };
            $('model').replaceChildren();
            $('refresh-status').classList.remove('ready');
            write('engine-state', '연결 확인 실패');
            write('feedback', error.message);
        }
        syncControls();
    }

    function switchMode(next) {
        mode = next;
        const isRun = mode === 'run';
        $('run-mode').setAttribute('aria-pressed', isRun);
        $('chat-mode').setAttribute('aria-pressed', !isRun);
        $('run-settings').hidden = !isRun;
        $('chat-settings').hidden = isRun;
        $('run-view').hidden = !isRun || !watchedId;
        $('chat-view').hidden = isRun || !$('chat-view').childElementCount;
        write('goal-label', isRun ? '작업 지시' : '메시지');
        $('goal').placeholder = isRun ? '해결할 문제와 기대하는 결과를 적어 주세요.' : '선택한 로컬 모델에 메시지를 보냅니다.';
        write('submit', isRun ? '실행' : '보내기');
        syncControls();
    }

    async function refreshHistory() {
        const ids = await (await request('/runs')).json();
        $('empty-history').hidden = ids.length > 0;
        const rows = ids.map(id => {
            const row = document.createElement('li');
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = id;
            if (watchedId === id) button.setAttribute('aria-current', 'true');
            button.addEventListener('click', () => { switchMode('run'); watch(id); });
            row.append(button);
            return row;
        });
        $('history').replaceChildren(...rows);
        return ids;
    }

    function renderRun(run) {
        const description = states[run.status] || run.status;
        write('run-status', description);
        $('run-status').dataset.state = run.status;
        $('run-status').dataset.finished = run.finished;
        const rows = run.iterations.map(iteration => {
            const row = document.createElement('li');
            const title = document.createElement('strong');
            title.textContent = `반복 ${iteration.number}${iteration.decision ? ` · ${iteration.decision}` : ''}`;
            row.append(title);
            for (const branch of iteration.branches) {
                const label = document.createElement('span');
                label.className = 'branch-result';
                const outcome = !branch.ok ? '오류' : branch.parsed ? '완료' : '형식 오류';
                label.textContent = `${roles[branch.role]} · ${branch.model || branch.provider} · ${outcome}`;
                if (branch.reason) label.textContent += ` · ${explanations[branch.reason] || branch.reason}`;
                row.append(label);
            }
            for (const check of iteration.evidence) {
                const label = document.createElement('span');
                label.className = 'check-result';
                const kind = { test: '외부 테스트', static: '파일·정적 검사' }[check.kind] || check.kind;
                label.textContent = `${kind} · ${check.ok ? '통과' : '실패'}${check.exitCode == null ? '' : ` (${check.exitCode})`}`;
                row.append(label);
                if (check.appliedPaths?.length) {
                    const files = document.createElement('code');
                    files.className = 'check-result';
                    files.textContent = `샌드박스에 적용 · ${check.appliedPaths.join(', ')}`;
                    row.append(files);
                }
            }
            return row;
        });
        $('progress').replaceChildren(...rows);
        const final = run.finalVerification;
        const finalState = run.solVerified === true ? '검증 완료' : run.solVerified === 'local_fallback_only'
            ? '로컬 검토만 완료' : final || run.solVerified === false ? '검증 실패' : '실행되지 않음';
        write('final-verification', `SOL 최종 검증 · ${finalState}${final ? ` · ${final.model || final.provider}` : ''}`);
        $('final-verification').hidden = !run.finished && !final;
        write('answer', run.answer);
        $('answer').hidden = !run.answer;
        if (run.finished) {
            runStream?.close();
            $('reconnect').hidden = true;
            const lastBranches = run.iterations.at(-1)?.branches || [];
            const canRetry = retryable.has(run.problem) || (run.problem === 'gpu_resource_block' &&
                lastBranches.some(branch => resourceRetryable.has(branch.reason)) &&
                !lastBranches.some(branch => branch.reason === 'provider_no_replay'));
            const retryHere = canRetry && lastSubmission?.id === run.runId;
            $('retry').hidden = !retryHere;
            const reason = explanations[run.problem] || run.problem;
            write('feedback', retryHere ? `${reason} 원인이 해소되면 새 실행으로 다시 시도할 수 있습니다.` : reason);
        }
    }

    function watch(id) {
        runStream?.close();
        watchedId = id;
        try { sessionStorage.setItem(runKey, id); } catch { /* optional storage */ }
        $('run-view').hidden = mode !== 'run';
        $('retry').hidden = true;
        $('reconnect').hidden = true;
        $('answer').hidden = true;
        $('final-verification').hidden = true;
        $('progress').replaceChildren();
        write('run-id', id);
        write('run-status', '상태 확인 중');
        delete $('run-status').dataset.finished;
        for (const button of $('history').querySelectorAll('button')) {
            if (button.textContent === id) button.setAttribute('aria-current', 'true');
            else button.removeAttribute('aria-current');
        }
        const stream = new EventSource(`${api}/runs/${encodeURIComponent(id)}/events`);
        runStream = stream;
        stream.onopen = () => {
            if (runStream === stream && explanations.upstream_unavailable === $('feedback').textContent) {
                write('feedback', '');
            }
        };
        stream.addEventListener('run', event => { if (runStream === stream) renderRun(JSON.parse(event.data)); });
        stream.addEventListener('problem', event => {
            stream.close();
            const reason = JSON.parse(event.data);
            $('reconnect').hidden = ['provider_auth_denied', 'provider_rate_limited'].includes(reason);
            write('feedback', explanations[reason] || reason);
        });
        stream.onerror = () => {
            if (runStream !== stream) return;
            if (stream.readyState === EventSource.CLOSED) $('reconnect').hidden = false;
        };
    }

    async function startRun(payload) {
        const run = await (await request('/runs', payload)).json();
        lastSubmission = { id: run.runId, payload };
        watch(run.runId);
        await refreshHistory();
    }

    function appendMessage(role, content, model = '') {
        const row = document.createElement('article');
        row.className = `message ${role}`;
        const label = document.createElement('strong');
        label.textContent = role === 'user' ? '나' : model;
        const text = document.createElement('p');
        text.textContent = content;
        row.append(label, text);
        $('chat-view').append(row);
        $('chat-view').hidden = mode !== 'chat';
        return { label, text };
    }

    async function readChatEvents(response, onEvent) {
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = '';
        try {
            for (;;) {
                const chunk = await reader.read();
                if (chunk.done) return;
                buffer += chunk.value;
                let end;
                while ((end = buffer.indexOf('\n\n')) !== -1) {
                    const frame = buffer.slice(0, end).split('\n');
                    buffer = buffer.slice(end + 2);
                    if (frame[0]?.startsWith('event: ') && frame[1]?.startsWith('data: ')) {
                        onEvent(frame[0].slice(7), JSON.parse(frame[1].slice(6)));
                    }
                }
            }
        } finally {
            await reader.cancel().catch(() => {});
        }
    }

    async function sendChat(goal) {
        let messages = [...chatHistory.slice(-10).map(({ role, content }) => ({ role, content })), { role: 'user', content: goal }];
        while (messages.length > 1 && messages.reduce((sum, item) => sum + item.content.length, 0) > 16_000) {
            messages = messages.slice(2);
        }
        const model = $('model').value;
        appendMessage('user', goal);
        const answer = appendMessage('assistant', '', model);
        let actualModel;
        await readChatEvents(await request('/chat', { model, messages }), (event, data) => {
            if (event === 'delta') answer.text.append(document.createTextNode(data));
            if (event === 'done') actualModel = data;
            if (event === 'problem') throw new Error(explanations[data] || data);
        });
        if (!actualModel || !answer.text.textContent.trim()) throw new Error('완료된 모델 응답을 받지 못했습니다.');
        answer.label.textContent = actualModel;
        answer.text.dataset.complete = 'true';
        chatHistory.push({ role: 'user', content: goal }, { role: 'assistant', content: answer.text.textContent, model: actualModel });
        chatHistory = chatHistory.slice(-24);
        try { sessionStorage.setItem(chatKey, JSON.stringify(chatHistory)); } catch { /* current tab remains usable */ }
    }

    async function action(fn) {
        if (busy) return;
        busy = true;
        syncControls();
        write('feedback', '요청 중…');
        try {
            await fn();
            if ($('feedback').textContent === '요청 중…') write('feedback', '');
        } catch (error) {
            write('feedback', error.message);
        } finally {
            busy = false;
            syncControls();
        }
    }

    $('composer').addEventListener('submit', event => {
        event.preventDefault();
        const draft = $('goal').value;
        const goal = draft.trim();
        if (!goal) return;
        if (mode === 'chat') {
            action(async () => {
                await sendChat(goal);
                if (mode === 'chat' && $('goal').value === draft) $('goal').value = '';
            });
        } else {
            action(() => startRun({ goal, context: $('context').value, mode: $('execution').value,
                iterations: Number($('iterations').value), verification: $('verification').value }));
        }
    });
    $('run-mode').addEventListener('click', () => switchMode('run'));
    $('chat-mode').addEventListener('click', () => switchMode('chat'));
    $('refresh-status').addEventListener('click', status);
    $('reconnect').addEventListener('click', () => watch(watchedId));
    $('retry').addEventListener('click', () => action(() => startRun(lastSubmission.payload)));
    $('clear-chat').addEventListener('click', () => {
        if (busy) return;
        chatHistory = [];
        try { sessionStorage.removeItem(chatKey); } catch { /* optional storage */ }
        $('chat-view').replaceChildren();
        $('chat-view').hidden = true;
    });
    try {
        chatHistory = JSON.parse(sessionStorage.getItem(chatKey) || '[]');
        for (const entry of chatHistory) appendMessage(entry.role, entry.content, entry.model);
    } catch { chatHistory = []; }
    status();
    refreshHistory().then(ids => {
        let previous;
        try { previous = sessionStorage.getItem(runKey); } catch { /* optional storage */ }
        if (!watchedId && ids.includes(previous)) watch(previous);
    }).catch(error => write('feedback', error.message));
})();
