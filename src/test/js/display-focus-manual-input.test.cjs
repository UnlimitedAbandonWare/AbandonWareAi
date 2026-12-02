'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs');
const DIR=path.resolve(process.cwd(),'main/resources/static/assets/display');
const {mount}=require(path.join(DIR,'display-focus-controls.js'));
const {createClient}=require(path.join(DIR,'display-conversate.js'));
const flush=()=>new Promise(setImmediate);
function deferred(){let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};}
async function fixture({initial={},hold=false,denied=0,prepared={}}={}){
 const nodes=new Map(),routes=[],listeners=new Map();let controls,micCalls=0,sequence=0,activated=false;
 const gate=deferred(),html=fs.readFileSync(path.join(DIR,'index.html'),'utf8');
 function node(tag,attributes=''){
  let value='';const n={tagName:tag.toUpperCase(),type:(attributes.match(/\btype="([^"]+)"/)||[])[1]||'',checked:/\bchecked\b/.test(attributes),disabled:/\bdisabled\b/.test(attributes),hidden:/\bhidden\b/.test(attributes),textContent:'',children:[],dataset:{},style:{},
   append(...rows){this.children.push(...rows);},replaceChildren(...rows){this.children=[...rows];},removeAttribute(name){delete this[name];},setAttribute(name,v){this[name]=v;},addEventListener(){},removeEventListener(){},focus(){}};
  Object.defineProperty(n,'options',{get:()=>n.children.filter(r=>r.tagName==='OPTION')});
  Object.defineProperty(n,'value',{get:()=>n.tagName==='SELECT'&&!n.options.some(r=>r.value===value)?'':value,set:v=>{value=String(v??'');if(n.tagName==='SELECT'&&!n.options.some(r=>r.value===value))value='';}});return n;
 }
 for(const m of html.matchAll(/<([a-z][a-z0-9]*)\b([^>]*\bid="([^"]+)"[^>]*)>/g)){
  const [,tag,attrs,id]=m,n=node(tag,attrs);nodes.set(id,n);
  if(tag==='select'){const body=html.slice(m.index+m[0].length,html.indexOf('</select>',m.index));for(const option of body.matchAll(/<option\b([^>]*)>[\s\S]*?<\/option>/g)){const o=node('option',option[1]);o.value=(option[1].match(/\bvalue="([^"]*)"/)||[])[1]||'';o.selected=/\bselected\b/.test(option[1]);n.append(o);}n.value=(n.options.find(o=>o.selected)||n.options[0])?.value||'';}
 }
 const document={hidden:false,getElementById:id=>nodes.get(id)||null,createElement:tag=>node(tag),addEventListener(name,fn){listeners.set('doc:'+name,[...(listeners.get('doc:'+name)||[]),fn]);},removeEventListener(){}};
 const host={document,Date,setTimeout:()=>1,clearTimeout(){},crypto:{randomUUID:()=>`00000000-0000-4000-8000-${String(++sequence).padStart(12,'0')}`},navigator:{mediaDevices:{getUserMedia(){micCalls++;throw Error('manual input must not request media');}}},
  NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){},dismiss(){},reset(){}}),receiptSender:()=>()=>{}},addEventListener:(n,f)=>listeners.set(n,[f]),removeEventListener(){}};
 const base={assistId:'11111111-1111-4111-8111-111111111111',epoch:1,version:1,state:'PAUSED',reason:'OUTPUT_PAUSED',ready:false,focusProducer:false,role:'STANDALONE',audioAvailable:false,audioState:'OFF',caption:null,card:null,captionTtlMs:8000,cardTtlMs:0,hintsEnabled:true,processing:false,testStatus:{canClaimProducer:true,relay:{activeEventOwner:'none',eventOwner:'OTHER CLIENT'}},...initial};
 const focus={serverInstanceId:'synthetic-server',activationId:'synthetic-activation',active:true,phase:'LISTENING',answerVersion:0};
 const settings={enabled:true,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{sequentialTextEnabled:true,charIntervalMs:80,maxVisibleLines:6,autoFadeEnabled:false,tailHoldMs:5000,fadeMs:300},snapshot:{enabled:false,cameraAllowed:false,source:'FOLD_REAR'},answerSelection:{mode:'AUTO',modelId:null,routing:{executionTarget:'AUTO',fallbackAllowed:true}},lunaScripts:[],cameraAliases:[]};
 const response=(body,status=200)=>({ok:status===200,status,headers:{get:()=>null},json:async()=>body});
 const client=createClient({transcription:true,standalone:true,uuid:host.crypto.randomUUID,setTimer:()=>1,clearTimer(){},onChange:s=>controls?.update(s),fetchImpl:async(url,init)=>{
  const route=url.replace('/api/assist/display/',''),body=JSON.parse(init.body);routes.push({route,body,signal:init.signal});
  if(route==='phone-test'&&body.activate){if(hold)await gate.promise;if(denied)return response({reason:'event_owner_required'},denied);activated=true;return response({...base,version:2,state:'RUNNING',reason:'READY',ready:true,focusProducer:true,...prepared});}
  if(route==='phone-test'||route==='poll')return response(activated?{...base,version:2,state:'RUNNING',reason:'READY',ready:true,focusProducer:true,...prepared}:base);
  if(route==='focus/settings/read')return response({settingsVersion:1,settings,cacheScope:'a'.repeat(64)});
  if(route==='focus/history')return response({items:[],hasMore:false});
  if(route==='focus/open')return response(focus);
  if(route==='focus/close')return response({...focus,active:false});
  if(route==='focus/input/status')return response({accepted:false});
  if(route==='focus/input')return response(focus);
  throw Error('Unexpected route: '+route);
 }});
 controls=mount({host,document,client});client.start();await flush();await flush();
 return {client,controls,host,document,routes,node:id=>nodes.get(id),release:()=>gate.resolve(),get micCalls(){return micCalls;},click:()=>nodes.get('nova-open').onclick(),
  event(name){for(const fn of listeners.get(name)||[])fn();},dispose(){controls.dispose();client.dispose();}};
}
const claims=f=>f.routes.filter(r=>r.route==='phone-test'&&r.body.activate===true);
const opens=f=>f.routes.filter(r=>r.route==='focus/open');

