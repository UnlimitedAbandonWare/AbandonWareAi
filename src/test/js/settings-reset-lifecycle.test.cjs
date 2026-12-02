const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const pageSource=fs.readFileSync('main/resources/static/js/settings-page.js','utf8');
const helpers=fs.readFileSync(path.join(__dirname,'settings-temperature.test.cjs'),'utf8');
const start=helpers.indexOf('function fixture('),end=helpers.indexOf("test('NO and UNKNOWN");
assert.ok(start>=0&&end>start,'settings page fixture boundaries');
const makePage=Function('source','vm','structuredClone',helpers.slice(start,end)+';return fixture;')(pageSource,vm,structuredClone);
async function setup(){
  const f=makePage();await tick();
  const model=f.field('model');model.options.push({value:'fixture:prior',disabled:false},{value:'fixture:after',disabled:false});
  for(const key of ['model','modelSelectionMode','temperature','executionMode']){
    const field=f.field(key);field.attributes={};field.setAttribute=(name,value)=>{field.attributes[name]=String(value);};
  }
  const original=f.core.savePreferences,gates=[];let defer=true;
  f.core.savePreferences=(...args)=>{
    if(!defer)return original(...args);defer=false;
    return new Promise((resolve,reject)=>gates.push({args,reject,complete:async()=>resolve(await original(...args))}));
  };
  return {f,gates};
}
function choose(f,key,value){
  const field=f.field(key);
  if(key==='model')assert.ok(field.options.some(option=>option.value===value&&!option.disabled),'model choice must be available to a user');
  field.value=value;field.events.change();
}
function click(f,id){const button=f.controls.get(id);assert.equal(button.disabled,false,id+' must be user reachable');return button.events.click();}

for(const before of [false,true])test('reset preserves late model selection and its explicit save; existingDraft='+before,async()=>{
  const {f,gates}=await setup();
  if(before){choose(f,'model','fixture:prior');choose(f,'executionMode','STRIKE');}
  const resetting=click(f,'local-reset');assert.equal(gates.length,1);
  choose(f,'model','fixture:after');
  await gates[0].complete();await resetting;
  assert.equal(f.field('model').value,'fixture:after','delayed reset must not erase a model chosen after confirmation');
  assert.equal(f.field('model').attributes['aria-invalid'],'true','late model choice remains a draft');
  assert.equal(f.field('executionMode').value,'','unchanged pre-reset draft must still clear');
  assert.equal(f.controls.get('local-save').disabled,false,'retained model draft must be explicitly saveable');
  assert.ok(f.controls.get('local-status').textContent.includes('fixture:after'),'reset status must keep the remaining draft visible');
  assert.equal(f.patches[0].set.model,undefined,'reset must not silently persist the new model');
  await click(f,'local-save');
  assert.equal(f.patches[1].set.model,'fixture:after','the next explicit Save persists the later model');
  assert.equal((await f.core.readPreferences()).overrides.model,'fixture:after');
  assert.equal(f.field('model').attributes['aria-invalid'],'false');
});

test('reset clears unchanged drafts and retains its existing Undo behavior',async()=>{
  const {f,gates}=await setup();choose(f,'model','fixture:prior');
  const resetting=click(f,'local-reset');await gates[0].complete();await resetting;
  assert.equal(f.field('model').value,'');assert.equal(f.controls.get('local-save').disabled,true);
  assert.equal(f.controls.get('local-undo').hidden,false);
  assert.ok(f.patches[0].unset.includes('model'));
  await click(f,'local-undo');
  assert.equal(f.field('temperature').value,'0.3','existing unsupported sampling Undo stays an unsaved draft');
});

test('reset failure preserves both original and later model drafts',async()=>{
  const {f,gates}=await setup();choose(f,'model','fixture:prior');
  const resetting=click(f,'local-reset');choose(f,'model','fixture:after');
  gates[0].reject(new Error('synthetic reset failed'));await resetting;
  assert.equal(f.field('model').value,'fixture:after');assert.equal(f.controls.get('local-save').disabled,false);
  assert.equal(f.patches.length,0,'failed reset never updates mock persistence');
});

test('settings persistence still preserves edits made during a regular Save',async()=>{
  const {f,gates}=await setup();choose(f,'model','fixture:prior');
  const saving=click(f,'local-save');choose(f,'model','fixture:after');
  await gates[0].complete();await saving;
  assert.equal(f.patches[0].set.model,'fixture:prior');assert.equal(f.field('model').value,'fixture:after');
  assert.equal(f.controls.get('local-save').disabled,false);
  await click(f,'local-save');assert.equal(f.patches[1].set.model,'fixture:after');
});

test('chat Save flight retains later model changes for a second explicit save',async()=>{
  const current=fs.readFileSync(path.join(__dirname,'chat-settings-save-lifecycle.test.cjs'),'utf8');
  const boundary=current.indexOf("test('defaults Save repeated");assert.ok(boundary>0,'chat Save fixture boundary');
  const {bootDefaults,click:chatClick}=Function('require','__dirname','console',current.slice(0,boundary)+';return {bootDefaults,click};')(require,__dirname,console);
  const {f,gates,save}=await bootDefaults();chatClick(save,f.win);
  f.controls.modelSelect.value='fixture:b';f.controls.modelSelect.dispatchEvent(new f.win.Event('change'));
  assert.equal(save.disabled,true,'new control changes must not unlock an earlier pending Save');
  await gates[0].succeed();await tick();await tick();
  assert.equal(JSON.parse(gates[0].options.body).set.model,'fixture:a','first Save persists its submitted snapshot');
  assert.equal(f.controls.modelSelect.value,'fixture:b','pending Save must not overwrite the later visible model');
  assert.equal(save.disabled,false,'later selection remains available for explicit Save');
  assert.equal(chatClick(save,f.win),true);assert.equal(gates.length,2);
  assert.equal(JSON.parse(gates[1].options.body).set.model,'fixture:b');
  await gates[1].succeed();await tick();await tick();
  assert.equal(f.controls.modelSelect.dataset.awxSettingsStatus,'server-saved');
  assert.equal(f.controls.modelSelect.value,'fixture:b');
});
