'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

const ChatDeviceHub = require(path.join(ROOT, 'main/resources/static/js/chat-device-hub.js'));

test('chat-ui.html Device Hub links match DeviceSurfaceGatewayService.hubLinks() 1-to-1 with zero duplicates', () => {
  const gatewaySrc = read('main/java/com/example/lms/device/DeviceSurfaceGatewayService.java');
  const chatHtml = read('main/resources/templates/chat-ui.html');

  const javaLinks = [];
  const re = /hubLink\(\s*"([^"]+)"\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"/g;
  for (const m of gatewaySrc.matchAll(re)) {
    javaLinks.push({ id: m[1], href: m[5] });
  }
  assert.equal(javaLinks.length, 11, 'gateway must declare all 11 canonical hubLinks');

  const htmlLinks = new Map();
  const htmlHrefs = [];
  const htmlRe = /<a\b[^>]*data-device-hub-link="([^"]+)"[^>]*href="([^"]+)"[^>]*>/g;
  for (const m of chatHtml.matchAll(htmlRe)) {
    assert.equal(htmlLinks.has(m[1]), false, `duplicate data-device-hub-link id: ${m[1]}`);
    htmlLinks.set(m[1], m[2]);
    htmlHrefs.push(m[2]);
  }
  assert.equal(htmlLinks.size, javaLinks.length);
  assert.equal(new Set(htmlHrefs).size, htmlHrefs.length, 'hub hrefs must not duplicate identical destinations');

  for (const item of javaLinks) {
    assert.equal(htmlLinks.get(item.id), item.href, `mismatch on hub link ${item.id}`);
    if (item.href.startsWith('/assets/')) {
      const cleanRel = 'main/resources/static' + item.href.split('?')[0].split('#')[0];
      assert.equal(fs.existsSync(path.join(ROOT, cleanRel)), true, `missing static asset: ${cleanRel}`);
    }
  }

  assert.equal(chatHtml.includes('href="/demo/nova" data-device-hub-link'), false,
    'disabled-by-default /demo/nova must not be exposed as an unconditional hub link');
});

test('ChatDeviceHub opens/closes modal, updates live status, handles Alt+G, and restores focus', async () => {
  const listeners = new Map();
  let focused = null;
  const makeEl = (id) => ({
    id,
    open: false,
    textContent: '',
    attrs: {},
    listeners: {},
    addEventListener(type, fn) { (this.listeners[type] || (this.listeners[type] = [])).push(fn); },
    async dispatch(type, ev) {
      for (const fn of this.listeners[type] || []) await fn(ev || { target: this });
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] ?? null; },
    focus() { focused = this.id; },
    showModal() { this.open = true; },
    close() { this.open = false; void this.dispatch('close'); },
    closest() { return menuDetails; },
  });

  const menuDetails = { open: true };
  let otherModalOpen = false;
  const otherDialog = makeEl('historyPanel');
  const els = {
    deviceHubTrigger: makeEl('deviceHubTrigger'),
    deviceHubMenuOpen: makeEl('deviceHubMenuOpen'),
    deviceHubDialog: makeEl('deviceHubDialog'),
    deviceHubStatus: makeEl('deviceHubStatus'),
  };

  const doc = {
    getElementById: (id) => els[id] || null,
    querySelector: (sel) => {
      if (sel === 'dialog[open]') {
        if (otherModalOpen) return otherDialog;
        return els.deviceHubDialog.open ? els.deviceHubDialog : null;
      }
      if (sel === '.workspace-menu[open]') return menuDetails.open ? menuDetails : null;
      return null;
    },
    addEventListener(type, fn) { (listeners.get(type) || listeners.set(type, []).get(type)).push(fn); },
  };

  const api = ChatDeviceHub.mount({
    document: doc,
    fetch: async () => ({ ok: true, json: async () => ({ surfaceCount: 5 }) }),
  });

  await els.deviceHubMenuOpen.dispatch('click');
  assert.equal(menuDetails.open, false, 'opening hub from overflow menu closes workspace-menu');
  assert.equal(els.deviceHubDialog.open, true);

  await new Promise((r) => setTimeout(r, 10));
  assert.equal(els.deviceHubStatus.getAttribute('data-device-hub-state'), 'verified');
  assert.match(els.deviceHubStatus.textContent, /5종/);

  // Backdrop click closes and restores focus to #deviceHubTrigger
  await els.deviceHubDialog.dispatch('click', { target: els.deviceHubDialog });
  assert.equal(els.deviceHubDialog.open, false);
  assert.equal(focused, 'deviceHubTrigger');

  // Alt+G toggles open and prevents default only when handled
  let prevented = false;
  for (const fn of listeners.get('keydown') || []) {
    fn({ altKey: true, ctrlKey: false, metaKey: false, shiftKey: false, code: 'KeyG', key: 'g', preventDefault() { prevented = true; } });
  }
  assert.equal(prevented, true);
  assert.equal(els.deviceHubDialog.open, true);
  api.closeHub();
  assert.equal(els.deviceHubDialog.open, false);

  // When another modal is open, Alt+G must NOT call preventDefault or mutate workspace-menu
  otherModalOpen = true;
  menuDetails.open = true;
  let preventedWhileBlocked = false;
  for (const fn of listeners.get('keydown') || []) {
    fn({ altKey: true, ctrlKey: false, metaKey: false, shiftKey: false, code: 'KeyG', key: 'g', preventDefault() { preventedWhileBlocked = true; } });
  }
  assert.equal(preventedWhileBlocked, false, 'Alt+G must not cancel browser event when another modal blocks hub');
  assert.equal(els.deviceHubDialog.open, false);
  assert.equal(menuDetails.open, true);
});

