const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync('main/resources/static/js/chat.js','utf8');
// Extraction by declaration name: chat.js symbol order is free to change, so
// the harness must locate each needed function by name instead of by its
// neighbours. A missing or renamed function throws here, not mid-test.
const TOP_LEVEL_BOUNDARY=/\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;
function functionSource(name) {
  const decl=new RegExp('\\n(?:async\\s+)?function\\s+'+name+'\\s*\\(').exec(source);
  if(!decl) throw new Error('chat.js is missing function '+name+'()');
  const rest=source.slice(decl.index+1);
  const next=TOP_LEVEL_BOUNDARY.exec(rest);
  return (next ? rest.slice(0,next.index) : rest).trimEnd()+'\n';
}
function loadFunctions(context,...names) {
  for(const name of names) vm.runInContext(functionSource(name),context);
}
const eventLimitDeclaration=source.match(/^const MAX_SSE_EVENT_UTF8_BYTES = \d+;$/m)?.[0];
assert.ok(eventLimitDeclaration,'chat.js defines the SSE payload byte limit');

test('logical retry shares a volatile key while resend and attach stay distinct',()=>{
  const context=vm.createContext({crypto:require('node:crypto').webcrypto});
  loadFunctions(context,'normalizeSessionIdValue');
  const start=source.indexOf('const chatAdmissionKeys = new WeakMap();');
  const end=source.indexOf('async function streamChat(',start);
  assert.ok(start>=0 && end>start);
  const block=source.slice(start,end);
  assert.doesNotMatch(block,/localStorage|sessionStorage|indexedDB/);
  vm.runInContext(block,context);
  const headers=context.generationIdempotencyHeaders;
  const first={message:'synthetic'},second={message:'synthetic'};
  const key=headers(first)['Idempotency-Key'];
  assert.match(key,/^[a-f0-9]{32}$/);
  assert.equal(key,headers(first)['Idempotency-Key']);
  assert.notEqual(key,headers(second)['Idempotency-Key']);
  assert.equal(Object.keys(headers({attach:true})).length,0);
  assert.equal(JSON.stringify(first),'{"message":"synthetic"}');
});

