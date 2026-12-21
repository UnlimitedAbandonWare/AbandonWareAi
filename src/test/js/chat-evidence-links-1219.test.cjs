"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const test = require("node:test");
const { create } = require("../../../main/resources/static/js/chat-evidence-graph.js");
const marked = require("../../../main/resources/static/js/vendor/chat/marked-18.0.14.min.js");

const fixtureSource = fs.readFileSync(require.resolve("./chat-evidence-graph-ux.test.cjs"), "utf8");
const fixture = vm.runInNewContext(fixtureSource.slice(0, fixtureSource.indexOf('\ntest(')) +
  "\n({ createDocument, addAnswer, finalizeEvidence })", { require, __dirname, assert, URL, setTimeout, clearTimeout });
const chat = fs.readFileSync("main/resources/static/js/chat.js", "utf8");
const citationCode = chat.slice(chat.indexOf("\nfunction citedEvidenceMarkersFromText("),
  chat.indexOf("\nfunction evidenceAnswerTextIndex("));
const browser = vm.createContext({ marked, window: {}, evidenceMarker: row => row.marker, evidenceUrl: row => row.source });
vm.runInContext(fs.readFileSync("main/resources/static/js/chat-answer-renderer.js", "utf8"), browser);
browser.window.ChatAnswerRenderer = browser.ChatAnswerRenderer;
vm.runInContext(citationCode, browser);

const evidence = [
  { marker: "W1", title: "First", source: "https://example.test/a" },
  { marker: "W2", title: "Second", source: "https://example.test/b" }
];
const prose = "자료 A의 안내입니다. [W1]";
const fence = String.fromCharCode(96).repeat(3);
for (const [caseId, example] of [
  ["C01", `${fence}text\n[W2]\n[W1]\n${fence}`],
  ["C07", "$x[W2]$"],
  ["C14", "$$\nx[W2]\n$$"],
  ["unclosed fence", `${fence}text\n[W2]`],
  ["image", "![See [W2]](https://example.test/image.png)"],
  ["appendix", "### References\n- [W2]"]
]) {
  test(`${caseId} text-only final and restored display count only body citations`, () => {
    const raw = `${prose}\n\n${example}`;
    for (const restored of [false, true]) {
      const document = fixture.createDocument();
      const graph = create({ document, lexAnswer: browser.ChatAnswerRenderer.lex,
        fallbackCitations: (source, rows) => browser.citedEvidenceMarkersFromText(source, rows, false) });
      const { answer, body } = fixture.addAnswer(document, raw);
      answer.dataset.sessionId = "44";
      answer.dataset.turnId = "901";
      const view = restored
        ? graph.restore(answer, { sessionId: 44, turnId: 901, evidence, answerText: raw })
        : fixture.finalizeEvidence(graph, answer, evidence, raw);
      assert.deepEqual(view.sources.map(row => [row.marker, row.cited, row.verifiedSupport]),
        [["W1", true, null], ["W2", false, null]]);
      assert.equal(body.textContent, raw);
      assert.equal(body.querySelector('[data-role="inline-citation"]'), null);
    }
    assert.deepEqual([...browser.citedEvidenceMarkersFromText(raw, evidence, false)], ["W1"]);
  });
}

test("a literal fallback never approves a link from Markdown text", () => {
  assert.deepEqual([...browser.citedEvidenceMarkersFromText("[W1](https://example.test/a)", evidence, false)], []);
  assert.deepEqual([...browser.citedEvidenceMarkersFromText(`${prose}\n\n[W2](https://example.test/a)`,
    evidence, false)], ["W1"]);
});

test("attachment projection carries only the public locator, even for archive members", () => {
  const document = fixture.createDocument();
  const graph = create({ document });
  const { answer } = fixture.addAnswer(document, prose);
  const locators = ["page 8", "P8", "private/member.json#L8-9:3-12 json:/internal/key", "chunk:2", "C:/private/internal.md"];
  const rows = locators.map((locator, i) => ({ marker: `W${i + 1}`, title: `Source ${i + 1}`,
    attachment: { filename: "notes.pdf", revision: i + 1, locator } }));
  const view = fixture.finalizeEvidence(graph, answer, rows, prose);
  assert.deepEqual(view.sources.map(row => row.locator), ["page 8", "P8", "L8-9:3-12", "chunk:2", "UNKNOWN"]);
});

test("streaming text refresh does not run the final-answer lexer", () => {
  const old = browser.window.ChatAnswerRenderer;
  let calls = 0;
  browser.window.ChatAnswerRenderer = { lex: source => { calls++; return old.lex(source); } };
  try {
    assert.deepEqual([...browser.citedEvidenceMarkersFromText(prose, evidence, false, { streaming: true })], ["W1"]);
    assert.deepEqual([...browser.citedEvidenceMarkersFromText(`${prose}\n\n$$\n[W2]`,
      evidence, false, { streaming: true })], []);
    assert.equal(calls, 0);
  } finally {
    browser.window.ChatAnswerRenderer = old;
  }
});
