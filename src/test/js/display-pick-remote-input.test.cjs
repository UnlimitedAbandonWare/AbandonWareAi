const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const flush=()=>new Promise(setImmediate);
// mountLens path (real glasses): #view token + fake DOM + remote-input stack loaded.
// On the glasses the arbiter is the ONLY input (keyboard:false): temple swipes and
// ring taps arrive as actions. The pinch pick layer must consume them exactly like
// the keydown path does via pickHandle at onGestureKey.
function lensPage(){
 const nodes={},events={},timers=new Map(),requests=[];let id=0;
 const doc={hidden:false,addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},getElementById:n=>nodes[n]||null,querySelector:()=>nodes.stage,createElement:()=>node()};
 function node(){const n={textContent:'',hidden:false,children:[],className:'',dataset:{},type:'',style:{setProperty(){},cssText:''},setAttribute(){},classList:{toggle(){}},ownerDocument:doc,clientHeight:260,
  appendChild(c){c.parent=n;n.children.push(c);},remove(){},replaceChildren(...c){n.children=[...c];}};
  Object.defineProperty(n,'scrollHeight',{get:()=>Math.max(1,Math.ceil(Array.from(n.textContent).length/12))*32.5});return n;}
 for(const name of ['stage','transcript','hint','status','nova-focus','nova-status','nova-draft','nova-question','nova-answer','gesture-pick','luna-tp','luna-title','luna-body','luna-page','luna-scripts'])nodes[name]=node();
 doc.body=node();
 nodes['gesture-pick'].hidden=true;nodes['luna-tp'].hidden=true;nodes['luna-scripts'].hidden=true;
 nodes.stage.clientHeight=582;nodes.status.clientHeight=21;nodes.hint.clientHeight=390;nodes['luna-body'].clientHeight=200;
 let reply={conversation:'',hint:''},failure=null;
 const host={document:doc,location:{hash:'#view='+'a'.repeat(64),search:''},URLSearchParams,AbortController,Intl,Date,console:{debug(){},warn(){}},localStorage:{getItem:()=>null,setItem(){}},
  requestAnimationFrame(fn){fn(0);return 1;},cancelAnimationFrame(){},setTimeout(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimeout:i=>timers.delete(i),addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},
  async fetch(url,opts){const body=JSON.parse(opts.body);requests.push({url,body});
   if(url.endsWith('/lens/gesture'))return{ok:true,status:200,json:async()=>({accepted:true,pick:body.pick})};
   if(failure)throw failure;return{ok:true,status:200,json:async()=>reply};}};
 doc.defaultView=host;host.window=host;host.self=host;host.globalThis=host;
 vm.createContext(host);
 for(const path of ['display-input-arbiter.js','display-remote-input.js','display-focus-flow.js','display-focus.js','meta/luna-teleprompter.js','meta/receiver.js'])vm.runInContext(fs.readFileSync('main/resources/static/assets/display/'+path,'utf8'),host);
 const remote=async g=>{const r=host.AW_INPUT.ingest({source:'GLASSES_L',type:'gesture',value:g});await flush();return r;};
 return {host,doc,nodes,requests,events,timers,set(v){reply=v;failure=null;},remote,
  async poll(){await host.DisplayReceiver.current.poll();await flush();},
  async fire(ms){for(const[tid,t]of[...timers]){if(t.ms===ms){timers.delete(tid);t.fn();}}await flush();},
  gestureCalls:()=>requests.filter(r=>r.url.endsWith('/lens/gesture'))};
}
const focusView=(extra={})=>({schemaVersion:1,active:false,phase:'ARMED',serverInstanceId:'boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:0,draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',renderReceiptTicket:null,gesture:{pick:null,seq:0,enabled:true},...extra});

// Pick layer parity: swipe/tap/double_tap must drive the open pick menu exactly like
// ArrowLeft/ArrowRight/Enter/Escape do on the keydown path.
test('remote gestures navigate and confirm the open pick layer (not the hidden hint)',async()=>{
 const p=lensPage();
 const longHint='가'.repeat(300);
 p.set({conversation:'',hint:longHint,hintId:'h1',display:{hintTtlMs:20000},focus:focusView()});await p.poll();
 const firstPage=p.nodes.hint.textContent;
 const r=await p.remote('single_tap');
 assert.equal(r.action,'SELECT');
 assert.equal(p.nodes['gesture-pick'].hidden,false,'pick layer must open');
 assert.equal(p.nodes['gesture-pick'].children.length,2,'nova+devin items (no luna block)');
 assert.match(p.nodes['gesture-pick'].children[0].className,/is-pick/,'item 0 picked initially');
 const r2=await p.remote('swipe_down');
 assert.equal(r2.action,'SCROLL_DOWN');
 assert.match(p.nodes['gesture-pick'].children[1].className,/is-pick/,'remote swipe must move the pick highlight');
 assert.equal(p.nodes.hint.textContent,firstPage,'hidden hint page must NOT move while pick is open');
 const r3=await p.remote('single_tap');
 assert.equal(r3.action,'SELECT');
 assert.equal(p.gestureCalls().length,1,'remote tap must confirm the pick');
 assert.equal(p.gestureCalls()[0].body.pick,'devin','swipe then tap selects devin');
 assert.equal(p.nodes['gesture-pick'].hidden,true,'pick layer closes after selection');
});