test('persisted reconnect binds a unique execution snapshot only to the exact same-session turn',async()=>{
  const seen=[];
  const target={isConnected:true,dataset:{turnId:'12',sessionId:'77',speaker:'assistant',state:'ready'},textContent:'same'};
  const detail={messages:[{role:'user',turnId:10,content:'question'},
    ...[11,12].map(turnId=>({role:'assistant',turnId,content:'same'}))],
    turnTraces:[{turnId:11,snapshotId:'older'},{turnId:12,snapshotId:'right'}]};
  const context=vm.createContext({
    state:{currentSessionId:77}, dom:{chatMessages:{children:[target]}}, visibleFinalRuns:new Map(), renderedAnswerBodies:new WeakMap(),
    AbortController, activeStreamAssistant:target, streamCancelRequested:false,
    isAssistantStreamStopped:()=>false, cancelScheduledStreamRender:()=>{}, setMessageContent:()=>{},
    assistantReasoningStates:new WeakMap(),
    apiCall:async()=>({json:async()=>detail}), chatTraceRequestUrl:url=>url,
    validateSessionDetail:(_,value)=>value, projectExecutionTraceForEvidence:()=>null,
    sameTurnEvidenceRailInput:()=>({render:false}), enhanceAnswerPresentation:()=>{},
    sameActiveRunIdentity:run=>run?.sessionId===77,
    window:{setTimeout,clearTimeout,AwxChatTraceUi:{restore:(node,trace)=>seen.push([node,trace.snapshotId])}},
  });
  vm.runInContext(source.match(/^const TURN_TRACE_SNAPSHOT_ID = .*;$/m)[0],context);
  loadFunctions(context,'normalizeSessionIdValue','normalizeMessageTurnId','turnTracesByTurnId',
    'renderRestoredTurnTrace','rememberAnswerBody','visibleAnswerElement','hasVisibleAnswer','restorePersistedRunAnswer');
  if(/^function hasAnswerBody\(/m.test(source)) {
    loadFunctions(context,'filterAssistantReasoningChunk','stripAssistantReasoningBlocks',
      'cleanAssistantProseArtifacts','hasAnswerBody');
  }
  context.rememberAnswerBody(target,'same');
  const recover=(id,node)=>context.restorePersistedRunAnswer({sessionId:77},
    {currentRun:true,persisted:true,userMessageId:10,assistantMessageId:id,lastAssistant:'same'},node);
  assert.equal(await recover(11,target),false);
  assert.equal(await recover(12,target),true);
  assert.deepEqual(seen,[[target,'right']]);
  const live={dataset:{state:'ready',speaker:'assistant'},isConnected:true,textContent:'same'};
  context.rememberAnswerBody(live,'same');
  context.dom.chatMessages.children=[live];
  context.visibleFinalRuns.set(live,{sessionId:77});
  assert.equal(await recover(12,null),true);
  assert.deepEqual(seen,[[target,'right'],[live,'right']]);
  detail.turnTraces.push({turnId:12,snapshotId:'ambiguous'});
  await recover(12,target);
  context.state.currentSessionId=88;
  assert.equal(await recover(12,target),false);
  assert.equal(seen.length,2);
});

function deliveryFixture() {
  const run={sessionId:77,runToken:'owned',generation:1};
  const body='x'.repeat(240)+'correct';
  const receipt={persisted:true,currentRun:true,userMessageId:10,assistantMessageId:12,lastAssistant:body};
  const detail={messages:[{role:'user',turnId:10,content:'repeat'},{role:'assistant',turnId:12,content:body}]};
  const children=[], observed={acks:0,checks:0,pending:0};
  const context=vm.createContext({
    state:{currentSessionId:77},dom:{chatMessages:{children}},visibleFinalRuns:new WeakMap(),
    renderedAnswerBodies:new WeakMap(),streamCancelRequested:false,window:{},sendFailureNotice:'',
    isAssistantStreamStopped:node=>node?.dataset.state==='stopped',
    apiCall:async url=>{
      assert.equal(url,'/api/chat/sessions/77?restoreProbe=true');
      observed.checks++;
      return {json:async()=>detail};
    },
    chatTraceRequestUrl:url=>url,validateSessionDetail:(_,value)=>value,turnTracesByTurnId:()=>new Map(),
    sameTurnEvidenceRailInput:()=>({render:false}),enhanceAnswerPresentation:()=>{},
    projectExecutionTraceForEvidence:()=>null,sameActiveRunIdentity:r=>r===run,
    acknowledgeExactRun:async(...args)=>{assert.deepEqual(args,[77,'owned','recovery']);observed.acks++;return true;},
    clearActiveRunIdentityIfMatch:()=>{},setCoreStatus:()=>{},exactDeliveryPending:()=>{observed.pending++;},
    isRestoredSessionReplayBlocked:error=>{throw error;}
  });
  loadFunctions(context,'normalizeSessionIdValue','normalizeMessageTurnId','rememberAnswerBody',
    'visibleAnswerElement','hasVisibleAnswer','restorePersistedRunAnswer','confirmPersistedDelivery');
  const node=(text=body)=>{
    const n={isConnected:true,dataset:{turnId:'12',sessionId:'77',speaker:'assistant',state:'ready',
      ariaText:text.slice(0,240)},textContent:text,remove(){children.splice(children.indexOf(this),1);}};
    children.push(n);
    context.rememberAnswerBody(n,text);
    return n;
  };
  return {context,children,observed,run,receipt,detail,node,body,confirm:()=>context.confirmPersistedDelivery(run,receipt,null)};
}

for(const [label,mutate] of [
  ['newOnlyClipped missing question',f=>f.detail.messages.shift()],
  ['same words on an older pair',f=>{f.detail.messages[0].turnId=7;f.detail.messages[1].turnId=8;}],
  ['missing question ID',f=>delete f.receipt.userMessageId],
  ['other execution',f=>f.receipt.runToken='other'],
  ['stale run',f=>f.receipt.currentRun=false],
  ['unbound duplicate',f=>delete f.node().dataset.sessionId],
  ['conflicting duplicate after the 240th character',f=>f.node('x'.repeat(240)+'wrong')],
  ['detached result',f=>f.children[0].isConnected=false],
  ['removed loader and missing chat surface',f=>f.children.length=0],
  ['mutated rendered text',f=>f.children[0].textContent=f.body.slice(0,240)],
  ['appended answer after render',f=>{
    const n=f.children[0];
    const part=textContent=>({parentElement:n,nodeType:1,isConnected:true,textContent});
    n.childNodes=[part(f.body)];
    f.context.rememberAnswerBody(n,f.body);
    n.childNodes.push(part('another answer'));
  }],
  ['reordered paragraphs after render',f=>{
    const n=f.children[0];
    n.childNodes=[f.body.slice(0,240),f.body.slice(240)].map(textContent=>
      ({parentElement:n,nodeType:1,isConnected:true,textContent}));
    f.context.rememberAnswerBody(n,f.body);
    n.childNodes.reverse();
  }],
  ['hidden ancestor',f=>f.children[0].parentElement={hidden:true}],
  ['citation with same host and wrong path',f=>{
    f.detail.messages[1].evidence=[{title:'ref',url:'https://example.org/right'}];
    f.children[0].__awxEvidenceRailItems=[{title:'ref',url:'https://example.org/wrong'}];
  }],
  ['different attachment',f=>{
    f.detail.messages[1].evidence=[{marker:'A1',attachmentId:2}];
    f.children[0].__awxEvidenceRailItems=[{marker:'A1',attachmentId:1}];
  }],
  ['switch during history read',f=>f.context.apiCall=async()=>({json:async()=>{f.context.state.currentSessionId=88;return f.detail;}})],
  ['Stop during history read',f=>f.context.apiCall=async()=>({json:async()=>{f.context.streamCancelRequested=true;return f.detail;}})]
]) test('no ACK while unconfirmed: '+label,async()=>{
  const f=deliveryFixture();f.node();mutate(f);
  const before=f.children.slice();
  assert.equal(await f.confirm(),false);
  assert.deepEqual(f.children,before);
  assert.equal(f.observed.acks,0);
  assert.equal(f.observed.pending,1);
});

test('two identical bound nodes normalize once, a delivered live answer never ACKs twice',async()=>{
  const f=deliveryFixture(),first=f.node();f.node();
  assert.equal(await f.confirm(),true);
  assert.deepEqual(f.children,[first]);assert.equal(f.observed.acks,1);
  f.receipt.finalDeliveryAccepted=true;
  assert.equal(await f.confirm(),true);
  assert.deepEqual(f.children,[first]);assert.equal(f.observed.acks,1);
});

test('ACK response loss checks the same run once without repeating the POST',async()=>{
  const run={sessionId:77,runToken:'owned'};
  let posts=0,checks=0;
  const context=vm.createContext({window:{setTimeout,clearTimeout},blockedDeliveryRun:null,AbortController,FINAL_ACK_TIMEOUT_MS:100,
    activeRunIdentitySnapshot:()=>run,normalizeRunToken:v=>v,withChatCorrelationHeaders:()=>({}),
    isRestoredSessionReplayBlocked:()=>false,apiCall:async(url,options)=>{
      posts++;assert.equal(url,'/api/chat/ack');assert.equal(options.method,'POST');throw new TypeError('lost');
    },exactRunStateForCancel:async r=>{checks++;assert.equal(r,run);return {currentRun:true,persisted:true,finalDeliveryAccepted:true};}
  });
  loadFunctions(context,'acknowledgeExactRun');
  assert.equal(await context.acknowledgeExactRun(77,'owned','final'),true);
  assert.deepEqual([posts,checks],[1,1]);
});

for (const status of [401,403,429]) test('terminal ACK denial is never replayed: '+status,async()=>{
  let posts=0;
  const context=vm.createContext({
    window:{setTimeout,clearTimeout},AbortController,FINAL_ACK_TIMEOUT_MS:100,state:{currentSessionId:77},
    blockedDeliveryRun:null,restoredSessionHydrationGeneration:5,restoredSessionHydrationBlocked:null,
    normalizeRunToken:v=>v,withChatCorrelationHeaders:()=>({}),isHttp403:e=>e.status===403,
    apiCall:async()=>{posts++;throw {status};}
  });
  loadFunctions(context,'normalizeSessionIdValue','isRestoredSessionReplayBlocked','acknowledgeExactRun');
  for (const phase of ['final','recovery']) assert.equal(await context.acknowledgeExactRun(77,'owned',phase),false);
  assert.equal(posts,1);
  assert.equal(context.restoredSessionHydrationBlocked.sessionId,77);
});

test('refreshing history cannot unlock a clipped or unrelated submission',async()=>{
  const fence={id:3,key:'owned',sessionId:77,requireCheckFirst:true};
  let requests=0;
  const context=vm.createContext({sendMessageInFlight:false,restoredRunResumeInFlight:false,streamCancelRequested:false,blockedDeliveryRun:null,
    currentUnconfirmedFence:()=>fence,normalizeRunToken:v=>v,activeRunIdentitySnapshot:()=>null,
    chatTraceRequestUrl:url=>url,withChatCorrelationHeaders:h=>h,rememberActiveRunIdentity:()=>{},
    confirmPersistedDelivery:async()=>false,isRestoredSessionReplayBlocked:e=>{throw e;},
    apiCall:async(url,options)=>{
      requests++;
      assert.equal(url,'/api/chat/state?sessionId=77');assert.equal(options.method,undefined);
      assert.equal(options.headers['Idempotency-Key'],'owned');
      return {json:async()=>({runToken:'matched',currentRun:true,persisted:true})};
    }
  });
  Object.assign(context, {AbortController,window:{setTimeout,clearTimeout}});
  loadFunctions(context,'lookupSubmissionReceipt','reviewUnconfirmedSubmission');
  await context.reviewUnconfirmedSubmission(3);
  assert.equal(requests,1);assert.equal(fence.requireCheckFirst,true);
});

function parserFixture() {
  const context=vm.createContext({
    TextEncoder,TextDecoder,
    streamProtocolError:code=>Object.assign(new Error(code),{streamFailureCode:code}),
  });
  vm.runInContext(eventLimitDeclaration,context);
  loadFunctions(context,'sseFieldValue','createSseEventParser');
  return context.createSseEventParser();
}

for(const [label,seed] of [['ASCII','x'],['Korean and emoji','한😀'.repeat(12000)]]) {
  for(const size of [131071,131072,131073]) {
    test(`SSE ${label} JSON at ${size} UTF-8 bytes`,()=>{
      const parser=parserFixture();
      const initial=JSON.stringify({detail:seed});
      const data=JSON.stringify({detail:seed+'x'.repeat(size-Buffer.byteLength(initial))});
      const frame=Buffer.from(`id: 42\r\nevent: trace\r\ndata: ${data}\r\n\r\n`);
      assert.equal(Buffer.byteLength(data),size);
      if(size===131073) {
        assert.throws(()=>parser.push(frame),{streamFailureCode:'sse_event_too_large'});
        return;
      }
      const events=parser.push(frame);
      assert.equal(events.length,1);
      assert.equal(events[0].id,'42');
      assert.equal(events[0].type,'trace');
      assert.equal(events[0].data,data);
    });
  }
}

test('byte-fragmented UTF-8 and CRLF decode exactly once across SSE frames',()=>{
  const parser=parserFixture();
  const data=JSON.stringify({detail:'한글 😀 끝'});
  const frames=Buffer.from(`id: 42\r\nevent: trace\r\ndata: ${data}\r\n\r\nid: 43\nevent: final\ndata: {"answer":"완료"}\n\n`);
  const events=[];
  for(const byte of frames) events.push(...parser.push(Uint8Array.of(byte)));
  assert.deepEqual(events.map(event=>[event.id,event.type]),[['42','trace'],['43','final']]);
  assert.equal(events[0].data,data);
  assert.equal(JSON.parse(events[1].data).answer,'완료');
});

test('SSE data join includes the newline separator in its byte count',()=>{
  for(const extra of [0,1]) {
    const parser=parserFixture();
    assert.equal(parser.push(Buffer.from('data: '+'a'.repeat(131070)+'\n')).length,0);
    const next=Buffer.from('data: '+'b'.repeat(1+extra)+'\n\n');
    if(extra===0) assert.equal(Buffer.byteLength(parser.push(next)[0].data),131072);
    else assert.throws(()=>parser.push(next),{streamFailureCode:'sse_event_too_large'});
  }
});

test('SSE EOF discards unterminated final frames, including incomplete UTF-8',()=>{
  for(const suffix of ['', '\n', '\r', '\r\n']) {
    const parser=parserFixture();
    assert.equal(parser.push(Buffer.from('event: final\ndata: {"answer":"끝"}'+suffix)).length,0);
    assert.equal(parser.finish().length,0);
  }
  const parser=parserFixture();
  parser.push(Buffer.from('event: final\ndata: '));
  parser.push(Buffer.from('😀').subarray(0,2));
  assert.equal(parser.finish().length,0);
});

function setup({type='text/event-stream', wire='', wires=null, run=null, abort=false,
  stall=false, fetchStall=false, controlledReads=false, deadline=null}={}) {
  const observed={calls:0,readers:0,cancelled:0,acks:0,rendered:[],heartbeatCleared:0,
    fetchCalls:[],stateCalls:[],cancelRequests:0,dockEvents:[],pendingReads:[],clock:0};
  const attributes = new Map();
  const assistant = {
    dataset: {},
    replaceChildren() {},
    getAttribute: name => attributes.get(name) ?? null,
    setAttribute: (name,value) => attributes.set(name,value),
    removeAttribute: name => attributes.delete(name)
  };
  let responseIndex=0;
  let activeRun=run;
  const context=vm.createContext({
    TextEncoder,TextDecoder,AbortController,setTimeout,clearTimeout,
    document:{getElementById(){return assistant;},dispatchEvent(event){observed.dockEvents.push(event);}},
    CustomEvent:class {constructor(type,options){this.type=type;this.detail=options.detail;}},
    activeStreamAssistant:null,streamController:null,activeStreamHeartbeatTimer:null,
    streamCancelRequested:false,streamRenderSuppressed:false,
    nowMs:()=>observed.clock,
    window:{setTimeout,clearTimeout,setInterval:callback=>{observed.tick=callback;return 1;}},
    invalidatePendingSessionSelectionForTranscriptOwnership(){},syncSessionSelectionCapability(){},
    clearActiveStreamHeartbeat(){observed.heartbeatCleared++;},streamClientDeadlineMs:()=>deadline,
    streamServerBudgetMs:()=>deadline==null?600000:deadline,
    STREAM_STALE_WAIT_MS:60000,
    updateOrchestrationSignalBar(){},markAssistantClientWait(){},setCoreStatus(){},
    cancelActiveStream:async()=>{observed.cancelRequests++;},
    streamClientDeadlineError:()=>Object.assign(new Error('client deadline'),{name:'DeadlineError'}),
    withChatCorrelationHeaders:x=>x,generationIdempotencyHeaders:()=>({}),streamServerBudgetHeaders:()=>({}),
    responseHeader:(response,name)=>response.headers.get(name),
    applyChatResponseHeaders(){},
    state:{currentSessionId:run?.sessionId},sessionIdFromPayload:data=>data?.sessionId ?? null,
    activeRunIdentitySnapshot:()=>activeRun,clearActiveRunIdentity(){activeRun=null;},
    clearActiveRunIdentityIfMatch(expected){if(activeRun===expected)activeRun=null;},
    isActiveStreamRenderTarget:()=>true,isAssistantStreamStopped:()=>false,
    assistantReasoningStates:new WeakMap(),pendingStreamRenderFrames:new WeakMap(),assistantStreamRenderState:new WeakMap(),
    renderChatEvent:(payload,element,event,finalRun)=>{
      observed.rendered.push({event,payload,finalRun});
      if(event==='final') return true;
      if(event==='token'||event==='message') {
        element.dataset.ariaText=(element.dataset.ariaText||'')+context.filterAssistantReasoningChunk(payload.data,element);
        context.recordClientStreamMetric(element,{firstRender:true});
      }
    },
    recordChatTransitionDebug(){},
    acknowledgeExactRun:async()=>{observed.acks++;return true;},
    classifyChatFailure:x=>x,
    chatFailureError:meta=>Object.assign(new Error('typed failure'),{chatFailure:meta}),
    streamProtocolError:code=>Object.assign(new Error(code),{streamFailureCode:code}),
    streamAbortError:()=>Object.assign(new Error('aborted'),{name:'AbortError'}),
    sseFailureCode:payload=>payload.code,
    fetch:async(url,options={})=>{
      observed.calls++;
      observed.fetchCalls.push({url,options});
      if(fetchStall)return new Promise(()=>{});
      const responseWire=Array.isArray(wires) ? wires[responseIndex++] : wire;
      let sent=false;
      return {ok:true,status:200,redirected:false,headers:{get:()=>type},
        body:{cancel:async()=>{observed.cancelled++;},getReader:()=>{observed.readers++;return {
          read:async()=>{if(abort){context.streamCancelRequested=true;context.streamController.abort();}
            if(controlledReads)return new Promise(resolve=>observed.pendingReads.push(resolve));
            if(sent || !responseWire)return stall ? new Promise(()=>{}) : {done:true};
            sent=true;return {done:false,value:new TextEncoder().encode(responseWire)};}
        };}}
      };
    }
  });
  vm.runInContext(eventLimitDeclaration,context);
  loadFunctions(context,'chatTraceRequestUrl','cancelScheduledStreamRender','recordClientStreamMetric');
  loadFunctions(context,'filterAssistantReasoningChunk');
  loadFunctions(context,'sseFieldValue','createSseEventParser','isTerminalSseEventType','decodeSseEvent');
  loadFunctions(context,'readBoundedFailureBody','normalizeSessionIdValue','streamChat');
  return {context,observed,assistant,send:()=>context.streamChat({model:'synthetic'},'assistant')};
}
const event=(name,data)=>'event: '+name+'\ndata: '+JSON.stringify(data)+'\n\n';
const timeoutRun={sessionId:719,runToken:'synthetic-timeout-run'};
test('observed evidence reaches the answer renderer before body while inspector details stay scoped',async()=>{
  const s=setup({wire:event('status',{statusSignal:{phase:'rag_inspector',code:'vector_completed'}})
    +event('status',{statusSignal:{phase:'rag_inspector',code:'retrieval_completed_ready'}})
    +event('token',{data:'synthetic answer'})
    +event('final',{data:'synthetic answer'})});
  await s.send();
  assert.deepEqual(s.observed.rendered.map(entry=>entry.event),['status','token','final']);
  assert.equal(s.observed.rendered[0].payload.statusSignal.code,'retrieval_completed_ready');
});
test('an explicitly ephemeral answer renders once and never acknowledges durable delivery',async()=>{
  const s=setup({run:timeoutRun,wire:event('final',{data:'temporary',answerPersistence:'EPHEMERAL'})});
  assert.equal(await s.send(),null);
  assert.equal(s.observed.acks,0);
  assert.deepEqual(s.observed.rendered.map(entry=>entry.event),['final']);
  assert.equal(s.context.activeRunIdentitySnapshot(),null);
  assert.equal(s.observed.calls,1);
});
test('a typed persistence failure never accepts a trailing final or emits an ACK',async()=>{
  const s=setup({run:timeoutRun,wire:event('token',{data:'partial'})
    +event('error',{code:'answer_persistence_failed',answerPersistence:'FAILED'})
    +event('final',{data:'misleading final',answerPersistence:'PERSISTED'})});
  await assert.rejects(s.send(),error=>error.chatFailure?.streamCode==='answer_persistence_failed');
  assert.equal(s.observed.acks,0);
  assert.deepEqual(s.observed.rendered.map(entry=>entry.event),['token']);
  assert.equal(s.observed.calls,1);
});
function assertTransportDetached(s,expectedRun=timeoutRun) {
  assert.equal(s.observed.cancelRequests,0,'transport loss must not cancel the admitted run');
  assert.equal(s.context.streamController.signal.aborted,true);
  assert.equal(s.context.activeRunIdentitySnapshot(),expectedRun,'exact recovery identity must survive');
  assert.equal(s.observed.acks,0,'a detached transport cannot acknowledge a final answer');
  assert.equal(s.observed.calls,1,'timeout must not start another generation');
}
function setupExactRecovery({sessionId=711,runToken='synthetic-run',replaceDuringState=false,traceSignal=null,wires=null}={}) {
  const s=setup({wires:wires || [
    event('session',{sessionId,data:runToken,traceSignal}),
    event('final',{answer:'synthetic-final'})
  ]});
  const {context,observed,assistant}=s;
  const storage=new Map();
  context.window.sessionStorage={
    setItem:(key,value)=>storage.set(key,value),
    getItem:(key)=>storage.get(key)||null,
    removeItem:(key)=>storage.delete(key)
  };
  context.window.crypto={randomUUID:()=> 'synthetic-request-id'};
  context.state={currentSessionId:null};
  context.requestedAnswerUnderstanding=new WeakSet();
  context.withCsrfHeaders=(headers)=>headers;
  context.clearAssistantPendingPlaceholder=()=>{};
  context.setCoreStatus=()=>{};
  context.updateOrchestrationSignalBar=()=>{};
  context.dispatchBrainStateSignal=()=>{};
  context.sessionTraceLabel=(sid)=>'trace:'+sid;
  observed.sessionListRefreshes=[];
  context.refreshSessionList=(reason)=>{observed.sessionListRefreshes.push(reason);return Promise.resolve(true);};
  context.apiCall=async(url,options)=>{
    observed.stateCalls.push({url,options});
    return {json:async()=>{
      if(replaceDuringState)
        vm.runInContext('rememberActiveRunIdentity('+sessionId+', "replacement-run")',context);
      return {currentRun:true,persisted:false,runStatus:'running',attachable:true};
    }};
  };
  vm.runInContext('let activeSessionId=null; let activeRunToken=null; let activeRunGeneration=0; let lastAttachGeneration=-1; let sessionSelectionGeneration=0; let pendingStopBeforeToken=null; const ACTIVE_RUN_STORAGE_KEY="chat.activeRun"; const CURRENT_SESSION_STORAGE_KEY="chat.currentSessionId";',context);
  loadFunctions(context,'normalizeSessionIdValue','strictBackendSessionId',
    'invalidatePendingSessionSelectionForTranscriptOwnership','normalizeRunToken',
    'runTokenFromPayload','rememberActiveRunIdentity','restoreActiveRunIdentity',
    'clearActiveRunIdentity','activeRunIdentitySnapshot','sameActiveRunIdentity',
    'clearActiveRunIdentityIfMatch','rememberCurrentSessionId');
  loadFunctions(context,'sessionIdFromPayload');
  loadFunctions(context,'copyHeaders','hasHeader','makeRequestId','withChatCorrelationHeaders');
  const fixtureRender=context.renderChatEvent;
  loadFunctions(context,'renderChatEvent');
  const productionRender=vm.runInContext('renderChatEvent',context);
  context.__renderTransportEvent=(payload,bubble,type)=>{
    if(type==='session')return productionRender(payload,bubble,type);
    return fixtureRender(payload,bubble,type);
  };
  vm.runInContext('renderChatEvent=__renderTransportEvent',context);
  loadFunctions(context,'claimRunAttach','recoverExactRunAfterTransportLoss');
  return s;
}
test('HTTP 200 HTML is cancelled before SSE parsing and never retried',async()=>{
  const s=setup({type:'text/html',wire:'<html>login</html>'});
  await assert.rejects(s.send(),e=>e.chatFailure.protocolCode==='unexpected_content_type');
  assert.equal(s.observed.calls,1);assert.equal(s.observed.readers,0);assert.equal(s.observed.cancelled,1);
});
test('partial answer without terminal event is preserved and never called complete',async()=>{
  const s=setup({wire:event('token',{data:'partial'})});
  await assert.rejects(s.send(),e=>e.chatFailure.protocolCode==='stream_incomplete');
  assert.equal(s.observed.rendered.length,1);assert.equal(s.observed.rendered[0].event,'token');
  assert.equal(s.observed.calls,1);assert.equal(s.observed.acks,0);
});
test('EOF with known run retains exact recovery identity without another generation',async()=>{
  const run={sessionId:7,runToken:'synthetic-run'};
  const s=setup({wire:event('token',{data:'partial'}),run});
  await assert.rejects(s.send(),e=>e.message==='exact_run_transport_eof'&&e.exactRun===run);
  assert.equal(s.observed.calls,1);assert.equal(s.observed.acks,0);
});
test('ordinary session carries exact hashes to dock before generation completes',async()=>{
  const requestIdHash='hash:012345abcdef', traceIdHash='hash:fedcba987654';
  const s=setupExactRecovery({sessionId:713,runToken:'run-713',
    traceSignal:{requestIdHash,traceIdHash}});
  await assert.rejects(s.send(),e=>e.message==='exact_run_transport_eof');
  assert.deepEqual(s.observed.sessionListRefreshes,['session']);
  assert.deepEqual(s.observed.dockEvents.filter(event=>event.detail.requestIdHash)
    .map(event=>({requestIdHash:event.detail.requestIdHash,traceIdHash:event.detail.traceIdHash})),
    [{requestIdHash,traceIdHash}]);
});
test('final is acknowledged once and later events in the chunk are not rendered',async()=>{
  const s=setup({wire:event('final',{answer:'complete'})+event('token',{data:'late'}),
    run:{sessionId:7,runToken:'synthetic-run'}});
  await s.send();
  assert.equal(s.observed.acks,1);assert.equal(s.observed.rendered.length,1);
  assert.equal(s.observed.rendered[0].event,'final');assert.equal(s.observed.calls,1);
  assert.equal(s.observed.rendered[0].finalRun.runToken,'synthetic-run');
});
test('terminal failure preserves received tokens and blocks blind retry or ACK',async()=>{
  const s=setup({wire:event('token',{data:'partial'})+event('error',{code:'provider_unauthorized'})});
  await assert.rejects(s.send(),e=>e.chatFailure.streamCode==='provider_unauthorized');
  assert.equal(s.observed.rendered.length,1);assert.equal(s.observed.calls,1);assert.equal(s.observed.acks,0);
  assert.equal(s.observed.dockEvents.filter(event=>event.detail.complete===true).length,1);
});
test('local cancellation rejects later bytes and clears heartbeat',async()=>{
  const s=setup({wire:event('final',{answer:'late'}),abort:true});
  await assert.rejects(s.send(),{name:'AbortError'});
  assert.equal(s.observed.rendered.length,0);assert.equal(s.observed.acks,0);
  assert.equal(s.observed.heartbeatCleared,1);
  assert.equal(s.observed.dockEvents.filter(event=>event.detail.complete===true).length,1);
});
test('known session EOF checks exact state then attaches the same run without new generation',async()=>{
  const s=setupExactRecovery({sessionId:711,runToken:'run-711-eof'});
  await assert.rejects(s.send(),e=>e.message==='exact_run_transport_eof'
    && e.exactRun?.runToken==='run-711-eof');
  const expected=vm.runInContext('activeRunIdentitySnapshot()',s.context);
  assert.equal(await s.context.recoverExactRunAfterTransportLoss(expected,'assistant'),true);
  assert.deepEqual(s.observed.fetchCalls.map(call=>call.url),
    ['/api/chat/stream','/api/chat/stream?attach=true']);
  assert.equal(s.observed.stateCalls.length,1);
  assert.equal(s.observed.stateCalls[0].url,'/api/chat/state?sessionId=711');
  assert.equal(s.observed.stateCalls[0].options.headers['x-chat-run-token'],'run-711-eof');
  const attach=s.observed.fetchCalls[1].options;
  assert.equal(attach.method,'POST');
  assert.equal(attach.headers['x-chat-run-token'],'run-711-eof');
  assert.equal(JSON.parse(attach.body).attach,true);
  assert.equal(JSON.parse(attach.body).runToken,'run-711-eof');
  assert.equal(s.context.claimRunAttach(expected),false);
  assert.equal(s.observed.fetchCalls.length,2);
});
test('full exact replay restarts the reasoning filter at the matching session event', async()=>{
  const session=event('session',{sessionId:711,data:'synthetic-run'});
  const answer='Visible before detach';
  const tail=' and after attach.';
  const s=setupExactRecovery({wires:[
    session+event('token',{data:answer+'<thi'}),
    session+event('token',{data:answer})+event('token',{data:'<think>hidden</think>'})
      +event('token',{data:tail})+event('final',{answer:answer+tail})
  ]});
  await assert.rejects(s.send(),{message:'exact_run_transport_eof'});
  assert.equal(s.assistant.dataset.ariaText,answer);
  const run=vm.runInContext('activeRunIdentitySnapshot()',s.context);
  assert.equal(await s.context.recoverExactRunAfterTransportLoss(run,'assistant'),true);
  assert.equal(s.assistant.dataset.ariaText,answer+tail);
});
test('suffix-only exact replay retains an open reasoning filter', async()=>{
  const session=event('session',{sessionId:711,data:'synthetic-run'});
  const s=setupExactRecovery({wires:[
    session+event('token',{data:'Visible prefix<think>hidden'}),
    event('token',{data:'hidden continuation</think>Visible tail.'})+event('final',{answer:'Visible tail.'})
  ]});
  await assert.rejects(s.send(),{message:'exact_run_transport_eof'});
  assert.equal(s.assistant.dataset.ariaText,'Visible prefix');
  const run=vm.runInContext('activeRunIdentitySnapshot()',s.context);
  assert.equal(await s.context.recoverExactRunAfterTransportLoss(run,'assistant'),true);
  assert.equal(s.assistant.dataset.ariaText,'Visible tail.');
});
test('failed exact replay keeps the visible prefix unless replay extends it',async()=>{
  const original = '이미 표시된 답변입니다.';
  const retainedSuffix = '보관된 뒷부분만 다시 도착했습니다. 앞부분보다 길어도 바꾸면 안 됩니다.';
  const extended = original + ' 이어지는 문장입니다.';
  const cases = [
    { replay: retainedSuffix, expected: original },
    { replay: extended, expected: extended },
    { replay: retainedSuffix, expected: original, stopped: true }
  ];
  for (const {replay,expected,stopped = false} of cases) {
    const s = setupExactRecovery();
    await assert.rejects(s.send(), error => error.message === 'exact_run_transport_eof');
    const run = vm.runInContext('activeRunIdentitySnapshot()',s.context);
    const acksBeforeReplay = s.observed.acks;
    const assistant = s.assistant;
    assistant.setAttribute('aria-label','Assistant: ' + original);
    assistant.childNodes = [{textContent:original}];
    assistant.dataset.ariaText = original;
    assistant.replaceChildren = (...nodes) => { assistant.childNodes = nodes; };
    Object.defineProperty(assistant,'textContent',{
      get: () => assistant.childNodes.map(node => node.textContent).join('')
    });
    s.context.clearSelectionEntropyTrace = () => {};
    loadFunctions(s.context,'isAssistantStreamStopped','markAssistantStreamStopped',
      'messageAriaLabel','safeDebugCockpitDetail');
    s.context.streamChat = async payload => {
      assert.equal(payload.attach,true);
      assert.equal(payload.runToken,run.runToken);
      assistant.replaceChildren({textContent:replay});
      assistant.dataset.ariaText = replay;
      assistant.setAttribute('aria-label','Assistant: ' + replay);
      if (stopped) s.context.markAssistantStreamStopped(assistant);
      const interruption = new Error('synthetic replay interruption');
      if (stopped) interruption.name = 'AbortError';
      throw interruption;
    };
    await assert.rejects(s.context.recoverExactRunAfterTransportLoss(run,'assistant'),/synthetic replay interruption/);
    assert.equal(assistant.textContent,expected);
    assert.equal(assistant.dataset.ariaText,expected);
    assert.equal(assistant.getAttribute('aria-label'),'Assistant: ' + expected + (stopped ? ' (stopped)' : ''));
    assert.equal(s.context.isAssistantStreamStopped(assistant),stopped);
    assert.equal(s.observed.acks,acksBeforeReplay);
  }
});
test('a replaced run cannot attach after an older state response',async()=>{
  const s=setupExactRecovery({sessionId:712,runToken:'run-712-old',replaceDuringState:true});
  await assert.rejects(s.send(),e=>e.message==='exact_run_transport_eof');
  const expected=vm.runInContext('activeRunIdentitySnapshot()',s.context);
  assert.equal(await s.context.recoverExactRunAfterTransportLoss(expected,'assistant'),false);
  assert.deepEqual(s.observed.fetchCalls.map(call=>call.url),['/api/chat/stream']);
  assert.equal(s.observed.stateCalls.length,1);
  assert.equal(vm.runInContext('activeRunIdentitySnapshot().runToken',s.context),'replacement-run');
});

test('NW client idle and HTTP body budgets use the rendered positive policy or legacy fallback',()=>{
  let admitted=240000;
  const context=vm.createContext({document:{querySelector:()=>({getAttribute:()=>String(admitted)})},
    STREAM_SERVER_EVIDENCE_BUDGET_MS:120000,STREAM_SERVER_WEB_BUDGET_MS:30000,
    STREAM_SERVER_MODEL_BUDGET_MS:90000});
  loadFunctions(context,'streamClientDeadlineMs','streamServerBudgetMs');
  for(const payload of [{},{useRag:true},{useWebSearch:true},{searchMode:'FORCE_DEEP'}]) {
    assert.equal(context.streamClientDeadlineMs(payload),240000);
    assert.equal(context.streamServerBudgetMs(payload),240000);
  }
  admitted=1500;
  assert.equal(context.streamClientDeadlineMs({}),1500);
  assert.equal(context.streamServerBudgetMs({}),1500);
  for(admitted of [null,0,-1,1.5,'invalid']) {
    assert.equal(context.streamClientDeadlineMs({}),600000);
    assert.equal(context.streamServerBudgetMs({}),600000);
  }
});

// The transport has a byte-idle budget; detaching it leaves the server run recoverable.
test('NW status and blank tokens still detach after the byte-idle budget',async()=>{
  const s=setup({wire:event('status',{code:'working'})+event('token',{data:'   '}),
    stall:true,deadline:30000,run:timeoutRun});
  const pending=s.send();
  const rejected=assert.rejects(pending,{name:'DeadlineError'});
  await new Promise(setImmediate);
  s.observed.clock=5000;s.observed.tick();
  assert.equal(s.observed.cancelRequests,0);
  assert.equal(s.assistant.dataset.streamAnswerSeen,'false');
  assert.equal(s.assistant.dataset.streamFirstAnswerMs,undefined);
  s.observed.clock=30000;s.observed.tick();
  assertTransportDetached(s);
  await rejected;
});

test('NW a real answer delta does not exempt a stalled transport from the idle budget',async()=>{
  const s=setup({wire:event('token',{data:'answer delta'}),stall:true,deadline:30000,run:timeoutRun});
  const rejected=assert.rejects(s.send(),{name:'DeadlineError'});
  await new Promise(setImmediate);
  s.observed.clock=5000;s.observed.tick();
  assert.equal(s.observed.cancelRequests,0);
  s.observed.clock=30000;s.observed.tick();
  assertTransportDetached(s);
  await rejected;
});

test('NW a stalled fetch before run identity detaches at the first-signal deadline',async()=>{
  const s=setup({fetchStall:true,deadline:30000});
  const rejected=assert.rejects(s.send(),{name:'DeadlineError'});
  await new Promise(setImmediate);
  s.observed.clock=5000;s.observed.tick();
  assertTransportDetached(s,null);
  await rejected;
});

// Reasoning is not a visible answer; a subsequent silent transport still detaches.
test('NW hidden reasoning stays hidden and does not exempt an idle transport',async()=>{
  const s=setup({wire:event('token',{data:'<think>internal reasoning</think>'}),stall:true,deadline:30000,run:timeoutRun});
  const rejected=assert.rejects(s.send(),{name:'DeadlineError'});
  await new Promise(setImmediate);
  assert.equal(s.assistant.dataset.ariaText,'');
  s.observed.clock=5000;s.observed.tick();
  assert.equal(s.observed.cancelRequests,0);
  assert.equal(s.assistant.dataset.streamAnswerSeen,'false');
  assert.equal(s.assistant.dataset.streamFirstAnswerMs,undefined);
  s.observed.clock=30000;s.observed.tick();
  assertTransportDetached(s);
  await rejected;
});

test('WP6 live SSE progress permits a first visible body at eight seconds',async()=>{
  const s=setup({controlledReads:true,deadline:30000,
    run:{sessionId:714,runToken:'synthetic-run-714'}});
  const outcome=s.send().then(()=>({ok:true}),error=>({error}));
  const deliver=async wire=>{
    assert.equal(s.observed.pendingReads.length,1);
    s.observed.pendingReads.shift()({done:false,value:new TextEncoder().encode(wire)});
    await new Promise(setImmediate);
  };
  await new Promise(setImmediate);
  assert.equal(s.assistant.dataset.streamHeadersMs,'0');
  assert.equal(s.assistant.dataset.streamSseStartMs,undefined);
  s.observed.clock=1000;
  await deliver(event('status',{code:'working'}));
  assert.equal(s.assistant.dataset.streamSseStartMs,'1000');
  assert.equal(s.assistant.dataset.streamFirstAnswerMs,undefined);
  s.observed.clock=4000;
  await deliver(event('status',{code:'heartbeat'}));
  s.observed.clock=5000;s.observed.tick();
  assert.equal(s.observed.cancelRequests,0,'live SSE must not cancel before the eight-second body');
  s.observed.clock=8000;
  await deliver(event('token',{data:'visible answer'}));
  assert.equal(s.assistant.dataset.ariaText,'visible answer');
  assert.equal(s.assistant.dataset.streamSseStartMs,'1000');
  assert.equal(s.assistant.dataset.streamFirstAnswerMs,'8000');
  assert.equal(s.assistant.dataset.streamHttpStatus,'200');
  s.observed.clock=8100;
  await deliver(event('final',{answer:'visible answer'}));
  assert.equal((await outcome).ok,true);
  assert.equal(s.observed.acks,1);
  assert.equal(s.observed.cancelRequests,0);
});

test('WP6 validated SSE headers detach after the byte-idle budget',async()=>{
  const s=setup({stall:true,deadline:30000,run:timeoutRun});
  const rejected=assert.rejects(s.send(),{name:'DeadlineError'});
  await new Promise(setImmediate);
  s.observed.clock=5000;s.observed.tick();
  assert.equal(s.observed.cancelRequests,0);
  s.observed.clock=30000;s.observed.tick();
  assertTransportDetached(s);
  assert.equal(s.assistant.dataset.streamFirstAnswerMs,undefined);
  await rejected;
});

test('WP6 delayed SSE headers cannot retroactively evade the five-second first-signal limit',async()=>{
  const s=setup({wire:event('token',{data:'late'}),deadline:30000,run:timeoutRun});
  const originalFetch=s.context.fetch;
  s.context.fetch=async(...args)=>{
    s.observed.clock=6000;
    return originalFetch(...args);
  };
  await assert.rejects(s.send(),{name:'DeadlineError'});
  assertTransportDetached(s);
  assert.equal(s.observed.rendered.length,0);
});

test('WP6 a shorter rendered policy also bounds a silent SSE transport',async()=>{
  const s=setup({wire:event('status',{code:'working'}),stall:true,deadline:1500,run:timeoutRun});
  const rejected=assert.rejects(s.send(),{name:'DeadlineError'});
  await new Promise(setImmediate);
  s.observed.clock=1499;s.observed.tick();
  assert.equal(s.observed.cancelRequests,0);
  s.observed.clock=1500;s.observed.tick();
  assertTransportDetached(s);
  await rejected;
});

test('live status, blank and reasoning bytes renew liveness but silence still detaches without cancel',async()=>{
  const s=setup({controlledReads:true,deadline:1500,run:timeoutRun});
  const outcome=s.send().then(()=>({ok:true}),error=>({error}));
  await new Promise(setImmediate);
  const wires=[event('status',{code:'working'}),event('token',{data:'   '}),
    event('token',{data:'<think>internal</think>'})];
  for(let i=0;i<wires.length;i++) {
    s.observed.clock=(i+1)*1000;
    s.observed.pendingReads.shift()({done:false,value:new TextEncoder().encode(wires[i])});
    await new Promise(setImmediate);
    s.observed.tick();
    assert.equal(s.context.streamController.signal.aborted,false);
    assert.equal(s.assistant.dataset.streamAnswerSeen,'false');
    assert.equal(s.assistant.dataset.streamFirstAnswerMs,undefined);
  }
  s.observed.clock=4500;s.observed.tick();
  assert.equal((await outcome).error.name,'DeadlineError');
  assertTransportDetached(s);
  assert.equal(s.observed.heartbeatCleared,1);
});

test('continuously renewed transport still detaches at the four-budget absolute ceiling',async()=>{
  const s=setup({controlledReads:true,deadline:1500,run:timeoutRun});
  const outcome=s.send().then(()=>({ok:true}),error=>({error}));
  await new Promise(setImmediate);
  for(const clock of [1000,2000,3000,4000,5000,5999]) {
    s.observed.clock=clock;
    s.observed.pendingReads.shift()({done:false,value:new TextEncoder().encode(event('status',{code:'working'}))});
    await new Promise(setImmediate);
    s.observed.tick();
    assert.equal(s.context.streamController.signal.aborted,false);
  }
  s.observed.clock=6000;s.observed.tick();
  assert.equal((await outcome).error.name,'DeadlineError');
  assertTransportDetached(s);
  assert.equal(s.observed.cancelRequests,0);
  assert.equal(s.observed.heartbeatCleared,1);
});

test('one pending Stop shares cancellation between session frame and submission receipt',async()=>{
  const run={sessionId:711,runToken:'synthetic-run'};
  const pending={receipt:{sessionId:711,key:'submission'}};
  let resolveReceipt,finishCancel,posts=0,checks=0,stops=0;
  const cancelResponse=new Promise(resolve=>{finishCancel=resolve;});
  const context=vm.createContext({
    pendingStopBeforeToken:pending,state:{currentSessionId:711},
    window:{setTimeout,clearTimeout},SERVER_CANCEL_TIMEOUT_MS:2000,
    normalizeSessionIdValue:x=>x,normalizeRunToken:x=>x,
    activeRunIdentitySnapshot:()=>run,sameActiveRunIdentity:value=>value===run,
    lookupSubmissionReceipt:()=>new Promise(resolve=>{resolveReceipt=resolve;}),
    requestServerCancelWithTimeout:(sid,token)=>{
      assert.deepEqual([sid,token],[run.sessionId,run.runToken]);
      posts++;
      return cancelResponse;
    },
    exactRunStateForCancel:async()=>{checks++;return {terminal:true,runStatus:'cancelled'};},
    applySuccessfulStreamCancel:()=>{stops++;context.pendingStopBeforeToken=null;return true;}
  });
  loadFunctions(context,'reconcilePendingStopRequest','completePendingStopBeforeToken');
  const receipt=context.reconcilePendingStopRequest(pending);
  const frame=context.completePendingStopBeforeToken(run.sessionId,run.runToken,pending);
  resolveReceipt(run);
  await new Promise(setImmediate);
  finishCancel({outcome:'requested'});
  const results=await Promise.all([frame,receipt]);
  assert.equal(posts,1);
  assert.equal(checks,1);
  assert.equal(stops,1);
  assert.deepEqual(results,[true,true]);
});

test('a late session frame rechecks an unresolved Stop without another POST until a fresh click',async()=>{
  for(const lateTerminal of [true,false]){
    const run={sessionId:711,runToken:'synthetic-run',generation:2};
    const pending={receipt:{sessionId:711,key:'submission'}};
    let posts=0,checks=0;
    const context=vm.createContext({
      pendingStopBeforeToken:pending,state:{currentSessionId:711},streamCancelInFlight:null,
      activeSessionId:run.sessionId,activeRunToken:run.runToken,
      window:{setTimeout,clearTimeout},SERVER_CANCEL_TIMEOUT_MS:2000,
      normalizeSessionIdValue:x=>x,normalizeRunToken:x=>x,
      activeRunIdentitySnapshot:()=>run,sameActiveRunIdentity:value=>value===run,
      lookupSubmissionReceipt:async()=>run,showRetryableCancelOutcome:()=>{},
      requestServerCancelWithTimeout:async()=>{posts++;return {outcome:'timeout'};},
      exactRunStateForCancel:async()=>++checks>1 && (lateTerminal || posts===2)
        ? {terminal:true,runStatus:'cancelled'} : {terminal:false,runStatus:'running'},
      applySuccessfulStreamCancel:()=>{context.pendingStopBeforeToken=null;return true;}
    });
    loadFunctions(context,'cancelActiveStream','reconcilePendingStopRequest','completePendingStopBeforeToken');
    assert.equal(await context.reconcilePendingStopRequest(pending),false);
    assert.equal(pending.unresolved,true);
    assert.equal(await context.completePendingStopBeforeToken(run.sessionId,run.runToken,pending),lateTerminal);
    assert.equal(posts,1);
    assert.equal(checks,2);
    if(!lateTerminal){
      assert.equal(await context.cancelActiveStream(),false);
      assert.equal(posts,1);
      assert.equal(await context.cancelActiveStream({retryPendingStop:true}),true);
      assert.equal(posts,2);
    }
    assert.equal(context.pendingStopBeforeToken,null);
  }
});

test('a pending Stop consumes transport errors and never replays a denied POST or state lookup',async()=>{
  for(const stage of ['post','state']) for(const status of [0,401,403,429]){
    const run={sessionId:711,runToken:'synthetic-run',generation:2};
    const pending={receipt:{sessionId:711,key:'submission'}};
    let posts=0,checks=0,lookups=0;
    const fail=()=>{throw Object.assign(new TypeError('request failed'),{status});};
    const context=vm.createContext({
      pendingStopBeforeToken:pending,state:{currentSessionId:711},streamCancelInFlight:null,
      activeSessionId:run.sessionId,activeRunToken:run.runToken,
      window:{setTimeout,clearTimeout},SERVER_CANCEL_TIMEOUT_MS:2000,
      normalizeSessionIdValue:x=>x,normalizeRunToken:x=>x,
      activeRunIdentitySnapshot:()=>run,sameActiveRunIdentity:value=>value===run,
      lookupSubmissionReceipt:async()=>{lookups++;return run;},
      showRetryableCancelOutcome:()=>{},chatTraceRequestUrl:x=>x,withChatCorrelationHeaders:()=>({}),
      requestServerCancelWithTimeout:async()=>{posts++;if(stage==='post')fail();return {outcome:'requested'};},
      apiCall:async()=>{checks++;if(stage==='state')fail();return {json:async()=>({runStatus:'running'})};}
    });
    loadFunctions(context,'isHttp403','isRestoredSessionReplayBlocked','exactRunStateForCancel',
      'cancelActiveStream','reconcilePendingStopRequest','completePendingStopBeforeToken');
    assert.equal(await context.reconcilePendingStopRequest(pending),false);
    assert.equal(await context.completePendingStopBeforeToken(run.sessionId,run.runToken,pending),false);
    if(status){
      assert.equal(pending.blocked,true);
      assert.equal(await context.cancelActiveStream({retryPendingStop:true}),false);
      assert.equal(lookups,1);
    }
    assert.equal(posts,1);
    assert.equal(checks,status ? Number(stage==='state') : 2);
  }
});

test('explicit concurrent user Stop posts the exact cancel once after transport detach',async()=>{
  const s=setup({stall:true,deadline:1500,run:timeoutRun});
  const rejected=assert.rejects(s.send(),{name:'DeadlineError'});
  await new Promise(setImmediate);
  s.observed.clock=1500;s.observed.tick();await rejected;
  assertTransportDetached(s);
  Object.assign(s.context,{streamCancelInFlight:null,activeSessionId:timeoutRun.sessionId,
    activeRunToken:timeoutRun.runToken,pendingStopBeforeToken:null,dom:{stopBtn:{}},
    normalizeRunToken:x=>x,sameActiveRunIdentity:expected=>s.context.activeRunIdentitySnapshot()===expected,
    exactRunStateForCancel:async run=>{assert.deepEqual(run,timeoutRun);return {runStatus:'cancelled',terminal:true};},
    apiCall:async(url,options)=>{s.observed.stateCalls.push({url,options});
      await new Promise(setImmediate);return {json:async()=>({cancelled:true,mainCancelled:true})};},
    applySuccessfulStreamCancel:(expected,options)=>{s.context.streamCancelRequested=true;
      s.context.streamRenderSuppressed=true;options.controller.abort();
      s.context.clearActiveRunIdentityIfMatch(expected);return true;}
  });
  loadFunctions(s.context,'requestServerCancel');
  s.context.requestServerCancelWithTimeout=(sid,token)=>s.context.requestServerCancel(sid,token);
  loadFunctions(s.context,'cancelActiveStream');
  assert.deepEqual(await Promise.all([s.context.cancelActiveStream(),s.context.cancelActiveStream()]),[true,true]);
  assert.equal(s.observed.stateCalls.length,1);
  const cancel=s.observed.stateCalls[0];
  assert.equal(cancel.url,'/api/chat/cancel');assert.equal(cancel.options.method,'POST');
  assert.deepEqual(JSON.parse(cancel.options.body),timeoutRun);
  assert.equal(s.context.activeRunIdentitySnapshot(),null);
  assert.equal(s.context.streamRenderSuppressed,true);
  assert.equal(s.observed.acks,0);
});

test('submissions distinguish inherited RAG from an explicit lane request',()=>{
  const useRag = {checked:true,dataset:{}};
  const context = vm.createContext({dom:{useRag},modelSelectionPayload:()=>({})});
  loadFunctions(context,'snapshotChatSubmission');
  const wire = () => JSON.parse(JSON.stringify(context.snapshotChatSubmission('synthetic question')));

  assert.equal(Object.hasOwn(wire(),'useRag'),false,'checked defaults must leave the decision to the server');
  useRag.dataset.ragExplicit = 'true';
  assert.equal(wire().useRag,true,'an explicit ON requires the RAG lane');
  useRag.checked = false;
  assert.equal(wire().useRag,false,'an unchecked control disables RAG');
});

test('a restored conversation does not inherit a different conversation’s explicit RAG choice',()=>{
  const useRag = {checked:true,dataset:{ragExplicit:'true'}};
  const context = vm.createContext({
    dom:{useRag}, modelSelectionPayload:()=>({}), localControlOverrideActive:false,
    restoredSessionModel:()=>null, restoredSelectionMode:()=>null,
    restoredSessionSetting:(settings,key)=>settings[key],
    restoredSessionBoolean:value=>value ?? null, syncControlStatus(){}, markControlHydrationReady(){}
  });
  loadFunctions(context,'applyRestoredSessionSettings','snapshotChatSubmission');
  context.applyRestoredSessionSettings({settings:{useRag:true}},{source:'session-list'});
  const request = JSON.parse(JSON.stringify(context.snapshotChatSubmission('synthetic question')));
  assert.equal(Object.hasOwn(request,'useRag'),false);
});

test('a legacy conversation inherits the owner RAG default when its stored setting is absent',()=>{
  for (const ownerDefault of [true, false]) {
    const useRag = {checked:!ownerDefault,defaultChecked:ownerDefault,dataset:{ragExplicit:'true'}};
    const context = vm.createContext({
      dom:{useRag}, modelSelectionPayload:()=>({}), localControlOverrideActive:false,
      restoredSessionModel:()=>null, restoredSelectionMode:()=>null,
      restoredSessionSetting:(settings,key)=>settings[key],
      restoredSessionBoolean:value=>value ?? null, syncControlStatus(){}, markControlHydrationReady(){}
    });
    loadFunctions(context,'applyRestoredSessionSettings','snapshotChatSubmission');
    context.applyRestoredSessionSettings({settings:{}},{source:'session-list'});
    const request = JSON.parse(JSON.stringify(context.snapshotChatSubmission('synthetic question')));
    assert.equal(useRag.checked,ownerDefault);
    assert.equal(request.useRag,ownerDefault ? undefined : false);
    assert.equal(useRag.dataset.ragExplicit,undefined);
  }
});

for (const mode of ['headers','first','body','eof','blank','ambiguous','forbidden','stop','deadlineDenied']) {
  test('receipt recovery preserves single generation on '+mode, async()=>{
    const harness=fs.readFileSync('scripts/chat_ui_stream_contract_tests.js','utf8');
    const fixtureEnd=harness.indexOf('const script = fs.readFileSync(');
    assert(fixtureEnd>=0);
    const scenario=async()=>{
      const posted=[],lookups=[],delivered=[];
      state.currentSessionId=['first','stop'].includes(__mode)?null:711;
      const cancelled=[];
      requestServerCancelWithTimeout=async(sid,token)=>{cancelled.push([sid,token]);return {outcome:'accepted'};};
      exactRunStateForCancel=async()=>({terminal:true,runStatus:'cancelled'});
      const original=state.currentSessionId;
      const wire=__mode==='blank'
        ?'event: session\ndata: {"type":"session","sessionId":711,"data":"synthetic-run"}\n\nevent: final\ndata: {"type":"final","sessionId":711,"data":""}\n\n':'';
      const header=(options,name)=>Object.entries(options.headers||{}).find(([k])=>k.toLowerCase()===name)?.[1];
      window.fetch=async(url,options)=>{
        if(String(url)!=='/api/chat/stream')throw new Error('unexpected transport');
        posted.push(header(options,'idempotency-key'));
        if(__mode==='stop'){await cancelActiveStream();throw new TypeError('dropped');}
        if(__mode==='deadlineDenied')throw Object.assign(new Error('timeout'),{name:'StreamClientDeadlineError'});
        if(['headers','first','ambiguous'].includes(__mode))throw new TypeError('dropped');
        let sent=false;
        const forbidden=__mode==='forbidden';
        return {ok:!forbidden,status:forbidden?403:200,headers:{get:k=>k.toLowerCase()==='content-type'?'text/event-stream':null},
          body:__mode==='body'?null:{getReader:()=>({read:async()=>sent||!wire?{done:true}
            :(sent=true,{done:false,value:new TextEncoder().encode(wire)}),cancel:async()=>{},releaseLock(){}})}};
      };
      apiCall=async(url,options)=>{
        if(!url.startsWith('/api/chat/state'))throw new Error('unexpected lookup');
        lookups.push({key:header(options,'idempotency-key'),run:header(options,'x-chat-run-token'),url});
        if(__mode==='deadlineDenied')throw Object.assign(new Error('rate limited'),{status:429});
        if(__mode==='stop')return {ok:true,json:async()=>({sessionId:711,runToken:'synthetic-run',
          currentRun:true,persisted:false,attachable:true,runStatus:'running'})};
        return {ok:true,json:async()=>__mode==='ambiguous'?{currentRun:false}
          :{sessionId:711,runToken:'synthetic-run',currentRun:true,persisted:true,
            userMessageId:51,assistantMessageId:52,lastAssistant:'persisted body'}};
      };
      refreshSessionList=async()=>{};
      acknowledgeExactRun=async()=>true;
      confirmPersistedDelivery=async(run,receipt)=>{
        delivered.push([run.sessionId,run.runToken,receipt.assistantMessageId]);
        lastAcknowledgedTerminalRun=run;
        return true;
      };
      await sendMessageUnlocked('synthetic recovery turn');
      if(__mode==='deadlineDenied')await reviewUnconfirmedSubmission(currentUnconfirmedFence()?.id);
      return {posted,lookups,delivered,original,cancelled,blocked:currentUnconfirmedFence()?.blocked};
    };
    const result=await vm.runInNewContext(harness.slice(0,fixtureEnd)+
      'context.document.addEventListener=()=>{}; context.__mode=mode; vm.runInContext(productSource,context); '+
      'vm.runInContext("("+scenario+")()",context)',
      {require,console,process,Buffer,TextEncoder,TextDecoder,URL,URLSearchParams,AbortController,
       setTimeout,clearTimeout,setInterval,clearInterval,productSource:source,scenario:String(scenario),mode,
       __dirname:require('node:path').resolve('scripts')},{timeout:10000});
    assert.equal(result.posted.length,1);
    assert.ok(result.posted[0]);
    assert.equal(result.lookups.length,mode==='forbidden'?0:1);
    if(mode==='blank')assert.equal(result.lookups[0].run,'synthetic-run');
    else if(mode!=='forbidden')assert.equal(result.lookups[0].key,result.posted[0]);
    assert.deepEqual(JSON.parse(JSON.stringify(result.delivered)),
      ['ambiguous','forbidden','stop','deadlineDenied'].includes(mode)?[]:[[711,'synthetic-run',52]]);
    if(mode==='stop')assert.deepEqual(JSON.parse(JSON.stringify(result.cancelled)),[[711,'synthetic-run']]);
    if(mode==='deadlineDenied')assert.equal(result.blocked,true);
  });
}

test('submission retains its settings and context while previous cancellation is pending',async(t)=>{
  const harness=fs.readFileSync('scripts/chat_ui_stream_contract_tests.js','utf8');
  const fixtureEnd=harness.indexOf('const script = fs.readFileSync(');
  assert(fixtureEnd>=0,'repository DOM fixture boundary missing');
  const completedModes=[];
  for(const mode of ['strict','preferred','auto']) {
    const scenario=`
      for(const id of ['modelSelectionMode','executionModeSelect',
        'attachmentGraphConsent','contextPreparationRequested','contextUsageText',
        'memoryCompressionText','contextPercent','contextEvidenceText']) elements.set(id,fakeElement(id));
      const gauge=fakeElement('contextGauge'); gauge.style.setProperty=()=>{};
      elements.set('contextGauge',gauge);
      context.document.addEventListener=()=>{};
      vm.runInContext(productSource,context,{filename:'chat.js'});
      context.__submittedMode=${JSON.stringify(mode)};
      return vm.runInContext(
        "(async()=>{let releaseCancel; const pending=new Promise(resolve=>releaseCancel=resolve); "+
        "waitForPendingStreamCancel=()=>pending; let sent; streamChat=async payload=>{sent=JSON.parse(JSON.stringify(payload));}; "+
        "state.currentSessionId=712; pendingAttachments.push({id:41}); "+
        "dom.modelSelect.value='synthetic-model-A'; dom.modelSelectionMode.value=__submittedMode; "+
        "dom.executionMode.value='AUTO'; dom.useRag.checked=false; "+
        "$('attachmentGraphConsent').checked=true; "+
        "$('contextPreparationRequested').checked=true; "+
        "const sending=sendMessageUnlocked('synthetic submitted question'); "+
        "dom.modelSelect.value='synthetic-model-B'; dom.modelSelectionMode.value='preferred'; "+
        "dom.executionMode.value='STRIKE'; dom.useRag.checked=true; "+
        "$('attachmentGraphConsent').checked=false; "+
        "$('contextPreparationRequested').checked=false; state.currentSessionId=713; "+
        "pendingAttachments[0].id=42; releaseCancel(); await sending; return sent;})()",context);
    `;
    const sent=await vm.runInNewContext(harness.slice(0,fixtureEnd)+
      '\n(async()=>{'+scenario+'})()',
      {require,console,process,Buffer,TextEncoder,TextDecoder,URL,URLSearchParams,AbortController,
        setTimeout,clearTimeout,setInterval,clearInterval,productSource:source,
        __dirname:require('node:path').resolve('scripts')},
      {filename:'submit-settings-snapshot-regression.cjs',timeout:10000});
    assert.deepEqual(JSON.parse(JSON.stringify(sent)),{
      message:'synthetic submitted question',question:'synthetic submitted question',
      model:mode==='auto'?'llmrouter.auto':'synthetic-model-A',
      modelSelectionMode:mode,
      strictModelSelection:mode==='strict',useRag:false,understandingEnabled:false,executionMode:'AUTO',
      sessionId:712,attachmentIds:[41],attachmentGraphConsent:true,contextPreparationRequested:true
    },`submitted ${mode} settings changed during cancellation`);
    assert.equal(sent.modelSelectionMode,mode,`submitted ${mode} must retain its explicit selection mode`);
    assert.equal(sent.strictModelSelection,mode==='strict',`submitted ${mode} strict flag must match its mode`);
    assert.equal(sent.model,mode==='auto'?'llmrouter.auto':'synthetic-model-A',`submitted ${mode} model route must match its mode`);
    completedModes.push(mode);
    t.diagnostic(`B5 submission assertions completed: ${mode}`);
  }
  assert.deepEqual(completedModes,['strict','preferred','auto'],'all three submission modes must complete their original payload assertions');
});

test('WP6 user cancellation after SSE start blocks a late answer without ACK',async()=>{
  const s=setup({controlledReads:true,deadline:30000,
    run:{sessionId:715,runToken:'synthetic-run-715'}});
  const rejected=assert.rejects(s.send(),{name:'AbortError'});
  await new Promise(setImmediate);
  s.observed.clock=6000;s.observed.tick();
  assert.equal(s.observed.cancelRequests,0);
  s.context.streamCancelRequested=true;
  s.context.streamController.abort();
  s.observed.pendingReads.shift()({done:false,
    value:new TextEncoder().encode(event('token',{data:'late answer'}))});
  await rejected;
  assert.equal(s.observed.rendered.length,0);
  assert.equal(s.observed.acks,0);
  assert.equal(s.observed.heartbeatCleared,1);
});

test('WP-U final provenance belongs to its answer and never borrows global evidence',()=>{
  // Reuse the existing DOM fixture, but execute the complete product renderer.
  // The transport setup above stubs final rendering and cannot prove this contract.
  const harness=fs.readFileSync('scripts/chat_ui_stream_contract_tests.js','utf8');
  const sourceStart=harness.indexOf('const script = fs.readFileSync(');
  const sourceEnd=harness.indexOf('\n',sourceStart);
  assert(sourceStart>=0 && sourceEnd>sourceStart,'repository DOM fixture boundary missing');
  const scenario=`
    const wrapperA=fakeElement('synthetic-message-A');
    const assistantA=fakeElement('synthetic-answer-A');
    wrapperA.appendChild(assistantA);
    elements.get('chatWindow').appendChild(wrapperA);
    context.__provenanceA=assistantA;
    vm.runInContext("state.currentSessionId=711; rememberActiveRunIdentity(711,'synthetic-run-A'); " +
      "state.latestEvidenceRailItems=[{marker:'W9',title:'POISON_GLOBAL_SOURCE',source:'https://poison.example.test/'}]; " +
      "renderChatEvent({type:'final',sessionId:711,traceTurnId:891701," +
      "data:'Synthetic answer A [W1]',evidence:[{marker:'W1',title:'OWN_SOURCE_A',source:'https://a.example.test/'}]}," +
      "globalThis.__provenanceA,'final',activeRunIdentitySnapshot())",context);
    assert(assistantA.dataset.ariaText.includes('Synthetic answer A'),'final answer body missing');
    const panelA=wrapperA.querySelector('[data-answer-provenance]');
    assert(panelA,'WP_U0_MISSING: accepted final with its own evidence has no answer provenance');
    assert(nodeText(panelA).includes('OWN_SOURCE_A'),'answer A own source missing');
    assert(!nodeText(panelA).includes('POISON_GLOBAL_SOURCE'),'answer A borrowed global evidence');
    assert(context.window.ChatEvidenceGraph.view(assistantA).status==='ready','own evidence was not accepted');
    const appendixOnly=fakeElement('synthetic-appendix-only');
    appendixOnly.dataset.sessionId='711';
    appendixOnly.dataset.turnId='891704';
    elements.get('chatWindow').appendChild(appendixOnly);
    const sources=[{marker:'W1',title:'SEARCH_CANDIDATE',source:'https://a.example.test/'},
      {marker:'W2',title:'BODY_SOURCE',source:'https://b.example.test/'}];
    const mixed=fakeElement('synthetic-body-and-appendix');
    mixed.dataset.sessionId='711';
    mixed.dataset.turnId='891705';
    elements.get('chatWindow').appendChild(mixed);
    const appendix='\\n\\n---\\n### Sources\\n- [W1] Search candidate\\n';
    const candidate=context.window.ChatEvidenceGraph.restore(appendixOnly,{
      sessionId:711,turnId:891704,answerText:'An uncited answer'+appendix,evidence:sources});
    assert(candidate.sources.find(source=>source.marker==='W1').cited===false,
      'a source appendix entry alone is only a search candidate');
    const cited=context.window.ChatEvidenceGraph.restore(mixed,{
      sessionId:711,turnId:891705,answerText:'A supported answer. [W2] A separate statement.'+appendix,evidence:sources});
    const mention=cited.sources.find(source=>source.marker==='W2');
    assert(mention.cited===true,'body citation preserved');
    assert(mention.use==='BODY_MARKER','marker occurrence must be distinguished from evidence verification');
    assert(mention.verifiedSupport===null,'marker alone cannot verify that a source supports an answer');
    assert(mention.citationLocations[0]==='A supported answer.','keep the sentence attached to the cited marker');
    assert(!mention.citationLocations.some(line=>line.includes('separate statement')),'exclude neighboring claims');
    assert(!nodeText(panelA).includes('검증된 근거'),'a citation marker alone must not be advertised as verified');
    const listedOnly=cited.sources.find(source=>source.marker==='W1');
    assert(listedOnly.cited===false && listedOnly.use==='UNKNOWN','appendix marker excluded');
    assert(listedOnly.citationLocations.length===0,'appendix did not create a citation location');
    vm.runInContext('clearActiveRunIdentity()',context);
    assert(context.window.ChatEvidenceGraph.view(assistantA).status==='ready','ACK cleanup erased final evidence');
    const wrapperB=fakeElement('synthetic-message-B');
    const assistantB=fakeElement('synthetic-answer-B');
    wrapperB.appendChild(assistantB);
    elements.get('chatWindow').appendChild(wrapperB);
    context.__provenanceB=assistantB;
    vm.runInContext("rememberActiveRunIdentity(711,'synthetic-run-B'); " +
      "renderChatEvent({type:'final',sessionId:711,traceTurnId:891702," +
      "data:'POISON_GLOBAL_SOURCE at poison.example.test is only answer text',evidence:[]}," +
      "globalThis.__provenanceB,'final',activeRunIdentitySnapshot())",context);
    assert(assistantB.dataset.ariaText.includes('only answer text'),'answer B body missing');
    const panelB=wrapperB.querySelector('[data-answer-provenance]');
    assert(panelB,'answer B empty provenance state missing');
    assert(context.window.ChatEvidenceGraph.view(assistantB).status==='ready','explicitly empty evidence was lost');
    assert(!nodeText(panelB).includes('POISON_GLOBAL_SOURCE'),'answer text was promoted to evidence');
    assert(!nodeText(panelB).includes('OWN_SOURCE_A'),'answer B borrowed answer A evidence');
    assert(nodeText(panelA).includes('OWN_SOURCE_A'),'answer B replaced answer A snapshot');
    assert(!nodeText(panelA).includes('synthetic-run-A'),'raw run identity leaked to provenance DOM');
    const missingEvidence=fakeElement('synthetic-answer-without-evidence');
    elements.get('chatWindow').appendChild(missingEvidence);
    context.__missingEvidence=missingEvidence;
    vm.runInContext("rememberActiveRunIdentity(711,'synthetic-run-missing'); " +
      "renderChatEvent({type:'final',sessionId:711,traceTurnId:891706,data:'Answer without an evidence receipt'}," +
      "globalThis.__missingEvidence,'final',activeRunIdentitySnapshot())",context);
    assert(context.window.ChatEvidenceGraph.view(missingEvidence).status==='unavailable','missing evidence looked like zero sources');
    const wrapperC=fakeElement('synthetic-message-C');
    const assistantC=fakeElement('synthetic-answer-C');
    wrapperC.appendChild(assistantC);
    elements.get('chatWindow').appendChild(wrapperC);
    context.__provenanceC=assistantC;
    vm.runInContext("rememberActiveRunIdentity(711,'synthetic-run-C'); state.responseTraceId=891703; "+
      "renderChatEvent({type:'final',sessionId:711,data:'Answer without terminal trace',evidence:[]},"+
      "globalThis.__provenanceC,'final',activeRunIdentitySnapshot())",context);
    assert(assistantC.dataset.ariaText.includes('without terminal trace'),'missing trace suppressed answer');
    assert(context.window.ChatEvidenceGraph.view(assistantC).status==='unavailable','global trace was borrowed');
    vm.runInContext("markAssistantStreamStopped(globalThis.__provenanceB); "+
      "renderChatEvent({type:'final',sessionId:711,traceTurnId:891702,data:'Late cancelled answer',evidence:[]},"+
      "globalThis.__provenanceB,'final',activeRunIdentitySnapshot())",context);
    assert(context.window.ChatEvidenceGraph.view(assistantB).status==='unavailable','stop did not revoke evidence');
    assert(!assistantB.dataset.ariaText.includes('Late cancelled answer'),'late final bypassed stop latch');
  `;
  vm.runInNewContext(harness.slice(0,sourceEnd)+
    '\ncontext.document.addEventListener=()=>{};\ncontext.window.document=context.document;\n'+
    'vm.runInContext(fs.readFileSync("main/resources/static/js/chat-evidence-graph.js","utf8"),context);\n'+
    'vm.runInContext(script,context,{filename:"chat.js"});\n'+scenario,
    {require,console,process,Buffer,TextEncoder,TextDecoder,URL,URLSearchParams,AbortController,
      setTimeout,clearTimeout,setInterval,clearInterval,__dirname:require('node:path').resolve('scripts')},
    {filename:'answer-provenance-regression.cjs',timeout:10000});
});


test('terminal observation never promotes requested model and retains legacy modes',()=>{
  const harness=fs.readFileSync('scripts/chat_ui_stream_contract_tests.js','utf8');
  const fixtureEnd=harness.indexOf('const script = fs.readFileSync(');
  assert(fixtureEnd>=0,'repository DOM fixture boundary missing');
  const cases=[
    {name:'missing',payload:{modelUsed:'synthetic-requested',observedModel:null,
      observedReason:'response_model_missing'},rail:'선택 synthetic-requested · 응답 모델 미관측',mode:'chat'},
    {name:'actual-alias',payload:{modelUsed:'synthetic-requested',observedModel:'actual/alias:v2'},
      rail:'응답 actual/alias:v2',mode:'chat'},
    {name:'snake-alias',payload:{modelUsed:'synthetic-requested',observed_model:'actual/snake:v2'},
      rail:'응답 actual/snake:v2',mode:'chat'},
    {name:'legacy',payload:{modelUsed:'synthetic-legacy'},rail:'응답 synthetic-legacy',mode:'chat'},
    {name:'missing-history',payload:{modelUsed:'history:fallback:recent',observedModel:null,
      observedReason:'response_model_missing'},rail:'선택 synthetic-requested · 응답 모델 미관측',mode:'HISTORY_RECENT'},
    {name:'legacy-history',payload:{modelUsed:'history:fallback:recent'},
      rail:'응답 recent history',mode:'HISTORY_RECENT'}
  ];
  for(const fixture of cases){
    const program=`
      context.document.addEventListener=()=>{};
      vm.runInContext(productSource,context,{filename:'chat.js'});
      const wrapper=fakeElement('synthetic-observation-wrapper');
      const assistant=fakeElement('synthetic-observation-answer');
      wrapper.appendChild(assistant);
      context.__observationAssistant=assistant;
      context.__observationPayload={type:'final',data:'synthetic answer body',ragUsed:false,
        ...fixture.payload};
      context.__observedModes=[];
      vm.runInContext("state.currentSessionId=null; state.responseModelUsed='synthetic-header-fallback'; "+
        "dom.modelSelect.value='synthetic-requested'; "+
        "const originalPersistMode=persistAnswerModeBadge; "+
        "persistAnswerModeBadge=(sid,mode)=>{globalThis.__observedModes.push(mode); return originalPersistMode(sid,mode);}; "+
        "renderChatEvent(globalThis.__observationPayload,globalThis.__observationAssistant,'final')",context);
      const rail=elements.get('modelStatus').textContent;
      if(fixture.rail)assert(rail===fixture.rail,fixture.name+': '+rail);
      assert(context.__observedModes.at(-1)===fixture.mode,fixture.name+': answer mode changed');
      assert(elements.get('modelSelect').value==='synthetic-requested','selected model changed');
      assert(assistant.dataset.ariaText==='synthetic answer body','answer body changed');
    `;
    vm.runInNewContext(harness.slice(0,fixtureEnd)+program,
      {require,console,process,Buffer,TextEncoder,TextDecoder,URL,URLSearchParams,AbortController,
        setTimeout,clearTimeout,setInterval,clearInterval,productSource:source,fixture,
        __dirname:require('node:path').resolve('scripts')},
      {filename:'terminal-observation-regression.cjs',timeout:10000});
  }
});
