const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const assetRoot=process.env.SOL678_ASSETS||path.resolve('main/resources/static/assets/display');
const flush=()=>new Promise(setImmediate);
function lens(){
  const nodes={},events={},timers=new Map(),requests=[],css={'--hint-font':'26px','--hint-lines':'4'};let id=0,reply={conversation:'',hint:''};
  const doc={hidden:false,addEventListener(k,fn){(events[k]??=[]).push(fn);},removeEventListener(){},getElementById:k=>nodes[k]||null,querySelector:()=>nodes.stage,createElement:()=>node()};
  function node(){
    const n={textContent:'',hidden:false,children:[],dataset:{},classList:{toggle(){}},style:{setProperty(k,v){css[k]=String(v);}},setAttribute(){},ownerDocument:doc,clientHeight:260,clientWidth:312,cloneNode(){return node();},replaceChildren(...c){n.children=c;},appendChild(c){c.parentNode=n;n.children.push(c);},remove(){}};
    Object.defineProperty(n,'scrollHeight',{get(){if(n.hidden)return 0;const font=parseFloat(css['--hint-font']),cols=Math.floor(312/(font/2));return Math.max(1,Math.ceil(Array.from(n.textContent).length/cols))*font*1.25;}});
    return n;
  }
  for(const key of ['stage','transcript','hint','status','gesture-pick'])nodes[key]=node();
  doc.body=node();nodes.stage.clientHeight=582;nodes.status.clientHeight=21;nodes.hint.parentNode=nodes.stage;
  Object.defineProperty(nodes.hint,'clientHeight',{get:()=>nodes.hint.hidden?0:parseFloat(css['--hint-font'])*1.25*Number(css['--hint-lines'])});
  const host={document:doc,location:{hash:'#view='+'a'.repeat(64),search:''},URLSearchParams,URL,AbortController,Date,Intl,
    console:{debug(){},warn(){}},localStorage:{getItem:()=>null,setItem(){}},getComputedStyle:()=>({fontSize:css['--hint-font'],lineHeight:parseFloat(css['--hint-font'])*1.25+'px',paddingTop:'14px',paddingBottom:'14px',rowGap:'10px'}),
    requestAnimationFrame(fn){fn(0);return 1;},cancelAnimationFrame(){},setTimeout(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimeout(k){timers.delete(k);},addEventListener(){},
    async fetch(url,options){requests.push({url,body:JSON.parse(options.body)});return {ok:true,status:200,json:async()=>reply};}};
  host.window=host;host.globalThis=host;doc.defaultView=host;vm.createContext(host);
  vm.runInContext(fs.readFileSync(path.join(assetRoot,'meta/receiver.js'),'utf8'),host);
  return {nodes,requests,timers,host,async set(hint,font,id='same',extra={},grant){reply={conversation:'',hint,hintId:id,display:{hintFontPx:font,hintPageLines:4,hintTtlMs:60000,autoPageMs:0,...extra},...(grant?{autoVoiceTrigger:grant}:{})};await host.DisplayReceiver.current.poll();await flush();},
    async next(){for(const fn of events.keydown||[])fn({key:'ArrowRight',preventDefault(){}});await flush();},dispose(){host.DisplayReceiver.current.dispose();}};
}
const body=Array.from({length:900},(_,i)=>String.fromCodePoint(0x4e00+i)).join('');
function assertFit(p){assert.ok(p.nodes.hint.scrollHeight<=p.nodes.hint.clientHeight+1,`page overflow ${p.nodes.hint.scrollHeight}>${p.nodes.hint.clientHeight}`);}
test('same hint and four-line band reflow on 26 to 36, preserving the reading anchor across later polls',async()=>{
  const p=lens();try{
    await p.set(body,26);await p.next();await p.next();await p.next();
    const anchor=Array.from(p.nodes.hint.textContent)[0];assert.ok(body.indexOf(anchor)>0);
    await p.set(body,36);assertFit(p);assert.ok(p.nodes.hint.textContent.includes(anchor),'new page contains the previously read position');
    const shown=p.nodes.hint.textContent;await p.set(body,36);assert.equal(p.nodes.hint.textContent,shown,'unchanged poll is stable');
    await p.set(body,26);assertFit(p);assert.ok(p.nodes.hint.textContent.includes(anchor),'font grow/shrink does not gradually reset the reading anchor');
    assert.equal(p.host.DisplayReceiver.current.state.hint,body);assert.ok(p.requests.every(r=>r.url==='/api/assist/display/lens/text'),'no extra gesture/provider traffic');
  }finally{p.dispose();}
});
test('36 to 26 reflows all pages without loss, duplication, or clipped pages',async()=>{
  const p=lens();try{
    await p.set(body,36);await p.next();await p.next();const anchor=p.nodes.hint.textContent[0];
    await p.set(body,26);assertFit(p);assert.ok(p.nodes.hint.textContent.includes(anchor));
    await p.set(body,26,'new-id');const parts=[],seen=new Set();
    for(let i=0;i<128;i++){const value=p.nodes.hint.textContent;if(seen.has(value))break;seen.add(value);assertFit(p);parts.push(value);await p.next();}
    assert.equal(parts.join(''),body);assert.ok(parts.length>1);
  }finally{p.dispose();}
});
test('a new hint identity starts at its first page and AUTO remains atomic',async()=>{
  const p=lens();try{
    await p.set(body,26);await p.next();await p.set(body,36,'different');assert.equal(p.nodes.hint.textContent[0],body[0]);assertFit(p);
    await p.set('A short atomic hint.',26,'auto',{autoVoiceTrigger:{modeEnabled:true,hintsEnabled:true,hintLines:4,hintChars:240,language:'en'}},{state:'ACTIVE',activationValidUntil:Date.now()+60000,hintDisplayValidUntil:Date.now()+60000});
    assert.equal(p.nodes.hint.hidden,false);assertFit(p);const shown=p.nodes.hint.textContent;assert.match(shown,/short atomic hint/);await p.next();assert.equal(p.nodes.hint.textContent,shown);
  }finally{p.dispose();}
});
test('manual navigation after a reflow establishes a new reading anchor',async()=>{
  const p=lens();try{
    await p.set(body,26);await p.next();await p.next();await p.set(body,36);await p.next();await p.next();
    const anchor=p.nodes.hint.textContent[0];await p.set(body,26);assertFit(p);assert.ok(p.nodes.hint.textContent.includes(anchor),'use the newly selected page');
  }finally{p.dispose();}
});
test('automatic navigation after a reflow establishes a new reading anchor',async()=>{
  const p=lens();try{
    await p.set(body,26,'same',{autoPageMs:7777});await p.next();await p.next();await p.set(body,36,'same',{autoPageMs:7777});
    const before=p.nodes.hint.textContent,timer=[...p.timers.values()].find(t=>t.ms===7777);assert.ok(timer);timer.fn();assert.notEqual(p.nodes.hint.textContent,before,'paging callback actually advances');
    const anchor=p.nodes.hint.textContent[0];await p.set(body,26,'same',{autoPageMs:7777});assertFit(p);assert.ok(p.nodes.hint.textContent.includes(anchor));
  }finally{p.dispose();}
});
test('whitespace and astral text retain content and anchor when normal-hint font changes',async()=>{
  const p=lens(),text=Array.from({length:160},(_,i)=>String.fromCodePoint(0x1f300+i)+' \n '+String.fromCodePoint(0x5000+i)).join('  ');
  try{
    await p.set(text,26);await p.next();await p.next();const anchor=Array.from(p.nodes.hint.textContent)[0];await p.set(text,36);assertFit(p);assert.ok(p.nodes.hint.textContent.includes(anchor));
    await p.set(text,36,'fresh');const parts=[],seen=new Set();
    for(let i=0;i<128;i++){const value=p.nodes.hint.textContent;if(seen.has(value))break;seen.add(value);assertFit(p);parts.push(value);await p.next();}
    assert.equal(parts.join('').replace(/\s/gu,''),text.replace(/\s/gu,''));
  }finally{p.dispose();}
});
test('a hint hidden by an overlay is measurable when its font changes',async()=>{
  const p=lens();try{
    await p.set(body,26);await p.next();await p.next();const anchor=p.nodes.hint.textContent[0];
    p.nodes.hint.hidden=true;assert.equal(p.nodes.hint.scrollHeight,0,'hidden CSSOM is zero');
    await p.set(body,36);assert.equal(p.nodes.hint.hidden,false);assertFit(p);assert.ok(p.nodes.hint.textContent.includes(anchor));
    const shown=p.nodes.hint.textContent;await p.set(body,36);assert.equal(p.nodes.hint.textContent,shown);assertFit(p);
  }finally{p.dispose();}
});
