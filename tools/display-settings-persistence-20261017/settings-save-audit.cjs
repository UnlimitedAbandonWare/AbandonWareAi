'use strict';
// New boundary audit only: real controls + real transport + fresh DOM per connection.
// The in-memory server models CAS/recursive JSON PATCH, not a live HTTP/DB/browser.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const assert=require('node:assert/strict'),crypto=require('node:crypto');
const root=process.cwd(),testFile=path.join(root,'src/test/js/display-focus-client.test.cjs');
const sourceFiles=[
 'main/resources/static/assets/display/display-focus-controls.js',
 'main/resources/static/assets/display/display-conversate.js',
 'main/resources/static/assets/display/display-core.js',
 'main/resources/static/assets/display/index.html',
 'main/java/com/example/lms/assist/NovaFocusHistoryService.java',
 'src/test/js/display-focus-client.test.cjs'];
const hash=b=>crypto.createHash('sha256').update(b).digest('hex');
const hashes=()=>Object.fromEntries(sourceFiles.map(f=>[f,hash(fs.readFileSync(path.join(root,f)))]));
const before=hashes(),clone=x=>JSON.parse(JSON.stringify(x)),flush=()=>new Promise(setImmediate);
const {createClient}=require(path.join(root,sourceFiles[1]));
const {mount}=require(path.join(root,sourceFiles[0]));
const testSource=fs.readFileSync(testFile,'utf8');
const first=testSource.indexOf('function settingsMemorySeed(){');
const last=testSource.indexOf("test('same epoch late SAVE",first);
assert.ok(first>=0&&last>first,'Existing harness extraction anchors');
let currentDriver=null,nextUuid=0,nextSession=0,assertions=0;
const calls=[],stages=[],cases=[],timers=new Map();let nextTimer=0;
let server;
const check=(actual,expected,label)=>{assert.deepEqual(actual,expected,label);assertions++;};
const uuid=()=>`00000000-0000-4000-8000-${String(++nextUuid).padStart(12,'0')}`;
const preserveNull=new Set(['snapshot','answerSelection','recentContext','memory','answerLengthChars',
 'quickAnswerEnabled','webSearchEnabled','reasoningPreset','answerInstruction','answerPreset',
 'cameraWakeWord','exitWord','gestureTriggerEnabled','lunaEnabled','lunaWord','lunaScripts',
 'cameraAliases','lunaScriptIndex','transcriptCorrection','snapshot.cameraAllowed','answerSelection.routing']);
