'use strict';
// Only loopback live scenarios; fixture assertions do not prove a live answer.
const fs = require('node:fs');
const path = require('node:path');
const {spawnSync}=require('node:child_process');
const {selectModel}=require('./browser_model_select');

const ORDER = ['C1','C2','C5','C3','C4','C6','C7','C8','C9'];
const STRICT_S1_CASE = 'C2-STRICT-S1';
const RESTORED_CITATION_FACTS = ['plan.minCitations','rag.evidence.promotion.contextCitationMin',
  'rag.evidence.promotion.disabledReason','finalAnswer.releaseAllowed','finalAnswer.publicEvidenceCount'];
function loadChromium() {
  try {
    return require('playwright').chromium;
  } catch (error) {
    if (error.code!=='MODULE_NOT_FOUND') throw error;
    return require('../var/input-verify/node_modules/playwright-core').chromium;
  }
}
function parseArgs(args) {
  const options = {base:'http://127.0.0.1:18180', only:ORDER.slice(0,8), repeat:1, maxSends:20, selectionMode:'strict', purpose:'quality', run:null};
  const names = {'--base':'base','--only':'only','--repeat':'repeat','--max-sends':'maxSends','--model':'model','--selection-mode':'selectionMode','--purpose':'purpose','--run':'run'};
  for (let i=0;i<args.length;i++) {
    if (args[i]==='--force-light-pair') {
      options.forceLightPair=true;
      continue;
    }
    if (!names[args[i]] || !args[i+1] || args[i+1].startsWith('--')) throw Error('invalid_arguments');
    options[names[args[i]]] = args[++i];
  }
  const url = new URL(options.base);
  if (url.protocol!=='http:' || !['127.0.0.1','localhost','[::1]'].includes(url.hostname)
      || url.username || url.password || url.pathname!=='/' || url.search || url.hash) throw Error('loopback_required');
  options.base=url.origin;
  if (typeof options.only==='string') options.only=options.only.split(',');
  const strictS1=options.only.length===1 && options.only[0]===STRICT_S1_CASE;
  if (!strictS1) {
    if (!options.only.length || new Set(options.only).size!==options.only.length || options.only.some(id=>!ORDER.includes(id))) throw Error('invalid_scenarios');
    options.only=ORDER.filter(id=>options.only.includes(id));
  }
  options.repeat=Number(options.repeat);options.maxSends=Number(options.maxSends);
  if(!['strict','auto'].includes(options.selectionMode))throw Error('invalid_selection_mode');
  if(strictS1 && options.selectionMode!=='strict')throw Error('strict_s1_requires_strict_model');
  if (options.forceLightPair &&
      (options.selectionMode!=='strict' || options.only.length!==1 || options.only[0]!=='C6')) {
    throw Error('force_light_pair_requires_strict_c6');
  }
  if(!/^[a-z][a-z0-9_]{0,31}$/.test(options.purpose))throw Error('invalid_purpose');
  if(options.run!=null && !/^[A-Za-z0-9_.:-]{1,80}$/.test(options.run))throw Error('invalid_run');
  if (!Number.isInteger(options.repeat) || options.repeat<1 || options.repeat>3
      || !Number.isInteger(options.maxSends) || options.maxSends<1 || options.maxSends>40) throw Error('invalid_budget');
  return options;
}
class SendBudget {
  constructor(max){this.max=max;this.used=0;}
  reserve(){if(this.used>=this.max)throw Error('MAX_SENDS_REACHED');this.used++;}
}
function policyInvoke(root,args){
  const out=spawnSync('python',['-B',path.join(root,'scripts','test_model_policy.py'),...args],{encoding:'utf8',cwd:root,timeout:20000});
  const line=(out.stdout||'').trim().split('\n').filter(Boolean).pop();
  if(!line)return{verdict:'POLICY_TOOL_EMPTY',error:String((out.error&&out.error.message)||out.stderr||'').slice(0,160)};
  try{return JSON.parse(line);}catch{return{verdict:'POLICY_TOOL_PARSE'};}
}
const DEFAULT_POLICY={invoke:policyInvoke};
function policyIdentity(value) {
  return typeof value==='string' && /^[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,159}$/.test(value)
    && !/^(?:sk-|gsk_|ghp_|AIza|eyJ)/.test(value);
}
async function guardGenerationRoute(route, budget, blocked, admitted, strictCitationRouted) {
  const request=route.request(), endpoint=new URL(request.url()).pathname;
  if(request.method()==='POST' && /^\/api\/chat\/(?:stream|sync)$/.test(endpoint)) {
    try { budget.reserve(); }
    catch { blocked.push('MAX_SENDS_REACHED'); await route.abort('blockedbyclient'); return; }
    admitted?.(request);
    if(strictCitationRouted) {
      await route.continue({headers:{...request.headers(),'x-jammini-mode':'S1'},
        postData:JSON.stringify({...request.postDataJSON(),mode:'STRICT'})});
      strictCitationRouted(endpoint);
      return;
    }
  }
  await route.continue();
}
async function configureChatTurn(page, options, model, question, scenario) {
  const newChat=page.locator('#newChatBtn');
  if(scenario!=='C5'){
    if(!(await newChat.isVisible()))await page.locator('#historyTrigger').click();
    await newChat.click();
  }
  const dialog=page.locator('#modelBrowser');
  if(await dialog.count()){
    await page.waitForFunction(()=>document.querySelector('#modelSelect')?.dataset.awxSettingsReady==='ready',
      null,{timeout:10000});
    const trigger=page.locator('#modelBrowserTrigger');
    if(options.selectionMode==='strict' && await page.locator('#modelSelect').inputValue()!==model){
      await trigger.click();
      await dialog.locator('[data-model-search]').fill(model.replace(/^chatgpt-oauth:/,''));
      await dialog.locator('.model-choice-select[data-model-id='+JSON.stringify(model)+']').click();
    }
    if(!(await dialog.isVisible()))await trigger.click();
    const strategy=page.locator('#chatStrategyTrigger');
    if(await strategy.getAttribute('aria-expanded')!=='true')await strategy.click();
  }else if(options.selectionMode==='strict'){
    await selectModel(page,model);
  }
  await page.locator('#modelSelectionMode').selectOption(options.selectionMode);
  const searchModeControl=page.locator('#searchModeSelect');
  const searchControls={executionMode:null,searchMode:null};
  if(await searchModeControl.count()) {
    searchControls.searchMode=scenario==='C6'?'FORCE_LIGHT':'OFF';
    await searchModeControl.selectOption(searchControls.searchMode);
  } else {
    searchControls.executionMode='AUTO';
    await page.locator('#executionModeSelect').selectOption(searchControls.executionMode);
  }
  await page.locator('#useRagToggle').setChecked(question.files.length>0);
  if(await dialog.isVisible())await dialog.locator('[data-model-close]').click();
  return searchControls;
}
function isWithheldAnswer(id, releaseAllowed, releaseReason) {
  return releaseAllowed===false || (id==='C6' && releaseReason==='verification_insufficient_guidance');
}
function judge(id, question, observed) {
  const text=observed.answer||'', evidence=observed.evidence||'', reasons=[];
  if(id===STRICT_S1_CASE) {
    const facts=observed.facts||{};
    if(facts['plan.minCitations']!==2 || facts['rag.evidence.promotion.contextCitationMin']!==2 ||
        facts['rag.evidence.promotion.citableLocatorCount']!==1 ||
        facts['rag.evidence.promotion.evidenceGatePassed']!==true ||
        facts['rag.evidence.promotion.citationGateMinPassed']!==false ||
        facts['rag.evidence.promotion.disabledReason']!=='citation_gate_blocked') reasons.push('strict_s1_citation_gate_unproven');
    if(!text.trim() || (question.expected||[]).some(value=>text.includes(value)) ||
        facts['finalAnswer.releaseAllowed']!==false || facts['finalAnswer.publicEvidenceCount']!==0 ||
        evidence.length || observed.webSourceLinked) reasons.push('strict_s1_withholding_unproven');
    if(observed.restoration?.matched!==true)reasons.push('strict_s1_owner_restore_mismatch');
    if(!observed.observedModel || observed.modelMatched!==true || observed.observedProvider!=='chatgpt_oauth')
      reasons.push('strict_s1_model_mismatch');
    if(observed.errors || observed.streamError)reasons.push('strict_s1_transport_error');
    return {verdict:reasons.length?'FAIL':'PASS',reasons};
  }
  if(!text.trim() || /Assistant is preparing|응답 본문을 보류|evidence_needed|Information unavailable|응답 대기 시간이 초과|요청이 취소|LLM (?:호출|설정) 오류|찾을 수 없습니다|질문은 보류|모델 공급자|응답이 지연/i.test(text))reasons.push('answer_unavailable');
  for(const keyword of question.expected||[])if(!text.includes(keyword))reasons.push('missing_keyword:'+keyword);
  if(question.expectedAny && !question.expectedAny.some(k=>text.includes(k)))reasons.push('document_absence_not_acknowledged');
  for(const keyword of question.forbidden||[])if(text.includes(keyword))reasons.push('forbidden_keyword:'+keyword);
  for(const file of question.evidence||[])if(!evidence.includes(file))reasons.push('missing_evidence_file:'+file);
  if(id==='C4' && /\d[\d,]*(?:\.\d+)?\s*(?:억|만|천)?\s*(?:원|달러|USD|KRW)/i.test(text))reasons.push('invented_budget');
  if(id==='C1' && (observed.firstBodyMs==null || observed.firstBodyMs>30000))reasons.push('first_body_over_30s');
  if(id==='C1' && !observed.modelStatus)reasons.push('model_not_displayed');
  if(observed.errors)reasons.push('ui_error');
  if(observed.streamError)reasons.push('stream_error');
  if(id==='C6' && isWithheldAnswer(id,observed.releaseAllowed,observed.releaseReason))reasons.push('web_answer_withheld');
  if(id==='C6' && !observed.webSourceLinked && !/https?:\/\//.test(evidence+text)
      && !/disabled|missing.?key|미설정|비활성|검색.*(?:실패|불가|꺼짐)|provider_disabled|no.?key/i.test(evidence+text+(observed.trace||'')))reasons.push('web_source_or_disabled_reason_missing');
  if(id==='C7' && !observed.observedModel)reasons.push('observed_model_not_proven');
  if(observed.requestedProvider && observed.requestedProvider!=='Ollama' && observed.observedProvider==='Ollama')
    reasons.push('silent_local_fallback');
  if(observed.observedModel && observed.modelMatched===false)reasons.push('model_substitution_unexplained');
  return {verdict:reasons.length?'FAIL':'PASS',reasons};
}
function summarizeAnswerTrace(trace) {
  const facts={};
  for (const key of ['prompt.webCount','prompt.ragCount','prompt.localDocsCount','prompt.citableEvidenceCount',
    'rag.evidence.promotion.citableLocatorCount','rag.evidence.promotion.promotedCount',
    'plan.minCitations','rag.evidence.promotion.contextCitationMin',
    'finalAnswer.publicEvidenceCount','web.evidenceSupplier.priorEvidenceCount',
    'executionMode.queryCount','executionMode.httpAttempts','chat.llm.oauthTransports','chat.llm.oauthResponses',
    'chat.llm.oauth.draft','chat.llm.oauth.verification','chat.llm.oauth.query','chat.llm.oauth.repair',
    'chat.llm.oauth.context','chat.llm.oauth.expansion','chat.llm.oauth.other',
    'rag.pipeline.preparation.latencyMs','rag.pipeline.generation.latencyMs',
    'rag.pipeline.post_generation.latencyMs','rag.pipeline.verification.latencyMs','rag.pipeline.finalization.latencyMs',
    'rag.pipeline.preparation.memory_context_compress.latencyMs','rag.pipeline.preparation.evidence_assembly.latencyMs',
    'factVerifier.meta.elapsedMs','factVerifier.classifier.elapsedMs','factVerifier.correction.elapsedMs',
    'factVerifier.sourceFetch.elapsedMs','claimVerifier.judgmentElapsedMs',
    'claimVerifier.boundSpanCount','claimVerifier.supportedSpanCount','claimVerifier.rejectedSpanCount',
    'prompt.memory.compressor.inputLen','prompt.memory.compressor.outputLen','rag.compress.beforeDocs',
    'rag.compress.afterDocs','inputTokens','outputTokens','totalTokens','serverElapsedMs']) {
    const value=trace.facts?.[key];
    if (Number.isSafeInteger(value) && value>=0) facts[key]=value;
  }
  for (const key of ['rag.evidence.promotion.evidenceGatePassed','rag.evidence.promotion.citationGateMinPassed',
    'web.evidenceSupplier.priorEvidenceReused','chat.search.autoDecision.initialWeb',
    'finalAnswer.releaseAllowed','prompt.memory.compressor.activated','llm.call.memoryIncluded',
    'guard.degradedToEvidence']) {
    const value=trace.facts?.[key];
    if (typeof value==='boolean') facts[key]=value;
  }
  const promotionKey='rag.evidence.promotion.disabledReason';
  const promotionReason=trace.facts?.[promotionKey];
  if (['promoted','no_citable_locator','evidence_gate_blocked','citation_gate_blocked','gate_exception',
    'service_unavailable','caller_failure','unknown'].includes(promotionReason)) facts[promotionKey]=promotionReason;
  const searchKey='chat.search.autoDecision.reason';
  const searchReason=trace.facts?.[searchKey];
  if (['followup_prior_evidence_unavailable','followup_supplemental_source_search'].includes(searchReason)) {
    facts[searchKey]=searchReason;
  }
  const coverage=trace.facts?.['claimVerifier.sourceCoverage'];
  if (['not_run','complete','incomplete'].includes(coverage)) facts['claimVerifier.sourceCoverage']=coverage;
  const guardAction=trace.facts?.['guard.action'];
  if (['ALLOW','ALLOW_NO_MEMORY','REWRITE','BLOCK'].includes(guardAction)) facts['guard.action']=guardAction;
  for (const key of ['finalAnswer.releaseStatus','finalAnswer.releaseReason','finalAnswer.originalReleaseReason',
    'finalAnswer.releaseDetail','finalAnswer.verificationStatus','finalAnswer.evidenceReleaseState',
    'factVerifier.terminalStage','factVerifier.terminalReason','factVerifier.corrective.stopReason',
    'factVerifier.attributedRepair.stopReason',
    'claimVerifier.judge.disabledReason']) {
    const value=trace.facts?.[key];
    if (typeof value==='string' && /^[a-z][a-z0-9_]{0,79}$/.test(value)) facts[key]=value;
  }
  const summary={facts};
  if (Array.isArray(trace.searches)) {
    const statuses=trace.searches
      .filter(row=>row?.clientAttemptObserved===true && row.providerReceiptObserved===true && row.cacheHit!==true)
      .map(row=>row.httpStatus).filter(code=>Number.isInteger(code) && code>=100 && code<=599);
    if (statuses.length) {
      summary.searchHttpReceiptCount=statuses.length;
      summary.searchHttpErrorReceiptCount=statuses.filter(code=>code>=400).length;
    }
  }
  return summary;
}
function safeMetadata(body, diagnostic={}) {
  const result={};
  Object.assign(diagnostic,{bodyBytes:Buffer.byteLength(body),eventCount:0,dataLineCount:0,
    jsonParseSucceeded:0,jsonParseFailed:0,truncatedEvents:0,eventTypes:{},streamError:false,finalEvents:0});
  const isFailureType = type => type === 'error' || type === 'stream_failed';
  const allowed=/^(?:releaseReason|releaseStatus|verificationStatus|evidenceCount|localDocsCount|citableEvidenceCount|actualModel|observedModel|observedProvider|observedReason|selectedModel|selectedProvider|configuredModel|effectiveModel|finalModel|sessionId|traceTurnId|reasonCode|routeId|fallbackCount|fallbackReason|modelVerified|providerSurface|toolId)$/;
  function visit(value,metadata,depth=0,parent='') {
    if(!value || typeof value!=='object' || depth>8)return;
    for(const [key,item] of Object.entries(value)) {
      if(parent==='generationTermination' && ['reason','status'].includes(key) && typeof item==='string'
          && /^[a-z0-9_]{1,80}$/.test(item))metadata[key==='reason'?'terminalReason':'terminalStatus']=item;
      if(key==='modelUsed' && typeof item==='string' && item.length<=160
          && !/Bearer |sk-|token=/i.test(item))metadata.claimedModel=item;
      if(allowed.test(key) && ['string','number','boolean'].includes(typeof item)
          && String(item).length<=160 && !/Bearer |sk-|token=/i.test(String(item))) metadata[key]=item;
      if(typeof item==='object')visit(item,metadata,depth+1,key);
    }
  }
  function recordStreamError(reason) {
    if (diagnostic.streamError) return;
    diagnostic.streamError = true;
    if (typeof reason === 'string' && /^[a-z0-9_]{1,80}$/.test(reason)) result.reasonCode = reason;
    else delete result.reasonCode;
  }
  function recordPayload(payload,type,completeFinal=false) {
    const metadata = {};
    visit(payload,metadata);
    const trace=payload?.executionTrace;
    if (completeFinal && trace && typeof trace==='object' && !Array.isArray(trace)) {
      metadata.answerTrace=summarizeAnswerTrace(trace);
    }
    if (diagnostic.streamError) delete metadata.reasonCode;
    Object.assign(result,metadata);
    if (isFailureType(type)) {
      const dataReason = typeof payload?.data === 'string' ? payload.data : undefined;
      recordStreamError(payload?.reasonCode ?? payload?.code ?? dataReason ?? metadata.reasonCode);
    }
  }
  const normalized=body.replace(/\r\n?/g,'\n');
  if (/^\s*[\[{]/.test(normalized)) {
    try {
      const payload = JSON.parse(normalized);
      recordPayload(payload,payload?.type);
      diagnostic.jsonParseSucceeded++;
    }
    catch { diagnostic.jsonParseFailed++; }
    return result;
  }
  const blocks=normalized.split('\n\n');
  for(let index=0;index<blocks.length;index++){
    const block=blocks[index],data=[];let type='message';
    for(const line of block.split('\n')){
      if(line.startsWith('event:'))type=line.slice(6).trim();
      if(line.startsWith('data:')){data.push(line.slice(5).replace(/^ /,''));diagnostic.dataLineCount++;}
    }
    if(!data.length)continue;
    diagnostic.eventCount++;
    if(!/^[A-Za-z0-9_-]{1,48}$/.test(type))type='unknown';
    diagnostic.eventTypes[type]=(diagnostic.eventTypes[type]||0)+1;
    const truncated = index === blocks.length - 1 && !normalized.endsWith('\n\n');
    if (truncated) diagnostic.truncatedEvents++;
    const namedTerminal = type === 'final' || isFailureType(type);
    try{
      const payload=JSON.parse(data.join('\n'));
      const effectiveType = payload?.type || type;
      const conflictingTerminal = type !== 'message' && type !== effectiveType
        && (namedTerminal || effectiveType === 'final' || isFailureType(effectiveType));
      if (conflictingTerminal) recordStreamError('malformed_terminal_event');
      else {
        recordPayload(payload,effectiveType,effectiveType==='final'&&!truncated);
        if(effectiveType==='final'&&!truncated)diagnostic.finalEvents++;
      }
      diagnostic.jsonParseSucceeded++;
    }
    catch{
      diagnostic.jsonParseFailed++;
      if (namedTerminal) recordStreamError(truncated ? undefined : 'malformed_terminal_event');
    }
  }
  if (diagnostic.finalEvents!==1 || diagnostic.streamError || diagnostic.truncatedEvents || diagnostic.jsonParseFailed) {
    delete result.answerTrace;
  }
  return result;
}
async function collectStream(response) {
  const capture={bodyReadStatus:'pending',bodyBytes:0,eventCount:0,dataLineCount:0,
    jsonParseSucceeded:0,jsonParseFailed:0,truncatedEvents:0,eventTypes:{}};
  try {
    const body=await response.text();
    capture.bodyReadStatus='success';
    capture.completedAtEpochMs=Date.now();
    return {metadata:safeMetadata(body,capture),capture};
  } catch(error) {
    capture.bodyReadStatus='failed';
    capture.completedAtEpochMs=Date.now();
    capture.error=String(error?.message||error).replace(/Bearer\s+\S+/gi,'Bearer <redacted>')
      .replace(/(?:sk-|token=|cookie=|authorization=)\S+/gi,'<redacted>')
      .replace(/[A-Za-z0-9+/_=-]{32,}/g,'<redacted>').slice(0,240);
    return {metadata:{},capture};
  }
}
function observeChatStreamReader(forceLightPair) {
  const nativeFetch=window.fetch.bind(window);
  const reads=window.__goldenStreamReads=[];
  window.fetch=async(input,init)=>{
    if (forceLightPair && init?.method?.toUpperCase()==='POST' && typeof init.body==='string') {
      const destination=new URL(typeof input==='string'?input:input?.url||location.href,location.href);
      if (destination.origin===location.origin && destination.pathname==='/api/chat/stream') {
        const payload=JSON.parse(init.body);
        init={...init,body:JSON.stringify({...payload,
          executionMode:'AUTO',searchMode:'FORCE_LIGHT',useWebSearch:true,useRag:false})};
      }
    }
    const response=await nativeFetch(input,init);
    const url=new URL(response.url||location.href);
    if((init?.method||input?.method)?.toUpperCase()!=='POST' || url.origin!==location.origin ||
      url.pathname!=='/api/chat/stream' || !response.ok || response.redirected || !response.body ||
      !/^text\/event-stream(?:\s*;|$)/i.test(response.headers.get('Content-Type')||''))return response;
    // Observe the chunks chat reads without cloning the stream or delaying its cancel.
    const body=response.body, getReader=body.getReader.bind(body);
    const row={text:'',bytes:0,closed:false};
    const decoder=new TextDecoder(), limit=2*1024*1024;
    reads.push(row);
    body.getReader=(...args)=>{
      const reader=getReader(...args), read=reader.read.bind(reader), cancel=reader.cancel.bind(reader);
      reader.read=async(...params)=>{
        const part=await read(...params);
        if(part.done)row.closed=true;
        else if(part.value){
          row.bytes+=part.value.byteLength;
          row.text=row.bytes<=limit?row.text+decoder.decode(part.value,{stream:true}):null;
        }
        return part;
      };
      reader.cancel=(...params)=>{row.closed=true;return cancel(...params);};
      return reader;
    };
    return response;
  };
}
async function readPageTerminal(page,from) {
  const text=await page.evaluate(start=>{
    const [row,...extra]=window.__goldenStreamReads.splice(start);
    return !extra.length&&row?.closed?row.text:null;
  },from);
  if(!text)return null;
  const summary=await collectStream({text:async()=>text});
  if(summary.capture.finalEvents!==1 || summary.capture.streamError ||
    summary.capture.truncatedEvents || summary.capture.jsonParseFailed)return null;
  summary.capture.source='page-reader';
  return summary;
}
async function ownedTrace(context, base, metadata, prior) {
  const {sessionId,traceTurnId}=metadata;
  if (![sessionId,traceTurnId].every(value=>/^[1-9]\d*$/.test(String(value)))) {
    return {matched:false,reason:'trace_pointer_missing'};
  }
  if (prior && String(prior.sessionId)!==String(sessionId)) {
    return {matched:false,reason:'trace_restore_baseline_mismatch'};
  }
  const [detail,list]=await Promise.all([
    context.request.get(base+'/api/chat/sessions/'+sessionId+'?restoreProbe=true'),
    context.request.get(base+'/api/chat/sessions'),
  ]);
  const proof={matched:false,detailHttp:detail.status(),listHttp:list.status()};
  if(!detail.ok())return {...proof,reason:'trace_owner_detail_http_'+proof.detailHttp};
  if(!list.ok())return {...proof,reason:'trace_owner_list_http_'+proof.listHttp};
  const session=await detail.json(), recent=await list.json();
  const row=(Array.isArray(recent)?recent:recent?.sessions)?.find(item=>String(item.id)===String(sessionId));
  if(String(session?.id)!==String(sessionId) || String(row?.lastTraceTurnId)!==String(traceTurnId)) {
    return {...proof,reason:'trace_owner_pointer_mismatch'};
  }
  const assistants=(session.messages||[]).filter(message=>message.role==='assistant');
  const assistantTurnIds=assistants.map(message=>message.turnId);
  const fresh=assistants.filter(message=>!prior?.assistantTurnIds.includes(message.turnId));
  if (fresh.length!==1 || !assistantTurnIds.every(value=>Number.isSafeInteger(value)&&value>0) ||
      new Set(assistantTurnIds).size!==assistants.length ||
      (prior && !prior.assistantTurnIds.every(id=>assistantTurnIds.includes(id)))) {
    return {...proof,reason:'trace_owner_assistant_ambiguous'};
  }
  const [assistant]=fresh, diagnostic=assistant.executionTrace?.facts||{};
  const sentFacts=metadata.answerTrace?.facts||{};
  const requiredIdentity=['observedModel','observedProvider'];
  const routeFacts=['routeId','fallbackCount'];
  const evidenceRows=Array.isArray(assistant.evidence)?assistant.evidence.length:0;
  const matched=requiredIdentity.every(key=>metadata[key] && diagnostic[key]===metadata[key]) &&
    routeFacts.every(key=>metadata[key]===undefined || diagnostic[key]===metadata[key]) &&
    Object.entries(sentFacts).every(([key,value])=>diagnostic[key]===value) &&
    (sentFacts['finalAnswer.publicEvidenceCount']===undefined ||
      evidenceRows===sentFacts['finalAnswer.publicEvidenceCount']);
  const safe={};
  for(const key of ['observedModel','observedProvider','routeId','fallbackCount','fallbackReason','observedReason',
    'attachment.bind.count','attachment.bind.reason','attachment.bind.attempted','attachment.bind.applied',
    'attachment.sessionFilter.allowedCount','prompt.localDocsCount','prompt.localDocsRenderedCount',
    'prompt.ctx.len','prompt.instr.len','prompt.memoryLen','llm.call.approxInputTokens',
    'rag.evidence.promotion.candidateCount','rag.evidence.promotion.citableLocatorCount',
    'rag.evidence.promotion.evidenceGatePassed','rag.evidence.promotion.citationGateMinPassed',
    'rag.evidence.promotion.promotedCount','rag.evidence.promotion.disabledReason',
    'finalAnswer.releaseReason','finalAnswer.evidenceReleaseState',
    'finalAnswer.releaseAllowed','finalAnswer.evidenceScopeBound','finalAnswer.retrievalExecution'])
    if(['string','number','boolean'].includes(typeof diagnostic[key]))safe[key]=diagnostic[key];
  return {...proof,matched,reason:matched?null:'observed_trace_mismatch',sessionId,traceTurnId,
    assistantTurnId:assistant.turnId,assistantTurnIds,evidenceRows,diagnostics:safe};
}
async function restoreStrictCitation(context, base, metadata) {
  if(![metadata.sessionId,metadata.traceTurnId].every(value=>/^\d+$/.test(String(value)))) return {matched:false};
  const [detail,list]=await Promise.all([
    context.request.get(base+'/api/chat/sessions/'+metadata.sessionId+'?restoreProbe=true'),
    context.request.get(base+'/api/chat/sessions'),
  ]);
  const proof={detailHttp:detail.status(),listHttp:list.status(),matched:false};
  if(!detail.ok() || !list.ok())return proof;
  const session=await detail.json(), recent=await list.json();
  const rows=session.messages?.filter(row=>row.role==='assistant')||[];
  const row=(Array.isArray(recent)?recent:recent.sessions)?.find(item=>String(item.id)===String(metadata.sessionId));
  const savedFacts=rows[0]?.executionTrace?.facts;
  const sentFacts=metadata.answerTrace?.facts;
  proof.exactTracePointer=String(row?.lastTraceTurnId)===String(metadata.traceTurnId);
  proof.evidenceRows=Array.isArray(rows[0]?.evidence)?rows[0].evidence.length:null;
  proof.matched=proof.exactTracePointer && rows.length===1 && Number(rows[0].turnId)>0 && proof.evidenceRows===0 &&
    RESTORED_CITATION_FACTS.every(key=>sentFacts?.[key]!==undefined && savedFacts?.[key]===sentFacts[key]);
  return proof;
}
async function observeSettingsCatalog(page, base) {
  await page.goto(base+'/settings',{waitUntil:'domcontentloaded'});
  await page.locator('#modelBrowserTrigger').click();
  await page.waitForFunction(()=>{
    const status=document.querySelector('#modelBrowser [data-model-catalog-status]')?.textContent||'';
    return /개 선택 가능|모델 상태를 .*확인하지 못했습니다/.test(status);
  },null,{timeout:10000});
  const optionCount=await page.locator('#modelBrowser .model-choice-select[data-model-id]:enabled').count();
  return {verdict:optionCount>0?'PASS':'FAIL',reasons:optionCount>0?[]:['catalog_options_missing'],optionCount};
}

async function run(options, chromium, hooks) {
  const root=path.resolve(__dirname,'..'), fixtures=path.join(root,'docs/demo/fixtures/interview-rag');
  const policy=(hooks&&hooks.policy)||DEFAULT_POLICY;
  const runId=options.run||('golden-'+Date.now());
  const questions=JSON.parse(fs.readFileSync(path.join(fixtures,'questions.json'),'utf8'));
  const out=path.join(root,'output/playwright/chat-rag-golden',new Date().toISOString().replace(/[:.]/g,'-'));
  fs.mkdirSync(out,{recursive:true});
  const result={surface:'live-loopback',base:options.base,run:runId,repeat:options.repeat,sends:0,results:[],output:out};
  const budget=new SendBudget(options.maxSends);
  let attachmentAccessRejected=false;
  const browser=await chromium.launch({channel:'msedge',headless:true});
  try {
    for(let round=1;round<=options.repeat;round++) {
      const context=await browser.newContext({viewport:{width:1440,height:1000}});
      await context.addInitScript(observeChatStreamReader,Boolean(options.forceLightPair));
      await context.addInitScript(()=>{
        window.__goldenCorrelationHashes=[];
        document.addEventListener('awx:trace-turn',event=>{
          const hash=event.detail?.requestIdHash;
          if(typeof hash==='string' && /^(?:hash:)?[a-f0-9]{12,64}$/i.test(hash))
            window.__goldenCorrelationHashes.push(hash);
        });
      });
      const page=await context.newPage(), network=[], metadata=[], captures=[], blocked=[];
      const requestModels=new Set(['llmrouter.auto']);
      const admittedRequests=new Set();
      const strictS1=options.only[0]===STRICT_S1_CASE;
      const strictCitationRouted=strictS1 ? endpoint=>network.push({phase:'strict_citation_routed',endpoint,
        bodyMode:'STRICT',headerMode:'S1'}) : null;
      await context.route('**/api/chat/**',route=>guardGenerationRoute(route,budget,blocked,
        request=>admittedRequests.add(request),strictCitationRouted));
      if(options.only.length===1 && options.only[0]==='C9') {
        try {
          const catalog=await observeSettingsCatalog(page,options.base);
          result.results.push({id:'C9',round,...catalog});
        } finally {
          await context.close();
        }
        continue;
      }
      page.on('request',request=>{
        const endpoint=new URL(request.url()).pathname;
        if(request.method()!=='POST' || !/^\/api\/chat\/(?:stream|sync)$/.test(endpoint))return;
        try {
          const payload=request.postDataJSON(), ids=payload.attachmentIds;
          network.push({endpoint,phase:'request',attachmentCount:Array.isArray(ids)?ids.length:0,
            model:requestModels.has(payload.model)?payload.model:null,
            modelSelectionMode:['strict','preferred','auto','oauth_api'].includes(payload.modelSelectionMode)?payload.modelSelectionMode:null,
            strictModelSelection:typeof payload.strictModelSelection==='boolean'?payload.strictModelSelection:null,
            executionMode:['AUTO','STRIKE','SELF_ASK'].includes(payload.executionMode)?payload.executionMode:null,
            searchMode:['AUTO','OFF','FORCE_LIGHT','FORCE_DEEP'].includes(payload.searchMode)?payload.searchMode:null,
            useRag:typeof payload.useRag==='boolean'?payload.useRag:null,
            useWebSearch:typeof payload.useWebSearch==='boolean'?payload.useWebSearch:null,
            sessionPresent:payload.sessionId!=null,atEpochMs:Date.now()});
        } catch { network.push({endpoint,phase:'request',reason:'request_shape_unavailable'}); }
      });
      let captured=[];
      page.on('response', response=>{
        const url=new URL(response.url());
        if(!url.pathname.startsWith('/api/chat/'))return;
        const timing=response.request().timing();
        network.push({endpoint:url.pathname,status:response.status(),latencyMs:Math.round(timing.responseStart>=0?timing.responseStart:0)});
        if(url.origin===options.base && url.pathname==='/api/chat/stream' && admittedRequests.has(response.request()))captured.push(collectStream(response).then(summary=>{
          metadata.push(summary.metadata);captures.push(summary.capture);
        }));
      });
      await page.goto(options.base+'/chat',{waitUntil:'domcontentloaded'});
      await page.locator('#modelSelect').waitFor({state:'attached'});
      for(const selector of ['details.answer-tools:has([data-testid="chat-response-settings"]):not([open]) > summary','details[data-testid="chat-response-settings"]:not([open]) > summary']) {
        const opener=page.locator(selector);
        if(await opener.count())await opener.click();
      }
      const catalogResponse=await context.request.get(options.base+'/api/chat/models');
      if(!catalogResponse.ok())throw Error('MODEL_CATALOG_HTTP_'+catalogResponse.status());
      const receivedCatalog=await catalogResponse.json();
      const catalog=Array.isArray(receivedCatalog)?receivedCatalog:[];
      const selectable=catalog.filter(m=>m&&m.selectable!==false);
      for(const entry of selectable) {
        for (const id of [entry.id,entry.modelId]) {
          if(typeof id==='string' && /^[A-Za-z0-9._:/-]{1,100}$/.test(id)) requestModels.add(id);
        }
      }
      const policyCatalogPath=path.join(out,`policy-catalog-${round}.json`);
      if(options.selectionMode==='strict'){
        const identityCatalog=catalog.filter(row=>policyIdentity(row?.id)).map(({id,modelId,provider})=>({
          id,modelId:policyIdentity(modelId)?modelId:undefined,
          provider:policyIdentity(provider)?provider:undefined,
        }));
        // Reuse the route-to-model mapping from the catalog read for this browser context.
        fs.writeFileSync(policyCatalogPath,JSON.stringify(identityCatalog));
      }
      await page.waitForFunction(()=>{
        const picker=document.querySelector('#modelSelect');
        return document.querySelector('#modelBrowser')
          ? picker?.dataset.awxSettingsReady==='ready' : picker?.options.length>1;
      },null,{timeout:10000});
      let policySelection=null, requested=options.model||null;
      // AWX-TEST-MODEL-POLICY: without --model the strict runner resolves through the
      // model policy (api-first until cutoff) instead of the page's current selection.
      if(!requested && options.selectionMode!=='auto' && options.only.some(id=>id!=='C9')) {
        policySelection=policy.invoke(root,['resolve','--purpose',options.purpose,'--base',options.base,'--run',runId]);
        if(!policySelection||policySelection.verdict!=='RESOLVED'||!policySelection.selected)
          throw Error('POLICY_RESOLVE_FAILED:'+((policySelection&&(policySelection.error||policySelection.verdict))||'no_output').toString().slice(0,120));
        const policyIds=[policySelection.selected,...(policySelection.alternates||[])];
        const policyEntry=policyIds.map(id=>selectable.find(m=>m.id===id||m.modelId===id)).find(Boolean);
        if(!policyEntry)throw Error('POLICY_MODEL_NOT_SELECTABLE:'+policyIds.slice(0,4).join(','));
        requested=policyEntry.id;
        result.policy={purpose:options.purpose,resolvedSelected:policySelection.selected,selected:policyEntry.id,verdict:policySelection.verdict,mode:policySelection.mode||null};
      }
      requested=requested||(options.selectionMode==='auto' ? selectable.find(m=>m.defaultChoice===true)?.id : null)
          ||await page.locator('#modelSelect').inputValue();
      const entry=selectable.find(m=>m.id===requested||m.modelId===requested);
      if(!entry)throw Error('MODEL_NOT_SELECTABLE');
      let lastId=null;
      let lastOwnerHistory=null;
      let failureScope;
      async function scenario(id, prerequisite=false) {
        const q=questions[strictS1?'C2':id], startNetwork=network.length,startMeta=metadata.length,startCapture=captures.length;
        failureScope={id,prerequisite,startNetwork,startMeta,startCapture};
        const [startHashes,startReads]=await page.evaluate(()=>[
          window.__goldenCorrelationHashes.length,window.__goldenStreamReads.length]);
        let scenarioEntry=entry;
        if(id==='C7') {
          // Policy-driven runs take the C7 alternate from the resolved alternates
          // (only local_fallback alternates may be Ollama); explicit --model keeps
          // the legacy local-sibling behavior.
          let alternative=null;
          if(policySelection){
            for(const altId of [policySelection.selected,...(policySelection.alternates||[])]){
              alternative=selectable.find(m=>(m.id===altId||m.modelId===altId)&&m.id!==entry.id);
              if(alternative)break;
            }
          }
          if(!alternative)alternative=entry.provider!=='Ollama'?entry
              :selectable.find(m=>m.id!==entry.id&&m.provider==='Ollama');
          if(!alternative)return {id,round,verdict:'BLOCKED',reasons:['alternative_model_unavailable']};
          scenarioEntry=alternative;
        }
        const searchControls=await configureChatTurn(page,options,scenarioEntry.id,q,id);
        if(q.files.length) {
          const [upload] = await Promise.all([
            page.waitForResponse(response =>
              response.url() === options.base + '/api/chat/attachments' && response.request().method() === 'POST',
              {timeout:20000}),
            page.locator('#attachInput').setInputFiles(q.files.map(file => path.join(fixtures,file))),
          ]);
          if (!upload.ok()) {
            const status = upload.status();
            attachmentAccessRejected = status === 401 || status === 403 || status === 429;
            throw Error('attachment_upload_http_' + status);
          }
          await page.waitForFunction(expected => {
            const chips = [...document.querySelectorAll('#attachList .attach-chip')];
            return chips.length >= expected && chips.every(chip => !chip.textContent.includes('업로드 중'));
          }, q.files.length, {timeout:20000});
          if(await page.locator('#attachList .attach-chip.error').count())throw Error('attachment_upload_failed');
        }
        const before=await page.locator('[data-message-role="assistant"]').count();
        await page.locator('#messageInput').fill(q.question);
        if(budget.used>=budget.max)throw Error('MAX_SENDS_REACHED');
        const started=Date.now();
        await page.locator('#sendBtn').click();
        let firstBodyMs=null;
        await page.waitForFunction(count=>{
          const nodes=document.querySelectorAll('[data-message-role="assistant"]'),last=nodes[nodes.length-1];
          return nodes.length>count && last?.dataset.state==='ready' && Boolean(last.textContent.trim());
        },before,{timeout:90000});
        firstBodyMs=Date.now()-started;
        await page.waitForFunction(()=>{
          const stop=document.querySelector('#stopBtn');
          return !stop || stop.hidden || getComputedStyle(stop).display==='none';
        },null,{timeout:90000});
        await Promise.all(captured);captured=[];
        const streamPosts=network.slice(startNetwork).filter(n=>n.phase==='request'&&n.endpoint==='/api/chat/stream');
        if(streamPosts.length===1 && captures.length===startCapture+1 &&
          captures[startCapture].error?.includes('Network.getResponseBody')) {
          const summary=await readPageTerminal(page,startReads);
          if(summary){metadata[startMeta]=summary.metadata;captures[startCapture]=summary.capture;}
        }
        await page.evaluate(()=>{window.__goldenStreamReads.length=0;});
        const assistant=page.locator('[data-message-role="assistant"]').last();
        const evidenceRail=assistant.locator(':scope > .evidence-rail[data-role="evidence"]:visible');
        const provenance=assistant.locator('xpath=following-sibling::*[1][@data-answer-provenance]');
        const sourceTitles=[
          ...await evidenceRail.locator('.evidence-chip > :is(a,span):first-child:visible').allTextContents(),
          ...await provenance.locator('[data-role="source-node"]:visible').allTextContents(),
        ];
        const webSourceLinked=await evidenceRail.locator('a.evidence-link[href^="http"]:visible').count()>0 ||
          await provenance.locator('a[data-role="source-original"][href^="http"]:visible').count()>0;
        const answer=await assistant.evaluate(node=>{
          const body=node.cloneNode(true);
          body.querySelectorAll(':scope > .evidence-rail[data-role="evidence"]').forEach(rail=>rail.remove());
          return body.textContent||'';
        });
        const trace=await page.locator('#traceStatus').innerText();
        const modelStatus=await page.locator('#modelStatus').innerText();
        const meta=Object.assign({},...metadata.slice(startMeta));
        const releaseAllowed=meta.answerTrace?.facts?.['finalAnswer.releaseAllowed'];
        const releaseReason=meta.answerTrace?.facts?.['finalAnswer.releaseReason'];
        const withheld=isWithheldAnswer(id,releaseAllowed,releaseReason);
        const firstWithheldNoticeMs=withheld?firstBodyMs:null;
        if(withheld)firstBodyMs=null;
        const observedModel=meta.observedModel||null;
        const normId=s=>String(s||'').replace(/^chatgpt-oauth:/,'');
        const observedProvider=meta.observedProvider||null;
        const traceProof=strictS1?await restoreStrictCitation(context,options.base,meta):
          id==='C5'&&!lastOwnerHistory?{matched:false,reason:'trace_restore_baseline_missing'}:
            await ownedTrace(context,options.base,meta,id==='C5'?lastOwnerHistory:null);
        lastOwnerHistory=traceProof.matched?traceProof:null;
        const observed={answer,evidence:sourceTitles.join(' '),webSourceLinked,trace,modelStatus,firstBodyMs,releaseAllowed,releaseReason,
          facts:meta.answerTrace?.facts,restoration:traceProof,
          observedModel,requestedModel:scenarioEntry.id,requestedProvider:scenarioEntry.provider,observedProvider,
          modelMatched:options.selectionMode==='strict'&&observedModel?[scenarioEntry.id,scenarioEntry.modelId].map(normId).includes(normId(observedModel)):null,
          errors:await page.locator('.toast.error:visible,.alert-danger:visible').count(),
          streamError:captures.slice(startCapture).some(capture=>capture.streamError===true)};
        const verdict=judge(id,q,observed);
        if(strictS1 && (streamPosts.length!==1 || network.slice(startNetwork).filter(row=>
            row.phase==='strict_citation_routed'&&row.endpoint==='/api/chat/stream').length!==1)) {
          verdict.verdict='FAIL';verdict.reasons.push('strict_s1_wire_mismatch');
        }
        if (options.selectionMode==='strict' && streamPosts.length===1) {
          const request=streamPosts[0];
          const sentExact=[scenarioEntry.id,scenarioEntry.modelId].includes(request.model);
          if (!sentExact || request.modelSelectionMode!=='strict' || request.strictModelSelection!==true) {
            verdict.verdict='FAIL';verdict.reasons.push('strict_model_wire_mismatch');
          }
        }
        if (options.forceLightPair && (streamPosts.length!==1 || streamPosts[0].executionMode!=='AUTO' ||
            streamPosts[0].searchMode!=='FORCE_LIGHT' || streamPosts[0].useWebSearch!==true ||
            streamPosts[0].useRag!==false)) {
          verdict.verdict='FAIL';verdict.reasons.push('paired_search_wire_mismatch');
        }
        const ownedCaptures=captures.slice(startCapture);
        if(ownedCaptures.length!==1 || ownedCaptures[0].bodyReadStatus!=='success') {
          delete meta.answerTrace;
          verdict.verdict='FAIL';verdict.reasons.push('stream_request_correlation_unproven');
        }
        if ((options.selectionMode==='auto'||id==='C7') && !traceProof.matched) {
          verdict.verdict='FAIL';verdict.reasons.push(traceProof.reason);
        }
        if(options.selectionMode==='auto' && !observedModel){verdict.verdict='FAIL';verdict.reasons.push('observed_model_not_proven');}
        if(blocked.length) {verdict.verdict='BLOCKED';verdict.reasons.push('MAX_SENDS_REACHED');}
        const screenshot=path.join(out,id+'-'+round+(prerequisite?'-prerequisite':'')+'.png');
        await page.screenshot({path:screenshot,fullPage:false});
        lastId=id;
        return {id,round,requestedModel:options.selectionMode==='auto'?'llmrouter.auto':scenarioEntry.id,observedModel,observedProvider,prerequisite,...verdict,searchControls,firstBodyMs,firstWithheldNoticeMs,totalMs:Date.now()-started,
          requestIdHashes:await page.evaluate(start=>[...new Set(window.__goldenCorrelationHashes.slice(start))],startHashes),
          answerChars:answer.length,keywords:(q.expected||[]).map(k=>({keyword:k,found:answer.includes(k)})),
          evidenceFiles:(q.evidence||[]).map(f=>({file:f,found:observed.evidence.includes(f)})),
          modelStatus,trace,metadata:meta,traceProof,captures:captures.slice(startCapture),network:network.slice(startNetwork),screenshot};
      }
      try {
        for(const id of options.only) {
          const rowMark=result.results.length;
          failureScope={id,prerequisite:false,startNetwork:network.length,startMeta:metadata.length,startCapture:captures.length};
          try{
            if(id==='C9'){
              const catalog=await observeSettingsCatalog(page,options.base);
              result.results.push({id,round,...catalog});
              continue;
            }
            if(id==='C5'&&lastId!=='C2')result.results.push(await scenario('C2',true));
            result.results.push(await scenario(id));
          }catch(error){
            await Promise.all(captured);captured=[];
            const failedMetadata=Object.assign({},...metadata.slice(failureScope.startMeta));
            delete failedMetadata.answerTrace;
            result.results.push({id:failureScope.id,round,prerequisite:failureScope.prerequisite,
              verdict:error.message==='MAX_SENDS_REACHED'?'BLOCKED':'FAIL',
              reasons:[error.message.split('\n')[0].slice(0,180)],network:network.slice(failureScope.startNetwork),
              metadata:failedMetadata,captures:captures.slice(failureScope.startCapture)});
          }
          // Per-send policy evidence: every stream|sync POST is recorded, and a
          // strict-mode row whose observed model fails `check` can never PASS.
          for(const r of result.results.slice(rowMark)){
            const posts=(r.network||[]).filter(n=>n.phase==='request'&&/^\/api\/chat\/(?:stream|sync)$/.test(n.endpoint||''));
            const statuses=(r.network||[]).filter(n=>n.status!=null&&/^\/api\/chat\/(?:stream|sync)$/.test(n.endpoint||'')).map(n=>n.status).join('+');
            for(let i=0;i<posts.length;i++)
              policy.invoke(root,['record','--agent','chat_rag_golden_browser','--purpose',options.purpose,
                '--model',String(r.requestedModel||entry.id),'--code',String(statuses||r.verdict||'sent').slice(0,64),'--run',runId]);
            if(posts.length && options.selectionMode==='strict' && r.requestedModel && r.requestedModel!=='llmrouter.auto' && r.verdict!=='BLOCKED'){
              const args=['check','--selected',String(r.requestedModel),'--observed',String(r.observedModel||''),
                '--catalog',policyCatalogPath];
              if(policyIdentity(r.observedProvider))args.push('--provider',r.observedProvider);
              const chk=policy.invoke(root,args);
              r.policyCheck=chk?.verdict||null;
              if(r.policyCheck&&r.policyCheck!=='OK'&&!/^POLICY_TOOL/.test(r.policyCheck)){
                r.verdict='FAIL';
                r.reasons=(r.reasons||[]).concat('policy_check_'+String(r.policyCheck).toLowerCase().slice(0,48));
              }
            }
          }
          result.sends=budget.used;
          fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2));
          if(attachmentAccessRejected || budget.used>=budget.max)break;
        }
      }finally{await context.close();}
      if(attachmentAccessRejected || budget.used>=budget.max)break;
    }
  }finally{await browser.close();result.sends=budget.used;fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2));}
  return result;
}
async function main(){
  let options;try{options=parseArgs(process.argv.slice(2));}catch(error){console.log(JSON.stringify({verdict:'USAGE',reason:error.message}));return 2;}
  let chromium;try{chromium=loadChromium();}catch{console.log(JSON.stringify({verdict:'NOT_RUN',reason:'PLAYWRIGHT_MISSING'}));return 5;}
  try{
    const result=await run(options,chromium);
    console.log(JSON.stringify({output:result.output,sends:result.sends,results:result.results.map(({id,round,verdict,reasons})=>({id,round,verdict,reasons}))}));
    return result.results.length===options.only.length*options.repeat && result.results.every(r=>r.verdict==='PASS')?0:1;
  }catch(error){console.log(JSON.stringify({verdict:'BLOCKED',reason:error.message.split('\n')[0].slice(0,180)}));return 1;}
}
module.exports={parseArgs,SendBudget,guardGenerationRoute,judge,safeMetadata,collectStream,ownedTrace,loadChromium,observeSettingsCatalog,observeChatStreamReader,readPageTerminal,run};
if(require.main===module)main().then(code=>{process.exitCode=code;});
