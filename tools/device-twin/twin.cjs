// device-twin browser driver — runs ONE scenario plan against local display server.
// Usage: node twin.cjs --plan plan.json --out <run-dir>
// Reuses the project Playwright (npx cache) + ms-playwright Chromium — no installs.
/* eslint-disable */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const PLAYWRIGHT = 'C:/Users/nninn/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules/playwright';
const CHROME = 'C:/Users/nninn/AppData/Local/ms-playwright/chromium-1229/chrome-win64/chrome.exe';
const {chromium} = require(PLAYWRIGHT);

function arg(name, dflt) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 ? process.argv[i + 1] : dflt;
}
const sleep = ms => new Promise(r => setTimeout(r, ms));
const hash12 = s => 'hash:' + crypto.createHash('sha256').update(s.trim(), 'utf8').digest('hex').slice(0, 12);

const planPath = arg('plan');
const outDir = arg('out');
const plan = JSON.parse(fs.readFileSync(planPath, 'utf8'));
const result = {
  plan: path.basename(planPath), startedAt: new Date().toISOString(),
  runStartTs: Date.now() / 1000, assistId: null, epoch: null, clientId: null,
  sessionHash: null, dom: [], waits: [], api: {}, blocked: [], errors: [],
  consoleErrors: [], shots: [], steps: [],
};

fs.mkdirSync(outDir, {recursive: true});
fs.mkdirSync(path.join(outDir, 'shots'), {recursive: true});

function note(k, v) { result.steps.push({k, v, t: Date.now() / 1000}); }
function block(why) { result.blocked.push(why); note('blocked', why); }
function fail(why) { result.errors.push(why); note('error', why); }

// ---- debug-event polling (in-memory store via diagnostics API) ---------
// Events flow into a pending queue; waitEvent removes only the event it
// matched. Non-matching events stay queued so a later wait for an earlier-
// arriving stage can still find it (waits for different stages may overlap
// a single focus turn).
let eventsWatermark = 0; // ts watermark — identical repeated stages still count
const pendingEvents = [];
async function newEvents() {
  try {
    const res = await fetch(`${plan.baseUrl.replace(/\/$/, '')}/api/diagnostics/debug/events?limit=2000`, {cache: 'no-store'});
    if (!res.ok) return pendingEvents;
    const list = await res.json();
    let maxTs = eventsWatermark;
    for (const ev of list || []) {
      const ts = typeof ev.ts === 'number' ? ev.ts : parseFloat(ev.ts) || 0;
      if (ts > eventsWatermark) pendingEvents.push(ev);
      if (ts > maxTs) maxTs = ts;
    }
    eventsWatermark = maxTs;
    return pendingEvents;
  } catch (_) { return pendingEvents; }
}
function eventMatches(ev, want) {
  const d = ev && ev.data && typeof ev.data === 'object' ? ev.data : {};
  for (const [k, v] of Object.entries(want)) {
    const got = ['stage', 'outcome', 'reasonCode', 'event', 'sessionHash'].includes(k) ? d[k] : ev[k];
    if (Array.isArray(v) ? !v.includes(got) : got !== v) return false;
  }
  return true;
}
async function waitEvent(want, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  const sh = result.sessionHash;
  if (!sh) return {ok: false, reason: 'sessionHash_unknown'};
  const merged = Object.assign({sessionHash: sh}, want);
  while (Date.now() < deadline) {
    await newEvents();
    const i = pendingEvents.findIndex(ev => eventMatches(ev, merged));
    if (i >= 0) {
      const hit = pendingEvents.splice(i, 1)[0];
      return {ok: true, ev: {stage: (hit.data || {}).stage, outcome: (hit.data || {}).outcome, reasonCode: (hit.data || {}).reasonCode, ts: hit.ts}};
    }
    await sleep(400);
  }
  return {ok: false, reason: 'timeout'};
}

// ---- browser -----------------------------------------------------------
const pages = {};   // fold / lens -> {context, page}
let browser = null;

