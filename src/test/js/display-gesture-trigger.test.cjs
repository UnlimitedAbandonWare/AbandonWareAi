const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const flush=()=>new Promise(setImmediate);
// mountLens 경로(실제 안경): #view 토큰 + 가짜 DOM. gesture-pick 노드는 실제 마크업처럼 hidden으로 시작한다.
function lensPage(){
 const nodes={},events={},timers=new Map(),requests=[];let id=0;
 const doc={hidden:false,addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},getElementById:n=>nodes[n]||null,querySelector:()=>nodes.stage,createElement:()=>node()};
 function node(){const n={textContent:'',hidden:false,children:[],className:'',dataset:{},type:'',style:{setProperty(){}},classList:{toggle(){}},ownerDocument:doc,clientHeight:260,
  setAttribute(k,v){this[k]=v;},appendChild(c){c.parent=n;n.children.push(c);},remove(){},replaceChildren(...c){n.children=[...c];}};
  Object.defineProperty(n,'lastElementChild',{get:()=>n.children.at(-1)});
  Object.defineProperty(n,'scrollHeight',{get:()=>Math.max(1,Math.ceil(Array.from(n.textContent).length/12))*32.5});return n;}
 for(const name of ['stage','transcript','hint','status','nova-focus','nova-status','nova-draft','nova-question','nova-answer','gesture-pick'])nodes[name]=node();
 nodes['gesture-pick'].hidden=true;nodes.stage.clientHeight=582;nodes.status.clientHeight=21;nodes.hint.clientHeight=390;
 let reply={conversation:'',hint:''},failure=null;
 doc.body=node();
 const host={document:doc,location:{hash:'#view='+'a'.repeat(64),search:''},URLSearchParams,AbortController,Intl,Date,console:{debug(){},warn(){}},getComputedStyle:()=>({lineHeight:'32.5px',fontSize:'26px'}),
  requestAnimationFrame(fn){fn(0);return 1;},cancelAnimationFrame(){},setTimeout(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimeout:i=>timers.delete(i),addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},
  async fetch(url,opts){const body=JSON.parse(opts.body);requests.push({url,body});
   if(url.endsWith('/lens/gesture'))return{ok:true,status:200,json:async()=>({accepted:true,pick:body.pick})};
   if(failure)throw failure;return{ok:true,status:200,json:async()=>reply};}};
 doc.defaultView=host;host.window=host;host.globalThis=host;
 vm.createContext(host);
 for(const path of ['display-focus-flow.js','display-focus.js','display-input-arbiter.js','display-remote-input.js','meta/receiver.js'])vm.runInContext(fs.readFileSync('main/resources/static/assets/display/'+path,'utf8'),host);
 const key=async k=>{let prevented=false;for(const fn of events.keydown||[])fn({key:k,preventDefault(){prevented=true;}});await flush();return prevented;};
 return {host,nodes,requests,events,timers,set(v){reply=v;failure=null;},key,
  async poll(){await host.DisplayReceiver.current.poll();await flush();},
  gestureCalls:()=>requests.filter(r=>r.url.endsWith('/lens/gesture')),
  firePickTimer(){[...timers.values()].filter(t=>t.ms===5000).at(-1)?.fn();}};
}
const focusView=(extra={})=>({schemaVersion:1,active:false,phase:'ARMED',serverInstanceId:'boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:0,draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',renderReceiptTicket:null,...extra});
const armed=flag=>focusView({gesture:{pick:null,seq:0,enabled:flag}});
const activeFocus=flag=>focusView({active:true,phase:'LISTENING',draftText:'질문…',renderReceiptTicket:'b'.repeat(64),gesture:{pick:null,seq:0,enabled:flag}});

test('OFF: Enter/arrows keep the existing hint paging and never open the picker',async()=>{
 const p=lensPage();const longHint='가'.repeat(200);
 p.set({conversation:'',hint:longHint,hintId:'h1',display:{hintTtlMs:20000},focus:armed(false)});await p.poll();
 const page0=p.nodes.hint.textContent;assert.ok(page0.length>0&&p.nodes.hint.hidden===false);
 for(const k of ['Enter','ArrowRight','ArrowDown']){
  const before=p.nodes.hint.textContent,prevented=await p.key(k);
  assert.equal(prevented,true,k+' still consumed');
  assert.notEqual(p.nodes.hint.textContent,before,k+' still moves to the next hint page');
  assert.equal(p.nodes['gesture-pick'].hidden,true,k+' never opens the picker');
 }
 await p.key('ArrowLeft');assert.equal(p.nodes.hint.textContent,page0,'Left still moves back a page');
 assert.equal(p.gestureCalls().length,0,'no gesture POST while OFF');
});

