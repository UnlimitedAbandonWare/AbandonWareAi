const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const core=require('../../../main/resources/static/js/chat-settings-bridge.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const hydration=fs.readFileSync(path.join(__dirname,'chat-model-default-hydration.test.cjs'),'utf8');
const boundary=hydration.indexOf("for(const order of ['preferences-first'");assert.ok(boundary>0);
const {fixture,prefs,choose,noAutoSave}=Function('require','__dirname',hydration.slice(0,boundary)+';return {fixture,prefs,choose,noAutoSave};')(require,__dirname);
const rows=['a','b','c'].map(id=>({id:'fixture:'+id,modelId:'fixture:'+id,provider:'Fixture',selectable:true,status:'configured'}));
function setup(draft='synthetic retry draft'){
  const h=fixture({install:false,userCache:true}),Element=h.p.select.constructor;
  h.store.setItem('chat.currentSessionId','991');
  h.input=new Element('textarea');h.input.value=draft;h.input.disabled=false;h.extra.messageInput=h.input;
  const events=new Map();h.f.win.addEventListener=(name,handler)=>events.set(name,handler);
  const source=fs.readFileSync('main/resources/static/js/chat.js','utf8');
  const context=vm.createContext({document:h.p.document,dom:{messageInput:h.input,sendBtn:h.extra.sendBtn},
    chatModelCatalogReady:false,pendingStopBeforeToken:null,chatAccessState:'ready',syncChatAccessNotice(){},
    setCoreStatus(){},updateOrchestrationSignalBar(){},setStatusRailValue(){}});
  for(const name of ['syncSendButtonState','hasComposerDraftRailToRefresh','markComposerDraftReady','clearEmptyComposerDraftRail','syncComposerDraftState','setComposerBusy']){
    const start=source.indexOf('function '+name+'('),end=source.indexOf('\nfunction ',start+1);assert.ok(start>=0&&end>start,name);
    vm.runInContext(source.slice(start,end),context);
  }
  const start=source.indexOf('document.addEventListener("chat:model-catalog",'),end=source.indexOf('\n});',start);assert.ok(start>=0&&end>start);
  vm.runInContext(source.slice(start,end+4),context);
  const inputListener='dom.messageInput?.addEventListener("input", syncComposerDraftState);';assert.ok(source.includes(inputListener));vm.runInContext(inputListener,context);
  context.syncSendButtonState();h.install();h.main=context;
  h.storage=()=>events.get('storage')?.({key:core.CACHE_KEY});
  h.type=value=>{h.input.value=value;h.input.dispatchEvent({type:'input'});};
  h.busy=value=>{h.input.disabled=value;context.setComposerBusy(value);};return h;
}
async function loaded(h){await h.p.respond(0,rows);await prefs(h);}
for(const order of ['preferences-first','catalog-first'])test('blank composer stays disabled after bridge hydration: '+order,async()=>{
  const h=setup(' \n ');
  if(order==='preferences-first'){await prefs(h);await h.p.respond(0,rows);}else await loaded(h);
  assert.equal(h.main.chatModelCatalogReady,true);assert.equal(h.p.select.value,'fixture:c');
  assert.equal(h.extra.sendBtn.disabled,true,'ready model does not constitute a nonblank draft');
  h.type('synthetic next turn');assert.equal(h.extra.sendBtn.disabled,false,'normal typing must unlock valid model');
  h.type(' ');assert.equal(h.extra.sendBtn.disabled,true);noAutoSave(h);
});
test('actual composer busy state survives a reachable explicit model choice and unlocks when finished',async()=>{
  const h=setup();await loaded(h);h.busy(true);assert.equal(h.extra.sendBtn.disabled,true);
  choose(h,'fixture:b');
  assert.equal(h.input.disabled,true);assert.equal(h.p.select.value,'fixture:b');
  assert.equal(h.extra.sendBtn.disabled,true,'model choice must not enable Send while the response owns composer');
  h.busy(false);assert.equal(h.extra.sendBtn.disabled,false,'completion/error release permits retained draft with selected model');noAutoSave(h);
});
for(const outcome of ['success','failure'])test('storage preference '+outcome+' cannot override busy composer',async()=>{
  const h=setup();await loaded(h);h.busy(true);h.storage();assert.equal(h.reads.length,2);
  if(outcome==='success')await h.reads[1].complete();else h.reads[1].fail();await tick();
  assert.equal(h.extra.sendBtn.disabled,true,'background defaults refresh must preserve response busy state');
  assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,'strict');
  h.busy(false);assert.equal(h.extra.sendBtn.disabled,false,'response release after prefs result must not permanently block valid current model');noAutoSave(h);
});
test('explicit available model choice cannot enable a blank composer; typing recovers',async()=>{
  const h=setup();await loaded(h);h.type('');assert.equal(h.extra.sendBtn.disabled,true);
  choose(h,'fixture:b');assert.equal(h.extra.sendBtn.disabled,true,'explicit model availability still requires draft');
  h.type('synthetic retry');assert.equal(h.extra.sendBtn.disabled,false);assert.equal(h.p.select.value,'fixture:b');noAutoSave(h);
});
test('catalog failure and recovery still permit the same valid draft and explicit replacement',async()=>{
  const h=setup();await loaded(h);h.p.refresh.click();h.p.calls[1].reject(new Error('synthetic catalog failure'));await tick();
  assert.equal(h.extra.sendBtn.disabled,true);assert.equal(h.p.select.value,'fixture:c');
  h.p.refresh.click();await h.p.respond(2,rows);assert.equal(h.extra.sendBtn.disabled,false);
  choose(h,'fixture:b');assert.equal(h.extra.sendBtn.disabled,false);assert.equal(h.p.select.value,'fixture:b');noAutoSave(h);
});
test('preference service failure permits explicit valid model with draft',async()=>{
  const h=setup();await h.p.respond(0,rows);h.reads[0].fail();await tick();
  choose(h,'fixture:b');assert.equal(h.extra.sendBtn.disabled,false);assert.equal(h.p.select.value,'fixture:b');noAutoSave(h);
});