async function launch() {
  browser = await chromium.launch({
    executablePath: CHROME, headless: true,
    args: [
      '--use-fake-device-for-media-stream',
      '--use-fake-ui-for-media-stream',
      '--autoplay-policy=no-user-gesture-required',
      '--mute-audio',
      plan.fold && plan.fold.audioWav ? `--use-file-for-fake-audio-capture=${plan.fold.audioWav}` : null,
    ].filter(Boolean),
  });
}

function urlFor(kind, channel) {
  const base = plan.baseUrl.replace(/\/$/, '');
  if (kind === 'fold') {
    const mode = (plan.fold && plan.fold.mode) || 'phone-test';
    return `${base}/assets/display/index.html?clientRole=test&channel=${channel}&mode=${mode}`;
  }
  return `${base}/assets/display/meta/index.html?clientRole=test&channel=${channel}`;
}

function hookConsole(page, tag) {
  page.on('console', m => { if (m.type() === 'error') result.consoleErrors.push(`${tag}:${m.text().slice(0, 200)}`); });
  page.on('pageerror', e => result.consoleErrors.push(`${tag}:pageerror:${String(e).slice(0, 200)}`));
  page.on('response', async r => {
    try {
      const u = r.url();
      if (/display\/(bootstrap|phone-test|transcription)/.test(u) && r.status() === 200) {
        const j = await r.json();
        if (j && j.assistId && !result.assistId) {
          result.assistId = j.assistId; result.epoch = j.epoch; result.clientId = j.clientId;
          result.sessionHash = hash12(j.assistId);
          note('identity', {assistId: j.assistId, epoch: j.epoch, sessionHash: result.sessionHash});
        }
      }
    } catch (_) {}
  });
}

async function openPage(kind) {
  if (pages[kind]) return pages[kind];
  const opts = kind === 'fold'
    ? {viewport: {width: 920, height: 1180}, permissions: ['microphone']}
    : {viewport: {width: 600, height: 600}};
  const context = await browser.newContext(opts);
  // Stable fold owner: the server derives owner identity from the ownerKey
  // cookie. A fixed per-run value lets each scenario reclaim the shared relay
  // channel producer (different owners get event_owner_required/canClaim=false).
  if (kind === 'fold' && plan.ownerKey) {
    const u = new URL(plan.baseUrl);
    await context.addCookies([{name: 'ownerKey', value: plan.ownerKey,
      domain: u.hostname, path: '/', httpOnly: true}]);
  }
  const page = await context.newPage();
  hookConsole(page, kind);
  if (kind === 'fold' && plan.fold && plan.fold.gumDelayMs) {
    const d = plan.fold.gumDelayMs;
    await context.addInitScript(delay => {
      const gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = c => new Promise((res, rej) =>
        setTimeout(() => gum(c).then(res, rej), delay));
    }, d);
  }
  await page.goto(urlFor(kind, plan.channel), {waitUntil: 'domcontentloaded', timeout: 30000});
  pages[kind] = {context, page};
  note('open', {kind, url: page.url()});
  return pages[kind];
}

async function setCamPermission(setting) {
  // Proven pattern from data/agent-handoff/.../headless.cjs — page CDP session,
  // Target.getTargetInfo -> browserContextId, origin-scoped permission.
  const p = pages.fold && pages.fold.page;
  if (!p) return;
  const origin = new URL(plan.baseUrl).origin;
  const cdp = await pages.fold.context.newCDPSession(p);
  const {targetInfo} = await cdp.send('Target.getTargetInfo');
  await cdp.send('Browser.setPermission', {
    permission: {name: 'camera'},
    setting,
    origin,
    browserContextId: targetInfo.browserContextId,
  }).catch(e => note('camPermission_err', String(e)));
}

