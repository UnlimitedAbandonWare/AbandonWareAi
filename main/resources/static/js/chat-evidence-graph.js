/* Answer-owned public evidence only. No transport, global evidence cache or raw excerpt reads. */
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = { create: factory };
  else root.ChatEvidenceGraph = factory({
    document: root.document, marked: root.marked, lexAnswer: root.ChatAnswerRenderer?.lex,
    fallbackCitations: (source, evidence) => root.citedEvidenceMarkersFromText?.(source, evidence, false)
  });
})(typeof window === 'object' ? window : globalThis, function create(options) {
  'use strict';
  options = options || {};
  const document = options.document;
  const lexAnswer = options.lexAnswer || options.marked?.lexer;
  const answers = new WeakMap();
  const linkedPopoverHandlers = new WeakMap();
  const VERSION = 1, PAGE_SIZE = 16, GRAPH_LIMIT = 11;
  let presentationSequence = 0;
  let openCitation;
  const text = (value, max = 256) => typeof value === 'string'
    ? value.replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, max) : '';
  function identity(value) {
    if (!value || !Number.isSafeInteger(value.sessionId) || value.sessionId <= 0 ||
        !Number.isSafeInteger(value.generation) || value.generation < 0 ||
        typeof value.runToken !== 'string' || !value.runToken.trim()) return null;
    return Object.freeze({ sessionId: value.sessionId, runToken: value.runToken, generation: value.generation });
  }
  const same = (a, b) => Boolean(a && b && a.sessionId === b.sessionId &&
    a.runToken === b.runToken && a.generation === b.generation);
  const attached = answer => Boolean(answer?.parentElement && answer.isConnected !== false);
  function current(record) {
    try { return record.isCurrent(record.identity) === true; } catch { return false; }
  }
  function safeUrl(value) {
    try {
      const url = new URL(text(value, 2048));
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return '';
      if ([...url.searchParams.keys()].some(key => /token|secret|password|api[_-]?key|auth|session|run[_-]?id|owner/i.test(key))) return '';
      // Hash routers select a different document. Ordinary section anchors do not.
      if (/^#(?:[!/]|%2f|%21)/i.test(url.hash)) return '';
      url.hash = '';
      return url.href;
    } catch { return ''; }
  }

  const sourcePrefix = /^\[WEB:([A-Z0-9_-]+)\|CRED:([A-Z0-9_-]+)\]\s*/i;

  function sourceClassification(item) {
    return sourcePrefix.exec(text(item?.title, 1200))?.[0].trim() || '';
  }

  function sourceLabel(item) {
    const label = text(item?.title, 1200).replace(sourcePrefix, '');
    if (label && !/^(?:https?:\/\/|[A-Z]?\d{1,6}$)/i.test(label)) return label;
    const filename = text(item?.attachment?.filename).split(/[\\/]/).pop();
    const url = safeUrl(item?.source);
    return filename || (url ? new URL(url).hostname.replace(/^www\./i, '') : '');
  }
  const citationBody = answer => answer.matches?.('.chat-answer-body') ? answer : answer.querySelector?.('.chat-answer-body');
  const nonCitationContent = 'code,pre,button,.katex,.answer-math-inline,.answer-math-display,'
    + '[data-tts-ignore],[data-chat-citation-literal]';
  const sourceAppendixMarkdown = /\r?\n\r?\n---\r?\n### Sources\r?\n(?:- [^\r\n]+(?:\r?\n|$))+\s*$/;
  const sourceAppendixHeading = /^ {0,3}### (sources|evidence|references|citations)[ \t]*\r?$/im;
  const needsCitationLexer = value => /[$`~<\\]|!\[|\]\s*[:([]|^(?: {4}| {0,3}\t)/m.test(value)
    || sourceAppendixHeading.test(value);
  function sourceAppendixBlocks(body, answerText) {
    const blocks = Array.from(body?.children || []).filter(block =>
      !block.matches('[data-selection-entropy-card], [data-live-region="excluded"], [data-answer-copy]'));
    if (typeof answerText === 'string' && answerText && answerText.length <= 200000 && lexAnswer) {
      if (!sourceAppendixHeading.test(answerText)) return [];
      try {
        const headings = lexAnswer(answerText, { gfm: true })
          .filter(token => token.type === 'heading' && token.depth === 3);
        const index = headings.findIndex(token => sourceAppendixHeading.test(token.raw));
        if (index < 0) return [];
        const rendered = blocks.filter(block => block.tagName === 'H3');
        if (headings.length !== rendered.length) return [];
        const label = sourceAppendixHeading.exec(headings[index].raw)[1];
        return rendered[index].textContent.trim().toLowerCase() === label.toLowerCase()
          ? blocks.slice(blocks.indexOf(rendered[index])) : [];
      } catch { return []; }
    }
    const separator = blocks.at(-3), heading = blocks.at(-2), list = blocks.at(-1);
    return separator?.tagName === 'HR' && heading?.tagName === 'H3' && list?.tagName === 'UL'
      && /^(?:sources|evidence|references|citations)$/i.test(heading.textContent.trim()) ? [heading, list] : [];
  }
  const insideAppendix = (appendix, node) => appendix.some(block => block.contains(node));

  function linkedMarker(anchor) {
    if (anchor.childElementCount > 0 || anchor.closest(nonCitationContent)) return '';
    const label = anchor.dataset?.originalCitationLabel || anchor.textContent;
    const match = /^(?:\[([A-Z]?\d{1,6})\]|([A-Z]?\d{1,6}))$/.exec(label.trim());
    return match ? match[1] || match[2] : '';
  }

  function evidenceMarker(item) {
    const marker = text(item?.marker, 20);
    return /^[A-Z]?\d{1,6}$/.test(marker) ? marker : '';
  }

  function citationNodes(body, appendix) {
    if (!body || !document?.createTreeWalker) return null;
    const nodes = [];
    const walker = document.createTreeWalker(body, 4);
    while (walker.nextNode() && nodes.length < 300) {
      const node = walker.currentNode;
      if (!insideAppendix(appendix, node) && node.nodeValue.includes('[') &&
          !node.parentElement.closest('a,' + nonCitationContent)) nodes.push(node);
    }
    return nodes;
  }

  const sentenceSegmenter = typeof Intl.Segmenter === 'function'
    ? new Intl.Segmenter(undefined, { granularity: 'sentence' }) : null;

  function citationSentence(value, offset, markerLength) {
    const marked = value.slice(0, offset) + '[W0]' + value.slice(offset + markerLength);
    let previous = '';
    for (const { index, segment } of sentenceSegmenter?.segment(marked) || [{ index: 0, segment: marked }]) {
      if (offset < index + segment.length) {
        const beforeMarker = segment.slice(0, offset - index).trim();
        const sentence = !beforeMarker && previous ? previous : segment;
        return sentence.replace(/\[[A-Z]?\d{1,6}\]/g, '').replace(/\s+([.!?。！？])/g, '$1');
      }
      previous = segment;
    }
    return '';
  }

  function citationLocation(node, offset, length) {
    const element = node.nodeType === 3 ? node.parentElement : node;
    const block = element.closest('p,li,td,th,blockquote') || element.parentElement;
    if (!block || !document?.createRange) return '';
    const before = document.createRange();
    before.selectNodeContents(block);
    if (node.nodeType === 3) before.setEnd(node, offset);
    else before.setEndBefore(node);
    return citationSentence(block.textContent, before.toString().length, length);
  }

  function addCitationLocation(locations, marker, location) {
    const excerpt = text(location, 280);
    if (!excerpt) return;
    if (!locations.has(marker)) locations.set(marker, new Set());
    const observed = locations.get(marker);
    if (observed.size < 4) observed.add(excerpt);
  }

  function hostMatches(host, suffix) {
    return host === suffix || host.endsWith('.' + suffix);
  }

  function sourceTypeInfo(item, url, host, filename) {
    const kind = text(item?.kind, 60).toUpperCase();
    const kindKey = kind.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
    if ((item?.attachment && typeof item.attachment === 'object') || kind.includes('ATTACH')) {
      return { key: 'attachment', label: '첨부 문서' };
    }
    if (kind.includes('LOCAL') || (!url && filename)) return { key: 'local-doc', label: '로컬 문서' };
    const lowerHost = (host || '').toLowerCase();
    let path = '';
    try { path = url ? new URL(url).pathname.toLowerCase() : ''; } catch { path = ''; }
    if (hostMatches(lowerHost, 'github.com') || hostMatches(lowerHost, 'gitlab.com') || hostMatches(lowerHost, 'bitbucket.org')) {
      return { key: 'code-repository', label: '코드 저장소' };
    }
    if (/^(?:docs|developer|developers|learn|support)\./.test(lowerHost) || /\/docs(?:\/|$)/.test(path)) {
      return { key: 'documentation', label: '웹 문서' };
    }
    if (lowerHost.endsWith('.gov') || lowerHost.endsWith('.go.kr') || lowerHost.endsWith('.gc.ca') || hostMatches(lowerHost, 'europa.eu')) {
      return { key: 'government', label: '정부/공공' };
    }
    if (lowerHost.endsWith('.edu') || lowerHost.endsWith('.ac.kr') || hostMatches(lowerHost, 'arxiv.org') || hostMatches(lowerHost, 'doi.org')) {
      return { key: 'academic', label: '학술/교육' };
    }
    if (hostMatches(lowerHost, 'wikipedia.org')) return { key: 'encyclopedia', label: '백과사전' };
    if (hostMatches(lowerHost, 'youtube.com') || hostMatches(lowerHost, 'youtu.be') || hostMatches(lowerHost, 'vimeo.com')) {
      return { key: 'video', label: '영상' };
    }
    if (hostMatches(lowerHost, 'stackoverflow.com') || lowerHost.endsWith('.stackexchange.com') || hostMatches(lowerHost, 'reddit.com')) {
      return { key: 'community', label: '커뮤니티' };
    }
    if (lowerHost.includes('news.') || hostMatches(lowerHost, 'reuters.com') || hostMatches(lowerHost, 'bbc.com') || hostMatches(lowerHost, 'theguardian.com')) {
      return { key: 'news', label: '뉴스' };
    }
    if (url && /^\[WEB:DOCS\|/i.test(sourceClassification(item))) return { key: 'documentation', label: '웹 문서' };
    if (url) return { key: 'web', label: '웹 출처' };
    if (kind && kindKey) return { key: kindKey, label: kind.replace(/_/g, ' ') };
    return { key: 'unknown', label: '출처 미상' };
  }

  function sourceDomainLabel(host, item, filename) {
    if (host) return host;
    if (item?.attachment && typeof item.attachment === 'object') return '로컬 첨부';
    if (filename) return '로컬 파일';
    return '출처 미상';
  }

  function publicAttachmentLocator(value) {
    if (typeof value !== 'string' || value.length > 2048) return '';
    const locator = value.trim();
    // Archive member paths and JSON pointers are transport metadata, never reader labels.
    return locator.match(/^page [1-9]\d{0,8}$/)?.[0]
      || locator.match(/(?:^|#)(L\d+-\d+:\d+-\d+|P\d+|chunk:\d+)(?: json:.*)?$/)?.[1] || '';
  }

  function project(evidence, answerText, answer, appendix) {
    const body = citationBody(answer);
    const nodes = citationNodes(body, appendix);
    const plain = String(answerText || body?.textContent || '').replace(sourceAppendixMarkdown, '');
    const ambiguousPlain = (!nodes || !body?.childElementCount) && needsCitationLexer(plain);
    const textParts = ambiguousPlain ? [] : nodes ? nodes.map(node => ({ marked: node.nodeValue, node }))
      : plain.split(/\r?\n/)
        .map(line => ({ marked: line, node: null }));
    const markers = new Set(ambiguousPlain ? options.fallbackCitations?.(plain, evidence) : undefined);
    const citationLocations = new Map();
    for (const { marked, node } of textParts) {
      for (const match of marked.matchAll(/\[([A-Z]?\d{1,6})\]/g)) {
        markers.add(match[1]);
        const location = node ? citationLocation(node, match.index, match[0].length)
          : citationSentence(marked, match.index, match[0].length);
        addCitationLocation(citationLocations, match[1], location);
      }
    }
    const linkedCitations = new Map();
    for (const anchor of body?.querySelectorAll('a[href]') || []) {
      if (insideAppendix(appendix, anchor)) continue;
      const marker = linkedMarker(anchor);
      const url = marker && safeUrl(anchor.getAttribute('href'));
      if (url) {
        const key = marker + ':' + url;
        const location = citationLocation(anchor, 0, anchor.textContent.length);
        if (!linkedCitations.has(key)) linkedCitations.set(key, new Set());
        addCitationLocation(linkedCitations, key, location);
      }
    }
    const items = Array.isArray(evidence) ? evidence : [];
    const markerCounts = new Map();
    for (const item of items) {
      const marker = evidenceMarker(item);
      if (marker) markerCounts.set(marker, (markerCounts.get(marker) || 0) + 1);
    }
    const sources = items.flatMap(item => {
      if (!item || typeof item !== 'object') return [];
      const url = safeUrl(item.source);
      const filename = text(item.attachment?.filename).split(/[\\/]/).pop();
      const host = url ? new URL(url).hostname.replace(/^www\./i, '') : '';
      const rawTitle = text(item.title, 1200);
      const title = sourceLabel(item);
      if (!title) return [];
      const marker = evidenceMarker(item);
      const ambiguous = (markerCounts.get(marker) || 0) > 1;
      const start = item.lineStart, end = item.lineEnd;
      const lines = Number.isSafeInteger(start) && start > 0
        ? '줄 ' + start + (Number.isSafeInteger(end) && end >= start ? '–' + end : '') : '';
      const type = sourceTypeInfo(item, url, host, filename);
      const rank = Number.isSafeInteger(item.rank) && item.rank > 0 ? item.rank : null;
      return [{ title, rawTitle, classification: sourceClassification(item), url, host, marker, ambiguous,
        locator: (type.key === 'attachment' && publicAttachmentLocator(item.attachment?.locator)) || lines || 'UNKNOWN',
        revision: Number.isSafeInteger(item.attachment?.revision) && item.attachment.revision > 0
          ? String(item.attachment.revision) : 'UNKNOWN', cited: false, use: 'UNKNOWN',
        verifiedSupport: null, citationLocations: Object.freeze([]), excerpt: '제공되지 않음',
        kind: text(item.kind, 60).toUpperCase(), rank,
        sourceType: type.key, sourceTypeLabel: type.label,
        domainLabel: sourceDomainLabel(host, item, filename) }];
    });
    sources.forEach(source => {
      if (source.marker && !source.ambiguous) {
        const linked = linkedCitations.get(source.marker + ':' + source.url);
        source.cited = markers.has(source.marker) || Boolean(linked);
        if (source.cited) {
          source.use = 'BODY_MARKER';
          source.citationLocations = Object.freeze([...new Set([
            ...(citationLocations.get(source.marker) || []), ...(linked || [])
          ])].slice(0, 4));
        }
      }
    });
    sources.sort((a, b) => Number(b.cited) - Number(a.cited));
    return Object.freeze(sources.map(source => Object.freeze(source)));
  }
  const unavailable = reason => Object.freeze({ status: 'unavailable', graphKind: 'source-only',
    projectionVersion: VERSION, reason, sources: Object.freeze([]) });
  function element(tag, value = '', role = '') {
    const node = document.createElement(tag);
    if (value) node.textContent = value;
    if (role) node.dataset.role = role;
    return node;
  }
  function button(label, role, handler) {
    const node = element('button', label, role);
    node.setAttribute('type', 'button'); node.setAttribute('aria-label', label);
    if (handler) node.addEventListener('click', handler);
    return node;
  }
  function setStyle(node, name, value) {
    if (!node.style) return;
    if (typeof node.style.setProperty === 'function') node.style.setProperty(name, value);
    else node.style[name.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = value;
  }
  function badge(label, role, value) {
    const node = element('span', label, role);
    node.className = 'answer-provenance-badge answer-provenance-' + role;
    if (value) node.dataset.value = value;
    return node;
  }
  function sourceBadges(source) {
    const wrap = element('span', '', 'source-badges');
    wrap.className = 'answer-provenance-badges';
    const domain = badge(source.domainLabel, 'domain-badge', source.host ? 'web-domain' : 'local-source');
    if (source.host) domain.dataset.host = source.host;
    const type = badge(source.sourceTypeLabel, 'source-type-badge', source.sourceType);
    type.dataset.sourceType = source.sourceType;
    wrap.append(domain, type);
    return wrap;
  }
  function insert(answer, panel) {
    const parent = answer.parentElement;
    if (typeof parent.insertBefore === 'function') parent.insertBefore(panel, answer.nextSibling);
    else parent.appendChild(panel);
  }

  function createGraphViewport(graph) {
    const wrap = element('div', '', 'graph-workspace');
    const controls = element('div', '', 'graph-scale-controls');
    const viewport = element('div', '', 'graph-viewport');
    const levels = [100, 125, 150];
    let level = 0;
    const decrease = button('−', 'graph-zoom-out', () => { if (level > 0) setLevel(level - 1); });
    const reset = button('초기화', 'graph-zoom-reset', () => setLevel(0));
    const increase = button('+', 'graph-zoom-in', () => { if (level < levels.length - 1) setLevel(level + 1); });
    decrease.setAttribute('aria-label', '근거 연결 축소');
    increase.setAttribute('aria-label', '근거 연결 확대');
    reset.setAttribute('aria-label', '근거 연결 배율 초기화');
    const status = element('span', '100%', 'graph-scale-status');
    status.setAttribute('aria-live', 'polite');
    controls.setAttribute('role', 'group');
    controls.setAttribute('aria-label', '근거 연결 배율');
    controls.append(decrease, reset, increase, status);
    viewport.setAttribute('role', 'region');
    viewport.setAttribute('aria-label', '답변과 출처 연결 영역. 스크롤로 이동할 수 있습니다.');
    viewport.appendChild(graph);
    wrap.append(controls, viewport);
    function setLevel(value) {
      level = Math.max(0, Math.min(levels.length - 1, value));
      graph.dataset.scale = String(levels[level]);
      status.textContent = levels[level] + '%';
      decrease.setAttribute('aria-disabled', String(level === 0));
      increase.setAttribute('aria-disabled', String(level === levels.length - 1));
      if (level === 0) viewport.scrollLeft = 0;
    }
    return { wrap, reveal(available) {
      controls.hidden = !available;
      viewport.tabIndex = available ? 0 : -1;
      if (!available) setLevel(0);
    } };
  }
  function listView(record, parent, offset = 0) {
    const sources = record.view.sources.slice(offset);
    const list = element('ol', '', 'source-list');
    const controls = element('nav', '', 'list-pages');
    controls.setAttribute('aria-label', '출처 목록 페이지');
    let page = 0;
    const pageLabel = element('span');
    const previous = button('이전 출처', 'previous-page', () => { if (page > 0) { page--; update(true); } });
    const next = button('다음 출처', 'next-page', () => { if ((page + 1) * PAGE_SIZE < sources.length) { page++; update(true); } });
    controls.append(previous, pageLabel, next); parent.append(list, controls);
    controls.hidden = sources.length <= PAGE_SIZE;
    function update(focusFirst = false) {
      try {
        list.replaceChildren();
        sources.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).forEach(source => {
          const row = element('li');
          const select = button(source.title, 'list-source', () => record.select?.(source, false, select));
          row.append(select, element('span', source.cited ? '본문 인용 ' + source.marker : '참고 자료'),
            sourceBadges(source));
          if (offset === 0 && source.url) {
            const link = element('a', '원문 열기'); link.setAttribute('href', source.url);
            link.setAttribute('target', '_blank'); link.setAttribute('rel', 'noopener noreferrer'); row.appendChild(link);
          }
          list.appendChild(row);
        });
        previous.disabled = page === 0;
        next.disabled = (page + 1) * PAGE_SIZE >= sources.length;
        pageLabel.textContent = (page + 1) + ' / ' + Math.ceil(sources.length / PAGE_SIZE);
        if (focusFirst) list.querySelector('[data-role="list-source"]')?.focus();
      } catch { /* A list failure must not escape into the answer/stream renderer. */ }
    }
    update();
  }
  function sourceDetails(inspector, source, includeOriginal = true) {
    inspector.replaceChildren();
    inspector.append(element('strong', source.title, 'selected-source'), sourceBadges(source));
    if (source.citationLocations.length) {
      const frame = element('figure', '', 'citation-excerpt-frame');
      frame.className = 'citation-excerpt-frame';
      frame.setAttribute('aria-label', '답변 문맥 발췌');
      frame.appendChild(element('figcaption', '답변에서 이 출처를 인용한 문장', 'citation-context-label'));
      for (const location of source.citationLocations) {
        const quote = element('blockquote', location, 'citation-location');
        quote.className = 'citation-location';
        frame.appendChild(quote);
      }
      inspector.appendChild(frame);
    }
    if (!source.cited) inspector.append(element('p', '본문 인용 위치 미확인'));
    const excerptNote = element('p', '원문 발췌 미제공', 'citation-excerpt-note');
    excerptNote.setAttribute('title', '이 화면에서는 원문 발췌를 표시하지 않습니다.');
    inspector.append(excerptNote);
    if (source.locator !== 'UNKNOWN') {
      inspector.appendChild(element('p', source.locator, 'citation-source-location'));
    }
    if (source.sourceType === 'attachment' && source.revision !== 'UNKNOWN') {
      inspector.appendChild(element('p', '판본 ' + source.revision, 'citation-source-revision'));
    }
    if (includeOriginal && source.url) inspector.appendChild(sourceOriginal(source));
    if (source.classification) {
      const facts = element('details', '', 'source-technical');
      facts.append(element('summary', '출처 분류'), element('p', source.classification));
      inspector.append(facts);
    }
  }

  function sourceOriginal(source) {
    const link = element('a', '원문 열기', 'source-original');
    link.setAttribute('href', source.url);
    link.setAttribute('target', '_blank');
    link.setAttribute('rel', 'noopener noreferrer');
    return link;
  }

  function showDomain(node, host) {
    node.dataset.sourceHost = '';
    node.replaceChildren();
    const labels = host.split('.');
    labels.forEach((label, index) => {
      const canWrap = index < labels.length - 2;
      node.append(label + (index < labels.length - 1 ? '.' : ''));
      if (canWrap) node.appendChild(element('wbr'));
    });
  }

  function positionCitationPopover(panel, control) {
    const anchor = typeof control.getBoundingClientRect === 'function' ? control.getBoundingClientRect() : null;
    if (!anchor) return false;
    const view = document.defaultView;
    const visual = view?.visualViewport;
    const documentElement = document.documentElement;
    const viewportWidth = Math.floor(visual?.width || documentElement?.clientWidth || view?.innerWidth || 0) || 320;
    const viewportHeight = Math.floor(visual?.height || documentElement?.clientHeight || view?.innerHeight || 0) || 480;
    if (viewportWidth <= 520) {
      const composer = document.getElementById('chatForm')?.getBoundingClientRect();
      const visibleTop = visual?.offsetTop || 0;
      const visibleBottom = visibleTop + viewportHeight;
      const bottomEdge = Math.min(visibleBottom, composer?.top ?? visibleBottom) - 8;
      const layoutHeight = documentElement?.clientHeight || view?.innerHeight || viewportHeight;
      const maxHeight = Math.min(448, Math.max(104, bottomEdge - visibleTop - 8), Math.round(viewportHeight * .54));
      panel.style.removeProperty('top');
      panel.style.removeProperty('left');
      panel.style.removeProperty('max-width');
      panel.style.bottom = `${Math.max(8, layoutHeight - bottomEdge)}px`;
      panel.style.maxHeight = `${maxHeight}px`;
      panel.dataset.placement = 'sheet';
      panel.dataset.positioned = 'true';
      return true;
    }
    panel.style.removeProperty('bottom');
    panel.style.removeProperty('max-height');
    const margin = 8, gap = 8;
    const maxWidth = Math.max(120, Math.min(320, viewportWidth - margin * 2));
    const measured = typeof panel.getBoundingClientRect === 'function' ? panel.getBoundingClientRect() : null;
    const width = Math.min(maxWidth, measured?.width || panel.offsetWidth || maxWidth);
    const estimatedHeight = Math.min(360, Math.max(96, (panel.childElementCount || 1) * 56));
    const height = Math.min(Math.max(0, viewportHeight - margin * 2), measured?.height || panel.offsetHeight || estimatedHeight);
    const spaceBelow = viewportHeight - anchor.bottom - margin;
    const spaceAbove = anchor.top - margin;
    const below = spaceBelow >= height + gap || (spaceAbove < height + gap && spaceBelow >= spaceAbove);
    const topLimit = Math.max(margin, viewportHeight - height - margin);
    const leftLimit = Math.max(margin, viewportWidth - width - margin);
    const anchorCenter = anchor.left + (anchor.width || 0) / 2;
    const answer = control.closest('.message.assistant')?.getBoundingClientRect();
    const beside = answer && answer.right + gap <= leftLimit;
    const preferredTop = beside ? anchor.top : below ? anchor.bottom + gap : anchor.top - height - gap;
    const top = Math.min(Math.max(margin, preferredTop), topLimit);
    const preferredLeft = beside ? answer.right + gap : anchorCenter - width / 2;
    const left = Math.min(Math.max(margin, preferredLeft), leftLimit);
    panel.style.top = Math.round(top) + 'px';
    panel.style.left = Math.round(left) + 'px';
    panel.style.maxWidth = maxWidth + 'px';
    setStyle(panel, '--citation-anchor-x', Math.round(anchorCenter - left) + 'px');
    panel.dataset.placement = beside ? 'beside' : below ? 'bottom' : 'top';
    panel.dataset.positioned = 'true';
    return true;
  }

  function repositionOpenCitation() {
    if (openCitation?.panel.isConnected && openCitation.panel.matches(':popover-open')) {
      positionCitationPopover(openCitation.panel, openCitation.control);
    } else openCitation = null;
  }

  const citationWindow = document?.defaultView;
  let citationResizeFrame = 0;
  function scheduleCitationPosition() {
    if (!openCitation || citationResizeFrame) return;
    citationResizeFrame = citationWindow.requestAnimationFrame(() => {
      // Mobile browser chrome and viewport CSS can settle on consecutive frames.
      citationResizeFrame = citationWindow.requestAnimationFrame(() => {
        citationResizeFrame = 0;
        repositionOpenCitation();
      });
    });
  }
  citationWindow?.addEventListener?.('resize', scheduleCitationPosition);
  citationWindow?.visualViewport?.addEventListener?.('resize', scheduleCitationPosition);
  citationWindow?.visualViewport?.addEventListener?.('scroll', scheduleCitationPosition);

  function citationPopover(chip, control, source) {
    const panel = element('span');
    if (typeof panel.showPopover !== 'function') return false;
    panel.id = 'answer-citation-' + (++presentationSequence);
    panel.className = 'citation-popover';
    panel.setAttribute('popover', 'auto');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', '인용 출처: ' + source.title);
    panel.dataset.ttsIgnore = '1';
    if (control.tagName === 'A') {
      const onSelect = event => {
        if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (panel.matches(':popover-open')) panel.hidePopover();
        else panel.showPopover();
      };
      linkedPopoverHandlers.set(control, onSelect);
      control.addEventListener('click', onSelect);
    } else control.setAttribute('popovertarget', panel.id);
    control.setAttribute('aria-controls', panel.id);
    control.setAttribute('aria-expanded', 'false');
    control.setAttribute('aria-haspopup', 'dialog');
    const content = element('span');
    content.className = 'citation-popover-content';
    sourceDetails(content, source, false);
    const actions = element('span');
    actions.className = 'citation-popover-actions';
    const close = button('닫기', 'citation-close', () => {
      panel.hidePopover();
      control.focus({ preventScroll: true });
    });
    close.setAttribute('autofocus', '');
    if (source.url) actions.append(sourceOriginal(source));
    actions.append(close);
    panel.append(content, actions);
    panel.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        close.click();
      }
    });
    panel.addEventListener('toggle', event => {
      const open = event.newState === 'open';
      control.setAttribute('aria-expanded', String(open));
      control.closest('p,li,td,th,blockquote')?.classList.toggle('has-selected-citation', open);
      if (open) {
        openCitation = { panel, control };
        positionCitationPopover(panel, control);
      } else if (openCitation?.panel === panel) openCitation = null;
    });
    chip.appendChild(panel);
    return true;
  }
  function restoreCitationPresentation(body) {
    body.querySelectorAll('.answer-citation').forEach(chip => {
      const link = chip.querySelector('a[data-original-citation-label]');
      chip.replaceWith(link || document.createTextNode(chip.dataset.marker));
    });
    body.querySelectorAll('.has-selected-citation').forEach(block => block.classList.remove('has-selected-citation'));
    for (const anchor of body.querySelectorAll('[data-original-citation-label]')) {
      const onSelect = linkedPopoverHandlers.get(anchor);
      if (onSelect) {
        anchor.removeEventListener('click', onSelect);
        linkedPopoverHandlers.delete(anchor);
        for (const attr of ['aria-controls', 'aria-expanded', 'aria-haspopup']) anchor.removeAttribute(attr);
      }
      anchor.textContent = anchor.dataset.originalCitationLabel;
      delete anchor.dataset.originalCitationLabel;
      const label = anchor.dataset.originalCitationAria;
      if (label === undefined) anchor.removeAttribute('aria-label');
      else anchor.setAttribute('aria-label', label);
      delete anchor.dataset.originalCitationAria;
      anchor.classList.remove('answer-citation-link');
    }
    for (const block of body.querySelectorAll('[data-graph-source-appendix]')) {
      block.hidden = false;
      delete block.dataset.graphSourceAppendix;
    }
  }

  function presentSourceAppendix(appendix, sources) {
    if (appendix.length !== 2 || appendix[1].tagName !== 'UL') return;
    const [heading, list] = appendix;
    if (heading?.textContent.trim() !== 'Sources' || heading.previousElementSibling?.tagName !== 'HR') return;
    const rows = Array.from(list.children);
    const metadataSuffix = /^(?: \(file: [^()\r\n]+\)| \(line \d+(?:-\d+)?\))?(?: \(confidence (?:-?\d+\.\d{3}|unavailable)\))?$/;
    if (!rows.length || !rows.every(row => {
      const match = /^\[([A-Z]?\d{1,6})\]\s+(.+)$/.exec(text(row.textContent, 2000));
      if (row.tagName !== 'LI' || !match) return false;
      const source = sources.find(item => item.marker === match[1] && !item.ambiguous);
      if (!source) return false;
      const labels = [source.title, source.rawTitle];
      if (source.url) labels.push(source.url, ...labels.map(label => label + ' - ' + source.url));
      return labels.some(label => match[2].startsWith(label) && metadataSuffix.test(match[2].slice(label.length)));
    })) return;
    for (const block of [heading.previousElementSibling, heading, list]) {
      if (block.hidden) continue;
      block.dataset.graphSourceAppendix = '';
      block.hidden = true;
    }
  }

  function renderCitationChips(answer, record, appendix = []) {
    const body = citationBody(answer);
    if (!body || !document?.createTreeWalker) return;
    restoreCitationPresentation(body);
    if (!record.select) return;
    // The lexer can establish body use in raw Markdown without identifying safe DOM ranges.
    if (!body.childElementCount && needsCitationLexer(body.textContent)) return;
    presentSourceAppendix(appendix, record.view.sources);
    const sources = new Map(record.view.sources.filter(source => source.cited).map(source => [source.marker, source]));
    const links = [];
    for (const anchor of body.querySelectorAll('a[href]')) {
      if (insideAppendix(appendix, anchor)) continue;
      const source = sources.get(linkedMarker(anchor));
      if (!source?.url || source.url !== safeUrl(anchor.getAttribute('href'))) continue;
      const location = text(citationLocation(anchor, 0, anchor.textContent.length), 280);
      links.push({ anchor, source, location });
    }
    // Adding a popover changes the enclosing paragraph's text and range offsets.
    const inlineNodes = (citationNodes(body, appendix) || []).map(node => ({
      node, matches: Array.from(node.nodeValue.matchAll(/\[([A-Z]?\d{1,6})\]/g), match => ({
        match, location: text(citationLocation(node, match.index, match[0].length), 280)
      }))
    }));
    for (const { anchor, source, location } of links) {
      anchor.dataset.originalCitationLabel = anchor.textContent;
      if (anchor.hasAttribute('aria-label')) anchor.dataset.originalCitationAria = anchor.getAttribute('aria-label');
      anchor.setAttribute('aria-label', '출처 원문 열기: ' + source.title);
      anchor.textContent = '[' + source.marker + ']';
      anchor.classList.add('answer-citation-link');
      const chip = element('span'); chip.className = 'answer-citation';
      anchor.replaceWith(chip);
      chip.appendChild(anchor);
      if (citationPopover(chip, anchor, location ? { ...source, citationLocations: [location] } : source)) {
        anchor.setAttribute('aria-label', '출처 보기: ' + source.title);
      }
    }
    for (const { node, matches } of inlineNodes) {
      const fragment = document.createDocumentFragment();
      let index = 0;
      for (const { match, location } of matches) {
        const source = sources.get(match[1]);
        if (!source) continue;
        fragment.append(node.nodeValue.slice(index, match.index));
        const chip = element('span'); chip.className = 'answer-citation'; chip.dataset.marker = match[0];
        const control = button(match[0], 'inline-citation');
        control.setAttribute('aria-label', '출처 보기: ' + source.title);
        chip.appendChild(control);
        if (!citationPopover(chip, control, location ? { ...source, citationLocations: [location] } : source)) {
          control.addEventListener('click', () => record.select(source, false, control));
        }
        fragment.appendChild(chip);
        index = match.index + match[0].length;
      }
      if (index) {
        fragment.append(node.nodeValue.slice(index));
        node.replaceWith(fragment);
      }
    }
  }
  function render(answer, record, appendix) {
    record.select = null;
    record.revealCitation = null;
    renderCitationChips(answer, record);
    record.panel?.remove(); record.panel = null;
    if (!attached(answer) || !document) return false;
    try {
      const panel = element('section'); panel.dataset.answerProvenance = ''; panel.dataset.ttsIgnore = '1';
      panel.className = 'answer-provenance'; panel.setAttribute('aria-label', '이 답변의 근거 연결도');
      record.panel = panel;
      if (record.view.status === 'unavailable') {
        panel.appendChild(element('p', '이 답변의 출처 정보를 확인할 수 없습니다.'));
        insert(answer, panel); return true;
      }
      if (!record.view.sources.length) {
        panel.dataset.emptyProvenance = 'true';
        if (record.evidenceCount === 0 || answer.querySelector?.('.evidence-rail[data-role="evidence"]')) {
          panel.hidden = true;
          panel.setAttribute('aria-hidden', 'true');
          insert(answer, panel); return true;
        }
        panel.appendChild(element('p', '표시할 수 있는 외부 검색 근거가 없습니다.'));
        insert(answer, panel); return true;
      }
      if (record.view.sources.length === record.evidenceCount) panel.dataset.readableSources = '';
      const citedCount = record.view.sources.filter(source => source.cited).length;
      const referenceCount = record.view.sources.length - citedCount;
      const counts = [citedCount && '본문 인용 ' + citedCount, referenceCount && '참고 자료 ' + referenceCount]
        .filter(Boolean).join(' · ');
      const head = element('div'); head.className = 'answer-provenance-head';
      const graph = element('div', '', 'graph'); graph.className = 'answer-provenance-graph';
      graph.setAttribute('role', 'group');
      graph.setAttribute('aria-label', citedCount
        ? '답변과 출처의 연결. 방향키로 인용된 출처 사이를 이동할 수 있습니다.'
        : '답변에 제공된 참고 자료');
      const viewport = createGraphViewport(graph);
      viewport.reveal(false);
      const detail = element('div', '', 'details'); detail.className = 'answer-provenance-details'; detail.hidden = true;
      detail.id = 'answer-provenance-' + (++presentationSequence);
      const inspector = element('div', '출처 또는 연결을 선택하면 상세를 표시합니다.', 'inspector');
      inspector.className = 'answer-provenance-inspector'; inspector.setAttribute('aria-live', 'polite');
      inspector.tabIndex = -1;
      const toggle = button('근거 연결도 펼치기', 'expand', () => expand(!record.expanded));
      toggle.setAttribute('aria-expanded', 'false'); toggle.setAttribute('aria-controls', detail.id);
      const title = element('div');
      const sourceSummary = element('span', counts, 'source-summary');
      const countDescription = [citedCount && `인용한 출처 ${citedCount}개`, referenceCount && `참고 자료 ${referenceCount}개`]
        .filter(Boolean).join(' · ');
      sourceSummary.setAttribute('role', 'group');
      sourceSummary.setAttribute('aria-label', countDescription);
      sourceSummary.setAttribute('title', countDescription);
      title.append(element('strong', '답변 출처'), sourceSummary);
      head.append(title, toggle);
      panel.append(head, viewport.wrap, detail);
      detail.appendChild(inspector);
      const overflow = element('div');
      if (record.view.sources.length > GRAPH_LIMIT) {
        detail.appendChild(overflow);
        listView(record, overflow, GRAPH_LIMIT);
      }
      let fallbackList = null;
      record.expanded = false;
      panel.dataset.expanded = 'false';
      record.select = (source, relation, origin) => {
        try {
          expand(true); sourceDetails(inspector, source);
          let focusRestored = false;
          for (const role of ['source-node', 'relation']) {
            graph.querySelectorAll('[data-role="' + role + '"]').forEach(node => {
              const selected = node.__source === source && (role === 'relation') === relation;
              node.setAttribute('aria-pressed', String(selected));
              if (selected && origin) {
                node.focus();
                if (role === 'source-node' && source.cited) updateRovingTab(citedGraphNodes(), node);
                focusRestored = true;
              }
            });
          }
          if (origin && !focusRestored && (!origin.isConnected || origin.closest?.('[hidden]'))) toggle.focus();
        } catch { /* Selection is independent of streaming. */ }
      };
      record.revealCitation = source => {
        record.select(source, true);
        if (detail.hidden) return false;
        inspector.focus();
        return true;
      };
      const citedGraphNodes = () => Array.from(graph.querySelectorAll('[data-role="source-node"]'))
        .filter(node => node.__source?.cited);
      function updateRovingTab(nodes, active) {
        nodes.forEach(node => {
          node.tabIndex = node === active ? 0 : -1;
          node.dataset.navigationCurrent = String(node === active);
        });
      }
      function draw() {
        graph.replaceChildren();
        const cited = record.view.sources.filter(source => source.cited);
        const visible = (record.expanded || !cited.length ? record.view.sources : cited).slice(0, record.expanded ? GRAPH_LIMIT : 4);
        graph.dataset.nodes = String(1 + visible.length); graph.dataset.links = String(visible.length);
        const anchor = element('span', '답변', 'question-anchor');
        anchor.className = 'answer-provenance-question';
        graph.appendChild(anchor);
        visible.forEach(source => {
          const row = element('div'); row.className = 'answer-provenance-connection';
          row.dataset.sourceUse = source.cited ? 'citation' : 'reference';
          const relation = button(source.cited ? source.marker : '참고', 'relation', () => record.select(source, true, relation));
          relation.__source = source; relation.setAttribute('aria-pressed', 'false');
          relation.setAttribute('aria-label', source.title + ' · ' + (source.cited ? '본문 인용 위치' : '참고 자료'));
          const node = button(source.title, 'source-node', () => record.select(source, false, node));
          if (source.title === source.host) showDomain(node, source.host);
          node.__source = source; node.setAttribute('aria-pressed', 'false');
          node.dataset.sourceType = source.sourceType;
          if (source.cited) node.setAttribute('aria-keyshortcuts', 'ArrowLeft ArrowRight ArrowUp ArrowDown Home End');
          row.append(relation, node, sourceBadges(source));
          if (source.url) row.append(sourceOriginal(source));
          graph.appendChild(row);
        });
        const citedNodes = citedGraphNodes();
        if (citedNodes.length) updateRovingTab(citedNodes, citedNodes[0]);
      }
      function expand(value) {
        try {
          if (value === record.expanded) return;
          record.expanded = value; detail.hidden = !value;
          panel.dataset.expanded = String(value);
          toggle.setAttribute('aria-expanded', String(value));
          toggle.textContent = value ? '근거 연결도 접기' : '근거 연결도 펼치기';
          toggle.setAttribute('aria-label', toggle.textContent);
          draw();
          viewport.reveal(value);
          if (value) {
            const first = graph.querySelector('[data-role="source-node"]');
            if (first) {
              first.setAttribute('aria-pressed', 'true');
              sourceDetails(inspector, first.__source);
            }
          }
          overflow.hidden = false;
          if (fallbackList) fallbackList.hidden = true;
        } catch {
          try {
            viewport.reveal(false);
            graph.replaceChildren(element('p', '연결도를 표시할 수 없어 아래 출처 목록을 제공합니다.'));
            overflow.hidden = true;
            if (!fallbackList) {
              fallbackList = element('div');
              detail.appendChild(fallbackList);
              listView(record, fallbackList);
            }
            fallbackList.hidden = false;
          } catch { /* No stream impact. */ }
        }
      }
      panel.addEventListener('keydown', event => {
        if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) {
          const target = event.target?.closest?.('[data-role="source-node"]')
            || (event.target?.dataset?.role === 'source-node' ? event.target : null);
          const nodes = citedGraphNodes();
          const index = nodes.indexOf(target);
          if (index >= 0) {
            event.preventDefault();
            let next = index;
            if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = (index + 1) % nodes.length;
            else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = (index - 1 + nodes.length) % nodes.length;
            else if (event.key === 'Home') next = 0;
            else if (event.key === 'End') next = nodes.length - 1;
            updateRovingTab(nodes, nodes[next]);
            nodes[next].focus();
          }
          return;
        }
        if (event.key === 'Escape' && record.expanded) {
          event.preventDefault(); try { expand(false); toggle.focus(); } catch { /* No stream impact. */ }
        }
      });
      draw(); insert(answer, panel); renderCitationChips(answer, record, appendix); return true;
    } catch {
      // Preserve the same allowlisted sources if the visual layout cannot render.
      try {
        record.panel?.remove();
        const panel = element('section'); panel.dataset.answerProvenance = ''; panel.dataset.ttsIgnore = '1';
        panel.className = 'answer-provenance'; record.panel = panel;
        panel.appendChild(element('p', '연결도를 표시할 수 없어 출처 목록을 제공합니다. 실제 사용 미확인'));
        const inspector = element('div', '출처를 선택하면 상세를 표시합니다.', 'inspector');
        inspector.className = 'answer-provenance-inspector'; inspector.setAttribute('aria-live', 'polite');
        inspector.tabIndex = -1;
        panel.appendChild(inspector);
        record.select = (source, relation) => {
          try { sourceDetails(inspector, source); } catch { /* No stream impact. */ }
        };
        record.revealCitation = source => {
          record.select(source, true);
          inspector.focus();
          return true;
        };
        listView(record, panel); insert(answer, panel); return true;
      } catch { return false; }
    }
  }
  function begin(answer, value, isCurrent) {
    if (!answer || typeof answer !== 'object') return false;
    answers.get(answer)?.panel?.remove();
    const record = { identity: identity(value), isCurrent, panel: null, view: null };
    record.view = record.identity && typeof isCurrent === 'function'
      ? Object.freeze({ status: 'pending', sources: Object.freeze([]), projectionVersion: VERSION, graphKind: 'source-only' })
      : unavailable('identity');
    answers.set(answer, record);
    if (record.view.status === 'unavailable') render(answer, record);
    return record.view.status === 'pending';
  }
  function invalidate(answer, reason = 'invalidated') {
    const record = answers.get(answer);
    if (!record) return false;
    record.view = unavailable(['cancelled', 'removed', 'revoked', 'version'].includes(reason) ? reason : 'invalidated');
    render(answer, record); return true;
  }
  function finalize(answer, packet = {}) {
    if (!answer || typeof answer !== 'object') return false;
    if (!answers.has(answer)) begin(answer, packet.identity, packet.isCurrent);
    const record = answers.get(answer);
    if (record.view.status !== 'pending' || !same(record.identity, identity(packet.identity))) return false;
    const trace = typeof packet.traceTurnId === 'string' ? packet.traceTurnId.trim()
      : Number.isSafeInteger(packet.traceTurnId) && packet.traceTurnId > 0 ? String(packet.traceTurnId) : '';
    if (!attached(answer) || !current(record) || packet.sessionId !== record.identity.sessionId ||
        !trace || /^(ready|unknown|unavailable)$/i.test(trace) ||
        (packet.projectionVersion != null && packet.projectionVersion !== VERSION)) {
      invalidate(answer, 'invalidated'); return false;
    }
    // Raw ownership fields remain in this WeakMap record, never in DOM or the public view.
    record.traceTurnId = trace;
    const hasEvidenceReceipt = Array.isArray(packet.evidence);
    record.evidenceCount = hasEvidenceReceipt ? packet.evidence.length : 0;
    const appendix = hasEvidenceReceipt ? sourceAppendixBlocks(citationBody(answer), packet.answerText) : [];
    record.view = hasEvidenceReceipt
      ? Object.freeze({ status: 'ready', graphKind: 'source-only', projectionVersion: VERSION,
          sources: project(packet.evidence, packet.answerText, answer, appendix) })
      : unavailable('evidence');
    return render(answer, record, appendix);
  }
  function restore(answer, packet = {}) {
    if (!answer || typeof answer !== 'object') return null;
    const existing = answers.get(answer);
    if (existing && existing.view.status !== 'pending') return existing.view;
    const bound = attached(answer) && Number.isSafeInteger(packet.sessionId) && packet.sessionId > 0
      && Number.isSafeInteger(packet.turnId) && packet.turnId > 0
      && answer.dataset?.sessionId === String(packet.sessionId)
      && answer.dataset?.turnId === String(packet.turnId) && Array.isArray(packet.evidence);
    if (existing && (!bound || existing.identity.sessionId !== packet.sessionId)) return existing.view;
    const appendix = bound ? sourceAppendixBlocks(citationBody(answer), packet.answerText) : [];
    const record = { identity: null, isCurrent: null, panel: null,
      evidenceCount: bound ? packet.evidence.length : 0, view: bound
      ? Object.freeze({ status: 'ready', graphKind: 'source-only', projectionVersion: VERSION,
          sources: project(packet.evidence, packet.answerText, answer, appendix) }) : unavailable('identity') };
    answers.set(answer, record); render(answer, record, appendix); return view(answer);
  }
  function view(answer) { return answer && typeof answer === 'object' ? answers.get(answer)?.view || null : null; }
  function revealCitation(answer, marker) {
    const record = answers.get(answer);
    if (!attached(answer) || record?.view?.status !== 'ready' || !record.panel?.isConnected) return false;
    const source = record.view.sources.find(item => item.cited && !item.ambiguous && item.marker === marker);
    return Boolean(source && record.revealCitation?.(source));
  }
  return { begin, finalize, invalidate, restore, view, revealCitation, sourceLabel, sourceClassification,
    citationDocumentUrl: safeUrl };
});
