const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const flush=()=>new Promise(setImmediate);
// mountLens path (real glasses): #view token + fake DOM + remote-input stack loaded.
// The remote arbiter is the ONLY input on MRBD - its actions must reach the luna
// teleprompter exactly like keyboard arrows do via onGestureKey.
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
 const key=async k=>{let prevented=false;for(const fn of events.keydown||[])fn({key:k,preventDefault(){prevented=true;}});await flush();return prevented;};
 const remote=async g=>{const r=host.AW_INPUT.ingest({source:'GLASSES_L',type:'gesture',value:g});await flush();return r;};
 return {host,nodes,requests,events,timers,set(v){reply=v;failure=null;},key,remote,
  async poll(){await host.DisplayReceiver.current.poll();await flush();},
  gestureCalls:()=>requests.filter(r=>r.url.endsWith('/lens/gesture'))};
}
const focusView=(extra={})=>({schemaVersion:1,active:false,phase:'ARMED',serverInstanceId:'boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:0,draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',renderReceiptTicket:null,gesture:{pick:null,seq:0,enabled:true},...extra});
const lunaBlock=(over={})=>({active:true,scriptIndex:0,scriptCount:2,version:1,title:'첫째',text:'',titles:['첫째','둘째'],...over});
const lunaFocus=(gestureOn,luna)=>focusView({gesture:{pick:null,seq:0,enabled:gestureOn},luna});

// Remote swipe must page the teleprompter exactly like ArrowRight on the keyboard.
test('remote SCROLL_DOWN pages the luna teleprompter (not the hidden hint)',async()=>{
 const p=lensPage();
 const paras=[0,1,2,3].map(i=>'문단'+(i+1)+' '+'가나다라마바사아자차 '.repeat(3)).join('\n\n');
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({text:paras}))});await p.poll();
 assert.equal(p.nodes['luna-tp'].hidden,false,'teleprompter shown');
 const first=p.nodes['luna-body'].textContent;assert.match(p.nodes['luna-page'].textContent,/^1\/4$/);
 const r=await p.remote('swipe_down');
 assert.equal(r.action,'SCROLL_DOWN','arbiter resolved the swipe');
 assert.notEqual(p.nodes['luna-body'].textContent,first,'remote swipe must page the script');
 assert.match(p.nodes['luna-page'].textContent,/^2\/4$/);
 const r2=await p.remote('swipe_up');
 assert.equal(r2.action,'SCROLL_UP');
 assert.equal(p.nodes['luna-body'].textContent,first,'remote swipe_up pages back');
});

// Remote tap on the teleprompter opens the script list (keyboard Enter parity), not the pick layer.
test('remote SELECT opens the luna script list - pick layer stays shut',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({text:'본문'}))});await p.poll();
 const r=await p.remote('single_tap');
 assert.equal(r.action,'SELECT');
 assert.equal(p.nodes['luna-scripts'].hidden,false,'script list must open');
 assert.equal(p.nodes['gesture-pick'].hidden,true,'pick layer must NOT open while luna is up');
 const r2=await p.remote('swipe_down');assert.equal(r2.action,'SCROLL_DOWN');
 assert.equal(p.nodes['luna-scripts'].children[1].className,'gesture-item is-pick','remote swipe moves list pick');
 const r3=await p.remote('single_tap');await flush();await flush();
 assert.equal(p.gestureCalls().length,1);assert.equal(p.gestureCalls()[0].body.pick,'luna-script-1','remote pick sends luna-script-1');
 assert.equal(p.nodes['luna-scripts'].hidden,true,'list closes after remote pick');
});

// Regression: remote actions still work on the normal hint surface (luna inactive).
test('remote actions still page the hint when luna is inactive',async()=>{
 const p=lensPage();const longHint='가'.repeat(200);
 p.set({conversation:'',hint:longHint,hintId:'h1',display:{hintTtlMs:20000},focus:focusView()});await p.poll();
 const before=p.nodes.hint.textContent;
 const r=await p.remote('swipe_down');assert.equal(r.action,'SCROLL_DOWN');
 assert.notEqual(p.nodes.hint.textContent,before,'hint paging via remote unchanged without luna');
});