test('manual text entry prepares its own producer before open without microphone or model calls',async()=>{
 const f=await fixture();assert.equal(f.node('nova-open').disabled,false,'safe PAUSED manual entry must be enabled');await f.click();await flush();
 assert.equal(claims(f).length,1);assert.equal(opens(f).length,1);assert.ok(f.routes.indexOf(claims(f)[0])<f.routes.indexOf(opens(f)[0]));
 assert.equal(claims(f)[0].body.assistId,'11111111-1111-4111-8111-111111111111');assert.equal(claims(f)[0].body.epoch,1);assert.equal(f.micCalls,0);
 assert.equal(f.routes.some(r=>r.route.startsWith('audio/')||r.route==='focus/input'),false);assert.equal(f.node('nova-question').disabled,false,'owned settings must enable the existing textarea');f.dispose();
});
test('already owned manual entry opens directly without producer preparation',async()=>{
 const f=await fixture({initial:{ready:true,state:'RUNNING',reason:'READY',focusProducer:true}});await f.click();assert.equal(claims(f).length,0);assert.equal(opens(f).length,1);assert.equal(f.micCalls,0);f.dispose();
});
for(const [label,initial] of [
 ['foreign owner',{testStatus:{canClaimProducer:false,relay:{activeEventOwner:'foreign'}}}],
 ['another same-owner producer',{testStatus:{canClaimProducer:true,relay:{activeEventOwner:'other-client'}}}],
 ['unknown ownership',{testStatus:{canClaimProducer:true}}],
 ['linked phone',{role:'PHONE'}],
 ['unrelated failure',{reason:'PROCESSING_FAILED'}]
])test('manual preparation preserves '+label+' boundary even on programmatic activation',async()=>{
 const f=await fixture({initial});assert.equal(f.node('nova-open').disabled,true);await f.click();assert.equal(claims(f).length,0);assert.equal(opens(f).length,0);f.dispose();
});
test('duplicate manual clicks share one pending preparation and one open',async()=>{
 const f=await fixture({hold:true}),a=f.click(),b=f.click();await flush();assert.equal(claims(f).length,1);assert.equal(f.node('nova-open').disabled,true);f.release();await Promise.all([a,b]);assert.equal(opens(f).length,1);f.dispose();
});
for(const denied of [401,403,429])test('manual preparation HTTP '+denied+' never opens or retries activation',async()=>{
 const f=await fixture({denied});await f.click();await flush();assert.equal(claims(f).length,1);assert.equal(opens(f).length,0);assert.equal(f.micCalls,0);assert.ok(f.node('nf-status').textContent);f.dispose();
});
test('a successful preparation response without producer authority cannot open',async()=>{
 const f=await fixture({prepared:{focusProducer:false}});await f.click();assert.equal(claims(f).length,1);assert.equal(opens(f).length,0);f.dispose();
});
for(const action of ['close','pagehide','hide','dispose','scope-change'])test('late manual preparation cannot open after '+action,async()=>{
 const f=await fixture({hold:true}),pending=f.click();await flush();assert.equal(claims(f).length,1);
 if(action==='close')await f.controls.close();
 if(action==='pagehide')f.event('pagehide');
 if(action==='hide'){f.document.hidden=true;f.event('doc:visibilitychange');}
 if(action==='dispose')f.controls.dispose();
 if(action==='scope-change'){f.client.state.assistId='22222222-2222-4222-8222-222222222222';f.client.state.epoch=2;f.controls.update(f.client.state);}
 f.release();await pending;await flush();assert.equal(opens(f).length,0);assert.equal(f.micCalls,0);f.dispose();
});
