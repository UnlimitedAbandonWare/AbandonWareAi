(function (root) {
  "use strict";

  const STORAGE_KEY = "awx.chat.commandPalette.theme";
  const THEME_ATTRIBUTE = "data-chat-command-theme";
  const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";
  const DESIGN_LAB_SELECTORS = Object.freeze([
    "#designLabTrigger",
    "[data-design-lab-launcher]",
    '[data-menu-action="open-design-lab"]',
    'a[href*="/assets/chat-lab/"]',
    'a[href*="design-lab"]'
  ]);
  const SEARCH_MODES = Object.freeze([
    ["AUTO", "자동 검색", "필요할 때만 웹 근거 보완"],
    ["OFF", "검색 끄기", "웹 검색 없이 답변 · 지식 자료 설정은 유지"],
    ["FORCE_LIGHT", "빠른 검색", "짧은 웹 검색을 항상 수행"],
    ["FORCE_DEEP", "깊은 검색", "추가 근거까지 확인"]
  ]);
  const THEMES = Object.freeze({
    system: { title: "테마: 시스템", keywords: "theme system auto 자동 기본" },
    light: { title: "테마: 라이트", keywords: "theme light 밝은" },
    dark: { title: "테마: 다크", keywords: "theme dark 어두운" },
    contrast: { title: "테마: 고대비", keywords: "theme contrast high 고대비 접근성" }
  });
  const installedDocuments = new WeakMap();
  let paletteSequence = 0;

  function normalizeQuery(value) {
    return String(value ?? "").toLowerCase().trim().replace(/\s+/g, " ");
  }

  function isSubsequence(needle, haystack) {
    if (!needle) return true;
    let offset = 0;
    for (const character of haystack) {
      if (character === needle[offset]) offset += 1;
      if (offset === needle.length) return true;
    }
    return false;
  }

  function commandText(command) {
    return normalizeQuery([
      command?.id,
      command?.title,
      command?.subtitle,
      command?.group,
      command?.keywords
    ].filter(Boolean).join(" "));
  }

  function scoreCommand(command, rawQuery) {
    const query = normalizeQuery(rawQuery);
    if (!query) return 0;
    const title = normalizeQuery(command?.title);
    const haystack = commandText(command);
    if (!title && !haystack) return -1;

    let score = 0;
    if (title === query) score += 140;
    if (title.startsWith(query)) score += 90;
    if (title.includes(query)) score += 45;
    if (haystack.includes(query)) score += 30;
    if (isSubsequence(query, title)) score += 12;
    else if (isSubsequence(query, haystack)) score += 6;
    return score > 0 ? score : -1;
  }

  function filterCommands(commands, query) {
    const list = Array.isArray(commands) ? commands : [];
    if (!normalizeQuery(query)) return list.slice();
    return list
      .map((command, index) => ({ command, index, score: scoreCommand(command, query) }))
      .filter(row => row.score >= 0)
      .sort((left, right) => right.score - left.score || left.index - right.index)
      .map(row => row.command);
  }

  function normalizeThemeName(name) {
    const key = normalizeQuery(name).replace(/\s+/g, "-");
    return Object.hasOwn(THEMES, key) ? key : "system";
  }

  function prefersReducedMotion(win) {
    if (typeof win?.matchMedia !== "function") return false;
    try {
      return win.matchMedia(REDUCED_MOTION_QUERY).matches === true;
    } catch {
      return true;
    }
  }

  function transitionContext(context) {
    const doc = context?.document || (context?.createElement ? context : null);
    const win = context?.window || doc?.defaultView || (context?.matchMedia ? context : null);
    return { doc, win };
  }

  function withViewTransition(context, update) {
    if (typeof update !== "function") return undefined;
    const { doc, win } = transitionContext(context);
    if (doc && typeof doc.startViewTransition === "function" && !prefersReducedMotion(win)) {
      try {
        return doc.startViewTransition(update);
      } catch {
        return update();
      }
    }
    return update();
  }

  function safeStorage(win) {
    try {
      return win?.localStorage || null;
    } catch {
      return null;
    }
  }

  function readStoredTheme(win) {
    try {
      return normalizeThemeName(safeStorage(win)?.getItem(STORAGE_KEY));
    } catch {
      return "system";
    }
  }

  function writeStoredTheme(win, theme) {
    try {
      safeStorage(win)?.setItem(STORAGE_KEY, normalizeThemeName(theme));
    } catch {
      // Storage is optional for a drop-in control.
    }
  }

  function applyTheme(doc, themeName, options = {}) {
    if (!doc) return "system";
    const theme = normalizeThemeName(themeName);
    const win = options.window || doc.defaultView || null;
    withViewTransition({ document: doc, window: win }, () => {
      const targets = [];
      for (const target of [doc.documentElement, doc.body]) {
        if (target && !targets.includes(target)) targets.push(target);
      }
      for (const target of targets) {
        if (theme === "system") target.removeAttribute?.(THEME_ATTRIBUTE);
        else target.setAttribute?.(THEME_ATTRIBUTE, theme);
      }
      if (options.persist !== false) writeStoredTheme(win, theme);
    });
    return theme;
  }

  function resolveFirst(doc, selectors) {
    if (typeof doc?.querySelector !== "function") return null;
    for (const selector of Array.isArray(selectors) ? selectors : [selectors]) {
      try {
        const element = doc.querySelector(selector);
        if (element) return element;
      } catch {
        // Ignore a selector this host cannot parse and try the next one.
      }
    }
    return null;
  }

  function isUsableElement(element) {
    return !!element
      && element.disabled !== true
      && element.getAttribute?.("aria-disabled") !== "true"
      && typeof element.click === "function";
  }

  function clickElement(element) {
    if (!isUsableElement(element)) return false;
    const doc = element.ownerDocument || null;
    withViewTransition({ document: doc, window: doc?.defaultView || null }, () => element.click());
    return true;
  }

  function clickDocumentSelector(doc, selectors) {
    return clickElement(resolveFirst(doc, selectors));
  }

  function createDomEvent(doc, win, type) {
    if (typeof win?.Event === "function") return new win.Event(type, { bubbles: true, cancelable: true });
    if (typeof doc?.createEvent === "function") {
      const event = doc.createEvent("Event");
      event.initEvent(type, true, true);
      return event;
    }
    return { type, bubbles: true, cancelable: true };
  }

  function dispatchDomEvents(element, names) {
    const doc = element?.ownerDocument || null;
    const win = doc?.defaultView || null;
    for (const name of names) {
      try {
        element.dispatchEvent?.(createDomEvent(doc, win, name));
      } catch {
        // A host without synthetic events still keeps the state change.
      }
    }
  }

  function selectCanUseValue(select, value) {
    if (!select || select.disabled || select.matches?.(":disabled")) return false;
    const desired = String(value);
    const options = Array.from(select?.options || []);
    return options.some(option => option.value === desired && !option.disabled && !option.matches?.(":disabled"));
  }

  function setSelectValue(select, value) {
    if (!selectCanUseValue(select, value)) return false;
    // A submission immediately after Enter must observe the selection synchronously.
    select.value = String(value);
    dispatchDomEvents(select, ["input", "change"]);
    return true;
  }

  function setSearchMode(doc, value) {
    return setSelectValue(resolveFirst(doc, "#searchModeSelect"), value);
  }

  function toggleCheckbox(element) {
    return clickElement(element);
  }

  function toggleRag(doc) {
    return toggleCheckbox(resolveFirst(doc, "#useRagToggle"));
  }

  function openDesignLab(doc) {
    return clickDocumentSelector(doc, DESIGN_LAB_SELECTORS);
  }

  function focusComposer(doc) {
    const input = resolveFirst(doc, "#messageInput");
    if (!input || input.disabled === true || typeof input.focus !== "function") return false;
    input.focus();
    return true;
  }

  function buildDefaultCommands(context = {}) {
    const doc = context.document || null;
    const commands = [
      {
        id: "new-chat",
        group: "대화",
        title: "새 대화",
        subtitle: "현재 화면에서 새 대화 세션 시작",
        keywords: "new chat reset fresh 새로운 대화 초기화",
        run: () => clickDocumentSelector(doc, "#newChatBtn")
      },
      {
        id: "open-history",
        group: "대화",
        title: "대화 기록 열기",
        subtitle: "히스토리 패널 표시",
        keywords: "history sessions record 기록 세션",
        run: () => clickDocumentSelector(doc, "#historyTrigger")
      },
      {
        id: "focus-composer",
        group: "대화",
        title: "질문 입력으로 이동",
        subtitle: "메시지 입력창에 포커스",
        keywords: "compose focus input message 입력 질문",
        run: () => focusComposer(doc)
      },
      {
        id: "open-model-browser",
        group: "모델",
        title: "모델 선택 열기",
        subtitle: "다음 질문에 사용할 모델 탐색",
        keywords: "model browser picker llm 모델 선택 탐색",
        run: () => clickDocumentSelector(doc, "#modelBrowserTrigger")
      },
      {
        id: "toggle-rag",
        group: "검색",
        title: "RAG 사용 전환",
        subtitle: "지식 자료 활용 켜기 또는 끄기",
        keywords: "rag knowledge retrieval toggle 지식 자료 활용",
        run: () => toggleRag(doc)
      }
    ];

    const strategy = resolveFirst(doc, "#executionModeSelect");
    for (const option of Array.from(strategy?.options || [])) {
      const value = option.value;
      if (!["AUTO", "STRIKE", "SELF_ASK"].includes(value) || !selectCanUseValue(strategy, value)) continue;
      const label = option.textContent.trim();
      commands.push({
        id: "strategy-" + value.toLowerCase(),
        group: "응답 설정",
        title: "실행 전략 · " + label,
        subtitle: "다음 질문에 적용",
        keywords: "search mode 검색 실행 전략 " + value.toLowerCase(),
        run() {
          if (!selectCanUseValue(strategy, value)) return false;
          strategy.dataset.executionModeEdited = "true";
          return setSelectValue(strategy, value);
        }
      });
    }

    const searchMode = resolveFirst(doc, "#searchModeSelect");
    for (const [value, label, subtitle] of SEARCH_MODES) {
      if (!selectCanUseValue(searchMode, value)) continue;
      commands.push({
        id: "search-" + value.toLowerCase().replace(/_/g, "-"),
        group: "검색",
        title: "검색: " + label,
        subtitle,
        keywords: "search web mode " + value.toLowerCase() + " 웹 검색 " + label,
        run: () => setSearchMode(doc, value)
      });
    }

    commands.push({
      id: "open-design-lab",
      group: "실험",
      title: "Design Lab 열기",
      subtitle: "실험 UI와 디자인 런처로 이동",
      keywords: "design lab observatory experimental 디자인 랩 실험",
      run: () => openDesignLab(doc)
    });

    for (const [theme, meta] of Object.entries(THEMES)) {
      commands.push({
        id: "theme-" + theme,
        group: "화면",
        title: meta.title,
        subtitle: theme === "system" ? "운영체제 색상 설정을 따릅니다" : "채팅 화면 색상을 전환합니다",
        keywords: meta.keywords,
        run: () => {
          applyTheme(doc, theme, { window: context.window || doc?.defaultView || null });
          return true;
        }
      });
    }
    return commands;
  }

  function replaceChildren(node, children) {
    if (!node) return;
    if (typeof node.replaceChildren === "function") {
      node.replaceChildren(...children);
      return;
    }
    node.textContent = "";
    for (const child of children) node.appendChild(child);
  }

  function appendTextElement(doc, parent, tag, className, text) {
    const element = doc.createElement(tag);
    if (className) element.className = className;
    element.textContent = text;
    parent.appendChild(element);
    return element;
  }

  function createCommandPalette(doc, options = {}) {
    if (!doc?.createElement) throw new TypeError("createCommandPalette requires a document");
    const win = options.window || doc.defaultView || null;
    const trigger = resolveFirst(doc, "#commandPaletteTrigger");
    let commands = Array.isArray(options.commands)
      ? options.commands
      : buildDefaultCommands({ document: doc, window: win });
    const serial = ++paletteSequence;
    const titleId = "chat-command-palette-title-" + serial;
    const listId = "chat-command-palette-list-" + serial;
    let openState = false;
    let query = "";
    let activeIndex = 0;
    let visibleCommands = commands.slice();
    let lastFocus = null;

    const overlay = doc.createElement("div");
    overlay.className = "chat-command-palette";
    overlay.setAttribute("data-chat-command-palette", "");
    overlay.hidden = true;

    const panel = doc.createElement("section");
    panel.className = "chat-command-palette__panel";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    panel.setAttribute("aria-labelledby", titleId);

    const heading = appendTextElement(doc, panel, "h2", "chat-command-palette__heading", "명령 팔레트");
    heading.id = titleId;
    appendTextElement(doc, panel, "p", "chat-command-palette__hint", "명령을 검색하거나 ↑↓로 이동하고 Enter로 실행하세요.");

    const input = doc.createElement("input");
    input.className = "chat-command-palette__input";
    input.type = "search";
    input.value = "";
    input.placeholder = "명령 검색…";
    input.setAttribute("aria-label", "명령 검색");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", listId);
    input.setAttribute("autocomplete", "off");
    input.setAttribute("spellcheck", "false");
    panel.appendChild(input);

    const list = doc.createElement("ul");
    list.className = "chat-command-palette__list";
    list.id = listId;
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", "명령 목록");
    panel.appendChild(list);

    const empty = appendTextElement(doc, panel, "p", "chat-command-palette__empty", "일치하는 명령이 없습니다.");
    empty.hidden = true;
    const status = appendTextElement(doc, panel, "p", "chat-command-palette__status", "Ctrl+K 또는 ⌘K로 열고 닫습니다.");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");

    const footer = doc.createElement("div");
    footer.className = "chat-command-palette__footer";
    appendTextElement(doc, footer, "span", "", "↑↓ 이동");
    appendTextElement(doc, footer, "span", "", "Enter 실행");
    appendTextElement(doc, footer, "span", "", "Esc 닫기");
    panel.appendChild(footer);
    overlay.appendChild(panel);

    function setStatus(message) {
      status.textContent = String(message || "");
    }

    function setActive(index) {
      if (!visibleCommands.length) {
        activeIndex = 0;
        return;
      }
      activeIndex = (index + visibleCommands.length) % visibleCommands.length;
      render();
      const active = list.children?.[activeIndex];
      active?.scrollIntoView?.({ block: "nearest" });
    }

    function render() {
      visibleCommands = filterCommands(commands, query);
      if (activeIndex >= visibleCommands.length) activeIndex = 0;
      const rows = visibleCommands.map((command, index) => {
        const item = doc.createElement("li");
        item.className = "chat-command-palette__item";
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", index === activeIndex ? "true" : "false");
        item.dataset.commandId = command.id || "";
        if (index === activeIndex) item.classList.add("is-active");

        const button = doc.createElement("button");
        button.type = "button";
        button.className = "chat-command-palette__command";
        button.addEventListener("click", () => execute(command));

        const text = doc.createElement("span");
        text.className = "chat-command-palette__command-text";
        appendTextElement(doc, text, "strong", "", command.title || command.id || "명령");
        if (command.subtitle) appendTextElement(doc, text, "small", "", command.subtitle);
        button.appendChild(text);
        if (command.group) appendTextElement(doc, button, "span", "chat-command-palette__group", command.group);
        item.appendChild(button);
        return item;
      });
      replaceChildren(list, rows);
      empty.hidden = rows.length > 0;
      input.setAttribute("aria-activedescendant", rows.length ? "chat-command-palette-item-" + serial + "-" + activeIndex : "");
      rows.forEach((row, index) => { row.id = "chat-command-palette-item-" + serial + "-" + index; });
    }

    function open() {
      if (openState) return;
      if (doc.querySelector?.('dialog[open], [aria-modal="true"]:not([hidden])')?.getClientRects?.().length) return;
      if (!Array.isArray(options.commands)) commands = buildDefaultCommands({ document: doc, window: win });
      openState = true;
      lastFocus = doc.activeElement || null;
      overlay.hidden = false;
      overlay.removeAttribute("hidden");
      query = "";
      input.value = "";
      activeIndex = 0;
      setStatus("Ctrl+K 또는 ⌘K로 열고 닫습니다.");
      render();
      input.focus?.();
      input.select?.();
    }

    function close(closeOptions = {}) {
      if (!openState) return;
      openState = false;
      overlay.hidden = true;
      overlay.setAttribute("hidden", "");
      if (closeOptions.restoreFocus !== false) lastFocus?.focus?.();
    }

    function execute(command) {
      if (!command || typeof command.run !== "function") return false;
      close();
      let completed = false;
      try {
        completed = command.run({ document: doc, window: win, palette: api }) !== false;
      } catch {
        completed = false;
      }
      if (!completed) {
        open();
        setStatus("실행할 대상을 찾지 못했습니다: " + (command.title || command.id || "명령"));
      }
      return completed;
    }

    function toggle() {
      if (openState) close();
      else open();
    }

    function onInputKeydown(event) {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === "ArrowDown") {
        event.preventDefault?.();
        setActive(activeIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault?.();
        setActive(activeIndex - 1);
      } else if (event.key === "Home") {
        event.preventDefault?.();
        setActive(0);
      } else if (event.key === "End") {
        event.preventDefault?.();
        setActive(visibleCommands.length - 1);
      } else if (event.key === "Enter") {
        event.preventDefault?.();
        execute(visibleCommands[activeIndex]);
      }
    }

    function onDocumentKeydown(event) {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      const key = String(event.key || "").toLowerCase();
      if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && key === "k") {
        event.preventDefault?.();
        if (!event.repeat) toggle();
        return;
      }
      if (openState && key === "escape") {
        event.preventDefault?.();
        close();
      }
    }

    input.addEventListener("input", () => {
      query = input.value;
      activeIndex = 0;
      render();
    });
    input.addEventListener("keydown", onInputKeydown);
    overlay.addEventListener("click", event => {
      if (event.target === overlay) close();
    });
    function openFromMenu() {
      const menu = trigger.closest?.("details");
      if (menu) menu.open = false;
      if (!focusComposer(doc)) menu?.querySelector("summary")?.focus();
      open();
    }
    trigger?.addEventListener("click", openFromMenu);
    doc.addEventListener?.("keydown", onDocumentKeydown);
    (doc.body || doc.documentElement)?.appendChild?.(overlay);
    render();

    const api = Object.freeze({
      open,
      close,
      toggle,
      execute,
      render,
      setActive,
      setQuery(value) {
        query = String(value ?? "");
        input.value = query;
        activeIndex = 0;
        render();
      },
      isOpen: () => openState,
      visibleCommands: () => visibleCommands.slice(),
      element: overlay,
      input,
      list,
      destroy() {
        doc.removeEventListener?.("keydown", onDocumentKeydown);
        trigger?.removeEventListener("click", openFromMenu);
        installedDocuments.delete(doc);
        overlay.remove?.();
      }
    });
    return api;
  }

  function installCommandPalette(doc, options = {}) {
    if (!doc) return null;
    if (installedDocuments.has(doc)) return installedDocuments.get(doc);
    const palette = createCommandPalette(doc, options);
    installedDocuments.set(doc, palette);
    return palette;
  }

  function attach() {
    if (!root?.document) return;
    installCommandPalette(root.document, { window: root });
    const storedTheme = readStoredTheme(root);
    if (storedTheme !== "system") {
      applyTheme(root.document, storedTheme, { window: root, persist: false });
    }
  }

  const helpers = Object.freeze({
    STORAGE_KEY,
    THEME_ATTRIBUTE,
    REDUCED_MOTION_QUERY,
    DESIGN_LAB_SELECTORS,
    SEARCH_MODES,
    THEMES,
    normalizeQuery,
    isSubsequence,
    scoreCommand,
    filterCommands,
    normalizeThemeName,
    prefersReducedMotion,
    withViewTransition,
    readStoredTheme,
    applyTheme,
    resolveFirst,
    clickElement,
    clickDocumentSelector,
    selectCanUseValue,
    setSelectValue,
    setSearchMode,
    toggleCheckbox,
    toggleRag,
    openDesignLab,
    focusComposer,
    buildDefaultCommands,
    createCommandPalette,
    installCommandPalette
  });

  if (typeof module === "object" && module.exports) module.exports = helpers;
  if (root?.document) {
    root.ChatCommandPalette = helpers;
    if (root.document.readyState === "loading") {
      root.document.addEventListener("DOMContentLoaded", attach, { once: true });
    } else {
      attach();
    }
  }
})(typeof window === "undefined" ? null : window);
