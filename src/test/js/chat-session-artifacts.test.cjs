const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const artifactsModule = require(path.resolve(
  __dirname,
  "../../../main/resources/static/js/chat-session-artifacts.js"
));

class MiniNode {
  constructor(doc, tag) {
    this.ownerDocument = doc;
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.textContent = "";
    this.value = "";
    this.disabled = false;
    this.open = false;
    this.focused = false;
  }
  setAttribute(k, v) {
    this.attributes[k] = String(v);
  }
  getAttribute(k) {
    return Object.hasOwn(this.attributes, k) ? this.attributes[k] : null;
  }
  appendChild(child) {
    this.children.push(child);
    return child;
  }
  replaceChildren(...nodes) {
    this.children = [...nodes];
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  click() {
    for (const fn of this.listeners.click || []) fn();
  }
  focus() {
    this.focused = true;
  }
  querySelector(sel) {
    for (const c of this.children) {
      if (sel.startsWith("[") && sel.endsWith("]")) {
        const attr = sel.slice(1, -1);
        if (c.getAttribute(attr) !== null) return c;
      }
      const sub = c.querySelector(sel);
      if (sub) return sub;
    }
    return null;
  }
}

test("open panel discards the previous session and refreshes after an answer", async () => {
  const doc = createDoc();
  const events = {};
  doc.addEventListener = (name, fn) => { events[name] = fn; };
  let session = "101";
  const pending = [];
  const handle = artifactsModule.bind({
    document: doc, getCurrentSessionId: () => session,
    fetch: url => new Promise(resolve => pending.push({ url, resolve }))
  });
  const finish = (index, id) => pending[index].resolve({
    ok: true, json: async () => ({ items: [{ artifactId: id, kind: "tool-artifact" }] })
  });
  doc.panel.open = true;
  const old = handle.load();
  session = "102";
  events["brain-state:session"]();
  assert.match(pending[1].url, /sessions\/102\//);
  finish(1, "new");
  await new Promise(resolve => setImmediate(resolve));
  finish(0, "old");
  assert.deepEqual(await old, []);
  assert.equal(doc.listNode.children[0].getAttribute("data-artifact-id"), "new");
  events["brain-state:answer"]();
  assert.equal(pending.length, 3);
  session = "";
  events["brain-state:session"]();
  finish(2, "late");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(doc.listNode.children.length, 0);
  doc.panel.open = false;
  events["brain-state:answer"]();
  assert.equal(pending.length, 3);
});

function createDoc() {
  const doc = {
    root: null,
    createElement(tag) {
      return new MiniNode(doc, tag);
    },
    querySelector(sel) {
      if (sel === "[data-session-artifacts]") return doc.panel;
      return doc.panel.querySelector(sel);
    }
  };
  doc.panel = new MiniNode(doc, "details");
  doc.panel.setAttribute("data-session-artifacts", "");
  doc.refreshBtn = doc.panel.appendChild(new MiniNode(doc, "button"));
  doc.refreshBtn.setAttribute("data-session-artifacts-refresh", "");
  doc.statusNode = doc.panel.appendChild(new MiniNode(doc, "p"));
  doc.statusNode.setAttribute("data-session-artifacts-status", "");
  doc.listNode = doc.panel.appendChild(new MiniNode(doc, "div"));
  doc.listNode.setAttribute("data-session-artifacts-list", "");
  doc.composer = new MiniNode(doc, "textarea");
  return doc;
}

test("session artifact panel loads session-owned artifacts and inserts reuse reference into composer", async () => {
  const doc = createDoc();
  let sessionId = "101";
  const requestedUrls = [];
  const fakeFetch = async (url) => {
    requestedUrls.push(url);
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          schemaVersion: "awx.chat-session-artifacts.v1",
          sessionId: "101",
          count: 2,
          items: [
            {
              artifactId: "a1b2c3d4e5f6",
              kind: "tool-artifact",
              family: "tool-response",
              purpose: "web.search",
              status: "OK",
              sourceVersion: "ed8378a4ab86",
              sizeBytes: 6144,
              viewUrl: "/api/chat/sessions/101/artifacts/tool-response/a1b2c3d4e5f6",
              exportUrl: "/api/chat/sessions/101/artifacts/tool-response/a1b2c3d4e5f6?download=true",
              reuseSummary: "도구 실행 산출물 (web.search, 6144 B)"
            },
            {
              artifactId: "snap_turn_1",
              kind: "trace-bundle",
              family: "answer-trace",
              purpose: "답변 실행 트레이스 번들",
              status: "RING_AND_DURABLE",
              viewUrl: "/api/chat/sessions/101/traces/snap_turn_1/html",
              exportUrl: "/api/chat/sessions/101/traces/snap_turn_1/html?format=bundle",
              reuseSummary: "모델=gpt-6.2-sol · 경로=LITE_RAG · 인용근거=2"
            }
          ]
        };
      }
    };
  };

  const handle = artifactsModule.bind({
    getCurrentSessionId: () => sessionId,
    getComposerInput: () => doc.composer,
    document: doc,
    fetch: fakeFetch
  });

  assert.ok(handle);
  const items = await handle.load();
  assert.equal(items.length, 2);
  assert.equal(requestedUrls[0], "/api/chat/sessions/101/artifacts?limit=25");
  assert.equal(doc.listNode.children.length, 2);

  // Trigger "질문창에 재사용" click on first artifact card
  const firstActions = doc.listNode.children[0].children[2];
  const reuseBtn = firstActions.children[0];
  const dialog = { open: true, close() { this.open = false; } };
  doc.panel.closest = sel => sel === 'dialog' ? dialog : null;
  doc.composer.focus = () => { doc.composer.focused = !dialog.open; };
  doc.composer.disabled = true;
  reuseBtn.click();
  assert.equal(dialog.open, true);
  doc.composer.disabled = false;
  reuseBtn.click();

  assert.equal(dialog.open, false);
  assert.equal(doc.composer.focused, true);
  assert.match(doc.composer.value, /a1b2c3d4e5f6/);
  assert.match(doc.composer.value, /web\.search/);

  // Missing session id resets list without network call
  sessionId = "";
  const emptyItems = await handle.load();
  assert.equal(emptyItems.length, 0);
  assert.equal(doc.listNode.children.length, 0);
  assert.equal(requestedUrls.length, 1);
});
