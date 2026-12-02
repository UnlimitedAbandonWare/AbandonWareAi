const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const realCore=require('../../../main/resources/static/js/chat-settings-bridge.js');
const source=fs.readFileSync('main/resources/static/js/settings-page.js','utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const OLD='instructions:old',NEW='instructions:new',LATER='instructions:later';
const textTests=fs.readFileSync(path.join(__dirname,'settings-text-lifecycle.test.cjs'),'utf8');
const begin=textTests.indexOf('function fixture('),end=textTests.indexOf("test('text preference input");
assert.ok(begin>=0&&end>begin,'text lifecycle fixture boundaries');
let helper=textTests.slice(begin,end);
const expose='return {fields,controls,reads,writes,';assert.equal(helper.split(expose).length,2);
helper=helper.replace(expose,'return {core,fields,controls,reads,writes,');
const {fixture,type,save}=Function('source','realCore','OLD','vm','structuredClone','assert','tick',helper+';return {fixture,type,save};')(source,realCore,OLD,vm,structuredClone,assert,tick);
async function boot(){
  const f=fixture();await tick();const original=f.core.readPreferences;f.loads=[];
  f.core.readPreferences=(...args)=>{
    const snapshot=original(...args);
    return new Promise((resolve,reject)=>f.loads.push({complete:async()=>resolve(await snapshot),reject}));
  };
  return f;
}
function reload(f){f.controls.get('local-reload').click();return f.loads.at(-1);}
async function complete(load){await load.complete();await tick();}
async function click(f,id){const node=f.controls.get(id);assert.equal(node.disabled,false,id+' must be reachable');await node.click();}

test('obsolete reload cannot replace a newer verified Save or its next write baseline',async()=>{
  const f=await boot(),old=reload(f);type(f,NEW);await save(f);
  assert.equal(f.read().overrides.customInstructions,NEW);assert.equal(f.field('customInstructions').value,NEW);
  await complete(old);
  assert.equal(f.field('customInstructions').value,NEW,'late pre-Save read must not roll back the saved display');
  type(f,LATER);await save(f);
  assert.equal(f.read().overrides.customInstructions,LATER,'next Save must use the verified current baseline');
});

test('obsolete reload cannot resurrect an override removed by Reset',async()=>{
  const f=await boot(),old=reload(f);await click(f,'local-reset');
  assert.equal(Object.hasOwn(f.read().overrides,'customInstructions'),false);assert.equal(f.field('customInstructions').value,'');
  await complete(old);
  assert.equal(f.field('customInstructions').value,'','late pre-Reset read must not resurrect the removed override');
  await click(f,'local-undo');assert.equal(f.read().overrides.customInstructions,OLD,'Undo must keep the reset revision baseline');
});

test('obsolete reload cannot erase an override restored by Undo',async()=>{
  const f=await boot();await click(f,'local-reset');const old=reload(f);
  await click(f,'local-undo');assert.equal(f.read().overrides.customInstructions,OLD);
  await complete(old);
  assert.equal(f.field('customInstructions').value,OLD,'late pre-Undo read must not clear the restored text');
});

for(const olderFirst of [false,true])test('latest explicit reload wins independent of read response order; olderFirst='+olderFirst,async()=>{
  const f=await boot(),first=reload(f);
  // A mock update represents an already committed preference from another tab.
  await f.core.savePreferences(null,f.read(),{customInstructions:NEW});
  const second=reload(f);
  if(olderFirst){await complete(first);await complete(second);}else{await complete(second);await complete(first);}
  assert.equal(f.field('customInstructions').value,NEW,'an older response must not overwrite the latest explicit reload');
});

test('obsolete reload failure cannot overwrite a later verified Save status',async()=>{
  const f=await boot(),old=reload(f);type(f,NEW);await save(f);
  const status=f.controls.get('local-status').textContent;
  old.reject(new Error('synthetic obsolete read failure'));await tick();
  assert.equal(f.controls.get('local-status').textContent,status,'late stale read error must not mask newer Save success');
  assert.equal(f.field('customInstructions').value,NEW);
});

test('current reload failure still reports failure and preserves current draft and stored text',async()=>{
  const f=await boot();type(f,NEW);const before=f.controls.get('local-status').textContent,current=reload(f);
  current.reject(new Error('synthetic current read failure'));await tick();
  assert.notEqual(f.controls.get('local-status').textContent,before,'a current read error must remain visible');
  assert.equal(f.field('customInstructions').value,NEW);assert.equal(f.read().overrides.customInstructions,OLD);
  await save(f);assert.equal(f.read().overrides.customInstructions,NEW);
});

test('reload remains applicable after a failed write while retaining the pending draft',async()=>{
  const f=await boot(),current=reload(f);type(f,NEW);f.failNextSave();await save(f);
  const failed=f.controls.get('local-status').textContent;await complete(current);
  assert.notEqual(f.controls.get('local-status').textContent,failed,'failed write must not falsely invalidate an otherwise current read');
  assert.equal(f.read().overrides.customInstructions,OLD);assert.equal(f.field('customInstructions').value,NEW);
  await save(f);assert.equal(f.read().overrides.customInstructions,NEW);
});

test('current reload retains active text draft above the stored override',async()=>{
  const f=await boot(),current=reload(f);type(f,NEW);await complete(current);
  assert.equal(f.field('customInstructions').value,NEW);assert.equal(f.read().overrides.customInstructions,OLD);
  assert.equal(f.writes.length,0,'reload never auto-saves the active draft');
});
