const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const realCore=require('../../../main/resources/static/js/chat-settings-bridge.js');
const source=fs.readFileSync('main/resources/static/js/settings-page.js','utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const OLD='저장된 답변 지침\nfixture:old';
const NEW='새 답변 지침\nfixture:new 😀\n공백과 줄바꿈을 유지';
const LATER='저장 대기 중 수정한 지침\nfixture:later 😀';
function fixture({stored={customInstructions:OLD},deferRead=false,deferSave=false}={}){
  function element(key,tag='DIV'){
    return {dataset:key?{preference:key}:{},tagName:tag,value:'',disabled:false,hidden:false,options:[],events:{},attrs:{},children:[],textContent:'',
      addEventListener(name,fn){this.events[name]=fn;},dispatchEvent(event){return this.events[event.type]?.(event);},
      click(){if(!this.disabled)return this.events.click?.({type:'click',target:this});},
      setAttribute(name,value){this.attrs[name]=String(value);},replaceChildren(...nodes){this.children=nodes;},append(...nodes){this.children.push(...nodes);},prepend(node){this.options.unshift(node);}};
  }
  const fields=['model','modelSelectionMode','temperature','executionMode','customInstructions'].map(key=>element(key,key==='customInstructions'?'TEXTAREA':'SELECT'));
  const controls=new Map(),document={querySelectorAll:()=>fields,getElementById(id){if(!controls.has(id))controls.set(id,element());return controls.get(id);},createElement:()=>element()};
  const factory={model:'fixture:a',modelSelectionMode:'strict',executionMode:'AUTO',customInstructions:'factory:instructions',temperature:0.2};
  let state={overrides:{...stored},effective:{...factory,...stored},factoryDefaults:factory,sources:{},revision:1,hash:'a'.repeat(64),defaultsVersion:'1'};
  const writes=[],reads=[],pendingReads=[],pendingSaves=[];let firstRead=deferRead,firstSave=deferSave,failNext=false;
  const core={PREFERENCE_KEYS:realCore.PREFERENCE_KEYS,CACHE_KEY:realCore.CACHE_KEY,MAX_BYTES:realCore.MAX_BYTES,
    readPreferences:async()=>{
      reads.push(state.revision);
      if(firstRead){firstRead=false;return new Promise(resolve=>pendingReads.push(()=>resolve(structuredClone(state))));}
      return structuredClone(state);
    },
    savePreferences:async(win,baseline,set,unset=[])=>{
      const clean=realCore.validatePreferences(structuredClone(set));
      writes.push({set:clean,unset:[...unset]});
      if(failNext){failNext=false;throw Object.assign(new Error('synthetic preferences unavailable'),{status:503});}
      const complete=()=>{
        assert.equal(baseline.revision,state.revision,'mock CAS revision must match');
        const values={...state.overrides,...clean};unset.forEach(key=>delete values[key]);
        state={...state,overrides:values,effective:{...factory,...values},revision:state.revision+1,hash:'b'.repeat(64)};
        return structuredClone(state);
      };
      if(firstSave){firstSave=false;return new Promise(resolve=>pendingSaves.push(()=>resolve(complete())));}
      return complete();
    },importPreferences:realCore.importPreferences};
  const window={AwxSettingsCore:core,addEventListener(){},confirm:()=>true};
  const fetch=async()=>({ok:false,status:403,redirected:false,json:async()=>({})});
  vm.runInNewContext(source,{window,document,fetch,URL,Blob,Map,Number,Object,String,console});
  return {fields,controls,reads,writes,pendingReads,pendingSaves,field:key=>fields.find(f=>f.dataset.preference===key),
    read:()=>structuredClone(state),failNextSave:()=>{failNext=true;}};
}
function type(f,text,event='input'){const textarea=f.field('customInstructions');textarea.value=text;textarea.dispatchEvent({type:event,target:textarea});}
async function save(f){const button=f.controls.get('local-save');assert.equal(button.disabled,false,'Save must be enabled for the actual text draft');await button.click();}
async function reload(f){f.controls.get('local-reload').click();await tick();}

test('text preference input is saveable before blur and round-trips exact Unicode text',async()=>{
  const f=fixture();await tick();assert.equal(f.field('customInstructions').value,OLD);
  type(f,NEW);
  assert.equal(f.field('customInstructions').attrs['aria-invalid'],'true','native textarea input must record a draft before blur');
  await save(f);
  assert.equal(f.writes[0].set.customInstructions,NEW);assert.equal(f.read().overrides.customInstructions,NEW);
  await reload(f);assert.equal(f.field('customInstructions').value,NEW,'stored text must load with its Unicode and newlines intact');
  assert.equal(f.field('customInstructions').attrs['aria-invalid'],'false');
});

test('text preference typed without blur during Save survives readback and a second explicit Save',async()=>{
  const f=fixture({deferSave:true});await tick();type(f,NEW,'change');
  const saving=save(f);assert.equal(f.pendingSaves.length,1);
  type(f,LATER);f.pendingSaves[0]();await saving;
  assert.equal(f.read().overrides.customInstructions,NEW,'first Save retains only its submitted snapshot');
  assert.equal(f.field('customInstructions').value,LATER,'readback must not overwrite the focused later text');
  assert.equal(f.field('customInstructions').attrs['aria-invalid'],'true');
  await save(f);await reload(f);
  assert.equal(f.writes[1].set.customInstructions,LATER);assert.equal(f.field('customInstructions').value,LATER);
});

test('text preference current input wins over a delayed preference read without becoming auto-saved',async()=>{
  const f=fixture({deferRead:true});type(f,NEW);
  assert.equal(f.controls.get('local-save').disabled,true,'unverified baseline still gates Save');
  f.pendingReads[0]();await tick();
  assert.equal(f.field('customInstructions').value,NEW,'late stored value must not replace current textarea input');
  assert.equal(f.read().overrides.customInstructions,OLD);assert.equal(f.writes.length,0);
  await save(f);assert.equal(f.read().overrides.customInstructions,NEW);
});

test('text preference stored override and factory inheritance keep their existing priority',async()=>{
  for(const stored of [{customInstructions:OLD},{}]){
    const f=fixture({stored});await tick();
    assert.equal(f.field('customInstructions').value,stored.customInstructions||'');
    assert.equal(f.read().effective.customInstructions,stored.customInstructions||'factory:instructions');
    assert.equal(f.writes.length,0);assert.equal(f.controls.get('local-save').disabled,true);
  }
});

test('text preference clearing via existing change contract still unsets to factory inheritance',async()=>{
  const f=fixture();await tick();type(f,'','change');await save(f);await reload(f);
  assert.ok(f.writes[0].unset.includes('customInstructions'));
  assert.equal(Object.hasOwn(f.read().overrides,'customInstructions'),false);
  assert.equal(f.read().effective.customInstructions,'factory:instructions');assert.equal(f.field('customInstructions').value,'');
});

test('text preference real save failure retains draft and saved value until explicit retry',async()=>{
  const f=fixture();await tick();type(f,NEW,'change');f.failNextSave();await save(f);
  assert.equal(f.read().overrides.customInstructions,OLD);assert.equal(f.field('customInstructions').value,NEW);
  assert.equal(f.field('customInstructions').attrs['aria-invalid'],'true');
  await save(f);await reload(f);assert.equal(f.read().overrides.customInstructions,NEW);assert.equal(f.field('customInstructions').value,NEW);
});
