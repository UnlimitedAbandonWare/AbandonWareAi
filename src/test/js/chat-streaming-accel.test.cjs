const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

test("ChatAnswerRenderer.renderStreaming handles unfinished code fences and Korean markdown safely", () => {
  const rendererPath = path.resolve(__dirname, "../../../main/resources/static/js/chat-answer-renderer.js");
  const code = fs.readFileSync(rendererPath, "utf8");
  let capturedMarkdown = "";

  const sandbox = {
    globalThis: {},
    URL,
    marked: {
      Marked: class {
        use() {}
        parse(src) {
          capturedMarkdown = src;
          return `<pre><code>${src}</code></pre>`;
        }
      }
    },
    DOMPurify: {
      sanitize(html) {
        return {
          childNodes: [{ textContent: html, isEqualNode(other) { return other.textContent === html; } }],
          querySelectorAll() { return []; },
          textContent: html
        };
      }
    }
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(code, sandbox);

  const renderer = sandbox.ChatAnswerRenderer;
  assert.equal(typeof renderer.render, "function");
  assert.equal(typeof renderer.renderStreaming, "function");
  assert.equal(typeof renderer.enhance, "function");

  const classes = new Set();
  const target = {
    dataset: {},
    childNodes: [],
    ownerDocument: {
      baseURI: "https://abandonwareai.kro.kr/chat",
      createDocumentFragment() {
        return { childNodes: [], append(node) { this.childNodes.push(node); } };
      }
    },
    classList: { add(c) { classes.add(c); } },
    append(fragment) {
      for (const node of fragment.childNodes) {
        this.childNodes.push(node);
        node.remove = () => this.childNodes.splice(this.childNodes.indexOf(node), 1);
      }
    }
  };

  const res = renderer.renderStreaming(target, "한국어 스트리밍 안내\n```java\nSystem.out.println(1);");
  assert.equal(res.mode, "markdown-streaming");
  assert.equal(target.childNodes.length, 1);
  assert.match(target.childNodes[0].textContent, /한국어 스트리밍 안내/);
  assert.ok(capturedMarkdown.endsWith("\n```"), "Unclosed fence should be auto-closed while streaming");
  assert.ok(classes.has("chat-answer-body"));

  renderer.renderStreaming(target, "중첩 펜스 안내\n````markdown\n```js\nconsole.log(1);\n```");
  assert.ok(capturedMarkdown.endsWith("\n````"), "Unclosed 4-backtick outer fence should close with 4 backticks");

  renderer.renderStreaming(target, "완결 펜스 안내\n~~~python\nprint(1)\n~~~\n본문 계속");
  assert.ok(capturedMarkdown.endsWith("본문 계속"), "Closed tilde fence should not append extra fence");
  assert.equal(target.childNodes.length, 1);
  assert.match(target.childNodes[0].textContent, /본문 계속/);

  renderer.renderStreaming(target, "CR 펜스 안내\r```py\rx = 1");
  assert.ok(capturedMarkdown.endsWith("\n```"), "CR-only unfinished fence should auto-close cleanly");
});