async function freezeLens(ms) {
  const p = pages.lens && pages.lens.page;
  if (!p) return {ok: false, reason: 'no_lens_page'};
  const cdp = await pages.lens.context.newCDPSession(p);
  await p.clock.install().catch(() => {});
  await cdp.send('Page.setWebLifecycleState', {state: 'frozen'}).catch(e => note('freeze_err', String(e)));
  await p.clock.fastForward(ms).catch(() => {});
  await cdp.send('Page.setWebLifecycleState', {state: 'active'}).catch(e => note('thaw_err', String(e)));
  await p.clock.resume().catch(e => note('clock_resume_err', String(e)));
  // Timers registered under the fake clock are dropped by clock.resume(), so
  // the thawed poll loop never re-arms. On real glasses un-hiding fires
  // visibilitychange — dispatch it so the receiver's start() re-arms its poll.
  await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    .then(() => note('lens-thaw-visibility-nudge', {}))
    .catch(() => {});
  return {ok: true};
}

async function domProbe(name, page, sel, attr) {
  const p = pages[page] && pages[page].page;
  if (!p) { result.dom.push({name, text: null, missing: true}); return; }
  const got = await p.evaluate(([s, a]) => {
    const el = document.querySelector(s);
    if (!el) return {text: null, missing: true};
    const vis = !!(el.offsetParent || el.getClientRects().length) &&
      getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden';
    const text = a && a.startsWith('prop:') ? String(el[a.slice(5)] ?? '')
      : a ? (el.getAttribute(a) || '') : (el.textContent || '').trim();
    return {text, visible: vis};
  }, [sel, attr || null]).catch(e => ({text: null, missing: true, err: String(e)}));
  result.dom.push({name, sel, page, text: got.text, visible: got.visible, missing: !!got.missing});
}

async function waitDom(page, sel, opt, timeoutMs) {
  const p = pages[page] && pages[page].page;
  if (!p) return {ok: false, reason: 'no_page'};
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const s = await p.evaluate(([sel]) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      return {text: (el.textContent || '').trim(), disabled: !!el.disabled,
              pressed: el.getAttribute('aria-pressed'),
              visible: !!(el.offsetParent || el.getClientRects().length)};
    }, [sel]).catch(() => null);
    if (s) {
      if (opt.enabled !== undefined && opt.enabled === !s.disabled) return {ok: true, s};
      if (opt.disabled !== undefined && opt.disabled === s.disabled) return {ok: true, s};
      if (opt.pressed !== undefined && opt.pressed === (s.pressed === 'true')) return {ok: true, s};
      if (opt.visible !== undefined && opt.visible === s.visible) return {ok: true, s};
      if (opt.hidden !== undefined && opt.hidden === !s.visible) return {ok: true, s};
      if (opt.nonEmpty && s.text) return {ok: true, s};
      if (opt.empty && !s.text) return {ok: true, s};
      if (opt.contains && s.text.includes(opt.contains)) return {ok: true, s};
      if (opt.notContains && !s.text.includes(opt.notContains)) return {ok: true, s};
      if (opt.exists) return {ok: true, s};
    }
    await sleep(400);
  }
  return {ok: false, reason: 'timeout'};
}

async function shot(name, kind) {
  const p = pages[kind] && pages[kind].page;
  if (!p) { fail(`shot ${name}: no ${kind} page`); return; }
  const file = path.join(outDir, 'shots', `${name}.png`);
  await p.screenshot({path: file}).catch(e => fail(`shot ${name}: ${e}`));
  result.shots.push({name, file});
}

async function apiStep(name, page, method, apiPath, body) {
  const p = pages[page] && pages[page].page;
  if (!p) { result.api[name] = {ok: false, reason: 'no_page'}; return; }
  const r = await p.evaluate(async ([m, path, b, ch]) => {
    try {
      const res = await fetch(path, {
        method: m,
        headers: Object.assign({'Content-Type': 'application/json'},
          ch ? {'X-Display-Test-Channel': ch} : {}),
        body: b ? JSON.stringify(b) : undefined,
      });
      const text = await res.text();
      let json = null; try { json = JSON.parse(text); } catch (_) {}
      return {status: res.status, body: json, raw: json ? null : text.slice(0, 500)};
    } catch (e) { return {status: 0, error: String(e)}; }
  }, [method, apiPath, body || null, plan.channel]).catch(e => ({status: 0, error: String(e)}));
  result.api[name] = r;
  note('api', {name, status: r.status});
}

