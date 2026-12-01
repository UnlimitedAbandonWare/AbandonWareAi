const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const core=require('../../../main/resources/static/js/chat-settings-bridge.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const memory=()=>{const values=new Map();return{getItem:key=>values.has(key)?values.get(key):null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};};
const coreTests=fs.readFileSync(path.join(__dirname,'settings-core.test.cjs'),'utf8');
const cs=coreTests.indexOf('const factoryValues='),ce=coreTests.indexOf("test('display preference ON/OFF/unset");
assert.ok(cs>=0&&ce>cs);
const {windowFixture}=Function('memory','assert',coreTests.slice(cs,ce)+';return {windowFixture};')(memory,assert);
const pickerTests=fs.readFileSync(path.join(__dirname,'chat-model-picker.test.cjs'),'utf8');
const ps=pickerTests.indexOf('function fixture('),pe=pickerTests.indexOf('const storedApi =');assert.ok(ps>=0&&pe>ps);
let pickerHelper=pickerTests.slice(ps,pe);
const contextMarker='vm.runInNewContext(source, {document, Event, CustomEvent:Event, Map, console,';
assert.equal(pickerHelper.split(contextMarker).length,2);
pickerHelper=pickerHelper.replace(contextMarker,contextMarker+'sessionStorage,');
const rows=[
 {id:'fixture:a',modelId:'fixture:a',provider:'Fixture',selectable:true,status:'configured',defaultChoice:true},
 {id:'fixture:b',modelId:'fixture:b',provider:'Fixture',selectable:true,status:'configured'},
 {id:'fixture:c',modelId:'fixture:c',provider:'Fixture',selectable:true,status:'configured'}];

function fixture({install=true,userCache=false,savedMode='strict'}={}){
  const store=memory(),pickerSource=fs.readFileSync('main/resources/static/js/chat-model-picker.js','utf8');
  const pickerFactory=Function('source','fs','vm','assert','require','sessionStorage',pickerHelper+';return fixture;')(pickerSource,fs,vm,assert,require,store);
  const p=pickerFactory(null,{selected:userCache?'fixture:c':'fixture:a'}),f=windowFixture(false,{model:'fixture:b',modelSelectionMode:savedMode});
  const extra={},lookup=p.document.getElementById,Element=p.select.constructor;
  for(const id of ['modelSelectionMode','executionModeSelect','searchModeSelect','useRagToggle','googleSearchRescueToggle','chat-save-defaults','chat-defaults-status','sendBtn']){
    const node=new Element('select');extra[id]=node;
    for(const value of ['preferred','strict','auto','AUTO','STRIKE','SELF_ASK','OFF','FORCE_LIGHT','FORCE_DEEP']){const option=new Element('option');option.value=value;node.append(option);}
    node.value=id==='modelSelectionMode'?(userCache?'strict':'preferred'):id==='searchModeSelect'?'OFF':'AUTO';
  }
  p.document.getElementById=id=>extra[id]||lookup(id);f.win.document=p.document;f.win.sessionStorage=store;
  f.win.CustomEvent=class{constructor(type,options={}){this.type=type;Object.assign(this,options);}};
  p.select.dataset.firstSessionModel='fixture:a';
  // Match the real chat currentControlSettings/persistControlSettings cache,
  // including its existing catalog-default provenance marker.
  const chatSource=fs.readFileSync('main/resources/static/js/chat.js','utf8');
  const from=chatSource.indexOf('function currentControlSettings('),to=chatSource.indexOf('function restoreStoredControlSettings(');assert.ok(from>=0&&to>from);
  const dom={modelSelect:p.select,modelSelectionMode:extra.modelSelectionMode,executionMode:extra.executionModeSelect,searchModeSelect:extra.searchModeSelect,useRag:extra.useRagToggle,googleSearchRescue:extra.googleSearchRescueToggle};
  const ctx=vm.createContext({dom,window:{sessionStorage:store},CURRENT_SESSION_STORAGE_KEY:'chat.currentSessionId',CONTROL_SETTINGS_STORAGE_KEY:'chat.controlSettings'});
  vm.runInContext(chatSource.slice(from,to),ctx);
  for(const node of Object.values(dom))node.addEventListener('change',()=>ctx.persistControlSettings(p.select.dataset.applyingDefault==='true'?'catalog-default':'user'));
  if(userCache)ctx.persistControlSettings('user');
  const original=f.win.fetch,reads=[];
  f.win.fetch=(url,options={})=>{
    if(options.method==='PATCH')return original(url,options);
    const snapshot=original(url,options);
    return new Promise((resolve,reject)=>reads.push({complete:async()=>resolve(await snapshot),fail:()=>resolve({ok:false,status:503,redirected:false}),reject}));
  };
  if(install)core.installBridge(f.win);
  return {p,f,extra,reads,store,install:()=>core.installBridge(f.win)};
}
async function prefs(h){assert.equal(h.reads.length,1);await h.reads[0].complete();await tick();}
function choose(h,id){const button=h.p.list.querySelectorAll('.model-choice-select').find(node=>node.getAttribute('data-model-id')===id);assert.ok(button&&!button.disabled,'model choice must be user reachable');button.click();}
function noAutoSave(h){assert.equal(h.f.requests.filter(request=>request.method==='PATCH').length,0,'hydration and composer changes never auto-save defaults');}

for(const order of ['preferences-first','catalog-first'])test('stored model preference beats automatic catalog default: '+order,async()=>{
  const h=fixture();
  if(order==='preferences-first'){await prefs(h);await h.p.respond(0,rows);}else{await h.p.respond(0,rows);await prefs(h);}
  assert.equal(h.p.select.value,'fixture:b','automatic first-session default must not pin over a saved model');
  assert.equal(h.extra.modelSelectionMode.value,'strict');assert.equal(h.extra.sendBtn.disabled,false);noAutoSave(h);
});

test('catalog-default session cache before bridge installation is not a user model override',async()=>{
  const h=fixture({install:false});await h.p.respond(0,rows);
  assert.equal(JSON.parse(h.store.getItem('chat.controlSettings')).source,'catalog-default');
  h.install();await prefs(h);
  assert.equal(h.p.select.value,'fixture:b','automatic cache must not suppress stored preference hydration');
  assert.equal(h.extra.modelSelectionMode.value,'strict');noAutoSave(h);
});

test('real user mode change while preferences wait survives programmatic stored-model hydration',async()=>{
  const h=fixture();await h.p.respond(0,rows);
  h.extra.modelSelectionMode.value='auto';h.extra.modelSelectionMode.dispatchEvent({type:'change'});
  await prefs(h);
  assert.equal(h.p.select.value,'fixture:b');
  assert.equal(h.extra.modelSelectionMode.value,'auto','restoring stored model must not strictify an explicit user mode');noAutoSave(h);
});

test('real user model choice while preferences wait still overrides the saved model',async()=>{
  const h=fixture();await h.p.respond(0,rows);choose(h,'fixture:c');await prefs(h);
  assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,'strict');noAutoSave(h);
});

