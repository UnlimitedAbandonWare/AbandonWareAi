'use strict';
// R8 offline audit: execute complete, unchanged script bytes in HTML order.
// Browser primitives and HTTP replies are synthetic. No sockets or media are used.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const crypto=require('node:crypto'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..'),base='main/resources/static/assets/display/';
const flush=()=>new Promise(setImmediate),snap=new Map();
function read(p){if(!snap.has(p))snap.set(p,fs.readFileSync(path.join(root,p),'utf8'));return snap.get(p);}
function scripts(html){return [...read(html).matchAll(/<script\b[^>]*\bsrc="([^"]+)"[^>]*>/g)].map(m=>path.posix.normalize(path.posix.join(path.posix.dirname(html),m[1].split('?')[0])));}
const lensHtml=base+'meta/index.html',appHtml=base+'index.html';
const lensScripts=scripts(lensHtml),appScripts=scripts(appHtml);
for(const p of [...lensScripts,...appScripts,'src/test/js/display-gesture-trigger.test.cjs','src/test/js/display-luna-teleprompter.test.cjs','src/test/js/display-input-arbiter.test.cjs'])read(p);
const hash=s=>crypto.createHash('sha256').update(s).digest('hex');
let assertions=0;
function eq(actual,expected,message){assertions++;assert.deepEqual(actual,expected,message);}
function ok(actual,message){assertions++;assert.ok(actual,message);}
function storage(){const m=new Map();return {getItem:k=>m.get(k)||null,setItem:(k,v)=>m.set(k,String(v)),removeItem:k=>m.delete(k)};}
function dom(html){
 const all=[],ids=new Map(),events={};let doc;
 function node(tag='div',attrs={}){
  const n={tagName:tag.toUpperCase(),type:attrs.type||'',children:[],dataset:{},attributes:{...attrs},textContent:'',value:attrs.value||'',hidden:'hidden'in attrs,checked:'checked'in attrs,disabled:'disabled'in attrs,open:false,files:[],className:attrs.class||'',clientHeight:260,clientWidth:320,style:{setProperty(k,v){this[k]=v;}},ownerDocument:null,
   setAttribute(k,v){this.attributes[k]=String(v);if(k==='id')this.id=v;if(k==='hidden')this.hidden=true;},getAttribute(k){return this.attributes[k]??null;},hasAttribute(k){return k in this.attributes;},removeAttribute(k){delete this.attributes[k];if(k==='hidden')this.hidden=false;},
   append(...items){for(const c of items)this.appendChild(c);},appendChild(c){c.parentNode=c.parentElement=this;this.children.push(c);return c;},replaceChildren(...items){this.children=[];this.append(...items);},remove(){if(this.parentNode)this.parentNode.children=this.parentNode.children.filter(c=>c!==this);},
   add(c){this.appendChild(c);},focus(){doc.activeElement=this;},click(){this.clicks=(this.clicks||0)+1;return this.onclick?.({target:this,preventDefault(){}});},getClientRects(){return this.hidden?[]:[{}];},addEventListener(k,f){(this.events??={})[k]=f;},removeEventListener(k){delete this.events?.[k];},
   querySelector(s){return this.querySelectorAll(s)[0]||null;},querySelectorAll(s){return select(s,this.children.flatMap(c=>[c,...descendants(c)]));},closest(){return null;},cloneNode(){return node(tag,attrs);},getBoundingClientRect(){return {width:this.clientWidth,height:this.clientHeight};}};
  let id='';Object.defineProperty(n,'id',{get:()=>id,set:v=>{id=String(v);ids.set(id,n);}});if(attrs.id)n.id=attrs.id;
  Object.defineProperty(n,'lastElementChild',{get:()=>n.children.at(-1)});Object.defineProperty(n,'options',{get:()=>n.children});
  Object.defineProperty(n,'scrollHeight',{get:()=>Math.max(1,Math.ceil(Array.from(n.textContent).length/12))*32.5});
  n.classList={add(...c){n.className=[...new Set([...n.className.split(' '),...c])].join(' ');},remove(c){n.className=n.className.split(' ').filter(x=>x!==c).join(' ');},contains:c=>n.className.split(' ').includes(c),toggle(c,force){const on=force??!this.contains(c);if(on)this.add(c);else this.remove(c);return on;}};
  for(const [k,v]of Object.entries(attrs))if(k.startsWith('data-'))n.dataset[k.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]=v;
  all.push(n);return n;
 }
 const descendants=n=>n.children.flatMap(c=>[c,...descendants(c)]);
 function select(s,pool=all){if(s.startsWith('#'))return pool.filter(n=>n.id===s.slice(1));if(s==='.focusable'||s==='.stage')return pool.filter(n=>n.className.split(' ').includes(s.slice(1)));if(s.includes('aria-modal')||s.includes('dialog[open]'))return [];return pool.filter(n=>n.tagName===s.toUpperCase());}
 doc={hidden:false,visibilityState:'visible',getElementById:id=>ids.get(id)||null,querySelector:s=>select(s)[0]||null,querySelectorAll:s=>select(s),createElement:tag=>{const n=node(tag);n.ownerDocument=doc;return n;},addEventListener(k,f){(events[k]??=[]).push(f);},removeEventListener(k,f){events[k]=(events[k]||[]).filter(x=>x!==f);}};
 const stack=[];
 for(const m of html.matchAll(/<(\/)?([a-zA-Z][\w-]*)\b([^>]*)>/g)){
  const tag=m[2].toLowerCase();if(['script','style'].includes(tag))continue;
  if(m[1]){if(stack.at(-1)?.tagName===tag.toUpperCase())stack.pop();continue;}
  const attrs={};for(const a of m[3].matchAll(/([\w:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g))attrs[a[1]]=a[2]??a[3]??a[4]??'';
  const n=node(tag,attrs);n.ownerDocument=doc;if(stack.length)stack.at(-1).append(n);if(tag==='body')doc.body=n;if(tag==='html')doc.documentElement=n;
  if(!['meta','link','input','br','hr','img','source'].includes(tag))stack.push(n);
 }
 doc.body??=node('body');doc.documentElement??=node('html');doc.activeElement=doc.body;
 for(const n of all)n.ownerDocument=doc;
 return {doc,events,nodes:ids};
}
function focus(active=false,enabled=true,extra={}){return {schemaVersion:1,active,phase:active?'LISTENING':'ARMED',serverInstanceId:'audit-boot',activationId:'audit-activation',turnId:'audit-turn',stateVersion:1,answerVersion:0,draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',renderReceiptTicket:null,gesture:{pick:null,seq:0,enabled},luna:null,...extra};}
function mount(kind='lens',full=true,options={}){
 const html=kind==='lens'?lensHtml:appHtml,{doc,events,nodes}=dom(read(html)),requests=[],timers=new Map(),frames=new Map(),errors=[];let serial=0,clock=1000,client,releaseSettings,releaseOpen;
 let reply=kind==='lens'?{conversation:'',hint:'',focus:focus()}:{assistId:'12345678-1234-4234-8234-123456789abc',epoch:1,version:1,ready:true,role:'STANDALONE',focusProducer:true,audioAvailable:false,audioState:'READY',caption:null,card:null,captionTtlMs:0,cardTtlMs:0,hintsEnabled:false,focus:focus(false),testStatus:{relay:{eventOwner:'THIS DEVICE',segmentSeconds:0,enabled:true},canClaimProducer:true}};
 class FakeDate extends Date{static now(){return clock;}}
 if(options.initialGesture)reply.focus=focus(false,true,{gesture:{enabled:true,...options.initialGesture}});
 const settings={enabled:true,gestureTriggerEnabled:true,wakeWord:'synthetic',cameraWakeWord:'synthetic-camera',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{},snapshot:{enabled:false,source:'FOLD_REAR',cameraAllowed:false},renderTarget:'lens',lunaScripts:[]};
 const response=payload=>({ok:true,status:200,headers:{get:()=>null},json:async()=>payload});
 const host={document:doc,location:{hash:kind==='lens'?'#view='+'a'.repeat(64):'',href:'https://offline.invalid/assets/display/'+(kind==='lens'?'meta/index.html':'index.html'),search:''},navigator:{},URL,URLSearchParams,AbortController,Intl,Date:FakeDate,performance:{now:()=>clock},crypto:{randomUUID:()=> '12345678-1234-4234-8234-123456789abc'},localStorage:storage(),sessionStorage:storage(),TextDecoder,TextEncoder,Uint8Array,Uint8ClampedArray,ArrayBuffer,
  console:{debug(){},warn(){},error(...a){errors.push(a.map(String).join(' '));}},getComputedStyle:el=>({fontSize:el.style.fontSize||'26px',lineHeight:'32.5px',paddingTop:'0px',paddingBottom:'0px',rowGap:'10px'}),
  setTimeout(fn,ms){const id=++serial;timers.set(id,{fn,ms});return id;},clearTimeout:id=>timers.delete(id),setInterval(fn,ms){const id=++serial;timers.set(id,{fn,ms,interval:true});return id;},clearInterval:id=>timers.delete(id),requestAnimationFrame(fn){const id=++serial;frames.set(id,fn);return id;},cancelAnimationFrame:id=>frames.delete(id),
  addEventListener(k,f){(events[k]??=[]).push(f);},removeEventListener(k,f){events[k]=(events[k]||[]).filter(x=>x!==f);},
  async fetch(url,opts={}){assert.ok(String(url).startsWith('/api/'),'offline transport allowlist');const body=opts.body?JSON.parse(opts.body):{};requests.push({url,body});let payload=reply;
   if(url.endsWith('/lens/gesture'))payload={accepted:true,pick:body.pick};
   else if(url.endsWith('/focus/settings')||url.endsWith('/focus/settings/read')){payload={settingsVersion:1,settings};if(options.holdSettings)return new Promise(resolve=>releaseSettings=()=>{options.holdSettings=false;resolve(response(payload));});}
   else if(url.endsWith('/focus/open')){payload=focus(true,true,{stateVersion:2,renderTarget:'fold'});if(options.holdOpen)return new Promise(resolve=>releaseOpen=()=>{options.holdOpen=false;resolve(response(payload));});reply={...reply,focus:payload};}
   else if(url.endsWith('/focus/close')){reply={...reply,focus:focus(false,false,{stateVersion:2})};payload=reply.focus;}
   else if(url.includes('catalog')||url.includes('/models'))payload=[];
   return response(payload);}
 };
 host.window=host;host.self=host;host.globalThis=host;doc.defaultView=host;
 const loaded=kind==='lens'?(full?lensScripts:[base+'display-focus-flow.js',base+'display-focus.js',base+'meta/receiver.js']):appScripts;
 const inline=[...read(html).matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)].filter(m=>! /\bsrc=/.test(m[1])).map(m=>m[2]);
 vm.createContext(host);
 for(const code of inline)vm.runInContext(code,host,{filename:html+'#inline',timeout:5000});
 for(const p of loaded){vm.runInContext(read(p),host,{filename:p,timeout:5000});
  if(p===base+'display-conversate.js'){const make=host.DisplayConversate.createClient;host.DisplayConversate.createClient=o=>(client=make(o));}
 }
 return {host,doc,nodes,events,timers,requests,loaded,inlineCount:inline.length,errors,get client(){return client;},
  releaseSettings(){assert.ok(releaseSettings,'settings read must be pending');releaseSettings();},releaseOpen(){assert.ok(releaseOpen,'open must be pending');releaseOpen();},
  set(v){reply=kind==='lens'?v:{...reply,...v};},
  async poll(){if(kind==='lens')await host.DisplayReceiver.current.poll();else{await flush();const pending=[...timers].find(([,t])=>t.fn.name==='tick');assert.ok(pending,'real Conversate poll timer exists');timers.delete(pending[0]);await pending[1].fn();}await flush();await flush();},
  async key(key,extra={}){clock+=200;const e={key,target:doc.body,defaultPrevented:false,preventDefault(){this.defaultPrevented=true;},...extra};for(const f of [...events.keydown||[]])f(e);await flush();await flush();return e.defaultPrevented;},
  async event(name){for(const f of [...events[name]||[]])f({});await flush();},
  gesture:()=>requests.filter(r=>r.url.endsWith('/lens/gesture')).map(r=>r.body.pick),
  close(){if(kind==='lens')host.DisplayReceiver.current.dispose();else for(const f of events.pagehide||[])f({});},
 };
}
const cases=[],onlyIndex=process.argv.indexOf('--only'),only=onlyIndex>=0?process.argv[onlyIndex+1]:null;
async function run(id,fn){if(only&&!id.startsWith(only))return;const start=assertions;try{const observed=await fn();cases.push({id,status:'PASS',assertions:assertions-start,observed});}catch(e){cases.push({id,status:e.code==='ERR_ASSERTION'?'FAIL':'HARNESS_ERROR',assertions:assertions-start,error:e.message.split('\n')[0],actual:e.actual,expected:e.expected});}}
async function lens(active,enabled,full=true){const p=mount('lens',full);await flush();p.set({conversation:'',hint:'',focus:focus(active,enabled)});await p.poll();ok(p.host.DisplayReceiver.current,'receiver mounted');if(full)ok(p.host.AW_INPUT,'actual remote input initialized');return p;}
(async()=>{
 await run('C0_complete_script_mount',async()=>{const p=await lens(false,true);try{eq(p.loaded,lensScripts,'lens HTML order');eq(p.loaded.length,7,'lens full-script count');eq(p.errors,[],'no masked boot errors');return {scripts:p.loaded.length};}finally{p.close();}});
 for(const full of [false,true])await run(full?'P1_full_active_select_close':'C1_slim_active_select_close',async()=>{const p=await lens(true,true,full);try{eq(p.nodes.get('nova-focus').hidden,false,'Focus is active');await p.key('Enter');eq(p.nodes.get('gesture-pick').hidden,false,'active Focus Enter opens picker');eq(Array.from(p.nodes.get('gesture-pick').children,c=>c.dataset.pick),['close'],'only close is offered');await p.key('Enter');eq(p.gesture(),['close'],'exactly one close gesture');return {picker:true,closePosts:1};}finally{p.close();}});
 await run('C2_full_idle_select_cancel',async()=>{const p=await lens(false,true);try{await p.key('Enter');eq(p.nodes.get('gesture-pick').hidden,false,'idle picker open');await p.key('ArrowUp');eq(p.nodes.get('gesture-pick').hidden,true,'cancel closes picker');eq(p.gesture(),[],'cancel never submits');await p.key('Enter');await p.key('Enter');eq(p.gesture(),['nova'],'reopen can submit once');}finally{p.close();}});
 await run('C3_full_focus_off',async()=>{const p=await lens(true,false);try{await p.key('Enter');eq(p.nodes.get('gesture-pick').hidden,true,'OFF cannot open picker');eq(p.gesture(),[],'OFF sends no gesture');}finally{p.close();}});
 await run('C4_full_edit_repeat_guard',async()=>{const p=await lens(false,true);try{await p.key('Enter',{repeat:true});await p.key('Enter',{target:{tagName:'TEXTAREA'}});await p.key('Enter',{isComposing:true});eq(p.nodes.get('gesture-pick').hidden,true,'guarded events do not open');eq(p.gesture(),[],'guarded events do not submit');}finally{p.close();}});
 await run('C5_full_pagehide_disposes',async()=>{const p=await lens(false,true);await p.key('Enter');await p.event('pagehide');eq(p.nodes.get('gesture-pick').hidden,true,'pagehide closes picker');eq((p.events.keydown||[]).length,0,'disposed keyboard listener');eq(p.gesture(),[],'pagehide never submits');});
 await run('C6_full_app_mount',async()=>{const p=mount('app');try{await flush();await flush();ok(p.client,'real Conversate client captured');ok(p.host.AW_INPUT,'real app remote input initialized');eq(p.loaded,appScripts,'all app script order');eq(p.loaded.length,13,'full app script count');eq(p.inlineCount,1,'manifest inline script also executes');eq(p.errors,[],'no masked app errors');await p.poll();eq(p.client.state.connection,'READY','synthetic server state applies');return {scripts:p.loaded.length,inline:p.inlineCount,state:p.client.state.connection};}finally{p.close();}});
 for(const id of ['nf-camera-aliases','nf-luna-scripts','nf-answer-instruction','nf-memory-text'])await run('P4_full_app_textarea_enter_'+id,async()=>{const p=mount('app');try{await flush();await p.poll();const textarea=p.nodes.get(id);ok(textarea,'actual HTML field exists');eq(textarea.tagName,'TEXTAREA','actual HTML field type');for(let n=textarea;n;n=n.parentNode){n.hidden=false;n.open=true;}textarea.focus();const prevented=await p.key('Enter',{target:textarea});eq(prevented,false,'text composition Enter must keep native textarea behavior');return {field:id,prevented};}finally{p.close();}});
 await run('C7_full_app_input_enter',async()=>{const p=mount('app');try{await flush();await p.poll();const input=p.doc.createElement('input');p.doc.body.append(input);input.focus();eq(await p.key('Enter',{target:input}),false,'input typing is preserved');}finally{p.close();}});
 await run('C8_full_app_active_back_closes',async()=>{const p=mount('app');try{await flush();p.set({focus:focus(true,true,{renderTarget:'fold'})});await p.poll();const before=p.requests.filter(r=>r.url.endsWith('/focus/close')).length;await p.key('Escape');eq(p.requests.filter(r=>r.url.endsWith('/focus/close')).length-before,1,'BACK closes actual Fold focus once');}finally{p.close();}});
 await run('C9_full_app_settings_contract',async()=>{const p=mount('app');try{await flush();await flush();eq(p.nodes.get('nf-gesture-trigger').checked,true,'real settings/read paints enabled gesture');eq(p.nodes.get('nf-save').disabled,false,'settings read completes');}finally{p.close();}});
 await run('P2_full_app_close_during_open',async()=>{const p=mount('app',true,{holdOpen:true});try{await flush();await flush();eq(p.nodes.get('nf-gesture-trigger').checked,true,'settings enabled before input');p.set({focus:focus(false,true,{gesture:{enabled:true,pick:'nova',seq:1}})});await p.poll();eq(p.requests.filter(r=>r.url.endsWith('/focus/open')).length,1,'open is pending');p.set({focus:focus(true,true,{renderTarget:'fold',gesture:{enabled:true,pick:'close',seq:2}})});await p.poll();p.releaseOpen();await flush();await p.poll();eq(p.requests.filter(r=>r.url.endsWith('/focus/close')).length,1,'new close pick executes exactly once despite older pending open');}finally{p.close();}});
 await run('P3_full_app_first_pick_waits_for_settings',async()=>{const p=mount('app',true,{holdSettings:true,initialGesture:{pick:'nova',seq:3}});try{await flush();eq(p.requests.filter(r=>r.url.endsWith('/focus/open')).length,0,'pending settings gate');p.releaseSettings();await flush();await flush();eq(p.nodes.get('nf-gesture-trigger').checked,true,'settings readback is enabled');await p.poll();eq(p.requests.filter(r=>r.url.endsWith('/focus/open')).length,1,'same first pick executes once after settings readback');}finally{p.close();}});
 ok(cases.length>0,'at least one selected case executed');
 const sourceHashes=Object.fromEntries([...snap].map(([p,s])=>[p,hash(s)]));
 const changed=[...snap].filter(([p,s])=>hash(fs.readFileSync(path.join(root,p)))!==hash(s)).map(([p])=>p);
 const result={schema:'nova-input-mount-audit.v1',checkedAt:new Date().toISOString(),runtime:process.version,synthetic:true,wholeProductScriptBytes:true,lensScripts,appScripts,cases,caseCount:cases.length,assertions,sourceHashes,sourceStable:changed.length===0,changedInputs:changed,productStatus:cases.some(c=>c.status==='FAIL')?'RED':'GREEN',harnessStatus:cases.some(c=>c.status==='HARNESS_ERROR')?'ERROR':'PASS',device:'NOT_RUN',servedBuild:'NOT_RUN',providerSpeedMs:null,inputToVisibleMs:null,providerCalls:0,main18180Changes:0};
 console.log(JSON.stringify(result,null,2));
 process.exitCode=changed.length||result.harnessStatus==='ERROR'?2:process.argv.includes('--assert-fixed')&&result.productStatus==='RED'?1:0;
})().catch(e=>{console.error(JSON.stringify({harnessError:e.message}));process.exitCode=2;});