// #nova-fold is a fixed z-20 modal that auto-shows while a focus activation is
// live (or kept on a terminal state in keepalive mode). When open it covers
// #microphone exactly as it would for a real user — the honest path is to close
// it via #nova-close (projection.dismiss), not to click through it.
async function micOverlayProbe(p) {
  return p.evaluate(() => {
    const el = document.querySelector('#microphone');
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return {box: {x: r.x, y: r.y, w: r.width, h: r.height},
            hit: top ? (top.id ? '#' + top.id : top.tagName + '.' + (top.className || '')) : 'none',
            covered: !(top === el || el.contains(top)),
            dbg: (document.querySelector('#debug-state')?.textContent || '').slice(0, 400)};
  }).catch(() => null);
}

async function dismissNovaFold(p, label) {
  const open = await p.evaluate(() => {
    const el = document.querySelector('#nova-fold');
    return !!(el && !el.hidden);
  }).catch(() => false);
  if (!open) return false;
  await p.click('#nova-close', {timeout: 3000})
    .catch(() => p.evaluate(() => document.querySelector('#nova-close')?.click()).catch(() => {}));
  note(label + '-dismissed-nova-fold', {});
  await p.waitForFunction(() => document.querySelector('#nova-fold')?.hidden !== false,
                          null, {timeout: 5000}).catch(() => {});
  return true;
}

