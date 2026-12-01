const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const core=require('../../../main/resources/static/js/chat-settings-bridge.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const prior=fs.readFileSync(path.join(__dirname,'chat-composer-bridge-state.test.cjs'),'utf8');
const boundary=prior.indexOf("\nfor(const order of ['preferences-first'");assert.ok(boundary>0);
const {setup,rows,prefs,choose,noAutoSave}=Function('require','__dirname',prior.slice(0,boundary)+';return {setup,rows,prefs,choose,noAutoSave};')(require,__dirname);
const source=fs.readFileSync('main/resources/static/js/chat.js','utf8');
const declBoundary=/\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;
function fn(name){const start=source.indexOf('function '+name+'('),asyncStart=source.lastIndexOf('async ',start);assert.ok(start>=0,name);const from=asyncStart===start-6?asyncStart:start,rest=source.slice(from),end=declBoundary.exec(rest.slice(1));return end?rest.slice(0,end.index+1):rest;}
function capture(h,type){
  const event={type,key:'Enter',shiftKey:false,target:{closest:selector=>selector==='textarea'?h.input:selector==='#sendBtn'?h.extra.sendBtn:null},defaultPrevented:false,stopped:false,
    preventDefault(){this.defaultPrevented=true;},stopImmediatePropagation(){this.stopped=true;}};
  // Real bridge document capture listeners run before main target/form handlers.
  h.p.document.dispatchEvent(event);return event;
}
function assertOpen(h,label){assert.equal(h.extra.sendBtn.disabled,false,label+' visible button');for(const type of ['click','keydown'])assert.equal(capture(h,type).defaultPrevented,false,label+' '+type+' capture must permit normal submission');}
for(const phase of ['preferences-pending','preferences-success','preferences-failure'])test('existing valid conversation unlocks real capture gate after catalog-first: '+phase,async()=>{
  const h=setup();await h.p.respond(0,rows);
  if(phase==='preferences-success')await prefs(h);else if(phase==='preferences-failure'){h.reads[0].fail();await tick();}
  assert.equal(h.main.chatModelCatalogReady,true);assert.equal(h.p.select.value,'fixture:c');assertOpen(h,phase);
  assert.equal(h.extra.modelSelectionMode.value,'strict');noAutoSave(h);
});
test('existing valid conversation remains usable after preference503 then catalog failure/recovery',async()=>{
  const h=setup();await prefs(h);await h.p.respond(0,rows);assertOpen(h,'initial');
  h.storage();h.reads[1].fail();await tick();assertOpen(h,'preferences503');
  h.p.refresh.click();h.p.calls[1].reject(new Error('synthetic catalog failure'));await tick();
  assert.equal(h.extra.sendBtn.disabled,true);assert.equal(capture(h,'keydown').defaultPrevented,true);
  h.p.refresh.click();await h.p.respond(2,rows);assertOpen(h,'catalog recovered');
  choose(h,'fixture:b');assertOpen(h,'explicit replacement');assert.equal(h.p.select.value,'fixture:b');noAutoSave(h);
});
function bindSend(h){
  const c=h.main,Element=h.p.select.constructor,streams=[],messages=[],failures=[];
  Object.assign(c,{dom:{...c.dom,modelSelect:h.p.select,modelSelectionMode:h.extra.modelSelectionMode,useRag:h.extra.useRagToggle,searchModeSelect:h.extra.searchModeSelect,executionMode:h.extra.executionModeSelect},
    state:{currentSessionId:991},pendingAttachments:[],MAX_PENDING_ATTACHMENTS:4,sendMessageInFlight:false,restoredRunResumeInFlight:false,
    assistantMessageSequence:0,activeStreamAssistant:null,streamCancelRequested:false,streamRenderSuppressed:false,latestStreamQueryRewriteHeartbeat:null,currentTurnHealthOverlay:null,
    sessionIdFromPayload:({sessionId})=>sessionId,currentControlSettings:()=>({googleSearchRescueEnabled:false}),$:()=>null,waitForPendingStreamCancel:async()=>{},
    appendMessage(role,text){const node=new Element('article');node.dataset={};node.textContent=text;messages.push({role,text,node});return node;},
    streamChat(payload){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});streams.push({payload,resolve,reject});return promise;},
    isImagineCommand:()=>false,selectPrimaryDiagnostic:()=>null,searchModeRailValue:value=>value,isAssistantStreamStopped:()=>false,
    renderChatFailureNotice:(_assistant,meta)=>failures.push(meta),activeRunIdentitySnapshot:()=>null,
    chatFailureError:meta=>Object.assign(new Error('synthetic typed failure'),{chatFailure:meta}),safeDebugCockpitDetail:value=>value});
  for(const name of ['clearSelectionEntropyTrace','clearDirectLiteralDiagnosticsSuppression','clearActiveRunIdentity','beginChatTransitionDebugTurn','suppressAnswerOnlyDiagnostics','invalidatePendingSessionSelectionForTranscriptOwnership','syncSessionSelectionCapability','renderPrimaryDiagnostic','applyChatFailureState','renderMessageFailedDiagnostic'])c[name]=()=>{};
  for(const name of ['clearBlankComposerDraft','sendMessage','modelSelectionPayload','sendMessageUnlocked'])vm.runInContext(fn(name),c);
  return {c,streams,messages,failures,submit(){const event=capture(h,'click');return event.defaultPrevented?Promise.resolve():c.sendMessage();}};
}
for(const outcome of ['completed','failed'])test('actual send lifecycle preserves busy duplicate guard and input resume: '+outcome,async()=>{
  const h=setup('synthetic original draft');await prefs(h);await h.p.respond(0,rows);assertOpen(h,'admitted');
  const b=bindSend(h),first=b.submit();await tick();assert.equal(b.streams.length,1);assert.equal(h.input.disabled,true);assert.equal(h.extra.sendBtn.disabled,true);
  h.input.value='synthetic duplicate attempt';const duplicate=b.c.sendMessage();await tick();assert.equal(b.streams.length,1,'real in-flight send guard blocks duplicate submission');
  h.p.refresh.click();assert.equal(h.extra.sendBtn.disabled,true);await h.p.respond(1,rows);assert.equal(h.extra.sendBtn.disabled,true,'recovered valid catalog cannot enable busy composer');
  if(outcome==='completed')b.streams[0].resolve();else b.streams[0].reject(Object.assign(new Error('synthetic unavailable'),{chatFailure:{failureKind:'backend_unavailable',serverCode:'backend_unavailable'}}));
  await first;await duplicate;assert.equal(h.input.disabled,false);assert.equal(b.c.sendMessageInFlight,false);
  if(outcome==='completed'){assert.equal(h.input.value,'');assert.equal(h.extra.sendBtn.disabled,true);h.type('synthetic next draft');}
  else{assert.equal(h.input.value,'synthetic original draft');assert.equal(b.failures.length,1);}
  assertOpen(h,'post-'+outcome);assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,'strict');
  const next=b.submit();await tick();assert.equal(b.streams.length,2,'normal next submission remains possible');b.streams[1].resolve();await next;noAutoSave(h);
});
