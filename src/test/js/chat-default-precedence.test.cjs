const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {createRequire}=require('node:module');
const root=process.cwd(),testRequire=createRequire(path.join(root,'scripts/chat_model_picker_behavior_tests.cjs'));
const aligned=fs.readFileSync(path.join(root,'scripts/chat_model_picker_behavior_tests.cjs'),'utf8');
const end=aligned.indexOf('test("first-session model applies once');assert.ok(end>0);
const {firstSessionHarness,row,jsonResponse}=Function('require',aligned.slice(0,end)+';return {firstSessionHarness,row,jsonResponse};')(testRequire);
const {createPicker}=testRequire('../main/resources/static/js/chat-model-picker.js');
const {installBridge}=testRequire('../main/resources/static/js/chat-settings-bridge.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const ids={catalog:'fixture:catalog-first',factory:'fixture:factory-default',explicit:'chatgpt-oauth:fixture-explicit',server:'fixture:catalog-server'};
async function scenario({timing='before',source='FACTORY',mode='preferred',stored=null,serverDefault=false,userMode=null}={}){
 const values=stored?{model:ids.explicit,modelSelectionMode:mode,executionMode:'AUTO',searchMode:'OFF',useRag:false,source:'user'}:{source:'factory'};
 const ui=firstSessionHarness(values);ui.select.dataset.firstSessionModel=serverDefault?'':ids.catalog;
 Object.defineProperty(ui.select,'options',{get:()=>{const walk=n=>[n,...(n.children||[]).flatMap(walk)];return walk(ui.select).filter(n=>n.tag==='option')}});
 ui.mode.options=['auto','strict','preferred','oauth_api'].map(value=>({value}));
 const control=(tag,id)=>{const n=ui.doc.createElement(tag);n.setAttribute('id',id);ui.doc.append(n);return n};
 const search=control('select','searchModeSelect');search.options=['OFF','AUTO'].map(value=>({value}));search.value='OFF';
 const execution=control('select','executionModeSelect');execution.options=[{value:'AUTO'}];execution.value='AUTO';
 const rag=control('input','useRagToggle');rag.type='checkbox';rag.checked=false;
 const rescue=control('input','googleSearchRescueToggle');rescue.type='checkbox';rescue.checked=false;
 Object.assign(ui.context.dom,{searchModeSelect:search,executionMode:execution,useRag:rag,googleSearchRescue:rescue});
 if(stored){const saved=ui.doc.createElement('option');saved.value=ids.explicit;ui.select.append(saved);ui.select.value=ids.explicit;ui.mode.value=mode}
 const rows=[row(1,{id:ids.catalog}),row(2,{id:ids.factory}),row(3,{id:ids.explicit,provider:'chatgpt-oauth'}),row(4,{id:ids.server,defaultChoice:serverDefault})];
 const picker=createPicker(ui.doc,{fetch:async()=>jsonResponse(rows),storage:ui.storage,sessionStorage:ui.session,autostart:false});
 const personal=source!=='FACTORY';const effective={model:personal?ids.explicit:ids.factory,modelSelectionMode:personal?mode:'preferred',executionMode:'AUTO',searchMode:'OFF',useRag:false,googleSearchRescueEnabled:false};
 const response={revision:12,hash:'c'.repeat(64),defaultsVersion:'fixture',overrides:source==='USER'?{model:ids.explicit,modelSelectionMode:mode}:{},effective,factoryDefaults:{},sources:{model:source,modelSelectionMode:source}};
 let release,reads=0,writes=0;const delayed=new Promise(resolve=>release=resolve);
 installBridge({document:ui.doc,sessionStorage:ui.session,localStorage:ui.storage,Event,CustomEvent,addEventListener(){},fetch:async(url,options)=>{
  assert.equal(url,'/api/settings/preferences');assert.ok(!options.method||options.method==='GET','only preference reads are allowed');reads++;
  if(options.method&&options.method!=='GET')writes++;
  if(timing==='after')await delayed;
  return {ok:true,redirected:false,json:async()=>response};
 }});
 assert.equal(ui.select.dataset.awxSettingsBridge,'bound');
 if(timing==='before')await tick();
 await picker.refresh(false);
 if(userMode){ui.select.value=ids.explicit;ui.select.dispatchEvent({type:'change'});ui.mode.value=userMode;ui.mode.dispatchEvent({type:'change'})}
 if(timing==='after'){release();await tick()}
 assert.equal(reads,1);assert.equal(writes,0);assert.equal(ui.select.dataset.awxSettingsReady,'ready');
 return {ui,selected:ui.select.value,mode:ui.mode.value};
}
for(const timing of ['before','after']){
 test('factory preference '+timing+' catalog preserves first-session candidate without a model-name special case',async()=>{
  const r=await scenario({timing});assert.equal(r.selected,ids.catalog);assert.equal(r.mode,'preferred');
 });
 test('factory preference '+timing+' catalog preserves available server catalog default when no first-session candidate exists',async()=>{
  const r=await scenario({timing,serverDefault:true});assert.equal(r.selected,ids.server);assert.equal(r.mode,'auto');
 });
 for(const source of ['USER','ADMIN_DB'])for(const mode of ['strict','oauth_api'])test(source+' '+mode+' preference '+timing+' catalog overrides automatic candidates',async()=>{
  const r=await scenario({timing,source,mode});assert.equal(r.selected,ids.explicit);assert.equal(r.mode,mode);
 });
 for(const mode of ['strict','oauth_api'])test('explicit session '+mode+' remains above late factory defaults; timing='+timing,async()=>{
  const r=await scenario({timing,mode,stored:true});assert.equal(r.selected,ids.explicit);assert.equal(r.mode,mode);
 });
}
for(const mode of ['strict','oauth_api'])test('user choice '+mode+' made during preference read is never replaced by late factory values',async()=>{
 const r=await scenario({timing:'after',userMode:mode});assert.equal(r.selected,ids.explicit);assert.equal(r.mode,mode);
});
