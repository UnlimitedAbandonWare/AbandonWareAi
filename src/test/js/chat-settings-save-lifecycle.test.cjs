const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const core=require('../../../main/resources/static/js/chat-settings-bridge.js');
const memory=()=>{const values=new Map();return {getItem:key=>values.has(key)?values.get(key):null,setItem:(key,value)=>values.set(key,value),removeItem:key=>values.delete(key)};};

// Reuse only repository DOM helpers, without registering their full test suites.
const coreTests=fs.readFileSync(path.join(__dirname,'settings-core.test.cjs'),'utf8');
const begin=coreTests.indexOf('const factoryValues='),end=coreTests.indexOf("test('display preference ON/OFF/unset");
assert.ok(begin>=0&&end>begin,'settings fixture boundaries');
const {windowFixture,tick}=Function('memory','assert',coreTests.slice(begin,end)+';return {windowFixture,tick};')(memory,assert);

function click(save,win){if(save.disabled)return false;save.dispatchEvent(new win.Event('click'));return true;}
function deferPatches(f){
  const original=f.win.fetch,gates=[];
  f.win.fetch=(url,options={})=>{
    if(options.method!=='PATCH')return original(url,options);
    return new Promise(resolve=>gates.push({url,options,
      succeed:async()=>resolve(await original(url,options)),
      fail:(status=503)=>resolve({ok:false,status,redirected:false})}));
  };
  return gates;
}
async function bootDefaults(){
  const f=windowFixture(false,{modelSelectionMode:'strict'}),gates=deferPatches(f);
  core.installBridge(f.win);f.emit('chat:model-catalog',{ready:true,hydrated:true});await tick();
  return {f,gates,save:f.controls['chat-save-defaults']};
}

test('defaults Save repeated click cannot turn a successful save into conflict failure',async()=>{
  const {f,gates,save}=await bootDefaults();
  assert.equal(save.disabled,false,'explicit Save must initially be reachable');
  assert.equal(click(save,f.win),true);
  const acceptedSecond=click(save,f.win);
  const pendingDisabled=save.disabled;
  assert.ok(gates.length>=1,'Save must issue a real preferences PATCH');
  await gates[0].succeed();await tick();await tick();
  const firstResult=f.controls.modelSelect.dataset.awxSettingsStatus;
  if(gates[1]){gates[1].fail(409);await tick();await tick();}
  const finalResult=f.controls.modelSelect.dataset.awxSettingsStatus;
  console.log(JSON.stringify({case:'double-save',acceptedSecond,pendingDisabled,patchAttempts:gates.length,firstResult,finalResult}));
  assert.equal(firstResult,'server-saved');
  assert.equal(finalResult,'server-saved','a repeated click must not overwrite successful Save with a conflict failure');
  assert.equal(gates.length,1,'only one preferences PATCH may be active');
  assert.equal(acceptedSecond,false,'the pending Save button must reject a repeated user click');
  assert.equal(pendingDisabled,true,'Save must show its pending state');
  assert.equal(save.disabled,false,'Save becomes available after verified readback');
});

test('defaults Save real failure keeps conversation controls and unlocks an explicit retry',async()=>{
  const {f,gates,save}=await bootDefaults();
  f.controls.searchModeSelect.value='OFF';
  f.controls.searchModeSelect.dispatchEvent(new f.win.Event('change'));
  f.controls.useRagToggle.checked=false;
  f.controls.useRagToggle.dispatchEvent(new f.win.Event('change'));
  click(save,f.win);gates[0].fail(503);await tick();await tick();
  assert.equal(f.controls.modelSelect.dataset.awxSettingsStatus,'save-failed');
  assert.equal(save.disabled,false,'failed Save must allow retry');
  assert.equal(f.controls.searchModeSelect.value,'OFF');assert.equal(f.controls.useRagToggle.checked,false);
  click(save,f.win);assert.equal(gates.length,2);await gates[1].succeed();await tick();await tick();
  assert.equal(f.controls.modelSelect.dataset.awxSettingsStatus,'server-saved');
  assert.equal(f.controls.modelSelect.value,'fixture:a');assert.equal(f.controls.modelSelectionMode.value,'strict');
  assert.equal(save.disabled,false);
  const body=JSON.parse(gates[1].options.body);
  assert.equal(body.set.searchMode,'OFF');assert.equal(body.set.useRag,false);
});