// Focus-active pick is a single 'close' item; every remote action used to be
// swallowed by the focus early-return, so glasses could never close focus.
test('remote SELECT confirms the focus pick item (close)',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:focusView({active:true,phase:'PRESENTING'})});await p.poll();
 const r=await p.remote('single_tap');
 assert.equal(r.action,'SELECT');
 assert.equal(p.nodes['gesture-pick'].hidden,false,'pick layer opens for close');
 assert.equal(p.nodes['gesture-pick'].children.length,1);
 const r2=await p.remote('single_tap');
 assert.equal(r2.action,'SELECT');
 assert.equal(p.gestureCalls().length,1,'remote tap must send the close gesture');
 assert.equal(p.gestureCalls()[0].body.pick,'close');
});

// BACK parity: double_tap closes the open pick layer without selecting.
test('remote BACK closes the open pick layer without a gesture call',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:focusView()});await p.poll();
 await p.remote('single_tap');
 assert.equal(p.nodes['gesture-pick'].hidden,false);
 const r=await p.remote('double_tap');
 assert.equal(r.action,'BACK');
 assert.equal(p.nodes['gesture-pick'].hidden,true,'BACK must close the pick layer');
 assert.equal(p.gestureCalls().length,0,'no gesture sent on dismiss');
});

// Auto page-advance must not run while the lens page is hidden — the wearer
// returns to the page they left, not a mid-deck page (round9 rank3, confirmed).
test('auto page-advance holds while document.hidden',async()=>{
 const p=lensPage();
 const longHint='가'.repeat(300);
 p.set({conversation:'',hint:longHint,hintId:'h1',display:{hintTtlMs:60000,autoPageMs:1000},focus:focusView()});await p.poll();
 const firstPage=p.nodes.hint.textContent;assert.ok(firstPage.length>0);
 assert.match(p.nodes.status.textContent,/힌트 1\//,'multi-page indicator visible');
 p.doc.hidden=true;
 await p.fire(1000);await p.fire(1000);
 assert.equal(p.nodes.hint.textContent,firstPage,'page must not advance while hidden');
 assert.match(p.nodes.status.textContent,/힌트 1\//,'page indicator must stay 1/x');
 p.doc.hidden=false;
 await p.fire(1000);
 assert.match(p.nodes.status.textContent,/힌트 2\//,'advance resumes when visible again');
});

// A menu belongs to its Focus/Conversate context; a poll may change modes before confirmation.
test('remote menu from Conversate cannot send its stale pick after Focus opens',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:focusView()});await p.poll();
 await p.remote('single_tap');await p.remote('swipe_down');
 assert.equal(p.nodes['gesture-pick'].children[1].dataset.pick,'devin');
 p.set({conversation:'',hint:'',focus:focusView({active:true,phase:'PRESENTING'})});await p.poll();
 assert.equal(p.nodes['gesture-pick'].hidden,true,'mode transition must dismiss the old menu');
 assert.equal(p.gestureCalls().length,0,'a poll cannot confirm a pick');
 await p.remote('single_tap');
 assert.equal(p.nodes['gesture-pick'].children.length,1);
 assert.equal(p.nodes['gesture-pick'].children[0].dataset.pick,'close');
 await p.remote('single_tap');
 assert.equal(p.gestureCalls().length,1);
 assert.equal(p.gestureCalls()[0].body.pick,'close','only the new mode selection can be sent');
});
test('remote close menu cannot send a stale close after Focus exits',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:focusView({active:true,phase:'PRESENTING'})});await p.poll();
 await p.remote('single_tap');
 assert.equal(p.nodes['gesture-pick'].children[0].dataset.pick,'close');
 p.set({conversation:'',hint:'',focus:focusView()});await p.poll();
 assert.equal(p.nodes['gesture-pick'].hidden,true,'mode transition must dismiss the old close menu');
 assert.equal(p.gestureCalls().length,0);
 await p.remote('single_tap');
 assert.equal(p.nodes['gesture-pick'].children.length,2);
 await p.remote('single_tap');
 assert.equal(p.gestureCalls().length,1);
 assert.equal(p.gestureCalls()[0].body.pick,'nova','fresh explicit selection uses the current mode');
});