test('existing user cache is preserved instead of either automatic or server defaults',async()=>{
  const h=fixture({userCache:true});await h.p.respond(0,rows);await prefs(h);
  assert.equal(h.p.select.value,'fixture:c');assert.equal(h.extra.modelSelectionMode.value,'strict');noAutoSave(h);
});

test('actual preference read failure remains gated until a real explicit model choice',async()=>{
  const h=fixture();await h.p.respond(0,rows);h.reads[0].fail();await tick();
  assert.equal(h.p.select.dataset.awxSettingsStatus,'server-unavailable');assert.equal(h.extra.sendBtn.disabled,true);
  choose(h,'fixture:c');assert.equal(h.extra.sendBtn.disabled,false);assert.equal(h.p.select.value,'fixture:c');noAutoSave(h);
});

test('unavailable stored model cannot silently fall back to an automatic selectable default',async()=>{
  const h=fixture();await h.p.respond(0,rows.map(row=>row.id==='fixture:b'?{...row,selectable:false,reason:'auth_missing'}:row));await prefs(h);
  assert.equal(h.extra.sendBtn.disabled,true,'unavailable saved model requires an explicit new choice');
  assert.equal(h.p.select.dataset.awxSettingsStatus,'pending-unavailable');
  choose(h,'fixture:c');assert.equal(h.extra.sendBtn.disabled,false);assert.equal(h.p.select.value,'fixture:c');noAutoSave(h);
});

test('bridge bootstrapping never trusts a previously ready catalog while refresh is pending or failed',async()=>{
  const h=fixture({install:false});await h.p.respond(0,rows);
  h.p.refresh.click();h.install();await prefs(h);
  assert.equal(h.extra.sendBtn.disabled,true,'pending refresh must not bootstrap from stale ready metadata');
  h.p.calls[1].reject(new Error('synthetic catalog refresh failed'));await tick();
  assert.equal(h.extra.sendBtn.disabled,true,'failed refresh remains unverified for sending');
  h.p.refresh.click();await h.p.respond(2,rows);
  assert.equal(h.p.select.value,'fixture:b');assert.equal(h.extra.sendBtn.disabled,false);noAutoSave(h);
});