test('OFF without any focus field is identical: Enter moves hints, no picker branch',async()=>{
 const p=lensPage();const longHint='가'.repeat(200);
 p.set({conversation:'',hint:longHint,hintId:'h1'});await p.poll();
 const page0=p.nodes.hint.textContent;
 assert.equal(await p.key('Enter'),true);assert.notEqual(p.nodes.hint.textContent,page0);
 assert.equal(p.nodes['gesture-pick'].hidden,true);assert.equal(p.gestureCalls().length,0);
});

test('OFF + focus active: Enter stays swallowed for focus, picker never opens',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:activeFocus(false)});await p.poll();
 assert.equal(p.nodes['nova-focus'].hidden,false,'focus overlay is showing');
 assert.equal(await p.key('Enter'),true);
 assert.equal(p.nodes['gesture-pick'].hidden,true);assert.equal(p.gestureCalls().length,0);
});

test('ON + focus idle: pinch opens the picker, Left/Right select, pinch sends exactly one relay pick',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:armed(true)});await p.poll();
 assert.equal(p.nodes['gesture-pick'].hidden,true);
 assert.equal(await p.key('Enter'),true);
 assert.equal(p.nodes['gesture-pick'].hidden,false,'picker opened');
 const picks=()=>p.nodes['gesture-pick'].children.map(c=>c.dataset.pick);
 assert.deepEqual(picks(),['nova','devin'],'idle focus offers nova/devin only');
 assert.equal(p.nodes['gesture-pick'].children[0].className,'gesture-item is-pick');
 assert.equal(await p.key('ArrowRight'),true);
 assert.equal(p.nodes['gesture-pick'].children[1].className,'gesture-item is-pick');
 assert.equal(await p.key('ArrowLeft'),true);
 assert.equal(p.nodes['gesture-pick'].children[0].className,'gesture-item is-pick');
 await p.key('ArrowRight');assert.equal(await p.key('Enter'),true);
 await flush();await flush();
 assert.equal(p.gestureCalls().length,1,'exactly one gesture POST');
 assert.equal(p.gestureCalls()[0].body.pick,'devin');
 assert.equal(p.gestureCalls()[0].body.token,'a'.repeat(64));
 assert.equal(p.nodes['gesture-pick'].hidden,true,'picker closed after the pick');
});

test('ON: five idle seconds or Up close the picker without any POST; reopening still works',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:armed(true)});await p.poll();
 await p.key('Enter');assert.equal(p.nodes['gesture-pick'].hidden,false);
 p.firePickTimer();assert.equal(p.nodes['gesture-pick'].hidden,true,'5s idle auto-close');
 assert.equal(p.gestureCalls().length,0);
 await p.key('Enter');assert.equal(p.nodes['gesture-pick'].hidden,false,'reopen after timeout');
 await p.key('ArrowRight');assert.equal(await p.key('ArrowUp'),true,'Up is back');
 assert.equal(p.nodes['gesture-pick'].hidden,true);assert.equal(p.gestureCalls().length,0);
 await p.key('Enter');await p.key('Enter');await flush();await flush();
 assert.equal(p.gestureCalls().length,1);assert.equal(p.gestureCalls()[0].body.pick,'nova','first item executes on reopen');
});

test('ON + focus active: picker offers only close and sends it once',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:activeFocus(true)});await p.poll();
 assert.equal(p.nodes['nova-focus'].hidden,false);
 await p.key('Enter');
 assert.equal(p.nodes['gesture-pick'].hidden,false);
 assert.deepEqual(p.nodes['gesture-pick'].children.map(c=>c.dataset.pick),['close'],'active focus allows close only');
 await p.key('ArrowRight');assert.equal(p.nodes['gesture-pick'].children.length,1);
 assert.equal(await p.key('Enter'),true);await flush();await flush();
 assert.equal(p.gestureCalls().length,1);assert.equal(p.gestureCalls()[0].body.pick,'close');
});
