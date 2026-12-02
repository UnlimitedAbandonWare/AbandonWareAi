/* Presentation-only 2.5D RAG cube wait indicator, summary flow strip & answer execution map. */
((root, factory) => {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root && typeof root === 'object') root.AwxChatMechanismMap = api;
})(typeof window !== 'undefined' ? window : globalThis, () => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const NODES = Object.freeze([
    { id: 'plan', name: '계획·질문', layer: 'outer', ref: '질문 유형에 따라 Self-Ask(배경 BQ · 관계 ER · 반례 RC)와 계획 선택이 조건부로 동작할 수 있는 단계입니다.' },
    { id: 'web', name: '웹 탐색', layer: 'outer', ref: '웹 검색(Web/Codex) 경로입니다. 인덱스/캐시 모드와 실시간 검색 관측은 별개로 표기됩니다.' },
    { id: 'vector', name: '벡터 탐색', layer: 'outer', ref: '저장 문서 벡터 검색과 조건부 동적 문맥 압축(DynamicContextCompressor) 계층입니다.' },
    { id: 'graph', name: '그래프 탐색', layer: 'outer', ref: '조건부 Knowledge Graph 탐색 경로입니다. 단순 출처 연결(source-only)은 지식 그래프 추론과 다릅니다.' },
    { id: 'fusion', name: '근거 융합', layer: 'mid', ref: '다중 근거가 모일 때 가중 RRF·재순위·다양성(DPP)이 조건부 적용될 수 있으며, DBVM-X-RAG Tesseract는 별도 에이전트 패키지입니다.' },
    { id: 'answer', name: '답변 구성', layer: 'core', ref: 'FinalSigmoidGate는 내부 신호 게이트이며 답변 정확도 백분율이 아닙니다. 시간·중단·복구(ARE) 경계가 포함됩니다.' },
    { id: 'sources', name: '출처 연결', layer: 'core', ref: '프롬프트 인용 가능 근거와 최종 공개 출처, 본문 인용 칩 수를 구분하며 추정 합계 여부를 함께 표기합니다.' }
  ]);
  const mapRecords = new WeakMap();
  const pendingFrames = new WeakMap();

  function el(doc, tag, cls, text) {
    const node = doc.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function svgEl(doc, tag, attrs) {
    const node = doc.createElementNS ? doc.createElementNS(SVG_NS, tag) : doc.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  }

  function buildCubeSvg(doc, cls, size) {
    const svg = svgEl(doc, 'svg', { ...(cls ? { class: cls } : {}), viewBox: '0 0 124 104', width: size[0], height: size[1], 'aria-hidden': 'true', focusable: 'false' });
    if (cls && typeof svg.className === 'string') svg.className = cls;
    const layers = [
      ['outer', '62,8 110,28 62,48 14,28', '#7dd3fc', '1'],
      ['mid', '62,31 102,48 62,65 22,48', '#a5b4fc', '1'],
      ['core', '62,54 94,68 62,82 30,68', '#fbbf24', '1']
    ];
    for (const [layer, pts, stroke, op] of layers) {
      svg.append(svgEl(doc, 'polygon', {
        points: pts, fill: 'none', stroke, 'stroke-width': '1.6', 'stroke-linejoin': 'round',
        opacity: op, 'data-cube-layer': layer
      }));
    }
    svg.append(svgEl(doc, 'line', { x1: '62', y1: '8', x2: '62', y2: '82', stroke: '#93c5fd', 'stroke-width': '1', 'stroke-dasharray': '3 3', opacity: '0.7' }));
    return svg;
  }

  function waitLayerFor(view) {
    if (view?.step === 'answer') return 'bot';
    if (view?.step === 'search' || view?.step === 'verify' || view?.phase === 'retrieving') return 'mid';
    return 'top';
  }

  function syncWaitCube(row, view) {
    const doc = row?.ownerDocument;
    if (!row || !doc) return null;
    let cube = row.querySelector('[data-wait-cube]');
    if (!cube) {
      cube = el(doc, 'div', 'chat-wait-cube');
      cube.dataset.waitCube = '';
      cube.setAttribute('aria-hidden', 'true');
      const rails = el(doc, 'span', 'chat-wait-cube__rails');
      for (const stepKey of ['request', 'strategy', 'search', 'verify', 'answer']) {
        const dot = el(doc, 'span', 'chat-wait-cube__dot');
        dot.dataset.cubeStep = stepKey;
        dot.dataset.state = 'unseen';
        rails.append(dot);
      }
      cube.append(buildCubeSvg(doc, 'chat-wait-cube__svg', ['28', '28']), rails, el(doc, 'span', 'chat-wait-cube__phase'));
    }
    if (cube.parentNode !== row && !row.contains(cube)) {
      const status = row.querySelector('[data-chat-progress-status]') || row.firstChild;
      if (status?.after) status.after(cube);
      else row.prepend(cube);
    }
    const nextLayer = waitLayerFor(view);
    const nextSkipped = view?.retrievalSkipped ? 'true' : 'false';
    if (cube.dataset.activeLayer !== nextLayer) cube.dataset.activeLayer = nextLayer;
    if (cube.dataset.retrievalSkipped !== nextSkipped) cube.dataset.retrievalSkipped = nextSkipped;
    for (const dot of cube.querySelectorAll('[data-cube-step]')) {
      const stepEl = view?.items?.get(dot.dataset.cubeStep);
      const nextState = stepEl?.dataset?.state || 'unseen';
      if (dot.dataset.state !== nextState) dot.dataset.state = nextState;
    }
    const label = cube.querySelector('.chat-wait-cube__phase');
    const phaseMap = { top: '분석 계층', mid: '근거 계층', bot: '답변 계층' };
    const nextText = phaseMap[nextLayer];
    if (label && label.textContent !== nextText) label.textContent = nextText;
    return cube;
  }

  function graphSummaryStatus(g) {
    if (g?.activated) return { state: 'observed', node: '활성 관측', insp: '실행 시작 관측' };
    if (g?.reason && ['excluded_by_plan', 'disabled_by_request'].includes(g.reason)) {
      return { state: 'skipped', node: '계획·요청 제외', insp: '계획 또는 요청으로 제외됨' };
    }
    if (g?.subsystemState === 'SKIPPED_BY_POLICY') {
      return { state: 'skipped', node: '정책상 건너뜀', insp: '정책상 건너뜀' };
    }
    if (g?.evidenceLevel === 'planned') {
      return { state: 'unobserved', node: '계획 포함(미관측)', insp: '계획 포함 · 실행 시작 미관측' };
    }
    return { state: 'unobserved', node: '미관측', insp: '실행 여부 미관측' };
  }

  function summarizeNode(id, proj, legacy) {
    if (legacy) return { state: 'unobserved', text: '세부 정보 미관측' };
    if (!proj) return { state: 'unobserved', text: '미관측' };
    if (id === 'plan') {
      const r = proj.route;
      return r ? { state: 'observed', text: r.label } : { state: 'unobserved', text: '미관측' };
    }
    if (id === 'web') {
      const w = proj.lanes?.web;
      if (w?.outcome === 'DISABLED_BY_REQUEST') return { state: 'skipped', text: '요청 꺼짐' };
      if (w?.codex?.mode === 'indexed' && w?.codex?.searchObserved !== true) return { state: 'unobserved', text: '인덱스 · 검색 미관측' };
      if (w?.evidenceLevel === 'receipt_observed') return { state: 'observed', text: '검색 관측' };
      if (w?.evidenceLevel === 'cache_observed') return { state: 'observed', text: '캐시 사용' };
      return { state: 'unobserved', text: '미관측' };
    }
    if (id === 'vector') {
      const v = proj.lanes?.vector;
      if (v?.outcome === 'DISABLED_BY_REQUEST') return { state: 'skipped', text: '요청 꺼짐' };
      if (v?.hasConflict) return { state: 'attention', text: '영수증 충돌' };
      if (v?.evidenceLevel === 'receipt_observed') {
        if (v.returnedCount != null && v.keptCount != null) {
          return { state: 'observed', text: `후보 ${v.returnedCount}·채택 ${v.keptCount}` };
        }
        return { state: 'observed', text: '영수증 관측 · 집계 미관측' };
      }
      return { state: 'unobserved', text: '미관측' };
    }
    if (id === 'graph') {
      const st = graphSummaryStatus(proj.lanes?.graph);
      return { state: st.state, text: st.node };
    }
    if (id === 'fusion') {
      const f = proj.fusion;
      if (f) return { state: 'observed', text: `${f.methodLabel} · ${f.outputCount}건` };
      if (proj.memoryCompression || proj.documentCompression) return { state: 'observed', text: '압축 관측' };
      return { state: 'unobserved', text: '미관측' };
    }
    if (id === 'answer') {
      const hasFail = proj.lanes?.web?.codex?.deliveryState === 'PROMOTED_WITHHELD_AT_RELEASE';
      if (hasFail) return { state: 'attention', text: '공개 보류 관측' };
      return proj.observedModel ? { state: 'observed', text: proj.observedModel } : { state: 'unobserved', text: '미관측' };
    }
    const sc = proj.sourceCounts || {};
    if (sc.bodyCitations != null || sc.publicEvidence != null) {
      return { state: 'observed', text: `공개 ${sc.publicEvidence ?? '미관측'} · 본문 ${sc.bodyCitations ?? '미관측'}` };
    }
    return { state: 'unobserved', text: '미관측' };
  }

  function appendSummaryPill(doc, flow, label, value, state) {
    const pill = el(doc, 'span', 'chat-mechanism-flow-pill');
    if (state) pill.dataset.state = state;
    pill.append(el(doc, 'strong', null, label), el(doc, 'span', null, value));
    flow.append(pill);
  }

  function ensureSummaryFlow(heading, proj, legacy) {
    const doc = heading?.ownerDocument;
    if (!heading || !doc) return null;
    let flow = heading.querySelector('[data-chat-mechanism-flow]');
    if (!flow) {
      flow = el(doc, 'span', 'chat-mechanism-summary-flow');
      flow.dataset.chatMechanismFlow = '';
      heading.append(flow);
    }
    const items = legacy ? [['저장된 응답', { text: '실행 세부 정보 미관측' }]] : [
      ['경로', summarizeNode('plan', proj, false)],
      ['웹·벡터', { state: summarizeNode('web', proj, false).state === 'observed' || summarizeNode('vector', proj, false).state === 'observed' ? 'observed' : 'unobserved', text: `${summarizeNode('web', proj, false).text} / ${summarizeNode('vector', proj, false).text}` }],
      ['융합', summarizeNode('fusion', proj, false)],
      ['모델', summarizeNode('answer', proj, false)],
      ['출처', summarizeNode('sources', proj, false)]
    ];
    if (flow.childElementCount === items.length && items.every(([label, info], index) => {
      const pill = flow.children[index];
      return pill.dataset.state === info.state && pill.firstElementChild?.textContent === label
        && pill.lastElementChild?.textContent === info.text;
    })) return flow;
    flow.replaceChildren();
    for (const [k, info] of items) appendSummaryPill(doc, flow, k, info.text, info.state);
    return flow;
  }

  function findVisibleProvenance(assistant) {
    const win = assistant?.ownerDocument?.defaultView;
    const gv = win?.ChatEvidenceGraph?.view?.(assistant);
    if (!gv || gv.status !== 'ready' || !Array.isArray(gv.sources) || gv.sources.length === 0) return null;
    let sib = assistant.nextElementSibling;
    if (sib?.matches?.('.awx-trace-slot')) sib = sib.nextElementSibling;
    if (!sib?.matches?.('.answer-provenance') || sib.isConnected === false) return null;
    if (sib.hidden || sib.getAttribute('aria-hidden') === 'true' || sib.dataset?.emptyProvenance === 'true') return null;
    if (typeof win?.getComputedStyle === 'function') {
      const st = win.getComputedStyle(sib);
      if (st?.display === 'none' || st?.visibility === 'hidden') return null;
    }
    return sib;
  }

  function addObsRow(doc, dl, k, v) {
    if (!v) return;
    dl.append(el(doc, 'dt', null, k), el(doc, 'dd', null, v));
  }

  function addCompBar(doc, wrap, text, pct) {
    const row = el(doc, 'div', null, text);
    const track = el(doc, 'div', 'chat-mechanism-bar-track');
    const fill = el(doc, 'div', 'chat-mechanism-bar-fill');
    fill.style.width = `${pct}%`;
    track.append(fill);
    wrap.append(row, track);
  }

  function collectObservedRows(id, proj, rows, bars) {
    const addRow = (label, value) => { if (value) rows.push([label, value]); };
    const addBar = (title, comp, unitText) => {
      if (!comp) return;
      const pct = comp.before > 0 ? Math.max(4, Math.min(100, Math.round((comp.after / comp.before) * 100))) : 0;
      const text = `${title}: ${comp.before.toLocaleString('ko-KR')} → ${comp.after.toLocaleString('ko-KR')} ${unitText}` +
        (comp.reductionPercent != null ? ` (${comp.reductionPercent}% 감소)` : '');
      bars.push([text, pct]);
    };
    if (id === 'plan') {
      addRow('선택 경로', proj.route ? `${proj.route.label}${proj.route.reasonLabel ? ' · ' + proj.route.reasonLabel : ''}` : '미관측');
      for (const s of (proj.planStages || []).slice(0, 6)) addRow(s.stageLabel, s.statusLabel);
    } else if (id === 'web') {
      const w = proj.lanes?.web;
      addRow('웹 경로', w?.outcome === 'DISABLED_BY_REQUEST' ? '사용자 요청 꺼짐' : w?.evidenceLevel === 'receipt_observed' ? '실시간 검색 관측' : '실시간 검색 미관측');
      if (w?.codex?.mode) addRow('Codex 모드', w.codex.mode === 'indexed' && !w.codex.searchObserved ? '인덱스 모드 · 실시간 검색 미관측' : w.codex.mode);
      if (w?.codex?.deliveryState) addRow('근거 전달', w.codex.deliveryState === 'PROMOTED_WITHHELD_AT_RELEASE' ? '공개 보류 · 답변 미전달' : w.codex.deliveryState);
    } else if (id === 'vector') {
      const v = proj.lanes?.vector;
      addRow('벡터 검색', v?.hasConflict ? '영수증 불일치 (표시 보류)' : (v?.outcome || '미관측'));
      if (v?.returnedCount != null && v?.keptCount != null) {
        addRow('저장소 반환/채택', `${v.returnedCount}건 / ${v.keptCount}건`);
      } else if (v?.evidenceLevel === 'receipt_observed') {
        addRow('저장소 반환/채택', '영수증 관측 · 다중 실행으로 합산 미관측');
      }
      if (proj.documentCompression) addBar('검색 문서 압축 (건)', proj.documentCompression, '건');
      if (proj.memoryCompression) addBar('기억 압축 (UTF-16 문자)', proj.memoryCompression, '문자');
    } else if (id === 'graph') {
      const g = proj.lanes?.graph;
      addRow('그래프 탐색', graphSummaryStatus(g).insp);
      if (g?.reason) addRow('사유 코드', g.reason);
    } else if (id === 'fusion') {
      const f = proj.fusion;
      addRow('검색 융합', f ? `${f.methodLabel} · 입력 ${f.nonemptyInputs}개 · 반환 ${f.outputCount}건` : '미관측');
      if (proj.documentCompression) addBar('검색 문서 압축 (건)', proj.documentCompression, '건');
      if (proj.memoryCompression) addBar('기억 압축 (UTF-16 문자)', proj.memoryCompression, '문자');
    } else if (id === 'answer') {
      addRow('실제 모델', proj.observedModel ? `${proj.observedModel}${proj.observedProvider ? ' (' + proj.observedProvider + ')' : ''}` : '미관측');
      addRow('완료/복구', '스트림 완료·내부 복구 신호는 게이트 점수와 별개입니다.');
    } else if (id === 'sources') {
      const sc = proj.sourceCounts || {};
      addRow('인용 가능/공개/본문', `프롬프트 ${sc.promptCitable ?? '미관측'} · 공개 ${sc.publicEvidence ?? '미관측'} · 본문 ${sc.bodyCitations ?? '미관측'}`);
      if (sc.isEstimate && sc.countSourceLabel) addRow('산정 방식', sc.countSourceLabel);
    }
  }

  function updateInspector(rec) {
    const { doc, inspTitle, obsSection, archSection, jumpBtn, assistant, summary, legacy, selectedId } = rec;
    const nodeDef = NODES.find((n) => n.id === selectedId) || NODES[0];
    const jumpHidden = !findVisibleProvenance(assistant);
    if (jumpBtn.hidden !== jumpHidden) jumpBtn.hidden = jumpHidden;
    if (jumpBtn.disabled !== jumpHidden) jumpBtn.disabled = jumpHidden;
    const rows = [], compression = [];
    if (legacy || !summary?.mechanismProjection) {
      rows.push(['상태', '저장된 응답 · 이 답변에서는 실행 세부 정보가 관측되지 않음']);
    } else {
      collectObservedRows(nodeDef.id, summary.mechanismProjection, rows, compression);
    }
    const inspectorKey = JSON.stringify([nodeDef.id, rows, compression]);
    if (rec.inspectorKey === inspectorKey) return;
    inspTitle.textContent = `${nodeDef.name} 상세`;
    const dl = el(doc, 'dl');
    const bars = el(doc, 'div', 'chat-mechanism-bars');
    for (const [label, value] of rows) addObsRow(doc, dl, label, value);
    for (const [text, pct] of compression) addCompBar(doc, bars, text, pct);
    obsSection.replaceChildren(el(doc, 'h4', null, '이번 답변 관측'), dl, ...(compression.length ? [bars] : []));
    archSection.replaceChildren(el(doc, 'h4', null, '아키텍처 구조 참고 (실행 여부와 별개)'), el(doc, 'p', null, nodeDef.ref));
    rec.inspectorKey = inspectorKey;
  }

  function syncSelectedNode(rec) {
    if (rec.cubeSvg.dataset.activeNode !== rec.selectedId) rec.cubeSvg.dataset.activeNode = rec.selectedId;
    for (const [id, button] of rec.buttons) {
      const pressed = String(id === rec.selectedId);
      if (button.getAttribute('aria-pressed') !== pressed) button.setAttribute('aria-pressed', pressed);
    }
  }

  function createAnswerMap(doc, assistant) {
    const root = el(doc, 'section', 'chat-mechanism-map');
    root.dataset.chatMechanismMap = '';
    root.setAttribute('aria-label', '답변 실행 지도');
    const head = el(doc, 'div', 'chat-mechanism-map__head');
    head.append(el(doc, 'strong', 'chat-mechanism-map__title', '답변 실행 지도'), el(doc, 'span', 'chat-mechanism-map__note', '실제 관측과 구조 설명을 구분해 표시합니다.'));
    const grid = el(doc, 'div', 'chat-mechanism-map__grid');
    const stage = el(doc, 'div', 'chat-mechanism-map__stage');
    const cubeRow = el(doc, 'div', 'chat-mechanism-cube-row');
    const cubeSvg = buildCubeSvg(doc, 'chat-mechanism-cube-svg', ['124', '104']);
    const nodesBox = el(doc, 'div', 'chat-mechanism-nodes');
    const buttons = new Map();
    const rec = {
      doc, assistant, root, cubeSvg, buttons, selectedId: 'plan', summary: null, legacy: false,
      inspTitle: el(doc, 'h3', 'chat-mechanism-inspector__title'),
      obsSection: el(doc, 'div', 'chat-mechanism-inspector__section'),
      archSection: el(doc, 'div', 'chat-mechanism-inspector__section'),
      jumpBtn: el(doc, 'button', 'chat-mechanism-jump-sources', '연결된 출처 섹션으로 이동')
    };
    rec.obsSection.dataset.inspectorObserved = '';
    rec.archSection.dataset.inspectorArchitecture = '';
    rec.jumpBtn.type = 'button';
    rec.jumpBtn.dataset.mechanismProvenanceJump = '';
    for (const def of NODES) {
      const btn = el(doc, 'button', 'chat-mechanism-node');
      btn.type = 'button';
      btn.dataset.nodeId = def.id;
      btn.setAttribute('aria-pressed', def.id === 'plan' ? 'true' : 'false');
      btn.append(el(doc, 'span', 'chat-mechanism-node__name', def.name), el(doc, 'span', 'chat-mechanism-node__state', '미관측'));
      btn.addEventListener('click', () => {
        rec.selectedId = def.id;
        syncSelectedNode(rec);
        updateInspector(rec);
      });
      buttons.set(def.id, btn);
      nodesBox.append(btn);
    }
    rec.jumpBtn.addEventListener('click', () => {
      const prov = findVisibleProvenance(rec.assistant);
      if (!prov) { rec.jumpBtn.disabled = true; rec.jumpBtn.hidden = true; return; }
      prov.scrollIntoView?.({ block: 'nearest' });
      const target = prov.querySelector('a,button,[tabindex]:not([tabindex="-1"]),summary') || prov;
      if (!target.hasAttribute('tabindex') && !/^(A|BUTTON|SUMMARY)$/.test(target.tagName)) target.setAttribute('tabindex', '-1');
      target.focus?.({ preventScroll: true });
    });
    const inspector = el(doc, 'div', 'chat-mechanism-inspector');
    inspector.append(rec.inspTitle, rec.obsSection, rec.archSection, rec.jumpBtn);
    cubeRow.append(cubeSvg, nodesBox);
    stage.append(cubeRow);
    grid.append(stage, inspector);
    root.append(head, grid);
    return rec;
  }

  function applyAnswerMap(assistant, stageView, summary, options) {
    const panel = stageView?.panel;
    const doc = panel?.ownerDocument;
    if (!assistant || !panel || !doc || panel.isConnected === false) return;
    let rec = mapRecords.get(assistant);
    if (!rec || !panel.contains(rec.root)) {
      rec = createAnswerMap(doc, assistant);
      mapRecords.set(assistant, rec);
      const heading = panel.querySelector('summary');
      if (heading?.after) heading.after(rec.root);
      else panel.prepend(rec.root);
    }
    rec.summary = summary;
    rec.legacy = Boolean(options?.legacyUnobserved);
    syncSelectedNode(rec);
    const proj = rec.legacy ? null : summary?.mechanismProjection;
    for (const def of NODES) {
      const btn = rec.buttons.get(def.id);
      const info = summarizeNode(def.id, proj, rec.legacy);
      if (btn.dataset.state !== info.state) btn.dataset.state = info.state;
      const label = btn.querySelector('.chat-mechanism-node__state');
      if (label.textContent !== info.text) label.textContent = info.text;
    }
    ensureSummaryFlow(panel.querySelector('summary'), proj, rec.legacy);
    updateInspector(rec);
  }

  function cleanupAnswerMap(assistant) {
    const win = assistant?.ownerDocument?.defaultView || (typeof window !== 'undefined' ? window : null);
    const frameId = pendingFrames.get(assistant);
    if (frameId != null && typeof win?.cancelAnimationFrame === 'function') win.cancelAnimationFrame(frameId);
    pendingFrames.delete(assistant);
    mapRecords.delete(assistant);
  }

  function syncAnswerMap(assistant, stageView, summary, options = {}) {
    if (!assistant || !stageView?.panel) return;
    const win = stageView.panel.ownerDocument?.defaultView || (typeof window !== 'undefined' ? window : null);
    const hasExisting = Boolean(mapRecords.get(assistant)?.root && stageView.panel.contains(mapRecords.get(assistant).root));
    if (!hasExisting || typeof win?.requestAnimationFrame !== 'function') {
      applyAnswerMap(assistant, stageView, summary, options);
      return;
    }
    const prevId = pendingFrames.get(assistant);
    if (prevId != null && typeof win.cancelAnimationFrame === 'function') win.cancelAnimationFrame(prevId);
    const id = win.requestAnimationFrame(() => {
      pendingFrames.delete(assistant);
      applyAnswerMap(assistant, stageView, summary, options);
    });
    pendingFrames.set(assistant, id);
  }

  return Object.freeze({ syncWaitCube, ensureSummaryFlow, syncAnswerMap, cleanupAnswerMap, findVisibleProvenance });
});
