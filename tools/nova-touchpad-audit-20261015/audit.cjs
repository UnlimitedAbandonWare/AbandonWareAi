'use strict';
// Offline only. Reuses existing fixtures; all fetch/camera objects are synthetic.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..');
process.chdir(root);
const flush=()=>new Promise(setImmediate);
const display='main/resources/static/assets/display/';
const files=[
 display+'meta/index.html',display+'meta/receiver.js',display+'meta/luna-teleprompter.js',
 display+'display-input-arbiter.js',display+'display-remote-input.js',display+'display-focus.js',
 display+'display-focus-flow.js',display+'display-focus-controls.js',
 'src/test/js/display-luna-teleprompter.test.cjs','src/test/js/display-focus-client.test.cjs'
];
const read=p=>fs.readFileSync(p,'utf8');
const hashes=()=>Object.fromEntries(files.map(p=>[p,crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex')]));
function lensFixture(production=true){
 let src=read('src/test/js/display-luna-teleprompter.test.cjs').split("test('OFF:")[0];
 // Supply browser DOM/log methods used only by the input-source diagnostic chip.
 assert.ok(src.includes('function lensPage()'));
 src=src.replace('console:{debug(){}}','console:{debug(){},warn(){}}')
  .replace('appendChild(c){c.parent=n;n.children.push(c);}','setAttribute(){},appendChild(c){c.parent=n;n.children.push(c);}')
  .replace('doc.defaultView=host;','doc.body=node();doc.defaultView=host;');
 if(production){
  const scripts=[...read(display+'meta/index.html').matchAll(/<script\s+src="([^"]+)"/g)]
   .map(m=>path.posix.normalize('meta/'+m[1].split('?')[0]));
  assert.ok(scripts.includes('display-input-arbiter.js')&&scripts.includes('display-remote-input.js'));
  const old="['display-focus-flow.js','display-focus.js','meta/luna-teleprompter.js','meta/receiver.js']";
  assert.ok(src.includes(old),'existing lens fixture script seam changed');
  src=src.replace(old,JSON.stringify(scripts));
 }
 return new Function('require',src+';return lensPage();')(require);
}
const view=(active=false,enabled=true)=>({
 schemaVersion:1,active,phase:active?'LISTENING':'ARMED',serverInstanceId:'audit-boot',
 activationId:'audit-activation',turnId:'audit-turn',stateVersion:1,answerVersion:0,
 draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',
 gesture:{pick:null,seq:0,enabled},luna:null
});
async function seed(p,active=false,enabled=true){p.set({conversation:'',hint:'',focus:view(active,enabled)});await p.poll();}
async function p1(){
 const results=[];
 for(const production of [false,true]){
  const p=lensFixture(production);await seed(p,true);
  assert.equal(p.nodes['nova-focus'].hidden,false,'valid active Focus fixture');
  await p.key('Enter');const picker=!p.nodes['gesture-pick'].hidden;
  await p.key('Enter');
  results.push({scripts:production?'production-html':'existing-test',picker,posts:p.gestureCalls().length});
  p.host.DisplayReceiver.current.dispose();
 }
 return {id:'P1',expected:{picker:true,posts:1},observed:results[1],control:results[0],
  reproduced:!results[1].picker&&results[1].posts===0&&results[0].posts===1,
  fixed:results[1].picker&&results[1].posts===1};
}
function foldFixture(holdOpen=false){
 const {mount}=require(path.join(root,display+'display-focus-controls.js'));
 const src=read('src/test/js/display-focus-client.test.cjs');
 const start=src.indexOf('function cameraControlsFixture('),end=src.indexOf('\ntest(',start);
 assert.ok(start>=0&&end>start,'existing camera fixture seam changed');
 let body=src.slice(start,end).replace('let settings={enabled:true,','let settings={gestureTriggerEnabled:true,enabled:true,');
 let release;
 body=body.replace("calls.push({route,body});if(route==='snapshot/claim')",
  "calls.push({route,body});if(route==='open'&&opts.holdOpen)return new Promise(r=>setRelease(r));if(route==='snapshot/claim')");
 assert.ok(body.includes('setRelease(r)'));
 const make=new Function('mount','flush','setRelease',body+';return cameraControlsFixture;')(mount,flush,r=>release=r);
 const f=make(false,{holdOpen});
 return {f,release:()=>{assert.ok(release,'open request must be pending');release({});}};
}
const state=(seq,pick,active=false)=>({
 assistId:'camera-fixture',epoch:1,ready:true,connection:'READY',focusProducer:true,
 focus:{active,gesture:{enabled:true,pick,seq}}
});
const actions=f=>f.calls.filter(c=>['open','close'].includes(c.route)).map(c=>c.route);
async function p2(){
 const {f,release}=foldFixture(true);
 try{
  await f.ready();f.controls.update(state(1,'nova'));await flush();
  f.controls.update(state(2,'close',true));await flush();const before=actions(f);
  release();await flush();f.controls.update(state(2,'close',true));await flush();
  const observed=actions(f);
  return {id:'P2',expected:['open','close'],observed,beforeOpenReply:before,
   reproduced:observed.join(',')==='open',fixed:observed.includes('close')};
 }finally{f.controls.dispose();}
}
async function p3(){
 const {f}=foldFixture();
 try{
  f.controls.update(state(3,'nova'));await flush();
  const checked=f.element('nf-gesture-trigger').checked;
  f.controls.update(state(3,'nova'));await flush();const observed=actions(f);
  f.controls.update(state(4,'nova'));await flush();const nextSequence=actions(f);
  return {id:'P3',expected:['open'],observed,settingsOn:checked,nextSequence,
   reproduced:checked===true&&observed.length===0&&nextSequence.length===1,
   fixed:observed.length===1};
 }finally{f.controls.dispose();}
}
async function controls(){
 const p=lensFixture();await seed(p);await p.key('Enter');
 assert.equal(p.nodes['gesture-pick'].hidden,false);
 await seed(p,false,false);await p.key('Enter');
 const off={id:'C1_OFF',passed:p.nodes['gesture-pick'].hidden&&p.gestureCalls().length===0};
 p.host.DisplayReceiver.current.dispose();
 const {f}=foldFixture();
 try{
  await f.ready();const s=state(7,'nova');f.controls.update(s);await flush();
  f.controls.update(s);await flush();
  return [off,{id:'C2_SAME_SEQ',passed:actions(f).length===1}];
 }finally{f.controls.dispose();}
}
(async()=>{
 const before=hashes(),only=process.argv.indexOf('--only'),selected=only<0?null:process.argv[only+1];
 const cases={P1:p1,P2:p2,P3:p3};assert.ok(selected===null||cases[selected],'unknown --only case');
 const findings=[];for(const [id,run] of Object.entries(cases))if(!selected||id===selected)findings.push(await run());
 const checks=selected?[]:await controls(),after=hashes();
 const stable=JSON.stringify(before)===JSON.stringify(after);
 const report={schema:'nova-touchpad-audit.v1',checkedAt:new Date().toISOString(),runtime:process.version,
  synthetic:true,device:'NOT_RUN',servedBuild:'NOT_RUN',providerCalls:0,main18180Changes:0,
  sourceStable:stable,sourceHashes:after,findings,knownGoodChecks:checks,
  productStatus:findings.some(x=>!x.fixed)?'RED':'GREEN'};
 console.log(JSON.stringify(report,null,2));
 if(!stable||checks.some(x=>!x.passed))process.exitCode=2;
 else if(process.argv.includes('--assert-fixed')&&findings.some(x=>!x.fixed))process.exitCode=1;
})().catch(e=>{console.error(JSON.stringify({auditError:e.message}));process.exitCode=2;});

