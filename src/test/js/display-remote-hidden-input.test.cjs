const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const flush=()=>new Promise(setImmediate);
// mountLens path (real glasses): the arbiter is the ONLY input (keyboard:false).
// The keydown path ignores every gesture while document.hidden (ignoreGestureEvent),
// but remote/temple input reaches the lens onAction directly — the same hidden
// guard must apply so a swipe while the display sleeps cannot move the hint page
// or open the pick layer ("lost page" class, same policy as the hidden
// auto-advance hold).
function lensPage(){
 const nodes={},events={},timers=new Map(),requests=[];let id=0;
 const doc={hidden:false,addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},getElementById:n=>nodes[n]||null,querySelector:()=>nodes.stage,createElement:()=>node()};
 function node(){const n={textContent:'',hidden:false,children:[],className:'',dataset:{},type:'',style:{setProperty(){},cssText:''},setAttribute(){},classList:{toggle(){}},ownerDocument:doc,clientHeight:260,
  appendChild(c){c.parent=n;n.children.push(c);},remove(){},replaceChildren(...c){n.children=[...c];}};
  Object.defineProperty(n,'scrollHeight',{get:()=>Math.max(1,Math.ceil(Array.from(n.textContent).length/12))*32.5});return n;}
 for(const name of ['stage','transcript','hint','status','gesture-pick'])nodes[name]=node();
 doc.body=node();nodes['gesture-pick'].hidden=true;
 nodes.stage.clientHeight=582;nodes.status.clientHeight=21;nodes.hint.clientHeight=390;
 let reply={conversation:'',hint:''};
 const host={document:doc,location:{hash:'#view='+'a'.repeat(64),search:''},URLSearchParams,AbortController,Intl,Date,console:{debug(){},warn(){}},localStorage:{getItem:()=>null,setItem(){}},
  requestAnimationFrame(fn){fn(0);return 1;},cancelAnimationFrame(){},setTimeout(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimeout:i=>timers.delete(i),addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},
  async fetch(url,opts){requests.push({url,body:JSON.parse(opts.body)});return{ok:true,status:200,json:async()=>reply};}};
 doc.defaultView=host;host.window=host;host.self=host;host.globalThis=host;
 vm.createContext(host);
 for(const path of ['display-input-arbiter.js','display-remote-input.js','meta/receiver.js'])vm.runInContext(fs.readFileSync('main/resources/static/assets/display/'+path,'utf8'),host);
 return {host,doc,nodes,requests,
  set(v){reply=v;},
  remote:async g=>{const r=host.AW_INPUT.ingest({source:'GLASSES_L',type:'gesture',value:g});await flush();return r;},
  async poll(){await host.DisplayReceiver.current.poll();await flush();}};
}
const focusView=(extra={})=>({schemaVersion:1,active:false,phase:'ARMED',serverInstanceId:'boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:0,draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',renderReceiptTicket:null,gesture:{pick:null,seq:0,enabled:true},...extra});

test('remote scroll while document.hidden must not move the lens hint page',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'가'.repeat(300),hintId:'h1',display:{hintTtlMs:60000,autoPageMs:0},focus:focusView()});await p.poll();
 const firstPage=p.nodes.hint.textContent;assert.ok(firstPage.length>0);
 assert.match(p.nodes.status.textContent,/힌트 1\//,'multi-page hint rendered');
 p.doc.hidden=true; // temple swipe while the display sleeps
 const r=await p.remote('swipe_down');
 assert.equal(r.accepted,true,'arbiter still records the physical input');
 assert.equal(r.action,'SCROLL_DOWN');
 assert.equal(p.nodes.hint.textContent,firstPage,'hidden input must not change the visible page');
 assert.match(p.nodes.status.textContent,/힌트 1\//,'page indicator must stay 1/x');
});

test('remote SELECT while document.hidden must not open the pick layer',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:focusView()});await p.poll();
 p.doc.hidden=true;
 const r=await p.remote('single_tap');
 assert.equal(r.action,'SELECT');
 assert.equal(p.nodes['gesture-pick'].hidden,true,'pick layer must stay closed while hidden');
});

test('remote input still works once the page is visible again',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'가'.repeat(300),hintId:'h1',display:{hintTtlMs:60000,autoPageMs:0},focus:focusView()});await p.poll();
 const firstPage=p.nodes.hint.textContent;
 p.doc.hidden=true;await p.remote('swipe_down');
 assert.equal(p.nodes.hint.textContent,firstPage,'held while hidden');
 p.doc.hidden=false;
 const r=await p.remote('swipe_down');
 assert.equal(r.action,'SCROLL_DOWN');
 assert.match(p.nodes.status.textContent,/힌트 2\//,'visible swipe must still advance the page');
});