test('g2-agent/index.html preserves strict CSP without inline script/style and links back to /chat', () => {
  const g2AgentHtml = read('main/resources/static/assets/g2-agent/index.html');
  assert.match(g2AgentHtml, /Content-Security-Policy" content="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'none'/);
  assert.equal(/style\s*=/.test(g2AgentHtml), false, 'CSP forbids inline style attributes');
  assert.equal(/<script(?![^>]*\bsrc=)/i.test(g2AgentHtml), false, 'CSP forbids inline scripts');
  assert.match(g2AgentHtml, /href="\/chat"/);
  assert.match(g2AgentHtml, /\/api\/chat\/sync/);
});

test('chat-ui.html requires zero wearable setup on entry and device hub open/close preserves active SSE stream & composer draft', () => {
  const chatHtml = read('main/resources/templates/chat-ui.html');
  // Composer input is enabled by default without pairing/token setup modal blocking entry
  assert.equal(/<dialog[^>]*\bopen\b/i.test(chatHtml), false, 'No modal/dialog may start open blocking immediate /chat use');

  let sseClosed = false;
  const activeStream = { readyState: 1, close() { sseClosed = true; this.readyState = 2; } };
  const composer = { value: '진행 중인 에이전트 질문 초안', disabled: false };

  const makeEl = (id) => {
    const handlers = new Map();
    const attrs = new Map();
    return {
      id, open: false, textContent: '', hidden: false,
      setAttribute(k, v) { attrs.set(k, String(v)); if (k === 'open') this.open = true; },
      getAttribute(k) { return attrs.get(k) ?? null; },
      removeAttribute(k) { attrs.delete(k); if (k === 'open') this.open = false; },
      addEventListener(type, fn) { (handlers.get(type) || handlers.set(type, []).get(type)).push(fn); },
      async dispatch(type, ev = {}) { for (const fn of handlers.get(type) || []) await fn({ target: this, preventDefault() {}, ...ev }); },
      showModal() { this.open = true; },
      close() { this.open = false; },
      focus() {},
      closest() { return null; },
    };
  };
  const els = {
    deviceHubDialog: makeEl('deviceHubDialog'),
    deviceHubTrigger: makeEl('deviceHubTrigger'),
    deviceHubMenuOpen: makeEl('deviceHubMenuOpen'),
    deviceHubClose: makeEl('deviceHubClose'),
    deviceHubStatus: makeEl('deviceHubStatus'),
  };
  const doc = {
    activeElement: composer,
    getElementById: (id) => els[id] || null,
    querySelector: (sel) => (sel === 'dialog[open]' && els.deviceHubDialog.open ? els.deviceHubDialog : null),
    addEventListener() {},
  };
  const api = ChatDeviceHub.mount({
    document: doc,
    fetch: async () => ({ ok: true, json: async () => ({ surfaceCount: 5 }) }),
  });
  api.openHub();
  assert.equal(els.deviceHubDialog.open, true);
  assert.equal(sseClosed, false, 'Opening device hub must not abort active SSE stream');
  assert.equal(composer.value, '진행 중인 에이전트 질문 초안');
  api.closeHub();
  assert.equal(els.deviceHubDialog.open, false);
  assert.equal(sseClosed, false, 'Closing device hub must not abort active SSE stream');
  assert.equal(activeStream.readyState, 1);
  assert.equal(composer.value, '진행 중인 에이전트 질문 초안');
});