let lastStepFailed = false;
async function runStep(step) {
  const d = step.do;
  if (step.ifPrevFailed && !lastStepFailed) { note('step-skip', d); return; }
  if (step.keepLastStepFailed !== true) lastStepFailed = false;
  try {
    switch (d) {
      case 'openFold': await openPage('fold'); break;
      case 'openLens': await openPage('lens'); break;
      case 'closeFold': if (pages.fold) { await pages.fold.context.close(); delete pages.fold; } break;
      case 'closeLens': if (pages.lens) { await pages.lens.context.close(); delete pages.lens; } break;
      case 'reloadFold': if (pages.fold) await pages.fold.page.reload({waitUntil: 'domcontentloaded'}); break;
      case 'reloadLens': if (pages.lens) await pages.lens.page.reload({waitUntil: 'domcontentloaded'}); break;
      case 'openDetails': {
        const p = pages[step.page || 'fold'].page;
        await p.evaluate(sel => { const d = document.querySelector(sel); if (d) d.open = true; },
                         step.sel || '#nova-settings');
        break;
      }
      case 'click': {
        const p = pages[step.page].page;
        try {
          await p.click(step.sel, {timeout: step.timeoutMs || 8000});
        } catch (e) {
          // The auto-opened #nova-fold modal covers settings/navigation the same
          // way it covers #microphone — dismiss like a user, then retry once.
          const dismissed = await dismissNovaFold(p, 'click').catch(() => false);
          if (dismissed) {
            try { await p.click(step.sel, {timeout: step.timeoutMs || 8000}); break; }
            catch (_) { /* fall through to the original failure report */ }
          }
          const dbg = await p.evaluate(() =>
            document.querySelector('#debug-state')?.textContent || null).catch(() => null);
          note('click-fail-state', {sel: step.sel, debugState: dbg});
          throw e;
        }
        break;
      }
      case 'key': await pages[step.page].page.keyboard.press(step.key); break;
      case 'waitMs': await sleep(step.ms); break;
      case 'micCycle': {
        // stop+start capture — Chrome replays the fake-audio wav from 0.
        const p = pages.fold.page;
        const read = () => p.evaluate(() => {
          const el = document.querySelector('#microphone');
          return el ? {disabled: !!el.disabled,
                       pressed: el.getAttribute('aria-pressed') === 'true'} : null;
        }).catch(() => null);
        const tryClick = async () => {
          try { await p.click('#microphone', {timeout: 2500}); return true; }
          catch (_) { return false; }
        };
        await dismissNovaFold(p, 'micCycle');
        let s = await read();
        if (s && s.pressed) { await tryClick(); await sleep(2500); }
        const deadline = Date.now() + (step.timeoutMs || 45000);
        let misses = 0;
        while (Date.now() < deadline) {
          s = await read();
          if (s && s.pressed) break;
          if (s && !s.disabled) {
            const ok = await tryClick(); misses = ok ? 0 : misses + 1;
            if (misses >= 4) {
              misses = 0;
              const probe = await micOverlayProbe(p);
              if (probe && probe.covered) {
                if (await dismissNovaFold(p, 'micCycle')) continue;
              } else if (probe) {
                await p.evaluate(() => document.querySelector('#microphone')?.dispatchEvent(new MouseEvent('click', {bubbles: true})));
                note('micCycle-dispatch-fallback', {});
              }
            }
            await sleep(700);
          }
          else await sleep(500);
        }
        s = await read();
        if (!(s && s.pressed)) note('micCycle-not-pressed', {s});
        break;
      }
      case 'waitDom': {
        const r = await waitDom(step.page, step.sel, step, step.timeoutMs || 15000);
        result.waits.push({step, ok: r.ok, reason: r.reason, seen: r.s});
        if (!r.ok) {
          lastStepFailed = true;
          if (step.required === false) note('waitDom-soft-fail', {sel: step.sel, reason: r.reason});
          else fail(`waitDom ${step.sel}: ${r.reason}`);
        }
        break;
      }
      case 'micOn': {
        // The standalone session oscillates RUNNING->PAUSED when no capture is
        // active (pollOutputs grace ~5s), so the mic only stays enabled inside
        // a resume window. Click *during* an enabled poll, then confirm press.
        const p = pages.fold && pages.fold.page;
        if (!p) { fail('micOn: no fold page'); break; }
        const read = () => p.evaluate(() => {
          const el = document.querySelector('#microphone');
          return el ? {disabled: !!el.disabled,
                       pressed: el.getAttribute('aria-pressed') === 'true'} : null;
        }).catch(() => null);
        const deadline = Date.now() + (step.timeoutMs || 45000);
        let pressed = false, st = null, timeouts = 0;
        await dismissNovaFold(p, 'micOn');
        while (Date.now() < deadline && !pressed) {
          st = await read();
          if (st && st.pressed) { pressed = true; break; }
          if (st && !st.disabled) {
            try { await p.click('#microphone', {timeout: 2500}); timeouts = 0; }
            catch (e) {
              timeouts++;
              if (timeouts === 1 || timeouts === 4) {
                const tail = String(e).split('\n').filter(l => /enabled|stable|visible|point|attached|receives/i.test(l)).slice(-3).join(' | ');
                note('micOn-click-retry', {err: tail || String(e).slice(0, 160), probe: await micOverlayProbe(p)});
              }
              // A real user could click when the DOM reports enabled with no
              // covering element — Playwright's hit-test just can't prove it in
              // a short enabled window. When the coverer is the auto-opened
              // #nova-fold modal, dismiss it like a user would; only dispatch a
              // DOM click when nothing covers the button at all.
              if (timeouts >= 4) {
                const probe = await micOverlayProbe(p);
                if (probe && probe.covered) {
                  if (await dismissNovaFold(p, 'micOn')) timeouts = 0;
                } else if (probe) {
                  await p.evaluate(() => document.querySelector('#microphone')?.dispatchEvent(new MouseEvent('click', {bubbles: true})));
                  note('micOn-dispatch-fallback', {covered: probe.covered, hit: probe.hit});
                  timeouts = 0;
                }
              }
            }
            await sleep(700);
            st = await read();
            pressed = !!(st && st.pressed);
          } else {
            await sleep(500);
          }
        }
        result.waits.push({step: {do: 'micOn'}, ok: pressed, reason: pressed ? null : 'timeout', seen: st});
        if (!pressed) { lastStepFailed = true; fail('micOn: never pressed'); }
        break;
      }
      case 'micReady': {
        // mic-enable wait + one reload retry. #phone-controls starts `hidden` in
        // the static HTML and is unhidden only after the app's JS binds state —
        // gating on it prevents racing the pre-JS enabled-looking markup.
        const micGate = async (ms) => {
          const c = await waitDom('fold', '#phone-controls', {visible: true}, ms);
          if (!c.ok) return c;
          const r = await waitDom('fold', '#microphone', {enabled: true}, Math.max(5000, ms));
          if (!r.ok) return r;
          await sleep(800); // JS may still be settling — confirm it stays enabled
          const again = await pages.fold.page.evaluate(() => {
            const el = document.querySelector('#microphone');
            return el && !el.disabled;
          }).catch(() => false);
          return again ? r : {ok: false, reason: 'unstable_enabled'};
        };
        let r = await micGate(step.timeoutMs || 60000);
        if (!r.ok && pages.fold) {
          const st = await pages.fold.page.evaluate(() => ({
            conn: document.querySelector('#connection')?.textContent || '',
            micStatus: document.querySelector('#microphone-status')?.textContent || '',
            error: document.querySelector('#error')?.textContent || '',
            debugState: document.querySelector('#debug-state')?.textContent || '',
          })).catch(() => null);
          note('micReady-reload', {reason: r.reason, foldState: st});
          await pages.fold.page.reload({waitUntil: 'domcontentloaded'});
          r = await micGate(step.retryMs || 90000);
        }
        result.waits.push({step: {do: 'micReady', sel: '#microphone', enabled: true}, ok: r.ok, reason: r.reason, seen: r.s});
        if (!r.ok) { lastStepFailed = true; fail(`micReady: ${r.reason}`); }
        break;
      }
      case 'waitEvent': {
        const r = await waitEvent(step.match || {}, step.timeoutMs || 30000);
        result.waits.push({step: {do: 'waitEvent', match: step.match}, ok: r.ok, reason: r.reason, seen: r.ev});
        if (!r.ok) {
          lastStepFailed = true;
          if (step.required === false) note('waitEvent-soft-fail', {match: step.match, reason: r.reason});
          else fail(`waitEvent ${JSON.stringify(step.match)}: ${r.reason}`);
        }
        break;
      }
      case 'freeze': {
        const r = await freezeLens(step.ms || 600000);
        if (!r.ok) block(`freeze: ${r.reason}`);
        break;
      }
      case 'camPermission': await setCamPermission(step.setting || 'granted'); break;
      case 'offline': {
        await pages[step.page].context.setOffline(!!step.on); break;
      }
      case 'dom': await domProbe(step.name, step.page, step.sel, step.attr); break;
      case 'shot': await shot(step.name, step.page); break;
      case 'api': await apiStep(step.name, step.page, step.method || 'POST', step.path, step.body); break;
      default: note('unknown-step', d);
    }
    note('step-done', d);
  } catch (e) {
    if (step.required === false) note('step-soft-fail', {do: d, err: String(e).slice(0, 200)});
    else fail(`step ${d}: ${String(e).slice(0, 300)}`);
  }
}

(async () => {
  try {
    await newEvents(); // baseline: only events after this point count
    pendingEvents.length = 0;
    await launch();
    for (const step of plan.steps || []) await runStep(step);
    if (plan.finalWaitMs) await sleep(plan.finalWaitMs);
    if (plan.domProbes) for (const dp of plan.domProbes) await domProbe(dp.name, dp.page, dp.sel, dp.attr);
    if (plan.shots) for (const s of plan.shots) await shot(s.name, s.page);
  } catch (e) {
    fail(`driver: ${String(e && e.stack || e).slice(0, 400)}`);
  } finally {
    result.finishedAt = new Date().toISOString();
    try { if (browser) await browser.close(); } catch (_) {}
    fs.writeFileSync(path.join(outDir, 'result.json'), JSON.stringify(result, null, 2));
    console.log(JSON.stringify({ok: !result.errors.length, assistId: result.assistId,
      sessionHash: result.sessionHash, errors: result.errors, blocked: result.blocked}));
  }
})();
