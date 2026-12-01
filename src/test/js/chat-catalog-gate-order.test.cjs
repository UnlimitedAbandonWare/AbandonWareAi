const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const core=require('../../../main/resources/static/js/chat-settings-bridge.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const hydration=fs.readFileSync(path.join(__dirname,'chat-model-default-hydration.test.cjs'),'utf8');
const boundary=hydration.indexOf("for(const order of ['preferences-first'");assert.ok(boundary>0,'model hydration fixture boundary');
const {fixture,prefs,choose,noAutoSave}=Function('require','__dirname',hydration.slice(0,boundary)+';return {fixture,prefs,choose,noAutoSave};')(require,__dirname);
const rows=[{id:'fixture:a',modelId:'fixture:a',provider:'Fixture',selectable:true,status:'configured'},
  {id:'fixture:b',modelId:'fixture:b',provider:'Fixture',selectable:true,status:'configured'},
  {id:'fixture:c',modelId:'fixture:c',provider:'Fixture',selectable:true,status:'configured'}];

function mainGate(h){
  const source=fs.readFileSync('main/resources/static/js/chat.js','utf8');
  const fn=source.indexOf('function syncSendButtonState('),next=source.indexOf('\nfunction ',fn+1);assert.ok(fn>=0&&next>fn);
  const from=source.indexOf('document.addEventListener("chat:model-catalog",'),end=source.indexOf('\n});',from);assert.ok(from>=0&&end>from);
  const input={value:'synthetic user message',disabled:false};
  const ctx=vm.createContext({document:h.p.document,dom:{sendBtn:h.extra.sendBtn,messageInput:input},chatModelCatalogReady:false,
    pendingStopBeforeToken:null,chatAccessState:'ready',syncChatAccessNotice(){}});
  vm.runInContext(source.slice(fn,next),ctx);vm.runInContext(source.slice(from,end+4),ctx);ctx.syncSendButtonState();
  h.main=ctx;
}
function existing(mode='strict'){
  const h=fixture({install:false,userCache:true});h.store.setItem('chat.currentSessionId','991');
  if(mode!=='strict'){h.extra.modelSelectionMode.value=mode;h.extra.modelSelectionMode.dispatchEvent({type:'change'});}
  const events=new Map();h.f.win.addEventListener=(name,fn)=>events.set(name,fn);
  mainGate(h);h.install();h.storage=()=>events.get('storage')?.({key:core.CACHE_KEY});return h;
}

for(const mode of ['strict','auto'])test('existing conversation retains explicit model/mode but cannot bypass unavailable catalog; mode='+mode,async()=>{
  const h=existing(mode);await h.p.respond(0,rows.map(row=>row.id==='fixture:c'?{...row,selectable:false,reason:'health_unavailable'}:row));await prefs(h);
  assert.equal(h.main.chatModelCatalogReady,false,'actual main catalog gate must reject the unavailable current model');
  assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,mode);
  assert.equal(h.extra.sendBtn.disabled,true,'preserving existing conversation must not re-enable the catalog-blocked Send');
  assert.equal(h.extra['chat-save-defaults'].disabled,true,'unavailable current model must not become a saved default');
  choose(h,'fixture:a');assert.equal(h.extra.sendBtn.disabled,false);assert.equal(h.p.select.value,'fixture:a');noAutoSave(h);
});

test('existing valid model still sends when only preference service fails',async()=>{
  const h=existing();await h.p.respond(0,rows);h.reads[0].fail();await tick();
  assert.equal(h.main.chatModelCatalogReady,true);assert.equal(h.extra.sendBtn.disabled,false,'prefs outage must not block a verified existing model');
  assert.equal(h.extra['chat-save-defaults'].disabled,true,'unverified prefs cannot be explicitly saved');
  assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,'strict');noAutoSave(h);
});

for(const phase of ['pending','failed'])test('storage-triggered preference refresh cannot reopen existing Send while catalog is '+phase,async()=>{
  const h=existing();await h.p.respond(0,rows);await prefs(h);assert.equal(h.extra.sendBtn.disabled,false);
  h.p.refresh.click();
  if(phase==='failed'){h.p.calls[1].reject(new Error('synthetic catalog failure'));await tick();}
  assert.equal(h.main.chatModelCatalogReady,false);
  assert.equal(h.extra.sendBtn.disabled,true,'main handler blocks pending/failed catalog before storage event');
  // Native storage event emitted when another tab saves personal defaults.
  h.storage();assert.equal(h.reads.length,2);await h.reads[1].complete();await tick();
  assert.equal(h.extra.sendBtn.disabled,true,'background preference read must not override the real catalog gate');
  assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,'strict');
  if(phase==='failed'){h.p.refresh.click();await h.p.respond(2,rows);}else await h.p.respond(1,rows);
  assert.equal(h.extra.sendBtn.disabled,false,'verified catalog recovery permits the same explicit model again');noAutoSave(h);
});

test('fresh hydration and later explicit model choice remain enabled with verified catalog',async()=>{
  const h=fixture({install:false});mainGate(h);h.install();await h.p.respond(0,rows);await prefs(h);
  assert.equal(h.p.select.value,'fixture:b');assert.equal(h.extra.sendBtn.disabled,false);
  choose(h,'fixture:c');assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,'strict');
  assert.equal(h.extra.sendBtn.disabled,false);noAutoSave(h);
});

for(const mode of ['strict','auto'])test('unavailable catalog arriving after prefs must not reopen actual main Send; mode='+mode,async()=>{
  const h=existing(mode);await prefs(h);
  await h.p.respond(0,rows.map(row=>row.id==='fixture:c'?{...row,selectable:false,reason:'health_unavailable'}:row));
  assert.equal(h.main.chatModelCatalogReady,false);
  assert.equal(h.extra.sendBtn.disabled,true,'bridge must not undo the main catalog rejection in preferences-first order');
  assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,mode);noAutoSave(h);
});
