/* Only guard-approved assistant text belongs here; run/session state stays in chat.js. */
(function (root) {
  "use strict";
  const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function safeLink(value, base) {
    if (!value || !String(value).trim()) return null;
    try {
      const url = new URL(String(value || ""), base);
      return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url.href : null;
    } catch { return null; }
  }

  function markSummaryLead(fragment) {
    const heading = fragment.firstElementChild;
    const paragraph = heading?.nextElementSibling;
    const continuation = paragraph?.nextElementSibling;
    if (heading?.matches("h1,h2,h3") && /^(?:핵심(?:\s*요약)?|요약|결론|summary|key takeaway|conclusion)\s*[:：]?$/iu.test(heading.textContent.trim())
        && paragraph?.matches("p") && continuation?.matches("p,h1,h2,h3,ul,ol,pre,table,blockquote")) {
      paragraph.setAttribute("data-answer-lead", "");
    }
  }

  function addCodeCopyButtons(fragment, doc) {
    const clipboard = root.navigator?.clipboard;
    if (typeof clipboard?.writeText !== "function") return;
    for (const block of fragment.querySelectorAll("pre")) {
      const code = block.querySelector("code");
      if (!code) continue;
      const button = doc.createElement("input");
      button.type = "button";
      button.style.minHeight = "44px";
      button.value = "코드 복사";
      button.setAttribute("aria-live", "polite");
      button.setAttribute("data-tts-ignore", "");
      button.addEventListener("click", async () => {
        try {
          await clipboard.writeText(code.textContent);
          button.value = "복사됨";
        } catch {
          button.value = "복사 실패";
        }
      });
      block.before(button);
    }
  }

  function addAnswerCopyButton(target, source) {
    const clipboard = root.navigator?.clipboard;
    if (typeof clipboard?.writeText !== "function" || !source.trim()) return;
    const copy = target.ownerDocument.createElement("input");
    copy.type = "button";
    copy.value = "답변 복사";
    copy.dataset.answerCopy = "";
    copy.setAttribute("data-tts-ignore", "");
    copy.setAttribute("aria-live", "polite");
    copy.addEventListener("click", async () => {
      try {
        await clipboard.writeText(source);
        copy.value = "복사됨";
      } catch {
        copy.value = "복사 실패";
      }
    });
    target.appendChild(copy);
  }

  const presentationHeadings = new Map([
    ["프로필", "profile"], ["profile", "profile"], ["기본 정보", "profile"],
    ["비교", "comparison"], ["핵심 차이", "comparison"], ["comparison", "comparison"],
    ["작동 흐름", "flow"], ["실행 흐름", "flow"], ["how it works", "flow"], ["execution flow", "flow"],
    ["인물 관계", "relations"], ["관계", "relations"], ["relationships", "relations"],
    ["수치 비교", "chart"], ["측정값 비교", "chart"], ["measured comparison", "chart"]
  ]);
  const tableHeaders = {
    relations: ["출발|from", "관계|relationship", "대상|to", "근거|source"],
    chart: ["항목|item", "값|value", "단위|unit", "근거|source"]
  };

  function headingType(heading) {
    return presentationHeadings.get(heading.textContent.trim().toLowerCase().replace(/\s*[:：]$/, ""));
  }

  function evidenceLinks(doc, evidence) {
    const result = new Map();
    const conflicts = new Set();
    for (const source of (Array.isArray(evidence) ? evidence.slice(0, 60) : [])) {
      const href = safeLink(source?.source, doc.baseURI);
      if (!href || !/^https?:\/\//i.test(source.source) || !/^[WVD][1-9]\d{0,3}$/.test(source.marker)) continue;
      if (conflicts.has(source.marker)) continue;
      if (result.has(source.marker) && result.get(source.marker) !== href) {
        result.delete(source.marker);
        conflicts.add(source.marker);
      } else {
        result.set(source.marker, href);
      }
    }
    return result;
  }

  function supportedRow(row, links) {
    return [...row.cells[3].querySelectorAll("a[href]")].some(anchor =>
      links.get(anchor.textContent.trim().replace(/^\[|\]$/g, "")) === anchor.href);
  }

  function evidenceTable(table, type, links) {
    const columns = Array.from(table.tHead?.rows[0]?.cells || [], cell => cell.textContent.trim().toLowerCase());
    if (columns.length !== 4 || !tableHeaders[type].every((options, i) => options.split("|").includes(columns[i])))
      return [];
    const rows = Array.from(table.tBodies[0]?.rows || []);
    if (!rows.length || rows.length > 10 || rows.some(row => row.cells.length !== 4
        || [...row.cells].slice(0, 3).some(cell => !cell.textContent.trim() || cell.textContent.length > 140)
        || !supportedRow(row, links))) return [];
    return rows;
  }

  function addChart(table, rows) {
    if (rows.length < 2) return false;
    const units = new Set(rows.map(row => row.cells[2].textContent.trim()));
    if (units.size !== 1 || !/^[\p{L}%°μµ$€₩¥/·²³][\p{L}\p{N}%°μµ$€₩¥/·²³ -]{0,15}$/u.test([...units][0]))
      return false;
    const strings = rows.map(row => row.cells[1].textContent.trim());
    if (strings.some(value => !/^(?:0|[1-9]\d{0,11})(?:\.\d{1,6})?$/.test(value))) return false;
    const values = strings.map(Number);
    const max = Math.max(...values);
    if (!max) return false;
    rows.forEach((row, index) => {
      const bar = table.ownerDocument.createElement("span");
      bar.className = "answer-chart-bar";
      bar.setAttribute("role", "presentation");
      bar.setAttribute("aria-hidden", "true");
      bar.style.setProperty("--answer-bar", (values[index] / max * 100) + "%");
      row.cells[1].append(bar);
    });
    return true;
  }

  function enhanceTable(table, type, links, approved) {
    if (!table?.matches("table") || table.hasAttribute("data-answer-visual")) return;
    if (type === "chart" || type === "relations") {
      if (!approved) return;
      const rows = evidenceTable(table, type, links);
      if (!rows.length || (type === "chart" && !addChart(table, rows))) return;
    }
    if (type === "profile" && table.tHead?.rows[0]?.cells.length !== 2) return;
    table.dataset.answerVisual = type;
    const frame = table.ownerDocument.createElement("div");
    frame.className = "answer-visual-table-frame";
    table.before(frame);
    frame.append(table);
  }

  function enhance(target, metadata = {}) {
    if (!target?.classList.contains("chat-answer-body")) return;
    const facts = metadata?.executionTrace?.facts;
    const links = evidenceLinks(target.ownerDocument, metadata?.evidence);
    for (const heading of target.querySelectorAll(":scope > h1, :scope > h2, :scope > h3, :scope > h4")) {
      const type = headingType(heading);
      if (!type) continue;
      const block = heading.nextElementSibling;
      if (type === "flow") {
        if (block?.matches("ol") && block.children.length >= 2 && block.children.length <= 10)
          block.dataset.answerVisual = type;
      } else {
        enhanceTable(block, type, links, facts?.["finalAnswer.releaseStatus"] === "APPROVE");
      }
    }
    if (facts?.["finalAnswer.releaseReason"] === "published_character_excerpt"
        && !target.querySelector(":scope > [data-answer-provenance]")) {
      const label = target.ownerDocument.createElement("p");
      label.dataset.answerProvenance = "";
      label.dataset.ttsIgnore = "";
      label.textContent = "공개 참고자료 발췌";
      target.prepend(label);
    }
  }

  function createAnswerParser(mathPlaceholder) {
    const mathToken = (raw, tex, display) => ({ type: display ? "answerBlockMath" : "answerInlineMath", raw, tex, display });
    const parser = new root.marked.Marked({ gfm: true, breaks: true, async: false });
    parser.use({
      extensions: [{
        name: "answerBlockMath", level: "block",
        start(src) {
          // Keep inline escapes intact. A backslash math delimiter starts a block only on its own line.
          const index = src.search(/\$\$|\r?\n(?=\\\[)/);
          return index < 0 ? undefined : index;
        },
        tokenizer(src) {
          const match = /^(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])[ \t]*(?:\n|$)/.exec(src);
          if (!match) return undefined;
          const tex = match[1] ?? match[2];
          // Leave an intervening Markdown fence to the block lexer.
          if (/\n {0,3}(?:`{3,}[^`\n]*|~{3,}[^\n]*)(?=\n|$)/.test(tex)) return undefined;
          return mathToken(match[0], tex, true);
        },
        renderer: mathPlaceholder
      }, {
        name: "answerInlineMath", level: "inline",
        start(src) { const index = src.search(/\$(?!\$)|\\\(/); return index < 0 ? undefined : index; },
        tokenizer(src) {
          const match = /^(?:\$(?!\$)([^\n$]+?)\$(?![$\d])|\\\(([^\n]+?)\\\))/.exec(src);
          return match ? mathToken(match[0], match[1] ?? match[2], false) : undefined;
        },
        renderer: mathPlaceholder
      }, {
        name: "answerPaddedStrong", level: "inline",
        start(src) {
          const index = src.search(/\*\*[ \t]+(?:[^*\r\n]+?)\*\*/);
          return index < 0 ? undefined : index;
        },
        tokenizer(src) {
          const match = /^\*\*[ \t]+([^*`\r\n]+?)[ \t]+\*\*(?!\*)/.exec(src);
          if (!match) return undefined;
          const text = match[1].trim();
          return text ? { type: "answerPaddedStrong", raw: match[0], tokens: this.lexer.inlineTokens(text) } : undefined;
        },
        renderer(token) { return '<strong>' + this.parser.parseInline(token.tokens) + '</strong>'; }
      }, {
        name: "answerCjkBoundaryStrong", level: "inline",
        start(src) {
          const re = /\*\*(?![\s*])(`[^`\r\n]+`|(?:[^\r\n*`\\]|\*(?!\*))+?[\p{P}\p{S}])\*\*(?=[\p{L}\p{N}])/gu;
          let m;
          while ((m = re.exec(src))) {
            let backslashes = 0;
            for (let i = m.index - 1; i >= 0 && src[i] === "\\"; i -= 1) backslashes += 1;
            if (backslashes % 2 === 0) return m.index;
          }
          return undefined;
        },
        tokenizer(src) {
          const match = /^\*\*(?![\s*])(`[^`\r\n]+`|(?:[^\r\n*`\\]|\*(?!\*))+?[\p{P}\p{S}])\*\*(?=[\p{L}\p{N}])/u.exec(src);
          if (!match) return undefined;
          const text = match[1];
          return text ? { type: "answerCjkBoundaryStrong", raw: match[0], tokens: this.lexer.inlineTokens(text) } : undefined;
        },
        renderer(token) { return '<strong>' + this.parser.parseInline(token.tokens) + '</strong>'; }
      }]
    });
    return parser;
  }

  function render(target, value) {
    const source = String(value ?? "");
    const doc = target.ownerDocument;
    delete target.dataset.answerDensity;
    // Rendering support must never turn a readable answer into an empty/error bubble.
    if (!root.marked?.Marked || !root.DOMPurify?.sanitize || source.length > 200000) {
      target.textContent = source;
      return { mode: "plain" };
    }
    const math = [];
    const mathPlaceholder = token => {
      const index = math.push(token) - 1;
      return '<span data-chat-math="' + index + '"></span>';
    };
    try {
      const parser = createAnswerParser(mathPlaceholder);
      parser.use({
        renderer: {
          html(token) {
            const raw = token.text || token.raw || "";
            return /^<!--[\s\S]*-->$/.test(raw.trim()) ? "" : '<span data-chat-citation-literal>' + escapeHtml(raw) + '</span>';
          },
          text(token) {
            if (token.type === "escape" && (token.text === "[" || token.text === "]")) {
              return '<span data-chat-citation-literal>' + token.text + '</span>';
            }
            return false;
          },
          image(token) {
            // A model-produced URL must not cause an automatic remote image request.
            const label = "이미지: " + (token.text || "링크");
            const href = safeLink(token.href, doc.baseURI);
            return href ? '<a href="' + escapeHtml(href) + '">' + escapeHtml(label) + '</a>' : escapeHtml(label);
          }
        }
      });
      const fragment = root.DOMPurify.sanitize(parser.parse(source), {
        RETURN_DOM_FRAGMENT: true,
        ALLOWED_TAGS: ["p", "br", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em",
          "del", "blockquote", "ul", "ol", "li", "pre", "code", "a", "hr",
          "table", "thead", "tbody", "tr", "th", "td", "span"],
        ALLOWED_ATTR: ["href", "title", "start", "align", "data-chat-math", "data-chat-citation-literal"],
        ALLOW_DATA_ATTR: false
      });
      for (const anchor of fragment.querySelectorAll("a")) {
        const href = safeLink(anchor.getAttribute("href"), doc.baseURI);
        if (href) {
          anchor.setAttribute("href", href);
          anchor.setAttribute("rel", "noopener noreferrer");
          anchor.setAttribute("target", "_blank");
        } else {
          anchor.removeAttribute("href");
        }
      }
      for (const placeholder of fragment.querySelectorAll("[data-chat-math]")) {
        const token = math[Number(placeholder.getAttribute("data-chat-math"))];
        placeholder.removeAttribute("data-chat-math");
        if (!token) { placeholder.remove(); continue; }
        placeholder.className = token.display ? "answer-math-display" : "answer-math-inline";
        if (!root.katex?.renderToString || token.tex.length > 4096) {
          placeholder.textContent = token.raw;
          continue;
        }
        try {
          const rendered = root.katex.renderToString(token.tex, {
            displayMode: token.display, output: "mathml", throwOnError: true,
            trust: false, strict: "error", maxExpand: 200, maxSize: 10,
            macros: Object.create(null), globalGroup: false
          });
          placeholder.replaceChildren(root.DOMPurify.sanitize(rendered, {
            RETURN_DOM_FRAGMENT: true,
            USE_PROFILES: { html: true, mathMl: true },
            FORBID_TAGS: ["img", "a", "svg", "style", "script", "iframe"],
            FORBID_ATTR: ["href", "src", "xlink:href", "style"]
          }));
        } catch {
          placeholder.textContent = token.raw;
        }
      }
      const blocks = [...fragment.children];
      if (blocks.length === 1 && blocks[0].matches("p") && blocks[0].textContent.trim().length <= 180
          && !blocks[0].querySelector("br,.answer-math-display")) target.dataset.answerDensity = "compact";
      markSummaryLead(fragment);
      addCodeCopyButtons(fragment, doc);
      target.replaceChildren(fragment);
      target.classList.add("chat-answer-body");
      addAnswerCopyButton(target, source);
      return { mode: "markdown" };
    } catch {
      target.textContent = source;
      return { mode: "plain" };
    }
  }
  function replaceChildrenReusingStablePrefix(target, fragment) {
    const nextNodes = Array.from(fragment.childNodes);
    const currentNodes = Array.from(target.childNodes);
    let keep = 0;
    while (keep < currentNodes.length && keep < nextNodes.length
        && currentNodes[keep].isEqualNode(nextNodes[keep])) keep += 1;
    for (let index = currentNodes.length - 1; index >= keep; index -= 1) currentNodes[index].remove();
    if (keep >= nextNodes.length) return;
    const tail = target.ownerDocument.createDocumentFragment();
    for (const node of nextNodes.slice(keep)) tail.append(node);
    target.append(tail);
  }

  function closeUnfinishedCodeFence(source) {
    const text = String(source ?? "");
    const lines = text.split(/\r\n|\r|\n/);
    let openChar = "";
    let openLen = 0;
    for (const line of lines) {
      const match = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
      if (!match) continue;
      const marker = match[1];
      const ch = marker[0];
      const tail = match[2];
      if (!openChar) {
        if (ch === "`" && tail.includes("`")) continue;
        openChar = ch;
        openLen = marker.length;
      } else if (ch === openChar && marker.length >= openLen && /^[ \t]*$/.test(tail)) {
        openChar = "";
        openLen = 0;
      }
    }
    if (!openChar) return text;
    return text + "\n" + openChar.repeat(openLen);
  }

  function renderStreaming(target, value) {
    const source = String(value ?? "");
    if (!target) return { mode: "plain" };
    delete target.dataset.answerDensity;
    if (!root.marked?.Marked || !root.DOMPurify?.sanitize || source.length > 100000) {
      target.textContent = source;
      return { mode: "plain" };
    }
    try {
      const parser = new root.marked.Marked({ gfm: true, breaks: true, async: false });
      parser.use({
        renderer: {
          html(token) {
            const raw = token.text || token.raw || "";
            return /^<!--[\s\S]*-->$/.test(raw.trim()) ? "" : escapeHtml(raw);
          },
          image(token) {
            const label = "이미지: " + (token.text || "링크");
            const href = safeLink(token.href, target.ownerDocument?.baseURI);
            return href ? '<a href="' + escapeHtml(href) + '">' + escapeHtml(label) + "</a>" : escapeHtml(label);
          }
        }
      });
      const fragment = root.DOMPurify.sanitize(parser.parse(closeUnfinishedCodeFence(source)), {
        RETURN_DOM_FRAGMENT: true,
        ALLOWED_TAGS: ["p", "br", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em",
          "del", "blockquote", "ul", "ol", "li", "pre", "code", "a", "hr",
          "table", "thead", "tbody", "tr", "th", "td", "span"],
        ALLOWED_ATTR: ["href", "title", "start", "align"],
        ALLOW_DATA_ATTR: false
      });
      for (const anchor of fragment.querySelectorAll("a")) {
        const href = safeLink(anchor.getAttribute("href"), target.ownerDocument?.baseURI);
        if (href) {
          anchor.setAttribute("href", href);
          anchor.setAttribute("rel", "noopener noreferrer");
          anchor.setAttribute("target", "_blank");
        } else {
          anchor.removeAttribute("href");
        }
      }
      replaceChildrenReusingStablePrefix(target, fragment);
      target.classList.add("chat-answer-body");
      return { mode: "markdown-streaming" };
    } catch {
      target.textContent = source;
      return { mode: "plain" };
    }
  }

  root.ChatAnswerRenderer = Object.freeze({
    render, renderStreaming, enhance, lex: source => createAnswerParser().lexer(source)
  });
})(typeof globalThis !== "undefined" ? globalThis : this);