function combinedFixture(){
  const pickerTests=fs.readFileSync(path.join(__dirname,'chat-model-picker.test.cjs'),'utf8');
  const start=pickerTests.indexOf('function fixture('),stop=pickerTests.indexOf('const storedApi =');
  assert.ok(start>=0&&stop>start,'picker fixture boundaries');
  const pickerSource=fs.readFileSync('main/resources/static/js/chat-model-picker.js','utf8');
  const pickerFactory=Function('source','fs','vm','assert','require',pickerTests.slice(start,stop)+';return fixture;')(pickerSource,fs,vm,assert,require);
  const picker=pickerFactory(null,{selected:'fixture:a'}),f=windowFixture(false,{modelSelectionMode:'strict'});
  const extra={},originalLookup=picker.document.getElementById,Element=picker.select.constructor;
  for(const id of ['modelSelectionMode','executionModeSelect','searchModeSelect','useRagToggle','googleSearchRescueToggle','chat-save-defaults','chat-defaults-status','sendBtn']){
    const node=new Element('select');extra[id]=node;
    for(const value of ['preferred','strict','auto','AUTO','STRIKE','SELF_ASK','OFF','FORCE_LIGHT','FORCE_DEEP']){
      const option=new Element('option');option.value=value;node.append(option);
    }
    node.value=id==='modelSelectionMode'?'preferred':id==='searchModeSelect'?'OFF':'AUTO';
  }
  picker.document.getElementById=id=>extra[id]||originalLookup(id);
  f.win.document=picker.document;
  f.win.CustomEvent=class{constructor(type,options={}){this.type=type;Object.assign(this,options);}};
  const gates=deferPatches(f);
  core.installBridge(f.win);
  return {picker,f,gates,extra};
}

test('defaults Save stays pending across picker catalog failure, retry and discovery recovery',async()=>{
  const {picker:p,f,gates,extra}=combinedFixture();
  const configured={id:'fixture:a',modelId:'fixture:a',provider:'Fixture',selectable:true,status:'configured'};
  const unchecked={id:'local:retry',modelId:'local:retry',provider:'Ollama',selectable:false,status:'installed',reason:'capability_not_observed'};
  const publicRow={id:'remote:metadata',modelId:'public-metadata',provider:'Ollama',selectable:false,status:'remote',reason:'remote_selection_disabled'};
  await tick();await p.respond(0,[configured,unchecked]);
  p.change('unavailable');await p.respond(1,[configured,unchecked,publicRow]);
  const save=extra['chat-save-defaults'];assert.equal(save.disabled,false);
  save.click();assert.equal(gates.length,1);
  const retry=p.list.querySelector('.model-recheck');retry.click();
  p.calls[2].resolve({ok:true,redirected:false,headers:{get:()=> 'application/json'},json:async()=>({})});
  await tick();p.calls[3].reject(new Error('synthetic catalog failure'));await tick();await tick();
  assert.equal(extra.sendBtn.disabled,true,'failed picker catalog must keep Send gated');
  assert.equal(save.disabled,true,'failed picker catalog must keep Save gated');
  assert.equal(retry.disabled,false,'installed retry cleanup must permit a real metadata retry');
  retry.click();
  p.calls[4].resolve({ok:true,redirected:false,headers:{get:()=> 'application/json'},json:async()=>({})});
  await tick();assert.match(p.calls[5].url,/discover=true/,'installed scope fix must retain current unavailable view');
  await p.respond(5,[configured,{...unchecked,selectable:true},publicRow]);
  assert.equal(extra.sendBtn.disabled,false,'fresh picker catalog restores Send readiness');
  assert.ok(p.list.querySelectorAll('.model-choice-select').some(b=>b.getAttribute('data-model-id')===publicRow.id&&b.disabled));
  const pendingDisabled=save.disabled;
  save.click();
  await gates[0].succeed();await tick();await tick();
  if(gates[1]){gates[1].fail(409);await tick();await tick();}
  assert.equal(pendingDisabled,true,'picker recovery must not re-enable an already pending Save');
  assert.equal(gates.length,1,'catalog events must not admit a duplicate pending preferences PATCH');
  assert.equal(p.select.dataset.awxSettingsStatus,'server-saved');assert.equal(save.disabled,false);
  assert.equal(p.select.value,'fixture:a');assert.equal(extra.modelSelectionMode.value,'strict');
});
