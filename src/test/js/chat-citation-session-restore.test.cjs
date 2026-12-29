const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const chat = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
const topLevel = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;
function declaration(name) {
  const start = new RegExp('\n(?:async function|function|const) ' + name + '\\b').exec(chat);
  assert.ok(start, 'missing declaration ' + name);
  const rest = chat.slice(start.index + 1);
  const next = topLevel.exec(rest);
  return next ? rest.slice(0, next.index) : rest;
}
function load(names, sandbox) {
  const context = vm.createContext(sandbox);
  vm.runInContext(names.map(declaration).join('\n'), context);
  return context;
}

class Element {
  constructor(tag='div') { this.tagName=tag.toUpperCase(); this.dataset={}; this.children=[]; this.ownText=''; this.className=''; this.attributes={}; }
  get textContent() { return this.ownText + this.children.map(c=>c.textContent).join(''); }
  set textContent(v) { this.ownText=''; this.children=[]; if (v) this.appendChild(new TextNode(v)); }
  get childNodes() { return this.children; }
  get childElementCount() { return this.children.length; }
  get lastElementChild() { return this.children.at(-1); }
  append(...nodes) { for (const n of nodes.flat()) this.appendChild(n); }
  appendChild(node) { if (typeof node==='string') node=new TextNode(node); node.parentElement=this; this.children.push(node); return node; }
  prepend(node) { if (typeof node==='string') node=new TextNode(node); node.parentElement=this; this.children.unshift(node); return node; }
  replaceChildren(...nodes) { this.children=[]; this.append(...nodes); }
  replaceWith(...nodes) { const p=this.parentElement; if(!p) return; const i=p.children.indexOf(this); const real=n=>typeof n==='string'?new TextNode(n):n; const xs=nodes.map(real); xs.forEach(n=>n.parentElement=p); p.children.splice(i,1,...xs); }
  setAttribute(k,v) { this.attributes[k]=String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  addEventListener() {}
  matches(selector) { return selector.split(',').some(s => (s.trim().startsWith('.') ? this.className.split(/\s+/).includes(s.trim().slice(1)) : this.tagName===s.trim().toUpperCase())); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) { const out=[]; const visit=n=>{ for(const c of n.children||[]) { if(c.nodeType!==3 && c.matches(selector)) out.push(c); visit(c); } }; visit(this); return out; }
  contains(node) { return this.children.includes(node) || this.children.some(c=>c.contains?.(node)); }
}
class TextNode {
  constructor(text='') { this.nodeType=3; this.nodeValue=String(text); this.parentElement=null; }
  get textContent() { return this.nodeValue; }
  replaceWith(...nodes) { const p=this.parentElement; if(!p)return; const i=p.children.indexOf(this); const xs=nodes.map(n=>typeof n==='string'?new TextNode(n):n); xs.forEach(n=>n.parentElement=p); p.children.splice(i,1,...xs); }
}
const doc = { createElement: tag => new Element(tag), createTextNode: text => new TextNode(text) };

function loadStreamHelpers() {
  return load(['stripAssistantReasoningBlocks','rememberAssistantStreamText','clearAssistantStreamTextBuffer','authoritativeFinalAnswerText','pairedEmphasisMatch'], {
    assistantStreamTextBuffers: new WeakMap(), filterAssistantReasoningChunk: x => String(x||""), assistantReasoningStates: new WeakMap(), window: {}
  });
}

test('terminal answer buffer survives arbitrary delimiter and SSE chunk splits without using capped aria text', () => {
  const c = loadStreamHelpers();
  const bubble = { dataset: { ariaText: 'CAPPED' } };
  const chunks = ['앞 **강조', '(대상)**, 뒤 ', '__둘째', ' 값__'];
  for (const part of chunks) c.rememberAssistantStreamText(bubble, part);
  const final = c.authoritativeFinalAnswerText({ data: null }, bubble);
  assert.equal(final.source, 'filtered-stream-buffer');
  assert.equal(final.text, '앞 **강조(대상)**, 뒤 __둘째 값__');
  assert.notEqual(final.text, 'CAPPED');
  assert.deepEqual(c.pairedEmphasisMatch(final.text.slice(final.text.indexOf('**'))).content, '강조(대상)');
  assert.equal(c.pairedEmphasisMatch('__둘째 값__').content, '둘째 값');
  const authoritative = c.authoritativeFinalAnswerText({ data: '서버 최종본' }, bubble);
  assert.equal(authoritative.text, '서버 최종본');
  assert.equal(authoritative.source, 'terminal');
  c.clearAssistantStreamTextBuffer(bubble);
  assert.equal(c.authoritativeFinalAnswerText({ data: null }, bubble).source, 'missing');
});

test('buffered text is replay-aware and is not a publishable answer after clearing', () => {
  const c = loadStreamHelpers();
  const bubble = {};
  c.rememberAssistantStreamText(bubble, '전체 답변 시작');
  c.rememberAssistantStreamText(bubble, '전체 답변 시작 이어짐');
  assert.equal(c.authoritativeFinalAnswerText({}, bubble).text, '전체 답변 시작 이어짐');
  c.clearAssistantStreamTextBuffer(bubble);
  assert.equal(c.authoritativeFinalAnswerText({}, bubble).text, '');
});

function loadEvidenceRail() {
  const noop=()=>{};
  const context={
    window:{}, document:doc, Set,
    state:{}, dom:{}, currentTurnHealthOverlay:{kind:'ready'}, currentTurnRecoveryState:{}, UNKNOWN_ANSWER_MODES:new Set(),
    shouldSuppressMessageDiagnostics:()=>false, citedEvidenceMarkersFromText:()=>new Set(), isRenderableEvidenceItem:item=>Boolean(item?.source||item?.url||item?.title),
    markChatDiagnosticNode:noop, recordChatTransitionDebug:noop, selectPrimaryDiagnostic:noop, renderPrimaryDiagnostic:noop,
    presentObservedDecision:noop, renderDecisionRibbon:noop, rememberVisibleTurnEvidence:noop,
    mountEvidenceRail:(holder,target)=>{target?.appendChild?.(holder);return holder},
    evidenceTitle:item=>item?.title||'', evidenceHost:()=> '', evidenceValue:()=> '', evidenceSnippet:()=> '',
    appendMessage:()=>new Element(), restoredMessageRenderState:()=>({}), enhanceAnswerPresentation:noop,
    renderExecutionModeReceipt:noop, renderRestoredTurnTrace:noop, executionModeReceipts:new WeakMap(), scrollChatToLatestAssistant:noop, evidenceMarker:item=>item?.marker||"", evidenceAnswerTextIndex:()=>0, safeDebugCockpitDetail:v=>String(v??""), evidenceUrl:item=>item?.source||item?.url||"", isPlaceholderEvidenceText:()=>false
  };
  return load(['normalizedAnswerMode','finalAnswerMode','projectExecutionTraceForEvidence','evidenceTraceFacts','boundedEvidenceCount','hasPositiveEvidenceCount','successfulRetrievalCount','evidenceRetrievalRows','sameTurnEvidenceRailInput','allExecutedRetrievalsZero','webRetrievalReturnedHits','finalVerificationIncompleteWithZeroPublicCitations','emptyEvidenceState','prioritizedEvidenceItems','evidenceCitationState','presentEvidenceQuality','hasExplicitExternalUnavailable','appendEvidenceQualityBadge','evidenceRailSignature','latestEvidenceRail','mountEvidenceRail','renderEvidenceRail','appendRestoredTranscriptMessage',
    'strictBackendSessionId', 'normalizeMessageTurnId', 'TURN_TRACE_SNAPSHOT_ID', 'TURN_TRACE_FIELD_KEY',
    'TURN_TRACE_FIELD_VALUE', 'TURN_TRACE_MAX_ENTRIES', 'TURN_TRACE_MAX_FIELDS', 'validateTurnTraces',
    'turnTracesByTurnId', 'validateSessionDetail', 'rememberAnswerBody','visibleAnswerElement','hasVisibleAnswer',
    'restorePersistedRunAnswer'], context);
}

const terminalTrace = {
  facts: {
    'prompt.webCount': 5, 'prompt.citableEvidenceCount': 5,
    'finalAnswer.publicEvidenceCount': 0, 'finalAnswer.releaseStatus': 'UNVERIFIED',
    'finalAnswer.releaseReason': 'verification_supported_subset', 'factVerifier.terminalReason': 'insufficient'
  },
  searches: [{ provider:'Brave', outcome:'OK', returnedCount:8, afterFilterCount:8 }]
};

test('same-turn evidence policy distinguishes positive, explicit empty, omission, and terminal zero diagnostic', () => {
  const c=loadEvidenceRail();
  const ctx={executionTrace:terminalTrace};
  const positive=c.sameTurnEvidenceRailInput([{marker:'W1',title:'Exact',source:'https://docs.example/a'}],ctx);
  assert.equal(positive.receipt,'positive');
  assert.equal(positive.render,true);
  const empty=c.sameTurnEvidenceRailInput([],ctx);
  assert.equal(empty.receipt,'explicit-empty');
  const omitted=c.sameTurnEvidenceRailInput(undefined,ctx);
  assert.equal(omitted.receipt,'omitted-terminal-zero');
  assert.equal(omitted.diagnosticOnly,true);
  assert.equal(omitted.evidence.length,0);
  const unknown=c.sameTurnEvidenceRailInput(undefined,{executionTrace:{facts:{},searches:[]}});
  assert.equal(unknown.render,false);
  assert.equal(unknown.receipt,'omitted');
});

test('explicit empty revokes stale cached rail while omitted terminal-zero stays diagnostic and non-actionable', () => {
  const c=loadEvidenceRail();
  const target=new Element();
  target.__awxEvidenceRailItems=[{marker:'W9',title:'foreign',source:'https://foreign.example/x'}];
  const explicit=c.renderEvidenceRail([],target,{answerText:'답변',executionTrace:terminalTrace,evidenceReceipt:'explicit-empty',diagnosticOnly:true});
  assert.equal(explicit.dataset.explicitEmpty,'true');
  assert.equal(explicit.dataset.evidenceReceipt,'explicit-empty');
  assert.equal(explicit.dataset.count,'0');
  assert.deepEqual(target.__awxEvidenceRailItems,[]);
  target.__awxEvidenceRailItems=[{marker:'W9',title:'foreign',source:'https://foreign.example/x'}];
  const omitted=c.renderEvidenceRail(undefined,target,{answerText:'답변',executionTrace:terminalTrace,evidenceReceipt:'omitted-terminal-zero',diagnosticOnly:true});
  assert.equal(omitted.dataset.evidenceReceipt,'omitted-terminal-zero');
  assert.equal(omitted.dataset.count,'0');
  assert.match(omitted.textContent,/검색 자료 확보 · 답변 검증 미완료/);
});

test('restored transcript positive evidence is same-answer authority and orphan markers do not create items', () => {
  const c=loadEvidenceRail();
  const exact={marker:'W1',title:'Exact Docs',source:'https://docs.example/exact'};
  const node=c.appendRestoredTranscriptMessage({role:'assistant',content:'정확한 주장 [W1] 그리고 orphan [W99]',turnId:7,evidence:[exact],executionTrace:terminalTrace},44,new Map());
  assert.deepEqual(node.__awxEvidenceRailItems,[exact]);
  const orphan=c.sameTurnEvidenceRailInput([],{executionTrace:{facts:{},searches:[]}});
  assert.equal(orphan.evidence.length,0);
});

const restoreProvenanceCases = [
  { name: 'recent history mode', fields: { executionTrace: { facts: { 'answer.mode': 'HISTORY_RECENT' } } },
    live: { answerMode: 'HISTORY_RECENT' }, context: 'history-fallback', badge: '최근 대화 기록' },
  { name: 'recent history model from the exact turn trace', turnFields: { modelUsed: 'history:fallback:recent' },
    live: { model: 'history:fallback:recent' }, context: 'history-fallback', badge: '최근 대화 기록' },
  { name: 'current-turn memory', fields: { answer_mode: 'HISTORY_CURRENT_TURN' },
    live: { answerMode: 'HISTORY_CURRENT_TURN' }, context: 'current-turn-memory', badge: '대화 맥락 답변' },
  { name: 'local fallback', fields: { executionTrace: { facts: { 'answer.mode': 'FALLBACK_LOCAL' } } },
    live: { answerMode: 'FALLBACK_LOCAL' }, context: 'local-fallback', badge: '로컬 안전 응답' },
  { name: 'observed model', fields: { executionTrace: { facts: { observedModel: 'history:fallback:current-turn' } } },
    live: { model: 'history:fallback:current-turn' }, context: 'current-turn-memory', badge: '대화 맥락 답변' },
  { name: 'message model alias', fields: { model_used: 'fallback:local' },
    live: { model: 'fallback:local' }, context: 'local-fallback', badge: '로컬 안전 응답' },
  { name: 'ordinary unverified answer', fields: { executionTrace: { facts: {
    'orch.mode': 'HISTORY_RECENT', requestedModel: 'history:fallback:recent', 'finalAnswer.releaseStatus': 'UNVERIFIED'
  } } }, live: {}, context: 'no-external-evidence', badge: '대화 맥락/일반 답변' }
];

for (const { name, fields, turnFields, live, context, badge } of restoreProvenanceCases) {
  test(`all persisted answer paths preserve live evidence rail provenance for ${name}`, async () => {
    const c = loadEvidenceRail();
    const sid = 44;
    const turnId = 7;
    const answer = '답변';
    const run = { sessionId: sid };
    const message = { role: 'assistant', content: answer, turnId, evidence: [], ...fields };
    const turnTraces = [{ turnId: 99, snapshotId: 'other', fields: { modelUsed: 'history:fallback:recent' } }];
    if (turnFields) turnTraces.push({ turnId, snapshotId: 'exact', fields: turnFields });
    const receipt = {currentRun:true,persisted:true,userMessageId:6,assistantMessageId:turnId,lastAssistant:answer};
    const detail = { id: sid, messages: [message,{role:'user',turnId:6,content:'question'}], turnTraces, modelUsed: 'history:fallback:recent' };
    const validated = c.validateSessionDetail(sid, detail);
    c.state.currentSessionId = sid;
    c.apiCall = async () => ({ json: async () => detail });
    c.chatTraceRequestUrl = url => url;
    c.normalizeSessionIdValue = id => id;
    c.sameActiveRunIdentity = candidate => candidate === run;
    c.visibleFinalRuns = new WeakMap();

    const expected = c.renderEvidenceRail([], new Element(), { answerText: answer, ...live });
    const transcript = c.appendRestoredTranscriptMessage(validated.messages[0], sid, c.turnTracesByTurnId(validated.turnTraces));
    const target = new Element();
    target.isConnected = true;
    target.dataset = { turnId: String(turnId), sessionId: String(sid), speaker:'assistant', state:'ready' };
    c.dom.chatMessages = { children:[target] };
    Object.assign(c,{renderedAnswerBodies:new WeakMap(),streamCancelRequested:false,isAssistantStreamStopped:()=>false});
    target.textContent=answer;
    c.rememberAnswerBody(target,answer);
    target.__awxEvidenceRailItems = [{ marker: 'W1', title: 'Stale', source: 'https://docs.example/stale' }];
    assert.equal(await c.restorePersistedRunAnswer(run, receipt, target), true);

    const liveFinal = new Element();
    c.dom.chatMessages = { children: [liveFinal] };
    liveFinal.isConnected=true;
    Object.assign(liveFinal.dataset,{speaker:'assistant',state:'ready'});
    liveFinal.textContent=answer;
    c.rememberAnswerBody(liveFinal,answer);
    c.visibleFinalRuns.set(liveFinal, run);
    assert.equal(await c.restorePersistedRunAnswer(run, receipt), true);

    for (const [path, node] of Object.entries({ transcript, target, liveFinal })) {
      const rail = node.querySelector('.evidence-rail');
      assert.ok(rail, `${path} mounted an evidence rail`);
      assert.equal(rail.dataset.context, context, path);
      assert.ok(rail.textContent.includes(badge), path);
      assert.equal(rail.getAttribute('aria-label'), expected.getAttribute('aria-label'), path);
      assert.equal(rail.dataset.evidenceReceipt, 'explicit-empty', path);
      assert.equal(rail.dataset.count, '0', path);
      assert.deepEqual(node.__awxEvidenceRailItems, [], path);
    }
  });
}

function loadModelHelpers() {
  const modelSelect=new Element('select');
  modelSelect.options=[];
  const modelEvents=[];
  modelSelect.dispatchEvent=event=>modelEvents.push(event.type);
  modelSelect.prepend=function(o){this.options.unshift(o);return o};
  modelSelect.appendChild=function(o){this.options.push(o);return o};
  const mode=new Element('select'); mode.value='auto';
  const sandbox={
    document:doc, state:{currentSessionId:44}, dom:{modelSelect,modelSelectionMode:mode,modelStatus:new Element(),googleSearchRescue:{dataset:{rescueOwnerScopeId:'owner-a'}}},
    pendingRestoredModelRoute:null, restoredSessionHydrationGeneration:3, localControlOverrideActive:false, chatModelCatalogReady:true,
    lastRestoredModelNotice:null, Event,
    normalizeSessionIdValue:v=>Number.isFinite(Number(v))&&Number(v)>0?Number(v):null,
    requestedModelLabel:v=>v, setStatusRailValue:(el,text)=>{el.textContent=text}, syncControlStatus:()=>{}
  };
  const c=load(['restoredSelectionMode','selectableOptionForValue','currentRestoredRouteOwnerScope','clearPendingRestoredModelRoute','rememberPendingRestoredModelRoute','pendingRestoredModelRouteIsCurrent','notifyRestoredModelRoute','ensureUnavailableRestoredModelOption','applyPendingRestoredModelRoute'],sandbox);
  return {c,modelSelect,mode,sandbox,modelEvents};
}

test('delayed catalog applies the exact pending strict route only when selectable', () => {
  const {c,modelSelect,mode,modelEvents}=loadModelHelpers();
  c.rememberPendingRestoredModelRoute('chatgpt-oauth:gpt-6.2-sol','strict',44);
  assert.equal(c.applyPendingRestoredModelRoute({hydrated:false}),false);
  const opt=new Element('option'); opt.value='chatgpt-oauth:gpt-6.2-sol'; opt.disabled=false;
  modelSelect.options.push(opt);
  assert.equal(c.applyPendingRestoredModelRoute({hydrated:true}),true);
  assert.equal(modelSelect.value,'chatgpt-oauth:gpt-6.2-sol');
  assert.equal(mode.value,'strict');
  assert.deepEqual(modelEvents,['awx:session-model-restored']);
});

test('manual override and stale owner/session cancel a pending restored route', () => {
  const {c,sandbox}=loadModelHelpers();
  c.rememberPendingRestoredModelRoute('chatgpt-oauth:gpt-6.2-sol','strict',44);
  sandbox.localControlOverrideActive=true;
  assert.equal(c.applyPendingRestoredModelRoute({hydrated:true}),false);
  assert.equal(sandbox.pendingRestoredModelRoute,null);
  sandbox.localControlOverrideActive=false;
  c.rememberPendingRestoredModelRoute('chatgpt-oauth:gpt-6.2-sol','strict',44);
  sandbox.state.currentSessionId=45;
  assert.equal(c.applyPendingRestoredModelRoute({hydrated:true}),false);
  assert.equal(sandbox.pendingRestoredModelRoute,null);
});

test('unavailable strict route is communicated without silently switching admission', () => {
  const {c,modelSelect,sandbox}=loadModelHelpers();
  c.rememberPendingRestoredModelRoute('chatgpt-oauth:gpt-6.2-sol','strict',44);
  assert.equal(c.applyPendingRestoredModelRoute({hydrated:true}),false);
  assert.equal(modelSelect.value,'chatgpt-oauth:gpt-6.2-sol');
  assert.equal(sandbox.chatModelCatalogReady,false);
  const unavailable=modelSelect.options.find(o=>o.value==='chatgpt-oauth:gpt-6.2-sol');
  assert.equal(unavailable.disabled,true);
  assert.match(sandbox.dom.modelStatus.textContent,/사용 불가/);
});
