// Local Chromium + bundled DOMPurify. NODE_PATH points to an existing Playwright.
const assert = require('node:assert/strict');
const path = require('node:path');
let chromium;
try { ({ chromium } = require('playwright')); }
catch { ({ chromium } = require('../var/input-verify/node_modules/playwright-core')); }

async function main() {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_PATH || undefined });
  const results = [];
  let network = 0;
  try {
    const page = await browser.newPage();
    await page.route('**/*', route => { network++; return route.abort(); });
    const fixtureUrl = 'http://trace.fixture.local/';
    await page.route(fixtureUrl, route => route.fulfill({ contentType: 'text/html',
      body: '<div data-admin-diagnostics></div><input data-chat-trace-toggle type="checkbox" checked><main><div id="answer"></div></main>' }));
    await page.goto(fixtureUrl);
    await page.addScriptTag({ path: path.resolve('main/resources/static/js/vendor/chat/dompurify-3.4.15.min.js') });
    await page.addScriptTag({ path: path.resolve('main/resources/static/js/chat-trace-ui.js') });
    await page.addStyleTag({ path: path.resolve('main/resources/static/css/chat-trace.css') });
    const render = html => page.evaluate(html => {
      window.AwxChatTraceUi.upsert(document.querySelector('#answer'), { html });
      const body = document.querySelector('.awx-trace-body');
      return {
        text: body.textContent,
        length: body.innerHTML.length,
        dataRows: [...body.querySelectorAll('table.trace-data')].map(t =>
          [...t.querySelectorAll('tr')].filter(r => r.closest('table') === t && r.querySelector('td')).length),
        headers: body.querySelectorAll('table.trace-data thead').length,
        notices: [...body.querySelectorAll('.trace-row-limit')].map(n => n.textContent),
        unsafe: body.querySelectorAll('script,style,img,svg,iframe,[onclick],[onerror],[href],[src],[id],[name]').length,
        slots: document.querySelectorAll('.awx-trace-panel').length,
        aria: document.querySelector('.awx-trace-panel').getAttribute('aria-live')
      };
    }, html);
    const table = (count, padding = '') => '<table class="trace-data"><thead><tr><th>#</th></tr></thead><tbody>' +
      Array.from({ length: count }, (_, i) => '<tr><td>한글😀 ' + i + padding + '</td></tr>').join('') + '</tbody></table>';
    const fixture = inner => '<details class="search-trace"><summary>trace</summary><table class="trace-kv">' +
      '<tr><th>events</th><td>' + inner + '</td></tr>' +
      '<tr class="trace-kv-group"><th colspan="2">TERMINAL_GROUP</th></tr><tr><th>failure</th><td>FINAL_OK</td></tr>' +
      '</table></details>';
    async function check(name, action) {
      try { await action(); results.push({ name, status: 'PASS' }); }
      catch (e) { results.push({ name, status: 'FAIL', reason: String(e.message).slice(0, 200) }); }
    }
    await check('live_high_opens_once_with_sanitized_accents', async () => {
      const html = '<details class="search-trace trace-risk-high trace-open-suggested" open><summary>HIGH</summary>' +
        '<details class="trace-orch trace-open-suggested" open><summary>Strategy</summary>' +
        ['strike', 'bypass', 'compression'].map(mode => '<div class="trace-orch-callout trace-orch-' +
          mode + '" style="color:hotpink" onclick="window.attack=1">' + mode + '</div>').join('') +
        '<details class="trace-other" open><summary>Other</summary></details></details></details>';
      try {
        await page.evaluate(() => document.body.classList.add('chat-app'));
        await render(html);
        const state = () => page.evaluate(() => {
          const panel = document.querySelector('.awx-trace-panel');
          const cards = [...panel.querySelectorAll('.trace-orch-callout')];
          return { open: [panel, ...panel.querySelectorAll('details')].map(details => details.open),
            accents: cards.map(card => getComputedStyle(card).borderInlineStartColor),
            unstyled: cards.every(card => !card.hasAttribute('style') && !card.hasAttribute('onclick')) };
        });
        const first = await state();
        assert.deepEqual(first.open, [true, true, true, false]);
        assert.equal(new Set(first.accents).size, 3);
        assert.equal(first.unstyled, true);
        await page.locator('details.trace-orch > summary').click();
        await page.locator('.awx-trace-panel > summary').click();
        await render(html);
        assert.deepEqual((await state()).open, [false, true, false, false]);
      } finally {
        await page.evaluate(() => {
          const root = document.querySelector('main');
          window.AwxChatTraceUi.dispose(root);
          root.querySelector('.awx-trace-slot')?.remove();
        });
      }
    });
    await check('owner_disclosure_updates_observed_answer_and_preserves_manual_close', async () => {
      await page.evaluate(() => {
        document.body.classList.add('chat-workspace');
        document.querySelector('main').id = 'chatWindow';
        document.querySelector('[data-admin-diagnostics]').remove();
      });
      await page.addScriptTag({ path: path.resolve('main/resources/static/js/chat-progress-view.js') });
      try {
        await page.evaluate(() => {
          const root = document.querySelector('main');
          for (let index = 1; index <= 2; index++) {
            const answer = document.createElement('div');
            answer.id = 'owner-answer-' + index;
            answer.className = 'message assistant';
            answer.dataset.state = 'ready';
            root.append(answer);
            const facts = { observedModel: 'observed-' + index, fallbackCount: 1 };
            if (index === 1) facts['retrieval.order.executions'] = [{
              origin: 'explicit_override', plan: ['WEB', 'VECTOR'], handlerStarts: ['WEB'], earlyStopped: true
            }];
            const summary = { executionTrace: { facts }, contextUsage: index === 1
              ? { memoryCompressionActivated: true, memoryBeforeChars: 80, memoryAfterChars: 30 }
              : { memoryCompressionActivated: false, memoryBeforeChars: 80, memoryAfterChars: 80 } };
            window.AwxChatTraceUi.upsertSummary(answer, summary, { restored: index === 2 });
            if (index === 1) document.dispatchEvent(new CustomEvent('brain-state:answer'));
          }
        });
        const first = page.locator('#owner-answer-1 + details');
        const second = page.locator('#owner-answer-2 + details');
        assert.equal(await first.evaluate(node => node.open), true);
        assert.equal(await second.evaluate(node => node.open), false);
        assert.match(await first.locator('summary').textContent(), /observed-1.*폴백/);
        assert.match(await first.locator('summary').textContent(), /기억 압축/);
        assert.doesNotMatch(await second.textContent(), /기억 압축/);
        assert.match(await first.textContent(), /순서 재지정 · 결정 순서 웹 → 벡터 · 실제 시작 웹 · 조기 종료/);
        assert.doesNotMatch(await second.textContent(), /검색 실행 순서/);
        await first.locator('summary').press('Enter');
        await page.evaluate(() => window.AwxChatTraceUi.upsertSummary(
          document.querySelector('#owner-answer-1'),
          { executionMode: { requested: 'AUTO', effective: 'STRIKE' } }, { restored: true }));
        await page.evaluate(() => window.AwxChatTraceUi.upsertSummary(
          document.querySelector('#owner-answer-2'), { executionTrace: { facts: {
            observedModel: 'observed-2', fallbackCount: 1,
            'rag.compress.applied': true, 'rag.compress.beforeDocs': 4, 'rag.compress.afterDocs': 1
          } } }, { restored: true }));
        assert.equal(await first.evaluate(node => node.open), false);
        assert.match(await first.locator('summary').textContent(), /빠른 경로/);
        assert.match(await first.textContent(), /자동 요청 → 빠른 경로 적용/);
        assert.doesNotMatch(await second.textContent(), /observed-1|빠른 경로/);
        assert.match(await second.textContent(), /검색 문서 압축.*4 → 1건/);
        assert.doesNotMatch(await first.textContent(), /검색 문서 압축/);
        assert.equal(await page.locator('.awx-trace-panel').count(), 0);
        assert.equal(await page.evaluate(() => window.AwxChatTraceUi.openAnswerTrace(
          document.querySelector('#owner-answer-2'))), true);
        assert.equal(await second.locator('summary').evaluate(node => node === document.activeElement), true);
        assert.equal(await first.evaluate(node => node.open), false);
        await second.locator('summary').press('Enter');
        const restored = await page.evaluate(() => {
          const answer = document.querySelector('#owner-answer-2');
          const ui = window.AwxChatTraceUi;
          const original = { snapshotId: 'restored-2', fields: { sessionId: '7' } };
          ui.restore(answer, original);
          ui.upsertSummary(answer, { executionTrace: { facts: { observedModel: 'observed-2',
            'retrieval.order.executions': [
              { origin: 'fixed_chain', plan: ['WEB', 'KG', 'VECTOR'], handlerStarts: ['VECTOR'], earlyStopped: false },
              { origin: 'fixed_chain', plan: ['WEB', 'PRIVATE'], handlerStarts: ['PRIVATE'], earlyStopped: false }
            ] },
            searches: [{ outcome: 'HTTP_503' }] },
            planStages: [{ stage: 'retrieve.dynamicChain', status: 'executed', count: 1 }] }, { restored: true });
          ui.restore(answer, original);
          const currentPanel = () => answer.parentElement.querySelectorAll('[data-chat-mechanism]')[1];
          const panel = currentPanel();
          const saved = { open: panel.open, tone: panel.querySelector('[data-trace-tone]')?.dataset.traceTone,
            detail: panel.querySelector('[data-chat-execution-trace]')?.textContent,
            stages: Boolean(panel.querySelector('[data-chat-plan-stages]')) };
          ui.restore(answer, { snapshotId: 'other-answer', fields: { sessionId: '7' } });
          const rebound = currentPanel();
          return { saved, staleDetail: rebound.querySelector('[data-chat-execution-trace]')?.textContent,
            staleBadge: rebound.querySelector('[data-trace-tone]')?.dataset.traceTone,
            staleStages: Boolean(rebound.querySelector('[data-chat-plan-stages]')) };
        });
        assert.equal(restored.saved.open, false);
        assert.equal(restored.saved.tone, 'bypass');
        assert.match(restored.saved.detail, /HTTP_503/);
        assert.match(restored.saved.detail, /고정 체인 · 구성 순서 웹 → 그래프 → 벡터 · 실제 시작 벡터/);
        assert.doesNotMatch(restored.saved.detail, /PRIVATE/);
        assert.equal(restored.saved.stages, true, 'saved plan stages visible');
        assert.ok(!restored.staleDetail);
        assert.equal(restored.staleBadge, undefined);
        assert.equal(restored.staleStages, false, 'rebound answer cannot inherit prior plan stages');
        const phases = await page.evaluate(() => {
          const pending = document.createElement('div');
          pending.className = 'message assistant';
          pending.dataset.state = 'pending';
          pending.innerHTML = '<div class="chat-wait-progress"><span data-wait-label></span></div>';
          document.querySelector('main').append(pending);
          const ui = window.AwxChatProgressView;
          const status = () => pending.querySelector('[data-chat-progress-status]').textContent;
          ui.observe(pending, 'waiting_for_default_model');
          const waiting = status();
          ui.observe(pending, 'answer_generation_started');
          const generating = status();
          pending.dataset.state = 'ready';
          ui.observe(pending, 'waiting_for_default_model');
          const late = status();
          pending.remove();
          return { waiting, generating, late };
        });
        assert.deepEqual(phases, { waiting: '기본 응답 모델 대기 중',
          generating: '답변 작성 중', late: '답변 작성 중' });
      } finally {
        await page.evaluate(() => {
          document.querySelectorAll('[id^="owner-answer-"], [data-chat-mechanism]').forEach(node => node.remove());
          const access = document.createElement('div');
          access.dataset.adminDiagnostics = '';
          document.body.prepend(access);
        });
      }
    });
    await check('mechanism_removal_disposes_enter_animation', async () => {
      await page.emulateMedia({ reducedMotion: 'no-preference' });
      const result = await page.evaluate(async () => {
        const root = document.querySelector('main');
        const answer = document.createElement('div');
        answer.className = 'message assistant';
        answer.dataset.state = 'ready';
        root.append(answer);
        let panel;
        try {
          window.AwxChatTraceUi.upsertSummary(answer, {
            executionTrace: { facts: { observedModel: 'motion-probe' } }
          });
          document.dispatchEvent(new CustomEvent('brain-state:answer'));
          panel = answer.nextElementSibling;
          if (!panel?.matches('.chat-mechanism')) throw new Error('missing trace mechanism');
          const animations = () => document.getAnimations()
            .filter(animation => animation.effect?.target === panel);
          const before = animations().map(animation => animation.animationName);
          panel.remove();
          await new Promise(resolve => requestAnimationFrame(resolve));
          return { before, after: animations().length, connected: panel.isConnected };
        } finally {
          panel?.remove();
          answer.remove();
          window.AwxChatTraceUi.dispose(root);
          root.querySelectorAll('.awx-trace-slot').forEach(node => node.remove());
        }
      });
      assert.deepEqual(result, { before: ['chat-trace-enter'], after: 0, connected: false });
    });
    await check('nested120_keeps_terminal_and_counts', async () => {
      const r = await render(fixture(table(120)));
      assert.ok(r.text.includes('TERMINAL_GROUP') && r.text.includes('FINAL_OK'));
      assert.deepEqual(r.dataRows, [100]);
      assert.ok(r.notices.includes('total=120 displayed=100 omitted=20'));
      assert.equal(r.headers, 1);
    });
    for (const n of [0, 1, 200]) await check('rows_' + n, async () => {
      const r = await render(fixture(table(n)));
      assert.deepEqual(r.dataRows, [Math.min(n, 100)]);
      assert.ok(r.notices.includes('total=' + n + ' displayed=' + Math.min(n, 100) + ' omitted=' + Math.max(0, n - 100)));
      assert.ok(r.text.includes('FINAL_OK'));
    });
    await check('independent_tables_and_layout_rows', async () => {
      const r = await render(fixture(table(120) + table(200)));
      assert.deepEqual(r.dataRows, [100, 100]);
      assert.equal(r.notices.length, 2);
      const layout = '<table class="trace-kv">' + '<tr><th>key</th><td>value</td></tr>'.repeat(200) + '</table>';
      const k = await render(fixture(layout));
      assert.ok(k.text.includes('FINAL_OK'));
      assert.equal((k.text.match(/value/g) || []).length, 200);
    });
    for (const length of [59999, 60000]) await check('html_boundary_' + length, async () => {
      const base = fixture(table(1));
      const html = fixture(table(1, '가'.repeat(length - base.length)));
      assert.equal(html.length, length);
      const r = await render(html);
      assert.ok(r.text.includes('FINAL_OK'));
      assert.ok(r.length <= 60000);
      assert.ok(!r.text.includes('�'));
    });
    for (const length of [60001, 70000]) await check('input_ceiling_' + length, async () => {
      const r = await page.evaluate(length => {
        const original = window.DOMPurify.sanitize;
        let parses = 0;
        window.DOMPurify.sanitize = (...args) => { parses++; return original(...args); };
        try {
          window.AwxChatTraceUi.upsert(document.querySelector('#answer'), { html: '가'.repeat(length) });
          const body = document.querySelector('.awx-trace-body');
          return { parses, text: body.textContent, rows: body.querySelectorAll('tr').length };
        } finally { window.DOMPurify.sanitize = original; }
      }, length);
      assert.equal(r.parses, 0);
      assert.ok(r.text.includes('60,000자 초과'));
      assert.equal(r.rows, 0);
    });
    await check('sanitization_and_dedup', async () => {
      const html = fixture(table(1)) + '<script>window.attack=1</script><img src=x onerror="window.attack=1">' +
        '<svg onload="window.attack=1"></svg><div id="location" name="cookie" onclick="window.attack=1">safe</div>';
      const r = await render(html); await render(html);
      assert.equal(r.unsafe, 0); assert.equal(r.slots, 1); assert.equal(r.aria, 'off');
      assert.equal(await page.evaluate(() => window.attack), undefined);
      const count = await page.evaluate(() => {
        const a = document.querySelector('#answer');
        for (let i = 0; i < 3; i++) {
          const detail = document.createElement('span'); detail.textContent = 'same score';
          window.AwxChatTraceUi.upsertDiagnostic(a, 'score', detail, 'same-event');
        }
        return document.querySelector('.awx-trace-signals').children.length;
      });
      assert.equal(count, 1);
    });
    await check('step_sort_and_filter', async () => {
      const h = '<details class="search-trace"><summary>steps</summary><details class="trace-steps-panel">' +
        '<div class="trace-steps-controls"></div><table class="trace-steps-table"><thead><tr><th>#</th><th>query</th><th>returned</th><th>kept</th><th>ms</th></tr></thead><tbody>' +
        '<tr><td>2</td><td>q2</td><td>0</td><td>0</td><td>2ms</td></tr>' +
        '<tr><td>1</td><td>q1</td><td>3</td><td>2</td><td>1ms</td></tr></tbody></table></details></details>';
      await render(h);
      const r = await page.evaluate(() => {
        const controls = document.querySelector('.trace-steps-controls');
        const selects = [...controls.querySelectorAll('select')];
        for (const s of selects) s.dispatchEvent(new Event('change'));
        const order = [...document.querySelectorAll('.trace-steps-table tbody tr')].map(r => r.cells[0].textContent);
        const toggle = controls.querySelector('input[type=checkbox]');
        toggle.checked = true; toggle.dispatchEvent(new Event('change'));
        return { order, visible: [...document.querySelectorAll('.trace-steps-table tbody tr')].filter(r => !r.hidden).length };
      });
      assert.deepEqual(r.order, ['1', '2']); assert.equal(r.visible, 1);
    });
    await check('await_controls_filter_sort_copy_and_stay_on_the_same_answer', async () => {
      const h = '<details class="search-trace"><summary>trace</summary><details class="trace-await">' +
        '<summary>await</summary><div><div class="trace-await-controls"><input></div>' +
        '<details class="trace-await-engine"><summary>fixture</summary><table class="trace-await-table">' +
        '<thead><tr><th>#</th><th>stage</th><th>engine</th><th>step</th><th>cause</th><th>timeoutMs</th><th>waitedMs</th><th>err</th><th>detail</th></tr></thead><tbody>' +
        '<tr><td>1</td><td>soft</td><td>brave</td><td>1</td><td>timeout_soft</td><td>10</td><td>20</td><td></td><td>first-timeout</td></tr>' +
        '<tr><td>2</td><td>hard</td><td>brave</td><td>2</td><td>timeout_hard</td><td>100</td><td>110</td><td></td><td>second-timeout</td></tr>' +
        '<tr class="trace-await-non-ok"><td>3</td><td>hard</td><td>naver</td><td>2</td><td>done</td><td>100</td><td>9</td><td></td><td>explicit-non-ok</td></tr>' +
        '</tbody></table></details></div></details></details>';
      const result = await page.evaluate(async html => {
        const writes = [];
        Object.defineProperty(navigator, 'clipboard', { configurable: true,
          value: { writeText: async text => { writes.push(text); } } });
        const first = document.querySelector('#answer');
        const second = document.createElement('div');
        document.querySelector('main').append(second);
        const firstPanel = window.AwxChatTraceUi.upsert(first, { html });
        const secondPanel = window.AwxChatTraceUi.upsert(second, { html: html.replace('second-timeout', 'other-panel') });
        const rows = panel => [...panel.querySelectorAll('.trace-await-table tbody tr')]
          .filter(row => !row.hidden).map(row => row.cells[0].textContent);
        firstPanel.querySelector('[aria-label="Web Await 정렬"]').value = 'waited';
        firstPanel.querySelector('[aria-label="Web Await 정렬"]').dispatchEvent(new Event('change'));
        firstPanel.querySelector('[aria-label="Web Await 타임아웃만"]').click();
        firstPanel.querySelector('button.trace-await-copy').click();
        await Promise.resolve();
        const before = { first: rows(firstPanel), second: rows(secondPanel), copied: writes[0] };
        const select = (panel, label, value) => {
          const control = panel.querySelector('[aria-label="' + label + '"]');
          control.value = value;
          control.dispatchEvent(new Event('change'));
        };
        select(firstPanel, 'Web Await 단계', 'soft');
        const soft = rows(firstPanel);
        select(firstPanel, 'Web Await 엔진', 'naver');
        const conflictingFilters = rows(firstPanel);
        window.AwxChatTraceUi.upsert(first, { html });
        firstPanel.querySelector('[aria-label="Web Await non-ok만"]').click();
        return { ...before, soft, conflictingFilters, rerender: rows(firstPanel),
          copies: firstPanel.querySelectorAll('button.trace-await-copy').length, writeCount: writes.length };
      }, h);
      assert.deepEqual(result.first, ['2', '1']);
      assert.deepEqual(result.second, ['1', '2', '3']);
      assert.deepEqual(result.soft, ['1']);
      assert.deepEqual(result.conflictingFilters, []);
      assert.ok(result.copied.indexOf('second-timeout') < result.copied.indexOf('first-timeout'));
      assert.ok(!result.copied.includes('explicit-non-ok') && !result.copied.includes('other-panel'));
      assert.equal(result.copies, 1);
      assert.equal(result.writeCount, 1);
      assert.deepEqual(result.rerender, ['1', '2', '3']);
    });
    await check('metadata_only_restore', async () => {
      const result = await page.evaluate(async () => {
        const a = document.createElement('div'); document.querySelector('main').append(a);
        let calls = 0;
        window.fetch = async url => {
          calls++;
          if (!String(url).endsWith('/synthetic-snapshot/html')) throw new Error('unexpected URL');
          return { ok: true, url: new URL(url, window.location.href).href,
            headers: new Headers({ 'content-type': 'text/html; charset=UTF-8' }),
            text: async () => '<section data-trace="trace-memory" data-kind="metadata-only"><h3>Trace Memory Checkpoint</h3><dl><dt>stage</dt><dd>한글😀</dd></dl></section>' };
        };
        const p = window.AwxChatTraceUi.restore(a, { snapshotId: 'synthetic-snapshot', fields: {} });
        p.open = true; p.dispatchEvent(new Event('toggle'));
        await new Promise(resolve => setTimeout(resolve, 30));
        return { text: p.textContent, calls };
      });
      assert.ok(result.text.includes('진단 요약만 저장됨') && result.text.includes('한글😀'));
      assert.equal(result.calls, 1);
    });
    await check('ordinary_operator_snapshot_reopens', async () => {
      const result = await page.evaluate(async () => {
        const a = document.createElement('div'); document.querySelector('main').append(a);
        window.fetch = async url => ({
          ok: true, url: new URL(url, window.location.href).href,
          headers: new Headers({ 'content-type': 'text/html; charset=UTF-8', 'x-trace-storage': 'ring' }),
          text: async () => '<!doctype html><html><head><meta charset="utf-8"/></head><body><h2>Trace Snapshot</h2>' +
            '<table><tr><th>id</th><td>ordinary</td></tr></table>' +
            '<details data-trace-redacted="1" class="search-trace"><summary>ordinary</summary>' +
            '<p>observed-event</p></details></body></html>'
        });
        const panel = window.AwxChatTraceUi.restore(a, { snapshotId: 'ordinary', fields: { sessionId: '1' } });
        panel.querySelector('summary').click();
        await new Promise(resolve => setTimeout(resolve, 30));
        return { open: panel.open, text: panel.querySelector('.awx-trace-body').textContent };
      });
      assert.ok(result.open && result.text.includes('observed-event'));
    });
    await check('late_snapshot_cannot_replace_live_trace', async () => {
      const result = await page.evaluate(async () => {
        const answer = document.createElement('div');
        document.querySelector('main').append(answer);
        let releaseSnapshot;
        let calls = 0;
        let signal;
        window.fetch = (url, options) => {
          calls++;
          signal = options.signal;
          return new Promise(resolve => {
            releaseSnapshot = () => resolve({ ok: true, url: new URL(url, location.href).href,
              headers: new Headers({ 'content-type': 'text/html' }),
              text: async () => '<details data-trace-redacted="1" class="search-trace"><summary>old</summary></details>' });
          });
        };
        const ui = window.AwxChatTraceUi;
        const panel = ui.restore(answer, { snapshotId: 'requested', fields: {} });
        panel.open = true;
        panel.dispatchEvent(new Event('toggle'));
        ui.upsert(answer, { html: '<details class="search-trace"><summary>new</summary></details>' });
        releaseSnapshot();
        await new Promise(resolve => setTimeout(resolve, 30));
        return { calls, aborted: signal.aborted, text: panel.querySelector('.awx-trace-body').textContent };
      });
      assert.deepEqual(result, { calls: 1, aborted: true, text: 'new' });
    });
    await check('saved_trace_errors_end_without_retry', async () => {
      const results = await page.evaluate(async () => {
        const nativeTimer = window.setTimeout;
        const nativeFetch = window.fetch;
        const root = document.querySelector('main');
        const ui = window.AwxChatTraceUi;
        const rows = [];
        try {
          window.setTimeout = (callback, wait) => nativeTimer(callback, wait === 12000 ? 5 : wait);
          for (const status of [401, 403, 404, 500, 200, 0]) {
            const answer = document.createElement('div');
            root.append(answer);
            let calls = 0;
            window.fetch = async url => {
              calls++;
              if (!status) return new Promise(() => {});
              return { ok: status === 200, status, url: new URL(url, location.href).href,
                headers: new Headers({ 'content-type': 'text/html' }), text: async () => '<div>unexpected</div>' };
            };
            const panel = ui.restore(answer, { snapshotId: 'errors-' + status, fields: {} });
            panel.querySelector('summary').click();
            await new Promise(resolve => nativeTimer(resolve, 25));
            rows.push([status, panel.dataset.traceError, calls]);
            answer.nextElementSibling.remove();
            answer.remove();
          }
        } finally {
          window.setTimeout = nativeTimer;
          window.fetch = nativeFetch;
        }
        return rows;
      });
      assert.deepEqual(results, [[401, 'unauthorized', 1], [403, 'unauthorized', 1],
        [404, 'missing_or_evicted', 1], [500, 'server_error', 1],
        [200, 'unexpected_response', 1], [0, 'timeout', 1]]);
    });
    assert.equal(network, 0);
    const summary = { browser: 'Chromium', tests: results.length,
      passed: results.filter(r => r.status === 'PASS').length,
      failed: results.filter(r => r.status === 'FAIL').length, networkCalls: network,
      generationCalls: 0, results };
    console.log(JSON.stringify(summary));
    process.exitCode = process.argv.includes('--expect-red')
      ? (results.some(r => r.name === 'nested120_keeps_terminal_and_counts' && r.status === 'FAIL') ? 0 : 1)
      : (summary.failed ? 1 : 0);
  } finally { await browser.close(); }
}
main().catch(e => { console.error(e.message); process.exitCode = 1; });