function merge(dst,patch,parent=''){
 for(const [key,value]of Object.entries(patch)){
  const child=parent?parent+'.'+key:key;
  if(value===null&&preserveNull.has(child))continue;
  if(value&&typeof value==='object'&&!Array.isArray(value))merge(dst[key]||(dst[key]={}),value,child);
  else dst[key]=clone(value);
 }
 return dst;
}
function connectTransport(options){
 let controls,view;
 const client=createClient({transcription:true,uuid,
  setTimer:(fn,delay)=>{const id=++nextTimer;timers.set(id,{fn,delay});return id;},
  clearTimer:id=>timers.delete(id),onChange:s=>controls?.update(s),
  fetchImpl:async(url,request)=>{
   const route=url.replace('/api/assist/display/',''),body=JSON.parse(request.body);
   check(request.credentials,'same-origin','Actual transport uses same-origin');
   check(request.method,'POST','Actual transport uses POST');
   if(request.signal.aborted)throw Error('Unexpected aborted request');
   calls.push({route,assistId:body.assistId,epoch:body.epoch,settingsVersion:body.settingsVersion});
   let payload;
   if(route==='transcription'){
    view={assistId:`10000000-0000-4000-8000-${String(++nextSession).padStart(12,'0')}`,epoch:1,ready:true,
     version:1,captionTtlMs:10000,cardTtlMs:10000,focusProducer:true,role:'PHONE',linked:true};
    payload=clone(view);
   }else{
    check(body.assistId,view.assistId,'Request bound to this fresh assist');
    check(body.epoch,view.epoch,'Request bound to this epoch');
    if(route==='poll')payload=clone(view);
    else if(route==='focus/settings/read')payload=clone(server);
    else if(route==='focus/settings'){
     check(body.settingsVersion,server.settingsVersion,'Save latest CAS');
     const next=merge(clone(server.settings),body.settings);
     server.settings=next;server.settingsVersion++;payload=clone(server);
    }else throw Error('Forbidden unexpected route: '+route);
   }
   return {ok:true,status:200,headers:{get:()=>null},json:async()=>payload};
  }});
 controls=mount({...options,client});
 currentDriver={client,controls};return controls;
}
const sandbox={assert,require,__dirname:path.dirname(testFile),mount:connectTransport,flush};
vm.createContext(sandbox);
// Execute helper declarations only. No existing node:test case is imported or rerun.
vm.runInContext(testSource.slice(first,last),sandbox,{filename:'existing-settings-harness-functions.cjs'});
const fixture=sandbox.settingsMemoryFixture();server=clone(fixture.server);
server.settings.snapshot.lensMode='AUTO';
async function open(stage){
 const ui=fixture.open(),driver=currentDriver;
 await driver.client.reconnect({preserveSession:false});await flush();await flush();
 check(ui.element('nf-save').disabled,false,stage+' settings ready');
 stages.push({stage,assistId:driver.client.state.assistId,epoch:driver.client.state.epoch,
  settingsVersion:server.settingsVersion});
 return {ui,driver,dispose(){driver.controls.dispose();driver.client.dispose();}};
}
async function scenario(enabled){
 const label=enabled?'explicit-on':'explicit-off';let page;
 const prompt=`offline ${label} prompt line one\nline two`;
 const script=`${label}|paragraph one\n\nparagraph two`;
 const flags=['nf-enabled','nf-recall','nf-remember','nf-gesture-trigger','nf-luna-enabled','nf-quick',
  'nf-sequential','nf-fade-on','nf-snapshot-enabled','nf-camera-allowed','nf-recent-enabled'];
 const countBefore=calls.length;
 try{
  page=await open(label+':edit');
  page.ui.edit('nf-answer-preset','CUSTOM','change');
  page.ui.edit('nf-answer-instruction',prompt);page.ui.edit('nf-luna-scripts',script);
  for(const id of flags)page.ui.edit(id,enabled);
  const beforeSaveVersion=server.settingsVersion;
  await page.ui.save();await flush();
  check(server.settingsVersion,beforeSaveVersion+1,'Save acknowledged by version increment');
  check(server.settings.answerInstruction,prompt,'Acknowledged prompt stored');
  check(server.settings.lunaScripts,[{title:label,text:'paragraph one\n\nparagraph two'}],'Acknowledged script stored');
  check(server.settings.snapshot.lensMode,'AUTO','Nested omitted field preserved by PATCH');
  const savedVersion=server.settingsVersion;
  page.dispose();page=null;
  for(const stage of ['reopen','refresh']){
   page=await open(label+':'+stage);
   check(page.ui.element('nf-answer-preset').value,'CUSTOM',stage+' preset');
   check(page.ui.element('nf-answer-instruction').value,prompt,stage+' prompt');
   check(page.ui.element('nf-luna-scripts').value,script,stage+' teleprompter text');
   for(const id of flags)check(page.ui.element(id).checked,enabled,stage+' '+id);
   check(server.settingsVersion,savedVersion,stage+' does not autosave');
   page.dispose();page=null;
  }
  const scoped=calls.slice(countBefore),counts=Object.fromEntries(['transcription','poll','focus/settings/read','focus/settings'].map(route=>[route,scoped.filter(c=>c.route===route).length]));
  check(counts,{'transcription':3,'poll':3,'focus/settings/read':3,'focus/settings':1},'Bounded lifecycle request counts');
  cases.push({name:label,status:'PASS',savedVersion,requestCounts:counts,promptHash:hash(prompt),scriptHash:hash(script)});
 }finally{page?.dispose();}
}
(async()=>{
 let error=null;
 try{await scenario(false);await scenario(true);check(new Set(stages.map(s=>s.assistId)).size,6,'Six independent fresh transport sessions');}
 catch(e){error={name:e.name,message:e.message};}
 const after=hashes(),stable=JSON.stringify(before)===JSON.stringify(after);
 const report={schemaVersion:1,observedAt:new Date().toISOString(),status:error?'INVESTIGATE_FAILURE':'NO_GAP_REPRODUCED',
  harness:'real production controls + createClient; fresh DOM and assist; in-memory CAS/PATCH server',
  assertions,cases,stages,sourceStable:stable,sourceSha256:before,finalSourceSha256:after,
  existingSuccessfulTestsRerun:0,productChanges:0,networkCalls:0,providerCalls:0,
  actualBrowser:'NOT_RUN',actualDatabase:'NOT_RUN',mainServed:'UNKNOWN',device:'NOT_RUN',speedupMs:null,error};
 console.log(JSON.stringify(report,null,2));process.exitCode=error||!stable?1:0;
})().catch(e=>{console.error(e.stack);process.exitCode=2;});
