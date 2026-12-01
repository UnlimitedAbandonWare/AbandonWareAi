'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const ROOT=process.cwd(),flush=()=>new Promise(setImmediate);
function replaceOnce(source,before,after){assert.equal(source.split(before).length,2,'fixture seam must occur once');return source.replace(before,after);}
function helper(relative,stop,transform,exports){
 const file=path.join(ROOT,relative),source=fs.readFileSync(file,'utf8'),end=source.indexOf(stop);assert.ok(end>=0,'fixture boundary exists');
 const compiled=new Module(file,module);compiled.filename=file;compiled.paths=Module._nodeModulePaths(path.dirname(file));
 compiled._compile(transform(source.slice(0,end))+'\nmodule.exports={'+exports+'};',file);return compiled.exports;
}
// Reuse N9's real controls/createClient fixture. Route its state changes and the
// real app mount callback across the two synthetic documents; do not replace app behavior.
const manual=helper('src/test/js/display-focus-manual-input.test.cjs',"test('manual text entry",source=>{
 source=replaceOnce(source,'onChange:s=>controls?.update(s)','onChange:s=>{controls?.update(s);host.onState?.(s);}');
 return replaceOnce(source,'controls=mount({host,document,client});','controls=mount({host,document,client,onManualOpen:()=>host.onManualOpen?.()});');
},'fixture');
const recovery=helper('src/test/js/display-capture-recovery.test.cjs',"test('reload resume intent",source=>{
 source=replaceOnce(source,'time=1000,permissionGate,clientFactory}={}','time=1000,permissionGate,clientFactory,manualMount}={}');
 source=replaceOnce(source,'DisplayConversate:{createClient(options)','NovaFocusControls:{mount:options=>manualMount?.(options)},DisplayConversate:{createClient(options)');
 return replaceOnce(source,'  vm.runInNewContext(',`
  const originalGet=document.getElementById.bind(document);
  function completeNode(n){n.children=n.children||[];n.dataset=n.dataset||{};n.style=n.style||{};n.classList=n.classList||{toggle(){}};n.setAttribute=n.setAttribute||function(){};n.addEventListener=n.addEventListener||function(){};n.append=function(...rows){this.children.push(...rows);};n.replaceChildren=function(...rows){this.children=rows;};n.focus=n.focus||function(){};return n;}
  document.getElementById=key=>completeNode(originalGet(key));
  document.createElement=()=>completeNode({});
  vm.runInNewContext(`);
},'reloadApp,id');
function deferred(){let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};}
const key='awx.display.captureResume.live';
function resumeStore(assistId){return new Map([[key,JSON.stringify({assistId,generation:'12345678-1234-4234-8234-123456789abc',savedAt:900})]]);}
async function combined(savedResume,pendingPermission=false){
 const owner={canClaimProducer:true,relay:{activeEventOwner:'this-client',eventOwner:'THIS DEVICE',segmentSeconds:0}};
 const initial=pendingPermission?{ready:true,state:'RUNNING',reason:'READY',focusProducer:true,audioAvailable:true,testStatus:owner}:{audioAvailable:true};
 const f=await manual.fixture({initial,prepared:{testStatus:owner}}),gate=pendingPermission?deferred():null;
 const store=savedResume?resumeStore(f.client.state.assistId):new Map();
 const app=recovery.reloadApp({store,permission:'granted',permissionGate:gate,time:1000,
  clientFactory(options){f.host.onState=options.onChange;return f.client;},
  manualMount(options){f.host.onManualOpen=options.onManualOpen;return f.controls;}});
 f.host.onState(f.client.state);await flush();
 return {f,app,gate,store,async dispose(){gate?.resolve({state:'granted'});await app.f.voice.stop();f.dispose();}};
}
for(const savedResume of [false,true])test('full app manual Focus remains microphone-free with saved resume='+savedResume,async()=>{
 const r=await combined(savedResume);
 try{
  assert.equal(r.app.f.acquisitions,0);assert.equal(r.f.node('nova-open').disabled,false);
  await r.f.click();await flush();await flush();await flush();
  assert.equal(r.f.routes.filter(x=>x.route==='phone-test'&&x.body.activate).length,1);
  assert.equal(r.f.routes.filter(x=>x.route==='focus/open').length,1);
  assert.equal(r.app.f.acquisitions,0,'manual producer preparation must not resume capture');
  assert.deepEqual(r.f.routes.filter(x=>x.route.startsWith('audio/')).map(x=>x.route),[]);
  assert.equal(r.store.has(key),false,'manual intent consumes the prior automatic-resume intent');
 }finally{await r.dispose();}
});
test('manual Focus invalidates a granted permission reply already pending in automatic resume',async()=>{
 const r=await combined(true,true);
 try{
  assert.equal(r.app.nodes.get('microphone').textContent,'폴드6 수음 재개','automatic resume has reached its permission wait');
  assert.equal(r.app.f.acquisitions,0);await r.f.click();r.gate.resolve({state:'granted'});await flush();await flush();await flush();
  assert.equal(r.f.routes.filter(x=>x.route==='focus/open').length,1);assert.equal(r.app.f.acquisitions,0,'late permission must not restart recording after explicit text intent');
  assert.deepEqual(r.f.routes.filter(x=>x.route.startsWith('audio/')).map(x=>x.route),[]);
 }finally{await r.dispose();}
});
test('explicit microphone Start still starts the real voice module without a manual Focus choice',async()=>{
 const r=recovery.reloadApp();
 try{await flush();assert.equal(r.nodes.get('microphone').disabled,false);r.nodes.get('microphone').onclick();await flush();await flush();assert.equal(r.f.acquisitions,1);assert.equal(r.f.starts,1);assert.equal(r.f.voice.isActive(),true);}
 finally{await r.f.voice.stop();}
});
test('ordinary permitted same-session reload still resumes voice without manual Focus intent',async()=>{
 const r=recovery.reloadApp({store:resumeStore(recovery.id),permission:'granted',time:1000});
 try{await flush();await flush();assert.equal(r.f.acquisitions,1);assert.equal(r.f.starts,1);assert.equal(r.f.voice.isActive(),true);}
 finally{await r.f.voice.stop();}
});
