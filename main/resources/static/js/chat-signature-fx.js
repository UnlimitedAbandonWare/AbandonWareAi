(function (root) {
  "use strict";

  const messageSelector = ".message.assistant";
  const blockSelector = "pre > code";
  const languageClass = /^(?:language|lang)-([a-zA-Z0-9_-]+)$/;
  const languages = {
    js: {
      keywords: "async await break case catch class const continue default do else export extends false finally for from function if import in let new null of return static super switch this throw true try typeof undefined var while yield",
      types: "Array BigInt Boolean Date Error Map Number Object Promise RegExp Set String Symbol",
      comment: String.raw`\/\/[^\r\n]*|\/\*[\s\S]*?(?:\*\/|$)`,
      string: String.raw`\x60(?:\\[\s\S]|[^\x60\\])*\x60`
    },
    python: {
      keywords: "and as assert async await break case class continue def del elif else except False finally for from global if import in is lambda match None nonlocal not or pass raise return True try while with yield",
      types: "bool bytes dict float frozenset int list object range set str tuple",
      comment: String.raw`#[^\r\n]*`,
      string: String.raw`"""[\s\S]*?"""|'''[\s\S]*?'''`
    },
    java: {
      keywords: "abstract break case catch class continue default do else enum extends false final finally for if implements import instanceof interface new null package private protected public record return static super switch synchronized this throw throws true try var void while",
      types: "boolean byte char double float int long short Boolean Integer List Map Object Set String",
      comment: String.raw`\/\/[^\r\n]*|\/\*[\s\S]*?(?:\*\/|$)`,
      string: String.raw`"""[\s\S]*?"""`
    },
    sql: {
      keywords: "alter and as asc between by case create delete desc distinct drop else end exists false from group having in inner insert into is join left like limit not null on or order outer right select set table then true union update values when where with",
      types: "bigint boolean char date decimal float int integer numeric real smallint text timestamp varchar",
      comment: String.raw`--[^\r\n]*|\/\*[\s\S]*?(?:\*\/|$)`,
      string: String.raw`'(?:''|[^'])*'|"(?:""|[^"])*"`
    }
  };
  const quoted = String.raw`"(?:\\[^\r\n]|[^"\\\r\n])*"|'(?:\\[^\r\n]|[^'\\\r\n])*'`;
  const number = String.raw`\b(?:0[xX][\da-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*(?:\.[\d_]+)?(?:[eE][+-]?[\d_]+)?)`;
  const installedPurifiers = new WeakSet();
  const attachedLogs = new WeakSet();

  for (const language of Object.values(languages)) {
    language.keywords = new Set(language.keywords.split(" "));
    language.types = new Set(language.types.split(" "));
    language.pattern = new RegExp(
      "(?<comment>" + language.comment + ")|(?<string>" + language.string + "|" + quoted +
      ")|(?<number>" + number + ")|(?<word>[$_a-zA-Z][$_a-zA-Z0-9]*)", "g"
    );
  }

  function tokenizeCodeLines(source, language = "") {
    const text = String(source ?? "");
    const name = String(language).toLowerCase();
    const key = name === "javascript" ? "js" : name === "py" ? "python" : name;
    const syntax = Object.hasOwn(languages, key) ? languages[key] : null;
    const lines = [[]];

    function append(kind, value) {
      const parts = value.split(/(\r\n|[\r\n])/);
      for (let i = 0; i < parts.length; i++) {
        if (parts[i]) lines[lines.length - 1].push({ kind, text: parts[i] });
        if (i % 2 === 1) lines.push([]);
      }
    }

    let offset = 0;
    if (syntax) {
      for (const match of text.matchAll(syntax.pattern)) {
        append("text", text.slice(offset, match.index));
        const { comment, string, number: digits, word } = match.groups;
        const identifier = key === "sql" ? word?.toLowerCase() : word;
        let kind = "text";
        if (comment) kind = "comment";
        else if (string) kind = "string";
        else if (digits) kind = "number";
        else if (syntax.keywords.has(identifier)) kind = "keyword";
        else if (syntax.types.has(identifier)) kind = "type";
        append(kind, match[0]);
        offset = match.index + match[0].length;
      }
    }
    append("text", text.slice(offset));
    return lines;
  }

  function isReady(message) {
    return message?.matches(messageSelector) && message.dataset.state === "ready";
  }

  function enhanceCopyButtons(message) {
    if (!isReady(message)) return;
    for (const code of message.querySelectorAll(blockSelector)) {
      const block = code.parentElement;
      const previous = block.previousElementSibling;
      if (previous?.matches(".awx-code-copy")) continue;
      // The answer renderer already supplies a clipboard action when available.
      if (previous?.matches('input[type="button"][data-tts-ignore]:not([data-answer-copy])')) {
        previous.classList.add("awx-code-copy");
        continue;
      }
      const button = message.ownerDocument.createElement("input");
      button.type = "button";
      button.className = "awx-code-copy";
      button.value = "코드 복사";
      button.setAttribute("aria-live", "polite");
      button.setAttribute("data-tts-ignore", "");
      button.addEventListener("click", async () => {
        try {
          await message.ownerDocument.defaultView.navigator.clipboard.writeText(code.textContent);
          button.value = "복사됨";
        } catch {
          button.value = "복사 실패";
        }
      });
      block.before(button);
    }
  }

  function decorateAnswerCodeBlocks(message) {
    if (!isReady(message) || message.dataset.awxFxApplied) return;
    const blocks = message.querySelectorAll(blockSelector);
    if (!blocks.length) return;
    const doc = message.ownerDocument;
    for (const code of blocks) {
      const language = [code, code.parentElement]
        .flatMap(node => (node.getAttribute("class") || "").split(/\s+/))
        .map(token => languageClass.exec(token)?.[1])
        .find(Boolean);
      const source = code.textContent;
      if (!language || source.length > 24000) continue;
      const tokens = tokenizeCodeLines(source, language).flat();
      if (tokens.every(token => token.kind === "text")) continue;

      const fragment = doc.createDocumentFragment();
      let plain = "";
      for (const token of tokens) {
        if (token.kind === "text") {
          plain += token.text;
          continue;
        }
        if (plain) fragment.appendChild(doc.createTextNode(plain));
        plain = "";
        const span = doc.createElement("span");
        span.className = "awx-code-" + token.kind;
        span.textContent = token.text;
        fragment.appendChild(span);
      }
      if (plain) fragment.appendChild(doc.createTextNode(plain));
      code.replaceChildren(fragment);
    }
    enhanceCopyButtons(message);
    message.dataset.awxFxApplied = "true";
  }

  function installLanguageHook(purifier) {
    if (typeof purifier?.addHook !== "function" || installedPurifiers.has(purifier)) return;
    purifier.addHook("uponSanitizeAttribute", (node, attribute) => {
      if (attribute.attrName !== "class" || !["code", "pre"].includes(node.localName)) return;
      const safe = attribute.attrValue.split(/\s+/).filter(token => languageClass.test(token)).join(" ");
      if (!safe) {
        attribute.keepAttr = false;
        return;
      }
      // DOMPurify's forceKeepAttr skips rewriting the original attribute.
      node.setAttribute("class", safe);
      attribute.attrValue = safe;
      attribute.forceKeepAttr = true;
    });
    installedPurifiers.add(purifier);
  }

  function attach() {
    installLanguageHook(root.DOMPurify);
    const log = root.document.getElementById("chatWindow");
    if (!log || typeof root.MutationObserver !== "function" || attachedLogs.has(log)) return;
    attachedLogs.add(log);
    const pending = new Set();
    let scheduled = false;

    function enqueue(message) {
      if (!isReady(message) || message.dataset.awxFxApplied) return;
      pending.add(message);
      if (scheduled) return;
      scheduled = true;
      root.setTimeout(() => {
        scheduled = false;
        for (const candidate of pending) {
          if (log.contains(candidate)) decorateAnswerCodeBlocks(candidate);
        }
        pending.clear();
      }, 32);
    }

    new root.MutationObserver(records => {
      for (const record of records) {
        const message = record.target.closest?.(messageSelector);
        if (message) {
          enqueue(message);
          continue;
        }
        if (record.type !== "childList") continue;
        for (const node of record.addedNodes) {
          if (node.nodeType !== 1) continue;
          enqueue(node.closest(messageSelector));
          node.querySelectorAll(messageSelector + '[data-state="ready"]').forEach(enqueue);
        }
      }
    }).observe(log, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-state"] });
    log.querySelectorAll(messageSelector + '[data-state="ready"]').forEach(enqueue);
  }

  const helpers = Object.freeze({ tokenizeCodeLines, decorateAnswerCodeBlocks, enhanceCopyButtons });
  if (typeof module === "object" && module.exports) module.exports = helpers;
  if (root?.document) {
    root.ChatSignatureFx = helpers;
    installLanguageHook(root.DOMPurify);
    if (root.document.readyState === "loading") {
      root.document.addEventListener("DOMContentLoaded", attach, { once: true });
    } else {
      attach();
    }
  }
})(typeof window === "undefined" ? null : window);
