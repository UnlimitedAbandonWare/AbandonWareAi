const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const flush=()=>new Promise(setImmediate);
// A mid-turn display knob change (Fold6 lensSettings saved while a cue is on the
// lens) lands through the same poll payload (state.display) and paint() applies
// the new --hint-lines band immediately. The split pages must be re-measured
// against that band — otherwise every page keeps the old line count and the
// clipped cue area hides part of it until the next hint arrives.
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
  async poll(){await host.DisplayReceiver.current.poll();await flush();}};
}
const focusView=(extra={})=>({schemaVersion:1,active:false,phase:'ARMED',serverInstanceId:'boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:0,draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',renderReceiptTicket:null,gesture:{pick:null,seq:0,enabled:true},...extra});

test('a mid-turn hintPageLines shrink re-splits the shown cue so no page overflows the new band',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'가'.repeat(300),hintId:'h1',display:{hintTtlMs:60000,autoPageMs:0,hintPageLines:11},focus:focusView()});await p.poll();
 assert.match(p.nodes.status.textContent,/힌트 \d+\/\d+/,'multi-page cue rendered');
 const pagesBefore=p.nodes.status.textContent;
 // Fold6 settings shrink the cue band mid-turn; CSS applies the new --hint-lines
 // immediately, so the visible box is now 5 lines.
 p.nodes.hint.clientHeight=5*32.5;
 p.set({conversation:'',hint:'가'.repeat(300),hintId:'h1',display:{hintTtlMs:60000,autoPageMs:0,hintPageLines:5},focus:focusView()});await p.poll();
 assert.ok(Array.from(p.nodes.hint.textContent).length>0,'cue still shown');
 assert.ok(p.nodes.hint.scrollHeight<=p.nodes.hint.clientHeight+1,'page '+p.nodes.status.textContent+' must fit the shrunken band, got '+p.nodes.hint.scrollHeight+'px in '+p.nodes.hint.clientHeight+'px (was '+pagesBefore+')');
});

test('a mid-turn hintPageLines grow re-splits and keeps the page being read',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'가'.repeat(300),hintId:'h1',display:{hintTtlMs:60000,autoPageMs:0,hintPageLines:5},focus:focusView()});await p.poll();
 const before=p.nodes.hint.textContent;assert.ok(before.length>0);
 p.nodes.hint.clientHeight=11*32.5;
 p.set({conversation:'',hint:'가'.repeat(300),hintId:'h1',display:{hintTtlMs:60000,autoPageMs:0,hintPageLines:11},focus:focusView()});await p.poll();
 assert.ok(Array.from(p.nodes.hint.textContent).length>=Array.from(before).length,'grown band must merge pages, not leave a stale small page');
 assert.ok(p.nodes.hint.scrollHeight<=p.nodes.hint.clientHeight+1,'still fits the band');
});

test('an unchanged band keeps the rendered page byte-identical (no flicker)',async()=>{
 const p=lensPage();
 const v={conversation:'',hint:'가'.repeat(300),hintId:'h1',display:{hintTtlMs:60000,autoPageMs:0,hintPageLines:11},focus:focusView()};
 p.set(v);await p.poll();
 const page=p.nodes.hint.textContent;
 p.set({...v,display:{...v.display,hintTtlMs:60000}});await p.poll();
 assert.equal(p.nodes.hint.textContent,page,'same band must not re-split');
});
